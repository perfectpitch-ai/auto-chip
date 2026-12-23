'use strict';

const $ = id => document.getElementById(id);
const svgNS = 'http://www.w3.org/2000/svg';
const labels = {
  NOT_STARTED: '尚未运行', READY: '待执行', RUNNING: '执行中', PAUSED: '已暂停',
  NEEDS_HUMAN: '等待人工处理', COMPLETE: '流程完成', WAITING: '等待人工处理',
  AWAITING_PEER: '等待另一侧评审', DONE: '已完成', PENDING: '未开始',
  PARTIAL: '部分完成', SKIPPED: '已跳过', BLOCKED: '受阻', FAIL: '执行失败',
  INFRA_ERROR: '环境异常', REUSED: '复用已批准结论',
};
const legacyParents = {
  '2.1': ['1'], '2.2': ['1'], '2.3': ['2.1', '2.2'],
  '2.4': ['2.3'], '2.5': ['2.3'], '3.1': ['2.4'], '3.2': ['2.5'],
  '3.3': ['3.1', '3.2'], '3.4': ['3.3'], '3.5': ['3.4'], '4': ['3.5'],
};
const parents = {
  ...legacyParents, '2.3.judge': ['2.3'], '2.4': ['2.3.judge'], '2.5': ['2.3.judge'],
  '2.6': ['2.4', '2.5'], '3.1': ['2.6'], '3.2': ['2.6'],
};
const single = ['1', '2.3', '2.3.judge', '2.6', '3.3', '3.4', '3.5', '4'];
const settled = state => state === 'DONE' || state === 'REUSED';
const hasAudit = snapshot => snapshot.nodes.some(n => n.id === '2.6');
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
  document.title = block + ' · Auto-Chip';
  $('block').textContent = block;
  $('status').hidden = false;
  $('status').dataset.state = status;
  $('status').textContent = demoTimer ? '动效演示' : data.spec_wait ? 'SPEC 待用户决策' :
    data.plan_ready ? '方案已冻结 · 待继续' : status === 'READY' ? '待继续' : labels[status] || status;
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
  $('done').textContent = nodes.filter(n => settled(n.status)).length;
  $('total').textContent = nodes.length;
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
  $('segments').replaceChildren(...nodes.map(n => {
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
  $('tip-purpose').textContent = n.id === '2.3' && !hasAudit(data) ? '双方确认观测信号、采样时机和接口约定。' : purposes[n.id];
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
  const targets = new Set(loop.edges.map(edge => edge[1]));
  if (loop.kind === 'revise') {
    const from = loop.edges[0][0];
    return {'2.3':'对齐返修', '2.3.judge':'判断退回', '2.6':'终检返修'}[from] ||
      (targets.size > 1 ? '双侧修订' : {'2.1':'设计修订','2.2':'验证修订','2.3':'重新对齐'}[loop.edges[0][1]]);
  }
  if (loop.kind === 'repair') {
    return targets.size > 1 ? '双侧修复' : targets.has('3.1') ? '设计修复' : '验证修复';
  }
  return {supplement:'补充证据', recheck:'原组复核',
    seeds:'追加种子', manual:'人工回退'}[loop.kind];
}

function loopBar() {
  const loop = currentLoop();
  $('loop').hidden = !loop;
  if (!loop) return;
  $('trace').hidden = !!demoTimer;
  const total = data.loops.length;
  $('earlier').hidden = $('later').hidden = total < 2;
  $('earlier').disabled = roundIndex === 0;
  $('later').disabled = roundIndex === total - 1;
  $('round').textContent = '第 ' + (roundIndex + 1) + (total > 1 ? '/' + total : '') + ' 轮';
  $('loop-kind').textContent = loopName(loop);
  const completed = loop.kind === 'seeds' ? '已重跑' :
    ['1','2.3','2.3.judge','2.6'].includes(loop.edges[0][0]) ? '已复查' : '已复评';
  $('loop-status').textContent = loop.closed ? completed :
    data.status === 'RUNNING' ? '进行中' : '未结束';
  $('route').replaceChildren();
  const trip = routeSteps();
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
  graph();
}

$('earlier').onclick = () => changeRound(-1);
$('later').onclick = () => changeRound(1);

function graph() {
  stopTrace();
  loopBar();
  const legacy = !hasAudit(data);
  if (document.documentElement.classList.contains('legacy') !== legacy) {
    document.documentElement.classList.toggle('legacy', legacy);
    $('graph').querySelectorAll('.node').forEach(button => button.remove());
  }
  for (const [i, stage] of document.querySelectorAll('.stages div').entries()) {
    stage.classList.toggle('current', data.nodes.some(n =>
      Number(n.id[0]) === i + 1 && ['RUNNING', 'WAITING'].includes(n.status)));
  }
  for (const n of data.nodes) {
    let button = $('step-' + n.id);
    if (!button) {
      button = el('button', single.includes(n.id) ? 'node single' : 'node');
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
    const action = phase(n);
    if (action) state.append(el('i'), el('i'), el('i'));
    if (n.status === 'DONE') state.append(icon('check'));
    if (n.status === 'REUSED') state.append(icon('cycle'));
    if (['WAITING','BLOCKED','FAIL','INFRA_ERROR'].includes(n.status)) state.textContent = '!';
    if (n.status === 'SKIPPED') state.textContent = '–';
    if (['PAUSED','AWAITING_PEER'].includes(n.status)) state.textContent = 'Ⅱ';
    const desc = nodeDescription(n) + ' · ' + count + ' 个文件';
    button.setAttribute('aria-label', desc);
    button.setAttribute('aria-pressed', selected === n.id);
    button.dataset.state = n.status;
    button.dataset.phase = action;
    button.replaceChildren(state, el('small', '', stepLabel(n.id)), el('b', '', n.title));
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

let drawnWidth, drawnHeight;
function drawEdges() {
  if (!data || $('workflow').hidden) return;
  const bounds = $('graph').getBoundingClientRect();
  drawnWidth = bounds.width;
  drawnHeight = bounds.height;
  const edges = [];
  const loop = currentLoop();
  const modern = hasAudit(data);
  for (const [child, sources] of Object.entries(modern ? parents : legacyParents)) {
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
      line.setAttribute('d', Math.abs(end - x) < 1 ? `M${x} ${y}V${bottom}` :
        `M${x} ${y} Q${x} ${mid} ${x+r} ${mid} H${end-r} Q${end} ${mid} ${end} ${bottom}`);
      if (settled(from.dataset.state)) line.classList.add('linked');
      if (from.dataset.state === 'REUSED' || target.dataset.state === 'REUSED') line.classList.add('reused');
      const returning = loop && !loop.closed && loop.edges.some(edge => edge[1] === child);
      if (target.dataset.state === 'RUNNING' && settled(from.dataset.state) && !returning) {
        line.classList.add('live');
      }
      edges.push(line);
      // 两侧评审必须都完成，任一侧才可以开始实现。
      if (!modern && child === '3.1') {
        const other = $('step-2.5');
        const right = other.getBoundingClientRect();
        const join = document.createElementNS(svgNS, 'path');
        join.setAttribute('d', `M${x} ${mid} H${right.left + right.width / 2 - bounds.left}`);
        if (from.dataset.state === 'DONE' && other.dataset.state === 'DONE') join.classList.add('linked');
        edges.push(join);
      }
    }
  }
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

function files(keepPosition = false) {
  const list = $('list');
  const scroll = keepPosition ? list.scrollTop : 0;
  const focus = data.nodes.find(n => n.id === selected);
  $('scope').hidden = !focus;
  if (focus) {
    $('focus-name').textContent = stepLabel(focus.id) + '  ' + focus.title;
    let info = (phases[phase(focus)] || labels[focus.status]) + '  ·  a' + focus.attempt;
    if (focus.total > 1 && focus.status !== 'REUSED') info += '  ·  子任务 ' + focus.finished + '/' + focus.total;
    if (focus.id === '2.3' && focus.status === 'RUNNING') {
      info += '  ·  ' + {'2.3.request':'提出需求', '2.3.offer':'约定接口', '2.3.confirm':'确认接口'}[focus.active[0]];
    }
    const reviewers = Object.entries(focus.activity || {}).filter(([key]) => /\.r\d+$/.test(key));
    if (reviewers.length) info += '  ·  ' + reviewers.map(([key, action]) =>
      key.split('.').pop() + ' ' + phases[action]).join(' / ');
    $('focus-info').textContent = info;
    $('focus-progress').textContent = focus.progress?.detail || focus.progress?.summary || '';
  }
  document.querySelectorAll('#files .tabs button').forEach(b => b.setAttribute('aria-pressed', b.dataset.kind === kind));
  const visible = data.files.filter(f => (!selected || selected === f.node) && (kind === 'all' || f.kind === kind));
  $('count').textContent = visible.length;
  const content = document.createDocumentFragment();
  for (const n of [...data.nodes].reverse()) {
    const group = visible.filter(f => f.node === n.id);
    if (!group.length) continue;
    if (!selected) {
      const heading = el('h3');
      heading.append(el('small', '', stepLabel(n.id)), n.title);
      content.append(heading);
    }
    group.sort(fileOrder);
    for (const file of group) content.append(fileButton(file));
  }
  if (!visible.length) {
    const empty = el('p', 'empty');
    const msg = kind !== 'all' ? '没有符合条件的文件' : focus ? '此步骤暂无可预览的产物' : '等待生成首份文件';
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

async function preview(file) {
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
    const response = await fetch('/api/files/' + file.id);
    const result = await response.json();
    if (openFile !== file.id) return;
    $('notice').hidden = !result.truncated;
    const text = result.text ?? result.error;
    if (response.ok && file.name.endsWith('.md')) {
      $('toggle').hidden = false;
      $('toggle').onclick = () => {
        const reading = $('content').classList.toggle('reading');
        $('toggle').textContent = reading ? '原文' : '排版';
        if (reading) readReport(text);
        else $('content').textContent = text;
        $('content').scrollTop = 0;
      };
      $('toggle').click();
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
    const sender = demoTimer || file.producer === 'system' || file.producer === '2.3.judge' ? file.node :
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
  const sameRun = previous && previous.run_id === update.run_id;
  if (!sameRun) { selected = null; kind = 'all'; }
  if (!sameRun || previous.loops?.length !== update.loops?.length) {
    roundIndex = (update.loops?.length || 0) - 1;
  }
  data = update;
  summary();
  stats?.render();
  if (!$('inbox').hidden) inbox.render();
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
  if (!latest?.demo || latest.status !== 'COMPLETE') return;
  const modern = hasAudit(latest);
  const reviewsDue = Object.fromEntries(latest.nodes
    .filter(n => ['2.4','2.5'].includes(n.id) && n.status !== 'REUSED')
    .map(n => [n.id, 'thinking']));
  const rounds = [
    {'1':'thinking'}, {'2.1':'writing', '2.2':'thinking'}, {'2.3':'processing'},
    ...(modern ? [{'2.3.judge':'thinking'}, reviewsDue, {'2.6':'thinking'}] :
      [{'2.4':'thinking'}, {'2.5':'thinking'}]),
    {'3.1':'thinking', '3.2':'tool'},
    {'3.3':'checking'}, {'3.4':'testing'}, {'3.5':'deciding'},
  ];
  // 合成后端的故障注入轮次。只重走实际启动过的步骤，保留未退回的另一侧。
  const reviews = [];
  const activity = Object.assign({}, ...rounds);
  for (const loop of latest.loops || []) {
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
    '1':'核对原始输入', '2.1':'编写设计方案', '2.2':'整理验收矩阵',
    '2.3':'对齐 1/3 · 设计回应', '2.3.judge':'判断返修与评审范围',
    '2.4':'已收评审 1/3', '2.5':'已收评审 2/3', '2.6':'对照原始输入逐条核对',
    '3.1':'待提交 RTL', '3.2':'待提交验证工程', '3.3':'正在构建与自检',
    '3.4':'仿真中 · 覆盖率待采集', '3.5':'已收评审 2/3', '4':'核对冻结版本与证据',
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
      if (index < start) loop.steps.flat().forEach(id => obsolete.add(id));
      else if (index > end) loops.push(loop);
      else loops.push({...loop, closed:false, steps:loop.steps.slice(0, index - start + 1)});
    }
    const returnTo = reviews.find(r => r.start === index + 1);
    if (finished.has('2.3.judge')) {
      for (const n of latest.nodes) if (n.status === 'REUSED') finished.add(n.id);
    }
    const nodes = latest.nodes.map(n => {
      const active = round[n.id];
      const done = finished.has(n.id);
      const old = obsolete.has(n.id);
      const key = n.id === '2.3' ? '2.3.offer' : n.id;
      let progress = done || (active && sending && ['3.3','3.4'].includes(n.id))
        ? n.progress : {summary:active ? sample[n.id] : '等待执行'};
      if (old && (done || (active && sending))) {
        progress = {summary:n.id === '3.4' ? '发现不匹配 · 提交评审' : '本轮已提交'};
      }
      if (returnTo && n.id === '3.5' && sending) {
        progress = {summary:'退回 ' + returnTo.loop.edges.map(e => e[1]).join(' / ') + ' · ' + loopName(returnTo.loop)};
      }
      if (active && loops.length && ['3.1','3.2'].includes(n.id)) {
        progress = {summary:sending ? '提交修复记录' : '按评审意见修复'};
      }
      const failed = old && done && n.id === '3.4';
      return {...n, status:failed ? 'FAIL' : done ? (n.status === 'REUSED' ? 'REUSED' : 'DONE') : active ? 'RUNNING' : 'PENDING',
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
    const visits = {};
    for (const frame of rounds.slice(0, index + 1)) {
      for (const id of Object.keys(frame)) visits[id] = (visits[id] || 0) + 1;
    }
    render({...latest, loops, nodes, visits, status:'RUNNING', acceptance:null,
      files:latest.files.filter(f => finished.has(f.node) && !obsolete.has(f.node))}, index !== begin || sending);
  }
  play(begin, false);
}

$('replay').onclick = () => demoTimer ? stopDemo() : playDemo();

async function refresh() {
  if (loading) return;
  loading = true;
  try {
    const response = await fetch('/api/status', {signal:AbortSignal.timeout(5000)});
    const update = await response.json();
    if (!response.ok) throw new Error(update.error);
    const first = !latest;
    const changed = JSON.stringify(update) !== JSON.stringify(latest);
    latest = update;
    if (demoTimer && changed) stopDemo();
    else if (changed) render(latest);
    const replay = new URLSearchParams(location.search).get('replay');
    if (first && (replay === '1' || replay === 'loop')) playDemo(replay === 'loop');
    inbox?.sync();
    stats?.sync();
    document.body.classList.remove('stale');
    $('warning').hidden = !data.wait;
    $('warning').textContent = data.wait;
    $('connection').textContent = latest.status === 'RUNNING' ? '自动刷新 · 1 秒' : '自动刷新 · 3 秒';
    $('connection').parentElement.classList.remove('offline');
  } catch {
    document.body.classList.add('stale');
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
$('reload').onclick = () => { $('reload').classList.add('spin'); refresh(); };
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
function switchView() {
  const agents = inbox && location.hash === '#agents';
  const metrics = stats && location.hash === '#metrics';
  const hash = agents ? '#agents' : metrics ? '#metrics' : '#overview';
  $('views').hidden = !inbox && !stats;
  $('workflow').hidden = !!agents || !!metrics;
  $('inbox').hidden = !agents;
  $('statistics').hidden = !metrics;
  for (const a of $('views').children) {
    if (a.hash === hash) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  }
  hideTip();
  stopTrace();
  $('transfers').replaceChildren();
  if (!data) return;
  if (agents) {
    inbox.render();
    inbox.sync();
  } else if (metrics) {
    stats.render();
    stats.sync();
  } else {
    graph();
    files(true);
  }
}
window.addEventListener('hashchange', switchView);
switchView();
poll();
