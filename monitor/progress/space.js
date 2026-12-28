/* Camera, playback and disclosure for the read-only workflow canvas.
 * There is one spatial surface. Changing the lens never replaces the graph. */
window.ProgressSpace=function ProgressSpace(ui,restore) {
  'use strict';
  const S=window.SpaceModel,C=window.CollabModel,M=window.ProgressModel;
  const {el,wrap,txt,button,link,tag,icon,code,present,closeAll,line,note,groupTitle,rowButton,collab,
    mount,route,offline,recordings,time,selectFrame,data,reduced}=ui;
  const {clamp,mix,position,bounds,shortTime,token}=S;
  const $=id=>document.getElementById(id);
  const root=el('section','space page');
  const plate=el('canvas','sp-still'),lights=el('canvas','sp-motion'),mini=el('canvas','sp-mini');
  plate.setAttribute('aria-hidden','true');lights.setAttribute('aria-hidden','true');
  const targets=el('div','sp-targets');
  const field=wrap('div','sp-field',plate,lights,targets);
  field.setAttribute('role','group');
  field.setAttribute('aria-label','无限流程画板，滚轮缩放，拖动平移，数字键 1、2、3 切换总览、阶段和任务图');
  field.tabIndex=0;
  const heading=el('div','sp-heading'),commands=el('div','sp-commands');
  const info=wrap('div','sp-info',heading,commands);
  const tip=el('div','sp-tip');tip.hidden=true;tip.setAttribute('role','tooltip');
  const announce=el('div','sr');announce.setAttribute('aria-live','polite');
  const deck=el('div','sp-deck'),legend=el('div','sp-legend'),status=el('div','sp-hint');
  const layer=el('div','sp-layer');
  const navigator=wrap('div','sp-navigator',mini);
  mini.setAttribute('aria-label','画布导航图，可点击或拖动定位');
  const chrome=el('nav','sp-dock');chrome.setAttribute('aria-label','画布视角');
  const screen=wrap('div','sp-screen',field,info,legend,status,layer,navigator,chrome,deck,tip,announce);
  ui.navigation('space');
  root.append(screen);
  mount(root,'流程画板');
  $('search').hidden=false;
  $('search').setAttribute('aria-label','查找模块或任务');
  $('search').title='查找模块或任务  /';
  const art=window.SpaceArt(plate,lights);
  let viewport,config,models=[],loaded=new Map(),focus,phase,selected,hover='',hits=[],pendingUpdate;
  let camera={x:0,y:0,z:1,l:0},flight=null,raf=0,lastTick=0,velocity=null,dirty=true;
  let stopped=false,mode=0,phone=false,miniInfo=null,tipTimer,auto=0,autoTick=0,settle;
  let review=-1,run=null,seek=null,speed=1,playing=false,playStart=0,progress=0,beforeUpdate='';
  let metric='status',measurements=null,measureAt=-Infinity;
  let nextImpact,needsData='',resting=false,pose=null;
  const controller=new AbortController(),{signal}=controller;
  const on=(obj,name,fn,opts={})=>obj.addEventListener(name,fn,{...opts,signal});
  const pointers=new Map(),visible=new Map();
  const adaptiveTour=recordings&&data?.topic==='infinity';
  const labelFrames=adaptiveTour?data.frames.map(f=>f.short||f.caption):['并行开发','方案评审','返修与仿真','独立复核','最终验收'];
  const captions=adaptiveTour?data.frames.map(f=>f.summary):['设计与验证同时开工，分别核对两个模块的接口。','计数器进入仿真，缓冲器在评审方案。',
    '计数器首拍漏计，退回设计和验证。缓冲器正在仿真。','计数器在独立复核，缓冲器进入出口评审。',
    '计数器返修两次，缓冲器一次通过。两者均已通过验收。'];
  const stageLabel=m=>m.infinity?'Infinity  ·  '+m.groups.length+' 个阶段':
    m.origin==='workflow'?m.groups.filter(g=>!g.unit).length+' 个阶段':'按依赖分组';
  const preparing=m=>m.source.workflow_id==='infinity'&&m.source.status==='NOT_STARTED';
  const sentence=m=>preparing(m)?'Infinity  ·  尚未启动  ·  阶段由 AI 在运行中规划':
    [m.view.externalProblem,m.nodes.length?stageLabel(m):'',m.nodes.length+' 个任务',m.loops.length?m.loops.length+' 次退回':'',
    m.source.collab?.round?'第 '+m.source.collab.round+' 轮':''].filter(Boolean).join('   ·   ');
  const keyFor=k=>'#space/'+encodeURIComponent(k);
  const names=['总览','阶段','任务图'];
  const sym=(name)=>{
    const d={plus:'M5 12H19M12 5V19',minus:'M5 12H19',fit:'M8 4H4V8M16 4H20V8M4 16V20H8M20 16V20H16M9 9H15V15H9Z',
      prev:'M6 6V18M18 5L9 12L18 19Z',step:'M18 6V18M6 5L15 12L6 19Z',key:'M8 4H4V8M16 4H20V8M4 16V20H8M20 16V20H16M10 10H14V14H10Z'};
    if(!d[name])return icon(name);
    const g=window.ProgressGraphics.svg('svg',{viewBox:'0 0 24 24',class:'i','aria-hidden':'true'});
    window.ProgressGraphics.svg('path',{d:d[name]},g);
    return g;
  };
  const tool=(label,id,fn,cls='')=>{
    const b=button('sp-tool '+cls,label,fn,sym(id));b.title=label;return b;
  };
  const pill=(label,id,fn,cls='')=>button('sp-pill '+cls,label,fn,sym(id),txt(label));
  const zoomReadout=button('sp-percent','恢复适合窗口的比例',()=>fit());
  const levels=names.map((name,i)=>{
    const b=button('sp-level',name,()=>go(i),txt(name));
    b.title=name+'  '+(i+1);
    b.dataset.level=i;
    return b;
  });
  const lensBar=wrap('div','sp-levels',...levels);
  const tidy=button('sp-arrange','恢复默认节点布局',()=>{
    const m=current();if(!m)return;
    S.restorePositions(m,[]);saveLayout(m);selected=null;phase=null;head();fit();
  },icon('loop'),txt('整理'));
  tidy.hidden=true;
  chrome.append(lensBar,el('i','sp-divider'),tool('缩小  −','minus',()=>zoom(.78)),
    zoomReadout,tool('放大  +','plus',()=>zoom(1.28)),tool('适配全图  0','fit',fit),tidy);
  const demo=()=>recordings&&models.length===2&&!models[0].source.archive&&!models[0].source.sample;
  const current=()=>focus||models[0];
  const runKeys=()=>models.map(m=>m.key+'@'+m.run+'@'+(m.source.epoch??0)).join('|');
  const moduleURL=(m,path='')=>route(m.key)+(path?'/'+path:'');
  const collabRun=m=>m?.source.flow==='collab'&&!!m.run;
  const panelOpen=()=>$('panel').open;
  function bind(m=focus) {
    const s=m?.source;
    const label=recordings?s?.archive?'Fastone 快照':s?.sample?'本地模拟记录':demo()?'双模块模拟回放':'模拟回放':
      offline?'离线回放':undefined;
    ui.bind(m?.view||null,label);
  }
  const canInspect=m=>!!m?.source.run_id;
  function inspect(m,path){
    pause();
    if(!canInspect(m))return location.hash=moduleURL(m);
    bind(m);
    if(!collabRun(m)&&path==='metrics')return ui.metricsSheet();
    location.hash=moduleURL(m,collabRun(m)?path:'');
  }
  function help(){
    const notes=[
      line('先看总览','每条流程代表一个模块。蓝色是正在执行的工作，薄荷绿是已完成，橙色等待人工处理。紫线标出最近一次退回。'),
      line('再看分支','点击模块展开业务阶段，点击阶段展开完整任务图。按阶段从左向右读，阶段内部从上向下读。并排的任务可并行，是否同时执行要看实测区间。'),
      line('沿着证据检查','悬停任务查看直接依赖。为使主路径清晰，已被其他路径覆盖的连线只在悬停时显示。虚线也可表示未执行的路径。点击任务可查历次执行、审批和交接文件。'),
      line('读取退回路径','选择一次退回或用执行回放逐步前进。亮起的任务来自对应的派发或返修记录。回放按事件推进，动画速度不代表实际用时。'),
      line('操作画布','滚轮或双指缩放，按住空白处拖动，点击导航图定位。数字键 1、2、3 切换层级，0 适配全图，斜杠搜索，Esc 返回上一层。'),
      line('整理任务','在任务图里拖动卡片调整位置。按住 Alt 可取消网格吸附，手机上先长按。挪动后的左上角编号表示原分组。布局只保存在当前标签页，点「整理」恢复。'),
      line('比较用量','任务图左下角可切到耗时或 Token。柱长相对于本模块已记录的最大值。不同任务可能并行，各自用时不能直接相加。'),
      line('核对阶段','优先使用该次运行冻结的阶段表。缺失时按实际依赖分组，组名不代表业务阶段。阶段耗时合并重叠区间，≥ 表示只统计已上报的 Token。')];
    if(current()?.infinity)notes.unshift(line('Infinity · 沿编号看路径','每个阶段都来自调度器的一次记录。蓝色是当前工作，红色是未通过，紫色是退回。虚线候选不计入执行。点击阶段查看选择理由和验收证据。'));
    notes.push(line('循环展开','顶部切换到「循环展开」，按实际顺序看每次进入同一阶段的记录。卡内逐步点亮，退回后会接上新的卡片。'));
    if(data?.topic==='infinity'||data?.initialLens==='cards')notes.push(line('样例来源','控制器按测试脚本运行，Agent 和工具均为模拟。耗时含采样开销，未调用外部模型。'));
    else if(recordings)notes.push(line('样例来源','双模块来自两个并行的本地 Collab 调度器，七阶段来自独立的自定义工作流。两者均为测试后端，耗时包含采样等待。Fastone 档案来自另外两次实际运行，不含工程源文件或原始日志。'));
    present('如何使用流程画板',notes);
  }

  function pickMoment(){
    const frames=data.frames;
    const choices=frames.map((frame,i)=>{
      const sample=frame.examples[current().key]?.status;
      const path=sample?.infinity;
      if(!path)return null;
      const last=path.stages.at(-1);
      const active=path.nodes.filter(n=>n.status==='RUNNING');
      const label=frame.caption||last.name;
      const detail=[path.stages.length+' 个阶段',active.length?active.length+' 项执行中':'',last.reason].filter(Boolean).join(' · ');
      const action=rowButton(last.action==='planning'?'flow':active.length>1?'layers':'activity',label,detail,()=>{
        closeAll();pause();selectFrame(i);
      },config.frame===i?icon('check'):null,config.frame===i?'green':'blue');
      action.dataset.moment=i;
      return action;
    });
    present('查看运行时刻',[note('同一次 Infinity 调度保存的检查点。每个时刻只显示当时已经生成的工作和证据。模型与工具为本地模拟。'),...choices.filter(Boolean)]);
  }
  function pickSource() {
    const rows=config.rows.filter(r=>r.source.archive);
    const chooser=(name,details,key,symbol)=>rowButton(symbol,name,details,()=>{
      closeAll();pause();
      const hash=key?keyFor(key)+'/tasks':'#space';
      if(location.hash!==hash)location.hash=hash;
      else go(key?2:0,models[0]);
    },(key?current()?.key===key:demo())?icon('check'):null,'blue');
    const examples=rows.filter(r=>r.source.sample);
    present('选择运行记录',[
      groupTitle('本地调度 · 测试后端'),
      chooser('Collab 双模块并行','5 个同步采样点，计数器两次退回，缓冲器一次通过。','','layers'),
      ...examples.map(r=>r.source.flow==='classic'?chooser('Classic 六席方案评审','25 个任务，设计和验证各有三个独立评审席。',r.key,'inspect'):
        chooser('七阶段工作流','用自定义流程拆开开发、评审、仿真、故障注入与裁决。',r.key,'flow')),
      groupTitle('Fastone · 实际运行档案'),
      ...rows.filter(r=>!r.source.sample).map(r=>{
        const e=data.examples[r.key],m=e.metrics;
        return chooser(r.name,[r.label,shortTime(m.elapsed_ms),token(m.usage)].join(' · '),r.key,r.state==='human'?'person':'inspect');
      }),note('本地示例使用真实调度记录，模型和工程工具由测试后端模拟。实际档案与示例分开统计。')
    ]);
  }
  function search(){
    const inp=el('input','find');inp.type='search';inp.placeholder='模块、阶段（如 #12）、任务号或角色';inp.autocomplete='off';
    inp.setAttribute('aria-label','查找模块、阶段、任务号或角色');
    const results=el('div','hits'),meta=note('');
    const all=[];
    for(const m of models){
      all.push({m,name:m.name,summary:m.headline,extra:[m.key,m.run],icon:'chip'});
      for(const g of m.groups){
        all.push({m,g,name:g.name,summary:m.name+' · 第 '+(g.i+1)+' 阶段 · '+g.tasks.length+' 个任务',
          extra:['#'+(g.i+1),g.stage?.id],icon:'layers'});
        for(const n of g.tasks)all.push({m,g,n,name:n.name,summary:[m.name,n.id,n.actor,n.label].join(' · '),
          extra:[n.id,n.actor,n.role],icon:'flow'});
      }
    }
    if(recordings)for(const r of config.rows.filter(r=>!models.some(m=>m.key===r.key)))all.push({
      archive:r.key,name:r.name,summary:r.source.sample?'独立模拟记录':r.source.archive?'Fastone 历史记录':'双模块模拟',extra:[r.key,r.source.run],icon:'directory'});
    function filter(){
      const q=inp.value.toLowerCase().trim();
      const matches=all.filter(r=>q?[r.name,...r.extra].join(' ').toLowerCase().includes(q):!r.g);
      meta.textContent=q?'找到 '+matches.length+' 项'+(matches.length>100?'，先显示前 100 项':''):'选择模块，或输入任务名称直接定位。';
      results.replaceChildren(...matches.slice(0,100).map(r=>rowButton(r.icon,r.name,r.summary,()=>{
        closeAll();
        if(r.archive){location.hash=keyFor(r.archive);return;}
        go(r.g?2:1,r.m,r.g,r.n);
      },null,'blue')));
    }
    inp.oninput=filter;
    inp.onkeydown=e=>{
      if(e.key==='Enter'&&!e.isComposing){
        e.preventDefault();
        results.querySelector('button')?.click();
      }
    };
    filter();
    present('定位到画布', [wrap('label','finder',icon('search'),inp),meta,results],{focus:inp});
  }
  function pickModule(i){
    present('选择要展开的模块',models.map(m=>rowButton('chip',m.name,m.headline,()=>{
      closeAll();go(i,m);
    },tag(m.view.label,m.view.tone),'blue')));
  }
  function loopChooser(m){
    const items=m.tour.length?[rowButton('play','完整执行路径',m.tour.filter(w=>!w.marker).length+' 组派发记录',
      ()=>{closeAll();startReview(m,-1);},null,'blue')]:[note('当前快照仅有返修记录，可单独回放下列路径。')];
    if(m.infinity)items.unshift(rowButton('layers','按阶段重演',m.groups.length+' 个阶段，查看为什么改变计划',()=>{
      closeAll();startReview(m,-2);
    },null,'blue'));
    for(const l of m.loops){
      const detail=(l.closed?'已结束':'跟踪中')+' · '+(l.dispatches.length?l.dispatches.length+' 次后续派发':l.steps.length+' 组后续记录');
      items.push(rowButton('loop','第 '+(l.i+1)+' 次退回 · '+l.title,detail,()=>{
        closeAll();startReview(m,l.i);
      },null,'violet'));
    }
    if(m.loops.length&&collabRun(m))items.push(groupTitle('核对前后版本'),
      ...m.loops.map(l=>rowButton('diff','第 '+(l.i+1)+' 次返修的文件差异','原因、认领、修改与复验',()=>inspect(m,'repair/'+l.i),null,'violet')));
    present('选择执行路径',items);
  }
  function evidence(m,n) {
    bind(m);
    const {analysis:a}=m,g=n.group;
    const node=s=>rowButton('flow',s.name,s.id+' · '+s.actor,()=>{
      closeAll();go(2,m,s.group,s);
    },tag(s.label,s.tone),s.tone);
    const items=[wrap('div','line-tags',tag(n.label,n.tone),code(n.id),txt(n.actor,'caption')),
      line('所属阶段',g.name),...collab.metricLines(n.stats,m.source.demo)];
    if(n.role==='planner'&&g.stage)items.push(...planNotes(m,g));
    if(g.stage&&n.role!=='planner'&&n.status!=='BLOCKED')items.push(...collab.receiptLines(g.stage,n.task));
    if(n.objective)items.push(line('专项委托',n.objective));
    if(n.risk)items.push(line('专项核查',({high:'高',medium:'中',low:'低'})[n.risk]+'风险 · '+n.count+' 条意见'));
    const now=run?.waves[run.cursor]?.items.find(e=>e.n===n);
    if(now){
      items.push(groupTitle('回放选中的派发'),rowButton('play',time(now.row.at,true),
        now.row.result||now.row.goal,()=>ui.dispatchSheet(now.row),null,'blue'));
    }
    const rulings=n.gates.slice().reverse();
    if(rulings.length&&collabRun(m)){
      items.push(groupTitle('逐步审批 · '+rulings.length+' 条'));
      for(const d of rulings)items.push(rowButton('inspect',d.title+(d.round?' · 第 '+d.round+' 轮':''),
        d.at?time(d.at,true):'未记录时间',()=>present(d.title,collab.ruling(a,d),{wide:true}),tag(d.state,d.tone),d.tone));
    }
    if(n.stats.tasks.length){
      items.push(groupTitle('历次执行 · '+n.stats.tasks.length+' 次'),...n.stats.tasks.slice().reverse().map(t=>collab.executionRow(a,t)));
    }
    const other=n.events.filter(row=>!n.stats.tasks.some(t=>t.entry===row));
    if(other.length)items.push(groupTitle('其他派发记录'),...other.map(row=>rowButton('flow',row.id,time(row.at,true),()=>ui.dispatchSheet(row),null,'blue')));
    if(n.unit)items.push(line('子模块记录',n.child_run),note('这里只显示子模块的任务状态和依赖。'));
    else if(canInspect(m)){
      const files=m.infinity&&!n.latest?[]:(m.source.files||[]).filter(f=>f.node===n.step);
      if(files.length)items.push(groupTitle('本步骤关联文件'),...files.map(ui.fileRow));
      if(n.stepInfo)items.push(rowButton('spec','步骤说明与交接材料',n.stepInfo.progress?.summary,()=>ui.taskSheet(n.stepInfo),null,'blue'));
    }else items.push(note('当前显示任务索引。完整运行记录尚未就绪。'));
    if(!offline&&m.source.flow==='hierarchical'&&(n.unit||n.id==='2.units'||n.id==='2.split')){
      const path='collab/units'+(n.unit?'/'+encodeURIComponent(n.unit):'');
      items.push(link('inline deep-link',null,ui.inspector(path,m.key),'查看模块分工、验收与回派',icon('jump')));
    }
    items.push(groupTitle((m.infinity?'从这里进入':'直接依赖')+' · '+n.before.length),...(n.before.length?n.before.map(node):[note('没有已登记的前置任务。')]));
    if(n.after.length)items.push(groupTitle('后续任务 · '+n.after.length),...n.after.map(node));
    if(collabRun(m))items.push(link('inline deep-link',null,moduleURL(m,'metrics'),'完整耗时与 Token',icon('jump')));
    present(n.name,items,{wide:true});
  }
  function planNotes(m,g){
    const p=g.stage;if(!p)return [];
    const items=[];
    if(p.reason)items.push(line('为什么走这一步',p.reason));
    if(p.goal)items.push(line('本阶段目标',p.goal));
    items.push(...collab.receiptLines(p));
    if(p.outlook?.length)items.push(line('当时考虑的后续工作',p.outlook.join('  ·  ')));
    const next=m.groups[g.i+1];
    if(next&&!run)items.push(rowButton('flow',(p.epoch===next.stage.epoch?'实际下一步':'新版本起点')+' · '+next.name,
      next.stage.reason,()=>stageSheet(m,next),null,next.tone));
    if(p.prior)items.push(note('这段工作属于旧输入版本，仅保留历史记录。'));
    return items;
  }
  function conditions(m){
    pause();bind(m);
    const shown=run?.trace?.wave?.stage?.i??m.groups.length-1;
    const items=[
      note('阶段可以增加或调整。以下放行条件贯穿整个流程，交付前会用冻结的工程和原始证据再核对一次。'),
      line('设计交接','先冻结必测场景，设计和验证双方确认工程，独立方案评审通过后才能构建。'),
      line('RTL 与自检','构建必须通过，并有 VCS 编译或 lint 通过记录。已启用的 lint、正向、反向和端到端自检也必须通过。'),
      line('覆盖率','每种配置和每个种子的代码覆盖率与功能覆盖率都要达到 100%。图中显示已测范围内的最低值，缺测不能放行。'),
      line('交付','场景核验、故障注入、独立功能点审查和出口评审都要通过，未解决问题必须清零。'),
      groupTitle('已记录的检查')];
    for(const g of m.groups.slice(0,shown+1).filter(g=>!g.stage.prior&&Object.keys(g.stage.evidence).length)){
      const e=g.stage.evidence;
      const label=[e.build?'构建 '+e.build:'',e.check_lint?'lint '+e.check_lint:'',
        e.code!=null?'代码 '+e.code+'%':'',e.functional!=null?'功能 '+e.functional+'%':'',
        e.mutants?'检出 '+e.killed+' / '+e.mutants:'',e.acceptance||''].filter(Boolean).join('  ·  ');
      items.push(rowButton('inspect',g.name,label||g.label,()=>stageSheet(m,g),tag(g.label,g.tone),g.tone));
    }
    if(m.run)items.push(link('inline deep-link',null,moduleURL(m,'approvals'),'逐步审批',icon('jump')));
    else items.push(note('尚未开始。运行后，这里会列出每一轮的实测值和放行记录。'));
    present('Infinity 放行条件',items,{wide:true});
  }
  function stageSheet(m,g){
    bind(m);
    const stats=g.stats;
    const summary=wrap('div','line-tags',tag(g.label,g.tone),g.stage?.round?code('第 '+g.stage.round+' 轮'):null,code(g.done+' / '+g.count+' 完成'));
    present(g.name,[summary,...planNotes(m,g),...collab.metricLines(stats,m.source.demo),
      button('inline',null,()=>{closeAll();go(2,m,g);},g.stage?'展开任务图':'定位到这一阶段',icon('go')),groupTitle('阶段内任务'),
      ...g.tasks.map(n=>rowButton('flow',n.name,n.id+' · '+n.actor,()=>evidence(m,n),tag(n.label,n.tone),n.tone)),
      ...(stats.tasks.length?[groupTitle('每次执行'),...stats.tasks.map(t=>collab.executionRow(m.analysis,t))]:[])],{wide:true});
  }


  function overviewControls(){
    const play=tool(auto?'暂停双模块回放':'回放双模块过程',auto?'pause':'play',()=>{
      if(auto)pause();
      else {
        auto=1;autoTick=performance.now();
        if(config.frame===data.frames.length-1)selectFrame(0);
        else head();
        wake();
      }
    },'sp-start');
    const frames=wrap('div','sp-frames');
    for(let i=0;i<labelFrames.length;i++){
      const title=!adaptiveTour&&i===2&&screen.clientWidth<390?'返修仿真':labelFrames[i];
      const b=button('sp-frame',labelFrames[i],()=>{pause();selectFrame(i);},el('i'),txt(title));
      b.dataset.frame=i;
      if(i===config.frame)b.setAttribute('aria-current','step');
      b.classList.toggle('past',i<=config.frame);
      b.title=time(data.frames[i].at,true)+' · '+labelFrames[i];
      frames.append(b);
    }
    commands.append(wrap('div','sp-film',play,frames));
  }
  function showLayers(m){
    const ok=mode===2&&!run&&m.analysis.m;
    layer.hidden=!ok;
    if(!ok){measurements=null;return;}
    const options=[['status','任务状态'],['time','累计耗时'],['tokens','Token 用量']];
    const lenses=new Map(options.map(([k])=>[k,S.meter(m,k)]));
    if(!lenses.get(metric))metric='status';
    measurements=lenses.get(metric);
    const pop=el('div','sp-layer-menu');pop.hidden=true;
    const choose=button('sp-layer-button','切换分析图层',()=>{
      pop.hidden=!pop.hidden;
      choose.setAttribute('aria-expanded',String(!pop.hidden));
    },icon('layers'),txt(options.find(([k])=>k===metric)[1]),icon('down'));
    choose.setAttribute('aria-expanded','false');
    for(const [k,label] of options){
      const enabled=k==='status'||lenses.get(k);
      const item=button('',label,()=>{
        metric=k;measureAt=performance.now();head();invalidate();
        layer.firstChild.focus({preventScroll:true});
      },txt(label),metric===k?icon('check'):!enabled?txt(k==='tokens'?'未上报':'未记录'):null);
      item.disabled=!enabled;
      item.dataset.metric=k;
      item.setAttribute('aria-pressed',String(k===metric));
      pop.append(item);
    }
    layer.replaceChildren(choose,pop);
  }
  function closeLayer(){
    if(!layer.lastChild||layer.lastChild.hidden)return false;
    layer.lastChild.hidden=true;
    layer.firstChild.setAttribute('aria-expanded','false');
    return true;
  }
  on(document,'pointerdown',e=>{if(!layer.contains(e.target))closeLayer();});
  on(document,'focusin',e=>{if(!layer.contains(e.target))closeLayer();});
  function head() {
    if(!models.length)return;
    const m=current(),v=m.view;
    const far=mode===0;
    const group=far&&!m.source.archive&&!m.source.sample;
    ui.navigation('space',m.key);
    const caption=group?demo()?data.title||'Collab 双模块并行':config.project||'芯片研发总览':m.name;
    showLayers(m);
    const comparison=measurements&&(metric==='time'?'累计耗时最长':'已上报 Token 最多')+
      ' · '+measurements.top.name+'   '+measurements.label+(measurements.partial?'  ·  部分记录':'');
    const text=comparison||(group?demo()?captions[config.frame]:
      [models.length+' 个模块',models.filter(r=>r.view.state==='active').length+' 个进行中',
        models.filter(r=>M.alert(r.view)).length+' 个需关注'].join('  ·  '):
      mode===1&&(!m.infinity||m.groups.length<=15)?sentence(m):[m.headline,sentence(m)].join('  ·  '));
    const title=el('h1','truncate',caption);
    title.title=caption;
    const lead=wrap('div','sp-lead',title);
    const archive=m.source.archive;
    if(!group&&models.length>1)lead.prepend(tool('返回全部模块','back',()=>go(0), 'sp-back'));
    if(adaptiveTour&&data.frames.length>1&&!group&&m.infinity&&!run){
      const name=data.frames[config.frame]?.caption||'查看运行时刻';
      const choose=button('sp-source','查看运行时刻',pickMoment,txt(name),icon('down'));
      choose.title='切换到这次运行的不同检查点';
      lead.append(choose);
    }else if(recordings&&!adaptiveTour&&config.rows.some(r=>r.source.archive)){
      const name=archive?'Fastone · '+(m.key==='hold'?'12.26':'12.27'):m.source.sample?m.source.flow==='classic'?'Classic 模拟':'七阶段模拟':'切换示例';
      const choose=button('sp-source','选择运行记录',pickSource,txt(name),icon('down'));
      choose.title='双模块 · 七阶段 · Fastone 两份真实档案';
      lead.append(choose);
    }else if(!group&&models.length>1)lead.append(button('sp-source',null,()=>pickModule(mode||1),'切换模块',icon('down')));
    const detail=!run&&!group&&m.infinity;
    const under=detail?button('sp-subtitle sp-criteria',null,()=>conditions(m),text):el('p','sp-subtitle',text);
    under.title=detail?text+' · 查看放行条件':text;
    if(detail)under.setAttribute('aria-label','查看本次运行的放行条件');
    heading.replaceChildren(lead,under);
    commands.replaceChildren();
    if(group&&demo())overviewControls();
    else if(group&&models.length>1){
      commands.append(pill('定位模块','search',search));
    }else if(!run){
      if(preparing(m))commands.append(pill('放行条件','inspect',()=>conditions(m)));
      else if(m.infinity)commands.append(pill('路径回放','play',()=>startReview(m,-2),'sp-primary'));
      else if(m.loops.length||m.tour.length)commands.append(pill('执行回放','play',()=>m.loops.length?loopChooser(m):startReview(m,-1),'sp-primary'));
      if(v.state==='human'&&canInspect(m))commands.append(pill('待确认','person',()=>{bind(m);ui.attentionSheet(v);},'sp-human'));
      const analytics=link('sp-pill',null,moduleURL(m,collabRun(m)?'approvals':''),icon('inspect'),txt(collabRun(m)?'逐步审批':'完整分析'));
      if(m.run)commands.append(analytics);
      if(m.analysis.m)commands.append(pill('耗时与 Token','activity',()=>inspect(m,'metrics'),'sp-meter'));
    }else{
      commands.append(pill('切换路径','loop',()=>loopChooser(m)),tool('退出执行回放','close',endReview));
    }
    const traces=mode===2;
    const legendItem=(t,label)=>wrap('span',t,el('i'),label);
    if(measurements)legend.replaceChildren(txt('柱长按本模块最大值归一','sp-scale'));
    else legend.replaceChildren(legendItem('green','完成'),legendItem('blue','执行中'),
      ...(m.infinity&&m.groups.some(g=>g.tone==='red')?[legendItem('red','未通过')]:[]),
      ...((models.some(m=>m.view.state==='human')||traces)?[legendItem('amber','待确认')]:[]),
      ...(models.some(m=>m.loops.length)?[legendItem('violet','退回')]:[]));
    const hint=far?'点击模块展开 · 滚轮缩放':preparing(m)?'点击查看放行条件':traces?'点击任务查证据 · 拖动平移':m.infinity?'点击阶段查依据 · 拖动平移':'点击阶段展开任务';
    status.replaceChildren(button('sp-instruction',null,help,txt(hint),txt('?','sp-info-key')));
    lensBar.style.setProperty('--at',mode);
    for(let i=0;i<3;i++){
      levels[i].setAttribute('aria-pressed',String(i===mode));
      levels[i].disabled=i>0&&models.every(m=>!m.nodes.length);
    }
    root.dataset.lens=String(mode);
    root.classList.toggle('has-layer',!layer.hidden);
    tidy.hidden=mode!==2||!m.nodes.some(n=>n.moved);
    root.classList.toggle('reviewing',!!run);
    const about=far?demo()?'双模块回放':config.project||'全部模块':v.name+' · '+names[mode];
    document.title=about+' · Auto-Chip';
    bind(far&&models.length>1?null:m);
    if(!run){deck.replaceChildren();deck.hidden=true;}
    measure();
  }
  function setProgress(v){
    progress=v;
    if(seek)seek.style.setProperty('--progress',run?.slider?(run.cursor+clamp(v))/run.waves.length:clamp(v));
  }
  function playOn(){
    if(!run)return;
    if(run.cursor===run.waves.length-1&&progress>=1)setStep(0);
    playStart=performance.now()-progress*stepMs();
    playing=true;updateDeck();wake();
  }
  function pause(){
    if(auto){auto=0;if(mode===0)head();}
    if(playing){playing=false;updateDeck();}
  }
  function stepMs(){return (run?.waves[run.cursor].loop?2650:1750)/speed;}
  function startReview(m,i) {
    const growing=i===-2&&m.infinity;
    const waves=growing?m.groups.map(g=>({stage:g,nodes:g.tasks,name:g.name,label:g.label,tone:g.tone,at:g.stage.at,
      items:g.tasks.flatMap(n=>n.events.map(row=>({n,row,metric:n.stats.tasks.find(t=>t.entry===row)})))})):S.route(m,i);
    if(!waves.length)return;
    pause();review=i;focus=m;
    // Hold this particular run and all its reports while it is being read.
    run={waves,cursor:0,trace:S.trace(waves,0),model:m};
    playing=!reduced();setProgress(0);
    go(growing?1:2,m,null,null,false,true);
    updateDeck();measure();
    steer(fitted(growing?1:2,m,growing?m.groups[0]:null),true);
    playStart=performance.now()+(reduced()?0:720);wake();
  }
  function endReview(){
    if(!run)return;
    run=null;review=-1;playing=false;seek=null;phase=null;selected=null;
    head();fit();ui.refresh();
  }
  // Hundreds of individual scrub buttons would shrink below one pixel.
  // Preserve a native slider across frames so touch drags and keys keep focus.
  function longTrack(waves){
    const input=el('input','sp-scrubber');
    input.type='range';input.min=1;input.max=waves.length;input.step=1;
    input.setAttribute('aria-label','定位执行路径');
    const rail=el('div','sp-long-track');
    const bars=el('div','sp-flags');
    for(const [i,w] of waves.entries())if(['red','violet','amber'].includes(w.tone)){
      const marker=el('i',w.tone);
      marker.style.left=100*i/(waves.length-1)+'%';
      bars.append(marker);
    }
    rail.append(el('i','sp-fill'),bars,input);
    input.oninput=()=>{
      playing=false;
      setStep(Number(input.value)-1,true);
    };
    input.onpointerdown=()=>pause();
    input.onpointermove=e=>{
      const b=input.getBoundingClientRect();
      const i=Math.round(clamp((e.clientX-b.left-6)/Math.max(1,b.width-12))*(waves.length-1));
      input.title=(i+1)+' · '+waves[i].name+'  '+waves[i].label;
    };
    return {input,rail};
  }
  function updateDeck(){
    if(!run)return;
    const {waves,cursor,model:m}=run;
    const wave=waves[cursor], t=wave.tone||'blue';
    const name=review===-2?'阶段路径':review>=0?'第 '+(review+1)+' 次退回':'完整路径';
    const first=wave.items[0];
    const issue=wave.loop&&M.issueRecords(m.source).find(record=>record.loop===wave.loop.i);
    const reviewItem=first?.gate?.review?.issues?.[0];
    const reviewTitle=wave.loop&&wave.loop.targets.length===1?'只退回'+wave.loop.title:wave.label;
    const example=recordings&&wave.loop&&data.examples[m.key]?.captions?.[wave.loop.i];
    const why=wave.stage?.stage?.reason||example?.description||issue?.root_cause||reviewItem?.problem;
    const eventLabel=wave.stage?m.name+' · 路径回放':wave.name+' · '+reviewTitle;
    heading.querySelector('h1').textContent=eventLabel;
    const headline=heading.querySelector('.sp-subtitle');
    const elapsed=shortTime(C.union(wave.items.map(item=>item.metric).filter(Boolean)));
    const context=wave.stage?['第 '+(cursor+1)+' / '+waves.length+' 阶段',wave.stage.stage.round?'第 '+wave.stage.stage.round+' 轮':'',
      wave.stage.stage.goal].filter(Boolean).join('  ·  '):why||[m.name,name,first?.row.round?'第 '+first.row.round+' 轮':'',elapsed==='—'?'':'本步用时 '+elapsed]
      .filter(Boolean).join('   ·   ');
    headline.textContent=context;headline.title=context;
    const label=txt(wave.name,'truncate');
    const inspectWave=()=>wave.stage?stageSheet(m,wave.stage):wave.nodes.length===1?evidence(m,wave.nodes[0]):
      present('并行执行',wave.nodes.map(n=>rowButton('flow',n.name,n.id,()=>evidence(m,n),null,n.tone)));
    const now=button('sp-event '+t,null,inspectWave,
      wrap('span','sp-event-title',txt(name),txt((cursor+1)+' / '+waves.length,'num'),wave.at&&!wave.marker?txt(time(wave.at,true)):null),
      wrap('span','sp-event-body',label,txt(wave.label,'sp-event-result'),icon('next')));
    now.title=wave.name+' · '+wave.label+'，点击核对记录';
    const prev=tool('上一步','prev',()=>{pause();setStep(cursor-1);});
    const next=tool('下一步','step',()=>{pause();setStep(cursor+1);});
    prev.disabled=cursor<=0;next.disabled=cursor>=waves.length-1;
    const toggle=tool(playing?'暂停执行回放':'播放执行路径',playing?'pause':'play',()=>playing?pause():playOn(),'sp-start');
    const speedBtn=button('sp-rate','调整回放速度',()=>{
      speed=({1:1.5,1.5:2,2:.5,.5:1})[speed];playStart=performance.now()-progress*stepMs();updateDeck();
    },speed+'×');
    const compact=waves.length>(phone?22:46);
    if(compact&&!run.slider)run.slider=longTrack(waves);
    const segments=run.slider?.rail||el('div','sp-segments');
    if(run.slider){
      seek=segments;
      const input=run.slider.input;
      input.value=cursor+1;
      input.setAttribute('aria-valuetext',(cursor+1)+' / '+waves.length+' · '+wave.name+' · '+wave.label);
      setProgress(progress);
      if(deck.contains(input)){
        deck.querySelector('.sp-console').replaceChildren(prev,toggle,next);
        deck.querySelector('.sp-event').replaceWith(now);
        deck.querySelector('.sp-rate').replaceWith(speedBtn);
        return;
      }
    }else for(let i=0;i<waves.length;i++){
      const w=waves[i];
      const slice=button('sp-slice '+(w.tone||'blue'),'定位到第 '+(i+1)+' 步 '+w.name,()=>{
        pause();setStep(i);
      },el('i'));
      if(i===cursor){
        slice.setAttribute('aria-current','step');seek=slice;
        slice.style.setProperty('--progress',progress);
      }
      slice.classList.toggle('passed',i<cursor);
      slice.title=(i+1)+' · '+w.name+'  '+w.label;
      segments.append(slice);
    }
    const block=wrap('div','sp-track',now,segments);
    deck.hidden=false;
    deck.replaceChildren(wrap('div','sp-console',prev,toggle,next),block,speedBtn,tool('收起回放','close',endReview,'sp-exit'));
  }
  function setStep(i,scrub=false){
    if(!run)return;
    run.cursor=clamp(i,0,run.waves.length-1);
    run.trace=S.trace(run.waves,run.cursor);setProgress(0);
    const w=run.trace.wave;
    playStart=performance.now();
    updateDeck();
    announce.textContent=w.name+'，'+w.label;
    nextImpact=scrub?null:w.stage?[{kind:'group',key:focus.key,index:w.stage.i,tone:w.tone}]:w.nodes.map(n=>({n,tone:w.loop?'violet':w.tone}));
    if(w.stage&&camera.z>fitted(1,focus,null,null,true).z*1.06){
      steer(fitted(1,focus,w.stage),!scrub);
    }else if(!w.stage&&camera.z>fitted(2,focus,null,null,true).z*1.22&&w.nodes.length){
      const r=position(focus,2),n=w.nodes[0];
      const x=r.x-r.w/2+n.x,y=r.y-r.h/2+n.y;
      if(Math.abs(x-camera.x)*camera.z>viewport.w*.35||Math.abs(y-camera.y)*camera.z>viewport.h*.31){
        const dx=Math.max(0,(r.w-viewport.w/camera.z)/2),dy=Math.max(0,(r.h-viewport.h/camera.z)/2);
        steer({...camera,x:clamp(x,r.x-dx,r.x+dx),y:clamp(y,r.y-dy,r.y+dy),l:2},!scrub);
      }
    }
    invalidate();
  }
  function playerTick(now) {
    if(auto&&now-autoTick>3200) {
      autoTick=now;
      const next=config.frame+1;
      if(next>=data.frames.length-1)auto=0;
      if(next<data.frames.length)selectFrame(next);
    }
    if(playing&&run){
      const p=clamp((now-playStart)/stepMs());
      if(p>=1&&run.cursor===run.waves.length-1){playing=false;setProgress(1);updateDeck();}
      else if(p>=1)setStep(run.cursor+1);
      else if(progress!==p)setProgress(p);
    }
  }


  // The camera keeps a world point at the viewport center. Its semantic
  // depth is continuous but independent of optical scale, so even a very
  // wide graph can be fit to the screen without collapsing back into stages.
  function measure(){
    const bounds=field.getBoundingClientRect();
    const width=bounds.width,height=bounds.height;
    const top=info.offsetTop+info.offsetHeight+(phone?10:14);
    const bottom=run?deck:!layer.hidden&&layer.offsetTop<chrome.offsetTop-15?layer:chrome;
    const base=bottom.offsetTop-(phone?9:17);
    const w=Math.max(200,width-2*(phone?12:clamp(width*.037,22,76)));
    const h=Math.max(100,base-top);
    const changed=!viewport||viewport.width!==width||viewport.height!==height||viewport.top!==top||
      viewport.h!==h||viewport.w!==w||viewport.x!==bounds.left||viewport.y!==bounds.top;
    viewport={width,height,w,h,cx:width/2,cy:top+h/2,x:bounds.left,y:bounds.top,top};
    if(changed){
      field.style.setProperty('--above',top+'px');
      field.style.setProperty('--below',(top+h)+'px');
      art.resize(viewport);invalidate();
    }
    return changed;
  }
  function recalc(){
    if(stopped)return;
    const was=phone;
    phone=screen.clientWidth<710||screen.clientWidth<1070&&
      (screen.clientWidth<=screen.clientHeight*.96||screen.clientHeight<422);
    const changed=measure();
    if(models.length&&(changed||was!==phone)){
      arrange();
      const goal=fitted(mode,current(),phase,selected);
      steer(goal,false);
    }
  }
  function layoutKey(m){return 'auto-chip.lens.1.'+[m.key,m.run,m.source.epoch||0,phone?'touch':'wide'].join('.');}
  function saveLayout(m){
    const positions=m.nodes.filter(n=>n.moved).map(n=>({id:n.id,x:n.x,y:n.y}));
    try{
      if(positions.length)sessionStorage.setItem(layoutKey(m),JSON.stringify(positions));
      else sessionStorage.removeItem(layoutKey(m));
    }catch{/* Sandboxed file previews may disable session storage. */}
    tidy.hidden=!positions.length||mode!==2;
  }
  function arrange(){
    S.arrange(models,phone,viewport.width/Math.max(1,viewport.height));
    for(const m of models)try{
      const saved=sessionStorage.getItem(layoutKey(m));
      if(saved)S.restorePositions(m,JSON.parse(saved));
    }catch{/* Malformed/disabled local storage must not prevent reading. */}
  }
  function fitted(l,m=current(),g=null,n=null,strict=false) {
    const r=l===0?bounds(models,0):l===2?S.focusBox(m,g,n):position(m,1);
    const cap=n?2.6:g?1.55:phone?1.25:1.31;
    const fit=clamp(Math.min(viewport.w/r.w,viewport.h/r.h),.005,cap);
    const goal={x:r.x,y:r.y,z:fit,l};
    if(l===2&&m.infinity&&!phone&&!n&&!strict&&!g&&fit<.79){
      const active=run?.trace?.wave?.nodes[0]?.group||m.groups.find(v=>v.focus.length)||
        (m.source.status!=='COMPLETE'&&m.groups.at(-1))||m.groups.find(v=>v.tone==='red')||m.groups[0];
      goal.z=Math.max(fit,Math.min(1.05,viewport.w/1110,viewport.h/Math.min(745,r.h)));
      const half=viewport.w/(2*goal.z);
      goal.x=r.x-r.w/2+clamp(active.x[2],half,r.w-half);
    }
    if(l===2&&g&&!n&&!strict&&!phone){
      const whole=fitted(2,m,null,null,true);
      if(whole.z>.56)return whole;
    }
    if(!strict&&l===1&&m.infinity&&!phone&&fit<.63){
      goal.z=Math.min(.74,viewport.w/r.w);
      const active=g||m.groups.find(v=>v.focus.length)||m.groups.at(-1);
      const dy=viewport.h/(2*goal.z);
      goal.y=r.y-r.h/2+clamp(active.y[1],dy,r.h-dy);
    }
    if(!strict&&phone&&l>0&&!n){
      const active=g||m.groups.find(v=>v.focus.length)||(m.infinity&&m.source.status!=='COMPLETE'?m.groups.at(-1):m.groups[0]);
      const full=position(m,l);
      goal.z=Math.max(goal.z,l===1?.64:.79);
      const half=viewport.w/(2*goal.z);
      if(active&&half<full.w/2)goal.x=full.x-full.w/2+clamp(active.x[l],half,full.w-half);
      if(active&&full.h*goal.z>viewport.h){
        const y=l===1?active.y[1]:active.focus[0]?.y||active.tasks[0]?.y||0;
        const dy=viewport.h/(2*goal.z);
        // If the active task and its heading fit together, preserve both.
        goal.y=full.y-full.h/2+(y+57<2*dy?dy:clamp(y,dy,full.h-dy));
      }
    }
    return goal;
  }
  function closest(c=camera) {
    let dist=Infinity,found=null;
    for(const m of models){
      const r=position(m,c.l),v=(r.x-c.x)**2+(r.y-c.y)**2;
      if(v<dist){dist=v;found=m;}
    }
    return found;
  }
  function refreshFocus(m) {
    if(m&&!canInspect(m)&&m.run&&needsData!==m.key){
      needsData=m.key;queueMicrotask(()=>{if(!stopped)ui.refresh();});
    }
  }
  function go(next,m,g=null,n=null,instant=false,keep=false) {
    if(!models.length)return;
    if(next!==0&&!m&&!focus&&models.length>1)return pickModule(next);
    m=m||focus||closest()||models[0];
    if(!keep){pause();run=null;review=-1;}
    phase=g;selected=n;mode=next;
    focus=next||models.length===1?m:null;
    dismissTip();
    if(focus)refreshFocus(focus);
    head();
    announce.textContent=(focus?focus.name+'，':'')+names[mode];
    steer(fitted(next,m,g,n),!instant,next===2&&camera.l<1.2?945:760);
    if(n)nextImpact=[{n,tone:n.tone}];
  }
  function fit(){
    phase=null;selected=null;
    if(!models.length)return;
    if(mode>0&&!run)focus=closest();
    head();steer(fitted(mode,current(),null,null,true));
  }
  function steer(goal,animate=true,ms=760){
    clearTimeout(settle);velocity=null;flight=null;
    if(!animate||reduced()){
      camera=goal;invalidate();return;
    }
    flight={from:{...camera},to:goal,start:performance.now(),ms};
    invalidate();
  }
  function cancelTravel(){
    clearTimeout(settle);velocity=null;flight=null;pose=null;art.clear();
  }
  function moveCamera(now,dt) {
    if(flight){
      const {from:a,to:b,start,ms,anchor}=flight;
      const k=clamp((now-start)/ms);
      const t=anchor?1-(1-k)**3:k*k*k*(k*(6*k-15)+10);
      const l=mix(a.l,b.l,t),z=Math.exp(mix(Math.log(a.z),Math.log(b.z),t));
      if(anchor){
        camera=anchored(anchor,l,z);
      }else{
        camera={x:mix(a.x,b.x,t),y:mix(a.y,b.y,t),z,l};
      }
      if(k>=1){camera=b;flight=null;}
      dirty=true;
    }else if(velocity){
      const f=Math.exp(-dt/190);
      camera.x-=velocity.x*dt/camera.z;camera.y-=velocity.y*dt/camera.z;
      velocity.x*=f;velocity.y*=f;
      if(Math.hypot(velocity.x,velocity.y)<.012)velocity=null;
      dirty=true;
    }
    if(!flight&&!velocity&&!pointers.size&&models.length){
      const next=camera.l<.56?0:camera.l<1.535?1:2;
      const nearest=next||models.length===1?closest():null;
      if(!run&&(next!==mode||nearest!==focus)){
        mode=next;focus=nearest;selected=null;phase=null;refreshFocus(focus);head();
      }
    }
  }
  // A stage can change columns, or become a whole row on a phone. Carry
  // the pointer's local offset from that stage across each transformation.
  function frameAt(m,g,l){
    const r=position(m,l);
    if(!g)return r;
    const x=phone?S.at([g.x[0],210,g.x[2]],l):S.at(g.x,l);
    const y=S.at([g.y[0],g.y[1],m.layout.height[2]/2],l);
    return {x:r.x-r.w/2+x,y:r.y-r.h/2+y,w:S.at(g.width,l),h:r.h};
  }
  function zoomAnchor(x,y){
    const px=x-viewport.cx,py=y-viewport.cy;
    const wx=camera.x+px/camera.z,wy=camera.y+py/camera.z;
    const hit=hitAt({x,y});
    const prev=flight?.anchor||pose?.anchor;
    const reuse=prev&&models.includes(prev.m)&&Math.hypot(prev.px-px,prev.py-py)<40;
    const m=reuse?prev.m:hit?.m||closest({x:wx,y:wy,l:camera.l});
    const g=reuse?prev.g:hit?.kind==='task'?hit.target.group:
      ['group','phase'].includes(hit?.kind)?hit.target:null;
    const r=frameAt(m,g,camera.l);
    return {px,py,m,g,p:(wx-r.x)/r.w,q:(wy-r.y)/r.h};
  }
  function anchored(anchor,l,z){
    const {px,py,m,g,p,q}=anchor;
    const r=frameAt(m,g,l);
    const goal={x:r.x+p*r.w-px/z,y:r.y+q*r.h-py/z,z,l};
    if(phone&&g&&l>0&&l<2){
      // In the vertical list, keep the stage name and icon together.
      const box=position(m,l),reach=Math.max(0,(box.w-viewport.w/z)/2);
      goal.x=mix(goal.x,clamp(goal.x,box.x-reach,box.x+reach),S.smooth(1-Math.abs(l-1)));
    }
    return goal;
  }
  function settleDepth(anchor){
    if(stopped||run||pointers.size||!models.length||!models.includes(anchor.m))return;
    const c=flight?.anchor?flight.to:camera;
    if(c.l===Math.round(c.l))return;
    steer(anchored(anchor,Math.round(c.l),c.z),true,225);
    if(flight)flight.anchor=anchor;
  }
  function zoom(factor,x=viewport.cx,y=viewport.cy,fast=false) {
    if(!models.length)return;
    const prev=flight?.anchor?flight.to:camera;
    const anchor=zoomAnchor(x,y),m=anchor.m;
    const min=fitted(0).z*.36;
    const z=clamp(prev.z*factor,min,4.8);
    let l=prev.l;
    if(!run){
      const sign=Math.sign(factor-1);
      const base=Math.min(1,viewport.w/Math.max(m.layout.width[0],m.layout.width[1]));
      const normalized=prev.z/base;
      const canOpen=l>0||normalized>.73||z/base>.89;
      const canClose=l<2||normalized<1.7;
      if(sign>0&&canOpen||sign<0&&canClose)l=clamp(l+Math.log(factor)*2.35,0,2);
      if(l===0&&factor>1&&z>1.4)l=1;
      if(l<.5&&z<min*1.4)l=0;
    }
    steer(anchored(anchor,l,z),!fast,155);
    if(flight)flight.anchor=anchor;
    // Never leave translucent layers on top of one another after a gesture.
    if(!run&&l!==Math.round(l)){
      if(pose)pose.anchor=anchor;
      else settle=setTimeout(()=>settleDepth(anchor),185);
    }
    phase=null;selected=null;
    dismissTip();
  }
  function minimap(){
    const needed=models.length>1||camera.z>fitted(mode).z*1.05||mode>0;
    navigator.hidden=phone||run||!needed||viewport.height<580||viewport.width<985;
    if(navigator.hidden)return;
    const c=mini.getContext('2d'),w=153,h=67;
    if(mini.width!==w*2){mini.width=w*2;mini.height=h*2;}
    c.setTransform(2,0,0,2,0,0);c.clearRect(0,0,w,h);
    const world=bounds(models,camera.l);
    const scale=Math.min((w-14)/world.w,(h-12)/world.h);
    // A long Infinity run can be far taller or wider than a viewport.
    // Map both axes separately so an entire row never collapses into a dot.
    const stretch=models.length===1&&models[0].infinity?S.smooth(camera.l):0;
    const sx=mix(scale,(w-14)/world.w,stretch),sy=mix(scale,(h-12)/world.h,stretch);
    const X=x=>(x-world.x)*sx+w/2,Y=y=>(y-world.y)*sy+h/2;
    miniInfo={world,sx,sy,w,h};
    for(const m of models){
      const b=position(m,camera.l);
      const x=X(b.x-b.w/2),y=Y(b.y-b.h/2);
      const mw=b.w*sx,mh=b.h*sy;
      c.fillStyle='#3c4c66';c.fillRect(x,y,mw,mh);
      if(mh>7&&mw>15){
        for(const g of m.groups){
          c.fillStyle=art.fg(g.tone);
          if(camera.l>1.6){
            for(const n of g.tasks){
              c.fillStyle=art.fg(n.tone);
              c.fillRect(x+(n.x-n.w*.4)*sx,y+(n.y-n.h*.3)*sy,Math.max(.8,n.w*.8*sx),Math.max(1,n.h*.6*sy));
            }
          }else{
            const u=x+S.at(g.x,camera.l)*sx;
            const size=m.infinity?clamp(m.layout.pitch*sy*.65,1,3):3;
            if(u<x+mw)c.fillRect(u-1.65,y+(m.infinity?S.at(g.y,camera.l)*sy:mh*.5)-size/2,3.3,size);
          }
        }
      }
    }
    const rx=Math.max(2,viewport.w*sx/camera.z),ry=Math.max(2,viewport.h*sy/camera.z);
    c.fillStyle='#69c9ff1c';c.strokeStyle='#a9dcf8cc';c.lineWidth=1;
    c.beginPath();c.roundRect(X(camera.x)-rx/2,Y(camera.y)-ry/2,rx,ry,3);c.fill();c.stroke();
  }
  function locate(e){
    if(!miniInfo)return;
    const {world,sx,sy,w,h}=miniInfo;
    const rect=mini.getBoundingClientRect();
    const x=((e.clientX-rect.left)/rect.width-.5)*w,y=((e.clientY-rect.top)/rect.height-.5)*h;
    const dx=Math.max(0,(world.w-viewport.w/camera.z)/2),dy=Math.max(0,(world.h-viewport.h/camera.z)/2);
    const goal={...camera,x:world.x+clamp(x/sx,-dx,dx),y:world.y+clamp(y/sy,-dy,dy)};
    steer(goal,e.type==='pointerdown',280);
  }
  on(mini,'pointerdown',e=>{mini.setPointerCapture(e.pointerId);locate(e);});
  on(mini,'pointermove',e=>{if(mini.hasPointerCapture(e.pointerId))locate(e);});


  function invalidate(){dirty=true;wake();}
  function wake(){
    if(!raf&&!stopped&&!document.hidden)raf=requestAnimationFrame(render);
  }
  function render(now){
    raf=0;
    if(stopped||document.hidden||!models.length||!viewport)return;
    const dt=clamp(now-lastTick,0,40);lastTick=now;
    const reducedMotion=reduced();
    const moving=!!(flight||velocity||pointers.size&&pose?.moved);
    playerTick(now);moveCamera(now,dt);
    const fraction=reducedMotion?1:clamp((now-measureAt)/630);
    if(dirty||moving!==resting||measurements&&fraction<1){
      dirty=false;resting=moving;
      hits=art.paint({modules:models,focus,camera,phase,task:selected,drag:pose?.drag,hover,trace:run?.trace,
        review,moving,measurements,amount:1-(1-fraction)**3});
      const normal=fitted(mode).z;
      const pct=Math.round(camera.z/normal*100)+'%';
      if(zoomReadout.textContent!==pct)zoomReadout.textContent=pct;
      minimap();
      if(!moving){
        syncTargets();
        if(nextImpact&&!reducedMotion){
          for(const item of nextImpact){
            const match=hits.find(a=>item.n?a.kind==='task'&&a.target.id===item.n.id&&a.m===focus:
              a.m.key===item.key&&a.kind===item.kind&&a.target?.i===item.index);
            if(match)art.burst(match,item.tone,item.tone==='violet'?'split':'land',now);
          }
        }
        nextImpact=null;
      }
    }
    const light=art.drawLights(now,reducedMotion||panelOpen(),progress);
    if(moving||flight||velocity||dirty||light||auto||playing||measurements&&fraction<1)wake();
  }
  function syncTargets() {
    const keep=new Set();
    for(const h of hits){
      keep.add(h.id);
      let node=visible.get(h.id);
      if(!node){
        node=button('sp-hit',h.title,ev=>{if(ev.detail===0){ev.preventDefault();activate(node.hit);}});
        node.dataset.key=h.id;node.dataset.kind=h.kind;
        node.onfocus=()=>{if(node.matches(':focus-visible'))showTip(node.hit);};
        node.onblur=()=>dismissTip();
        targets.append(node);visible.set(h.id,node);
      }
      const {m,kind}=h;
      node.hit=h;
      const title=(kind==='module'?m.name+'，展开阶段':kind==='task'?m.name+' · '+h.title+'，查看执行记录':
        kind==='group'?m.name+' · '+h.title+'，展开任务':h.title)+(h.sub?'，'+h.sub:'');
      if(node.getAttribute('aria-label')!==title)node.setAttribute('aria-label',title);
      const w=kind==='module'&&mode===0&&!phone?h.width*.2:h.width;
      const hgt=kind==='module'&&(mode>0||phone)?Math.min(h.height*.25,65):h.height;
      const box=[h.x,h.y,w,hgt].map(Math.round).join(',');
      if(node.dataset.box!==box){
        node.dataset.box=box;
        node.style.transform='translate3d('+h.x+'px,'+h.y+'px,0)';
        node.style.width=Math.max(1,w)+'px';node.style.height=Math.max(1,hgt)+'px';
      }
    }
    for(const [id,node] of visible)if(!keep.has(id)){node.remove();visible.delete(id);}
  }
  function activate(h){
    if(!h||panelOpen())return;
    const {m,kind,target:t}=h;
    if(kind==='loop')return startReview(m,t.i);
    if(kind==='conditions')return conditions(m);
    if(kind==='decisions')return inspect(m,'approvals');
    if(kind==='cost')return inspect(m,'metrics');
    if(kind==='dispatch'){pause();return evidence(m,t);}
    if(kind==='task'){
      selected=t;focus=m;phase=null;
      if(!reduced())art.burst(h,t.tone);
      invalidate();evidence(m,t);return;
    }
    if(kind==='phase')return stageSheet(m,t);
    if(kind==='group'){
      if(m.infinity&&mode===1){pause();return stageSheet(m,t);}
      if(!reduced())art.burst(h,t.tone,'split');
      // Clicking a summary station unfolds its whole graph. A second click
      // on the heading drills into the stage ledger.
      go(2,m,mode===0&&!phone?null:t);
      if(!phone&&mode===2)phase=t;
      return;
    }
    if(!m.nodes.length){
      if(preparing(m))return conditions(m);
      if(m.run)return inspect(m,'');
      return present(m.name,[line(m.view.label,m.view.state==='offline'?
        '暂时无法读取该模块。请检查运行目录和监控权限。':'调度器生成首份任务记录后，画布会自动更新。')]);
    }
    if(mode===2&&focus===m){phase=null;selected=null;invalidate();return;}
    if(!reduced())art.burst({...h,width:Math.min(250,h.width)},m.view.tone,'split');
    go(mode===1&&m===focus?2:1,m);
  }
  function showTip(h){
    if(!h||panelOpen()||flight||velocity)return;
    const action=({module:mode===2?'拖动画布平移':'点击展开',group:h.m.infinity?'查看阶段明细':'展开任务',
      task:run?'查看执行证据':'点击查证据 · 拖动调整位置',dispatch:'查看本次执行',loop:'回放返修',phase:'查看阶段明细'})[h.kind];
    tip.replaceChildren(el('strong','',h.title),txt(h.sub||''),...(action?[txt(action,'sp-tip-action')]:[]));
    tip.hidden=false;
    const x=clamp(h.x+h.width/2-tip.offsetWidth/2,10,viewport.width-tip.offsetWidth-10);
    const y=h.y-tip.offsetHeight-11;
    tip.style.left=x+'px';
    tip.style.top=(y>10?y:clamp(h.y+h.height+11,10,viewport.height-tip.offsetHeight-10))+'px';
  }
  function dismissTip(){
    clearTimeout(tipTimer);tip.hidden=true;
    if(hover){hover='';invalidate();}
  }
  const local=e=>({x:e.clientX-viewport.x,y:e.clientY-viewport.y});
  const hitAt=({x,y})=>{
    for(let i=hits.length-1;i>=0;i--){
      const h=hits[i];
      if(x>=h.x&&x<=h.x+h.width&&y>=h.y&&y<=h.y+h.height)return h;
    }
  };
  function mouseOver(e) {
    if(e.pointerType==='touch'||flight||velocity)return;
    const h=hitAt(local(e));
    const id=h?.id||'';
    if(id===hover)return;
    dismissTip();
    field.classList.toggle('point',!!h&&(h.kind!=='module'||mode<2));
    if(!id)return;
    hover=id;invalidate();
    if(h.kind!=='module')tipTimer=setTimeout(()=>showTip(h),425);
  }
  const fingerPose=()=>{
    const [a,b]=[...pointers.values()];
    if(!b)return {...a,d:0};
    return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,d:Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))};
  };
  on(field,'pointerdown',e=>{
    if(!models.length||e.button!==0&&e.button!==1)return;
    if(pose?.drag)saveLayout(pose.hit.m);
    e.preventDefault();dismissTip();cancelTravel();
    field.focus({preventScroll:true});
    field.setPointerCapture(e.pointerId);
    const p=local(e);
    pointers.set(e.pointerId,p);
    const a=fingerPose();
    pose={start:a,prev:a,at:e.timeStamp,begin:e.timeStamp,moved:pointers.size>1,vx:0,vy:0,hit:hitAt(p),button:e.button};
  });
  on(field,'pointermove',e=>{
    if(!pose||!pointers.has(e.pointerId))return mouseOver(e);
    const state=pose;
    pointers.set(e.pointerId,local(e));
    const p=fingerPose(),prev=state.prev;
    if(!state.moved&&Math.hypot(p.x-state.start.x,p.y-state.start.y)<4)return;
    if(!state.moved&&!run&&state.button===0&&state.hit?.kind==='task'&&camera.l===2&&
        (e.pointerType!=='touch'||e.timeStamp-state.begin>330)){
      state.drag=selected=state.hit.target;
      state.base={x:selected.x,y:selected.y};
      focus=state.hit.m;
    }
    state.moved=true;
    field.classList.add('moving');
    if(state.drag){
      const n=state.drag,m=state.hit.m;
      const x=state.base.x+(p.x-state.start.x)/camera.z,y=state.base.y+(p.y-state.start.y)/camera.z;
      S.positionNode(n,S.move(m,n,x,y,!e.altKey));
      invalidate();return;
    }
    const dx=p.x-prev.x,dy=p.y-prev.y;
    const dt=clamp(e.timeStamp-state.at,3,100);
    state.vx=mix(state.vx,dx/dt,.46);state.vy=mix(state.vy,dy/dt,.46);
    camera.x-=dx/camera.z;camera.y-=dy/camera.z;
    if(prev.d&&p.d)zoom(p.d/prev.d,p.x,p.y,true);
    state.prev=p;state.at=e.timeStamp;
    invalidate();
  });
  function up(e){
    if(!pointers.delete(e.pointerId)||!pose)return;
    if(pointers.size){
      pose.prev=pose.start=fingerPose();pose.moved=true;pose.vx=pose.vy=0;return;
    }
    const p=pose;pose=null;field.classList.remove('moving');
    if(p.drag){
      if(e.type!=='pointerup')S.positionNode(p.drag,p.base);
      saveLayout(p.hit.m);
      if(e.type==='pointerup')nextImpact=[{n:p.drag,tone:p.drag.tone}];
    }else if(e.type==='pointerup'){
      if(!p.moved&&e.button===0)activate(p.hit);
      else if(!reduced()&&p.moved&&e.timeStamp-p.at<65&&Math.hypot(p.vx,p.vy)>.13){
        velocity={x:clamp(p.vx,-2.2,2.2),y:clamp(p.vy,-2.2,2.2)};
      }
    }
    if(pendingUpdate){const args=pendingUpdate;pendingUpdate=null;update(...args);}
    if(!flight&&!run&&camera.l!==Math.round(camera.l)&&models.length){
      const a=p.anchor;
      settleDepth(zoomAnchor(a?viewport.cx+a.px:p.prev.x,a?viewport.cy+a.py:p.prev.y));
    }
    invalidate();
  }
  on(field,'pointerup',up);on(field,'pointercancel',up);on(field,'lostpointercapture',up);
  on(field,'pointerleave',dismissTip);
  on(field,'wheel',e=>{
    if(!models.length)return;
    e.preventDefault();
    const p=local(e);
    if(e.shiftKey||!e.ctrlKey&&Math.abs(e.deltaX)>Math.abs(e.deltaY)){
      cancelTravel();camera.x+=(e.deltaX||e.deltaY)/camera.z;invalidate();return;
    }
    const delta=e.deltaY*(e.deltaMode===1?16:e.deltaMode===2?520:1);
    zoom(Math.exp(clamp(-delta*(e.ctrlKey?.0095:.00215),-.58,.58)),p.x,p.y);
  },{passive:false});
  // Safari sends trackpad magnification as gestures rather than wheel events.
  let gestureScale=1;
  on(field,'gesturestart',e=>{e.preventDefault();gestureScale=1;},{passive:false});
  on(field,'gesturechange',e=>{
    e.preventDefault();if(pointers.size>1)return;
    zoom(e.scale/gestureScale,e.clientX-viewport.x,e.clientY-viewport.y,true);gestureScale=e.scale;
  },{passive:false});
  on(document,'keydown',e=>{
    if(e.defaultPrevented||panelOpen()||!$('options').hidden||e.ctrlKey||e.altKey||e.metaKey||!models.length)return;
    const k=e.key;
    if(k!=='Escape'&&e.target.closest?.('.sp-scrubber'))return;
    if(k==='Escape'){
      if(closeLayer())layer.firstChild.focus({preventScroll:true});
      else if(run)endReview();
      else if(selected||phase)fit();
      else if(mode)go(mode-1,current());
      else return;
    }else if(k==='+'||k==='=')zoom(1.27);
    else if(k==='-')zoom(.78);
    else if(k==='0')fit();
    else if(['1','2','3'].includes(k))go(+k-1,current());
    else if(k===' '&&!e.target.closest('button,a,input')&&run)playing?pause():playOn();
    else if(k.startsWith('Arrow')){
      if(run&&['ArrowLeft','ArrowRight'].includes(k)){pause();setStep(run.cursor+(k==='ArrowLeft'?-1:1));}
      else{
        const dest={...camera};
        if(k==='ArrowRight'||k==='ArrowLeft')dest.x+=(k==='ArrowRight'?1:-1)*140/camera.z;
        else dest.y+=(k==='ArrowDown'?1:-1)*120/camera.z;
        steer(dest,true,210);
      }
    }else return;
    e.preventDefault();
  });
  on(document,'visibilitychange',()=>{
    if(document.hidden){pause();cancelAnimationFrame(raf);raf=0;}else invalidate();
  });
  on($('panel'),'close',()=>{if(!stopped){bind(focus);invalidate();}});


  function update(next,views=[]) {
    if(pointers.size&&!next.moved){pendingUpdate=[next,views];return;}
    // A navigation may beat ResizeObserver after rotating a touch screen.
    if(screen.clientWidth!==Math.round(viewport.width)||screen.clientHeight!==Math.round(viewport.height))recalc();
    const same=config?.focus===next.focus&&config?.detail===next.detail&&config?.project===next.project;
    if(run&&same)return;
    const fresh=!same||!models.length||models.map(m=>m.key).join('|')!==next.series.map(v=>v.key).join('|');
    const last=config;
    config=next;
    const lookup=new Map(views.map(v=>[v.key,v]));
    const key=JSON.stringify([next.frame,next.focus,next.project,next.detail,next.series.map(v=>{
      const value=lookup.get(v.key);
      return [v.key,v.source.run,v.source.epoch,v.source.status,v.source.workflow_id,v.source.name,v.source.verdict,v.source.missing_units,v.source.external_score,
        v.tasks.map(n=>[n.unit,n.unit_flow,n.child_run,n.revision,n.id,n.status,n.attempt]),v.source.infinity?.stages,value?.source.updated,value?.source.status,
        value?.reports?.metrics?.usage,value?.reports?.metrics?.elapsed_ms,value?.reports?.interactions?.items?.length];
    })]);
    if(!fresh&&key===beforeUpdate){bind(focus);return;}
    beforeUpdate=key;
    const prev=models;
    loaded=lookup;
    const old=focus,oldPhase=phase?.i,oldTask=selected?.id;
    const oldBox=old?position(old,camera.l):null;
    const restingAt=old?.infinity&&mode>0&&!phase&&!selected&&!panelOpen()&&!velocity?fitted(mode,old):null;
    const lastPose=flight?.to||camera;
    const follow=restingAt&&Math.abs(lastPose.z-restingAt.z)<.005&&
      Math.hypot(lastPose.x-restingAt.x,lastPose.y-restingAt.y)*lastPose.z<4;
    models=next.series.map(flow=>S.build(flow,lookup.get(flow.key)||flow));
    arrange();
    dismissTip();
    if(fresh){
      auto=0;playing=false;run=null;review=-1;
      const requested=models.find(m=>m.key===config.focus);
      const reset=config.detail==='tasks'?2:requested||models.length===1?1:0;
      mode=reset;focus=mode?requested||models[0]:null;
      phase=null;selected=null;
      const resume=restore&&restore.project===config.project&&restore.keys===runKeys()&&
        (config.focus?config.focus===restore.focus:!restore.focus||restore.keys.split('|').length===1||restore.url===location.href)&&restore.phone===phone;
      if(resume){
        mode=restore.mode;focus=models.find(m=>m.key===restore.focus);
        selected=focus?.lookup.get(restore.task);phase=focus?.groups[restore.phase];
      }
      head();
      steer(resume?restore.camera:fitted(mode,current()),false);
      restore=null;
    }else{
      focus=models.find(m=>m.key===old?.key);
      phase=focus?.groups[oldPhase];selected=focus?.lookup.get(oldTask);
      if(focus&&oldBox){
        const r=position(focus,camera.l);
        const growing=mode>0&&focus.infinity&&old.infinity;
        // Station positions are local to the top-left. A larger board must
        // not pull a reader away from an older branch they have panned to.
        camera.x+=r.x-oldBox.x-(growing?(r.w-oldBox.w)/2:0);
        camera.y+=r.y-oldBox.y-(growing?(r.h-oldBox.h)/2:0);
        if(focus.run!==old.run||focus.source.epoch!==old.source.epoch){phase=null;selected=null;steer(fitted(mode,focus),false);}
        else if(growing&&(follow||offline&&config.frame!==last.frame)&&
          (focus.groups.length!==old.groups.length||focus.nodes.length!==old.nodes.length||
           focus.source.status!==old.source.status||focus.headline!==old.headline)){
          phase=null;selected=null;
          const goal=fitted(mode,focus);
          if(Math.hypot(camera.x-goal.x,camera.y-goal.y)*goal.z>1||Math.abs(camera.z-goal.z)>.001)
            steer(goal,true,620);
        }
      }
      if(!reduced()&&(!offline||config.frame>last.frame)){
        const changed=[];
        for(const m of models){
          const prior=prev.find(p=>p.key===m.key&&m.run&&p.run===m.run&&p.source.epoch===m.source.epoch);
          if(!prior)continue;
          for(const n of m.nodes){
            const p=prior.lookup.get(n.id);
            if(!p&&!m.infinity||p?.status===n.status||!['RUNNING','WAITING','DONE','FAIL','RETURNED'].includes(n.status))continue;
            if(mode===2)changed.push({n,tone:n.tone});
            else if(!changed.some(c=>c.index===n.group.i&&c.key===m.key))
              changed.push({kind:'group',key:m.key,index:n.group.i,tone:n.group.tone});
          }
        }
        if(changed.length)nextImpact=changed;
      }
      head();
      invalidate();
    }
    if(!focus||canInspect(focus))needsData='';
    if(!last)field.focus({preventScroll:true});
  }
  function motion(){
    if(reduced()){
      pause();art.clear();
      if(flight)camera=flight.to;
      cancelTravel();
    }
    invalidate();
  }
  function snapshot(){
    return {focus:focus?.key,project:config?.project,mode,camera:{...camera},keys:runKeys(),
      phase:phase?.i,task:selected?.id,phone,url:config?.url};
  }
  const resize=new ResizeObserver(recalc);
  recalc();resize.observe(screen);
  function stop(){
    stopped=true;controller.abort();resize.disconnect();cancelAnimationFrame(raf);clearTimeout(tipTimer);clearTimeout(settle);
    $('search').setAttribute('aria-label','查找模块');$('search').title='查找模块  /';
  }
  return {update,selection:()=>focus?.key,cached:key=>loaded.get(key),snapshot,stop,motion,help,pause,search};
};
