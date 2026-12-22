"""阶段 2：方案与接口产出 → 三人独立评审 → 修改回环。

2.1/2.2/2.3 即使阻塞也提交现有记录，只有 2.4/2.5 可以等待人工。
接口问题清单由本阶段单写者汇总；双方不得直接写同一个文件。
"""
import json
from core import artifacts as a, agent_runner, review
from .stage1_input import ORIGINALS, task

DP = 'docs/详细设计方案.md'
VP = 'docs/验证方案.md'
OBS = 'contracts/observation.json'
REQ = 'contracts/observation-request.json'
ACC = 'contracts/acceptance.json'
DI = 'docs/设计方案问题清单.md'
VI = 'docs/验证方案问题清单.md'
II = 'docs/接口对接问题清单.md'


def definitions():
    tasks = [
        task('2.1','agent','design-plan','design_plan',['1'],ORIGINALS[:3],[DP, DI],
             '制定自包含详细设计方案；发现问题记录设计方案问题清单，交 2.4 评审，不在此退出。'),
        task('2.2','agent','verification-plan','verification_plan',['1'],ORIGINALS,[VP, ACC, VI],
             '制定自包含验证方案及机器验收矩阵；问题提交 2.5，不在此退出。'),
        task('2.3.request','agent','verification-plan','verification_plan',['2.2'],['?'+VP,'?'+ACC], [REQ],
             '提交最小观测需求，不含测试计划、参考模型或验证源码。缺失依据时提交 BLOCKED。'),
        task('2.3.offer','agent','design-plan','design_plan',['2.1','2.3.request'],['?'+DP,'?'+REQ], [OBS, DP],
             '对接事件与导出接口；绑定 request_hash，完整回补设计方案。不能对接时提交 BLOCKED。'),
        task('2.3.confirm','agent','verification-plan','verification_plan',['2.3.offer','2.2'],['?'+VP,'?'+ACC,'?'+REQ,'?'+OBS], [VP, ACC],
             '检查约定、更新验证方案，确保事务身份、采样、并发、复位、取消、重试有明确语义。'),
    ]
    for group, side, plan, issues, originals, source in (
        ('2.4','design',DP,DI,ORIGINALS[:3],'2.1'),
        ('2.5','verification',VP,VI,ORIGINALS,'2.2')):
        sources = originals + ['?'+plan, '?'+issues, '?'+OBS, '?'+II,
                               '?issues/'+side+'-plan.json', '?issues/interface.json']
        if side == 'verification':
            sources += ['?'+ACC]
        options = ['approve', 'revise_'+side+'_plan', 'revise_interface', 'input', 'inconclusive', 'human']
        for i in range(1,4):
            tasks.append(task(group+'.r'+str(i),'review','plan-'+side+'-'+str(i),'plan_reviewer',
                              ['2.3.confirm'],sources,[],
                              '独立审查本侧方案、问题清单和接口；缺失材料也是评审对象，不将部分成果当通过。',
                              review_options=options,review_group=group))
        tasks.append(task(group,'decision','scheduler','',[group+'.r'+str(i) for i in range(1,4)],[],[],
                          '校验有效多数并执行方案修改或人工决定',review_group=group))
    return tasks


def require_quiet(ctx):
    agent_runner.require_quiet_jobs(ctx.block, ctx.state['run_id'])


def problem_record(ctx, item, reason):
    """本侧问题单独存；接口只交换经 schema 校验的合同，不交换私有 notes。"""
    side = 'design' if item['id']=='2.1' else 'verification'
    if item['id'].startswith('2.3'):
        # Interface diagnostics are scheduler-generated codes. Private free text
        # remains in the task submission and is not forwarded across the wall.
        records = [{ 'task_id':t['id'], 'status':t.get('outcome','NOT_RUN'),
                     'problem':'interface_incomplete' if t.get('outcome')!='COMPLETE' else 'none'}
                   for t in ctx.state['tasks'].values() if t['id'].startswith('2.3')]
        ctx.artifact('issues/interface.json', a.canonical(records))
        ctx.artifact(II, a.issue_document('接口对接问题清单',item,a.canonical(records)))
    else:
        value = {'task_id':item['id'],'outcome':item.get('outcome'), 'reason':reason,
                 'attempt':item['attempt'],'basis_hash':item['basis_hash']}
        ctx.artifact('issues/'+side+'-plan.json', a.canonical(value), item)
        name = DI if side=='design' else VI
        if name not in item.get('output_map',{}):
            ctx.artifact(name, a.issue_document(name[5:-3],item,reason or '未报告阻塞问题'), item)


def plan_gate(ctx, group):
    """结构硬门槛：有效多数不能批准尚未回补的接口或缺失方案。"""
    plan = DP if group=='2.4' else VP
    source = '2.1' if group=='2.4' else '2.2'
    needed = [plan, OBS, II] + ([ACC] if group=='2.5' else [])
    failures = ['missing:'+n for n in needed if n not in ctx.state['artifacts']]
    for key in (source,'2.3.request','2.3.offer','2.3.confirm'):
        if ctx.state['tasks'][key].get('outcome')!='COMPLETE':
            failures.append('blocked:'+key)
    return {'passed':not failures,'failures':failures,'measures':{}}


