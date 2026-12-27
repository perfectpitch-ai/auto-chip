'use strict';

// 按职责汇总单流画布的步骤。一个角色可以参与多个步骤，工具、裁决和评审组均单独标识。
const studioRoles = {
  input_check:['输入检查','#5de4d0'], planner:['模块拆分','#79d49b'], criteria:['必测场景','#b699ff'],
  design:['RTL 设计','#63c7ff'], verification:['TB 验证','#ffbc74'],
  debug:['Debug','#ff809b'], auditor:['独立审查','#5ae2b3'], mutants:['变异方案','#e49afc'],
  gpt:['GPT','#7be3bf'], gemini:['Gemini','#a8afff'], eda:['EDA 工具','#49dbe3'],
  scheduler:['调度器','#92afdc'], judge:['独立判断','#c392f9'], final:['全量终检','#9fdc73'],
  designReview:['设计评审组','#9eabff'], verifyReview:['验证评审组','#ed9fdb'], resultReview:['结果评审组','#5edab4'],
};
const classicDuties = {
  '1':'input_check', '2.1':'design', '2.2':'verification', '2.3.judge':'judge',
  '2.4':'designReview', '2.5':'verifyReview', '2.6':'final', '3.1':'design', '3.2':'verification',
  '3.3':'eda', '3.4':'eda', '3.5':'resultReview', '4':'scheduler',
};

function studioRole(id, view) {
  const [name, color] = studioRoles[id] || studioRoles.scheduler;
  const scoped = {design:'集成设计',verification:'黑盒验证',auditor:'顶层总审查'};
  return {id, name:view.flow==='hierarchical' && scoped[id] || name, color};
}

function studioAvatar(role) {
  const badge=el('span','st-avatar');
  const type={design:'code',verification:'shield',eda:'chip',scheduler:'flow',input_check:'file',
    auditor:'report',criteria:'target',mutants:'braces',debug:'pulse',planner:'arrange'};
  badge.setAttribute('aria-hidden','true');
  badge.style.setProperty('--role',role.color || '#94c4ff');
  badge.append(icon(type[role.id] || (role.id.endsWith('Review') ? 'report':'robot')));
  return badge;
}

function studioState(n, view) {
  const audit = n.id==='3.5.audit' && n.status==='DONE' &&
    view.collab?.audits?.some(a=>a.attempt===n.attempt && a.verdict==='FAIL');
  const verdict = n.progress?.verdict==='FAIL' || audit || n.id==='4' && view.acceptance==='FAIL';
  const action = phase(n);
  const failed = verdict || action==='error' || ['FAIL','INFRA_ERROR','BLOCKED'].includes(n.status);
  const tone = failed ? 'bad' : ['WAITING','PAUSED','AWAITING_PEER'].includes(n.status) ? 'wait' :
    action ? 'active' : n.status==='REUSED' ? 'reuse' : settled(n.status) ? 'done' :
      ['READY','PARTIAL'].includes(n.status) ? 'ready' : 'off';
  const short = {SKIPPED:'跳过',AWAITING_PEER:'等对侧',WAITING:'待处理',REUSED:'复用',PENDING:'待命',INFRA_ERROR:'异常'};
  const label = verdict ? '未通过' : phases[action] || short[n.status] || labels[n.status] || n.status;
  return {tone, label, action};
}

function studioFocus(view) {
  const nodes = view.nodes;
  const first = (...states) => nodes.find(n=>states.includes(n.status));
  if (view.status==='COMPLETE') return nodes.find(n=>n.id==='4') || nodes.at(-1);
  return first('WAITING','BLOCKED') || first('RUNNING','PAUSED') || first('PARTIAL','READY','AWAITING_PEER') ||
    first('INFRA_ERROR','FAIL') || [...nodes].reverse().find(n=>settled(n.status)) || nodes[0];
}

