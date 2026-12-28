'use strict';

const $ = id => document.getElementById(id);
// 工作流链接重新加载页面。每个标签页固定一个已登记的 Block，所有详情 API 都按它取数。
const monitorKey = new URLSearchParams(location.search).get('block');
async function monitorFetch(path, options) {
  const suffix = monitorKey===null ? '' : '?block='+encodeURIComponent(monitorKey);
  return await fetch(path+suffix, options);
}

const svgNS = 'http://www.w3.org/2000/svg';
const labels = {
  NOT_STARTED: '尚未运行', READY: '待执行', RUNNING: '执行中', PAUSED: '已暂停',
  NEEDS_HUMAN: '等待人工处理', COMPLETE: '流程完成', WAITING: '等待人工处理',
  AWAITING_PEER: '等待另一侧评审', DONE: '已完成', PENDING: '未开始',
  PARTIAL: '部分完成', SKIPPED: '已跳过', BLOCKED: '受阻', FAIL: '执行失败',
  INFRA_ERROR: '环境异常', REUSED: '复用已批准结论',
};
const collabParents = {
  '3.1':['1'], '3.2':['1'], '3.sync':['3.1','3.2'], '3.3':['3.sync'],
  '3.4':['3.3'], '3.5.debug':['3.4'], '3.5':['3.5.debug'], '4':['3.5'],
};
const auditedParents = {...collabParents, '3.5.audit':['3.4'], '3.5':['3.5.debug','3.5.audit']};
const assuranceParents = {
  '2.criteria':['1'], '3.1':['2.criteria'], '3.2':['2.criteria'],
  '3.mutants':['3.4'], '3.mutation':['3.mutants'], '3.5.audit':['3.mutation'],
};
const dualParents = {
  '2.1': ['1'], '2.2': ['1'], '2.3': ['2.1', '2.2'],
  '3.1': ['2.3'], '3.2': ['2.3'],
  '3.3': ['3.1', '3.2'], '3.4': ['3.3'], '3.5': ['3.4'], '4': ['3.5'],
};
const legacyParents = {
  ...dualParents, '2.4': ['2.3'], '2.5': ['2.3'], '3.1': ['2.4'], '3.2': ['2.5'],
};
const parents = {
  ...legacyParents, '2.3.judge': ['2.3'], '2.4': ['2.3.judge'], '2.5': ['2.3.judge'],
  '2.6': ['2.4', '2.5'], '3.1': ['2.6'], '3.2': ['2.6'],
};
const single = ['1', '2.split', '2.units', '2.criteria', '2.3', '2.3.judge', '2.6', '3.sync', '3.plan',
  '3.3', '3.4', '3.mutants', '3.mutation', '3.5.debug', '3.5', '3.exit', '4'];
const settled = state => state === 'DONE' || state === 'REUSED';
const hasAudit = snapshot => snapshot.nodes.some(n => n.id === '2.6');
const authorRoles = ['planner','criteria','design','verification','mutants','debug','auditor','gpt','gemini'];
const byActor = snapshot => snapshot.flow==='dual' || isCollaborative(snapshot.flow);
const handoffLabels = {
  '2.3.request':'验证提需', '2.3.offer':'设计回应', '2.3.confirm':'验证确认',
  '3.5.check':'验证归因', '3.5':'调度器复核',
};
function actorOf(task) {
  return data.nodes.flatMap(n => n.parts || []).find(p => p.task === task)?.actor;
}
function authorSteps(author) {
  return data.nodes.flatMap(n => n.parts || []).filter(p => p.actor === author);
}
function startsOf(parts) {
  return parts.reduce((sum, p) => sum + p.starts, 0);
}
function stepLabel(id) {
  return id === '2.3.judge' ? '2.3 出口' : id;
}
const phases = {
  processing:'处理中', thinking:'思考中', dispatched:'已派发', tool:'运行工具',
  writing:'写文件', output:'输出中', collecting:'待收件', checking:'自检中',
  testing:'回归中', packing:'打包中', deciding:'汇总中', error:'作业异常',
  sending:'发送中',
};
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
let data, selected = null, kind = 'all', loading = false, openFile = null;
let latest, demoTimer = null;
let roundIndex = -1, traceTimer = null;

function phase(n) {
  if (n.status !== 'RUNNING') return '';
  const actions = Object.values(n.activity || {});
  if (actions.includes('error')) return 'error';
  if (new Set(actions).size > 1) return 'processing';
  return actions[0] || 'processing';
}

function el(tag, className, text) {
  const elem = document.createElement(tag);
  if (className) elem.className = className;
  if (text !== undefined) elem.textContent = text;
  return elem;
}

function icon(id) {
  const svg = document.createElementNS(svgNS, 'svg');
  const use = document.createElementNS(svgNS, 'use');
  use.setAttribute('href', '#' + id);
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}

function summary() {
  const {block, status, run_id, updated, nodes, acceptance} = data;
  const dual = data.flow === 'dual', collab = isCollaborative(data.flow), hierarchical = data.flow==='hierarchical';
  const legacy = !byActor(data) && !hasAudit(data);
  const classes = document.documentElement.classList;
  const audited = collab && !!auditNode(data);
  const paired = !!data.collab?.reviews;
  const twoReviewers = paired && reviewSeats(data,'plan').length===2;
  const assured = !!data.collab?.assurance;
  if (classes.contains('legacy') !== legacy || classes.contains('dual') !== dual ||
      classes.contains('two-reviewers') !== twoReviewers || classes.contains('paired') !== paired ||
      classes.contains('assured') !== assured ||
      classes.contains('collab') !== collab || classes.contains('audited') !== audited ||
      classes.contains('hierarchical') !== hierarchical) {
    classes.toggle('legacy', legacy);
    classes.toggle('dual', dual);
    classes.toggle('collab', collab);
    classes.toggle('hierarchical', hierarchical);
    classes.toggle('audited', audited);
    classes.toggle('paired', paired);
    classes.toggle('two-reviewers', twoReviewers);
    classes.toggle('assured', assured);
    $('graph').querySelectorAll('.node').forEach(button => button.remove());
  }
  $('flow-name').hidden = false;
  $('infinity-route').hidden = !data.infinity;
  if(data.infinity)$('infinity-route').href = '/#space'+(monitorKey?'/'+encodeURIComponent(monitorKey):'');
  $('flow-name').textContent = data.retired ? '流程已移除' :
    hierarchical ? (data.hierarchy.legacy ? 'hierarchical · 历史记录' : 'hierarchical · 分层协作') :
    collab ? 'collab · 协作' : dual ? 'dual · 历史记录' : 'classic · 独立评审';
  if (data.workflow_id && data.workflow_id !== data.flow && !data.retired) {
    $('flow-name').textContent = data.infinity?'Infinity · 验收依赖':data.workflow_id+' · '+data.flow;
  }
  const timing = collab ? '协作时间轴' : dual ? '双 Agent 时间轴' : '评审时间轴';
  $('pair-timing').lastChild.textContent = timing;
  $('timing-title').textContent = $('review-link').textContent = timing;
  $('review-view').setAttribute('aria-label', timing);
  $('workflow').classList.toggle('completed', status === 'COMPLETE');
  document.title = block + ' · Auto-Chip';
  $('block').textContent = block;
  $('status').hidden = false;
  $('status').dataset.state = status;
  $('status').textContent = demoTimer ? '动效演示' : data.spec_wait ? 'SPEC 待用户决策' :
    data.plan_ready ? (hierarchical ? '子模块通过 · 待集成' :
      paired ? '双方 Ready · 待方案评审' : collab ? '双方 Ready · 待继续' : dual ? '已对齐 · 待继续' : '方案已冻结 · 待继续') :
    status === 'READY' ? '待继续' : labels[status] || status;
  $('demo').hidden = !data.demo;
  $('replay').hidden = !latest.demo || latest.status !== 'COMPLETE';
  $('replay').replaceChildren(icon(demoTimer ? 'stop' : 'play'), demoTimer ? '结束演示' : '播放动效');
  $('run-id').textContent = run_id || '等待首个检查点';
  $('time-box').hidden = !updated || !!demoTimer;
  if (updated) {
    $('time').textContent = '检查点 ' + new Date(updated).toLocaleString('zh-CN', {
      month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false,
    });
  }
  const counted = nodes.filter(n => !collab || n.status !== 'SKIPPED');
  $('done').textContent = counted.filter(n => settled(n.status)).length;
  $('total').textContent = counted.length;
  $('total').parentNode.title = collab ? '已完成步骤 / 本轮步骤（不含跳过）' : '已完成和已复用的步骤 / 全部步骤';
  $('reuse-key').hidden = !nodes.some(n => n.status === 'REUSED');
  const current = nodes.filter(n => ['RUNNING', 'WAITING'].includes(n.status));
  const next = nodes.filter(n => ['READY', 'PARTIAL'].includes(n.status));
  const list = current.length ? current : next;
  let detail = '已完成步骤';
  if (status === 'COMPLETE') {
    detail = {PASS:'验收通过 · PASS', FAIL:'验收未通过 · FAIL'}[acceptance] || '暂无验收结论';
  } else if (list.length && status !== 'PAUSED') {
    detail = (current.length ? '' : '下一步  ') + list.map(n => stepLabel(n.id) + ' ' + n.title).join(' / ');
    if (list.length === 1 && phase(list[0])) detail += ' · ' + phases[phase(list[0])];
  }
  $('detail').textContent = detail;
  $('detail').dataset.state = acceptance || '';
  $('segments').replaceChildren(...counted.map(n => {
    const bar = el('i');
    bar.dataset.state = n.status;
    bar.dataset.phase = phase(n);
    bar.title = nodeDescription(n);
    return bar;
  }));
}

