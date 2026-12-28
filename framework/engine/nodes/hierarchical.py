"""父级统一调度和计费，子模块各自保留工作流、检查点和验收记录。"""
import copy
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor

from capabilities.agents import agent_runner
from capabilities import artifacts as a
from capabilities.review import classic as review, issue_ballot
from capabilities.verification import hierarchy_plan, hierarchy_integration as integration
from capabilities.workflow_config import unit_problems
from . import ORIGINALS, task, collaboration as collab, planning, plan_checks, paired, assurance, repair

SPLIT = '2.split'
UNITS = '2.units'


def initial(default_flow='collab'):
    return dict(top='', default_flow=default_flow, units=[], routes=[], integration_requirements=[], scenarios=[], cursor=0)


def summary(state):
    return {k: state['hierarchy'][k] for k in ('top', 'default_flow', 'units', 'routes', 'integration_requirements', 'scenarios')}


def module_tasks():
    return [
        task(SPLIT, 'agent', 'planner', 'module_planner', ['1'],
             ORIGINALS[:3], [hierarchy_plan.PLAN],
             '按原始需求拆分同级独立模块，确定接口、条款归属和顶层黑盒场景。'),
        task(UNITS, 'decision', 'scheduler', '', [SPLIT], [hierarchy_plan.PLAN], [],
             '并行驱动各子模块的设计、验证、调试、回归和审查。全部通过后锁定模块。')]


def integrate(items):
    """为顶层组件添加分侧的集成权限，子线仍按原始合同运行。"""
    for task in items:
        key = task['id']
        if key in collab.AUTHORS:
            task['deps'] = [UNITS]
            task['purpose'] = ('按冻结的子模块接口编写顶层与连接逻辑。' if key == '3.1' else
                               '只依据原始合同和顶层外部行为构建黑盒集成验证与回归。')
        if key == '3.1':
            task['sources'] += [hierarchy_plan.PLAN, 'unit-rtl:*']
        if key == '3.2':
            task['sources'] += [integration.SCENARIOS, '?' + integration.TESTS]
            task['outputs'].append(integration.TESTS)
        if key in (collab.DEBUG, collab.AUDIT):
            task['sources'] += [hierarchy_plan.PLAN, integration.TESTS, 'unit-proofs:*']
            task['outputs'].append(integration.ROUTING)
        if key == '3.5':
            task['sources'].append('?' + integration.ROUTING)
    return items


def _split(ctx, item):
    result = agent_runner.execute_task(ctx, item)
    if item['outcome'] != 'COMPLETE':
        reason = result['packet']['notes'] or '拆分遇到阻塞'
        ctx.wait(item, reason, 'input' if reason.startswith('SPEC') else 'execution')
        return
    value = integration.plan(ctx.block, ctx.state)
    h = initial(ctx.program.subflow)
    h.update({k: value[k] for k in ('top', 'integration_requirements', 'scenarios')})
    workflow = ctx.state['baseline']['configs']['workflow']
    for unit in value['units']:
        flow = hierarchy_plan.selected_flow(unit, workflow, ctx.program.subflow)
        h['units'].append(dict(id=unit['id'], flow=flow, summary=unit['summary'], requirements=unit['requirements'],
                               status='PENDING', step='1', round=1, revision=1, run_id=None, agent_calls=0,
                               verdict=None, audit=None, issues=0))
    ctx.state['hierarchy'] = h
    ctx.artifact(integration.SCENARIOS, a.canonical(dict(top=h['top'], scenarios=h['scenarios'])), item)
    ctx.complete(item, result['sha256'])
    ctx.decision_record(item, dict(action='advance', verdict=None, reason='模块边界与顶层场景已固定'))


def unit_path(ctx, key):
    return a.safe_file(ctx.block, 'units/%s/e%d/%s' % (
        a.identifier(ctx.state['run_id']), ctx.state['epoch'], a.identifier(key)), must_exist=False)


