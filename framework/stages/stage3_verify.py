"""阶段 3：实现与修复 → 可选执行 → 结果评审。

3.1/3.2 同一任务承担初次实现和后续修复；无 3.6/3.7。
所有非评审异常都记录后进入 3.5；3.4 只负责形成可交接记录。
"""
import json
from core import artifacts as a, agent_runner, eda_runner, review
from .stage1_input import ORIGINALS, task
from .stage2_plan import DP, VP, OBS, ACC, feedback_for, revise

DESIGN_ISSUES = 'docs/设计实现问题清单.md'
VERIFICATION_ISSUES = 'docs/验证实现问题清单.md'


def definitions():
    items = [
        task('3.1','agent','design-impl','design_impl',['2.4','2.5'],[DP],
             ['engineering/design/*',DESIGN_ISSUES], '按已评审的详细设计方案实现 RTL 与观测适配；阻塞记录后进入 3.5。'),
        task('3.2','agent','verification-impl','verification_impl',['2.4','2.5'],[VP],
             ['engineering/verification/*',VERIFICATION_ISSUES], '按已评审验证方案实现参考模型、激励、检查器、自检与覆盖采集；阻塞送 3.5。'),
        task('3.3','eda','executor','',['3.1','3.2'],['engineering:*',VP,ACC],[],
             '构建、连接与观测语义检查、验证环境自检；通过才进入 3.4，其余送 3.5。'),
        task('3.4','eda','executor','',['3.3'],['engineering:*',VP,ACC,'?input:verification_constraints'],[],
             '执行验证与回归；任何结束状态在保存执行结果与覆盖率信息后进入 3.5。'),
    ]
    sources=ORIGINALS+['?'+DP,'?'+VP,'?'+OBS,'?'+ACC,'engineering:*','evidence:*','repairs:*',
                       '?'+DESIGN_ISSUES,'?'+VERIFICATION_ISSUES,
                       '?issues/design-impl.json','?issues/verification-impl.json',
                       '?docs/构建与接口检查记录.md','?docs/验证环境自检记录.md',
                       '?docs/执行结果报告.md','?docs/覆盖率报告.md']
    for i in range(1,4):
        items.append(task('3.5.r'+str(i),'review','result-'+str(i),'result_reviewer',
                          ['3.1','3.2','3.3','3.4'],sources,[],
                          '独立审查本轮现有材料。实现/检查未完成也应审查；未执行不得视为通过。',
                          review_options=['ready','design','verification','input','revise_design_plan',
                                          'revise_verification_plan','revise_interface','inconclusive','human'],review_group='3.5'))
    items.append(task('3.5','decision','scheduler','',['3.5.r1','3.5.r2','3.5.r3'],[],[],
                      '结果评分、归因、投票与停止条件判断',review_group='3.5'))
    return items


def require_quiet(ctx):
    agent_runner.require_quiet_jobs(ctx.block,ctx.state['run_id'])
    eda_runner.require_quiet_jobs(ctx.block,ctx.state['run_id'])


def implementation_problem(ctx,item,reason):
    side='design' if item['id']=='3.1' else 'verification'
    name=DESIGN_ISSUES if side=='design' else VERIFICATION_ISSUES
    value={'task_id':item['id'],'attempt':item['attempt'],'basis_hash':item['basis_hash'],
           'outcome':item.get('outcome'),'reason':reason}
    ctx.artifact('issues/'+side+'-impl.json',a.canonical(value),item)
    if name not in item.get('output_map',{}):
        ctx.artifact(name,a.issue_document(name[5:-3],item,reason or '未报告阻塞'),item)
    if item.get('mode')=='repair':
        repair='docs/设计修复记录.md' if side=='design' else 'docs/验证修复记录.md'
        if repair not in item.get('output_map',{}):
            ctx.artifact(repair,a.issue_document(repair[5:-3],item,reason or '本轮修复未提交完整工程'),item)
    # Both implementations may finish independently, but incomplete engineering
    # must not be executed or silently replaced by the previous passing revision.
    if item.get('outcome')!='COMPLETE':
        for key in ('3.3','3.4'):
            ctx.state['tasks'][key].update(status='SKIPPED',outcome='NOT_RUN')


