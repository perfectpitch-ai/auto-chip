const {test}=require('node:test');
const assert=require('node:assert/strict');
const S=require('./progress/space-model.js');
const M=require('./progress/model.js');
const C=require('./progress/collab-model.js');

const at=n=>new Date(n).toISOString();
function run(definitions,{status='RUNNING',loops=[],task_routes=[],acceptance,stale}={}){
  const stamp={run_id:'r',updated:'checkpoint'};
  const stages=[],nodes=[],jobs=[],items=[];
  let tail=[];
  for(const [i,def] of definitions.entries()){
    const step={name:def.name||'阶段 '+(i+1),round:1,status:'DONE',epoch:0,evidence:{},...def,tasks:[]};
    stages.push(step);
    let parallel=[];
    for(const row of def.work){
      const {task,t,d=10,attempt=1,role='agent',state='DONE',cost=10}=row;
      const id=task+'-a'+attempt;
      const shared={task,step:task,attempt};
      const n={id,...shared,occurrence:true,role,prior:!!def.prior,latest:!def.prior,
        start:at(t),status:state,order:nodes.length,deps:row.deps||tail,title:row.title||''};
      nodes.push(n);step.tasks.push(id);
      if(row.fork)parallel.push(id);
      else tail=[id];
      jobs.push({...shared,started_at:n.start,offset_ms:t,active_ms:d,agent:role!=='eda',actor:role,
        input:cost==null?null:cost*.8,output:cost==null?null:cost*.2});
      items.push({...shared,id,at:n.start,status:state,prior_baseline:def.prior});
    }
    if(parallel.length)tail=parallel;
  }
  const inf={version:1,nodes,stages};
  const base={flow:'collab',workflow_id:'infinity',status,key:'a',nodes:[{id:'4',status:'PENDING'}],infinity:inf};
  const detail=M.describe({...stamp,...base,loops,task_routes,collab:{},acceptance});
  const checked=stale?{...stamp,updated:'old'}:stamp;
  detail.reports={metrics:{...checked,stages:[{steps:[{tasks:jobs}]}]},interactions:{...checked,items}};
  return S.build(M.describe({...base,run:'r'}),detail);
}
const plan=(n,t,more={})=>({task:'2.inf.e0.s'+String(n).padStart(3,'0')+'.plan',role:'planner',t,...more});

test('the route grows from accepted decisions and does not invent future stations',()=>{
  const input={action:'input',work:[{task:'1',t:0}]};
  const thinking={name:'分析风险',action:'planning',status:'RUNNING',work:[plan(2,20,{state:'RUNNING'})]};
  const a=run([input,thinking]);
  assert.equal(a.origin,'infinity');
  assert.equal(a.nodes.length,2);
  assert.equal(a.view.now[0].role,'planner');
  assert.equal(a.groups[1].label,'规划中');
  assert.equal(a.headline,'分析风险');
  assert.equal(a.lookup.has('4'),false);
  const decision={name:'时序边界排查',action:'consult',outlook:['假设的阶段'],status:'DONE',work:[
    plan(2,20),{task:'2.inf.e0.s002.w1',role:'expert',t:32,d:21,fork:true,title:'核对端口'},
    {task:'2.inf.e0.s002.w2',role:'expert',t:37,d:25,fork:true,title:'计数上界'}]};
  const b=run([input,decision,{action:'criteria',work:[plan(3,65),{task:'2.criteria',t:81}]}]);
  S.layout(a);S.layout(b);
  assert.deepEqual(a.groups[0].x.slice(1,2),b.groups[0].x.slice(1,2));
  assert.equal(a.groups[1].tasks[0].id,b.groups[1].tasks[0].id);
  assert.equal(b.groups.length,3);
  assert.equal(b.groups[1].stats.active,40);
  assert.equal(b.groups[1].stats.parallel,16);
  assert.equal(b.groups[1].stats.usage.total,30);
  assert.equal(b.groups[1].peak,2);
  assert.equal(b.nodes[2].name,'核对端口');
  assert.deepEqual(b.nodes[4].before.map(n=>n.id),[b.nodes[2].id,b.nodes[3].id]);
  assert.equal(b.tour.filter(w=>w.nodes.length===2).length,1);
  assert.equal(b.analysis.unknown.length,0);
  assert.equal(b.groups.some(g=>g.name==='假设的阶段'),false);
});

