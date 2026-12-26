'use strict';

function isCollaborative(flow) {
  return flow==='collab' || flow==='hierarchical';
}

const DUAL_ACTOR_NAMES = {
  input_check:'输入检查', design:'设计 Agent', verification:'验证 Agent', debug:'Debug Agent', auditor:'独立审查 Agent',
  eda:'EDA 工具', scheduler:'调度器', planner:'拆分 Agent',
  criteria:'场景 Agent', mutants:'变异 Agent',
  gpt:'GPT', gemini:'Gemini',
};
const dualTimingTasks = {
  '2.1':'方案与首版 RTL', '2.2':'方案与首版 TB', '2.3.request':'提出观测需求',
  '2.3.offer':'回应观测需求', '2.3.confirm':'确认接口', '3.1':'RTL 定稿与修复',
  '3.2':'TB 定稿与修复', '3.3':'构建与自检', '3.4':'验证与回归',
  '3.5.check':'结果归因', '3.5':'验收门槛与裁决', '4':'验收交付',
};
const collabTimingTasks = {...dualTimingTasks,'3.1':'方案与 RTL','3.2':'方案与 TB',
  '2.criteria':'必测场景','3.mutants':'变异方案','3.mutation':'变异测试',
  '3.plan.gpt':'方案评审','3.plan.gemini':'方案评审','3.plan':'方案评审汇总',
  '3.exit.gpt':'出口一致性校验','3.exit.gemini':'出口一致性校验','3.exit':'出口校验汇总',
  '3.sync':'同步 Ready','3.5.debug':'只读查因','3.5.audit':'功能点核对','3.5':'结果裁决'};
const integrationTitles = {'3.1':'集成设计','3.2':'黑盒验证','3.5.audit':'顶层总审查'};
const hierarchyTimingTasks = {...collabTimingTasks,'2.split':'模块拆分','2.units':'子模块协作',...integrationTitles};
function dualCallName(row, flow) {
  if (!row.actor) return '';
  const names = flow === 'hierarchical' ? hierarchyTimingTasks : flow === 'collab' ? collabTimingTasks : dualTimingTasks;
  return [DUAL_ACTOR_NAMES[row.actor],names[row.task]].filter(Boolean).join(' · ');
}

// 以微秒为单位扫过所有起止边界，同一秒只计一次重叠。
function reviewIntervals(tasks) {
  const events = new Map();
  function edge(at,delta) { events.set(at,(events.get(at) || 0)+delta); }
  for (const task of tasks) {
    edge(task.start,1);
    edge(task.end,-1);
  }
  const spans = [];
  let count = 0, last = 0, active = 0, overlap = 0, peak = 0;
  for (const [at,change] of [...events].sort((a,b)=>a[0]-b[0])) {
    if (count) {
      spans.push({start:last,end:at,count});
      active += at-last;
      if (count>1) overlap += at-last;
      peak = Math.max(peak,count);
    }
    count += change;
    last = at;
  }
  return {active,overlap,peak,spans};
}

function reviewTasks(report) {
  const result = [];
  for (const stage of report.stages) for (const step of stage.steps) for (const row of step.tasks) {
    if (!row.agent) continue;
    let identity;
    if (report.flow==='dual' || isCollaborative(report.flow)) {
      if (!['design','verification'].includes(row.actor) &&
          !(isCollaborative(report.flow) && ['debug','auditor'].includes(row.actor)) &&
          !(report.flow==='collab' && ['gpt','gemini','criteria','mutants'].includes(row.actor)) &&
          !(report.flow==='hierarchical' && row.actor==='planner')) continue;
      identity = {actor:row.actor, stage:row.task === '3.5.check' ? 'diagnosis' : row.actor};
    } else {
      // 经典流程仅列独立评审席位，不计本地裁决、对接和复用。
      const m = /^(2\.4|2\.5|3\.5)\.r([123])$/.exec(row.task);
      if (!m) continue;
      identity = {stage:m[1], seat:Number(m[2])};
    }
    const timed = Number.isFinite(row.offset_ms) && row.offset_ms>=0 &&
      Number.isFinite(row.active_ms) && row.active_ms>=0;
    const start = timed ? Math.round(row.offset_ms*1000) : null;
    const end = timed ? start+Math.round(row.active_ms*1000) : null;
    result.push({row,...identity,start,end,key:row.task+'/'+(row.started_at || 'untimed-'+result.length)});
  }
  return result.sort((a,b)=>(a.start ?? Infinity)-(b.start ?? Infinity));
}

