"""方案评审的跨侧只读角色。结论绑定本轮材料，作者只接收分侧白名单定位。"""
import json

from capabilities import artifacts as a
from capabilities.review import plan_checks as plan, classic as review
from capabilities.review.plan_checks import (JUDGE, AUDIT, OUTPUTS, ALIGNMENT, APPROVALS, alignment_issues,
                                      check_alignment, check_alignment_feedback, validate)
from . import ORIGINALS, task


def definitions():
    inputs = ORIGINALS + [plan.DP, plan.VP, plan.REQ, plan.OBS, plan.ACC, plan.ACK, ALIGNMENT,
                          '?' + plan.DI, '?' + plan.VI, '?' + plan.II]
    return [
        task(JUDGE, 'agent', 'plan-judge', 'plan_judge', ['2.3.confirm'],
             inputs + [APPROVALS],
             [OUTPUTS[JUDGE]],
             '独立判断是否仍需修订。无需修改时确定评审范围，涉及 SPEC 变更或歧义则交用户。'),
        task(AUDIT, 'agent', 'plan-auditor', 'plan_auditor', ['2.4', '2.5'],
             inputs, [OUTPUTS[AUDIT]],
             '对照完整冻结输入逐条核对两份终稿、功能、接口和验收矩阵，列全偏差。')
    ]


def freeze_votes(ctx, item):
    """裁决已核对本轮材料。逐席保留原票的尝试号和完整记录摘要，含模型回执。"""
    tasks = ctx.state['tasks']
    return {key: dict(attempt=tasks[key]['attempt'], digest=a.digest(tasks[key]['record']))
            for key in item['deps']}


def verify_votes(ctx, group):
    """复用后原席位已失效。按通过时各席位的尝试号核对两份锁票和内容对象。"""
    state = ctx.state
    decision = state['tasks'][group]
    votes = decision.get('approval', {}).get('votes', {})
    expected = {group + '.r' + str(i) for i in range(1, 4)}
    if not isinstance(votes, dict) or set(votes) != expected or set(decision['deps']) != expected:
        raise a.HarnessError('缺少完整的三席锁票依据: ' + group)
    for key, vote in votes.items():
        seat = state['tasks'][key]
        attempt = vote.get('attempt') if isinstance(vote, dict) else None
        if type(attempt) is not int or not 1 <= attempt <= seat['attempt']:
            raise a.HarnessError('锁票尝试号无效: ' + key)
        original = dict(id=key, review_group=group, attempt=attempt)
        role = a.identifier(f"{seat['role_base']}-e{state['epoch']}-a{attempt}")
        ballot = a.review_directory(ctx.block, state, original) / (role + '.json')
        submission = a.task_directory(ctx.block, state, original) / 'submission.json'
        try:
            record = a.read_json(a.safe_file(ctx.run_dir, ballot.relative_to(ctx.run_dir)))
            if (a.digest(record) != vote.get('digest')
                    or a.read_json(a.safe_file(ctx.run_dir, submission.relative_to(ctx.run_dir))) != record
                    or json.loads(a.Store(ctx.block).get(record['sha256'])) != record['packet']):
                raise a.HarnessError('独立评审记录与批准时不一致')
        except (a.HarnessError, OSError, ValueError) as exc:
            raise a.HarnessError(f'锁票核对失败 {key} 第 {attempt} 次提交: {exc}') from exc


def read(ctx, item):
    """收件时已验证结构；只消费当前任务锁定的同版结果。"""
    name = OUTPUTS[item['id']]
    entry = a.require_artifact(ctx.state, name)
    if (item.get('outcome') != 'COMPLETE'
            or item.get('basis_hash') != a.task_basis(ctx.state, item)
            or entry.get('task_id') != item['id'] or entry.get('attempt') != item['attempt']
            or item.get('record', {}).get('artifacts', {}).get(name) != entry):
        raise a.HarnessError('方案判断未完成或批准依据、提交版本已变化')
    value = json.loads(plan.contents(ctx.block, ctx.state, name))
    validate(name, value, ctx.block, ctx.state)
    return value


def feedback(ctx, item, decision, side):
    """跨侧核对的原文、意见和推理保存在独立任务中，只回传本侧受控字段。"""
    if decision.get('action') != 'revise' or side not in ('design', 'verification'):
        raise a.HarnessError('仅返修可生成分侧反馈')
    validate(OUTPUTS[item['id']], decision, ctx.block, ctx.state)
    issues = []
    for row in decision['findings']:
        if row['side'] != side:
            continue
        location = dict(path=row['path'], line=row['line'])
        data = plan.finding_summary(row)
        key = 'PLAN-' + a.digest([item['id'], side, data, location])[:16]
        issues.append(dict(review.controlled(ctx.block, ctx.state, data, key, side),
                           location=location))
    if not issues:
        raise a.HarnessError('缺少本侧的返修意见')
    return dict(recipient=side, issues=issues)
