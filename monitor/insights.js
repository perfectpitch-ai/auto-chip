'use strict';

// 健康度使用服务端时钟。刷新页面不会改变检查点、作业信号或任务开始时间。
function createInsights() {
  const states = {complete:'已结束',human:'待人工处理',paused:'已暂停',ready:'待继续',idle:'等待启动',
    running:'执行中',starting:'创建作业',queued:'排队中',collecting:'收件中',error:'作业异常',timeout:'超时'};
  let now = 0, connected = false, renderedHealth;
  const dialog = $('comparison');
  const diff = createFileDiff({onBack: () => !!history.state?.fromQuality && restoreOrigin()});
  const number = value => value == null ? '—' : value.toLocaleString('en-US');
  const journey = createJourney({elapsed, number});
  let source, focused, comparisons, qualityReport;
  function restoreOrigin() {
    if (!source) return false;
    const hash = source;
    source = null;
    history.replaceState(null,'',hash);
    switchView();
    return true;
  }
  function syncFile() {
    diff.sync(comparedFiles);
    const target = history.state?.focusLine;
    if (target && focused !== location.hash && location.hash.endsWith('/file-' + target.id)) {
      diff.focusLine(target.line,target.side);
      focused = location.hash;
    }
  }
  let displayedRound, comparedFiles;
  const quality = createQuality();
  function elapsed(ms) {
    if (ms == null || !Number.isFinite(ms)) return '—';
    if (ms < 1000) return Math.round(ms) + ' ms';
    const seconds = Math.round(ms/1000);
    return [Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60]
      .map(v=>String(v).padStart(2,'0')).join(':');
  }
  const clock = at => at ? new Date(at).toLocaleString('zh-CN',{
    month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false
  }) : '—';
  const age = at => {
    if (!at || !now) return '未知';
    const secs = Math.max(0,Math.round((now-Date.parse(at))/1000));
    return secs < 60 ? secs + ' 秒前' : secs < 3600 ? Math.floor(secs/60) + ' 分钟前' :
      Math.floor(secs/3600) + ' 小时 ' + Math.floor(secs%3600/60) + ' 分钟前';
  };
  function fact(title, value) {
    const node = el('div','fact');
    node.append(el('small','',title),el('strong','',value));
    return node;
  }

  function health() {
    const h = data?.health;
    const box = $('health');
    box.hidden = !h || !!demoTimer || $('workflow').hidden || !data?.run_id;
    if (box.hidden) return;
    const done = h.phase === 'complete';
    // 完成后将健康度收进摘要，运行中保留独立的信号和等待状态。
    if (done !== box.classList.contains('compact')) {
      box.open = false;
      box.classList.toggle('compact',done);
      if (done) document.querySelector('.summary .metadata').append(box);
      else $('workflow').before(box);
    }
    const waiting = ['paused','ready','human'].includes(h.phase);
    const risk = ['error','timeout'].includes(h.phase);
    box.dataset.tone = !connected || waiting || h.phase === 'queued' ? 'amber' : risk ? 'red' : done ? 'mint' : 'cyan';
    $('health-state').textContent = connected ? states[h.phase] || '状态待确认' : '连接中断';
    const live = [];
    if (!connected) live.push('保留上次状态');
    else if (done) live.push('调度 ' + number(h.steps) + ' 步');
    else {
      if (h.since && now) live.push((waiting ? '已等待 ' : '本次 ') + elapsed(Math.max(0,now-Date.parse(h.since))));
      if (!waiting) live.push(h.last_signal_at ? '作业信号 ' + age(h.last_signal_at) : '作业信号未知');
      if (h.last_progress_at) live.push('最近收件 ' + age(h.last_progress_at));
    }
    $('health-now').textContent = live.join('　·　');
    if (renderedHealth === h) return;
    renderedHealth = h;
    const budget = number(h.agent_calls) + (h.agent_limit == null ? '' : ' / ' + number(h.agent_limit));
    const extra = $('health-extra');
    const grid = el('div','health-facts');
    grid.append(fact('最近任务收件' + (h.last_progress_task ? ' · ' + h.last_progress_task : ''),clock(h.last_progress_at)),
      fact(done ? '结束时间' : waiting ? '等待开始' : '调度开始',clock(done ? data.updated : h.since)),
      fact(data.flow==='hierarchical' ? 'Agent 调用 / 额度（含子模块）' : 'Agent 调用 / 额度',budget),
      fact('人工等待 / 重试',number(h.human_waits)+' / '+number(h.retries)));
    extra.replaceChildren(grid,el('p','soft-note',data.run_id+'　·　检查点 '+clock(data.updated)));
    for (const task of h.active) {
      const row = el('p','health-job');
      row.append(el('b','',task.task), el('span','',states[task.phase] || '待确认'));
      if (task.job_id) row.append(el('span','','Slurm ' + task.job_id));
      row.append(el('span','','开始 ' + clock(task.since)),el('span','','最近信号 ' + clock(task.signal_at)));
      extra.append(row);
    }
    extra.append(el('p','soft-note','收件表示调度器记录了任务结束。重试只统计人工处理后重启的失败任务。' +
      (!done ? '作业信号与页面刷新分别计时，信号缺失时无法判断作业是否停滞。' : '')));
  }

  // 页面和详情只取相同运行、相同检查点的结果。未打开时不扫描历史状态。
  function resource(url, visible, draw, notice) {
    let pending = false, report, lastKey, failed = false, lastRead = 0;
    return async function sync() {
      if (!visible() || !latest) { lastKey = null; return; }
      const matches = row => row && row.run_id === latest.run_id && row.updated === latest.updated;
      // 同一检查点内，工具也会继续上报进度和用量。后台刷新不打断当前阅读。
      const active = latest.status === 'RUNNING' && !document.hidden;
      if ((!matches(report) || active && Date.now()-lastRead >= 2500) && !pending) {
        pending = true;
        if (!matches(report)) notice('正在读取记录…');
        try {
          const response = await monitorFetch(url,{signal:AbortSignal.timeout(15000)});
          if (!response.ok) throw new Error();
          const next = await response.json();
          if (!matches(next)) return;
          if (JSON.stringify(report) !== JSON.stringify(next) || failed) lastKey = null;
          report = next;
          lastRead = Date.now();
          failed = false;
        } catch {
          failed = true;
        } finally {
          pending = false;
        }
      }
      if (!visible()) return;
      if (failed) return notice('暂时无法读取记录，将自动重试。');
      if (!matches(report)) return;
      const key = [report.updated,latest.collab?.workspace?.seq,JSON.stringify(latest.hierarchy),roundIndex,!!demoTimer,dialog.open].join('/');
      if (lastKey === key) return;
      draw(report);
      lastKey = key;
    };
  }

  function compare(report) {
    const item = report.items[roundIndex];
    const body = $('compare-body');
    displayedRound = roundIndex;
    comparedFiles = item?.files || [];
    syncFile();
    if (!item) { body.textContent = '该轮暂缺对比记录'; return; }
    const frag = document.createDocumentFragment();
    const intro = el('div','compare-intro');
    intro.append(el('strong','',loopName(item)),el('span','',item.edges.map(([a,b]) => stepLabel(a)+' → '+stepLabel(b)).join(' · ')));
    intro.append(journeyLink('#returns','投入与收益'));
    frag.append(intro,el('p','compare-reason',item.reason || '未记录退回原因'));
    const changes = el('div','changes');
    const before = fact('退回前',item.before || '未记录');
    const after = fact(item.closed ? '复查后' : '本轮进度',item.after || (item.closed ? '未记录' : '待复查'));
    before.append(el('span','',clock(item.started_at)+' 本轮开始'));
    after.append(el('span','',item.finished_at ? clock(item.finished_at)+' 结束' : '尚未结束'));
    changes.append(before,icon('arrow'),after);
    const q = item.issues, u = item.usage;
    const result = el('div','compare-facts');
    const tokens = u?.total == null ? '—' : (u.partial ? '≥ ' : '') + number(u.total);
    result.append(fact('未决问题',q ? number(q.before)+' → '+number(q.remaining) : '—'),
      fact('新增 / 关闭',q ? number(q.added)+' / '+number(q.resolved) : '—'),
      fact(item.closed ? '本轮历时' : '已用时间',elapsed(item.elapsed_ms)),fact('本轮 Token',tokens));
    frag.append(changes,result);
    if (item.issue_links?.length) {
      const refs = el('div','round-refs');
      refs.append(el('span','','关联问题'));
      for (const link of item.issue_links) {
        const short = link.id.replace(/^ISSUE-/,'').slice(0,6);
        const ref = journeyLink('#issue/'+encodeURIComponent(link.id),link.summary+' · '+short,'small-ref');
        ref.title = link.id + (link.location ? ' · 原第 '+link.location.line+' 行' : '') + (link.closed ? ' · 本轮关闭' : '');
        refs.append(ref);
      }
      frag.append(refs);
    }
    const changeset = el('div','diff-files');
    changeset.append(el('h3','','文件变化' + (item.files ? '  ·  ' + item.files.length : '')));
    if (!item.files?.length) changeset.append(el('p','soft-note',item.files ? '未发现可展示的文件变更。' : '缺少可核实的前后版本。'));
    for (const f of comparedFiles) {
      const file = el('button','diff-file');
      file.dataset.change = f.change;
      file.title = '查看文件差异 · ' + f.name;
      file.setAttribute('aria-haspopup','dialog');
      file.append(icon('file'),el('span','',f.name),el('small','',f.change),icon('arrow'));
      file.onclick = () => { location.hash = diff.route(f.id); };
      changeset.append(file);
    }
    frag.append(changeset,el('p','soft-note',
      (item.incomplete ? '部分检查点不完整。' : '') +
      '问题数按全流程统计。耗时从本轮任务启动算起，Token 仅计路径内已上报作业。重叠轮次请勿相加。'));
    body.replaceChildren(frag);
    body.scrollTop = 0;
  }

  const aligned = r => r && r.run_id === latest?.run_id && r.updated === latest.updated;
  function details() {
    const page = qualityPage();
    if (!page || page === '#quality' || !aligned(comparisons)) return;
    if (page === '#requirements' && !aligned(qualityReport)) return;
    quality.notice('');
    journey.draw(qualityReport,comparisons);
  }
  const getComparison = resource('/api/comparisons',()=>dialog.open || journey.active(),
    report => { comparisons = report; if (dialog.open) compare(report); else details(); },
    message=>{
      if (dialog.open) $('compare-body').replaceChildren(el('p','soft-note',message));
      else quality.notice(message);
    });
  const getQuality = resource('/api/quality',()=>['#quality','#requirements'].includes(qualityPage()),
    report => { qualityReport = report; if (qualityPage() === '#quality') quality.draw(report); else details(); },quality.notice);
  let lastRoute;
  function sync() {
    health();
    const page = qualityPage();
    if (lastRoute !== location.hash) {
      lastRoute = location.hash;
      if (!isLoopView()) { source = null; focused = null; }
      else if (history.state?.fromQuality) source = history.state.fromQuality;
      for (const a of $('quality-nav').children) {
        if (a.hash === page) a.setAttribute('aria-current','page');
        else a.removeAttribute('aria-current');
      }
      $('journey-body').hidden = !journey.active();
      if (journey.active()) {
        $('quality-body').hidden = true;
        details();
      } else if (page === '#quality' && aligned(qualityReport)) quality.draw(qualityReport);
    }
    if (!data) return;
    if (isLoopView() && !demoTimer && currentLoop()) {
      $('compare-round').textContent = (roundIndex+1) + ' / ' + data.loops.length;
      $('prev-loop').disabled = roundIndex === 0;
      $('next-loop').disabled = roundIndex === data.loops.length-1;
      if (!dialog.open) { hideTip(); stopTrace(); dialog.showModal(); }
      if (displayedRound === roundIndex) syncFile();
      else diff.hide();
    } else if (dialog.open) {
      diff.hide();
      dialog.close();
    }
    getComparison();
    getQuality();
  }
  const isLoopView = () => /^#loop(?:-[1-9]\d*(?:\/file-[0-9a-f]{64})?)?$/.test(location.hash);
  $('compare-loop').onclick = () => { location.hash = 'loop-' + (roundIndex+1); };
  $('prev-loop').onclick = () => changeRound(-1);
  $('next-loop').onclick = () => changeRound(1);
  $('close-loop').onclick = () => dialog.close();
  dialog.onclick = event => { if (event.target === dialog) dialog.close(); };
  dialog.onclose = () => {
    if (!dialog.open && isLoopView() && !restoreOrigin()) history.replaceState(null,'','#overview');
  };
  return {sync,stamp(value) { now = Date.parse(value) || Date.now(); connected = true; },
    offline() { connected = false; health(); }};
}