def _open(ctx, row):
    from engine.controller import Controller
    return Controller(unit_path(ctx, row['id']), ctx.framework, ctx.agent_backend, ctx.eda_backend, owner=ctx.block)


def _create(ctx, child, plan, unit, flow):
    # 不复制 cli.yaml、会话或凭据。按父级审批的工具环境运行局部合同。
    project = copy.deepcopy(ctx.state['baseline']['configs']['project'])
    project.update(block_id=unit['id'], inputs={k: 'inputs/BlockSPEC.md' if k == 'spec' else None for k in a.INPUTS})
    if 'assurance' in project:
        project['assurance']['requirements'] = False  # 父级批准的行号只适用于原始 SPEC
    images = ctx.state['baseline'].get('input_images', {}).get('spec', {})
    project.pop('input_images', None)
    if images:
        project['input_images'] = {'spec': sorted(images)}
        for name, sha in images.items():
            a.Store(ctx.block).materialize(sha, a.safe_file(child.block, 'inputs/assets/'+name, must_exist=False))
    spec = hierarchy_plan.unit_spec(ctx.block, ctx.state, plan, unit)
    a.atomic_write(child.block/'inputs/BlockSPEC.md', spec)
    workflow = dict(ctx.state['baseline']['configs']['workflow'], flow=flow, paired_reviews=flow=='infinity')
    for field in ('sequence', 'handoffs', 'unit_flows'):
        workflow.pop(field, None)
    # foreach 中的旧自定义编排只适用于指定的默认流程。异构子线按自身合同编译。
    if flow == ctx.program.subflow:
        for field in ('handoffs', 'sequence'):
            option = getattr(ctx.program, 'child_' + field, None)
            if option is not None:
                workflow[field] = option
    for key, value in [('project', project), ('workflow', workflow)]:
        a.write_config(child.block/'config'/(key + '.yaml'), value)
    for name in ('agents', 'tools', 'retention'):
        rel = 'config/' + name + '.yaml'
        a.write_config(child.block/rel, a.read_config(a.safe_file(ctx.block, rel)))
    marker = dict(id=unit['id'], flow=flow, requirements=hierarchy_plan.unit_ids(unit),
                  witnesses=bool(ctx.state['baseline'].get('scope_sha')),
                  parent=ctx.state['run_id'], epoch=ctx.state['epoch'],
                  plan=a.digest(plan), revision=1)
    child.start(flow=flow, unit_context=marker)


def _reopen(ctx, child, revision, fixes):
    """原子线重新审批。经典流程重新对齐再投票，协作流程按原合同再次同步。"""
    state = child.state
    if state['status'] != 'COMPLETE' or state['acceptance']['acceptance_status'] != 'PASS':
        raise a.HarnessError('仅已通过的版本可以接收集成回派')
    child.check_versions()
    direct_patch = isinstance(fixes, dict) and 'patches' in fixes
    if direct_patch and child.workflow_id != 'collab':
        raise a.HarnessError('该子流程禁止集成直修，须回派原作者')
    if child.program.adaptive:
        collab.review_policy.check_new_round(child)
        state['unit_context']['advice_start'] = len(state['infinity']['stages'])
    state['unit_context']['revision'] = revision
    state.pop('acceptance', None)
    state['status'] = 'READY'
    if direct_patch:
        # 集成方已提交局部修复。保留原作者的提交并单独登记本次装配来源。
        child.invalidate([collab.SYNC])
        for patch in fixes['patches']:
            a.Store(child.block).put(a.Store(ctx.block).get(patch['sha256']))
        state['unit_context']['patch'] = fixes
    elif child.workflow_id == 'classic':
        from engine import plan_recovery
        plan_recovery.resume_route(child, 'replan-both', None, None)
        for side, key in planning.AUTHORS.items():
            author = state['tasks'][key]
            name = 'feedback/' + a.task_key(author) + '-revision.json'
            child.artifact(name, a.canonical(dict(source='integration', recipient=side, issues=fixes)))
            author['sources'].append(name)
            author.setdefault('plan_history', {})['last_feedback'] = state['artifacts'][name]['sha256']
    else:
        child.artifact('feedback/resolution.json', a.canonical(dict(source='integration', issues=fixes)))
        collab.redispatch(child)
    child.save('unit_reopened')


