const {test}=require('node:test');
const assert=require('node:assert/strict');
const K=require('./progress/cards-model.js');
const S=require('./progress/space-model.js');
const M=require('./progress/model.js');

const at=t=>new Date(t).toISOString();
const stamp={run_id:'r',updated:'checkpoint'};
const job=(task,t,active_ms=8,attempt=1,extra={})=>({task,step:task,started_at:at(t),attempt,offset_ms:t,
  active_ms,agent:true,input:11,output:4,...extra});
const row=({task,started_at:time,attempt},extra={})=>({id:task+'-a'+attempt,task,attempt,at:time,status:'DONE',...extra});
const gate=(batch_id,from='3.5',to='3.2')=>({batch_id,closed:true,edges:[[from,to]],steps:[[to],[from]]});
function read(phases,jobs=[],items=jobs.map(t=>row(t)),options={}){
  const {deps={},status={},missing=[],stale=[],nodes=[],flow={}}=options;
  const frozen=phases.map((name,i)=>({name:'阶段 '+(i+1),tasks:name.split(',')}));
  const graph=frozen.flatMap(g=>g.tasks.map(id=>({id,task:id,step:id,status:'DONE',role:'agent',deps:deps[id]||[]})));
  const base={flow:'collab',status:'RUNNING',key:'a',nodes:graph,task_graph:graph,phases:frozen,collab:{},...status};
  if(nodes.length)base.nodes=nodes;
  const view=M.describe({...stamp,...base});
  const reports={metrics:{...stamp,stages:[{steps:[{tasks:jobs}]}]},interactions:{...stamp,items}};
  for(const key of stale)reports[key].updated='previous';
  for(const key of missing)delete reports[key];
  view.reports=reports;
  return K.walk(S.build(M.describe({...base,run:stamp.run_id,...flow}),view));
}

test('two trips back produce three distinct visits to each affected phase and exact per-attempt approvals',()=>{
  const steps=[['1'],['3.2','3.4','3.5'],['3.2','3.4','3.5'],['3.2','3.4','3.5','4']];
  const jobs=[],items=[];
  for(const [round,tasks] of steps.entries())for(const task of tasks){
    const t=job(task,jobs.length*20,8,round||1);
    jobs.push(t);
    const undo=task==='3.5'&&round<3;
    items.push(row(t,{round:round||1,batch_id:undo?'b'+round:null,
      status:task==='3.4'&&round===1?'FAIL':'DONE',decision:undo?{action:'repair'}:null}));
  }
  const a=read(['1','3.2','3.4','3.5,4'],jobs,items,{status:{
    status:'COMPLETE',acceptance:'PASS',loops:[gate('b1'),gate('b2')]}});
  assert.equal(a.passes,3);
  assert.deepEqual(a.cards.map(c=>c.group.i),[0,1,2,3,1,2,3,1,2,3]);
  assert.deepEqual(a.cards.map(c=>c.round),[1,1,1,1,2,2,2,3,3,3]);
  assert.deepEqual(a.cards.filter(c=>c.back).map(c=>[c.i,c.back.i]),[[3,0],[6,1]]);
  assert.deepEqual(a.cards.filter(c=>c.enter).map(c=>c.enter.i),[0,1]);
  assert.deepEqual(a.cards.filter(c=>c.group.i===2).map(c=>c.visit),[1,2,3]);
  assert.equal(a.cards[2].label,'未通过');
  assert.equal(a.cards[2].items[0].gate.metric.attempt,1);
  assert.equal(a.cards[8].items[0].gate.metric.attempt,3);
  assert.equal(a.cards[9].items[0].gate.loop,-1);
  assert.equal(a.cards.at(-1).label,'验收通过');
  assert.equal(a.locate(a.cards[2].items[0].id),a.cards[2].first);
  assert.equal(new Set(a.events.map(e=>e.id)).size,jobs.length);
  assert.equal(a.launches,jobs.length);
  assert.equal(a.m.groups.length,4);
});

test('a batch may end the last card, without a speculative restart or a phantom pass',()=>{
  const j=job('3.5',10);
  const a=read(['3.2','3.5'],[j],[row(j,{batch_id:'b',decision:{action:'repair'}})],{
    status:{loops:[{...gate('b'),closed:false}]}});
  assert.equal(a.cards.length,1);
  assert.equal(a.beats.length,1);
  assert.equal(a.cards[0].back.title,'验证侧');
  assert.equal(a.passes,1);
});

test('re-entering the same phase after a gate and technical attempts are not collapsed',()=>{
  const jobs=[job('3.2',0),job('3.plan',10),job('3.2',20,9,2),job('3.2',30,4,3)];
  const items=jobs.map((j,i)=>row(j,i===1?{batch_id:'b'}:i===2?{status:'FAIL'}:{}));
  const a=read(['3.2,3.plan'],jobs,items,{status:{loops:[gate('b','3.plan')]}});
  assert.deepEqual(a.cards.map(c=>c.items.length),[2,1,1]);
  assert.deepEqual(a.cards.map(c=>c.round),[1,2,2]);
  assert.equal(a.cards[1].tone,'red');
  assert.equal(a.cards[2].tone,'green');
});

