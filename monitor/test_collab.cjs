// node --test monitor/test_collab.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');

const context = {document:{activeElement:null},location:{hash:'#collab'}};
vm.runInNewContext(fs.readFileSync(__dirname+'/collab.js','utf8'),context);
const {poolIssue,poolOwners,collabTarget,updateCollabList} = context;

test('方案与出口校验共享汇总页，按两席实际版本区分本轮和历史',()=>{
  for (const key of ['3.plan','3.exit.gpt','3.exit.gemini','3.exit','gpt','gemini']) {
    assert.equal(collabTarget(key),'#collab/reviews');
  }
  context.location.hash='#collab/reviews';
  assert.equal(vm.runInContext('collabRoute()',context),true);
  const record={stage:'plan',round:1,verdict:'PASS',reports:{gpt:{attempt:1},gemini:{attempt:2}}};
  const view={collab:{reviews:[record],round:1},nodes:[
    {id:'3.plan',progress:{verdict:'PASS'}},{id:'3.plan.gpt',attempt:1},{id:'3.plan.gemini',attempt:2},
  ]};
  assert.equal(context.currentReview(view,'plan'),record);
  assert.equal(context.currentReview(view,'exit'),undefined);
  view.nodes[2].attempt=3;
  assert.equal(context.currentReview(view,'plan'),undefined);
  view.nodes[2].attempt=2;
  view.collab.round++;
  assert.equal(context.currentReview(view,'plan'),undefined);
});

test('GPT 单席的方案与出口都只画一个评审节点，也不等待其他模型',()=>{
  const el = (tag,cls,text='')=>({
    tag,cls,text,dataset:{},children:[],append(...items){this.children.push(...items);},
  });
  const dom = {el,journeyLink:(url,text)=>({...el('a','',text),url})};
  vm.runInNewContext(fs.readFileSync(__dirname+'/collab.js','utf8'),dom);
  const nodes=['3.plan','3.plan.gpt','3.exit','3.exit.gpt'].map(id=>({
    id,attempt:3,progress:{verdict:'PASS',summary:'GPT 通过'},status:'DONE',
  }));
  const reviews=['plan','exit'].map(stage=>({stage,round:2,verdict:'PASS',issues:[],
    reports:{gpt:{attempt:3,verdict:'PASS',model:'example-gpt'}}}));
  const view={nodes,collab:{round:2,messages:[{round:2}],reviews,audits:[{round:2}]},loops:[]};
  assert.equal(dom.reviewTitle(view),'GPT 单席评审');
  for (const record of reviews) {
    const stage=record.stage;
    assert.equal(dom.currentReview(view,stage),record);
    assert.deepEqual([...dom.reviewParents(view)['3.'+stage]],['3.'+stage+'.gpt']);
    const card=JSON.stringify(dom.pairCard(view,stage,record));
    assert.ok(card.includes('#agents/3.'+stage+'.gpt-a3'));
    assert.ok(!/gemini/i.test(card));
    assert.ok(!/gemini/i.test(JSON.stringify(dom.pairCard(view,stage,null))));
  }
  const replay=dom.pairedReplay(view);
  assert.ok(!/gemini/i.test(JSON.stringify([dom.reviewParents(view),replay])));
  assert.equal(replay.rounds.filter(r=>r['3.plan.gpt'] || r['3.exit.gpt']).length,2);
});

test('双审回放在方案失败时停在构建前，出口失败时重新评审并重新仿真',()=>{
  const nodes=['3.plan.gpt','3.plan.gemini','3.exit.gpt','3.exit.gemini'].map(id=>({id}));
  const view={nodes,collab:{messages:[1,2,3].map(round=>({round})),audits:[{round:2},{round:3}],reviews:[
    {stage:'plan',round:1,verdict:'FAIL'},
    {stage:'plan',round:2,verdict:'PASS'},{stage:'exit',round:2,verdict:'FAIL'},
    {stage:'plan',round:3,verdict:'PASS'},{stage:'exit',round:3,verdict:'PASS'},
  ]},loops:[4,10].map(length=>({kind:'repair',closed:true,steps:Array(length)}))};
  const {rounds,returns}=context.pairedReplay(view);
  assert.equal(rounds.filter(r=>r['3.plan.gemini'] && r['3.plan.gpt']).length,3);
  assert.equal(rounds.filter(r=>r['3.exit.gemini'] && r['3.exit.gpt']).length,2);
  assert.equal(rounds.filter(r=>r['3.4']).length,2);
  assert.equal(rounds[returns[0].start-1]['3.plan'],'deciding');
  assert.equal(rounds[returns[1].start-1]['3.exit'],'deciding');
  assert.equal(rounds[returns[1].end]['3.exit'],'deciding');
});

