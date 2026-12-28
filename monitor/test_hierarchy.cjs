// node --test monitor/test_hierarchy.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');

const context = vm.createContext({
  labels:{RUNNING:'执行中',PENDING:'待启动',READY:'待执行',DONE:'已完成'},
  location:{hash:'#collab/units'},
  journeyLink:(href,text)=>({href,text}),
});
for (const file of ['review','collab','hierarchy']) {
  vm.runInContext(fs.readFileSync(__dirname+'/'+file+'.js','utf8'),context);
}
const {moduleGraph,unitState,unitStep,unitMatches,unitSummary,unitAudit,topAudit,issueRoutes,unitRepairLink,
  collabTarget,reviewTasks,dualCallName,isCollaborative} = context;
const route = vm.runInContext('unitRoute',context);
const hashMatches = vm.runInContext('collabRoute',context);

test('拆分和子模块协作串在输入检查与两侧集成之间，复用后段且不改原协作图',()=>{
  const base = {'3.1':['1'],'3.2':['1'],'3.sync':['3.1','3.2'],'3.5':['3.5.debug','3.5.audit'],'4':['3.5']};
  const map = moduleGraph(base);
  assert.equal(map['2.split'].join(),'1');
  assert.equal(map['2.units'].join(),'2.split');
  assert.equal(map['3.1'].join(),'2.units');
  assert.equal(map['3.2'].join(),'2.units');
  for (const name of ['3.sync','3.5','4']) assert.equal(map[name],base[name]);
  assert.equal(base['2.split'],undefined);
  assert.deepEqual(base['3.1'],['1']);
  assert.deepEqual(base['3.2'],['1']);
  assert.equal(isCollaborative('hierarchical'),true);
  assert.equal(isCollaborative('collab'),true);
  assert.equal(isCollaborative('classic'),false);
  assert.equal(isCollaborative('dual'),false);
});

test('拆分、调度和拆分 Agent 均可定位到模块页，模块链接仅接受合法的 ID',()=>{
  for (const id of ['planner','2.split','2.units']) assert.equal(collabTarget(id),route());
  assert.equal(route('Unit_1'),'#collab/units/Unit_1');
  for (const id of [undefined,'counter','Unit_1','x'.repeat(96)]) {
    context.location.hash = route(id);
    assert.equal(hashMatches(),true);
  }
  for (const id of ['..','1foo','a/b','x'.repeat(97),'counter/1']) {
    context.location.hash = '#collab/units/'+id;
    assert.equal(hashMatches(),false);
  }
});

test('子模块仅在完成且验收通过时计入通过数，回派修订不会借用旧审查',()=>{
  const item = {status:'COMPLETE',verdict:'PASS',step:'4',audit:{verdict:'PASS',passed:3,total:3}};
  const repairs = {...item,status:'PENDING',verdict:null,audit:null,revision:2,step:'3.1'};
  const running = {...item,status:'RUNNING',step:'3.1/3.2'};
  assert.equal(unitSummary({units:[]}), '等待模块拆分');
  assert.equal(unitSummary({units:[item,repairs,running,{status:'NEEDS_HUMAN'},{status:'PAUSED'},
    {status:'COMPLETE',verdict:'FAIL'}]}),'子模块通过 1/6 · 1 个进行中 · 3 个需关注');
  assert.equal(unitState({...item,status:'READY'}),'waiting');
  assert.equal(unitStep(running),'设计 / 验证');
  assert.equal(unitStep({step:'3.5.audit'}),'模块审查');
  assert.equal(unitStep({flow:'classic',step:'2.4.r1/2.4.r2'}),'设计方案评审 1 / 设计方案评审 2');
  assert.equal(unitStep({flow:'infinity',step:'2.inf.e0.s002.plan'}),'AI 规划');
  assert.equal(unitStep({flow:'infinity',step:'3.mutation'}),'变异测试');
  assert.equal(unitAudit({flow:'classic',audit:{verdict:'PASS',passed:2,total:3}}),'结果评审通过 · 2/3 票');
  assert.equal(unitAudit(item),'模块审查通过 · 3/3');
  assert.equal(unitAudit(repairs),'模块审查 · 暂无结论');
});

test('模块筛选可按职责、模块、需求编号与回派历史组合，集成侧修复不算模块回派',()=>{
  const unit = {id:'counter',summary:'处理握手计数',requirements:['REQ-100'],status:'RUNNING'};
  const integration = {unit:'counter',route:'integration'};
  const routes = [integration,{unit:'counter',route:'module'}];
  for (const text of ['count','握手','req-1']) assert.equal(unitMatches(unit,'running',text,routes),true);
  assert.equal(unitMatches({...unit,flow:'infinity'},'running','infinity',routes),true);
  assert.equal(unitMatches(unit,'passed','',routes),false);
  assert.equal(unitMatches(unit,'returned','握手',[integration]),false);
  assert.equal(unitMatches(unit,'returned','握手',routes),true);
  assert.equal(unitMatches(unit,'returned','req-2',routes),false);
});

