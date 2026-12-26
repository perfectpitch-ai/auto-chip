"""人工指定返修时，保留本侧仍未结案的定位和条款。不给作者原票或自由文本。"""
from capabilities import artifacts as a
from capabilities.review import classic as review
from engine.nodes import planning as plan, verification as verify


def collect_pending(ctx, roots):
    pending = {}
    for group, side in plan.GROUPS.items():
        owner = plan.AUTHORS[side]
        if owner not in roots:
            continue
        allowed = a.allowed_sources(ctx.state,ctx.state['tasks'][group+'.r1'])
        for key, issue in ctx.state['issues'].items():
            if issue.get('group')!=group or issue['resolved']:
                continue
            reason = review.stop_reason(issue)
            if reason:
                raise a.HarnessError(key+' '+reason)
            target = issue['target']
            feedback = review.controlled(ctx.block,ctx.state,target['feedback'],key,side)
            loc = target.get('location')
            if loc and loc['path'] in allowed:
                feedback['location'] = loc
            pending.setdefault(owner,[]).append(feedback)
    return pending


def attach_pending(ctx, pending):
    for owner, entries in pending.items():
        task=ctx.state['tasks'][owner]
        if task['status']!='PENDING' or any(x.startswith('feedback/') for x in task['sources']):
            raise a.HarnessError('人工返修须在新作者尝试派发前附加问题')
        name='feedback/'+a.task_key(task)+'-revision.json'
        ctx.artifact(name,a.canonical(dict(recipient=entries[0]['recipient'],issues=entries)))
        task['sources'].append(name)
        task['issue_ids']=[e['issue_id'] for e in entries]
        task['purpose']+=(' 人工要求按原文逐项复核 feedback 中尚未关闭的疑点，按需修订。'
                          '疑点不代表已形成多数；若原文已明确范围，按该范围处理，'
                          '保留尚未确定的外部条件，禁止新增约定。涉及共享行为须在对齐时同步修正。')


def resume_route(ctx, route, issue_id, feedback):
    """恢复方案与定稿流程，先核对返修范围，再失效相关任务。"""
    tasks = ctx.state['tasks']
    wait = ctx.state.get('wait') or {}
    if route in ('repair-design', 'repair-verification'):
        if not wait.get('task_id', '').startswith('3.5'):
            raise a.HarnessError('指定修复方仅用于结果评审等待点')
        return verify.schedule_repair(ctx, route.split('-', 1)[1], feedback, issue_id)
    routes = {'replan-design': ['2.1'], 'replan-verification': ['2.2'],
              'replan-both': list(plan.AUTHORS.values()), 'replan-interface': ['2.3.request'], 'retest': ['3.3']}
    if route not in routes:
        raise a.HarnessError('不允许绕过评审或直接路由至交付')
    if route == 'retest' and '3.5.check' in tasks and any(
            tasks[k].get('outcome') != 'COMPLETE' for k in ctx.program.loop_heads):
        raise a.HarnessError('双方尚未提交完整定稿，不能用首版工程重跑验证')
    roots = routes[route]
    if any(tasks[k]['status'] == 'WAITING' and k not in roots for k in plan.AUTHORS.values()):
        raise a.HarnessError('返修范围必须覆盖尚未交稿的作者')
    pending = collect_pending(ctx, roots) if '2.6' in tasks else {}
    ctx.invalidate(roots)
    attach_pending(ctx, pending)
    for group, side in plan.GROUPS.items():
        if group in tasks and plan.AUTHORS[side] in roots:
            tasks[group].pop('approval', None)
    if wait.get('category') == 'spec':
        for key in roots:
            tasks[key]['purpose'] += ' 用户决定维持已确认的原始要求，请据此修订并禁用未经批准的新增行为。'
    return True