function inTimingScope(t,scope) {
  return scope==='all' || t.stage===scope || t.actor===scope;
}

function createReviewTimeline() {
  const root = $('review-body');
  const classicNames = {'2.4':'设计方案','2.5':'验证方案','3.5':'结果评审'};
  const authorNames = {design:DUAL_ACTOR_NAMES.design,verification:DUAL_ACTOR_NAMES.verification,diagnosis:'仅看归因'};
  let collabNames;
  const fmt = n => n == null ? '—' : n.toLocaleString('en-US');
  let report, tasks, rows, dual, collab, scope='all', selected, follow=true;
  const note = el('p','rv-note');
  note.setAttribute('role','status');
  const panel = el('section','panel rv-panel');
  root.replaceChildren(note,panel);

  function notice(message,keep=false) {
    note.hidden = !message;
    note.textContent = message || '';
    panel.hidden = !!message && !keep;
  }

  function duration(ms) {
    if (!Number.isFinite(ms)) return '—';
    if (ms>0 && ms<1000) return ms<1 ? '<1 ms' : Math.round(ms)+' ms';
    const n = Math.round(ms/1000);
    return [Math.floor(n/3600),Math.floor(n/60)%60,n%60].map(v=>String(v).padStart(2,'0')).join(':');
  }

  function stamp(at) {
    if (!Number.isFinite(Date.parse(at))) return '—';
    const across = new Date(report.started_at).toDateString()!==new Date(report.as_of).toDateString();
    return new Date(at).toLocaleString('zh-CN',{hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit',
      ...(across ? {month:'2-digit',day:'2-digit'} : {})});
  }

  function fact(title,text,sub) {
    const cell = el('div','rv-fact');
    cell.append(el('small','',title),el('strong','',text));
    if (sub) cell.append(el('span','',sub));
    return cell;
  }

  function header() {
    const head = el('div','panel-head');
    const names = collab ? collabNames : dual ? authorNames : classicNames;
    head.append(icon('clock'),el('h2','',collab ? '协作时间轴' : dual ? '双 Agent 时间轴' : '评审时间轴'));
    const filters = el('div','tabs');
    filters.setAttribute('role','group');
    filters.setAttribute('aria-label',collab ? '按 Agent 查看' : dual ? '按作者或归因查看' : '按评审阶段查看');
    for (const key of ['all',...Object.keys(names)]) {
      const button = el('button','rv-stage');
      button.dataset.stage = key;
      button.dataset.reviewFocus = key;
      button.setAttribute('aria-pressed',scope===key);
      button.textContent = names[key] || '全部';
      if (key!=='all') {
        button.prepend(el('i'));
        button.disabled = !tasks.some(t=>inTimingScope(t,key));
      }
      button.onclick = () => {
        if (key===scope) return;
        scope = key;
        follow = true;
        render();
      };
      filters.append(button);
    }
    head.append(filters);
    return head;
  }

  function totals(stats,partial) {
    const summary = el('div','rv-totals');
    const count = rows.filter(t=>t.row.running).length;
    const known = stats && !partial;
    const pct = known && report.elapsed_ms>0 ? (stats.active/report.elapsed_ms/10).toFixed(1)+'%' : '—';
    summary.append(fact(collab ? 'Agent 调用' : dual ? '作者调用' : '席位任务',numbered(rows.length),count ? count+' 次执行中' : '含返工与重试'),
      fact(dual ? '调用耗时' : '评审耗时',duration(stats?.active/1000),'重叠区间已合并'),
      fact('占总历时',pct,'总历时 '+duration(report.elapsed_ms)),
      fact('并行重叠',duration(stats?.overlap/1000),known ?
        (stats.peak>1 ? '最多 '+stats.peak+' 个任务并行' : '未观察到重叠') : '部分时间记录缺失'));
    return summary;
  }

  function numbered(value) { return fmt(value)+' 次'; }

  function choose(index) {
    selected = rows[index].key;
    follow = false;
    for (const bar of panel.querySelectorAll('.rv-bar')) {
      bar.setAttribute('aria-pressed',bar.dataset.reviewFocus===selected);
    }
    const t = rows[index], row = t.row;
    const info = panel.querySelector('.rv-selection');
    info.dataset.stage = t.stage;
    info.querySelector('.rv-title').textContent = dual ? dualCallName(row,report.flow) :
      t.stage+' '+classicNames[t.stage]+' · 席位 '+t.seat;
    info.querySelector('.rv-counter').textContent = (index+1)+' / '+rows.length;
    info.querySelector('.rv-prev').disabled = index===0;
    info.querySelector('.rv-next').disabled = index===rows.length-1;
    const time = stamp(row.started_at)+' → '+(row.running ? '执行中' : stamp(row.finished_at));
    const cli = row.source==='cli';
    const input = cli ? row.cli_input : row.input, output = cli ? row.cli_output : row.output;
    const total = input==null && output==null ? '—' :
      ((cli ? input==null || output==null : row.partial) ? '≥ ' : '') + fmt((input || 0)+(output || 0));
    const model = row.model?.replace(/^global\.openai\./,'') || '未确认模型';
    const id = row.task+(row.attempt ? ' · a'+row.attempt : '');
    const detail = info.querySelector('.rv-details');
    detail.replaceChildren(fact('模型',model,id),fact('调度起止',time,'调度耗时 '+duration(row.active_ms)),
      fact('作业耗时',duration(row.job_ms),row.running ? '执行中' : row.job_ms==null ? '未上报' : '执行环境记录'),
      fact(cli ? 'Token · CLI 自报' : 'Token',total,'输入 '+fmt(input)+' / 输出 '+fmt(output)));
    detail.firstChild.title = row.model || model;
  }

  function selection() {
    const box = el('div','rv-selection');
    const head = el('div','rv-selection-head');
    const prev = el('button','rv-prev'), next = el('button','rv-next');
    for (const b of [prev,next]) {
      const back = b===prev;
      b.dataset.reviewFocus = back ? 'prev' : 'next';
      b.setAttribute('aria-label',(back ? '上一个' : '下一个') + (collab ? 'Agent 调用' : dual ? '作者调用' : '席位任务'));
      b.append(icon('arrow'));
      b.onclick = () => choose(rows.findIndex(r=>r.key===selected)+(back ? -1 : 1));
    }
    head.append(el('i'),el('strong','rv-title'),prev,el('span','rv-counter'),next);
    const details = el('div','rv-details');
    details.setAttribute('aria-live','polite');
    box.append(head,details);
    return box;
  }

  function graph(timed,stats) {
    const box = el('div','rv-chart');
    const first = scope==='all' ? 0 : timed[0].start;
    const end = timed.reduce((v,t)=>Math.max(v,t.end),scope==='all' ? report.elapsed_ms*1000 || 0 : 0);
    const extent = Math.max(1,end-first);
    const place = (bar,item) => {
      bar.style.left = 100*(item.start-first)/extent+'%';
      bar.style.width = 100*(item.end-item.start)/extent+'%';
    };
    function lane(label,total,cls='') {
      const line = el('div','rv-lane '+cls);
      const track = el('div','rv-track');
      line.append(el('span','rv-label',label),track,el('span','rv-total',total));
      box.append(line);
      return track;
    }
    const axis = lane('运行时间','累计耗时','rv-axis');
    for (let k=0;k<=4;k++) {
      const tick = el('span','',duration((first+(end-first)*k/4)/1000));
      tick.style.left = k*25+'%';
      axis.append(tick);
    }
    const ruler = lane('合并区间',duration(stats.active/1000),'rv-overview');
    for (const span of stats.spans) {
      const mark = el('i',span.count>1 ? 'rv-overlap' : '');
      place(mark,span);
      ruler.append(mark);
    }
    for (const id of collab ? Object.keys(collabNames) : dual ? ['design','verification'] : [1,2,3]) {
      const assigned = timed.filter(t=>(dual ? t.actor : t.seat)===id);
      if (dual && scope!=='all' && !assigned.length) continue;
      const name = report.flow==='hierarchical' ? collabNames[id] : dual ? DUAL_ACTOR_NAMES[id] : '席位 '+id;
      const track = lane(name,assigned.length ? duration(reviewIntervals(assigned).active/1000) : '—');
      const lanes = [];
      for (const t of assigned) {
        // 同一席号可在两组同时运行，错开子行以免互相遮挡。
        let slot = lanes.findIndex(until=>until<=t.start);
        if (slot<0) slot = lanes.length;
        lanes[slot] = t.end;
        const b = el('button','rv-bar');
        b.dataset.reviewFocus = t.key;
        b.dataset.stage = t.stage;
        b.dataset.running = !!t.row.running;
        b.title = (dual ? dualCallName(t.row,report.flow)+'　' : '') + t.row.task+'　'+stamp(t.row.started_at)+'　'+duration(t.row.active_ms);
        b.setAttribute('aria-label',b.title);
        b.style.top = (slot*26+4)+'px';
        place(b,t);
        b.onclick = () => choose(rows.indexOf(t));
        track.append(b);
      }
      track.style.height = (Math.max(1,lanes.length)*26+4)+'px';
    }
    return box;
  }

  function render() {
    const focus = document.activeElement?.dataset.reviewFocus;
    rows = tasks.filter(t=>inTimingScope(t,scope));
    panel.replaceChildren(header());
    if (!rows.length) {
      panel.append(el('p','empty',report.flow==='hierarchical' ? '等待拆分 Agent 首次调用。' :
        dual ? '等待设计和验证 Agent 首次调用。' : '当前运行暂无评审席位任务。'));
      return;
    }
    const timed = rows.filter(t=>t.start!=null);
    const stats = timed.length ? reviewIntervals(timed) : null;
    const partial = report.timing_incomplete || timed.length!==rows.length;
    panel.append(totals(stats,partial));
    if (stats) panel.append(graph(timed,stats));
    const guide = el('p','rv-guide',
      (partial ? '部分时间边界缺失，仅绘制可核实区间。' : '')+
      (stats ? '时间轴从运行启动计时，点击色条查看任务。' : '可用下方箭头查看各次调用。')+
      (stats?.overlap ? '合并区间的橙色段表示至少两项任务重叠。' : '')+
      (collab ? (collabNames.auditor ? '仿真达标后由独立审查 Agent 核对功能点，未达标时由 Debug Agent 查因。' :
        '独立 Debug Agent 仅在失败时调用。')+'双方 Ready 同步、构建、仿真和裁决见用量与耗时页。' :
        dual ? '验证侧包含 3.5.check 归因。输入检查、EDA 执行和程序裁决单列在用量与耗时页。' :
        '不计本地裁决及复用结论。'));
    if (report.flow==='hierarchical') {
      guide.append('这里只统计主流程调用。',journeyLink('#collab/units','查看各子模块调用'));
    }
    panel.append(guide,selection());
    const index = rows.findIndex(r=>r.key===selected);
    const latest = rows.findIndex(r=>r.row.running);
    const auto = follow || index<0;
    choose(auto ? (latest<0 ? rows.length-1 : latest) : index);
    follow = auto;
    if (focus) Array.from(panel.querySelectorAll('[data-review-focus]'))
      .find(b=>b.dataset.reviewFocus===focus)?.focus({preventScroll:true});
  }

  function draw(next) {
    notice('');
    if (next===report) return;
    if (!report || report.run_id!==next.run_id || report.flow!==next.flow) { scope='all'; follow=true; }
    report = next;
    collab = isCollaborative(report.flow);
    dual = collab || report.flow === 'dual';
    tasks = reviewTasks(next);
    collabNames = {design:DUAL_ACTOR_NAMES.design,verification:DUAL_ACTOR_NAMES.verification,debug:'Debug'};
    if (report.flow==='hierarchical') collabNames = {planner:'拆分',design:'集成设计',verification:'黑盒验证',debug:'Debug'};
    if (collab && report.stages.some(s=>s.steps.some(step=>step.id==='3.5.audit'))) {
      collabNames.auditor = report.flow==='hierarchical' ? '总审查' : '独立审查';
    }
    if (report.flow==='collab') {
      for (const key of ['gpt','gemini']) {
        if (report.stages.some(s=>s.steps.some(step=>step.id==='3.plan.'+key))) collabNames[key] = DUAL_ACTOR_NAMES[key];
      }
    }
    if (report.flow==='collab' && report.stages.some(s=>s.steps.some(step=>step.id==='2.criteria'))) {
      Object.assign(collabNames,{criteria:'场景',mutants:'变异'});
    }
    if (!tasks.some(t=>inTimingScope(t,scope))) scope='all';
    render();
  }
  return {draw,notice};
}