test('双审卡片显示两席各自的模型、任务和同一条款的两条反馈',()=>{
  const el = (tag,cls,text='')=>({
    tag,cls,text,dataset:{},children:[],append(...items){this.children.push(...items);},
  });
  const dom = {el,journeyLink:(url,text)=>({...el('a','',text),url})};
  vm.runInNewContext(fs.readFileSync(__dirname+'/collab.js','utf8'),dom);
  const record={round:1,stage:'exit',verdict:'FAIL',reports:{
    gpt:{attempt:4,verdict:'FAIL',model:'actual-gpt'},gemini:{attempt:2,verdict:'FAIL',model:'actual-gemini'},
  },issues:['gpt','gemini'].map(reviewer=>({
    reviewer,requirement_id:'SPEC-001',check_ids:['CHK-001'],suggested_side:'both',
    severity:'P1',category:'missing_check',scenario_id:'SC-901',
    problem:reviewer+' 的问题',action:'补充断言',
  }))};
  const view={nodes:[{id:'3.exit.gpt'},{id:'3.exit.gemini'}]};
  const card = dom.pairCard(view,'exit',record);
  assert.equal(card.children.filter(c=>c.cls==='pair-issue').length,2);
  const rendered=JSON.stringify(card);
  for (const part of ['actual-gpt','actual-gemini','#agents/3.exit.gpt-a4','#agents/3.exit.gemini-a2',
    'SPEC-001','CHK-001','P1','判据缺失','SC-901','gpt 的问题','gemini 的问题','补充断言','未通过'])
    assert.ok(rendered.includes(part));
  Object.assign(record.issues[1],{disposition:'advisory',severity:'P2',category:'enhancement'});
  const mixed = JSON.stringify(dom.pairCard(view,'exit',record));
  for (const text of ['必修 1 · 建议 1','建议（可选）','P1','P2','改进建议']) assert.ok(mixed.includes(text));
});

function reviewPage(Notification,localStorage) {
  const elements = {};
  const $ = id=>elements[id] ||= {
    classList:{toggle(){}}, setAttribute(k,v){this[k]=v;}, getAttribute(k){return this[k];},
  };
  const dom = {$,Notification,localStorage};
  vm.runInNewContext(fs.readFileSync(__dirname+'/collab.js','utf8'),dom);
  return {$,sync:dom.createReviewStatus(),button:$('review-notify')};
}

test('评审停点默认仅在页面持续提醒，主动开启后每次停点只通知一次，重载不重复',async()=>{
  const sent=[], saved=new Map();
  let prompts=0;
  class Notification {
    static permission='default';
    static requestPermission(){ prompts++; this.permission='granted'; }
    constructor(title,options){ sent.push({title,...options}); }
  }
  const storage={getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,v)};
  const view={run_id:'run-A',wait:'私有问题摘要',nodes:[
    {id:'3.plan',progress:{verdict:'FAIL'}},{id:'3.plan.gpt',attempt:6},
    {id:'3.5.audit',status:'DONE',attempt:8},
  ],collab:{round:5,review_status:{round:3,limit:3,stop_id:'one'},
    reviews:[{round:5,stage:'plan',verdict:'FAIL',reports:{gpt:{attempt:6}},
      issues:[{disposition:'required'},{disposition:'advisory'}]}],
    audits:[{round:5,attempt:8,points:[{verdict:'PASS',suggestion:'可增补随机组合'}]}]}};
  const {$,sync,button}=reviewPage(Notification,storage);
  sync(view);
  assert.equal(prompts,0);
  assert.equal(sent.length,0);
  assert.equal($('review-round').textContent,'GPT 评审 3/3 轮');
  assert.match($('review-counts').textContent,/必修 1 · 建议 1/);
  assert.match($('review-audit').textContent,/必修 0 · 建议 1/);
  assert.match($('review-stop').textContent,/私有问题摘要/);
  await button.onclick();
  assert.equal(prompts,1);
  sync(view);
  assert.equal($('review-stop').hidden,false);
  const reloaded=reviewPage(Notification,storage);
  reloaded.sync(view);
  assert.equal(sent.length,1);
  assert.ok(!JSON.stringify([sent,[...saved]]).includes('私有'));
  view.collab.review_status.stop_id='two';
  reloaded.sync({...view,demo:true});
  assert.equal(sent.length,1);
  reloaded.sync(view);
  assert.equal(sent.length,2);
  await reloaded.button.onclick();
  view.collab.review_status.stop_id='three';
  reloaded.sync(view);
  assert.equal(sent.length,2);
  delete view.collab.review_status.stop_id;
  sync(view);
  assert.equal($('review-stop').hidden,true);
  sync({flow:'classic'});
  assert.equal($('review-status').hidden,true);
});