def _refresh(ctx, row, child):
    state = child.state
    calls = state['counters']['agent_calls']
    if calls < row['agent_calls']:
        raise a.HarnessError('子线调用计数回退')
    ctx.state['counters']['agent_calls'] += calls - row['agent_calls']
    if child.workflow_id == 'classic':
        result = state['tasks']['3.5']
        number = result['attempt']
        decision = _result_decision(state) if result['status'] == 'DONE' else None
        review = (dict(verdict='PASS', total=3, passed=decision['counts']['ready'], kind='result_review')
                  if decision else None)
    else:
        number = state['collab']['round']
        audits = state['collab']['audits']
        last = audits[-1] if audits and state['tasks'][collab.AUDIT]['status'] == 'DONE' else None
        review = (dict(verdict=last['verdict'], total=len(last['points']),
                       passed=sum(p['verdict']=='PASS' for p in last['points'])) if last else None)
    step = (state.get('wait') or {}).get('task_id') or next((t['id'] for t in child.ready()), '4')
    row.update(run_id=state['run_id'], agent_calls=calls, status=state['status'], step=step,
               round=number, verdict=(state.get('acceptance') or {}).get('acceptance_status'),
               issues=sum(not i['resolved'] for i in state['issues'].values()), audit=review)


def _prepare(ctx, row, plan, unit):
    """调用方持有父子两级写锁，覆盖 Base 的首次注册与检查点恢复。"""
    flow = hierarchy_plan.selected_flow(unit, ctx.state['baseline']['configs']['workflow'], ctx.program.subflow)
    if row['flow'] != flow or row['requirements'] != unit['requirements']:
        raise a.HarnessError('子线流程或条款与当前拆分版本不一致 ' + row['id'])
    child = _open(ctx, row)
    if not child.state:
        if row['run_id']:
            raise a.HarnessError('已登记的子线状态丢失 '+row['id'])
        child.block.chmod(0o700)
        _create(ctx, child, plan, unit, flow)
    state = child.state
    marker = state.get('unit_context', {})
    if (marker.get('parent') != ctx.state['run_id'] or marker.get('epoch') != ctx.state['epoch']
            or marker.get('id') != row['id'] or marker.get('plan') != a.digest(plan)
            or marker.get('requirements') != hierarchy_plan.unit_ids(unit)
            or marker.get('flow') != flow or child.workflow_id != flow
            or child.program.paired_reviews != (flow == 'infinity')
            or row['run_id'] not in (None, state['run_id'])):
        raise a.HarnessError('子线与当前拆分版本不一致 '+row['id'])
    if marker['revision'] != row['revision']:
        fixes = ctx.state['hierarchy'].get('repairs', {}).get(row['id'])
        if marker['revision'] + 1 != row['revision'] or not fixes:
            raise a.HarnessError('子线修订号错误')
        _reopen(ctx, child, row['revision'], fixes)
    _refresh(ctx, row, child)
    return child


def _result_decision(state):
    result = next((r for r in reversed(state['decisions']) if r['stage'] == '3.5'), None)
    if (not result or result['action'] != 'advance' or result['verdict'] != 'ready'
            or result.get('counts', {}).get('ready', 0) < 2):
        raise a.HarnessError('classic 子模块缺少本轮三席结果评审通过结论')
    return result


