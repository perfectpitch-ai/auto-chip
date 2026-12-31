/* Prefer the partition frozen with this run. Only very old projections with
 * neither a partition nor dependencies need the original Collab mapping.
 * Keep work intervals, dispatch attempts, decisions and acceptance distinct.
 */
((root)=>{
  'use strict';
  const M=root.ProgressModel || require('./model.js');
  const phases=[
    {name:'需求与验收标准',short:'确定标准',icon:0,goal:'核对原始要求，确定要测哪些场景、怎样算通过。'},
    {name:'设计与验证协作',short:'设计与验证',icon:1,goal:'设计和验证两侧分别提交，核对接口约定并确认就绪。'},
    {name:'工程验证',short:'工程验证',icon:2,goal:'构建、仿真并检查测试是否能发现注入的故障。'},
    {name:'最终验收与交付',short:'验收交付',icon:4,goal:'失败时先查原因。通过后独立核查功能点，再做出口评审和最终验收。'}
  ];
  const actors={planner:'AI 规划',expert:'专项研究员',design:'设计侧',verification:'验证侧',gpt:'GPT 评审',gemini:'Gemini 评审',debug:'失败分析',
    criteria:'场景编制',auditor:'独立审查',mutants:'故障设计',eda:'仿真工具',scheduler:'调度器',input_check:'输入检查'};
  const names={'1':'需求检查','2.criteria':'冻结验收标准','3.1':'编写电路','3.2':'编写测试','3.sync':'双方确认',
    '3.report.design':'设计报告','3.report.verification':'验证报告',
    '3.plan':'方案评审','3.3':'构建与自检','3.4':'仿真回归','3.mutants':'生成故障样本','3.mutation':'故障检出检查',
    '3.5.debug':'失败归因','3.5.audit':'独立功能审查','3.5':'结果裁决','3.exit':'出口评审','4':'最终验收'};
  const gates=new Set(['1','2.criteria','3.sync','3.plan','3.3','3.4','3.mutation','3.5.debug','3.5.audit','3.5','3.exit','4']);
  const controls={human_required:'请求人工确认',human_resolution:'记录人工处理',paused:'运行暂停',resumed:'恢复运行',
    step_limit_reached:'已达本次步数上限'};
  const title=k=>names[k]||M.taskName(k);
  const role=k=>actors[k]||k||'未记录';
  const phaseOf=k=>[0,1,2,3,3,-1][M.stageOf(k)]??-1;
  // Kahn levels preserve forks and joins even when the stored order is not
  // topological. Keep unresolved tasks visible without manufacturing edges.
  function levels(nodes) {
    const byId=new Map(nodes.map(n=>[n.id,n])), out=new Map(nodes.map(n=>[n.id,[]]));
    const left=new Map();
    for(const n of nodes){
      const ids=new Set((n.deps||[]).filter(k=>byId.has(k)));
      left.set(n.id,ids.size);
      for(const k of ids)out.get(k).push(n);
    }
    const rows=[];
    let batch=nodes.filter(n=>!left.get(n.id));
    while(batch.length){
      rows.push(batch);
      const ready=[];
      for(const n of batch)for(const next of out.get(n.id)){
        const count=left.get(next.id)-1;
        left.set(next.id,count);
        if(!count)ready.push(next);
      }
      batch=ready.sort((a,b)=>(a.order||0)-(b.order||0));
    }
    const unresolved=nodes.filter(n=>left.get(n.id)>0);
    return {rows,unresolved};
  }
  function partition(status) {
    if(status.infinity?.stages?.length)return {source:'infinity',groups:status.infinity.stages};
    const graph=status.task_graph||[];
    const frozen=status.phases;
    if(frozen?.length){
      const ids=frozen.flatMap(g=>g.tasks||[]), member=new Set(ids);
      if(member.size===ids.length&&frozen.every(g=>g.name&&g.tasks?.length)&&
          (!graph.length||graph.length===ids.length&&graph.every(n=>member.has(n.id)))){
        return {source:'workflow',groups:frozen};
      }
    }
    if(!graph.length)return {source:'legacy',groups:[]};
    const {rows,unresolved}=levels(graph), groups=[];
    // Split at a fresh fan-out, keeping an isolated entry with its first
    // branch and a wide panel with the gates it feeds. These are explicitly
    // dependency groups, not inferred business stages.
    let last=0;
    for(const row of rows){
      const prior=groups.at(-1);
      if(!prior||prior.depth>=6||row.length>1&&last===1&&prior.depth>1){
        groups.push({name:'依赖组 '+(groups.length+1),tasks:[],depth:0});
      }
      const g=groups.at(-1);
      g.tasks.push(...row.map(n=>n.id));
      g.depth+=row.length>3?Math.ceil(row.length/2):1;
      last=row.length;
    }
    if(unresolved.length)groups.push({name:'依赖待核对',tasks:unresolved.map(n=>n.id)});
    return {source:'dependencies',groups};
  }
  function plan(status) {
    const {source,groups}=partition(status);
    if(source==='infinity'){
      const positions=new Map(),starts=new Map(),nodes=new Map(status.infinity.nodes.map(n=>[n.id,n]));
      const list=groups.map((g,i)=>{
        const members=g.tasks.map(id=>nodes.get(id)).filter(Boolean);
        for(const n of members){
          positions.set(n.id,i);
          if(n.start)starts.set(n.task+'@'+n.start,i);
        }
        const icon=({input:0,criteria:0,consult:3,challenge:2,release:4,verification:1,coauthor:1,rtl:1,revise:1})[g.action]
          ??Math.min(4,M.stageOf(members.at(-1)?.task||'1'));
        return {...g,ids:g.tasks,short:g.name,icon};
      });
      const locate=(id,attempt,at)=>starts.get(id+'@'+at)??positions.get(attempt?id+'-a'+attempt:id)??-1;
      return {source,list,locate};
    }
    if(!groups.length)return {source,list:phases,locate:phaseOf};
    const index=new Map();
    const list=groups.map(({name,tasks},i)=>{
      for(const id of tasks)index.set(id,i);
      const preset=phases.find(p=>p.name===name);
      const icon=tasks.includes('4')?4:Math.min(3,M.stageOf(tasks[0]));
      return {...(preset||{name,short:name,icon,goal:tasks.map(title).join('、')}),ids:tasks};
    });
    return {source,list,locate:id=>index.get(id)??-1};
  }
  const sum=(rows,key)=>{
    const values=rows.map(r=>r[key]).filter(Number.isFinite);
    return values.length?values.reduce((a,b)=>a+b,0):null;
  };
  // Intersecting time intervals are merged across both authors, all seats and retries.
  function union(tasks) {
    const spans=tasks.filter(t=>Number.isFinite(t.offset_ms)&&Number.isFinite(t.active_ms)&&t.active_ms>=0)
      .map(t=>[t.offset_ms,t.offset_ms+t.active_ms]).sort((a,b)=>a[0]-b[0]);
    if(!spans.length)return null;
    let right=-Infinity, total=0;
    for(const [l,r] of spans){total+=Math.max(0,r-Math.max(right,l));right=Math.max(right,r);}
    return Math.round(total*1000)/1000;
  }
  function collect(tasks){
    const calls=tasks.filter(t=>t.agent);
    const input=sum(calls,'input'),output=sum(calls,'output');
    const total=input==null&&output==null?null:(input??0)+(output??0);
    const complete=calls.filter(t=>!t.partial&&t.input!=null&&t.output!=null).length;
    const active=union(tasks);
    return {tasks,active,parallel:active==null?null:Math.max(0,(sum(tasks,'active_ms')||0)-active),
      incomplete:tasks.some(t=>!Number.isFinite(t.offset_ms)||!Number.isFinite(t.active_ms)),
      usage:{input,output,total,jobs:calls.length,partial:complete<calls.length,reported:complete,
        cli:calls.filter(t=>t.source==='cli').length,requests:sum(calls,'requests'),completed:sum(calls,'completed')}};
  }
  const byTime=(a,b)=>(Date.parse(a.at)-Date.parse(b.at))||0;
  function analysis(view,metrics,log) {
    const status=view.source;
    const m=M.common(status,metrics)?metrics:null;
    const dispatch=M.common(status,log)?log:null;
    const lookup=new Map((dispatch?.items||[]).map(row=>[row.task+'@'+row.at,row]));
    const all=(m?.stages||[]).flatMap(s=>s.steps.flatMap(x=>x.tasks.map(t=>{
      const entry=lookup.get(t.task+'@'+t.started_at);
      return {...t,entry:entry&&entry.attempt===t.attempt?entry:null};
    }))).sort((a,b)=>(a.offset_ms??Infinity)-(b.offset_ms??Infinity));
    const {source,list,locate}=plan(status);
    const groups=list.map((p,i)=>{
      const items=view.tasks.filter(n=>locate(n.occurrence?n.id:M.idOf(n))===i);
      const active=view.now.filter(n=>items.includes(n));
      const relevant=items.filter(n=>n.status!=='SKIPPED');
      const done=relevant.filter(M.finished).length;
      const stats=collect(all.filter(t=>locate(t.task||t.step,t.attempt,t.started_at)===i));
      const end=i===list.length-1&&status.status==='COMPLETE';
      const complete=done>0&&done===relevant.length;
      const failed=relevant.some(n=>['FAIL','INFRA_ERROR','BLOCKED'].includes(n.status));
      const tone=end||active.length?view.tone:failed?'red':complete?'green':'grey';
      const label=end||active.length?view.label:failed?'未通过':complete?'已完成':
        !relevant.length?'已跳过':done?'部分完成':stats.tasks.length?'等待复验':'未开始';
      const actual=source==='infinity'?stageState(p,view,active):null;
      return {...p,i,items,count:relevant.length,done,focus:active,tone,label,...actual,...stats};
    });
    const latest=status.loops?.at(-1);
    const back=latest?.edges?.map(([a,b])=>[locate(a),locate(b)]).find(([a,b])=>a>=b&&b>=0);
    const pending=source!=='infinity'&&back&&!latest.closed?back:null;
    return {view,m,dispatch,groups,all,totals:collect(all),pending,partition:source,locate,
      gates:trail(status,dispatch,all),unknown:all.filter(t=>locate(t.task||t.step,t.attempt,t.started_at)<0)};
  }
  function stageState(p,view,active){
    if(p.prior)return {tone:'grey',label:'旧基线'};
    if(p.status==='RETURNED')return {tone:'violet',label:'已退回'};
    if(p.status==='FAILED')return {tone:'red',label:'未通过'};
    if(p.status==='CANCELLED')return {tone:'grey',label:'已取消'};
    if(p.status==='DONE')return {tone:'green',label:p.evidence?.acceptance==='PASS'?'验收通过':'已完成'};
    if(p.status==='WAITING')return {tone:'amber',label:'待确认'};
    if(view.state==='paused')return {tone:'grey',label:'已暂停'};
    return {tone:active.length?'blue':'grey',label:p.action==='planning'?'规划中':active.length?'进行中':'待执行'};
  }
  function judgment(status,row,latest=true){
    const k=row.task, r=row.round, act=row.decision?.action, c=row.prior_baseline?{}:status.collab||{};
    const review=(k==='3.plan'||k==='3.exit')?(c.reviews||[]).find(v=>v.round===r&&'3.'+v.stage===k):null;
    const audit=k==='3.5.audit'?(c.audits||[]).find(v=>v.round===r&&v.attempt===row.attempt):null;
    const exchange=k==='3.sync'?(row.exchange||c.messages?.find(v=>v.round===r)):null;
    const loop=row.batch_id&&gates.has(k)?status.loops?.findIndex(l=>l.batch_id===row.batch_id):-1;
    // Only the most recent delivery can inherit the run-level result.
    // Earlier Infinity visits may have their own frozen acceptance record.
    const delivery=k==='4'&&status.infinity?.nodes?.find(n=>n.task===k&&n.start===row.at&&n.attempt===row.attempt);
    const receipt=delivery&&status.infinity.stages?.find(g=>g.tasks.includes(delivery.id))?.evidence?.acceptance;
    const accepted=receipt||(latest&&!row.prior_baseline&&!delivery?.prior&&status.status==='COMPLETE'?status.acceptance:null);
    let state='已记录',tone='grey';
    if(row.status==='WAITING'||act==='human') [state,tone]=['待人工确认','amber'];
    else if(row.status==='RUNNING') [state,tone]=['进行中','blue'];
    else if(k==='4'&&row.status==='DONE'&&['PASS','FAIL'].includes(accepted))
      [state,tone]=accepted==='PASS'?['验收通过','green']:['未通过','red'];
    else if(['repair','revise','supplement'].includes(act)||row.batch_id&&gates.has(k))
      [state,tone]=[act==='supplement'?'需补证':'退回','violet'];
    else if(act==='discuss'||exchange?.blocked?.length) [state,tone]=['继续协商','amber'];
    else if(row.status==='FAIL'||row.status==='INFRA_ERROR'||audit?.verdict==='FAIL'||review?.verdict==='FAIL')
      [state,tone]=[row.status==='INFRA_ERROR'?'执行异常':'未通过','red'];
    else if(k==='4'&&row.status==='DONE') [state,tone]=['已结束','grey'];
    else if(act==='advance'||row.status==='PASS'||audit?.verdict==='PASS'||review?.verdict==='PASS')
      [state,tone]=[k==='3.sync'?'已确认':k==='3.5'?'放行':'通过','green'];
    else if(row.status==='REUSED') [state,tone]=['沿用','blue'];
    else if(['DONE','COMPLETE'].includes(row.status)) [state,tone]=['已完成','green'];
    else if(row.status==='ENDED') state='已结束';
    else if(row.status) state=M.stepState(row);
    return {title:title(k),state,tone,review,audit,exchange,loop,act};
  }
  function trail(s,dispatch,tasks) {
    const clock=new Map(tasks.map(t=>[t.task+'@'+t.started_at,t]));
    const result=[];
    const delivery=dispatch?.items?.findLast(row=>row.task==='4'&&!row.prior_baseline);
    for(const row of dispatch?.items||[]){
      if(!gates.has(row.task)) continue;
      const metric=clock.get(row.task+'@'+row.at);
      const t=metric?.attempt===row.attempt?metric:null;
      const waiting=row.status==='WAITING'&&dispatch.controls?.find(x=>x.task===row.task&&x.kind==='human_required');
      result.push({...judgment(s,row,row===delivery),id:row.id+'@'+row.at,at:row.decision?.at||waiting?.at||t?.finished_at||row.at,
        round:row.round,orderAt:row.at,row,metric:t,task:row.task});
    }
    // A reviewer may have submitted evidence even when the program has not
    // released a gate. Unpaired records must remain accessible in this case.
    for(const review of s.collab?.reviews||[]){
      if(result.some(d=>d.review===review))continue;
      const task='3.'+review.stage;
      const seats=(dispatch?.items||[]).filter(i=>i.round===review.round&&i.task.startsWith(task+'.'));
      const at=seats.at(-1)?.at;
      result.push({review,task,id:task+'-report-'+review.round,title:title(task)+'报告',round:review.round,
        state:review.verdict==='PASS'?'报告通过':'报告未通过',tone:review.verdict==='PASS'?'blue':'red',at});
    }
    for(const audit of s.collab?.audits||[]) {
      if(result.some(d=>d.audit===audit))continue;
      result.push({audit,task:'3.5.audit',id:'audit-'+audit.round+'-'+audit.attempt,round:audit.round,
        title:'独立功能审查',state:audit.verdict==='PASS'?'通过':'未通过',tone:audit.verdict==='PASS'?'green':'red'});
    }
    for(const ctrl of dispatch?.controls||[]){
      const kind=ctrl.kind;
      if(!controls[kind])continue;
      const wait=kind==='human_required';
      const name=kind==='human_resolution'&&!ctrl.recorded?'恢复运行':controls[kind];
      result.push({id:'control-'+result.length,at:ctrl.at,ctrl,task:ctrl.task,title:name,
        state:wait?'转人工':kind==='human_resolution'&&ctrl.recorded?'已处理':'已记录',tone:wait?'amber':'blue'});
    }
    return result.sort((a,b)=>!a.at||!b.at?Number(!!b.at)-Number(!!a.at):byTime(a,b));
  }
  // A shared requirement or a text fragment alone does not identify the same
  // verification evidence. Require a shared check on the same requirement.
  function relatedPoints(status,review,issue){
    const audit=status.collab?.audits?.at(-1);
    if(!audit||!issue.requirement_id||!issue.check_ids?.length||audit.round<review.round)return null;
    const points=audit.points.filter(p=>p.requirement_id===issue.requirement_id&&
      p.check_ids?.some(check=>issue.check_ids.includes(check)));
    return points.length?{...audit,points}:null;
  }
  const api={phases,role,title,phaseOf,levels,partition,plan,union,collect,analysis,judgment,trail,relatedPoints};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.CollabModel=api;
})(globalThis);