test('浏览器已授权时仍需主动开启，禁用存储时页内去重，拒绝授权或不支持通知仍可看到停机原因',async()=>{
  let sent=0;
  class Notification {
    static permission='granted';
    static requestPermission(){ throw Error('不应发起请求'); }
    constructor(){ sent++; }
  }
  const view={run_id:'run-A',nodes:[],collab:{review_status:{round:3,limit:3},reviews:[]}};
  const {sync,button}=reviewPage(Notification);
  sync(view);
  await button.onclick();
  assert.equal(sent,0);
  view.collab.review_status.stop_id='one';
  sync(view);
  sync(view);
  assert.equal(sent,1);
  reviewPage(Notification).sync(view);
  assert.equal(sent,1);
  Notification.permission='denied';
  for (const api of [Notification,undefined]) {
    const page=reviewPage(api);
    page.sync(view);
    assert.equal(page.button.hidden,true);
    assert.match(page.$('review-stop').textContent,/已达评审上限/);
    assert.match(page.$('review-notice').textContent,/仅在页面提醒/);
  }
});

test('场景仅冻结一次，缺少判定时先返修，变异未检出时不进入审查',()=>{
  const nodes=['3.plan.gpt','3.exit.gpt'].map(id=>({id}));
  const view={nodes,collab:{messages:[1,2,3].map(round=>({round})),audits:[{round:3}],reviews:[
    ...[1,2,3].map(round=>({stage:'plan',round,verdict:'PASS'})),{stage:'exit',round:3,verdict:'PASS'},
  ],assurance:[
    {round:1,stage:'scenarios',passed:false},{round:2,stage:'scenarios',passed:true},
    {round:2,stage:'mutation',passed:false},{round:3,stage:'scenarios',passed:true},
    {round:3,stage:'mutation',passed:true},
  ]},loops:[]};
  const {rounds}=context.pairedReplay(view);
  for (const [id,n] of [['2.criteria',1],['3.4',3],['3.mutants',2],['3.mutation',2],['3.5.audit',1],['3.exit',1]]) {
    assert.equal(rounds.filter(r=>r[id]).length,n);
  }
  for (const key of ['2.criteria','3.mutants','3.mutation','criteria','mutants']) {
    assert.equal(collabTarget(key),'#collab/reviews');
  }
});

test('领取信息按批次和账本编号关联，不能把建议侧或收件方当作负责人',()=>{
  const base = {issue_id:'I1',ledger_ids:['I1','I2'],suggested_side:'design'};
  const pool = [
    {...base,batch_id:'B1',owners:[]}, {...base,batch_id:'B2',owners:['verification']},
    {...base,batch_id:'B3',owners:['verification','design']},
  ];
  const book = {workspace:{pool}};
  assert.equal(poolOwners(poolIssue(book,'B1','I2')),'尚未认领');
  assert.equal(poolOwners(poolIssue(book,'B2','I1')),'验证侧认领');
  assert.equal(poolOwners(poolIssue(book,'B3','I2')),'设计与验证共同认领');
  assert.equal(poolIssue(book,'B4','I1'),undefined);
});

test('任务根据协作内容跳转，问题链接指向对应批次',()=>{
  assert.equal(collabTarget('3.1'),'#collab/chat');
  assert.equal(collabTarget('3.sync'),'#collab/board');
  assert.equal(collabTarget('3.5.debug'),'#collab/pool');
  assert.equal(collabTarget('3.2','B1'),'#collab/pool/B1');
  context.location.hash = '#collab/pool/B1/I1';
  assert.equal(vm.runInContext('collabRoute()',context),true);
  context.location.hash = '#agents/3.1-a1';
  assert.equal(vm.runInContext('collabRoute()',context),false);
});

