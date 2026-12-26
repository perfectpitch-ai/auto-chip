"""独立 collab 的冻结场景、实测见证和隔离 RTL 变异。"""
from contracts import loads
from core import artifacts as a, collab_criteria, eda_runner, mutant_plan, mutation_runner
from . import ORIGINALS, task
from .stage2_plan import ACC

CRITERIA = collab_criteria.REPORT
MAPPING = 'contracts/scenario-map.json'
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


def instructions(state, item):
    if item['id'] == '2.criteria':
        fixed = state['baseline']['configs']['workflow'].get('required_scenarios', [])
        if fixed:
            return ('\n项目必测场景如下，必须逐项原样纳入。可用 Python 从此文件提取 JSON。'
                    '若列出的 mutation=true 已有五项，其他场景均填 false。\n' + a.json_block(fixed))
    if item['id'] == '3.2':
        return """
## 本轮冻结验收场景
逐条落实 /input/contracts/criteria.json，覆盖其全部条款和每个场景，不得修改或只依据编号生成空判定。
Ready 时必须提交 contracts/scenario-map.json，按 /input/schemas/scenario-map.schema.json 生成。
每个场景恰好一次。首次 Ready 后场景对应的 check_id 不得改变，源码行号按本次工程更新。check_id 属于本条款，stimulus_ref 指向产生触发序列的 TB 源码，
checker_ref 指向独立期望与实际比较的源码，均用 engineering/verification/tb.sv#L行号。
可用 Python 遍历清单配置用例和定位行号，不可仅依据清单统一增加计数。判据可复用，场景必须分别可达。
成功的 simulate 每配置每种子均在 HARNESS_DONE simulate 之前单独打印每个场景一次
HARNESS_SCENARIO <场景ID> <check_id> <正整数实际比较次数>，同时保留其他规定标记。
只在该场景前提成立、真正执行对应比较后累计。缺少触发、计数为零或比较不符均报错。
simulate 发现首个错误可打印 HARNESS_CHECK <required_checks 中有效的检查ID> FAIL 后
$fatal(1,"comparison failed"); 不在自检打印场景标记。组合回归先输出 HARNESS_RUN，
每次有效输入采样输出 HARNESS_STIMULUS，首个比较前就需有采样记录。
若有 feedback/verification-gap.json，逐项核对缺失场景和未检出故障，补足激励与判据。
禁止通过识别变异、改变期望、规避比较、硬编码日志或无条件报错来通过。
"""
    if item['id'] == '3.5.audit':
        return """
按 contracts/criteria.json、contracts/scenario-map.json 和 evidence/scenarios.json 核对每项触发与计数。
查验 contracts/mutants.json、feedback/probes.json 与 evidence/mutation.json 中的故障和检出原因。
检查变异是否真正破坏目标行为，空计数、无关故障或错误判据都要反馈。保留原有逐点审查与见证定位规则。
原文未要求、冻结清单未列且已有等效检查的额外组合属于建议，不能单独判为功能缺失。
"""
    return ''


def _read(block, state, name):
    return loads(a.Store(block).get(a.require_artifact(state, name)['sha256']))


def check_mapping(block, state, entries):
    store = a.Store(block)
    criteria = _read(block, state, CRITERIA)
    if ACC not in entries or MAPPING not in entries:
        raise a.HarnessError('Ready 必须交齐验收矩阵和场景映射')
    matrix = loads(store.get(entries[ACC]['sha256']))
    mapping = loads(store.get(entries[MAPPING]['sha256']))
    a.validate(mapping, a.read_json(collab_criteria.SCHEMA.with_name('scenario-map.schema.json')))
    checks = {r['id']: r['checks'] for r in matrix['requirements']}
    by_id = {r['id']: r['requirement_id'] for r in criteria['scenarios']}
    sources = {(r['requirement_id'], r['source_ref'].rsplit('#L', 1)[0]) for r in criteria['scenarios']}
    if sources != {(r['id'], 'sources/' + a.INPUTS[r['source']]) for r in matrix['requirements']}:
        raise a.HarnessError('冻结场景与验收矩阵的条款或原文来源不一致')
    if sorted(r['id'] for r in mapping['scenarios']) != sorted(by_id):
        raise a.HarnessError('每个冻结场景都要映射一次且只能一次')
    pinned = state['collab'].get('scenario_checks')
    if pinned and pinned != {r['id']: r['check_id'] for r in mapping['scenarios']}:
        raise a.HarnessError('首次 Ready 后不得更换场景对应检查，可更新源码行号')
    files = {}
    for row in mapping['scenarios']:
        if row['check_id'] not in checks[by_id[row['id']]]:
            raise a.HarnessError('场景未绑定本条款的有效检查 ' + row['id'])
        for field in ('stimulus_ref', 'checker_ref'):
            path, line = row[field].rsplit('#L', 1)
            if path not in entries:
                raise a.HarnessError('场景未指向本轮验证工程 ' + row[field])
            if path not in files:
                files[path] = store.get(entries[path]['sha256']).decode().splitlines()
            if int(line) > len(files[path]) or files[path][int(line)-1].strip().startswith(('//', '/*', '*')) \
                    or not files[path][int(line)-1].strip():
                raise a.HarnessError('场景缺少有效的激励或比较源码行 ' + row[field])
    return criteria, mapping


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
    from .stage23_collab import _redispatch
    ctx.artifact(REPAIR, a.canonical(feedback))
    history = ctx.state['collab']['assurance']
    limit = ctx.state['baseline']['configs']['workflow']['total_repair_limit']
    reason = '未见证全部冻结场景' if stage == 'scenarios' else '存在回归未检出的 RTL 变异'
    if sum(r['stage'] == stage and not r['passed'] for r in history) > limit:
        ctx.wait(item, reason + '，达到返修上限，核查后用 --route replan-both 继续。')
    else:
        ctx.decision_record(item, dict(action='repair', verdict='FAIL', reason=reason + '，返回双方复核'))
        _redispatch(ctx)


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
        if retries:
            ctx.wait(item, '重新出题后仍有无法编译的变异，请核对计划后用 --route retest。', 'execution')
        else:
            state['review_cycles']['invalid_mutation'] = 1
            ctx.invalidate(['3.mutants'])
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
