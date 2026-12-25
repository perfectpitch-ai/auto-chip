"""阶段二。每轮两侧交稿后对齐，独立分派评审，核对输入全文后冻结。"""
import json

from core import artifacts as a, agent_runner, review
from .stage1_input import ORIGINALS, task
from . import plan_checks as checks

DP = 'docs/详细设计方案.md'
VP = 'docs/验证方案.md'
OBS = 'contracts/observation.json'
REQ = 'contracts/observation-request.json'
ACC = 'contracts/acceptance.json'
DI = 'docs/设计方案问题清单.md'
VI = 'docs/验证方案问题清单.md'
II = 'docs/接口对接问题清单.md'
ACK = 'contracts/confirmation.json'
GROUPS = {'2.4': 'design', '2.5': 'verification'}
AUTHORS = {'design': '2.1', 'verification': '2.2'}
ROUTES = {'revise_design_plan': ('2.1', 'design'),
          'revise_verification_plan': ('2.2', 'verification'),
          'revise_interface': ('2.3.request', 'verification')}


def author_tasks():
    return [
        task('2.1','agent','design-plan','design_plan',['1'],ORIGINALS[:3],[DP, DI],
             '制定自包含详细设计方案；有底稿则逐项增量修改，更新设计方案问题清单。'),
        task('2.2','agent','verification-plan','verification_plan',['1'],ORIGINALS,[VP, ACC, VI],
             '制定验证方案及验收矩阵；有底稿则逐项增量修改，更新验证方案问题清单。'),
        task('2.3.request','agent','verification-plan','verification_plan',['2.1','2.2'],['?'+VP,'?'+ACC], [REQ],
             '两侧本轮交稿已收齐。提交共享功能行为、组合场景和最小观测请求，不含测试策略、参考模型或源码。'),
        task('2.3.offer','agent','design-plan','design_plan',['2.1','2.3.request'],['?'+DP,'?'+REQ], [OBS, DP],
             '逐项回应 Feature、组合行为和事件。绑定 request_hash，必要时增量修改设计稿并提交全文。'),
        task('2.3.confirm','agent','verification-plan','verification_plan',['2.3.offer','2.2'],['?'+VP,'?'+ACC,'?'+REQ,'?'+OBS], [VP, ACC, ACK],
             '逐项核对功能与接口。更新验证稿和验收矩阵。按 confirmation.schema.json 绑定 offer_hash，未对齐须指明返修方。'),
    ]


def definitions():
    judge, audit = checks.definitions()
    tasks = author_tasks() + [judge]
    for group, side in GROUPS.items():
        plan, issues, originals = (DP, DI, ORIGINALS[:3]) if group=='2.4' else (VP, VI, ORIGINALS)
        sources = originals + ['?'+n for n in (plan,issues,REQ,OBS,II,'issues/'+side+'-plan.json','issues/interface.json')]
        if side == 'verification':
            sources += ['?'+ACC]
        options = ['approve', 'revise_'+side+'_plan', 'revise_interface', 'input', 'inconclusive', 'human']
        for i in range(1,4):
            tasks.append(task(group+'.r'+str(i),'review','plan-'+side+'-'+str(i),'plan_reviewer',
                              [checks.JUDGE],sources,[],
                              '独立核对本侧完整方案、问题、功能和接口。复评重点查累计差异和相关条款。',
                              review_options=options,review_group=group))
        tasks.append(task(group,'decision','scheduler','',[group+'.r'+str(i) for i in range(1,4)],[],[],
                          '校验有效多数并执行方案修改或人工决定',review_group=group))
    return tasks + [audit]


def require_quiet(ctx):
    agent_runner.require_quiet_jobs(ctx.block, ctx.state['run_id'])


def _hashes(state, names):
    return {n:a.require_artifact(state,n)['sha256'] for n in names}


def _read(ctx, name):
    return json.loads(a.Store(ctx.block).get(a.require_artifact(ctx.state,name)['sha256']))


def _check_files(ctx, names):
    for name, sha in _hashes(ctx.state, names).items():
        path = a.artifact_path(ctx.run_dir, name)
        if not path.is_file() or path.is_symlink() or a.digest(path.read_bytes()) != sha:
            raise a.HarnessError('方案材料被修改或丢失: '+name)


def carry_plans(state, affected):
    """撤销对齐任务前保留未改侧的最终全文。原始提交和提交摘要始终只读。"""
    tasks = state['tasks']
    for key, names in (('2.1',(DP,)), ('2.2',(VP,ACC))):
        if key in affected or tasks[key]['status']!='DONE':
            continue
        for name in names:
            entry = state['artifacts'].get(name)
            if entry and tasks[entry['task_id']].get('outcome')=='COMPLETE':
                tasks[key]['output_map'][name] = entry