function studioRoster(view) {
  const roles = new Map();
  function add(id,n,status,task) {
    if (!roles.has(id)) roles.set(id, {...studioRole(id,view), jobs:[]});
    const role = roles.get(id);
    const row = {...n, status, activity:task ? {[task]:n.activity?.[task]} : n.activity};
    const job = {node:n, task, status, ...studioState(row,view)};
    const index = role.jobs.findIndex(item=>item.node===n);
    if (index<0) role.jobs.push(job);
    else if (status==='RUNNING' || status==='WAITING' || role.jobs[index].status==='PENDING') role.jobs[index]=job;
  }
  for (const n of view.nodes) {
    if (n.parts?.length) {
      for (const p of n.parts) {
        // 作业仍可保留 RUNNING 标记。先尊重调度器的暂停、停止和合并步骤状态。
        const status = n.parts.length===1 || p.status==='RUNNING' && n.status!=='RUNNING' ? n.status : p.status;
        add(p.actor,n,status,p.task);
      }
    } else if (n.id==='2.3') {
      ['2.3.request','2.3.offer','2.3.confirm'].forEach((task,i)=>{
        const status = n.active?.includes(task) || settled(n.status) ? n.status :
          i<n.finished ? 'DONE' : i===n.finished && n.status!=='RUNNING' ? n.status : 'PENDING';
        add(i===1 ? 'design' : 'verification',n,status,task);
      });
    } else {
      const voting = ['2.4','2.5','3.5'].includes(n.id);
      const deciding = voting && n.status==='RUNNING' && n.active?.includes(n.id) && !view.visits;
      if (deciding) add('scheduler',n,n.status,n.id);
      add(classicDuties[n.id] || 'scheduler',n,deciding ? 'PARTIAL' : n.status);
    }
  }
  for (const role of roles.values()) {
    const jobs = role.jobs;
    role.current = jobs.find(j=>j.status==='RUNNING') || jobs.find(j=>['bad','wait'].includes(j.tone)) ||
      jobs.find(j=>j.tone==='ready') || [...jobs].reverse().find(j=>settled(j.status)) || jobs[0];
  }
  return [...roles.values()];
}

function studioOwner(roles, id) {
  const involved = roles.filter(r=>r.jobs.some(j=>j.node.id===id));
  return involved.find(r=>r.current.node.id===id && r.current.status==='RUNNING') ||
    involved.find(r=>r.current.node.id===id) || involved[0];
}

// 只在连续快照之间绘制交接。一次跳过多步时不补推中间动作，演示也不读取最终留言。
function studioHandoffs(before,view) {
  if (!before || before.run_id!==view.run_id || before.flow!==view.flow ||
      !!before.visits!==!!view.visits || view.status!=='RUNNING') return [];
  const old=new Map(before.nodes.map(n=>[n.id,n]));
  const next=new Map(view.nodes.map(n=>[n.id,n]));
  const transfers=[];
  for (const {source,target} of boardEdges(view)) {
    const from=next.get(source), to=next.get(target);
    if (old.get(source)?.status==='RUNNING' && (settled(from.status) || from.status==='FAIL') &&
        to.status==='RUNNING' && old.get(target)?.status!=='RUNNING') {
      transfers.push({source,target});
    }
  }
  for (const [source,target] of view.loops.at(-1)?.edges || []) {
    if (old.get(source)?.status==='RUNNING' && next.get(target)?.status==='RUNNING' &&
        (source!==target || next.get(target).attempt!==old.get(target).attempt)) {
      transfers.push({source,target,back:true});
    }
  }
  const space=view.collab?.workspace, seq=before.collab?.workspace?.seq;
  if (!view.visits && Number.isInteger(seq) && space?.seq>seq) {
    for (const side of ['design','verification']) {
      if (space.events.some(e=>e.op==='send' && e.seq>seq && e.side===side)) {
        const design=side==='design';
        transfers.push({source:design ? '3.1':'3.2',target:design ? '3.2':'3.1',message:true});
      }
    }
  }
  return transfers;
}

