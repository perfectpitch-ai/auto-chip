"""Sandboxed Infinity planner and specialist submissions."""
from capabilities import artifacts as a
from capabilities.agents import agent_runner
from capabilities.infinity import PUBLIC
from engine import infinity
from . import read_artifact


def execute(ctx, item, remaining=1):
    finish_agent(ctx, item, agent_runner.execute_task(ctx, item))


def finish_agent(ctx, item, record):
    if item.get('outcome') != 'COMPLETE':
        raise a.HarnessError(record['packet']['notes'] or '专项工作尚未完成')
    report = read_artifact(ctx, item['outputs'][0])
    if item['role_type'] == 'infinity_planner':
        infinity.apply(ctx, item, report, record['sha256'])
        return
    else:
        stage = ctx.state['infinity']['stages'][-1]
        member = next(m for m in stage['members'] if m['task'] == item['id'] and m['attempt'] == item['attempt'])
        expert = stage['experts'][int(item['id'].rsplit('.w', 1)[-1]) - 1]
        member.update(risk=report['risk'], count=len(report['findings']))
        if expert['role'] in PUBLIC:
            member['summary'] = report['summary']
    ctx.complete(item, record['sha256'])


def on_error(ctx, item, reason):
    ctx.wait(item, reason, 'infinity')