def _check_pair(ctx):
    state=ctx.state
    for key,names in (('2.1',(DP,DI)),('2.2',(VP,VI,ACC))):
        item=state['tasks'][key]
        if (item.get('outcome')!='COMPLETE' or item['status']!='DONE'
                or item.get('basis_hash')!=a.task_basis(state,item)):
            raise a.HarnessError('等待本轮完整有效稿: '+key)
        for name in names:
            entry=a.require_artifact(state,name)
            if entry != item['output_map'].get(name):
                raise a.HarnessError('本轮方案版本不一致: '+name)
    _check_files(ctx,(DP,VP,ACC,DI,VI))


def _binding(state,group):
    # 只绑定该侧实际依赖的正式材料。跨侧正文行为变化由独立判断再次核实。
    names = (DP,DI) if group=='2.4' else (VP,VI,ACC)
    return a.digest([state['baseline']['hash'],_hashes(state,names+(OBS,REQ,II))])


def _eligible(state,group):
    prior = state['tasks'][group].get('approval')
    return bool(prior and prior['binding']==_binding(state,group)
                and not any(i.get('group')==group and not i['resolved'] for i in state['issues'].values()))


def _verify_approvals(ctx):
    for group in GROUPS:
        if ctx.state['tasks'][group]['status']!='DONE' or not _eligible(ctx.state,group):
            raise a.HarnessError('终检缺少同版有效评审通过结论: '+group)
        checks.verify_votes(ctx,group)


def _alignment(ctx,item):
    state=ctx.state
    request,offer,ack=(_read(ctx,n) for n in (REQ,OBS,ACK))
    action=ack['action']
    issues=list(ack['issues'])
    if (action=='accept') != (not issues):
        raise a.HarnessError('确认状态和待修改项不一致')
    known,deltas=checks.alignment_issues(request,offer)
    for author in AUTHORS.values():
        state['tasks'][author].get('plan_history',{}).pop('alignment_feedback',None)
    issues.extend(deltas)
    if any(i['id'] not in known for i in issues):
        raise a.HarnessError('对齐修改意见引用未知的事件或功能')
    if issues:
        scope = action.removeprefix('revise_') if action!='accept' else 'both'
        payloads = {side:dict(recipient=side,alignment_issues=issues) for side in AUTHORS
                    if scope in (side,'both')}
        _return(ctx,item,payloads,'功能或观测约定未一致 '+a.canonical(issues))
        return
    hashes=_hashes(state,(REQ,OBS,DP,VP,ACC))
    receipt=dict(inputs=state['baseline']['hash'], request=hashes[REQ],offer=hashes[OBS],
                 design=hashes[DP],verification=hashes[VP],acceptance=hashes[ACC],
                 events=[e['id'] for e in offer['events']],features=[f['id'] for f in offer['features']])
    ctx.artifact(checks.ALIGNMENT,a.canonical(receipt),item)
    public={k:receipt[k] for k in ('request','offer','events','features')}
    ctx.artifact('issues/interface.json',a.canonical(public),item)
    ctx.artifact(II,a.render('接口对接问题清单',{
        '版本与检查范围':'请求 '+receipt['request']+'，提案 '+receipt['offer'],
        '问题编号与位置':'本轮双方已确认共享功能和观测约定，未遗留接口争议。',
        '现有成果与未完成项':a.json_block(public),
        '问题及影响':'已核对请求与提案中的功能、事件及采样等字段。该记录不代表实现或仿真已通过。',
        '处理状态与评审请求':'设计已提供，验证已逐项确认。按本轮实际约定核查方案与实现。'}),item)
    if state.get('flow') == 'dual':
        checks.check_alignment(ctx.block, state)
        item['frozen'] = _hashes(state, (DP,VP,ACC,REQ,OBS,ACK,checks.ALIGNMENT))
        return
    approvals={}
    for group,side in GROUPS.items():
        pending=[dict(issue_id=i['id'],target=i['target']) for i in state['issues'].values()
                 if i.get('group')==group and not i['resolved']]
        approvals[side]=dict(eligible=_eligible(state,group),pending=pending,
                             snapshot=state['tasks'][group].get('approval',{}).get('snapshot'))
    ctx.artifact(checks.APPROVALS,a.canonical(approvals),item)


