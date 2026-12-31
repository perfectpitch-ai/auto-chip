"""One independent collab reviewer. The scheduler combines validated reports."""
from collections import defaultdict
from io import BytesIO
from pathlib import Path

from contracts import loads
from capabilities import artifacts as a
from capabilities.review import collab_audit
from capabilities.scope import IDENT


SCHEMA = Path(__file__).resolve().parents[2] / 'schemas/collab-review.schema.json'
PLANS = {'docs/详细设计方案.md', 'docs/验证方案.md'}
CODE = {'.sv', '.svh', '.v', '.vh', '.vhd', '.vhdl', '.py', '.cc', '.cpp', '.c', '.h'}
MATRIX = 'contracts/acceptance.json'
REGRESSION = 'evidence/regression.json'
SEVERITY = {'spec_conflict': 'P0', 'missing_function': 'P0', 'missing_check': 'P1',
            'unexecutable': 'P1', 'empirical': 'P1', 'enhancement': 'P2'}


def disposition(issue):
    # Only the trusted category mapping can make a finding optional.
    return 'advisory' if issue['category'] == 'enhancement' else 'required'


def blocking(issue):
    # Empirical obligations go to the mutation runner before any repair.
    return disposition(issue) == 'required' and issue['category'] != 'empirical'


def _lines(store, available, report):
    """Resolve authorized #L references once per file, including large VCS logs."""
    wanted = defaultdict(dict)
    for row in [report, *report['issues']]:
        refs = row['evidence_refs']
        if len(set(refs)) != len(refs):
            raise a.HarnessError('评审引用重复')
        for ref in refs:
            path, number = ref.rsplit('#L', 1)
            if path not in available or path.startswith('sources/assets/'):
                raise a.HarnessError('评审引用不属于本轮授权文本 ' + ref)
            wanted[path][int(number)] = ref
    resolved = {}
    for path, rows in wanted.items():
        for number, raw in enumerate(BytesIO(store.get(available[path])), 1):
            if path.endswith('/vcs/simulate.log') and raw.strip() == b'HARNESS_DONE simulate':
                break
            if number not in rows:
                continue
            ref = rows.pop(number)
            text = raw.decode('utf-8', errors='replace').strip()
            if not text or '\x00' in text:
                raise a.HarnessError('评审引用未指向有效文本行 ' + ref)
            resolved[ref] = (path, number, text)
            if not rows:
                break
        if rows:
            raise a.HarnessError('评审引用越界或位于仿真结束标记之后 ' + rows[min(rows)])
    return resolved


def _exit_proof(read, available, refs, paths):
    gate = read('feedback/gate.json')
    regression = read(REGRESSION)
    if (not gate['passed'] or regression['status'] != 'PASS'
            or read(collab_audit.REPORT)['verdict'] != 'PASS' or collab_audit.REPORT not in paths):
        raise a.HarnessError('出口核查需要本轮通过的执行门槛、回归及独立审查报告引用')
    logs = collab_audit._simulation_files(regression, available)
    witnesses = {(obs['path'], obs['line']): ['HARNESS_WITNESS', obs['requirement'], obs['check'], str(obs['count'])]
                 for run in gate.get('witnesses', []) for obs in run['observations']}
    if not logs and not witnesses and REGRESSION in paths:
        return
    for path, line, text in refs:
        if path not in logs:
            continue
        words = text.split()
        if witnesses:
            if words == witnesses.get((path, line)):
                return
        elif (len(words) == 3 and words[0] == 'HARNESS_CHECK'
              and words[1] in logs[path] and words[2] == 'PASS'):
            return
    raise a.HarnessError('出口核查缺少本轮实际仿真的有效见证或检查记录')


