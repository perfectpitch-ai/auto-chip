'use strict';

const atlasStatus={RUNNING:'执行中',PAUSED:'已暂停',WAITING:'待人工',READY:'待执行',PENDING:'待命',
  AWAITING_PEER:'等对侧',SKIPPED:'跳过',REUSED:'已复用',DONE:'已完成',BLOCKED:'受阻',
  FAIL:'未通过',INFRA_ERROR:'环境异常',UNAVAILABLE:'失联'};
function atlasTone(status) {
  if (status==='RUNNING') return 'active';
  if (['WAITING','BLOCKED','FAIL','INFRA_ERROR','UNAVAILABLE'].includes(status)) return 'bad';
  if (['PAUSED','AWAITING_PEER'].includes(status)) return 'wait';
  if (['DONE','REUSED'].includes(status)) return 'done';
  return 'off';
}

function atlasRole(agent,flow) {
  const known=Object.hasOwn(studioRoles,agent.role);
  const actor=known ? agent.role:'agent';
  const scope=agent.unit ? {flow:agent.unit_flow || 'collab'} : flow;
  const role=known ? studioRole(actor,scope) :
    {name:'Agent',color:'#97c6ff'};
  if (scope.flow==='infinity' && agent.role==='planner') role.name='AI 规划';
  if (scope.flow==='infinity' && agent.role==='expert') role.name='专项分析';
  if (actor.endsWith('Review')) role.name=role.name.replace('组','')+(agent.task.match(/\.r(\d+)$/)?.[1] || '');
  if (scope.flow==='classic' && ['2.1','2.2'].includes(agent.step)) {
    role.name=actor==='design' ? '设计方案':'验证方案';
  }
  return {actor,name:role.name,color:role.color};
}

function atlasHealth(flow) {
  if (flow.status==='UNAVAILABLE') return '检查点失联';
  if (flow.missing_units) return flow.missing_units+' 条子线未同步';
  if (flow.verdict==='FAIL') return '验收未通过';
  if (flow.status==='NEEDS_HUMAN') return '待人工处理';
  if (flow.external_score && flow.external_score.status!=='pass') {
    return {mismatch:'外测输出不符',interface:'外测接口不符'}[flow.external_score.status] || '外测未完成';
  }
  return '';
}

function atlasLink(flow,seat,view) {
  const params=new URLSearchParams({block:flow.key});
  if (flow.run) params.set('run',flow.run);
  if (seat?.unit && view==='canvas') view='collab/units/'+encodeURIComponent(seat.unit);
  else if (seat?.step && view==='canvas') params.set('step',seat.step);
  return '?'+params.toString()+'#'+view;
}


function portfolioPlan(snapshot) {
  const flows=[],agents=[];
  for (const item of snapshot.flows) {
    const f={...item,ref:'W'+String(flows.length+1).padStart(3,'0'),problem:atlasHealth(item),agents:[],busy:0};
    for (const a of item.agents) {
      const role=atlasRole(a,item);
      const status=a.status==='RUNNING' && a.activity==='error' ? 'INFRA_ERROR':a.status;
      const node={...a,...role,tag:'A'+String(agents.length+1).padStart(4,'0'),
        tone:atlasTone(status),label:atlasStatus[status] || status};
      f.agents.push(node);
      agents.push(node);
      if (a.status==='RUNNING') f.busy++;
    }
    f.alert=!!f.problem || f.agents.some(a=>a.tone==='bad') || !!f.gates?.some(a=>atlasTone(a.status)==='bad');
    flows.push(f);
  }
  return {flows,agents};
}

