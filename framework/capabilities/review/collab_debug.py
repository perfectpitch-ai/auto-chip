"""协作流的根因批次。作者按根因一起处理，账本按原始检查编号逐项复验。"""
import json
from pathlib import Path

from capabilities import artifacts as a, review


SCHEMA = Path(__file__).resolve().parents[2] / 'schemas/debug-batch.schema.json'


def _measurements(state, gate):
    """只取确有实测的目标。上游失败时门槛会同时列出所有未运行的下游检查。"""
    failures = set(gate['failures'])
    measures = {k: v for k, v in gate['measures'].items() if v >= 0 and not k.startswith('blocked:')}
    stages = {k: state.get('tasks', {}).get(k, {}).get('result', {}) for k in ('3.3', '3.4')}
    observed = {}
    for stage, result in stages.items():
        for report in result.get('reports', []):
            data = report['result']
            if report['tool'] == 'simulate':
                # 仿真整体 FAIL 会令所有检查的门槛值均为 0，只归因明确失败的行。
                observed.update((row['id'], stage) for row in data['checks']
                                if row['status'] == 'FAIL' or row['id'] not in failures)
            elif report['tool'] == 'verification_selftest':
                observed.update((row['id'], stage) for row in data['selftests'])
            elif report['tool'] == 'coverage':
                observed.update((row['id'], stage) for row in data['coverage'])
    if any(stages.values()):
        measures = {k: v for k, v in measures.items() if k in observed}

    # 构建等工具可能在产生任何检查点前失败。仅在没有细项时使用阶段本身作目标。
    detailed = bool(failures.intersection(measures))
    for stage, result in stages.items():
        name = 'execution_' + stage
        if result.get('status') == 'PASS':
            measures[name] = 100
        elif not detailed and result.get('status') == 'FAIL' and name in failures:
            measures[name] = 0
            observed[name] = stage
    return measures, observed


def observed_failures(state, gate):
    """忽略工具未执行时的派生失败，防止误判前一批的复验结果。"""
    measures, _ = _measurements(state, gate)
    return set(gate['failures']).intersection(measures)


def validate(state, task, value, available):
    """只接受本次授权内的执行证据。模型不能提交路由、问题编号或通过结论。"""
    gate = task['gate']
    if task['id'] != '3.5.debug' or gate.get('passed') or gate.get('infra_error'):
        raise a.HarnessError('当前任务或执行状态不允许提交根因批次')
    measures, observed = _measurements(state, gate)
    _validate_batch(value, set(gate['failures']).intersection(measures), observed, available)


def _validate_batch(value, failed, observed, available=None):
    a.validate(value, a.read_json(SCHEMA))
    assigned = set()
    causes = set()
    for row in value['issues']:
        cause = row['root_cause'].strip()
        if not cause or cause in causes:
            raise a.HarnessError('根因需有正文，同一根因应合并提交')
        causes.add(cause)
        ids = row['check_ids']
        if len(set(ids)) != len(ids) or not set(ids) <= failed - assigned:
            raise a.HarnessError('根因只能引用本轮实测失败且未重复归类的检查编号')
        assigned.update(ids)
        refs = row['evidence_refs']
        if len(set(refs)) != len(refs) or (available is not None and not set(refs).issubset(available)):
            raise a.HarnessError('证据引用重复或超出任务授权')
        stages = {'3.4' if path == 'evidence/regression.json' or path.startswith('evidence/raw/3.4-')
                  else '3.3' for path in refs if a._diagnostic_evidence(path)}
        if not stages or not {observed[k] for k in ids if k in observed} <= stages:
            raise a.HarnessError('每项根因须引用对应阶段的当前执行证据')
    deferred = value['deferred']
    if len(set(deferred)) != len(deferred) or not set(deferred) <= failed - assigned:
        raise a.HarnessError('暂缓编号只允许尚未归类的本轮实测失败项')


def _requirements(ctx):
    """用验收矩阵恢复条款关联，避免让模型自行声明检查归属。"""
    entry = ctx.state.get('artifacts', {}).get('contracts/acceptance.json')
    by_check = {}
    if entry:
        spec = json.loads(a.Store(ctx.block).get(entry['sha256']))
        for row in spec['requirements']:
            for key in row['checks']:
                by_check.setdefault(key, set()).add(row['id'])
        for row in spec['coverage_targets']:
            by_check.setdefault(row['id'], set()).add(row['requirement_id'])
        for row in spec.get('required_selftests', []):
            by_check[row['id']] = by_check.get(row['expected_checker'], set())
    return by_check


