"""Evidence-driven planning between protected Collab operations.

Only the scheduler constructs a task, a role grant or a dependency. A planner
selects one currently legal action or commissions new independent investigations.
A stage records occurrences, so resetting a reusable Collab task does not erase it.
"""
from copy import deepcopy

from capabilities import artifacts as a
from capabilities.infinity import PUBLIC, PRIVATE, POLICY, TERMINAL, path, lint_required, vcs_build
from .nodes import ORIGINALS, task, collaboration, review_policy, read_artifact
from .nodes.planning import ACC, DP, VP


# Each action starts at a ready task. Longer actions can cross a checkpoint only
# if the ordinary handler unlocked its successor. Any return ends the action.
ROUTES = {
    'criteria': ('冻结验收场景', ['2.criteria']),
    'rtl': ('派设计作者完成方案与 RTL', ['3.1']),
    'verification': ('派验证作者完成方案、验收矩阵与 TB', ['3.2']),
    'coauthor': ('两位作者协作，可并行', ['3.1', '3.2']),
    'sync': ('核对双方承诺并锁定本轮工程', ['3.sync']),
    'submit': ('同步、锁定并独立评审方案', ['3.sync', '3.plan.gpt', '3.plan']),
    'plan_review': ('独立评审方案与工程', ['3.plan.gpt', '3.plan']),
    'plan_result': ('核对方案评审报告', ['3.plan']),
    'build': ('构建并检查验证环境', ['3.3']),
    'verify': ('构建、自检、回归和覆盖率实测', ['3.3', '3.4']),
    'regression': ('按配置和种子回归并实测覆盖率', ['3.4']),
    'challenge': ('生成并隔离运行变异测试', ['3.mutants', '3.mutation']),
    'mutation': ('执行已审定的变异测试', ['3.mutation']),
    'diagnose': ('定位失败并按证据裁决返修', ['3.5.debug', '3.5']),
    'audit': ('独立审计全部功能点并裁决', ['3.5.audit', '3.5']),
    'resolve': ('复算门槛、确定补跑或返修范围', ['3.5']),
    'release': ('独立出口评审、冻结并复核交付', ['3.exit.gpt', '3.exit', '4']),
    'exit_result': ('核对出口评审并复核交付', ['3.exit', '4']),
}
REVISION = '正式同步前重新召集作者修改，说明新证据和修改原因'
CONSULT = '新增一次独立专项分析，可同时委托多位专家，完成后再规划'
EXPERTS = {
    'interface': '接口、握手、时序约束',
    'architecture': '微架构、状态机与取舍',
    'test_strategy': '边界案例、验证方法与覆盖策略',
    'risk': '需求歧义、异常路径与可测性',
    'analysis': '按原文自定专题与交付目标',
    'rtl_review': '仅审阅已有设计，正文仅设计侧可见',
    'tb_review': '仅审阅已有验证工程，正文仅验证侧可见',
}
PREFIX = '2.inf.'


def _member(state, key):
    item = state['tasks'][key]
    return dict(task=key, attempt=item['attempt'], status=item['status'])


def _new(ctx, action, title, reason, goal):
    state = ctx.state
    history = state['infinity']['stages']
    stage = dict(id='e%d.s%03d' % (state['epoch'], len(history) + 1), epoch=state['epoch'],
                 at=a.now(), round=state['collab']['round'], status='PENDING', action=action,
                 title=title, reason=reason, goal=goal,
                 experts=[], outlook=[], members=[])
    history.append(stage)
    return stage


def initialize(ctx):
    state = ctx.state
    history = state.setdefault('infinity', dict(version=1, stages=[]))['stages']
    if history:
        cancel(history[-1])
    first = _new(ctx, 'input', '固定原始输入', '先保存本次任务的依据', '核对原始文件、版本和批准范围')
    first['round'] = 1
    first['members'].append(_member(state, '1'))


def planner_key(stage):
    return PREFIX + stage['id'] + '.plan'