const atlasRisks=[
  {id:'lost',name:'数据未同步',hint:'先检查运行目录或子线连接',tone:'bad'},
  {id:'human',name:'等待决策',hint:'确认阻塞原因，决定是否重试',tone:'bad'},
  {id:'failed',name:'验收未通过',hint:'核对验收证据与失败项',tone:'bad'},
  {id:'external',name:'外测需复核',hint:'在质量页核对独立外测和工程验收',tone:'bad'},
  {id:'error',name:'执行异常',hint:'检查出错节点与上游输入',tone:'bad'},
  {id:'pause',name:'工作流暂停',hint:'检查暂停原因与恢复条件',tone:'wait'},
];
function atlasRisk(flow) {
  if (flow.status==='UNAVAILABLE' || flow.missing_units) return 'lost';
  if (flow.status==='NEEDS_HUMAN' || flow.tasks.some(a=>a.status==='WAITING')) return 'human';
  if (flow.verdict==='FAIL') return 'failed';
  if (flow.external_score && flow.external_score.status!=='pass') return 'external';
  if (flow.alert) return 'error';
  if (flow.status==='PAUSED') return 'pause';
  return '';
}
function atlasReport(flows) {
  const counts=new Map(atlasRisks.map(r=>[r.id,[]]));
  let busy=0,alerts=0,passed=0,complete=0,total=0,done=0;
  for (const f of flows) {
    const issue=atlasRisk(f);
    if (issue) counts.get(issue).push(f);
    busy+=f.busy;
    alerts+=Number(f.alert);
    complete+=Number(f.status==='COMPLETE');
    passed+=Number(f.verdict==='PASS');
    done+=f.done;
    total+=f.total;
  }
  return {flows,busy,alerts,passed,complete,total,done,risks:atlasRisks.map(r=>({...r,flows:counts.get(r.id)})).filter(r=>r.flows.length)};
}
function atlasSearch(index,q) {
  const tokens=q.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const exact=tokens.find(t=>/^w\d{3,}$/.test(t));
  const result=[],related=[],matches=list=>tokens.every(t=>list.includes(t));
  for (const p of index.projects) {
    const prefix=(p.ref+' '+p.name).toLowerCase();
    if (matches(prefix)) result.push(p);
    for (const f of p.flows) {
      if (exact && exact!==f.ref.toLowerCase()) continue;
      const terms=prefix+' '+[f.ref,f.name,f.run,f.flow,f.workflow_id].join(' ').toLowerCase();
      if (matches(terms)) { result.push(f); continue; }
      for (const a of f.tasks) {
        const title=[terms,a.tag,a.title,a.task,a.id,a.unit,a.unit_flow].join(' ').toLowerCase();
        if (matches(title)) result.push(a);
        else if (matches([title,a.name,a.role,atlasNodeState(a)].join(' ').toLowerCase())) related.push(a);
      }
    }
  }
  result.push(...related);
  const hit=result.findIndex(r=>(r.tag || r.ref || '').toLowerCase()===tokens[0]);
  if (hit>0) result.unshift(...result.splice(hit,1));
  return result;
}
function createAtlas(fleet) {
  const root=$('atlas'), get=id=>$('at-'+id);
  const search=get('query'),results=get('results'),filter=get('filter');
  const side=get('side'),info=get('info'),tabs=get('tabs');
  const narrow=matchMedia('(max-width:860px)');
  const map=createPanorama(pick,viewed);
  const fixture=window.atlasFixture;
  const localLinks=[...$('views').querySelectorAll('a')].filter(a=>a.hash!=='#atlas');
  let model,selected,pins,source='',active=false,stale=false,category='',page=0,tab='brief';
  let detailList=null,catalogue=false;
  let timer=0,notice='',lastPath='',lastInfo='',miniFlow=null,hiddenByUser=false;
  const flowOf=o=>o?.parentFlow || (o?.kind==='flow' ? o:null);
  const num=n=>n.toLocaleString('en-US');
  const pretty=item=>item?.kind==='project' ? item.name:item?.kind==='flow' ? item.ref+' '+item.name:
    item ? (item.tag || item.task)+' '+item.title:'全局';
  const digest=()=>atlasReport(model.flows);
  const storage=()=>fixture ? 'auto-chip:demo:pins:'+fleet.layout:'auto-chip:atlas:pins';
  function button(cls,text,fn,title=text) {
    const b=el('button',cls,text);
    b.type='button';
    b.onclick=fn;
    b.title=title;
    return b;
  }
  function link(cls,href,svg,name) {
    const a=el('a',cls);
    a.href=href;
    a.append(icon(svg),name,icon('arrow'));
    return a;
  }
  function toast(message) {
    const t=get('toast');
    clearTimeout(timer);
    t.textContent=message;
    t.hidden=false;
    timer=setTimeout(()=>{t.hidden=true;},3200);
  }
  function save() {
    try { localStorage.setItem(source,JSON.stringify([...pins])); }
    catch { toast('浏览器存储不可用，置顶仅在本次访问有效。'); }
  }
  function syncSide(value) {
    side.hidden=!value;
    root.classList.toggle('at-fold',!value);
    get('sidebar').setAttribute('aria-pressed',value);
  }
  function expand(on) {
    document.body.classList.toggle('at-full',on);
    get('full').setAttribute('aria-pressed',on);
    get('full').replaceChildren(icon(on ? 'collapse':'expand'));
    get('full').title=on ? '退出专注模式 (Esc)':'专注模式';
  }
  function viewed(center,width) {
    miniFlow=flowOf(center);
    const at=center || (width>=320 ? selected:null);
    const flow=flowOf(at);
    const area=flow?.area || (at?.kind==='project' ? at:null);
    const path=[area,flow,flow && flow===selected?.parentFlow ? selected:null].filter(Boolean);
    const key=path.map(o=>o.path).join('|');
    if (lastPath===key && get('path').childElementCount) return;
    lastPath=key;
    const home=button('','全局',()=>pick(null),'回到全图');
    home.prepend(icon('arrange'));
    const parts=[home];
    for (const item of path) {
      const id=item.path;
      parts.push(icon('arrow'),button('',item===area ? item.name:item.ref || item.tag || item.task,
        ()=>pick(model.byPath.get(id)),pretty(item)));
    }
    get('path').replaceChildren(...parts);
    get('help').hidden=!!path.length;
    fleet.focus();
  }
  function totals() {
    const r=digest();
    const list=[];
    function stat(name,value,tone,show) {
      const item=button('at-kpi','',()=>show===null ? openDirectory():setFilter(filter.value===show ? '':show),name);
      item.dataset.tone=tone;
      item.dataset.keep='kpi'+name;
      item.append(el('b','',num(value)),el('span','',name));
      list.push(item);
    }
    stat('工作流',model.flows.length,'',null);
    stat('Agent 节点',model.agents.length,'',null);
    stat('节点执行中',r.busy,'active','active');
    stat('流程已结束',r.complete,'done','done');
    stat('流程需关注',r.alerts,'bad','alert');
    replace(get('totals'),list);
    const demos=model.flows.filter(f=>f.demo).length;
    get('demo').hidden=!demos;
    get('demo').textContent=demos===model.flows.length ? '模拟数据':'含 '+demos+' 条模拟流';
    get('caption').textContent=stale ? '连接中断 · 快照已冻结':
      model.projects.length+' 个分区';
  }
  function replace(target,parts) {
    const pos=target.scrollTop,focus=target.contains(document.activeElement) && document.activeElement.dataset.keep;
    target.replaceChildren(...parts);
    if (focus) [...target.querySelectorAll('[data-keep]')].find(e=>e.dataset.keep===focus)?.focus({preventScroll:true});
    target.scrollTop=pos;
  }
  function notify() {
    const missing=model?.flows.filter(f=>f.status==='UNAVAILABLE' || f.missing_units).length;
    const warning=stale ? '暂时无法同步，正在重试。'+(model ? '画布停在上次快照。':'') :
      !model ? '正在读取工作流…':notice || (missing ? missing+' 条工作流缺少运行数据，统计仅含已读取的任务。':'');
    get('warning').hidden=!warning;
    get('warning').textContent=warning;
  }
  function matches(f) {
    if (category) return atlasRisk(f)===category;
    switch (filter.value) {
      case 'alert':return f.alert;
      case 'active':return f.busy>0 || f.status==='RUNNING';
      case 'pause':return f.status==='PAUSED';
      case 'done':return f.status==='COMPLETE';
      case 'pin':return pins.has(f.path);
      default:return true;
    }
  }
  function allowed() {
    return category || filter.value ? new Set(model.flows.filter(matches).map(f=>f.key)):null;
  }
  function nav() {
    const f=flowOf(selected);
    const node=selected?.parentFlow ? selected:null;
    get('single').href=f && !fixture ? atlasLink(f,node || f.focus,'canvas'):'#canvas';
    if (!fixture) for (const a of localLinks) {
      const hash=a.hash;
      a.href=f ? atlasLink(f,node,hash.slice(1)):hash;
      if (a.id==='collab-tab') a.hidden=!isCollaborative(f?.flow || data?.flow);
    }
  }
  function render() {
    if (!active || !model) return;
    notify();
    nav();
    map.set(model,selected,allowed(),pins);
    showInfo();
  }
  function choose(item) {
    selected=item || null;
    lastPath='';
    detailList=null;catalogue=false;
    tab=selected ? 'detail':'brief';
    notice='';
    page=0;
    if (selected && flowOf(selected) && !matches(flowOf(selected))) {
      category='';filter.value='';
    }
    if (selected && !hiddenByUser && !narrow.matches) syncSide(true);
    if (selected?.parentFlow && narrow.matches) syncSide(true);
  }
  function pick(item) {
    if (!active || !model) return;
    if (item?.path) item=model.byPath.get(item.path);
    if (!item) category=filter.value='';
    choose(item);
    history.replaceState(null,'',item?.path || '#atlas');
    if (!selected && narrow.matches) syncSide(false);
    render();
    map.focus(selected);
    fleet.focus();
  }
  function setFilter(value,risk='') {
    if (!model) return;
    filter.value=value;
    category=risk;
    history.replaceState(null,'','#atlas');
    choose(null);
    if (value || risk) {
      tab='detail';catalogue=true;
      syncSide(true);
    }
    render();
    map.focus(null);
  }
  function openDirectory() {
    if (!model) return;
    page=0;
    tab='detail';catalogue=true;detailList=null;
    syncSide(true);
    showInfo();
  }
  function openTab(key) {
    tab=key;
    page=0;
    detailList=null;catalogue=false;
    syncSide(true);
    showInfo();
  }
  function row(item,action=()=>pick(item)) {
    const b=button('at-row','',action,pretty(item));
    const flow=item.kind==='flow', area=item.kind==='project';
    b.dataset.keep=item.path;
    b.dataset.item=item.tag || item.ref || item.task;
    b.dataset.tone=item.tone || '';
    const meta=el('div');
    const title=el('b','',area ? item.name:item.title || item.name);
    if (!area) title.prepend(el('small','',item.tag || item.ref || item.id));
    const desc=area ? item.flows.length+' 条流 · '+item.count+' 节点 · '+item.alerts+' 需关注':
      flow ? [atlasFlowState(item),item.focus?.title].filter(Boolean).join(' · '):
      [item.parentFlow.ref,item.unit,item.task].filter(Boolean).join(' · ');
    meta.append(title,el('span','',desc));
    const mark=el('i');
    if (area) mark.style.background=item.color;
    b.append(mark,meta,el('em','',flow || area ? atlasPct(item):atlasNodeState(item)),icon('arrow'));
    return b;
  }
  function head(text,action,handler) {
    const title=el('div','at-heading');
    title.append(el('strong','',text));
    if (action) title.append(button('',action,handler));
    return title;
  }
  function paged(items,size=8) {
    if (!items.length) return [el('p','at-note','没有匹配项。')];
    const max=Math.max(0,Math.ceil(items.length/size)-1);
    page=atlasClamp(page,0,max);
    const parts=items.slice(page*size,(page+1)*size).map(item=>row(item));
    if (max) {
      const bar=el('div','at-pager');
      const go=n=>{page=n;showInfo();info.scrollTop=0;};
      const prev=button('','上一页',()=>go(page-1)), next=button('','下一页',()=>go(page+1));
      prev.disabled=!page;next.disabled=page===max;
      bar.append(prev,el('span','',page+1+' / '+(max+1)),next);
      parts.push(bar);
    }
    return parts;
  }
  function pin(f) {
    const on=pins.has(f.path);
    if (on) pins.delete(f.path);
    else pins.add(f.path);
    save(); render();
  }
  function brief() {
    const r=digest(),parts=[];
    const pinned=model.flows.filter(f=>pins.has(f.path));
    const message=el('div','at-lede');
    if (r.alerts) message.append('有 ',el('b','',num(r.alerts)+' 条流'),' 需要你关注');
    else message.append(r.complete===r.flows.length ? '所有工作流都已结束':'当前没有待处理的告警');
    parts.push(message);
    const detail=r.complete ? r.complete+' 条已结束'+(r.passed ? '，'+r.passed+' 条验收通过':'')+'。':'';
    const issue=r.risks[0];
    parts.push(el('p','at-explain',detail+(issue ? '先看 '+issue.flows[0].ref+'，'+issue.hint+'。':
      '已读取的任务执行进度为 '+atlasPct(r)+'。')));
    for (const risk of r.risks.slice(0,3)) {
      const b=button('at-risk','',()=>setFilter(risk.id==='pause' ? 'pause':'alert',risk.id),risk.hint);
      b.dataset.keep=risk.id;
      b.dataset.risk=risk.id;
      const list=risk.flows;
      const lead=list[0];
      const block=el('div');
      const title=el('b','',risk.name);
      title.append(el('small','',list.length+' 条'));
      block.append(title,el('span','',[lead.ref,lead.name,lead.focus?.title].filter(Boolean).join(' · ')));
      const flag=el('i');
      flag.append(icon(({lost:'pulse',human:'chat',failed:'shield',error:'pulse',pause:'pause'})[risk.id]));
      b.append(flag,block,icon('arrow'));
      parts.push(b);
    }
    if (!r.risks.length || pinned.length || model.projects.length===1) {
      const rows=pinned.length ? pinned:model.flows.filter(f=>f.busy || f.status==='RUNNING');
      const samples=rows.length ? rows:model.flows;
      parts.push(head(pinned.length ? '置顶工作流':'工作流速览','查看全部',()=>pinned.length ? setFilter('pin'):openDirectory()));
      parts.push(...samples.slice(0,4).map(f=>row(f)));
    } else {
      parts.push(head('分区进度','全部流程',openDirectory));
      for (const area of model.projects.slice(0,6)) {
        const b=button('at-region','',()=>pick(area),area.name+' · '+area.done+' / '+area.total+' 任务');
        b.dataset.keep=area.path;
        b.dataset.area=area.ref;
        const progress=el('span');
        const fill=el('i');
        fill.style.width=area.total ? atlasPct(area):'0%';
        fill.style.background=area.color;
        progress.append(fill);
        b.append(el('b','',area.name),progress,el('em','',atlasPct(area)));
        parts.push(b);
      }
    }
    return parts;
  }
  function nodeNote(a) {
    const waiting=a.up.filter(n=>!['done'].includes(n.tone) && n.status!=='SKIPPED');
    if (a.status==='PENDING' && waiting.length) return '等待 '+waiting.slice(0,3).map(n=>n.title).join('、')+' 完成。';
    if (a.status==='WAITING') return '等待人工处理。请查看这条流的检查点和阻塞原因。';
    if (a.tone==='bad') return '当前任务有异常，需核对本次运行的证据。';
    if (a.status==='RUNNING' && !a.activity) return '检查点显示执行中，暂无更细的动作信号。';
    if (a.status==='SKIPPED') return '本轮跳过，未计入任务进度。';
    return a.kind==='gate' ? '由工具或调度器负责，不占 Agent 工位。':a.status==='RUNNING' ? '当前动作来自作业状态。':'';
  }
  function scopeCard(f,a) {
    const box=el('div','at-task');
    box.dataset.tone=a?.tone || f.tone;
    const header=el('div','at-task-head');
    if (a) header.append(studioAvatar({id:a.actor,color:a.color || '#94c4ff'}));
    else header.append(icon('flow'));
    const name=el('div');
    name.append(el('small','',[f.ref,f.name,a?.unit,a?.unit_flow,a?.tag].filter(Boolean).join(' · ')),el('b','',a ? a.title:f.name));
    header.append(name);
    box.append(header);
    const state=el('div','at-task-status');
    state.append(el('b','',a ? atlasNodeState(a):atlasFlowState(f)),el('small','',a ? '任务 '+a.task+' · 第 '+a.attempt+' 次':atlasPct(f)));
    box.append(state);
    if (a && nodeNote(a)) box.append(el('p','',nodeNote(a)));
    if (!a) {
      box.append(el('p','',f.workflow_id || f.flow));
      box.append(el('p','',f.done+' / '+f.total+' 任务 · '+f.busy+' 个节点执行中'));
      if (f.verdict && !['验收通过','验收未通过'].includes(atlasFlowState(f))) box.append(el('p','',f.verdict==='PASS' ? '验收通过':'验收未通过'));
      if (f.external_score && !fixture) box.append(link('at-deep',atlasLink(f,null,'quality'),'shield',
        '独立外测 · 第 '+f.external_score.case+' 题 · '+f.external_score.score+' 分'));
    }
    if (f.run) box.append(el('small','at-run',f.run+(a?.child_run ? ' / '+a.child_run:'')));
    const controls=el('div','at-actions');
    const star=pins.has(f.path);
    controls.append(button('at-tag',star ? '取消置顶':'置顶此流',()=>pin(f)));
    if (a) controls.append(button('at-tag','整条流',()=>pick(f)));
    box.append(controls);
    return box;
  }
  function details() {
    if (catalogue || !selected) {
      const items=model.flows.filter(matches);
      const risk=atlasRisks.find(r=>r.id===category);
      const title=risk?.name || filter.selectedOptions[0].textContent;
      const parts=[head(title+' · '+items.length,filter.value || category ? '清除筛选':'分区',()=>filter.value || category ? setFilter(''):openTab('brief'))];
      if (risk) parts.push(el('p','at-note',risk.hint+'。'));
      return parts.concat(paged(items));
    }
    if (selected.kind==='project') return [head(selected.name,'全局',()=>pick(null)),el('p','at-explain',
      selected.flows.length+' 条流 · '+selected.count+' 节点 · '+selected.alerts+' 条需关注'),...paged(selected.flows)];
    const f=flowOf(selected),a=selected.parentFlow ? selected:null;
    const parts=[scopeCard(f,a)];
    if (!fixture && f.status!=='UNAVAILABLE') parts.push(link('at-deep',atlasLink(f,a || f.focus,'canvas'),'canvas-map',
      (a || f.focus)?.unit ? '查看子模块进度':'打开单流画布与文件'));
    if (!a) {
      const pool=detailList==='agents' ? f.agents:f.tasks;
      parts.push(head((detailList==='agents' ? 'Agent 节点':'全部任务')+' · '+pool.length,detailList ? '显示全部':'只看 Agent',()=>{
        detailList=detailList ? null:'agents';page=0;showInfo();
      }));
      return parts.concat(paged(pool));
    }
    if (detailList) return [...parts,head(detailList,'返回节点',()=>{detailList=null;page=0;showInfo();}),
      ...paged(detailList==='上游依赖' ? a.up:a.down)];
    for (const [title,related] of [['上游依赖',a.up],['后续节点',a.down]]) {
      if (!related.length) continue;
      parts.push(head(title+' · '+related.length));
      parts.push(...related.slice(0,5).map(r=>row(r)));
      if (related.length>5) parts.push(button('at-more','查看全部 '+related.length+' 个节点',()=>{
        detailList=title;page=0;showInfo();
      }));
    }
    if (!a.up.length && !a.down.length) parts.push(head('同流节点','全部',()=>pick(f)),
      ...f.tasks.filter(n=>n!==a).slice(0,4).map(n=>row(n)));
    return parts;
  }
  function showInfo() {
    if (!model || !active) return;
    for (const b of tabs.children) b.setAttribute('aria-pressed',b.dataset.tab===tab);
    const key=[tab,selected?.path,page,catalogue,category,filter.value,detailList].join('|');
    const parts=tab==='brief' ? brief():details();
    replace(info,parts);
    if (lastInfo!==key) info.scrollTop=0;
    lastInfo=key;
  }
  function find() {
    if (!model) return;
    const q=search.value.trim();
    const items=q ? atlasSearch(model,q):model.projects;
    const list=items.slice(0,12).map(item=>row(item,()=>{
      results.hidden=true;search.value='';search.blur();
      if (selected===item) map.focus(item); else pick(item);
    }));
    if (items.length>12) list.push(el('p','at-note','共 '+items.length+' 项，继续输入以缩小范围'));
    replace(results,list.length ? list:[el('p','at-note','没有匹配的流程、节点或任务。')]);
    results.hidden=false;
  }
  function closeSide() { hiddenByUser=true;syncSide(false); }
  get('sidebar').onclick=()=>{
    hiddenByUser=!side.hidden;syncSide(side.hidden);
  };
  get('full').onclick=()=>expand(!document.body.classList.contains('at-full'));
  get('close').onclick=closeSide;
  get('index').onclick=openDirectory;
  filter.onchange=()=>setFilter(filter.value);
  for (const b of tabs.children) b.onclick=()=>openTab(b.dataset.tab);
  search.oninput=search.onfocus=find;
  search.onclick=()=>{if (results.hidden) find();};
  search.parentElement.onfocusout=e=>{if (!search.parentElement.contains(e.relatedTarget)) results.hidden=true;};
  search.parentElement.onkeydown=e=>{
    if (e.isComposing) return;
    const list=[...results.querySelectorAll('button')];
    if (e.key==='Enter' && e.target===search) {e.preventDefault();list[0]?.click();}
    if (['ArrowDown','ArrowUp'].includes(e.key)) {
      e.preventDefault();(list[list.indexOf(e.target)+(e.key==='ArrowDown' ? 1:-1)] || search).focus();
    }
  };
  document.addEventListener('pointerdown',e=>{
    if (!active) return;
    if (!search.parentElement.contains(e.target)) results.hidden=true;
    if (narrow.matches && !side.hidden && !side.contains(e.target) && !get('sidebar').contains(e.target)) syncSide(false);
  });
  narrow.addEventListener('change',()=>{if (active) syncSide(!narrow.matches && !hiddenByUser);});
  document.addEventListener('keydown',e=>{
    if (!active || e.isComposing || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
    if (e.key==='Escape') {
      if (!results.hidden) {results.hidden=true;search.blur();}
      else if (narrow.matches && !side.hidden) syncSide(false);
      else if (document.body.classList.contains('at-full')) expand(false);
      else if (selected?.parentFlow) pick(selected.parentFlow);
      else if (selected || category || filter.value) pick(null);
      else openTab('brief');
      return;
    }
    if (e.target.closest('input,textarea,select')) return;
    if (e.key==='/') {e.preventDefault();search.focus();search.select();}
    if (e.key==='0') pick(null);
    if (e.key==='+' || e.key==='=') map.zoom(1.4);
    if (e.key==='-') map.zoom(1/1.4);
  });
  function reset() {
    selected=miniFlow=null;
    category=filter.value=search.value=notice=lastPath='';
    page=0;catalogue=false;tab='brief';detailList=null;
    results.hidden=true;
    pins=null;
  }
  function update(plan,offline,reason) {
    document.title='多流画布 · Auto-Chip';
    active=true;stale=offline;
    if (reason==='enter') syncSide(!hiddenByUser && !narrow.matches);
    if (!plan) {notify();return;}
    if (!pins || storage()!==source) {
      source=storage();
      try { pins=new Set(JSON.parse(localStorage.getItem(source) || '[]')); } catch { pins=new Set(); }
    }
    if (model?.flows!==plan.flows) {
      model=atlasIndex(plan);
      if (!results.hidden) find();
    }
    const path=location.hash;
    const item=model.byPath.get(path);
    const changed=selected?.path!==item?.path;
    if (changed || reason==='enter' || reason==='route') {
      choose(item);
      if (path!=='#atlas' && !item) {
        notice='原运行或节点已变化，已返回全局。';
        history.replaceState(null,'','#atlas');
      }
    } else selected=item;
    totals();
    render();
    if (changed || reason==='enter' || reason==='route') map.focus(item,false);
  }
  function hide() {
    active=false;map.hide();expand(false);
    results.hidden=get('toast').hidden=true;
    if (!fixture) for (const link of localLinks) link.href=link.hash;
  }
  return {update,reset,hide,focus:()=>selected?.parentFlow ? selected:flowOf(selected) || miniFlow};
}
