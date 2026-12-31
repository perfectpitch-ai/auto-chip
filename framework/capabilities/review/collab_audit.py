"""仿真通过后的独立审查。功能判断由审查员完成，程序核实范围、引用和批次身份。"""
from collections import defaultdict
from io import BytesIO
import json
from pathlib import Path
import re

from capabilities import artifacts as a, review
from capabilities.scope import IDENT

TASK = '3.5.audit'
REPORT = 'contracts/spec-audit.json'
CATALOG = 'feedback/audit-points.json'
SCHEMA = Path(__file__).resolve().parents[2] / 'schemas/spec-audit.schema.json'
REFS = ('spec_ref', 'design_ref', 'rtl_ref', 'verification_ref', 'stimulus_ref', 'tb_ref', 'evidence_ref')
IDENTITY = ('id', 'requirement_id', 'behavior', 'check_ids')


def catalog(points):
    """复审保留原功能点，不向新会话传递上次结论、作者讨论或处理建议。"""
    return [{k: point[k] for k in IDENTITY} for point in points]


def _simulation_files(report, available):
    links = defaultdict(set)
    for entry in report['reports']:
        if entry['tool'] != 'simulate' or entry['result']['status'] != 'PASS':
            continue
        for check in entry['result']['checks']:
            for ref in check['evidence']:
                path = entry['evidence_prefix'] + ref
                # 内置适配器也把编译日志列在同一检查下，只有执行 simv 的日志能证明仿真行为。
                if path in available and ref == 'vcs/simulate.log':
                    links[path].add(check['id'])
    return links


def _check_refs(point, row, available, logs, required, anchors):
    key = point['id']
    from capabilities import direct
    post = direct.DESIGN in available
    sources = {
        'spec_ref': 'sources/' + a.INPUTS[row['source']],
        'design_ref': direct.DESIGN if post else 'docs/详细设计方案.md',
        'verification_ref': direct.VERIFICATION if post else 'docs/验证方案.md',
    }
    for field in REFS:
        ref = point[field]
        if not ref and field != 'spec_ref' and point['verdict'] == 'FAIL':
            continue  # 允许报告缺失的实现、检查或证据，不要求伪造位置。
        match = re.fullmatch(r'([^#\r\n]+)#L([1-9][0-9]{0,9})', ref)
        if not match or match[1] not in available:
            raise a.HarnessError(f'{key} 缺少本轮授权引用或行号无效 {field}')
        path, line = match[1], int(match[2])
        if field in sources:
            valid = path == sources[field]
        elif field == 'evidence_ref':
            valid = (bool(logs.get(path, set()).intersection(point['check_ids'])) if logs
                     else path == 'evidence/regression.json')
        else:
            prefix = 'engineering/design/' if field == 'rtl_ref' else 'engineering/verification/'
            valid = path.startswith(prefix) and Path(path).suffix.lower() in (
                '.sv', '.svh', '.v', '.vh', '.vhd', '.vhdl', '.py', '.cc', '.cpp', '.c', '.h')
        if not valid:
            raise a.HarnessError(f'{key} 引用与审查项不匹配 {field} {ref}')
        if field == 'spec_ref' and anchors and line not in anchors[point['requirement_id']]:
            raise a.HarnessError(f'{key} 原文位置与批准的条款行号不一致')
        required[path][line].append((point, field))


def _check_lines(store, available, required, anchored, gate):
    # 大日志只扫描一次，避免逐功能点重复读取或保留全部行。
    proof = {(obs['path'], obs['line']): (obs['requirement'], obs['check'], obs['count'])
             for run in gate.get('witnesses', []) for obs in run['observations']}
    for path, wanted in required.items():
        for number, raw in enumerate(BytesIO(store.get(available[path])), 1):
            if path.endswith('.log') and raw.strip() == b'HARNESS_DONE simulate':
                raise a.HarnessError(f'仿真引用位于结束标记或其后 {path}#L{min(wanted)}')
            if number not in wanted:
                continue
            text = raw.decode('utf-8', errors='replace').strip()
            if not text:
                raise a.HarnessError(f'审查引用为空行 {path}#L{number}')
            for point, field in wanted.pop(number):
                if field == 'spec_ref' and not anchored and point['requirement_id'] not in IDENT.findall(text):
                    raise a.HarnessError(f'{point["id"]} 原文行未包含对应条款编号')
                if field == 'evidence_ref' and path.endswith('.log'):
                    words = text.split()
                    if proof:
                        observed = proof.get((path, number))
                        if (not observed or observed[0] != point['requirement_id']
                                or observed[1] not in point['check_ids']
                                or words != ['HARNESS_WITNESS', observed[0], observed[1], str(observed[2])]):
                            raise a.HarnessError(f'{point["id"]} 实测定位与门槛核实的见证不符')
                        continue
                    if words[0] == 'HARNESS_WITNESS' and (
                            len(words) != 4 or words[1] != point['requirement_id']
                            or words[2] not in point['check_ids'] or not re.fullmatch(r'[1-9]\d*', words[3])):
                        raise a.HarnessError(f'{point["id"]} 见证记录不对应本条款或检查')
                    if words[0] == 'HARNESS_CHECK' and (len(words) != 3 or words[1] not in point['check_ids']
                                                        or words[2] != 'PASS'):
                        raise a.HarnessError(f'{point["id"]} 仿真日志检查编号不对应')
            if not wanted:
                break
        if wanted:
            raise a.HarnessError(f'审查引用超出文件行数 {path}#L{min(wanted)}')


