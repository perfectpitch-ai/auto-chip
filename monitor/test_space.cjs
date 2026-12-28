const {test}=require('node:test');
const assert=require('node:assert/strict');
const S=require('./progress/space-model.js');
const C=require('./progress/collab-model.js');
const M=require('./progress/model.js');

const node=(id,deps=[],status='DONE',more={})=>({id,task:id,step:id,deps,status,attempt:1,role:'agent',...more});
const frozen=(...ids)=>ids.map((group,i)=>({name:'环节 '+(i+1),tasks:group.split(',')}));
const stamp={run_id:'r',updated:'t'};
function make(nodes,phases,extra={},tasks=[],items=[],units=[]){
  const flow=M.describe({key:'a',name:'a',flow:'collab',run:'r',status:'RUNNING',nodes:[...nodes,...units],phases});
  const v=M.describe({...stamp,flow:'collab',key:'a',status:'RUNNING',nodes,collab:{},loops:[],task_graph:nodes,phases,...extra});
  v.reports={metrics:{...stamp,stages:[{steps:[{tasks}]}]},interactions:{...stamp,items}};
  return S.build(flow,v);
}
const job=(task,offset_ms,active_ms,attempt=1,extra={})=>({task,step:task,attempt,
  started_at:new Date(offset_ms).toISOString(),offset_ms,active_ms,agent:true,input:40,output:10,...extra});
const dispatch=(t,extra={})=>({id:t.task+'-a'+t.attempt,task:t.task,attempt:t.attempt,at:t.started_at,status:'DONE',...extra});

test('seven arbitrary phase labels and order govern both cost attribution and graph layout',()=>{
  const ids=['4','3.exit','3.5','3.3','3.plan','3.sync','3.1','3.2'];
  const nodes=ids.map((id,i)=>node(id,ids[i-1]?[ids[i-1]]:[]));
  const phases=frozen('4','3.exit','3.5','3.3','3.plan','3.sync','3.1,3.2');
  const m=make(nodes,phases,{},[job('4',0,7),job('3.1',9,11),job('3.2',10,3),job('3.2',40,6,2)]);
  assert.equal(m.origin,'workflow');
  assert.deepEqual(m.groups.map(g=>g.name),phases.map(p=>p.name));
  assert.deepEqual(m.groups.map(g=>g.stats.active),[7,null,null,null,null,null,17]);
  assert.deepEqual(m.analysis.groups.map(g=>g.active),[7,null,null,null,null,null,17]);
  assert.equal(m.analysis.groups.at(-1).parallel,3);
  assert.equal(m.analysis.groups.at(-1).usage.total,150);
  assert.equal(m.analysis.totals.usage.total,200);
  assert.equal(m.analysis.locate('3.sync'),5);
  assert.equal(m.analysis.unknown.length,0);
});

test('missing and partial definitions use dependency levels, including joins, isolated seats and cycles',()=>{
  const nodes=[node('done',['a','b']),node('a',['root']),node('b',['root']),node('root'),
    node('orphan'),node('c',['d']),node('d',['c'])];
  const m=make(nodes,frozen('root','done','a','b'));
  assert.equal(m.origin,'dependencies');
  assert.equal(m.nodes.length,7);
  assert.deepEqual(m.groups.flatMap(g=>g.tasks.map(n=>n.id)).sort(),nodes.map(n=>n.id).sort());
  assert.deepEqual(m.groups.at(-1).unresolved.map(n=>n.id),['c','d']);
  assert.equal(m.links.length,6);
  assert.equal(m.lookup.get('a').rank,m.lookup.get('b').rank);
  assert.ok(m.lookup.get('done').rank>m.lookup.get('b').rank);
});

test('a transitive direct dependency stays available, no skipped route is inserted into history',()=>{
  const nodes=[node('1'),node('a',['1']),node('skip',['1'],'SKIPPED'),node('b',['1','a','skip'])];
  const task=[job('1',0,4),job('a',5,2),job('b',9,2)];
  const m=make(nodes,frozen('1','a,skip','b'),{},task,task.map(t=>dispatch(t)));
  assert.deepEqual(m.lookup.get('b').before.map(n=>n.id),['1','a','skip']);
  assert.deepEqual(m.links.filter(l=>l.secondary).map(l=>l.from.id),['1']);
  assert.equal(m.groups[1].count,1);
  assert.equal(m.links.length,5);
  const trace=S.trace(m.tour,2);
  assert.equal(trace.trail.has(m.lookup.get('skip')),false);
  assert.equal(trace.links.has('skip>b'),false);
  assert.equal(trace.links.has('a>b'),true);
});

