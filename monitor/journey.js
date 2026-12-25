'use strict';

// 需求和问题链接可独立打开。界面只消费监控 API 公开的、同一检查点的数据。
function qualityPage() {
  if (['#quality','#returns'].includes(location.hash)) return location.hash;
  return /^#(?:requirements(?:\/[^/]+){0,2}|issue\/[^/]+)$/.test(location.hash) ? '#requirements' : null;
}

function requirementRoute(id,issue) {
  return '#requirements/'+encodeURIComponent(id)+(issue ? '/'+encodeURIComponent(issue) : '');
}

function journeyLink(href, label, cls='journey-link', focusLine) {
  const a = el('a',cls,label);
  a.href = href;
  if (cls === 'journey-link') a.append(icon('arrow'));
  if (href.startsWith('#loop-') && qualityPage()) {
    // 从追踪页进入再关闭时，回到原需求和问题。直接打开的文件链接仍返回该轮。
    a.onclick = event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button) return;
      event.preventDefault();
      history.pushState({fromQuality:location.hash,focusLine},'',href);
      switchView();
    };
  }
  return a;
}

// 同一次任务可能出现在多个并行回路，时间取区间并集，Token 按启动事件去重。
function loopTotals(items) {
  const jobs = new Map(), ranges = [];
  let partial = false, invalidTime = false;
  for (const r of items) {
    const start = Date.parse(r.started_at);
    if (Number.isFinite(start) && r.elapsed_ms != null) ranges.push([start,start+r.elapsed_ms]);
    else invalidTime = true;
    if (!r.usage_jobs) partial = true;
    for (const j of r.usage_jobs || []) {
      if (j.partial || j.total == null) partial = true;
      if (j.total != null) jobs.set(j.key,j.total);
    }
  }
  let ms = 0, end = -Infinity;
  for (const [a,b] of ranges.sort((l,r)=>l[0]-r[0])) {
    ms += Math.max(0,b-Math.max(end,a));
    end = Math.max(b,end);
  }
  const total = !jobs.size && partial ? null : [...jobs.values()].reduce((a,b)=>a+b,0);
  return {total, partial, ms:invalidTime ? null : ms};
}