def validate(block, state, task, value):
    """每条必验映射都要有功能点。一个检查可以支持多个独立判断。"""
    a.validate(value, a.read_json(SCHEMA))
    store = a.Store(block)
    available = a.allowed_sources(state, task)

    def read(name):
        return json.loads(store.get(available[name]))

    gate = read('feedback/gate.json')
    if task['id'] != TASK or not gate['passed']:
        raise a.HarnessError('仅在本轮执行门槛通过后允许独立审查')
    matrix = {r['id']: r for r in read('contracts/acceptance.json')['requirements']}
    expected = {(r['id'], c) for r in matrix.values() for c in r['checks']}
    anchors = ({r['id']: r['lines'] for r in read('scope/approved.json')['requirements']
                if r['kind'] == 'required'} if 'scope/approved.json' in available else {})
    logs = _simulation_files(read('evidence/regression.json'), available)
    refs = defaultdict(lambda: defaultdict(list))
    covered, behaviors, ids = set(), set(), set()
    for point in value['points']:
        key, req = point['id'], point['requirement_id']
        behavior = ' '.join(point['behavior'].split())
        if not behavior or not point['reason'].strip() or key in ids or (req, behavior) in behaviors:
            raise a.HarnessError('审查功能点重复或缺少行为、判据说明 ' + key)
        if 'suggestion' in point and not point['suggestion'].strip():
            raise a.HarnessError('审查建议不能为空白 ' + key)
        ids.add(key)
        behaviors.add((req, behavior))
        checks = set(point['check_ids'])
        if (req not in matrix or len(checks) != len(point['check_ids'])
                or not checks.issubset(matrix[req]['checks'])):
            raise a.HarnessError('审查条款与验收检查映射不一致 ' + key)
        covered.update((req, check) for check in checks)
        _check_refs(point, matrix[req], available, logs, refs, anchors)
    if expected != covered:
        raise a.HarnessError('审查遗漏验收条款或检查 ' + str(sorted(expected - covered)[:8]))
    if CATALOG in available:
        current = {p['id']: p for p in catalog(value['points'])}
        for old in read(CATALOG):
            if current.get(old['id']) != old:
                raise a.HarnessError('复审不得删除或替换已确认的功能点 ' + old['id'])
    passed = all(p['verdict'] == 'PASS' for p in value['points'])
    if passed != (value['verdict'] == 'PASS'):
        raise a.HarnessError('审查总裁决与逐项结论不一致')
    _check_lines(store, available, refs, bool(anchors), gate)


def current(block, state):
    """裁决和交付都要能从同一份已锁定的本轮提交恢复审查记录。"""
    task = state['tasks'].get(TASK, {})
    entry = a.require_artifact(state, REPORT)
    record = task.get('record', {})
    if (task.get('status') != 'DONE' or task.get('outcome') != 'COMPLETE'
            or entry['task_id'] != TASK or entry['attempt'] != task['attempt']
            or task.get('output_map', {}).get(REPORT) != entry
            or record.get('artifacts', {}).get(REPORT) != entry
            or record.get('packet', {}).get('basis_hash') != a.task_basis(state, task)
            or a.read_json(a.task_directory(block, state, task)/'submission.json') != record):
        raise a.HarnessError('独立审查缺失、过期或与本轮工程及执行证据不一致')
    value = json.loads(a.Store(block).get(entry['sha256']))
    validate(block, state, task, value)
    return value


def account(ctx, result, batch):
    """按功能点追踪必修项。建议仅保留在审查报告，既不入池也不发给作者返修。"""
    state = ctx.state
    ledger = state['issues']
    attempt = state['tasks']['3.5']['attempt']
    token = batch['batch_id']
    batch['origin'] = 'audit'
    for point in result['points']:
        pid, req = point['id'], point['requirement_id']
        key = 'ISSUE-' + a.digest(['collab', TASK, req, pid])[:16]
        checks = point['check_ids']
        passed = point['verdict'] == 'PASS'
        if passed and (key not in ledger or ledger[key]['resolved']):
            continue
        issue = ledger.setdefault(key, dict(id=key, group='3.5', check_ids=checks, requirement_ids=[req],
                                           repairs=0, stagnant=0, awaiting_evaluation=False, history=[]))
        measures = {check: 100 if passed else 0 for check in checks}
        review.evaluate_progress(issue, dict(measures=measures))
        issue.update(resolved=passed, last_measures=measures)
        if passed:
            issue['history'].append(dict(issue_id=key, attempt=attempt, status='verified', measures=measures,
                                         batch_id=token, point_id=pid))
            continue
        row = dict(origin='audit', point_id=pid, requirement_id=req, behavior=point['behavior'],
                   root_cause=point['reason'], suggested_side=point['suggested_side'], check_ids=checks,
                   evidence_refs=[point[k] for k in REFS if point[k]])
        target = dict(row, config='unspecified', location=point['spec_ref'],
                      feedback=dict(requirement_ids=[req], symptom='audit_gap', observations=[]))
        issue['target'] = target
        if not any(event.get('batch_id') == token for event in issue['history']):
            issue['history'].append(dict(issue_id=key, attempt=attempt, status='confirmed', target=target,
                                         failed_targets=checks, batch_id=token))
        batch['issues'].append(dict(row, issue_id=key, ledger_ids=[key]))
    for row in batch['issues']:
        reason = review.stop_reason(ledger[row['issue_id']])
        if reason:
            return row['issue_id'] + ' ' + reason
    if not batch['issues'] and any(not record['resolved'] for record in ledger.values()):
        return '仍有未通过复审的问题，禁止交付'
    return None