test('以批次和根因编号双重限定回派归属，支持多轮同一问题和顶层空模块',()=>{
  const routes = [{batch_id:'B1',issue_id:'I1',unit:'counter',route:'module'},
    {batch_id:'B2',issue_id:'I1',unit:'',route:'integration'},
    {batch_id:'B1',issue_id:'I2',unit:'mask',route:'module'}];
  const first = issueRoutes(routes,{batch_id:'B1',issue_id:'I1'});
  assert.equal(first.length,1);
  assert.equal(unitRepairLink(first[0]).href,route('counter'));
  assert.equal(unitRepairLink(routes[1]).href,route());
  assert.equal(unitRepairLink({...routes[1],unit:null}).text,'集成修复');
  const patch = unitRepairLink({...routes[1],unit:'mask'});
  assert.equal(patch.href,route('mask'));
  assert.equal(patch.text,'集成直修 · mask');
  assert.equal(issueRoutes(routes,{issue_id:'I1'}).length,0);
  assert.equal(issueRoutes(routes,{batch_id:'B2',issue_id:'I2'}).length,0);
});

test('顶层总审查只统计对应版本，本轮未执行时不会把模块或历史通过当作总审查通过',()=>{
  const audit = {attempt:3,verdict:'FAIL',points:[{verdict:'PASS'},{verdict:'FAIL'}]};
  const node = {id:'3.5.audit',attempt:3,status:'DONE'};
  const view = {nodes:[node],collab:{audits:[audit]},hierarchy:{units:[{audit:{verdict:'PASS',passed:4,total:4}}]}};
  assert.equal(topAudit(view),'总审查未通过 · 1/2');
  node.status='SKIPPED';
  assert.equal(topAudit(view),'总审查 · 本轮跳过');
  node.attempt++;
  node.status='RUNNING';
  assert.equal(topAudit(view),'总审查 · 执行中');
  node.status='DONE';
  assert.equal(topAudit(view),'总审查 · 已完成');
});

test('分层主流程时间轴单列拆分、集成和总审查，忽略调度器及子模块调用数',()=>{
  const tasks = [['2.split','planner'],['2.units','scheduler'],['3.1','design'],['3.2','verification'],
    ['3.5.audit','auditor']].map(([task,actor])=>({task,actor,agent:true}));
  const report = {flow:'hierarchical',stages:[{steps:[{tasks}]}],hierarchy:{units:[{agent_calls:15}]}};
  const rows = reviewTasks(report);
  assert.deepEqual(Array.from(rows,t=>t.actor),['planner','design','verification','auditor']);
  assert.deepEqual(Array.from(rows,t=>dualCallName(t.row,report.flow)),['拆分 Agent · 模块拆分','设计 Agent · 集成设计',
    '验证 Agent · 黑盒验证','独立审查 Agent · 顶层总审查']);
  assert.equal(reviewTasks({...report,flow:'collab'}).length,3);
});

test('父检查点不变时子模块进度仍刷新，切回其余流程隐藏模块入口',()=>{
  const nodes = new Map();
  function el(tag,cls,text) {
    return {tag,cls,text,children:[],dataset:{},append(...items){this.children.push(...items);},
      replaceChildren(...items){this.children=items;}};
  }
  function $(id) {
    if (!nodes.has(id)) nodes.set(id,el('div'));
    return nodes.get(id);
  }
  Object.assign(context,{$,el,icon:id=>el('svg',id),journeyLink:(href,text)=>Object.assign(el('a','',text),{href}),
    location:{hash:'#overview'},demoTimer:null});
  $('collab-view').hidden = true;
  const page = context.createHierarchyView();
  const unit = {id:'mask',status:'RUNNING',step:'3.1/3.2'};
  const view = {run_id:'run',updated:'unchanged',flow:'hierarchical',nodes:[],collab:{},hierarchy:{units:[unit]}};
  const tile = ()=>$('hierarchy-overview').children[1].children[0];
  page.sync(view);
  assert.equal($('units-tab').hidden,false);
  assert.equal(tile().href,route('mask'));
  assert.equal(tile().children[2].text,'collab · 3.1/3.2 · 设计 / 验证');
  unit.flow='infinity';
  unit.step='3.5.audit';
  page.sync(view);
  assert.equal(tile().children[2].text,'infinity · 3.5.audit · 模块审查');
  for (const flow of ['dual','collab','classic']) {
    page.sync(view);
    page.sync({flow});
    for (const id of ['hierarchy-overview','units-tab','units-pane','hierarchy-entry']) assert.equal($(id).hidden,true);
  }
});