def validate(block, state, task, value):
    """Verify binding, full requirement/check index, concrete findings and evidence."""
    a.validate(value, a.read_json(SCHEMA))
    if (value['task_id'] != task['id'] or value['attempt'] != task['attempt']
            or value['basis_hash'] != task['basis_hash'] or value['basis_hash'] != a.task_basis(state, task)):
        raise a.HarnessError('评审任务、尝试或材料版本不匹配')
    if not value['summary'].strip() or (value['verdict'] == 'FAIL') != any(map(blocking, value['issues'])):
        raise a.HarnessError('评审缺少结论说明或结论与问题清单不一致')

    store = a.Store(block)
    available = a.allowed_sources(state, task)

    def read(name):
        if name not in available:
            raise a.HarnessError('评审缺少授权输入 ' + name)
        return loads(store.get(available[name]))

    matrix = {row['id']: row for row in read(MATRIX)['requirements']}
    coverage = value['coverage']
    if set(coverage) != set(matrix) or any(
            sorted(coverage[key]) != sorted(row['checks']) for key, row in matrix.items()):
        raise a.HarnessError('评审须核对本轮验收矩阵全部条款与检查映射')
    from capabilities.review import review_delta
    review_delta.validate_context(store, available, value, blocking)
    lines = _lines(store, available, value)
    refs = [lines[ref] for ref in value['evidence_refs']]
    paths = {path for path, _, _ in refs}
    from capabilities import direct
    documents = set(direct.REPORTS.values()) if state.get('workflow_id') == direct.FLOW else PLANS
    if not documents <= paths:
        raise a.HarnessError('评审须引用双方文档')
    if value['verdict'] == 'PASS':
        for side in ('design', 'verification'):
            if not any(p.startswith('engineering/' + side + '/') and Path(p).suffix.lower() in CODE for p in paths):
                raise a.HarnessError('评审通过须引用双方工程的源代码 ' + side)
    if task['id'].startswith('3.exit.'):
        _exit_proof(read, available, refs, paths)

    anchors = ({r['id']: r['lines'] for r in read('scope/approved.json')['requirements']
                if r['kind'] == 'required'} if 'scope/approved.json' in available else {})
    scenarios = {s['id']: s['requirement_id'] for s in read('contracts/criteria.json')['scenarios']}
    mapped = {s['id']: s['check_id'] for s in read('contracts/scenario-map.json')['scenarios']}
    if task['id'].startswith('3.exit.'):
        if not read('evidence/scenarios.json')['passed'] or any(
                r['status'] != 'KILLED' for r in read('evidence/mutation.json')['results']):
            raise a.HarnessError('出口前必测场景和变异必须完成')
    for issue in value['issues']:
        category, sid = issue['category'], issue['scenario_id']
        if (issue.get('disposition', disposition(issue)) != disposition(issue)
                or issue['severity'] != SEVERITY[category]
                or category == 'empirical' and not task['id'].startswith('3.plan.')):
            raise a.HarnessError('评审级别与分类不符，出口不得留下待实测疑点')
        if ((not sid and category == 'empirical') or sid and
                (scenarios.get(sid) != issue['requirement_id'] or mapped.get(sid) not in issue['check_ids'])):
            raise a.HarnessError('评审须关联对应的冻结场景与检查')
        req, checks = issue['requirement_id'], issue['check_ids']
        if (req not in matrix or len(set(checks)) != len(checks)
                or not set(checks).issubset(matrix[req]['checks'])):
            raise a.HarnessError('问题未关联本条款的有效检查 ' + req)
        if not issue['problem'].strip() or not issue['action'].strip():
            raise a.HarnessError('评审问题须说明偏差和修复要求 ' + req)
        source = 'sources/' + a.INPUTS[matrix[req]['source']]
        issue_refs = [lines[ref] for ref in issue['evidence_refs']]
        if not any(path == source and (line in anchors.get(req, []) if anchors else req in IDENT.findall(text))
                   for path, line, text in issue_refs):
            raise a.HarnessError('问题缺少对应条款的原文位置 ' + req)
        if not any(path in documents or path.startswith(('engineering/', 'contracts/', 'evidence/'))
                   for path, _, _ in issue_refs):
            raise a.HarnessError('问题缺少方案、工程或执行证据 ' + req)
