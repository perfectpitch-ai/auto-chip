'use strict';

const nodeRoles = {
  input_check:['输入检查','#5de4d0'], planner:['模块拆分','#79d49b'], criteria:['必测场景','#b699ff'],
  design:['RTL 设计','#63c7ff'], verification:['TB 验证','#ffbc74'],
  debug:['Debug','#ff809b'], auditor:['独立审查','#5ae2b3'], mutants:['变异方案','#e49afc'],
  gpt:['GPT','#7be3bf'], gemini:['Gemini','#a8afff'], eda:['EDA 工具','#49dbe3'],
  scheduler:['调度器','#92afdc'], judge:['独立判断','#c392f9'], final:['全量终检','#9fdc73'],
  designReview:['设计评审组','#9eabff'], verifyReview:['验证评审组','#ed9fdb'], resultReview:['结果评审组','#5edab4'],
};
function nodeRole(id, view) {
  const [name, color] = nodeRoles[id] || nodeRoles.scheduler;
  const scoped = {design:'集成设计',verification:'黑盒验证',auditor:'顶层总审查'};
  return {id, name:view.flow==='hierarchical' && scoped[id] || name, color};
}

const roomSize=10, floorSize=5, matrixRows=20;
const towerStatus={RUNNING:'执行中',PAUSED:'已暂停',WAITING:'待人工',READY:'待执行',PENDING:'待命',
  AWAITING_PEER:'等对侧',SKIPPED:'跳过',REUSED:'已复用',DONE:'已完成',BLOCKED:'受阻',
  FAIL:'未通过',INFRA_ERROR:'环境异常',UNAVAILABLE:'失联'};
const floorLabel=n=>String(n).padStart(2,'0')+'F';
const towerNumber=n=>'A'+String(n).padStart(4,'0');
const roomLettersCode='ABCDE';
function towerTone(status) {
  if (status==='RUNNING') return 'active';
  if (['WAITING','BLOCKED','FAIL','INFRA_ERROR','UNAVAILABLE'].includes(status)) return 'bad';
  if (['PAUSED','AWAITING_PEER'].includes(status)) return 'wait';
  if (['DONE','REUSED'].includes(status)) return 'done';
  return 'off';
}

function towerRole(agent,flow) {
  const known=Object.hasOwn(nodeRoles,agent.role);
  const actor=known ? agent.role:'agent';
  const role=known ? nodeRole(actor,agent.unit ? {flow:'collab'} : flow) :
    {name:'Agent',color:'#97c6ff'};
  if (actor.endsWith('Review')) role.name=role.name.replace('组','')+(agent.task.match(/\.r(\d+)$/)?.[1] || '');
  if (flow.flow==='classic' && ['2.1','2.2'].includes(agent.step)) {
    role.name=actor==='design' ? '设计方案':'验证方案';
  }
  return {actor,name:role.name,color:role.color};
}

function nodeTitle(a,role) {
  const title={'2.1':'设计方案','2.2':'验证方案','2.3.request':'验证提需','2.3.offer':'设计回应',
    '2.3.confirm':'验证确认','2.3.judge':'接口独立判断','3.5.check':'验证归因',
    '3.plan.gpt':'GPT 方案评审','3.plan.gemini':'Gemini 方案评审',
    '3.exit.gpt':'GPT 出口校验','3.exit.gemini':'Gemini 出口校验'};
  return Object.hasOwn(title,a.task) ? title[a.task]:role.name;
}

function towerHealth(flow) {
  if (flow.status==='UNAVAILABLE') return '检查点失联';
  if (flow.missing_units) return flow.missing_units+' 条子线未同步';
  if (flow.verdict==='FAIL') return '验收未通过';
  if (flow.status==='NEEDS_HUMAN') return '待人工处理';
  return '';
}

function towerSeatRoute(flow,seat) {
  const parts=[flow.key,flow.run || '-',seat.unit || '-',seat.id];
  if (flow.epoch || seat.child_run) parts.push(flow.epoch || 0,seat.revision || 0,seat.child_run || '-');
  return '#office/'+parts.map(encodeURIComponent).join('/');
}

