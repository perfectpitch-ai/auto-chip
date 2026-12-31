/* Read-only view model. Keep module disposition, work stage and acceptance independent.
 * The same projections drive the accessible labels, chart and evidence sheets.
 */
((root) => {
  'use strict';

  const stages = [
    {name:'需求确认', short:'需求', icon:'spec', goal:'读懂需求，确定哪些情况必须测试。'},
    {name:'设计与验证', short:'开发', icon:'layers', goal:'一边实现电路，一边独立编写测试，核对双方的约定。'},
    {name:'仿真测试', short:'仿真', icon:'wave', goal:'让电路运行测试，比较实际输出和预期结果。'},
    {name:'结果复核', short:'复核', icon:'inspect', goal:'逐项检查测试证据，查找漏测和未解决的问题。'},
    {name:'验收交付', short:'验收', icon:'box', goal:'核对最终版本和工程证据，给出验收结论。'},
    {name:'阶段待定', short:'待定', icon:'wait', goal:'尚无可确认的当前步骤。'}
  ];
  const states = {
    human:{label:'等你确认',icon:'person',tone:'amber'},
    failed:{label:'验收未通过',icon:'error',tone:'red'},
    error:{label:'执行异常',icon:'error',tone:'red'},
    offline:{label:'数据缺失',icon:'offline',tone:'red'},
    active:{label:'进行中',icon:'activity',tone:'blue'},
    paused:{label:'已暂停',icon:'pause',tone:'grey'},
    ready:{label:'待继续',icon:'play',tone:'grey'},
    idle:{label:'未启动',icon:'wait',tone:'grey'},
    unknown:{label:'结论待确认',icon:'wait',tone:'grey'},
    passed:{label:'验收通过',icon:'check',tone:'green'}
  };
  const priority=Object.keys(states);
  const taskLabels={
    '1':'核对原始需求','2.criteria':'列出必测场景','2.split':'拆分模块','2.units':'开发子模块',
    '2.1':'制定设计方案','2.2':'制定验证方案','2.3':'核对接口','2.3.request':'提出观察需求',
    '2.3.offer':'回应接口需求','2.3.confirm':'确认接口','2.3.judge':'复核接口',
    '2.4':'评审设计方案','2.5':'评审验证方案','2.6':'核对方案一致性',
    '3.1':'编写电路代码','3.2':'编写测试程序','3.sync':'核对双方提交','3.plan':'汇总方案评审',
    '3.report.design':'设计报告','3.report.verification':'验证报告',
    '3.plan.gpt':'GPT 评审方案','3.plan.gemini':'Gemini 评审方案',
    '3.3':'构建与自检','3.4':'运行仿真测试','3.mutants':'设计故障样本','3.mutation':'检查故障检出率',
    '3.5.debug':'定位失败原因','3.5.audit':'独立核查功能点','3.5.check':'分析验证结果','3.5':'复核结果',
    '3.exit.gpt':'GPT 校验交付条件','3.exit.gemini':'Gemini 校验交付条件',
    '3.exit':'检查交付条件','4':'验收交付'
  };
  const taskStates={
    DONE:'已完成',REUSED:'沿用批准结果',RUNNING:'进行中',WAITING:'等你确认',READY:'待执行',
    PAUSED:'已暂停',SKIPPED:'已跳过',PENDING:'未开始',PARTIAL:'部分完成',AWAITING_PEER:'等另一侧评审',
    BLOCKED:'受阻',FAIL:'未通过',INFRA_ERROR:'环境异常',PASS:'通过',ENDED:'已结束',COMPLETE:'已完成',
    RETURNED:'已退回',CANCELLED:'已取消',FAILED:'未通过'
  };
  const actions={
    thinking:'分析中',writing:'写文件',tool:'调用工具',output:'生成结果',collecting:'等待收件',
    processing:'处理中',checking:'自检',testing:'运行测试',packing:'打包',deciding:'汇总',
    dispatched:'已派发',error:'作业异常',sending:'提交中'
  };
  const sideName = {design:'设计侧',verification:'验证侧',both:'设计和验证双方',system:'系统'};
  const sideTitle = side => sideName[side] || '尚未指定';
  const idOf = node => node.occurrence?node.task:node.step || node.task || node.id || '';
  const taskName = key => key?.startsWith('2.inf.')?(key.endsWith('.plan')?'AI 规划':'专项分析'):
    taskLabels[key] || taskLabels[key?.replace(/\.r\d+$/,'')] || key || '未记录';
  const finished = n => ['DONE','REUSED'].includes(n.status);
  const blocked = n => ['BLOCKED','FAIL','INFRA_ERROR'].includes(n.status);
  const human = n => n.status==='WAITING';
  const running = n => n.status==='RUNNING';
  const pending = n => ['READY','PARTIAL','AWAITING_PEER'].includes(n.status);
  const countable = n => n.status!=='SKIPPED';
  const alert = item => ['human','failed','error','offline','unknown'].includes(item.state)||!!item.externalProblem;
  const externalLabel = score=>!score?'':({pass:'独立外测通过',mismatch:'外测输出不符',interface:'外测接口不符',
    compile:'外测编译失败',runtime:'外测运行异常',timeout:'外测超时'}[score.status]||'外测未完成');
  const author = (id='') => {
    if (/^(2\.1|2\.3\.offer|3\.1)$/.test(id)) return '设计侧';
    if (/^(2\.2|2\.3\.(request|confirm)|3\.2|3\.5\.check)$/.test(id)) return '验证侧';
    if (/^3\.(3|4|mutation)$/.test(id)) return '仿真工具';
    if (id.endsWith('.gpt')) return 'GPT 评审席';
    if (id.endsWith('.gemini')) return 'Gemini 评审席';
    if (id==='3.5.audit') return '独立审查';
    if (id==='3.5.debug') return '问题分析';
    if (id==='3.mutants') return '故障设计';
    if (id==='2.criteria') return '测试规划';
    if (id==='inputs'||id==='1') return '需求文档';
    if (id==='system') return '系统';
    if (id==='4') return '验收';
    return taskName(id);
  };

  function stageOf(node) {
    const key=typeof node==='string'?node:idOf(node);
    if (node.unit) return 1;
    if (['1','2.criteria','2.split'].includes(key)) return 0;
    if (/^(2\.|3\.(1|2|sync|plan)(\.|$))/.test(key)) return 1;
    if (/^3\.(3|4|mutation|mutants)$/.test(key)) return 2;
    if (/^3\.(5|exit)(\.|$)/.test(key)) return 3;
    if (key==='4') return 4;
    return 5;
  }
  function stepState(node) {
    const useAction=node.status==='RUNNING' && (node.activity && typeof node.activity==='string'?
      node.activity:Object.values(node.activity||{})[0]);
    return actions[useAction] || taskStates[node.status] || node.status || '未记录';
  }
  function chooseState(row,tasks) {
    if (row.status==='UNAVAILABLE') return 'offline';
    if (row.status==='NEEDS_HUMAN') return 'human';
    if (row.status==='COMPLETE' && (row.verdict||row.acceptance)==='FAIL') return 'failed';
    if (row.missing_units) return 'offline';
    if (row.status==='COMPLETE') return (row.verdict||row.acceptance)==='PASS'?'passed':'unknown';
    if (row.status==='NOT_STARTED') return 'idle';
    if (tasks.some(human)) return 'human';
    if (row.status==='PAUSED') return 'paused';
    if (['error','timeout'].includes(row.health?.phase)||tasks.some(n=>n.status==='INFRA_ERROR')) return 'error';
    if (row.status==='RUNNING' || tasks.some(running)) return 'active';
    if (tasks.some(blocked)) return 'error';
    return row.status==='READY'?'ready':'unknown';
  }
  function selectTasks(tasks,state) {
    if (['passed','failed','unknown','idle'].includes(state)) return [];
    const tests = state==='human'?[human,blocked,running,pending]:state==='error'?[blocked,running,pending]:
      [running,n=>n.status==='PAUSED',pending,blocked];
    for(const test of tests) {
      const group=tasks.filter(test);
      if(group.length) return group;
    }
    return [];
  }
  function describe(row) {
    const tasks=row.infinity?.nodes||row.nodes||[...(row.agents||[]),...(row.gates||[])].sort((a,b)=>(a.order||0)-(b.order||0));
    const active=row.infinity?.stages?.at(-1);
    const current=active?tasks.filter(n=>active.tasks.includes(n.id)&&!n.prior&&n.status!=='BLOCKED'):tasks;
    const state=chooseState(row,current);
    const now=row.status==='UNAVAILABLE'?[]:selectTasks(current,state);
    const counted=tasks.filter(countable);
    const phase=row.status==='COMPLETE'?4:now.length?stageOf(now[0]):5;
    const status={...states[state]};
    if(state==='human'&&row.spec_wait) status.label='需求待确认';
    if(state==='human'&&row.collab?.review_status?.stop_id) status.label='评审达到上限';
    if(row.missing_units && state==='offline') status.label='子模块缺报';
    const done=counted.filter(finished).length;
    const groups=stages.map((s,i)=>{
      const group=tasks.filter(n=>stageOf(n)===i);
      const relevant=group.filter(countable);
      const ok=relevant.filter(finished).length;
      const active=now.filter(n=>group.includes(n));
      let tone=active.length?status.tone:group.some(blocked)?'red':
        relevant.length && ok===relevant.length?'green':'grey';
      let label=active.length?status.label:!relevant.length?'已跳过':ok===relevant.length?'已完成':
        group.some(blocked)?'未通过':ok?'部分完成':'未开始';
      if (i===4 && row.status==='COMPLETE') {tone=status.tone;label=status.label;}
      return {...s,idx:i,items:group,count:relevant.length,done:ok,active,label,tone};
    }).filter(s=>s.items.length);
    const externalProblem=row.external_score && row.external_score.status!=='pass'?externalLabel(row.external_score):'';
    return {key:row.key,name:row.block||row.name||'未命名模块',state, ...status, externalProblem,phase,now,done,total:counted.length,
      tasks,groups,source:row};
  }
  const common = (status,report) => !!(report && status.run_id) && status.run_id===report.run_id && status.updated===report.updated;
  // Don't invent intermediate work when a poll spans several steps. Only the
  // recorded end points or one newly observed, dispatched return can move.
  function movement(before,after) {
    if(!before || !after || before.key!==after.key || !after.source.run_id ||
       before.source.run_id!==after.source.run_id) return null;
    const from=before.phase,to=after.phase;
    if(from===to||to===5||from===5) return null;
    if(to===from+1 && (after.now.some(running)||after.source.status==='COMPLETE')&&
       after.groups.find(g=>g.idx===from)?.tone==='green') return {from,to};
    if(from>to && after.source.loops?.some((round,i)=>round.edges?.some(([a,b])=>
      stageOf(a)===from&&stageOf(b)===to&&!before.source.loops?.[i]?.edges?.some(([u,v])=>u===a&&v===b)))) {
      return {from,to,returning:true};
    }
    return null;
  }
  function issueRecords(status) {
    const data=status.collab||{}, pool=data.workspace?.pool||[], events=data.workspace?.events||[];
    const result=[];
    for(const b of data.batches||[]) for(const issue of b.issues||[]) {
      const match=x=>x.issue_id===issue.issue_id && x.batch_id===b.batch_id;
      const entry=pool.find(match);
      const trace=events.filter(match);
      const reply=(data.messages||[]).find(m=>m.batch_id===b.batch_id);
      const actions=[];
      if(reply) for(const side of ['design','verification']) {
        const act=reply[side]?.actions?.find(a=>a.issue_id===issue.issue_id);
        if(act) actions.push({...act,side});
      }
      const check=(data.audits||[]).find(a=>a.batch_id===b.batch_id);
      const point=check?.points?.find(p=>p.id===issue.point_id);
      const review=point && data.audits.find(a=>a.round===check.round+1 && a.points?.some(p=>
        p.id===point.id && p.requirement_id===point.requirement_id));
      const after=review?.points.find(p=>p.id===point.id && p.requirement_id===point.requirement_id);
      const loop=(status.loops||[]).findIndex(l=>l.batch_id===b.batch_id);
      result.push({...issue,batch:b.batch_id,loop,trace,actions,entry,point,after,check,review});
    }
    return result;
  }
  function headline(view) {
    const next=view.source.infinity?.stages?.at(-1);
    if(next&&['active','ready','paused'].includes(view.state))return [next.name,next.reason||next.goal||'按证据规划下一步'];
    const s=view.source;
    const names=[...new Set(view.now.map(n=>taskName(idOf(n))))];
    const action=names.slice(0,2).join('、')+(names.length>2?'等 '+names.length+' 项':'');
    const steps=view.now.map(idOf);
    const wait=s.wait || s.collab?.workspace?.blocked?.[0];
    if (s.retired) return ['原工作流已停用',wait||'请先核对项目的工作流配置。'];
    if (view.state==='human') {
      if(s.collab?.review_status?.stop_id) return ['评审达到上限，等你决定',wait||'请先查看人工介入说明，核对仍未解决的问题。'];
      return [s.spec_wait?'请确认设计要求':'需要你处理',wait||action||'检查点还没有提供具体原因。'];
    }
    if(view.state==='failed') return ['验收未通过','本轮已经结束，请先查看验收报告中的失败项和证据缺口。'];
    if(view.state==='passed') {
      if(view.externalProblem) return ['验收通过，外测还需复核',view.externalProblem+'。验收与独立外测分别记录，请先核对外测报告。'];
      const files=(s.files||[]).filter(f=>f.node==='4');
      const history=s.loops?.length;
      return ['验收通过',s.demoSummary||[history?'经过 '+history+' 次回查':'',files.length?'可查看 '+files.length+' 份验收文件':'本轮已记录通过结论'].filter(Boolean).join('，')+'。'];
    }
    if(view.state==='idle') return ['还未开始','首次运行后，这里会显示实际进度和任务交接。'];
    if(view.state==='offline') return ['暂时读不到完整进度',s.missing_units?'有 '+s.missing_units+' 个子模块缺少记录。':'请检查数据源是否可用。'];
    if(view.state==='error') return ['执行遇到异常',wait||action||'请核对最近一次作业记录。'];
    if(view.state==='unknown') return ['暂无验收结论','现有记录不足以判断这个模块能否交付。'];
    if(view.state==='paused') return ['运行已暂停',wait||('暂停位置为'+(action||'最近一个检查点')+'。')];
    if(view.state==='ready') return [s.plan_ready?'本阶段已就绪，等待继续':'等待继续',action?'下一步将'+action+'。':'正在等待下一次调度。'];
    if(steps.includes('3.1')&&steps.includes('3.2')) {
      const repairing=!!s.collab?.workspace?.pool?.some(p=>['claimed','reopened'].includes(p.status));
      return [repairing?'设计和验证正在返修':'设计和验证正在并行工作',s.demoSummary||(repairing?
        '已经认领的问题还需要提交修改，再经过复验。':'设计侧实现电路，验证侧独立编写测试。双方提交后才能核对结果。')];
    }
    const stage=view.groups.find(g=>g.idx===view.phase);
    return [action?'正在'+action:'工作流正在运行',s.demoSummary||stage?.goal||'等待下一条任务记录。'];
  }

  const api={stages,states,priority,author,actions,alert,describe,taskName,stepState,stageOf,finished,idOf,
    issueRecords,headline,sideTitle,common,externalLabel,movement};
  if(typeof module!=='undefined' && module.exports) module.exports=api;
  else root.ProgressModel=api;
})(globalThis);
