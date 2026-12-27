'use strict';

const atlasRoute=()=>location.hash==='#atlas' || location.hash.startsWith('#atlas/');
// 全局画布只轮询任务摘要。退出时让单流页恢复自己的检查点刷新。
function createFleet() {
  const fixture=window.atlasFixture, layout=$('at-layout');
  let view,plan,request,timer,signalTimer,signature='',lastFocus='',tick=0,stale=false;
  function connection() {
    $('connection').textContent=stale ? '正在重连' : fixture ? '离线示例' : plan ? '同步 · 3 秒':'正在连接';
    $('connection').parentElement.classList.toggle('offline',stale);
    document.body.classList.toggle('stale',stale);
  }
  function focusQuery() {
    const node=view?.focus();
    const flow=node?.parentFlow || node;
    if (!flow?.key || !flow.busy || fixture) return '';
    const query=new URLSearchParams({focus:flow.key});
    if (node!==flow) {
      query.set('unit',node.unit || '');
      query.set('task',node.id);
    }
    return '?'+query;
  }
  function focus() {
    clearTimeout(signalTimer);
    if (!view || stale || document.hidden || fixture) return;
    const target=focusQuery();
    if (target && target!==lastFocus) signalTimer=setTimeout(refresh,140);
  }
  function stop() {
    clearTimeout(timer);
    clearTimeout(signalTimer);
    request?.abort();
    request=null;
  }
  async function refresh() {
    if (!view || request || document.hidden) return;
    clearTimeout(timer);
    const operation=new AbortController();
    request=operation;
    const timeout=setTimeout(()=>operation.abort(),12000);
    try {
      let payload;
      const target=focusQuery();
      if (fixture) payload=fixture.sample(layout.value,tick++);
      else {
        const response=await fetch('/api/atlas'+target,{signal:operation.signal});
        if (!response.ok) throw new Error();
        payload=await response.json();
      }
      if (request!==operation || !view) return;
      if (!Array.isArray(payload.flows) || !payload.flows.length) throw new Error('没有工作流');
      const next=JSON.stringify(payload);
      const changed=signature!==next;
      if (changed) {
        plan=portfolioPlan(payload);
        signature=next;
      }
      lastFocus=target;
      const redraw=stale || changed;
      stale=false;
      connection();
      if (redraw) view.update(plan,false,'refresh');
      else view.check?.();
    } catch (err) {
      if (request!==operation || !view) return;
      if (!(err instanceof TypeError && err.message==='Failed to fetch') && err.name!=='AbortError') console.warn(err);
      stale=true;
      connection();
      view.update(plan,true,'offline');
    } finally {
      clearTimeout(timeout);
      if (request===operation) {
        request=null;
        if (view && !document.hidden) {
          timer=setTimeout(refresh,3000);
          focus();
        }
      }
    }
  }
  if (fixture) {
    layout.hidden=false;
    for (const [key,name] of fixture.layouts) layout.add(new Option(name,key));
    layout.onchange=()=>{
      stop();
      signature=lastFocus='';
      tick=0;
      plan=null;
      history.replaceState(null,'','#atlas');
      view.reset();
      refresh();
    };
  }
  document.addEventListener('visibilitychange',()=>{
    if (!view) return;
    if (document.hidden) stop();
    else refresh();
  });
  function sync(next) {
    if (next===view) {
      if (view) { view.update(plan,stale,'route'); focus(); }
      return;
    }
    view?.hide();
    const previous=view;
    view=next;
    if (!view) { stop(); return; }
    window.scrollTo(0,0);
    connection();
    view.update(plan,stale,'enter');
    if (!previous || !plan) refresh();
    else focus();
  }
  return {sync,refresh,focus,get layout(){return layout.value;}};
}