// 每个 Agent 任务一个独立工位。状态变化、筛选、巡楼都不重排房间。
// 大楼里用 A0001 作为本次布局的门牌索引，深链接和手动选择始终按真实运行和任务匹配。
function towerPlan(snapshot) {
  const rooms=[],agents=[],floors=[],byRoute=new Map(),flows=[];
  let busy=0,alerts=0;
  const names=new Map();
  for (const source of snapshot.flows) names.set(source.name,(names.get(source.name) || 0)+1);
  for (const source of snapshot.flows) {
    const ref='W'+String(flows.length+1).padStart(3,'0');
    const flow={...source,ref,agents:[],rooms:[],problem:towerHealth(source),busy:0};
    flows.push(flow);
    const groups=new Map([['',[]]]);
    for (const a of source.agents) {
      const scope=a.unit || '';
      if (!groups.has(scope)) groups.set(scope,[]);
      groups.get(scope).push(a);
    }
    for (const [unit,people] of groups) {
      const count=Math.max(1,Math.ceil(people.length/roomSize));
      const boundary=j=>Math.ceil(j*people.length/count);
      for (let i=0;i<count;i++) {
        const number=rooms.length, floor=1+Math.floor(number/floorSize), col=number%floorSize;
        const prefix=names.get(source.name)>1 ? ref+' · ':'';
        const label=prefix+(unit || source.name)+(count>1 ? ' · '+(i+1):'');
        const room={flow,unit,label,paint:(number+Math.floor(number/floorSize)*2)%5,
          floor,col,index:number,code:floorLabel(floor)+'-'+roomLettersCode[col],agents:[],busy:0,bad:0,wait:0,done:0};
        if (!col) floors.push({number:floor,rooms:[],busy:0,bad:0,agents:0});
        const level=floors.at(-1);
        rooms.push(room); flow.rooms.push(room); level.rooms.push(room);
        for (const a of people.slice(boundary(i),boundary(i+1))) {
          const role=towerRole(a,flow);
          const number=agents.length+1;
          const seat={...a,...role,number,tag:towerNumber(number),tone:a.activity==='error' ? 'bad':towerTone(a.status),
            title:nodeTitle(a,role),label:a.activity && a.status==='RUNNING' ? phases[a.activity] || '执行中':towerStatus[a.status] || a.status,route:towerSeatRoute(flow,a),room};
          seat.search=[seat.tag,seat.name,a.role,a.task,a.step,a.id,room.code,flow.ref,flow.name,unit,flow.run,flow.flow,flow.project,seat.title]
            .join(' ').toLowerCase();
          if (seat.status==='RUNNING') { room.busy++; flow.busy++; busy++; }
          if (seat.tone==='bad') room.bad++;
          if (seat.tone==='wait') room.wait++;
          if (seat.tone==='done') room.done++;
          room.agents.push(seat); flow.agents.push(seat); agents.push(seat);
          byRoute.set(seat.route,seat);
        }
        room.problem=flow.rooms.length===1 ? flow.problem:'';
        room.tone=room.bad || room.problem ? 'bad' : room.busy ? 'active' : room.wait ? 'wait' :
          room.done && room.agents.every(a=>a.tone==='done' || a.status==='SKIPPED') ? 'done':'off';
        level.agents+=room.agents.length;
        level.busy+=room.busy;
        if (room.tone==='bad') level.bad++;
        room.focus=room.agents.find(a=>a.tone==='bad') || room.agents.find(a=>a.tone==='active') ||
          room.agents.find(a=>a.tone==='wait') || room.agents[0];
      }
    }
    flow.alert=!!flow.problem || flow.rooms.some(room=>room.bad) || !!flow.gates?.some(g=>towerTone(g.status)==='bad');
    if (!flow.problem && flow.gates?.some(g=>towerTone(g.status)==='bad')) {
      flow.problem=flow.rooms[0].problem='工具或调度步骤异常';
      if (flow.rooms[0].tone!=='bad') floors[flow.rooms[0].floor-1].bad++;
      flow.rooms[0].tone='bad';
    }
    if (flow.alert) alerts++;
  }
  return {rooms,agents,floors,flows,byRoute,busy,alerts};
}

function towerMatches(plan,query,filter) {
  const tokens=query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const result=[];
  const exactFlow=tokens.find(t=>/^w[0-9]{3,}$/.test(t));
  for (const flow of plan.flows) {
    if (exactFlow && flow.ref.toLowerCase()!==exactFlow) continue;
    const ordinary=flow.agents.filter(a=>tokens.every(t=>a.search.includes(t)) &&
      (!filter || (filter==='alert' ? a.tone==='bad':a.tone===filter)));
    if ((!flow.agents.length || flow.problem && filter==='alert' && !ordinary.length) &&
        (!filter || filter==='alert' && flow.alert) &&
        tokens.every(t=>[flow.ref,flow.name,flow.run,flow.flow,flow.rooms[0].code].join(' ').toLowerCase().includes(t))) {
      result.push({room:flow.rooms[0],flow});
    }
    for (const a of ordinary) result.push({room:a.room,agent:a,flow});
  }
  if (tokens.length===1) {
    const exact=result.findIndex(r=>r.agent?.tag.toLowerCase()===tokens[0]);
    if (exact>0) result.unshift(...result.splice(exact,1));
  }
  return result;
}

