'use strict';

// 世界坐标只与登记清单、任务结构和屏幕比例有关。运行进度、告警、筛选不会挪动节点。
const atlasColors=['#57dfc5','#ab9aff','#69b9ff','#ffb773','#ee91c6','#b0d885'];
const atlasInk={active:'#57d9ff',bad:'#ff8397',wait:'#ffc47d',done:'#60deb5',off:'#8ca1bf'};
const atlasNames={'1':'输入检查','2.split':'模块拆分','2.units':'子模块协作','2.criteria':'必测场景',
  '2.1':'设计方案','2.2':'验证方案','2.3.request':'验证提需','2.3.offer':'设计回应','2.3.confirm':'验证确认',
  '2.3.judge':'接口独立判断','2.4':'设计裁决','2.5':'验证裁决','2.6':'一致性终检',
  '3.1':'RTL 设计','3.2':'TB 验证','3.sync':'双方就绪','3.3':'构建自检','3.4':'仿真回归',
  '3.plan.gpt':'GPT 方案评审','3.plan.gemini':'Gemini 方案评审','3.plan':'方案裁决',
  '3.mutants':'变异方案','3.mutation':'变异测试','3.5.debug':'失败归因','3.5.audit':'功能点审查',
  '3.5.check':'验证归因','3.5':'结果裁决','3.exit.gpt':'GPT 出口校验','3.exit.gemini':'Gemini 出口校验',
  '3.exit':'出口裁决','4':'验收交付'};

function stageTitle(node) {
  if (!node.unit && node.parentFlow?.flow==='hierarchical' && ['3.1','3.2','3.5.audit'].includes(node.task)) return node.name;
  return Object.hasOwn(atlasNames,node.task) ? atlasNames[node.task]:node.name || node.task;
}

const atlasPct=obj=>obj.total ? Math.floor(100*obj.done/obj.total)+'%':'—';
const atlasFlowState=flow=>flow.problem || (flow.alert ? '节点需关注':flow.status==='COMPLETE' ?
  flow.verdict==='PASS' ? '验收通过':'已结束':labels[flow.status] || atlasStatus[flow.status] || flow.status);
const atlasNodeState=a=>a.status==='RUNNING' && a.activity ? phases[a.activity] || a.label:a.label;
const atlasRect=(x,y,w,h)=>({x,y,w,h});
const atlasContains=(r,p)=>r.x<=p.x && p.x<=r.x+r.w && r.y<=p.y && p.y<=r.y+r.h;
const atlasCenter=r=>({x:r.x+r.w/2,y:r.y+r.h/2});
const atlasClamp=(x,low,high)=>Math.min(high,Math.max(low,x));
const atlasKey=(unit,id)=>(unit || '-')+'/'+id;

function atlasIndex(plan) {
  const projects=[],groups=new Map(),byPath=new Map();
  for (const flow of plan.flows) {
    const label=flow.project || '';
    if (!groups.has(label)) groups.set(label,[]);
    groups.get(label).push(flow);
  }
  for (const [label,flows] of groups) {
    for (let start=0;start<flows.length;start+=25) {
      const n=projects.length, ref='P'+String(n+1).padStart(2,'0');
      const name=label ? label+(flows.length>25 ? ' · '+(1+start/25):'') :
        groups.size===1 && flows.length<=25 ? '全部工作流':'工作区 '+String(1+start/25).padStart(2,'0');
      const area={kind:'project',ref,name,color:atlasColors[n%atlasColors.length],index:n,flows:flows.slice(start,start+25),
        path:'#atlas/area/'+encodeURIComponent(label || '-')+'/'+(1+start/25),done:0,total:0,busy:0,alerts:0,count:0};
      projects.push(area);
      byPath.set(area.path,area);
      for (const flow of area.flows) {
        flow.area=area;
        flow.kind='flow';
        flow.path='#atlas/'+[flow.key,flow.run || '-',flow.epoch || 0].map(encodeURIComponent).join('/');
        byPath.set(flow.path,flow);
        const tools=(flow.gates || []).map(g=>({...g,name:g.role==='eda' ? 'EDA 工具':'调度器',
          actor:g.role,tone:atlasTone(g.status),label:atlasStatus[g.status] || g.status}));
        const tasks=[...flow.agents,...tools];
        const units=new Map([['',0]]);
        for (const a of tasks) if (a.unit && !units.has(a.unit)) units.set(a.unit,units.size);
        tasks.sort((a,b)=>(units.get(a.unit || '') || 0)-(units.get(b.unit || '') || 0) || (a.order ?? 0)-(b.order ?? 0));
        const registry=new Map();
        flow.tasks=tasks;
        flow.byTask=registry;
        flow.done=flow.done ?? tasks.filter(a=>['DONE','REUSED'].includes(a.status)).length;
        flow.total=flow.total ?? tasks.filter(a=>a.status!=='SKIPPED').length;
        area.done+=flow.done;
        area.total+=flow.total;
        area.count+=flow.agents.length;
        area.busy+=flow.busy;
        area.alerts+=Number(flow.alert);
        flow.tone=flow.alert ? 'bad':flow.status==='COMPLETE' ? 'done':flow.status==='PAUSED' ? 'wait':
          flow.busy || flow.status==='RUNNING' ? 'active':'off';
        for (const a of tasks) {
          a.kind=a.tag ? 'agent':'gate';
          a.parentFlow=flow;
          a.path=flow.path+'/'+[a.unit || '-',a.id,a.revision || 0,a.child_run || '-'].map(encodeURIComponent).join('/');
          a.title=stageTitle(a);
          a.up=[];
          a.down=[];
          registry.set(atlasKey(a.unit,a.id),a);
          byPath.set(a.path,a);
        }
        for (const a of tasks) {
          for (const id of new Set(a.deps || [])) {
            const dep=registry.get(atlasKey(a.unit,id));
            if (dep && dep!==a) { a.up.push(dep); dep.down.push(a); }
          }
        }
        flow.focus=tasks.find(a=>a.tone==='bad') || tasks.find(a=>a.tone==='active') ||
          tasks.find(a=>a.status==='READY') || tasks.find(a=>a.tone==='wait') ||
          [...tasks].reverse().find(a=>a.tone==='done') || tasks[0];
        const phases=new Map();
        for (const node of tasks) {
          const key=atlasKey(node.unit,node.step || node.id);
          if (!phases.has(key)) phases.set(key,[]);
          phases.get(key).push(node);
        }
        flow.phases=[...phases.values()].map(nodes=>nodes.find(a=>a.tone==='bad') || nodes.find(a=>a.tone==='active') ||
          nodes.find(a=>a.tone==='wait') || nodes.find(a=>a.tone==='off') || nodes[0]);
      }
    }
  }
  return {...plan,projects,byPath};
}