def _approval(child):
    """核对各流程原有的批准记录，跨线只传审查结论与证据摘要，不转发原票。"""
    state = child.state
    frozen = state['approved_snapshot']
    if not frozen or any(state['artifacts'].get(k) != v for k, v in frozen['artifacts'].items()):
        raise a.HarnessError('子线当前材料与已批准的快照不一致')
    locked = dict(state, artifacts=frozen['artifacts'])
    receipt = dict(flow=child.workflow_id, run_id=state['run_id'], snapshot=frozen['hash'],
                   revision=state['unit_context']['revision'], verdict='PASS')
    if child.workflow_id == 'classic':
        tasks = state['tasks']
        planning.preflight(child, tasks['3.1'])
        audit = tasks['2.6']
        final = plan_checks.read(child, audit)
        result = tasks['3.5']
        decision = _result_decision(state)
        if (final['action'] != 'approve' or result['status'] != 'DONE'
                or a.read_json(a.task_directory(child.block, state, audit)/'submission.json') != audit['record']
                or result['deps'] != ['3.5.r1', '3.5.r2', '3.5.r3']):
            raise a.HarnessError('classic 子模块终检或结果审批不完整')
        records = []
        for key in result['deps']:
            seat = tasks[key]
            if (seat['status'] != 'DONE' or seat.get('record') is None
                    or a.read_json(a.task_directory(child.block, state, seat)/'submission.json') != seat['record']):
                raise a.HarnessError('classic 子模块结果评审原票与提交不一致 ' + key)
            records.append(seat['record'])
        ready = sum(issue_ballot.eligible(r['packet']) and r['packet']['review']['verdict'] == 'ready'
                    for r in records)
        if (ready != decision['counts']['ready']
                or review.locked_snapshot(child, result, records) != decision['snapshot']):
            raise a.HarnessError('classic 子模块结果评审未绑定当前版本')
        receipt.update(plans={k: tasks[k]['approval'] for k in planning.GROUPS}, final=audit['frozen'],
                       result=dict(snapshot=decision['snapshot'], votes=plan_checks.freeze_votes(child, result),
                                   ready=ready))
    elif child.program.adaptive:
        for key in repair.AUTHORS:
            repair.verify(child, locked, key)
        receipt.update(paired={k: paired.require_pass(child, locked, k) for k in ('plan','exit')},
                       assurance=assurance.current(child, locked))
    return receipt


def _units(ctx, item, remaining):
    if item.get('resource_blocker'):
        raise a.HarnessError(item['resource_blocker'])
    h = ctx.state['hierarchy']
    plan = integration.plan(ctx.block, ctx.state)
    rows = h['units']
    if ([r['id'] for r in rows] != [u['id'] for u in plan['units']]
            or h['default_flow'] != ctx.program.subflow):
        raise a.HarnessError('子线列表与已批准的拆分不一致')
    if ctx.agent_backend is None:
        for flow in sorted({r['flow'] for r in rows} - {'collab'}):
            errors = unit_problems(ctx.state['baseline']['configs'], flow)
            if errors:
                names = '、'.join(r['id'] for r in rows if r['flow'] == flow)
                raise a.HarnessError(names + ' 的 ' + flow + ' 子流程配置不完整，' + '，'.join(errors))
    # Infinity 的 next_batch 可生成新的规划任务并保存检查点，预调度和执行共享同一把写锁。
    with ExitStack() as locks:
        for row in rows:
            locks.enter_context(a.lock(unit_path(ctx, row['id'])))
        children = [_prepare(ctx, row, plan, unit) for row, unit in zip(rows, plan['units'])]
        return _wave(ctx, item, remaining, children)


