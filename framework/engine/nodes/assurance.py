"""独立 collab 的冻结场景、实测见证和隔离 RTL 变异。"""
from capabilities import artifacts as a, collab_criteria, eda_runner, mutant_plan, mutation_runner
from capabilities.scenario_mapping import CRITERIA, MAPPING, check_mapping, instructions, read_report as _read
from . import ORIGINALS, task
from .planning import ACC

SCENARIOS = 'evidence/scenarios.json'
MUTANTS = mutant_plan.PLAN
MUTATION = 'evidence/mutation.json'
PROBES = 'feedback/probes.json'
LOCKED = mutant_plan.LOCKED
REPAIR = 'feedback/verification-gap.json'
RAW = 'mutation-evidence:*'
PROOFS = [CRITERIA, MAPPING, SCENARIOS, PROBES, MUTANTS, MUTATION]
TASKS = {'2.criteria', '3.mutants', '3.mutation'}


def criteria_tasks():
    return [task('2.criteria', 'agent', 'criteria', 'collab_criteria', ['1'], ORIGINALS, [CRITERIA],
                 '独立按批准范围提取必须触发并判定的场景，在双方开始前冻结。')]


def plan_tasks():
    return [task('3.mutants', 'agent', 'mutants', 'collab_mutants', ['3.4'],
                 ORIGINALS + [ACC, CRITERIA, MAPPING, SCENARIOS, PROBES, '?' + LOCKED, 'engineering:*'],
                 [MUTANTS], '对每个指定场景及方案双审提出的待实测假设，提出一个可执行的局部 RTL 变异。')]


def run_tasks():
    return [task('3.mutation', 'eda', 'scheduler', '', ['3.mutants'],
                 [ACC, MUTANTS, 'engineering:*', 'evidence/regression.json'], [MUTATION],
                 '复用通过的回归配置，在独立副本逐一运行变异，核对真实检查器报错。')]


def probes(history):
    """A deferred P1 remains binding across failed plans and later revisions."""
    pending = {}
    for report in history:
        if report['stage'] == 'plan':
            for issue in report['issues']:
                if issue['category'] == 'empirical':
                    probe = {k: issue[k] for k in ('scenario_id', 'requirement_id', 'check_ids', 'problem', 'action')}
                    key = 'P-' + a.digest(probe)[:16]
                    pending[key] = dict(probe, id=key)
    return dict(probes=list(pending.values()))


def _record(ctx, item, stage, report, failures):
    data = ctx.state['collab']
    archive = f"batches/{stage}-a{item['attempt']}/"
    ctx.artifact(archive + 'result.json', a.canonical(report))
    data.setdefault('assurance', []).append(dict(round=data['round'], stage=stage,
                                                 passed=not failures, failures=failures, archive=archive))
    return archive


def _repair(ctx, item, stage, feedback):
    from .collaboration import redispatch
    ctx.artifact(REPAIR, a.canonical(feedback))
    history = ctx.state['collab']['assurance']
    limit = ctx.state['baseline']['configs']['workflow']['total_repair_limit']
    reason = '未见证全部冻结场景' if stage == 'scenarios' else '存在回归未检出的 RTL 变异'
    failures = sum(r['stage'] == stage and not r['passed'] for r in history)
    target = ctx.program.routes.target(stage, failures, limit)
    if target == 'pause':
        ctx.wait(item, reason + '，达到返修上限，核查后用 --route replan-both 继续。')
    else:
        ctx.decision_record(item, dict(action='repair', verdict='FAIL', reason=reason + '，返回双方复核'))
        redispatch(ctx, target)


def after_regression(ctx, item):
    state = ctx.state
    criteria, mapping = check_mapping(ctx.block, state, state['artifacts'])
    report = collab_criteria.check_execution(ctx.block, state, criteria, mapping)
    ctx.artifact(SCENARIOS, a.canonical(report), item)
    _record(ctx, item, 'scenarios', report, report['failures'])
    if not report['passed']:
        _repair(ctx, item, 'scenarios', dict(stage='scenarios', failures=report['failures']))
        return
    # Retain every applicable edit on TB revisions. A changed RTL expression
    # needs a new edit, while its frozen scenario and probe remain mandatory.
    if LOCKED in state['artifacts']:
        locked = _read(ctx.block, state, LOCKED)
        keep = []
        for row in locked['mutants']:
            source = state['artifacts'].get(row['path'])
            if source:
                try:
                    mutant_plan.changed_source(a.Store(ctx.block).get(source['sha256']), row)
                except a.HarnessError:
                    continue
                keep.append(row)
        if keep != locked['mutants']:
            ctx.artifact(LOCKED, a.canonical(dict(locked, mutants=keep)))


def _check_results(state, item, plan, report):
    if (not report['results'] or sorted(m['id'] for m in plan['mutants']) != sorted(r['id'] for r in report['results'])
            or report['mutants_sha256'] != state['artifacts'][MUTANTS]['sha256']
            or report['source_fingerprint'] != eda_runner.source_fingerprint(state)
            or item['basis_hash'] != a.task_basis(state, item)):
        raise a.HarnessError('变异结果不完整或绑定了其他版本')
    for row in report['results']:
        if row['status'] not in ('KILLED', 'SURVIVED', 'INVALID', 'ERROR'):
            raise a.HarnessError('未知变异结果 ' + row['id'])
        if row['status'] == 'KILLED':
            if not row.get('detected_by') or not row['evidence_refs']:
                raise a.HarnessError('变异未提供真实失败判据 ' + row['id'])
            for ref in row['evidence_refs']:
                entry = a.require_artifact(state, ref)
                if (entry['task_id'] != item['id'] or entry['attempt'] != item['attempt']
                        or entry != item['output_map'].get(ref)):
                    raise a.HarnessError('变异证据未绑定本轮 ' + ref)


