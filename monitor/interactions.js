'use strict';

// 与流程图共用当前版本的预览和轮询。切到交互页才读取各次派发记录。
function createInbox() {
  const filter = $('stage-filter'), list = $('messages'), detail = $('dispatch');
  const types = document.querySelectorAll('#inbox [data-filter]');
  const names = {
    inputs:'原始输入', system:'调度器', '2.3.request':'验证侧提需',
    '2.3.offer':'设计侧对接', '2.3.confirm':'验证侧确认',
    '3.3':'构建与自检', '3.4':'验证与回归', '3.5.check':'验证侧归因',
  };
  const priority = {
    '2.split':'1','2.units':'2.split','2.criteria':'1','3.mutants':'3.4','3.mutation':'3.mutants',
    '2.3.request':'2.2', '2.3.offer':'2.3.request', '2.3.confirm':'2.3.offer',
    '2.3.judge':'2.3.confirm', '2.4':'2.3.judge', '2.5':'2.3.judge', '2.6':'2.4',
    '3.1':'2.6', '3.2':'2.6', '3.3':'3.1', '3.4':'3.1', '3.5.debug':'3.4', '3.5.audit':'3.4', '3.5':'3.4', '4':'3.5',
  };
  let feed, pending = false, chosen = null, type = 'all', version = '', error = '';
  const step = key => pairedTask(key) || ['2.3.judge','3.5.debug','3.5.audit'].includes(key) ? key : key.split('.').slice(0, 2).join('.');
  const title = key => names[key] || data.nodes.find(n => n.id === step(key))?.title || key;
  const role = key => key === 'system' || key === 'inputs' ? title(key) : stepLabel(step(key)) + ' ' + title(key);
  const isReview = row => isCollaborative(data.flow) ? pairedTask(row.task) || ['3.5.debug','3.5.audit'].includes(row.task) :
    ['review','decision','reuse'].includes(row.kind) || ['2.3.judge','2.6'].includes(row.step);
  const time = at => new Date(at).toLocaleTimeString('zh-CN', {hour12:false});

  function resetFilter(next, stage) {
    chosen = null;
    version = '';
    type = next;
    filter.value = stage;
    types.forEach(b => b.setAttribute('aria-pressed', b.dataset.filter === type));
    list.scrollTop = 0;
    render();
  }

  $('related').hidden = false;
  $('related').onclick = () => {
    initStages();
    resetFilter('all', selected);
    location.hash = 'agents';
    requestAnimationFrame(() => $('inbox').scrollIntoView({block:'start'}));
  };
  types.forEach(b => b.onclick = () => resetFilter(b.dataset.filter, filter.value));
  filter.onchange = () => resetFilter(type, filter.value);
  $('back-feed').onclick = () => {
    $('inbox').scrollIntoView();
    list.querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
  };

  async function sync() {
    if ($('inbox').hidden || !latest || pending) return;
    if (feed && feed.run_id === latest.run_id && feed.updated === latest.updated && !feed.preparing) return;
    pending = true;
    try {
      const response = await monitorFetch('/api/interactions', {signal:AbortSignal.timeout(12000)});
      if (!response.ok) throw new Error();
      const next = await response.json();
      if (next.run_id !== latest.run_id || next.updated !== latest.updated) return;
      feed = next;
      error = '';
    } catch {
      error = '交互记录暂时不可用，正在重试。';
    } finally {
      pending = false;
      render();
    }
  }

  // 同一批独立席位只有在材料和版本一致时才合并，裁决单独列出。
  function group(items) {
    const visits = new Map(), rows = [], reviews = new Map();
    for (const item of items) {
      const id = item.step;
      if (!visits.has(id)) visits.set(id, new Set());
      const attempts = visits.get(id);
      attempts.add(item.attempt ?? item.id);
      const row = {...item, seats:[]};
      if (data.visits) {
        if (attempts.size > (data.visits[id] || 0)) continue;
        const node = data.nodes.find(n => n.id === id);
        if (attempts.size === data.visits[id] && node?.status === 'RUNNING') {
          if (item.kind === 'reuse') continue;
          if (item.kind === 'decision' && phase(node) !== 'sending') continue;
          if (item.task === '2.3.confirm' && phase(node) !== 'sending') continue;
          row.status = 'RUNNING';
          delete row.result;
          delete row.exchange;
        }
      }
      if (item.kind === 'review') {
        const key = id + '/' + item.attempt + '/' + JSON.stringify(item.materials);
        if (reviews.has(key)) {
          const batch = reviews.get(key);
          batch.seats.push(item);
          if (item.status === 'RUNNING' || item.status === 'WAITING') batch.status = item.status;
          continue;
        }
        row.seats.push(item);
        reviews.set(key, row);
      }
      rows.push(row);
    }
    return rows.reverse();
  }

  function directions(row) {
    const src = [...new Set(row.materials.map(m => m.source))];
    if (isCollaborative(data.flow) && row.kind === 'decision') {
      if (row.task === '2.units') return [role(src.includes('3.5') ? '3.5' : '2.split'),role(row.task),Math.max(0,src.length-1)];
      if (row.task === '3.sync') return ['设计与验证双方',role(row.task),0];
      if (pairedTask(row.task)) return [reviewSeats(data,row.task.split('.')[1]).map(k=>pairNames[k]).join(' 与 '),role(row.task),0];
      const source = ['3.5.audit','3.5.debug','3.4','3.3'].find(key=>src.includes(key)) || 'system';
      return [role(source),role(row.task),Math.max(0,src.length-1)];
    }
    if (row.kind === 'decision') return [role(data.flow === 'dual' ? '3.5.check' : row.step), '调度器', 0];
    const match = src.find(key => step(key) === filter.value && filter.value !== row.step);
    const primary = isCollaborative(data.flow) && row.task === '3.3' ? (src.includes('3.plan') ? '3.plan' : '3.sync') :
      pairedTask(row.task) ? (row.task.startsWith('3.plan') ? '3.sync' : '3.5') :
      isCollaborative(data.flow) && ['3.1','3.2'].includes(row.task) ?
      (src.includes('3.sync') ? '3.sync' : data.flow==='hierarchical' ? '2.units' :
        src.includes('2.criteria') ? '2.criteria' : 'inputs') :
      data.flow === 'dual' && ['3.1','3.2'].includes(row.task) ? '2.3.confirm' :
      priority[row.task] || priority[row.step];
    const first = row.materials.find(m => m.feedback)?.source || (src.includes(primary) ? primary : null);
    const key = match || first || src.find(s => !['system','inputs'].includes(s)) || src[0] || 'system';
    const target = row.kind === 'review' && data.flow !== 'dual' ? role(row.step) : role(row.task);
    return [role(key), target, Math.max(src.length - 1, 0)];
  }

  function route(row) {
    const [from, to, more] = directions(row);
    const line = el('div','parties');
    line.append(el('strong','',from));
    if (more) {
      const others = el('small','', '+' + more);
      others.title = '其他来源　' + [...new Set(row.materials.map(m => role(m.source)))].filter(s => s !== from).join('、');
      line.append(others);
    }
    line.append(icon('send'), el('strong','',to));
    if (row.seats.length > 1) {
      const seats = el('small','', '×' + row.seats.length);
      seats.title = '独立评审席位　' + row.seats.map(s => s.task).join('、');
      line.append(seats);
    }
    return line;
  }

  function materialName(m) {
    return {'observation-request.json':'观测需求', 'observation.json':'接口约定',
      'acceptance.json':'验收矩阵'}[m.name] || m.name.replace(/\.md$/, '');
  }

  function blurb(row) {
    if (isCollaborative(data.flow)) {
      if (row.task === '2.split') return '拆分模块并分配需求与集成场景';
      if (row.task === '2.units') return '并行调度子模块协作与审查';
      if (row.task === '2.criteria') return '按原文冻结必测场景';
      if (row.task === '3.mutants') return '为高风险场景与评审反例设计变异';
      if (row.task === '3.mutation') return '逐项实测检查器能否检出错误';
      if (row.task === '3.sync') return '第 '+row.round+' 轮同步';
      if (pairedTask(row.task)) return '第 '+row.round+' 轮'+pairTitles[row.task.split('.')[1]];
      if (row.task === '3.5') return '核对验收条件';
      if (row.task === '3.5.debug') return '独立只读分析失败证据';
      if (row.task === '3.5.audit') return '对照 SPEC 核查设计与验证';
    }
    if (row.kind === 'decision') return data.flow === 'dual' ? '核对归因及验收门槛' : row.materials.length + ' 份独立评审意见';
    if (row.kind === 'reuse') return '沿用原批准结论，未启动新评审';
    if (row.kind === 'feedback') return row.materials.find(m => m.feedback).name;
    const materials = row.materials;
    if (!materials.length) return '暂无可展示的材料';
    const sender = directions(row)[0];
    const main = materials.filter(m => role(m.source) === sender);
    const head = main.slice(0,2).map(materialName).join('、');
    return head + (materials.length > Math.min(2, main.length) ? ' 等 ' + materials.length + ' 项' : '');
  }

  function message(row, active) {
    const button = el('button','message');
    button.dataset.message = row.id;
    button.dataset.kind = row.kind;
    button.dataset.running = row.status === 'RUNNING';
    button.setAttribute('aria-pressed', active);
    const meta = el('span','stamp');
    meta.append(el('time','',time(row.at)));
    const label = {feedback:'反馈', decision:'裁决', review:'评审', reuse:'复用', agent:'派发', eda:'执行', acceptance:'交付'};
    const action = {'2.split':'拆分','2.units':'调度','2.3.judge':'判断', '2.6':'终检', '3.5.check':'归因',
      '2.criteria':'场景','3.mutants':'变异方案','3.mutation':'变异测试',
      '3.sync':'同步','3.5.debug':'查因','3.5.audit':'审查'}[row.task] || label[row.kind];
    meta.append(el('small','',row.status === 'RUNNING' ? '处理中' : action));
    const text = el('div','communication');
    const brief = el('p','',blurb(row));
    if (row.result) brief.append(el('span','outcome',' · ' + row.result));
    text.append(route(row), brief);
    button.append(meta, text, icon('arrow'));
    button.onclick = () => {
      chosen = row.id;
      for (const child of list.querySelectorAll('button')) child.setAttribute('aria-pressed', child === button);
      receipt(row);
      if (matchMedia('(max-width:815px)').matches) $('receipt').scrollIntoView();
    };
    return button;
  }

  function material(m) {
    const file = m.file_id && data.files.find(f => f.id === m.file_id);
    const item = el(file ? 'button' : 'div', 'material');
    item.append(icon(m.feedback ? 'cycle' : file?.kind === 'code' ? 'code' : 'file'));
    const text = el('span','',m.name);
    if (file) {
      item.title = file.path;
      item.onclick = () => preview(file);
    }
    item.append(text);
    if (file) item.append(icon('arrow'));
    else if (m.signal) item.append(el('small','','调度状态'));
    else if (m.history) item.append(el('small','','历史输入'));
    else if (m.version !== undefined) item.append(el('small','',m.file_id ? '仅列名称' : '历史版本'));
    return item;
  }

  function receipt(row, keep=false) {
    const scroll = keep ? detail.scrollTop : 0;
    const badge = $('dispatch-state');
    badge.hidden = !row;
    detail.replaceChildren();
    if (!row) {
      detail.append(el('p','empty','暂无交接详情'));
      return;
    }
    const status = {COMPLETE:'已提交', ENDED:'历史任务', PASS:'通过', DONE:'已完成', REUSED:'已复用'};
    badge.dataset.state = row.status;
    badge.textContent = status[row.status] || labels[row.status] || '已派发';
    const intro = el('div','recipient');
    intro.dataset.kind = row.kind;
    const tasks = row.seats.length > 1 ? row.seats.map(s => s.id).join('、') : row.id;
    const reuse = row.kind === 'reuse';
    const at = new Date(row.at).toLocaleString('zh-CN',{hour12:false});
    intro.append(route(row), el('p','', reuse ? '复用决定 ' + at : '任务启动 ' + at + '  ·  ' + tasks));
    if (byActor(data)) {
      const actor = actorOf(row.task);
      if (actor) {
        const who = el('p','recipient-role','执行者　' + DUAL_ACTOR_NAMES[actor]);
        who.dataset.actor = actor;
        intro.append(who);
      }
    }
    detail.append(intro, el('h3','',reuse ? '复用依据' : '要做什么'), el('p','goal',row.goal));
    if (row.result) detail.append(el('p','verdict','处理结果　' + row.result));
    else if (row.expected.length) detail.append(el('p','expected','需提交　' + row.expected.join('、')));
    if (row.exchange) detail.append(exchangeEntry(row.exchange));
    if (pairedTask(row.task) || row.materials.some(m=>m.feedback && pairedTask(m.source))) {
      detail.append(journeyLink('#collab/reviews','查看'+reviewTitle(data)+'与反馈'));
    } else if (row.task==='3.5.audit') {
      const record = data.collab.audits?.find(a=>a.attempt===row.attempt && a.round===row.round);
      if (record) detail.append(journeyLink(auditRoute(record.attempt),'查看本次功能点审查与证据'));
    } else if (['2.split','2.units'].includes(row.task)) {
      detail.append(journeyLink(unitRoute(),'查看模块分工、进度与回派记录'));
    } else if (isCollaborative(data.flow) && row.task.startsWith('3.')) {
      detail.append(journeyLink(collabTarget(row.task,row.batch_id),row.batch_id ? '查看批次认领与复验' : '查看协作空间'));
    }
    if (row.batch_id) {
      const batch = data.collab?.batches.find(b=>b.batch_id===row.batch_id);
      if (batch) detail.append(batchEntry(batch));
    }
    const heading = el('h3','',row.materials.some(m => m.signal) ? '交接材料与调度状态' : '交接材料');
    heading.append(el('small','',row.materials.length + ' 项'));
    detail.append(heading);
    const groups = new Map();
    for (const m of row.materials) {
      const name = role(m.source);
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(m);
    }
    const primary = directions(row)[0];
    for (const [name, materials] of [...groups].sort(([a],[b]) => Number(b === primary) - Number(a === primary))) {
      const block = el('section','sender');
      block.append(el('h4','',name));
      materials.forEach(m => block.append(material(m)));
      detail.append(block);
    }
    if (!groups.size) detail.append(el('p','expected','暂无可展示的材料'));
    detail.append(el('p','footnote','根据调度记录与任务包整理。仅列出可展示的材料，带箭头的文件可预览当前版本。'));
    detail.scrollTop = scroll;
  }

  function initStages() {
    const collab = isCollaborative(data.flow);
    $('inbox').querySelector('[data-filter="review"]').textContent = collab ? (auditNode(data) ? '查因与审查' : '查因') : data.flow === 'dual' ? '归因' : '评审';
    $('inbox').querySelector('[data-filter="feedback"]').textContent = collab ? '批次' : '反馈';
    const layout = data.flow + ':' + data.nodes.map(n => n.id).join(',');
    if (filter.dataset.layout !== layout) {
      const previous = filter.value;
      filter.dataset.layout = layout;
      filter.replaceChildren(new Option(byActor(data) ? '全部任务' : '全部阶段',''));
      let stages = filter;
      if (byActor(data)) {
        const authors = el('optgroup');
        authors.label = '按执行者';
        for (const name of authorRoles) {
          if (authorSteps(name).length) authors.append(new Option(DUAL_ACTOR_NAMES[name], name));
        }
        stages = el('optgroup');
        stages.label = '按收发步骤';
        filter.append(authors, stages);
      }
      for (const n of data.nodes) stages.append(new Option(role(n.id),n.id));
      if ([...filter.options].some(o => o.value === previous)) filter.value = previous;
    }
  }

  // 只在从追踪页进入时定位一次，以免轮询打断用户手动切换记录。
  let target;
  function locate(id) {
    target = id;
    if (id) resetFilter('all','');
  }

  function render() {
    if ($('inbox').hidden || !data) return;
    initStages();
    const ready = feed && feed.run_id === data.run_id;
    if (!ready) chosen = null;
    const notice = error || (ready && feed.unavailable ?
      feed.unavailable + ' 个任务的派发记录尚未生成或无法核实，已略过。' : '');
    $('inbox-note').hidden = !notice;
    $('inbox-note').textContent = notice;
    const stamp = JSON.stringify([data.run_id, data.collab?.workspace?.seq, ready && feed.updated, ready && feed.unavailable,
      data.visits, data.visits && data.nodes.map(n => phase(n)), type, filter.value]);
    if (version === stamp) return;
    version = stamp;
    const byAuthor = authorRoles.includes(filter.value);
    const rows = ready ? group(feed.items).filter(row =>
      (type === 'all' || (type === 'review' ? isReview(row) : row.kind === type)) &&
      (byAuthor ? actorOf(row.task) === filter.value :
        !filter.value || filter.value === row.step || row.materials.some(m => step(m.source) === filter.value))) : [];
    const requested = ready && target;
    if (requested) { chosen = target; target = null; }
    const current = rows.find(r => r.id === chosen) || (!requested && rows[0]);
    if (requested && !current) {
      $('inbox-note').hidden = false;
      $('inbox-note').textContent = '此轮派发记录暂时不可用。';
    }
    const focus = document.activeElement?.dataset.message;
    const anchor = Array.from(list.children).find(c => c.dataset.message === chosen);
    const anchorY = anchor?.getBoundingClientRect().top;
    $('message-count').textContent = rows.length;
    list.replaceChildren(...rows.map(r => message(r, r === current)));
    if (!rows.length) list.append(el('p','empty',error || (!ready ? '正在读取交接记录…' :
      feed.items.length ? '没有符合条件的交互' : '等待首次派发')));
    const replacement = Array.from(list.children).find(c => c.dataset.message === chosen);
    if (replacement && anchor) list.scrollTop += replacement.getBoundingClientRect().top - anchorY;
    else list.scrollTop = 0;
    if (focus) Array.from(list.children).find(c => c.dataset.message === focus)?.focus({preventScroll:true});
    receipt(current, !!chosen && current?.id === chosen);
    if (requested && replacement) {
      list.scrollTop += replacement.getBoundingClientRect().top - list.getBoundingClientRect().top - 12;
      detail.scrollTop = 0;
      if (matchMedia('(max-width:815px)').matches) $('receipt').scrollIntoView();
    }
  }

  return {render, sync, locate};
}
