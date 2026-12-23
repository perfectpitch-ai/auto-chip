"""阶段二的跨侧只读角色。结论绑定本轮材料，作者只接收分侧白名单定位。"""
import json
from pathlib import Path

from core import artifacts as a, review, scope
from .stage1_input import ORIGINALS, task
from . import stage2_plan as plan


JUDGE = '2.3.judge'
AUDIT = '2.6'
OUTPUTS = {JUDGE: 'contracts/plan-judge.json', AUDIT: 'contracts/plan-audit.json'}
ALIGNMENT = 'contracts/alignment.json'
APPROVALS = 'contracts/plan-approvals.json'
FRAMEWORK = Path(__file__).resolve().parents[1]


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


def _contents(block, state, name):
    entry = a.require_artifact(state, name)
    return a.Store(block).get(entry['sha256'])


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


def check_alignment_feedback(request, offer, issues):
    """返修只传已约定事件中的字段名和枚举原因，不透传私有 notes 或策略。"""
    fields = {}
    for contract in (request,offer):
        for event in contract['events']:
            fields.setdefault(event['id'],set()).update(f['name'] for f in event['fields'])
    for issue in issues:
        problem=issue.get('problem')
        signals=issue.get('signals',[])
        if issue['field']=='meaning' and not problem:
            raise a.HarnessError('观测含义分歧须提供 problem，映射问题还须提供 signals')
        if problem in ('missing_binding','wrong_binding','width_mismatch') and not signals:
            raise a.HarnessError('映射或位宽问题须列出受影响字段 signals')
        if signals and (not problem or len(set(signals))!=len(signals)
                        or not set(signals)<=fields.get(issue['id'],set())):
            raise a.HarnessError('对齐反馈只允许本事件内的唯一字段名和明确问题类型')


def alignment_issues(request, offer):
    """对齐入口与出口共享精确比较。说明性文本的细化留给独立角色核对语义。"""
    known, issues = set(), []
    for field in ('features', 'events'):
        if field not in request or field not in offer:
            raise a.HarnessError('请求或提案缺少 ' + field)
        asked = {row['id']: row for row in request[field]}
        provided = {row['id']: row for row in offer[field]}
        if len(asked) != len(request[field]) or len(provided) != len(offer[field]):
            raise a.HarnessError('请求或提案的标识重复: ' + field)
        known.update(asked.keys() | provided.keys())
        for key in sorted(asked.keys() ^ provided.keys()):
            issues.append(dict(id=key, field='missing'))
        for key in sorted(asked.keys() & provided.keys()):
            for attr in sorted(asked[key].keys() - {'meaning', 'behavior'}):
                first, second = asked[key][attr], provided[key][attr]
                if attr == 'requirement_ids':
                    # 功能引用的是条款集合。观测字段顺序仍参与精确比较。
                    first, second = sorted(first), sorted(second)
                if first != second:
                    issues.append(dict(id=key, field=attr))
    return known, issues


def _check_alignment(block, state):
    bindings = {'request': plan.REQ, 'offer': plan.OBS, 'design': plan.DP,
                'verification': plan.VP, 'acceptance': plan.ACC}
    receipt = json.loads(_contents(block, state, ALIGNMENT))
    expected = {k: a.require_artifact(state, name)['sha256'] for k, name in bindings.items()}
    expected['inputs'] = state['baseline']['hash']
    if not isinstance(receipt, dict) or any(receipt.get(k) != v for k, v in expected.items()):
        raise a.HarnessError('对齐记录与当前输入、方案或接口版本不一致')
    request = json.loads(_contents(block, state, plan.REQ))
    offer = json.loads(_contents(block, state, plan.OBS))
    if offer.get('request_hash') != expected['request']:
        raise a.HarnessError('设计提案绑定的验证请求已失效')
    confirmation = json.loads(_contents(block, state, plan.ACK))
    if confirmation != dict(action='accept', offer_hash=expected['offer'], issues=[]):
        raise a.HarnessError('验证侧仍有异议或未确认本轮提案')
    _, pending = alignment_issues(request, offer)
    if pending:
        raise a.HarnessError('请求与提案仍有未对齐项: ' + a.canonical(pending))
    for field in ('events', 'features'):
        if receipt.get(field) != [row['id'] for row in offer[field]]:
            raise a.HarnessError('对齐记录未逐项对应当前提案: ' + field)
    if state['baseline'].get('scope_sha') and (
            a.require_artifact(state, scope.KEY)['sha256'] != state['baseline']['scope_sha']):
        raise a.HarnessError('对齐材料使用了不匹配的必验范围')