test('parallel playback requires simultaneous work across the whole batch and excludes dependencies',()=>{
  const jobs=[job('a',10,10),job('b',15,20),job('c',21,10),job('d',24,6),job('e',30,9)];
  const a=read(['a,b,c,d,e'],jobs,undefined,{deps:{d:['c']}});
  assert.deepEqual(a.beats.map(w=>w.items.map(e=>e.task)),[['a','b'],['c'],['d'],['e']]);
  assert.equal(a.cards[0].stats.active,29);
  assert.equal(a.beats[0].stats.active,25);
  assert.equal(a.beats[0].stats.usage.total,30);
  assert.equal(a.locate('b@'+at(15)),0);
  assert.deepEqual(a.events.map(e=>e.beat),[0,0,1,2,3]);
});

test('an unmeasured or zero-length step stays separate, zero tokens and missing evidence remain distinguishable',()=>{
  const jobs=[job('a',10,30,1,{input:0,output:0}),job('b',15,0,1,{input:null,output:null})];
  const a=read(['a,b,c'],jobs,[...jobs.map(t=>row(t)),row(job('c',20))]);
  assert.equal(a.beats.length,3);
  assert.equal(a.beats[0].stats.usage.total,0);
  assert.equal(a.beats[1].stats.usage.total,null);
  assert.equal(a.cards[0].stats.usage.partial,true);
  assert.equal(a.cards[0].incomplete,true);
  assert.equal(a.events[2].metric,null);
});

test('legacy dispatch routes pin an unlabeled return to the launch boundary once',()=>{
  const jobs=[job('w',2),job('g',20),job('w',40,5,2),job('g',60,5,2)];
  const a=read(['w','g'],jobs,jobs.map(t=>row(t)),{status:{flow:'classic',loops:[gate(null,'g','w')],
    task_routes:[[row(jobs[2]),row(jobs[3])]]}});
  assert.deepEqual(a.cards.map(c=>c.round),[1,1,2,2]);
  assert.equal(a.events[1].back.i,0);
  assert.equal(a.cards[2].enter.i,0);
  assert.equal(a.events.length,4);
  const legacy=read(['w','g'],[],[],{status:{flow:'classic',loops:[gate(null,'g','w')],
    task_routes:[[row(jobs[2]),row(jobs[3])]]}});
  assert.equal(legacy.events.length,2);
  assert.equal(legacy.cards[0].enter.i,0);
  assert.equal(legacy.events[0].label,'已派发');
});

test('only actual starts enter a custom seven-phase replay, including legacy fallback partitions',()=>{
  const phases=['one','two','three','four','five','six','seven'];
  const jobs=phases.map((k,i)=>job(k,10*i));
  const a=read(phases,jobs.slice(0,-1));
  assert.equal(a.cards.length,6);
  assert.equal(a.cards.at(-1).name,'阶段 6');
  assert.deepEqual(read(phases,jobs).cards.map(c=>c.name),phases.map((_,i)=>'阶段 '+(i+1)));
  const legacy=read(phases,jobs,[],{status:{phases:[]}});
  assert.equal(legacy.m.origin,'dependencies');
  assert.equal(legacy.events.length,7);
  assert.deepEqual(read(phases).cards,[]);
});

test('the live cursor follows real work, ignoring resolved negotiations and reused gates',()=>{
  const jobs=[job('3.sync',0),job('3.plan',30),job('3.4',40)];
  const items=jobs.map((j,i)=>row(j,[{decision:{action:'discuss'}},{status:'REUSED'},{}][i]));
  const a=read(['3.sync','3.plan','3.4'],jobs,items);
  assert.equal(a.launches,2);
  assert.equal(a.tail,2);
  const live=read(['3.3','3.4'],[job('3.3',8,16,1,{running:true})],[]);
  assert.equal(live.cards.length,1);
  assert.equal(live.events[0].label,'进行中');
  assert.equal(live.events[0].live,true);
  assert.equal(live.events[0].gate,undefined);
});

test('a report for a different checkpoint, epoch, run or attempt cannot supply evidence',()=>{
  const j=job('3.4',5),r=row(j,{status:'FAIL'});
  assert.equal(read(['3.4'],[j],[r],{stale:['metrics','interactions']}).events.length,0);
  const m=read(['3.4'],[j],[r],{stale:['interactions']});
  assert.equal(m.events[0].row,null);
  assert.equal(m.incomplete,true);
  const mismatch=read(['3.4'],[{...j,attempt:2}],[r]);
  assert.equal(mismatch.conflicts,1);
  assert.equal(mismatch.events[0].metric,null);
  assert.equal(mismatch.events[0].gate.metric,null);
  assert.equal(read(['3.4'],[j],[r],{flow:{run:'x'}}).cards.length,0);
  assert.equal(read(['3.4'],[j],[r],{flow:{epoch:1},status:{epoch:2}}).cards.length,0);
});

