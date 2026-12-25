// node --test monitor/test_collab.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');

const context = {document:{activeElement:null},location:{hash:'#collab'}};
vm.runInNewContext(fs.readFileSync(__dirname+'/collab.js','utf8'),context);
const {poolIssue,poolOwners,collabTarget,updateCollabList} = context;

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
