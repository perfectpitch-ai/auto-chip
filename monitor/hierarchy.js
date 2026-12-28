'use strict';

// 子模块审查、子模块验收、顶层总审查是三类不同的结论。
const unitRoute = id => '#collab/units'+(id ? '/'+encodeURIComponent(id) : '');
const unitFlow = u => u.flow || 'collab';
const unitSteps = {'1':'输入检查','3.1':'设计','3.2':'验证','3.sync':'双方同步','3.3':'构建与自检',
  '2.1':'设计方案','2.2':'验证方案','2.3.request':'验证提需','2.3.offer':'设计回应','2.3.confirm':'验证确认',
  '2.3.judge':'接口裁决','2.4':'设计方案评审','2.5':'验证方案评审','2.6':'方案终检',
  '2.criteria':'冻结场景','3.plan.gpt':'方案评审','3.plan':'方案裁决','3.mutants':'变异方案',
  '3.mutation':'变异测试','3.exit.gpt':'出口评审','3.exit':'出口裁决',
  '3.4':'仿真回归','3.5.debug':'Debug 查因','3.5.audit':'模块审查','3.5':'结果裁决','4':'验收交付'};

function moduleGraph(parents) {
  return {...parents,'2.split':['1'],'2.units':['2.split'],'3.1':['2.units'],'3.2':['2.units']};
}

function unitState(u) {
  if (u.status==='COMPLETE' && u.verdict==='PASS') return 'passed';
  if (['PAUSED','NEEDS_HUMAN'].includes(u.status) || u.verdict==='FAIL' || u.status==='COMPLETE') return 'attention';
  return u.status==='RUNNING' ? 'running' : 'waiting';
}

function unitStatus(u) {
  if (u.status==='COMPLETE') return {PASS:'验收通过',FAIL:'验收未通过'}[u.verdict] || '验收结论未知';
  return labels[u.status] || u.status;
}

function unitStep(u) {
  if (!u.step) return '暂无步骤';
  return u.step.split('/').map(step=>{
    if (step.startsWith('2.inf.')) return step.endsWith('.plan') ? 'AI 规划' : '专项分析';
    const seat = step.match(/^(2\.[45]|3\.5)\.r([1-3])$/);
    if (seat) return (seat[1]==='3.5' ? '结果评审' : unitSteps[seat[1]])+' '+seat[2];
    return unitSteps[step] || step;
  }).join(' / ');
}

function unitMatches(u,filter,query,routes) {
  const matches = filter==='returned' ? routes.some(r=>r.route==='module' && r.unit===u.id) :
    filter==='all' || unitState(u)===filter;
  return matches && (!query || [u.id,unitFlow(u),u.summary,...u.requirements].some(s=>s.toLowerCase().includes(query)));
}

function unitSummary({units}) {
  if (!units.length) return '等待模块拆分';
  const count = state=>units.filter(u=>unitState(u)===state).length;
  const running = count('running'), attention = count('attention');
  return ['子模块通过 '+count('passed')+'/'+units.length,running && running+' 个进行中',
    attention && attention+' 个需关注'].filter(Boolean).join(' · ');
}

function topAudit(view) {
  const node = auditNode(view);
  if (!node) return '无总审查步骤';
  const active = node.status==='DONE' && view.collab.audits?.find(r=>r.attempt===node.attempt);
  if (!active) return '总审查 · '+(node.status==='SKIPPED' ? '本轮跳过' : labels[node.status]);
  const passed = active.points.filter(p=>p.verdict==='PASS').length;
  return '总审查'+auditVerdict(active.verdict)+' · '+passed+'/'+active.points.length;
}

function sameRepair(route,issue) {
  return !!route.batch_id && route.batch_id===issue.batch_id && !!route.issue_id && route.issue_id===issue.issue_id;
}

function issueRoutes(routes,issue) {
  return routes.filter(r=>sameRepair(r,issue));
}

function unitRepairLink(route) {
  const text = route.route==='module' ? '回派 '+route.unit : route.unit ? '集成直修 · '+route.unit : '集成修复';
  const link = journeyLink(unitRoute(route.unit),text);
  link.title = route.reason;
  return link;
}

function unitAudit(u) {
  if (u.flow==='classic') return u.audit ? '结果评审'+auditVerdict(u.audit.verdict)+' · '+u.audit.passed+'/'+u.audit.total+' 票' :
    '结果评审 · 暂无结论';
  if (!u.audit) return '模块审查 · 暂无结论';
  return '模块审查'+auditVerdict(u.audit.verdict)+' · '+u.audit.passed+'/'+u.audit.total;
}