def execution_documents(ctx,item):
    result=item['result']
    if item['id']=='3.3':
        names=['构建与接口检查记录','验证环境自检记录']
    else:
        names=['执行结果报告','覆盖率报告']
    version={'task_id':item['id'],'attempt':item['attempt'],'basis_hash':item['basis_hash'],
             'source_fingerprint':result['source_fingerprint']}
    reports=result.get('reports',[])
    checks=[dict(tool=r['tool'],**c) for r in reports for c in r['result']['checks']]
    selftests=[dict(tool=r['tool'],**c) for r in reports for c in r['result']['selftests']]
    coverage=[dict(tool=r['tool'],**c) for r in reports for c in r['result']['coverage']]
    acc=ctx.state['artifacts'].get(ACC)
    spec=json.loads(a.Store(ctx.block).get(acc['sha256'])) if acc else {}
    limitations={'status':result['status'],'reason':result.get('reason',''),
                 'collected_tools':[r['tool'] for r in reports],
                 'missing_tools':sorted(set(['build','verification_selftest'] if item['id']=='3.3' else spec.get('required_tools',[]))-{r['tool'] for r in reports})}
    evidence={n:e['sha256'] for n,e in item.get('output_map',{}).items() if n.startswith('evidence/')}
    if item['id']=='3.3':
        contents={
            '构建与接口检查记录':{
                '工程版本与配置':a.json_block(version),
                '构建结果':a.json_block([r for r in reports if r['tool']=='build']),
                '连接与观测语义检查':a.json_block(checks),
                '失败和未执行项':a.json_block(limitations),
                '执行证据与交接':a.json_block(evidence)},
            '验证环境自检记录':{
                '环境版本与范围':a.json_block(version),
                '自检和错误注入安排':a.json_block(spec.get('required_selftests',[])),
                '预期与实际诊断':a.json_block(selftests),
                '失败和未执行项':a.json_block(limitations),
                '执行证据与交接':a.json_block(evidence)}}
    else:
        contents={
            '执行结果报告':{
                '版本与执行范围':a.json_block(version),
                '启动和结束状态':a.json_block({'status':result['status'],'at':a.now(),'collected_tool_count':len(reports)}),
                '检查结果':a.json_block(checks),
                '异常与未执行项':a.json_block(limitations),
                '现有证据清单':a.json_block(evidence),
                '交接完整性与限制':'本轮可获取信息已保存；缺失与异常见上文。由 3.5 判断满足情况与下一步。'},
            '覆盖率报告':{
                '版本与配置':a.json_block(version),
                '代码覆盖率':a.json_block([c for c in coverage if c['kind']=='code']),
                '功能覆盖率':a.json_block([c for c in coverage if c['kind']=='functional']),
                '约束门槛与差距':a.json_block({'targets':spec.get('coverage_targets',[]),'actual':coverage}),
                '排除项与依据':'仅使用原始验证约束及已批准验证方案中的排除项；本报告没有新增授权排除项。',
                '采集状态与证据':a.json_block({'execution':limitations,'evidence':evidence,'missing':'缺失采集数据不记为 0% 或通过'})}}
    for name in names:
        ctx.artifact('docs/'+name+'.md',a.render(name,contents[name]),item)
    # Freeze what is available, even when no EDA process could start.
    snapshot={'task_id':item['id'],'attempt':item['attempt'],'basis_hash':item['basis_hash'],
              'artifacts':{n:e for n,e in ctx.state['artifacts'].items() if n.startswith(('evidence/','docs/'))
                           and '评审' not in n and '评分' not in n}}
    ctx.artifact('evidence/handoff-'+a.task_key(item)+'.json',a.canonical(snapshot),item)