def _definitions(stage):
    """Rebuild the only possible grants from registered scopes, never task payloads."""
    if stage['action'] in ('input', 'delivery'):
        return
    planner = planner_key(stage)
    request = path(stage, 'request')
    plan = path(stage, 'plan')
    yield task(planner, 'agent', 'planner-' + stage['id'], 'infinity_planner',
               ['1'], ORIGINALS[:3] + [request], [plan], '读当前证据，为下一段工作选行动、命名、说明原因和目标。')
    for i, expert in enumerate(stage['experts'], 1):
        role = expert['role']
        sources = ORIGINALS[:3] + [request, plan]
        if role == 'rtl_review':
            sources += ['engineering/design:*', '?' + DP]
        elif role == 'tb_review':
            sources += [ORIGINALS[3], 'engineering/verification:*', '?' + VP, '?' + ACC,
                        '?contracts/criteria.json', '?contracts/scenario-map.json']
        elif role not in PUBLIC:
            raise a.HarnessError('未注册的 Infinity 专家')
        yield task(PREFIX + stage['id'] + '.w' + str(i), 'agent', 'expert-' + stage['id'] + '-' + str(i),
                   'infinity_expert', [planner], sources, [path(stage, 'note' + str(i))],
                   EXPERTS[role] + '。' + expert['title'] + '。' + expert['objective'])


def _register(program, stage, state=None):
    from .nodes import adaptive
    for definition in _definitions(stage):
        key = definition['id']
        if key in program.tasks:
            if definition != program.tasks[key]:
                raise a.HarnessError('Infinity 不能覆盖已有任务')
            continue
        program.tasks[key] = definition
        program.groups[key] = 'infinity'
        program.handlers[key] = adaptive
        program.limits['infinity'] = 6
        if state is not None:
            state['tasks'][key] = deepcopy(definition)


def _check_plan(state, stage, store):
    """Recreate grants only for the exact proposal the controller accepted."""
    if stage['action'] in ('input', 'delivery', 'planning'):
        if stage.get('experts'):
            raise a.HarnessError('未经规划不能委托专家')
        return
    planner = state['tasks'].get(planner_key(stage), {})
    name = path(stage, 'plan')
    entry = a.require_artifact(state, name)
    record = planner.get('record') or {}
    if (planner.get('status') != 'DONE' or entry.get('task_id') != planner_key(stage)
            or entry.get('attempt') != planner.get('attempt')
            or planner.get('output_map', {}).get(name) != entry
            or record.get('artifacts', {}).get(name) != entry
            or record.get('sha256') != planner.get('submission_hash')):
        raise a.HarnessError('Infinity 规划席位或正式提交已变化')
    from contracts import loads
    proposal = loads(store.get(entry['sha256']))
    if proposal != {k: stage.get(k) for k in ('action', 'title', 'reason', 'goal', 'experts', 'outlook')}:
        raise a.HarnessError('Infinity 阶段与已锁定提案不一致')


def restore(program, state, block):
    """Restore dispatch contracts before authorization, including Base restarts."""
    if not program.adaptive:
        return
    data = state.get('infinity', {})
    if data.get('version') != 1 or not data.get('stages'):
        raise a.HarnessError('Infinity 缺少阶段历史')
    store = a.Store(block)
    for n, stage in enumerate(data['stages'], 1):
        if stage.get('id') != 'e%d.s%03d' % (stage['epoch'], n):
            raise a.HarnessError('Infinity 阶段标识与顺序不符')
        if stage['epoch'] != state['epoch']:
            continue
        _check_plan(state, stage, store)
        _register(program, stage)
        for expected in _definitions(stage):
            actual = state['tasks'].get(expected['id'], {})
            if any(expected[k] != actual.get(k) for k in (
                    'id', 'kind', 'role_type', 'role_base', 'deps', 'sources', 'outputs', 'purpose')):
                raise a.HarnessError('Infinity 动态任务授权与规划不一致')


