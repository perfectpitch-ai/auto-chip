'use strict';

// 每个公开视图与流程图共用 /api/status，作者尚未收件时也按协作事件序号更新。
const collabSides = {design:'设计',verification:'验证',system:'调度器',both:'双方',unknown:'待确认'};
const poolStates = {open:'未认领',claimed:'已认领',pending_verification:'待复验',verified:'复验通过',reopened:'重新打开'};
const collabOps = {put:'更新白板',confirm:'确认版本',claim:'认领',release:'释放认领',submit:'提交复验',
  verify:'复验通过',reopen:'重新打开'};
const collabRoute = () => /^#collab(?:\/(?:chat|board|reviews|units(?:\/[A-Za-z]\w{0,95})?|pool(?:\/[\w.:-]+){0,2}|audit(?:\/[1-9]\d*(?:\/[\w.-]+)?)?))?$/.test(location.hash);
const pairedTask = key => /^3\.(plan|exit)(?:\.(gpt|gemini))?$/.test(key);
const assuranceTask = key => ['2.criteria','3.mutants','3.mutation','criteria','mutants'].includes(key);
const poolRoute = (batch,id) => '#collab/pool'+(batch ? '/'+batch+(id ? '/'+id : '') : '');
const auditRoute = (attempt,id) => '#collab/audit'+(attempt ? '/'+attempt+(id ? '/'+id : '') : '');
const auditNode = snapshot => snapshot.nodes.find(n=>n.id==='3.5.audit');
const auditVerdict = v => v==='PASS' ? '通过' : '未通过';

function auditIssueRoute(book,batch,issue) {
  const record = book.audits?.find(a=>a.batch_id===batch);
  if (!record) return;
  const point = record.points.find(p=>p.id===issue.point_id && p.requirement_id===issue.requirement_id);
  if (point) return auditRoute(record.attempt,point.id);
}

function auditSummary(record) {
  const passed = record.points.filter(p=>p.verdict==='PASS').length;
  const suggestions = record.points.filter(p=>p.suggestion).length;
  return '第 '+record.round+' 轮 · '+auditVerdict(record.verdict)+' · '+passed+'/'+record.points.length+' 个功能点通过'+
    (suggestions ? ' · '+suggestions+' 条建议' : '');
}

function auditMatches(point,query,filter) {
  return (filter==='all' || point.verdict===filter || (filter==='advisory' && !!point.suggestion)) && (!query ||
    Object.values(point).some(v=>String(v).toLowerCase().includes(query)));
}