def schedule_repair(ctx,side,manual_feedback=None,issue_id=None,records=None,gate=None):
    """修复重用实现角色与会话，任务 attempt 递增；每次派发计一次尝试。"""
    gate=gate or eda_runner.acceptance_gate(ctx.block,ctx.state)
    records=records or [ctx.state['tasks'][k]['record'] for k in ('3.5.r1','3.5.r2','3.5.r3') if 'record' in ctx.state['tasks'][k]]
    votes=[r['packet']['review'] for r in records if r['packet']['review']['verdict']==side]
    checks=sorted({k for v in votes for k in v['check_ids']}) or gate['failures']
    refs=sorted({k for v in votes for k in v['feedback']['requirement_ids']})
    issue=ctx.state['issues'].get(issue_id) if issue_id else review.identify_issue(ctx.state['issues'],checks,refs)
    if not issue:
        raise a.HarnessError('修复缺少有效问题编号')
    reason=review.stop_reason(issue)
    if reason:
        ctx.wait(ctx.state['tasks']['3.5'],reason,'iteration')
        return False
    if manual_feedback is not None:
        obs=ctx.state['artifacts'].get(OBS)
        contract=json.loads(a.Store(ctx.block).get(obs['sha256'])) if obs else {'events':[]}
        fb=review.sanitize(manual_feedback,a.original_requirement_ids(ctx.block,ctx.state),contract,issue['id'],side)
    else:
        fb=feedback_for(ctx,records,side,side,issue['id'])
    source='3.1' if side=='design' else '3.2'
    key='feedback/'+a.task_key(ctx.state['tasks'][source])+'-repair.json'
    ctx.artifact(key,a.canonical(fb))
    ctx.invalidate([source])
    target=ctx.state['tasks'][source]
    target.update(mode='repair',issue_id=issue['id'])
    target['sources']=[DP if side=='design' else VP,key,'engineering/'+side+':*',
                       '?docs/设计修复记录.md' if side=='design' else '?docs/验证修复记录.md']
    repair='docs/设计修复记录.md' if side=='design' else 'docs/验证修复记录.md'
    if repair not in target['outputs']:
        target['outputs'].append(repair)
    target['purpose']='依据已批准方案、当前本侧代码及受控反馈修复；保留问题与修复记录，不改变原始要求或检查门槛。'
    issue['last_measures']=gate['measures']
    return True


def result_review(ctx,item):
    records=[ctx.state['tasks'][d]['record'] for d in item['deps']]
    gate=eda_runner.acceptance_gate(ctx.block,ctx.state)
    # Tasks that never reached execution are first-class evidence, not omitted inputs.
    for key in ('3.1','3.2'):
        blocked=ctx.state['tasks'][key].get('outcome')!='COMPLETE'
        gate['measures']['blocked:'+key]=0 if blocked else 100
        if blocked:gate['failures'].append('blocked:'+key)
    gate['passed']=not gate['failures']
    for issue in ctx.state['issues'].values():
        review.evaluate_progress(issue,gate)
    cycle=ctx.state['review_cycles'].get('3.5',0)
    decision=review.tally(records,'3.5',gate,cycle,ctx.state['baseline']['configs']['workflow'])
    # A fixed blocker remains a stop even if a reviewer renames it or proposes
    # another supplement. A genuinely resolved issue is closed before this check.
    reasons=[review.stop_reason(i) for i in ctx.state['issues'].values() if not i['resolved']]
    reasons=[r for r in reasons if r]
    if reasons and not (decision['action']=='advance' and gate['passed']):
        decision.update(action='human',reason='；'.join(reasons))
    record=ctx.decision_record(item,decision)
    name,body=a.review_report('3.5',records,record,gate)
    ctx.artifact('docs/'+name+'.md',body,item)
    action=decision['action']
    if action=='advance':
        for issue in ctx.state['issues'].values():
            issue.update(resolved=True,awaiting_evaluation=False)
        # Freeze the actual container tool entry and configured adapter sources
        # along with engineering, so delivery does not point to a mutable host script.
        ctx.artifact('replay/tool_driver.py',(ctx.framework/'tools/tool_driver.py').read_bytes(),item)
        for path in sorted((ctx.framework/'adapters').rglob('*')):
            if path.is_file():
                raw=a.safe_file(ctx.framework/'adapters',str(path.relative_to(ctx.framework/'adapters'))).read_bytes()
                ctx.artifact('replay/adapters/'+str(path.relative_to(ctx.framework/'adapters')),raw,item)
        ctx.artifact('replay/README.md',
            '# 固定工具执行入口\n\n在原有镜像中运行 python3 /harness-tools/tool_driver.py。\n'
            '只读挂载本目录到 /harness-tools、adapters/ 到 /adapters，冻结工程到 /source，\n'
            '对应 evidence/raw/ 中的 job.json 到 /job/job.json；创建新可写 /work。\n'
            '镜像、网络和资源配置见 replay.json。工具重放生成新结果，不改本交付验收结论。\n',item)
        ctx.complete(item)
        ctx.state['approved_snapshot']=a.freeze_manifest(ctx.block,ctx.state)
    elif action=='human':
        ctx.wait(item,decision['reason'],'input' if decision['verdict']=='input' else 'decision')
    elif action=='repair':
        schedule_repair(ctx,decision['verdict'],records=records,gate=gate)
    elif action=='revise':
        revise(ctx,item['id'],records,decision['verdict'])
    elif action=='supplement':
        ctx.state['review_cycles']['3.5']=cycle+1
        blocked=[k for k in ('3.1','3.2') if ctx.state['tasks'][k].get('outcome')!='COMPLETE']
        ctx.invalidate(blocked or ['3.3'])


