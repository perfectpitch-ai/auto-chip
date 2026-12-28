/* One graph for the three zoom levels. Nothing here depends on the DOM,
 * a wall clock, or the example project. Edges are evidence, not array order. */
((root)=>{
  'use strict';
  const M=root.ProgressModel||require('./model.js');
  const C=root.CollabModel||require('./collab-model.js');
  const clamp=(x,lo=0,hi=1)=>Math.min(hi,Math.max(lo,x));
  const mix=(a,b,k)=>a+(b-a)*k;
  const smooth=t=>clamp(t)**2*(3-2*clamp(t));
  const at=(values,l)=>l<1?mix(values[0],values[1],smooth(l)):mix(values[1],values[2],smooth(l-1));
  const unique=rows=>[...new Set(rows)];
  const by=(rows,get)=>{
    const out=new Map();
    for(const row of rows){
      const k=get(row);
      if(!out.has(k))out.set(k,[]);
      out.get(k).push(row);
    }
    return out;
  };
  const digit=n=>String(n).padStart(2,'0');
  const shortTime=ms=>!Number.isFinite(ms)?'—':ms<1000?Math.round(ms)+' ms':ms<60000?(ms/1000).toFixed(ms<10000?2:1)+' 秒':
    (ms>=3600000?Math.floor(ms/3600000)+' 时 ':'')+Math.floor(ms/60000)%60+' 分 '+Math.floor(ms/1000)%60+' 秒';
  const token=(u,demo=false)=>!u?.jobs?'':u.total==null?demo?'模拟执行':'未上报 Token':
    (u.partial?'≥ ':'')+u.total.toLocaleString('zh-CN')+' Token';
  const tone=s=>({RUNNING:'blue',WAITING:'amber',BLOCKED:'red',INFRA_ERROR:'red',FAIL:'red',DONE:'green',REUSED:'green',
    RETURNED:'violet',FAILED:'red',
    PASS:'green',COMPLETE:'green',ENDED:'green',AWAITING_PEER:'amber'})[s]||'grey';
  const headline=(m)=>{
    const active=m.nodes.filter(n=>!n.unit&&n.status==='RUNNING');
    if(m.view.state==='human')return '等待人工确认';
    if(m.infinity&&m.source.status!=='COMPLETE')return m.groups.at(-1)?.name||'等待规划';
    if(m.view.state!=='active')return m.view.label;
    if(active.length===2&&active.every(n=>['3.1','3.2'].includes(n.id)))return m.open?'设计与验证正在返修':'设计与验证并行';
    if(active.length>1)return active.length+' 项任务并行';
    return active[0]?.name||m.view.label;
  };
  const actors={designReview:'设计评审',verifyReview:'验证评审',resultReview:'结果评审',agent:'Agent',judge:'独立裁决',
    final:'终审',scheduler:'调度器',eda:'工程工具'};
  const role=n=>actors[n.role]||C.role(n.role);
  const steps={'3.plan.gpt':'GPT 方案评审','3.plan.gemini':'Gemini 方案评审','3.exit.gpt':'GPT 出口评审','3.exit.gemini':'Gemini 出口评审'};
  const taskName=(id,flow)=>{
    const seat=id.match(/\.r(\d+)$/);
    if(seat)return M.taskName(id)+' '+seat[1];
    return steps[id]||(['collab','hierarchical'].includes(flow)?C.title(id):M.taskName(id));
  };
  const unitKey=(unit,id)=>unit?unit+'/'+id:id;
  const sym=ids=>{
    if(ids.includes('4'))return 4;
    if(ids.includes('3.5')||ids.includes('3.5.audit')||ids.includes('3.exit'))return 3;
    if(ids.includes('3.mutation')&&!ids.includes('3.4'))return 5;
    if(ids.includes('3.4')||ids.includes('3.3'))return 2;
    if(ids.includes('3.1')||ids.includes('3.2')||ids.includes('2.units'))return 1;
    if(ids.includes('3.sync')||ids.includes('3.plan'))return 6;
    return Math.min(4,M.stageOf(ids[0]||'1'));
  };
  function graph(flow,view,analysis) {
    const source=view.source;
    const manifest=source.hierarchy&&new Map(source.hierarchy.units.map(u=>[u.id,u]));
    const units=flow.tasks.filter(t=>{
      if(!t.unit||!manifest)return !!t.unit;
      const child=manifest.get(t.unit);
      return child&&child.run_id===t.child_run&&child.revision===t.revision&&(child.flow||'collab')===(t.unit_flow||'collab');
    });
    // Only use the focused snapshot together with its own run's children.
    const current=source.run_id&&source.run_id===flow.source.run;
    const inf=source.infinity;
    const base=inf?.nodes|| (source.task_graph?.length?source.task_graph:flow.tasks.filter(t=>!t.unit));
    const raw=[...base,...(!source.run_id||current?units:[])];
    const records=by(analysis.all,t=>t.task);
    const events=by(analysis.dispatch?.items||[],x=>x.task);
    const gates=by(analysis.gates,d=>d.task);
    const summaries=new Map((inf?source.nodes||[]:view.tasks).map(n=>[n.id,n]));
    const byStart=new Map();
    const nodes=raw.map((n,i)=>{
      const key=n.task||n.id,unit=n.unit;
      const match=(attempt,start)=>!inf||(n.start&&start?n.start===start:n.attempt===attempt);
      const tasks=unit?[]:(records.get(key)||[]).filter(t=>match(t.attempt,t.started_at));
      const step=!unit&&(!inf||n.latest)&&summaries.get(n.step||key);
      const node={...n,task:key,id:inf?n.id:unitKey(unit,key),rank:0,order:n.order??i,stepInfo:step,
        deps:unique(n.deps||[]).map(k=>unitKey(unit,k)),name:inf&&n.title||taskName(key,unit?n.unit_flow||'collab':source.flow),
        actor:role(n),stats:C.collect(tasks),events:unit?[]:(events.get(key)||[]).filter(t=>match(t.attempt,t.at)),
        gates:unit?[]:(gates.get(key)||[]).filter(g=>match(g.row?.attempt??g.audit?.attempt,g.row?.at)),
        tone:n.prior?'grey':tone(n.status),label:n.status==='PENDING'&&tasks.length?'等待复验':M.stepState(n),before:[],after:[]};
      if(n.start)byStart.set(key+'@'+n.start,node);
      return node;
    });
    const lookup=new Map(nodes.map(n=>[n.id,n]));
    const links=[];
    for(const n of nodes)for(const key of n.deps){
      const from=lookup.get(key);
      if(!from)continue;
      n.before.push(from);
      from.after.push(n);
      links.push({from,to:n});
    }
    // A direct dependency which is also implied by a longer path remains
    // queryable. Reveal it when inspecting either endpoint to keep joins legible.
    for(const node of nodes){
      if(node.before.length<2)continue;
      const redundant=new Set(), stack=node.before.flatMap(p=>p.before);
      while(stack.length){
        const next=stack.pop();
        if(redundant.has(next)||next===node)continue;
        redundant.add(next);
        stack.push(...next.before);
      }
      for(const e of links)if(e.to===node)e.secondary=redundant.has(e.from);
    }
    const {source:origin,groups:definition}=C.partition({
      phases:source.phases||flow.source.phases,task_graph:base,infinity:inf
    });
    const defs=definition.slice();
    // Units are separate scopes, not dependencies on equal-named parent tasks.
    for(const [unit,list] of by(units,n=>n.unit)){
      const name=unit+' · '+(list[0].unit_flow||'collab');
      if(lookup.has(unitKey(unit,list[0].id)))defs.push({name,unit,tasks:list.map(n=>unitKey(unit,n.id))});
    }
    const groups=defs.map((g,i)=>{
      const tasks=g.tasks.map(id=>lookup.get(id)).filter(Boolean);
      const ids=tasks.map(n=>n.task);
      const focus=tasks.filter(n=>['RUNNING','WAITING','PAUSED','AWAITING_PEER'].includes(n.status));
      const relevant=tasks.filter(n=>n.status!=='SKIPPED');
      const done=relevant.filter(M.finished).length;
      const count=relevant.length;
      const end=!g.unit&&ids.includes('4')&&source.status==='COMPLETE';
      const failed=tasks.some(n=>n.tone==='red');
      const active=focus.find(n=>n.status==='WAITING')||focus[0];
      const stats=C.collect(tasks.flatMap(n=>n.stats.tasks));
      const ink=end?view.tone:active?active.tone:failed?'red':done&&done===count?'green':'grey';
      const label=end?view.label:active?active.label:failed?'未通过':!count?'已跳过':
        done===count?'已完成':done?'部分完成':stats.tasks.length?'等待复验':'未开始';
      const {rows,unresolved}=C.levels(tasks);
      if(unresolved.length)rows.push(unresolved);
      // Wide forks use two banks. Keep logical rank separate from the visual
      // row so packing six independent reviewers never implies serial work.
      const lanes=rows.flatMap(row=>{
        if(row.length<=3)return [row];
        const half=Math.ceil(row.length/2);
        return row.slice(0,half).map((n,j)=>[n,row[half+j]].filter(Boolean));
      });
      const icon=inf?({planning:6,consult:3,revise:1,criteria:0,challenge:5})[g.action]??sym(ids.slice(1)):sym(ids);
      const short=C.phases.find(p=>p.name===g.name)?.short||g.name;
      const group={i,unit:g.unit,name:g.name,short,icon,tasks,focus,rows,lanes,unresolved,done,count,stats,label,
        tone:ink,peak:Math.max(1,...lanes.map(r=>r.length))};
      if(inf){
        const stage=analysis.groups[i];
        Object.assign(group,{stage:g,tone:stage.tone,label:stage.label});
      }
      rows.forEach((row,rank)=>row.forEach((n,col)=>Object.assign(n,{rank,col,group})));
      return group;
    });
    const connections=new Map();
    for(const e of links){
      const from=e.from.group,to=e.to.group;
      if(!from||!to||from===to)continue;
      const k=from.i+'-'+to.i;
      if(!connections.has(k))connections.set(k,{from,to,links:[]});
      connections.get(k).links.push(e);
    }
    const joins=[...connections.values()];
    // Parent ownership is shown separately, never treated as task traffic.
    const parent=lookup.get('2.units');
    const children=parent?groups.filter(g=>g.unit).map(to=>({from:parent.group,to,owner:parent})):[];
    return {origin,groups,nodes,links,lookup,joins,children,byStart,infinity:inf};
  }
  function build(flow,detail=flow) {
    if(detail.source.run_id&&(detail.source.run_id!==flow.source.run||
        detail.source.epoch!=null&&flow.source.epoch!=null&&detail.source.epoch!==flow.source.epoch))detail=flow;
    const src=detail.source;
    const analysis=C.analysis(detail,detail.reports?.metrics,detail.reports?.interactions);
    const model={key:flow.key,run:src.run_id||src.run,source:src,view:detail,name:detail.name,
      analysis,...graph(flow,detail,analysis)};
    model.loops=(src.loops||[]).map((loop,i)=>{
      const dispatches=(src.task_routes?.[i]||[]).filter(r=>dispatchNode(model,r));
      if(model.infinity){
        const visited=dispatches.map(r=>dispatchNode(model,r));
        const edges=(loop.edges||[]).map(([f,t])=>{
          const to=visited.find(n=>n.task===t);
          const from=to&&model.nodes.findLast(n=>n.task===f&&n.order<to.order&&n.start&&!n.prior);
          return {from,to};
        }).filter(e=>e.from&&e.to);
        const targets=unique(edges.map(e=>e.to)),title=targets.map(n=>n.actor).join('与')||'相关任务';
        // Repair history names the affected authors, not the planners
        // between them and the new gate. Attach only real starts in that span.
        const begin=Math.min(...edges.map(e=>e.from.order));
        const end=Math.max(...visited.map(n=>n.order));
        const extra=model.nodes.filter(n=>!n.prior&&n.start&&n.order>begin&&n.order<=end&&
          (n.role==='planner'||n.role==='expert'));
        const steps=unique([...visited,...extra]).sort((a,b)=>a.start.localeCompare(b.start)||a.order-b.order);
        return {i,raw:loop,edges,steps:steps.map(n=>[n]),dispatches:steps.map(n=>({task:n.task,at:n.start})),
          targets,title,closed:!!loop.closed};
      }
      const step=k=>model.lookup.get(k)||model.lookup.get(dispatches.find(r=>model.lookup.get(r.task)?.step===k)?.task);
      const edges=(loop.edges||[]).map(([f,t])=>({
        from:model.lookup.get(f==='2.3'?'2.3.confirm':f),to:step(t)
      })).filter(e=>e.from&&e.to);
      const steps=(loop.steps||[]).map(row=>row.map(k=>model.lookup.get(k)).filter(Boolean)).filter(row=>row.length);
      const targets=unique(edges.map(e=>e.to));
      const title=targets.length===2&&targets.every(n=>['3.1','3.2'].includes(n.task))?'设计与验证':
        targets.length===1?({'3.1':'设计侧','3.2':'验证侧'})[targets[0].task]||targets[0].name:targets.length+' 项任务';
      return {i,raw:loop,edges,steps,dispatches,targets,title,closed:!!loop.closed};
    });
    model.open=model.loops.findLast(l=>!l.closed&&l.edges.length);
    model.headline=headline(model);
    model.tour=timeline(model);
    return model;
  }
  function dispatchNode(m,row){
    return m.infinity?m.byStart.get(row.task+'@'+row.at):m.lookup.get(row.task);
  }

  // Current measurements belong to one immutable engineering revision.
  // Keep the older numbers on their own stations, even while repairing.
  function receipts(groups){
    let facts={},round,epoch;
    for(const {stage:s} of groups){
      if(!s)continue;
      if(s.epoch!==epoch||s.round!==round||['rtl','verification','coauthor','revise','verify','build'].includes(s.action)){
        facts={};epoch=s.epoch;round=s.round;
      }else if(s.action==='regression')facts=facts.build?{build:facts.build}:{};
      else if(['challenge','mutation'].includes(s.action)){
        delete facts.mutants;delete facts.killed;
      }
      Object.assign(facts,s.evidence);
    }
    return facts;
  }

  // Build waves only where actual measured intervals overlap. Unmeasured
  // jobs stay sequential. A return comes exclusively from a recorded batch.
  function timeline(m) {
    const map=new Map(m.analysis.all.map(t=>[t.task+'@'+t.started_at,t]));
    const batches=new Map(m.loops.filter(l=>l.raw.batch_id).map(l=>[l.raw.batch_id,l]));
    const events=[];
    for(const row of m.analysis.dispatch?.items||[]){
      if(row.prior_baseline)continue;
      const n=dispatchNode(m,row);
      if(!n)continue;
      const t=map.get(row.task+'@'+row.at);
      const metric=t?.attempt===row.attempt?t:null;
      const gate=n.gates.find(g=>g.row===row);
      const candidate=batches.get(row.batch_id);
      const loop=candidate?.edges.some(e=>e.from===n)?candidate:null;
      const start=Date.parse(row.at);
      const end=metric?.finished_at?Date.parse(metric.finished_at):start+(metric?.active_ms||0);
      const event={row,n,metric,gate,start,end};
      const prior=events.at(-1);
      if(metric&&end>start&&prior&&!loop&&!prior.loop&&start<prior.end&&start>=prior.start&&
          !prior.items.some(e=>e.n===n||n.before.includes(e.n)||n.after.includes(e.n))){
        prior.items.push(event);
        prior.end=Math.min(prior.end,end);
      }else events.push({items:[event],start,end,loop});
    }
    for(const wave of events){
      const first=wave.items[0], gate=first.gate;
      wave.nodes=wave.items.map(e=>e.n);
      wave.at=first.row.at;
      wave.name=wave.nodes.map(n=>n.name).join(' + ');
      wave.label=wave.loop?'退回'+wave.loop.title:wave.nodes.length>1?'并行执行':gate?.state||M.stepState(first.row);
      wave.tone=wave.loop?'violet':gate?.tone||tone(first.row.status);
    }
    // Older workflows do not give the verdict a batch id. Mark only the
    // recorded launch, never associate a prior decision by attempt number.
    for(const loop of m.loops){
      if(!loop.dispatches.length||events.some(w=>w.loop===loop)||!loop.edges.length)continue;
      const first=loop.dispatches[0];
      const at=events.findIndex(w=>w.items.some(e=>e.row.task===first.task&&e.row.at===first.at));
      if(at<0)continue;
      const nodes=unique(loop.edges.map(e=>e.from));
      events.splice(at,0,{items:[],nodes,name:nodes.map(n=>n.name).join(' + '),loop,at:first.at,
        label:'退回'+loop.title,tone:'violet',marker:true});
    }
    return events;
  }
  function route(m,index=-1) {
    if(index<0)return m.tour;
    const l=m.loops[index];
    if(!l)return [];
    const start=m.tour.findIndex(w=>w.loop===l);
    if(l.dispatches.length){
      // A dispatch log can be missing a seat, truncated, or temporarily
      // unavailable. Preserve that exact launch as an unmetered step. A
      // later attempt of the same task is never evidence for this one.
      const sources=unique(l.edges.map(e=>e.from));
      const waves=start>=0?[m.tour[start]]:sources.length?[{
        items:[],nodes:sources,name:sources.map(n=>n.name).join(' + '),
        loop:l,label:'退回'+l.title,tone:'violet',marker:true
      }]:[];
      const exact=new Map();
      for(const wave of m.tour.slice(start+1))for(const item of wave.items){
        exact.set(item.row.task+'@'+item.row.at,{wave,item});
      }
      let prior=null;
      for(const row of l.dispatches){
        const match=exact.get(row.task+'@'+row.at);
        if(!match){
          const node=dispatchNode(m,row);
          waves.push({items:[],nodes:[node],name:node.name,at:row.at,loop:null,label:'已派发',tone:'blue'});
          prior=null;continue;
        }
        const {wave,item}=match;
        if(prior!==wave)waves.push({...wave,items:[],nodes:[],loop:null,at:item.row.at});
        const w=waves.at(-1);
        w.items.push(item);w.nodes.push(item.n);
        w.name=w.nodes.map(n=>n.name).join(' + ');
        w.label=wave.loop?'再次退回':w.items.length===1&&wave.items.length>1?M.stepState(item.row):wave.label;
        prior=wave;
      }
      return waves;
    }
    // Bounded by the actual resubmission steps, not the revision number.
    // The last decision may itself dispatch a *different* return.
    if(start>=0){
      const waves=[m.tour[start]], ids=l.steps.flat().map(n=>n.id);
      for(const next of m.tour.slice(start+1)){
        if(!ids.length)break;
        const items=next.items.filter(e=>ids.includes(e.n.id));
        if(items.length){
          for(const item of items)ids.splice(ids.indexOf(item.n.id),1);
          const nodes=items.map(e=>e.n);
          waves.push({...next,items,nodes,name:nodes.map(n=>n.name).join(' + '),loop:null,
            label:next.loop?'再次退回':items.length===1&&next.items.length>1?M.stepState(items[0].row):next.label});
        }
        if(next.loop)break;
      }
      if(!ids.length)return waves;
    }
    // Older checkpoints can have a loop history with no measured dispatch.
    const rows=[unique(l.edges.map(e=>e.from)),...l.steps];
    return rows.map((nodes,i)=>({nodes,name:nodes.map(n=>n.name).join(' + '),items:[],loop:i?null:l,
      label:!i?'退回'+l.title:'已记录',tone:i?'blue':'violet'})).filter(w=>w.nodes.length);
  }
  function trace(waves,cursor) {
    const wave=waves[cursor];
    if(!wave)return null;
    const trail=new Set(),links=new Set(),state=new Map(),last=new Map(),groups=new Map();
    let back=null;
    for(let i=0;i<=cursor;i++){
      const w=waves[i];
      if(w.loop)back=w.loop;
      for(const n of w.nodes){
        trail.add(n);
        for(const p of n.before)if(last.has(p)&&last.get(p)<i)links.add(p.id+'>'+n.id);
        last.set(n,i);
        const item=w.items.find(e=>e.n===n);
        const color=w.loop?'violet':item?.gate?.tone||(item?tone(item.row.status):w.tone);
        state.set(n,{tone:color,label:w.loop?'退回':item?.gate?.state||item&&M.stepState(item.row)||w.label,
          metric:item?.metric});
        if(!groups.has(n.group))groups.set(n.group,{measures:[],count:0});
        const g=groups.get(n.group);
        if(item?.metric)g.measures.push(item.metric);
        g.count++;g.tone=color;
      }
    }
    for(const g of groups.values())g.stats=C.collect(g.measures);
    const remaining=new Set(waves.slice(cursor+1).flatMap(w=>w.nodes));
    return {wave,trail,links,state,groups,back,active:new Set(wave.nodes),remaining};
  }

  // Coordinates are persistent within a module. Stages unfold vertically into
  // rank columns. The same focal point is carried across every level of detail.
  function layout(m,phone=false) {
    const n=m.groups.length;
    const minimum=m.groups.map(g=>g.peak>1?g.peak*(n>5?151:170)+44:m.infinity?254:n>5?196:244);
    const total=minimum.reduce((a,b)=>a+b,0);
    const full=Math.max(1512,total+68);
    const width=[phone?480:1512,phone?480:Math.max(1512,258*n+96),full];
    const depth=Math.max(1,...m.groups.map(g=>g.lanes.length));
    const height=[phone?322:334,phone?124+Math.max(n,1)*137:590,Math.max(528,253+depth*91)];
    // Infinity keeps previous stations in place while new work grows. Reading
    // direction alternates so every new row starts directly below the last.
    const columns=phone?1:5;
    const pitch=phone?125:196;
    if(m.infinity){
      width[1]=phone?480:1512;
      height[1]=phone?180+pitch*n:157+pitch*Math.max(2,Math.ceil(n/columns));
    }
    const stageW=(width[1]-96)/Math.max(1,n);
    const left=phone?16:324;
    const count=phone?5:8;
    const ov=(width[0]-left-(phone?16:26))/Math.max(1,Math.min(n,count));
    const weights=minimum.map(w=>w+(full-68-total)/Math.max(n,1));
    let x=34;
    for(const g of m.groups){
      const size=weights[g.i];
      const cy=(depth-g.lanes.length)*.49;
      const small=n>count;
      g.x=[small?left+(g.i+.5)*(width[0]-left-25)/n:left+ov*(g.i+.5),phone?85:48+stageW*(g.i+.5),x+size/2];
      g.y=[phone?184:155,phone?182+137*g.i:265,70];
      g.width=[ov,stageW,size];
      g.radius=[small?Math.min(46,(width[0]-left-25)/n*.36):Math.min(phone?43:76,ov*.43),phone?53:Math.min(114,stageW*.39),30];
      if(m.infinity){
        const row=Math.floor(g.i/columns),slot=row%2?columns-g.i%columns-1:g.i%columns;
        g.x[1]=phone?78:76+(slot+.5)*(width[1]-152)/columns;
        g.y[1]=(phone?205:200)+row*pitch;
        g.width[1]=phone?420:(width[1]-152)/columns;
        g.radius[1]=phone?47:55;
      }
      g.lanes.forEach((row,rank)=>{
        const gap=10, box=size-(n>5?45:52);
        const w=Math.min(252,(box-gap*(row.length-1))/row.length);
        const start=g.x[2]-(w+gap)*(row.length-1)/2;
        row.forEach((task,c)=>{
          task.lane=rank;task.bank=c;
          task.x=task.ox=start+c*(w+gap);
          task.y=task.oy=227+(cy+rank)*91;
          task.w=w;
          task.h=71;
        });
      });
      x+=size;
    }
    m.layout={width,height,phone,depth,count,ov,left,columns,pitch};
    return m;
  }
  const position=(m,l)=>({x:at(m.cx,l),y:at(m.cy,l),w:at(m.layout.width,l),h:at(m.layout.height,l)});
  const bounds=(items,l)=>{
    let left=Infinity,top=Infinity,right=-Infinity,bottom=-Infinity;
    for(const m of items){
      const r=position(m,l);
      left=Math.min(left,r.x-r.w/2);top=Math.min(top,r.y-r.h/2);
      right=Math.max(right,r.x+r.w/2);bottom=Math.max(bottom,r.y+r.h/2);
    }
    return {x:(left+right)/2,y:(top+bottom)/2,w:right-left,h:bottom-top};
  };
  function arrange(modules,phone=false,aspect=1.8){
    const columns=phone&&aspect>1.82&&modules.length===2?2:
      modules.length<4||phone&&modules.length<=7?1:Math.ceil(Math.sqrt(modules.length*aspect*(phone?.62:.23)));
    const gap=phone?22:38;
    for(const m of modules){layout(m,phone);m.cx=[];m.cy=[];}
    for(let i=0;i<3;i++){
      const cols=Array(columns).fill(0),rows=Array(Math.ceil(modules.length/columns)).fill(0);
      modules.forEach((m,j)=>{
        const x=j%columns, y=Math.floor(j/columns);
        cols[x]=Math.max(cols[x],m.layout.width[i]);rows[y]=Math.max(rows[y],m.layout.height[i]);
      });
      function centers(sizes){
        let a=0;
        return sizes.map(s=>{const center=a+s/2;a+=s+(i?phone?420:232:gap);return center;});
      }
      const xs=centers(cols),ys=centers(rows);
      modules.forEach((m,j)=>{
        m.cx[i]=xs[j%columns];m.cy[i]=ys[Math.floor(j/columns)];
      });
    }
    return modules;
  }
  function focusBox(m,g,n) {
    const r=position(m,2);
    if(!g)return r;
    return {x:r.x-r.w/2+(n?.x||g.x[2]),y:r.y-r.h/2+(n?.y||r.h/2),
      w:n?n.w+265:g.width[2]+102,h:n?370:r.h};
  }
  // Per-run presentation coordinates only. Never reorder a workflow,
  // change a dependency or let a note obscure a different task.
  function move(m,n,x,y,snap=true) {
    const gap=10,top=189+n.h/2,base=m.layout.height[2]-n.h/2-24;
    const left=34+n.w/2,right=m.layout.width[2]-left;
    x=clamp(snap?Math.round(x/10)*10:x,left,right);
    y=clamp(snap?Math.round(y/10)*10:y,top,base);
    const other=m.nodes.filter(a=>a!==n);
    const free=(x,y)=>other.every(a=>Math.abs(x-a.x)>=(n.w+a.w)/2+gap-.01||
      Math.abs(y-a.y)>=(n.h+a.h)/2+gap-.01);
    if(free(x,y))return {x,y};
    const candidates=[{x:n.x,y:n.y},{x:n.ox,y:n.oy}];
    for(const a of other){
      const w=(n.w+a.w)/2+gap,h=(n.h+a.h)/2+gap;
      for(const sign of [-1,1]){
        candidates.push({x:a.x+sign*w,y},{x,y:a.y+sign*h},{x:a.x,y:a.y+sign*h});
      }
    }
    const cost=p=>(p.x-x)**2+(p.y-y)**2;
    return candidates.filter(p=>p.x>=left&&p.x<=right&&p.y>=top&&p.y<=base)
      .sort((a,b)=>cost(a)-cost(b)).find(p=>free(p.x,p.y))||{x:n.x,y:n.y};
  }
  function positionNode(n,p){
    n.x=p.x;n.y=p.y;n.moved=Math.hypot(n.x-n.ox,n.y-n.oy)>.01;
  }
  function meter(m,kind){
    if(!['time','tokens'].includes(kind))return null;
    const value=n=>kind==='time'?n.stats.active:n.stats.usage.total;
    const measured=m.nodes.filter(n=>Number.isFinite(value(n)));
    if(!measured.length)return null;
    const top=measured.reduce((a,b)=>value(a)>=value(b)?a:b);
    const max=value(top);
    const partial=kind==='tokens'?m.analysis.m?.usage?.partial||m.analysis.totals.usage.partial:
      m.analysis.m?.timing_incomplete||m.analysis.totals.incomplete;
    const label=n=>kind==='time'?shortTime(value(n)):token(n.stats.usage);
    const values=new Map(measured.map(n=>[n,{value:value(n),ratio:max>0?value(n)/max:0,label:label(n)}]));
    return {kind,top,max,values,partial,label:label(top)};
  }
  function restorePositions(m,coords){
    for(const n of m.nodes)positionNode(n,{x:n.ox,y:n.oy});
    if(!Array.isArray(coords))return;
    for(const p of coords){
      const n=m.lookup.get(p?.id);
      if(n&&Number.isFinite(p.x)&&Number.isFinite(p.y))positionNode(n,move(m,n,p.x,p.y,false));
    }
  }
  // Use orthogonal detours for manually positioned endpoints. Pick the
  // shortest unobstructed lane, preferring the two adjacent stage margins.
  function reroute(m,a,b) {
    const candidates=[],top=181,foot=m.layout.height[2]-19;
    const right=n=>n.x+n.w/2+3,left=n=>n.x-n.w/2-3;
    const up=n=>n.y-n.h/2-3,down=n=>n.y+n.h/2+3;
    const xs=[(a.x+b.x)/2],ys=[(a.y+b.y)/2,top,foot];
    for(const n of [a,b]){
      xs.push(left(n)-10,right(n)+10,n.group.x[2]-n.group.width[2]/2,n.group.x[2]+n.group.width[2]/2);
      ys.push(up(n)-9,down(n)+9);
    }
    for(const x of xs)if(!(x>left(a)&&x<right(a)||x>left(b)&&x<right(b))){
      candidates.push([[x>a.x?right(a):left(a),a.y],[x,a.y],[x,b.y],[x>b.x?right(b):left(b),b.y]]);
    }
    for(const y of ys)if(!(y>up(a)&&y<down(a)||y>up(b)&&y<down(b))){
      candidates.push([[a.x,y>a.y?down(a):up(a)],[a.x,y],[b.x,y],[b.x,y>b.y?down(b):up(b)]]);
    }
    let best=null,lowest=Infinity;
    for(const path of candidates){
      let cost=0;
      for(let i=1;i<path.length;i++){
        const [x,y]=path[i-1],[u,v]=path[i];
        cost+=Math.abs(u-x)+Math.abs(v-y);
        for(const n of m.nodes)if(Math.max(x,u)>left(n)&&Math.min(x,u)<right(n)&&
            Math.max(y,v)>up(n)&&Math.min(y,v)<down(n))cost+=5000;
      }
      if(cost<lowest){best=path;lowest=cost;}
    }
    return best;
  }
  const api={build,graph,headline,route,trace,arrange,layout,position,bounds,focusBox,receipts,
    clamp,mix,smooth,at,unique,shortTime,token,tone,digit,move,positionNode,restorePositions,reroute,meter};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.SpaceModel=api;
})(globalThis);
