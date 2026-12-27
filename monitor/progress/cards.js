/* Time view of the same read-only checkpoints used by ProgressSpace. */
window.ProgressCards=function ProgressCards(ui,restore){
  'use strict';
  const {el,txt,wrap,button,link,icon,tag,code,present,line,note,groupTitle,rowButton,closeAll,
    collab,route,time,data,recordings,reduced}=ui;
  const S=window.SpaceModel,K=window.CardModel,C=window.CollabModel;
  const {clamp,digit,token}=S;
  const $=id=>document.getElementById(id);
  const abort=new AbortController(),signal=abort.signal;
  const on=(node,type,fn,options={})=>node.addEventListener(type,fn,{...options,signal});
  const text=(node,value)=>{if(node.textContent!==value)node.textContent=value;};
  const open=()=>$('panel').open||!$('options').hidden;
  const join=(...s)=>s.filter(Boolean).join('  ·  ');
  const makeControl=(cls,name,symbol,fn)=>{
    const b=button(cls,name,fn,icon(symbol));b.title=name;return b;
  };
  const moduleKey=m=>encodeURIComponent(m.key);
  const graphURL=m=>'#space/'+moduleKey(m);
  const cardsURL=m=>'#cards/'+moduleKey(m);
  const demoName=m=>m.source.workflow_id==='infinity'?'Infinity':({collab:'Collab',classic:'Classic'})[m.source.workflow_id||m.source.flow]||m.source.workflow_id||'';
  let book,config,stored,runKey,signature='',cursor=-1,playing=false,follow=false,progress=0,rate=restore?.rate||1;
  let raf=0,previous=0,stopped=false,pending,railKey='',holdScroll=0,frameKey=null;
  const memory=new Map(restore?.memory||[]);
  const root=el('section','cr-shell');
  const {trail,other:graph}=ui.lenses(true);
  const heading=el('div','cr-heading'),actions=el('div','cr-actions');
  const header=wrap('header','cr-heading-row',heading,actions);
  const sceneBox=el('div','cr-stage');sceneBox.tabIndex=0;
  sceneBox.setAttribute('role','region');
  sceneBox.setAttribute('aria-label','循环展开，左右键逐步查看，上下键或左右滑动切换阶段卡片');
  const empty=el('div','cr-empty');
  empty.hidden=true;
  const play=makeControl('cr-play','播放执行过程','play',toggle);
  const previousStep=makeControl('cr-step cr-reverse','上一步','step',()=>advance(-1));
  const nextStep=makeControl('cr-step','下一步','step',()=>advance(1));
  const controls=wrap('div','cr-controls',previousStep,play,nextStep);
  const speed=button('cr-speed','切换回放速度',()=>{
    const rates=[.75,1,1.5,2,3];
    rate=rates[(rates.indexOf(rate)+1)%rates.length];showRate();
  });
  function showRate(){text(speed,rate+'×');speed.title='当前 '+rate+' 倍速，点击切换';}
  showRate();
  const reset=makeControl('cr-restart','从头回放','loop',()=>{pause();seek(0,{instant:true});start();});
  const state=el('span','cr-state');
  const stepNumber=el('span','cr-count');
  const range=el('input','cr-range');
  range.type='range';range.min='1';range.step='1';
  range.setAttribute('aria-label','按执行顺序定位步骤');
  const played=el('div','cr-elapsed');
  const rail=el('div','cr-rail');
  rail.setAttribute('role','group');rail.setAttribute('aria-label','按实际时间展开的全部阶段');
  const rod=wrap('div','cr-rod',played,range);
  const label=wrap('div','cr-info',state,stepNumber);
  const jump=button('cr-jump',null,goLatest,icon('activity'),txt('跟随最新'));
  const meta=wrap('div','cr-meta',label,rod,wrap('div','cr-rate',jump,speed,reset));
  const player=wrap('div','cr-player',controls,meta);
  const rack=wrap('div','cr-rack',rail);
  const foot=wrap('footer','cr-foot',rack,player);
  const sr=el('div','sr');sr.setAttribute('aria-live','polite');
  root.append(header,sceneBox,empty,foot,sr);
  ui.mount(root,'循环展开',[trail]);
  $('search').hidden=false;$('search').title='查找阶段或任务  /';
  $('search').setAttribute('aria-label','查找阶段或任务');
  const scene=window.CardStage(ui,sceneBox,{wake,rate:()=>rate,context,pause,overview,card:goCard,
    job:e=>{pause();seek(e.beat,{instant:true});showJob(e);},
    details:()=>{pause();const w=book.beats[cursor];if(w.items.length===1)showJob(w.items[0]);else overview(book.cards[w.card]);}
  },signal);
  function context(w){
    const e=w.items[0],c=e.group.stage,proof=c?.evidence;
    const caption=recordings&&w.back&&data.examples[book?.m.key]?.captions?.[w.back.i];
    if(w.back)return {label:'第 '+(w.back.i+1)+' 次退回',text:caption?.title||'退回'+w.back.title+'，重新提交后复核'};
    if(w.items.length>1){
      return {label:w.label,text:w.items.map(t=>t.n.name).join('  /  ')};
    }
    if(e.task==='3.4'&&proof&&('functional' in proof||'code' in proof)){
      const score=value=>value==null?'缺证':value+'%';
      return {label:w.label,text:join('代码覆盖率 '+score(proof.code),'功能覆盖率 '+score(proof.functional))};
    }
    if(e.task==='3.mutation'&&proof?.mutants)return {label:w.label,text:'故障检出 '+proof.killed+' / '+proof.mutants};
    if(e.task==='4')return {label:w.label,text:w.tone==='green'?'冻结工程已通过最终验收':w.tone==='red'?'验收未通过，打开记录核对原因':'核对冻结工程与验收依据'};
    if(e.n.role==='planner'&&c)return {label:'AI 规划',text:c.reason||c.goal||e.n.name};
    if(e.n.role==='expert'&&e.n.objective)return {label:w.label,text:e.n.objective};
    if(w.tone==='amber')return {label:w.label,text:e.n.name+' · 查看本次处理记录'};
    if(e.task==='3.5.audit'&&e.gate?.audit?.points?.length){
      const points=e.gate.audit.points;
      return {label:w.label,text:'独立功能审查  ·  '+points.filter(p=>p.verdict==='PASS').length+' / '+points.length+' 项通过'};
    }
    const brief=e.row?.result;
    const details=brief&&!brief.includes('BATCH-')&&brief.length<59&&!/^Synthetic|^fixture/i.test(brief)?
      brief:join(e.n.name,e.n.actor,token(w.stats.usage,book.m.source.demo));
    return {label:w.label,text:details};
  }
  function bind(){
    if(book)ui.bind(book.m.view,recordings?book.m.source.archive&&!book.m.source.sample?'历史快照':'本地模拟记录':undefined);
  }
  function help(){
    pause();
    present('循环展开',[
      line('先看每一次经过','从左到右按实际派发排列。退回、重新进入或同一阶段跨轮时另开一张卡。并行任务按实测重叠放在一起。'),
      line('再看卡里的步骤','卡内逐步点亮，切换时上一张向左退出。点小步骤看当时的审批、材料、用时和 Token。点时间轴上紫色的「退回」直达当次裁决。'),
      line('控制节奏','空格播放或暂停，左右键逐步推进，上下键切换卡片。也可以直接滑动卡片、点底部阶段或拖动播放进度。按 / 搜索编号和名称。'),
      line('回放与实时','回放只读已有记录，播放速度不等于工程用时。实时跟随只在收到新的执行记录时推进，手动定位会暂停跟随。'),
      ...(recordings?[note('这是本地记录。模拟运行使用真实调度器，Agent 和工具使用测试后端。')]:[])]);
  }
  function showJob(e){
    pause();bind();
    const {m}=book,c=book.cards[e.card],g=c.group.stage;
    const h=join('第 '+c.round+' 轮',c.name,e.attempt?'尝试 '+e.attempt:'');
    const body=[wrap('div','line-tags',tag(e.label,e.tone),code(e.row?.id||e.n.id),txt(e.n.actor,'caption')),
      line('本次执行',h),line('开始时间',time(e.at,true))];
    if(g?.reason&&e.n.role==='planner')body.push(line('规划依据',g.reason),line('这一步要完成什么',g.goal));
    if(e.n.objective)body.push(line('专项委托',e.n.objective));
    if(e.n.risk)body.push(line('专项结论',join(({high:'高',medium:'中',low:'低'})[e.n.risk]+'风险',e.n.count+' 条建议')));
    if(e.row?.result)body.push(line('执行结果',e.row.result));
    if(g&&e.n.status!=='BLOCKED')body.push(...collab.receiptLines(g,e.task));
    if(e.back){
      body.push(line('第 '+(e.back.i+1)+' 次退回','退回'+e.back.title,'violet'));
      if(m.source.flow==='collab'&&m.source.run_id)
        body.push(link('inline deep-link',null,route(m.key)+'/repair/'+e.back.i,icon('diff'),'返修复盘与文件对比'));
    }
    if(e.gate)body.push(rowButton('inspect','审批依据',e.gate.title+'  ·  '+e.gate.state,
      ()=>present(e.gate.title,collab.ruling(m.analysis,e.gate),{wide:true}),null,e.gate.tone));
    if(e.metric)body.push(...collab.metricLines(C.collect([e.metric]),m.source.demo),collab.executionRow(m.analysis,e.metric));
    else body.push(note('没有与本次派发匹配的计时记录。'));
    if(e.row)body.push(rowButton('message','本次派发与交接材料',e.row.goal,()=>ui.dispatchSheet(e.row),null,'blue'));
    else body.push(note('已记录任务启动，暂时没有对应的派发包。'));
    present(e.n.name,body,{wide:true});
  }
  function overview(c){
    pause();bind();
    const {m}=book,g=c.group.stage;
    const parts=[wrap('div','line-tags',tag(c.label,c.tone),txt('第 '+c.round+' 轮','caption'),code(digit(c.i+1)+' / '+digit(book.cards.length)))];
    if(c.enter)parts.push(line('接续第 '+(c.enter.i+1)+' 次退回','重新派给'+c.enter.title,'violet'));
    if(g){
      if(g.reason)parts.push(line('为什么选择这一步',g.reason));
      if(g.goal)parts.push(line('本阶段目标',g.goal));
      parts.push(...collab.receiptLines(g));
    }
    if(c.stats.tasks.length)parts.push(...collab.metricLines(c.stats,m.source.demo));
    if(c.incomplete)parts.push(note('部分记录缺少匹配的用时和计量。这里只统计已核对的部分。'));
    parts.push(groupTitle(c.items.length+' 项记录  ·  '+c.steps.length+' 个播放步骤'));
    for(const w of c.steps){
      for(const e of w.items)parts.push(rowButton(e.n.role==='planner'?'layers':'flow',e.n.name,
        join('第 '+(w.part+1)+' 步',w.items.length>1?'并行':'',e.attempt?'尝试 '+e.attempt:'',time(e.at,true)),
        ()=>showJob(e),tag(e.label,e.tone),e.tone));
    }
    const next=book.cards[c.i+1];
    if(next)parts.push(rowButton('arrow',c.back?'退回后进入':'实际下一阶段',next.name,()=>{closeAll();goCard(next.i);},null,c.back?'violet':'blue'));
    present(c.name,parts,{wide:true});
  }
  function chooseModule(){
    pause();
    const entries=config.rows.filter(r=>r.source.archive||config.series.includes(r)||!config.project);
    present('选择模块',entries.map(v=>rowButton('chip',v.name,join(demoName(v),v.label),
      ()=>{closeAll();if(v.key!==book.m.key)location.hash=cardsURL(v);},
      v.key===book.m.key?icon('check'):null,v.tone)));
  }
  function chooseMoment(){
    pause();
    const entries=data.frames.map((f,i)=>{
      const s=f.examples[book.m.key]?.status;
      if(!s)return null;
      const name=f.caption||['并行开发','方案评审','返修与仿真','独立复核','最终验收'][i]||'记录 '+(i+1);
      return rowButton('activity',name,join(time(f.at,true),f.summary),
        ()=>{closeAll();ui.selectFrame(i);},i===config.frame?icon('check'):null,'blue');
    }).filter(Boolean);
    present('查看运行时刻',[note('每次只加载这一时刻已经出现的派发记录。'),...entries]);
  }
  function search(){
    if(!book)return;
    pause();
    const input=el('input','find');input.placeholder='输入阶段、任务、退回或 #卡片编号';
    input.setAttribute('aria-label','搜索已执行的阶段和任务');
    const list=el('div','cr-results');
    function fill(){
      const q=input.value.trim().toLowerCase();
      const seq=q.match(/^#(\d+)$/);
      const found=[];
      for(const c of book.cards){
        const cardHit=seq?c.i+1===Number(seq[1]):(join(c.name,'第 '+c.round+' 轮',c.back?'退回'+c.back.title:'')).toLowerCase().includes(q);
        const e=!seq&&!cardHit?c.items.find(t=>join(t.task,t.n.name,t.n.actor,t.label).toLowerCase().includes(q)):null;
        if(!cardHit&&!e)continue;
        const id=e?e.beat:c.back&&q.includes('退回')?c.last:c.first;
        found.push(rowButton(c.back?'loop':'cards',digit(c.i+1)+'  '+c.name,join('第 '+c.round+' 轮',e?e.n.name:c.items.length+' 项任务'),
          ()=>{closeAll();seek(id);},tag(c.label,c.tone),c.tone));
      }
      list.replaceChildren(...(found.length?found:[note('没有找到匹配的执行记录。')]));
    }
    input.oninput=fill;
    input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();list.querySelector('button')?.click();}};
    fill();present('查找执行记录',[input,list],{focus:input});
  }
  function setHead(){
    const {m,cards,launches,passes}=book;
    const who=el('h1','truncate',m.name);who.title=m.name;
    const lead=wrap('div','cr-lead',who);
    if(config.rows.length>1)lead.append(makeControl('cr-pick','切换模块','down',chooseModule));
    const meta=join(demoName(m),passes>1?passes+' 轮':'',cards.length+' 张卡片',
      launches+' 次派发',m.loops.length?m.loops.length+' 次退回':'');
    const sub=el('p','cr-counts',meta);sub.title=meta;
    graph.href=graphURL(m);
    graph.title='切回此模块的结构图';
    heading.replaceChildren(lead,sub);
    const nav=[];
    if(recordings&&data.frames.length>1&&!m.source.archive){
      const name=data.frames[config.frame]?.caption||'查看时刻';
      nav.push(button('cr-action cr-moment','查看运行时刻',chooseMoment,txt(name),icon('down')));
    }
    if(m.run&&m.source.flow==='collab'){
      nav.push(link('cr-action',null,route(m.key)+'/approvals',icon('inspect'),txt('逐步审批')));
      nav.push(link('cr-action',null,route(m.key)+'/metrics',icon('activity'),txt('耗时与 Token')));
    }else if(m.run){
      nav.push(link('cr-action',null,route(m.key),icon('inspect'),txt('完整分析')));
      if(m.analysis.m)nav.push(button('cr-action',null,()=>{pause();bind();ui.metricsSheet();},icon('activity'),txt('耗时与 Token')));
    }
    for(const el of nav)if(!el.classList.contains('cr-moment'))el.title=el.textContent;
    actions.replaceChildren(...nav);
    document.title=m.name+' · 循环展开 · Auto-Chip';
    bind();
  }
  const marks=[];
  function makeRail(){
    const key=JSON.stringify(book.cards.map(c=>[c.name,c.round,c.tone,c.label,c.items.length,c.steps.map(b=>b.tone),c.back?.i]));
    if(key===railKey)return;
    railKey=key;
    const tray=document.createDocumentFragment();
    marks.length=0;
    rail.classList.toggle('cr-many',book.cards.length>8);
    for(const c of book.cards){
      const prior=book.cards[c.i-1];
      const turn=prior&&prior.round!==c.round;
      const badge=txt(digit(c.i+1),'cr-n');
      const caption=wrap('span','cr-film-name',badge,txt(c.short,'truncate'));
      const bars=el('span','cr-bars');
      for(const w of c.steps){
        const b=el('i');b.dataset.color=w.tone;bars.append(b);
      }
      const title=join('第 '+(c.i+1)+' 张','第 '+c.round+' 轮',c.name,c.label,c.items.length+' 项任务');
      const target=button('cr-mark',title,()=>goCard(c.i),caption,bars);
      target.title=title;target.dataset.index=c.i;target.dataset.color=c.tone;
      const slot=wrap('div','cr-slot'+(turn?' new-turn':''),target);
      if(turn||c.i===0)target.append(txt('第 '+c.round+' 轮','cr-round'));
      if(c.back){
        const index=c.i;
        const name='定位第 '+(c.back.i+1)+' 次退回 · '+c.back.title;
        const back=button('cr-return',name,()=>{
          pause();holdScroll=0;seek(book.cards[index].last);
        },icon('loop'),txt('退回'));
        back.title=name;slot.append(back);
      }
      tray.append(slot);marks.push(target);
    }
    rail.replaceChildren(tray);
    range.max=String(book.beats.length);
  }
  function panRail(now=false){
    const mark=marks[book.beats[cursor]?.card];if(!mark)return;
    if(!now&&performance.now()<holdScroll)return;
    const x=mark.parentElement.offsetLeft+mark.offsetWidth/2-rail.clientWidth/2;
    rail.scrollTo({left:x,behavior:reduced()||now?'instant':'smooth'});
  }
  function markStep(force){
    const w=book.beats[cursor];
    if(!w)return;
    const c=book.cards[w.card];
    const index=w.card;
    const isNew=rail.dataset.active!==String(index)||force;
    rail.dataset.active=index;
    if(isNew){
      for(const [i,b] of marks.entries()){
        b.classList.toggle('cr-visited',i<index);
        if(i!==index)b.removeAttribute('aria-current');
        else b.setAttribute('aria-current','step');
      }
      panRail(force);
    }
    const slots=marks[index]?.querySelectorAll('.cr-bars i')||[];
    for(const [i,b] of slots.entries())b.classList.toggle('played',i<=w.part);
    range.value=String(cursor+1);
    const current=join(digit(cursor+1)+' / '+digit(book.beats.length)+' 步','卡内 '+(w.part+1)+' / '+c.steps.length);
    text(stepNumber,current);
    const spoken=join('第 '+c.round+' 轮',c.name,current,w.name,w.label);
    range.setAttribute('aria-valuetext',spoken);
    if(!playing)text(sr,spoken);
    previousStep.disabled=cursor===0;
    nextStep.disabled=cursor===book.beats.length-1;
    root.dataset.cardIndex=index;
    foot.dataset.color=w.tone;
    updateMeter();
    reflect();
  }
  function reflect(){
    const fresh=book?.m.source.status==='RUNNING'&&!recordings;
    const last=cursor===book?.beats.length-1;
    const label=playing?'暂停回放':last?'从头播放':'播放执行过程';
    if(play.title!==label){
      play.replaceChildren(icon(playing?'pause':'play'));play.title=label;play.setAttribute('aria-label',label);
    }
    const mode=playing?'路径回放':follow&&fresh?'跟随运行':follow&&book?.m.view.state==='human'?'待确认':
      last&&book?.m.source.status==='COMPLETE'?'回放结束':last&&recordings?'采样时刻':'已暂停';
    state.classList.toggle('on',playing||!!(follow&&fresh));
    text(state,mode);
    jump.hidden=!fresh||follow;
    root.classList.toggle('cr-playing',playing);
    root.classList.toggle('cr-follow',follow);
  }
  function updateMeter(){
    const n=book?.beats.length||1;
    const value=n>1?clamp((cursor+(cursor===n-1?0:progress))/(n-1)):1;
    played.style.transform='scaleX('+value.toFixed(5)+')';
    rod.style.setProperty('--pointer',100*value+'%');
  }
  function remember(){
    if(!book||cursor<0||!runKey)return;
    memory.set(runKey,{id:book.beats[cursor]?.id,follow,frame:config?.frame,url:config?.url});
    if(memory.size>32)memory.delete(memory.keys().next().value);
  }
  function seek(to,opts={}){
    if(!book?.beats.length)return;
    const was=cursor;
    cursor=clamp(to,0,book.beats.length-1);
    if(!opts.retain||was!==cursor)progress=0;
    scene.show(book,cursor,opts);
    previous=performance.now();
    markStep(opts.swap||opts.force);
    wake();
  }
  function goCard(i,release=false){
    if(!book?.cards.length)return;
    pause();
    const c=book.cards[clamp(i,0,book.cards.length-1)];
    holdScroll=0;
    seek(release&&book.beats[cursor]?.card===c.i?cursor:c.first);
  }
  function goLatest(){
    pause();follow=true;seek(book.tail);
  }
  function advance(delta){pause();holdScroll=0;seek(cursor+delta);}
  function pause(){
    playing=false;follow=false;previous=0;
    if(book)reflect();
  }
  function start(){
    if(!book?.beats.length)return;
    follow=false;playing=true;previous=performance.now();
    reflect();wake();
  }
  function toggle(){
    if(playing)return pause();
    if(cursor===book?.beats.length-1)seek(0,{instant:true});
    start();
  }
  function wake(){
    if(!raf&&!stopped&&!document.hidden)raf=requestAnimationFrame(render);
  }
  function render(now){
    raf=0;
    if(stopped||document.hidden||!book?.beats.length)return;
    const dt=previous?clamp(now-previous,0,90):0;
    previous=now;
    if(playing&&!scene.busy()&&!open()&&!scene.holding()){
      const w=book.beats[cursor];
      const dwell=(w.back||w.tone==='red'?1920:w.items.length>1?1620:1270)/rate;
      progress+=dt/dwell;
      if(progress>=1){
        if(cursor<book.beats.length-1)seek(cursor+1);
        else{playing=false;progress=0;reflect();text(sr,'已回放全部已记录的步骤');}
      }
      updateMeter();
    }
    const busy=scene.tick(now);
    if(pending&&!scene.holding()){
      const [config,views]=pending;pending=null;update(config,views);
    }
    if(playing||busy)wake();
  }
  function update(next,views=[]){
    if(scene.holding()&&!next.moved){pending=[next,views];return;}
    pending=null;
    const f=next.series.find(v=>v.key===next.focus)||next.series[0];if(!f)return;
    const detail=views.find(v=>v.key===f.key);
    const s=detail?.source||f.source;
    const run=[f.key,s.run_id||s.run,s.epoch||0].join('/');
    const swap=run!==runKey||frameKey!==next.frame;
    const newURL=config?.url!==next.url;
    const stamp=JSON.stringify([run,next.frame,next.detail,s.updated,s.name,s.status,s.acceptance,
      detail?.reports?.metrics?.elapsed_ms,detail?.reports?.metrics?.usage,detail?.reports?.interactions?.items?.length,
      detail?.reports?.interactions?.unavailable,!!detail,next.rows.map(r=>[r.key,r.name,r.state])]);
    if(!swap&&!newURL&&stamp===signature){config=next;bind();wake();return;}
    if(swap)remember();
    // A temporarily missing report must not rewind a live stream or move
    // an earlier dispatch to the newest attempt. Keep the last complete view.
    const prior=book;
    const id=prior?.beats[cursor]?.id;
    const candidate=K.walk(S.build(f,detail||f));
    if(!swap&&prior?.events.length&&(!detail||prior.events.length>candidate.events.length&&
      (!detail.reports?.metrics||!detail.reports?.interactions||candidate.incomplete))){
      ui.bind(prior.m.view,'等待记录同步');return;
    }
    config=next;stored=detail;book=candidate;signature=stamp;
    const changedFrame=run===runKey&&frameKey!==next.frame;
    runKey=run;frameKey=next.frame;
    setHead();
    if(!book.cards.length){
      playing=follow=false;cursor=-1;scene.show(book,-1,{swap:true});
      foot.hidden=sceneBox.hidden=true;empty.hidden=false;
      const ready=s.status==='NOT_STARTED'||s.status==='READY';
      empty.replaceChildren(icon('cards'),el('h2','',ready?'等待第一次派发':'暂无可展开的执行记录'),
        el('p','',ready?'任务实际启动后，第一张卡片会出现在这里。':'可以先到结构图查看流程定义和当前状态。'),
        link('cr-action',null,graphURL(book.m),icon('flow'),'查看结构图'));
      return;
    }
    foot.hidden=sceneBox.hidden=false;empty.hidden=true;
    scene.resize();
    const oldKey=railKey;
    makeRail();
    const selected=newURL&&/^[1-9]\d*$/.test(next.detail||'')?book.cards[Number(next.detail)-1]:null;
    if(swap||!prior?.beats.length||selected){
      const saved=!changedFrame&&memory.get(runKey);
      const found=saved?.frame===next.frame&&(!selected||swap&&saved.url===next.url)?book.locate(saved.id):null;
      const complete=s.status==='COMPLETE';
      follow=!selected&&!complete&&(found!=null?saved.follow:true);
      const to=follow?book.tail:found??selected?.first??(complete?0:book.tail);
      playing=false;
      seek(to,{instant:true,swap:true,force:true});
      if(!selected&&found==null&&complete&&!reduced()&&book.beats.length>1)start();
      if(newURL&&document.activeElement?.closest('#trail'))$('content').focus({preventScroll:true});
    }else{
      const to=follow?book.tail:book.locate(id)??cursor;
      seek(to,{retain:true,force:oldKey!==railKey,instant:!follow});
    }
  }
  function motion(){if(reduced())pause();wake();}
  function snapshot(){remember();return {memory:[...memory],rate};}
  function stop(){
    stopped=true;abort.abort();cancelAnimationFrame(raf);observer.disconnect();scene.stop();
    $('search').setAttribute('aria-label','查找模块');$('search').title='查找模块  /';
  }
  on(range,'input',()=>{pause();seek(Number(range.value)-1,{instant:true});});
  on(range,'pointerdown',pause);
  on(rail,'wheel',e=>{
    if(rail.scrollWidth<=rail.clientWidth||e.ctrlKey||e.metaKey)return;
    holdScroll=performance.now()+1200;
    if(Math.abs(e.deltaX)<Math.abs(e.deltaY)){e.preventDefault();rail.scrollLeft+=e.deltaY;}
  },{passive:false});
  on(rail,'touchstart',()=>{holdScroll=performance.now()+1200;},{passive:true});
  on(document,'visibilitychange',()=>{previous=0;if(!document.hidden)wake();});
  on(document,'keydown',e=>{
    if(open()||e.defaultPrevented||e.metaKey||e.ctrlKey||e.altKey||!book?.beats.length)return;
    const k=e.key;
    if(e.target instanceof HTMLInputElement&&k!=='Escape')return;
    if(k==='Escape'){
      if(playing)pause();else location.hash=graphURL(book.m);
    }else if(k===' '&&!e.target.closest('a,button'))toggle();
    else if(k==='Home'||k==='End'){pause();seek(k==='Home'?0:book.beats.length-1,{instant:true});}
    else if(['ArrowUp','ArrowDown','PageUp','PageDown'].includes(k)||e.shiftKey&&k.startsWith('Arrow')){
      goCard(book.beats[cursor].card+(['ArrowUp','PageUp','ArrowLeft'].includes(k)?-1:1));
    }else if(k==='ArrowLeft'||k==='ArrowRight')advance(k==='ArrowRight'?1:-1);
    else return;
    e.preventDefault();
  });
  const observer=new ResizeObserver(()=>{if(book?.beats.length)panRail(true);});
  observer.observe(rail);
  return {cards:true,update,search,help,selection:()=>book?.m.key,cached:k=>stored?.key===k?stored:null,snapshot,pause,motion,stop};
};