def _return(ctx,item,payloads,reason):
    """每个检查点独立限次，所有需改侧共同进入下一轮。"""
    cycles=ctx.state['review_cycles']
    key=item['id']
    count=cycles.get(key,0)
    scope='both' if len(payloads)==2 else next(iter(payloads))
    ctx.decision_record(item,dict(action='revise',verdict=scope,reason=reason))
    for group,side in GROUPS.items():
        if side in payloads and group in ctx.state['tasks']:
            ctx.state['tasks'][group].pop('approval',None)
    policy=ctx.state['baseline']['configs']['workflow']
    signatures=cycles.setdefault(key+'.returns',[])
    signature=a.digest([payloads,_hashes(ctx.state,(REQ,OBS,DP,VP,ACC))])
    if count>=policy['total_repair_limit'] or signatures.count(signature)>=policy['stagnant_repair_limit']:
        ctx.wait(item,'连续返修仍未收敛，请核对原因：'+reason,'iteration')
        return
    signatures.append(signature)
    cycles[key]=count+1
    ctx.invalidate([AUTHORS[s] for s in payloads])
    for side,data in payloads.items():
        target=ctx.state['tasks'][AUTHORS[side]]
        name='feedback/'+a.task_key(target)+'-revision.json'
        ctx.artifact(name,a.canonical(data))
        target['sources'].append(name)
        target.setdefault('plan_history',{})['last_feedback']=ctx.state['artifacts'][name]['sha256']
        if 'alignment_issues' in data:
            target['plan_history']['alignment_feedback']=target['plan_history']['last_feedback']


def _choose(ctx,item,result):
    state=ctx.state
    selected=result['scope']
    orders=[side for group,side in GROUPS.items() if selected in (side,'both') or not _eligible(state,group)]
    for group,side in GROUPS.items():
        if side not in orders:
            checks.verify_votes(ctx,group)
    for group,side in GROUPS.items():
        decision=state['tasks'][group]
        if side in orders:
            decision.pop('approval',None)
            continue
        prior=decision['approval']
        for seat in decision['deps']:
            state['tasks'][seat].update(status='SKIPPED',outcome='REUSED')
        ctx.artifact(prior['report']['name'],a.Store(ctx.block).get(prior['report']['sha256']),decision)
        decision['outcome']='REUSED'
        ctx.complete(decision,prior['snapshot'])
        ctx.decision_record(decision,dict(action='reuse',verdict='approve',snapshot=prior['snapshot'],
                                          reason='本侧材料和功能接口未变，判断 Agent 确认不受影响'))
    ctx.decision_record(item,dict(action='review',verdict='both' if len(orders)==2 else orders[0],
                                  reason=result['reason']))


def _finish_check(ctx,item):
    result=checks.read(ctx,item)
    if item['id']==checks.AUDIT:
        _verify_approvals(ctx)
    action=result['action']
    if action=='input':
        ctx.wait(item,result['reason']+' '+a.canonical(result['spec']),'spec')
        return
    if action=='revise':
        payloads={s:checks.feedback(ctx,item,result,s) for s in AUTHORS if result['scope'] in (s,'both')}
        _return(ctx,item,payloads,result['reason'])
        return
    ctx.state['review_cycles'].pop(item['id'],None)
    ctx.state['review_cycles'].pop(item['id']+'.returns',None)
    if action=='review':
        _choose(ctx,item,result)
    else:
        item['frozen']=_hashes(ctx.state,(DP,VP,ACC,REQ,OBS,ACK,checks.ALIGNMENT,checks.OUTPUTS[checks.AUDIT]))
        ctx.decision_record(item,dict(action='advance',verdict='approve',reason=result['reason']))
    ctx.complete(item,item['record']['sha256'])


def preflight(ctx,key):
    if key=='2.3.request':
        _check_pair(ctx)
    if ctx.state.get('flow') == 'dual':
        if key in ('3.1','3.2'):
            confirmation = ctx.state['tasks']['2.3.confirm']
            frozen = confirmation.get('frozen')
            if not frozen or confirmation['status']!='DONE' or frozen!=_hashes(ctx.state,frozen):
                raise a.HarnessError('双侧对齐版本已失效，请重新对齐')
            _check_files(ctx,frozen)
            checks.check_alignment(ctx.block,ctx.state)
        return
    if key in (checks.JUDGE,checks.AUDIT):
        _check_files(ctx,(DP,VP,ACC,REQ,OBS,ACK,checks.ALIGNMENT))
    if key in (checks.AUDIT,'3.1','3.2'):
        _verify_approvals(ctx)
    if key in ('3.1','3.2'):
        audit=ctx.state['tasks'][checks.AUDIT]
        frozen=audit.get('frozen')
        if not frozen or audit['status']!='DONE' or frozen!=_hashes(ctx.state,frozen):
            raise a.HarnessError('终检批准版本已失效，需要重新评审')
        _check_files(ctx,frozen)


