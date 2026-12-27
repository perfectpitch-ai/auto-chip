/* A replay is a reading aid for one historical comparison. Wall clock time on
 * this player is for reading, never a measurement of model or tool latency. */
((root)=>{
  'use strict';
  const M=root.ProgressModel || require('./model.js');
  const G=root.ProgressGraphics;
  const distinct=a=>Array.from(new Set(a));
  const clamp=t=>Math.max(0,Math.min(1,t));
  const ease=t=>t*t*(3-2*t);
  const names=a=>distinct(a).filter(Boolean).join('、');
  const concise=(s,n=72)=>!s?'':s.length>n?s.slice(0,n)+'…':s;
  const actionText={fix:'修改',no_change:'无需修改',discuss:'需要讨论'};
  const issueText={verified:'复验通过',pending_verification:'等待复验',claimed:'已认领',open:'等待认领',reopened:'重新打开'};
  function describeIssue(issue) {
    const claims=new Set();
    for (const event of issue.trace) {
      if(event.op==='claim') claims.add(event.side);
      if(event.op==='release') claims.delete(event.side);
    }
    const owners=issue.entry?.owners || Array.from(claims);
    const fixes=issue.actions.filter(a=>a.action==='fix');
    const submitted=issue.trace.some(x=>x.op==='submit') || ['pending_verification','verified'].includes(issue.entry?.status);
    const change=names(fixes.map(a=>a.reason));
    return {
      issue,owners,
      title:issue.point?.behavior||issue.root_cause||issue.issue_id,
      assignment:owners.length?names(owners.map(M.sideTitle))+'认领':fixes.length?names(fixes.map(a=>M.sideTitle(a.side)))+'回应':'尚无认领记录',
      response:change||names(issue.actions.map(a=>M.sideTitle(a.side)+(actionText[a.action]||'回应'))),
      submitted,verified:issue.entry?.status==='verified',
      state:issueText[issue.entry?.status]||'尚无复验结论'
    };
  }
  function project(status,item,index,annotation){
    const issues=M.issueRecords(status).filter(i=>item.batch_id?i.batch===item.batch_id:i.loop===index).map(describeIssue);
    const opinions=item.reviewDecision?.issues||[];
    const targets=names((item.edges||[]).map(e=>M.author(e[1])));
    const files=item.files||[], links=item.issue_links||[], ledger=item.issues;
    const verified=issues.filter(i=>i.verified).length;
    const submitted=issues.filter(i=>i.submitted).length;
    const owners=names(issues.flatMap(i=>i.owners).map(M.sideTitle));
    const actions=names(issues.map(i=>i.response));
    const origin=item.origin==='audit'?'独立审查':names((item.edges||[]).map(e=>M.taskName(e[0])))||'复评记录';
    const start=issues.length?issues.length+' 项问题':opinions.length?opinions.length+' 条评审意见':(item.before||item.reason||'反馈记录');
    const hasEvidence=files.length || actions || submitted;
    const changed=item.files==null?'尚无可比较的版本':files.length?'本轮有 '+files.length+' 份文件发生变化':'本轮未记录文件差异';
    const result=verified?verified+' 项复验通过':item.closed?'已完成复评':'等待复评';
    const note=ledger?.added?'另有 '+ledger.added+' 项新问题':
      ledger?.remaining?'仍有 '+ledger.remaining+' 项未解决':
      issues.length&&verified===issues.length?'原问题均已解决':item.after||'结论尚未产生';
    const good=verified>0&&issues.length===verified;
    const labels=[issues.length?'发现问题':'退回原因',owners?'认领问题':'退回对象',
      submitted?'提交修改':hasEvidence?'本轮变化':'执行记录',verified?'复验结果':'复评结果'];
    const response=issues.length===1?issues[0].issue.after?.reason:null;
    const summary=[
      issues.length?names(issues.map(i=>i.issue.root_cause||i.title)):item.reason||item.before||'查看退回记录。',
      owners?owners+'认领了本轮问题。':targets?'本轮退回到'+targets+'。':'尚无可确认的接收者。',
      actions||(submitted?submitted+' 项已提交。':changed+'。'),
      response||(result+'。'+note)
    ];
    if(opinions.length) {
      summary[0]=opinions[0].problem||summary[0];
      summary[2]=opinions[0].action?'修订要求 · '+opinions[0].action:summary[2];
    }
    // Labels attached to the standalone tour are never accepted from a live run.
    const frames=labels.map((label,i)=>({label,caption:annotation?.recap[i]||concise(summary[i],104)}));
    const items=issues.map(row=>({...row,diagram:annotation?.diagrams[row.issue.issue_id]}));
    let lanes=items;
    if(issues.length>2 || !issues.length) {
      const dispatched=links.filter(l=>l.dispatched===true);
      const assignment=owners?owners+'认领':targets?'退回至'+targets:'尚无认领记录';
      lanes=[{bulk:true,title:issues.length?issues.length+' 项问题':dispatched.length?
        dispatched.length+' 项已派发':item.reason||'检查执行记录',assignment,
        response:submitted?submitted+' 项已提交 · '+changed:changed}];
      if(opinions.length&&!issues.length){
        const first=opinions[0];
        const key=[first.severity,first.scenario_id,first.requirement_id].filter(Boolean).join(' · ');
        lanes[0].title=key||start;
        lanes[0].response=concise(first.problem,90)||changed;
      }
    }
    return {index,item,origin,start,files,links,result,note,targets,frames,items,lanes,good,
      transfers:[!!targets||!!owners,item.closed||!!verified],
      tone:ledger?.added||ledger?.remaining?'amber':good?'green':item.closed?'blue':'grey'};
  }

  // Anchor both the steady routes and moving evidence to the measured positions
  // of their labels. Nothing is measured or laid out inside the animation loop.
  function trails(stage,start,centers,end,transfers) {
    const svg=G.svg('svg',{class:'connections','aria-hidden':true},stage);
    const canvas=document.createElement('canvas');
    canvas.className='trails';canvas.setAttribute('aria-hidden','true');stage.append(canvas);
    const ctx=canvas.getContext('2d');
    let paths=[],width=0,height=0,dirty=false,at=4;
    const coloredGlow=new Map();
    function glow(color) {
      if(!coloredGlow.has(color)) {
        const sprite=document.createElement('canvas');sprite.width=sprite.height=96;
        const c=sprite.getContext('2d');
        const gradient=c.createRadialGradient(48,48,0,48,48,48);
        gradient.addColorStop(0,'#ffffff');
        gradient.addColorStop(.11,color+'ed');
        gradient.addColorStop(.35,color+'59');
        gradient.addColorStop(1,color+'00');
        c.fillStyle=gradient;c.fillRect(0,0,96,96);
        coloredGlow.set(color,sprite);
      }
      return coloredGlow.get(color);
    }
    function resize() {
      const r=stage.getBoundingClientRect();
      width=r.width;height=r.height;
      if(!width||!height) return;
      const vertical=centers[0].getBoundingClientRect().top>=start.getBoundingClientRect().bottom;
      const ratio=Math.min(2,window.devicePixelRatio||1);
      canvas.width=Math.ceil(width*ratio);canvas.height=Math.ceil(height*ratio);
      ctx?.setTransform(ratio,0,0,ratio,0,0);
      svg.setAttribute('viewBox','0 0 '+width+' '+height);svg.replaceChildren();
      paths=[];
      const endpoint=(el,from)=>{
        const b=el.getBoundingClientRect();
        if(vertical) return [(b.left+b.right)/2-r.left,(from?b.bottom:b.top)-r.top];
        return [(from?b.right:b.left)-r.left,(b.top+b.bottom)/2-r.top];
      };
      function connect(a,b,i,phase,tone) {
        const p=endpoint(a,true),q=endpoint(b,false);
        if(vertical && centers.length>1) {
          // With stacked issues, route around the other row.
          if(phase===1&&i>0||phase===3&&i===0) return;
        }
        const d=vertical?'M'+p.join(' ')+'V'+q[1]:G.path(...p,...q);
        const group=G.route(svg,d,tone,5,'strand');
        G.svg('circle',{cx:p[0],cy:p[1],r:2.8,fill:G.tones[tone]},group);
        G.svg('circle',{cx:q[0],cy:q[1],r:3.2,fill:'#101824',stroke:G.tones[tone]},group);
        const color=G.tones[tone];
        if(ctx&&!G.reduced()) glow(color);
        paths.push({p,q,vertical,phase:phase+i*.046,group,color});
      }
      centers.forEach((center,i)=>{
        if(transfers[0]) connect(start,center,i,1,'amber');
        if(transfers[1]) connect(center,end,i,3,end.dataset.tone);
      });
      paint(at);
    }
    // A single finite stream represents one recorded transfer. The head and
    // fragments rejoin at the receiving endpoint. No random or idle emission.
    function flight(path,t) {
      const {p,q,vertical,color}=path;
      const dx=q[0]-p[0],dy=q[1]-p[1];
      const sprite=glow(color);
      const alpha=Math.min(1,t*8,(1-t)*7);
      ctx.globalCompositeOperation='lighter';
      for(let j=24;j>=0;j--) {
        const u=clamp(t*1.27-j*.011);
        if(u<=0||u>=1) continue;
        const v=ease(u);
        const offset=Math.sin(j*35.731)*Math.sin(u*Math.PI)*(j?2.4+j*.38:0);
        const x=p[0]+(vertical?v:1.44*u-1.32*u*u+.88*u*u*u)*dx+(vertical?offset:0);
        const y=p[1]+v*dy+(vertical?0:offset);
        const size=j?17-j*.43:46;
        ctx.globalAlpha=alpha*(j?.85-j*.024:1);
        ctx.drawImage(sprite,x-size/2,y-size/2,size,size);
      }
      ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;
      dirty=true;
    }
    function paint(t) {
      at=t;
      if(dirty) {ctx.clearRect(0,0,width,height);dirty=false;}
      for (const path of paths) {
        const f=clamp((t-path.phase+.07)/.44);
        const opacity=.17+.83*f;
        if(path.opacity!==opacity) {path.opacity=opacity;path.group.style.opacity=opacity;}
        if(ctx&&f>0&&f<1&&!G.reduced()) flight(path,f);
      }
    }
    const ro=new ResizeObserver(resize);
    for(const el of [stage,start,...centers,end]) ro.observe(el);
    window.addEventListener('resize',resize);
    resize();
    return {paint,stop(){ro.disconnect();window.removeEventListener('resize',resize);}};
  }

  function play(options) {
    const {frames,stage,origin,centers,outcome,controls,caption,playButton,fill,autoplay}=options;
    const paths=trails(stage,origin,centers,outcome,options.transfers);
    const duration=[3100,3200,3800,3600];
    let current=-1,pos=4,raf=0,last=0,running=false;
    const states=[origin,...centers,outcome];
    const selectors=['.recognition','.correction','.confirmation'];
    const reveal=selectors.map(s=>Array.from(stage.querySelectorAll(s)));
    const bar=Array.from(stage.querySelectorAll('.range-growth'));
    const checks=Array.from(stage.querySelectorAll('.add-check'));
    function visible(t) {
      const index=Math.min(frames.length-1,Math.floor(t));
      if(index!==current){
        current=index;
        caption.textContent=frames[index].caption;
        controls.forEach((btn,i)=>{
          if(i===index) btn.setAttribute('aria-current','step');
          else btn.removeAttribute('aria-current');
          btn.classList.toggle('read',i<=index);
        });
        states.forEach(n=>n.classList.toggle('telling',index===0?n===origin:index===3?n===outcome:centers.includes(n)));
        if(!G.reduced()&&running) caption.animate([{opacity:.1,transform:'translateY(5px)'},{opacity:1,transform:'none'}],{duration:290});
      }
      if(G.reduced()) t=index+1;
      fill.style.transform='scaleX('+clamp(t/frames.length)+')';
      paths.paint(t);
      reveal.forEach((nodes,i)=>{
        const f=ease(clamp((t-i-1-(i===1?0:.16))/.29));
        for(const n of nodes) n.style.opacity=.24+.76*f;
      });
      const correction=ease(clamp((t-2)/.49));
      for(const b of bar) b.style.transform='scaleX('+(1/32+correction*31/32)+')';
      checks.forEach((n,i)=>{
        const v=ease(clamp((t-2-i*.13)/.29));
        n.style.opacity=v;n.style.transform='scale('+(.45+.55*v)+')';
      });
    }
    function buttonState() {
      const label=running?'暂停':pos>=frames.length?'重新回放':'继续回放';
      playButton.setAttribute('aria-label',label);playButton.title=label;
      playButton.replaceChildren(G.icon(running?'pause':pos>=frames.length?'loop':'play'));
    }
    function pause(){
      if(raf) cancelAnimationFrame(raf);
      raf=0;running=false;buttonState();
    }
    function render(now) {
      const dt=last?Math.max(0,now-last):0;last=now;
      pos=Math.min(frames.length,pos+dt/duration[current]);
      visible(pos);
      if(pos>=frames.length) pause();else raf=requestAnimationFrame(render);
    }
    function start() {
      if(running) return;
      if(pos>=frames.length) pos=0;
      last=0;running=true;visible(pos);buttonState();
      raf=requestAnimationFrame(render);
    }
    function jump(i){
      pause();
      pos=i===frames.length-1?frames.length:i+.59;
      visible(pos);buttonState();
    }
    controls.forEach((btn,i)=>{
      btn.onclick=()=>jump(i);
      btn.onkeydown=e=>{
        const step=e.key==='ArrowLeft'?-1:e.key==='ArrowRight'?1:0;
        if(step){
          e.preventDefault();
          const j=Math.min(controls.length-1,Math.max(0,i+step));
          controls[j].focus();jump(j);
        }
      };
    });
    playButton.onclick=()=>running?pause():start();
    const onHidden=()=>{if(document.hidden) pause();};
    document.addEventListener('visibilitychange',onHidden);
    if(autoplay&&!G.reduced()&&!document.hidden) start();else jump(frames.length-1);
    function freeze() {
      pause();pos=current===3?4:current+.59;visible(pos);buttonState();
    }
    return {pause,freeze,stop(){pause();paths.stop();document.removeEventListener('visibilitychange',onHidden);}};
  }
  const api={project,play,actionText,issueText};
  if(typeof module!=='undefined'&&module.exports) module.exports=api;
  else root.ProgressStory=api;
})(globalThis);