function nodeDescription(n) {
  const summary = n.progress?.summary;
  return stepLabel(n.id) + ' ' + n.title + ' · ' + (phases[phase(n)] || labels[n.status]) +
    (summary ? ' · ' + summary : '') + ' · a' + n.attempt;
}

function metric(n) {
  const line = el('span', 'metric');
  if (n.parts?.length > 1 && !['WAITING','BLOCKED','SKIPPED','FAIL','INFRA_ERROR'].includes(n.status)) {
    line.classList.add('sequence');
    for (const part of n.parts) {
      if (line.childNodes.length) line.append(icon('arrow'));
      const gate = part.task === '3.5' && n.status === 'DONE';
      const stage = el('span','',gate ? n.progress.summary : handoffLabels[part.task]);
      stage.dataset.actor = part.actor;
      stage.dataset.state = part.status;
      line.append(stage);
    }
    return line;
  }
  const summary = n.progress?.summary || labels[n.status];
  for (const part of summary.split(/(\d+(?:\.\d+)?%|\d+\/\d+|\d+)/)) {
    if (part) line.append(/^\d/.test(part) ? el('strong', '', part) : part);
  }
  return line;
}

const purposes = {
  '1': '核对规格和约束，记录缺失项，固定本轮输入。',
  '2.1': '起草详细设计方案。返修时沿用上一版，先收到意见的一侧可先改。',
  '2.2': '将需求映射到检查点。功能组合或接口有变化时，增量更新验证方案和验收矩阵。',
  '2.3': '收齐两侧方案后，验证提需、设计回应、验证确认。不一致时退回一侧或双方修改，再对齐。',
  '2.3.judge': '独立核对功能与接口。可要求返修，或选择双侧、仅设计、仅验证评审。涉及 SPEC 变更时交给用户。',
  '2.4': '独立评审设计方案、接口约定和设计侧问题。',
  '2.5': '检查验证方案能否覆盖需求，核对验收标准。',
  '2.6': '两组结论都有效后，对照全部输入核对两份终稿。偏差发回方案阶段，涉及 SPEC 变更时等待用户决定。',
  '3.1': '依据获批方案编写 RTL，按评审意见修复设计。',
  '3.2': '实现测试平台、激励、检查器和覆盖率采集。',
  '3.3': '编译工程，检查接口连接和验证环境的检错能力。',
  '3.4': '执行仿真回归，统计检查点结果和覆盖率。',
  '3.5': '综合执行证据和评审意见，决定交付、补证或返工。',
  '4': '核对冻结版本，整理验收结论和交付清单。',
};
const dualPurposes = {
  ...purposes,
  '2.1': '设计 Agent 根据 SPEC 编写详细设计方案和首版 RTL。',
  '2.2': '验证 Agent 根据 SPEC 编写验证方案、验收矩阵和首版 TB。',
  '3.1': '原设计 Agent 按对齐结果定稿 RTL，并负责后续设计修复。',
  '3.2': '原验证 Agent 按对齐结果定稿 TB，并负责后续验证修复。',
  '3.5': '验证 Agent 根据执行证据归因，调度器复核验收门槛，决定交付、补证或返修。',
};
const tip = $('step-tip');
let tipAnchor = null, tipTimer;

function hideTip() {
  clearTimeout(tipTimer);
  tipAnchor?.removeAttribute('aria-describedby');
  tipAnchor = null;
  tip.hidden = true;
}

function updateTip() {
  if (!tipAnchor) return;
  const n = data.nodes.find(item => item.id === tipAnchor.dataset.step);
  if (!n || $('preview').open) return hideTip();
  const files = data.files.filter(f => f.node === n.id).sort(fileOrder);
  $('tip-title').textContent = stepLabel(n.id) + '  ' + n.title;
  $('tip-status').dataset.state = n.status;
  $('tip-status').dataset.phase = phase(n);
  $('tip-status').textContent = phases[phase(n)] || labels[n.status];
  $('tip-purpose').textContent = isCollaborative(data.flow) ? n.progress?.detail && !['3.3','3.4','4'].includes(n.id)
    ? n.progress.detail : purposes[n.id] : data.flow === 'dual' ? dualPurposes[n.id] :
    n.id === '2.3' && !hasAudit(data) ? '双方确认观测信号、采样时机和接口约定。' : purposes[n.id];
  const progress = n.progress || {};
  const result = ['3.3','3.4'].includes(n.id) ? progress.detail : '';
  const reason = n.status === 'WAITING' && data.wait;
  $('tip-result').textContent = reason || [result || progress.summary,
    n.id === '4' && progress.detail].filter(Boolean).join('。');
  const totals = stats?.stepSummary(n.id);
  $('tip-stats').hidden = !totals;
  $('tip-stats').textContent = totals || '';
  const trip = routeSteps();
  $('tip-loop').hidden = !trip.some(group => group.includes(n.id));
  if (!$('tip-loop').hidden) {
    $('tip-loop').textContent = $('round').textContent + ' · ' + $('loop-kind').textContent +
      '　' + trip.map(group => group.map(stepLabel).join(' / ')).join(' → ');
  }
  $('tip-files').hidden = !files.length;
  $('tip-names').textContent = files.slice(0, 2).map(f => f.name).join('、') +
    (files.length > 2 ? ' 等 ' + files.length + ' 份文件' : '');

  tip.hidden = false;
  const box = tipAnchor.getBoundingClientRect();
  const w = tip.offsetWidth, h = tip.offsetHeight, gap = 12;
  const vw = document.documentElement.clientWidth, vh = window.innerHeight;
  let x = box.right + gap, y = box.top + (box.height - h) / 2;
  if (x + w + gap > vw) {
    x = box.left - gap - w;
    if (x < gap) {
      x = box.left + (box.width - w) / 2;
      y = box.top >= h + 2 * gap ? box.top - h - gap : box.bottom + gap;
    }
  }
  tip.style.left = Math.max(gap, Math.min(x, vw - w - gap)) + 'px';
  tip.style.top = Math.max(gap, Math.min(y, vh - h - gap)) + 'px';
}

function bindTip(button) {
  function show() {
    hideTip();
    tipAnchor = button;
    updateTip();
    button.setAttribute('aria-describedby', tip.id);
  }
  button.onpointerenter = event => {
    if (event.pointerType === 'touch') return;
    hideTip();
    tipTimer = setTimeout(show, 160);
  };
  button.onpointerleave = hideTip;
  button.onfocus = () => { if (button.matches(':focus-visible')) show(); };
  button.onblur = hideTip;
}

document.addEventListener('keydown', event => { if (event.key === 'Escape') hideTip(); });
window.addEventListener('blur', hideTip);
window.addEventListener('scroll', hideTip, {passive:true});
window.addEventListener('resize', updateTip);

function currentLoop() {
  return data.loops?.[roundIndex];
}

function routeSteps() {
  const loop = currentLoop();
  if (!loop) return [];
  const origins = [...new Set(loop.edges.map(([source]) => source))];
  return [origins, ...loop.steps];
}

function loopName(loop) {
  if (data.flow==='hierarchical' && loop.kind==='repair') {
    return loop.edges.some(edge=>edge[1]==='2.units') ? '模块回派' : '集成修复';
  }
  if (loop.origin==='audit') return '审查返修';
  if (loop.origin==='plan') return '方案评审返修';
  if (loop.origin==='exit') return '出口校验返修';
  if (loop.batch_id) return '同批返修';
  if (isCollaborative(data.flow) && loop.kind === 'supplement') return '环境补跑';
  const targets = new Set(loop.edges.map(edge => edge[1]));
  if (loop.kind === 'revise') {
    const from = loop.edges[0][0];
    return {'2.3':'对齐返修', '2.3.judge':'判断退回', '2.6':'终检返修'}[from] ||
      (targets.size > 1 ? '双侧修订' : {'2.1':'设计修订','2.2':'验证修订','2.3':'重新对齐'}[loop.edges[0][1]]);
  }
  if (loop.kind === 'repair') {
    return targets.size > 1 ? '双侧修复' : targets.has('3.1') ? '设计修复' : '验证修复';
  }
  return {supplement:'补充证据', recheck:data.flow === 'dual' ? '验证侧复核' : '原组复核',
    seeds:'追加种子', manual:'人工回退'}[loop.kind];
}