def plan_gate(ctx,group):
    failures=[]
    for k in (AUTHORS[GROUPS[group]],'2.3.request','2.3.offer','2.3.confirm',checks.JUDGE):
        if ctx.state['tasks'][k].get('outcome')!='COMPLETE':
            failures.append('blocked:'+k)
    return {'passed':not failures,'failures':failures,'measures':{}}


def revise(ctx, task_id, decision, gate=None):
    return review.dispatch_batches(ctx,task_id,decision['batches'],ROUTES,'revision',gate=gate)


def finish_plan_review(ctx,item,decision,report):
    """本组有结论即可返工。保留另一组本轮依据，等两组都结束再重置对齐链。"""
    tasks=ctx.state['tasks']
    group=item['id']
    peer=tasks['2.5' if group=='2.4' else '2.4']
    if decision['action']=='advance':
        item['approval']=dict(binding=_binding(ctx.state,group),snapshot=decision['snapshot'],report=report,
                              votes=checks.freeze_votes(ctx,item))
        ctx.complete(item)
    else:
        item.pop('approval',None)
        own={k:v for k,v in decision['batches'].items() if k!='revise_interface'}
        if own and not review.dispatch_batches(ctx,group,own,ROUTES,'revision',local_only=True):
            return
        item.update(status='AWAITING_PEER',pending_revision=decision['batches'].get('revise_interface',[]))
    if peer['status'] not in ('DONE','AWAITING_PEER'):
        return
    waiting=[t for t in (item,peer) if t['status']=='AWAITING_PEER']
    if waiting:
        ids=[key for t in waiting for key in t['pending_revision']]
        if ids:
            revise(ctx,group,{'batches':{'revise_interface':ids}})
        else:
            ctx.invalidate(['2.3.request'])


def review_step(ctx,item):
    group=item['id']
    records=[ctx.state['tasks'][d]['record'] for d in item['deps']]
    gate=plan_gate(ctx,group)
    decision=review.adjudicate(ctx,item,records,gate)
    record=ctx.decision_record(item,decision)
    name,body=a.review_report(group,records,record,gate)
    report=ctx.artifact('docs/'+name+'.md',body,item)
    if decision['action'] in ('advance','revise'):
        finish_plan_review(ctx,item,decision,report)
    elif decision['action']=='human':
        if decision['verdict']=='input':
            reasons = [vote['rationale'] for row in decision['issue_decisions']
                       if row['status']=='confirmed' and row['verdict']=='input'
                       for vote in row['votes'] if vote['attribution']=='input']
            ctx.wait(item,decision['reason']+' '+a.canonical(list(dict.fromkeys(reasons))),'spec')
        else:
            ctx.wait(item,decision['reason'],'decision')
    elif decision.get('recheck'):
        review.recheck(ctx,item,decision)
    else:
        ctx.wait(item,decision['reason'],'decision')


def execute(ctx,item):
    if item['kind']=='decision':
        review_step(ctx,item)
    else:
        finish_agent(ctx,item,agent_runner.execute_task(ctx,item))


def finish_agent(ctx,item,record):
    key=item['id']
    if item['kind']=='review':
        ctx.complete(item,record['sha256'])
        return
    if item.get('outcome')!='COMPLETE':
        notes=record['packet']['notes']
        ctx.wait(item,notes or '本轮方案未完成', 'spec' if notes.lstrip().startswith('SPEC') else 'plan_execution')
        return
    if key in checks.OUTPUTS:
        _finish_check(ctx,item)
        return
    ctx.complete(item,record['sha256'])
    item.pop('issue_id',None)
    item.pop('issue_ids',None)
    if key=='2.3.offer':
        ctx.artifact('docs/验证观测接口约定.md',a.observation_report(_read(ctx,OBS)),item)
    if key=='2.3.confirm':
        _alignment(ctx,item)
        if item['status']!='DONE':
            return
        ctx.state['review_cycles'].pop(key,None)
        ctx.state['review_cycles'].pop(key+'.returns',None)
    ctx.decision_record(item,dict(action='advance',verdict=None,reason='本轮提交已收齐并通过版本检查'))


def on_error(ctx,item,reason):
    category='review_execution' if item['kind'] in ('review','decision') else 'plan_execution'
    ctx.wait(item,reason,category)