test('child runs have independent identities, no borrowed times, dependencies, or agent messages',()=>{
  const nodes=[node('1'),node('2.units',['1']),node('4',['2.units'])];
  const units=['alu','mux'].flatMap(unit=>[node('1'),node('3.1',['1'])].map(n=>({...n,unit,child_run:'rev-'+unit})));
  const tasks=[job('1',0,5)];
  const m=make(nodes,frozen('1','2.units','4'),{flow:'hierarchical'},tasks,tasks.map(t=>dispatch(t)),units);
  assert.equal(m.lookup.size,7);
  assert.deepEqual(m.lookup.get('alu/3.1').before.map(n=>n.id),['alu/1']);
  assert.equal(m.lookup.get('alu/1').stats.active,null);
  assert.equal(m.lookup.get('mux/1').events.length,0);
  assert.equal(m.lookup.get('1').stats.active,5);
  assert.equal(m.children.length,2);
  assert.equal(m.links.length,4);
});

test('a hierarchical detail uses only the matching child revision and workflow from the indexed run',()=>{
  const nodes=[node('1'),node('2.units',['1'])];
  const units=['port','dma','mux','alu'].map(unit=>({...node('2.1'),unit,unit_flow:'classic',child_run:'run-'+unit,revision:2}));
  const hierarchy={units:units.map(({unit:id,child_run:run_id})=>({id,run_id,flow:'classic',revision:2}))};
  hierarchy.units[1].revision=3;
  hierarchy.units[2].flow='infinity';
  hierarchy.units[3].run_id='other';
  const m=make(nodes,frozen('1','2.units'),{flow:'hierarchical',hierarchy},[],[],units);
  assert.deepEqual(m.children.map(e=>e.to.name),['port · classic']);
  assert.equal(m.lookup.get('port/2.1').name,'制定设计方案');
  assert.equal(m.nodes.length,3);
});

test('review attempts and elapsed overlap cannot substitute for the actual repair batch',()=>{
  const nodes=[node('3.1'),node('3.2'),node('3.sync',['3.1','3.2']),node('3.plan',['3.sync'])];
  const loops=[{batch_id:'first',edges:[['3.plan','3.1'],['3.plan','3.2']],steps:[['3.1','3.2'],['3.sync'],['3.plan']],closed:true},
    {batch_id:'second',edges:[['3.plan','3.2']],steps:[['3.2'],['3.sync'],['3.plan']],closed:true}];
  const jobs=[job('3.plan',1,2),job('3.1',6,45,2),job('3.2',8,30,2),job('3.sync',60,4,2),job('3.plan',70,7,2),
    job('3.2',80,5,4),job('3.sync',86,3,4),job('3.plan',96,7,4)];
  const rows=jobs.map((t,i)=>dispatch(t,{batch_id:i===0?'first':i===4?'second':null,round:i<5?2:7}));
  const m=make(nodes,frozen('3.1,3.2','3.sync','3.plan'),{loops},jobs,rows);
  const first=S.route(m,0),second=S.route(m,1);
  assert.equal(m.tour.length,7);
  assert.equal(first[1].items.length,2);
  assert.equal(first.at(-1).loop,null);
  assert.deepEqual(second.map(w=>w.nodes.map(n=>n.id)),[['3.plan'],['3.2'],['3.sync'],['3.plan']]);
  const trace=S.trace(second,2);
  assert.equal(trace.back,m.loops[1]);
  assert.equal(trace.trail.has(m.lookup.get('3.1')),false);
  assert.equal(trace.links.has('3.1>3.sync'),false);
  assert.equal(trace.state.get(m.lookup.get('3.2')).metric.attempt,4);
  assert.equal(trace.state.has(m.lookup.get('3.sync')),true);
});

test('old checkpoint without dispatch records can show recorded return steps without inventing timing',()=>{
  const loops=[{edges:[['stop','b']],steps:[['b'],['join']],closed:false}];
  const m=make([node('a'),node('b'),node('join',['a','b']),node('stop',['join'])],[],{loops});
  assert.equal(m.tour.length,0);
  const path=S.route(m,0);
  assert.deepEqual(path.flatMap(w=>w.nodes.map(n=>n.id)),['stop','b','join']);
  assert.equal(path[0].items.length,0);
  assert.equal(m.open,m.loops[0]);
});

