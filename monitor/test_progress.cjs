// node --test monitor/test_progress.cjs
const assert = require('node:assert/strict');
const {test} = require('node:test');
const M = require('./progress/model.js');
const Story = require('./progress/story.js');

const step = (id,status)=>({id,status});
const run = (nodes,changes={})=>({key:'module',block:'chip',run_id:'r1',updated:'t1',
  status:'RUNNING',loops:[],nodes,...changes});
const describe = (nodes,changes)=>M.describe(run(nodes,changes));
const complete = [step('3.4','DONE'),step('4','DONE')];

test('completion and acceptance are independent, including missing verdicts',()=>{
  for (const [acceptance,state] of [['PASS','passed'],['FAIL','failed'],[null,'unknown']]) {
    const item=describe(complete,{status:'COMPLETE',acceptance});
    assert.equal(item.state,state);
    assert.equal(item.done,2);
    assert.equal(item.phase,4);
    assert.equal(M.alert(item),state!=='passed');
    assert.equal(item.groups.at(-1).label,M.states[state].label);
  }
  assert.notEqual(describe(complete,{acceptance:'PASS'}).state,'passed');
  assert.equal(describe(complete,{status:'COMPLETE',acceptance:'PASS',missing_units:1}).state,'offline');
  assert.equal(describe(complete,{status:'UNAVAILABLE'}).state,'offline');
});

test('a mismatched external score keeps PASS visible and triggers a separate alert',()=>{
  const item=describe(complete,{status:'COMPLETE',acceptance:'PASS',external_score:{status:'mismatch'}});
  assert.equal(item.state,'passed');
  assert.equal(M.alert(item),true);
  assert.match(item.externalProblem,/输出/);
  assert.match(M.headline(item)[0],/外测/);
  assert.equal(M.alert(describe(complete,{status:'COMPLETE',acceptance:'PASS',external_score:{status:'pass'}})),false);
});

test('current tasks preserve simultaneous roles without counting the same module twice',()=>{
  const view=describe([step('1','DONE'),step('2.4','REUSED'),step('3.1','RUNNING'),step('3.2','RUNNING'),
    step('3.5.debug','SKIPPED'),step('4','PENDING')]);
  assert.equal(view.state,'active');
  assert.equal(view.phase,1);
  assert.deepEqual(view.now.map(M.idOf),['3.1','3.2']);
  assert.match(M.headline(view)[0],/并行/);
  assert.equal(view.total,5);
  assert.equal(view.done,2);
  assert.equal(view.groups.find(g=>g.idx===3).label,'已跳过');
  assert.equal(M.stageOf({id:'4',unit:'sub'}),1);
  assert.equal(M.stageOf('future-step'),5);
});

test('portfolio and detail use the same priorities and grouping of subtasks',()=>{
  const item=M.describe({key:'x',status:'NEEDS_HUMAN',name:'chip',
    agents:[{id:'2.3.request',step:'2.3',order:1,status:'RUNNING'}],
    gates:[{id:'1',status:'WAITING',order:0}]});
  assert.equal(item.tasks[0].id,'1');
  assert.equal(item.phase,0);
  assert.equal(item.state,'human');
  assert.equal(M.stageOf(item.tasks[1]),1);
  assert.equal(M.describe({agents:[],status:'NOT_STARTED'}).state,'idle');
  assert.equal(describe([step('3.3','INFRA_ERROR')]).state,'error');
  assert.equal(describe([step('3.3','PAUSED')],{status:'PAUSED'}).state,'paused');
  assert.equal(describe([step('3.3','READY')],{status:'READY'}).state,'ready');
  assert.equal(describe([step('3.3','RUNNING')],{health:{phase:'timeout'}}).state,'error');
});

test('no speculative motion on poll, missing steps, failed previous stage or new run',()=>{
  const start=describe([step('3.2','RUNNING')]);
  const next=describe([step('3.2','DONE'),step('3.4','RUNNING')]);
  assert.deepEqual(M.movement(start,next),{from:1,to:2});
  assert.equal(M.movement(start,start),null);
  assert.equal(M.movement(next,start),null);
  assert.equal(M.movement(start,describe([step('3.5','RUNNING')])),null);
  assert.equal(M.movement(start,describe([step('3.2','FAIL'),step('3.4','RUNNING')])),null);
  assert.equal(M.movement(start,describe(next.tasks,{run_id:'r2'})),null);
  assert.equal(M.movement(start,describe(next.tasks,{key:'other'})),null);
  assert.equal(M.movement(start,describe(next.tasks,{status:'READY',nodes:[step('3.2','DONE'),step('3.4','READY')]})),null);
});