test('独立审查按实际尝试号、批次和功能点定位，拒绝串到同 ID 的另一轮',()=>{
  const {auditIssueRoute}=context;
  const auditNode=vm.runInContext('auditNode',context);
  const issue={point_id:'POINT.1',requirement_id:'SPEC-1'};
  const points=[{id:issue.point_id,requirement_id:issue.requirement_id}];
  const book={audits:[{attempt:4,batch_id:'B1',points},{attempt:7,batch_id:'B2',points}]};
  assert.equal(collabTarget('3.5.audit'),'#collab/audit');
  assert.equal(collabTarget('auditor'),'#collab/audit');
  assert.equal(auditNode({nodes:[{id:'3.5.debug'}]}),undefined);
  assert.equal(auditIssueRoute(book,'B2',issue),'#collab/audit/7/POINT.1');
  assert.equal(auditIssueRoute(book,'B1',{...issue,requirement_id:'SPEC-2'}),undefined);
  assert.equal(auditIssueRoute({},'B1',issue),undefined);
  for (const [hash,expected] of [['#collab/audit',true],['#collab/audit/4',true],
    ['#collab/audit/4/POINT.1',true],['#collab/audit/0',false],['#collab/audit/4/X/Y',false]]) {
    context.location.hash=hash;
    assert.equal(vm.runInContext('collabRoute()',context),expected);
  }
});

test('功能点统计和筛选按独立审查结论，覆盖需求、检查点、激励、Checker 与理由',()=>{
  const {auditSummary,auditMatches}=context;
  const first={id:'POINT-1',verdict:'PASS',requirement_id:'SPEC-1'};
  const point={...first,id:'POINT-2',verdict:'FAIL',behavior:'保持',reason:'缺少断言',check_ids:['CHK-2'],
    stimulus_ref:'engineering/verification/stim.sv#L9',tb_ref:'engineering/verification/check.sv#L22'};
  assert.equal(auditSummary({round:8,verdict:'FAIL',points:[first,point]}),'第 8 轮 · 未通过 · 1/2 个功能点通过');
  for (const word of ['point-2','spec-1','chk-2','保持','断言','stim.sv#l9','check.sv#l22']) {
    assert.equal(auditMatches(point,word,'all'),true);
    assert.equal(auditMatches(point,word,'FAIL'),true);
    assert.equal(auditMatches(point,word,'PASS'),false);
  }
  assert.equal(auditMatches(point,'未出现','FAIL'),false);
  const withAdvice={...first,suggestion:'增加随机组合'};
  assert.equal(auditMatches(withAdvice,'随机','advisory'),true);
  assert.equal(auditMatches(point,'','advisory'),false);
  assert.match(auditSummary({round:1,verdict:'PASS',points:[withAdvice]}),/通过 · 1\/1 个功能点通过 · 1 条建议/);
});

test('仅定位当前审查已公开的确切文件版本，历史路径、未公开证据和同名异侧文件不互相替代',()=>{
  const {auditSource}=context;
  const record={attempt:4};
  const node={id:'3.5.audit',attempt:4,status:'DONE'};
  const files=[{path:'engineering/design/dut.sv'},{path:'engineering/verification/dut.sv'},{path:'documents/验证方案.md'}];
  const snapshot={nodes:[node],files};
  const ref='engineering/verification/dut.sv#L13';
  assert.equal(auditSource(snapshot,record,ref).file,files[1]);
  assert.equal(auditSource(snapshot,record,ref).line,13);
  assert.equal(auditSource(snapshot,record,'docs/验证方案.md#L2').file,files[2]);
  assert.equal(auditSource(snapshot,record,'evidence/log#L3'),undefined);
  assert.equal(auditSource(snapshot,record,'dut.sv#L2'),undefined);
  assert.equal(auditSource(snapshot,{attempt:3},ref),undefined);
  node.status='SKIPPED';
  assert.equal(auditSource(snapshot,record,ref),undefined);
});

test('轮询只更新有变更的行，保留展开状态、键盘焦点和阅读位置',()=>{
  const children=[];
  const rect=()=>({top:0,bottom:100});
  const list={children,scrollTop:70,getBoundingClientRect:rect,
    insertBefore(node){children.push(node);}};
  function build() {
    const detail={open:false,focus(){context.document.activeElement=detail;}};
    return {dataset:{},querySelector:()=>detail,getBoundingClientRect:rect,
      contains:node=>node===detail,replaceWith(node){children[children.indexOf(this)]=node;}};
  }
  const rows=[{id:'I1',version:1},{id:'I2',version:2}];
  const draw=()=>updateCollabList(list,rows,row=>row.id,build);
  draw();
  const [first,second]=children;
  const expanded=second.querySelector('details');
  expanded.open=true;
  expanded.focus();
  rows[1].version++;
  rows.push({id:'I3',version:1});
  draw();
  assert.equal(children.length,3);
  assert.equal(children[0],first);
  assert.notEqual(children[1],second);
  assert.equal(children[1].querySelector('details').open,true);
  assert.equal(context.document.activeElement,children[1].querySelector('details'));
  assert.equal(list.scrollTop,70);
});
