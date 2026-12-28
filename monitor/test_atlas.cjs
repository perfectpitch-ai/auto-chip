// node --test monitor/test_atlas.cjs
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ctx=vm.createContext({URLSearchParams,labels:{COMPLETE:'流程完成'},phases:{writing:'写文件'}});
for (const name of ['studio','canvas','panorama','atlas']) {
  vm.runInContext(fs.readFileSync(__dirname+'/'+name+'.js','utf8'),ctx);
}
const {portfolioPlan,atlasIndex,atlasSearch,atlasLink,atlasLayout,atlasHit,atlasReport,atlasFit,boardZoom}=ctx;
const {atlasCenter,atlasContains}=vm.runInContext('({atlasCenter,atlasContains})',ctx);
const model=payload=>atlasIndex(portfolioPlan(payload));
function node(id,order,role='design',status='RUNNING',deps=[]) {
  return {id,step:id,task:id,role,order,status,attempt:1,deps};
}
function sample(count,size) {
  const flows=Array.from({length:count},(_,i)=>({key:'source'+i,run:'r'+i,flow:'collab',name:'core_'+i,
    status:'RUNNING',total:size,done:0,agents:Array.from({length:size},(_,j)=>node('t'+j,j)),gates:[]}));
  return {flows};
}

test('四种千节点分布均可缩到全图，放大后每个节点可独立定位',()=>{
  for (const [count,size] of [[1,1000],[10,100],[100,10],[1000,1]]) {
    const view=model(sample(count,size));
    assert.equal(view.agents.length,1000);
    assert.ok(view.projects.every(p=>p.flows.length<=25));
    assert.equal(atlasSearch(view,'A1000')[0],view.agents.at(-1));
    for (const [w,h] of [[1230,690],[345,530]]) {
      const bounds=atlasLayout(view,w/h);
      const cam=atlasFit(bounds,w,h,10);
      assert.ok(bounds.w*cam.k<=w-19 && bounds.h*cam.k<=h-19);
      for (const f of view.flows) {
        assert.equal(atlasHit(view,atlasCenter(f.rect),.22),f);
        assert.ok(atlasContains(bounds,atlasCenter(f.rect)));
        for (const a of f.tasks) {
          const mid=atlasCenter(a.rect);
          assert.ok(atlasContains(f.rect,mid));
          assert.equal(atlasHit(view,mid,3),a);
          assert.equal(view.byPath.get(a.path),a);
        }
      }
    }
  }
});

test('同角色多任务不合并，接口交接与 RTL 实现可按任务标题和原步骤定位',()=>{
  const s=sample(2,0);
  const f=s.flows[1];
  f.flow='classic';
  f.agents=[{...node('2.3.offer',0),step:'2.3'},node('3.1',1,'design','READY',['2.3.offer'])];
  const plan=model(s);
  const [offer,rtl]=plan.flows[1].tasks;
  assert.equal(plan.agents.length,2);
  assert.equal(atlasSearch(plan,'W002 RTL')[0],rtl);
  assert.equal(atlasSearch(plan,'W002 设计回应')[0],offer);
  assert.equal(atlasLink(plan.flows[1],offer,'canvas'),'?block=source1&run=r1&step=2.3#canvas');
  assert.equal(rtl.up[0],offer);
  assert.equal(offer.down[0],rtl);
  assert.equal(plan.flows[1].phases.length,2);
});

test('并行评审缩为单个阶段，放大后仍保留各自的节点与依赖',()=>{
  const s=sample(1,0), f=s.flows[0];
  f.agents=[node('1',0,'input_check','DONE'),...[1,2,3].map(i=>({
    ...node('2.4.r'+i,i,'designReview','RUNNING',['1']),step:'2.4'
  }))];
  f.gates=[node('2.4',4,'scheduler','PENDING',f.agents.slice(1).map(a=>a.id))];
  const v=model(s), flow=v.flows[0];
  atlasLayout(v);
  assert.equal(flow.phases.length,2);
  assert.equal(flow.tasks.length,5);
  assert.equal(flow.agents.length,4);
  assert.equal(flow.busy,3);
  assert.equal(flow.tasks[4].up.length,3);
  assert.equal(flow.tasks[0].down.length,3);
  assert.equal(v.agents[1].name,'设计评审1');
  assert.equal(v.agents[3].name,'设计评审3');
});