test('slotting, focal bounds and semantic interpolation are finite for one to many modules',()=>{
  const modules=Array.from({length:100},(_,i)=>{
    const fan=Array.from({length:i%5+1},(_,j)=>node('p'+j,['root']));
    const last=node('done',fan.map(n=>n.id));
    return make([node('root'),...fan,last],frozen('root',fan.map(n=>n.id).join(','),'done'));
  });
  for(const phone of [false,true]){
    S.arrange(modules,phone);
    for(const depth of [0,.5,1,1.5,2]){
      const b=S.bounds(modules,depth);
      for(const m of modules){
        const p=S.position(m,depth);
        assert.ok(Math.abs(p.x-b.x)+p.w/2<=b.w/2+.01);
        assert.ok(Math.abs(p.y-b.y)+p.h/2<=b.h/2+.01);
        for(const g of m.groups)for(const n of g.tasks){
          assert.ok(Math.abs(n.x-g.x[2])+n.w/2<g.width[2]/2);
          assert.ok(n.y+n.h/2<m.layout.height[2]);
        }
      }
    }
  }
});

test('stale detail does not displace the indexed run, offline status has no invented task',()=>{
  const row=M.describe({run:'new',nodes:[node('actual')],status:'PAUSED'});
  const old=M.describe({...stamp,nodes:[node('stale')],task_graph:[node('stale')],status:'COMPLETE'});
  assert.deepEqual(S.build(row,old).nodes.map(n=>n.id),['actual']);
  const offline=S.build(M.describe({status:'UNAVAILABLE',run:'',agents:[],gates:[]}));
  assert.equal(offline.nodes.length,0);
  assert.equal(offline.groups.length,0);
  assert.equal(offline.view.state,'offline');
  assert.equal(C.partition({phases:[],task_graph:[]}).source,'legacy');
});

test('a move respects task bounds, keeps labels apart and never edits workflow edges',()=>{
  const m=make([node('root'),node('a',['root']),node('b',['root']),node('join',['a','b'])],
    frozen('root','a,b','join'));
  S.arrange([m]);
  const [root,a,b,join]=m.nodes;
  const saved=m.links.map(e=>[e.from.id,e.to.id]);
  const p=S.move(m,a,b.x,b.y);
  assert.ok(Math.abs(b.x-p.x)>=a.w+9.99||Math.abs(b.y-p.y)>=a.h+9.99);
  S.positionNode(a,p);
  assert.equal(a.moved,true);
  const [q,r]=[S.move(m,join,99999,99999),S.move(m,root,-1,-1)];
  assert.ok(q.x+join.w/2<m.layout.width[2]&&q.y+join.h/2<m.layout.height[2]);
  assert.ok(r.x-root.w/2>0&&r.y-root.h/2>180);
  S.restorePositions(m,[{id:a.id,...p},{id:'missing',x:100,y:300},{id:'b',x:NaN,y:null}]);
  assert.deepEqual([a.x,a.y],[p.x,p.y]);
  assert.equal(b.moved,false);
  const route=S.reroute(m,a,join);
  assert.ok(route&&route.every(([x,y],i)=>Number.isFinite(x)&&Number.isFinite(y)&&
    (!i||route[i-1][0]===x||route[i-1][1]===y)));
  S.restorePositions(m,[]);
  assert.ok(m.nodes.every(n=>!n.moved&&n.ox===n.x&&n.oy===n.y));
  assert.deepEqual(m.links.map(e=>[e.from.id,e.to.id]),saved);
});

test('resource lens distinguishes an unreported value from a measured zero and counts all attempts',()=>{
  const m=make([node('a'),node('b'),node('c'),node('d')],frozen('a,b','c','d'),{},[
    job('a',0,100),job('a',104,55,2,{input:80,output:null,partial:true}),job('b',20,210),
    job('c',1,0,1,{input:0,output:0}),job('d',220,10,1,{input:null,output:null})]);
  const [a,b,c,d]=m.nodes;
  const tokens=S.meter(m,'tokens'),time=S.meter(m,'time');
  assert.equal(tokens.top,a);
  assert.equal(tokens.max,130);
  assert.equal(tokens.partial,true);
  assert.equal(tokens.values.get(c).ratio,0);
  assert.equal(tokens.values.has(d),false);
  assert.match(tokens.label,/≥.*130/);
  assert.equal(time.top,b);
  assert.equal(time.values.get(a).value,155);
  assert.equal(time.values.get(a).ratio,155/210);
  assert.equal(S.meter(m,'status'),null);
  assert.equal(S.meter(make([node('x')],[]),'tokens'),null);
});

