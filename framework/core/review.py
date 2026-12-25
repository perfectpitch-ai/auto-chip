"""独立评审规则：评分、有效多数、受控反馈和同问题停止条件。

本模块维护问题账本并生成受控反馈。阶段脚本负责选择动作，控制器保存检查点。
"""
import io
import json
import re
from . import artifacts as a, issue_ballot as ballot
from .artifacts import HarnessError, digest


def validate_policy(policy):
    agreed = {'reviewers':3,'minimum_score':5,'majority':2,'max_supplement_rounds':1,
              'stagnant_repair_limit':2,'total_repair_limit':3}
    for key,value in agreed.items():
        if policy.get(key)!=value:
            raise HarnessError('配置偏离本版已确认规则: '+key)


def tally(records, group, gate, supplement_rounds, policy, *, prior=None, locked=None, rechecking=None):
    validate_policy(policy)
    if rechecking is None:
        rechecking = supplement_rounds >= 1
    return ballot.decide(records, group, gate, supplement_rounds, prior or {}, locked or {}, rechecking)


def identify_issue(issues, checks, requirements):
    """兼容旧版人工账本。自动裁决使用精确目标，不按重叠检查或条款合票。"""
    checks=set(checks); requirements=set(requirements)
    for issue in issues.values():
        if 'target' not in issue and not issue['resolved'] and (checks & set(issue['check_ids']) or
                                     requirements & set(issue['requirement_ids'])):
            issue['check_ids']=sorted(checks|set(issue['check_ids']))
            issue['requirement_ids']=sorted(requirements|set(issue['requirement_ids']))
            return issue
    key='ISSUE-'+digest({'checks':sorted(checks),'requirements':sorted(requirements)})[:12]
    if key in issues:
        issue=issues[key]; issue['resolved']=False
        return issue
    issue={'id':key,'check_ids':sorted(checks),'requirement_ids':sorted(requirements),
           'repairs':0,'stagnant':0,'resolved':False,'last_measures':{},'awaiting_evaluation':False,'history':[]}
    issues[key]=issue
    return issue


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


def sanitize(feedback, requirement_ids, observation, issue_id, side):
    from pathlib import Path
    from .artifacts import validate, read_json
    schema = read_json(Path(__file__).resolve().parents[1]/'schemas/review.schema.json')['properties']['feedback']
    validate(feedback, schema)
    allowed = {e["id"]: e for e in observation["events"]}
    if not set(feedback["requirement_ids"]).issubset(requirement_ids):
        raise HarnessError("反馈引用了非原始输入的编号")
    observations = []
    if len(feedback["observations"]) > 32:
        raise HarnessError("反馈事件过多，应先最小化复现")
    for sample in feedback["observations"]:
        event = allowed.get(sample["event_id"])
        if not event:
            raise HarnessError("反馈引用未约定事件")
        fields = {f["name"]: f for f in event["fields"]}
        values = {item["name"]: item["value"] for item in sample["fields"]}
        if len(values) != len(sample["fields"]) or not set(values).issubset(fields):
            raise HarnessError("反馈包含未约定信号")
        for name, value in values.items():
            field = fields[name]
            if field["type"] == "bool":
                if type(value) is not bool:
                    raise HarnessError("布尔事件字段类型错误")
            elif type(value) is not int or not 0 <= value < 2 ** field["width"]:
                raise HarnessError("事件值不符合位宽")
        observations.append(sample)
    return {"issue_id": issue_id, "recipient": side, "requirement_ids": sorted(set(feedback["requirement_ids"])),
            "symptom": feedback["symptom"], "observations": observations}


COMMON = {
    '2.4': {'requirements': '逐条核对需求、约束与优先级',
            'feasibility': '检查实现可行性、时序与资源风险',
            'boundary': '推演复位、并发及异常反例',
            'interface': '核查接口约定、回补完整性和遗留问题'},
    '2.5': {'traceability': '核查每项条款到场景、判据和门槛的映射',
            'oracle': '核对参考模型、观测、身份与采样',
            'negative': '检查遗漏场景、负向用例和注错可行性',
            'interface': '核查回补、接口与遗留问题'},
    '3.5': {'evidence': '逐项核对当前版本、必验项、配置、种子和原始证据',
            'checker': '检查 Checker、覆盖、自检与真实判据的有效性',
            'reproduction': '核查复现、失败归因、反证与工具异常',
            'implementation': '对照原始要求、批准方案与实际 RTL/TB，检查复位优先级、并发和采样语义，并按 AGENTS.md 中适用的 LE 条款复核自研 RTL'},
}
FOCUS = {
    '2.4': ('requirements', 'feasibility', 'boundary'),
    '2.5': ('traceability', 'oracle', 'negative'),
    '3.5': ('evidence', 'checker', 'reproduction'),
}


