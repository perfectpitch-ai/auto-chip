'use strict';

function createStats() {
  const review = createReviewTimeline();
  const colors = ['#57d9ff', '#ae95ff', '#49dfb2', '#ffc174', '#ff8496'];
  const opened = new Set();
  let report, pending = false, error = false;
  $('metrics-tab').hidden = false;

  const running = m => m.stages.some(stage => stage.steps.some(step => step.tasks.some(t => t.running)));
  const number = x => x == null ? '—' : x.toLocaleString('en-US');
  function total(usage) {
    return (usage.partial && usage.total != null ? '≥ ' : '') + number(usage.total);
  }
  function duration(ms) {
    if (ms == null) return '—';
    if (ms > 0 && ms < 1) return '<1 ms';
    if (ms < 1000) return Math.round(ms) + ' ms';
    if (ms < 60000) return (ms / 1000).toFixed(ms < 10000 ? 2 : 1) + ' s';
    const secs = Math.round(ms / 1000);
    return [Math.floor(secs / 3600), Math.floor(secs / 60) % 60, secs % 60]
      .map(v => String(v).padStart(2, '0')).join(':');
  }

  function stepSummary(id) {
    if (!report || report.run_id !== data.run_id || report.flow !== data.flow || demoTimer) return '';
    const step = report.stages.flatMap(s => s.steps).find(s => s.id === id);
    if (!step?.tasks.length) return '';
    return (step.reused ? '本轮复用　·　' : '') + '累计耗时 ' + duration(step.active_ms) + (step.usage.jobs ?
      '　·　' + (step.usage.total == null ? 'Token 未上报' : total(step.usage) + ' Token') : '');
  }

  function value(label, amount) {
    const cell = el('div','stat-value');
    cell.append(el('small','',label), el('strong','',amount));
    return cell;
  }

  function chart(usage, models, actors) {
    $('metering').textContent = usage.jobs ? '完整计量 ' + usage.reported + ' / ' + usage.jobs + ' 次' : '暂无调用';
    const chart = $('token-summary'), rows = $('model-usage');
    const ring = el('div','ring');
    ring.setAttribute('aria-hidden','true');
    const body = el('div','tokens');
    body.append(value(usage.partial ? '已记录 Token' : 'Token 总量', number(usage.total)));
    const io = el('div','io');
    io.append(value('输入',number(usage.input)),value('输出',number(usage.output)));
    body.append(io);
    chart.replaceChildren(ring,body);
    const sorted = [...models].sort((a,b) => (b.usage.total || 0) - (a.usage.total || 0));
    const confirmed = models.filter(m => m.model).length;
    ring.append(el('strong','',confirmed || '—'),el('span','','已确认模型'));
    const parts = [];
    let offset = 0;
    rows.replaceChildren(el('h3','','分模型用量'));
    for (const [i, item] of sorted.entries()) {
      const color = item.model ? colors[i % colors.length] : '#8999b3';
      const u = item.usage;
      const pct = usage.total ? 100 * (u.total || 0) / usage.total : 0;
      if (pct) {
        parts.push(color + ' ' + offset + '% ' + (offset + pct) + '%');
        offset += pct;
      }
      const row = el('div','model-row');
      row.style.setProperty('--accent',color);
      const head = el('div','model-name');
      head.append(el('i'),el('b','',item.model || '未确认模型'),el('strong','',total(u)));
      const line = el('div','model-bar');
      const fill = el('i');
      fill.style.width = pct + '%';
      line.append(fill);
      const info = el('div','model-counts');
      info.append(el('span','','输入 ' + number(u.input)), el('span','','输出 ' + number(u.output)),
        el('span','',u.jobs + ' 次' + (u.total != null && usage.total ? ' · ' + pct.toFixed(1) + '%' : '')));
      row.append(head,line,info);
      rows.append(row);
    }
    if (parts.length) ring.style.background = 'conic-gradient(' + parts.join(',') + ')';
    if (!sorted.length) rows.append(el('p','empty','等待首次 Agent 调用'));
    if (actors?.length) {
      rows.append(el('h3','','分角色用量'));
      for (const item of actors) {
        const row = el('div','actor-usage');
        row.dataset.actor = item.actor;
        const name = el('div','model-name');
        name.append(el('i'),el('b','',DUAL_ACTOR_NAMES[item.actor]),el('strong','',total(item.usage)));
        const info = el('div','model-counts');
        info.append(el('span','',item.usage.jobs+' 次调用'), el('span','','耗时 '+duration(item.active_ms)));
        row.append(name,info);
        rows.append(row);
      }
    }
    $('usage-note').textContent = (data.demo ? '模拟数据，仅用于演示。' : '') +
      (data.flow==='hierarchical' ? '主流程用量不含子模块 Token。' : '') +
      (usage.partial ? '计量不全，合计和占比只使用已上报的数值。' : '') +
      '按网关记录累计输入和输出，含返工与重试。作业结束后更新，缺失值显示为 —。' +
      (usage.cli ? '直连 CLI 自报值可在步骤详情查看，未计入合计。' : '');
  }

  function taskDetails(task) {
    const item = el('div','attempt');
    const header = el('div');
    const id = task.task + (task.attempt ? ' · a' + task.attempt : '');
    header.append(el('strong','',id));
    if (task.actor) {
      const role = el('span','',dualCallName(task,report.flow));
      role.dataset.actor = task.actor;
      header.append(role);
    }
    if (task.agent) header.append(el('span','',task.model || '未确认模型'));
    else if (!task.actor) header.append(el('span','','调度 / 执行'));
    header.append(el('b','',duration(task.active_ms)));
    item.append(header);
    const acrossDays = new Date(report.started_at).toDateString() !== new Date(report.as_of).toDateString();
    const time = at => !Number.isFinite(Date.parse(at)) ? '—' : new Date(at).toLocaleTimeString('zh-CN',{
      ...(acrossDays ? {month:'2-digit',day:'2-digit'} : {}),
      hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false,fractionalSecondDigits:3
    });
    const line = [time(task.started_at) + ' → ' +
      (task.running ? '执行中' : task.finished_at ? time(task.finished_at) : '—')];
    if (task.job_ms != null) line.push('作业 ' + duration(task.job_ms));
    if (task.agent) {
      const cli = task.source === 'cli';
      line.push((cli ? 'CLI 参考 · ' : '') + '输入 ' + number(cli ? task.cli_input : task.input) +
        ' / 输出 ' + number(cli ? task.cli_output : task.output));
    }
    item.append(el('p','',line.join('　')));
    return item;
  }

  function lane(row, name, isStage, tasks, elapsed) {
    const line = el(isStage ? 'div' : 'button',isStage ? 'lane group-line' : 'lane step-line');
    const label = el('span','lane-title');
    if (!isStage) {
      line.dataset.timing = row.id;
      line.disabled = !tasks.length;
      label.append(icon('arrow'));
    }
    if (row.reused) {
      line.title = name + '本轮复用已批准的结论，下方仅列出历史调用';
      name = name.replace('方案评审','评审') + ' · 复用';
    }
    const code = row.id === '23' || (report.flow === 'collab' && !data.collab?.assurance && row.id === '3') ?
      '02+03' : '0' + row.id;
    label.append(el('small','',isStage ? code : stepLabel(row.id)),row.id==='3.5.audit' ? '独立审查' : name);
    const rail = el('span','rail');
    for (const task of tasks) {
      if (task.offset_ms == null || task.active_ms == null || !elapsed) continue;
      const part = el('i',task.running ? 'live' : '');
      part.style.left = (100 * task.offset_ms / elapsed) + '%';
      part.style.width = (100 * task.active_ms / elapsed) + '%';
      if (task.actor) part.dataset.actor = task.actor;
      part.title = [task.task,dualCallName(task,report.flow),duration(task.active_ms)].filter(Boolean).join(' · ');
      rail.append(part);
    }
    line.append(label,rail,el('span','',duration(row.active_ms)),el('span','',total(row.usage)));
    if (isStage) return line;
    const wrap = el('div','step-row');
    const more = el('div','attempts');
    function toggle(expand) {
      more.hidden = !expand;
      line.setAttribute('aria-expanded',expand);
      if (expand) more.replaceChildren(...tasks.map(taskDetails));
    }
    toggle(opened.has(row.id));
    line.onclick = () => {
      if (more.hidden) opened.add(row.id);
      else opened.delete(row.id);
      toggle(more.hidden);
    };
    wrap.append(line, more);
    return wrap;
  }

  function timeline(m) {
    const stageNames = {'1':'输入检查','2':'方案与评审','3':'实现与验证','23':'设计与验证','4':'冻结交付'};
    if (m.flow === 'collab') Object.assign(stageNames,{'2':'必测场景','3':'协作与仿真'});
    if (m.flow === 'hierarchical') Object.assign(stageNames,{'2':'拆分与子模块','3':'顶层集成'});
    const rest = m.elapsed_ms == null ? null : Math.max(0,m.elapsed_ms - (m.active_ms || 0));
    $('durations').replaceChildren(value('总历时',duration(m.elapsed_ms)),
      value('累计执行',duration(m.active_ms)),value('等待及调度间隔',duration(rest)));
    const board = $('timeline');
    const focus = document.activeElement?.dataset.timing;
    const columns = el('div','lane columns');
    const axis = el('span','axis');
    axis.append(el('span','','开始'),el('span','',duration(m.elapsed_ms)));
    columns.append(el('span','','阶段 / 步骤'),axis,el('span','','执行耗时'),el('span','','Token'));
    const content = document.createDocumentFragment();
    content.append(columns);
    for (const stage of m.stages) {
      const group = el('section','phase-group');
      group.style.setProperty('--accent', stage.id === '23' ? 'var(--mint)' : colors[Number(stage.id)-1]);
      const tasks = stage.steps.flatMap(s => s.tasks);
      group.append(lane(stage,stageNames[stage.id],true,tasks,m.elapsed_ms));
      for (const step of stage.steps) {
        const n = data.nodes.find(n => n.id === step.id);
        if (n || step.tasks.length) group.append(lane(step,n?.title || '历史步骤',false,step.tasks,m.elapsed_ms));
      }
      content.append(group);
    }
    board.replaceChildren(content);
    if (focus) board.querySelector('[data-timing="' + focus + '"]')?.focus({preventScroll:true});
    const plans = m.stages.find(s => s.id === '2');
    $('plan-timing').hidden = plans?.plan_elapsed_ms == null;
    $('plan-duration').textContent = duration(plans?.plan_elapsed_ms);
    const overlap = plans?.review_overlap_ms;
    $('timing-note').textContent = (m.timing_incomplete ? '部分任务缺少时间边界，耗时可能不完整。' : '') +
      (m.flow === 'dual' ? '蓝色表示设计 Agent，橙色表示验证 Agent。展开 2.3 查看对齐分工，展开 3.5 查看验证归因和程序裁决。' : '') +
      (m.flow === 'hierarchical' ? '仅统计主流程任务。子模块协作由调度器汇总，调用次数见模块分工。' : '') +
      (data.collab?.reviews ? '方案评审和出口一致性校验均采用'+reviewTitle(data)+'。' : '') +
      (isCollaborative(m.flow) ? (auditNode(data) ?
        '蓝色为设计，橙色为验证，紫色为 Debug，绿色为独立审查。仿真达标后审查，未达标时查因。' :
        '蓝色为设计，橙色为验证，紫色为 Debug。双方同步后继续协商或进入构建。仿真通过时本轮跳过 Debug。') : '') +
      (overlap != null ? '设计与验证评审的调度时间重叠 ' + duration(overlap) + '。' : '') +
      (plans?.steps.some(step => step.reused) ? '复用上轮结论的步骤仅统计历史调用。' : '') +
      '总历时包含等待。执行耗时按调度记录合并重叠区间，同一行的多段色条表示分次执行。' +
      (!running(m) && ['READY','PAUSED','NEEDS_HUMAN'].includes(latest.status) ? '时间停在最近的检查点。' : '');
    if (m.flow==='hierarchical') $('timing-note').append(journeyLink('#collab/units','查看子模块分工与调用次数'));
  }

  function render() {
    if (!data) return;
    const ready = report && report.run_id === data.run_id && report.flow === data.flow;
    $('quick-stats').hidden = !ready || !!demoTimer || !data.run_id;
    if (ready) {
      $('quick-tokens').textContent = (report.flow==='hierarchical' ? '主流程 ' : '') +
        (report.usage.total == null ? 'Token 未上报' : total(report.usage) + ' Token');
      $('quick-time').textContent = '总历时 ' + duration(report.elapsed_ms);
    }
    if ($('statistics').hidden && $('review-view').hidden) return;
    const note = error ? '用量与耗时暂时无法更新。' : !ready ? '正在读取计量记录…' :
      demoTimer ? '动效演示中，下方显示整次模拟运行的统计。' : '';
    if (!$('review-view').hidden) {
      if (ready) review.draw(report);
      if (note) review.notice(note,!!ready);
      return;
    }
    $('stats-notice').hidden = !note;
    $('stats-notice').textContent = note;
    $('statistics').querySelector('.layout').hidden = !ready;
    if (ready) {
      chart(report.usage,report.models,report.actors);
      timeline(report);
    }
  }

  async function sync() {
    if (pending || !latest) return;
    if (report && report.run_id === latest.run_id && report.flow === latest.flow && report.updated === latest.updated &&
        latest.status !== 'RUNNING' && !running(report) && !error) return;
    pending = true;
    try {
      const response = await monitorFetch('/api/metrics',{signal:AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error();
      const next = await response.json();
      if (next.run_id !== latest.run_id || next.flow !== latest.flow || next.updated !== latest.updated) return;
      if (!report || report.run_id !== next.run_id || report.flow !== next.flow) opened.clear();
      report = next;
      error = false;
      updateTip();
    } catch {
      error = true;
    } finally {
      pending = false;
      render();
    }
  }

  return {sync,render,stepSummary};
}