test('a reverse movement requires an actual new edge to the observed destination',()=>{
  const source=describe([step('3.5','RUNNING')]);
  const nodes=[step('3.1','RUNNING')];
  const loops=[{edges:[['3.5','3.1']]}];
  assert.deepEqual(M.movement(source,describe(nodes,{loops})),{from:3,to:1,returning:true});
  assert.equal(M.movement(source,describe(nodes)),null);
  assert.equal(M.movement(source,describe(nodes,{loops:[{edges:[['3.5','3.3']]}]})),null);
  assert.equal(M.movement(describe(source.tasks,{loops}),describe(nodes,{loops})),null);
});

test('mixed snapshot evidence is never joined across checkpoints',()=>{
  const status=run([]);
  assert.ok(M.common(status,{run_id:'r1',updated:'t1'}));
  assert.equal(M.common(status,{run_id:'r2',updated:'t1'}),false);
  assert.equal(M.common(status,{run_id:'r1',updated:'t2'}),false);
  assert.equal(M.common(status,null),false);
});

function issueSample() {
  const batch_id='B1', issue_id='I1';
  const point={id:'P1',requirement_id:'R1',behavior:'停顿时保持'};
  const item={batch_id,origin:'audit',closed:true,edges:[['3.5','3.1'],['3.5','3.2']],
    files:[],issues:{before:1,resolved:1,added:1,remaining:1},after:'再次退回'};
  const status=run(complete,{loops:[item],collab:{
    batches:[{batch_id,issues:[{issue_id,root_cause:'没覆盖停顿',point_id:'P1',suggested_side:'design'}]}],
    messages:[{batch_id,design:{actions:[{issue_id,action:'no_change',reason:'无需改动'}]},
      verification:{actions:[{issue_id,action:'fix',reason:'增加检查'}]}}],
    workspace:{pool:[{batch_id,issue_id,status:'verified',owners:['verification']}],events:[
      {batch_id:'B2',issue_id,op:'claim',side:'design'},{batch_id,issue_id,op:'claim',side:'verification'},
      {batch_id,issue_id,op:'submit',side:'system'}]},
    audits:[{batch_id,round:1,points:[{...point,verdict:'FAIL'}]},
      {batch_id:'B2',round:2,points:[{...point,verdict:'PASS'}]}]
  }});
  return {status,item};
}

test('actual claim is distinct from recommendation, dispatch and no-change response',()=>{
  const {status,item}=issueSample();
  const s=Story.project(status,item,0);
  assert.equal(s.items.length,1);
  assert.equal(s.items[0].assignment,'验证侧认领');
  assert.equal(s.items[0].response,'增加检查');
  assert.equal(s.items[0].issue.trace.length,2);
  assert.equal(s.items[0].verified,true);
  assert.equal(s.items[0].issue.after.verdict,'PASS');
  assert.equal(s.items[0].diagram,undefined);
  assert.match(s.note,/新问题/);
  assert.equal(s.tone,'amber');
  assert.deepEqual(s.transfers,[true,true]);
});

test('only an immediately subsequent audit of the same requirement supplies a recheck',()=>{
  const {status}=issueSample();
  status.collab.audits[1].round=3;
  assert.equal(M.issueRecords(status)[0].after,undefined);
  status.collab.audits[1].round=2;
  status.collab.audits[1].points[0].requirement_id='other';
  assert.equal(M.issueRecords(status)[0].after,undefined);
});

test('open, submitted, and closed reviews never invent a verified result',()=>{
  const {status,item}=issueSample();
  item.closed=false;item.edges=[];item.files=null;item.issues=null;item.after=null;
  status.collab.workspace={pool:[],events:[]};status.collab.messages=[];
  let s=Story.project(status,item,0);
  assert.deepEqual(s.transfers,[false,false]);
  assert.equal(s.items[0].verified,false);
  assert.equal(s.items[0].assignment,'尚无认领记录');
  status.collab.workspace.pool.push({batch_id:'B1',issue_id:'I1',status:'pending_verification',owners:['verification']});
  s=Story.project(status,item,0);
  assert.equal(s.items[0].state,'等待复验');
  assert.equal(s.items[0].submitted,true);
  assert.deepEqual(s.transfers,[true,false]);
  assert.equal(s.items[0].verified,false);
  const classic=Story.project(run([]),{closed:true,edges:[['3.5','3.1']],after:'退回设计',files:null},0);
  assert.equal(classic.result,'已完成复评');
  assert.equal(classic.good,false);
  assert.notEqual(classic.tone,'green');
  assert.equal(classic.files.length,0);
});