def _choices(ctx):
    ready = {item['id'] for item in ctx.ready() if not item['id'].startswith(PREFIX)}
    choices = {key: name for key, (name, ids) in ROUTES.items() if ids[0] in ready
               and (key != 'coauthor' or '3.2' in ready)}
    if ('3.sync' in ready and not ctx.state['collab'].get('active_batch')
            and not review_policy.exhausted(ctx)):
        choices['revise'] = REVISION
    if choices:
        choices['consult'] = CONSULT
    return choices


def _fingerprint(state):
    frontier = {key: (t['status'], t['attempt'], t.get('submission_hash'))
                for key, t in state['tasks'].items() if not key.startswith(PREFIX)}
    return a.digest(dict(baseline=state['baseline']['hash'], epoch=state['epoch'], tasks=frontier,
                         extra=state.get('additional_seeds', {})))


def _experts(state):
    granted = {k: EXPERTS[k] for k in PUBLIC}
    for role, owner in PRIVATE.items():
        prefix = 'engineering/' + collaboration.AUTHORS[owner] + '/'
        if any(name.startswith(prefix) for name in state['artifacts']):
            granted[role] = EXPERTS[role]
    return granted


def _request(ctx, stage, actions):
    """Shared view. Never pass private expert text, reviewer files or raw logs."""
    state = ctx.state
    history = []
    for prev in state['infinity']['stages'][:-1]:
        if prev['epoch'] != state['epoch']:
            continue
        row = {k: prev[k] for k in ('id', 'round', 'action', 'title', 'status', 'goal')}
        row['results'] = [{k: m[k] for k in ('task', 'status', 'outcome', 'risk', 'count', 'summary')
                           if k in m} for m in prev['members']]
        if 'evidence' in prev:
            row['evidence'] = prev['evidence']
        history.append(row)
    cfg = state['baseline']['configs']
    remaining = (cfg['project']['max_agent_calls'] or 0) - state['counters']['agent_calls'] - 1
    data = state['collab']
    tools = cfg['tools']['tools']
    gates = dict(build=True, vcs_build=vcs_build(tools), check_lint=lint_required(tools),
                 coverage=dict(code=100, functional=100, basis='each_configuration_and_seed'),
                 independent_reviews=['plan', 'audit', 'exit'], unresolved_issues=0)
    addition = state.get('seed_extension')
    return dict(stage=stage['id'], policy=POLICY, actions=actions, experts=_experts(state),
                gates=gates, extra_seeds_pending=len(addition['seeds']) if addition else 0,
                remaining_calls=max(0, remaining), parallel_limit=cfg['workflow'].get('max_parallel_agents', 1),
                round=data['round'], reviews_used=len(review_policy.rounds(data)), review_limit=review_policy.limit(ctx),
                open_issues=sum(not i['resolved'] for i in state['issues'].values()),
                history=history, fingerprint=_fingerprint(state))


def _plan(ctx):
    state = ctx.state
    if state['tasks']['3.exit']['status'] == 'DONE' and state.get('approved_snapshot'):
        stage = _new(ctx, 'delivery', '核对冻结交付', '出口评审通过', '复核同一版本的证据')
        stage['members'].append(_member(state, '4'))
        return stage
    actions = _choices(ctx)
    if not actions:
        return None
    stage = _new(ctx, 'planning', '规划下一步', '读取当前证据和可执行工作', '决定下一步目标与分工')
    request = _request(ctx, stage, actions)
    ctx.artifact(path(stage, 'request'), a.canonical(request))
    _register(ctx.program, stage, state)
    stage['members'].append(_member(state, planner_key(stage)))
    ctx.save('infinity_planning:' + planner_key(stage))
    return stage


