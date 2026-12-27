"""Append-only regression at the pre-review checkpoint. Never reuse across a baseline change."""
import copy
import json

from capabilities import artifacts as a
from capabilities.eda import eda_runner, execution_matrix


def schedule(ctx,config,seeds):
    state=ctx.state
    if (not state or state['status'] not in ('READY','PAUSED') or state.get('approved_snapshot')
            or state.get('seed_extension') or state['tasks']['3.4']['status']!='DONE'
            or any(t['status']=='RUNNING' for t in state['tasks'].values())
            or any(not p['resolved'] for p in state['issues'].values())):
        raise a.HarnessError('仅能在 3.4 完成、无未决问题且 3.5 尚未批准的检查点追加种子')
    if not seeds or not isinstance(seeds,list):
        raise a.HarnessError('追加种子不能为空')
    if state.get('workflow_id') == 'infinity':
        from capabilities.infinity import TERMINAL
        if state['infinity']['stages'][-1]['status'] not in TERMINAL:
            raise a.HarnessError('先完成当前 Infinity 委托，再在阶段边界追加种子')
    ctx.check_versions()
    eda_runner.require_quiet_jobs(ctx.block,state['run_id'])
    from capabilities.agents import agent_runner
    agent_runner.require_quiet_jobs(ctx.block,state['run_id'])
    gate=eda_runner.acceptance_gate(ctx.block,state)
    if not gate['passed']:
        raise a.HarnessError('原执行证据未通过重算，拒绝增量复用')
    store=a.Store(ctx.block)
    spec=json.loads(store.get(state['artifacts']['contracts/acceptance.json']['sha256']))
    extra=copy.deepcopy(state.get('additional_seeds',{}))
    extra.setdefault(a.identifier(config),[]).extend(seeds)
    execution_matrix.combinations(spec,dict(state,additional_seeds=extra))
    old=state['tasks']['3.4']
    prior={k:entry for k,entry in old['output_map'].items() if k.startswith('evidence/raw/')}
    for entry in prior.values():
        store.get(entry['sha256'])
    record=dict(config=config,seeds=list(seeds),baseline=state['baseline']['hash'],
                framework=state['baseline']['framework_hash'],fingerprint=eda_runner.source_fingerprint(state),
                integration=state['artifacts']['evidence/integration.json']['sha256'],
                prior_report=state['artifacts']['evidence/regression.json']['sha256'],
                previous_attempt=old['attempt'],at=a.now())
    ctx.invalidate(['3.4'])
    state['additional_seeds']=extra
    state.setdefault('seed_history',[]).append(record)
    state['seed_extension']=dict(record,prior_evidence=prior)
    state['review_cycles'].pop('3.5',None)
    state['status']='READY'
    ctx.save('seed_extension_scheduled')
    return {'status':'READY','next':'3.4','additional_seeds':extra,'reuse':record}


def run_extension(block,framework,state,task,run):
    request=state['seed_extension']
    store=a.Store(block)
    if (request['baseline']!=state['baseline']['hash']
            or request['framework']!=state['baseline']['framework_hash']
            or request['integration']!=state['artifacts']['evidence/integration.json']['sha256']
            or request['fingerprint']!=eda_runner.source_fingerprint(state)
            or request['previous_attempt']+1!=task['attempt']):
        raise a.HarnessError('复用条件改变，需重跑回归')
    previous=json.loads(store.get(request['prior_report']))
    if previous['source_fingerprint']!=request['fingerprint'] or previous['status']!='PASS':
        raise a.HarnessError('旧执行与当前工程不匹配')
    for item in request['prior_evidence'].values():
        store.get(item['sha256'])
    pairs=[(request['config'], seed) for seed in request['seeds']]
    partial,entries=run(block,framework,state,task,combinations=pairs)
    if request['prior_evidence'].keys() & entries.keys():
        raise a.HarnessError('增量回归出现证据路径冲突')
    entries.update(request['prior_evidence'])
    merged=dict(partial,reports=previous['reports']+partial['reports'],
                reuse={k:v for k,v in request.items() if k!='prior_evidence'})
    result=eda_runner.save_result(block,state,task,merged,entries)
    state.pop('seed_extension')
    return result