def _check_approval(block, state, checked):
    """模型按条款核对语义；脚本复核终稿、范围、矩阵和接口的硬约束。"""
    for name in (plan.DP, plan.VP):
        scope.check_plan(block, state, name, _contents(block, state, name).decode('utf-8'))
    for name in (plan.REQ, plan.OBS, plan.ACC):
        contract = json.loads(_contents(block, state, name))
        a.check_contract(name, contract, FRAMEWORK, block, state)
        if name == plan.ACC:
            expected = {row['id'] for row in contract['requirements']}
            if set(checked) != expected or len(checked) != len(expected):
                raise a.HarnessError('全量检查须完整且不重复地核对验收矩阵的全部条款')


def _check_findings(block, state, value):
    sides = {row['side'] for row in value['findings']}
    expected = {'design', 'verification'} if value['scope'] == 'both' else {value['scope']}
    if sides != expected:
        raise a.HarnessError('返修范围和分侧问题不一致')
    limits = {'design': (plan.DP, plan.OBS),
              'verification': (plan.VP, plan.REQ, plan.ACC)}
    lines = {}
    seen = set()
    for row in value['findings']:
        path = row['path']
        if path not in limits[row['side']]:
            raise a.HarnessError('返修不允许跨侧定位')
        if path not in lines:
            lines[path] = len(_contents(block, state, path).splitlines())
        if row['line'] > lines[path]:
            raise a.HarnessError('返修定位超出当前版本范围')
        # 与已有评审的编号授权规则一致，设计方不可收到验证专属条款。
        review.controlled(block, state, _summary(row), 'candidate', row['side'])
        key = (row['side'], row['requirement_id'], row['symptom'], path, row['line'])
        if key in seen:
            raise a.HarnessError('同一定位的相同条款及现象须合并说明')
        seen.add(key)


def validate(name, value, block, state):
    """接收前验证；拒绝越权动作或带有互斥字段的决定。"""
    if name not in OUTPUTS.values():
        raise a.HarnessError('未授权的方案判断文件')
    a.validate(value, a.read_json(FRAMEWORK / 'schemas/plan-check.schema.json'))
    action = value['action']
    audit = name == OUTPUTS[AUDIT]
    if (audit and action == 'review') or (not audit and action == 'approve'):
        raise a.HarnessError('当前角色无权提交这一动作')
    if (action in ('approve', 'input')) != (value['scope'] == 'none'):
        raise a.HarnessError('动作与目标范围不一致')
    if (action == 'input') != ('spec' in value):
        raise a.HarnessError('只有提交用户决策的事项必须附带完整 SPEC 选项和影响')
    if (action == 'approve') != ('checked_ids' in value):
        raise a.HarnessError('只有全量检查通过时必须提交核对条款清单')
    if (action == 'revise') != bool(value['findings']):
        raise a.HarnessError('只有返修时必须提交具体的分侧问题')
    _check_alignment(block, state)
    if action == 'revise':
        _check_findings(block, state, value)
    elif action == 'approve':
        _check_approval(block, state, value['checked_ids'])


def read(ctx, item):
    """收件时已验证结构；只消费当前任务锁定的同版结果。"""
    name = OUTPUTS[item['id']]
    entry = a.require_artifact(ctx.state, name)
    if (item.get('outcome') != 'COMPLETE'
            or item.get('basis_hash') != a.task_basis(ctx.state, item)
            or entry.get('task_id') != item['id'] or entry.get('attempt') != item['attempt']
            or item.get('record', {}).get('artifacts', {}).get(name) != entry):
        raise a.HarnessError('方案判断未完成或批准依据、提交版本已变化')
    value = json.loads(_contents(ctx.block, ctx.state, name))
    validate(name, value, ctx.block, ctx.state)
    return value


def _summary(row):
    return dict(requirement_ids=[row['requirement_id']], symptom=row['symptom'], observations=[])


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
        data = _summary(row)
        key = 'PLAN-' + a.digest([item['id'], side, data, location])[:16]
        issues.append(dict(review.controlled(ctx.block, ctx.state, data, key, side),
                           location=location))
    if not issues:
        raise a.HarnessError('缺少本侧的返修意见')
    return dict(recipient=side, issues=issues)