def _strict(state):
    return state['baseline']['configs']['project'].get('assurance', {}).get('issue_review', False)


def _open(state, group):
    return {k: i for k, i in state['issues'].items() if not i['resolved'] and i.get('group') == group}


def _snapshot(state, task):
    return digest(dict(group=task['review_group'], baseline=state['baseline']['hash'],
                       sources=a.allowed_sources(state, task),
                       dependencies={k: state['tasks'][k].get('submission_hash') for k in task['deps']}))


def _challenge(state, group):
    item = state['tasks'][group]
    challenge = item.get('challenge', {})
    return challenge if challenge.get('attempt') == item['attempt'] else {}


def assignment(state, task):
    """定向问题只含程序产生的编号、白名单现象和材料定位。不给作者或其他评审看票。"""
    if 'assignment_snapshot' in task:
        return task['assignment_snapshot']
    group = task['review_group']
    challenge = _challenge(state, group)
    common = COMMON[group]
    if task['id'] == '3.5.check':
        common = dict(common, implementation='按 SPEC、验证方案与约定观测核对 TB 及采样语义。仅据执行证据定位设计偏差。')
        specialty = 'reproduction'
    else:
        specialty = FOCUS[group][int(task['id'][-1]) - 1]
    focus = common[specialty]
    if group == '3.5' and specialty == 'evidence':
        focus += '，结合静态检查深查 RTL/TB 实现语义与方案的一致性'
    questions = []
    available = a.allowed_sources(state, task)
    for key, issue in sorted(_open(state, group).items()):
        if key in challenge.get('locked', {}):
            continue
        target = issue['target']
        loc = target['location']
        if loc and loc['path'] not in available:
            loc = None
        refs = sorted({ref for h in issue['history'] for v in h.get('votes', [h.get('diagnosis', {})])
                       for ref in v.get('evidence_refs', []) if ref in available})
        questions.append(dict(issue_id=key, check_ids=target['check_ids'], feedback=target['feedback'],
                              config=target['config'], location=loc, evidence_refs=refs))
    return dict(common=common, specialty=specialty, focus=focus, questions=questions)


def prepare_review(state, task):
    """在原有评审入口使用全新的轮次上下文，始终从本组当前授权材料生成问题。"""
    group = task['review_group']
    challenge = _challenge(state, group)
    if challenge and challenge['snapshot'] != _snapshot(state, task):
        raise HarnessError('匿名复核的材料与初审版本不一致')
    task['purpose'] = task.setdefault('base_purpose', task['purpose'])
    # 首轮就要求列全发现，普通模式仍可接收旧版单问题提交。
    task['purpose'] += '\n逐问题评审任务 ' + a.canonical(assignment(state, task))


def _feedback_scope(block, state, group):
    ids = a.original_requirement_ids_by_source(block, state)
    if group == '2.4':
        ids.pop('verification_constraints', None)
    return set().union(*ids.values())


def controlled(block, state, raw, issue_id, side):
    entry = state['artifacts'].get('contracts/observation.json')
    observation = json.loads(a.Store(block).get(entry['sha256'])) if entry else {'events': []}
    scope = _feedback_scope(block, state, '2.4' if side == 'design' else '2.5')
    return sanitize(raw, scope, observation, issue_id, side)