function loopBar() {
  const loop = currentLoop();
  $('loop').hidden = !loop;
  if (!loop) return;
  $('trace').hidden = !!demoTimer;
  $('compare-loop').hidden = !!demoTimer;
  const total = data.loops.length;
  $('earlier').hidden = $('later').hidden = total < 2;
  $('earlier').disabled = roundIndex === 0;
  $('later').disabled = roundIndex === total - 1;
  $('round').textContent = '第 ' + (roundIndex + 1) + (total > 1 ? '/' + total : '') + ' 轮';
  $('loop-kind').textContent = loopName(loop);
  const completed = loop.kind === 'seeds' ? '已重跑' : isCollaborative(data.flow) ? '已重验' : data.flow === 'dual' ? '已复核' :
    ['1','2.3','2.3.judge','2.6'].includes(loop.edges[0][0]) ? '已复查' : '已复评';
  $('loop-status').textContent = loop.closed ? completed :
    data.status === 'RUNNING' ? '进行中' : '未结束';
  $('route').replaceChildren();
  const trip = routeSteps();
  $('loop-kind').title = trip.map(group => group.map(stepLabel).join(' / ')).join(' → ');
  trip.forEach((group, i) => {
    const step = el('span', '', group.map(stepLabel).join(' / '));
    step.title = group.map(id => data.nodes.find(n => n.id === id).title).join('、');
    if (i) $('route').append(icon('arrow'));
    if (!loop.closed && i === trip.length - 1) step.className = 'current';
    $('route').append(step);
  });
  $('route').scrollLeft = loop.closed ? 0 : $('route').scrollWidth;
}

function changeRound(delta) {
  roundIndex += delta;
  if ($('comparison').open) history.replaceState(null,'','#loop-' + (roundIndex+1));
  graph();
  insights.sync();
}

function authors(dual) {
  $('authors').hidden = $('pair-timing').hidden = !dual;
  if (!dual) return;
  for (const control of $('authors').children) {
    const author = control.dataset.author;
    const parts = authorSteps(author);
    control.hidden = !parts.length;
    if (control.hidden) continue;
    const scoped = {design:'集成设计',verification:'黑盒验证',auditor:'总审查'};
    if (scoped[author]) control.childNodes[1].textContent =
      (data.flow==='hierarchical' ? scoped[author] : author==='auditor' ? '独立审查' : DUAL_ACTOR_NAMES[author])+' ';
    const total = startsOf(parts);
    const label = DUAL_ACTOR_NAMES[author] + ' · 已启动 ' + total + ' 次任务，查看本侧步骤和文件';
    control.title = label;
    control.setAttribute('aria-label',label);
    control.setAttribute('aria-pressed', selected === author);
    control.classList.toggle('active', parts.some(p => p.status === 'RUNNING') && data.status === 'RUNNING');
    control.querySelector('small').textContent = total + ' 次';
    control.onclick = () => selectNode(selected === author ? null : author);
  }
}

$('earlier').onclick = () => changeRound(-1);
$('later').onclick = () => changeRound(1);

function graph() {
  stopTrace();
  loopBar();
  const dual = data.flow === 'dual', collab = data.flow === 'collab';
  const hierarchical = data.flow === 'hierarchical';
  authors(byActor(data));
  for (const [i, stage] of document.querySelectorAll('.stages div').entries()) {
    if (i === 1) {
      stage.firstElementChild.textContent = dual ? 'STAGE 02+03' : 'STAGE 02';
      stage.lastChild.textContent = hierarchical ? '拆分与子模块' : dual ? '双 Agent 协作' :
        data.collab?.assurance ? '必测场景' : '方案与评审';
    }
    if (i === 2) {
      stage.firstElementChild.textContent = collab && !data.collab?.assurance ? 'STAGE 02+03' : 'STAGE 03';
      stage.lastChild.textContent = hierarchical ? '顶层集成' : collab ? '协作与仿真' : '实现与验证';
    }
    stage.hidden = (dual && i === 2) || (collab && !data.collab?.assurance && i === 1);
    stage.classList.toggle('current', data.nodes.some(n =>
      (Number(n.id[0]) === i + 1 || (dual && i === 1 && n.id[0] === '3')) &&
      ['RUNNING', 'WAITING'].includes(n.status)));
  }
  for (const n of data.nodes) {
    let button = $('step-' + n.id);
    const branch = auditNode(data) && ['3.5.debug','3.5.audit'].includes(n.id);
    const seat = pairedTask(n.id) && n.id.split('.').length===3;
    if (!button) {
      const parallel = branch || (seat && reviewSeats(data,n.id.split('.')[1]).length===2);
      button = el('button', parallel ? 'node branch' : seat || single.includes(n.id) ? 'node single' : 'node');
      button.id = 'step-' + n.id;
      button.dataset.step = n.id;
      bindTip(button);
      button.onclick = () => {
        hideTip();
        selectNode(selected === n.id ? null : n.id);
      };
      $('graph').append(button);
    }
    const count = data.files.filter(f => f.node === n.id).length;
    const state = el('span', 'state-icon');
    const auditFailed = n.progress?.verdict==='FAIL' || n.id==='3.5.audit' && n.status==='DONE' &&
      data.collab.audits?.find(a=>a.attempt===n.attempt)?.verdict==='FAIL';
    button.classList.toggle('audit-failed',!!auditFailed);
    const action = phase(n);
    if (action) state.append(el('i'), el('i'), el('i'));
    if (auditFailed) state.textContent = '!';
    else if (n.status === 'DONE') state.append(icon('check'));
    if (n.status === 'REUSED') state.append(icon('cycle'));
    if (['WAITING','BLOCKED','FAIL','INFRA_ERROR'].includes(n.status)) state.textContent = '!';
    if (n.status === 'SKIPPED') state.textContent = '–';
    if (['PAUSED','AWAITING_PEER'].includes(n.status)) state.textContent = 'Ⅱ';
    const actors = [...new Set((n.parts || []).map(p => p.actor))];
    const owner = actors.map(a => DUAL_ACTOR_NAMES[a]).join('、');
    const desc = (owner ? owner + ' · ' : '') + nodeDescription(n) + ' · ' + count + ' 个文件';
    const targeted = authorRoles.includes(selected) && actors.includes(selected);
    button.dataset.actor = targeted ? selected : actors.length === 1 ? actors[0] : '';
    button.classList.toggle('involved', targeted);
    button.classList.toggle('outside', authorRoles.includes(selected) && !targeted);
    button.setAttribute('aria-label', desc);
    button.setAttribute('aria-pressed', selected === n.id);
    button.dataset.state = n.status;
    button.dataset.phase = action;
    const title = branch ? (n.id==='3.5.debug' ? 'Debug' : hierarchical ? '总审查' : '独立审查') : n.title;
    button.replaceChildren(state, el('small', '', seat ? n.id.split('.').slice(0,2).join('.') : stepLabel(n.id)), el('b', '', title));
    if (action) {
      button.append(el('span', 'action', phases[action]));
    } else if (['FAIL', 'INFRA_ERROR', 'SKIPPED', 'BLOCKED', 'AWAITING_PEER'].includes(n.status)) {
      const short = {FAIL:'失败', INFRA_ERROR:'异常', SKIPPED:'跳过', BLOCKED:'受阻', AWAITING_PEER:'等对侧'};
      button.append(el('span', 'artifacts exception', short[n.status]));
    } else if (count) {
      const box = el('span', 'artifacts');
      box.append(icon('file'), String(count));
      button.append(box);
    }
    button.append(metric(n));
  }
  drawEdges();
  updateTip();
}

function svgPart(tag, className, attrs) {
  const part = document.createElementNS(svgNS, tag);
  part.classList.add(className);
  for (const [key, value] of Object.entries(attrs)) part.setAttribute(key, value);
  return part;
}

// 沿卡片的外侧返回，跨左右分支时从评审卡上方穿过。自复核只绕本卡。
function drawReturns(bounds, edges) {
  const loop = currentLoop();
  if (!loop) return;
  const tags = new Set();
  for (const [source, target] of loop.edges) {
    const a = $('step-' + source).getBoundingClientRect();
    const b = $('step-' + target).getBoundingClientRect();
    const right = ['2.2','2.5','3.2'].includes(single.includes(target) ? source : target);
    const dir = right ? -1 : 1;
    const rail = right ? bounds.width - 3 : 3;
    const cross = !single.includes(source) && right !== (source === '2.5');
    const self = source === target;
    const x = (cross ? a.left + a.width / 2 : right ? a.right : a.left) - bounds.left;
    const y = (cross ? a.top - 3 : a.top + a.height / 2) - bounds.top + (self ? 10 : 0);
    const end = (right ? b.right : b.left) - bounds.left - 2 * dir;
    const top = b.top + b.height / 2 - bounds.top - (self ? 10 : 0);
    const r = Math.min(10, Math.abs(end - rail) - 3, (y - top) / 2);
    const start = cross ? y + 3 : y;
    const turn = rail + dir*r;
    const d = `M${x} ${start} V${y} H${turn} Q${rail} ${y} ${rail} ${y-r} ` +
      `V${top+r} Q${rail} ${top} ${turn} ${top} H${end}`;
    const line = svgPart('path','return',{d});
    line.dataset.source = source;
    line.dataset.target = target;
    if (!loop.closed && data.status === 'RUNNING') line.classList.add('active');
    if (!loop.closed && $('step-' + target).dataset.state === 'RUNNING') line.classList.add('live');
    edges.push(line, svgPart('circle','rail-dot',{cx:x, cy:start, r:2.7}),
      svgPart('path','arrowhead',{d:`M${end-dir*5} ${top-4} L${end} ${top} l${-dir*5} 4`}));
    if (!cross && Math.abs(x-rail) > 94 && !tags.has(source)) {
      const cx = (x+rail)/2;
      const label = svgPart('text','rail-text',{x:cx, y:y+4});
      label.textContent = loopName(loop);
      edges.push(svgPart('rect','rail-tag',{x:cx-32,y:y-11,width:64,height:22,rx:6}), label);
      tags.add(source);
    }
  }
}

