/* The monitor is a read-only client. Real sessions never fall back to samples. */
(() => {
  'use strict';
  const M=window.ProgressModel, G=window.ProgressGraphics;
  const {icon}=G;
  const $=id=>document.getElementById(id);
  const main=$('content'), sheet=$('panel'), data=window.ProgressExample;
  const search=new URLSearchParams(location.search);
  const osMotion=matchMedia('(prefers-reduced-motion: reduce)');
  let motion, rows=[], active=null, stopMap, player, page, scope=null;
  let timer, pending, revision=0, pageKey='', digest='', lastSelection=null, atlasAt=0;
  let project='', lastScroll=0, backTarget='', failed=false;
  let space, savedCamera, savedCards;
  const projectName=s=>s?.source.project;
  const choice=()=>rows.filter(x=>!x.source.archive&&(!project||projectName(x)===project));
  const offline=!!data;
  const single=()=>rows.length===1;
  const duplicates=new Set();
  const runLabel=m=>duplicates.has(m.name)?m.name+' · '+(m.source.run||m.source.run_id||m.key).slice(-6):m.name;
  const attention=group=>group.filter(M.alert).sort((a,b)=>M.priority.indexOf(a.state)-M.priority.indexOf(b.state));
  let highlightSummary='';
  const panelStack=[];
  const recordings=!!data?.frames;
  const isCollab=s=>s?.flow==='collab'&&!!(s.run_id||s.run)&&!s.fixture&&(!offline||recordings);
  let frame=data?.initial??0;
  function selectFrame(index) {
    if(!recordings||!data.frames[index]||!['map','space'].includes(page))return;
    frame=index;
    Object.assign(data,data.frames[index]);
    sync(true);
  }
  // The archive is only available in an explicitly packaged, local recording.
  // It never contributes to the running module counts.
  async function reports(view,names,signal) {
    const reports={};
    await Promise.all(names.map(async name=>{
      try {
        const r=await read(name,view.key,signal);
        if(M.common(view.source,r)) reports[name]=r;
      } catch { /* Missing detail cannot suppress the live status. */ }
    }));
    return reports;
  }
  async function boardData(group,signal) {
    return Promise.all(group.map(async r=>{
      try{
        const s=await read('status',r.key,signal);
        if(s.run_id!==r.source.run||s.status!==r.source.status||!Array.isArray(s.nodes))return {view:r};
        const view=M.describe({...s,key:r.key,block:s.alias||s.block||r.name,external_score:r.source.external_score});
        return {view,...await reports(view,['metrics'],signal)};
      } catch {return {view:r};}
    }));
  }

  function el(tag,cls,text){
    const node=document.createElement(tag);
    if(cls) node.className=cls;
    if(text!=null) node.textContent=String(text);
    return node;
  }
  function wrap(tag,cls,...kids){
    const node=el(tag,cls);
    node.append(...kids.filter(n=>n!=null));
    return node;
  }
  function button(cls,label,fn,...kids){
    const b=wrap('button',cls,...kids);
    b.type='button';
    if(label) b.setAttribute('aria-label',label);
    b.onclick=fn;
    return b;
  }
  function link(cls,label,href,...kids){
    const a=wrap('a',cls,...kids); a.href=href;
    if(label) a.setAttribute('aria-label',label);
    return a;
  }
  const txt=(text,cls)=>el('span',cls,text);
  const tag=(name,tone='grey',sym)=>wrap('span','tag '+tone,sym?icon(sym):el('i'),name);
  const unique=arr=>[...new Set(arr)];
  const byKey=k=>rows.find(r=>r.key===k);
  const route=k=>'#module/'+encodeURIComponent(k);
  const time=(s,ms=false)=>{
    const d=new Date(s);
    if(!s||!Number.isFinite(d.getTime())) return '—';
    return d.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',second:'2-digit',
      hour12:false,...(ms?{fractionalSecondDigits:3}:{})});
  };
  const duration=ms=>ms==null?'—':ms<1000?Math.round(ms)+' ms':ms<60000?(ms/1000).toFixed(1)+' 秒':
    [Math.floor(ms/3600000),Math.floor(ms/60000)%60,Math.floor(ms/1000)%60].map(v=>String(v).padStart(2,'0')).join(':');
  const code=(s)=>el('code','key',s);
  function motionState(){
    const disabled=motion??osMotion.matches;
    document.documentElement.dataset.motion=disabled?'off':'on';
    space?.motion();
    if(disabled) {
      player?.freeze();
      document.getAnimations().forEach(a=>{if(a.effect?.getTiming().iterations!==Infinity && a.playbackRate) a.finish();});
    }
  }
  motionState();
  osMotion.addEventListener('change',motionState);
  function inspector(hash,key=active?.key) {
    const row=byKey(key);
    const params=new URLSearchParams();
    if(key) params.set('block',key);
    if(row?.source.run) params.set('run',row.source.run);
    return '/inspect'+(params.size?'?'+params:'')+'#'+hash;
  }
  async function read(path,key='',signal) {
    if(offline) {
      const result=path==='atlas'?data.atlas:data.examples[key]?.[path];
      if(!result) throw Error('未收录这份示例资料');
      return result;
    }
    const cancel=new AbortController(), abort=()=>cancel.abort();
    if(signal?.aborted) abort();
    signal?.addEventListener('abort',abort,{once:true});
    const limit=setTimeout(abort,12000);
    try {
      const res=await fetch('/api/'+path+(key?'?block='+encodeURIComponent(key):''),{cache:'no-store',signal:cancel.signal});
      const payload=await res.json();
      if(!res.ok) throw Error(payload?.error || '资料暂时不可用');
      return payload;
    } finally {
      clearTimeout(limit);signal?.removeEventListener('abort',abort);
    }
  }
  function source(text,error=false) {
    const examples=active?active.source.demo:rows.length&&rows.some(r=>r.source.demo);
    const simulated=active||rows.every(r=>r.source.demo)?'模拟记录':'含模拟记录';
    const caption=text || (recordings?active?.source.archive&&!active.source.sample?'Fastone 快照':active?'合成记录':'离线回放':offline?'离线示例':examples?simulated:'自动同步');
    if($('source').textContent!==caption) $('source').textContent=caption;
    $('source').classList.toggle('problem',error);
    $('source').classList.toggle('offline',offline||!!examples||page==='history');
  }
  function warning(message) {
    $('notice').textContent=message||'';
    $('notice').hidden=!message;
  }
  // Preserve the selected module across the project overview, including offline archives.
  let lastModule='';
  function navigation(view,key) {
    const group=choice();
    const remembered=byKey(lastModule);
    const selected=byKey(key)||(remembered?.source.archive?remembered:group.find(m=>m.key===lastModule));
    lastModule=selected?.key||'';
    const target=selected||group[0];
    const suffix=target?'/'+encodeURIComponent(target.key):'';
    const urls={home:'#home',space:'#space'+(selected?suffix:''),cards:'#cards'+suffix,module:target&&route(target.key)};
    for(const tab of $('views').children){
      const name=tab.dataset.view;
      if(name===view)tab.setAttribute('aria-current','page');
      else tab.removeAttribute('aria-current');
      if(urls[name]){
        tab.href=urls[name];
        tab.removeAttribute('aria-disabled');
      }else{
        tab.removeAttribute('href');
        tab.setAttribute('aria-disabled','true');
      }
      if(name==='module'||name==='cards')tab.title=target?tab.textContent+' · '+target.name:'暂无模块';
    }
  }
  function mount(node,title,trail=[]) {
    $('trail').replaceChildren(...trail);
    main.replaceChildren(node);
    document.title=title+' · Auto-Chip';
    source();
    $('search').hidden=single();
    if(page!=='space')navigation(active?'module':'home',active?.key);
  }
  function joinFlows(group,fields) {
    const map=new Map();
    for (const row of group) {
      const key=fields.map(f=>row[f]).join('/');
      if(!map.has(key)) map.set(key,[]);
      map.get(key).push(row);
    }
    return Array.from(map.values());
  }
  // Above ten modules the complete cross-tab is more legible than overlapping
  // splines. Columns are dispositions, rows are stages. No module is dropped.
  function portfolioGrid(items,phases,states) {
    const table=el('table','distribution');
    table.setAttribute('aria-label','各阶段的模块数量，按状态分列');
    const head=wrap('tr','',el('th','','当前阶段'));
    const body=el('tbody');
    const stateList=el('div','small-states');
    const cells=[];
    const peak=Math.max(1,...phases.flatMap(group=>states.map(rows=>group.filter(m=>m.state===rows[0].state).length)));
    const total=wrap('th','',button('status-title',null,()=>listSheet('全部模块',items),'全部模块',txt(items.length,'num')));
    for(const group of states) {
      const f=group[0];
      const show=()=>selectGroup('state',group,f.label);
      head.append(wrap('th','',button('status-title '+f.tone,null,show,txt(f.label),txt(group.length,'num'))));
      stateList.append(button('small-state '+f.tone,null,show,icon(f.icon),f.label,txt(group.length,'num')));
    }
    head.append(total);
    for(const group of phases) {
      const info=M.stages[group[0].phase];
      const show=()=>selectGroup('phase',group,info.name);
      const label=button('matrix-step blue',null,show,G.emblem(group[0].phase,'blue'),txt(info.name),txt(group.length,'num'));
      const tr=wrap('tr','',wrap('th','',label));
      for(const field of states) {
        const state=field[0];
        const subset=group.filter(m=>m.state===state.state);
        const cell=el('td',state.tone);
        cell.dataset.status=state.label;
        if(subset.length){
          const title=info.name+' · '+state.label;
          const bar=el('i','quantity');
          bar.style.setProperty('--amount',subset.length/peak);
          const measure=button('measure',title+'，'+subset.length+' 个模块',()=>selectGroup('cell',subset,title),
            txt(state.label,'mobile-state'),txt(subset.length,'num'),bar);
          cells.push({node:measure,members:subset.map(m=>m.key)});
          cell.append(measure);
        } else {cell.classList.add('zero');cell.append('—');}
        tr.append(cell);
      }
      tr.append(wrap('td','phase-total',button('num',info.name+'，'+group.length+' 个模块',show,group.length)));
      body.append(tr);
    }
    table.append(wrap('thead','',head),body);
    scope={trace(keys){
      for(const {node,members} of cells) if(members.some(k=>keys.has(k))) {
        node.animate([{backgroundColor:'transparent'},{backgroundColor:'#a5caff26',offset:.2},
          {backgroundColor:'transparent'}],{duration:980});
      }
    }};
    return wrap('section','portfolio',stateList,wrap('div','table-scroll',table));
  }
  function overviewChart(items) {
    const host=el('div','scope-map');
    const left=el('div','sector modules'),mid=el('div','sector phases'),right=el('div','sector outcomes');
    const stageGroups=joinFlows(items,['phase']).sort((a,b)=>a[0].phase-b[0].phase);
    const stateGroups=joinFlows(items,['state']).sort((a,b)=>M.priority.indexOf(a[0].state)-M.priority.indexOf(b[0].state));
    if(items.length>10) return portfolioGrid(items,stageGroups,stateGroups);
    const head=(name,n)=>wrap('div','sector-head',name,txt(n,'num'));
    const ports=new Map();
    const portKey=(side,key)=>side+'_'+key;
    const endpoints=[];
    function register(side,node,group) {
      node.members=group.map(i=>i.key);
      node.dataset.port=side;
      node.onpointerenter=e=>{if(e.pointerType!=='touch') focus(node);};
      node.onpointerleave=()=>focus(null);
      node.onfocus=()=>{if(node.matches(':focus-visible')) focus(node);};
      node.onblur=()=>focus(null);
      for (const key of node.members) ports.set(portKey(side,key),node);
      endpoints.push(node);
      return node;
    }
    function focus(node) {
      if(node===lastSelection) return;
      lastSelection=node;
      scope?.highlight(node?new Set(node.members):null,!!node);
    }
    const bucket=(scope,group,caption,kind)=>button('port '+kind,null,()=>selectGroup(scope,group,caption));
    left.append(head('芯片模块',items.length));
    mid.append(head('当前阶段',''));
    right.append(head('运行状态',''));
    const leftList=el('div','port-list'),midList=el('div','port-list'),rightList=el('div','port-list');
    for(const a of items) {
      const label=runLabel(a);
      const node=link('port item',label+'，'+M.stages[a.phase].name+'，'+a.label,route(a.key));
      const heading=txt(a.name,'truncate');
      if(duplicates.has(a.name)) heading.append(txt(label.slice(-6),'duplicate'));
      node.dataset.module=a.key;
      node.title=label+' · '+(a.now.map(n=>M.taskName(M.idOf(n))).join('、')||a.label);
      node.classList.add(a.tone);
      node.append(icon('chip'),heading,txt(M.stages[a.phase].name,'small-stage'),txt(a.label,'small-status'),
        el('i','socket out'),icon('next'));
      leftList.append(register('a',node,[a]));
    }
    for(const group of stageGroups){
      const a=group[0],info=M.stages[a.phase];
      const node=bucket('phase',group,info.name,'stage');
      const ink=group.every(n=>n.tone===a.tone)?a.tone:'blue';
      node.classList.add(ink);
      node.append(el('i','socket in'),G.emblem(a.phase,ink),txt(info.name,'label'),txt(group.length,'mini-count'),el('i','socket out'));
      midList.append(register('b',node,group));
    }
    for(const group of stateGroups) {
      const a=group[0], node=bucket('state',group,a.label,'outcome');
      node.classList.add(a.tone);
      node.append(el('i','socket in'),wrap('span','state-symbol',icon(a.icon)),txt(a.label,'label'),txt(group.length,'state-count'));
      rightList.append(register('c',node,group));
    }
    left.append(leftList);mid.append(midList);right.append(rightList);
    host.append(left,mid,right);
    const entries=[];
    for(const [a,b] of [['a','b'],['b','c']]){
      const pair=new Map();
      for(const item of items){
        const from=ports.get(portKey(a,item.key)),to=ports.get(portKey(b,item.key));
        const tone=item.tone;
        const id=endpoints.indexOf(from)+'-'+endpoints.indexOf(to)+'-'+tone;
        if(!pair.has(id)) pair.set(id,{from,to,members:[],tone,oy:0,dy:0,second:a==='b'});
        pair.get(id).members.push(item.key);
      }
      const edges=Array.from(pair.values());
      for(const node of endpoints){
        for(const [field,off,other] of [['from','oy','to'],['to','dy','from']]) {
          const lines=edges.filter(e=>e[field]===node).sort((a,b)=>endpoints.indexOf(a[other])-endpoints.indexOf(b[other]));
          lines.forEach((e,i)=>e[off]=(i-(lines.length-1)/2)*Math.min(6,20/lines.length));
        }
      }
      for(const e of edges) e.width=5+Math.min(16,Math.log2(e.members.length)*4);
      entries.push(...edges);
    }
    scope=G.connectMap(host,entries);
    stopMap=()=>{scope?.stop();scope=null;lastSelection=null;};
    return host;
  }
  function selectGroup(which,group,caption) {
    if(group.length===1) location.hash=route(group[0].key);
    else listSheet(caption,group,which==='phase'?M.stages[group[0].phase].goal:'');
  }
  function overview(board) {
    if(board) {
      const projects=unique(rows.map(projectName).filter(Boolean));
      stopMap=collab.board(board,frame,projects,project);
      return;
    }
    const group=choice();
    const needs=attention(group);
    const hot=needs[0], passed=group.filter(a=>a.state==='passed').length;
    const body=el('div','page overview');
    const title=el('h1');
    title.append('芯片研发总览');
    const lead=el('div','intro');
    const message=el('div','summary-line');
    if(hot) {
      const action=needs.every(r=>r.state==='human')?'等你确认':'需要关注';
      const n=needs.length;
      const matter=hot.now[0];
      const why=highlightSummary || hot.externalProblem || (matter?M.taskName(M.idOf(matter)):hot.label);
      const top=button('alert-link '+(hot.externalProblem?'amber':hot.tone),null,()=>{if(n===1) location.hash=route(hot.key);else listSheet('需要关注',needs);},
        icon(hot.externalProblem?'alert':hot.icon),txt(n+' 个模块'+action),el('b','sep'),txt(runLabel(hot),'subject'),why?txt(why,'explanation'):null,icon('arrow'));
      message.append(top);
    } else message.append(tag(passed===group.length?'全部模块已通过验收':'暂时没有需要处理的事项','green','check'));
    const intro=wrap('div','intro-copy',title,message);
    const nums=wrap('div','tally',
      counter(group.length,'全部模块'),counter(group.filter(x=>x.state==='active').length,'进行中','blue'),counter(passed,'验收通过','green'));
    lead.append(intro,nums);
    body.append(lead,overviewChart(group));
    const withHistory=group.find(x=>data?.examples[x.key].status?.loops?.length);
    if(withHistory) {
      const example=data?.examples[withHistory.key];
      const title=example?.captions?.at(-1)?.question||'查看退回原因和复评结果';
      const replay=example?.status.loops.length?'/'+(example.status.loops.length-1)+'/play':'';
      body.append(link('highlight',null,route(withHistory.key)+'/repair'+replay,
        wrap('span','feature-icon',icon('loop')),txt('返修复盘','feature-label'),
        txt(withHistory.name,'feature-name'),txt(title,'feature-title'),txt(replay?'回放过程':'查看过程','feature-link'),icon('arrow')));
    } else {
      body.append(wrap('div','legend',txt(group.length>10?'选择数量查看对应模块。条形长度表示模块数量。':'选择模块可查看进度与依据，选择阶段或状态可查看对应的模块。'),
        button('inline',null,()=>listSheet('全部模块',group),'模块目录',icon('arrow'))));
    }
    const projects=unique(rows.map(projectName).filter(Boolean));
    const trail=[projects.length>1?button('project-select',null,projectSheet,project||'全部项目',icon('down')):txt(projects[0]||'工作区','truncate')];
    mount(body,'研发总览',trail);
  }
  function counter(n,label,tone='') {
    return wrap('div','counter '+tone,el('b','num',n),txt(label));
  }
  function crumbs(view,extra) {
    return [link('backlink',null,'#home',icon('back'),'研发总览'),icon('next'),
      extra?link('truncate',view.name,route(view.key),runLabel(view)):txt(runLabel(view),'truncate'),
      ...(extra?[icon('next'),txt(extra)]:[])];
  }
  function mobileBack(title,destination) {
    return link('mobile-back inline',null,destination,icon('back'),title);
  }
  function strip(view,prior) {
    const host=el('section','run-strip');
    const keys=new Map();
    const groups=view.groups.filter(g=>g.items.length);
    const arrows=[];
    let movement=G.reduced()?null:M.movement(prior,view);
    function arrival(line,from,to,tone){
      if(movement && String(movement.from)===from.dataset.stage && String(movement.to)===to.dataset.stage) {
        G.transmit(line,tone,0,movement.returning?990:700);
        movement=null;
      }
    }
    for(const g of groups) {
      const current=g.active.length>0;
      const node=button('milestone '+g.tone+(current?' current':''),g.name+'，'+g.label+'，查看步骤',()=>stageSheet(g),
        wrap('span','tile',G.emblem(g.idx,g.tone),el('span','pin')),
        txt(g.name,'milestone-title'),txt(g.label,'milestone-note'));
      node.dataset.stage=g.idx;
      if(current) node.setAttribute('aria-current','step');
      const last=host.lastElementChild;
      host.append(node);keys.set(g.idx,node);
      if(last) arrows.push({from:last,to:node,tone:g.active.length?g.tone:g.tone==='green'?'green':'grey'});
    }
    const wires=G.svg('svg',{class:'connections','aria-hidden':'true'},host);
    const loops=new Map();
    for(const [idx,round] of (view.source.loops||[]).entries()) for(const [a,b] of round.edges||[]) {
      const from=M.stageOf(a),to=M.stageOf(b);
      if(from>to && keys.has(from) && keys.has(to)) {
        const id=from+'-'+to;
        if(!loops.has(id)) loops.set(id,{from:keys.get(from),to:keys.get(to),rows:new Set()});
        loops.get(id).rows.add(idx);
      }
    }
    for(const loop of loops.values()) {
      loop.btn=button('loop-jump',null,()=>toRepair(Array.from(loop.rows).at(-1)),icon('loop'),
        loop.rows.size+' 次退回',icon('next'));
      host.append(loop.btn);
    }
    function draw(){
      const r=host.getBoundingClientRect();
      if(!r.width||!host.isConnected) return;
      wires.replaceChildren();
      wires.setAttribute('viewBox','0 0 '+r.width+' '+r.height);
      const box=a=>a.querySelector('.tile').getBoundingClientRect();
      const y=box(groups.length?host.firstElementChild:host).top-r.top+(box(host.firstElementChild).height/2);
      for(const e of arrows) {
        const ax=box(e.from).right-r.left+5,bx=box(e.to).left-r.left-5;
        if(bx<=ax) continue;
        const line=G.route(wires,G.path(ax,y,bx,y),e.tone,4);
        arrival(line,e.from,e.to,e.tone);
        const path=G.svg('path',{d:'M'+(bx-5)+' '+(y-4)+'l5 4-5 4',stroke:G.tones[e.tone],fill:'none','stroke-width':1.5},line);
        if(e.tone==='grey') {line.setAttribute('opacity',.3);path.setAttribute('stroke-dasharray','2 2');}
      }
      for(const [i,loop] of Array.from(loops.values()).entries()) {
        const cx=a=>box(a).left-r.left+box(a).width/2;
        const ax=cx(loop.from),bx=cx(loop.to),cy=22+i*33;
        const d='M'+ax+' '+(box(loop.from).top-r.top)+' V'+(cy+18)+'q0-18 -18-18 H'+(bx+18)+'q-18 0 -18 18V'+(box(loop.to).top-r.top);
        const g=G.route(wires,d,'violet',3);
        arrival(g,loop.from,loop.to,'violet');
        const end=box(loop.to).top-r.top;
        G.svg('path',{d:'M'+(bx-4)+' '+(end-6)+'l4 5 4-5',stroke:G.tones.violet,fill:'none','stroke-width':1.6},g);
        loop.btn.style.left=(ax+bx)/2+'px';
        loop.btn.style.top=cy+'px';
        loop.btn.onpointerenter=()=>G.transmit(g,'violet');
      }
    }
    host.style.setProperty('--loops',loops.size);
    const observer=new ResizeObserver(draw);
    observer.observe(host);
    stopMap=()=>observer.disconnect();
    return host;
  }
  function rowButton(symbol,label,sub,onClick,extra=null,tone='grey') {
    const node=button('line-item '+tone,null,onClick,wrap('span','list-icon',icon(symbol)),
      wrap('span','line-copy',el('b','',label),sub?txt(sub,'line-note'):null),extra,icon('next'));
    return node;
  }
  function heading(title,action=null) {return wrap('div','section-title',el('h2','',title),action);}
  function fileCategory(f) {
    if(f.delivery||f.node==='4') return '验收交付';
    if(f.path?.startsWith('engineering/design')) return '电路设计';
    if(f.path?.startsWith('engineering/verification')) return '验证测试';
    return M.taskName(f.node);
  }
  function showModule(view,prior,dest) {
    const s=view.source, [headingText,description]=M.headline(view);
    const root=el('div','page module '+view.tone);
    root.append(mobileBack('研发总览','#home'));
    const headingBox=wrap('div','intro-copy',
      wrap('div','kicker',txt(view.name,'module-name'),headingText===view.label?null:tag(view.label,view.tone,view.icon)),
      el('h1','',headingText),el('p','explain',description));
    const nums=wrap('div','tally',view.total?counter(view.done+' / '+view.total,'完成步骤'):null,
      s.loops.length?counter(s.loops.length,'退回次数','violet'):null);
    root.append(wrap('div','intro',headingBox,nums));
    const focus=view.now.length?view.now[0]:null;
    if(view.groups.length&&!isCollab(s)) root.append(strip(view,prior));
    const columns=el('div','run-columns'),left=el('section'),right=el('section');
    const issues=M.issueRecords(s);
    if(view.state==='human') {
      left.append(heading('需要确认的事'));
      const reason=s.wait||s.collab?.workspace?.blocked?.[0];
      left.append(rowButton('person',s.spec_wait?'确认设计要求':'检查暂停原因',s.demoSummary||focus?.progress?.summary||reason||'打开检查点记录',
        ()=>attentionSheet(view),null,'amber'));
    } else if(view.state==='failed'||view.state==='error'){
      left.append(heading('需要关注'));
      left.append(rowButton('error',headingText,focus?.progress?.summary||'从报告或当前作业检查失败原因',()=>attentionSheet(view),null,'red'));
    } else if(view.now.length) {
      left.append(heading('当前任务'));
      for(const n of view.now.slice(0,3)) left.append(taskRow(n));
      if(view.now.length>3) left.append(button('inline all-tasks',null,allTasks,'全部 '+view.now.length+' 项任务',icon('arrow')));
    } else if(s.loops.length) {
      left.append(heading('返修记录',button('inline',null,()=>toRepair(0,true),icon('play'),'回放过程')));
      for(const [i,loop] of s.loops.entries()) {
        const found=issues.filter(r=>r.loop===i);
        const count=found.length;
        const result=found.filter(r=>r.entry?.status==='verified').length;
        const label=loopTitle(i,loop,found);
        const outcome=count?count+' 项问题'+(result?' · '+result+' 项已复验':''):loop.closed?'已复评':'等待复评';
        left.append(rowButton('loop',label,'第 '+(i+1)+' 次退回  ·  '+outcome,()=>toRepair(i),null,'violet'));
      }
    } else {
      left.append(heading('本次运行'));
      left.append(rowButton('layers',s.plan_ready?'本阶段已就绪':view.label,
        s.run_id?'最后记录于 '+time(s.updated):'尚未生成首次运行记录',allTasks,null,view.tone));
    }
    if(view.now.length && s.loops.length) left.append(rowButton('loop','已发生 '+s.loops.length+' 次退回',
      '查看返修原因和后续结果',()=>toRepair(s.loops.length-1),null,'violet'));
    const fileCount=s.files.length;
    right.append(heading('运行依据'));
    if(!offline&&s.hierarchy){
      const units=s.hierarchy.units;
      const passed=units.filter(u=>u.status==='COMPLETE'&&u.verdict==='PASS').length;
      right.append(rowButton('layers','子模块进度',units.length?passed+' / '+units.length+' 已验收 · 查看分工、工作流和回派':'等待拆分方案',
        ()=>{location.href=inspector('collab/units',view.key);},null,'blue'));
    }
    if(s.external_score){
      const x=s.external_score;
      right.append(rowButton('inspect',M.externalLabel(x),'独立测评 · 第 '+x.case+' 题 · '+x.score+' / 100',
        ()=>present('独立外测',[tag(M.externalLabel(x),view.externalProblem?'amber':'green'),
          line('独立测评',x.score+' / 100 · 第 '+x.case+' 题'),line('评分器版本',x.grader),
          note('这份外测与本次批准版本匹配。内部验收和独立外测各自保留结论。'),
          !offline?link('inline deep-link',null,inspector('quality'),'查看质量报告',icon('jump')):null]),
        null,view.externalProblem?'amber':'green'));
    }
    if (view.state==='passed'||view.state==='failed') {
      const report=s.files.find(f=>f.node==='4'&&f.kind==='report');
      if (report) right.append(rowButton('inspect','验收报告',report.name,()=>fileSheet(report),null,view.tone));
    }
    right.append(rowButton('flow','执行步骤',view.done+' 个已完成，共 '+view.total+' 个计入进度',allTasks,null,'blue'));
    if(fileCount) right.append(rowButton('directory','文件与报告','当前公开的 '+fileCount+' 份文件',fileList,null,'blue'));
    if(!s.fixture&&!isCollab(s)) right.append(rowButton('wait','时间与用量','查看耗时、调用次数和已记录用量',metricsSheet,null,'grey'));
    columns.append(left,right);root.append(columns);
    if(isCollab(s)) {
      stopMap=collab.run(view,prior,dest,columns);
      return;
    }
    const footer=wrap('div','run-footer',
      txt([s.fixture?'示例场景':s.demo?'合成运行记录':'只读监控',s.run_id, s.updated?'记录时间 '+time(s.updated):null].filter(Boolean).join('  ·  ')),
      offline?null:link('inline',null,inspector('overview'),'工程视图',icon('jump')));
    root.append(footer);
    mount(root,view.name,crumbs(view));
  }
  function loopTitle(i,loop,issues){
    const sample=data?.examples[active.key]?.captions?.[i];
    if(sample) return sample.title;
    if(issues.length===1) return issues[0].point?.behavior || issues[0].root_cause || '查看问题';
    const name={manual:'人工退回',recheck:'再次复核',repair:'修复问题',revise:'修改方案',supplement:'补充证据',seeds:'追加测试'}[loop.kind]||'重新检查';
    const to=unique(loop.edges.map(pair=>M.author(pair[1]))).join('、');
    return to?name+' · '+to:name;
  }
  function toRepair(i,play=false){
    location.hash=route(active.key)+'/repair/'+i+(play?'/play':'');
  }
  // Routing is separate from live polling. A historical view holds one coherent
  // snapshot; opening an evidence sheet cannot silently move it to a later run.
  function readRoute() {
    const hash=location.hash.slice(1);
    const [section,raw,detail,ordinal,play]=hash.split('/');
    if(section==='space'||section==='cards'||(!section&&!search.size&&(!offline||recordings))){
      let focus='';
      try{focus=decodeURIComponent(raw||'');}catch{/* Unrecognised bookmarks show all modules. */}
      const cards=section==='cards'||(!section&&data?.initialLens==='cards');
      return {key:null,space:true,cards,focus,detail};
    }
    if(section==='module' && raw) {
      let key;
      try {key=decodeURIComponent(raw);} catch {key='';}
      return {key,detail,index:/^\d+$/.test(ordinal)?Number(ordinal):null,play:play==='play'};
    }
    if(!offline && (section && section!=='home' || !section && search.has('replay'))) {
      location.replace('/inspect'+location.search+location.hash);return null;
    }
    const key=section==='home'?null:search.has('block')?search.get('block'):single()?rows[0].key:null;
    return {key};
  }
  function teardown() {
    if(space){
      if(space.cards)savedCards=space.snapshot();
      else savedCamera=space.snapshot();
      space.stop();space=null;
      document.documentElement.classList.remove('in-space');
    }
    stopMap?.();player?.stop();player=stopMap=undefined;
    scope=null;
  }
  function nextPoll(delay) {
    clearTimeout(timer);
    if(!offline && !document.hidden && page!=='history') timer=setTimeout(sync,delay);
  }
  function transition(fn,key) {
    if(!document.startViewTransition || G.reduced() || !pageKey || !key || failed) {fn();return;}
    const find=()=>[...main.querySelectorAll('[data-module]')].find(e=>e.dataset.module===key)?.querySelector('.truncate')||
      main.querySelector('.module-name');
    const el=find();if(el) el.style.viewTransitionName='selected-module';
    const move=document.startViewTransition(()=>{
      fn();const item=find(); if(item) item.style.viewTransitionName='selected-module';
    });
    const clear=()=>{const item=find();if(item) item.style.viewTransitionName='';};
    move.finished.then(clear,clear);
    return move.updateCallbackDone;
  }
  async function sync(force=false) {
    if(document.hidden&&!force) return;
    clearTimeout(timer);
    pending?.abort();
    const ctrl=pending=new AbortController();
    const id=++revision;
    let interval=3000;
    const moved=location.href!==pageKey;
    const earlier=rows;
    if(moved) {
      closeMenu();closeAll();
      if(page==='map') lastScroll=window.scrollY;
      if(active) backTarget=active.key;
    }
    try {
      let dest=readRoute();
      if(!dest) return;
      const pinned=moved&&page==='history'&&active?.key===dest.key&&dest.detail==='repair';
      const current=byKey(dest.key);
      const refreshUnits=current?.source.flow==='hierarchical'&&performance.now()-atlasAt>=3000;
      if(!pinned&&(!rows.length||dest.key===null||force||failed||refreshUnits)) {
        const atlas=await read('atlas','',ctrl.signal);
        if(id!==revision) return;
        atlasAt=performance.now();
        if(!atlas.flows?.length) throw Error('尚未登记任何模块');
        rows=atlas.flows.map(M.describe);
        duplicates.clear();
        const seen=new Set();
        for(const row of rows) {
          if(seen.has(row.name)) duplicates.add(row.name);
          seen.add(row.name);
        }
        if(project&&!choice().length) project='';
        dest=readRoute();
      }
      if(!dest || id!==revision) return;
      if(dest.space){
        const focus=byKey(dest.focus);
        const series=focus?.source.archive?[focus]:choice();
        const selected=dest.cards?dest.focus||space?.selection():space?.cards?dest.focus:space?.selection()||dest.focus;
        const picked=series.find(r=>r.key===selected)||series[0];
        const priority=dest.cards?(picked?[picked]:[]):series.length<=6?series:series.filter(v=>v.key===selected);
        const opened=sheet.open?active:null;
        if(!space||!!space.cards!==dest.cards){
          teardown();page='space';active=null;
          document.documentElement.classList.add('in-space');
          if(dest.cards){
            space=window.ProgressCards(spaceUI,savedCards);
            savedCards=null;
          }else{
            space=window.ProgressSpace(spaceUI,savedCamera);
            savedCamera=null;
          }
        }
        const config={rows,series,frame,focus:dest.cards?picked?.key:dest.focus,detail:dest.detail,project,moved,url:location.href};
        if(!offline&&moved&&!dest.cards)space.update(config);
        // Never combine a new run's graph and an old run's decisions. The
        // read-only atlas remains usable when an optional report is late.
        const bundles=await Promise.all(priority.map(async flow=>{
          try{
            const s=await read('status',flow.key,ctrl.signal);
            if(!s.run_id||s.run_id!==flow.source.run||!Array.isArray(s.nodes))return;
            if(s.epoch!=null&&flow.source.epoch!=null&&s.epoch!==flow.source.epoch)return;
            const view=M.describe({...s,key:flow.key,block:s.alias||s.block||flow.name,
              missing_units:flow.source.missing_units,external_score:flow.source.external_score});
            const cached=space?.cached(flow.key);
            const same=!force&&s.updated&&cached?.source.run_id===s.run_id&&s.epoch===cached.source.epoch&&s.updated===cached.source.updated;
            if(same&&cached.reports?.interactions&&cached.reports?.metrics&&
                (s.status!=='RUNNING'||performance.now()-cached.meterRead<3000))return cached;
            view.reports=await reports(view,same&&cached.reports?.interactions?['metrics']:['metrics','interactions'],ctrl.signal);
            if(same&&cached.reports?.interactions)view.reports.interactions=cached.reports.interactions;
            view.meterRead=performance.now();
            return view;
          }catch{return null;}
        }));
        if(ctrl.signal.aborted||id!==revision)return;
        if(opened&&sheet.open){
          const change=sheet.querySelector('.sheet-change');
          const now=bundles.find(v=>v?.key===opened.key);
          if(change&&(!now||now.source.updated!==opened.source.updated||now.source.run_id!==opened.source.run_id||
            now.source.epoch!==opened.source.epoch))change.hidden=false;
        }
        space.update(config,bundles.filter(Boolean));
        interval=series.some(r=>r.source.status==='RUNNING')?1200:3500;
        failed=false;pageKey=location.href;digest='';
        warning(dest.focus&&!focus?'找不到该模块。当前展示全部已登记的模块。':'');
        return;
      }
      let next, board, headlineKey='', signature;
      const record=byKey(dest.key);
      if(dest.key!==null && !record) throw Error('找不到登记的模块，请返回总览重新选择。');
      if(pinned) {
        next=active;
        signature=digest;
      } else if(record) {
        if(record.source.status==='UNAVAILABLE') throw Error('模块记录暂时不可用，请检查数据源。');
        const status=await read('status',record.key,ctrl.signal);
        if(id!==revision) return;
        if(!Array.isArray(status.nodes)) throw Error('运行记录格式不完整');
        if(!force && status.status==='COMPLETE' &&
          (record.source.status!=='COMPLETE'||status.run_id!==record.source.run)) return sync(true);
        if(!status.run_id && record.source.run) throw Error('本次运行的检查点不再可用。');
        next=M.describe({...status,key:record.key,block:status.alias||status.block||record.name,
          missing_units:record.source.missing_units,external_score:status.run_id===record.source.run?record.source.external_score:null});
        if(!next.tasks.length) throw Error('尚无可展示的工作步骤。');
        signature=JSON.stringify(next.source);
        if(status.status==='RUNNING') interval=1000;
        if(dest.detail==='repair') {
          if(!status.loops.length) throw Error('本次运行没有可回放的退回记录，请返回模块查看当前进度。');
          const report=await read('comparisons',record.key,ctrl.signal);
          if(id!==revision) return;
          if(!M.common(status,report)) throw Error('返修记录正在更新，请稍后重试。');
          if(!report.items?.length) throw Error('没有可核对的退回记录，请返回模块查看当前进度。');
          next.comparisons=report.items;
          if(isCollab(status)) {
            const {interactions}=await reports(next,['interactions'],ctrl.signal);
            next.comparisons=report.items.map(item=>{
              if(!item.batch_id||!interactions)return item;
              const entry=interactions.items.find(x=>!x.prior_baseline&&x.batch_id===item.batch_id&&['3.plan','3.exit'].includes(x.task));
              const decision=entry&&status.collab?.reviews?.find(x=>'3.'+x.stage===entry.task&&x.round===entry.round);
              return decision?{...item,reviewDecision:decision}:item;
            });
          }
        } else if(isCollab(status)) {
          const names=['metrics','interactions'];
          if(dest.detail==='quality')names.push('quality');
          if(dest.detail==='metrics')names.push('comparisons');
          const unchanged=!force&&!moved&&!failed&&active?.reports&&signature===JSON.stringify(active.source);
          if(unchanged&&names.every(n=>active.reports[n])) {
            if(status.status!=='RUNNING'||performance.now()-active.meterRead<3000)return;
            const update=await reports(next,['metrics'],ctrl.signal);
            if(id!==revision)return;
            active.meterRead=performance.now();
            if(!update.metrics||JSON.stringify(update.metrics.usage)===JSON.stringify(active.reports.metrics.usage))return;
            next.reports={...active.reports,...update};
          } else next.reports=await reports(next,names,ctrl.signal);
          next.meterRead=performance.now();
          signature+=JSON.stringify([Object.keys(next.reports).sort(),next.reports.metrics?.usage]);
        }
      } else {
        const group=choice();
        const compact=group.length&&group.length<=4&&group.every(r=>isCollab(r.source));
        if(compact)board=await boardData(recordings?rows:group,ctrl.signal);
        const needs=attention(group);
        const hot=needs[0];
        if(!board&&hot?.state==='human') {
          try {
            const s=await read('status',hot.key,ctrl.signal);
            if(s.run_id===hot.source.run && s.status===hot.source.status) {
              const reason=s.demoSummary||s.wait||s.collab?.workspace?.blocked?.[0];
              if(reason) headlineKey=reason.split(/[。\n]/u)[0].slice(0,110);
            }
          } catch { /* The portfolio can still be inspected when one source is missing. */ }
        }
        signature=JSON.stringify([project,rows.map(r=>[r.key,r.name,r.state,r.phase,r.source.run,r.source.project,
          r.source.demo,r.externalProblem,r.now.map(M.idOf)]),headlineKey,frame,
          board?.map(v=>[v.view.source.updated,v.metrics?.usage])]);
      }
      if(id!==revision) return;
      const runChanged=next&&search.get('run')&&!location.hash&&search.get('run')!==next.source.run_id;
      source();warning(runChanged?'运行编号已变化，当前显示最新一次运行。':'');
      if(!moved&&!force&&signature===digest&&!failed) return;
      const wasFailed=failed;
      failed=false;
      const prior=active;
      const savedFocus=document.activeElement?.dataset.module;
      if(sheet.open && prior && (!next||next.source.run_id!==prior.source.run_id)) closeAll();
      const update=()=>{
        if(id!==revision) return;
        teardown();
        active=next;
        digest=signature;
        pageKey=location.href;
        highlightSummary=headlineKey;
        if(!next) {
          page='map';overview(board);
          if(!moved&&!force&&!sheet.open&&!G.reduced()&&!wasFailed) {
            const last=new Map(earlier.map(m=>[m.key,m]));
            const movedKeys=choice().filter(m=>{
              const old=last.get(m.key);
              return old?.source.run&&old.source.run===m.source.run&&(old.phase!==m.phase||old.state!==m.state);
            });
            if(movedKeys.length) {
              $('speech').textContent=movedKeys.length+' 个模块更新了阶段或状态';
              scope?.trace(new Set(movedKeys.map(m=>m.key)));
            }
          }
        } else if(dest.detail==='repair'&&next.comparisons?.length) {
          page='history';
          player=window.ProgressReview(next,dest,{el,wrap,txt,button,link,tag,icon,code,present,line,note,
            groupTitle,rowButton,read,time,duration,crumbs,mobileBack,mount,route,inspector,offline,toRepair,loopTitle});
          source(recordings?active.source.archive&&!active.source.sample?'Fastone 快照':'合成记录':offline?'离线示例':active.source.demo?'模拟回放':'历史记录');
        } else {
          page='run';showModule(next,moved||wasFailed||sheet.open?null:prior,dest);
          if(prior?.key===next.key&&prior.source.run_id!==next.source.run_id)
            warning('运行编号已变化，当前显示最新一次运行。');
          if(!moved&&!wasFailed&&!sheet.open&&prior?.source.run_id===next.source.run_id) markChange(prior,next);
        }
        if(moved||wasFailed){
          window.scrollTo({top:page==='map'?lastScroll:0,behavior:'instant'});
          const returned=page==='map'&&[...main.querySelectorAll('[data-module]')].find(n=>n.dataset.module===backTarget);
          (returned||main).focus({preventScroll:true});
        } else if(savedFocus) {
          [...main.querySelectorAll('[data-module]')].find(n=>n.dataset.module===savedFocus)?.focus({preventScroll:true});
        }
        if(sheet.open && prior && next && prior.source.updated!==next.source.updated) {
          const change=sheet.querySelector('.sheet-change');
          if(change) change.hidden=false;
        }
      };
      if(moved && !wasFailed) await transition(update,next?.key||prior?.key);
      else update();
    } catch(err) {
      if(ctrl.signal.aborted||id!==revision) return;
      failed=true;interval=3000;
      source('数据未同步',true);
      if(moved||!main.querySelector('.page,.cr-shell')||page==='history') {
        teardown();active=null;page='error';
        const message=err?.message=== 'Failed to fetch'?'无法连接到监控服务。':err?.message||'无法读取进度。';
        const box=wrap('section','page unavailable',icon('offline'),el('h1','','暂时无法显示进度'),
          el('p','explain',message),wrap('div','actions',button('primary',null,()=>sync(true),'重试',icon('loop')),
            link('inline',null,'#home','返回总览',icon('arrow'))));
        mount(box,'无法读取进度',[txt('数据未同步')]);
        source('数据未同步',true);
      } else warning('连接中断，以下是上次同步的记录。3 秒后自动重试。');
    } finally {
      if(id===revision) nextPoll(interval);
    }
  }
  function markChange(before,after) {
    const old=before.now.map(M.idOf),now=after.now.map(M.idOf);
    if(old.join()===now.join() && before.state===after.state) return;
    $('speech').textContent=after.name+'，'+M.headline(after)[0];
    if(G.reduced()) return;
    const arrived=after.state==='passed'?4:after.phase;
    const node=main.querySelector('[data-stage="'+arrived+'"] .tile');
    const movement=M.movement(before,after);
    if(node) node.animate([{transform:'scale(.92)',opacity:.69},{transform:'scale(1.07)',offset:.55},{transform:'scale(1)',opacity:1}],
      {duration:480,delay:movement?(movement.returning?700:440):0,easing:'cubic-bezier(.21,.7,.22,1)'});
  }
  // Evidence navigation keeps a real stack, including scroll position and focus.
  function present(title,children,options={}) {
    player?.pause();
    space?.pause();
    const last=panelStack.at(-1);
    if(last) {last.y=sheet.scrollTop;last.focus=document.activeElement;}
    const close=button('quiet icon','关闭详情',closeAll,icon('close'));
    const back=last?button('quiet icon','返回上一层',popSheet,icon('back')):null;
    const h=el('h2','',title);h.id='panel-title';
    const body=wrap('div','sheet-body',...children);
    const change=el('p','sheet-change','有新记录。这里保留打开时的内容，关闭后可查看最新进度。');
    change.hidden=true;
    const page=wrap('section','sheet-page',
      wrap('div','sheet-head',back,h,close),change,body);
    panelStack.push({page,wide:!!options.wide,y:0});
    const wasOpen=sheet.open;
    sheet.classList.toggle('wide',!!options.wide);
    sheet.replaceChildren(page);
    if(!wasOpen) {
      sheet.showModal();
      document.documentElement.classList.add('overlay');
    } else if(!G.reduced()) body.animate([{opacity:.2,transform:'translateX(26px)'},{opacity:1,transform:'none'}],{duration:310,easing:'cubic-bezier(.18,.76,.23,1)'});
    sheet.scrollTop=0;
    (options.focus||close).focus({preventScroll:true});
    return body;
  }
  function closeAll(){
    if(sheet.open) sheet.close();
    panelStack.forEach(entry=>entry.dispose?.());
    panelStack.length=0;
    document.documentElement.classList.remove('overlay');
  }
  function popSheet(){
    panelStack.pop()?.dispose?.();
    const old=panelStack.at(-1);
    if(!old) return closeAll();
    sheet.replaceChildren(old.page);
    sheet.classList.toggle('wide',old.wide);
    sheet.scrollTop=old.y;
    old.focus?.focus({preventScroll:true});
  }
  sheet.addEventListener('cancel',e=>{e.preventDefault();popSheet()});
  sheet.addEventListener('click',e=>{
    if(e.target===sheet && e.clientX<sheet.getBoundingClientRect().left) closeAll();
  });
  function line(label,text,tone) {
    return wrap('div','fact '+(tone||''),txt(label,'caption'),el('p','fact-text',text||'—'));
  }
  const note=text=>el('p','note',text);
  const groupTitle=title=>el('h3','divider',title);
  function listSheet(title,items=rows,intro='') {
    const input=el('input','find');
    input.type='search';input.autocomplete='off';
    input.placeholder='查找模块、阶段、运行编号';
    input.setAttribute('aria-label','查找模块、阶段、运行编号');
    const result=el('div','hits');
    const hint=note('');
    hint.setAttribute('role','status');
    const sorted=[...items].sort((a,b)=>M.priority.indexOf(a.state)-M.priority.indexOf(b.state));
    let size=50;
    function list() {
      const q=input.value.toLowerCase().trim().split(/\s+/u);
      const matches=sorted.filter(m=>{
        const text=[m.name,m.source.run,projectName(m),m.source.key,m.label,M.stages[m.phase].name,
          ...m.now.map(n=>M.taskName(M.idOf(n)))].join(' ').toLowerCase();
        return q.every(k=>text.includes(k));
      });
      hint.textContent=matches.length?'共 '+matches.length+' 个模块':'没有匹配的模块';
      result.replaceChildren();
      for(const m of matches.slice(0,size)) {
        const sub=unique([projectName(m),M.stages[m.phase].name,duplicates.has(m.name)?m.source.run:'',m.externalProblem]).filter(Boolean).join(' · ');
        result.append(rowButton('chip',m.name,sub,()=>{
          closeAll();location.hash=route(m.key);
        },tag(m.label,m.tone),m.tone));
      }
      if(matches.length>size) result.append(button('inline show-more',null,()=>{size+=50;list();},'显示更多',icon('down')));
    }
    input.oninput=()=>{size=50;list();};
    input.onkeydown=e=>{
      if(e.key==='Enter'&&!e.isComposing){
        e.preventDefault();
        result.querySelector('.line-item')?.click();
      }
    };
    list();
    present(title,[intro?note(intro):null,wrap('label','finder',icon('search'),input),hint,result],{focus:input});
  }
  function projectSheet() {
    const projects=['',...unique(rows.map(projectName).filter(Boolean))];
    present('选择项目',projects.map(p=>rowButton('layers',p||'全部项目',null,()=>{
      closeAll();project=p;sync(true);
    },p===project?icon('check'):null)));
  }
  function attentionSheet(view) {
    const s=view.source;
    const report=s.files.find(f=>f.name==='人工介入说明.md'||f.name==='Block验收报告.md');
    const stopped=s.collab?.review_status;
    const items=[tag(view.label,view.tone,view.icon)];
    if(s.wait) items.push(line('检查点记录',s.wait));
    if(stopped?.stop_id) items.push(line('评审轮次',stopped.round+' / '+stopped.limit+' 轮。自动重试已停止。'));
    if(s.spec_wait) items.push(line('下一步','请在项目中确认需求并更新相应约定，再由负责人恢复运行。本页只读。'));
    else if(view.state==='error') items.push(line('下一步','请核对失败步骤与环境记录，再决定是否重试。'));
    if(report) items.push(fileRow(report));
    if(view.now.length) items.push(groupTitle('涉及的任务'),...view.now.map(taskRow));
    if(!offline) items.push(link('inline deep-link',null,inspector('overview'),'查看工程记录',icon('jump')));
    present('需要处理的事项',items);
  }
  function taskRow(n) {
    const tone=M.finished(n)?'green':n.status==='RUNNING'?'blue':n.status==='WAITING'?'amber':
      ['BLOCKED','FAIL','INFRA_ERROR'].includes(n.status)?'red':'grey';
    const key=M.idOf(n);
    return rowButton(M.stages[M.stageOf(n)].icon,n.occurrence&&n.title||M.taskName(key),n.progress?.summary||n.objective||n.title||key,()=>taskSheet(n),
      tag(M.stepState(n),tone),tone);
  }
  function allTasks(){
    const items=[note('按当前检查点统计，已完成和已复用的步骤计入进度，已跳过的步骤不计。')];
    const groups=isCollab(active.source)?window.CollabModel.analysis(active).groups:active.groups;
    for(const s of groups) items.push(groupTitle(s.name+' · '+s.done+' / '+s.count),...s.items.map(taskRow));
    present('执行步骤',items);
  }
  function stageSheet(g) {
    present(g.name,[tag(g.label,g.tone),el('p','lead-note',g.goal),groupTitle('执行步骤 · '+g.done+' / '+g.count),...g.items.map(taskRow)]);
  }
  async function loadDetails(section,name,view,render){
    try {
      const report=await read(name,view.key);
      if(!M.common(view.source,report)) throw Error('这份记录已经更新，请重新打开查看。');
      section.replaceChildren(...render(report));
    } catch (err) {
      section.replaceChildren(note(err.message),button('inline',null,()=>loadDetails(section,name,view,render),'重试',icon('loop')));
    }
  }
  function taskSheet(n) {
    const details=el('div','more-data');
    const view=active,key=M.idOf(n);
    const files=n.occurrence&&!n.latest?[]:view.source.files.filter(f=>f.node===key);
    const tone=n.occurrence?window.SpaceModel.tone(n.status):view.tone;
    const items=[wrap('div','line-tags',tag(M.stepState(n),tone),code('步骤 '+(n.occurrence?n.id:key)))];
    if(n.progress?.summary||n.title)items.push(line('当前记录',n.progress?.summary||n.title));
    if(n.occurrence&&view.source.infinity){
      const stage=view.source.infinity.stages.find(g=>g.tasks.includes(n.id));
      if(stage){
        items.push(line('所在阶段',stage.name));
        if(n.role==='planner'&&n.status==='DONE')items.push(line('规划依据',stage.reason),line('工作目标',stage.goal));
        if(n.objective)items.push(line('专项委托',n.objective));
        if(n.status!=='BLOCKED')items.push(...collab.receiptLines(stage,n.task));
      }
    }
    if(n.progress?.detail) items.push(line('说明',n.progress.detail));
    const parts=(n.parts||[]).filter(p=>p.task!==key);
    if(parts.length) {
      items.push(groupTitle('相关任务'));
      for(const part of parts) items.push(line(M.author(part.task),M.stepState(part)));
    }
    if(files.length) items.push(groupTitle('相关文件'),...files.map(fileRow));
    if(!view.source.fixture&&view.source.run_id) {
      details.append(note('读取交接记录…'));
      items.push(groupTitle('交接记录'),details);
      loadDetails(details,'interactions',view,r=>{
        const records=r.items.filter(x=>n.occurrence?x.task===n.task&&x.attempt===n.attempt:x.step===key).reverse();
        return [...(r.unavailable?[note('有 '+r.unavailable+' 份任务包缺失或无法核对，以下只列可确认的记录。')]:[]),
          ...(records.length?records.map(x=>rowButton('flow',M.taskName(x.task)+' · '+time(x.at,true),
            x.result || x.materials.length+' 份输入',()=>dispatchSheet(x),null,'blue')):[note('尚无可核对的交接记录。')])];
      });
    }
    present(n.occurrence&&n.title||M.taskName(key),items);
  }
  function dispatchSheet(x) {
    const view=active;
    const items=[code(x.id+' · '+time(x.at,true))];
    if(x.goal) items.push(line('任务目标',x.goal));
    if(x.result) items.push(line('执行记录',x.result));
    const groups=new Map();
    for(const m of x.materials||[]){
      const owner=M.author(m.source);
      if(!groups.has(owner)) groups.set(owner,[]);
      groups.get(owner).push(m);
    }
    const inputs=el('div','materials');
    const host=el('section','handoff');
    if(groups.size) {
      items.push(groupTitle('本次下发的材料'),host,
        note('按任务启动时的版本列出。选取来源可筛选材料，只有版本匹配的文件可以打开。'),inputs);
    }
    if(x.expected?.length) items.push(line('要求提交',x.expected.join('、')));
    present(M.taskName(x.task),items);
    if(!groups.size) return;
    const authors=el('div','senders');
    const to=wrap('div','recipient blue',G.emblem(M.stageOf(x.step),'blue'),el('b','',M.taskName(x.task)),
      txt(x.materials.length+' 项输入','caption'));
    host.append(authors,to);
    const paths=[],buttons=new Map();
    let selected,graph;
    const materials=owner=>{
      selected=owner;
      inputs.replaceChildren();
      for(const [name,group] of groups){
        buttons.get(name).setAttribute('aria-pressed',String(name===owner));
        if(owner && name!==owner) continue;
        const section=wrap('section','material-group',el('h3','',name));
        for(const m of group) {
          const file=m.file_id&&view.source.files.find(f=>f.id===m.file_id);
          const hint=m.version?'第 '+m.version+' 版':m.feedback?'反馈':m.signal?'记录':'';
          section.append(file?rowButton(file.kind==='code'?'code':'spec',m.name,null,()=>fileSheet(file),txt(hint,'caption'),'blue'):
            wrap('div','material-name',txt(m.name),txt(hint,'caption')));
        }
        inputs.append(section);
      }
      graph?.highlight(owner?new Set([owner]):null,!!owner);
    };
    Array.from(groups).forEach(([name,group],i)=>{
      const from=button('sender',null,()=>materials(selected===name?null:name),txt(name),txt(group.length,'num'));
      from.onpointerenter=()=>graph?.highlight(new Set([name]));
      from.onpointerleave=()=>graph?.highlight(selected?new Set([selected]):null);
      buttons.set(name,from);
      authors.append(from);
      paths.push({from,to,oy:0,dy:(i-(groups.size-1)/2)*Math.min(6,40/groups.size),
        members:[name],tone:'blue',width:2+Math.min(group.length,8)});
    });
    materials(null);
    graph=G.connectMap(host,paths);
    graph.redraw();
    graph.highlight(null,true);
    panelStack.at(-1).dispose=graph.stop;
  }
  function fileRow(f) {
    return rowButton(f.kind==='code'?'code':'spec',f.name,fileCategory(f),()=>fileSheet(f),null,'blue');
  }
  function fileList(){
    const files=active.source.files;
    const items=[];
    for(const name of unique(files.map(fileCategory)).sort((a,b)=>Number(b==='验收交付')-Number(a==='验收交付'))) {
      items.push(groupTitle(name),...files.filter(f=>fileCategory(f)===name).map(fileRow));
    }
    present('文件与报告',items.length?items:[note('当前还没有已发布的文件。')]);
  }
  function fileSheet(f) {
    const content=el('div','reader');
    const view=active;
    function show() {
      content.replaceChildren(note('正在读取文件…'));
      read('files/'+f.id,view.key).then(doc=>{
        const source=el('pre','source-code',doc.text);
        source.tabIndex=0;
        content.replaceChildren(source);
        if(doc.truncated) content.prepend(note('只预览前 256 KiB。'));
      }).catch(()=>content.replaceChildren(note('此文件已更新、缺失或无法预览。'),button('inline',null,show,'重试',icon('loop'))));
    }
    present(f.name,[code(f.path),content],{wide:true});show();
  }
  function metricsSheet(){
    const view=active,section=el('div');
    section.append(note('正在核对用量…'));
    present('时间与用量',[section]);
    loadDetails(section,'metrics',view,m=>{
      const usage=m.usage,total=usage.total;
      const items=[line('总历时',duration(m.elapsed_ms)),line('执行区间合计',duration(m.active_ms)),
        line('Agent 调用',usage.jobs+' 次'),line('Token 记录',total==null?'未上报':(usage.partial?'至少 ':'')+total.toLocaleString('zh-CN'))];
      if(m.timing_incomplete) items.push(note('部分时间记录缺失。'));
      items.push(note('总历时包含等待。重叠执行区间只计一次。'),groupTitle('各步骤累计耗时'));
      for(const st of m.stages) for(const step of st.steps) {
        if(step.tasks.length) items.push(line(M.taskName(step.id),duration(step.active_ms)+' · '+step.tasks.length+' 次执行'));
      }
      if(!offline) items.push(link('inline deep-link',null,inspector('metrics'),'打开完整时间轴',icon('jump')));
      return items;
    });
  }
  function helpSheet() {
    const body=[line('先找需要你判断的事','橙色表示需要人工处理，蓝色表示任务仍在运行。只有记录里明确写明验收通过，才计入通过数。'),
      line('沿一条线读进度','总览从左到右显示模块、当前所在阶段和状态。选择模块查看职责和记录，选择阶段或状态缩小范围。'),
      line('查看一次退回','紫色回线连接已发生的退回。进入返修记录，对照问题、认领、提交和复验。回放节奏只为阅读，不代表实际耗时。'),
      line('核对原始记录','选择步骤查看当时下发的材料，选择一轮返修查看文件差异。打开详情不影响调度。')];
    if(data?.topic==='infinity')body.push(line('Infinity 调度回放','本地控制器实际派发并记录了所有任务。Agent 与工具响应来自测试后端，用时含采样开销，没有产生模型 Token。'));
    else if(recordings){
      body.push(single()?line('本地调度回放','运行记录来自本地控制器，模型和工具使用测试后端。'):
        line('双模块回放','两个独立 Collab 调度器并发运行。回放取自同一时刻的检查点，模型和工程工具由测试后端模拟，耗时含采样等待。'));
      if(rows.some(r=>r.source.archive&&!r.source.sample))
        body.push(line('Fastone 运行档案','下方两次 core_status 运行是独立的历史记录。保留评审、协作、时间和网关计量，离线包不包含工程源文件和原始日志。'));
    }
    else if(offline) body.push(line('离线示例','8 位计数器和独立评审示例取自本地保存的合成运行记录，其他模块用于展示不同状态。所有内容均为示例，不代表实际工程结论。'));
    else body.push(line('监控范围','这里只展示当前服务登记的工作流。点击右上角的更多选项可进入工程视图。'));
    present('如何看这张图',body);
  }
  function closeMenu(){
    $('options').hidden=true;
    $('menu').setAttribute('aria-expanded','false');
  }
  function menu(){
    const root=$('options');
    if(!root.hidden) return closeMenu();
    const entry=(sym,label,fn)=>button('',null,()=>{closeMenu();fn()},icon(sym),label);
    root.replaceChildren(entry('inspect','阅读说明',space?.help||helpSheet));
    if(!single() && page!=='map') root.append(entry('layers','返回研发总览',()=>location.hash='#home'));
    if(unique(rows.map(projectName).filter(Boolean)).length>1 && ['map','space'].includes(page)) root.append(entry('directory','选择项目',projectSheet));
    root.append(entry('activity',G.reduced()?'开启动画':'减少动态效果',()=>{motion=!G.reduced();motionState();}));
    if(!offline) {
      root.append(el('hr'));
      if(active) {
        for(const [hash,sym,label] of [
          ['overview','flow','工程视图'],['canvas','layers','单流画布'],['agents','message','Agent 交接'],
          ...(['collab','hierarchical'].includes(active.source.flow)?[['collab','message','协作空间']]:[]),
          ['quality','inspect','质量与收敛'],['metrics','wait','用量与耗时']]) {
          root.append(link('',null,inspector(hash),icon(sym),label));
        }
      }
      root.append(link('',null,inspector('atlas',null),icon('box'),'多流画布'));
      root.append(entry('loop','重新读取',()=>sync(true)));
    }
    root.hidden=false;
    $('menu').setAttribute('aria-expanded','true');
  }
  $('menu').onclick=menu;
  $('search').onclick=()=>{closeMenu();if(space)space.search();else listSheet('查找模块');};
  document.addEventListener('pointerdown',e=>{if(!e.target.closest('.tools')) closeMenu();});
  document.addEventListener('focusin',e=>{if(!e.target.closest('.tools')) closeMenu();});
  document.addEventListener('keydown',e=>{
    if(sheet.open) return;
    if(e.key==='Escape'&&!$('options').hidden){closeMenu();$('menu').focus();return;}
    if(e.key==='/'&&(space||!single())&&!e.metaKey&&!e.ctrlKey&&!e.altKey){e.preventDefault();$('search').click();}
  });
  window.addEventListener('hashchange',()=>sync(true));
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden) {clearTimeout(timer);pending?.abort();}
    else if(page!=='history') sync();
  });
  const collab=window.CollabView({el,wrap,txt,button,link,tag,icon,code,present,line,note,groupTitle,rowButton,
    heading,read,time,duration,crumbs,mobileBack,mount,route,inspector,offline,toRepair,loopTitle,taskRow,taskSheet,
    dispatchSheet,fileList,attentionSheet,allTasks,counter,data,selectFrame,projectSheet,helpSheet,
    reduced:G.reduced,refresh:()=>sync(true)});
  const spaceUI={el,wrap,txt,button,link,tag,icon,code,present,closeAll,line,note,groupTitle,rowButton,
    navigation,
    mount,route,inspector,offline,recordings,time,duration,read,taskSheet,dispatchSheet,attentionSheet,metricsSheet,
    fileList,fileRow,collab,selectFrame,projectSheet,data,helpSheet,reduced:G.reduced,refresh:()=>sync(true),
    bind:(view,label)=>{
      if(!sheet.open)active=view;
      source(label);
    }};
  sync(true);
})();
