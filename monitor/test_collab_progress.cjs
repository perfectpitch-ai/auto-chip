const {test}=require('node:test');
const assert=require('node:assert/strict');
const C=require('./progress/collab-model.js'),M=require('./progress/model.js');
const source=(extra={})=>({flow:'collab',run_id:'r',updated:'t',nodes:[],loops:[],collab:{},status:'RUNNING',...extra});
const report=(extra={})=>({run_id:'r',updated:'t',items:[],...extra});
const call=(task,offset_ms,active_ms,attrs={})=>({task,step:task,agent:true,offset_ms,active_ms,attempt:1,
  input:40,output:10,requests:2,completed:2,partial:false,...attrs});

test('Collab business phases keep criteria, reviewers, failed branch and acceptance together with their gates',()=>{
  const ids=[['1','2.criteria'],['3.1','3.2','3.sync','3.plan.gpt','3.plan.gemini','3.plan'],
    ['3.3','3.4','3.mutants','3.mutation'],['3.5.debug','3.5.audit','3.5','3.exit.gpt','3.exit.gemini','3.exit','4']];
  ids.forEach((set,i)=>set.forEach(key=>assert.equal(C.phaseOf(key),i,key)));
  assert.equal(C.phaseOf('new-task'),-1);
});

test('Concurrent author spans are merged, retries are kept, non-agent tasks add time only',()=>{
  const tasks=[call('3.1',0,10),call('3.2',4,8),call('3.2',20,3,{attempt:2}),call('3.sync',24,1,{agent:false})];
  const extra=[call('3.5.audit',33,8)];
  const a=C.analysis(M.describe(source()),report({stages:[{id:'3',steps:[{id:'3.1',tasks:[...tasks,...extra]}]}]}));
  assert.equal(a.groups[1].active,16);
  assert.equal(a.groups[1].parallel,6);
  assert.equal(a.groups[1].usage.total,150);
  assert.equal(a.groups[3].active,8);
  assert.equal(a.totals.usage.total,200);
  assert.equal(a.totals.active,24);
  assert.equal(C.union([...tasks].reverse()),16);
});
test('Missing tokens and missing time stay unknown, partial reports and real zero are distinct',()=>{
  const cli=call('3.1',null,null,{input:null,output:null,source:'cli',cli_input:104,cli_output:8,partial:true});
  assert.equal(C.collect([cli]).usage.total,null);
  assert.equal(C.collect([cli]).active,null);
  assert.equal(C.collect([cli]).incomplete,true);
  const known=call('3.2',0,0,{input:0,output:0});
  assert.equal(C.collect([known]).usage.total,0);
  const u=C.collect([known,cli,call('3.plan.gpt',0,6,{output:null,partial:true,completed:1})]).usage;
  assert.deepEqual([u.jobs,u.reported,u.input,u.output,u.total,u.partial,u.cli],[3,1,40,0,40,true,1]);
});
test('Ignore stale timestamps and run IDs and only match the dispatch at the exact attempt',()=>{
  const tasks=[call('3.4',0,12,{started_at:'start',attempt:2,agent:false})];
  const m=report({stages:[{steps:[{tasks}]}]});
  const log=report({items:[{id:'3.4-a1',task:'3.4',attempt:1,at:'start',status:'FAIL'}]});
  const view=M.describe(source());
  assert.equal(C.analysis(view,m,log).all[0].entry,null);
  assert.equal(C.analysis(view,m,log).gates[0].metric,null);
  assert.equal(C.analysis(view,{...m,run_id:'other'},{...log,updated:'stale'}).gates.length,0);
  assert.equal(C.analysis(view,{...m,updated:'x'},log).all.length,0);
});
test('Gate history preserves separate rounds, reviewer opinions and a program return to one author',()=>{
  const first={stage:'plan',round:1,verdict:'FAIL',issues:[{}],reports:{gpt:{verdict:'FAIL'}}};
  const second={stage:'plan',round:2,verdict:'PASS',issues:[],reports:{gpt:{verdict:'PASS'}}};
  const state=source({collab:{reviews:[first,second]},loops:[{batch_id:'b',edges:[['3.plan','3.2']],closed:true}]});
  const log=report({items:[{task:'3.plan',status:'ENDED',round:1,batch_id:'b',decision:{action:'repair'}},
    {task:'3.2',round:2,status:'COMPLETE',batch_id:'b'},{task:'3.plan',status:'DONE',round:2,decision:{action:'advance'}}]});
  const rows=C.trail(state,log,[]);
  assert.equal(rows.length,2);
  assert.equal(rows[0].review,first);
  assert.equal(rows[0].state,'退回');
  assert.equal(rows[0].loop,0);
  assert.equal(rows[1].review,second);
  assert.equal(rows[1].state,'通过');
  assert.equal(C.judgment(state,log.items[1]).state,'已完成');
});
test('Human checkpoint, continuation and missing dispatch are never converted to a manual approval',()=>{
  const history=source({status:'NEEDS_HUMAN',collab:{reviews:[{stage:'exit',round:3,verdict:'PASS',reports:{},issues:[]}]}});
  const log=report({items:[{task:'3.exit',status:'WAITING',round:3}],controls:[{kind:'human_required',task:'3.exit'},{kind:'human_resolution',recorded:false}]});
  const rows=C.trail(history,log,[]);
  assert.equal(rows[0].state,'待人工确认');
  assert.equal(rows[1].state,'转人工');
  assert.equal(rows[2].title,'恢复运行');
  assert.equal(C.trail(history,null,[])[0].state,'报告通过');
  assert.equal(C.judgment(source({status:'COMPLETE'}),{task:'4',status:'DONE'}).state,'已结束');
});
test('A single audit report stays attached to its own attempt and a returned phase retains its history',()=>{
  const audit={round:2,attempt:5,verdict:'FAIL',points:[{id:'one'}]};
  const view=M.describe(source({nodes:[{id:'3.2',status:'RUNNING'},{id:'3.4',status:'PENDING'}],
    collab:{audits:[audit]},loops:[{edges:[['3.5','3.2']],closed:false}]}));
  const a=C.analysis(view,report({stages:[{steps:[{tasks:[call('3.4',100,10)]}]}]}),
    report({items:[{task:'3.5.audit',round:2,attempt:4,status:'ENDED'}]}));
  assert.equal(a.gates.length,2);
  assert.equal(a.gates[0].audit,undefined);
  assert.equal(a.gates[1].audit,audit);
  assert.deepEqual(a.pending,[3,1]);
  assert.equal(a.groups[2].label,'等待复验');
});

test('Review evidence requires the same requirement and check, and never crosses a baseline',()=>{
  const review={stage:'plan',round:2,verdict:'FAIL',issues:[]};
  const a={id:'A',requirement_id:'R1',check_ids:['V1'],verdict:'PASS'};
  const b={...a,id:'B',requirement_id:'R2'};
  const c={...a,id:'C',check_ids:['V2']};
  const status=source({collab:{reviews:[review],audits:[{round:3,points:[a,b,c]}]}});
  assert.deepEqual(C.relatedPoints(status,review,{requirement_id:'R1',check_ids:['V1']}).points,[a]);
  assert.equal(C.relatedPoints(status,{...review,round:4},a),null);
  assert.equal(C.relatedPoints(status,review,{requirement_id:'R1'}),null);
  assert.equal(C.judgment(status,{task:'3.plan',round:2,prior_baseline:true,status:'ENDED'}).review,undefined);
});
