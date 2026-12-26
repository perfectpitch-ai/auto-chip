// node --test agent-office/test_tower.cjs
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ctx=vm.createContext({URLSearchParams});
for (const file of ['office','skyline','tower']) {
  vm.runInContext(fs.readFileSync(__dirname+'/'+file+'.js','utf8'),ctx);
}
const {towerPlan,towerWindow,towerRect,towerStation,towerMatches,percent,towerRoomRoles,officePlan}=ctx;
const states=['RUNNING','PENDING','WAITING','READY','DONE','SKIPPED','PAUSED','REUSED'];
function seed(count,size) {
  const flows=Array.from({length:count},(_,i)=>({key:'b'+i,run:'r'+i,name:'core_'+i,flow:'collab',status:'RUNNING',
    agents:Array.from({length:size},(_,j)=>({id:'agent'+j,role:j%2 ? 'verification':'design',
      step:j%2 ? '3.2':'3.1', task:'job'+j,attempt:1,status:states[(i*size+j)%states.length]}))}));
  return {flows};
}

test('千席可分在一个或一千个工作流中，单间不超十席，单层不超五间，路径不冲突',()=>{
  for (const [count,size,nFloors] of [[1,1000,20],[10,100,20],[100,10,20],[1000,1,200]]) {
    const plan=towerPlan(seed(count,size));
    assert.equal(plan.floors.length,nFloors);
    assert.equal(plan.agents.length,1000);
    assert.equal(plan.byRoute.size,1000);
    assert.equal(plan.busy,125);
    assert.equal(plan.floors.reduce((a,b)=>a+b.busy,0),125);
    assert.ok(plan.floors.every(f=>f.rooms.length<=5 && f.agents<=50));
    assert.equal(new Set(plan.rooms.map(r=>r.code)).size,plan.rooms.length);
    assert.equal(plan.agents.at(-1).tag,'A1000');
    for (const room of plan.rooms) {
      assert.ok(room.agents.length<=10);
      assert.ok(room.agents.every(a=>a.room.flow===room.flow));
    }
    assert.equal(towerMatches(plan,'a1000','')[0].agent,plan.agents.at(-1));
  }
});

test('一层、两层与超过 20 层时，剖面始终包含目标楼层且无越界',()=>{
  for (const count of [1,2,3,4,20,21,200]) {
    for (let n=1;n<=count;n++) {
      const floors=towerWindow(count,n);
      assert.ok(floors.includes(n));
      assert.equal(floors.length,Math.min(3,count));
      assert.ok(floors.every(f=>f>0 && f<=count));
      for (let row=0;row<floors.length;row++) for (let j=0;j<5;j++) {
        const rect=towerRect(row,j,floors.length);
        assert.ok(rect.x>=0 && rect.x+rect.w<=800 && rect.y>=0 && rect.y+rect.h<=464);
      }
    }
  }
});

test('非整十人数均匀分房，迷你工位和办公室两种布局都不会挤在一起',()=>{
  for (const size of [1,2,3,4,5,6,7,8,9,10,11,17,21,49,51,999,1001]) {
    const plan=towerPlan(seed(1,size));
    assert.equal(plan.agents.length,size);
    assert.equal(plan.rooms.length,Math.ceil(size/10));
    const counts=plan.rooms.map(r=>r.agents.length);
    assert.ok(Math.max(...counts)-Math.min(...counts)<=1);
    for (const room of plan.rooms) {
      const desks=officePlan(towerRoomRoles(room)).desks;
      assert.equal(desks.length,room.agents.length);
      const tile=towerRect(0,1,3);
      const small=room.agents.map((_,i)=>towerStation(tile,i,room.agents.length));
      for (const {u,v} of small) {
        assert.ok(u-12>tile.x && u+12<tile.x+tile.w && v+5<tile.y+tile.h);
        assert.equal(small.filter(s=>s.v===v && Math.abs(s.u-u)<23).length,1);
      }
      for (const d of desks) assert.equal(desks.filter(q=>d.y===q.y && Math.abs(d.x-q.x)<104).length,1);
    }
  }
});