def apply(ctx, item, plan, submission_hash):
    state = ctx.state
    stage = state['infinity']['stages'][-1]
    request = read_artifact(ctx, path(stage, 'request'))
    action = plan['action']
    if (item['id'] != planner_key(stage) or stage['action'] != 'planning'
            or request['fingerprint'] != _fingerprint(state) or action not in _choices(ctx)
            or any(e['role'] not in _experts(state) for e in plan['experts'])):
        raise a.HarnessError('Infinity 提案已过期或当前依赖不允许该动作')
    # Invalidation rebuilds the artifact view from completed tasks. Keep the
    # accepted plan when the planner requests another pass by both authors.
    ctx.complete(item, submission_hash)
    if action == 'revise':
        collaboration.redispatch(ctx, origin='infinity')
    stage.update(plan)
    stage['round'] = state['collab']['round']
    stage['planned_at'] = a.now()
    _register(ctx.program, stage, state)
    if action == 'consult':
        ids = [t['id'] for t in _definitions(stage) if t['role_type'] == 'infinity_expert']
    elif action == 'revise':
        ids = ctx.program.nodes['authors']
    else:
        ids = ROUTES[action][1]
    stage['members'].extend(_member(state, key) for key in ids)
    ctx.decision_record(item, dict(action='plan', verdict=None, reason=plan['title'] + ' · ' + plan['reason']))


def next_batch(ctx, remaining):
    """Select only from this frontier. YAML dependency checks still run for every task."""
    stage = ctx.state['infinity']['stages'][-1]
    if stage['status'] in TERMINAL:
        stage = _plan(ctx)
    if not stage:
        return []
    ready = {t['id']: t for t in ctx.ready()}
    selected = [ready[m['task']] for m in stage['members']
                if m['task'] in ready and ready[m['task']]['attempt'] == m['attempt']]
    limit = ctx.state['baseline']['configs']['workflow'].get('max_parallel_agents', 1)
    return ctx.program.batch(selected, min(remaining, limit))


def _evidence(ctx, stage):
    """Small numerical receipts for planning and replay, even after invalidation."""
    state = ctx.state
    data = dict()
    ids = {m['task'] for m in stage['members'] if m.get('start')}
    if '3.3' in ids or '3.4' in ids:
        for key, tool in (('3.3', 'build'), ('3.4', 'check_lint')):
            if key not in ids:
                continue
            result = state['tasks'][key].get('result') or {}
            for row in result.get('reports', []):
                if row['tool'] == tool:
                    data[tool] = row['result']['status']
        if data.get('build') == 'PASS' and collaboration.GATE not in state['artifacts']:
            # A split build can be shown before regression. Verify its raw
            # evidence now as well as at the ordinary, combined release gate.
            from capabilities.eda import execution_matrix, eda_runner
            try:
                spec = read_artifact(ctx, ACC)
                rows = state['tasks']['3.3']['result']['reports']
                build, = [r for r in rows if r['tool'] == 'build']
                execution_matrix.check_binding('3.3', build, None, spec,
                                               eda_runner.source_fingerprint(state), state, a.Store(ctx.block))
            except (a.HarnessError, OSError, ValueError, KeyError, TypeError, AttributeError):
                data['build'] = 'INFRA_ERROR'
        if collaboration.GATE in state['artifacts']:
            try:
                gate = read_artifact(ctx, collaboration.GATE)
                data.update(gate='PASS' if gate['passed'] else 'FAIL', failures=len(gate['failures']))
                invalid = {e['tool'] for e in gate['execution_errors']
                           if e['kind'] in ('INVALID_EVIDENCE', 'INSUFFICIENT_EVIDENCE', 'NOT_RUN')}
                for tool in ('build', 'check_lint'):
                    if tool in invalid or 'runner' in invalid and tool in data:
                        data[tool] = 'INFRA_ERROR'
                for kind in ('code', 'functional'):
                    rows = [p for p in gate['coverage_results'] if p['kind'] == kind]
                    values = [p['actual'] for p in rows]
                    if values:
                        data[kind] = (None if None in values or invalid & {'coverage', 'runner'} else min(values))
                        data['declared_' + kind] = sorted({p.get('declared_threshold', p['threshold']) for p in rows})
                if gate['matrix_results']:
                    data['pairs'] = len(gate['matrix_results'])
            except (a.HarnessError, OSError, ValueError, KeyError, TypeError):
                # Never let an unreadable summary break a human hold or display a pass.
                data = dict(gate='FAIL', failures=1, code=None, functional=None)
        if '3.4' in ids:
            checks = [r for r in state['collab'].get('assurance', [])
                      if r['stage'] == 'scenarios' and r['round'] == stage['round']]
            if checks:
                data['scenarios'] = 'PASS' if checks[-1]['passed'] else 'FAIL'
    if '3.mutation' in ids:
        rows = (state['tasks']['3.mutation'].get('result') or {}).get('results', [])
        if rows:
            data.update(killed=sum(r['status'] == 'KILLED' for r in rows), mutants=len(rows))
    if '4' in ids and state.get('acceptance'):
        data['acceptance'] = state['acceptance']['acceptance_status']
    if data:
        stage['evidence'] = data


