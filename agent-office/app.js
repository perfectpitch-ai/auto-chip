'use strict';

const $ = id => document.getElementById(id);
const svgNS = 'http://www.w3.org/2000/svg';
const labels = {
  NOT_STARTED: '尚未运行', READY: '待执行', RUNNING: '执行中', PAUSED: '已暂停',
  NEEDS_HUMAN: '等待人工处理', COMPLETE: '流程完成', WAITING: '等待人工处理',
  AWAITING_PEER: '等待另一侧评审', DONE: '已完成', PENDING: '未开始',
  PARTIAL: '部分完成', SKIPPED: '已跳过', BLOCKED: '受阻', FAIL: '执行失败',
  INFRA_ERROR: '环境异常', REUSED: '复用已批准结论',
};
const phases = {
  processing:'处理中', thinking:'思考中', dispatched:'已派发', tool:'运行工具',
  writing:'写文件', output:'输出中', collecting:'待收件', checking:'自检中',
  testing:'回归中', packing:'打包中', deciding:'汇总中', error:'作业异常',
  sending:'发送中',
};
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
function el(tag, className, text) {
  const elem = document.createElement(tag);
  if (className) elem.className = className;
  if (text !== undefined) elem.textContent = text;
  return elem;
}

function icon(id) {
  const svg = document.createElementNS(svgNS, 'svg');
  const use = document.createElementNS(svgNS, 'use');
  use.setAttribute('href', '#' + id);
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}

// 服务模式始终读取已登记的检查点。仅直接打开本地 HTML 时注入模拟流程。
const layout=$('tw-layout'),demo=window.towerFixture;
let current,stale=false,paused=false,tick=0,request,timer,focusTimer,signature='',lastQuery='';
const tower=createTower({pause:on=>{paused=on;},focus:queueFocus});
function query() {
  const a=tower.focus();
  if (!a || demo || !a.room.flow.busy) return '';
  return '?'+new URLSearchParams({focus:a.room.flow.key,task:a.id,unit:a.unit || ''});
}
function queueFocus() {
  clearTimeout(focusTimer);
  if (!demo && !document.hidden && !stale && query() && query()!==lastQuery)
    focusTimer=setTimeout(refresh,120);
}
function connection(offline) {
  stale=offline;
  document.body.classList.toggle('stale',stale);
  $('connection').textContent=stale ? '正在重连':demo ? '离线示例':'只读 · 3 秒刷新';
  $('connection').parentElement.classList.toggle('offline',stale);
}
async function refresh() {
  if (request || document.hidden) return;
  clearTimeout(timer);
  const operation=new AbortController();
  request=operation;
  const timeout=setTimeout(()=>operation.abort(),12000);
  try {
    let payload;
    const focus=query();
    if (demo) payload=demo.sample(layout.value,paused ? tick:tick++);
    else {
      const response=await fetch('/api/progress'+focus,{signal:operation.signal});
      if (!response.ok) throw new Error();
      payload=await response.json();
    }
    if (operation!==request) return;
    if (!Array.isArray(payload.flows) || !payload.flows.length) throw new Error();
    const next=JSON.stringify(payload);
    const redraw=stale || signature!==next;
    if (next!==signature) current=towerPlan(payload);
    lastQuery=focus;
    signature=next;
    connection(false);
    if (redraw) tower.update(current,false,'refresh');
  } catch (err) {
    if (operation!==request) return;
    connection(true);
    tower.update(current,true,'offline');
    if (err.stack && !err.message.includes('fetch') && err.name!=='AbortError') console.warn(err);
  } finally {
    clearTimeout(timeout);
    if (request===operation) {
      request=null;
      if (!document.hidden) {timer=setTimeout(refresh,3000);queueFocus();}
    }
  }
}
if (demo) {
  layout.hidden=false;
  for (const [id,label] of demo.layouts) layout.add(new Option(label,id));
  layout.onchange=()=>{
    tick=0;
    current=null;
    signature='';
    history.replaceState(null,'','#tower');
    tower.reset();
    refresh();
  };
}
document.addEventListener('visibilitychange',()=>{
  if (document.hidden) {
    clearTimeout(timer);
    clearTimeout(focusTimer);
    request?.abort();request=null;
  } else refresh();
});
window.addEventListener('hashchange',()=>tower.update(current,stale,'route'));
$('reload').onclick=()=>{$('reload').classList.add('spin');refresh();};
$('reload').onanimationend=()=>$('reload').classList.remove('spin');
tower.update(null,false,'enter');
refresh();