def account(ctx, gate, batch=None):
    """消费已校验的调试结果。只更新问题账本，实际派发时才按共享 batch_id 扣一轮。"""
    state = ctx.state
    ledger = state['issues']
    attempt = state['tasks']['3.5']['attempt']
    token = 'BATCH-' + a.digest([state['run_id'], state['epoch'], attempt])[:16]
    broadcast = dict(batch_id=token, issues=[], deferred=[])
    if gate.get('infra_error'):
        return broadcast, '执行异常或证据不足，禁止派发实现修复'
    if gate['passed'] != (not gate['failures']) or gate['passed'] != (batch is None):
        return broadcast, '执行门槛与根因批次不匹配'
    measures, observed = _measurements(state, gate)
    failed = set(gate['failures']).intersection(measures)
    if batch is not None:
        try:
            _validate_batch(batch, failed, observed)
        except a.HarnessError as exc:
            return broadcast, '根因批次与复算证据不符 ' + str(exc)
    accepted = measures.keys() - failed
    for issue in ledger.values():
        if (issue['resolved'] or issue.get('group') != '3.5'
                or issue.get('target', {}).get('origin') == 'audit'):
            continue
        checks = set(issue['check_ids'])
        if not checks or not checks <= measures.keys():
            continue
        review.evaluate_progress(issue, dict(measures=measures))
        if checks <= accepted:
            issue.update(resolved=True, awaiting_evaluation=False)
            issue['history'].append(dict(issue_id=issue['id'], attempt=attempt, status='verified',
                                         measures={k: measures[k] for k in checks}, batch_id=token))
    if gate['passed']:
        pending = [k for k, issue in ledger.items() if not issue['resolved']
                   and issue.get('target', {}).get('origin') != 'audit']
        return broadcast, ('仍有未取得复验结果的问题 ' + ', '.join(pending) if pending else None)

    requirements = _requirements(ctx)
    coverage = {row['id'] for row in gate.get('coverage_results', [])}
    selected = set()
    for row in batch['issues']:
        ids = []
        checks = sorted(row['check_ids'])
        for check in checks:
            # 分组、建议侧、根因表述和日志路径均可变化，不能重置同一检查的停止计数。
            key = 'ISSUE-' + a.digest(['collab', '3.5', check])[:16]
            ids.append(key)
            selected.add(check)
            reqs = sorted(requirements.get(check, ()))
            symptom = 'missing_coverage' if check in coverage else 'mismatch'
            target = dict(config='unspecified', location=None, check_ids=[check],
                          feedback=dict(requirement_ids=reqs, symptom=symptom, observations=[]),
                          root_cause=row['root_cause'], evidence_refs=row['evidence_refs'],
                          suggested_side=row['suggested_side'])
            issue = ledger.setdefault(key, dict(id=key, group='3.5', check_ids=[check], repairs=0,
                                                stagnant=0, awaiting_evaluation=False, history=[]))
            issue.update(target=target, requirement_ids=reqs, resolved=False, last_measures={check: measures[check]})
            if not any(entry.get('batch_id') == token for entry in issue['history']):
                issue['history'].append(dict(issue_id=key, attempt=attempt, status='confirmed', target=target,
                                             failed_targets=[check], batch_id=token))
        broadcast['issues'].append(dict(row, check_ids=checks, issue_id=ids[0], ledger_ids=ids))
    broadcast['deferred'] = sorted(failed - selected)
    for key, issue in ledger.items():
        if (not issue['resolved'] and issue.get('target', {}).get('origin') != 'audit'
                and failed.intersection(issue['check_ids'])):
            reason = review.stop_reason(issue)
            if reason:
                return broadcast, key + ' ' + reason
    return broadcast, None


def syntax_batch(block, state, gate):
    """Only a local VCS syntax error with a unique staged source skips AI diagnosis."""
    from adapters.vcs_adapter import expand_design
    from capabilities.eda import execution_matrix as matrix, eda_runner
    import re
    if gate.get('infra_error') or observed_failures(state, gate) != {'execution_3.3'}:
        return None
    task = state['tasks']['3.3']
    record = task['result']
    if record.get('error_kind') != 'COMPILE_ERROR' or len(record['reports']) != 1:
        return None
    report = record['reports'][0]
    prefix = f"evidence/raw/3.3-a{task['attempt']}/build/"
    if (report['tool'] != 'build' or report.get('evidence_prefix') != prefix
            or report['result'].get('error_kind') != 'COMPILE_ERROR'):
        return None
    store = a.Store(block)

    def read(name):
        return store.get(a.require_artifact(state, name)['sha256'])

    log = prefix + 'vcs/build.log'
    try:
        if json.loads(read(prefix + 'job.json'))['command'][:2] != ['python3', '/adapters/vcs_adapter.py']:
            return None
        matrix.check_binding('3.3', report, None, json.loads(read('contracts/acceptance.json')),
                             eda_runner.source_fingerprint(state), state, store)
        text = read(log).decode(errors='replace')
        if not re.search(r'(?m)^\s*Error-\[SE\]\s+Syntax error\b', text):
            return None
        if re.search(r'(?m)^\s*(?:Fatal|Error(?!-\[SE\]))', text):
            return None
        files = set(re.findall(r'\bsrc_(\d{4,})\.(sv|v)\b', text))
        if len(files) != 1:
            return None
        number, suffix = files.pop()
        config = json.loads(read('engineering/verification/vcs.json'))
        path = expand_design(config, state['artifacts'])['sources'][int(number)]
        side = path.split('/')[0]
        if (side not in ('design', 'verification') or not path.endswith('.' + suffix)
                or 'engineering/' + path not in state['artifacts']):
            return None
    except (ValueError, KeyError, IndexError, TypeError, a.HarnessError, OSError):
        return None
    issue = dict(root_cause='VCS 语法错误 ' + path + '，请核对 build.log 中的源位置',
                 check_ids=['execution_3.3'], evidence_refs=[log], suggested_side=side)
    return dict(issues=[issue], deferred=[])