function atlasGrid(count,aspect) {
  let best={cost:Infinity};
  // 组框等宽，优先利用画面面积，避免变成一条极长的横排。
  for (let cols=1;cols<=count;cols++) {
    const rows=Math.ceil(count/cols);
    const cost=Math.abs(Math.log(cols/rows/aspect))+.82*(cols*rows-count)/count;
    if (cost<best.cost) best={cols,rows,cost};
  }
  return best;
}

function atlasPlaceNodes(flow) {
  const box=flow.rect, nodes=flow.tasks;
  if (!nodes.length) return;
  // 对短流程保留实际并行关系。长序列、子模块和宽扇出改用等宽折行，
  // 仅依据 deps 表画连接，不把视觉相邻误作依赖。
  const depths=new Map(),layers=[];
  let dag=true;
  for (const a of nodes) {
    if (a.up.some(b=>!depths.has(b))) { dag=false; break; }
    const d=a.up.reduce((n,b)=>Math.max(n,depths.get(b)+1),0);
    depths.set(a,d);
    (layers[d] ??= []).push(a);
  }
  const parallel=dag && layers.length>=2 && layers.length<=6 && layers.every(l=>l.length<=3) &&
    layers.length*Math.max(...layers.map(l=>l.length))<=nodes.length*1.8;
  const grid=atlasGrid(nodes.length,1.32);
  const cols=parallel ? layers.length:grid.cols;
  const rows=parallel ? Math.max(...layers.map(l=>l.length)):grid.rows;
  const dx=(box.w-20)/cols,dy=(box.h-70)/rows;
  const w=Math.min(205,dx*.88),h=Math.min(115,dy*.84,w*.77);
  function place(a,col,row) {
    a.rect=atlasRect(box.x+10+(col+.5)*dx-w/2,box.y+60+(row+.5)*dy-h/2,w,h);
  }
  if (parallel) layers.forEach((l,i)=>l.forEach((a,r)=>place(a,i,r+(rows-l.length)/2)));
  else nodes.forEach((a,i)=>place(a,i%cols,Math.floor(i/cols)));
  flow.parallel=parallel;
}

function atlasLayout(index,aspect=1.58) {
  const projects=index.projects, n=projects.length;
  if (!n) return atlasRect(0,0,1,1);
  const count=Math.max(...projects.map(p=>p.flows.length));
  const outer=atlasGrid(n,aspect/1.58);
  const inner=atlasGrid(count,aspect*outer.rows/outer.cols/1.58);
  const cols=inner.cols, head=Math.max(60,cols*52), gap=Math.max(40,cols*17);
  const pad=cols===1 ? 20:51;
  const w=cols*596-36+2*pad,h=inner.rows*336-34+head+pad;
  projects.forEach((p,i)=>{
    const x=i%outer.cols*(w+gap),y=Math.floor(i/outer.cols)*(h+gap);
    p.rect=atlasRect(x,y,w,h);
    p.head=head;
    p.flows.forEach((flow,j)=>{
      flow.rect=atlasRect(x+pad+j%cols*596,y+head+Math.floor(j/cols)*336,560,302);
      atlasPlaceNodes(flow);
    });
  });
  return atlasRect(0,0,outer.cols*(w+gap)-gap,outer.rows*(h+gap)-gap);
}