function drawCollab(bounds, edges) {
  const rect = id => $('step-'+id).getBoundingClientRect();
  const design = rect('3.1'), verification = rect('3.2');
  const left = design.right-bounds.left+4, right = verification.left-bounds.left-4;
  const mid = design.top+design.height/2-bounds.top;
  // 双方通过同步点交换意见，交流次数和返修批次分开统计。
  edges.push(svgPart('path','exchange-arrow',{d:
    'M'+left+' '+(mid-3)+' H'+right+' l-4 -3 M'+right+' '+(mid+3)+' H'+left+' l4 3'}));
  const skipped = id => $('step-'+id).dataset.state === 'SKIPPED';
  const source = skipped('3.4') ? '3.3' : '3.4';
  const target = skipped('3.4') && !skipped('3.5.debug') ? '3.5.debug' : '3.5';
  const from = rect(source), to = rect(target);
  // 有独立审查时，达标和未达标各走一侧。只有构建失败或环境异常才绕行。
  if (auditNode(data)) {
    if (!skipped('3.4') && !(skipped('3.5.debug') && skipped('3.5.audit'))) return;
    const left = from.left-bounds.left+12, x = bounds.width/2;
    const end = to.left-bounds.left+to.width/2;
    const y = from.bottom-bounds.top, bottom = to.top-bounds.top;
    const path = skipped('3.4') || data.collab?.assurance ?
      'M'+left+' '+y+' v6 H10 V'+(bottom-8)+' H'+end+' V'+bottom :
      'M'+x+' '+y+' V'+bottom;
    const line = svgPart('path','bypass',{d:path});
    line.dataset.source = source;
    line.dataset.target = target;
    line.classList.add('linked');
    edges.push(line);
    return;
  }
  const skip = skipped('3.5.debug') || skipped('3.4');
  const x = from.right-bounds.left-13, end = to.right-bounds.left-12;
  const y = from.bottom-bounds.top, bottom = to.top-bounds.top;
  const rail = Math.min(bounds.width-13, rect(skipped('3.4') ? '3.4' : '3.5.debug').right-bounds.left+28);
  const bypass = svgPart('path','bypass',{d:
    'M'+x+' '+y+' v6 H'+rail+' V'+(bottom-6)+' H'+end+' V'+bottom});
  bypass.dataset.source = source;
  bypass.dataset.target = target;
  if (skip) bypass.classList.add('linked');
  const label = svgPart('text','bypass-label',{x:rail+17,y:(y+bottom)/2+4});
  label.textContent = $('step-'+source).dataset.state === 'INFRA_ERROR' ? '异常' : skipped('3.4') ? '失败' : '通过';
  edges.push(bypass);
  if (rail+36 < bounds.width) edges.push(label);
}

// 紧凑流程图和无限画布共用同一套依赖关系，按当前检查点选取流程版本。
function workflowParents(view) {
  const audited = isCollaborative(view.flow) && !!auditNode(view);
  const base = {...(audited ? auditedParents : collabParents), ...(view.collab?.reviews ? reviewParents(view) : {}),
    ...(view.collab?.assurance ? assuranceParents : {})};
  return view.flow === 'hierarchical' ? moduleGraph(base) : view.flow === 'collab' ? base :
    view.flow === 'dual' ? dualParents : hasAudit(view) ? parents : legacyParents;
}

let drawnWidth, drawnHeight;
function drawEdges() {
  if (!data || $('workflow').hidden) return;
  const bounds = $('graph').getBoundingClientRect();
  drawnWidth = bounds.width;
  drawnHeight = bounds.height;
  const edges = [];
  const loop = currentLoop();
  const audited = isCollaborative(data.flow) && !!auditNode(data);
  const graphParents = workflowParents(data);
  for (const [child, sources] of Object.entries(graphParents)) {
    const target = $('step-' + child);
    const b = target.getBoundingClientRect();
    for (const source of sources) {
      const from = $('step-' + source);
      const a = from.getBoundingClientRect();
      const x = a.left + a.width / 2 - bounds.left, y = a.bottom - bounds.top;
      const end = b.left + b.width / 2 - bounds.left, bottom = b.top - bounds.top;
      const mid = (bottom + y) / 2, r = Math.sign(end - x) * Math.min(8, mid - y);
      const line = document.createElementNS(svgNS, 'path');
      line.dataset.source = source;
      line.dataset.target = child;
      const debugPath = data.collab?.assurance && child==='3.5.debug';
      line.setAttribute('d', debugPath ? `M${x} ${y} v6 H10 V${bottom-8} H${end} V${bottom}` :
        Math.abs(end - x) < 1 ? `M${x} ${y}V${bottom}` :
        `M${x} ${y} Q${x} ${mid} ${x+r} ${mid} H${end-r} Q${end} ${mid} ${end} ${bottom}`);
      const followed = settled(from.dataset.state) ||
        (audited && from.dataset.state==='FAIL' && (child==='3.5.debug' || child==='3.5'));
      if (followed && target.dataset.state !== 'SKIPPED') line.classList.add('linked');
      if (from.classList.contains('involved') && target.classList.contains('involved')) line.dataset.actor = selected;
      if (from.dataset.state === 'REUSED' || target.dataset.state === 'REUSED') line.classList.add('reused');
      const returning = loop && !loop.closed && loop.edges.some(edge => edge[1] === child);
      if (target.dataset.state === 'RUNNING' && followed && !returning) {
        line.classList.add('live');
      }
      edges.push(line);
      // 两侧评审必须都完成，任一侧才可以开始实现。
      if (graphParents === legacyParents && child === '3.1') {
        const other = $('step-2.5');
        const right = other.getBoundingClientRect();
        const join = document.createElementNS(svgNS, 'path');
        join.setAttribute('d', `M${x} ${mid} H${right.left + right.width / 2 - bounds.left}`);
        if (from.dataset.state === 'DONE' && other.dataset.state === 'DONE') join.classList.add('linked');
        edges.push(join);
      }
    }
  }
  if (isCollaborative(data.flow)) drawCollab(bounds, edges);
  drawReturns(bounds, edges);
  $('edges').replaceChildren(...edges);
}

function selectNode(id) {
  selected = id;
  kind = 'all';
  graph();
  files();
  if (id && matchMedia('(max-width:815px)').matches) $('files').scrollIntoView();
}

function fileOrder(a, b) {
  const priority = f => f.kind === 'report' ? 0 : f.name.includes('问题清单') ? 2 : 1;
  return priority(a) - priority(b);
}

function fileButton(file) {
  const button = el('button', 'file');
  button.dataset.id = file.id;
  const type = file.name.endsWith('.json') ? 'braces' : file.kind === 'document' ? 'file' : file.kind;
  const badge = el('i', 'type ' + (type === 'file' ? 'document' : type));
  badge.append(icon(type));
  const label = file.name === 'acceptance.json' ? (file.delivery ? '验收结论' : '验收矩阵')
    : file.delivery && file.name === 'manifest.json' ? '交付清单' : ({
      'alignment.json':'对齐记录', 'confirmation.json':'验证确认',
    }[file.name] || '');
  button.append(badge, el('span', '', label ? label + ' · ' + file.name : file.name), icon('arrow'));
  button.title = file.path;
  button.onclick = () => preview(file);
  return button;
}

