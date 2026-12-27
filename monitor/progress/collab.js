/* Shared by the live read-only client and explicitly exported recordings.
 * The overview compares modules at one instant. A run uses its own clock,
 * reviewed revisions, dispatch history and token meter throughout. */
window.CollabView = function CollabView(ui) {
  'use strict';
  const {el,wrap,txt,button,link,tag,icon,code,present,line,note,groupTitle,rowButton,heading,time,
    duration,crumbs,mobileBack,mount,route,inspector,offline,toRepair,taskRow,dispatchSheet,attentionSheet,
    counter,data,selectFrame,projectSheet,helpSheet,reduced,refresh}=ui;
  const M=window.ProgressModel,C=window.CollabModel,G=window.ProgressGraphics;
  const fmt=v=>Number.isFinite(v)?v.toLocaleString('zh-CN'):'—';
  const compact=ms=>ms==null?'—':ms<1000?Math.round(ms)+' ms':ms<60000?(ms/1000).toFixed(2)+' 秒':
    (ms>=3600000?Math.floor(ms/3600000)+' 时 ':'')+Math.floor(ms/60000)%60+' 分 '+Math.floor(ms/1000)%60+' 秒';
  const clock=ms=>ms==null?'—':ms<60000?compact(ms):
    [Math.floor(ms/3600000),Math.floor(ms/60000)%60,Math.floor(ms/1000)%60].map(n=>String(n).padStart(2,'0')).join(':');
  const usage=(u,demo=false)=>!u?.jobs?'—':demo&&u.total==null?'未调用模型':
    u.total==null?'未上报':(u.partial?'≥ ':'')+fmt(u.total);
  const nround=n=>n?'第 '+n+' 轮':'';
  const join=(...items)=>items.filter(i=>i!=null&&i!=='').join(' · ');
  const ratio=(a,b)=>b>0?Math.max(0,Math.min(1,a/b)):0;
  const pct=(a,b)=>(ratio(a,b)*100).toFixed(1)+'%';
  const small=(s,n=90)=>s?.length>n?s.slice(0,n)+'…':s;
  const shortdate=s=>s?new Date(s).toLocaleDateString('zh-CN',{month:'2-digit',day:'2-digit'}):'';
  const noteRow=(label,value)=>wrap('div','co-pair',txt(label),el('b','',value));
  const navigate=(v,suffix)=>route(v.key)+'/'+suffix;
  const seatName=id=>({gpt:'GPT',gemini:'Gemini'})[id]||id;
  const badge=(state,tone)=>tag(state,tone,({green:'check',red:'error',violet:'loop',amber:'person',blue:'activity'})[tone]);
  const crumb=arr=>wrap('div','line-tags',...arr);
  const warn=(what)=>wrap('div','co-warn',icon('alert'),txt(what+'暂时缺失或与当前检查点不一致。'),
    button('inline',null,refresh,'重新读取',icon('loop')));
  let playing=false, previous=[], savedFrame=null;
  const detailTabs=[['approvals','逐步审批'],['metrics','耗时与 Token'],['quality','验证质量'],['collab','协作记录'],['work','任务与文件']];

  function activity(a) {
    const v=a.view, s=v.source;
    if(v.state!=='active')return v.state==='human'?(s.spec_wait?'需求待确认':'待人工确认'):M.headline(v)[0];
    if(s.infinity)return a.groups.at(-1)?.name||'规划中';
    const ids=v.now.map(M.idOf);
    if(ids.includes('3.1')&&ids.includes('3.2'))return a.pending?'双方正在返修':'设计与验证并行';
    return ids.map(C.title).join('、')||'正在调度';
  }
  function statusCopy(a) {
    const {view:v,m}=a, s=v.source,c=s.collab;
    if(v.state==='human'){
      const last=c?.reviews?.at(-1);
      if(last&&last.round===c.round){
        const seats=Object.entries(last.reports||{}).map(([k,r])=>seatName(k)+(r.verdict==='PASS'?' 通过':' 未通过'));
        return join(nround(last.round)+(last.stage==='exit'?'出口评审':'方案评审'),seats.join('，'),last.issues.length+' 条评审意见');
      }
      return s.spec_wait?'需求待确认，自动执行已暂停。':'当前步骤等待人工处理。';
    }
    if(s.demoSummary)return s.demoSummary;
    if(v.state==='passed'&&!v.externalProblem){
      const reviewed=c?.reviews?.length;
      const audited=c?.audits?.at(-1)?.points?.length;
      return [s.loops?.length?'经过 '+s.loops.length+' 次返修':'',reviewed?'完成 '+reviewed+' 次评审':'',
        audited?'末轮核查 '+audited+' 个功能点':''].filter(Boolean).join('，').replace(/(.+)$/, '$1。')||M.headline(v)[1];
    }
    if(v.state==='active'&&a.pending){
      const issue=M.issueRecords(s).find(i=>i.loop===s.loops.length-1);
      if(issue)return issue.root_cause;
    }
    return M.headline(v)[1]||m?.started_at&&'启动于 '+time(m.started_at);
  }

  // Only animate a concrete dispatch or a return recorded in the selected run.
  // Measure when the grid changes, never on animation frames.
  function connectors(host,a,prior,overview){
    const svg=G.svg('svg',{class:'co-wires','aria-hidden':'true'},host);
    const tiles=[...host.querySelectorAll('.co-step .tile')];
    const current=a.groups.find(g=>g.focus.length)?.i;
    const before=prior?.groups.find(g=>g.focus.length)?.i;
    const returned=a.pending;
    const sameRun=prior?.view.source.run_id===a.view.source.run_id;
    let last='', moved=false;
    function layout(){
      if(!host.isConnected||!tiles.length)return;
      if(host.classList.contains('co-many')&&!moved){
        const key=current??(a.view.source.status==='COMPLETE'?tiles.length-1:0);
        const active=tiles[key].getBoundingClientRect(),box=host.getBoundingClientRect();
        host.scrollLeft+=active.left+active.width/2-box.left-box.width/2;
      }
      const box=host.getBoundingClientRect();
      const lastStep=host.querySelector('.co-step:last-of-type');
      const width=Math.max(box.width,lastStep?lastStep.getBoundingClientRect().right-box.left+host.scrollLeft:0);
      const points=tiles.map(t=>{
        const b=t.getBoundingClientRect();
        return [b.left+b.width/2-box.left+host.scrollLeft,b.top+b.height/2-box.top,b.width/2-2];
      });
      const fingerprint=JSON.stringify([points,width,box.height]);
      if(last===fingerprint||!box.width)return;
      last=fingerprint;
      svg.style.width=width+'px';
      svg.setAttribute('viewBox','0 0 '+width+' '+box.height);
      svg.replaceChildren();
      const animated=!moved&&!reduced()&&(!sameRun||before!==current||!!prior?.pending!==!!returned);
      const draw=(d,tone,kind,animate)=>{
        const path=G.route(svg,d,tone,3.8,kind);
        if(animate)G.transmit(path,tone,70,780);
        return path;
      };
      for(let j=1;j<points.length;j++){
        const [x,y,r]=points[j-1],[xx,yy,rr]=points[j];
        const from=a.groups[j-1],to=a.groups[j];
        if(a.view.source.infinity&&from.epoch!==to.epoch)continue;
        const tone=a.view.source.infinity&&['red','violet'].includes(from.tone)?from.tone:
          to.focus.length&&from.tone==='green'?'blue':to.tone==='green'?'green':'grey';
        const active=tone!=='grey';
        const path=draw(G.path(x+r,y,xx-rr,yy),tone,active?'co-path':'co-dim',
          animated&&!returned&&j===current&&(!sameRun||j===before+1)&&active);
        if(!active)path.lastChild.setAttribute('stroke-dasharray','.035 .055');
        else G.svg('circle',{cx:xx-rr,cy:yy,r:2.4,fill:G.tones[tone]},svg);
      }
      if(returned){
        const [i,j]=returned,[x,y,r]=points[i],[xx,yy,rr]=points[j];
        const h=Math.max(5,y-r-(overview?17:26));
        const loop=i===j?'M'+(x+r*.64)+' '+(y-r*.73)+' C'+(x+r*1.7)+' '+(h-15)+' '+(x-r*1.7)+' '+(h-15)+' '+(x-r*.64)+' '+(y-r*.73):
          'M'+x+' '+(y-r)+' C'+x+' '+h+' '+(x-14)+' '+h+' '+(x-32)+' '+h+' H'+(xx+32)+
          ' C'+(xx+14)+' '+h+' '+xx+' '+h+' '+xx+' '+(yy-rr);
        draw(loop,'violet','co-return',animated&&(!sameRun||!prior?.pending));
        if(i!==j)G.svg('path',{d:'M'+(xx-4)+' '+(yy-rr-5)+' l4 5 4 -5',fill:'none',stroke:G.tones.violet,'stroke-width':1.65},svg);
      }
      moved=true;
    }
    const observer=new ResizeObserver(layout);
    observer.observe(host);
    requestAnimationFrame(layout);
    return ()=>observer.disconnect();
  }
  function rail(a,overview,activate){
    const {view,m}=a;
    const host=el('div','co-rail'+(overview?' co-compact':''));
    host.style.setProperty('--phases',a.groups.length);
    if(a.groups.length>4)host.classList.add('co-many');
    for(const g of a.groups){
      const current=!!g.focus.length;
      const cls='co-step milestone '+g.tone+(current?' current':'');
      const action=overview?link(cls,null,navigate(view,'steps/'+g.i)):button(cls,null,()=>activate(g));
      action.dataset.stage=g.icon;
      const when=g.tasks.length?compact(g.active):g.label;
      const cost=g.usage.jobs&&g.usage.total!=null?usage(g.usage)+' Token':
        !view.source.demo&&g.usage.jobs?'Token 未上报':when===g.label?'':g.label;
      const title=g.name+'，'+g.label+(g.active!=null?'，'+compact(g.active):'')+(cost===g.label?'':'，'+cost);
      action.title=title;action.setAttribute('aria-label',view.name+'，'+title+'，查看阶段详情');
      const tile=wrap('span','tile',G.emblem(g.icon,g.tone));
      action.append(tile,txt(g.name,'co-stage-full'),txt(g.short,'co-stage-short'),
        txt(!m?g.label:when,'co-when'+(g.tasks.length?' has-time':'')));
      if(!overview)action.append(txt(cost,'co-cost'));
      host.append(action);
    }
    return host;
  }
  function recorder(frame,rows,clean){
    const frames=data.frames;
    const adaptive=data.topic==='infinity';
    const labels=adaptive?frames.map(row=>row.short||row.caption):['并行开发','方案评审','返修与仿真','独立复核','最终验收'];
    const rail=el('div','co-scrub');
    if(adaptive)rail.classList.add('co-inf');
    const toggle=button('co-play',playing?'暂停回放':adaptive?'回放规划过程':'回放双模块过程',()=>{
      if(playing){playing=false;selectFrame(frame);}
      else {playing=true;selectFrame(frame===frames.length-1?0:frame);}
    },icon(playing?'pause':'play'));
    const slider=wrap('div','co-slices');
    for(let i=0;i<frames.length;i++){
      const b=button('co-slice'+(i<=frame?' past':''),null,()=>{playing=false;selectFrame(i);},el('i'),txt(labels[i]));
      if(i===frame)b.setAttribute('aria-current','step');
      b.dataset.frame=i;
      b.title='记录于 '+time(frames[i].at,true);
      slider.append(b);
    }
    if(playing){
      const id=setTimeout(()=>{
        if(document.hidden||document.getElementById('panel').open||frame>=frames.length-1){playing=false;selectFrame(frame);}
        else {if(frame+1===frames.length-1)playing=false;selectFrame(frame+1);}
      },3000);
      clean.push(()=>clearTimeout(id));
    }
    rail.append(toggle,slider);
    return rail;
  }
  function board(entries,frame,projects,project){
    const current=entries.filter(x=>!x.view.source.archive).map(x=>C.analysis(x.view,x.metrics));
    const archive=entries.filter(x=>x.view.source.archive&&!x.view.source.sample);
    const recorded=data?.frames?.length>1;
    const clean=[];
    const active=current.filter(x=>x.view.state==='active');
    const attention=current.filter(x=>M.alert(x.view));
    const adaptive=current.some(a=>a.partition==='infinity');
    const title=adaptive?(current.every(a=>a.partition==='infinity')?'Infinity 研发进度':'模块研发进度'):recorded?'Collab 双模块并行':'Collab 研发进度';
    const md=el('div','page co-board');
    const sentence=data?.topic==='infinity'?data.frames[frame].summary:recorded?['两组设计和验证任务同时启动，各自核对接口。','计数器开始仿真，缓冲器仍在做方案评审。',
      '计数器首拍漏计，已退回返修。缓冲器正在做仿真。','计数器在核查功能点，缓冲器进入出口评审。',
      '计数器返修两次，缓冲器一轮通过。两个模块均已验收。'][frame]:
      attention.length?attention.length+' 个模块需要关注':active.length+' 个模块进行中，'+current.filter(x=>x.view.state==='passed').length+' 个已通过验收。';
    const lead=wrap('div','co-lead',el('h1','',title),el('p','co-sentence',sentence));
    md.append(wrap('div','co-header',lead,recorded?recorder(frame,current,clean):wrap('div','tally',
      counter(current.length,'模块'),counter(active.length,'运行中','blue'),counter(attention.length,'需关注','amber'))));
    const grid=el('section','co-grid');
    grid.setAttribute('aria-label','各模块当前所在阶段和累计执行时间');
    const shared=!adaptive&&current.length>0&&current[0].groups.length<=4&&current.every(a=>a.groups.map(g=>g.name).join('|')===current[0].groups.map(g=>g.name).join('|'));
    const legend=shared?current[0].groups:[{name:adaptive?'按实际路径展开  ·  可横向滚动':'各模块按本次流程展开'}];
    const labels=wrap('div','co-label-steps',...legend.map((s,i)=>wrap('span','',
      shared?el('i','',String(i+1).padStart(2,'0')):null,s.name)));
    labels.style.setProperty('--phases',legend.length);
    grid.classList.toggle('co-mixed',!shared);
    grid.append(wrap('div','co-labels',txt('芯片模块'),labels,txt('当前状态')));
    const plots=[];
    for(const a of current){
      const {view:v,m}=a,s=v.source,mod=link('co-name',null,route(v.key),
        wrap('span','co-chip '+v.tone,icon('chip')),wrap('span','co-meta',el('b','truncate',v.name),
          txt(s.alias?data.examples[v.key].status.block:s.run_id||s.run||'等待运行','key')));
      mod.dataset.module=v.key;
      const track=rail(a,true);
      const end=link('co-state '+v.tone,null,route(v.key),wrap('span','co-state-copy',
        badge(activity(a),v.tone),txt(join(nround(s.collab?.round),s.loops?.length?s.loops.length+' 次退回':v.state==='active'?'进行中':v.label),'co-minor')),
        icon('next'));
      if(a.pending)track.classList.add('returning');
      const row=wrap('div','co-lane',mod,track,end);
      const timer=txt(m?clock(m.elapsed_ms):'用时待更新');
      const facts=link('co-summary',null,navigate(v,'metrics'),icon('wait'),timer,
        txt(m?usage(m.usage,s.demo)+(m.usage.total!=null?' Token':''):'用量待更新'));
      row.append(facts);clean.push(liveClock(timer,a,track));
      grid.append(row);plots.push([track,a]);
    }
    md.append(grid);
    const existing=recorded?wrap('div','co-caption',tag('本地调度回放','violet','play'),
      txt('模型与仿真使用测试后端，耗时含采样等待。'),txt('同步采样  '+time(data.frames[frame].at,true),'co-sample')):
      wrap('div','co-caption',txt('选择阶段可查看每次执行，选择模块可查看逐步审批。'),
        button('inline',null,helpSheet,'阅读说明',icon('next')));
    md.append(existing);
    if(archive.length)md.append(archives(archive));
    const trail=projects.length>1?button('project-select',null,projectSheet,project||'全部项目',icon('down')):
      txt(projects[0]||'芯片研发总览','truncate');
    mount(md,title,[trail]);
    for(const [track,a] of plots){
      const old=previous.find(x=>x.view.key===a.view.key);
      clean.push(connectors(track,a,recorded&&frame<savedFrame?a:old,true));
    }
    previous=current;savedFrame=frame;
    return ()=>clean.forEach(fn=>fn());
  }
  function archives(rows){
    const box=el('section','co-archive');
    box.append(wrap('div','co-archive-head',el('h2','','Fastone 实际运行'),txt('core_status 的两次历史记录','co-minor')));
    for(const {view:v,metrics:m} of rows){
      const s=v.source;
      const at=m?.started_at;
      const latest=s.collab?.reviews?.at(-1);
      const stamp=join(shortdate(at),time(at));
      const label=v.state==='human'?'方案待人工确认':'验收通过';
      const rationale=v.state==='human'?nround(latest?.round)+'仍有 '+(latest?.issues.length??0)+' 项待处理':
        '首轮方案退回，复评后交付';
      const name=link('co-history-name',null,route(v.key),wrap('span','co-chip '+v.tone,icon('chip')),
        wrap('span','co-meta',el('b','truncate',v.name),txt(stamp,'co-minor')));
      name.dataset.module=v.key;
      const verdict=link('co-history-result',null,route(v.key),badge(label,v.tone),txt(rationale,'co-minor'));
      const meter=link('co-history-metrics',null,navigate(v,'metrics'),
        wrap('span','co-meta',el('b','num',clock(m?.elapsed_ms)),txt('总历时','co-minor')),
        wrap('span','co-meta',el('b','num',usage(m?.usage)),
          txt(m?.usage.partial?'Token · 部分上报':'Token · 已上报','co-minor')));
      box.append(wrap('div','co-archive-row',name,verdict,meter,
        link('inline co-history-open',null,route(v.key),'逐步审批',icon('arrow'))));
    }
    return box;
  }

  function liveClock(host,{view,m,groups},track) {
    if(offline||view.source.status!=='RUNNING'||!Number.isFinite(m?.elapsed_ms))return ()=>{};
    const start=performance.now();
    const id=setInterval(()=>{
      if(!document.hidden&&!document.getElementById('notice').textContent){
        const delta=performance.now()-start;
        host.textContent=clock(m.elapsed_ms+delta);
        for(const g of groups)if(g.active!=null&&g.tasks.some(t=>t.running)){
          track.querySelectorAll('.co-when')[g.i].textContent=compact(g.active+delta);
        }
      }
    },1000);
    return ()=>clearInterval(id);
  }
  function run(view,prior,dest,columns){
    playing=false;
    const {source:s,reports:r}=view;
    const a=C.analysis(view,r.metrics,r.interactions),{m}=a;
    const old=prior?C.analysis(prior,prior.reports?.metrics):null;
    const headline=activity(a);
    const tab=detailTabs.some(([k])=>k===dest.detail)?dest.detail:dest.detail==='steps'?'steps':'approvals';
    const main=el('div','page module co-run '+view.tone);
    main.append(mobileBack('研发总览','#home'));
    const runWhen=m?.started_at?join(shortdate(m.started_at),time(m.started_at)):'';
    const cap=wrap('div','co-kicker',txt(s.infinity?'Infinity':s.workflow_id&&s.workflow_id!=='collab'?s.workflow_id:'Collab'),
      a.partition==='dependencies'?txt('按任务依赖分组'):a.partition==='infinity'?txt('AI 动态规划'):null,txt(runWhen),txt(nround(s.collab?.round)),
      s.demo?tag('合成记录','violet'):null);
    const headingBox=wrap('div','co-title',cap,
      wrap('div','co-title-line',el('h1','module-name',view.name),badge(headline,view.tone)),
      el('p','co-sentence',small(statusCopy(a),104)));
    const elapsed=el('b','num',clock(m?.elapsed_ms));
    const stats=link('co-kpis','查看本次耗时与 Token',navigate(view,'metrics'),
      wrap('span','co-meta',elapsed,txt('总历时')),
      wrap('span','co-meta',el('b','num',m?usage(m.usage,s.demo):'—'),
        txt(s.demo&&m?.usage.total==null?'Token':m?.usage.partial?'Token · 部分上报':'已上报 Token')),
      wrap('span','co-meta',el('b','num',fmt(m?.usage.jobs)),txt(s.demo?'模拟任务':'Agent 调用')),icon('next'));
    main.append(wrap('div','co-header',headingBox,stats));
    const track=rail(a,false,g=>stageSheet(a,g));
    main.append(track);
    if(['human','error','failed'].includes(view.state))main.append(
      button('co-action '+view.tone,null,()=>attentionSheet(view),icon(view.icon),
        txt(view.state==='human'?'查看暂停原因与人工处理说明':s.wait||M.headline(view)[1]),icon('next')));
    else if(s.plan_ready)main.append(note('当前停在双方同步后的检查点，等待继续。'));
    const sections=el('nav','co-tabs');sections.setAttribute('aria-label','运行分析');
    for(const [k,label] of detailTabs){
      const item=link('',null,navigate(view,k),label);
      if(tab===k||tab==='steps'&&k==='work')item.setAttribute('aria-current','page');
      sections.append(item);
    }
    if(s.loops?.length)sections.append(link('co-replay',null,navigate(view,'repair/'+(s.loops.length-1)+'/play'),
      icon('loop'),'返修复盘 '+s.loops.length,icon('next')));
    main.append(sections);
    const panel=el('section','co-pane');
    if(!m) panel.append(warn('时间与用量'));
    if(!a.dispatch&&['approvals','steps'].includes(tab)) panel.append(warn('交接与裁决记录'));
    if(tab==='metrics'&&m)panel.append(meter(a,r.comparisons));
    else if(tab==='quality')panel.append(r.quality?quality(a,r.quality):warn('验证质量'));
    else if(tab==='collab')panel.append(workspace(a));
    else if(tab==='work')panel.append(columns);
    else if(tab==='steps'){
      const group=a.groups[dest.index]||a.groups[0];
      panel.append(phaseDetail(a,group));
    }else if(tab==='approvals')panel.append(approvals(a));
    main.append(panel);
    const footer=wrap('div','run-footer',txt(join(s.archive&&!s.sample?'Fastone 运行快照':s.demo?'合成运行记录':'只读监控',s.run_id,
      s.updated?'最后记录 '+time(s.updated):'')),
      offline?(s.archive&&!s.sample?txt('离线档案不含工程源码和原始日志'):txt('模拟任务不产生网关 Token')):link('inline',null,inspector('overview'),'工程视图',icon('jump')));
    main.append(footer);
    mount(main,view.name,crumbs(view));
    if(!prior&&dest.detail&&innerWidth<740)requestAnimationFrame(()=>{
      if(main.isConnected)sections.scrollIntoView({block:'start'});
    });
    const stop=connectors(track,a,old,false),tick=liveClock(elapsed,a,track);
    return ()=>{stop();tick();};
  }
  function metricLines(stats,demo) {
    const u=stats.usage;
    const lines=[noteRow('累计执行',compact(stats.active))];
    if(stats.parallel>.5)lines.push(noteRow('并行重叠，已扣除',compact(stats.parallel)));
    if(u.jobs) {
      lines.push(noteRow(demo?'模拟任务':'Agent 调用',fmt(u.jobs)),noteRow('Token 合计',usage(u,demo)));
      if(!demo)lines.push(noteRow('输入 / 输出',fmt(u.input)+' / '+fmt(u.output)),noteRow('完整上报',u.reported+' / '+u.jobs));
      if(u.requests!=null)lines.push(noteRow('完成请求 / 已知请求',fmt(u.completed)+' / '+fmt(u.requests)));
    }
    if(stats.incomplete)lines.push(note('部分时间区间缺失，只合计可核对的执行时间。'));
    return lines;
  }
  function receiptLines(stage,key){
    const e={...stage?.evidence},items=[];
    // An earlier integration approval cannot inherit a later regression result.
    if(key==='3.3'){
      return e.build?[line('构建核验',({PASS:'通过',FAIL:'未通过',INFRA_ERROR:'证据异常'})[e.build])]:[];
    }
    if(key&&!['3.4','3.mutation','4'].includes(key))return [];
    const checks=[['build','构建'],['check_lint','RTL lint'],['gate','工具门槛'],['scenarios','必测场景'],['acceptance','最终验收']];
    const actual=checks.filter(([k])=>e[k]).map(([k,label])=>label+' '+({PASS:'通过',FAIL:'未通过',INFRA_ERROR:'执行异常'})[e[k]]);
    if(actual.length)items.push(line('程序核验',actual.join('  ·  ')));
    for(const [k,label] of [['code','代码覆盖率'],['functional','功能覆盖率']]){
      if(!(k in e))continue;
      const target=e['declared_'+k]||[];
      const declared=target.some(v=>v<100)?'。原定 '+target.join('%、')+'%，Infinity 要求 100%':'';
      const value=e[k]==null?'缺少测量证据':e[k]+'%  /  100%'+(e[k]<100?'，还差 '+Number((100-e[k]).toFixed(4))+' 个百分点':'，达到门槛');
      items.push(line(label,value+declared,e[k]===100?'green':'red'));
    }
    if(e.pairs)items.push(line('回归范围',e.pairs+' 个配置与种子组合，覆盖率显示最低值'));
    if(e.mutants)items.push(line('故障检出',e.killed+' / '+e.mutants+' 个变异被检查器检出'));
    if(!key&&stage?.not_started?.length)items.push(line('取消的后续任务',
      stage.not_started.map(M.taskName).join('、')+'。没有派发，不计入执行路径。'));
    return items;
  }
  function stageSheet(a,g) {
    const items=[badge(g.label,g.tone),...(g.reason?[line('选择依据',g.reason)]:[]),el('p','lead-note',g.goal),...receiptLines(g),...metricLines(g,a.view.source.demo),
      groupTitle('执行步骤 · '+g.done+' / '+g.count),...g.items.map(taskRow)];
    if(g.tasks.length)items.push(groupTitle('每次执行'),...g.tasks.map(t=>executionRow(a,t)));
    present(g.name,items,{wide:true});
  }
  function phaseDetail(a,g){
    const tasks=g.tasks.map(t=>executionRow(a,t));
    return wrap('div','co-split',
      wrap('div','co-detail',heading(g.name),g.reason?line('选择依据',g.reason):null,note(g.goal),...receiptLines(g),...metricLines(g,a.view.source.demo),
        groupTitle('阶段步骤'),...g.items.map(taskRow)),
      wrap('div','co-detail',heading('每次执行'),...(tasks.length?tasks:[note('此阶段尚无可核对的执行区间。')])));
  }
  function executionName(a,t){
    const g=a.view.source.infinity&&a.groups[a.locate(t.task,t.attempt,t.started_at)];
    if(!g)return C.title(t.task);
    const n=g.items.find(n=>n.task===t.task&&n.attempt===t.attempt);
    return n?.role==='planner'?'AI 规划 · '+g.name:n?.title||C.title(t.task);
  }
  function executionRow(a,t) {
    return rowButton(t.agent?'person':t.actor==='eda'?'wave':'flow',executionName(a,t),
      join(time(t.started_at,true),nround(t.entry?.round),t.attempt?'尝试 '+t.attempt:'',t.running?'进行中':''),
      ()=>executionSheet(a,t),txt(compact(t.active_ms),'co-amount'),t.running?'blue':'grey');
  }
  function executionSheet(a,t){
    const stats=C.collect([t]),u=stats.usage;
    const items=[crumb([code(t.task),tag(C.role(t.actor),'blue'),txt(join(nround(t.entry?.round),t.attempt?'尝试 '+t.attempt:''),'caption')]),
      line('调度区间',time(t.started_at,true)+' → '+(t.running?'进行中':time(t.finished_at,true))),...metricLines(stats,a.view.source.demo)];
    if(t.agent&&!a.view.source.demo){
      items.push(noteRow('作业计时',compact(t.job_ms)),line('确认的模型',t.model||'未确认'),
        line('计量来源',t.source==='gateway'?u.partial?'网关部分上报，用量为已知下限。':'网关已完整上报。':
          t.source==='cli'?'仅有本地 CLI 数据，未计入网关合计。':'尚无可信的用量记录。'));
      if(t.source==='cli')items.push(noteRow('CLI 输入 / 输出',fmt(t.cli_input)+' / '+fmt(t.cli_output)));
    }
    if(t.entry)items.push(groupTitle('此次派发'),line('任务目标',t.entry.goal),
      rowButton('flow','查看交接和所需材料',t.entry.result||t.entry.id,()=>dispatchSheet(t.entry),null,'blue'));
    present(executionName(a,t),items);
  }
  const actionTitle=issue=>({required:'要求修改',advisory:'改进建议，未阻塞放行',empirical:'需要实测'}[issue.disposition]||'处理意见');
  function issueSheet(issue,review,s) {
    const labels={required:'必修',advisory:'建议',empirical:'需实测'};
    const who=seatName(issue.reviewer);
    const body=[crumb([tag(join(who,issue.severity,labels[issue.disposition]),'amber'),code(nround(review.round))]),
      line('评审意见',issue.problem),line(actionTitle(issue),issue.action)];
    if(issue.requirement_id)body.push(line('关联条款',issue.requirement_id));
    if(issue.scenario_id)body.push(line('场景编号',issue.scenario_id));
    if(issue.check_ids?.length)body.push(line('检查项',issue.check_ids.join('、')));
    if(issue.suggested_side&&issue.suggested_side!=='unknown')body.push(line('建议处理方',M.sideTitle(issue.suggested_side)));
    const match=evidenceLink(s,review,issue);
    if(match)body.push(match);
    present('评审意见',body,{wide:true});
  }
  function evidenceLink(s,review,issue) {
    const audit=C.relatedPoints(s,review,issue);
    if(!audit)return null;
    const passed=audit.points.filter(p=>p.verdict==='PASS').length;
    return rowButton('inspect','查看对应的功能检查',
      join(nround(audit.round)+'独立审查',passed+' / '+audit.points.length+' 通过'),
      ()=>present('关联功能点',[note('按同一条款和共同检查项查找。独立审查与评审意见分别保留原始结论。'),
        points(audit)],{wide:true}),null,passed===audit.points.length?'green':'amber');
  }
  function pointSheet(p) {
    const refs={spec_ref:'需求',design_ref:'设计方案',verification_ref:'验证方案',rtl_ref:'电路',stimulus_ref:'激励',tb_ref:'检查器',evidence_ref:'证据'};
    const parts=[crumb([badge(p.verdict,p.verdict==='PASS'?'green':'red'),code(join(p.id,p.requirement_id))]),
      line('检查行为',p.behavior),line('结论依据',p.reason)];
    if(p.suggestion)parts.push(line('建议',p.suggestion));
    if(p.check_ids?.length)parts.push(line('检查项',p.check_ids.join('、')));
    for(const [key,label] of Object.entries(refs))if(p[key])parts.push(line(label,p[key]));
    present('功能点核查',parts,{wide:true});
  }
  function searchable(label,records,render,source){
    const input=el('input','find');
    input.type='search';input.placeholder='搜索'+label;input.setAttribute('aria-label',input.placeholder);
    const list=el('div','co-search-results'),count=txt('','co-minor');
    const target=wrap('div','co-search',wrap('label','finder',icon('search'),input),count,list);
    let limit=18;
    const prepared=records.map(r=>({r,text:source(r).toLowerCase()}));
    function draw(){
      const key=input.value.trim().toLowerCase();
      const filtered=prepared.filter(r=>r.text.includes(key));
      count.textContent='共 '+filtered.length+' 项';
      list.replaceChildren(...filtered.slice(0,limit).map(x=>render(x.r)));
      if(!filtered.length)list.append(note('没有相符记录。'));
      if(filtered.length>limit)list.append(button('inline co-more',null,()=>{limit+=30;draw();},'再显示 '+Math.min(filtered.length-limit,30)+' 项',icon('down')));
    }
    input.oninput=()=>{limit=18;draw();};
    draw();return target;
  }
  function points(audit){
    const priority=r=>r.verdict==='FAIL'?0:1;
    const records=[...audit.points].sort((a,b)=>priority(a)-priority(b));
    return searchable('功能点、场景、条款或检查项',records,p=>rowButton('inspect',p.behavior,
      join(p.id,p.requirement_id),()=>pointSheet(p),txt(p.verdict,'co-amount'),p.verdict==='PASS'?'green':'red'),JSON.stringify);
  }
  function exchangeContent(msg) {
    const rows=[];
    for(const side of ['design','verification']){
      const reply=msg[side];if(!reply)continue;
      rows.push(line(join(M.sideTitle(side),reply.ready?'已就绪':'待同步'),reply.message||'无附言'));
      for(const item of reply.actions||[])rows.push(line(join(item.issue_id,({fix:'修改',no_change:'无需改动',discuss:'继续讨论'})[item.action]),item.reason));
    }
    for(const reason of msg.blocked||[])rows.push(line('尚未同步',reason));
    return rows;
  }

  function ruling(a,d) {
    const {view:v}=a,s=v.source;
    const parts=[wrap('div','co-ruling-head',el('h3','',join(nround(d.round),d.title)),badge(d.state,d.tone)),
      txt(join(d.task,d.at?time(d.at,true):'时间未收录',d.row?.decision?'调度器裁决':d.ctrl?'流程记录':'任务记录'),'co-minor')];
    if(d.ctrl){
      if(d.ctrl.kind==='human_required')parts.push(line('等待人工确认',d.ctrl.task&&s.wait?s.wait:'调度器已请求人工判断。'));
      if(d.ctrl.kind==='human_resolution'){
        parts.push(line('恢复记录',join(d.ctrl.recorded?'已登记处理意见':'没有人工意见记录',d.ctrl.route,d.ctrl.changed?'输入有更新':'')));
      }
    }
    if(d.row&&s.infinity){
      const g=a.groups[a.locate(d.task,d.row.attempt,d.row.at)];
      if(g){
        parts.push(line('所在阶段',g.name));
        if(d.row.status!=='BLOCKED')parts.push(...receiptLines(g,d.task));
        const n=g.items.find(n=>n.task===d.task&&n.attempt===d.row.attempt);
        if(n?.role==='planner'&&g.reason&&n.status==='DONE')parts.push(line('规划依据',g.reason),line('工作目标',g.goal));
        if(n?.objective)parts.push(line('专项委托',n.objective));
      }
    }
    if(d.row?.status==='WAITING'&&s.wait)parts.push(line('暂停原因',s.wait));
    if(d.review){
      const {review:r}=d;
      const actionText={advance:'已放行',repair:'已退回修订',human:'转人工处理',supplement:'补充证据'};
      const seats=Object.entries(r.reports||{});
      const list=el('div','co-seats');
      for(const [key,rv] of seats){
        const t=a.all.find(t=>t.task===d.task+'.'+key&&t.attempt===rv.attempt&&t.entry?.round===r.round);
        const inner=[el('b','',seatName(key)),wrap('span','co-meta',txt(rv.model||'模型未确认','key'),
          t?txt(join(compact(t.active_ms),t.input!=null?usage(C.collect([t]).usage)+' Token':''),'co-minor'):null),
          badge(rv.verdict,rv.verdict==='PASS'?'green':'red')];
        list.append(t?button('co-seat',null,()=>executionSheet(a,t),...inner,icon('next')):wrap('div','co-seat',...inner));
      }
      parts.push(list);
      if(d.act||r.issues.length)parts.push(el('p','co-narrative',join(actionText[d.act],r.issues.length?r.issues.length+' 条评审意见':'没有遗留意见')));
      for(const [i,issue] of r.issues.entries()){
        const level=({required:'必修',empirical:'需实测',advisory:'建议'})[issue.disposition];
        const b=button('co-issue'+(issue.disposition==='advisory'?' suggestion':''),null,()=>issueSheet(issue,r,s),
          wrap('span','co-issue-meta',txt(join(issue.severity,level,issue.scenario_id,issue.requirement_id)||'评审问题 '+(i+1)),icon('go')),
          txt(small(issue.problem,i===0?172:92)));
        parts.push(b);
        if(i===0&&issue.action)parts.push(line(actionTitle(issue),small(issue.action,136)));
      }
      const later=(s.collab?.reviews||[]).find(x=>x.stage===r.stage&&x.round>r.round);
      if(later&&r.verdict==='FAIL')parts.push(line('下一次评审',nround(later.round)+(later.verdict==='PASS'?'通过。':'仍未通过。')));
      if(r.issues.length===1){
        const link=evidenceLink(s,r,r.issues[0]);if(link)parts.push(link);
      }
    }else if(d.audit){
      const audit=d.audit, bad=audit.points.filter(p=>p.verdict==='FAIL');
      parts.push(line('独立审查',audit.points.length+' 个功能点，'+bad.length+' 项未通过。'));
      if(bad.length)parts.push(line(bad[0].behavior,bad[0].reason));
      parts.push(rowButton('inspect','逐项查看功能点','查找条款、检查器和测试依据',()=>present('独立功能审查',[points(audit)],{wide:true}),null,'blue'));
    }else if(d.exchange)parts.push(...exchangeContent(d.exchange));
    else if(d.row){
      if(d.row.result&&!d.row.batch_id)parts.push(line('执行结论',d.row.result));
      else if(d.row.goal)parts.push(line('核对内容',d.row.goal));
      if(d.row.batch_id){
        const issues=M.issueRecords(s).filter(x=>x.batch===d.row.batch_id);
        for(const x of issues)parts.push(line(join('问题',M.sideTitle(x.suggested_side)),x.root_cause));
      }
    }
    if(d.loop>=0){
      const l=s.loops[d.loop];
      const sent=[...new Set((l.edges||[]).map(pair=>M.author(pair[1])))];
      parts.push(rowButton('loop','查看第 '+(d.loop+1)+' 次返修',join(sent.length?'回到'+sent.join('、'):'',l.closed?'已复评':'尚未结束'),
        ()=>toRepair(d.loop),null,'violet'));
    }
    if(d.row?.status==='WAITING'||d.ctrl?.task)parts.push(rowButton('person','查看人工处理说明','只读查看该次等待记录',()=>attentionSheet(v),null,'amber'));
    if(d.metric)parts.push(rowButton('wait',d.row?.decision?'调度器裁决耗时':'这一步的用时与用量',join(compact(d.metric.active_ms),d.metric.agent?usage(C.collect([d.metric]).usage,s.demo):''),
      ()=>executionSheet(a,d.metric),null,'grey'));
    if(d.row)parts.push(rowButton('flow','交接记录',join(d.row.materials.length+' 份输入',d.row.id),()=>dispatchSheet(d.row),null,'grey'));
    return parts;
  }
  function approvals(a){
    const {view:v,dispatch:log,gates}=a;
    const section=el('div','co-approvals');
    const left=el('div','co-chronology');
    const detail=el('div','co-ruling');
    const choices=['审批节点','所有步骤'];
    const select=wrap('div','co-mode');
    const entries=el('div','co-events');
    const identity=v.source.run_id+'@'+(data?.frames?data.at:'');
    const prior=approvalState.id===identity?approvalState:null;
    let current=prior?.current,mode=prior?.mode||0;
    function render(){
      const rows=[...gates];
      if(mode){
        for(const row of log?.items||[]){
          if(gates.some(d=>d.row===row))continue;
          const info=C.judgment(v.source,row);
          const metric=a.all.find(t=>t.entry===row);
          if(v.source.infinity&&metric)info.title=executionName(a,metric);
          const report=/^3\.(plan|exit)\.(gpt|gemini)$/.test(row.task)?row.result?.split(' ')[0]:null;
          if(report==='FAIL'||report==='PASS')Object.assign(info,{state:report,tone:report==='FAIL'?'red':'green'});
          rows.push({...info,task:row.task,round:row.round,id:row.id+'@'+row.at,row,metric,at:metric?.finished_at||row.at,orderAt:row.at});
        }
        rows.sort((x,y)=>(Date.parse(x.orderAt||x.at)||Infinity)-(Date.parse(y.orderAt||y.at)||Infinity));
      }
      select.replaceChildren(...choices.map((name,index)=>{
        const b=button('co-choice',null,()=>{mode=index;render();},name);
        b.setAttribute('aria-pressed',mode===index);return b;
      }));
      const bad=rows.filter(d=>d.tone==='violet'||d.tone==='red');
      const focus=rows.find(d=>d.id===current)||rows.findLast(d=>d.row?.status==='WAITING')||
        rows.findLast(d=>d.row?.status==='RUNNING')||bad.at(-1)||rows.at(-1);
      function show(d,move=true){
        current=d.id;approvalState={id:identity,current,mode};
        for(const r of entries.children)r.setAttribute('aria-pressed',String(r.dataset.eventId===d.id));
        if(move&&innerWidth<880){
          present(d.title,ruling(a,d),{wide:true});
          return;
        }
        detail.replaceChildren(...ruling(a,d));
        detail.scrollTop=0;
        if(move&&!reduced())detail.animate([{transform:'translateY(7px)',opacity:.5},{transform:'none',opacity:1}],
          {duration:240,easing:'cubic-bezier(.2,.72,.23,1)'});
      }
      entries.replaceChildren();
      for(const [idx,d] of rows.entries()){
        const r=button('co-event '+d.tone,null,()=>show(d),
          wrap('span','co-index',txt(String(idx+1).padStart(2,'0'))),
          wrap('span','co-event-body',el('b','',d.title),txt(join(nround(d.round),d.task),'co-minor')),
          txt(time(mode?d.orderAt||d.at:d.at),'co-time'),
          badge(d.state,d.tone),icon('next'));
        r.dataset.eventId=d.id;entries.append(r);
      }
      if(focus)show(focus,false);
      else {
        entries.append(note('还没有审批记录。'));
        detail.replaceChildren(note('有结论后会在这里列出评审意见和放行依据。'));
      }
    }
    const progress=v.source.collab?.review_status;
    const desc=progress?.limit?'评审轮次 '+progress.round+' / '+progress.limit:
      join('共 '+gates.length+' 条记录',v.source.health?.human_waits?v.source.health.human_waits+' 次转人工':'');
    left.append(wrap('div','co-controls',select,txt(desc,'co-minor')));
    if(log?.unavailable)left.append(note(log.preparing?
      '有任务材料正在准备，已记录的调度时间可在耗时页查看。':
      log.unavailable+' 份任务包暂不可核对，以下保留可确认的记录。'));
    left.append(entries);
    if(!offline)left.append(link('inline deep-link',null,inspector('agents'),'原始交接视图',icon('jump')));
    section.append(left,detail);render();
    return section;
  }
  let approvalState={};

  function meter(a,comparisons){
    const {view:v,m,totals:t}=a,s=v.source,u=m.usage;
    const unknown=t.usage.total!==u.total||t.usage.jobs!==u.jobs||a.unknown.length;
    const outer=el('div','co-meter');
    const rest=m.elapsed_ms!=null&&m.active_ms!=null?Math.max(0,m.elapsed_ms-m.active_ms):null;
    const meta=(k,x)=>wrap('div','co-meta',txt(k),el('b','num',x));
    outer.append(wrap('div','co-measures',
      meta('累计执行',compact(m.active_ms)),meta('等待与调度间隔',compact(rest)),
      meta('输入 Token',fmt(u.input)),meta('输出 Token',fmt(u.output)),
      meta('完整上报',s.demo?'合成后端':u.reported+' / '+u.jobs),
      meta('已完成 / 已知请求',t.usage.requests==null?'—':fmt(t.usage.completed)+' / '+fmt(t.usage.requests))));
    if(unknown)outer.append(note('有任务尚未分配到已知阶段。合计采用原始计量报告。'));
    if(m.timing_incomplete)outer.append(note('部分时间区间缺失，仅合计能核对的部分。'));
    if(s.demo&&u.total==null)outer.append(note('本地示例由测试后端响应，没有实际模型调用。'+(data?.atlas?.flows?.some(r=>r.archive&&!r.sample)?'真实 Token 明细可在「切换示例」下的 Fastone 记录中查看。':'')));
    else if(u.partial)outer.append(wrap('div','co-caveat',icon('alert'),txt('有 '+(u.jobs-u.reported)+' 次调用未完整上报。带 ≥ 的数值仅计已知用量，缺失值用 — 表示。')));
    if(u.cli)outer.append(note(u.cli+' 次调用仅有 CLI 自报用量，可在执行明细中查看，未计入网关合计。'));
    const rows=el('div','co-timing');
    const side=el('div','co-share');
    const head=wrap('div','co-hgroup',el('h2','','执行时间轴'),button('inline co-time-more',null,()=>showAll(!expanded),txt('全部展开'),icon('down')));
    const axis=wrap('div','co-time-row co-axis',txt('阶段 / 步骤'),wrap('div','co-time-axis',
      txt('0'),txt(m.elapsed_ms!=null?clock(m.elapsed_ms/2):'—'),txt(clock(m.elapsed_ms))),txt('执行用时'),txt('Token'));
    rows.append(head,axis);
    let expanded=false;
    const colors=['violet','blue','amber','green'];
    function timeline(name,stats,tone,open,detail=false){
      const rail=el('span','co-meter-track');
      if(m.elapsed_ms>0)for(const t of stats.tasks){
        if(!Number.isFinite(t.active_ms)||!Number.isFinite(t.offset_ms))continue;
        const segment=el('i',tone+(t.running?' running':''));
        segment.style.left=100*ratio(t.offset_ms,m.elapsed_ms)+'%';
        segment.style.width=100*ratio(t.active_ms,m.elapsed_ms)+'%';
        segment.title=join(C.title(t.task),time(t.started_at,true),compact(t.active_ms));
        rail.append(segment);
      }
      const label=wrap('span','co-task-title',icon(detail?'next':'down'),txt(name));
      const b=button('co-time-row co-time-entry '+tone+(detail?' sub':''),null,open,label,rail,
        txt(compact(stats.active)),txt(stats.usage.jobs&&s.demo&&stats.usage.total==null?'—':usage(stats.usage,s.demo)));
      b.title=join(name,compact(stats.active),stats.usage.total==null?'':usage(stats.usage)+' Token');
      return b;
    }
    const toggles=[];
    function showAll(flag){
      expanded=flag;
      head.querySelector('button span').textContent=flag?'全部收起':'全部展开';
      for(const toggle of toggles)toggle(flag);
    }
    for(const g of a.groups){
      const detail=el('div','co-substeps');
      const tone=colors[g.i%colors.length];
      const line=timeline(g.name,g,tone,()=>toggle(detail.hidden));
      function toggle(flag){detail.hidden=!flag;line.setAttribute('aria-expanded',flag);}
      toggle(false);toggles.push(toggle);
      for(const t of g.tasks){
        const count=g.tasks.filter(x=>x.task===t.task).length;
        const name=C.title(t.task)+(count>1&&t.attempt?' · '+t.attempt:'');
        const b=timeline(name,C.collect([t]),tone,()=>executionSheet(a,t),true);
        b.setAttribute('aria-label',join(name,nround(t.entry?.round),time(t.started_at,true),compact(t.active_ms),'查看本次执行'));
        detail.append(b);
      }
      if(!g.tasks.length)detail.append(note('没有本阶段的执行区间。'));
      rows.append(line,detail);
    }
    const handle=button('inline',null,()=>present('时间与计量口径',[
      line('总历时','从调度器启动到本次记录的截止时间，包含等待和交接。'),
      line('阶段执行用时', (a.partition==='dependencies'?'按已知依赖分组':'按本次流程的 '+a.groups.length+' 个阶段')+
        '汇总实际任务。每次尝试单独保留，重叠区间在合计时只算一次。'),
      line('并行重叠',compact(t.parallel)+'。这是把每个任务单独计时后，相比合并区间多出的时间。'),
      line('网关计量','同一作业的多份计量只取一次。Agent 调用是作业数，一个作业可发出多次请求。用量包括已知的输入和输出。'),
      line('完整性','部分上报可能来自请求未全部完成，或输入、输出计数缺失。模型未确认的用量会单列。')]),'统计口径',icon('next'));
    rows.append(wrap('div','co-caption',txt('同一横轴对齐实际起止时间。重叠时间只计一次。'),handle));
    const share=distribution(a);
    side.append(share);
    outer.append(wrap('div','co-meter-grid',rows,side));
    if(comparisons?.items?.length){
      const loops=el('div','co-loopcost');loops.append(heading('返修用量'));
      comparisons.items.forEach((loop,i)=>{
        const label=join('第 '+(i+1)+' 次退回',loop.closed?'已复评':'进行中');
        const values=join(compact(loop.elapsed_ms),loop.usage?.total!=null?usage(loop.usage)+' Token':'',
          loop.incomplete?'部分缺失':'');
        loops.append(rowButton('loop',label,small(loop.reason,110),()=>toRepair(i),txt(values,'co-amount'),'violet'));
      });
      loops.append(note('返修时间与用量已经包含在运行合计中。'));outer.append(loops);
    }else if(v.source.loops?.length&&!comparisons)outer.append(warn('返修计量'));
    if(!offline)outer.append(link('inline deep-link',null,inspector('metrics'),'打开原始用量报告',icon('jump')));
    return outer;
  }
  function distribution(a){
    const {view:v,m}=a,hasToken=m.usage.total>0;
    const mode=el('div','co-mode'),details=el('div','co-breakdown');
    const root=wrap('div','co-distribution',wrap('div','co-hgroup',el('h2','',hasToken?'Token 分布':'任务分布'),mode),details);
    const options=['角色','模型','阶段'];
    function render(index){
      mode.replaceChildren(...options.map((name,i)=>{
        const b=button('co-choice',null,()=>render(i),name);
        b.setAttribute('aria-pressed',i===index);return b;
      }));
      const map=new Map();
      for(const t of a.all.filter(t=>t.agent)){
        const name=index===2?a.groups[a.locate(t.task||t.step,t.attempt,t.started_at)]?.name||'其他':index===1?
          t.model||(v.source.demo?'测试后端':'未确认模型'):C.role(t.actor);
        if(!map.has(name))map.set(name,[]);
        map.get(name).push(t);
      }
      const rows=[...map].map(([name,calls])=>({name,...C.collect(calls)}));
      const total=hasToken?m.usage.total:m.usage.jobs;
      const value=r=>hasToken?r.usage.total||0:r.usage.jobs;
      rows.sort((x,y)=>value(y)-value(x));
      details.replaceChildren();
      for(const [i,r] of rows.entries()){
        const tone=['blue','green','violet','amber','grey'][Math.min(i,4)];
        const label=hasToken?usage(r.usage):r.usage.jobs+' 次';
        const fraction=pct(value(r),total);
        const fill=el('i');fill.style.width=fraction;
        const meter=wrap('span','co-portion',fill);
        const name=txt(r.name,'truncate');name.title=r.name;
        const b=button('co-bucket '+tone,null,()=>present(r.name,[...metricLines(r,v.source.demo),
          groupTitle('调用明细'),...r.tasks.map(t=>executionRow(a,t))],{wide:true}),name,
          txt(label,'co-figure'),txt(hasToken&&r.usage.total==null?'—':fraction,'co-percent'),meter);
        details.append(b);
      }
      if(!rows.length)details.append(note('暂无模型作业。'));
      else details.append(note(hasToken?'占比按已上报 Token 计算。选择条目可看输入、输出和每次调用。':'按已派发的 Agent 任务统计。'));
    }
    render(0);return root;
  }
  function requirementSheet(r){
    const rows=[badge(r.passed?'通过':'未通过',r.passed?'green':'amber'),
      line('条款编号',r.id),line('关联检查',(r.checks||[]).join('、'))];
    if(r.description)rows.push(line('条款内容',r.description));
    for(const ob of r.observations||[])rows.push(noteRow(join(ob.check,ob.config,'种子 '+ob.seed),fmt(ob.count)+' 次'));
    present('需求验证依据',rows);
  }
  function quality(a,q){
    const {source:s}=a.view;
    const left=el('div','co-detail'),right=el('div','co-detail');
    const req=q.requirements,c=q.checks,m=q.review?.mutation;
    const scope=q.scope;
    left.append(heading('验证结果',s.acceptance?badge(s.acceptance==='PASS'?'验收通过':'未通过',s.acceptance==='PASS'?'green':'red'):null));
    if(req)left.append(noteRow('已通过需求 / 总数',fmt(req.passed)+' / '+fmt(req.total)));
    if(c)left.append(noteRow('检查通过 / 已测 / 总数',fmt(c.passed)+' / '+fmt(c.tested)+' / '+fmt(c.total)));
    if(scope)left.append(noteRow('配置 / 种子 / 组合',join(fmt(scope.configs),fmt(scope.seeds),fmt(scope.pairs))));
    if(m)left.append(noteRow('故障检出 / 注入总数',fmt(m.detected)+' / '+fmt(m.total)),
      noteRow('未检出 / 无效 / 执行错误',join(fmt(m.missed?.length),fmt(m.invalid),fmt(m.errors))));
    if(m?.missed?.length)left.append(line('未检出',m.missed.join('、')));
    if(c)for(const [k,n] of [['failed','失败项'],['missing','缺测项'],['gaps','缺口']]){
      const items=c[k];if(items?.length)left.append(line(n,items.map(x=>typeof x==='string'?x:join(x.id||x.check,x.config,x.seed)).join('、')));
    }
    const coverage=q.coverage||[];
    left.append(groupTitle('覆盖率与验收门槛'));
    if(s.infinity)left.append(note('Infinity 按每个配置、种子分别验收。条形图显示实测值和放行门槛。'));
    if(!coverage.length)left.append(note('尚未取得覆盖率结果。'));
    for(const c of coverage){
      const level=el('i'),mark=el('em');
      level.style.width=100*ratio(c.actual,100)+'%';mark.style.left=100*ratio(c.threshold,100)+'%';
      left.append(wrap('div','co-coverage '+(c.passed?'green':'amber'),
        noteRow(join(c.kind==='code'?'代码覆盖':'功能覆盖',c.id,c.config,c.seed!=null?'种子 '+c.seed:'',
          c.declared_threshold!=null?'原定 '+fmt(c.declared_threshold)+'%':''),
          (c.actual==null?'未记录':fmt(c.actual)+'%')+' / '+fmt(c.threshold)+'%'),
        wrap('div','co-portion',level,mark)));
    }
    if(q.requirement_items?.length)left.append(rowButton('spec','逐条查看需求与检查项',q.requirement_items.length+' 个条款',
      ()=>present('需求覆盖',[searchable('条款和检查项',q.requirement_items,r=>rowButton('spec',r.id,
        (r.checks||[]).join('、'),()=>requirementSheet(r),null,r.passed?'green':'amber'),JSON.stringify)],{wide:true}),null,'blue'));
    const checks=s.collab?.assurance||[];
    if(checks.length){
      left.append(groupTitle('工程验证记录'));
      for(const x of checks)left.append(noteRow(join(nround(x.round),x.stage==='mutation'?'故障检出':'场景测试'),x.passed?'通过':x.failures+' 项失败'));
    }
    const audits=s.collab?.audits||[];
    const last=audits.at(-1);
    right.append(heading('独立功能审查',last?badge(nround(last.round),last.verdict==='PASS'?'green':'red'):null));
    if(last)right.append(points(last));
    else right.append(note('当前没有独立功能审查结果。'));
    if(audits.length>1){
      left.append(groupTitle('历次审查'));
      for(const audit of audits)left.append(rowButton('inspect',nround(audit.round),audit.points.length+' 个功能点',
        ()=>present('独立功能审查',[points(audit)],{wide:true}),txt(audit.verdict,'co-amount'),audit.verdict==='PASS'?'green':'red'));
    }
    if(!offline)left.append(link('inline deep-link',null,inspector('quality'),'完整质量与收敛报告',icon('jump')));
    return wrap('div','co-split',left,right);
  }
  function workspace(a){
    const {source:s}=a.view,c=s.collab||{},work=c.workspace||{};
    const left=el('div','co-detail'),right=el('div','co-detail');
    left.append(heading('双方约定'));
    const board=Object.values(work.board||{});
    if(!board.length)left.append(note('尚无白板约定。'));
    for(const item of board)left.append(line(join(item.key,'v'+item.version,(item.confirmed||[]).map(M.sideTitle).join('、')+'确认'),item.text));
    left.append(groupTitle('每轮提交'));
    for(const row of c.messages||[])left.append(rowButton('message',nround(row.round),
      row.blocked?.length?'尚有 '+row.blocked.length+' 项待同步':row.design?.ready&&row.verification?.ready?'双方已确认':'已提交',
      ()=>present('双方提交 · '+nround(row.round),exchangeContent(row),{wide:true}),null,row.blocked?.length?'amber':'green'));
    const events=work.events||[];
    const types={send:'留言',confirm:'确认约定',put:'更新约定',claim:'认领',release:'放弃认领',submit:'提交',verify:'复验',
      reopen:'重新打开',assign:'分配',report:'报告'};
    right.append(heading('协作过程',txt(events.length+' 条记录','co-minor')));
    for(const event of events){
      const summary=join(time(event.at),nround(event.round),M.sideTitle(event.side),types[event.op]||event.op);
      right.append(line(summary,event.text||event.key||event.issue_id||event.batch_id||'已记录'));
    }
    if(!events.length)right.append(note('没有可核对的协作事件。'));
    if(!offline)left.append(link('inline deep-link',null,inspector('collab'),'原始协作空间',icon('jump')));
    return wrap('div','co-split',left,right);
  }
  return {board,run,executionRow,stageSheet,ruling,metricLines,receiptLines,activity};
};