test('repair, independent approval, old usage and new evidence have different identities',()=>{
  const steps=[
    {action:'verify',status:'FAILED',work:[{task:'3.4',role:'eda',t:0,state:'FAIL',cost:null}],
      evidence:{code:100,functional:99.61,build:'PASS',gate:'FAIL'}},
    {action:'diagnose',status:'RETURNED',work:[{task:'3.5',t:11,state:'RETURNED',cost:20}]},
    {action:'verification',round:2,work:[plan(3,24),{task:'3.2',t:35,attempt:2,cost:60}]},
    {action:'verify',round:2,work:[plan(4,51),{task:'3.4',role:'eda',attempt:2,t:66,cost:null}],
      evidence:{code:100,functional:100,build:'PASS',gate:'PASS'}},
    {action:'release',round:2,work:[{task:'4',t:82}],evidence:{acceptance:'PASS'}}];
  const m=run(steps,{status:'COMPLETE',acceptance:'PASS',
    loops:[{closed:true,edges:[['3.5','3.2']]}],
    task_routes:[[{task:'3.2',at:at(35)},{task:'3.4',at:at(66)}]]});
  assert.deepEqual(m.groups.map(g=>g.tone),['red','violet','green','green','green']);
  assert.equal(m.lookup.get('3.4-a1').events[0].status,'FAIL');
  assert.equal(m.lookup.get('3.4-a2').events[0].status,'DONE');
  assert.equal(m.analysis.locate('3.4',1),0);
  assert.equal(m.analysis.locate('3.4',2),3);
  assert.equal(m.analysis.groups[2].usage.total,70);
  assert.equal(m.loops[0].edges[0].from.task,'3.5');
  assert.equal(m.loops[0].targets[0].id,'3.2-a2');
  assert.deepEqual(m.loops[0].dispatches.map(r=>r.at),[24,35,51,66].map(at));
  assert.ok(S.route(m,0).some(w=>w.nodes[0].role==='planner'));
  assert.equal(S.receipts(m.groups.slice(0,2)).functional,99.61);
  assert.equal(S.receipts(m.groups.slice(0,3)).functional,undefined);
  assert.equal(S.receipts(m.groups).functional,100);
  assert.equal(S.receipts(m.groups).acceptance,'PASS');
  assert.equal(m.analysis.gates.filter(g=>g.task==='3.4').length,2);
  const stale=run(steps,{stale:true});
  assert.equal(stale.analysis.m,null);
  assert.equal(stale.tour.length,0);
  assert.equal(stale.groups[2].stats.usage.total,null);
});

test('dispatch retries share one phase without merging distinct agents or partial costs',()=>{
  const m=run([{action:'consult',work:[
    plan(1,0,{state:'BLOCKED',cost:40}),plan(1,22,{attempt:2}),
    {task:'2.inf.e0.s001.w1',role:'expert',t:35,cost:null}]}]);
  assert.equal(m.lookup.size,3);
  assert.equal(m.groups[0].stats.usage.total,50);
  assert.equal(m.groups[0].stats.usage.partial,true);
  assert.equal(m.groups[0].tone,'green');
  assert.equal(m.nodes[0].stats.usage.total,40);
  assert.equal(m.nodes[1].stats.usage.total,10);
  assert.equal(m.nodes[2].stats.usage.total,null);
  assert.equal(m.tour[0].nodes[0],m.nodes[0]);
  assert.equal(m.tour[1].nodes[0],m.nodes[1]);
  assert.equal(C.title(m.nodes[1].task),'AI 规划');
});

test('a new epoch has no inherited results, title, active tasks or costs',()=>{
  const m=run([{epoch:0,prior:true,action:'verify',evidence:{functional:98},work:[{task:'3.4',t:0,state:'FAIL'}]},
    {epoch:1,action:'input',work:[{task:'1',attempt:2,t:20,deps:[]}]},
    {epoch:1,action:'planning',status:'RUNNING',work:[{task:'2.inf.e1.s003.plan',t:40,role:'planner',state:'RUNNING'}]}]);
  assert.equal(m.groups[0].label,'旧基线');
  assert.equal(m.groups[1].tasks[0].before.length,0);
  assert.deepEqual(m.view.now.map(n=>n.task),['2.inf.e1.s003.plan']);
  assert.equal(S.receipts(m.groups).functional,undefined);
  assert.equal(m.tour.length,2);
  assert.equal(m.analysis.groups[1].usage.total,10);
});

test('long routes have stable stage coordinates with separate desktop turns and mobile rows',()=>{
  const m=run(Array.from({length:101},(_,i)=>({action:'consult',work:[plan(i+1,i*10)]})));
  S.arrange([m],false);
  const positions=g=>g.x[1]+','+g.y[1];
  assert.equal(new Set(m.groups.map(positions)).size,101);
  assert.equal(m.groups[4].x[1],m.groups[5].x[1]);
  assert.ok(m.groups[4].y[1]<m.groups[5].y[1]);
  assert.ok(m.groups[5].x[1]>m.groups[6].x[1]);
  assert.ok(m.groups.at(-1).y[1]+110<m.layout.height[1]);
  S.arrange([m],true);
  assert.equal(new Set(m.groups.map(g=>g.x[1])).size,1);
  assert.equal(new Set(m.groups.map(g=>g.y[1])).size,101);
  assert.ok(m.groups.at(-1).y[1]+55<m.layout.height[1]);
});
