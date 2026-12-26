"""方案核对合同、对齐凭证和分侧授权校验。"""
import json
from pathlib import Path

from capabilities import artifacts as a, scope
from capabilities.review import classic as review

DP = 'docs/详细设计方案.md'
VP = 'docs/验证方案.md'
OBS = 'contracts/observation.json'
REQ = 'contracts/observation-request.json'
ACC = 'contracts/acceptance.json'
DI = 'docs/设计方案问题清单.md'
VI = 'docs/验证方案问题清单.md'
II = 'docs/接口对接问题清单.md'
ACK = 'contracts/confirmation.json'

JUDGE = '2.3.judge'
AUDIT = '2.6'
OUTPUTS = {JUDGE: 'contracts/plan-judge.json', AUDIT: 'contracts/plan-audit.json'}
ALIGNMENT = 'contracts/alignment.json'
APPROVALS = 'contracts/plan-approvals.json'
FRAMEWORK = Path(__file__).resolve().parents[2]


def contents(block, state, name):
    entry = a.require_artifact(state, name)
    return a.Store(block).get(entry['sha256'])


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


def check_alignment(block, state):
    bindings = {'request': REQ, 'offer': OBS, 'design': DP,
                'verification': VP, 'acceptance': ACC}
    receipt = json.loads(contents(block, state, ALIGNMENT))
    expected = {k: a.require_artifact(state, name)['sha256'] for k, name in bindings.items()}
    expected['inputs'] = state['baseline']['hash']
    if not isinstance(receipt, dict) or any(receipt.get(k) != v for k, v in expected.items()):
        raise a.HarnessError('对齐记录与当前输入、方案或接口版本不一致')
    request = json.loads(contents(block, state, REQ))
    offer = json.loads(contents(block, state, OBS))
    if offer.get('request_hash') != expected['request']:
        raise a.HarnessError('设计提案绑定的验证请求已失效')
    confirmation = json.loads(contents(block, state, ACK))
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
    for name in (DP, VP):
        scope.check_plan(block, state, name, contents(block, state, name).decode('utf-8'))
    for name in (REQ, OBS, ACC):
        contract = json.loads(contents(block, state, name))
        a.check_contract(name, contract, FRAMEWORK, block, state)
        if name == ACC:
            expected = {row['id'] for row in contract['requirements']}
            if set(checked) != expected or len(checked) != len(expected):
                raise a.HarnessError('全量检查须完整且不重复地核对验收矩阵的全部条款')


def _check_findings(block, state, value):
    sides = {row['side'] for row in value['findings']}
    expected = {'design', 'verification'} if value['scope'] == 'both' else {value['scope']}
    if sides != expected:
        raise a.HarnessError('返修范围和分侧问题不一致')
    limits = {'design': (DP, OBS),
              'verification': (VP, REQ, ACC)}
    lines = {}
    seen = set()
    for row in value['findings']:
        path = row['path']
        if path not in limits[row['side']]:
            raise a.HarnessError('返修不允许跨侧定位')
        if path not in lines:
            lines[path] = len(contents(block, state, path).splitlines())
        if row['line'] > lines[path]:
            raise a.HarnessError('返修定位超出当前版本范围')
        # 与已有评审的编号授权规则一致，设计方不可收到验证专属条款。
        review.controlled(block, state, finding_summary(row), 'candidate', row['side'])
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
    check_alignment(block, state)
    if action == 'revise':
        _check_findings(block, state, value)
    elif action == 'approve':
        _check_approval(block, state, value['checked_ids'])


def finding_summary(row):
    return dict(requirement_ids=[row['requirement_id']], symptom=row['symptom'], observations=[])
