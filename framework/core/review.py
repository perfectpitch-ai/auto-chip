"""独立评审规则：评分、有效多数、受控反馈和同问题停止条件。

不启动模型、不写全局状态；阶段脚本执行返回的动作，控制器保存检查点。
"""
from collections import Counter
from .artifacts import HarnessError, digest


def validate_policy(policy):
    agreed = {'reviewers':3,'minimum_score':5,'majority':2,'max_supplement_rounds':1,
              'stagnant_repair_limit':2,'total_repair_limit':3}
    for key,value in agreed.items():
        if policy.get(key)!=value:
            raise HarnessError('配置偏离本版已确认规则: '+key)


def tally(records, group, gate, supplement_rounds, policy):
    validate_policy(policy)
    if len(records)!=3 or len({r['packet']['role_id'] for r in records})!=3:
        raise HarnessError('评审必须来自三个独立实例')
    valid=[]; rejected=[]
    for record in records:
        packet=record['packet']; review=packet['review']
        scores=list(review['scores'].values())
        if packet['status']=='COMPLETE' and min(scores)>0 and sum(scores)>=5:
            valid.append((packet['role_id'],review))
        else:
            rejected.append(packet['role_id'])
    counts=Counter(r['verdict'] for _,r in valid)
    majority=next((v for v,n in counts.items() if n>=2),None)
    result={'valid_votes':[{ 'role':role,'verdict':r['verdict'],'scores':r['scores']} for role,r in valid],
            'invalid_votes':rejected,'counts':dict(counts),'verdict':majority,
            'minority':[role for role,r in valid if r['verdict']!=majority]}
    uncertain=not majority or majority=='inconclusive'
    # 事实冲突不能由脚本猜真伪；触发一次独立补证，仍未解决交给人类。
    if any(r['fact_conflict'] for _,r in valid):
        uncertain=True; result['reason']='评审提出需核实的事实或证据冲突'
    if uncertain:
        result.update(action='supplement' if supplement_rounds<1 else 'human',
                      reason=result.get('reason','没有有效多数，或结论为证据不足'))
    elif majority in ('approve','ready'):
        if not gate['passed']:
            result.update(action='supplement' if supplement_rounds<1 else 'human',
                          reason='硬性验收条件未满足，多数票不能豁免: '+','.join(gate['failures']))
        else:
            result.update(action='advance',reason='达到有效多数且本阶段门槛满足')
    elif majority in ('input','human'):
        result.update(action='human',reason='原始输入需要人类修改' if majority=='input' else '执行条件或权限预算需要人工处理')
    elif majority in ('design','verification'):
        result.update(action='repair',reason='有效多数归因为本侧实现问题')
    else:
        result.update(action='revise',reason='有效多数要求更新方案或接口并重新评审')
    return result


def identify_issue(issues, checks, requirements):
    """跨归因/角色共用问题账本；重叠失败目标沿用同一未关闭问题 ID。"""
    checks=set(checks); requirements=set(requirements)
    for issue in issues.values():
        if not issue['resolved'] and (checks & set(issue['check_ids']) or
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
    if keys and all(k not in gate.get('failures', keys) and k in after for k in keys):
        issue['resolved']=True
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