test('同名工作流有独立编号，角色、步骤、运行号和房间号可组合过滤，刷新不改变工位链接',()=>{
  const snap=seed(2,12);
  snap.flows[1].name=snap.flows[0].name;
  const before=towerPlan(snap);
  assert.notEqual(before.rooms[0].label,before.rooms[2].label);
  assert.equal(towerMatches(before,'W002 TB','').length,6);
  assert.equal(towerMatches(before,'W001 RTL','active').length,2);
  assert.equal(towerMatches(before,'01f-a r0','').length,6);
  assert.equal(towerMatches(before,'core_0 job10','').length,2);
  assert.equal(towerMatches(before,'不匹配','').length,0);
  const seat=before.agents[17];
  snap.flows[1].agents[5].status='WAITING';
  const after=towerPlan(snap);
  assert.equal(after.byRoute.get(seat.route).room.code,seat.room.code);
  assert.equal(after.byRoute.get(seat.route).tone,'bad');
  snap.flows[1].run='next';
  assert.ok(!towerPlan(snap).byRoute.has(seat.route));
});

test('同名工位按运行和子模块分开，原运行链接不会落入新子线',()=>{
  const snap=seed(1,1), parent=snap.flows[0];
  parent.flow='hierarchical';
  parent.agents.push({...parent.agents[0],unit:'dma'},{...parent.agents[0],unit:'mux'});
  const plan=towerPlan(snap);
  assert.equal(plan.rooms.length,3);
  assert.equal(plan.byRoute.size,3);
  assert.equal(plan.agents[0].name,'集成设计');
  assert.equal(plan.agents[1].name,'RTL 设计');
  assert.match(plan.agents[1].route,/^#office\/b0\/r0\/dma\/agent0$/);
  const old=plan.agents[1].route;
  parent.agents[1].child_run='new-run';
  assert.equal(towerPlan(snap).byRoute.has(old),false);
});

test('没有 Agent 的工作流、验收失败和子线缺报都能被查找，不伪造正在执行的工位',()=>{
  const snap=seed(5,0);
  const statuses=['NOT_STARTED','UNAVAILABLE','NEEDS_HUMAN','COMPLETE','RUNNING'];
  snap.flows.forEach((f,i)=>f.status=statuses[i]);
  snap.flows[3].verdict='FAIL';
  snap.flows[4].missing_units=1;
  const p=towerPlan(snap);
  assert.equal(p.agents.length,0);
  assert.equal(p.alerts,4);
  assert.equal(p.busy,0);
  assert.equal(towerMatches(p,'','alert').length,4);
  assert.equal(towerMatches(p,'','active').length,0);
  assert.equal(towerMatches(p,'W001','').length,1);
});

test('工位数、执行数和告警工作流数分开统计，同一流多次失败只记一条流',()=>{
  const snap=seed(1,8);
  snap.flows[0].agents[1].status='INFRA_ERROR';
  snap.flows[0].agents[4].status='FAIL';
  const p=towerPlan(snap);
  assert.equal(p.alerts,1);
  assert.equal(p.busy,1);
  assert.equal(p.rooms[0].bad,3);
  assert.equal(towerMatches(p,'','alert').length,3);
  assert.equal(towerMatches(p,'','wait').length,1);
  assert.equal(towerRoomRoles(p.rooms[0]).filter(a=>a.current.tone==='active').length,1);
  assert.equal(p.rooms[0].focus.tone,'bad');
});

test('执行进度保留失败结论。未知分母不显示虚假百分比',()=>{
  const snap=seed(1,3), f=snap.flows[0];
  f.total=f.done=5;
  f.verdict='FAIL';
  f.status='COMPLETE';
  const plan=towerPlan(snap);
  assert.equal(percent(plan.flows[0]),'100%');
  assert.equal(plan.alerts,1);
  assert.equal(percent({done:0,total:0}),'—');
  assert.equal(percent({done:999,total:1000}),'99%');
});

test('工具异常计入流程告警，工具本身不占用工位',()=>{
  const snap=seed(1,1);
  snap.flows[0].gates=[{id:'3.4',role:'eda',status:'FAIL'}];
  const plan=towerPlan(snap);
  assert.equal(plan.alerts,1);
  assert.equal(plan.rooms[0].tone,'bad');
  assert.equal(plan.agents.length,1);
  assert.equal(plan.floors[0].bad,1);
});
