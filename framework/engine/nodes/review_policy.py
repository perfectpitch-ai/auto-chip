"""Shared review budget for standalone Collab and all Infinity runs."""
from capabilities import artifacts as a


def limit(ctx):
    return ctx.state['baseline']['configs']['workflow'].get('max_review_rounds', 3)


def rounds(data):
    if 'review_rounds' in data:
        return data['review_rounds']
    # A checkpoint from before the shared counter only has per-gate history.
    return [dict(round=n) for n in sorted({row['round'] for key in ('reviews', 'audits')
                                           for row in data.get(key, [])})]


def _limited(ctx):
    return ctx.flow == 'collab' and (not ctx.owner or ctx.program.adaptive)


def exhausted(ctx, new_limit=3):
    return (_limited(ctx)
            and len(rounds(ctx.state['collab'])) >= min(limit(ctx), new_limit))


def check_new_round(ctx, new_limit=3):
    if exhausted(ctx, new_limit):
        raise a.HarnessError('评审轮次已达上限，不能在本次运行再次派发。请先核对必修问题。')


def begin(ctx, seat):
    """A discussion, a retry on the same revision and later gates add no rounds."""
    if not _limited(ctx):
        return
    data = ctx.state['collab']
    history = rounds(data)
    if history and history[-1]['round'] == data['round'] and history[-1].get('epoch', 0) == ctx.state['epoch']:
        return
    check_new_round(ctx)
    history.append(dict(round=data['round'], epoch=ctx.state['epoch'], attempt=seat['attempt']))
    data['review_rounds'] = history


def stop(ctx, item, gate, findings):
    """Persist the owner notice before any repair, invalidation or further calls."""
    if not exhausted(ctx):
        return False
    number = len(rounds(ctx.state['collab']))
    reason = f'第 {number}/{limit(ctx)} 轮评审，{gate}仍有必修问题。已停止自动返修和评审，请查看人工介入说明。'
    ctx.decision_record(item, dict(action='human', verdict='FAIL', reason=reason))
    ctx.wait(item, reason, 'review_limit', review_findings=findings)
    return True