function percent(flow) {
  return flow.total ? Math.floor(flow.done*100/flow.total)+'%':'—';
}

function taskMeter(flow) {
  const bar=el('span','tw-meter');
  const fill=el('i');
  fill.style.width=flow.total ? percent(flow):'0%';
  bar.append(fill);
  bar.title=flow.done+' / '+flow.total+' 个任务已结束';
  return bar;
}

function towerRoomRoles(room) {
  return room.agents.map(a=>{
    const node={id:a.id,title:a.tag+' · '+a.task+' · '+a.title};
    const action=a.tone==='active' ? a.activity || 'processing':a.tone==='bad' ? 'error':'';
    return {id:a.id,actor:a.actor,color:a.color,name:a.name,current:{node,status:a.status,label:a.label,tone:a.tone,action}};
  });
}

function createTower(fleet) {
  const root=$('tower'), get=id=>$('tw-'+id), query=get('query'), filter=get('filter');
  const list=get('list'), stops=get('stops'), modes=get('modes');
  const scene=createSkyline(get('pixels'));
  let plan, selected, floor=1, mode='section', page=0, dark=false, paused=false;
  let tour, stale=false, matching=null, painted='';
  let delayedRoute='', initialized=false, directory=false;
  let lastFrame='',lastFloor=0;
  let lastSeat='';
  const office=createOffice(id=>{
    const seat=selected?.room.agents.find(a=>a.id===id);
    if (seat) enter(seat,true);
  },options=>{
    dark=options.night;
    paused=options.paused;
    fleet.pause(paused);
    if (paused) endTour();
    if (plan) drawScene();
  });

  function signal(type) {
    const dot=el('i','tw-signal');
    dot.dataset.tone=type;
    return dot;
  }
  function button(cls,fn,title='') {
    const b=el('button',cls);
    b.onclick=fn;
    if (title) b.title=title;
    return b;
  }
  function stable(target,items) {
    const focused=target.contains(document.activeElement) && document.activeElement.dataset.keep;
    const scroll=target.scrollTop, left=target.scrollLeft;
    target.replaceChildren(...items);
    if (focused) [...target.querySelectorAll('[data-keep]')].find(b=>b.dataset.keep===focused)?.focus({preventScroll:true});
    target.scrollTop=scroll;
    target.scrollLeft=left;
  }
  function statusText(room) {
    if (room.problem) return room.problem;
    if (room.bad) return room.bad+' 席需关注';
    if (room.busy) return room.busy+' 席执行中';
    if (room.wait) return room.wait+' 席等候';
    if (!room.agents.length) return labels[room.flow.status] || '暂无工位';
    if (room.tone==='done') return '已完成';
    return '待命';
  }
  function resetFilter() {
    query.value=filter.value='';
    directory=false;
    page=0;
    matching=null;
    list.scrollTop=0;
  }
  function setFilter(value) {
    endTour();
    if (selected) back(false);
    resetFilter();
    directory=value==='flows' || value==='alert';
    filter.value=value==='flows' ? '':value;
    draw();
  }
  function summary() {
    const totals=[];
    const fmt=n=>n.toLocaleString('en-US');
    function stat(name,value,tone,key) {
      const pressed=key==='flows' ? directory && !filter.value : filter.value===key;
      const item=key ? button('tw-count',()=>setFilter(pressed ? '':key),key==='flows' ? '打开工作流目录':'筛选'+name) :
        el('div','tw-count');
      item.append(el('b','',fmt(value)),el('span','',name));
      if (tone) item.dataset.tone=tone;
      if (key) {
        item.dataset.keep=key;
        item.setAttribute('aria-pressed',pressed);
      }
      totals.push(item);
    }
    stat('工作流',plan.flows.length,'','flows');
    stat('楼层',plan.floors.length);
    stat('办公室',plan.rooms.length);
    stat('Agent 节点',plan.agents.length);
    stat('执行中',plan.busy,'active','active');
    stat('需关注的流',plan.alerts,'bad','alert');
    stable(get('totals'),totals);
    const demos=plan.flows.filter(f=>f.demo).length;
    get('demo').hidden=!demos;
    get('demo').textContent=demos===plan.flows.length ? '模拟数据':'含 '+demos+' 条模拟流';
    get('address').textContent=selected ?
      selected.room.code+'  /  '+selected.room.label+'  /  '+selected.tag :
      plan.floors.length+' 层 · 每层 5 间 · 每间最多 10 席';
    get('address').title=get('address').textContent;
    get('title').textContent=selected ? 'Agent 办公室':'研发大楼';
    const focus=selected?.room.flow;
    const totalsForProgress=focus || plan.flows.reduce((c,f)=>({done:c.done+f.done,total:c.total+f.total}),{done:0,total:0});
    const progress=get('progress');
    progress.replaceChildren(el('strong','',focus ? focus.ref+' 进度':'全楼进度'),taskMeter(totalsForProgress),
      el('span','',totalsForProgress.done+' / '+totalsForProgress.total+' 任务'),el('b','',percent(totalsForProgress)));
    progress.title='已结束任务数 / 非跳过任务数，含工具与调度步骤。验收结果单独显示。';
    if (selected) lastSeat=selected.route;
    document.title=get('title').textContent+' · Auto-Chip';
    for (const tab of $('views').children) {
      if ((tab.id==='office-nav')===!!selected) tab.setAttribute('aria-current','page');
      else tab.removeAttribute('aria-current');
    }
  }
  function legend() {
    const key=el('div','tw-key');
    for (const [tone,text] of [['active','执行'],['bad','关注'],['wait','等候'],['done','完成'],['off','待命']]) {
      const item=el('span'); item.append(signal(tone),text); key.append(item);
    }
    return key;
  }
  function lights(room) {
    const strip=el('span','tw-lights');
    for (const a of room.agents) {
      const cell=signal(a.tone);
      cell.title=a.tag+' · '+a.name+' · '+a.label;
      cell.dataset.lamp=a.tag;
      strip.append(cell);
    }
    return strip;
  }
  function showFloor(n,focus=false) {
    endTour();
    if (!plan || !plan.floors[n-1]) return;
    delayedRoute='';
    notification();
    if (selected) back(false);
    floor=n;
    resetFilter();
    draw();
    if (focus) stops.querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
  }
  function lift() {
    const levels=[];
    for (const level of [...plan.floors].reverse()) {
      const b=button('tw-stop',()=>showFloor(level.number,true),floorLabel(level.number)+' · '+level.busy+' 席执行中 · '+level.bad+' 间需关注');
      b.dataset.keep=level.number;
      b.setAttribute('aria-label',b.title);
      b.setAttribute('aria-pressed',level.number===floor);
      const windows=el('span','tw-windows');
      for (const room of level.rooms) windows.append(signal(room.tone));
      b.append(el('b','',floorLabel(level.number)),windows);
      levels.push(b);
    }
    stable(stops,levels);
    const current=stops.querySelector('[aria-pressed=true]');
    if (current) {
      if (current.offsetTop<stops.scrollTop || current.offsetTop+current.offsetHeight>stops.scrollTop+stops.clientHeight)
        stops.scrollTop=current.offsetTop-(stops.clientHeight-current.offsetHeight)/2;
      if (current.offsetLeft<stops.scrollLeft || current.offsetLeft+current.offsetWidth>stops.scrollLeft+stops.clientWidth)
        stops.scrollLeft=current.offsetLeft-(stops.clientWidth-current.offsetWidth)/2;
    }
  }
  function openRoom(room) {
    if (room.focus) enter(matching?.get(room) || room.focus);
    else showFloor(room.floor);
  }
  function roomButton(room,cls) {
    const b=button(cls,e=>{
      const seat=e.target.dataset.lamp && room.agents.find(a=>a.tag===e.target.dataset.lamp);
      if (seat) enter(seat);
      else openRoom(room);
    },room.code+' · '+room.label+' · '+statusText(room)+' · '+percent(room.flow));
    b.dataset.tone=room.tone;
    b.dataset.room=room.code;
    b.dataset.keep=room.code;
    b.classList.toggle('tw-muted',!!matching && !matching.has(room));
    b.setAttribute('aria-label',b.title);
    return b;
  }
  function enter(seat,replace=false,auto=false) {
    if (!auto) endTour();
    delayedRoute='';
    if (seat.room.flow.status==='UNAVAILABLE') return;
    if (replace || selected) {
      history.replaceState(null,'',seat.route);
      route();
    } else location.hash=seat.route;
  }
  function back(redraw=true) {
    endTour();
    history.replaceState(null,'','#tower');
    selected=null;
    if (redraw) draw();
  }
  function endTour() {
    clearInterval(tour);
    tour=null;
    const b=get('tour');
    b.setAttribute('aria-pressed','false');
    b.replaceChildren(icon('cycle'),el('span','','自动巡楼'));
  }
  function tourStep() {
    if (document.hidden || stale || !plan) return;
    const index=selected ? selected.room.index+1 : (floor-1)*floorSize;
    const rooms=plan.rooms.filter(r=>r.focus && r.flow.status!=='UNAVAILABLE' &&
      (matching ? matching.has(r) : r.busy || r.bad));
    if (!rooms.length) { endTour(); return; }
    const next=rooms.find(r=>r.index>=index) || rooms[0];
    const who=matching?.get(next) || next.focus;
    enter(who,true,true);
  }
  get('tour').onclick=()=>{
    if (tour) return endTour();
    tour=setInterval(tourStep,6000);
    get('tour').setAttribute('aria-pressed','true');
    get('tour').replaceChildren(icon('stop'),el('span','','停止巡楼'));
    tourStep();
  };
  endTour();
  function drawScene() {
    const room=selected?.room;
    const matrix=!room && mode==='all';
    get('room').hidden=!room;
    get('slice').hidden=!!room || matrix;
    get('matrix').hidden=!matrix;
    get('lift').hidden=!!room;
    modes.hidden=!!room;
    get('back').hidden=!room;
    get('section').setAttribute('aria-pressed',!matrix);
    get('all').setAttribute('aria-pressed',matrix);
    root.dataset.view=room ? 'room':mode;
    if (room || matrix) scene.stop();
    if (room) {
      const roles=towerRoomRoles(room);
      office.show({run_id:room.flow.key+'/'+room.flow.run+'/'+room.unit,door:room.code,paint:room.paint},roles,selected.id,true);
      return;
    }
    office.hide();
    if (matrix) { showMatrix(); return; }
    const rows=towerWindow(plan.floors.length,floor).map(n=>plan.floors[n-1]);
    scene.show(rows,floor,dark,paused || stale || document.hidden);
    const doors=[];
    const position=(b,x,y,w,h)=>{
      const geom=towerGeometry;
      b.style.left=x/geom.width*100+'%'; b.style.top=y/geom.height*100+'%';
      b.style.width=w/geom.width*100+'%'; b.style.height=h/geom.height*100+'%';
      doors.push(b);
    };
    rows.forEach((level,i)=>{
      const number=level.number;
      const label=button('tw-level',()=>showFloor(number),'查看 '+floorLabel(number));
      label.textContent=floorLabel(number);
      label.setAttribute('aria-pressed',floor===number);
      label.dataset.keep='floor'+number;
      position(label,35,towerRect(i,0,rows.length).y+2,39,21);
      level.rooms.forEach(room=>{
        const {x,y,w,h}=towerRect(i,room.col,rows.length);
        const b=roomButton(room,'tw-door');
        const name=el('span','tw-plaque');
        name.append(signal(room.tone),el('b','',room.label),el('small','',roomLettersCode[room.col]),
          el('em','',percent(room.flow)));
        b.append(name,taskMeter(room.flow));
        position(b,x+2,y+2,w-4,h-8);
      });
    });
    stable(get('doors'),doors);
  }
  function showMatrix() {
    const items=[],start=Math.floor((floor-1)/matrixRows)*matrixRows;
    const floors=plan.floors.slice(start,start+matrixRows).reverse();
    const head=el('div','tw-mx-head');
    head.append(el('span','',floorLabel(start+1)+' – '+floorLabel(start+floors.length)),legend());
    items.push(head);
    const table=el('div','tw-mx-body');
    for (const level of floors) {
      const row=el('div','tw-mx-row');
      if (level.number===floor) row.classList.add('selected');
      const num=button('tw-mx-level',()=>showFloor(level.number));
      num.textContent=floorLabel(level.number);
      num.dataset.keep='floor'+level.number;
      row.append(num);
      for (const room of level.rooms) {
        const b=roomButton(room,'tw-mx-room');
        b.append(el('span','tw-letter',roomLettersCode[room.col]),lights(room));
        if (room.problem) b.append(el('b','','!'));
        row.append(b);
      }
      table.append(row);
    }
    items.push(table);
    stable(get('matrix'),items);
  }
  function floorList(level) {
    const content=[];
    get('heading').textContent=floorLabel(floor)+' · 办公室';
    const caption=el('div','tw-load');
    caption.append(el('span','',level.busy+' / '+level.agents+' 席执行中'),
      el('span','',level.bad ? level.bad+' 间需关注':level.rooms.length+' 间办公室'));
    content.push(caption);
    for (const room of level.rooms) {
      const b=roomButton(room,'tw-room-card');
      const name=el('div','tw-room-name');
      name.append(el('small','',roomLettersCode[room.col]),el('b','',room.label),icon('arrow'));
      const state=el('div','tw-room-data');
      state.append(lights(room),el('span','',statusText(room)+' · '+percent(room.flow)));
      b.append(name,state,taskMeter(room.flow));
      if (room.unit) b.append(el('small','tw-parent',room.flow.name));
      content.push(b);
    }
    content.push(legend());
    if (level.rooms.length<2) {
      content.push(el('p','tw-note','每个工位对应一个 Agent 任务。执行中按检查点统计，工具和调度器不占席。'));
    }
    return content;
  }
  function seatButton(agent,searching) {
    const b=button('tw-person',()=>enter(agent),agent.room.label+' · '+agent.tag+' · '+agent.task);
    b.dataset.tone=agent.tone;
    b.dataset.keep=agent.route;
    b.dataset.agent=agent.tag;
    b.setAttribute('aria-pressed',selected===agent);
    const left=el('div','tw-person-label');
    const name=el('b','',agent.title);
    name.prepend(el('small','',agent.tag));
    left.append(name);
    if (searching) left.append(el('span','',agent.room.code+' · '+agent.room.label));
    b.append(signal(agent.tone),left,el('em','',agent.label));
    return b;
  }
  function roomList() {
    const room=selected.room,flow=room.flow;
    get('heading').textContent=room.code+' · '+room.label;
    const title=el('div','tw-focus');
    title.style.setProperty('--role',selected.color);
    title.dataset.tone=selected.tone;
    const head=el('div','tw-person-head');
    head.append(officeAvatar({id:selected.actor,color:selected.color}));
    const text=el('div');
    text.append(el('small','',selected.tag+' · '+selected.label),el('b','',selected.name));
    head.append(text);
    const subtitle=el('div','tw-sub');
    subtitle.textContent=flow.name+(room.unit ? ' / '+room.unit:'')+' · '+(flow.flow || '工作流');
    title.append(head,subtitle,el('div','tw-ref','任务 '+selected.task+' · 第 '+selected.attempt+' 次尝试'));
    if (selected.title!==selected.name) title.append(el('div','tw-ref',selected.title));
    if (flow.run) title.append(el('div','tw-ref',flow.run));
    if (flow.problem) title.append(el('div','tw-problem',flow.problem));
    title.append(taskMeter(flow),el('div','tw-ref',flow.done+' / '+flow.total+' 任务 · '+percent(flow)+
      (flow.verdict==='PASS' ? ' · 验收通过':'')));
    const count=el('p','tw-other','本室工位 · '+room.busy+' / '+room.agents.length+' 执行中');
    return [title,count,...room.agents.map(a=>seatButton(a,false))];
  }
  function pager(index,pages,handler) {
    const bar=get('pager');
    bar.hidden=pages<=1;
    if (bar.hidden) return;
    const prev=button('',()=>handler(index-1)), next=button('',()=>handler(index+1));
    prev.textContent='上一页'; next.textContent='下一页';
    prev.disabled=index<=0; next.disabled=index>=pages-1;
    prev.dataset.keep='prev'; next.dataset.keep='next';
    stable(bar,[prev,el('span','',(index+1)+' / '+pages),next]);
  }
  function catalogue(rows) {
    const byFlow=new Map();
    for (const row of rows) if (!byFlow.has(row.flow)) byFlow.set(row.flow,row);
    const size=8,pages=Math.ceil(byFlow.size/size);
    page=Math.min(page,Math.max(0,pages-1));
    pager(page,pages,n=>{ page=n; list.scrollTop=0; draw(); });
    get('heading').textContent=(filter.value==='alert' ? '需关注':'工作流')+' · '+byFlow.size;
    if (!byFlow.size) return [el('p','tw-note','没有符合条件的工作流。')];
    return [...byFlow].slice(page*size,page*size+size).map(([flow,row])=>{
      const first=flow.rooms[0], last=flow.rooms.at(-1);
      const address=first===last ? first.code:first.code+' – '+last.code;
      const buttonTitle=flow.name+' · '+flow.run+' · '+address;
      const b=button('tw-catalogue',()=>{
        const room=flow.rooms.find(r=>r.bad) || flow.rooms.find(r=>r.busy) || first;
        if (query.value || filter.value) {
          if (row.agent) enter(row.agent);
          else openRoom(row.room);
        } else if (room.focus) enter(room.focus);
        else openRoom(first);
      },buttonTitle);
      b.dataset.keep=flow.key;
      b.dataset.flow=flow.ref;
      b.dataset.tone=flow.alert ? 'bad':flow.busy ? 'active':flow.status==='COMPLETE' ? 'done':'off';
      const line=el('div','tw-room-name');
      line.append(signal(b.dataset.tone),el('b','',flow.name),el('small','',flow.ref));
      const job=el('div','tw-room-data');
      job.append(el('small','',address),
        el('span','',flow.problem || (flow.alert ? '工位需关注' : flow.busy+'/'+flow.agents.length+' 执行中')));
      b.append(line,el('div','tw-run',flow.run || labels[flow.status] || '未同步'),job,taskMeter(flow),
        el('div','tw-ref',flow.done+' / '+flow.total+' 任务 · '+percent(flow)));
      return b;
    });
  }
  function results(rows) {
    const size=10,pages=Math.ceil(rows.length/size);
    page=Math.min(page,Math.max(0,pages-1));
    pager(page,pages,n=>{ page=n; list.scrollTop=0; draw(); });
    get('heading').textContent='全楼匹配 · '+rows.length;
    if (!rows.length) return [el('p','tw-note','没有匹配项。换个关键词，或清除状态筛选。')];
    return rows.slice(page*size,page*size+size).map(row=>{
      if (row.agent) return seatButton(row.agent,true);
      const b=roomButton(row.room,'tw-room-card');
      b.append(el('b','',row.flow.name),el('div','tw-problem',statusText(row.room)));
      return b;
    });
  }
  function drawList() {
    const editing=!!query.value.trim() || !!filter.value;
    matching=null;
    get('clear').hidden=!editing;
    get('index').hidden=editing || !!selected;
    get('index').textContent=directory ? '返回楼层':'工作流';
    get('pager').hidden=true;
    root.classList.toggle('tw-searching',(editing || directory) && !selected);
    const rows=editing || directory ? towerMatches(plan,query.value,filter.value) : [];
    if (editing) {
      matching=new Map();
      for (const r of rows) if (!matching.has(r.room)) matching.set(r.room,r.agent);
    }
    const items=selected ? roomList() : directory ? catalogue(rows) : editing ? results(rows):floorList(plan.floors[floor-1]);
    const key=((editing || directory) && !selected ? 'query':selected ? 'room/'+selected.room.code : 'floor/'+floor)+'/'+page;
    stable(list,items);
    if (painted!==key) list.scrollTop=0;
    painted=key;
  }
  function controls() {
    const room=selected?.room, matrix=mode==='all' && !room;
    const pos=room ? room.index+1 : matrix ? Math.ceil(floor/matrixRows):floor;
    const count=room ? plan.rooms.length:matrix ? Math.ceil(plan.floors.length/matrixRows):plan.floors.length;
    const unit=room ? '间':matrix ? '页':'层';
    const prev=get('prev'),next=get('next');
    prev.title='上一'+unit; next.title='下一'+unit;
    prev.setAttribute('aria-label',prev.title);
    next.setAttribute('aria-label',next.title);
    prev.disabled=room ? !plan.rooms.slice(0,room.index).some(r=>r.focus):pos===1;
    next.disabled=room ? !plan.rooms.slice(room.index+1).some(r=>r.focus):pos===count;
    get('position').textContent=room ? room.code+' · '+room.label : matrix ?
      count===1 ? '全楼工位图' : '第 '+pos+' / '+count+' 页' : floorLabel(floor)+' / '+floorLabel(count);
    get('tip').textContent=room ? '点工位查看任务 · Esc 返回' :
      matrix ? '一灯一席 · 点灯定位工位':'点办公室进入 · ↑ ↓ 切换楼层';
    get('tour').disabled=stale || !plan.rooms.some(r=>r.focus && r.flow.status!=='UNAVAILABLE' &&
      (matching ? matching.has(r) : r.busy || r.bad));
    if (get('tour').disabled && tour) endTour();
  }
  function draw() {
    if (!plan) return;
    floor=Math.max(1,Math.min(plan.floors.length,floor));
    summary();
    drawList();
    drawScene();
    if (!selected) lift();
    controls();
    const frame=selected ? 'room'+selected.room.index : mode+floor;
    if (lastFrame && lastFrame!==frame && !paused && !reduced.matches && !stale) {
      const target=get(selected ? 'scene':mode==='all' ? 'matrix':'city');
      const from=selected ? 'scale(.97)' : 'translateY('+(floor<lastFloor ? -13:13)+'px)';
      target.animate([{opacity:.65,transform:from},{opacity:1,transform:'none'}],
        {duration:220,easing:'cubic-bezier(.19,.8,.34,1)'});
    }
    lastFrame=frame; lastFloor=floor;
  }
  function notify(message) {
    const banner=get('warning');
    banner.hidden=!message;
    banner.textContent=message;
  }
  function route() {
    if (!plan) return;
    const previous=selected;
    selected=plan.byRoute.get(location.hash);
    if (location.hash==='#office') {
      const first=plan.rooms.find(r=>r.floor===floor && r.focus) || plan.rooms.find(r=>r.focus);
      selected=plan.byRoute.get(lastSeat) || first?.focus;
      if (selected) history.replaceState(null,'',selected.route);
      else {history.replaceState(null,'','#tower');delayedRoute='当前没有已登记的 Agent 节点。';}
    }
    if (selected) { floor=selected.room.floor; fleet.focus(); }
    else if (location.hash && location.hash!=='#tower') {
      endTour();
      history.replaceState(null,'','#tower');
      delayedRoute='原工位已退出或对应运行已更换，已返回大楼。';
    }
    notification();
    draw();
    // 同一房间连续两次快照中，依赖完成且下游开始时才播放交接动画。
    if (selected && previous?.route===selected.route && previous!==selected && !stale && !paused) {
      const before=new Map(previous.room.agents.map(a=>[a.id,a]));
      const moves=[];
      for (const a of selected.room.agents) {
        if (a.status!=='RUNNING' || before.get(a.id)?.status==='RUNNING') continue;
        for (const dep of a.deps || []) if (before.get(dep)?.status==='RUNNING' &&
            selected.room.agents.some(b=>b.id===dep && b.tone==='done')) moves.push({source:dep,target:a.id});
      }
      if (moves.length) office.transfer(moves,towerRoomRoles(selected.room));
    }
  }
  function notification() {
    const lost=plan?.flows.filter(f=>f.status==='UNAVAILABLE').length || 0;
    const units=plan?.flows.reduce((n,f)=>n+f.missing_units,0) || 0;
    const warning=[lost && lost+' 条工作流失联',units && units+' 条子线未同步'].filter(Boolean);
    notify(stale ? '暂时无法读取大楼状态，正在重试。'+(plan ? '画面和统计已停在上次快照。':'') :
      warning.length ? warning.join('，')+'，相关工位暂不计入统计。':delayedRoute);
  }
  function move(dir) {
    if (!plan) return;
    if (selected) {
      const i=selected.room.index;
      for (let j=i+dir;plan.rooms[j];j+=dir) {
        if (plan.rooms[j].focus) return enter(plan.rooms[j].focus);
      }
      return;
    }
    const next=mode==='section' ? floor+dir : (Math.floor((floor-1)/matrixRows)+dir)*matrixRows+1;
    showFloor(next);
  }
  get('next').onclick=()=>move(1);
  get('prev').onclick=()=>move(-1);
  get('section').onclick=()=>{ mode='section'; draw(); };
  get('all').onclick=()=>{ mode='all'; draw(); };
  get('back').onclick=()=>back();
  get('index').onclick=()=>setFilter(directory ? '':'flows');
  get('clear').onclick=()=>{ resetFilter(); draw(); };
  const edit=()=>{
    endTour();
    if (selected) back(false);
    page=0;
    list.scrollTop=0;
    draw();
  };
  query.oninput=filter.onchange=edit;
  query.onkeydown=e=>{
    if (e.isComposing) return;
    if (e.key==='Enter' && matching && !selected) { e.preventDefault(); list.querySelector('button')?.click(); query.blur(); }
    if (e.key==='ArrowDown' && matching && !selected) { e.preventDefault(); list.querySelector('button')?.focus(); }
  };
  document.addEventListener('keydown',e=>{
    if (!plan || e.isComposing || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
    if (e.key==='Escape') {
      e.preventDefault();
      if (tour) endTour();
      else if (selected) back();
      else if (query.value || filter.value || directory) { resetFilter(); draw(); }
      else query.blur();
      return;
    }
    if (e.target.closest('input,select')) return;
    if (e.key==='/') { e.preventDefault(); query.focus(); query.select(); }
    if (['ArrowUp','ArrowDown'].includes(e.key)) {
      e.preventDefault();
      const dir=e.key==='ArrowUp' ? 1:-1;
      if (list.contains(e.target)) {
        const target=dir>0 ? e.target.previousElementSibling : e.target.nextElementSibling;
        if (target?.matches('button')) target.focus();
      } else if (!selected) showFloor(floor+dir,true);
    }
    if (e.key==='ArrowRight' || e.key==='ArrowLeft') {
      e.preventDefault(); move(e.key==='ArrowRight' ? 1:-1);
    }
  });

  document.addEventListener('visibilitychange',()=>{
    if (!plan) return;
    if (document.hidden) scene.stop();
    else if (plan && !stale) drawScene();
  });
  function reset() {
    endTour();
    resetFilter();
    initialized=false;
    delayedRoute='';
    lastSeat='';selected=plan=null;
  }
  function update(next,offline,reason) {
    document.title='研发大楼 · Auto-Chip';
    if (reason==='route' || reason==='enter') { endTour(); delayedRoute=''; }
    plan=next;
    stale=offline;
    if (stale) {
      endTour();
      scene.stop();
      notification();
      if (plan) controls();
      if (reason==='offline') return;
    }
    if (!plan) { if (!stale) notify('正在读取大楼状态…'); return; }
    if (!initialized) { floor=plan.floors.length; initialized=true; }
    route();
  }
  return {update,reset,focus:()=>selected};
}
