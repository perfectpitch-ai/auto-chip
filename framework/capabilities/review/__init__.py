"""Shared issue progress and per-issue repair budgets for all profiles."""


def evaluate_progress(issue, gate):
    """只观察该问题目标；其他覆盖率上升不算进展。"""
    if not issue.get('awaiting_evaluation'):
        return
    before=issue['last_measures']; after=gate['measures']
    keys=issue['check_ids']
    improved=any(after.get(k,-1)>before.get(k,-1) for k in keys)
    issue['stagnant']=0 if improved else issue['stagnant']+1
    issue['awaiting_evaluation']=False
    issue['history'].append({'repair':issue['repairs'],'progress':improved,
                             'before':{k:before.get(k,-1) for k in keys},
                             'after':{k:after.get(k,-1) for k in keys}})


def stop_reason(issue):
    total=issue.get('total_limit',3);stagnant=issue.get('stagnant_limit',2)
    if issue['repairs']>=total:
        return '同一问题累计 %d 轮修复仍未解决' % total
    if issue['stagnant']>=stagnant:
        return '同一问题连续 %d 轮修复无新证据或明确进展' % stagnant
    return None