test('per-dispatch history selects six actual reviewers across retries and excludes unrelated work',()=>{
  const seats=Array.from({length:6},(_,i)=>'seat.r'+(i+1));
  const nodes=[node('gate',seats),...seats.map(id=>node(id,[],'DONE',{step:'reviews'})),node('other')];
  const tasks=[job('gate',0,1),...seats.map((id,i)=>job(id,i+10,10,4)),job('other',17,15),job('gate',40,2,5)];
  const rows=tasks.map(t=>dispatch(t));
  const loops=[{edges:[['gate','reviews']],steps:[['reviews'],['gate']],closed:true}];
  const exact=rows.filter(x=>x.task!=='other').slice(1).map(({task,at})=>({task,at}));
  const m=make(nodes,frozen(seats.join(','),'gate,other'),{loops,task_routes:[exact]},tasks,rows);
  const waves=S.route(m,0);
  assert.deepEqual(waves.map(w=>w.nodes.map(n=>n.id)),[['gate'],seats,['gate']]);
  assert.equal(waves[0].marker,true);
  assert.equal(waves[1].items.length,6);
  const first=S.trace(waves,0);
  assert.equal(first.groups.has(m.groups[0]),false);
  const step=S.trace(waves,1);
  assert.equal(step.groups.get(m.groups[0]).stats.active,15);
  assert.equal(step.groups.get(m.groups[0]).stats.usage.total,300);
  assert.equal(step.groups.get(m.groups[1]).stats.active,null);
  assert.equal(step.links.size,0);
  const end=S.trace(waves,2);
  assert.equal(end.links.size,6);
  assert.equal(end.state.get(m.lookup.get('gate')).metric.attempt,5);
  assert.equal(end.trail.has(m.lookup.get('other')),false);
});

test('a rotated pair uses side-by-side cards only when its display is wide and short',()=>{
  const rows=[1,2].map(()=>make([node('a')],frozen('a')));
  S.arrange(rows,true,.55);
  assert.equal(rows[0].cx[0],rows[1].cx[0]);
  assert.ok(rows[0].cy[0]<rows[1].cy[0]);
  S.arrange(rows,true,2.1);
  assert.equal(rows[0].cy[0],rows[1].cy[0]);
  assert.ok(rows[0].cx[0]+rows[0].layout.width[0]<rows[1].cx[0]);
});

test('a missing interaction is a real unmetered dispatch, never borrowed from a later attempt',()=>{
  const jobs=[job('stop',0,1),job('worker',40,10,3)];
  const rows=jobs.map((j,i)=>dispatch(j,{batch_id:i?null:'batch'}));
  const loops=[{batch_id:'batch',edges:[['stop','worker']],steps:[['worker']],closed:true}];
  const at=new Date(19).toISOString();
  const m=make([node('worker'),node('stop',['worker'])],[],{loops,task_routes:[[{task:'worker',at}]]},jobs,rows);
  const waves=S.route(m,0);
  assert.equal(waves.length,2);
  assert.equal(waves[1].at,at);
  assert.equal(waves[1].items.length,0);
  assert.equal(waves[1].label,'已派发');
  assert.equal(S.trace(waves,1).state.get(m.lookup.get('worker')).metric,undefined);
});

test('a new baseline of the same run does not reuse a prior decision, stage table or child',()=>{
  const row=M.describe({run:'r',epoch:2,nodes:[node('active')],status:'RUNNING'});
  const old=M.describe({...stamp,epoch:1,nodes:[node('old')],task_graph:[node('old')],phases:frozen('old'),
    status:'COMPLETE',loops:[{edges:[['old','old']]}]});
  const m=S.build(row,old);
  assert.deepEqual(m.nodes.map(n=>n.id),['active']);
  assert.equal(m.loops.length,0);
  assert.equal(m.origin,'dependencies');
});
