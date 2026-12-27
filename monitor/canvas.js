'use strict';

// 坐标均为画布单位。缩放时只变换世界层，节点拖动独立于视口，缩略图也用相同的坐标。
const boardCard = {w:196,h:88};
function boardLayout(nodes,portrait=false) {
  const known = new Set(nodes.map(n=>n.id));
  const columns = [
    '1','2.split','2.units','2.criteria',['2.1','2.2'],'2.3','2.3.judge',['2.4','2.5'],'2.6',
    ['3.1','3.2'],'3.sync',['3.plan.gpt','3.plan.gemini'],'3.plan','3.3','3.4','3.mutants','3.mutation',
    ['3.5.audit','3.5.debug'],'3.5',['3.exit.gpt','3.exit.gemini'],'3.exit','4',
  ].map(group=>[group].flat().filter(id=>known.delete(id))).filter(group=>group.length);
  for (const id of known) columns.push([id]);
  const points=new Map();
  if (portrait) {
    columns.forEach((group,i)=>group.forEach((id,j)=>{
      const left=id==='3.mutants' || id==='3.mutation';
      const x=group.length===2 ? j*236 : left ? 0:118;
      points.set(id,{x,y:i*136,band:i,portrait:true});
    }));
    return points;
  }
  const count=columns.length;
  const rows = count>12 ? [columns.slice(0,6),columns.slice(6,-4),columns.slice(-4)] :
    count>6 ? [columns.slice(0,Math.ceil(count/2)),columns.slice(Math.ceil(count/2))] : [columns];
  const span=(Math.max(...rows.map(row=>row.length))-1)*248;
  let y=0;
  rows.forEach((row,band)=>{
    const fork=row.some(group=>group.length>1);
    row.forEach((group,i)=>{
      const offset=Math.round(i*span/Math.max(1,row.length-1));
      group.forEach((id,j)=>{
        const upper = id==='3.mutants' || id==='3.mutation';
        const dy=group.length===2 ? j*108 : fork && !upper ? 54 : 0;
        points.set(id,{x:band%2 ? span-offset : offset,y:y+dy,band,paired:group.length>1});
      });
    });
    y+=fork ? 248 : 156;
  });
  return points;
}

function boardEdges(view) {
  const deps=workflowParents(view);
  const nodes=new Map(view.nodes.map(n=>[n.id,n]));
  const edges=[];
  function add(source,target) {
    if (nodes.has(source) && nodes.has(target)) edges.push({source,target});
  }
  for (const [child,parents] of Object.entries(deps)) for (const parent of parents) add(parent,child);
  if (deps===legacyParents) {
    add('2.4','3.2');
    add('2.5','3.1');
  }
  if (isCollaborative(view.flow)) {
    const skipped=id=>nodes.get(id)?.status==='SKIPPED';
    if (skipped('3.4')) add('3.3',skipped('3.5.debug') ? '3.5':'3.5.debug');
    else if (skipped('3.5.debug') && (!auditNode(view) || skipped('3.5.audit'))) add('3.4','3.5');
  }
  return edges;
}

function boardBounds(points) {
  const all=[...points], xs=all.map(p=>p.x), ys=all.map(p=>p.y);
  const x=Math.min(...xs), y=Math.min(...ys);
  return {x,y,w:Math.max(...xs)+boardCard.w-x,h:Math.max(...ys)+boardCard.h-y};
}

// 拖动过程中允许穿过其它节点。松手后只调整被拖的节点，保持用户排好的其它位置。
function boardDrop(points,id) {
  const p=points.get(id), others=[...points.values()].filter(q=>q!==p);
  const dx=boardCard.w+16, dy=boardCard.h+16;
  const free=(x,y)=>!others.some(q=>Math.abs(q.x-x)<dx && Math.abs(q.y-y)<dy);
  if (free(p.x,p.y)) return p;
  const xs=new Set([p.x]), ys=new Set([p.y]);
  for (const q of others) {
    xs.add(q.x-dx).add(q.x+dx);
    ys.add(q.y-dy).add(q.y+dy);
  }
  let best=p, distance=Infinity;
  for (const x of xs) for (const y of ys) {
    const d=(x-p.x)**2+(y-p.y)**2;
    if (d<distance && free(x,y)) {
      distance=d;
      best={...p,x,y};
    }
  }
  return best;
}