function atlasFit(rect,width,height,pad=16) {
  const k=Math.max(.0001,Math.min((width-2*pad)/rect.w,(height-2*pad)/rect.h));
  return {x:(width-rect.w*k)/2-rect.x*k,y:(height-rect.h*k)/2-rect.y*k,k};
}

function atlasHit(index,point,k,allowed) {
  for (const p of index.projects) {
    if (!atlasContains(p.rect,point)) continue;
    for (const f of p.flows) {
      if (!atlasContains(f.rect,point)) continue;
      if (allowed && !allowed.has(f.key)) return;
      if (f.rect.w*k>=310) for (const a of f.tasks) if (atlasContains(a.rect,point)) return a;
      return f;
    }
    return p;
  }
}

// 固定屏幕字号，缩放只改变信息粒度。只绘制可见工作流与节点，头像按职责缓存。
function atlasPainter(ctx) {
  const widths=new Map();
  const fonts='-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif';
  const mono='"SFMono-Regular",Menlo,Consolas,monospace';
  function box(x,y,w,h,r,fill,line,size=1) {
    if (!(w>0 && h>0)) return;
    ctx.beginPath();
    ctx.roundRect(x,y,w,h,Math.min(r,w/2,h/2));
    if (fill) { ctx.fillStyle=fill; ctx.fill(); }
    if (line) { ctx.strokeStyle=line; ctx.lineWidth=size; ctx.stroke(); }
  }
  function dot(x,y,r,color) {
    ctx.fillStyle=color;
    ctx.beginPath(); ctx.arc(x,y,r,0,Math.PI*2); ctx.fill();
  }
  function measure(s) {
    const key=ctx.font+'|'+s;
    if (widths.size>8000) widths.clear();
    if (!widths.has(key)) widths.set(key,ctx.measureText(s).width);
    return widths.get(key);
  }
  function text(value,x,y,size,color,max,weight=500,align='left',code=false) {
    if (!value || max<5) return;
    ctx.font=weight+' '+size+'px '+(code ? mono:fonts);
    let t=String(value);
    if (measure(t)>max) {
      let l=0,r=t.length;
      while (l<r) {
        const m=(l+r+1)>>1;
        if (measure(t.slice(0,m)+'…')<=max) l=m;
        else r=m-1;
      }
      if (!l) return;
      t=t.slice(0,l)+'…';
    }
    ctx.textAlign=align;
    ctx.textBaseline='middle';
    ctx.fillStyle=color;
    ctx.fillText(t,Math.round(x),Math.round(y));
  }
  function progress(x,y,w,h,f,color) {
    box(x,y,w,h,h/2,'#8198bf2e');
    if (f.total && f.done) box(x,y,w*Math.min(1,f.done/f.total),h,h/2,color);
    if (f.alert && !f.done) dot(x+h/2,y+h/2,h/2,atlasInk.bad);
  }
  function chip(x,y,s,color,n) {
    const z=s/24;
    ctx.save(); ctx.translate(x,y); ctx.scale(z,z);
    box(0,0,24,24,6,color+'19',color+'44');
    ctx.beginPath();
    const seg=(x1,y1,x2,y2)=>{ ctx.moveTo(x1,y1); ctx.lineTo(x2,y2); };
    if (n%4===0) {
      ctx.rect(7,7,10,10); ctx.rect(10,10,4,4);
      for (const i of [9,12,15]) { seg(i,5,i,7);seg(i,17,i,19);seg(5,i,7,i);seg(17,i,19,i); }
    } else if (n%4===1) {
      ctx.moveTo(4,9);ctx.lineTo(12,5);ctx.lineTo(20,9);ctx.lineTo(12,13);ctx.closePath();
      for (const y of [12,15]) {ctx.moveTo(4,y); ctx.lineTo(12,y+4);ctx.lineTo(20,y);}
    } else if (n%4===2) {
      ctx.rect(5,5,5,5);ctx.rect(14,14,5,5);
      seg(10,7.5,16,7.5);seg(16,7,16,12);seg(14,16.5,8,16.5);seg(8,17,8,12);
    } else {
      ctx.moveTo(4,13);ctx.lineTo(8,13);ctx.lineTo(11,6);ctx.lineTo(14,18);ctx.lineTo(17,11);ctx.lineTo(20,11);
    }
    ctx.lineJoin='round';ctx.lineCap='round';ctx.strokeStyle=color;ctx.lineWidth=1.35;ctx.stroke();
    ctx.restore();
  }
  function avatar(a,x,y,size) {
    const col=a.color || '#94c4ff';
    box(x,y,size,size,5,col+'18',col+'55');
    const glyph={design:'</>',verification:'TB',debug:'D',auditor:'✓',mutants:'M',input_check:'IN',criteria:'◎',
      gemini:'G',gpt:'G',planner:'P'};
    text(glyph[a.actor] || 'A',x+size/2,y+size/2,Math.min(13,Math.floor(size*.44)),col,size-1,650,'center',true);
  }
  let w,h,k,cam,selection,hover,allowed,pins;
  const screen=r=>atlasRect(r.x*k+cam.x,r.y*k+cam.y,r.w*k,r.h*k);
  const visible=r=>r.x<w && r.y<h && r.x+r.w>0 && r.y+r.h>0;
  function group(p) {
    const r=screen(p.rect);
    if (!visible(r)) return;
    const {x,y,w:width,h:height}=r,hh=k*p.head,c=p.color;
    const focus=selection===p || hover===p;
    box(x,y,width,height,Math.min(15,width*.045),'#0e1726',c+(focus ? 'ad':'52'),focus ? 1.6:1);
    box(x+1,y+1,width-2,height-2,Math.min(14,width*.04),c+'08');
    if (hh>=16 && y+hh>=0 && y<h) {
      const size=atlasClamp(Math.round(hh*.59),13,30), center=y+hh*.51;
      const pad=atlasClamp(Math.round(hh*.3),6,20);
      const fs=atlasClamp(Math.round(hh*.36),10,16);
      chip(x+pad,center-size/2,size,c,p.index);
      const start=pad+size+(hh>=32 ? 9:5);
      const suffix=width>=420 ? p.flows.length+' 条流   ·   '+p.count+' 节点':p.flows.length+' 条流';
      const mark=width>320 && hh>24 ? 52:0;
      const info=width>235 ? (width>=420 ? 132:52):0;
      text(p.name,x+start,center,fs,'#f0f6ff',width-start-info-mark-pad-6,650);
      if (info) text(suffix,x+width-pad-mark,center,Math.min(12,fs-1),'#9fb3ce',info,500,'right');
      if (mark) text(atlasPct(p),x+width-pad,center,Math.min(15,fs+1),c,mark,650,'right',true);
    }
    for (const f of p.flows) {
      const rect=screen(f.rect);
      if (!visible(rect)) continue;
      const fade=allowed && !allowed.has(f.key);
      if (fade) ctx.globalAlpha=.18;
      tile(f,rect,c);
      if (fade) ctx.globalAlpha=1;
    }
  }
  function tile(f,r,c) {
    const {x,y,w:width,h:height}=r;
    const focus=selection===f || selection?.parentFlow===f, hot=hover===f;
    const pin=pins.has(f.path);
    const accent=f.alert ? atlasInk.bad:f.tone==='wait' ? atlasInk.wait:f.tone==='off' ? atlasInk.off:c;
    const foreground=f.alert ? '#ffc1cd':f.tone==='wait' ? '#ffe1b9':'#e8f1ff';
    const outline=focus ? '#aeecff':hot ? '#84d8ff':pin ? '#ffd594':accent+(f.alert ? '82':'35');
    const fill=f.alert ? '#301e2e':f.tone==='wait' ? '#2a2627':hot ? '#293e54':'#172436';
    const radius=atlasClamp(width*.078,2,13);
    box(x,y,width,height,radius,fill,outline,focus || hot || pin ? 1.65:1);
    if (width<61) {
      const margin=width*.12, bar=atlasClamp(height*.22,1,4.5);
      progress(x+margin,y+height*.57,width-2*margin,bar,f,accent);
      box(x+margin,y+height*.22,Math.min(width*.45,7),Math.min(height*.17,4),1,accent);
      if (f.alert) dot(x+width-margin-1,y+height*.28,Math.min(2,height*.14),accent);
      return;
    }
    if (width<127) {
      const pad=atlasClamp(Math.round(width*.09),4,10),fs=width<75 ? 9:width<91 ? 10:11;
      const mid=y+height*.355;
      const pct=atlasPct(f);
      text(f.ref,x+pad,mid,fs,foreground,width*.48,550,'left',true);
      text(pct,x+width-pad,mid,fs+1,f.alert ? accent:'#e1edff',width*.47,600,'right');
      progress(x+pad,y+height*.66,width-pad*2,atlasClamp(width*.05,3,5),f,accent);
      if (pin) dot(x+width-2,y+2,3,'#ffcd7a');
      return;
    }
    const pad=atlasClamp(Math.round(width*.061),9,19);
    if (width<310) {
      const fs=width>=191 ? 14:12, num=width>=200 ? 16:13;
      const head=y+Math.min(23,height*.23);
      const pct=atlasPct(f), big=width>=182;
      const title=big ? f.ref+'  '+f.name:f.ref;
      dot(x+pad+3,head,3,atlasInk[f.tone]);
      text(title,x+pad+13,head,fs,foreground,width-pad*2-60,620);
      text(pct,x+width-pad,head,num,accent,56,600,'right',true);
      const sub=f.problem || (f.focus ? f.focus.title+' · '+atlasNodeState(f.focus):atlasFlowState(f));
      const line=big ? head+24:head+19;
      text(big ? sub:f.name,x+pad,line,big ? 12:11,f.alert ? '#fdb2bf':'#adbed9',width-2*pad);
      if (width>=242) {
        const tally=f.done+' / '+f.total+' 任务   ·   '+f.busy+' 个执行中';
        text(tally,x+pad,line+22,12,'#b6c5dc',width-2*pad);
      }
      const barY=y+height-Math.min(20,height*.22);
      progress(x+pad,barY,width-2*pad,5,f,accent);
      if (width>=186 && f.phases.length) {
        const pitch=(width-2*pad)/f.phases.length;
        if (pitch>=2.5) f.phases.forEach((a,i)=>box(x+pad+pitch*i,barY-14,pitch*.76,6,2,atlasInk[a.tone]+(a.tone==='off' ? '72':'d9')));
      }
      return;
    }
    const top=60*k, center=y+Math.min(top*.43,30),fs=atlasClamp(Math.round(11*k),13,19);
    dot(x+pad+5,center,4,atlasInk[f.tone]);
    const right=width>=650 ? 290:width<420 ? 124:185;
    text(f.ref+'  /  '+f.name,x+pad+18,center,fs,foreground,width-pad*2-right-20,650);
    const status=(width>=650 ? atlasFlowState(f)+'    ':'')+f.done+' / '+f.total+' 任务    '+atlasPct(f);
    text(status,x+width-pad,center,Math.min(15,fs-1),accent,right,600,'right');
    if (top>80) text(f.run+(f.run ? '     ':'')+f.agents.length+' 个 Agent 节点  ·  '+f.busy+' 执行中',x+pad,center+25,12,'#9eb1cf',width-2*pad);
    progress(x+pad,y+Math.min(72,top*.83),width-2*pad,3,f,accent);
    if (!f.tasks.length) {
      text(atlasFlowState(f),x+width/2,y+height*.55,15,'#a3b4c9',width-2*pad,500,'center');
      return;
    }
    const pointed=hover?.parentFlow===f ? hover:selection?.parentFlow===f ? selection:null;
    if (pointed || f.tasks.length<=32) for (const a of f.tasks) {
      for (const b of a.up) {
        const hit=pointed===a || pointed===b;
        if (hit || f.parallel || !pointed && a.rect.y===b.rect.y && a.rect.x-b.rect.x<a.rect.w*1.6) edge(b,a,hit);
      }
    }
    for (const a of f.tasks) {
      const nr=screen(a.rect);
      if (visible(nr)) node(a,nr,pointed);
    }
  }
  function edge(b,a,hit) {
    const s=screen(b.rect),e=screen(a.rect);
    const horizontal=Math.abs(e.y-s.y)<s.h*.76 || e.x>s.x && a.parentFlow.parallel;
    const d=horizontal ? Math.sign(e.x-s.x):Math.sign(e.y-s.y);
    const x=s.x+s.w*(horizontal ? .5+d*.5:.5), y=s.y+s.h*(horizontal ? .5:.5+d*.5);
    const u=e.x+e.w*(horizontal ? .5-d*.5:.5), v=e.y+e.h*(horizontal ? .5:.5-d*.5);
    ctx.strokeStyle=hit ? '#92e5ff':'#536b8b';
    ctx.lineWidth=hit ? 2:1.3;
    ctx.beginPath();ctx.moveTo(x,y);
    if (horizontal) ctx.bezierCurveTo((x+u)/2,y,(x+u)/2,v,u,v);
    else ctx.bezierCurveTo(x,(y+v)/2,u,(y+v)/2,u,v);
    ctx.stroke();
    if (hit) dot(u,v,3,'#aff0ff');
  }
  function node(a,r,pointed) {
    const {x,y,w:width,h:height}=r;
    const focus=selection===a,hot=hover===a;
    const neighbor=pointed && (pointed.up.includes(a) || pointed.down.includes(a));
    const tint=atlasInk[a.tone],tool=a.kind==='gate';
    const outline=hot || focus ? '#cdf3ff':neighbor ? '#84d8ff':tint+(a.tone==='off' ? '51':'a5');
    if (width<38 || height<22) {
      box(x,y,width,height,3,tint+(a.tone==='off' ? '42':'cc'),focus || hot ? '#fff':null);
      return;
    }
    const fill=focus ? '#20445d':a.tone==='bad' ? '#3e2332':a.tone==='active' ? '#133347':tool ? '#101929':'#101c2d';
    box(x,y,width,height,atlasClamp(width*.08,4,11),fill,outline,hot || focus ? 2:1);
    const pad=atlasClamp(Math.floor(width*.075),5,13);
    if (width<85 || height<43) {
      if (!tool && height>32 && width>53) avatar(a,x+4,y+height/2-10,20);
      text(a.tag || a.task,x+width/2+(!tool && height>32 && width>53 ? 9:0),y+height/2,10,tint,width-5,600,'center',true);
      return;
    }
    const big=width>=134 && height>=76,extra=width>=170 && height>=104;
    const size=extra ? 36:big ? 28:height>=58 && width>=108 ? 20:0;
    const cap=height>=60 ? y+Math.min(24,height*.29):y+height*.32;
    const status=atlasNodeState(a), font=extra ? 16:big ? 14:12;
    if (size) {
      if (tool) chip(x+pad,cap-size/2,size-1,'#96afce',a.role==='eda' ? 3:2);
      else avatar(a,x+pad,cap-size/2,size);
    }
    const offset=size ? size+6:0;
    text(a.title,x+pad+offset,cap,font,'#e4effe',width-2*pad-offset,630);
    const statusY=height>=82 ? cap+Math.min(32,height*.29):y+height*.72;
    dot(x+pad+3,statusY,3,tint);
    text(status,x+pad+12,statusY,big ? 12:11,tint,width-2*pad-11,550);
    if (height>=82) {
      const hint=a.tag ? a.tag+' · '+a.task:a.name+' · '+a.task;
      text(hint,x+pad,y+Math.min(height-15,90),11,'#9baec9',width-2*pad,500);
    }
    if (height>=132) text((a.unit ? a.unit+'  ·  ':'')+'第 '+a.attempt+' 次尝试',x+pad,y+115,12,'#b8c9df',width-2*pad);
  }
  function paint(index,camera,width,height,state) {
    w=width; h=height; k=camera.k; cam=camera;
    ({selection,hover,allowed,pins}=state);
    ctx.clearRect(0,0,w,h);
    const pitch=22*2**(Math.log2(k)-Math.floor(Math.log2(k)));
    ctx.fillStyle='#34456380';
    for (let x=cam.x%pitch;x<w;x+=pitch) for (let y=cam.y%pitch;y<h;y+=pitch) {
      ctx.fillRect(Math.round(x),Math.round(y),1.4,1.4);
    }
    for (const p of index.projects) group(p);
  }
  return paint;
}