test('dispatches keep microsecond order even with reversed reports and missing clocks',()=>{
  const a={...row(job('a',0)),at:'2026-10-15T09:00:00.002912+08:00'};
  const b={...row(job('b',0)),at:'2026-10-15T01:00:00.002117Z'};
  const x=read(['a,b'],[],[a,b,{...a,at:'invalid'}]);
  assert.deepEqual(x.events.map(e=>e.task),['b','a']);
  assert.equal(x.cards[0].incomplete,true);
  assert.equal(K.stamp('n/a'),Infinity);
});

function dynamic(visits,options={}){
  const nodes=[],jobs=[],items=[];
  const stages=visits.map(({name,round=1,epoch=0,prior=false,status='DONE',steps},i)=>{
    const tasks=steps.map(([task,t,attempt=1,role='agent',state='DONE',d=8])=>{
      const id=task+'-'+i+'-'+attempt;
      nodes.push({id,task,step:task,title:task,role,order:nodes.length,deps:[],status:state,attempt,
        occurrence:true,latest:!prior,prior,start:t==null?null:at(t)});
      if(t!=null){
        const m=job(task,t,d,attempt);
        jobs.push(m);items.push(row(m,{status:state,prior_baseline:prior}));
      }
      return id;
    });
    return {name,round,epoch,prior,status,tasks,action:'work',evidence:{}};
  });
  const status={workflow_id:'infinity',infinity:{version:1,stages,nodes},...options.status};
  return read([],jobs,items,{...options,status});
}

test('Infinity uses the real planner and worker starts without inserting a pending stage',()=>{
  const phase={name:'追查覆盖缺口',steps:[['p',1,1,'planner'],['x',12,1,'expert'],['y',14,1,'expert']]};
  const next={name:'验证',steps:[['3.4',null,1,'eda','PENDING']]};
  const a=dynamic([phase,next]);
  assert.equal(a.cards.length,1);
  assert.equal(a.events.length,3);
  assert.equal(a.beats.length,2);
  assert.equal(a.cards[0].short,'追查覆盖缺口');
  assert.deepEqual(a.beats[1].items.map(e=>e.n.role),['expert','expert']);
  const b=dynamic([phase,{name:'验证',status:'RUNNING',steps:[['3.4',30,1,'eda','RUNNING']]}],
    {missing:['interactions','metrics']});
  assert.equal(b.cards.length,2);
  assert.equal(b.events.at(-1).label,'进行中');
  assert.equal(b.locate(a.events[0].id),0);
  assert.equal(b.tail,3);
});

test('reused names, task IDs and attempt counters across a new baseline stay separate',()=>{
  const a=dynamic([
    {name:'复测',prior:true,round:2,steps:[['3.4',0,1,'eda','FAIL']]},
    {name:'复测',epoch:1,steps:[['3.4',50,1,'eda','PASS']]}]);
  assert.equal(a.cards.length,2);
  assert.deepEqual(a.events.map(e=>e.tone),['red','green']);
  assert.deepEqual(a.cards.map(c=>c.prior),[true,false]);
  assert.equal(a.cards[1].enter,null);
  assert.equal(a.events[0].metric.started_at,at(0));
  assert.equal(a.locate('3.4@'+at(50)),1);
});

test('101 dynamic visits keep their sequence and every member of two recorded expert batches',()=>{
  const phases=Array.from({length:101},(_,i)=>({name:'检查 '+(i+1),steps:[['p'+i,i*100,1,'planner']]}));
  for(let j=0;j<6;j++)phases[61].steps.push(['x'+j,6110+Math.floor(j/3)*20+j,1,'expert']);
  const a=dynamic(phases);
  assert.equal(a.cards.length,101);
  assert.equal(a.events.length,107);
  assert.equal(a.beats.length,103);
  assert.deepEqual(a.cards[61].steps.map(w=>w.items.length),[1,3,3]);
  assert.equal(a.cards[100].first,102);
});

test('a successful freeze cannot certify an earlier delivery or an unexecuted placeholder',()=>{
  const a=job('4',1), b=job('4',10,8,2);
  const walk=read(['w','4'],[a,b],[row(a),row(job('w',9),{status:'SKIPPED'}),row(b)],
    {status:{status:'COMPLETE',acceptance:'PASS'}});
  assert.equal(walk.events.length,2);
  assert.deepEqual(walk.events.map(e=>e.gate.state),['已结束','验收通过']);
  const prev=read(['4'],[a],[row(a,{prior_baseline:true})],{status:{status:'COMPLETE',acceptance:'PASS'}});
  assert.equal(prev.events[0].tone,'grey');
  assert.equal(prev.cards[0].label,'旧基线');
});
