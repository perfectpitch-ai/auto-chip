/* A card is a visit to a phase, not the phase definition. Replays consume
 * the public, version-checked read model and never infer work from a graph. */
((root)=>{
  'use strict';
  const C=root.CollabModel||require('./collab-model.js');
  const M=root.ProgressModel||require('./model.js');
  const key=(task,at)=>task+'@'+at;
  function stamp(value) {
    const ms=Date.parse(value);
    if(!Number.isFinite(ms))return Infinity;
    // ISO timestamps from the controller have microsecond precision.
    const sub=String(value).match(/\.\d{3}(\d{1,3})/);
    return ms+(sub?Number(sub[1].padEnd(3,'0'))/1000:0);
  }
  const done=new Set(['DONE','PASS','COMPLETE','ENDED','REUSED']);
  const failed=new Set(['FAIL','FAILED','BLOCKED','INFRA_ERROR']);
  const pending=new Set(['SKIPPED','PENDING','READY','NOT_STARTED']);
  function symbol(n) {
    if(n.role==='planner')return 7;
    if(n.task==='3.sync')return 6;
    if(n.task==='3.exit')return 11;
    if(n.task==='2.criteria')return 12;
    if(n.task==='3.5'||n.role==='judge')return 10;
    if(n.task==='3.plan'||n.task==='3.mutation')return 3;
    if(n.task==='3.3')return 8;
    if(n.task==='3.4')return 2;
    if(n.task==='3.mutants')return 5;
    if(['gpt','gemini','auditor','expert'].includes(n.role)||n.task.includes('.r')||n.task==='3.5.debug')return 9;
    if(n.task==='3.1')return 1;
    if(n.task==='3.2')return 8;
    return n.task==='4'?4:n.group?.icon??0;
  }
  function verdict(m,e){
    const {n,row,metric,gate}=e;
    const exact=n.occurrence&&n.start===e.at;
    const live=metric?.running||(!metric?.finished_at&&(exact?n.status==='RUNNING':row?.status==='RUNNING'));
    if(live&&m.source.status==='PAUSED')return ['grey','已暂停'];
    if(live&&m.source.status==='RUNNING')return ['blue','进行中'];
    if(gate&&!(gate.tone==='grey'&&exact&&failed.has(n.status)))return [gate.tone,gate.state];
    // A later retry can reset the same static node. Only an occurrence with
    // the same start may supply the historical result of a missing packet.
    const status=(exact&&failed.has(n.status)?n.status:row?.status)||(exact?n.status:null);
    if(status==='ENDED')return ['grey','已执行'];
    if(done.has(status))return ['green',status==='PASS'?'通过':status==='REUSED'?'沿用':'已完成'];
    if(failed.has(status))return ['red',status==='INFRA_ERROR'?'执行异常':status==='BLOCKED'?'受阻':'未通过'];
    if(status==='RETURNED')return ['violet','已退回'];
    if(status==='WAITING')return ['amber','待确认'];
    if(status==='CANCELLED')return ['grey','已取消'];
    if(status==='PAUSED')return ['grey','已暂停'];
    return ['grey',metric?.finished_at?'已执行':'已派发'];
  }
  function ledger(m){
    const {analysis:a}=m;
    const launches=new Map(), byRow=new Map(a.gates.filter(d=>d.row).map(d=>[d.row,d]));
    const claimed=new Map();
    let conflicts=0;
    function add(task,at,attempt,row,metric) {
      if(!task||!at||!Number.isFinite(stamp(at)))return;
      const id=key(task,at);
      const n=m.infinity?m.byStart.get(id):m.lookup.get(task);
      if(!n||n.unit)return;
      const prev=launches.get(id);
      if((n.occurrence&&attempt!=null&&n.attempt!==attempt)||
        (prev&&prev.attempt!=null&&attempt!=null&&prev.attempt!==attempt)){
        conflicts++;return;
      }
      if(prev){
        if(metric)prev.metric=metric;
        prev.attempt??=attempt;
        return;
      }
      const group=n.group||a.groups[a.locate(task,attempt,at)];
      if(!group)return;
      const earlier=!!(n.prior||row?.prior_baseline);
      launches.set(id,{id,task,n,group,at,start:stamp(at),attempt:attempt??(n.occurrence?n.attempt:null),
        earlier,row,metric,gate:byRow.get(row),index:launches.size});
    }
    // Gather the union of genuine starts. An interaction packet can still be
    // in flight while the task clock and an Infinity member already exist.
    for(const row of a.dispatch?.items||[])if(!pending.has(row.status))add(row.task,row.at,row.attempt,row,null);
    for(const t of a.all)add(t.task,t.started_at,t.attempt,null,t);
    if(m.infinity)for(const n of m.nodes)if(n.start)add(n.task,n.start,n.attempt,null,null);
    for(const l of m.loops)for(const r of l.dispatches)add(r.task,r.at,r.attempt,null,null);
    const events=[...launches.values()].sort((u,v)=>u.start-v.start||u.index-v.index);
    events.forEach((e,i)=>{
      e.i=i;
      e.icon=symbol(e.n);
      e.round=e.group.stage?.round||e.row?.round||null;
      e.prior=e.earlier||!!e.metric?.prior_baseline;
      e.duration=e.metric?.active_ms;
      const finish=stamp(e.metric?.finished_at);
      e.end=Number.isFinite(finish)?finish:e.start+(Number.isFinite(e.duration)?e.duration:0);
      [e.tone,e.label]=verdict(m,e);
      // Blue is also used for reused evidence, amber for a past negotiation.
      // Neither should pull the live cursor backwards.
      e.live=!!(!e.prior&&(e.metric?.running||['RUNNING','WAITING'].includes(e.row?.status)||
        (e.n.occurrence&&['RUNNING','WAITING'].includes(e.n.status))));
      const id=e.row?.batch_id;
      const decision=e.gate?.loop;
      const loop=Number.isInteger(decision)&&decision>=0?m.loops[decision]:
        id&&m.loops.find(l=>l.raw.batch_id===id&&l.edges.some(edge=>edge.from===e.n));
      if(loop&&!e.prior&&!claimed.has(loop.i)){
        e.back=loop;claimed.set(loop.i,e);
      }
    });
    // Classic can record the first restarted task without a batch id on
    // the verdict. Place the boundary there without adding another dispatch.
    for(const l of m.loops){
      if(claimed.has(l.i)||!l.dispatches.length)continue;
      const launch=l.dispatches.map(r=>launches.get(key(r.task,r.at))).find(Boolean);
      if(!launch||launch.prior)continue;
      const previous=events[launch.i-1];
      if(previous&&!previous.prior&&!previous.back&&l.edges.some(edge=>edge.from===previous.n))previous.back=l;
      else launch.after=l;
      claimed.set(l.i,launch);
    }
    return {events,conflicts};
  }
  const isReturn=e=>!!e.back||e.tone==='violet'||
    ['repair','revise','supplement','discuss'].includes(e.row?.decision?.action);
  const sameVersion=(l,r)=>l.prior===r.prior&&l.group.stage?.epoch===r.group.stage?.epoch;
  function canShare(w,e){
    // A measured common interval, inside the same visit, is needed for a
    // parallel beat. Dependency ranks alone say nothing about simultaneity.
    return w&&!isReturn(e)&&!w.back&&e.metric&&e.end>e.start&&e.start<w.end&&
      w.items.every(p=>!isReturn(p)&&p.metric&&p.n!==e.n&&!p.n.before.includes(e.n)&&!p.n.after.includes(e.n));
  }
  function label(items){
    const priority=['amber','blue','violet','red','grey','green'];
    const item=items.reduce((a,b)=>priority.indexOf(a.tone)<=priority.indexOf(b.tone)?a:b);
    const back=items.find(e=>e.back)?.back;
    if(back)return ['violet','退回'+back.title];
    if(items.length===1)return [item.tone,item.label];
    return [item.tone,['green','grey'].includes(item.tone)?items.length+' 项并行':item.label];
  }
  function walk(m){
    const {events,conflicts}=ledger(m);
    const cards=[],beats=[],seen=new Map();
    let pass=1,prev,card;
    for(const e of events){
      const newBase=prev&&!sameVersion(prev,e);
      if(newBase)pass=1;
      else if(prev&&(isReturn(prev)||e.after))pass++;
      if(e.round)pass=e.round;
      const restart=!!prev&&(isReturn(prev)||e.after||newBase||pass!==card.round);
      const repeats=card&&!m.infinity&&card.tasks.has(e.task);
      if(!card||restart||card.group!==e.group||repeats){
        const countKey=(e.prior?'old/':'')+e.group.i;
        const visit=(seen.get(countKey)||0)+1;
        seen.set(countKey,visit);
        const group=e.group;
        card={i:cards.length,id:e.id,group,name:group.name,short:group.short||group.name,round:pass,
          visit,prior:e.prior,enter:newBase?null:e.after||prev?.back,first:beats.length,items:[],steps:[],tasks:new Set()};
        cards.push(card);
      }
      const w=card.steps.at(-1);
      if(!canShare(w,e)){
        const step={i:beats.length,part:card.steps.length,card:card.i,id:e.id,at:e.at,start:e.start,end:e.end,items:[]};
        card.steps.push(step);beats.push(step);
      }
      const step=card.steps.at(-1);
      step.items.push(e);
      step.end=Math.min(step.end,e.end);
      e.beat=step.i;e.card=card.i;
      card.items.push(e);card.tasks.add(e.task);
      if(e.back)step.back=card.back=e.back;
      prev=e;
    }
    for(const w of beats){
      [w.tone,w.label]=label(w.items);
      w.stats=C.collect(w.items.map(e=>e.metric).filter(Boolean));
      w.name=w.items.map(e=>e.n.name).join('、');
    }
    for(const c of cards){
      c.last=c.steps.at(-1).i;
      c.stats=C.collect(c.items.map(e=>e.metric).filter(Boolean));
      c.incomplete=c.stats.tasks.length!==c.items.length;
      const last=c.steps.at(-1), live=c.steps.findLast(w=>w.items.some(e=>e.live));
      const result=live||c.steps.findLast(w=>w.tone==='red')||last;
      const phase=c.group.stage;
      const partial=c.i===cards.length-1&&m.source.status!=='COMPLETE';
      if(c.back){c.tone='violet';c.label='已退回';}
      else if(partial&&['human','paused','ready'].includes(m.view.state)){
        c.tone=m.view.tone;c.label=m.view.label;
      }else if(!c.prior&&phase&&['FAILED','RETURNED','DONE','WAITING','CANCELLED'].includes(phase.status)){
        c.tone=c.group.tone;c.label=c.group.label;
      }else if(c.prior){c.tone='grey';c.label='旧基线';}
      else {c.tone=result.tone;c.label=result.label;}
      if(!c.prior&&c.i===cards.length-1&&m.source.status==='COMPLETE'&&c.tasks.has('4')){
        c.tone=m.view.tone;c.label=m.view.label;
      }
    }
    const active=events.findLast(e=>e.live);
    const launches=events.filter(e=>e.row?.status!=='REUSED').length;
    return {m,cards,beats,events,launches,conflicts,passes:new Set(cards.map(c=>c.round)).size,
      tail:active&&m.source.status==='RUNNING'?active.beat:beats.length-1,
      incomplete:!!(conflicts||m.analysis.dispatch?.unavailable||!m.analysis.dispatch),
      locate:id=>events.find(e=>e.id===id)?.beat};
  }
  const api={walk,stamp};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.CardModel=api;
})(globalThis);