function createPanorama(pick,viewport) {
  const board=$('at-map'),ctx=board.getContext('2d'),mini=$('at-mini'),pen=mini.getContext('2d');
  const tip=$('at-tip'),home=$('at-home'),paint=atlasPainter(ctx);
  const pointers=new Map();
  let index,world,base,cam,w=0,h=0,active=false,overall=true,frame=0,tween,miniCam;
  let shape='',lastHover='',selected,hover,allowed,pins=new Set(),drag;
  const local=(e,node=board)=>{const r=node.getBoundingClientRect(); return {x:e.clientX-r.left,y:e.clientY-r.top};};
  const inverse=(p,c=cam)=>({x:(p.x-c.x)/c.k,y:(p.y-c.y)/c.k});
  const hit=p=>atlasHit(index,inverse(p),cam.k,allowed);
  const limit=k=>atlasClamp(k,base.k*.4,Math.max(4,base.k*64,320/Math.min(...index.flows.map(f=>f.tasks[0]?.rect.w || 300))));
  function hideTip() {
    tip.hidden=true;
    hover=null;lastHover='';
    board.style.cursor='grab';
  }
  function miniMap() {
    const on=cam.k>base.k*1.12 && w>505 && h>330;
    mini.hidden=!on;
    if (!on) return;
    const mw=mini.width,mh=mini.height;
    miniCam=atlasFit(world,mw,mh,10);
    const {x,y,k}=miniCam;
    pen.clearRect(0,0,mw,mh);
    for (const area of index.projects) {
      const r=area.rect;
      pen.fillStyle=area.color+'25';
      pen.fillRect(x+k*r.x,y+k*r.y,k*r.w,k*r.h);
      for (const f of area.flows) {
        const a=f.rect;
        pen.fillStyle=allowed && !allowed.has(f.key) ? '#242e42':f.alert ? atlasInk.bad:area.color+'99';
        pen.fillRect(x+k*a.x,y+k*a.y,k*a.w,k*a.h);
      }
    }
    pen.strokeStyle='#f0f8ff';pen.lineWidth=2.5;
    const dx=x-cam.x*k/cam.k,dy=y-cam.y*k/cam.k,sw=Math.max(4,w*k/cam.k),sh=Math.max(4,h*k/cam.k);
    pen.fillStyle='#d6f4ff35';pen.fillRect(dx,dy,sw,sh);pen.strokeRect(dx,dy,sw,sh);
  }
  function render(time) {
    frame=0;
    if (!active || !index || !cam || !w || !h || document.hidden) return;
    if (tween) {
      const t=atlasClamp((time-tween.start)/330,0,1);
      const ease=1-(1-t)**3;
      for (const key of ['x','y','k']) cam[key]=tween.a[key]+(tween.b[key]-tween.a[key])*ease;
      if (t<1) queue(); else tween=null;
    }
    paint(index,cam,w,h,{selection:selected,hover,allowed,pins});
    miniMap();
    const scale=Math.round(100*cam.k/base.k)+'%';
    if ($('at-scale').textContent!==scale) $('at-scale').textContent=scale;
    const empty=cam.x>w || cam.y>h || cam.x+world.w*cam.k<0 || cam.y+world.h*cam.k<0;
    home.hidden=!empty;
    const point=inverse({x:w/2,y:h/2});
    const center=atlasHit(index,point,cam.k);
    const flow=center?.parentFlow || (center?.kind==='flow' ? center:null);
    viewport(cam.k*560>=310 ? flow || center : cam.k>base.k*1.2 ? flow?.area || center:null,cam.k*560);
  }
  function queue() {
    if (active && !frame) frame=requestAnimationFrame(render);
  }
  function go(target,animated=true) {
    hideTip();
    tween=null;
    if (animated && cam && !reduced.matches && !document.hidden) {
      tween={a:{...cam},b:{...target},start:performance.now()};
    } else cam={...target};
    queue();
  }
  function focus(item,animated=true) {
    if (!base) return;
    overall=!item;
    if (!item) return go(base,animated);
    const flow=item.parentFlow;
    const box=flow?.rect || item.rect;
    const pad=w<550 ? 9:19;
    let next=atlasFit(box,w,h,pad);
    if (flow) {
      const {x,y}=atlasCenter(item.rect);
      const k=limit(Math.max(next.k,Math.min(182,w*.46)/item.rect.w,94/item.rect.h));
      if (k>next.k*1.04) next={x:w/2-k*x,y:h/2-k*y,k};
    } else if (item.kind==='flow' && box.w*next.k<310 && w>=310) {
      next=atlasFit(box,w,h,4);
    }
    go(next,animated);
  }
  function resize(force=false) {
    if (!active || !index) return;
    const width=board.clientWidth,height=board.clientHeight;
    if (width<10 || height<10) return;
    const dpr=Math.min(2.5,devicePixelRatio || 1);
    if (!force && width===w && height===h && board.width===Math.round(w*dpr)) return;
    const oldW=w,oldH=h;
    w=width;h=height;
    if (board.width!==Math.round(w*dpr) || board.height!==Math.round(h*dpr)) {
      board.width=Math.round(w*dpr);board.height=Math.round(h*dpr);
    }
    ctx.setTransform(dpr,0,0,dpr,0,0);
    world=atlasLayout(index,w/h);
    base=atlasFit(world,w,h,Math.min(19,w*.024,h*.04));
    if (force || overall || !cam || tween || Math.abs(oldW/oldH-w/h)>.22) focus(overall ? null:selected,false);
    else {cam.x+=(w-oldW)*.5;cam.y+=(h-oldH)*.5;queue();}
  }
  const observer=new ResizeObserver(()=>resize());
  observer.observe(board);
  function set(next,item,filter,watch) {
    active=true;
    selected=item;
    pins=watch;
    allowed=filter;
    const signature=JSON.stringify(next.projects.map(p=>[p.path,p.flows.map(f=>f.key)]));
    const fresh=signature!==shape;
    shape=signature;
    if (index!==next) {
      index=next;
      if (hover) {
        hover=next.byPath.get(hover.path);
        if (!hover) hideTip();
        else if (lastHover) tooltip(lastHover);
      }
      if (w && h && !fresh) world=atlasLayout(index,w/h);
    }
    if (fresh) overall=!item;
    resize(fresh);
    queue();
  }
  function zoom(factor,point={x:w/2,y:h/2}) {
    if (!cam) return;
    overall=false;
    go(boardZoom(cam,limit(cam.k*factor),point),false);
  }
  function tooltip(p) {
    if (!hover) return;
    lastHover=p;
    const a=hover,flow=a.parentFlow;
    const head=flow ? [a.tag || a.task,a.title,atlasNodeState(a)] : a.kind==='flow' ? [a.ref,a.name,atlasPct(a)]:[a.name,atlasPct(a)];
    const note=flow ? [flow.ref,a.unit,a.task,'第 '+a.attempt+' 次'] : a.kind==='flow' ?
      [atlasFlowState(a),a.done+' / '+a.total+' 任务',a.agents.length+' 节点'] :
      [a.flows.length+' 条流',a.busy+' 个执行中',a.alerts+' 条需关注'];
    tip.replaceChildren(el('b','',head.filter(Boolean).join(' · ')),el('span','',note.filter(Boolean).join('   /   ')));
    tip.hidden=false;
    moveTip(p);
  }
  function moveTip(p) {
    tip.style.left=Math.max(5,Math.min(p.x+14,w-tip.offsetWidth-6))+'px';
    tip.style.top=Math.max(4,p.y+tip.offsetHeight+22>h ? p.y-tip.offsetHeight-12:p.y+15)+'px';
  }
  function basis() {
    const [a,b]=[...pointers.values()];
    if (!a || !cam) return;
    drag={start:b ? {x:(a.x+b.x)/2,y:(a.y+b.y)/2}:a,cam:{...cam},moved:drag?.moved || !!b,
      span:b ? Math.max(2,Math.hypot(a.x-b.x,a.y-b.y)):0};
  }
  board.onpointerdown=e=>{
    if (!cam || e.button!==0 && e.button!==1) return;
    tween=null;
    board.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId,local(e));
    hideTip();
    basis();
    board.style.cursor='grabbing';
  };
  board.onpointermove=e=>{
    if (!active || !cam) return;
    const p=local(e);
    if (pointers.has(e.pointerId) && drag) {
      pointers.set(e.pointerId,p);
      const [a,b]=[...pointers.values()];
      const cur=b ? {x:(a.x+b.x)/2,y:(a.y+b.y)/2}:a;
      const dx=cur.x-drag.start.x,dy=cur.y-drag.start.y;
      if (!drag.moved && Math.hypot(dx,dy)<4) return;
      drag.moved=true;
      overall=false;
      const k=b ? limit(drag.cam.k*Math.hypot(b.x-a.x,b.y-a.y)/drag.span):drag.cam.k;
      cam=boardZoom(drag.cam,k,drag.start);
      cam.x+=dx;cam.y+=dy;
      queue();
      return;
    }
    if (e.pointerType==='touch' || tween) return;
    const over=hit(p);
    if (hover!==over) {
      hover=over;
      if (hover) { board.style.cursor='pointer'; tooltip(p); }
      else hideTip();
      queue();
    } else if (hover) { lastHover=p; moveTip(p); }
  };
  function release(e) {
    if (!pointers.delete(e.pointerId)) return;
    const click=e.type==='pointerup' && e.button===0 && drag && !drag.moved && !pointers.size;
    if (pointers.size) { basis(); return; }
    drag=null;
    board.style.cursor='grab';
    if (click) pick(hit(local(e)) || null);
    queue();
  }
  board.onlostpointercapture=board.onpointerup=board.onpointercancel=release;
  board.onpointerleave=()=>{if (!drag) {hideTip();queue();}};
  board.addEventListener('wheel',e=>{
    e.preventDefault();
    const delta=e.deltaY*(e.deltaMode===1 ? 16:e.deltaMode===2 ? h:1);
    zoom(Math.exp(-atlasClamp(delta*(e.ctrlKey ? .011:.0025),-.7,.7)),local(e));
  },{passive:false});
  board.onkeydown=e=>{
    if (!cam || e.altKey || e.ctrlKey || e.metaKey) return;
    const pan={ArrowLeft:[70,0],ArrowRight:[-70,0],ArrowUp:[0,70],ArrowDown:[0,-70]};
    if (Object.hasOwn(pan,e.key)) {
      e.preventDefault();tween=null;overall=false;
      const [x,y]=pan[e.key];cam.x+=x;cam.y+=y;hideTip();queue();
    }
    if (e.key==='Enter') pick(hit({x:w/2,y:h/2}));
  };
  function seek(e) {
    if (!miniCam || !cam) return;
    const p=local(e,mini);
    const at=inverse({x:p.x*mini.width/mini.clientWidth,y:p.y*mini.height/mini.clientHeight},miniCam);
    overall=false;
    go({x:w/2-at.x*cam.k,y:h/2-at.y*cam.k,k:cam.k},false);
  }
  mini.onpointerdown=e=>{mini.setPointerCapture(e.pointerId);seek(e);};
  mini.onpointermove=e=>{if (mini.hasPointerCapture(e.pointerId)) seek(e);};
  $('at-fit').onclick=$('at-scale').onclick=home.onclick=()=>pick(null);
  $('at-in').onclick=()=>zoom(1.4);
  $('at-out').onclick=()=>zoom(1/1.4);
  document.addEventListener('visibilitychange',()=>{if (!document.hidden) queue();});
  function hide() {
    active=false;
    pointers.clear();drag=null;tween=null;
    cancelAnimationFrame(frame);frame=0;
    hideTip();
  }
  return {set,focus,zoom,hide};
}