def feedback_for(ctx, records, verdict, recipient, issue_id):
    """只转发经过字段白名单的反馈；不把理由、票数或对侧方案交给作者。"""
    valid = [r['packet']['review'] for r in records if r['packet']['review']['verdict']==verdict
             and min(r['packet']['review']['scores'].values())>0
             and sum(r['packet']['review']['scores'].values())>=5]
    if not valid:
        valid = [r['packet']['review'] for r in records if r['packet']['status']=='COMPLETE']
    raw = valid[0]['feedback'] if valid else {'requirement_ids':[], 'symptom':'none','observations':[]}
    entry = ctx.state['artifacts'].get(OBS)
    observation = json.loads(a.Store(ctx.block).get(entry['sha256'])) if entry else {'events':[]}
    return review.sanitize(raw, a.original_requirement_ids(ctx.block,ctx.state), observation, issue_id, recipient)


def revise(ctx, task_id, records, verdict):
    """方案问题与实现问题共享问题账本，跨阶段不重置同一问题计数。"""
    source = {'revise_design_plan':'2.1','revise_verification_plan':'2.2','revise_interface':'2.3.request'}[verdict]
    checks = sorted({k for r in records for k in r['packet']['review']['check_ids']}) or ['plan:'+source]
    refs = sorted({k for r in records for k in r['packet']['review']['feedback']['requirement_ids']})
    issue = review.identify_issue(ctx.state['issues'], checks, refs)
    if issue.get('awaiting_evaluation'):
        review.evaluate_progress(issue, {'measures':{}, 'failures':checks})
    reason = review.stop_reason(issue)
    if reason:
        ctx.wait(ctx.state['tasks'][task_id], reason, 'iteration')
        return
    side = 'design' if source=='2.1' else 'verification'
    fb = feedback_for(ctx,records,verdict,side,issue['id'])
    name = 'feedback/'+a.task_key(ctx.state['tasks'][source])+'-revision.json'
    ctx.artifact(name,a.canonical(fb))
    ctx.invalidate([source])
    target = ctx.state['tasks'][source]
    target['issue_id'] = issue['id']
    if name not in target['sources']:
        target['sources'].append(name)
    ctx.state['tasks'][task_id]['status'] = 'PENDING'


def review_step(ctx, item):
    group = item['review_group']
    records = [ctx.state['tasks'][d]['record'] for d in item['deps']]
    gate = plan_gate(ctx,group)
    cycle = ctx.state['review_cycles'].get(group,0)
    decision = review.tally(records,group,gate,cycle,ctx.state['baseline']['configs']['workflow'])
    record = ctx.decision_record(item,decision)
    name, report = a.review_report(group,records,record,gate)
    ctx.artifact('docs/'+name+'.md',report,item)
    action = decision['action']
    if action=='advance':
        ctx.complete(item)
        # Only both approvals close a plan remediation, never a single side's vote.
        if all(ctx.state['tasks'][g]['status']=='DONE' for g in ('2.4','2.5')):
            for t in ctx.state['tasks'].values():
                if t['id'].startswith('2.') and t.get('issue_id'):
                    issue=ctx.state['issues'][t['issue_id']]
                    issue.update(resolved=True,awaiting_evaluation=False)
    elif action=='human':
        ctx.wait(item,decision['reason'],'input' if decision['verdict']=='input' else 'decision')
    elif action=='supplement':
        ctx.state['review_cycles'][group]=cycle+1
        source='2.1' if group=='2.4' else '2.2'
        fb=feedback_for(ctx,records,decision['verdict'],'design' if group=='2.4' else 'verification','SUPPLEMENT-'+group)
        key='feedback/'+a.task_key(item)+'.json';ctx.artifact(key,a.canonical(fb))
        ctx.invalidate([source])
        ctx.state['tasks'][source]['sources'].append(key)
        ctx.state['tasks'][source]['purpose']+=' 本轮定向补证：补全缺失依据和接口内容后重新独立评审。'
    else:
        revise(ctx,item['id'],records,decision['verdict'])


def execute(ctx, item):
    if item['kind']=='decision':
        review_step(ctx,item)
        return
    record=agent_runner.execute_task(ctx,item)
    if item['kind']=='review':
        ctx.complete(item,record['sha256'])
        return
    problem_record(ctx,item,record['packet']['notes'])
    ctx.complete(item,record['sha256'])
    if item['id']=='2.3.offer' and item.get('outcome')=='COMPLETE':
        observation=json.loads(a.Store(ctx.block).get(ctx.state['artifacts'][OBS]['sha256']))
        ctx.artifact('docs/验证观测接口约定.md',a.observation_report(observation),item)
    ctx.decision_record(item,{'action':'review' if item.get('outcome')!='COMPLETE' else 'advance',
                             'verdict':None,'reason':'现有方案与问题记录已交接；人工介入由 2.4/2.5 判断'})


def on_error(ctx, item, reason):
    if item['kind'] in ('review','decision'):
        # First execution/format failure of a reviewer stops at its review gate.
        ctx.wait(item,reason,'review_execution')
        return
    item.update(outcome='BLOCKED',error=reason)
    problem_record(ctx,item,reason)
    ctx.complete(item)
    ctx.decision_record(item,{'action':'review','verdict':None,'reason':'方案或接口任务受阻，保存记录后提交方案评审'})