def execute(ctx, item):
    state = ctx.state
    if item.get('resource_blocker'):
        raise a.HarnessError(item['resource_blocker'])
    contract = {k: item[k] for k in ('id', 'role', 'kind', 'attempt', 'outputs', 'basis_hash', 'purpose')}
    contract.update(input_files=a.allowed_sources(state, item), review_options=[], submission_correction=None)
    a.validate(contract, a.read_json(ctx.framework/'schemas/task.schema.json'))
    a.write_json(a.task_directory(ctx.block, state, item)/'task.json', contract)
    plan = _read(ctx.block, state, MUTANTS)
    mutant_plan.validate(ctx.block, state, state['tasks']['3.mutants'], plan)
    report, entries = (ctx.eda_backend or mutation_runner.run)(ctx.block, ctx.framework, state, item)
    ctx.publish(item, entries)
    _check_results(state, item, plan, report)
    failures = {r['id']: r for r in report['results'] if r['status'] != 'KILLED'}
    item.update(result=report, outcome='FAIL' if failures else 'PASS')
    ctx.artifact(MUTATION, a.canonical(report), item)
    archive = _record(ctx, item, 'mutation', report, [k + ':' + r['status'] for k, r in failures.items()])
    ctx.artifact(archive + 'plan.json', a.canonical(plan))
    if ctx.eda_backend is None and any(r['status'] == 'KILLED' for r in report['results']):
        mutation_runner.verify_kills(ctx.block, state, item, report)
    if not failures:
        if state['artifacts'].pop(REPAIR, None):
            a.artifact_path(ctx.run_dir, REPAIR).unlink(missing_ok=True)
        ctx.complete(item)
        return
    invalid = {key for key, r in failures.items() if r['status'] == 'INVALID'}
    locked = [m for m in plan['mutants'] if m['id'] not in invalid]
    for name, entry in entries.items():
        ctx.artifact(archive + name, a.Store(ctx.block).get(entry['sha256']))
    errors = [r for r in failures.values() if r['status'] == 'ERROR']
    if errors:
        ctx.wait(item, '变异执行异常，未认定检出，请核对环境后 --retry。' + errors[0]['reason'][:700], 'execution')
        return
    ctx.artifact(LOCKED, a.canonical(dict(mutants=locked, invalid=[
        dict(m, reason=failures[m['id']]['reason'][:500]) for m in plan['mutants'] if m['id'] in invalid])))
    if invalid:
        retries = state['review_cycles'].get('invalid_mutation', 0)
        target = ctx.program.routes.target('invalid_mutant', retries + 1, 1)
        if target == 'pause':
            ctx.wait(item, '重新出题后仍有无法编译的变异，请核对计划后用 --route retest。', 'execution')
        else:
            state['review_cycles']['invalid_mutation'] = 1
            ctx.invalidate(ctx.program.nodes[target])
    else:
        gaps = [{k: m[k] for k in ('id', 'scenario_id', 'requirement_id', 'check_id', 'fault')}
                for m in plan['mutants'] if m['id'] in failures]
        _repair(ctx, item, 'mutation', dict(stage='mutation', survivors=gaps))


def current(ctx, state):
    """Recompute on the frozen delivery view. No new agent or EDA calls."""
    def bound(name, key):
        entry = a.require_artifact(state, name)
        producer = state['tasks'][key]
        if (producer['status'] != 'DONE' or entry['task_id'] != key or entry['attempt'] != producer['attempt']
                or producer.get('output_map', {}).get(name) != entry):
            raise a.HarnessError('验收证据未绑定本轮 ' + name)
        return _read(ctx.block, state, name)

    criteria = bound(CRITERIA, '2.criteria')
    # An explicitly migrated review keeps the exact original criteria receipt.
    # Validate it at its issuing epoch while using the current inputs and deps.
    original = state
    upgrade = state['collab'].get('review_upgrade')
    if upgrade:
        if (upgrade['criteria_sha'] != state['artifacts'][CRITERIA]['sha256']
                or upgrade['to_framework'] != state['baseline']['framework_hash']
                or upgrade['retained_epoch'] + 1 != state['epoch']):
            raise a.HarnessError('评审升级后冻结场景或基线不一致')
        original = dict(state, epoch=upgrade['retained_epoch'])
    collab_criteria.validate(ctx.block, original, state['tasks']['2.criteria'], criteria)
    mapping = bound(MAPPING, '3.2')
    check_mapping(ctx.block, state, state['artifacts'])
    seen = collab_criteria.check_execution(ctx.block, state, criteria, mapping)
    if not seen['passed'] or seen != bound(SCENARIOS, '3.4'):
        raise a.HarnessError('冻结场景与实测证据不符')
    pending = probes(state['collab']['reviews'])
    if pending != bound(PROBES, '3.plan'):
        raise a.HarnessError('方案实测疑点未全部保留')
    plan = bound(MUTANTS, '3.mutants')
    mutant_plan.validate(ctx.block, state, state['tasks']['3.mutants'], plan)
    report = bound(MUTATION, '3.mutation')
    item = state['tasks']['3.mutation']
    _check_results(state, item, plan, report)
    if (item.get('outcome') != 'PASS' or item.get('result') != report
            or any(r['status'] != 'KILLED' for r in report['results'])):
        raise a.HarnessError('存在未检出或无效的变异')
    if ctx.eda_backend is None:
        mutation_runner.verify_kills(ctx.block, state, item, report)
    return dict(scenarios=len(criteria['scenarios']), observations=len(seen['observations']),
                probes=len(pending['probes']), killed=len(plan['mutants']),
                sha256={name: state['artifacts'][name]['sha256'] for name in PROOFS})