// 当前轮只链接已派发的任务。派发次数来自启动日志，不把流程失效产生的版本号当成次数。
function handoffs(focus, author) {
  const panel = $('handoffs');
  const parts = author ? authorSteps(author) : focus?.parts?.length > 1 ? focus.parts : [];
  panel.replaceChildren();
  for (const part of parts) {
    const node = data.nodes.find(n => n.parts.includes(part));
    const task = handoffLabels[part.task] || node.title;
    const row = el(part.dispatch ? 'a' : 'div','handoff');
    if (part.dispatch) {
      row.href = '#agents/' + part.dispatch;
      row.title = '查看本轮交接 · ' + part.dispatch;
    }
    row.dataset.actor = part.actor;
    row.dataset.state = part.status;
    const state = part.status === 'RUNNING' && node.status !== 'RUNNING' ? node.status : part.status;
    const who = author ? node.id : DUAL_ACTOR_NAMES[part.actor];
    row.append(el('small','',who), el('span','',task), el('span','',labels[state] || state));
    if (part.dispatch) row.append(icon('arrow'));
    panel.append(row);
  }
  // 首稿与定稿共用工程路径。不要把最新代码当成 2.1 或 2.2 的历史版本。
  const next = focus?.parts && {'2.1':'3.1','2.2':'3.2'}[focus.id];
  if (next && data.files.some(f => f.node === next && f.kind === 'code')) {
    const link = el('button','current-code','查看 ' + next + ' 最新 ' + (next === '3.1' ? 'RTL' : '验证工程'));
    link.append(icon('arrow'));
    link.onclick = () => selectNode(next);
    panel.append(link);
  }
  panel.hidden = !panel.childElementCount;
}

function exchangeEntry(item) {
  const entry = el('section','exchange-entry');
  entry.append(el('strong','','第 '+item.round+' 轮'+(item.batch_id ? ' · '+item.batch_id : '')));
  if (item.blocked?.length) entry.append(el('p','attention','待协调　'+item.blocked.join('、')));
  for (const actor of ['design','verification']) {
    const note = item[actor];
    const label = el('b','',DUAL_ACTOR_NAMES[actor]+' · '+(note.ready ? 'Ready' : '继续协商'));
    label.dataset.actor = actor;
    entry.append(label,el('p','',note.message || '未留言'));
    for (const reply of note.actions) {
      const action = {fix:'修复',no_change:'无需改动',discuss:'继续讨论'}[reply.action];
      const line = el('p','action-note');
      line.append(journeyLink('#issue/'+encodeURIComponent(reply.issue_id),reply.issue_id,'small-ref'),
        el('strong','',action+' · '+reply.action),reply.reason);
      entry.append(line);
    }
  }
  return entry;
}

function batchEntry(batch) {
  const row = el('section','batch-entry');
  const index = data.loops.findIndex(r=>r.batch_id === batch.batch_id);
  const audit = batch.origin==='audit';
  const name = batch.batch_id+' · '+(audit ? '独立审查 · '+batch.issues.length+' 个问题' : batch.issues.length+' 项根因');
  row.append(index < 0 ? el('strong','',name) : journeyLink('#loop-'+(index+1),name));
  for (const issue of batch.issues) {
    const point = audit && auditIssueRoute(data.collab,batch.batch_id,issue);
    if (point) row.append(journeyLink(point,[issue.point_id,issue.requirement_id].filter(Boolean).join(' · ') || '查看审查'));
    const hint = {design:'设计侧',verification:'验证侧',both:'双方',unknown:'待确认'}[issue.suggested_side];
    row.append(el('p','',issue.root_cause),el('span','','建议处理方　'+hint+' · '+issue.check_ids.join('、')));
    const ticket = poolIssue(data.collab,batch.batch_id,issue.issue_id);
    if (ticket) row.append(journeyLink(poolRoute(batch.batch_id,ticket.issue_id),
      poolOwners(ticket)+' · '+poolStates[ticket.status]));
    if (data.flow==='hierarchical') {
      for (const route of issueRoutes(data.hierarchy.routes,{...issue,batch_id:batch.batch_id})) row.append(unitRepairLink(route));
    }
    const refs = el('div','issue-refs');
    for (const id of issue.ledger_ids) refs.append(journeyLink('#issue/'+encodeURIComponent(id),id,'small-ref'));
    row.append(refs);
  }
  if (batch.deferred.length) row.append(el('span','','暂缓处理　'+batch.deferred.join('、')));
  return row;
}

function collaborationLog() {
  const log = $('collab-log');
  log.hidden = !isCollaborative(data.flow);
  if (log.hidden) return;
  const {messages,batches,audits=[],reviews=[]} = data.collab;
  $('exchange-count').textContent = messages.length+' 轮同步 · '+batches.length+' 个返修批次'+(audits.length ? ' · '+audits.length+' 次审查' : '');
  const content = $('exchange-log');
  const scroll = content.scrollTop;
  const fragment = document.createDocumentFragment();
  if (data.collab.reviews) {
    fragment.append(journeyLink('#collab/reviews',reviewTitle(data)+' · 已汇总 '+reviews.length+' 份报告'));
  }
  for (const record of [...audits].reverse()) {
    fragment.append(journeyLink(auditRoute(record.attempt),'独立审查 · '+auditSummary(record)));
  }
  const groups = new Map();
  for (const note of [...messages].reverse()) {
    if (!groups.has(note.batch_id)) groups.set(note.batch_id,[]);
    groups.get(note.batch_id).push(note);
  }
  for (const batch of [...batches].reverse()) {
    fragment.append(batchEntry(batch));
    for (const note of groups.get(batch.batch_id) || []) fragment.append(exchangeEntry(note));
  }
  for (const note of messages.slice().reverse()) {
    if (!batches.some(b=>b.batch_id===note.batch_id)) fragment.append(exchangeEntry(note));
  }
  if (!messages.length && !batches.length) fragment.append(el('p','','双方首次同步后显示公开留言。'));
  content.replaceChildren(fragment);
  content.scrollTop = scroll;
  if (log.dataset.forStep !== (selected || '')) {
    log.open = pairedTask(selected) || ['3.sync','3.5.debug','3.5.audit','3.5','debug','auditor'].includes(selected);
    log.dataset.forStep = selected || '';
  }
}

function files(keepPosition = false) {
  const list = $('list');
  const scroll = keepPosition ? list.scrollTop : 0;
  const focus = data.nodes.find(n => n.id === selected);
  const author = byActor(data) && authorRoles.includes(selected) ? selected : null;
  $('collab-related').hidden = !isCollaborative(data.flow) || !selected;
  if (!$('collab-related').hidden) $('collab-related').href = collabTarget(selected);
  $('collab-related').textContent = ['planner','2.split','2.units'].includes(selected) ? '查看模块分工' :
    assuranceTask(selected) ? '查看场景与变异结果' :
    pairedTask(selected) || ['gpt','gemini'].includes(selected) ? '查看'+reviewTitle(data) :
    ['auditor','3.5.audit'].includes(selected) ? '查看功能点审查' : '查看协作';
  $('scope').hidden = !focus && !author;
  if (author) {
    const parts = authorSteps(author);
    $('focus-name').textContent = DUAL_ACTOR_NAMES[author];
    $('focus-info').textContent = '累计启动 ' + startsOf(parts) + ' 次任务 · 下方为本轮状态';
    $('focus-progress').textContent = isCollaborative(data.flow) ? data.nodes.find(n=>n.parts[0]?.actor===author)?.progress.detail :
      author === 'design' ? '从 SPEC 编写方案和 RTL，回应接口需求并修复设计。' :
      '从 SPEC 编写方案和 TB，确认接口、分析回归结果并修复验证工程。';
    $('review-link').hidden = false;
  } else if (focus) {
    $('focus-name').textContent = stepLabel(focus.id) + '  ' + focus.title;
    let info = (phases[phase(focus)] || labels[focus.status]) + '  ·  a' + focus.attempt;
    if (focus.total > 1 && focus.status !== 'REUSED') info += '  ·  子任务 ' + focus.finished + '/' + focus.total;
    if (focus.id === '2.3' && focus.status === 'RUNNING') {
      info += '  ·  ' + {'2.3.request':'提出需求', '2.3.offer':'约定接口', '2.3.confirm':'确认接口'}[focus.active[0]];
    }
    const reviewers = Object.entries(focus.activity || {}).filter(([key]) => /\.r\d+$/.test(key));
    if (reviewers.length) info += '  ·  ' + reviewers.map(([key, action]) =>
      key.split('.').pop() + ' ' + phases[action]).join(' / ');
    const who = focus.parts?.length === 1 ? DUAL_ACTOR_NAMES[focus.parts[0].actor] : '';
    $('focus-info').textContent = who ? who + ' · ' + info : info;
    $('focus-progress').textContent = focus.progress?.detail || focus.progress?.summary || '';
    $('review-link').hidden = byActor(data) ? !focus.parts.some(p => authorRoles.includes(p.actor)) :
      !['2.4','2.5','3.5'].includes(focus.id);
  }
  handoffs(focus, author);
  collaborationLog();
  document.querySelectorAll('#files .tabs button').forEach(b => b.setAttribute('aria-pressed', b.dataset.kind === kind));
  const visible = data.files.filter(f => (author ? actorOf(f.producer) === author : !selected || selected === f.node)
    && (kind === 'all' || f.kind === kind));
  $('count').textContent = visible.length;
  const content = document.createDocumentFragment();
  for (const n of [...data.nodes].reverse()) {
    const group = visible.filter(f => f.node === n.id);
    if (!group.length) continue;
    if (!focus) {
      const heading = el('h3');
      heading.append(el('small', '', stepLabel(n.id)), n.title);
      content.append(heading);
    }
    group.sort(fileOrder);
    for (const file of group) content.append(fileButton(file));
  }
  if (!visible.length) {
    const empty = el('p', 'empty');
    const msg = kind !== 'all' ? '没有符合条件的文件' : author ? '本侧尚未发布文件' :
      focus ? '此步骤暂无可预览的产物' : '等待生成首份文件';
    empty.append(icon('folder'), msg);
    content.append(empty);
  }
  list.replaceChildren(content);
  list.scrollTop = scroll;
}