// 返修从分支外侧进入上下两行之间的走线区，避开同列另一位评审和中间整行。
function boardReturn(a,b,points) {
  const {w,h}=boardCard;
  if (a===b) return 'M'+(a.x+w)+' '+(a.y+23)+' c53 0 53 42 4 42';
  if (a.portrait && !a.moved && !b.moved) {
    const dir=b.x>118 ? 1:-1;
    const x=dir>0 ? 463:-31;
    const start=a.y+h+22, end=b.y+h/2, sign=Math.sign(end-start);
    return 'M'+(a.x+w/2)+' '+(a.y+h)+' v10 q0 12 '+dir*12+' 12 H'+(x-dir*12)+
      ' q'+dir*12+' 0 '+dir*12+' '+sign*12+' V'+(end-sign*12)+
      ' q0 '+sign*12+' '+(-dir*12)+' '+sign*12+' H'+(dir>0 ? b.x+w+5:b.x-5);
  }
  const all=[...points.values()];
  const band=p=>boardBounds(all.filter(q=>q.band===p.band));
  const start=band(a), end=band(b);
  const left=a.x<start.x+start.w/2;
  const ax=left ? a.x:a.x+w, ay=a.y+h*.72;
  const bx=b.x, by=b.y+h*.72;
  const exit=ax+(left ? -24:24), entry=bx-24;
  const above=a.band>=b.band;
  const sy=above ? start.y-26:start.y+start.h+26;
  const ty=a.band===b.band ? sy : above ? end.y+end.h+26:end.y-26;
  const coords=[[ax,ay],[exit,ay],[exit,sy]];
  if (sy!==ty) {
    const range=boardBounds(all);
    const rail=left ? range.x-68:range.x+range.w+68;
    coords.push([rail,sy],[rail,ty]);
  }
  coords.push([entry,ty],[entry,by],[bx-4,by]);
  let d='M'+coords[0];
  for (let i=1;i<coords.length-1;i++) {
    const [x,y]=coords[i];
    const corner=([u,v])=>[x+Math.sign(u-x)*Math.min(10,Math.abs(u-x)/2),
      y+Math.sign(v-y)*Math.min(10,Math.abs(v-y)/2)];
    d+=' L'+corner(coords[i-1])+' Q'+coords[i]+' '+corner(coords[i+1]);
  }
  return d+' L'+coords.at(-1);
}

function boardPath(a,b) {
  const w=boardCard.w/2,h=boardCard.h/2;
  const x=a.x+w,y=a.y+h, u=b.x+w,v=b.y+h;
  const dx=Math.sign(u-x)||1, dy=Math.sign(v-y)||1;
  if (a.portrait && !a.moved && !b.moved) {
    const mid=y+h+24;
    return 'M'+x+' '+(y+h)+' C'+x+' '+(mid+10)+' '+u+' '+(mid-10)+' '+u+' '+(mid+15)+' V'+(v-h-5);
  }
  if (!a.moved && !b.moved && a.band!==b.band && (a.paired || b.paired)) {
    const d=a.band%2 ? -1:1;
    const out=x+d*w, end=u+d*(w+4);
    const rail=out+d*(Math.abs(v-y)>220 ? 47:28);
    return 'M'+out+' '+y+' H'+(rail-d*16)+' Q'+rail+' '+y+' '+rail+' '+(y+16)+
      ' V'+(v-16)+' Q'+rail+' '+v+' '+(rail-d*16)+' '+v+' H'+end;
  }
  if (!a.moved && !b.moved && a.band===b.band && Math.abs(x-u)>550 && y<v) {
    // 变异支路与原始仿真失败后的 Debug 支路并行展示。
    const mid=x+dx*(w+50);
    return 'M'+(x+dx*w)+' '+y+' C'+mid+' '+y+' '+mid+' '+v+' '+(mid+dx*50)+' '+v+' H'+(u-dx*(w+4));
  }
  if (Math.abs(u-x)>=2*w+12 && (Math.abs(u-x)>Math.abs(v-y) || a.band===b.band) || Math.abs(y-v)<h*2) {
    const mid=(x+u)/2;
    return 'M'+(x+dx*w)+' '+y+' C'+mid+' '+y+' '+mid+' '+v+' '+(u-dx*(w+4))+' '+v;
  }
  const mid=(y+v)/2;
  return 'M'+x+' '+(y+dy*h)+' C'+x+' '+mid+' '+u+' '+mid+' '+u+' '+(v-dy*(h+4));
}