function unitLinks(view) {
  const nav = el('div','unit-links');
  const blocked = view.collab.workspace?.blocked.length;
  nav.append(journeyLink('#collab','集成协作'+(blocked ? ' · '+blocked+' 项待协调' : '')),
    journeyLink('#collab/pool','集成问题池'),journeyLink(auditRoute(),topAudit(view)));
  return nav;
}

function unitTiles(book,quality=false) {
  const tiles = el('div','unit-tiles');
  for (const u of book.units) {
    const tile = journeyLink(unitRoute(u.id),'','unit-tile');
    tile.dataset.tone = unitState(u);
    tile.title = u.summary;
    if (quality || u.status==='COMPLETE') tile.dataset.audit = u.audit?.verdict || '';
    const progress = quality || u.status==='COMPLETE' ? unitAudit(u) : [u.step,unitStep(u)].filter(Boolean).join(' · ');
    tile.append(el('strong','',u.id),el('span','',unitStatus(u)),el('small','',unitFlow(u)+' · '+progress));
    tiles.append(tile);
  }
  return tiles;
}

function hierarchyQuality(view) {
  const pane = el('section','panel unit-quality');
  const head = el('div','panel-head');
  head.append(icon('lanes'),el('h2','',unitSummary(view.hierarchy)),journeyLink(unitRoute(),'分工与回派'));
  pane.append(head,unitTiles(view.hierarchy,true));
  return pane;
}

function unitRequirements(list,label) {
  const box = el('div','unit-reqs');
  box.append(el('span','',label+' · '+list.length));
  for (const id of list) box.append(el('code','',id));
  return box;
}

function unitHeader(view) {
  const book = view.hierarchy, head = $('unit-head');
  const heading = el('div','unit-heading');
  heading.append(icon('lanes'),el('h2','',book.top ? '顶层 · '+book.top : '模块分工'),el('span','',unitSummary(book)));
  const plan = view.nodes.find(n=>n.id==='2.split')?.parts?.[0]?.dispatch;
  if (plan) heading.append(journeyLink('#agents/'+plan,'拆分任务'));
  heading.append(unitLinks(view));
  const scenarios = el('details','unit-scenarios');
  scenarios.open = !!head.querySelector('details')?.open;
  scenarios.append(el('summary','','顶层需求 '+book.integration_requirements.length+' · 黑盒验证场景 '+book.scenarios.length),
    unitRequirements(book.integration_requirements,'顶层负责'));
  const list = el('ol');
  for (const text of book.scenarios) list.append(el('li','',text));
  scenarios.append(list);
  head.replaceChildren(heading);
  if (book.units.length) head.append(scenarios);
}

function unitDetails(u,book) {
  const pane = $('unit-detail');
  if (!u) {
    pane.replaceChildren(el('p','cs-empty',book.units.length ? '没有匹配的子模块，请调整筛选条件。' :
      '拆分 Agent 提交方案后，会在这里显示子模块职责和分配的需求。'));
    return;
  }
  const title = el('div','unit-heading');
  const tag = el('strong','unit-label',unitStatus(u));
  tag.dataset.tone = unitState(u);
  title.append(el('h2','',u.id),el('code','',unitFlow(u)),tag,el('span','',u.revision==null ? '' : '版本 '+u.revision));
  const flow = el('div','unit-progress');
  const steps = el('div');
  steps.append(el('small','','执行步骤'),el('strong','',[u.step,unitStep(u)].filter(Boolean).join(' · ')));
  const audit = el('div');
  audit.dataset.verdict = u.audit?.verdict || '';
  audit.append(el('small','',u.flow==='classic' ? '三席独立评审' : '功能点核对'),el('strong','',unitAudit(u)));
  flow.append(steps,audit);
  const facts = el('div','unit-facts');
  const returned = book.routes.filter(r=>r.unit===u.id && r.route==='module');
  const roundLabel = u.flow==='classic' ? '结果评审轮次' : '协作轮次';
  for (const [label,value] of [[roundLabel,u.round],['待解决问题',u.issues],['Agent 调用',u.agent_calls],['回派记录',returned.length]]) {
    const fact = el('div');
    fact.append(el('small','',label),el('strong','',value ?? '—'));
    facts.append(fact);
  }
  pane.replaceChildren(title,el('p','unit-copy',u.summary),flow,facts,unitRequirements(u.requirements,'负责需求'));
  if (returned.length) pane.append(el('p','unit-cause','最近回派　'+returned.at(-1).reason));
  if (u.run_id) pane.append(el('p','unit-run','子模块运行　'+u.run_id));
}