function createJourney({elapsed, number}) {
  const root = $('journey-body');
  const active = () => ['#returns','#requirements'].includes(qualityPage());
  const states = {disputed:'待复核', confirmed:'已确认', rejected:'已驳回', verified:'已验证',
    awaiting_evidence:'待补证', resolved:'已解决'};
  const sources = {spec:'SPEC',requirements:'需求',verification_constraints:'验证约束',design_constraints:'设计约束'};
  const tokens = u => u?.total == null ? '—' : (u.partial ? '≥ ' : '') + number(u.total);
  const compactId = id => id.replace(/^ISSUE-/,'').slice(0,6);
  let query = '', filter = 'all', group = 'all', run, previous, listScroll = 0;
  function heading(symbol, text, note) {
    const h = el('div','panel-head');
    h.append(icon(symbol),el('h2','',text));
    if (note) h.append(el('span','q-badge',note));
    return h;
  }

  function choices(options, value, select) {
    const tabs = el('div','tabs');
    for (const [k,label] of options) {
      const b = el('button','',label);
      b.dataset.choice = k;
      b.setAttribute('aria-pressed',k===value);
      b.onclick = () => {
        for (const item of tabs.children) item.setAttribute('aria-pressed',item===b);
        select(k);
      };
      tabs.append(b);
    }
    return tabs;
  }
  function fileLink(loop, id, title, line, side='right') {
    return journeyLink('#loop-'+loop+'/file-'+id,title,'evidence-link',line ? {id,line,side} : null);
  }

  function issuePath(issue, items) {
    const collab = isCollaborative(latest.flow), dual = collab || latest.flow === 'dual';
    const path = el('div','issue-path');
    const related = el('div','issue-refs');
    for (const id of issue.requirements) related.append(journeyLink(requirementRoute(id,issue.id),id,'small-ref'));
    const head = el('div','path-name');
    head.append(el('code','',issue.id),el('span',issue.closed?'positive':'attention',
      issue.closed ? '已关闭' : issue.pending ? '待复验' : '未决'));
    if (issue.split) head.append(el('span','attention','有分歧'));
    if (collab && issue.batch_ids?.length) {
      head.append(el('span','','批次 '+issue.batch_ids.join('、')));
    } else if (!collab && dual && issue.stage==='3.5') {
      const first = issue.history.find(h=>h.attempt);
      if (first) head.append(journeyLink('#agents/3.5-a'+first.attempt,'首次归因裁决'));
    }
    path.append(head,related);
    if (issue.checks.length) path.append(el('p','soft-note','检查点　'+issue.checks.join(' · ')));
    const timeline = el('div','issue-timeline');
    items.forEach((row,i)=>{
      const ref = row.issue_links?.find(x=>x.id===issue.id);
      if (!ref) return;
      const block = el('section','event-block');
      const header = el('div','event-title');
      const stage = row.batch_id ? '批次 '+row.batch_id : '第 '+(i+1)+' 轮　'+loopName(row);
      const status = [states[ref.origin] || (ref.added ? '本轮新增' : null),
        ref.closed ? (ref.origin==='confirmed' ? (dual?'复核关闭':'复评关闭') : '本轮关闭') : states[ref.result]].filter(Boolean);
      header.append(journeyLink('#loop-'+(i+1),stage),el('span','',status.join(' → ')));
      block.append(header);
      const ticket = collab && poolIssue(latest.collab,row.batch_id,issue.id);
      if (ticket) block.append(journeyLink(poolRoute(row.batch_id,ticket.issue_id),
        poolOwners(ticket)+' · '+poolStates[ticket.status]+' · 查看认领历史'));
      if (ticket && latest.flow==='hierarchical') {
        for (const route of issueRoutes(latest.hierarchy.routes,ticket)) block.append(unitRepairLink(route));
      }
      if (collab && row.batch_id) {
        const batch = latest.collab.batches.find(b=>b.batch_id===row.batch_id);
        const cause = batch?.issues.find(item=>item.ledger_ids.includes(issue.id));
        if (cause) {
          const source = batch.origin==='audit' && auditIssueRoute(latest.collab,row.batch_id,cause);
          if (source) block.append(journeyLink(source,'独立审查 · '+cause.point_id));
          block.append(el('p','repair-quote',cause.root_cause));
          for (const item of latest.collab.messages.filter(m=>m.batch_id===row.batch_id)) {
            for (const side of ['design','verification']) {
              const reply = item[side].actions.find(a=>a.issue_id===cause.issue_id);
              if (reply) {
                const action = {fix:'修复',no_change:'无需改动',discuss:'继续讨论'}[reply.action];
                block.append(el('p','soft-note','第 '+item.round+' 轮 · '+DUAL_ACTOR_NAMES[side]+' · '+action+'　'+reply.reason));
              }
            }
          }
        }
      }
      const links = el('div','issue-refs');
      for (const id of ref.dispatches || []) {
        links.append(journeyLink('#agents/'+encodeURIComponent(id),(collab?'批次收件 ':'反馈派发 ')+id,'evidence-link'));
      }
      const pos = ref.location;
      const file = pos && row.files?.find(f=>f.id===pos.id);
      if (file) {
        const a = fileLink(i+1,file.id,file.name+' · 原第 '+pos.line+' 行',pos.line,'left');
        a.title = dual ? '定位诊断引用的修改前位置' : '定位评审引用的修改前位置';
        links.append(a);
      } else if (ref.dispatched) {
        const samePath = row.files?.find(f=>f.path===issue.location?.path);
        if (samePath) links.append(fileLink(i+1,samePath.id,'同轮变更 · '+samePath.name));
        else if (dual) {
          // 归因可以只引用日志。按实际派发侧列出同轮修改，不把代码行标成已定位的根因。
          const sides = { '3.1':'design', '3.2':'verification', '2.1':'design', '2.2':'verification' };
          const owners = new Set(ticket ? ticket.owners : ref.dispatches.map(id=>sides[id.split('-')[0]]));
          const files = (row.files || []).filter(f=>f.path.startsWith('engineering/') && owners.has(f.path.split('/')[1]));
          for (const f of files.slice(0,3)) links.append(fileLink(i+1,f.id,'同轮工程 · '+f.name));
          if (files.length>3) links.append(journeyLink('#loop-'+(i+1),'查看全部变更','evidence-link'));
        }
      }
      for (const record of ref.records || []) {
        links.append(fileLink(i+1,record.id,record.name.replace(/\.md$/,'')+' · '+record.line,record.line));
      }
      if (links.children.length) block.append(links);
      const excerpt = ref.records?.[0];
      if (excerpt) block.append(el('p','repair-quote',excerpt.text));
      const outcome = el('div','loop-outcome');
      outcome.append(el('span','',row.before || '未记录'),icon('arrow'),el('span','',row.after || (dual?'等待复核':'等待复评')));
      block.append(outcome);
      const foot = el('div','event-foot');
      foot.append(el('span','','整轮 '+elapsed(row.elapsed_ms)+'　·　'+tokens(row.usage)+' Token'));
      const report = row.files?.find(f=>f.name==='执行结果报告.md');
      if (report) foot.append(fileLink(i+1,report.id,'同轮复验报告'));
      block.append(foot);
      timeline.append(block);
    });
    if (!timeline.children.length) {
      const activity = el('div','issue-refs');
      for (const id of issue.dispatches || []) activity.append(journeyLink('#agents/'+encodeURIComponent(id),'反馈派发 '+id,'evidence-link'));
      path.append(activity,el('p','soft-note','暂无已核实的关联回路。'));
    } else path.append(timeline);
    return path;
  }

  function reqDetails(q,items,req,problems,issueId) {
    const pane = el('section','panel req-detail');
    if (!req && !problems.length) {
      pane.append(el('p','empty','没有找到此需求或问题。'),journeyLink('#requirements','查看全部需求'));
      return pane;
    }
    if (req) {
      const intro = el('div','req-intro');
      const top = el('div','req-heading');
      top.append(el('small','',sources[req.source] || '需求'),el('h2','',req.id),
        el('span',req.passed ? 'positive':'attention',req.passed == null ? '待验证' : req.passed ? '通过' : '未通过'));
      intro.append(top);
      if (req.description) {
        const excerpt = el('p','req-description',req.description);
        const plan = latest.files.find(f=>f.path==='documents/验证方案.md');
        if (plan) {
          const b = el('button','inline-link','验证方案摘录 · 第 '+req.plan_line+' 行');
          b.onclick = ()=>preview(plan,req.plan_line);
          excerpt.append('　',b);
        } else excerpt.prepend('验证方案摘录　');
        intro.append(excerpt);
      }
      const evidence = el('details','req-evidence');
      const caption = el('summary');
      caption.append(icon('target'),el('span','',req.checks.length+' 项检查　·　'+
        (req.witnesses == null ? (q.acceptance ? '未取得条款级见证' : '等待实测证据') : req.witnesses+' 条实测映射')),icon('arrow'));
      evidence.append(caption);
      for (const check of req.checks) {
        const row = el('div','req-proof');
        const observations = req.observations.filter(x=>x.check===check);
        row.append(el('code','',check),el('span','',observations.map(x=>(x.config || '默认配置')+
          (x.seed == null ? '' : ' / 种子 '+x.seed)+'　激活 '+number(x.count)+' 次').join('，') || '无可核实的实测记录'));
        evidence.append(row);
      }
      evidence.append(el('p','soft-note','激活次数来自测试台上报，按配置和种子列出。'));
      const checkList = el('div','req-checks');
      for (const check of req.checks) {
        const observed = req.observations.some(x=>x.check===check);
        const chip = el('span',observed?'observed':'',check);
        chip.title = observed ? '有实测证据' : '暂无实测证据';
        checkList.append(chip);
      }
      intro.append(evidence,checkList);
      if (latest.flow==='hierarchical') {
        const owners = latest.hierarchy.units.filter(unit=>unit.requirements.includes(req.id));
        for (const owner of owners) intro.append(journeyLink(unitRoute(owner.id),'子模块 · '+owner.id));
        if (latest.hierarchy.integration_requirements.includes(req.id)) intro.append(journeyLink(unitRoute(),'顶层集成'));
      }
      if (isCollaborative(latest.flow)) {
        for (const audit of [...(latest.collab.audits || [])].reverse()) {
          const points = audit.points.filter(p=>p.requirement_id===req.id);
          if (!points.length) continue;
          const row = el('div','issue-refs req-audits');
          row.append(el('span','','独立审查 · 第 '+audit.round+' 轮'));
          for (const p of points) row.append(journeyLink(auditRoute(audit.attempt,p.id),
            p.id+' · '+auditVerdict(p.verdict),'small-ref'));
          intro.append(row);
        }
      }
      pane.append(intro);
    }
    if (problems.length) {
      const section = el('div','related-problems');
      section.append(el('h3','','关联问题 · '+problems.length));
      const tabs = el('div','problem-links');
      const current = problems.find(x=>x.id===issueId) || (!issueId && problems[0]);
      for (const issue of problems) {
        const ref = journeyLink(req ? requirementRoute(req.id,issue.id) : '#issue/'+issue.id,
          [issue.stage,issue.summary,compactId(issue.id)].filter(Boolean).join(' · '),'problem-ref');
        ref.title = issue.id;
        if (issue===current) ref.setAttribute('aria-current','true');
        tabs.append(ref);
      }
      section.append(tabs);
      if (current) section.append(issuePath(current,items));
      else section.append(el('p','soft-note','所选问题与该需求没有可核实的关联。'));
      pane.append(section);
    } else pane.append(el('p','no-issue',issueId ? '未找到该问题与此需求的关联。' : '该需求目前没有登记的问题。'));
    return pane;
  }

  function trace(q,items) {
    const [route,arg,third] = location.hash.split('/');
    const issues = q.issues.items;
    const issueId = route === '#issue' ? arg : third;
    const issue = issues.find(x=>x.id===issueId);
    const indexed = new Map();
    for (const i of issues) for (const id of i.requirements) {
      if (!indexed.has(id)) indexed.set(id,[]);
      indexed.get(id).push(i);
    }
    const related = id => indexed.get(id) || [];
    const records = [...q.requirement_items].sort((a,b)=>
      related(b.id).length-related(a.id).length || a.id.localeCompare(b.id));
    const req = route === '#issue' ? records.find(r=>issue?.requirements.includes(r.id)) :
      arg ? records.find(r=>r.id===arg) : records[0];
    const problems = req ? related(req.id) : issue ? [issue] : [];
    const layout = el('div','req-layout');
    const left = el('section','panel req-index');
    const input = el('input','req-input');
    input.type = 'search';
    input.placeholder = '搜索需求、说明、检查点或问题编号';
    input.setAttribute('aria-label','搜索需求');
    input.value = query;
    const list = el('div','req-list');
    const header = heading('target','需求追踪');
    const count = el('span','q-badge');
    header.append(count);
    const filters = {all:()=>true,linked:r=>related(r.id).length,pending:r=>r.passed!==true};
    const tabs = choices([['all','全部'],['linked','有关联问题'],['pending','未通过或待验']],filter,
      k=>{filter=k; populate();});
    function populate() {
      const frag = document.createDocumentFragment();
      const keyword = query.trim().toLowerCase();
      for (const r of records) {
        const problems = related(r.id);
        if (!filters[filter](r) || ![r.id, r.description, ...r.checks,...problems.map(i=>i.id)]
          .some(v=>v?.toLowerCase().includes(keyword))) continue;
        const a = journeyLink(requirementRoute(r.id),'','req-option');
        if (req===r) a.setAttribute('aria-current','true');
        const name = el('div','option-name');
        name.append(el('i',r.passed ? 'pass' : r.passed == null ? '' : 'failed'),el('code','',r.id));
        if (problems.length) name.append(el('small','',problems.length+' 问题'));
        const caption = r.description || r.checks.join('、') || '暂无验证方案摘录';
        a.append(name,el('p','',caption));
        a.title = r.id+' · '+caption;
        frag.append(a);
      }
      count.textContent = frag.childNodes.length+' / '+records.length;
      if (!frag.childNodes.length) frag.append(el('p','empty',records.length ? '没有匹配的需求。' : '等待验收矩阵。'));
      list.replaceChildren(frag);
      list.scrollTop = 0;
    }
    input.oninput = () => {query=input.value; populate();};
    input.onkeydown = event => {
      if (event.key === 'Enter' && !event.isComposing) list.querySelector('a')?.click();
    };
    populate();
    left.append(header,input,tabs,list);
    const detail = reqDetails(q,items,req,problems,issueId);
    layout.append(left,detail);
    root.replaceChildren(layout);
    list.scrollTop = listScroll;
    const selected = list.querySelector('[aria-current]');
    if (selected) {
      const pos = selected.getBoundingClientRect(), box = list.getBoundingClientRect();
      if (pos.top < box.top || pos.bottom > box.bottom) list.scrollTop += pos.top-box.top;
    }
    if (arg && matchMedia('(max-width:810px)').matches && previous!==location.hash) detail.scrollIntoView({block:'start'});
  }

  function returns(items) {
    if (!items.length) {
      root.replaceChildren(el('p','empty','当前运行暂无 Loop 记录。'));
      return;
    }
    const pane = el('section','panel returns-pane');
    const grouping = row => row.kind==='recheck' ? 'review' : ['revise','repair'].includes(row.kind) ? 'fix' : 'other';
    const groups = [['all','全部'],['review',latest.flow === 'dual' ? '验证侧复核' : '原组复核'],['fix','修订与修复'],['other','其他']]
      .filter(([k])=>k==='all' || items.some(r=>grouping(r)===k));
    if (!groups.some(([k])=>k===group)) group='all';
    const head = heading('cycle','Loop 投入与收益');
    head.append(choices(groups,group,key=>{group=key; returns(items);}));
    const selected = items.filter(r=>group==='all'||grouping(r)===group);
    const totals = loopTotals(selected);
    const counts = new Set(), closed = selected.filter(r=>r.closed);
    for (const row of closed) for (const ref of row.issue_links) if (ref.closed) counts.add(ref.id);
    const facts = el('div','cost-summary');
    function stat(title,value,caption) {
      const card = el('div','fact');
      card.append(el('small','',title),el('strong','',value),el('span','',caption));
      facts.append(card);
    }
    stat('回路耗时',elapsed(totals.ms),selected.length+' 轮 · '+closed.length+' 轮已结束');
    stat(latest.flow==='hierarchical' ? '主流程 Token' : 'Token 消耗',tokens(totals),totals.partial?'部分作业未上报':'按作业去重');
    stat('关闭关联问题',closed.some(r=>!r.issues)?'—':counts.size+' 项','已结束回路按问题编号去重');
    stat('文件变更',closed.some(r=>!r.files)?'—':closed.reduce((n,r)=>n+r.files.length,0)+' 次',
      closed.filter(r=>r.files?.length).length+' 轮有可见修改');
    pane.append(head,facts);
    const table = el('div','cost-table');
    const header = el('div','cost-line cost-head');
    for (const title of ['轮次与类型','耗时','Token','未决问题','本轮裁决','文件']) header.append(el('span','',title));
    table.append(header);
    const maxMs = Math.max(...items.map(r=>r.elapsed_ms || 0),1);
    const maxTokens = Math.max(...items.map(r=>r.usage.total || 0),1);
    function bar(display, amount, unit) {
      const cell = el('div','cost-bar',display);
      const track = el('span'), fill = el('i');
      cell.dataset.unit = unit;
      fill.style.width = (amount*100)+'%';
      track.append(fill);
      cell.append(track);
      return cell;
    }
    items.forEach((r,n)=>{
      if (!selected.includes(r)) return;
      const a = journeyLink('#loop-'+(n+1),'','cost-line');
      const phase = el('div','cost-phase');
      phase.append(el('b','',String(n+1).padStart(2,'0')),el('span','',loopName(r)));
      const balance = el('div','cost-balance',r.issues ? r.issues.before+' → '+r.issues.remaining : '—');
      const outcome = el('div','cost-verdict',r.after || (r.closed?'暂无裁决':'进行中'));
      if (r.issues) balance.append(el('small','','新增 '+r.issues.added+' · 关闭 '+r.issues.resolved));
      outcome.append(el('small','','此前 '+(r.before || '未记录')));
      a.append(phase,bar(elapsed(r.elapsed_ms),r.elapsed_ms/maxMs,'耗时'),
        bar(tokens(r.usage),r.usage.total/maxTokens,'Token'),balance,outcome,
        el('span','cost-files',r.files ? r.files.length+' 份' : '—'),icon('arrow'));
      table.append(a);
    });
    pane.append(table,el('p','soft-note','点击一轮查看问题、裁决和文件。耗时合并重叠区间，Token 只计已上报的作业。未决数来自全流程，问题关闭不等于验收通过。'));
    root.replaceChildren(pane);
  }

  function draw(q,comparison) {
    const oldList = root.querySelector('.req-list');
    if (oldList) listScroll = oldList.scrollTop;
    const input = root.querySelector('.req-input');
    const position = input && document.activeElement===input ? input.selectionStart : null;
    const isOpen = root.querySelector('.req-evidence')?.open;
    if (run!==comparison.run_id) {
      run=comparison.run_id; query=''; filter=group='all'; listScroll=0;
    }
    if (qualityPage()==='#returns') returns(comparison.items);
    else {
      trace(q,comparison.items);
      const search = root.querySelector('.req-input');
      if (position!==null) {
        search.focus({preventScroll:true});
        search.setSelectionRange(position,position);
      }
      const proof = root.querySelector('.req-evidence');
      if (proof && isOpen && previous===location.hash) proof.open=true;
    }
    previous=location.hash;
  }
  return {active,draw};
}
