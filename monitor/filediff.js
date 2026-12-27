'use strict';

// 与 Loop 摘要共用轮次。仅在打开单个文件时才请求经校验的历史版本。
function createFileDiff({onBack}={}) {
  const modal = $('file-diff'), grid = $('diff-grid'), picker = $('diff-picker');
  const prev = $('diff-prev'), next = $('diff-next'), all = $('diff-all'), context = $('diff-context');
  const route = id => '#loop-' + (roundIndex+1) + '/file-' + id;
  const fmt = n => n.toLocaleString('en-US');
  const filter = el('div','diff-filter');
  grid.before(filter);
  filter.hidden = true;
  let current, request, report, groups, selected, full, filtered, pendingLine;

  function cell(row, side) {
    const num = row[side];
    const changed = row.text === undefined;
    const before = side === 'left';
    const area = el('div','diff-cell');
    if (num == null) {
      area.classList.add('spacer');
      area.setAttribute('aria-hidden','true');
      return area;
    }
    if (changed) area.classList.add(before ? 'removed' : 'added');
    const gutter = el('span','gutter',num);
    gutter.append(el('i','',changed ? (before ? '−' : '+') : ''));
    const code = el('code');
    // 所有文件正文都按文本插入，绝不作为页面标记执行。
    if (!changed) code.textContent = row.text;
    else {
      const parts = before ? row.old : row.new;
      for (const [n, piece] of parts.entries()) {
        if (piece) code.append(n % 2 ? el('mark','',piece) : piece);
      }
      const ending = row[side+'_end'];
      if (ending) code.append(el('small','line-end',ending));
    }
    area.append(gutter, code);
    return area;
  }

  function lines(start,end) {
    const frag = document.createDocumentFragment();
    for (let i=start; i<end; i++) {
      const row = report.rows[i], pair = el('div','diff-line');
      pair.dataset.line = i;
      pair.append(cell(row,'left'),cell(row,'right'));
      frag.append(pair);
    }
    return frag;
  }

  function fold(start,end) {
    const count = report.rows.slice(start,end).filter(r=>r.metadata).length;
    const extra = count ? ' 行原文，含 '+fmt(count)+' 行元数据' : ' 行未修改内容';
    const button = el('button','diff-fold','展开 '+fmt(end-start)+extra);
    button.prepend(icon('arrow'));
    button.onclick = () => {
      const at = button.getBoundingClientRect().top;
      const replacement = lines(start,end);
      const first = replacement.firstChild;
      button.replaceWith(replacement);
      grid.scrollTop += first.getBoundingClientRect().top-at;
    };
    return button;
  }

  function locate(i,scroll,side) {
    const row = grid.querySelector('[data-line="'+i+'"]');
    grid.querySelector('.position')?.classList.remove('position');
    grid.querySelector('.diff-target')?.classList.remove('diff-target');
    row.classList.add('position');
    if (side) row.children[side==='left' ? 0 : 1].classList.add('diff-target');
    if (scroll) grid.scrollTop += row.getBoundingClientRect().top-grid.getBoundingClientRect().top-78;
  }

  function jump(index, scroll = true) {
    if (!groups.length) return;
    selected = index;
    locate(groups[index].first, scroll);
    $('diff-count').textContent = (index+1)+' / '+groups.length;
    prev.disabled = index === 0;
    next.disabled = index === groups.length-1;
  }

  // 评审指向旧版本行，修复记录指向新版本行。按目标侧的原始行号定位。
  function focusLine(line,side='right') {
    if (!Number.isInteger(line) || line<1 || !['left','right'].includes(side)) return;
    if (!report) {
      if (request) pendingLine = [line,side];
      return;
    }
    const index = report.rows.findIndex(row=>row[side]===line);
    if (index < 0) return;
    if (!grid.querySelector('[data-line="'+index+'"]')) showLines(true);
    const group = groups.findIndex(g=>g.end>index);
    jump(group<0 ? groups.length-1 : group,false);
    locate(index,true,side);
  }

  function filterControl(onlyMetadata) {
    filter.replaceChildren();
    filter.hidden = !report.metadata || onlyMetadata;
    if (!report.metadata) return;
    const reasons = new Map();
    for (const row of report.rows) {
      if (row.metadata) reasons.set(row.metadata,(reasons.get(row.metadata)||0)+1);
    }
    const compact = !full && filtered;
    const toggle = el('button','diff-toggle-meta',compact ? '显示原始变更' : '折叠元数据');
    toggle.onclick = () => { filtered = !compact; showLines(false,true); };
    const total = fmt(report.metadata)+' 行元数据';
    if (onlyMetadata) {
      const card = el('div','diff-summary');
      const tags = el('div','diff-reasons');
      for (const [key,count] of reasons) tags.append(el('span','',key+' · '+fmt(count)));
      card.append(icon('compare'),el('strong','','仅运行记录有变化'),
        el('p','','已折叠 '+total+'，报告其余内容一致。'),tags,toggle);
      return card;
    }
    const text = (compact ? '智能过滤' : '原始内容')+' · '+total+'（'+[...reasons.keys()].join('、')+'）';
    filter.append(el('span','',text),toggle);
  }

  function showLines(showAll, reset=false) {
    const previous = reset ? 0 : groups[selected]?.first ?? 0;
    full = showAll;
    context.setAttribute('aria-pressed',!full);
    all.setAttribute('aria-pressed',full);
    const compact = !full && filtered;
    // 保留三行上下文，但不能让相邻的元数据行随上下文一起显示。
    groups = [];
    for (const [i,row] of report.rows.entries()) {
      if (row.text !== undefined || (compact && row.metadata)) continue;
      let start = i, end = i+1;
      while (start>0 && start>i-3 && !(compact && report.rows[start-1].metadata)) start--;
      while (end<report.rows.length && end<i+4 && !(compact && report.rows[end].metadata)) end++;
      const last = groups[groups.length-1];
      if (last && last.end >= start) last.end = end;
      else groups.push({first:i,start,end});
    }
    const summary = filterControl(!groups.length);
    if (!groups.length) {
      grid.replaceChildren(summary || el('p','empty',report.change+'空文件'));
      $('diff-count').textContent = '—';
      prev.disabled = next.disabled = true;
      return;
    }
    selected = Math.max(0,groups.findIndex(g=>g.end>previous));
    const frag = document.createDocumentFragment();
    let last = 0;
    if (full) frag.append(lines(0,report.rows.length));
    else {
      for (const g of groups) {
        if (g.start > last) frag.append(fold(last,g.start));
        frag.append(lines(g.start,g.end));
        last = g.end;
      }
      if (last < report.rows.length) frag.append(fold(last,report.rows.length));
    }
    grid.replaceChildren(frag);
    if (reset) grid.scrollTop = 0;
    jump(selected,!reset);
  }

  function show(reportData) {
    report = reportData;
    const stats = $('diff-stats');
    stats.replaceChildren(el('span','positive','+'+fmt(report.added)),el('span','negative','−'+fmt(report.removed)));
    const left = $('diff-left'), right = $('diff-right');
    left.replaceChildren(el('span','','变更前'), el('small','', report.change === '新增' ? '无此文件' : fmt(report.before_lines)+' 行'));
    right.replaceChildren(el('span','','变更后'), el('small','', report.change === '移除' ? '已移除' : fmt(report.after_lines)+' 行'));
    picker.title = report.path;
    all.disabled = context.disabled = !report.rows.length;
    filtered = !!report.metadata;
    showLines(false,true);
    if (pendingLine) focusLine(...pendingLine);
    pendingLine = null;
  }

  function hide() {
    if (request) request.abort();
    current = request = report = pendingLine = null;
    filter.hidden = true;
    filter.replaceChildren();
    if (modal.open) modal.close();
    grid.replaceChildren();
  }

  function back() {
    hide();
    if (onBack?.() === true) return;
    history.replaceState(null,'','#loop-'+(roundIndex+1));
  }

  async function sync(files) {
    const m = location.hash.match(/^#loop-([1-9]\d*)\/file-([0-9a-f]{64})$/);
    if (!m || +m[1] !== roundIndex+1) {
      if (modal.open) hide();
      return;
    }
    const id = m[2], file = files.find(f=>f.id===id);
    if (current === id && file) return;
    if (request) request.abort();
    current = id;
    report = pendingLine = null;
    filter.hidden = true;
    filter.replaceChildren();
    const fromIssue = !!history.state?.fromQuality;
    $('diff-back').querySelector('span').textContent = fromIssue ? '问题追踪' : '第 '+m[1]+' 轮';
    $('diff-back').title = fromIssue ? '返回需求和关联问题' : '返回本轮对比';
    picker.replaceChildren(...files.map(f=>new Option(f.name, f.id)));
    picker.value = id;
    picker.disabled = files.length<=1;
    picker.title = file?.name || '';
    $('diff-stats').replaceChildren();
    $('diff-count').textContent = '—';
    $('diff-left').textContent = '变更前';
    $('diff-right').textContent = '变更后';
    all.disabled = context.disabled = prev.disabled = next.disabled = true;
    grid.replaceChildren(el('p','empty',file ? '正在核对历史版本…' : '该文件不在本轮变动清单中。'));
    if (!modal.open) modal.showModal();
    if (!file) return;
    const controller = new AbortController();
    request = controller;
    const timer = setTimeout(()=>controller.abort(),20000);
    try {
      const response = await monitorFetch('/api/diffs/'+id,{signal:controller.signal});
      const payload = await response.json();
      if (request !== controller) return;
      if (!response.ok) {
        grid.replaceChildren(el('p','empty',payload.error || '历史版本暂时不可用。'));
      } else if (payload.round === roundIndex+1 && payload.name === file.name) show(payload);
      else grid.replaceChildren(el('p','empty','当前轮次已变化，请重新选择文件。'));
    } catch {
      if (request !== controller) return;
      const retry = el('button','diff-retry','重新读取');
      retry.onclick = () => { current = null; sync(files); };
      grid.replaceChildren(el('p','empty','无法加载文件差异。'), retry);
    } finally {
      clearTimeout(timer);
      if (request === controller) request = null;
    }
  }
  picker.onchange = () => {
    history.replaceState({fromQuality:history.state?.fromQuality},'',route(picker.value));
    insights.sync();
  };
  $('diff-back').onclick = back;
  $('diff-close').onclick = back;
  modal.oncancel = event => { event.preventDefault(); back(); };
  modal.onclick = event => { if (event.target===modal) back(); };
  prev.onclick = () => jump(selected-1);
  next.onclick = () => jump(selected+1);
  all.onclick = () => { if (!full) showLines(true); };
  context.onclick = () => showLines(false);
  return {route, sync, hide, focusLine};
}
