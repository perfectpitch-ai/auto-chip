"""检查输入并保留补充原文的人工处理入口。"""
from capabilities import artifacts as a, agent_runner

from . import ORIGINALS, task


def definitions():
    return [task('1', 'agent', 'input-check', 'input_check', [], ORIGINALS,
                 ['docs/共同输入基线.md', 'docs/输入问题清单.md'],
                 'SPEC 必须提供；检查实际启用的输入、版本、引用与必要信息。未提供可选文档不阻塞；缺失关键行为或验收依据须由人工回补已提供原文（可补入 SPEC）。')]


def execute(ctx, item, remaining=1):
    record = agent_runner.execute_task(ctx, item)
    if item['outcome'] != 'COMPLETE':
        ctx.wait(item, item.get('error') or record['packet']['notes'] or '输入检查阻塞', 'input')
        return
    from capabilities.scope import KEY
    pinned=ctx.state['baseline'].get('scope_sha')
    if pinned:
        ctx.artifact(KEY,a.Store(ctx.block).get(pinned),item)
    ctx.complete(item, record['sha256'])
    ctx.decision_record(item, {'action':'advance', 'verdict':None, 'reason':'输入检查完成，分别进入设计与验证方案'})


def on_error(ctx, item, reason):
    ctx.wait(item, reason, 'input' if '输入' in reason else 'execution')