// 仅当前审查和公开目录内完全匹配的文件可定位。历史引用不能借用后续修订的同名源码。
function auditSource(snapshot,record,ref) {
  const node = auditNode(snapshot);
  if (!node || node.attempt!==record.attempt || !['DONE','FAIL'].includes(node.status)) return;
  const match = /^(docs\/[^/]+\.md|engineering\/(?:design|verification)\/[^#]+)#L([1-9]\d*)$/.exec(ref);
  if (!match) return;
  const path = match[1].replace(/^docs\//,'documents/');
  const file = snapshot.files.find(f=>f.path===path && !f.delivery);
  if (file) return {file,line:Number(match[2])};
}

function poolIssue(book,batch,id) {
  return book?.workspace?.pool?.find(i=>i.batch_id===batch && (i.issue_id===id || i.ledger_ids.includes(id)));
}

function poolOwners(issue) {
  if (!issue?.owners.length) return '尚未认领';
  return issue.owners.length===2 ? '设计与验证共同认领' : collabSides[issue.owners[0]]+'侧认领';
}

function collabTarget(task,batch) {
  if (pairedTask(task) || assuranceTask(task) || ['gpt','gemini'].includes(task)) return '#collab/reviews';
  if (['2.split','2.units','planner'].includes(task)) return '#collab/units';
  if (['auditor','3.5.audit'].includes(task)) return auditRoute();
  if (batch || ['debug','3.5.debug','3.5','3.3','3.4'].includes(task)) return poolRoute(batch);
  return task==='3.sync' ? '#collab/board' : '#collab/chat';
}

function collabTime(stamp) {
  const valid = Number.isFinite(Date.parse(stamp));
  const label = valid ? new Date(stamp).toLocaleTimeString('zh-CN',{hour12:false}) : '—';
  const node = el('time','',label);
  if (valid) {
    node.dateTime = stamp;
    node.title = new Date(stamp).toLocaleString('zh-CN',{hour12:false});
  }
  return node;
}

function collabHistory(events,label) {
  const box = el('details','cs-history');
  box.append(el('summary','',label+' · '+events.length));
  for (const event of [...events].reverse()) {
    const row = el('div','cs-event');
    row.dataset.seq = event.seq;
    const op = collabOps[event.op]+(event.version ? ' v'+event.version : '');
    row.append(el('span','',collabSides[event.side]+' · '+op),collabTime(event.at));
    if (event.text) row.append(el('p','',event.text));
    box.append(row);
  }
  return box;
}

function chatMessage(event) {
  const row = el('article','cs-message');
  row.dataset.seq = event.seq;
  row.dataset.side = event.side;
  const head = el('div','cs-head');
  head.append(el('b','',collabSides[event.side]+'侧'),collabTime(event.at));
  if (event.side==='system') head.firstChild.textContent = collabSides.system;
  if (event.round) head.append(el('small','','第 '+event.round+' 轮'));
  row.append(head,el('p','',event.text));
  if (event.batch_id) row.append(journeyLink(poolRoute(event.batch_id),'查看所属批次'));
  return row;
}

function boardEntry({row,events}) {
  const box = el('article','cs-card');
  box.dataset.boardKey = row.key;
  const head = el('div','cs-head');
  head.append(el('strong','',row.key),el('code','','v'+row.version));
  const names = el('div','cs-confirm');
  for (const side of ['design','verification']) {
    const done = row.confirmed.includes(side);
    const label = el('span','',collabSides[side]+(done ? '已确认' : '待确认'));
    label.dataset.confirmed = done;
    names.append(label);
  }
  const source = el('div','cs-meta');
  source.append(el('span','',(collabSides[row.author] || '未知')+'侧撰写 · 最近更新'),collabTime(row.updated_at));
  box.append(head,source,el('p','',row.text),names);
  if (events.length) box.append(collabHistory(events,'版本与确认历史'));
  return box;
}

function issueEntry({row,events,routes}) {
  const box = el('article','cs-card cs-issue');
  box.dataset.issueId = row.issue_id;
  box.dataset.status = row.status;
  const head = el('div','cs-head');
  head.append(el('strong','',row.check_ids.join('、') || row.issue_id),el('span','cs-status',poolStates[row.status]));
  const owner = el('div','cs-owner');
  const audit = row.origin==='audit';
  owner.append(el('strong','',poolOwners(row)),el('span','',(audit ? '审查建议' : 'Debug 建议')+' · '+collabSides[row.suggested_side]));
  const links = el('div','issue-refs');
  for (const id of row.ledger_ids) links.append(journeyLink('#issue/'+encodeURIComponent(id),id,'small-ref'));
  box.append(head);
  if (audit) {
    const target = auditIssueRoute(latest.collab,row.batch_id,row);
    const source = ['独立审查',row.point_id,row.requirement_id].filter(Boolean).join(' · ');
    box.append(target ? journeyLink(target,source) : el('div','cs-meta',source));
  }
  box.append(el('p','',row.root_cause),owner,links);
  for (const route of routes || []) box.append(unitRepairLink(route));
  if (events.length) box.append(collabHistory(events,'认领与复验历史'));
  return box;
}

// 仅替换内容变化的卡片。刷新后保留已展开的历史、键盘焦点和当前可见条目。
function updateCollabList(node,rows,key,build,empty) {
  const current = new Map(Array.from(node.children,child=>[child.dataset.rowKey,child]));
  const top = node.scrollTop;
  const start = node.getBoundingClientRect().top;
  const anchor = Array.from(node.children).find(child=>child.getBoundingClientRect().bottom>start);
  const offset = anchor?.getBoundingClientRect().top;
  const items = rows.length ? rows : [null];
  for (const [i,row] of items.entries()) {
    const id = row ? String(key(row)) : '';
    const signature = JSON.stringify(row || empty);
    const previous = current.get(id);
    current.delete(id);
    let child = previous;
    const focused = previous?.contains(document.activeElement);
    if (previous?.signature !== signature) {
      child = row ? build(row) : el('p','cs-empty',empty);
      child.dataset.rowKey = id;
      child.signature = signature;
      if (previous?.querySelector('details')?.open && child.querySelector('details')) child.querySelector('details').open = true;
      if (previous) previous.replaceWith(child);
    }
    if (node.children[i] !== child) node.insertBefore(child,node.children[i] || null);
    if (focused && previous!==child) child.querySelector('summary')?.focus({preventScroll:true});
  }
  for (const old of current.values()) old.remove();
  node.scrollTop = top;
  if (anchor?.isConnected && top>0) node.scrollTop += anchor.getBoundingClientRect().top-offset;
}

function auditPoint(snapshot,record,point) {
  const box = $('audit-point');
  const key = JSON.stringify([snapshot.run_id,record.attempt,point.id]);
  const scroll = box.dataset.item===key ? box.scrollTop : 0;
  box.dataset.item = key;
  const head = el('div','audit-heading');
  const verdict = el('strong','',auditVerdict(point.verdict));
  verdict.dataset.verdict = point.verdict;
  head.append(verdict,el('code','',point.id),journeyLink(requirementRoute(point.requirement_id),point.requirement_id));
  const checks = el('div','issue-refs');
  checks.append(el('span','','关联检查点'));
  for (const check of point.check_ids) checks.append(el('code','',check));
  if (!point.check_ids.length) checks.append(el('span','attention','未关联'));
  const trail = el('div','issue-refs audit-trail');
  trail.append(el('span','','历次结论'));
  for (const audit of snapshot.collab.audits) {
    const same = audit.points.find(p=>p.id===point.id && p.requirement_id===point.requirement_id);
    if (!same) continue;
    const link = journeyLink(auditRoute(audit.attempt,same.id),'第 '+audit.round+' 轮 · '+auditVerdict(same.verdict),'small-ref');
    if (audit===record) link.setAttribute('aria-current','true');
    trail.append(link);
  }
  trail.hidden = trail.childElementCount<3;
  const reason = el('section','audit-reason');
  reason.dataset.verdict = point.verdict;
  reason.append(el('strong','',point.verdict==='FAIL' ? '审查结论 · 必修' : '审查结论'),el('p','',point.reason || '未提供说明'));
  if (point.suggestion) reason.append(el('p','','建议（可选）　'+point.suggestion));
  if (point.verdict==='FAIL') {
    const ticket = snapshot.collab.workspace?.pool.find(i=>i.batch_id===record.batch_id &&
      i.origin==='audit' && i.point_id===point.id && i.requirement_id===point.requirement_id);
    const hint = el('div','audit-heading');
    hint.append(el('span','','建议处理方 · '+collabSides[point.suggested_side]));
    if (ticket) hint.append(journeyLink(poolRoute(ticket.batch_id,ticket.issue_id),
      '问题池 · '+poolOwners(ticket)+' · '+poolStates[ticket.status]));
    if (ticket && snapshot.flow==='hierarchical') {
      for (const route of issueRoutes(snapshot.hierarchy.routes,ticket)) hint.append(unitRepairLink(route));
    }
    reason.append(hint);
  }
  function reference(label,ref) {
    const line = el('div','audit-reference');
    const source = auditSource(snapshot,record,ref);
    line.append(el('span','',label));
    if (source) {
      const button = el('button','',ref);
      button.title = '预览当前文件 · 第 '+source.line+' 行';
      button.onclick = () => preview(source.file,source.line);
      line.append(button);
    } else line.append(el('code',ref ? '' : 'attention',ref || '未提供引用'));
    return line;
  }
  const comparison = el('div','audit-comparison');
  const design = el('section'), verification = el('section');
  design.append(el('strong','','设计侧'),reference('设计方案',point.design_ref),reference('RTL 实现',point.rtl_ref));
  verification.append(el('strong','','验证侧'),reference('验证方案',point.verification_ref),
    reference('TB 激励',point.stimulus_ref),reference('Checker',point.tb_ref));
  comparison.append(design,verification);
  box.replaceChildren(head,el('h3','',point.behavior),checks,trail,reason,reference('规格依据',point.spec_ref),
    comparison,reference('执行证据',point.evidence_ref),
    el('p','soft-note','引用来自本次审查记录。蓝色路径可打开当前版本，历史版本及未公开的材料只显示位置。'));
  box.scrollTop = scroll;
}

function createAuditView() {
  const history = $('audit-round'), search = $('audit-query'), filters = $('audit-filters');
  const list = $('audit-list'), panel = $('audit-pane'), entry = $('audit-entry');
  let snapshot, record, query='', filter='all', target, stamp;
  history.onchange = () => { location.hash = auditRoute(history.value); };
  search.oninput = () => { query=search.value.trim().toLowerCase(); populate(); };
  for (const control of filters.children) control.onclick = () => {
    filter = control.dataset.verdict;
    populate();
  };

  function populate() {
    const hits = record.points.filter(p=>auditMatches(p,query,'all'));
    const rows = hits.filter(p=>auditMatches(p,'',filter));
    const selected = rows.find(p=>p.id===target) || rows.find(p=>p.verdict==='FAIL') || rows[0];
    for (const button of filters.children) {
      const kind = button.dataset.verdict;
      const count = hits.filter(p=>auditMatches(p,'',kind)).length;
      button.hidden = kind==='advisory' && !record.points.some(p=>p.suggestion);
      button.textContent = (kind==='all' ? '全部' : kind==='advisory' ? '建议' : auditVerdict(kind))+' '+count;
      button.setAttribute('aria-pressed',kind===filter);
    }
    const fragment = document.createDocumentFragment();
    const active = document.activeElement?.dataset.point;
    let chosen;
    for (const p of rows) {
      const link = journeyLink(auditRoute(record.attempt,p.id),'','req-option');
      link.dataset.point = p.id;
      const title = el('div','option-name');
      title.append(el('i',p.verdict==='PASS' ? 'pass' : 'failed'),el('code','',p.id),el('small','',auditVerdict(p.verdict)));
      link.append(title,el('p','',p.behavior),el('small','',p.requirement_id+(p.suggestion ? ' · 有建议' : '')));
      link.title = p.behavior;
      if (p===selected) {
        chosen=link;
        link.setAttribute('aria-current','true');
      }
      fragment.append(link);
    }
    list.replaceChildren(fragment);
    if (!selected) {
      $('audit-point').replaceChildren(el('p','empty','没有匹配的功能点。请调整搜索词或结果筛选。'));
      return;
    }
    if (active) [...list.children].find(a=>a.dataset.point===active)?.focus({preventScroll:true});
    if (chosen.offsetTop < list.scrollTop || chosen.offsetTop+chosen.offsetHeight > list.scrollTop+list.clientHeight) {
      list.scrollTop = chosen.offsetTop;
    }
    auditPoint(snapshot,record,selected);
  }

  return function sync(view,pane,attempt,id) {
    const node = auditNode(view);
    const records = view.collab.audits || [];
    const current = node?.status==='DONE' && records.find(r=>r.attempt===node.attempt);
    $('audit-tab').hidden = !node;
    entry.hidden = !node || pane!=='all';
    panel.hidden = pane!=='audit';
    if (!node) {
      $('audit-summary').textContent = '此运行没有独立审查步骤。';
      $('audit-workspace').hidden = true;
      history.disabled = true;
      history.replaceChildren();
      $('audit-state').textContent = '';
      stamp = null;
      return;
    }
    const state = node.status==='SKIPPED' ? '本轮跳过' : current ? auditSummary(current) : labels[node.status];
    $('audit-now').textContent = state;
    $('audit-history-count').textContent = '审查历史 '+records.length+' 次';
    $('audit-state').textContent = current ? '当前步骤 · '+labels[node.status] : state;
    if (panel.hidden) { stamp=null; return; }
    const key = JSON.stringify([view.run_id,view.updated,view.collab.workspace?.seq,attempt,id]);
    if (key===stamp) return;
    const changed = snapshot?.run_id!==view.run_id;
    snapshot = view;
    const next = attempt ? records.find(r=>r.attempt===Number(attempt)) : records.at(-1);
    if (!stamp || changed || record?.attempt!==next?.attempt || (id && id!==target && !next?.points.some(p=>p.id===id && auditMatches(p,query,filter)))) {
      search.value = query = '';
      filter = 'all';
      list.scrollTop = 0;
    }
    stamp=key;
    record=next;
    target=id;
    history.disabled = !records.length;
    history.replaceChildren(...[...records].reverse().map(r=>new Option('第 '+r.round+' 轮 · a'+r.attempt+' · '+auditVerdict(r.verdict),r.attempt)));
    if (!history.options.length) history.append(new Option('暂无记录',''));
    history.value = record?.attempt || '';
    const summary = $('audit-summary');
    $('audit-workspace').hidden = !record;
    if (!record) {
      summary.textContent = attempt ? '未找到此版本的审查记录，请选择其他轮次。' :
        '仿真达到门槛后，独立审查 Agent 对照 SPEC 逐项核查设计、验证与执行证据。未达标时由 Debug Agent 查因。';
      return;
    }
    const score = el('strong','',(record!==current ? '历史记录 · ' : '')+auditSummary(record));
    score.dataset.verdict = record.verdict;
    summary.replaceChildren(score,journeyLink('#agents/3.5.audit-a'+record.attempt,'查看审查任务'));
    if (record.batch_id) summary.append(journeyLink(poolRoute(record.batch_id),'问题池 · '+record.batch_id));
    if (id && !record.points.some(p=>p.id===id)) {
      summary.append(el('span','attention','本轮未找到指定功能点，已显示此轮列表。'));
    }
    populate();
  };
}

const pairNames = {gpt:'GPT',gemini:'Gemini'};
const pairTitles = {plan:'方案评审',exit:'出口一致性校验'};

// 以当前运行的任务决定席位，不按收到的报告数猜测，旧双席仍需收齐两份报告。
function reviewSeats(view,stage) {
  return Object.keys(pairNames).filter(k=>view.nodes.some(n=>n.id==='3.'+stage+'.'+k));
}

function reviewTitle(view) {
  return reviewSeats(view,'plan').length===2 ? '双模型评审' : 'GPT 单席评审';
}

function reviewParents(view) {
  const edges = {'3.3':['3.plan'], '4':['3.exit']};
  for (const [stage,source] of [['plan','3.sync'],['exit','3.5']]) {
    const key = '3.'+stage;
    edges[key] = reviewSeats(view,stage).map(k=>key+'.'+k);
    for (const seat of edges[key]) edges[seat] = [source];
  }
  return edges;
}

function currentReview(view,stage) {
  const node = id => view.nodes.find(n=>n.id==='3.'+stage+id);
  const verdict = node('')?.progress?.verdict;
  if (!verdict) return;
  return [...view.collab.reviews].reverse().find(r=>r.verdict===verdict && r.stage===stage && r.round===view.collab.round &&
    reviewSeats(view,stage).every(k=>r.reports[k]?.attempt===node('.'+k).attempt));
}

function reviewCounts(issues) {
  const suggestions = issues.filter(i=>i.disposition==='advisory').length;
  const probes = issues.filter(i=>i.category==='empirical').length;
  return '必修 '+(issues.length-suggestions)+(probes ? '（含 '+probes+' 条实测要求）' : '')+' · 建议 '+suggestions;
}

// 桌面通知只在用户主动选择后启用。即使通知不可用，停机原因始终保留在页面上。
function createReviewStatus() {
  const panel = $('review-status'), stop = $('review-stop'), button = $('review-notify');
  const preference = 'auto-chip.review-notify';
  let view, failure = false;
  const fallback = new Map();
  function read(key) {
    if (fallback.has(key)) return fallback.get(key);
    try { return localStorage.getItem(key); } catch { return null; }
  }
  function write(key,value) {
    try { localStorage.setItem(key,value); fallback.delete(key); }
    catch { fallback.set(key,value); }
  }
  function desktop() {
    const supported = typeof Notification==='function' && typeof Notification.requestPermission==='function';
    const denied = supported && Notification.permission==='denied';
    let enabled = supported && Notification.permission==='granted' && read(preference)==='on';
    const {stop_id,limit} = view.collab.review_status;
    const tag = 'auto-chip.review-stop.'+stop_id;
    if (enabled && stop_id && view.run_id && !view.demo && !read(tag)) {
      try {
        // 锁屏不显示项目名、问题内容及证据路径。同一停点的刷新共用通知标识。
        new Notification('Auto-Chip 评审已暂停',{tag,body:limit+' 轮评审已用完，请在监控页查看待处理问题。'});
        write(tag,'sent');
      } catch {
        failure = true;
        enabled = false;
        write(preference,'off');
      }
    }
    button.hidden = !supported || denied || view.demo;
    button.textContent = enabled ? '关闭停机通知' : '开启停机通知';
    button.setAttribute('aria-pressed',String(enabled));
    $('review-notice').textContent = view.demo ? '模拟运行不发通知' :
      denied ? '浏览器已禁止通知，仅在页面提醒' : !supported || failure ? '桌面通知不可用，仅在页面提醒' :
      enabled ? '保持监控页打开，评审超限时通知' : '评审超限时仅在页面提醒';
  }
  button.onclick = async () => {
    failure = false;
    button.disabled = true;
    try {
      const enable = button.getAttribute('aria-pressed')!=='true';
      if (enable && Notification.permission==='default') await Notification.requestPermission();
      write(preference,enable && Notification.permission==='granted' ? 'on' : 'off');
    } catch { failure = true; }
    button.disabled = false;
    if (!panel.hidden) desktop();
  };
  return snapshot => {
    view = snapshot;
    const status = view.collab?.review_status;
    panel.hidden = !status;
    if (!status) return;
    const paired = !!view.collab.reviews;
    const reports = paired ? Object.keys(pairTitles).map(stage=>currentReview(view,stage)).filter(Boolean) : [];
    const node = auditNode(view);
    const audit = node?.status==='DONE' && view.collab.audits.find(a=>a.attempt===node.attempt && a.round===view.collab.round);
    $('review-round').textContent = (paired ? 'GPT 评审 ' : '功能点评审 ')+status.round+'/'+status.limit+' 轮';
    $('review-round').href = paired ? '#collab/reviews' : '#collab/audit';
    $('review-counts').textContent = reports.length ? '方案与出口 · '+reviewCounts(reports.flatMap(r=>r.issues)) : '';
    $('review-audit').hidden = !audit;
    if (audit) $('review-audit').textContent = '独立审查 · 必修 '+audit.points.filter(p=>p.verdict==='FAIL').length+
      ' · 建议 '+audit.points.filter(p=>p.suggestion).length;
    panel.classList.toggle('stopped',!!status.stop_id);
    stop.hidden = !status.stop_id;
    const message = status.stop_id ? view.wait || '已达评审上限，自动重试已停止，请人工处理。' : '';
    if (stop.textContent!==message) stop.textContent = message;
    const report = status.stop_id && view.files?.find(f=>f.path==='documents/人工介入说明.md');
    $('review-report').hidden = !report;
    $('review-report').onclick = report ? ()=>preview(report) : null;
    desktop();
  };
}

// 合成样例按实际轮次回放。方案未通过的那一轮不能显示已运行仿真。
function pairedReplay(view) {
  const rounds = [{'1':'thinking'}], returns = [];
  const review = stage=>Object.fromEntries(reviewSeats(view,stage).map(k=>['3.'+stage+'.'+k,'thinking']));
  if (view.collab.assurance) rounds.push({'2.criteria':'thinking'});
  const loops = view.loops.filter(loop=>loop.kind==='repair' && loop.closed);
  function repair() {
    const loop = loops[returns.length];
    if (loop) returns.push({loop,start:rounds.length,end:rounds.length+loop.steps.length-1});
  }
  for (const {round} of view.collab.messages) {
    rounds.push({'3.1':'writing','3.2':'tool'},{'3.sync':'deciding'});
    const reports = view.collab.reviews.filter(r=>r.round===round);
    const plan = reports.find(r=>r.stage==='plan');
    if (!plan) continue;
    rounds.push(review('plan'),{'3.plan':'deciding'});
    if (plan.verdict==='FAIL') { repair(); continue; }
    const audited = view.collab.audits.some(r=>r.round===round);
    rounds.push({'3.3':'checking'},{'3.4':'testing'});
    const checks = view.collab.assurance?.filter(r=>r.round===round) || [];
    const scenarios = checks.find(r=>r.stage==='scenarios');
    if (scenarios && !scenarios.passed) { repair(); continue; }
    const mutations = checks.filter(r=>r.stage==='mutation');
    for (const run of mutations) rounds.push({'3.mutants':'thinking'},{'3.mutation':'testing'});
    if (mutations.length && !mutations[mutations.length-1].passed) { repair(); continue; }
    rounds.push({[audited ? '3.5.audit' : '3.5.debug']:'thinking'},{'3.5':'deciding'});
    const exit = reports.find(r=>r.stage==='exit');
    if (!exit) { repair(); continue; }
    rounds.push(review('exit'),{'3.exit':'deciding'});
    if (exit.verdict==='FAIL') repair();
  }
  return {rounds,returns};
}

function pairCard(view,stage,record) {
  const gate = '3.'+stage;
  const node = key=>view.nodes.find(n=>n.id===key);
  const card = el('article','cs-card');
  const heading = el('div','cs-head');
  const round = record?.round || view.collab.round;
  const verdict = el('b','',record ? auditVerdict(record.verdict) : node(gate).progress.summary);
  if (record) verdict.dataset.verdict = record.verdict;
  heading.append(el('strong','',pairTitles[stage]),el('span','','协作第 '+round+' 轮'),verdict);
  if (record?.issues.length) heading.append(el('span','',reviewCounts(record.issues)));
  card.append(heading);
  const seats = el('div','pair-seats');
  for (const key of reviewSeats(view,stage)) {
    const name = pairNames[key];
    const seat = node(gate+'.'+key);
    const report = record?.reports[key];
    const status = report?.verdict || seat.progress.verdict;
    const model = report ? report.model : seat.progress.model;
    const row = el('section','');
    const state = el('b','',status ? auditVerdict(status) : labels[seat.status]);
    if (status) state.dataset.verdict = status;
    const meta = el('div','cs-head');
    meta.append(el('strong','',name),state);
    const attempt = report?.attempt || seat.attempt;
    if (report || seat.parts?.[0]?.dispatch) meta.append(journeyLink('#agents/'+seat.id+'-a'+attempt,'任务 a'+attempt));
    row.append(meta,el('p','cs-meta',model ? '实际模型 '+model : '实际模型未确认'));
    seats.append(row);
  }
  card.append(seats);
  const categories = {spec_conflict:'规格冲突', missing_function:'功能缺失', missing_check:'判据缺失',
    unexecutable:'无法执行', empirical:stage==='plan' ? '追加变异实测' : '实测未通过', enhancement:'改进建议'};
  for (const issue of record?.issues || []) {
    const line = el('section','pair-issue');
    const hint = issue.suggested_side==='unknown' ? '待确认' : '建议由'+collabSides[issue.suggested_side]+'处理';
    const advisory = issue.disposition==='advisory';
    line.dataset.disposition = advisory ? 'advisory' : 'required';
    const meta = el('div','cs-head');
    meta.append(el('b','',advisory ? '建议（可选）' : '必修'),
      el('span','',[pairNames[issue.reviewer],issue.severity,categories[issue.category],
        issue.scenario_id,issue.requirement_id,...issue.check_ids,hint].filter(Boolean).join(' · ')));
    line.append(meta,el('p','',issue.problem),el('p','','处理方式　'+issue.action));
    card.append(line);
  }
  return card;
}

function showPairs(view,pane) {
  const records = view.collab.reviews;
  const panel = $('reviews-pane');
  $('reviews-tab').hidden = !records;
  $('reviews-entry').hidden = !records || pane!=='all';
  panel.hidden = pane!=='reviews';
  if (!records) {
    panel.textContent = '此运行没有方案评审和出口校验步骤。';
    return;
  }
  const label = reviewTitle(view);
  $('reviews-tab').textContent = $('reviews-entry').querySelector('strong').textContent = label;
  panel.setAttribute('aria-label',label+'与反馈');
  $('reviews-now').textContent = Object.entries(pairTitles).map(([stage,title])=>
    title+' · '+view.nodes.find(n=>n.id==='3.'+stage).progress.summary).join('　');
  if (panel.hidden) return;
  const title = el('div','cs-head');
  title.append(el('h2','',label),el('span','',reviewSeats(view,'plan').length===2 ?
    'GPT 和 Gemini 分别核对，双方都通过才能继续。' : 'GPT 核对方案与出口。必修项需解决，实测要求由后续验证确认。建议仅记录。'));
  panel.replaceChildren(title);
  if (view.collab.assurance) {
    const results = el('article','cs-card');
    const node = view.nodes.find(n=>n.id==='3.mutation');
    results.append(el('strong','','必测场景与变异测试'));
    if (node) results.append(el('p','cs-meta','本轮变异测试 · '+node.progress.summary));
    for (const check of [...view.collab.assurance].reverse()) {
      const row = el('div','cs-head');
      const status = el('b','',check.passed ? '通过' : '未通过 · '+check.failures+' 项问题');
      status.dataset.verdict = check.passed ? 'PASS' : 'FAIL';
      row.append(el('span','','第 '+check.round+' 轮 · '+(check.stage==='mutation' ? '变异测试' : '场景实测')),status);
      results.append(row);
    }
    panel.append(results);
  }
  const current = new Set();
  for (const stage of Object.keys(pairTitles)) {
    const record = currentReview(view,stage);
    if (record) current.add(record);
    panel.append(pairCard(view,stage,record));
  }
  const history = records.filter(r=>!current.has(r)).reverse();
  if (history.length) {
    panel.append(el('h2','','历史评审与反馈'));
    for (const record of history) panel.append(pairCard(view,record.stage,record));
  }
}

function createCollaboration() {
  const page = $('collab-view'), chat = $('collab-chat'), board = $('collab-board'), pool = $('collab-pool');
  const select = $('pool-batch'), bottom = $('chat-new');
  const audit = createAuditView();
  const hierarchy = createHierarchyView();
  let run, version, lastBatch, lastTarget;
  const atEnd = () => chat.scrollHeight-chat.scrollTop-chat.clientHeight < 32;
  const follow = () => { chat.scrollTop = chat.scrollHeight; bottom.hidden = true; };
  chat.onscroll = () => { if (atEnd()) bottom.hidden = true; };
  bottom.onclick = follow;
  select.onchange = () => { location.hash = poolRoute(select.value); };

  function sync() {
    if (!data) return;
    const enabled = isCollaborative(data.flow), layered = data.flow==='hierarchical';
    hierarchy.sync(demoTimer ? latest : data);
    $('collab-tab').hidden = !enabled;
    $('collab-entry').hidden = !enabled || layered || $('workflow').hidden || !!demoTimer;
    if (!enabled) return;
    const book = (demoTimer ? latest : data).collab;
    const space = book.workspace || {seq:0,events:[],board:{},pool:[],blocked:[]};
    const key = JSON.stringify([data.run_id,data.updated,space.seq,space.live,data.hierarchy?.routes,location.hash,!!demoTimer]);
    if (version===key) return;
    const reset = run !== data.run_id;
    run = data.run_id;
    version = key;
    if (reset) {
      lastBatch = lastTarget = null;
      for (const scroll of [chat,board,pool]) scroll.replaceChildren();
    }
    const entries = Object.values(space.board);
    const complete = entries.filter(r=>r.confirmed.length===2).length;
    const chatRows = space.events.filter(e=>e.op==='send');
    const batches = [...new Set(space.pool.map(i=>i.batch_id))];
    $('collab-now').textContent = space.blocked.length ? space.blocked.length+' 项待协调' :
      space.live ? '实时更新' : '第 '+book.round+' 轮';
    $('collab-counts').textContent = '聊天 '+chatRows.length+'　白板确认 '+complete+'/'+entries.length+'　问题池 '+batches.length+' 批'+
      (auditNode(data) ? '　审查 '+(book.audits?.length || 0)+' 次' : '');
    $('collab-entry').classList.toggle('attention',!!space.blocked.length);
    if (page.hidden) return;
    const [,pane='all',batch,target] = location.hash.split('/');
    page.dataset.pane = pane;
    $('audit-tab').textContent = layered ? '总审查' : '独立审查';
    const auditTitle = layered ? '顶层功能点总审查' : '独立功能点审查';
    $('audit-entry').querySelector('strong').textContent = $('audit-pane').querySelector('h2').textContent = auditTitle;
    $('audit-pane').setAttribute('aria-label',auditTitle);
    audit(demoTimer ? latest : data,pane,batch,target);
    showPairs(demoTimer ? latest : data,pane);
    for (const link of $('collab-tabs').children) {
      if (link.hash===('#collab'+(pane==='all' ? '' : '/'+pane))) link.setAttribute('aria-current','page');
      else link.removeAttribute('aria-current');
    }
    $('collab-source').textContent = pane==='units' ? '模块与集成进度 · 只读' :
      (demoTimer ? '整次模拟运行' : space.live ? '实时记录' : '检查点记录')+
      (layered ? ' · 顶层集成' : '')+' · 第 '+book.round+' 轮 · 只读';
    const blocked = $('collab-blocked');
    blocked.hidden = !space.blocked.length;
    blocked.textContent = space.blocked.length ? (layered ? '集成侧待协调　' : '待协调　')+space.blocked.join('　·　') : '';
    $('chat-count').textContent = chatRows.length+' 条';
    $('board-count').textContent = complete+'/'+entries.length+' 双方确认';
    if (pane==='chat' || pane==='all') {
      const newChat = reset || !chat.childElementCount || atEnd();
      const newMessage = chat.lastElementChild?.dataset.seq !== String(chatRows.at(-1)?.seq);
      updateCollabList(chat,chatRows,e=>e.seq,chatMessage,'暂无聊天消息。双方发送消息后会在这里显示。');
      if (newChat) follow();
      else if (newMessage) bottom.hidden = false;
    }
    if (pane==='board' || pane==='all') {
      const boardRows = entries.map(row=>({row,events:space.events.filter(e=>e.key===row.key)}));
      updateCollabList(board,boardRows,t=>t.row.key,boardEntry,'白板暂无内容。可在这里查看接口约定及双方确认的版本。');
    }
    if (pane!=='pool' && pane!=='all') return;
    const ids = JSON.stringify(batches);
    if (select.dataset.ids!==ids) {
      select.dataset.ids = ids;
      select.replaceChildren(...batches.map((id,i)=>new Option('第 '+(i+1)+' 批 · '+
        (space.pool.some(item=>item.batch_id===id && item.origin==='audit') ? '独立审查 · ' : '')+id,id)).reverse());
    }
    select.parentElement.hidden = !batches.length;
    const selected = batch || space.batch_id || batches.at(-1);
    select.value = selected || '';
    const rows = space.pool.filter(i=>i.batch_id===selected).map(row=>({row,
      routes:layered ? issueRoutes(data.hierarchy.routes,row) : undefined,
      events:space.events.filter(e=>e.batch_id===row.batch_id && e.issue_id===row.issue_id)}));
    const passed = rows.filter(item=>item.row.status==='verified').length;
    $('pool-count').textContent = rows.length ? '本批复验通过 '+passed+'/'+rows.length : '暂无批次';
    if (selected!==lastBatch) pool.replaceChildren();
    updateCollabList(pool,rows,t=>t.row.issue_id,issueEntry,batch ? '此批次没有可用的问题记录。' : '尚无问题批次。问题提交后，在这里查看双方认领与复验进度。');
    if (selected!==lastBatch) pool.scrollTop = 0;
    const focusKey = selected+'/'+target;
    for (const entry of pool.children) {
      const focus = !!target && entry.dataset.issueId===target;
      entry.classList.toggle('cs-focused',focus);
      if (focus && lastTarget!==focusKey) {
        const details = entry.querySelector('details');
        if (details) details.open = true;
        pool.scrollTop += entry.getBoundingClientRect().top-pool.getBoundingClientRect().top-8;
      }
    }
    lastBatch = selected;
    lastTarget = focusKey;
  }
  return {sync};
}