def dispatch_batches(ctx, task_id, batches, recipients, suffix, *, gate=None, manual_feedback=None, local_only=False):
    """所有反馈在原快照上逐项校验。每个任务只收一份本侧反馈，各下游依赖只失效一次。"""
    tasks = ctx.state['tasks']
    prepared = {}
    seen = set()
    rtl_rules = None
    for route, ids in batches.items():
        if route not in recipients or not ids:
            raise HarnessError('不支持的修改归因或空问题批次')
        source, side = recipients[route]
        entries = []
        for key in ids:
            issue = ctx.state['issues'].get(key)
            if not issue or issue['resolved'] or key in seen:
                raise HarnessError('修改问题缺失、已关闭或重复: ' + key)
            seen.add(key)
            reason = stop_reason(issue)
            if reason:
                ctx.wait(tasks[task_id], key + ' ' + reason, 'iteration')
                return False
            raw = manual_feedback if manual_feedback is not None else issue['target']['feedback']
            entry = controlled(ctx.block, ctx.state, raw, key, side)
            if local_only:
                loc = issue['target'].get('location')
                if loc and loc['path'] in a.allowed_sources(ctx.state,tasks[task_id+'.r1']):
                    entry['location'] = loc
            # 仅回传本侧 RTL 违例的固定条款号。原票、源码路径和任意检查名留在评审域。
            if route == 'design' and manual_feedback is None:
                loc = issue['target'].get('location') or {}
                path = loc.get('path', '')
                if (path.startswith('engineering/design/') and path.endswith(('.sv', '.v'))
                        and path in ctx.state['artifacts']):
                    if rtl_rules is None:
                        _, rtl_rules = a.rtl_guide(ctx.framework)
                    codes = sorted(code for code in rtl_rules if 'RTL:' + code in issue['check_ids'])
                    if codes:
                        entry['rtl_rule_ids'] = codes
            entries.append(entry)
        payload = entries[0] if len(entries) == 1 else dict(recipient=side, issues=entries)
        name = 'feedback/' + a.task_key(tasks[source]) + '-' + suffix + '.json'
        prepared[source] = (name, payload, ids)
    if not prepared or (manual_feedback is not None and len(seen) != 1):
        raise HarnessError('修改批次为空或人工反馈未指定唯一问题')

    for name, payload, _ in prepared.values():
        ctx.artifact(name, a.canonical(payload))
    ctx.invalidate(list(prepared), local_only=local_only)
    measures = (gate or {}).get('measures', {})
    for source, (name, _, ids) in prepared.items():
        task = tasks[source]
        task['sources'] = [k for k in task['sources'] if not k.startswith('feedback/')] + [name]
        task['issue_ids'] = list(ids)
        task.pop('issue_id', None)
        if len(ids) == 1:
            task['issue_id'] = ids[0]
        for key in ids:
            issue = ctx.state['issues'][key]
            issue['last_measures'] = {k: measures[k] for k in issue['check_ids'] if k in measures}
    return True


def validate_submission(block, state, task, packet, available):
    """结构验证之外，检查必查清单、专项、问题投票和本轮证据的授权范围。"""
    review = packet['review']
    group = task['review_group']
    enhanced = 'findings' in review
    if not set(review['evidence_refs']) <= set(available):
        raise HarnessError('评审引用了未提供或不存在的证据')
    if _strict(state) and not enhanced:
        raise HarnessError('缺少逐问题评审字段 common_checks、specialty、findings 或 issue_votes')

    def proof(item):
        if not set(item['evidence_refs']) <= set(available):
            raise HarnessError('引用了未授权的专项、检查或复核证据')
        if not item.get('assessment', item.get('rationale', '')).strip():
            raise HarnessError('评审必须写明核查事实和依据')

    questions = {}
    if enhanced:
        plan = assignment(state, task)
        questions = {q['issue_id']: q for q in plan['questions']}
        common = review['common_checks']
        ids = {c['id'] for c in common}
        expected = set(plan['common'])
        if len(ids) != len(common) or ids != expected:
            raise HarnessError('公共检查缺项、重复或多报: ' + str(sorted(expected ^ ids)))
        if review['specialty']['id'] != plan['specialty']:
            raise HarnessError('专项不匹配，应深查 ' + plan['specialty'])
        for item in common + [review['specialty']]:
            proof(item)
        replied = [v['issue_id'] for v in review['issue_votes']]
        if len(set(replied)) != len(replied) or set(replied) != set(questions):
            raise HarnessError('须对每个定向问题独立投一票: ' + str(sorted(questions)))
        for vote in review['issue_votes']:
            proof(vote)
            if vote['position'] == 'confirm':
                if vote['attribution'] not in task['review_options'] or vote['attribution'] in ballot.POSITIVE:
                    raise HarnessError('确认问题必须另给本阶段合法归因，无法判定可选 inconclusive')
            elif vote['attribution'] != 'none':
                raise HarnessError('驳回或未决不允许指定责任方')

    if not ballot.eligible(packet):
        # 保存低分原票供审计，不能通过其中的内容扩大反馈或复核范围。
        return
    causes = {v['attribution'] for v in review.get('issue_votes', []) if v['position'] == 'confirm'}
    seen = set(questions)
    for finding in ballot.proposals(review):
        if finding['attribution'] not in task['review_options'] or finding['attribution'] in ballot.POSITIVE:
            raise HarnessError('问题归因不属于本阶段')
        causes.add(finding['attribution'])
        if finding['attribution'] in ('design', 'verification') and not finding['check_ids']:
            raise HarnessError('实现修复须指明检查目标')
        if any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}', c) for c in finding['check_ids']):
            raise HarnessError('检查编号不得包含自由文本')
        if enhanced:
            if finding['location']['path'] not in review['evidence_refs'] or not finding['rationale'].strip():
                raise HarnessError('新问题须给出本轮证据定位和依据')
            loc = finding['location']
            raw = a.Store(block).get(available[loc['path']])
            if not loc['path'].startswith('sources/assets/'):
                line = next((line for i, line in enumerate(io.BytesIO(raw), 1) if i == loc['line']), None)
                if line is None or loc['column'] > max(1, len(line.decode(errors='replace').rstrip('\r\n'))):
                    raise HarnessError('问题定位超出本轮证据范围')
            if finding['feedback']['symptom'] == 'none':
                raise HarnessError('新问题必须指定具体现象')
        side = 'design' if group == '2.4' else 'verification'
        controlled(block, state, finding['feedback'], 'candidate', side)
        key = ballot.issue_key(group, ballot.target_for(finding))
        if key in seen:
            raise HarnessError('同一问题只允许一次提议或复核票: ' + key)
        seen.add(key)
    if enhanced:
        unsettled = any(v['position'] == 'uncertain' for v in review['issue_votes'])
        verdict = review['verdict']
        if (verdict in ballot.POSITIVE and (causes or unsettled)
                or verdict in ballot.ROUTES and verdict not in causes):
            raise HarnessError('提交结论须与逐问题表态一致')