// 只为报告中的标题和代码块排版。所有原文都按文本插入，不加载外部资源。
function readReport(text) {
  const body = $('content');
  body.replaceChildren();
  let code = false, lines = [];
  function flush() {
    if (lines.length) body.append(el(code ? 'pre' : 'p', '', lines.join('\n')));
    lines = [];
  }
  for (const line of text.split(/\r?\n/)) {
    if (line.startsWith('```')) {
      flush();
      code = !code;
    } else if (!code && /^#{1,4} /.test(line)) {
      flush();
      body.append(el('h3', '', line.replace(/^#+ /, '')));
    } else if (!code && !line.trim()) {
      flush();
    } else {
      lines.push(line);
    }
  }
  flush();
}

async function preview(file, line) {
  hideTip();
  openFile = file.id;
  $('filename').textContent = file.name;
  $('filepath').textContent = file.delivery ? file.path : 'runs/' + data.run_id + '/' + file.path;
  $('toggle').hidden = true;
  $('content').className = '';
  $('content').textContent = '正在读取…';
  $('notice').hidden = true;
  $('notice').textContent = '仅预览文件开头的 256 KiB';
  $('preview').showModal();
  try {
    const response = await monitorFetch('/api/files/' + file.id);
    const result = await response.json();
    if (openFile !== file.id) return;
    $('notice').hidden = !result.truncated;
    const text = result.text ?? result.error;
    if (response.ok && Number.isInteger(line) && file.kind==='code') {
      const lines = text.split('\n');
      const fragment = document.createDocumentFragment();
      $('content').className = 'rtl-source';
      let selectedLine;
      lines.forEach((raw,i) => {
        const row = el('div','rtl-code-line');
        row.append(el('span','',i+1),el('code','',raw));
        if (i+1 === line) {
          row.classList.add('at-line');
          selectedLine = row;
        }
        fragment.append(row);
      });
      $('content').replaceChildren(fragment);
      if (selectedLine) selectedLine.scrollIntoView({block:'center'});
      else {
        $('notice').hidden = false;
        $('notice').textContent = '所选位置超出当前源码预览范围。';
      }
    } else if (response.ok && file.name.endsWith('.md')) {
      $('toggle').hidden = false;
      $('toggle').onclick = () => {
        const reading = $('content').classList.toggle('reading');
        $('toggle').textContent = reading ? '原文' : '排版';
        if (reading) readReport(text);
        else $('content').textContent = text;
        $('content').scrollTop = 0;
      };
      if (Number.isInteger(line) && line > 0 && line <= text.split('\n').length) {
        const lines = text.split('\n'), mark = el('mark','preview-line',lines[line-1]);
        $('content').replaceChildren(lines.slice(0,line-1).join('\n') + (line>1 ? '\n' : ''),mark,'\n'+lines.slice(line).join('\n'));
        $('toggle').textContent = '排版';
        mark.scrollIntoView({block:'center'});
      } else {
        if (Number.isInteger(line)) {
          $('notice').hidden = false;
          $('notice').textContent = '所选位置超出当前文档预览范围。';
        }
        $('toggle').click();
      }
    } else {
      $('content').textContent = text;
    }
  } catch {
    if (openFile === file.id) $('content').textContent = '文件读取失败，请检查服务连接。';
  }
}

// 光点只在观察到交接或发布时出现。模拟动画使用独立数据，不改动运行目录。
function packet(layer, path, duration) {
  const light = document.createElementNS(svgNS, 'path');
  light.classList.add('packet');
  light.setAttribute('d', path);
  light.setAttribute('pathLength', '100');
  layer.append(light);
  const anim = light.animate([
    {strokeDashoffset: '6', opacity: 0}, {opacity: 1, offset: .14},
    {opacity: 1, offset: .85}, {strokeDashoffset: '-100', opacity: 0},
  ], {duration, easing: 'ease-in-out'});
  anim.onfinish = () => light.remove();
  return light;
}

// 单独回放已记录的路径。卡片上的进度、文件和状态始终来自当前检查点。
function stopTrace() {
  clearTimeout(traceTimer);
  traceTimer = null;
  document.querySelectorAll('.tracing').forEach(e => e.classList.remove('tracing'));
  $('edges').querySelectorAll('.replaying').forEach(e => e.remove());
  $('trace').replaceChildren(icon('play'), '回放路径');
}

$('trace').onclick = () => {
  if (traceTimer) return stopTrace();
  const trip = routeSteps();
  $('trace').replaceChildren(icon('stop'), '停止回放');
  const labels = $('route').querySelectorAll('span');
  function visit(i) {
    document.querySelectorAll('.tracing').forEach(e => e.classList.remove('tracing'));
    if (i >= trip.length) return stopTrace();
    const group = trip[i];
    group.forEach(id => $('step-' + id).classList.add('tracing'));
    labels[i].classList.add('tracing');
    const bar = $('route');
    bar.scrollLeft = labels[i].offsetLeft - labels[0].offsetLeft - bar.clientWidth / 2;
    const duration = i === 0 ? 1250 : 850;
    if (!reduced.matches && trip[i+1]) {
      for (const edge of $('edges').querySelectorAll('path[data-source]')) {
        if (group.includes(edge.dataset.source) && trip[i+1].includes(edge.dataset.target)) {
          packet($('edges'), edge.getAttribute('d'), duration).classList.add('replaying');
        }
      }
    }
    traceTimer = setTimeout(() => visit(i + 1), duration);
  }
  visit(0);
};

function showChanges(previous) {
  if (reduced.matches || document.hidden || $('preview').open) return;
  for (const n of data.nodes) {
    const before = previous.nodes.find(old => old.id === n.id);
    if (!before) continue;
    if (n.status === 'DONE' && before.status !== 'DONE') {
      $('step-' + n.id).querySelector('.state-icon').animate([
        {transform:'scale(.5)'}, {transform:'scale(1.3)'}, {transform:'scale(1)'},
      ], {duration:500});
    }
    if (n.status === 'RUNNING' && (before.status !== 'RUNNING' || n.attempt !== before.attempt)) {
      for (const edge of $('edges').querySelectorAll('path.live')) {
        if (edge.dataset.target === n.id) packet($('edges'), edge.getAttribute('d'),
          edge.classList.contains('return') ? 1350 : 850);
      }
    }
  }
  const existing = new Set(previous.files.map(f => f.id));
  const sent = new Set();
  for (const file of data.files) {
    if (existing.has(file.id)) continue;
    const row = $('list').querySelector('[data-id="' + file.id + '"]');
    if (row) row.animate([{backgroundColor:'#173c3b'}, {backgroundColor:'transparent'}],
      {delay:760, duration:1600});
    const sender = demoTimer || isCollaborative(data.flow) || file.producer === 'system' || file.producer === '2.3.judge' ? file.node :
      file.producer.split('.').slice(0, 2).join('.');
    if (sent.has(sender)) continue;
    sent.add(sender);
    const source = $('step-' + sender);
    if (!source) continue;
    if (settled(source.dataset.state)) {
      const tag = el('span', 'published', '已发布');
      source.append(tag);
      tag.animate([{opacity:1}, {opacity:1, offset:.75}, {opacity:0}],
        {duration:1550}).onfinish = () => tag.remove();
    }
    if (matchMedia('(max-width:815px)').matches) continue;
    const a = source.getBoundingClientRect();
    const b = $('files').querySelector('.panel-head svg').getBoundingClientRect();
    // 先绕到节点下方，再沿面板间的空隙上行，避免跨过同排的另一侧。
    const x = a.left + a.width / 2, y = a.bottom, lane = y + 8;
    const rail = $('files').getBoundingClientRect().left - 9, end = b.top + b.height / 2;
    packet($('transfers'), `M${x} ${y} q0 8 8 8 H${rail-9} Q${rail} ${lane} ${rail} ${lane-9} V${end+9} q0 -9 9 -9 H${b.left}`, 950);
  }
  if (sent.size) $('count').animate([{color:'#fff', backgroundColor:'#297265'}, {}],
    {delay:740, duration:1000});
}

function render(update, animate = true) {
  const previous = data;
  const sameRun = previous && previous.run_id === update.run_id && previous.flow === update.flow;
  if (!sameRun) { selected = null; kind = 'all'; }
  if (!sameRun || roundIndex >= update.loops.length || previous.loops?.length !== update.loops.length) {
    roundIndex = requestedRound(update);
  }
  // 顶层步骤与子模块共用任务号，在流程图、交互和用量视图中标明集成职责。
  data = update.flow==='hierarchical' ? {...update,nodes:update.nodes.map(n=>
    integrationTitles[n.id] ? {...n,title:integrationTitles[n.id]} : n)} : update;
  summary();
  if (collabRoute() && (!isCollaborative(data.flow) || (location.hash.startsWith('#collab/units') && data.flow!=='hierarchical'))) {
    history.replaceState(null,'',data.flow==='collab' ? '#collab' : '#overview');
    switchView();
  }
  collaboration.sync();
  studio.sync(sameRun && animate ? previous : null);
  insights.sync();
  stats?.render();
  if (!$('inbox').hidden) {
    if (!sameRun) inbox.locate(location.hash.split('/')[1]);
    inbox.render();
  }
  else if (!$('workflow').hidden) {
    graph();
    files(sameRun);
    if (sameRun && animate) showChanges(previous);
  }
  if (openFile && !data.files.some(f => f.id === openFile)) {
    openFile = null;
    $('notice').hidden = false;
    $('notice').textContent = '当前检查点已更新，此预览为旧版本';
  }
}

// 仅供标记为 DEMO_ONLY 的合成样例。按流程演示动效，不推测真实运行的历史时间。
function stopDemo() {
  clearTimeout(demoTimer);
  demoTimer = null;
  $('transfers').replaceChildren();
  render(latest, false);
}

function playDemo(fromLoop = false) {
  if (!latest?.demo || latest.status !== 'COMPLETE' || !['classic', 'collab', 'hierarchical'].includes(latest.flow)) return;
  const collab = isCollaborative(latest.flow), modern = hasAudit(latest);
  const reviewsDue = Object.fromEntries(latest.nodes
    .filter(n => ['2.4','2.5'].includes(n.id) && n.status !== 'REUSED')
    .map(n => [n.id, 'thinking']));
  const firstBranch = latest.loops[0]?.origin==='audit' || (!latest.loops.length && auditNode(latest)) ?
    '3.5.audit' : latest.loops.length ? '3.5.debug' : null;
  const paired = latest.collab?.reviews && pairedReplay(latest);
  const rounds = paired ? paired.rounds : collab ? [
    {'1':'thinking'},
    ...(latest.flow==='hierarchical' ? [{'2.split':'thinking'},{'2.units':'processing'}] : []),
    ...Array.from({length:Math.max(1,latest.collab.messages.filter(m=>!m.batch_id).length)},()=>
      [{'3.1':'writing','3.2':'tool'},{'3.sync':'deciding'}]).flat(),
    {'3.3':'checking'}, {'3.4':'testing'},
    ...(firstBranch ? [{[firstBranch]:'thinking'}] : []), {'3.5':'deciding'},
  ] : [
    {'1':'thinking'}, {'2.1':'writing', '2.2':'thinking'}, {'2.3':'processing'},
    ...(modern ? [{'2.3.judge':'thinking'}, reviewsDue, {'2.6':'thinking'}] :
      [{'2.4':'thinking'}, {'2.5':'thinking'}]),
    {'3.1':'thinking', '3.2':'tool'},
    {'3.3':'checking'}, {'3.4':'testing'}, {'3.5':'deciding'},
  ];
  // 合成后端的故障注入轮次。只重走实际启动过的步骤，保留未退回的另一侧。
  const reviews = paired ? paired.returns : [];
  const activity = Object.assign({'3.5.audit':'thinking','3.5.debug':'thinking'}, ...rounds);
  for (const loop of paired ? [] : latest.loops || []) {
    if (loop.kind !== 'repair' || !loop.closed) continue;
    const start = rounds.length;
    for (const group of loop.steps) {
      rounds.push(Object.fromEntries(group.map(id => [id, activity[id]])));
    }
    reviews.push({loop, start, end:rounds.length - 1});
  }
  rounds.push({'4':'packing'});
  const begin = fromLoop && reviews.length ? reviews[0].start - 1 : 0;
  const finished = new Set(rounds.slice(0, begin).flatMap(Object.keys));
  const sample = {
    '2.criteria':'核对原文并冻结必测场景', '3.mutants':'设计变异反例', '3.mutation':'执行变异测试',
    '2.split':'分配模块边界与需求', '2.units':'并行执行子模块协作与审查',
    '1':'核对原始输入', '2.1':'编写设计方案',
    '2.2':'整理验收矩阵',
    '2.3':'对齐 1/3 · 设计回应', '2.3.judge':'判断返修与评审范围',
    '2.4':'已收评审 1/3', '2.5':'已收评审 2/3', '2.6':'对照原始输入逐条核对',
    '3.1':'待提交 RTL', '3.2':'待提交验证工程', '3.3':'正在构建与自检',
    '3.sync':'双方交换留言并同步 Ready', '3.5.debug':'只读分析失败证据','3.5.audit':'逐项核对 SPEC 与证据',
    '3.plan.gpt':'独立评审方案','3.plan.gemini':'独立评审方案','3.plan':'核对评审报告',
    '3.exit.gpt':'核对交付证据','3.exit.gemini':'核对交付证据','3.exit':'核对评审报告',
    '3.4':'仿真中 · 覆盖率待采集', '3.5':collab ? '核对验收条件' : '已收评审 2/3',
    '4':'核对冻结版本与证据',
  };
  selected = null;
  kind = 'all';
  function play(index, sending) {
    if ($('preview').open) {
      demoTimer = setTimeout(() => play(index, sending), 300);
      return;
    }
    if (index === rounds.length) {
      demoTimer = null;
      render(latest);
      return;
    }
    const round = rounds[index];
    const loops = [];
    const obsolete = new Set();
    for (const {loop, start, end} of reviews) {
      if (index === start && !sending) loop.steps.flat().forEach(id => finished.delete(id));
      if (collab && index === start) {
        finished.delete('3.5.debug');
        finished.delete('3.5.audit');
      }
      if (index < start) loop.steps.flat().forEach(id => obsolete.add(id));
      else if (index > end) loops.push(loop);
      else loops.push({...loop, closed:false, steps:loop.steps.slice(0, index - start + 1)});
    }
    const returnTo = reviews.find(r => r.start === index + 1);
    const nextRepair = reviews.find(r=>r.start>index);
    const auditFailure = collab && ['audit','exit','scenarios','mutation'].includes(nextRepair?.loop.origin);
    if (collab && round['3.1']) ['3.1','3.2','3.sync'].forEach(id=>finished.delete(id));
    const visits = {};
    for (const frame of rounds.slice(0, index + 1)) {
      for (const id of Object.keys(frame)) visits[id] = (visits[id] || 0) + 1;
    }
    const assurance = latest.collab?.assurance?.filter(check=>check.round < visits['3.sync'] ||
      (check.round === visits['3.sync'] && finished.has(check.stage==='scenarios' ? '3.4' : '3.mutation')));
    if (finished.has('2.3.judge')) {
      for (const n of latest.nodes) if (n.status === 'REUSED') finished.add(n.id);
    }
    const nodes = latest.nodes.map(n => {
      const active = round[n.id];
      const done = finished.has(n.id);
      const old = obsolete.has(n.id);
      const key = n.id === '2.3' ? '2.3.offer' : n.id;
      const skipped = collab && ['3.5.debug','3.5.audit'].includes(n.id) && !done && !active &&
        (round['3.5'] || finished.has('3.5') || round['3.5.debug'] || round['3.5.audit']);
      let progress = done || skipped || (active && sending && ['3.3','3.4'].includes(n.id))
        ? n.progress : {summary:active ? sample[n.id] : '等待执行'};
      if (old && (done || (active && sending)) && !(auditFailure && n.id==='3.4')) {
        progress = {summary:n.id === '3.4' ? (collab ? '仿真失败 · 待查因' : '发现不匹配 · 提交评审') : '本轮已提交'};
      }
      if (skipped) progress = {summary:n.id==='3.5.audit' ? '未满足审查条件' : '仿真达标，无需查因'};
      if (collab && n.id==='3.5.debug' && done) progress = {summary:'已提交根因分析'};
      if (collab && n.id==='3.5.audit' && done) {
        const record = latest.collab.audits?.[visits[n.id]-1];
        if (record) progress = {summary:auditSummary(record)};
      }
      if (paired && done && pairedTask(n.id)) {
        const [,stage,seat] = n.id.split('.');
        const record = latest.collab.reviews.filter(r=>r.stage===stage)[visits[n.id]-1];
        const verdict = seat ? record?.reports[seat].verdict : record?.verdict;
        if (verdict) progress = {verdict,summary:auditVerdict(verdict)};
      }
      if (done && assurance && ['3.4','3.mutation'].includes(n.id)) {
        const stage = n.id==='3.4' ? 'scenarios' : 'mutation';
        const result = assurance.find(r=>r.round===visits['3.sync'] && r.stage===stage);
        if (result && !result.passed) progress = {verdict:'FAIL',summary:stage==='scenarios' ?
          '必测场景未通过' : '变异测试未通过'};
      }
      if (returnTo && returnTo.loop.edges.some(([source])=>source===n.id) && sending) {
        progress = {summary:'退回 ' + returnTo.loop.edges.map(e => e[1]).join(' / ') + ' · ' + loopName(returnTo.loop)};
      }
      if (active && loops.length && ['3.1','3.2'].includes(n.id)) {
        progress = {summary:sending ? '提交修复记录' : collab ? '按同批问题协作' : '按评审意见修复'};
      }
      const failed = old && done && n.id === '3.4' && !auditFailure;
      // 动效演示按当前帧更新作者计数与交接状态，不提前显示最终定稿或后续返修。
      const current = n.parts?.findIndex(p => p.task === key);
      const parts = n.parts?.map(({task, actor}, i) => ({
        task, actor, starts:(visits[n.id] || 0) - Number(!!active && i > current),
        status:skipped ? 'SKIPPED' : done || (active && i < current) ? 'DONE' : active && i === current ? 'RUNNING' : 'PENDING',
      }));
      return {...n, parts, status:skipped ? 'SKIPPED' : failed ? 'FAIL' : done ? (n.status === 'REUSED' ? 'REUSED' : 'DONE') : active ? 'RUNNING' : 'PENDING',
        attempt:done && n.status === 'REUSED' ? n.attempt :
          rounds.slice(0, index).filter(r => r[n.id]).length + (done ? 0 : 1),
        progress, active:active ? [key] : [], finished:done ? n.total : 0,
        activity:active ? {[key]:sending ? 'sending' : active} : {}};
    });
    demoTimer = setTimeout(() => {
      if (sending) {
        Object.keys(round).forEach(id => finished.add(id));
        play(index + 1, false);
      } else play(index, true);
    }, sending ? 1000 : 2200);
    render({...latest, loops, nodes, visits, status:'RUNNING', acceptance:null,
      collab:collab ? {...latest.collab, assurance, batches:latest.collab.batches.slice(0,loops.length),
        reviews:latest.collab.reviews?.slice(0,(visits['3.plan'] || 0)+(visits['3.exit'] || 0)-
          Number(!!round['3.plan'] || !!round['3.exit'])),
        audits:latest.collab.audits?.slice(0,(visits['3.5.audit'] || 0)-Number(!!round['3.5.audit'])),
        messages:latest.collab.messages.slice(0,(visits['3.sync'] || 0)-Number(!!round['3.sync']))} : undefined,
      files:latest.files.filter(f => finished.has(f.node) && !obsolete.has(f.node))}, index !== begin || sending);
  }
  play(begin, false);
}

$('replay').onclick = () => demoTimer ? stopDemo() : playDemo();

async function refresh() {
  if (loading || atlasRoute()) return;
  loading = true;
  try {
    const response = await monitorFetch('/api/status', {signal:AbortSignal.timeout(5000)});
    const update = await response.json();
    if (atlasRoute()) return;
    if (!response.ok) throw new Error(update.error);
    insights.stamp(response.headers.get('Date'));
    const first = !latest;
    const changed = JSON.stringify(update) !== JSON.stringify(latest);
    latest = update;
    if (demoTimer && changed) stopDemo();
    else if (changed) render(latest);
    const replay = new URLSearchParams(location.search).get('replay');
    if (first && (replay === '1' || replay === 'loop')) playDemo(replay === 'loop');
    inbox?.sync();
    stats?.sync();
    structure.sync();
    document.body.classList.remove('stale');
    insights.sync();
    reviewStatus(latest);
    $('warning').hidden = !data.wait || !!latest.collab?.review_status?.stop_id;
    $('warning').textContent = $('warning').hidden ? '' : data.wait;
    $('connection').textContent = latest.status === 'RUNNING' ? '自动刷新 · 1 秒' : '自动刷新 · 3 秒';
    $('connection').parentElement.classList.remove('offline');
  } catch {
    if (atlasRoute()) return;
    document.body.classList.add('stale');
    insights.offline();
    $('connection').textContent = '正在重连';
    $('connection').parentElement.classList.add('offline');
    $('warning').hidden = false;
    $('warning').textContent = '暂时无法读取检查点，3 秒后重试。' + (data ? '当前显示上次同步的结果。' : '');
  } finally {
    loading = false;
  }
}

$('dismiss').onclick = () => $('preview').close();
$('preview').onclose = () => {
  openFile = null;
  $('toggle').onclick = null;
  $('content').textContent = '';
};
$('preview').onclick = e => { if (e.target === $('preview')) $('preview').close(); };
$('reset').onclick = () => selectNode(null);
for (const button of document.querySelectorAll('#files .tabs button')) {
  button.onclick = () => { kind = button.dataset.kind; files(); };
}
$('reload').onclick = () => { $('reload').classList.add('spin'); atlasRoute() ? fleet.refresh() : refresh(); };
$('reload').onanimationend = () => $('reload').classList.remove('spin');
new ResizeObserver(() => {
  // loop 栏首次出现也会触发布局通知，保留刚刚沿回退线发出的光点。
  const bounds = $('graph').getBoundingClientRect();
  if (drawnWidth !== bounds.width || drawnHeight !== bounds.height) drawEdges();
}).observe($('graph'));
async function poll() {
  await refresh();
  const live = latest?.status === 'RUNNING' && !document.hidden && !document.body.classList.contains('stale');
  setTimeout(poll, live ? 1000 : 3000);
}
const inbox = typeof createInbox === 'function' ? createInbox() : null;
const stats = typeof createStats === 'function' ? createStats() : null;
const insights = createInsights();
const structure = createStructure();
const collaboration = createCollaboration();
const reviewStatus = createReviewStatus();
const studio = createStudio();
const fleet = createFleet();
const atlas = createAtlas(fleet);
document.addEventListener('pointerdown', event => {
  const h = $('health');
  if (h.open && h.classList.contains('compact') && !h.contains(event.target)) h.open = false;
});
$('health').addEventListener('keydown',event => {
  if (event.key === 'Escape') $('health').open = false;
});
function requestedRound(snapshot) {
  const last = snapshot.loops.length - 1;
  const index = Number(location.hash.match(/^#loop-([1-9]\d*)(?:\/file-[0-9a-f]{64})?$/)?.[1]) - 1;
  return index <= last ? index : last;
}
function switchView() {
  const agents = inbox && /^#agents(?:\/[\w.-]+)?$/.test(location.hash);
  if (data?.flow==='collab' && location.hash.startsWith('#collab/units')) history.replaceState(null,'','#collab');
  const collab = collabRoute() && (!data || isCollaborative(data.flow));
  const metrics = stats && ['#metrics','#reviews'].includes(location.hash);
  const reviews = location.hash === '#reviews';
  const rtl = location.hash === '#rtl';
  const quality = !!qualityPage();
  const spatial = location.hash === '#canvas';
  const multi = atlasRoute();
  const leavingAtlas = !multi && !$('atlas').hidden;
  const hash = multi ? '#atlas' : spatial ? location.hash : collab ? '#collab' : agents ? '#agents' : metrics ? '#metrics' : quality ? '#quality' : '#overview';
  $('views').hidden = !inbox && !stats;
  $('atlas').hidden = !multi;
  document.body.classList.toggle('in-atlas',multi);
  $('workflow').hidden = multi || !!agents || !!metrics || quality || rtl || collab || spatial;
  $('studio').hidden = !spatial;
  document.body.classList.toggle('in-studio',spatial);
  $('collab-view').hidden = !collab;
  collaboration.sync();
  $('rtl-view').hidden = !rtl;
  if (!rtl) structure.hide();
  $('quality-view').hidden = !quality;
  $('inbox').hidden = !agents;
  $('statistics').hidden = !metrics || reviews;
  $('review-view').hidden = !reviews;
  $('timing-nav').hidden = !metrics;
  for (const a of $('timing-nav').children) {
    if (a.hash === location.hash) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  }
  for (const a of $('views').children) {
    if (a.hash === hash) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  }
  hideTip();
  stopTrace();
  $('transfers').replaceChildren();
  if (data && location.hash.startsWith('#loop')) roundIndex = requestedRound(data);
  studio.sync();
  if (multi && demoTimer) stopDemo();
  fleet.sync(multi ? atlas : null);
  insights.sync();
  if (multi) return;
  if (leavingAtlas) {
    document.title = data ? data.block + ' · Auto-Chip' : 'Auto-Chip · 执行监控';
    $('connection').textContent='正在同步';
    refresh();
  }
  if (!data) return;
  if (spatial) {
    window.scrollTo(0,0);
  } else if (collab) {
    const unit = location.hash.startsWith('#collab/units/') && matchMedia('(max-width:800px)').matches;
    if (!unit && $('collab-view').getBoundingClientRect().top < 0) $('collab-view').scrollIntoView({block:'start'});
  } else if (agents) {
    inbox.locate(location.hash.split('/')[1]);
    inbox.render();
    inbox.sync();
  } else if (rtl) {
    structure.sync();
  } else if (metrics) {
    stats.render();
    stats.sync();
  } else if (!quality) {
    graph();
    files(true);
  }
}
window.addEventListener('hashchange', switchView);
switchView();
poll();
