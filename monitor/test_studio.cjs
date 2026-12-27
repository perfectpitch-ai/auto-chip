// node --test monitor/test_studio.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');

const ctx = vm.createContext({
  legacyParents:{}, workflowParents:view=>view.deps || {},
  labels:{RUNNING:'执行中',PAUSED:'已暂停',DONE:'已完成',PARTIAL:'部分完成'},
  phases:{thinking:'思考中',writing:'写文件',processing:'处理中',error:'作业异常'},
  settled:state=>['DONE','REUSED'].includes(state),
  phase:n=>n.status==='RUNNING' ? Object.values(n.activity || {})[0] || 'processing' : '',
});
for (const file of ['review','collab','hierarchy','canvas','studio']) {
  vm.runInContext(fs.readFileSync(__dirname+'/'+file+'.js','utf8'),ctx);
}
const {boardLayout,boardEdges,boardBounds,boardPath,boardReturn,boardDrop,boardTrip,boardZoom,studioFocus,
  studioState,studioRoster,studioOwner,studioHandoffs}=ctx;
const assured='1 2.criteria 3.1 3.2 3.sync 3.plan.gpt 3.plan.gemini 3.plan 3.3 3.4 3.mutants 3.mutation 3.5.debug 3.5.audit 3.5 3.exit.gpt 3.exit.gemini 3.exit 4';
const flows=[assured,assured.replace('3.plan.gemini ','').replace('3.exit.gemini ',''),
  '1 2.split 2.units 3.1 3.2 3.sync 3.3 3.4 3.5.debug 3.5.audit 3.5 4',
  '1 2.1 2.2 2.3 3.1 3.2 3.3 3.4 3.5 4',
  '1 2.1 2.2 2.3 2.3.judge 2.4 2.5 2.6 3.1 3.2 3.3 3.4 3.5 4',
  '1 2.1 2.2 2.3 2.4 2.5 3.1 3.2 3.3 3.4 3.5 4'];
const nodes=list=>list.split(' ').map(id=>({id,status:'PENDING'}));
const step=(id,actor,status,action)=>({id,status,attempt:1,activity:action ? {[id]:action}:{},
  parts:[{task:id,actor,status,starts:0}]});
const run=(...jobs)=>({run_id:'run',flow:'collab',status:'RUNNING',loops:[],nodes:jobs});

test('横向折行与竖向排布覆盖所有步骤，平行任务不重叠，未知步骤不会丢失',()=>{
  for (const flow of [...flows,assured+' extra']) for (const portrait of [true,false]) {
    const list=nodes(flow);
    const positions=boardLayout(list,portrait);
    assert.equal(positions.size,list.length);
    const box=boardBounds(positions.values());
    assert.ok(box.w>0 && box.h>0);
    for (const a of list) for (const b of list) {
      const p=positions.get(a.id), q=positions.get(b.id);
      if (a!==b) {
        assert.ok(Math.abs(p.x-q.x)>=196 || Math.abs(p.y-q.y)>=88,a.id+'/'+b.id);
        assert.doesNotMatch(boardPath(p,q),/undefined|NaN/);
      }
      assert.doesNotMatch(boardReturn(p,q,positions),/undefined|NaN/);
    }
    const design=positions.get('3.1'), verification=positions.get('3.2');
    assert.equal(portrait ? design.y : design.x,portrait ? verification.y : verification.x);
  }
});

test('鼠标悬停处保持同一画布坐标，多次缩放可逆',()=>{
  const anchor={x:211,y:79};
  const camera={x:-2789.25,y:421.8,k:.53};
  const next=boardZoom(camera,2.5,anchor);
  for (const axis of ['x','y']) {
    const world=p=>(anchor[axis]-p[axis])/p.k;
    assert.ok(Math.abs(world(next)-world(camera))<1e-9);
    assert.ok(Math.abs(boardZoom(next,camera.k,anchor)[axis]-camera[axis])<1e-9);
  }
});

test('重叠时释放节点自动避让，不改变其它位置或改写返修记录',()=>{
  for (const portrait of [true,false]) {
    const layout=boardLayout(nodes(assured),portrait);
    const fixed=layout.get('3.1');
    layout.set('3.2',{...fixed,moved:true});
    const drop=boardDrop(layout,'3.2');
    assert.ok([...layout].every(([id,p])=>id==='3.2' || Math.abs(drop.x-p.x)>=212 || Math.abs(drop.y-p.y)>=104));
    assert.equal(fixed,layout.get('3.1'));
    layout.set('3.2',drop);
    assert.equal(boardDrop(layout,'3.2'),drop);
  }
  const loop={edges:[['3.5','3.1'],['3.5','3.2']],steps:[['3.1','3.2'],['3.sync']]};
  const trip=boardTrip(loop);
  assert.equal(trip[0].join(),'3.5');
  assert.equal(trip[1].join(),'3.1,3.2');
  assert.equal(loop.steps.length,2);
  assert.equal(boardTrip(null).length,0);
});