def locked_snapshot(ctx, item, records):
    """核实锁票和材料版本。等待另一侧评审后可再次核实，无需重复计票。"""
    state = ctx.state
    for key, record in zip(item['deps'], records):
        task = state['tasks'][key]
        locked = a.review_directory(ctx.block, state, task) / (task['role'] + '.json')
        if (record['packet']['basis_hash'] != a.task_basis(state, task)
                or record['sha256'] != task['submission_hash'] or a.read_json(locked) != record
                or json.loads(a.Store(ctx.block).get(record['sha256'])) != record['packet']):
            raise HarnessError('锁票后提交或授权材料发生变化: ' + key)
    snapshots = {_snapshot(state, state['tasks'][k]) for k in item['deps']}
    if len(snapshots) != 1:
        raise HarnessError('评审材料版本不一致')
    return snapshots.pop()


def adjudicate(ctx, item, records, gate):
    """将证据、每份少数意见和逐项关闭依据写入同一账本，供检查点恢复。"""
    state = ctx.state
    group = item['review_group']
    snapshot = locked_snapshot(ctx, item, records)
    prior = _open(state, group)
    if not gate.get('infra_error'):
        for issue in prior.values():
            evaluate_progress(issue, gate)
    challenge = _challenge(state, group)
    if challenge and challenge['snapshot'] != snapshot:
        raise HarnessError('初审和复核材料版本不同')
    cycle = state['review_cycles'].get(group, 0)
    if state.get('flow') == 'dual' and group == '3.5' and item['deps'] == ['3.5.check']:
        result = ballot.diagnose(records, gate, cycle, prior, bool(challenge))
    else:
        result = tally(records, group, gate, cycle, state['baseline']['configs']['workflow'],
                       prior=prior, locked=challenge.get('locked'), rechecking=bool(challenge))
    result['snapshot'] = snapshot
    for row in result['issue_decisions']:
        if row.get('carried'):
            continue
        key = row['issue_id']
        target = row['target']
        issue = state['issues'].setdefault(key, dict(
            id=key, group=group, target=target, check_ids=target['check_ids'],
            requirement_ids=target['feedback']['requirement_ids'], repairs=0,
            stagnant=0, last_measures={}, awaiting_evaluation=False, history=[]))
        issue['resolved'] = row['status'] in ('rejected', 'verified')
        issue['history'].append(dict(row, snapshot=snapshot, attempt=item['attempt']))
    pending = [i for i in state['issues'].values() if not i['resolved']]
    stalled = [i['id'] + ' ' + stop_reason(i) for i in pending if stop_reason(i) and i.get('group') == group]
    if stalled and not result.get('recheck') and not gate.get('infra_error'):
        result.pop('batches', None)
        result.update(action='human', reason='；'.join(stalled))
    if result['action'] == 'advance' and (group == '3.5' and pending or _open(state, group)):
        result.update(action='human', reason='存在没有逐项关闭依据的问题')
    return result


def recheck(ctx, item, decision):
    """双 Agent 作者复核全部未决问题，经典流程保留已形成多数的结论。"""
    locked = {row['issue_id']: row for row in decision['issue_decisions']
              if row['status'] == 'confirmed' and 'votes' in row}
    ctx.invalidate(item['deps'])
    item['challenge'] = dict(attempt=item['attempt'], snapshot=decision['snapshot'], locked=locked)
