// node --test monitor/test_review.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');
const context = {};
vm.runInNewContext(fs.readFileSync(__dirname+'/review.js','utf8'),context);
const {reviewIntervals, reviewTasks, dualCallName, inTimingScope} = context;

test('独立场景和变异设计计入模型调用，EDA 变异仿真另计',()=>{
  const tasks = [{task:'2.criteria',actor:'criteria',agent:true},{task:'3.mutants',actor:'mutants',agent:true},
    {task:'3.mutation',actor:'eda',agent:false}];
  const rows = reviewTasks({flow:'collab',stages:[{steps:[{tasks}]}]});
  assert.equal(rows.length,2);
  assert.equal(dualCallName(rows[0].row,'collab'),'场景 Agent · 必测场景');
  assert.equal(dualCallName(rows[1].row,'collab'),'变异 Agent · 变异方案');
});

test('只在独立协作中按 GPT 和 Gemini 分列两处评审，不计入汇总裁决',()=>{
  const tasks = ['plan','exit'].flatMap(stage=>['gpt','gemini','scheduler'].map(actor=>({
    task:'3.'+stage+(actor==='scheduler' ? '' : '.'+actor), actor, agent:actor!=='scheduler',
    offset_ms:stage==='plan' ? 10 : 30, active_ms:5,
  })));
  const report = {flow:'collab',stages:[{steps:[{tasks}]}]};
  const rows = reviewTasks(report);
  assert.equal(rows.length,4);
  assert.equal(reviewIntervals(rows).overlap,10000);
  assert.equal(dualCallName(rows[0].row,'collab'),'GPT · 方案评审');
  assert.equal(dualCallName(rows[3].row,'collab'),'Gemini · 出口一致性校验');
  assert.equal(reviewTasks({...report,flow:'hierarchical'}).length,0);
});

test('协作流程按三位实际执行者分别统计，跳过 Debug 时没有虚构的任务', () => {
  const tasks = [
    ['3.1','design'],['3.2','verification'],['3.sync','scheduler'],['3.4','eda'],
    ['3.5.debug','debug'],['3.5','scheduler'],
  ].map(([task,actor])=>({task,actor,agent:actor!=='debug'}));
  const report = {flow:'collab',stages:[{steps:[{tasks}]}]};
  assert.equal(reviewTasks(report).length,2);
  tasks[4].agent = true;
  const rows = reviewTasks(report);
  assert.equal(rows.length,3);
  assert.equal(rows.filter(t=>inTimingScope(t,'debug'))[0].row.task,'3.5.debug');
  assert.equal(rows.filter(t=>inTimingScope(t,'verification')).length,1);
  assert.equal(dualCallName(rows[2].row,report.flow),'Debug Agent · 只读查因');
});

test('独立审查与 Debug 分开统计，保留多次复审，不计入设计或验证作者', () => {
  const tasks = [
    ['3.5.debug','debug'],['3.5.audit','auditor'],['3.5','scheduler'],['3.5.audit','auditor'],
  ].map(([task,actor],i)=>({task,actor,agent:true,offset_ms:i*10,active_ms:5}));
  const report={flow:'collab',stages:[{steps:[{tasks}]}]};
  const rows=reviewTasks(report);
  const audits=rows.filter(t=>inTimingScope(t,'auditor'));
  assert.equal(rows.length,3);
  assert.equal(audits.length,2);
  assert.equal(reviewIntervals(audits).active,10000);
  assert.equal(dualCallName(audits[0].row,'collab'),'独立审查 Agent · 功能点核对');
  assert.equal(rows.filter(t=>inTimingScope(t,'verification')).length,0);
  assert.equal(rows.filter(t=>inTimingScope(t,'debug')).length,1);
  assert.equal(reviewTasks({...report,flow:'dual'}).length,0);
});

test('双 Agent 时间轴按作者区分对齐与归因，排除调度、EDA 和未预留的调用', () => {
  const tasks = [
    ['1','input_check'], ['2.3.request','verification'], ['2.3.offer','design'],
    ['2.3.confirm','verification'], ['3.3','eda'], ['3.5.check','verification'],
    ['3.5','scheduler'], ['3.5.check','verification'], ['3.1','design',false],
  ].map(([task,actor,agent=true])=>({task,actor,agent}));
  const rows = reviewTasks({flow:'dual',stages:[{steps:[{tasks}]}]});
  const ids = scope => Array.from(rows.filter(t=>inTimingScope(t,scope)), t=>t.row.task);
  assert.deepEqual(ids('design'),['2.3.offer']);
  assert.deepEqual(ids('verification'),['2.3.request','2.3.confirm','3.5.check','3.5.check']);
  assert.deepEqual(ids('diagnosis'),['3.5.check','3.5.check']);
  assert.equal(rows.length,5);
  assert.equal(new Set(rows.map(t=>t.key)).size,5);
  assert.ok(rows.every(t=>t.start===null && t.end===null && !t.seat));
  assert.equal(dualCallName(rows[1].row),'设计 Agent · 回应观测需求');
  assert.equal(dualCallName(rows[3].row),'验证 Agent · 结果归因');
  assert.equal(dualCallName({task:'2.1'}),'');
});

test('双 Agent 同时起草时合并重叠，归因单独计入验证侧', () => {
  const tasks = [
    {task:'2.1',actor:'design',agent:true,offset_ms:1,active_ms:5},
    {task:'2.2',actor:'verification',agent:true,offset_ms:2,active_ms:5},
    {task:'3.5.check',actor:'verification',agent:true,offset_ms:12,active_ms:2},
  ];
  const rows = reviewTasks({flow:'dual',stages:[{steps:[{tasks}]}]});
  const combined = reviewIntervals(rows);
  assert.equal(combined.active,8000);
  assert.equal(combined.overlap,4000);
  assert.equal(reviewIntervals(rows.filter(t=>inTimingScope(t,'verification'))).active,7000);
});

test('只选评审席位，保留重复执行和运行中的调用，缺时间不补零', () => {
  const base = {offset_ms:100,active_ms:15,agent:true};
  const tasks = [
    {...base,task:'2.3.request'}, {...base,task:'2.5'}, {...base,task:'2.4.r1',agent:false},
    {...base,task:'3.5.r2',started_at:'a'}, {...base,task:'3.5.r2',started_at:'b',offset_ms:115},
    {...base,task:'2.4.r1',active_ms:null}, {...base,task:'2.5.r3',offset_ms:2.579,running:true},
    {...base,task:'2.5.r4'}, {...base,task:'3.5.r1x'}
  ];
  const rows = reviewTasks({stages:[{steps:[{tasks}]}]});
  assert.equal(rows.length,4);
  assert.equal(rows[0].start,2579);
  assert.equal(rows[0].seat,3);
  assert.equal(rows[0].row.running,true);
  assert.notEqual(rows[1].key,rows[2].key);
  assert.equal(rows[3].start,null);
  assert.equal(rows[3].end,null);
});

test('三席并行的全重叠区间按墙钟时间只计一次', () => {
  const s = reviewIntervals([{start:0,end:8},{start:3,end:12},{start:5,end:9},{start:15,end:18}]);
  assert.equal(s.active,15);
  assert.equal(s.overlap,6);
  assert.equal(s.peak,3);
});

test('边界相接、零时长及无任务不产生重叠', () => {
  const s = reviewIntervals([{start:0,end:1},{start:1,end:3},{start:2,end:2}]);
  assert.equal(s.active,3);
  assert.equal(s.overlap,0);
  assert.equal(s.peak,1);
  assert.equal(reviewIntervals([]).peak,0);
});
