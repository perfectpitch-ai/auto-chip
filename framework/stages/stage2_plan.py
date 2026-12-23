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


def revise(ctx, task_id, decision, gate=None):
    """方案和接口各收本任务的受控反馈，修改后按依赖顺序重新对接。"""
    recipients = {'revise_design_plan': ('2.1', 'design'),
                  'revise_verification_plan': ('2.2', 'verification'),
                  'revise_interface': ('2.3.request', 'verification')}
    return review.dispatch_batches(ctx, task_id, decision['batches'], recipients, 'revision', gate=gate)


def finish_plan_review(ctx, item, decision):
    """先收齐两侧针对本版方案的结论，避免先完成的一侧修改方案而作废另一侧评审。"""
    tasks = ctx.state['tasks']
    peer = tasks['2.5' if item['id'] == '2.4' else '2.4']
    if decision['action'] == 'advance' and peer['status'] != 'AWAITING_PEER':
        ctx.complete(item)
        return
    if peer['status'] not in ('DONE', 'AWAITING_PEER'):
        item.update(status='AWAITING_PEER', pending_revision={
            'batches': decision['batches'], 'snapshot': decision['snapshot']})
        return

    batches = {}
    if peer['status'] == 'AWAITING_PEER':
        held = peer['pending_revision']
        records = [tasks[k]['record'] for k in peer['deps']]
        if review.locked_snapshot(ctx, peer, records) != held['snapshot']:
            raise a.HarnessError('等待另一侧评审期间，已确认修改意见所依据的方案发生变化')
        for route, ids in held['batches'].items():
            batches[route] = list(ids)
    for route, ids in decision.get('batches', {}).items():
        batches.setdefault(route, []).extend(ids)
    revise(ctx, item['id'], {'batches': batches})


def review_step(ctx, item):
    group = item['review_group']
    records = [ctx.state['tasks'][d]['record'] for d in item['deps']]
    gate = plan_gate(ctx,group)
    cycle = ctx.state['review_cycles'].get(group,0)
    decision = review.adjudicate(ctx,item,records,gate)
    record = ctx.decision_record(item,decision)
    name, report = a.review_report(group,records,record,gate)
    ctx.artifact('docs/'+name+'.md',report,item)
    action = decision['action']
    if action in ('advance', 'revise'):
        finish_plan_review(ctx,item,decision)
    elif action=='human':
        ctx.wait(item,decision['reason'],'input' if decision['verdict']=='input' else 'decision')
    elif action=='supplement' and decision.get('recheck'):
        review.recheck(ctx,item,decision)
    elif action=='supplement':
        ctx.state['review_cycles'][group]=cycle+1
        source='2.1' if group=='2.4' else '2.2'
        ctx.invalidate([source])
        ctx.state['tasks'][source]['purpose']+=' 本轮定向补证：补全缺失依据和接口内容后重新独立评审。'


def execute(ctx, item):
    if item['kind']=='decision':
        review_step(ctx,item)
        return
    record=agent_runner.execute_task(ctx,item)
    finish_agent(ctx,item,record)


def finish_agent(ctx,item,record):
    if item['kind']=='review':
        ctx.complete(item,record['sha256'])
        return
    problem_record(ctx,item,record['packet']['notes'])
    ctx.complete(item,record['sha256'])
    item.pop('issue_id',None)
    item.pop('issue_ids',None)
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
    item.pop('issue_id',None)
    item.pop('issue_ids',None)
    ctx.decision_record(item,{'action':'review','verdict':None,'reason':'方案或接口任务受阻，保存记录后提交方案评审'})
