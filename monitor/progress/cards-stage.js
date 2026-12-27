/* A bounded carousel. Card faces and connections are rasterized only when
 * their data changes. A swipe moves composited layers, not the whole graph. */
window.CardStage=function CardStage(ui,host,actions,signal){
  'use strict';
  const {el,wrap,txt,button,icon,reduced}=ui;
  const {clamp,smooth,digit,shortTime}=window.SpaceModel;
  const canvas=()=>el('canvas');
  const art=window.SpaceArt(canvas(),canvas());
  const deck=el('div','cr-stack');
  const light=el('canvas','cr-light');
  light.setAttribute('aria-hidden','true');
  host.append(deck,light);
  const ctx=light.getContext('2d');
  const views=new Map();
  const on=(node,type,fn,options={})=>node.addEventListener(type,fn,{...options,signal});
  const svgNS='http://www.w3.org/2000/svg';
  let book,at=0,position=0,flight,drag,blink,active=-1,shown=-1,stopped=false;
  let width=0,height=0,w=0,h=0,unit=0,phone=false,short=false,dirty=true,phaseTime=0;
  let wheel=0,wheelAt=0,locked=0,ignoreClick=0,previousTone;
  const tone=(node,t)=>{node.dataset.color=t;};
  function gem(mark,t){
    const node=el('canvas','cr-crystal');
    node.width=node.height=244;
    node.setAttribute('aria-hidden','true');
    node.getContext('2d').drawImage(art.sprite(mark,t),0,0,node.width,node.height);
    return node;
  }
  const paintTone=t=>t==='grey'?'blue':t;
  function station(e) {
    const name=txt(e.n.name,'cr-name');
    const sub=txt('','cr-sub');
    const lamp=el('i','cr-lamp');
    const symbol=wrap('span','cr-symbol',lamp,gem(e.icon,paintTone(e.tone)));
    const job={e,sub,symbol};
    const node=button('cr-job',null,()=>actions.job(job.e),symbol,wrap('span','cr-copy',name,sub));
    node.dataset.event=e.id;
    node.title=e.n.name+' · '+e.n.actor+(e.attempt?' · 尝试 '+e.attempt:'');
    job.node=node;
    return job;
  }
  function circuit(card) {
    const panel=el('div','cr-circuit');
    const band=el('div','cr-band');
    const groups=card.steps.map(b=>{
      const items=b.items.map(station);
      const fork=items.length>1;
      const cluster=wrap('div','cr-set',...items.map(t=>t.node));
      const host=wrap('div','cr-stop'+(fork?' fork':''),cluster);
      if(fork){
        host.append(txt(items.length+' 项并行','cr-parallel'));
      }
      band.append(host);
      return {b,host,items,fork};
    });
    const lines=document.createElementNS(svgNS,'svg');
    lines.setAttribute('class','cr-paths');
    lines.setAttribute('aria-hidden','true');
    band.prepend(lines);
    panel.append(band);
    return {panel,band,lines,groups,edges:[],offset:0};
  }
  // Slots beyond the viewport stay in order. Follow the current job inside
  // a wide phase before moving on to another card.
  function prepare(v){
    const {groups,band,panel,lines,edges}=v.diagram;
    const available=panel.clientWidth, high=panel.clientHeight;
    if(!available||!high)return;
    const small=available<480||high<156;
    const sizes=groups.map(g=>{
      if(!g.fork)return small?105:133;
      const columns=Math.min(Math.ceil(g.items.length/3),Math.max(1,Math.floor(available/113)));
      g.rows=Math.ceil(g.items.length/columns);
      g.host.style.setProperty('--rows',g.rows);
      return Math.min(available,(small?155:190)*columns+18);
    });
    const total=sizes.reduce((a,b)=>a+b,0);
    const full=Math.max(available,total);
    const extra=full-total;
    const central=Math.min(extra/groups.length,small?35:118);
    band.style.width=full+'px';
    const pad=Math.max(0,(extra-central*groups.length)/2);
    let x=pad;
    const radius=Math.min(small?42:62,high*.258,Math.min(...sizes.map(x=>x+central))*.42);
    const middle=high/2-(high<115?8:small?17:20);
    for(const [i,g] of groups.entries()){
      const span=sizes[i]+central;
      g.x=x+span/2;g.span=span;g.left=x;g.right=x+span;g.center=middle;
      g.host.style.left=x+'px';g.host.style.width=span+'px';
      g.host.style.setProperty('--radius',radius+'px');
      g.host.style.setProperty('--mid',middle+'px');
      g.branch=Math.min(span-18,sizes[i]+24);
      g.host.style.setProperty('--branch',g.branch+'px');
      if(g.fork){
        const rows=g.rows;
        const slot=g.branch/Math.ceil(g.items.length/rows);
        const gem=Math.min(67,(slot-12)*.35,(high*.78/rows-1)*.89);
        g.host.style.setProperty('--gem',gem+'px');
        g.host.classList.toggle('cr-compact',slot<143||high*.78/rows<39);
        g.items.forEach(({node},j)=>node.classList.toggle('cr-top',j%rows===0));
      }
      x+=span;
    }
    lines.setAttribute('viewBox','0 0 '+full+' '+high);
    lines.replaceChildren();edges.length=0;
    function wire(source,dest,x1,y1,x2,y2){
      const mid=(x1+x2)/2;
      const p=document.createElementNS(svgNS,'path');
      p.setAttribute('d','M'+x1+' '+y1+' C'+mid+' '+y1+' '+mid+' '+y2+' '+x2+' '+y2);
      lines.append(p);
      edges.push({p,source,dest,x1,y1,x2,y2});
    }
    function anchor(g,direction){
      const d=g.fork?g.branch/2:radius*.72;
      return g.x+direction*d;
    }
    for(let i=1;i<groups.length;i++){
      const u=groups[i-1],g=groups[i];
      const x1=anchor(u,1),x2=anchor(g,-1);
      const y1=u.fork?high*.54:middle,y2=g.fork?high*.54:middle;
      wire(u,g,x1,y1,x2,y2);
    }
    v.diagram.room=available;
    v.diagram.limit=full-available;
    v.diagram.top=panel.offsetTop;
    v.diagram.height=high;
  }
  function focusBand(v,part,instant){
    const d=v.diagram;
    const g=d.groups[part]||d.groups[0];
    const offset=clamp(g.x-d.room/2,0,d.limit);
    if(instant||reduced())d.band.style.transition='none';
    else d.band.style.removeProperty('transition');
    d.band.style.transform='translate3d('+(-offset)+'px,0,0)';
    d.panel.classList.toggle('has-left',offset>1);
    d.panel.classList.toggle('has-right',d.limit-offset>1);
    d.offset=offset;
    for(const {p,dest,source} of d.edges){
      const past=dest.b.part<=part;
      const t=source.b.tone==='red'||source.b.tone==='violet'?source.b.tone:dest.b.tone;
      p.setAttribute('stroke',past?art.fg(t):'#85a8d5');
      p.setAttribute('opacity',past?'.76':'.23');
      p.setAttribute('stroke-dasharray',past?'none':'4 6');
    }
  }
  function make(i){
    const c=book.cards[i];
    const index=digit(i+1);
    const shell=el('article','cr-card');
    shell.dataset.card=i;
    const shine=el('div','cr-shine');
    const flare=el('div','cr-flare');
    const glass=wrap('div','cr-glass',el('i','cr-grain'),el('i','cr-rim'),flare);
    const subtitle=wrap('div','cr-caption',txt('第 '+c.round+' 轮'),el('i'),
      txt(c.prior?'旧基线':c.enter?c.enter.title+'返修':c.items.length+' 项任务'));
    const headline=el('h2','cr-title'+(c.name.length>9?' cr-wide':''),c.name);
    headline.title=c.name;
    const number=wrap('div','cr-index',txt(index),txt('/ '+digit(book.cards.length)));
    const details=button('cr-card-name','阶段详情 · '+c.name,()=>actions.overview(book.cards[i]),subtitle,headline);
    const header=wrap('div','cr-card-top',details,number);
    const diagram=circuit(c);
    const result=el('span','cr-result');
    const summary=el('span','cr-summary');
    const footer=button('cr-receipt','查看本步详情',()=>actions.details(),
      wrap('span','cr-verdict',el('i'),result),summary,
      wrap('span','cr-enter',txt('本步详情'),icon('go')));
    const face=wrap('div','cr-face',header,diagram.panel,footer);
    const hint=txt('','cr-hint');
    const plate=wrap('span','cr-cover-emblem',gem(c.group.icon,c.tone));
    const cover=button('cr-cover',null,()=>actions.card(c.i),
      hint,plate,txt(c.short,'truncate cr-cover-name'),txt('第 '+c.round+' 轮  ·  '+c.items.length+' 项任务','cr-cover-info'));
    tone(cover,c.tone);
    shell.append(glass,face,cover,shine);
    deck.append(shell);
    const v={i,c,shell,face,cover,shine,flare,hint,details,headline,footer,result,summary,diagram,rendered:''};
    views.set(i,v);
    return v;
  }
  function tune(v,center=false,force=false){
    const current=v.i===at;
    const c=v.c;
    const step=current?book.beats[active]:v.i<at?c.steps.at(-1):c.steps[0];
    const part=step.part;
    const id=[Math.sign(v.i-at),Math.abs(v.i-at)===1,part,w,h].join('/');
    if(!force&&id===v.rendered)return;
    v.rendered=id;
    const t=current?paintTone(step.tone):c.tone;
    tone(v.shell,t);
    const caption=v.i<at?'上一张':'下一张';
    v.hint.textContent=caption+'  /  '+digit(v.i+1);
    v.cover.setAttribute('aria-label',caption+' · '+c.name+' · 第 '+c.round+' 轮');
    v.cover.disabled=current;
    v.cover.tabIndex=Math.abs(v.i-at)===1?0:-1;
    v.shell.setAttribute('aria-hidden',String(Math.abs(v.i-at)>1));
    v.face.inert=!current;
    v.face.setAttribute('aria-hidden',String(!current));
    const result=actions.context(step);
    v.result.textContent=result.label;
    v.summary.textContent=result.text;
    v.summary.title=result.text;
    v.footer.setAttribute('aria-label','查看本步详情 · '+result.label+' · '+result.text);
    for(const b of v.diagram.groups){
      const selected=b.b.part===part;
      const upcoming=b.b.part>part;
      b.host.classList.toggle('cr-now',selected);
      b.host.classList.toggle('cr-next',upcoming);
      tone(b.host,paintTone(b.b.tone));
      for(const job of b.items){
        const {node,e}=job;
        const status=upcoming?'后续步骤':e.label;
        const longTime=shortTime(e.duration);
        job.sub.textContent=upcoming?'':e.tone==='blue'||e.tone==='red'||e.tone==='violet'||e.tone==='amber'||longTime==='—'?status:longTime;
        node.setAttribute('aria-label',e.n.name+' · '+status+(e.attempt?' · 尝试 '+e.attempt:''));
        if(selected)node.setAttribute('aria-current','step');
        else node.removeAttribute('aria-current');
        tone(node,paintTone(e.tone));
      }
    }
    focusBand(v,part,force||!center);
  }
  function refresh(force=false){
    const around=Math.round(position);
    const keep=new Set();
    for(const n of [around,at])for(let i=Math.max(0,n-2);i<=Math.min(book.cards.length-1,n+2);i++)keep.add(i);
    for(const [i,v] of views)if(!keep.has(i)){
      v.shell.remove();views.delete(i);
    }
    const fresh=[];
    for(const i of keep)if(!views.has(i))fresh.push(make(i));
    for(const v of views.values()){
      if(force||fresh.includes(v))prepare(v);
      tune(v,v.i===at,force||fresh.includes(v));
    }
    shown=around;
    dirty=true;
  }
  function clearViews(){
    for(const v of views.values())v.shell.remove();
    views.clear();shown=-1;
  }
  function resize(){
    if(stopped)return;
    const W=host.clientWidth,H=host.clientHeight;
    if(!W||!H||(width===W&&height===H))return;
    width=W;height=H;
    const ratio=Math.min(2,devicePixelRatio||1);
    light.width=Math.round(W*ratio);light.height=Math.round(H*ratio);
    ctx.setTransform(ratio,0,0,ratio,0,0);
    phone=W<660;
    short=H<316;
    const max=phone?W-Math.min(68,W*.13):W<990?W*.74:Math.min(W*.60,948);
    w=Math.round(Math.min(max,Math.max(W*.47,H*2.09)));
    if(phone)w=Math.round(max);
    h=Math.floor(Math.min(H-(short?12:phone?24:44),phone?448:Math.min(515,Math.max(330,w*.52))));
    h=Math.max(116,h);
    unit=w*(phone?.975:.94);
    const cover=Math.max(76,Math.min(285,(W-w)*.55));
    for(const [name,value] of Object.entries({w,h,cover}))host.style.setProperty('--'+name,value+'px');
    host.classList.toggle('cr-short',h<327);
    host.classList.toggle('cr-tiny',h<224);
    host.classList.toggle('cr-phone',phone);
    if(book&&book.cards.length){refresh(true);place();}
    actions.wake();
  }
  // Lateral travel, a short lift and a settling rotation share a single
  // time base. The same transform works for pointer drags and autoplay.
  function place(){
    if(Math.round(position)!==shown)refresh();
    const k=flight?clamp((performance.now()-flight.start)/flight.ms):0;
    const kick=flight?Math.sin(Math.PI*k)*flight.direction:0;
    for(const [i,v] of views){
      const d=i-position,sign=d<0?-1:1,a=Math.abs(d);
      const u=Math.min(1,a),far=clamp(a-1);
      const x=sign*(unit*u+(w*(phone?.10:.085))*far);
      const fall=height*(phone?.021:.027)*u+far*9;
      const twist=sign*u*(phone?3.8:4.5)+sign*far*2.1;
      const sweep=Math.sin(u*Math.PI);
      const lift=kick*sweep*(sign<0?-.07:.028)*h;
      const rz=twist+kick*sweep*(sign<0?-4:1.9);
      const ry=-sign*u*(phone?10:17)-kick*sweep*9;
      const scale=1-(phone?.066:.12)*smooth(u)-far*.082;
      const z=Math.round(100-32*a+(i===at?2:0));
      v.shell.style.zIndex=z;
      v.shell.style.opacity=a>2.04?'0':String(1-.20*smooth(u)-.56*far);
      v.shell.style.transform='translate3d('+x.toFixed(2)+'px,'+(fall+lift).toFixed(2)+'px,0) perspective(1370px) rotateZ('+rz.toFixed(2)+'deg) rotateY('+ry.toFixed(2)+'deg) scale('+scale.toFixed(5)+')';
      v.shell.classList.toggle('cr-side',i!==at);
      v.shell.classList.toggle('cr-before',sign<0);
      v.face.style.opacity=String(1-smooth((u-.47)/.20));
      v.cover.style.opacity=String(smooth((u-.585)/.225));
      v.shine.style.opacity=String(Math.abs(kick)*sweep);
      v.shine.style.transform='translate3d('+(d*84-34)+'%,0,0) skewX(-22deg)';
      v.flare.style.opacity=String(.59+.32*Math.abs(kick)-.31*u);
    }
    dirty=false;
  }
  function show(data,cursor,{instant=false,swap=false}={}){
    if(!width)resize();
    const previous=active;
    const old=book?.beats[active];
    const before=at;
    if(book!==data){
      book=data;
      if(swap){clearViews();}
      else{
        for(const [i,v] of views){
          const c=book.cards[i];
          if(!c||v.c.id!==c.id||c.name!==v.c.name||c.items.length!==v.c.items.length||
             c.round!==v.c.round||c.prior!==v.c.prior||c.enter?.title!==v.c.enter?.title||
             c.tone!==v.c.tone||c.steps.length!==v.c.steps.length||
             c.steps.some((w,j)=>w.items.length!==v.c.steps[j].items.length)||
             c.items.some((e,j)=>e.id!==v.c.items[j].id||e.tone!==v.c.items[j].tone||
               e.label!==v.c.items[j].label||e.n.name!==v.c.items[j].n.name||e.icon!==v.c.items[j].icon)){
            v.shell.remove();views.delete(i);
          }else{
            v.c=c;
            v.shell.querySelector('.cr-index span:last-child').textContent='/ '+digit(book.cards.length);
            for(const [j,g] of v.diagram.groups.entries()){
              g.b=c.steps[j];
              for(const [k,q] of g.items.entries())q.e=g.b.items[k];
            }
            v.rendered='';
          }
        }
      }
    }
    if(!book.beats.length){clearViews();active=-1;flight=null;return;}
    active=cursor;at=book.beats[cursor].card;
    host.dataset.position=at;
    previousTone=old?.tone||'blue';
    if(previous!==active||swap||old?.tone!==book.beats[active].tone)phaseTime=performance.now();
    const snap=instant||reduced()||swap||!Number.isFinite(position)||Math.abs(position-at)>8||Math.abs(position-at)<.0001;
    if(snap){
      position=at;flight=null;
    }else if(before!==at||!flight){
      const distance=at-position;
      flight={start:performance.now(),from:position,direction:Math.sign(distance),
              ms:Math.min(1150,550+Math.abs(distance)*102)/Math.min(1.48,Math.sqrt(actions.rate()))};
    }
    refresh();
    if(at!==before||swap)phaseTime=performance.now()+(flight?.ms||0);
    if(!flight)place();
    actions.wake();
  }
  function motion(time){
    if(flight){
      const f=flight;
      const t=clamp((time-f.start)/f.ms);
      const k=Math.abs(f.from-at)>1.3?smooth(t):1-Math.pow(1-t,3.5)*Math.cos(4.28*t);
      position=f.from+(at-f.from)*k;
      if(t>=1||reduced()){flight=null;position=at;}
      dirty=true;
    }
    if(dirty)place();
  }
  const glow=(x,y,r,col,alpha)=>{
    const g=ctx.createRadialGradient(x,y,0,x,y,r);
    g.addColorStop(0,col);g.addColorStop(.26,col+'8a');g.addColorStop(1,col+'00');
    ctx.fillStyle=g;ctx.globalAlpha=alpha;ctx.fillRect(x-r,y-r,2*r,2*r);
  };
  function lighting(time){
    if(blink){ctx.clearRect(0,0,width,height);blink=false;}
    if(!book?.beats.length||reduced()||drag||!width)return;
    if(flight){
      // Trailing particles move only at a recorded card hand-off.
      const k=clamp((time-flight.start)/flight.ms);
      const travel=clamp((position-flight.from)/(at-flight.from));
      const fade=Math.sin(travel*Math.PI)*.7+Math.sin(k*Math.PI)*.3;
      const col=art.fg(previousTone);
      const sign=flight.direction;
      const edge=width/2+sign*unit*(.50-travel);
      const amp=phone?.62:1;
      ctx.save();ctx.globalCompositeOperation='lighter';
      for(let i=0;i<37;i++){
        const seed=(i*31.81917)%1;
        const y=height/2+(seed-.5)*h*.94;
        const x=edge+sign*((i*99.321)%1)*239*amp;
        const length=amp*(13+((i*77.419)%1)*118)*fade;
        const g=ctx.createLinearGradient(x,y,x+sign*length,y);
        g.addColorStop(0,col+'db');g.addColorStop(1,col+'00');
        ctx.globalAlpha=fade*(.10+(i%5)*.055);ctx.fillStyle=g;
        ctx.fillRect(x,y,sign*length,i%5===0?1.35:.9);
        if(i%4===0)glow(x,y,4,col,fade*.57);
      }
      ctx.restore();blink=true;
      return;
    }
    const v=views.get(at),step=book.beats[active];
    const d=v?.diagram;
    if(!d||!d.height)return;
    const age=time-phaseTime;
    if(age<0||age>1000)return;
    const u=d.groups[step.part];
    if(!u)return;
    const x0=(width-d.room)/2-d.offset;
    const y0=(height-h)/2+d.top;
    const col=art.fg(step.tone==='grey'?'blue':step.tone);
    ctx.save();ctx.globalCompositeOperation='lighter';
    ctx.beginPath();ctx.rect((width-d.room)/2,y0,d.room,d.height);ctx.clip();
    // Packets follow the measured hand-off, with a light pulse on arrival.
    const edge=d.edges[step.part-1];
    const t=age/1000;
    const phase=t*1.24;
    if(edge&&phase<1&&d.offset===0){
      // Same cubic as the SVG wire. No layout or path measurement per frame.
      const {x1,y1,x2,y2}=edge;
      const x=x0+x1+(x2-x1)*phase*(1.5-1.5*phase+phase*phase);
      const y=y0+y1+(y2-y1)*phase*phase*(3-2*phase);
      const gain=Math.sin(phase*Math.PI);
      glow(x,y,10,col,gain*.69);
      glow(x,y,3,'#f1ffff',gain);
    }
    const rx=u.x+x0,ry=y0+u.center;
    const amp=clamp(1-t);
    if(!u.fork&&amp>.01){
      for(let j=0;j<24;j++){
        const a=j*2.3999+t*1.5;
        const radius=(14+t*(40+j%5*7))*(phone?.74:1);
        const x=rx+Math.cos(a)*radius, y=ry+Math.sin(a)*radius*.72;
        ctx.globalAlpha=amp*(.18+j%5*.10);ctx.fillStyle=col;
        ctx.fillRect(x,y,1.45,1.45);
      }
    }
    ctx.restore();blink=true;
  }
  function tick(time){
    if(stopped||active<0)return false;
    motion(time);
    lighting(time);
    return !!flight||!!drag?.moving||(!reduced()&&(blink||time-phaseTime<1040));
  }
  function point(e){
    if(e.button!==0||!book?.cards.length||!e.isPrimary)return;
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,t:e.timeStamp,origin:position};
  }
  on(host,'pointerdown',point);
  on(host,'pointerleave',e=>{if(drag?.id===e.pointerId&&!drag.moving)drag=null;});
  on(host,'pointermove',e=>{
    if(!drag||drag.id!==e.pointerId)return;
    const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
    if(!drag.moving){
      if(Math.abs(dx)<7)return;
      if(Math.abs(dy)>Math.abs(dx)*1.35){drag=null;return;}
      drag.moving=true;
      host.setPointerCapture(e.pointerId);actions.pause();flight=null;
      host.classList.add('cr-grabbing');
    }
    const x=drag.origin-dx/unit;
    const end=book.cards.length-1;
    position=x<0?x*.22:x>end?end+(x-end)*.22:x;
    dirty=true;actions.wake();
  });
  function release(e){
    if(!drag||drag.id!==e.pointerId)return;
    // A touch starts with implicit capture on the button under the finger.
    // Transferring it to the stage fires a bubbling loss on that button.
    if(e.type==='lostpointercapture'&&e.target!==host)return;
    const start=drag;
    drag=null;
    if(!start.moving)return;
    if(host.hasPointerCapture(e.pointerId))host.releasePointerCapture(e.pointerId);
    ignoreClick=performance.now()+200;
    host.classList.remove('cr-grabbing');
    const dx=start.x-e.clientX,elapsed=e.timeStamp-start.t;
    const flick=e.type==='pointerup'&&(Math.abs(dx)>Math.min(80,unit*.17)||Math.abs(dx)/Math.max(1,elapsed)>.41);
    const dest=flick?at+Math.sign(dx)*Math.max(1,Math.round(Math.abs(dx)/unit)):at;
    actions.card(clamp(dest,0,book.cards.length-1),true);
  }
  for(const event of ['pointerup','pointercancel','lostpointercapture'])on(host,event,release);
  on(host,'click',e=>{
    if(performance.now()<ignoreClick&&e.detail!==0){e.preventDefault();e.stopPropagation();}
  },{capture:true});
  on(host,'wheel',e=>{
    if(e.ctrlKey||e.metaKey||!book?.cards.length)return;
    e.preventDefault();
    const t=performance.now();
    const dx=Math.abs(e.deltaX)>Math.abs(e.deltaY)?e.deltaX:e.deltaY;
    if(t-wheelAt>175||wheel*dx<0)wheel=0;
    wheelAt=t;
    if(t<locked)return;
    wheel+=dx*(e.deltaMode===1?15:1);
    if(Math.abs(wheel)<42)return;
    actions.card(clamp(at+Math.sign(wheel),0,book.cards.length-1));
    wheel=0;locked=t+310;
  },{passive:false});
  const observer=new ResizeObserver(resize);
  observer.observe(host);resize();
  function stop(){stopped=true;observer.disconnect();clearViews();}
  return {show,tick,resize,stop,busy:()=>!!flight,holding:()=>!!drag?.moving};
};