def _wave(ctx, item, remaining, children):
    h = ctx.state['hierarchy']
    cfg = ctx.state['baseline']['configs']
    rows = h['units']
    slots = min(remaining, cfg['workflow'].get('max_parallel_agents', 1))
    budget = (cfg['project']['max_agent_calls'] or 0) - ctx.state['counters']['agent_calls']
    scheduled = []
    # 每条线每波只推进一个就绪组，统一限制并发、总步数和调用预算。
    for offset in range(len(rows)):
        i = (h['cursor']+offset) % len(rows)
        child = children[i]
        if child.state['status'] != 'READY' and child.state['status'] != 'RUNNING':
            continue
        ready = child.next_batch(slots)
        if not ready:
            raise a.HarnessError('子线无可执行任务 '+rows[i]['id'])
        count = 0
        for task in ready:
            if task['kind'] in ('agent','review') and task.get('charged_attempt') != task['attempt']:
                if budget <= 0:
                    break
                budget -= 1
            count += 1
        if count:
            scheduled.append((i, count))
            slots -= count
        if not slots:
            break
    if scheduled:
        h['cursor'] = (scheduled[-1][0]+1) % len(rows)
        ctx.save('unit_wave_started')
        with ThreadPoolExecutor(max_workers=len(scheduled), thread_name_prefix='unit') as pool:
            jobs = [pool.submit(children[i].run, max_steps=n) for i, n in scheduled]
            for job in jobs:
                job.result()
        for i, _ in scheduled:
            _refresh(ctx, rows[i], children[i])
    blocked = [r for r in rows if r['status'] in ('PAUSED','NEEDS_HUMAN')
               or (r['status']=='COMPLETE' and r['verdict']!='PASS')]
    if all(r['verdict']=='PASS' and r['status']=='COMPLETE' for r in rows):
        for row, child in zip(rows, children):
            ctx.artifact('modules/' + row['id'] + '/approval.json', a.canonical(_approval(child)), item)
        integration.export(ctx, item, children)
        h.pop('repairs', None)
        ctx.complete(item)
        ctx.decision_record(item, dict(action='advance', verdict=None, reason='全部子线审查及验收通过，进入黑盒集成'))
    elif not scheduled:
        if blocked:
            reasons = []
            for row, child in zip(rows, children):
                if row in blocked:
                    detail = (child.state.get('wait') or {}).get('reason') or row['status']
                    reasons.append(row['id']+' '+str(detail))
            guidance = ('存在未通过交付的子线，须修正基线后重新拆分。' if any(
                row['status']=='COMPLETE' for row in blocked) else '子线等待处理，使用 resume --unit 指定模块。')
            ctx.wait(item, guidance+' / '.join(reasons), 'execution')
        else:
            ctx.wait(item, '父 Block 的 Agent 调用预算已用完', 'execution')
    return max(1, sum(n for _, n in scheduled))


def execute(ctx, item, remaining):
    if item['id'] == SPLIT:
        _split(ctx, item)
        return 1
    return _units(ctx, item, remaining)


def on_error(ctx, item, reason):
    ctx.wait(item, reason, 'execution')


def resume_unit(ctx, key, resolution, retry, route, issue_id, extra, changed, feedback):
    if (ctx.flow != 'hierarchical' or (ctx.state.get('wait') or {}).get('task_id') != UNITS
            or not resolution or changed or feedback):
        raise a.HarnessError('仅在子线等待时使用 --unit 和 --resolution，基线变化请从父级重新确认')
    ctx.check_versions()
    row = next((r for r in ctx.state['hierarchy']['units'] if r['id'] == key), None)
    if not row or row['status'] not in ('NEEDS_HUMAN', 'PAUSED'):
        raise a.HarnessError('该子线未等待恢复')
    plan = integration.plan(ctx.block, ctx.state)
    unit = next((u for u in plan['units'] if u['id'] == key), None)
    if unit is None:
        raise a.HarnessError('未登记的子模块 ' + key)
    with a.lock(unit_path(ctx, key)):
        child = _prepare(ctx, row, plan, unit)
        child.resume(resolution, retry=retry, route=route, issue_id=issue_id, extra_repairs=extra)
        _refresh(ctx, row, child)
    ctx.state['tasks'][UNITS]['status'] = 'RUNNING'
    ctx.state.update(status='READY', wait=None)
    ctx.save('unit_resumed:'+key)
    return ctx.summary()
