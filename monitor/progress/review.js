/* A drill-down from a single run to one review, one issue and its exact file
 * comparison. Files at the current working tree are never used as substitutes. */
window.ProgressReview = function review(view,dest,ui) {
  'use strict';
  const {el,wrap,txt,button,link,tag,icon,code,present,line,note,groupTitle,rowButton,read,
    time,duration,crumbs,mobileBack,mount,route,inspector,offline,toRepair,loopTitle}=ui;
  const M=window.ProgressModel, S=window.ProgressStory;
  const comparisons=view.comparisons, index=dest.index??comparisons.length-1;
  const selected=comparisons[index];
  if(!selected) throw Error('找不到这一次退回，可能是运行记录已经变化。');
  const annotation=window.ProgressExample?.examples[view.key]?.captions?.[index];
  const story=S.project(view.source,selected,index,annotation);
  const root=el('div','page review');
  const moduleRoute=route(view.key);
  const stepName=i=>'第 '+(i+1)+' 次退回';

  function diffSheet(f){
    if(offline&&view.source.archive) {
      const stats=f.stats;
      present('版本变化',[code(f.path),stats?wrap('div','line-tags',tag('新增 '+stats.added+' 行','green'),
        tag('删除 '+stats.removed+' 行','red')):null,stats?line('文件长度',stats.before_lines+' 行 → '+stats.after_lines+' 行'):null,
        note('离线档案只保存公开的变更统计，未打包工程源码和原始日志。')]);
      return;
    }
    const content=el('div','reader');
    const open=()=>{
      content.replaceChildren(note('读取本次退回前后的版本…'));
      read('diffs/'+encodeURIComponent(f.id),view.key).then(doc=>{
        if(doc.path!==f.path||!Array.isArray(doc.rows)) throw Error('文件版本不一致');
        const details=wrap('div','line-tags',tag('新增 '+doc.added+' 行','green'),tag('删除 '+doc.removed+' 行','red'));
        if(doc.metadata) details.append(txt(doc.metadata+' 处元数据变化','caption'));
        const lines=el('div','diff-code');
        lines.tabIndex=0;
        const summary=doc.rows.filter(r=>r.text==null);
        const more=button('inline show-more',null,()=>render(all?summary:doc.rows,!all));
        function source(n,sign,fragments,ending,tone) {
          const content=el('pre');
          fragments.forEach((s,i)=>content.append(i%2?el('mark','',s):s));
          if(ending) content.append(txt(' ['+ending+']','ending'));
          lines.append(wrap('div','diff-line '+tone,txt(n,'line-number'),txt(sign,'sign'),content));
        }
        let all=false;
        function render(rows,full) {
          all=full;lines.replaceChildren();
          more.textContent=all?'只看改动':'查看完整对比';
          const moreRows=button('inline show-more',null,()=>add(),'继续显示');
          let i=0;
          function add() {
            moreRows.remove();
            const end=Math.min(i+200,rows.length);
            for(;i<end;i++){
              const r=rows[i];
              if(r.text!=null) source(r.right,' ',[r.text],'','same');
              else {
                if(r.left!=null) source(r.left,'−',r.old,r.left_end,'red');
                if(r.right!=null) source(r.right,'+',r.new,r.right_end,'green');
              }
            }
            if(i<rows.length) lines.append(moreRows);
          }
          add();
        }
        content.replaceChildren(details);
        if(!summary.length) content.append(note('两个版本之间没有可见的行差异。'));
        else {
          content.append(note('红色为修改前，绿色为修改后。行号对应各自的版本。'),lines);
          if(summary.length<doc.rows.length) content.append(more);
          render(summary,false);
        }
      }).catch(()=>{
        content.replaceChildren(note('无法核对这两个版本。请确认历史记录仍然可用。'),
          button('inline',null,open,'重试',icon('loop')));
      });
    };
    present('文件对比',[wrap('div','line-tags',tag(stepName(index),'violet','loop'),txt(f.change,'caption')),code(f.path),content],{wide:true});
    open();
  }
  function diffRow(f) {
    const label=offline&&view.source.archive?f.stats?'新增 '+f.stats.added+' 行 · 删除 '+f.stats.removed+' 行':'版本记录':'对比本次退回前后的内容';
    return rowButton('diff',f.path,(f.change||'变更')+' · '+label,()=>diffSheet(f),null,'blue');
  }
  function fileChanges() {
    if(selected.files==null) return [note('当前还没有可以核对的前后版本。')];
    return story.files.length?story.files.map(diffRow):[note('没有记录到文件变化。')];
  }
  function issueSheet(row) {
    const {issue}=row;
    const details=[wrap('div','line-tags',tag(row.state,row.verified?'green':'amber'),code(issue.issue_id)),
      line('问题描述',issue.root_cause)];
    if(issue.point) {
      const p=issue.point;
      details.push(line(p.requirement_id+'  ·  '+p.id,p.behavior),
        line('原始依据',[p.spec_ref,p.tb_ref,p.evidence_ref].filter(Boolean).join('\n')));
    }
    if(issue.check_ids?.length) details.push(line('关联检查',issue.check_ids.join('、')));
    if(issue.suggested_side) details.push(line('建议处理方',M.sideTitle(issue.suggested_side)));
    details.push(groupTitle('实际分工'),line('认领记录',row.owners.map(M.sideTitle).join('、')||'尚无认领记录'));
    for(const a of issue.actions) details.push(line(M.sideTitle(a.side)+' · '+(S.actionText[a.action]||a.action),a.reason));
    if(issue.after) {
      const a=issue.after;
      details.push(groupTitle('后续审查'),line('第 '+issue.review.round+' 轮 · '+a.verdict,a.reason),
        line('检查依据',[a.tb_ref,a.evidence_ref].filter(Boolean).join('\n')));
    }
    if(issue.trace.length){
      details.push(groupTitle('原始时间记录'));
      const labels={claim:'认领',release:'取消认领',submit:'提交',verify:'复验',reopen:'重新打开',report:'报告',assign:'分派'};
      for(const op of issue.trace) details.push(line(time(op.at,true),M.sideTitle(op.side)+' · '+(labels[op.op]||op.op)));
    }
    details.push(groupTitle('本次退回涉及的文件'),...fileChanges());
    present('问题详情',details);
  }
  function evidenceSheet() {
    const items=[wrap('div','line-tags',tag(stepName(index),'violet','loop'),
      txt(selected.elapsed_ms==null?'历时未记录':'实际历时 '+duration(selected.elapsed_ms),'caption'))];
    if(selected.incomplete) items.push(note('部分原始记录缺失，以下只展示可核对的部分。'));
    if(selected.usage?.total!=null) items.push(line('本次返修已计入总用量',
      (selected.usage.partial?'至少 ':'')+selected.usage.total.toLocaleString('zh-CN')+' Token · '+selected.usage.jobs+' 次调用'));
    const decision=selected.reviewDecision;
    if(decision?.issues?.length) {
      items.push(groupTitle('第 '+decision.round+' 轮评审意见'));
      for(const issue of decision.issues) items.push(
        line([issue.reviewer?.toUpperCase(),issue.severity,issue.scenario_id,issue.requirement_id].filter(Boolean).join(' · ')||'问题',issue.problem),
        line('修订要求',issue.action));
    }
    if(selected.reason) items.push(line('退回原因',selected.reason));
    items.push(line('退回前',selected.before),line('复评结论',selected.after||'复评尚未结束'));
    if(selected.issues) {
      const d=selected.issues;
      items.push(line('问题变化','原有 '+d.before+' 项，解决 '+d.resolved+' 项，新增 '+d.added+' 项，剩余 '+d.remaining+' 项。'));
    }
    if(story.items.length) {
      items.push(groupTitle('问题与修复'));
      for(const row of story.items) items.push(rowButton('inspect',row.title,row.assignment+' · '+row.state,
        ()=>issueSheet(row),null,row.verified?'green':'amber'));
    }
    for(const x of story.links.filter(x=>!story.items.some(r=>r.issue.issue_id===x.id))) {
      items.push(line(x.id,[x.summary,x.dispatched?'下发给 '+x.dispatches.join('、'):'',x.closed?'已关闭':x.result].filter(Boolean).join('\n')));
    }
    items.push(groupTitle('文件差异'),...fileChanges());
    if(selected.steps?.length) {
      items.push(groupTitle('本轮执行顺序'));
      selected.steps.forEach((group,i)=>items.push(line('第 '+(i+1)+' 步',group.map(M.taskName).join('、'))));
    }
    if(!offline) items.push(link('inline deep-link',null,inspector('quality'),'查看完整质量记录',icon('jump')));
    present('本轮依据',items);
  }

  // The offline tour has small, explicitly schematic explanations attached
  // to verified source lines. Live reports display their own recorded text.
  function illustration(d) {
    if(d.kind==='hold') {
      const grid=el('span','check-grid');
      grid.append(txt('检查示意','axis-key'),...['传输','传输','暂停','暂停'].map((s,i)=>txt(s,i<2?'':'gap-tick')));
      const hit=(cls='')=>wrap('span','hit '+cls,icon('check'));
      const before=()=>wrap('span','gap-point',txt('–'));
      const after=()=>wrap('span','gap-point correction',hit('add-check'));
      grid.append(txt('改动前','axis-key'),hit(),hit(),before(),before(),
        txt('改动后','axis-key correction'),hit('correction'),hit('correction'),after(),after());
      return grid;
    }
    if(d.kind==='limit') {
      return wrap('span','range correction',txt('8 拍','was'),wrap('span','range-track',el('span','range-growth')),txt('256 拍','now'));
    }
    return wrap('span','signal correction',txt('首次传输','caption'),txt('未计入','was'),icon('arrow'),txt('计入','now'));
  }
  function lane(row) {
    const d=row.diagram, file=d&&story.files.find(f=>f.id===d.file);
    const open=()=>row.bulk?evidenceSheet():issueSheet(row);
    const body=el('div','story-lane'+(d?' illustrated':''));
    const issue=row.issue;
    const recheck=issue?.point&&issue.after;
    const title=button('lane-title',null,open,txt(row.assignment,'lane-role recognition'),
      el('b','',d?.title||(recheck?'功能点复查':row.title)),icon('next'));
    body.append(title);
    if(d && file) {
      const description={first:'第一次传输由漏计变成计入',limit:'测试从 8 拍延长到 256 拍',
        hold:'改动前只检查传输时的计数，改动后也检查暂停的两拍'}[d.kind];
      body.append(button('sketch',description+'，查看文件第 '+d.line+' 行的改动',()=>diffSheet(file),illustration(d),
        wrap('span','source-link',icon('code'),file.name+' · 第 '+d.line+' 行',icon('go'))));
    } else {
      if(recheck) {
        const verdict=(round,p,cls)=>{
          const pass=p.verdict==='PASS', fail=p.verdict==='FAIL';
          return wrap('span',cls,txt('第 '+round+' 轮','caption'),
            tag(pass?'通过':fail?'未通过':p.verdict||'待确认',pass?'green':fail?'amber':'grey',pass?'check':fail?'alert':'wait'));
        };
        body.append(wrap('div','verdict-pair',verdict(issue.check.round,issue.point,''),
          icon('arrow'),verdict(issue.review.round,issue.after,'confirmation')));
      }
      const response=row.response||row.state||'查看详细记录';
      body.append(wrap('div','lane-change correction',txt(response)));
      if(!row.bulk && story.items.length===1){
        const same=issue.actions.filter(a=>a.action==='no_change');
        if(same.length) body.append(txt(same.map(a=>M.sideTitle(a.side)+'确认无需修改').join('、'),'unchanged recognition'));
      }
      if(story.items.length<=1&&story.files.length) {
        const files=story.files.filter(f=>/\.(sv|svh|v|vh|vhd|vhdl|py|cc|cpp|c|h)$/i.test(f.name));
        const f=files.length===1?files[0]:null;
        const label=f?(offline&&view.source.archive?'查看变更统计 · ':'对比本轮代码 · ')+f.name:'查看 '+story.files.length+' 份文件的变化';
        body.append(button('code-link correction',null,f?()=>diffSheet(f):evidenceSheet,icon('diff'),txt(label),icon('go')));
      }
    }
    return body;
  }
  function switcher(){
    const list=wrap('nav','switcher');
    list.setAttribute('aria-label','选择退回记录');
    if(comparisons.length>3) {
      const choice=el('select');
      choice.setAttribute('aria-label','选择退回记录');
      comparisons.forEach((_,i)=>choice.add(new Option(stepName(i),i,false,i===index)));
      choice.onchange=()=>toRepair(Number(choice.value));
      list.append(choice);
    } else {
      comparisons.forEach((_,i)=>{
        const a=link('',null,moduleRoute+'/repair/'+i,stepName(i));
        if(i===index) a.setAttribute('aria-current','page');
        list.append(a);
      });
    }
    return list;
  }
  const intro=wrap('div','review-head',mobileBack(view.name,moduleRoute),wrap('div','kicker',txt(view.name,'module-name'),
    tag('返修复盘','violet','loop')),switcher());
  const decision=selected.reviewDecision;
  const reviewTitle=decision?'第 '+decision.round+' 轮'+(decision.stage==='plan'?'方案':'出口')+'评审为何退回？':'';
  const title=annotation?.question||reviewTitle||loopTitle(index,selected,story.items.map(i=>i.issue));
  const descriptions=story.items.map(i=>i.issue.root_cause).filter(t=>t&&t!==title);
  const desc=annotation?.description||(descriptions.length===1?descriptions[0]:story.items.length?
    story.items.length+' 项问题，分工和复验结果如下。':selected.reason||selected.before);
  const h=el('h1','review-title',title.length>58?'第 '+(index+1)+' 次退回的原因':title);
  if(annotation) h.replaceChildren(...title.split(/(?<=，)/u).map(t=>txt(t,'clause')));
  root.append(intro,h);
  if(title.length>58) root.append(el('p','explain',title));
  else if(desc&&desc!==title) root.append(el('p','explain',desc));
  const org=button('terminal amber',null,evidenceSheet,wrap('span','end-symbol',icon('inspect')),
    wrap('span','end-info',el('b','',story.origin),txt(story.start)));
  const end=button('terminal confirmation '+story.tone,null,evidenceSheet,
    wrap('span','end-symbol',icon(story.good?'ok':selected.closed?'inspect':'wait')),
    wrap('span','end-info',el('b','',story.result),txt(story.note)));
  end.dataset.tone=story.tone;
  const centers=story.lanes.map(lane);
  const stage=wrap('section','story-stage',org,wrap('div','story-center',...centers),end);
  stage.setAttribute('aria-label','本轮退回、处理和复验');
  const caption=el('p','narration');
  caption.setAttribute('aria-live','polite');
  const controls=story.frames.map(f=>button('chapter',null,null,txt(f.label)));
  const playButton=button('play-toggle','回放',null,icon('play'));
  const fill=el('i','played');
  const rail=wrap('div','chapters',wrap('div','read-track',fill),...controls);
  const playerBar=wrap('section','story-player',playButton,rail);
  const next=index+1<comparisons.length;
  const footer=wrap('div','run-footer story-footer',button('inline',null,evidenceSheet,icon('directory'),'本轮依据',icon('next')),
    txt('按事件顺序回放'+(selected.elapsed_ms!=null?' · 实际历时 '+duration(selected.elapsed_ms):''),'clock'),
    next?link('inline',null,moduleRoute+'/repair/'+(index+1)+'/play','回放下一次退回',icon('arrow')):
      link('inline',null,moduleRoute,'返回模块',icon('arrow')));
  root.append(stage,caption,playerBar,footer);
  mount(root,view.name+' · '+stepName(index),crumbs(view,'返修复盘'));
  return S.play({frames:story.frames,transfers:story.transfers,stage,origin:org,centers,outcome:end,
    controls,caption,playButton,fill,autoplay:dest.play});
};