def cancel(stage, status='CANCELLED'):
    if stage['status'] in TERMINAL:
        return
    stage.update(status=status, end=a.now())
    for m in stage['members']:
        if m['status'] not in ('DONE', 'SKIPPED', 'BLOCKED'):
            m.update(status=status if m.get('start') else 'CANCELLED', end=stage['end'])


def capture(ctx, event):
    """Called at a checkpoint, never on a worker. Seal each occurrence once."""
    state = ctx.state
    stage = state['infinity']['stages'][-1]
    if stage['status'] in TERMINAL:
        return
    at = state['events'][-1]['at']
    for m in list(stage['members']):
        if m['status'] in ('DONE', 'SKIPPED', 'BLOCKED'):
            continue
        item = state['tasks'][m['task']]
        if item['attempt'] != m['attempt']:
            if event == 'resumed' and m['status'] == 'WAITING' and not state['events'][-2].get('route'):
                m.update(status='BLOCKED', end=at)
                stage['members'].insert(stage['members'].index(m)+1, _member(state, m['task']))
                continue
            if event == 'resumed' and m['status'] == 'PENDING' and not m.get('start'):
                m.update(_member(state, m['task']))
                continue
            cancel(stage, 'RETURNED')
            return
        status = item['status']
        m['status'] = status
        if status == 'RUNNING':
            m.setdefault('start', at)
        if status in ('DONE', 'SKIPPED'):
            m['end'] = at
            result = item.get('verdict') or item.get('outcome')
            if result:
                m['outcome'] = result
    if event.startswith('task_boundary:'):
        _evidence(ctx, stage)
    if state.get('wait'):
        stage['status'] = 'WAITING'
    elif all(m['status'] in ('DONE', 'SKIPPED', 'BLOCKED') for m in stage['members']):
        receipt = stage.get('evidence', {})
        failed = (receipt.get('gate') == 'FAIL' or receipt.get('scenarios') == 'FAIL'
                  or receipt.get('acceptance') == 'FAIL' or receipt.get('build') == 'INFRA_ERROR'
                  or any(m.get('outcome') in ('FAIL', 'INFRA_ERROR') for m in stage['members']))
        stage.update(status='FAILED' if failed else 'DONE', end=at)
    else:
        stage['status'] = 'RUNNING' if any(m.get('start') for m in stage['members']) else 'PENDING'


def before_reset(ctx, affected, retry):
    """Record the failed evidence before the normal repair closure clears it."""
    stage = ctx.state['infinity']['stages'][-1]
    if '1' in affected:
        cancel(stage)
        return
    if stage['status'] in TERMINAL:
        return
    if (retry and any(m['status'] == 'WAITING' and m['task'] in affected for m in stage['members'])
            and not any(m['task'] in affected and m['status'] == 'DONE' for m in stage['members'])
            and (ctx.state.get('wait') or {}).get('category') != 'handoff'):
        return
    if any(m['task'] in affected for m in stage['members']):
        _evidence(ctx, stage)
        cancel(stage, 'RETURNED')


def phases(state):
    return [dict(id=s['id'], name=s['title'], status=s['status'],
                 tasks=list(dict.fromkeys(m['task'] for m in s['members'])))
            for s in state['infinity']['stages'] if s['epoch'] == state['epoch']]