test('子模块版本、父运行与轮次均参与寻址，重试与状态变化不重排节点',()=>{
  const s=sample(1,2),f=s.flows[0];
  f.flow='hierarchical';
  f.agents.push(...f.agents.map(a=>({...a,unit:'dma',child_run:'rev1',revision:1})));
  const first=model(s);atlasLayout(first);
  const child=first.agents.at(-1),top=first.agents[1];
  assert.notEqual(child.path,top.path);
  assert.equal(atlasLink(first.flows[0],child,'canvas'),'?block=source0&run=r0#collab/units/dma');
  f.agents[3].attempt++;
  f.agents[3].status='WAITING';
  const next=model(s);atlasLayout(next);
  assert.deepEqual(next.byPath.get(child.path).rect,child.rect);
  f.agents[3].child_run='rev2';
  assert.equal(model(s).byPath.has(child.path),false);
  f.epoch=1;
  assert.equal(model(s).byPath.has(top.path),false);
  f.run='new';
  assert.equal(model(s).byPath.has(first.flows[0].path),false);
});

test('按子模块的工作流定位独立方案和动态规划，点击时返回父级登记的模块页',()=>{
  const s=sample(1,0),f=s.flows[0];
  f.flow='hierarchical';
  f.agents=[{...node('2.1',0),unit:'mask',unit_flow:'classic'},
    {...node('2.inf.e0.s002.plan',1,'planner'),unit:'dma',unit_flow:'infinity'}];
  const v=model(s),[mask,dma]=v.agents;
  assert.equal(mask.name,'设计方案');
  assert.equal(dma.name,'AI 规划');
  assert.equal(atlasSearch(v,'dma infinity')[0],dma);
  assert.equal(atlasLink(v.flows[0],dma,'canvas'),'?block=source0&run=r0#collab/units/dma');
});

test('进度、失败和执行数互相独立，告警分类不会重复统计同一条流',()=>{
  const s=sample(4,0);
  const [a,b,c,d]=s.flows;
  Object.assign(a,{done:10,total:10,status:'COMPLETE',verdict:'FAIL'});
  Object.assign(b,{status:'UNAVAILABLE'});
  c.agents=[node('3.1',0,'design','WAITING'),node('3.2',1,'verification','WAITING')];
  d.gates=[node('3.4',0,'eda','FAIL')];
  const v=model(s),summary=atlasReport(v.flows);
  assert.equal(summary.alerts,4);
  assert.equal(summary.complete,1);
  assert.equal(summary.busy,0);
  assert.equal(summary.passed,0);
  assert.equal(summary.risks.map(r=>r.id).join(), 'lost,human,failed,error');
  assert.equal(summary.risks.reduce((n,r)=>n+r.flows.length,0),4);
});

test('外测不符独立告警，保留原流程验收结论，质量页绑定同一运行',()=>{
  const s=sample(2,0);
  for (const [i,f] of s.flows.entries()) Object.assign(f,{status:'COMPLETE',verdict:'PASS',
    external_score:{case:'02',status:i ? 'pass':'mismatch',score:i ? 100:80}});
  const view=model(s), summary=atlasReport(view.flows);
  assert.equal(summary.passed,2);
  assert.equal(summary.alerts,1);
  assert.equal(summary.risks[0].id,'external');
  assert.equal(view.flows[0].problem,'外测输出不符');
  assert.equal(atlasLink(view.flows[0],null,'quality'),'?block=source0&run=r0#quality');
});

test('项目区、工作流和任务的命中边界互不干扰，缩放固定指针锚点',()=>{
  const s=sample(32,10);
  for (const f of s.flows.slice(0,28)) f.project='核心';
  const v=model(s);
  const bounds=atlasLayout(v,1.68);
  const flow=v.flows[1], target=atlasCenter(flow.rect);
  assert.equal(v.projects.length,3);
  assert.equal(atlasHit(v,target,.25),flow);
  assert.equal(atlasHit(v,target,.25,new Set([v.flows[0].key])),undefined);
  const cam=atlasFit(bounds,900,650);
  const point={x:target.x*cam.k+cam.x,y:target.y*cam.k+cam.y};
  const next=boardZoom(cam,cam.k*7,point);
  for (const axis of ['x','y']) assert.ok(Math.abs((point[axis]-next[axis])/next.k-target[axis])<1e-7);
});

test('异常的动作信号仍保留原始的运行状态，多个同名流程的编号精确匹配',()=>{
  const s=sample(2,1);
  s.flows[0].name=s.flows[1].name='memory';
  s.flows[0].agents[0].activity='error';
  s.flows[1].agents[0].activity='writing';
  const v=model(s);
  assert.equal(v.flows[0].alert,true);
  assert.equal(v.flows[0].busy,1);
  assert.equal(atlasSearch(v,'W002 写文件')[0],v.agents[1]);
  assert.equal(atlasSearch(v,'memory').length,2);
  assert.equal(atlasSearch(v,'W001 memory').length,1);
});