function unitRepairs(view) {
  const {routes} = view.hierarchy;
  const pane = $('unit-dispatch'), head = el('div','panel-head');
  head.append(icon('cycle'),el('h2','','集成修复与模块回派'),el('span','',routes.length+' 条'));
  pane.replaceChildren(head);
  if (!routes.length) pane.append(el('p','cs-empty','暂无集成修复或回派记录。'));
  for (const route of [...routes].reverse()) {
    const row = el('div','unit-repair');
    const target = view.collab.workspace?.pool.find(i=>sameRepair(route,i));
    const difficulty = {simple:'简单',complex:'复杂'}[route.difficulty];
    const source = target && (target.origin==='audit' ? '总审查' : 'Debug');
    row.append(el('small','',[(route.round==null ? '' : '第 '+route.round+' 轮'),difficulty].filter(Boolean).join(' · ')),
      target ? journeyLink(poolRoute(target.batch_id,target.issue_id),source+' · '+route.issue_id,'small-ref') :
        el('code','',route.issue_id || '—'),
      unitRepairLink(route),el('p','',route.reason));
    pane.append(row);
  }
}

function createHierarchyView() {
  const overview = $('hierarchy-overview'), pane = $('units-pane'), entry = $('hierarchy-entry');
  const filter = $('unit-filter'), search = $('unit-query'), list = $('unit-list');
  let version, snapshot, target;

  function populate(jump=false) {
    const book = snapshot.hierarchy;
    const query = search.value.trim().toLowerCase();
    const rows = book.units.filter(u=>unitMatches(u,filter.value,query,book.routes));
    const missing = target && !book.units.some(u=>u.id===target);
    const selected = !missing && (rows.find(u=>u.id===target) || rows[0]);
    const focus = document.activeElement?.dataset.rowKey;
    $('unit-count').textContent = rows.length+'/'+book.units.length;
    updateCollabList(list,rows,u=>u.id,u=>{
      const link = journeyLink(unitRoute(u.id),'','unit-line');
      link.dataset.tone = unitState(u);
      link.append(el('strong','',u.id),el('span','',unitStatus(u)),
        el('small','',[unitFlow(u),(u.round!=null ? '第 '+u.round+' 轮' : ''),u.step,unitStep(u)].filter(Boolean).join(' · ')));
      return link;
    },book.units.length ? '无匹配项' : '等待模块拆分');
    for (const item of list.children) {
      if (focus && item.dataset.rowKey===focus) item.focus({preventScroll:true});
      if (item.dataset.rowKey!==selected?.id) { item.removeAttribute('aria-current'); continue; }
      item.setAttribute('aria-current','true');
      if (jump && (item.offsetTop<list.scrollTop || item.offsetTop+item.offsetHeight>list.scrollTop+list.clientHeight)) {
        list.scrollTop = item.offsetTop;
      }
    }
    if (missing) $('unit-detail').replaceChildren(el('p','cs-empty','当前分工中没有 '+target+'，请从列表选择子模块。'));
    else unitDetails(selected,book);
  }
  filter.onchange = search.oninput = ()=>populate(true);

  function sync(view) {
    const enabled = view.flow==='hierarchical';
    $('units-tab').hidden = !enabled;
    const [,section,id] = location.hash.split('/');
    overview.hidden = !enabled || $('workflow').hidden || !!demoTimer;
    entry.hidden = !enabled || $('collab-view').hidden || !!section;
    pane.hidden = !enabled || $('collab-view').hidden || section!=='units';
    if (!enabled) { version = snapshot = null; return; }
    // 子线运行时父流程检查点可能不变，按可见子线数据刷新。
    const key = JSON.stringify([view.run_id,view.updated,view.hierarchy,view.collab.workspace?.seq,location.hash,!!demoTimer]);
    if (key===version) return;
    const changed = snapshot?.run_id!==view.run_id;
    snapshot = view;
    version = key;
    const book = view.hierarchy;
    if (!entry.hidden) entry.replaceChildren(icon('lanes'),el('strong','',unitSummary(book)),el('span','','查看模块分工与回派'),icon('arrow'));
    if (!overview.hidden) {
      const head = el('div','unit-heading');
      head.append(icon('lanes'),journeyLink(unitRoute(),unitSummary(book)),unitLinks(view));
      overview.replaceChildren(head,unitTiles(book));
    }
    if (pane.hidden) { target = null; return; }
    const jump = changed || id!==target;
    if (jump) {
      const wanted = book.units.find(u=>u.id===id);
      if (changed || target===null || !wanted || !unitMatches(wanted,filter.value,search.value.trim().toLowerCase(),book.routes)) {
        filter.value = 'all';
        search.value = '';
        list.scrollTop = 0;
      }
    }
    target = id;
    unitHeader(view);
    unitRepairs(view);
    populate(jump);
    if (jump && id && matchMedia('(max-width:800px)').matches) $('unit-detail').scrollIntoView({block:'nearest'});
  }
  return {sync};
}