def execute(ctx,item):
    if item['kind']=='decision':
        result_review(ctx,item)
    elif item['kind'] in ('agent','review'):
        record=agent_runner.execute_task(ctx,item)
        if item['kind']=='agent':
            implementation_problem(ctx,item,record['packet']['notes'])
        ctx.complete(item,record['sha256'])
        ctx.decision_record(item,{'action':'review' if item.get('outcome')!='COMPLETE' else 'advance',
                                 'verdict':None,'reason':'本侧提交已记录；语义与责任由结果评审判断'})
    else:
        contract={k:item[k] for k in ('id','role','kind','attempt','outputs')}
        contract.update(basis_hash=item['basis_hash'],purpose=item['purpose'],
                        input_files=a.allowed_sources(ctx.state,item),review_options=[],submission_correction=None)
        a.validate(contract,a.read_json(ctx.framework/'schemas/task.schema.json'))
        a.write_json(a.task_directory(ctx.block,ctx.state,item)/'task.json',contract)
        if item.get('resource_blocker'):
            raise a.HarnessError(item['resource_blocker'])
        result,entries=(ctx.eda_backend or eda_runner.run)(ctx.block,ctx.framework,ctx.state,item)
        item.update(result=result,outcome=result['status'])
        ctx.publish(item,entries)
        execution_documents(ctx,item)
        ctx.complete(item)
        if item['id']=='3.3' and result['status']!='PASS':
            ctx.state['tasks']['3.4'].update(status='SKIPPED',outcome='NOT_RUN')
        ctx.decision_record(item,{'action':'advance' if item['id']=='3.3' and result['status']=='PASS' else 'review',
                                 'verdict':None,'reason':'现有执行记录已保存，可以交接；结果是否满足要求由 3.5 判断'})


def on_error(ctx,item,reason):
    if item['kind'] in ('review','decision'):
        ctx.wait(item,reason,'review_execution')
    elif item['kind']=='agent':
        item.update(outcome='BLOCKED',error=reason)
        implementation_problem(ctx,item,reason)
        ctx.complete(item)
        ctx.decision_record(item,{'action':'review','verdict':None,'reason':'实现或修复受阻，问题记录已交给 3.5'})
    else:
        # Catastrophic runner failures still retain a minimal handoff. Ordinary
        # tool failures are handled by eda_runner and preserve collected reports.
        result,entries=eda_runner.failure_result(ctx.block,ctx.state,item,reason)
        item.update(result=result,outcome=result['status'],error=reason)
        ctx.publish(item,entries)
        execution_documents(ctx,item)
        ctx.complete(item)
        if item['id']=='3.3':
            ctx.state['tasks']['3.4'].update(status='SKIPPED',outcome='NOT_RUN')
        ctx.decision_record(item,{'action':'review','verdict':None,'reason':'执行异常已保存，统一进入 3.5 判断'})
