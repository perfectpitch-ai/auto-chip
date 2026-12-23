"""人工指定返修时，保留本侧仍未结案的定位和条款。不给作者原票或自由文本。"""
from core import artifacts as a, review


def collect_pending(ctx, roots):
    from stages import stage2_plan as plan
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