function createStudio() {
  const root=$('studio'), detail=$('st-detail'), info=$('st-info'), search=$('st-query'), results=$('st-results');
  let mode='', identity='', chosen='', seat='', following=false, expanded=false;
  let roles=[], lastInfo='', lastLoop='';
  let entry=new URLSearchParams(location.search);
  const map = createFlowCanvas(pick, release);
  const current = () => data.nodes.find(n=>n.id===chosen) || studioFocus(data);
  const owner = () => roles.find(r=>r.id===seat && r.jobs.some(j=>j.node.id===chosen)) || studioOwner(roles,chosen);

  function release() {
    following=false;
    $('st-follow').setAttribute('aria-pressed','false');
  }

  function pick(id, role='', center=false) {
    map.stopWalk();
    release();
    chosen=id;
    seat=role;
    detail.hidden=false;
    results.hidden=true;
    update(center);
  }

  function toggleDetail(show) {
    map.stopWalk();
    detail.hidden=!show;
    update();
  }
  $('st-close').onclick = () => toggleDetail(false);
  $('st-inspect').onclick = () => toggleDetail(detail.hidden);
  $('st-follow').onclick = () => {
    map.stopWalk();
    following=!following;
    if (following) seat='';
    update(following);
  };
  function expand(on) {
    map.stopWalk();
    expanded=on;
    document.body.classList.toggle('st-expanded',on);
    const btn=$('st-expand');
    btn.replaceChildren(icon(on ? 'collapse':'expand'));
    btn.title=on ? '退出专注模式 (Esc)' : '进入专注模式';
    btn.setAttribute('aria-label',btn.title);
  }
  $('st-expand').onclick=()=>expand(!expanded);
  $('st-loop').onchange=()=>{ release(); update(); };
  function loops() {
    const menu=$('st-loop'), items=data.loops;
    const signature=JSON.stringify(items.map(loop=>[loop.kind,loop.origin,loop.closed,loop.edges]));
    if (signature===lastLoop) return;
    const previous=menu.value;
    menu.parentNode.hidden=!items.length;
    menu.replaceChildren(new Option('返修路径 · '+items.length,''));
    items.forEach((loop,i)=>menu.add(new Option('第 '+(i+1)+' 轮 · '+(loopName(loop) || '返修'),String(i))));
    if (previous && items[previous]) menu.value=previous;
    lastLoop=signature;
  }

  function listResults() {
    if (!data) return;
    const q=search.value.trim().toLowerCase();
    const stops=[];
    for (const n of data.nodes) {
      const matches=data.files.filter(f=>f.node===n.id && f.name.toLowerCase().includes(q));
      const names=roles.filter(r=>r.jobs.some(j=>j.node===n)).map(r=>r.name+' '+r.id);
      const direct=[n.id,n.title,...names].some(s=>s.toLowerCase().includes(q));
      if (!direct && !matches.length) continue;
      const button=el('button','st-result');
      button.append(el('small','',n.id),el('span','',direct ? n.title : matches[0].name));
      const state=studioState(n,data);
      button.dataset.tone=state.tone;
      button.append(el('em','',state.label));
      button.onclick=()=>{ search.value=''; search.blur(); pick(n.id,'',true); };
      if (q===n.id) stops.unshift(button);
      else stops.push(button);
    }
    results.replaceChildren(...(stops.length ? stops : [el('p','','没有匹配的步骤或文件')]));
    results.hidden=false;
    results.scrollTop=0;
  }
  search.oninput=search.onfocus=listResults;
  search.onclick=()=>{ if (results.hidden) listResults(); };
  const finder=search.parentElement;
  finder.onfocusout=e=>{ if (!finder.contains(e.relatedTarget)) results.hidden=true; };
  finder.onkeydown=e=>{
    const list=[...results.querySelectorAll('button')];
    if (e.key==='Enter' && e.target===search) {
      e.preventDefault();
      list[0]?.click();
    }
    if (e.key==='ArrowDown' || e.key==='ArrowUp') {
      e.preventDefault();
      const next=list.indexOf(e.target)+(e.key==='ArrowDown' ? 1:-1);
      (list[next] || search).focus();
    }
  };
  document.addEventListener('pointerdown',e=>{ if (!finder.contains(e.target)) results.hidden=true; });
  document.addEventListener('keydown',e=>{
    if (root.hidden || document.querySelector('dialog[open]') || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key==='Escape') {
      if (!results.hidden) { results.hidden=true; document.activeElement.blur(); }
      else if (!$('st-walk-step').hidden) map.stopWalk();
      else if (expanded) expand(false);
      else if (!detail.hidden) toggleDetail(false);
    } else if (e.key==='/' && e.target!==search) {
      e.preventDefault();
      search.focus();
    }
  });

  function link(hash,text,svg) {
    const a=el('a','st-link');
    a.href=hash;
    a.append(icon(svg),text,icon('arrow'));
    return a;
  }

  function inspector(n,role) {
    const files=data.files.filter(f=>f.node===n.id).sort(fileOrder);
    const related=roles.filter(r=>r.jobs.some(j=>j.node===n));
    const signature=JSON.stringify([n,role,related.map(r=>r.id),files,mode,data.acceptance,!!demoTimer]);
    if (signature===lastInfo) return;
    const scroll=info.dataset.focus===n.id ? info.scrollTop : 0;
    info.dataset.focus=n.id;
    lastInfo=signature;
    const card=el('div','st-focus');
    const status=studioState(n,data);
    card.dataset.tone=status.tone;
    card.style.setProperty('--role',role.color);
    const portrait=studioAvatar(role);
    const name=el('div');
    name.append(el('small','',n.id+'  ·  a'+n.attempt),el('h3','',n.title));
    const title=el('div','st-focus-title');
    title.append(portrait,name);
    const line=el('div','st-status');
    line.append(el('b','',status.label),el('span','',related.map(r=>r.name).join(' / ')));
    card.append(title,line,el('strong','',n.progress?.summary || status.label));
    const desc=n.progress?.detail || (data.flow==='dual' ? dualPurposes : purposes)[n.id];
    if (desc && desc!==n.progress?.summary) card.append(el('p','',desc));
    const block=el('div','st-info-group');
    block.append(el('h4','','关联步骤'));
    const ids=new Set(role.jobs.map(j=>j.node.id));
    const deps=workflowParents(data);
    if (ids.size===1) {
      for (const id of deps[n.id] || []) ids.add(id);
      for (const [id,sources] of Object.entries(deps)) if (sources.includes(n.id)) ids.add(id);
    }
    for (const task of data.nodes.filter(t=>ids.has(t.id))) {
      const button=el('button','st-task');
      const state=studioState(task,data);
      button.dataset.tone=state.tone;
      button.setAttribute('aria-pressed',n===task);
      button.append(el('small','',task.id),el('span','',task.title),el('em','',state.label));
      button.onclick=()=>pick(task.id,role.id,true);
      block.append(button);
    }
    const artifacts=el('div','st-info-group');
    artifacts.append(el('h4','','本步文件 · '+files.length));
    for (const f of files) artifacts.append(fileButton(f));
    if (!files.length) artifacts.append(el('p','','此步骤暂无可预览的文件'));
    const links=el('div','st-info-group');
    links.append(link('#atlas','多流画布','arrange'));
    for (const p of n.parts || []) {
      if (p.dispatch) links.append(link('#agents/'+encodeURIComponent(p.dispatch),handoffLabels[p.task] || '查看本次交接','exchange'));
    }
    if (isCollaborative(data.flow) && !['1','4'].includes(n.id)) {
      const target=collabTarget(n.id);
      links.append(link(target,({'#collab/reviews':'场景与评审','#collab/board':'共享白板',
        '#collab/audit':'功能点审查','#collab/units':'子模块进度','#collab/pool':'协作问题池'})[target] || '协作消息','chat'));
    }
    const overview=link('#overview','在执行流程中查看','flow');
    overview.onclick=()=>{ selected=n.id; kind='all'; };
    links.append(overview);
    info.replaceChildren(card,block,artifacts,links);
    info.scrollTop=scroll;
  }

  function update(center=false) {
    if (!data || root.hidden) return;
    if (following || !chosen) chosen=studioFocus(data).id;
    const n=current(), role=owner();
    $('st-follow').setAttribute('aria-pressed',following);
    $('st-inspect').setAttribute('aria-pressed',!detail.hidden);
    if (!detail.hidden) inspector(n,role);
    loops();
    const loop=data.loops[$('st-loop').value];
    map.show(data,roles,loop,detail.hidden && !following ? '' : chosen,center || following);
  }
  function sync(previous) {
    if (root.hidden) {
      map.stopWalk();
      if (expanded) expand(false);
      results.hidden=true;
      mode='';
      return;
    }
    const next=location.hash.slice(1);
    const change=next!==mode;
    mode=next;
    root.dataset.mode=next;
    if (!data) return;
    $('st-context').textContent=(data.demo ? '模拟数据 · ':'')+data.block+' · '+$('status').textContent;
    const key=JSON.stringify([data.block,data.run_id,data.flow,data.nodes.map(n=>n.id)]);
    const fresh=identity!==key;
    if (fresh) {
      identity=key;
      chosen=seat=lastLoop=lastInfo='';
      search.value='';
      results.hidden=true;
      $('st-loop').value='';
      map.reset(key);
      release();
    }
    roles=studioRoster(data);
    if (fresh || change) {
      detail.hidden=true;
      following=false;
      seat='';
      results.hidden=true;
    }
    // 多流画布携带 Block 和运行标识。运行更换后保留新运行的默认视口。
    if (entry) {
      const step=entry.get('step');
      if (entry.get('run')===data.run_id && step && data.nodes.some(n=>n.id===step)) {
        entry=null;
        pick(step,'',true);
        return;
      }
      entry=null;
    }
    update();
    if (previous && !fresh && !change && !reduced.matches && !document.hidden &&
        !document.body.classList.contains('stale') && !$('preview').open) {
      const transfers=studioHandoffs(previous,data);
      if (transfers.length) map.transfer(transfers);
    }
  }
  return {sync};
}