test('双 Agent 接口对齐按实际子任务认定活跃方，暂停保留的 RUNNING 不算在岗',()=>{
  const n={id:'2.3',status:'RUNNING',active:['2.3.offer'],activity:{'2.3.offer':'writing'},parts:[
    {task:'2.3.request',actor:'verification',status:'DONE'},
    {task:'2.3.offer',actor:'design',status:'RUNNING'},
    {task:'2.3.confirm',actor:'verification',status:'PENDING'},
  ]};
  const view={...run(n),flow:'dual'};
  let roles=studioRoster(view);
  assert.equal(studioOwner(roles,n.id).id,'design');
  assert.equal(roles.filter(r=>r.current.action).length,1);
  assert.equal(roles.find(r=>r.id==='design').current.action,'writing');
  n.status=view.status='PAUSED';
  roles=studioRoster(view);
  assert.equal(roles.filter(r=>r.current.action).length,0);
  assert.equal(roles.find(r=>r.id==='design').current.tone,'wait');
  n.status='READY';
  assert.equal(studioRoster(view).filter(r=>r.current.action).length,0);
});

test('classic 合并评审席位，收齐后的程序裁决归调度器，复用批准不显示为运行',()=>{
  const n={id:'2.4',active:['2.4.r1','2.4.r2'],status:'RUNNING'};
  const view={...run(n),flow:'classic'};
  const live=()=>studioRoster(view).filter(r=>r.current.action);
  assert.equal(live().length,1);
  assert.equal(live()[0].id,'designReview');
  n.active=['2.4'];
  assert.equal(live()[0].id,'scheduler');
  n.status='REUSED';
  assert.equal(live().length,0);
  assert.equal(studioState(n,view).tone,'reuse');
});

test('工作完成与审查结论分开，按本次尝试匹配失败，验收未过时保留告警',()=>{
  const audit=step('3.5.audit','auditor','DONE');
  const exit=step('4','scheduler','DONE');
  const view=run(audit,exit);
  view.collab={audits:[{attempt:1,verdict:'FAIL'}]};
  assert.equal(studioState(audit,view).tone,'bad');
  audit.attempt++;
  assert.equal(studioState(audit,view).tone,'done');
  audit.progress={verdict:'FAIL'};
  assert.equal(studioState(audit,view).tone,'bad');
  view.status='COMPLETE';
  view.acceptance='FAIL';
  assert.equal(studioFocus(view).id,'4');
  assert.equal(studioState(exit,view).label,'未通过');
});

test('单流画布按角色聚合，跳过的 Debug、工具和调度器不充当执行 Agent',()=>{
  const roles='input_check criteria design verification scheduler gpt gemini scheduler eda eda mutants eda debug auditor scheduler gpt gemini scheduler scheduler'.split(' ');
  const view=run(...nodes(assured).map((n,i)=>step(n.id,roles[i],'DONE')));
  view.nodes[12].status='SKIPPED';
  view.nodes[15].status='RUNNING';
  view.nodes[15].activity={'3.exit.gpt':'thinking'};
  const actors=studioRoster(view);
  assert.equal(actors.length,11);
  assert.equal(actors.find(a=>a.id==='debug').current.tone,'off');
  assert.equal(actors.find(a=>a.id==='gpt').current.action,'thinking');
  assert.equal(actors.find(a=>a.id==='gpt').jobs.length,2);
  assert.equal(studioFocus(view).id,'3.exit.gpt');
});

test('交接只响应连续快照中观察到的启停与新消息，跳转、新运行及演示不重发历史留言',()=>{
  const start=run(step('3.1','design','RUNNING'),step('3.2','verification','RUNNING'),step('3.sync','scheduler','PENDING'));
  const end=run(step('3.1','design','DONE'),step('3.2','verification','DONE'),step('3.sync','scheduler','RUNNING'));
  end.deps={'3.sync':['3.1','3.2']};
  assert.equal(studioHandoffs(start,end).length,2);
  assert.equal(studioHandoffs(end,end).length,0);
  assert.equal(studioHandoffs(null,end).length,0);
  assert.equal(studioHandoffs(start,{...end,run_id:'other'}).length,0);
  const event={seq:8,op:'send',side:'design'};
  start.collab={workspace:{seq:7,events:[]}};
  const update={...start,collab:{workspace:{seq:9,events:[{...event,seq:1,side:'verification'},event,{...event,seq:9,op:'put'}]}}};
  const messages=studioHandoffs(start,update);
  assert.equal(messages.length,1);
  assert.equal(messages[0].target,'3.2');
  assert.equal(studioHandoffs({...start,visits:{}},{...update,visits:{}}).length,0);
  assert.equal(studioHandoffs({...start,visits:{}},end).length,0);
});

test('失败旁路、未启用的分支与实际返修方向',()=>{
  const from=run(step('3.3','eda','FAIL'),step('3.4','eda','SKIPPED'),step('3.5.debug','debug','RUNNING'));
  from.deps={'3.5.debug':['3.4'],'3.5.audit':['3.4']};
  const edges=boardEdges(from);
  assert.equal(edges.length,2);
  assert.ok(edges.find(e=>e.source==='3.3' && e.target==='3.5.debug'));
  const next=run(step('3.5','scheduler','DONE'),step('3.1','design','RUNNING'));
  next.loops=[{edges:[['3.5','3.1']]}];
  const old=run(step('3.5','scheduler','RUNNING'),step('3.1','design','DONE'));
  assert.equal(studioHandoffs(old,next)[0].back,true);
});
