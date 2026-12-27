'use strict';

function createQuality() {
  let filter = 'all', run, expanded = new Set();
  const fmt = value => value == null ? '—' : value.toLocaleString('en-US');
  const percent = value => value == null ? '—' : fmt(value) + '%';

  function notice(message) {
    $('quality-body').hidden = !!message || qualityPage() !== '#quality';
    $('journey-body').hidden = !!message || qualityPage() === '#quality';
    $('quality-notice').hidden = !message;
    $('quality-notice').textContent = message || '';
  }

  function panel(symbol, title, badge) {
    const section = el('section','panel');
    const head = el('div','panel-head');
    head.append(icon(symbol), el('h2','',title));
    if (badge) head.append(el('span','q-badge',badge));
    section.append(head);
    return section;
  }

  function link(name, caption) {
    const file = latest.files.find(f => f.name === name);
    if (!file) return document.createDocumentFragment();
    const button = el('button','q-link',caption);
    button.append(icon('arrow'));
    button.onclick = () => preview(file);
    return button;
  }

  function disclosure(id, caption, content) {
    const fold = el('details','q-fold');
    fold.open = expanded.has(id);
    const label = el('summary','',caption);
    label.append(icon('arrow'));
    fold.append(label,content);
    fold.ontoggle = () => {
      if (!fold.isConnected) return;
      if (fold.open) expanded.add(id);
      else expanded.delete(id);
    };
    return fold;
  }

  function summaryRow(q) {
    const row = el('section','panel q-summary');
    function value(name, amount, total, subline, symbol, href) {
      const item = el(href ? 'a' : 'div','q-value');
      if (href) item.href = href;
      const label = el('span','');
      label.append(icon(symbol),name);
      if (href) label.append(icon('arrow'));
      const n = el('strong','',fmt(amount));
      if (total != null) n.append(el('small','',' / ' + fmt(total)));
      item.append(label,n,el('p','',subline));
      row.append(item);
    }
    const {requirements:r, checks:c, issues:i, scope:s} = q;
    value('需求通过',r.passed,r.total, r.mappings == null ? '等待验收矩阵' : fmt(r.mappings)+' 条计划映射','file','#requirements');
    value(c.incremental ? '增量检查通过' : '检查点通过',c.passed,c.total,
      c.tested == null ? '等待验证结果' : '已测 '+fmt(c.tested)+' 项 · 失败 '+c.failed.length+' 项','target');
    value('实测映射',r.witnesses,null, r.witnesses == null ? (q.acceptance ? '未取得条款级见证' : '等待交付证据') :
      s.config && s.seed != null ? s.config+' · 种子 '+s.seed : s.pairs == null ? '默认配置' : fmt(s.pairs)+' 个配置与种子组合','exchange');
    value('已关闭问题',i.closed,i.total,i.total == null ? '暂无问题记录' :
      '未决 '+fmt(i.open)+' 项 · 待复验 '+fmt(i.pending)+' 项','cycle','#returns');
    return row;
  }

  function coverage(q) {
    const container = panel('chart','验证覆盖率');
    container.firstChild.append(link('覆盖率报告.md','覆盖率报告'));
    const box = el('div','q-pad');
    const targets = new Map();
    for (const t of q.coverage) {
      const key = [t.id,t.kind,t.threshold].join('/');
      if (!targets.has(key)) targets.set(key,[]);
      targets.get(key).push(t);
    }
    function bar(label, score, target, tip) {
      const line = el('div','q-line');
      line.title = tip || label;
      const track = el('span','q-track');
      const fill = el('i');
      fill.style.width = (score || 0) + '%';
      line.dataset.tone = target == null ? 'cyan' : score == null ? 'muted' : score >= target ? 'mint' : 'amber';
      track.append(fill);
      if (target != null) {
        const tick = el('b');
        tick.style.left = target + '%';
        track.append(tick);
      }
      line.append(el('span','',label),track,el('strong','',percent(score)),
        el('small','',target == null ? '观察项' : '目标 '+percent(target)));
      box.append(line);
    }
    const names = {DUT_LINE:'代码行',TB_GROUP:'功能覆盖组'};
    const labels = {LINE:'代码行',GROUP:'功能覆盖组',BRANCH:'分支',COND:'条件',TOGGLE:'翻转'};
    const shown = new Set();
    for (const rows of targets.values()) {
      const t = rows[0];
      const pct = rows.every(r => r.actual != null) ? Math.min(...rows.map(r => r.actual)) : null;
      const label = names[t.id] || (t.kind === 'functional' ? '功能 · ' : '代码 · ') + t.id;
      bar(label,pct,t.threshold,t.id + ' · ' + rows.length + ' 个目标记录');
      shown.add(label);
    }
    for (const [key, label] of Object.entries(labels)) {
      if (q.urg?.[key] != null && !shown.has(label)) bar(label,q.urg[key],null,'URG · '+key);
    }
    if (!box.children.length) box.append(el('p','soft-note','尚未提供覆盖目标或工具报告。'));
    if (q.urg) box.append(el('p','soft-note','观察项取自冻结版 URG 报告，不参与本轮验收。'));
    if (q.coverage.length > targets.size) box.append(el('p','soft-note','同一目标按配置和种子取最低值，数据未齐时显示 —。'));
    const misses = q.coverage.filter(r => r.passed !== true);
    if (misses.length || q.checks.gaps.length) {
      const list = el('div','q-gaps');
      for (const g of q.checks.gaps) {
        const text = [g.failed.length ? '失败 '+g.failed.join('、') : '',g.missing.length ? '未上报 '+g.missing.join('、') : ''].filter(Boolean);
        list.append(el('p','', (g.config ? g.config+' / '+g.seed+'　' : '') + text.join(' · ')));
      }
      for (const t of misses) list.append(el('p','',t.id+' · '+t.config+(t.seed != null ? ' / '+t.seed : '')+'　'+
        (t.actual == null ? '尚未上报' : '距目标差 '+fmt(t.threshold-t.actual)+' 个百分点')));
      box.append(disclosure('gaps','查看验证缺口',list));
    }
    container.append(box);
    return container;
  }

  function externalScore(q) {
    const result = q.external_score;
    if (!result && !q.scores_unmatched) return document.createDocumentFragment();
    const box = el('section','blindspot panel');
    box.dataset.tone = !result ? 'muted' : result.status==='pass' ? 'mint' : 'amber';
    const detail = el('div','blind-info');
    box.append(detail);
    if (!result) {
      detail.append(el('h2','','独立外测 · 未匹配'),
        el('p','soft-note','报告中没有与本次运行、题面和冻结工程一致的成绩。'));
      return box;
    }
    const label = {pass:'全部通过',mismatch:'输出不符',interface:'接口不符',compile:'编译失败',
      runtime:'运行异常',timeout:'超时',incomplete:'证据不完整'}[result.status];
    detail.append(el('h2','','独立外测 · 第 '+result.case+' 题 · '+label),
      el('p','soft-note','评分器 '+result.grader+' · 仅核对外部端口行为，原验收结论保持不变。'));
    const meter = el('div','q-bench');
    meter.append(el('span','','RTL 得分'),el('strong','',fmt(result.score)+' / 100'));
    box.append(meter);
    return box;
  }

  function benchmark(q) {
    const internal = !q.benchmark && q.review?.mutation;
    const b = q.benchmark || internal;
    const panelNode = el('section','blindspot panel');
    const risk = b?.missed.length || 0;
    const invalid = internal && (b.errors || b.invalid);
    panelNode.dataset.tone = risk || invalid ? 'amber' : b?.total ? 'mint' : 'muted';
    const signal = el('div','blind-icon');
    signal.append(icon('pulse'));
    const box = el('div','blind-info');
    panelNode.append(signal,box);
    const heading = el('div','missed');
    heading.append(el('h2','',risk ? '验证盲区 · 漏检 '+risk+' 项' :
      invalid ? '变异测试 · 证据不完整' : b?.total ? '选定样本全部检出' : '验证盲区 · 暂无评估'));
    for (const id of b?.missed || []) heading.append(el('code','',id));
    box.append(heading);
    if (!b?.total) {
      box.append(el('p','soft-note',q.benchmark_unmatched ? '实验与冻结版本不匹配，未纳入统计。' :
        b ? '没有可判定的故障样本，已排除 '+b.excluded+' 项。' : '当前版本尚无独立故障注入实验，检出能力未知。'));
      return panelNode;
    }
    box.append(el('p','soft-note',(internal ? '在本轮 RTL 副本中逐项运行指定变异。' :
      '在冻结版 RTL 副本中注入故障，检验测试台的检测能力。') +
      (risk ? '漏检不代表原 RTL 存在缺陷。' : '结论仅适用于本次样本。') +
      (invalid ? '无效 '+b.invalid+' 项，异常 '+b.errors+' 项，均未计为检出。' : '') +
      (b.wrong_checker ? '其中 '+b.wrong_checker+' 项由其他检查器报错，按目标检查器漏检计。' : '') +
      (q.benchmark_unmatched ? '外部实验与冻结版本不匹配，未纳入统计。' : '') +
      (b.excluded ? '另有 '+b.excluded+' 项未计入。' : '')));
    const meter = el('div','blind-meter');
    const row = el('div','q-bench');
    const score = el('strong','',fmt(b.detected));
    score.append(el('small','',' / '+fmt(b.total)));
    row.append(el('span','',internal ? '本轮变异检出' : '独立实验检出'),score);
    const strip = el('div','samples');
    if (b.total <= 50) {
      for (let i = 0; i < b.total; i++) strip.append(el('i',i < b.detected ? 'found' : ''));
    } else {
      const found = el('i','found');
      found.style.width = (100*b.detected/b.total)+'%';
      strip.append(found);
      found.style.flex = 'none';
      strip.append(el('i'));
    }
    meter.append(row,strip);
    panelNode.append(meter);
    return panelNode;
  }

  function review(q) {
    const r = q.review;
    if (latest.flow === 'dual' || isCollaborative(latest.flow)) {
      const collab = isCollaborative(latest.flow);
      const d = r.diagnosis || {};
      const audit = collab && r.audit;
      const container = panel('shield',latest.flow==='hierarchical' ? '顶层查因与总审查' :
        audit ? '查因与独立审查' : collab ? '协作与根因分析' : '结果归因与裁决');
      if (audit) container.firstChild.append(journeyLink(auditRoute(),'功能点审查'));
      if (latest.collab?.reviews) container.firstChild.append(journeyLink('#collab/reviews',reviewTitle(latest)));
      if (collab) container.firstChild.append(journeyLink('#collab/pool','问题池'));
      if (d.job) container.firstChild.append(journeyLink('#agents/'+d.job,collab ? 'Debug 任务' : '归因任务'));
      const actions = {advance:'验收门槛已满足',repair:'要求修复',revise:'要求修订',supplement:'补充证据',human:'等待人工处理'};
      if (latest.collab?.reviews) {
        const gate = latest.nodes.find(n=>n.id==='3.exit');
        actions.advance = {PASS:'出口一致性校验通过',FAIL:'出口一致性校验未通过'}[gate?.progress.verdict] ||
          (gate?.status==='WAITING' ? '出口一致性校验等待人工处理' : '执行检查达标，等待出口一致性校验');
      }
      const states = {RUNNING:collab ? 'Debug Agent 查因中' : '验证侧归因中',WAITING:'等待人工处理',
        SKIPPED:'本轮跳过 Debug，等待裁决',DONE:'诊断已提交，等待裁决'};
      const box = el('div','q-pad');
      const stats = el('div',audit ? 'q-diagnosis q-audited' : 'q-diagnosis');
      const counts = collab ? [['双方同步',d.exchanges],['Debug 调用',d.calls],['批次返修',d.repairs]] :
        [['调度裁决',d.decisions],['工程返修',d.repairs],['方案或接口修订',d.revisions]];
      if (audit) counts.splice(2,0,['独立审查',audit.calls]);
      for (const [label,value] of counts) {
        const stat = el('div','fact');
        stat.append(el('small','',label),el('strong','',fmt(value)+' 次'));
        stats.append(stat);
      }
      const auditState = audit && ({RUNNING:'独立审查进行中',WAITING:'审查等待人工处理',
        DONE:'审查已提交，等待裁决'}[audit.status] || (d.infra_error ? '本轮环境异常' :
        d.status==='SKIPPED' ? '等待独立审查' : states[d.status]));
      box.append(stats,el('p','soft-note',audit ?
        (d.infra_error ? '本轮执行异常，已跳过查因和审查。' : '未达标时由 Debug 查因，达标后由独立审查 Agent 按 SPEC 核对设计、验证和执行证据。') : collab ?
        (d.infra_error ? '本轮执行异常，已跳过 Debug。' : d.status === 'SKIPPED' ? '本轮仿真通过，已跳过 Debug。' :
          '双方 Ready 后构建和仿真。失败时由 Debug Agent 只读查因，同一批问题发给双方。') :
        '验证 Agent 根据执行证据归因，调度器复核验收门槛。'));
      if (audit?.verdict) {
        const result = el('div','q-foot');
        result.append(el('span',audit.verdict==='PASS' ? 'positive' : 'attention',
          '本轮审查'+auditVerdict(audit.verdict)+' · '+(audit.points-audit.failed)+'/'+audit.points+' 个功能点通过'));
        if (audit.job) result.append(journeyLink('#agents/'+audit.job,'审查任务'));
        result.append(link('独立功能点审查报告.md','审查报告'));
        box.append(result);
      }
      const foot = el('div','q-foot');
      foot.append(el('span','',actions[r.action] || auditState || states[d.status] || (collab ? '等待本轮结果' : '等待本轮诊断')));
      if (q.acceptance) foot.append(el('span',q.acceptance === 'PASS' ? 'positive' : 'attention','交付验收 '+q.acceptance));
      foot.append(collab ? link('协作与根因分析报告.md','协作报告') : link('验证结果归因报告.md','归因报告'));
      box.append(foot);
      container.append(box);
      return container;
    }
    const container = panel('shield','结果评审',r.votes.length ? fmt(r.approved)+' / '+fmt(r.valid)+' 有效票批准' : '');
    container.firstChild.append(journeyLink('#reviews','评审时间轴'));
    const box = el('div','q-pad');
    container.append(box);
    if (!r.votes.length) {
      box.append(el('p','soft-note','本轮裁决形成后显示各席结论。'));
      return container;
    }
    for (const vote of r.votes) {
      const line = el('div','q-vote');
      const name = el('span','',vote.model?.replace(/^global\.openai\./,'') || '未确认模型');
      name.title = vote.model || '';
      const label = el('b',vote.valid && ['ready','approve'].includes(vote.verdict) ? 'positive' : 'attention',vote.label);
      const score = el('small','',vote.score == null ? '—' : vote.score+' / 6');
      score.title = '评审意见评分 · 证据、可追溯性、推理各 0–2 分';
      line.append(el('i','','0'+vote.seat),name,score,label);
      box.append(line);
    }
    const actions = {advance:'评审批准',repair:'要求修复',revise:'要求修订',supplement:'补充证据',human:'等待人工处理'};
    const foot = el('div','q-foot');
    const dissent = r.votes.filter(v=>v.valid && v.minority);
    foot.append(el('span','',(actions[r.action] || '本轮裁决') + (dissent.length ? ' · '+dissent.length+' 席保留意见' : '')),
      link('验证结果评分与归因报告.md','评审报告'));
    box.append(foot);
    return container;
  }

  function issues(q) {
    const {items,total} = q.issues;
    const pane = panel('cycle','问题收敛');
    const buttons = el('div','tabs');
    const list = el('div','q-items');
    const filters = {all:['全部',()=>true],open:['未决',i=>!i.closed]};
    if (latest.flow==='dual' || isCollaborative(latest.flow)) filters.pending = ['待复验',i=>i.pending];
    else filters.split = ['有分歧',i=>i.split];
    if (!filters[filter]) filter = 'all';
    function populate() {
      const matches = items.filter(filters[filter][1]);
      list.replaceChildren();
      for (const b of buttons.children) b.setAttribute('aria-pressed',String(b.dataset.filter === filter));
      for (const i of matches) {
        const body = el('div','issue-meta');
        body.append(el('p','',i.id),el('p','','已修订 '+fmt(i.repairs)+' 轮 · 连续无进展 '+fmt(i.stagnant)+' 轮'));
        const refs = el('div','issue-refs');
        for (const id of i.requirements) refs.append(journeyLink(requirementRoute(id,i.id),id,'small-ref'));
        if (i.origin==='audit') {
          for (const batch of i.batch_ids || []) {
            const ticket = poolIssue(latest.collab,batch,i.id);
            const target = ticket && auditIssueRoute(latest.collab,batch,ticket);
            if (target) refs.append(journeyLink(target,'审查 · '+ticket.point_id,'small-ref'));
          }
        }
        body.append(refs);
        if (i.checks.length) body.append(el('p','','检查点　'+i.checks.join('、')));
        body.append(journeyLink('#issue/'+encodeURIComponent(i.id),'追踪问题与修改'));
        const row = disclosure(i.id,'',body);
        const summary = row.firstChild;
        const label = el('span','',i.summary);
        if (i.split) label.append(el('em','','有分歧'));
        const ref = i.requirements[0] || i.checks[0] || i.id;
        const identifier = journeyLink('#issue/'+encodeURIComponent(i.id),ref,'issue-shortcut');
        identifier.title = ref;
        summary.prepend(el('small','',i.stage || '—'),label,identifier,
          el('b',i.closed ? 'positive' : 'attention',i.closed ? '已关闭' : i.pending ? '待复验' : '未决'));
        list.append(row);
      }
      if (!matches.length) list.append(el('p','soft-note',total == null ? '暂无问题记录。' : '当前筛选下没有问题。'));
      list.scrollTop = 0;
    }
    for (const [key,[label,match]] of Object.entries(filters)) {
      const button = el('button','',label+' '+fmt(total == null ? null : items.filter(match).length));
      button.dataset.filter = key;
      button.onclick = () => { filter = key; populate(); };
      buttons.append(button);
    }
    pane.firstChild.append(buttons);
    populate();
    pane.append(list);
    return pane;
  }

  function draw(report) {
    if (run !== report.run_id) { run = report.run_id; filter = 'all'; expanded.clear(); }
    notice('');
    const body = $('quality-body');
    const scroll = body.querySelector('.q-items')?.scrollTop || 0;
    const grid = el('div','quality-grid');
    const left = el('div','q-column'), right = el('div','q-column');
    if (latest.flow==='hierarchical') left.append(hierarchyQuality(latest));
    left.append(coverage(report),review(report));
    right.append(issues(report));
    grid.append(left,right);
    const heading = el('div','q-heading');
    const scope = report.scope;
    heading.append(el('span','', demoTimer ? '动效演示中 · 下方为完整模拟运行的结果' :
      (report.checks.incremental ? '追加种子 · 当前增量' : latest.flow==='hierarchical' ? '顶层验证范围' : '本轮验证范围') +
      (scope.pairs != null ? '　'+scope.configs+' 个配置 · '+scope.seeds+' 个种子' : '')),
      link('Block验收报告.md','查看验收报告'));
    if (latest.flow==='hierarchical') heading.append(link('分层集成报告.md','查看分层集成报告'));
    body.replaceChildren(heading,externalScore(report),benchmark(report),summaryRow(report),grid);
    body.querySelector('.q-items').scrollTop = scroll;
  }
  return {draw,notice};
}