function boardZoom(camera, scale, anchor) {
  const factor=scale/camera.k;
  return {x:anchor.x-(anchor.x-camera.x)*factor, y:anchor.y-(anchor.y-camera.y)*factor, k:scale};
}

function boardTrip(loop) {
  return loop ? [[...new Set(loop.edges.map(([id])=>id))],...loop.steps] : [];
}

function createFlowCanvas(onPick,onManual) {
  const board=$('st-board'),world=$('st-world'),svg=$('st-wires'),mini=$('st-mini');
  const cards=new Map(), touches=new Map();
  let points, view, activeId='', lastCenter='', key='', loop, edges=[], paths=[], portrait=false;
  let camera={x:0,y:0,k:1}, autoFit=true, lastSize, gesture, shifted=false, miniView;
  let walkTimer=0, startCamera=null;
  const {w,h}=boardCard;
  world.style.setProperty('--card-w',w+'px');
  world.style.setProperty('--card-h',h+'px');

  function reset(id) {
    stopWalk();
    key='auto-chip.board.v1.'+id;
    lastSize=points=null;
    lastCenter=activeId='';
    autoFit=true;
    for (const card of cards.values()) card.remove();
    cards.clear();
    touches.clear();
    gesture=null;
  }
  function arrange(restore) {
    portrait=board.clientWidth<725 && board.clientHeight>=board.clientWidth*.92;
    board.classList.toggle('st-portrait',portrait);
    mini.width=portrait ? 132:352;
    mini.height=portrait ? 248:192;
    points=boardLayout(view.nodes,portrait);
    if (restore) {
      try {
        const saved=JSON.parse(sessionStorage.getItem(key+portrait) || '{}');
        for (const [id,point] of points) {
          const xy=saved[id];
          if (Array.isArray(xy) && xy.length===2 && xy.every(v=>Number.isFinite(v) && Math.abs(v)<1e7))
            points.set(id,{...point,x:xy[0],y:xy[1],moved:true});
        }
      } catch { /* 无存储权限时仍可拖动和缩放。 */ }
    }
  }
  function save() {
    const saved={};
    for (const [id,p] of points) if (p.moved) saved[id]=[p.x,p.y];
    try { sessionStorage.setItem(key+portrait,JSON.stringify(saved)); } catch { /* 只保留内存中的布局。 */ }
  }
  function place(id) {
    const {x,y}=points.get(id);
    cards.get(id).style.transform='translate('+x+'px,'+y+'px)';
  }
  function renderCard(n,role,trail) {
    let card=cards.get(n.id);
    if (!card) {
      card=el('button','st-card');
      card.dataset.id=n.id;
      card.onclick=e=>{ if (!shifted || !e.detail) onPick(n.id); };
      card.onfocus=()=>{
        if (!card.matches(':focus-visible') || touches.size) return;
        const p=points.get(n.id);
        const x=camera.x+p.x*camera.k,y=camera.y+p.y*camera.k;
        if (x<0 || y<0 || x+w*camera.k>board.clientWidth || y+h*camera.k>board.clientHeight-48)
          center(n.id);
      };
      cards.set(n.id,card);
      world.append(card);
      place(n.id);
    }
    const state=studioState(n,view);
    const count=view.files.filter(f=>f.node===n.id).length;
    const summary=n.progress?.summary || state.label;
    const signature=JSON.stringify([n.title,state,role.id,summary,count,n.attempt]);
    card.classList.toggle('st-trail',trail.has(n.id));
    card.setAttribute('aria-pressed',n.id===activeId);
    if (card.dataset.stamp===signature) return;
    card.dataset.stamp=signature;
    card.title=[n.id,n.title,state.label,summary,'文件 '+count].join(' · ');
    card.setAttribute('aria-label',card.title);
    card.dataset.tone=state.tone;
    card.style.setProperty('--role',role.color);
    const head=el('span','st-card-head');
    const status=el('span','st-chip',state.label);
    head.append(el('small','',n.id.replace(/\.(gpt|gemini)$/,'')),status);
    const name=el('b','',n.title);
    const footer=el('span','st-card-foot');
    footer.append(el('span','',summary));
    if (count) footer.append(icon('file'),String(count));
    card.replaceChildren(studioAvatar(role),head,name,footer);
  }
  function renderWires() {
    const byId=new Map(view.nodes.map(n=>[n.id,n]));
    const entries=edges.concat((loop?.edges || []).map(([source,target])=>({source,target,back:true})));
    const sequence=boardTrip(loop);
    const defs=svgPart('defs','st-defs',{});
    const items=[defs], markers=new Set();
    paths=[];
    for (const {source,target,back} of entries) {
      const a=byId.get(source), b=byId.get(target);
      if (!a || !b) continue;
      const skipped=a.status==='SKIPPED' || b.status==='SKIPPED';
      const trail=sequence.some((g,i)=>i && g.includes(target) && sequence[i-1].includes(source));
      const cls=back ? 'back' : trail ? 'trail' : skipped ? 'skip' : b.status==='RUNNING' ? 'live' :
        activeId && [source,target].includes(activeId) ? 'chosen' : settled(a.status) ? 'linked':'pending';
      if (!markers.has(cls)) {
        markers.add(cls);
        const marker=svgPart('marker',cls,{id:'st-tip-'+cls,viewBox:'0 0 10 10',refX:9,refY:5,
          markerWidth:9,markerHeight:9,markerUnits:'userSpaceOnUse',orient:'auto'});
        marker.append(svgPart('path','st-tip',{d:'M0 0 10 5 0 10 2.5 5Z'}));
        defs.append(marker);
      }
      const path=svgPart('path',cls,{'marker-end':'url(#st-tip-'+cls+')'});
      path.dataset.from=source;
      path.dataset.to=target;
      paths.push({source,target,back,path});
      items.push(path);
    }
    svg.replaceChildren(...items);
    route();
  }
  function route() {
    for (const p of paths) {
      const a=points.get(p.source), b=points.get(p.target);
      p.path.setAttribute('d',p.back ? boardReturn(a,b,points) : boardPath(a,b));
    }
  }

  function drawMini() {
    const ctx=mini.getContext('2d'), width=mini.width/2,height=mini.height/2;
    ctx.setTransform(2,0,0,2,0,0);
    ctx.clearRect(0,0,width,height);
    const bounds=boardBounds(points.values());
    const k=Math.min((width-20)/bounds.w,(height-20)/bounds.h);
    const x=(width-bounds.w*k)/2-bounds.x*k, y=(height-bounds.h*k)/2-bounds.y*k;
    miniView={x,y,k};
    for (const {source,target} of edges) {
      const a=points.get(source), b=points.get(target);
      ctx.strokeStyle='#43516b';
      ctx.beginPath();
      ctx.moveTo(x+(a.x+w/2)*k,y+(a.y+h/2)*k);
      ctx.lineTo(x+(b.x+w/2)*k,y+(b.y+h/2)*k);
      ctx.stroke();
    }
    for (const [id,p] of points) {
      const card=cards.get(id);
      ctx.fillStyle=id===activeId ? '#ffffff' : card.style.getPropertyValue('--role');
      ctx.globalAlpha=id===activeId || card.dataset.tone==='active' ? 1 : .62;
      ctx.fillRect(x+p.x*k,y+p.y*k,Math.max(2,w*k),Math.max(1.5,h*k));
    }
    ctx.globalAlpha=1;
    const box=[x-camera.x*k/camera.k,y-camera.y*k/camera.k,
      board.clientWidth*k/camera.k,board.clientHeight*k/camera.k];
    ctx.strokeStyle='#63d9ff';
    ctx.fillStyle='#50c6fb22';
    ctx.fillRect(...box);
    ctx.strokeRect(...box);
  }
  function paint() {
    const {x,y,k}=camera, grid=24*k*(k<.55 ? 2:1);
    world.style.transform='translate('+x+'px,'+y+'px) scale('+k+')';
    board.style.backgroundPosition=(x%grid)+'px '+(y%grid)+'px, center';
    board.style.backgroundSize=grid+'px '+grid+'px, cover';
    board.classList.toggle('st-distant',k<.745);
    board.classList.toggle('st-tiny',k<.39);
    $('st-scale').textContent=Math.round(k*100)+'%';
    $('st-plus').disabled=k>=2.5;
    $('st-minus').disabled=k<=.12;
    drawMini();
  }
  function pan(x,y,k,bottom=34) {
    const cx=board.clientWidth/2,cy=(board.clientHeight-bottom)/2;
    camera={x:cx-x*k,y:cy-y*k,k};
    paint();
  }
  function fit(initial=false) {
    if (!points || !board.clientWidth) return;
    const box=boardBounds(points.values());
    // Keep the fitted graph above the navigation controls, including the delivery card.
    const bottom=board.clientHeight-Math.min(mini.offsetTop,$('st-zoom').offsetTop);
    const k=Math.min((board.clientWidth-36)/(box.w+(loop ? 144:96)),
      (board.clientHeight-bottom-36)/(box.h+(loop ? 20:0)),1.32);
    autoFit=true;
    if (initial && portrait) {
      const scale=Math.min(1,(board.clientWidth-28)/box.w);
      const focus=view.status==='COMPLETE' ? null : points.get(studioFocus(view).id);
      autoFit=false;
      camera={x:(board.clientWidth-box.w*scale)/2-box.x*scale,
        y:Math.min(18-box.y*scale,board.clientHeight*.4-((focus?.y || 0)+h/2)*scale),k:scale};
      return paint();
    }
    if (initial && k<.56) {
      // 小屏先给出可读的局部，仍可随时退到全图。
      return center(studioFocus(view).id);
    }
    pan(box.x+box.w/2,box.y+box.h/2,Math.max(.01,k),bottom);
  }
  function center(id) {
    const p=points.get(id);
    if (!p) return;
    autoFit=false;
    const k=portrait ? Math.max(Math.min(1,(board.clientWidth-28)/432),camera.k) : Math.max(.97,camera.k);
    const x=portrait && !p.moved && k*432<board.clientWidth ? 216 : p.x+w/2;
    pan(x,p.y+h/2,k);
  }
  function manual() { stopWalk(false); autoFit=false; lastCenter=''; onManual(); }
  function zoom(k,anchor={x:board.clientWidth/2,y:board.clientHeight/2}) {
    if (!points) return;
    manual();
    camera=boardZoom(camera,Math.max(.12,Math.min(2.5,k)),anchor);
    paint();
  }
  $('st-scale').onclick=()=>zoom(1);
  $('st-plus').onclick=()=>zoom(camera.k*1.22);
  $('st-minus').onclick=()=>zoom(camera.k/1.22);
  $('st-fit').onclick=()=>{manual(); fit();};
  $('st-arrange').onclick=()=>{
    if (!points) return;
    manual();
    arrange(false);
    save();
    for (const id of cards.keys()) place(id);
    route();
    fit();
  };
  function locateMini(e) {
    if (!miniView) return;
    const r=mini.getBoundingClientRect(),{x,y,k}=miniView;
    manual();
    pan(((e.clientX-r.left)/r.width*mini.width/2-x)/k,
      ((e.clientY-r.top)/r.height*mini.height/2-y)/k,camera.k);
  }
  mini.onpointerdown=e=>{ mini.setPointerCapture(e.pointerId); locateMini(e); };
  mini.onpointermove=e=>{ if (mini.hasPointerCapture(e.pointerId)) locateMini(e); };

  function local(e) {
    const r=board.getBoundingClientRect();
    return {x:e.clientX-r.left,y:e.clientY-r.top};
  }
  function finishDrag(cancel=false) {
    if (!shifted || !gesture?.id) return;
    const id=gesture.id;
    points.set(id,cancel ? gesture.point:boardDrop(points,id));
    cards.get(id).classList.remove('st-dragging');
    place(id);
    route();
    drawMini();
    save();
  }
  const middle=(a,b)=>({x:(a.x+b.x)/2,y:(a.y+b.y)/2});
  const distance=(a,b)=>Math.max(1,Math.hypot(a.x-b.x,a.y-b.y));
  board.addEventListener('wheel',e=>{
    if (!points || e.target.closest('#st-zoom, #st-mini')) return;
    e.preventDefault();
    const dy=e.deltaY*(e.deltaMode===1 ? 16:1);
    zoom(camera.k*Math.exp(-Math.max(-.45,Math.min(.45,dy*(e.ctrlKey ? .009:.0017)))),local(e));
  },{passive:false});
  board.addEventListener('pointerdown',e=>{
    if (!points || e.button>1 || e.target.closest('#st-zoom, #st-mini') || touches.size>=2) return;
    const card=e.target.closest('.st-card');
    const start=local(e);
    touches.set(e.pointerId,start);
    (card || board).setPointerCapture(e.pointerId);
    if (touches.size===2) {
      finishDrag();
      const pair=[...touches.values()];
      gesture={start:middle(...pair),camera,span:distance(...pair)};
      shifted=true;
      board.classList.add('st-moving');
      manual();
    } else {
      const id=!e.button && card?.dataset.id;
      shifted=false;
      gesture={start,camera,id,point:points.get(id)};
    }
  });
  board.addEventListener('pointermove',e=>{
    if (!touches.has(e.pointerId) || !gesture) return;
    const p=local(e);
    touches.set(e.pointerId,p);
    const g=gesture, pair=[...touches.values()];
    const end=g.span ? middle(...pair) : p;
    const dx=end.x-g.start.x, dy=end.y-g.start.y;
    if (!shifted && Math.hypot(dx,dy)<4) return;
    if (!shifted) {
      manual();
      board.classList.add('st-moving');
      if (g.id) cards.get(g.id).classList.add('st-dragging');
    }
    shifted=true;
    if (g.id) {
      const step=e.altKey ? 1:8;
      const snap=n=>Math.round(n/step)*step;
      points.set(g.id,{...g.point,moved:true,x:snap(g.point.x+dx/camera.k),y:snap(g.point.y+dy/camera.k)});
      place(g.id);
      route();
      drawMini();
    } else {
      const k=g.span ? Math.max(.12,Math.min(2.5,g.camera.k*distance(...pair)/g.span)) : g.camera.k;
      camera=boardZoom(g.camera,k,g.start);
      camera.x+=dx;
      camera.y+=dy;
      paint();
    }
  });
  function endGesture(e) {
    if (!touches.delete(e.pointerId)) return;
    finishDrag(e.type==='pointercancel');
    if (touches.size) gesture={start:[...touches.values()][0],camera};
    else {
      gesture=null;
      board.classList.remove('st-moving');
    }
  }
  for (const name of ['pointerup','pointercancel','lostpointercapture']) board.addEventListener(name,endGesture);
  board.addEventListener('keydown',e=>{
    if (!points || e.ctrlKey || e.metaKey || e.altKey) return;
    const movement={ArrowUp:[0,1],ArrowDown:[0,-1],ArrowLeft:[1,0],ArrowRight:[-1,0]}[e.key];
    if (movement) {
      manual();
      camera.x+=movement[0]*64;
      camera.y+=movement[1]*64;
      paint();
    } else if (['+','='].includes(e.key)) zoom(camera.k*1.22);
    else if (e.key==='-') zoom(camera.k/1.22);
    else if (e.key==='0') $('st-fit').click();
    else return;
    e.preventDefault();
  });

  function resize() {
    const width=board.clientWidth,height=board.clientHeight;
    if (!width || !height || !points) return;
    const prev=lastSize;
    if (prev && (width!==prev.width || height!==prev.height)) stopWalk();
    lastSize={width,height};
    if (portrait!==(width<725 && height>=width*.92)) {
      arrange(true);
      for (const id of cards.keys()) place(id);
      route();
      return fit(true);
    }
    if (autoFit) fit(!prev);
    else if (prev) {
      camera.x+=(width-prev.width)/2;
      // A late review banner must not clip a portrait view anchored at the first node.
      if (!portrait || Math.abs(camera.y+boardBounds(points.values()).y*camera.k-18)>1)
        camera.y+=(height-prev.height)/2;
      paint();
    }
  }
  new ResizeObserver(resize).observe(board);

  function show(snapshot,roles,round,id,focus) {
    view=snapshot;
    const first=!points;
    if (first) arrange(true);
    const changedLoop=JSON.stringify(loop)!==JSON.stringify(round);
    if (changedLoop || view.visits) stopWalk();
    loop=round;
    $('st-walk').hidden=!loop || !!view.visits;
    activeId=id;
    const trail=new Set(loop ? [...loop.edges.flat(),...loop.steps.flat()] : []);
    world.classList.toggle('st-tracing',!!loop);
    for (const n of view.nodes) renderCard(n,studioOwner(roles,n.id),trail);
    edges=boardEdges(view);
    renderWires();
    if (first || lastSize?.width!==board.clientWidth || lastSize?.height!==board.clientHeight) resize();
    else if (changedLoop && autoFit) fit();
    if (focus && id && lastCenter!==id) center(id);
    lastCenter=focus ? id:'';
    drawMini();
  }
  function transfer(items) {
    for (const {source,target,back} of items) {
      const a=points.get(source), b=points.get(target);
      if (!a || !b) continue;
      packet(svg,back ? boardReturn(a,b,points) : boardPath(a,b),870).classList.add('st-glint');
    }
  }
  // 路径回放始终保留当前状态和文件。视口不足时临时定位，退出后返回原位置。
  function stopWalk(restore=true) {
    if (!startCamera) return;
    clearTimeout(walkTimer);
    world.classList.remove('st-walking');
    for (const card of cards.values()) card.classList.remove('st-visit');
    svg.querySelectorAll('.st-walk-glint').forEach(p=>p.remove());
    $('st-help').hidden=false;
    $('st-walk-step').hidden=true;
    $('st-walk').replaceChildren(icon('play'),el('span','','回放'));
    $('st-walk').setAttribute('aria-label','回放返修路径');
    if (restore) {
      camera=startCamera;
      paint();
    }
    startCamera=null;
  }
  $('st-walk').onclick=()=>{
    if (startCamera) return stopWalk();
    const trip=boardTrip(loop);
    if (!trip.length) return;
    onManual();
    startCamera={...camera};
    $('st-walk').replaceChildren(icon('stop'),el('span','','停止'));
    $('st-walk').setAttribute('aria-label','停止路径回放');
    world.classList.add('st-walking');
    $('st-help').hidden=true;
    $('st-walk-step').hidden=false;
    function visit(i) {
      if (i>=trip.length || document.hidden || $('preview').open) return stopWalk();
      const group=trip[i].filter(id=>points.has(id));
      if (!group.length) return stopWalk();
      for (const [id,card] of cards) card.classList.toggle('st-visit',group.includes(id));
      const rect=boardBounds(group.map(id=>points.get(id)));
      if (rect.x*camera.k+camera.x<0 || (rect.x+rect.w)*camera.k+camera.x>board.clientWidth ||
          rect.y*camera.k+camera.y<0 || (rect.y+rect.h)*camera.k+camera.y>board.clientHeight-48) {
        const k=Math.min(camera.k,(board.clientWidth-28)/rect.w,(board.clientHeight-85)/rect.h);
        pan(rect.x+rect.w/2,rect.y+rect.h/2,k);
      }
      const names=group.map(id=>view.nodes.find(n=>n.id===id).title);
      $('st-walk-step').textContent=(i+1)+' / '+trip.length+'　'+names.join(' · ');
      const ms=i ? 1050:1400;
      if (trip[i+1] && !reduced.matches) {
        for (const item of paths) {
          if (!!item.back===(i===0) && group.includes(item.source) && trip[i+1].includes(item.target)) {
            packet(svg,item.path.getAttribute('d'),ms).classList.add('st-glint','st-walk-glint');
          }
        }
      }
      walkTimer=setTimeout(()=>visit(i+1),ms);
    }
    visit(0);
  };
  return {show,reset,transfer,stopWalk};
}
