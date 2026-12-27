/* SVG anchors stay in the DOM. Each route has an accessible HTML counterpart.
 * Dashes are not clocks. Movement is finite and only triggered by new data or focus.
 */
((root)=>{
  'use strict';
  const ns='http://www.w3.org/2000/svg';
  const tones={blue:'#72bcff',green:'#51ebc4',amber:'#ffba70',red:'#ff8292',grey:'#96a0b5',violet:'#bcacff'};
  let emblemId=0;
  const reduced=()=>document.documentElement.dataset.motion==='off';
  function svg(tag,attrs,parent){
    const e=document.createElementNS(ns,tag);
    for(const [k,v] of Object.entries(attrs)) e.setAttribute(k,String(v));
    parent?.append(e);
    return e;
  }
  function icon(key) {
    const el=svg('svg',{'aria-hidden':'true',class:'i',viewBox:'0 0 24 24'});
    svg('use',{href:'#icon-'+key},el);
    return el;
  }
  // A common isometric projection makes document, design, instrument, inspection
  // and delivery recognisable even in the smaller summary view.
  function emblem(index,ink='blue') {
    const s=svg('svg',{'aria-hidden':'true',class:'emblem',viewBox:'0 0 80 80'});
    const primary=tones[ink]||tones.blue;
    const id='facet-'+(++emblemId);
    const light=svg('linearGradient',{id,x1:'14%',y1:'0%',x2:'77%',y2:'100%'},svg('defs',{},s));
    for(const [offset,color,alpha] of [[0,'#f6fdff',.9],[.32,primary,.84],[.61,primary,.34],[1,primary,.92]]) {
      svg('stop',{offset,'stop-color':color,'stop-opacity':alpha},light);
    }
    const glass='url(#'+id+')';
    const polygon=(d,opacity=.22,stroke=primary,sw=1.2,fill=primary)=>
      svg('path',{d,fill,'fill-opacity':opacity,stroke,'stroke-width':sw,'stroke-linejoin':'round','stroke-linecap':'round'},s);
    const trace=(d,c=primary,w=1.6)=>polygon(d,0,c,w);
    function slab(y,r=29,depth=5,opacity=.16) {
      const h=r*.49;
      polygon('M'+(40-r)+' '+y+'l'+r+' '+h+' '+r+' '+(-h)+'v'+depth+'l'+(-r)+' '+h+' '+(-r)+' '+(-h)+'Z',.19,primary,.86);
      polygon('M40 '+(y-h)+'l'+r+' '+h+' '+(-r)+' '+h+' '+(-r)+' '+(-h)+'Z',opacity*1.36,primary,1.16,glass);
      trace('M'+(40-r)+' '+y+'l'+r+' '+h+' '+r+' '+(-h),'#e4ffff',.74);
      trace('M40 '+(y+h)+'v'+depth,primary,1);
    }
    if(index===0) {
      polygon('M19 23 48 10l9 4v39L28 68l-9-5Z',.07);
      polygon('M25 26 53 12l9 6v35L34 68l-9-5Z',.2);
      polygon('M34 32 62 18v35L34 68Z',.32,'#ddf3ff',1.1,glass);
      trace('M25 26l9 6M42 36l14-7m-14 14 14-7m-14 14 9-4.5','#ebf8ff',1.8);
    } else if(index===1) {
      slab(49,29,5,.09);slab(38,29,5,.15);slab(27,29,5,.34);
      trace('m31 29-5-3 7-2m14 0 6 3-7 3m-4-8-6 10','#f0faff',1.9);
    } else if(index===2) {
      polygon('M12 36 55 13l12 6v31L23 72l-11-5Z',.09);
      polygon('M23 41 67 19v31L23 72Z',.3,primary,1.2,glass);
      trace('M12 36l11 5m9 5 28-14m-28 27 28-14M40 38v24m13-30v24',primary,.66);
      trace('M28 55l7-3v-9l8-4v16l9-4V37l5-2v6l6-3','#dcffff',1.9);
    } else if(index===3) {
      const shield='M33 31Q44 24 51 13q7 5 16 4v17q0 20-16 34Q33 65 33 48Z';
      polygon('M16 25Q29 18 34 8l17 5-8 46-10 3Q16 57 16 40Z',.09);
      polygon('M16 25l17 6v17q0 8 10 17L30 60Q16 55 16 40Z',.2);
      polygon(shield,.43,'#cfebff',1.2,glass);
      trace('m42 43 6 4 11-18','#e9f9ff',2.3);
    } else if(index===4) {
      slab(29,26,26,.24);
      polygon('M40 41.74l26-12.74v26L40 67.74Z',.26,primary,.85,glass);
      trace('M27 23l26 13v9m-8-18 7-3m-7 34 7-3','#d6fff8',1.9);
    } else return icon('wait');
    return s;
  }

  const path=(x1,y1,x2,y2)=>{
    const m=(x2-x1)*.48;
    return 'M'+x1+' '+y1+'C'+(x1+m)+' '+y1+' '+(x2-m)+' '+y2+' '+x2+' '+y2;
  };
  const axis=(e,r,edge)=>{
    const rect=e.getBoundingClientRect();
    return [rect[edge]-r.left,rect.top+rect.height/2-r.top];
  };
  function route(root,d,ink,width,kind) {
    const group=svg('g',{class:kind||'thread'},root);
    const c=tones[ink]||tones.blue;
    const draw=(w,a,color=c)=>svg('path',{d,fill:'none','stroke-width':w,stroke:color,
      'stroke-opacity':a,'stroke-linecap':'round','pathLength':1},group);
    draw(width+12,.024);
    draw(width+5,.052);
    draw(width,.18);
    draw(1.35,.86);
    return group;
  }
  // A brief packet departs from the source, follows its actual spline and merges
  // at the recipient. Only this overlay is animated; the chart is always legible.
  function transmit(group,ink,delay=0,duration=800,reverse=false) {
    if(reduced()) return;
    const d=group.firstChild.getAttribute('d');
    const fx=svg('g',{'pointer-events':'none',class:'flight'},group);
    for(const [w,len,a,color] of [[10,.07,.11,tones[ink]],[5,.09,.46,tones[ink]],[2.1,.051,1,'#f6ffff']]) {
      const line=svg('path',{d,stroke:color,'stroke-linecap':'round',fill:'none','stroke-width':w,
        'stroke-dasharray':len+' 2','stroke-opacity':a,pathLength:1,opacity:0},fx);
      const start={strokeDashoffset:len,opacity:0},end={strokeDashoffset:-1,opacity:0};
      const animation=line.animate([reverse?end:start,{opacity:1,offset:.14},{opacity:1,offset:.86},reverse?start:end],
        {duration,delay,easing:'cubic-bezier(.35,.05,.23,1)'});
      animation.onfinish=()=>fx.remove();
    }
  }
  function connectMap(host,entries) {
    const layer=svg('svg',{class:'connections','aria-hidden':'true'},host);
    let drawn=[],last='',stopped=false,selection=null;
    function redraw(){
      if(stopped||!host.isConnected) return;
      const r=host.getBoundingClientRect();
      if(!r.width || !r.height || getComputedStyle(layer).display==='none') { last='';return; }
      const positions=entries.map(e=>[axis(e.from,r,'right'),axis(e.to,r,'left')]);
      const signature=JSON.stringify(positions);
      if(signature===last) return;
      last=signature;
      layer.setAttribute('viewBox','0 0 '+r.width+' '+r.height);
      layer.replaceChildren();
      drawn=entries.map((e,k)=>{
        const [[x,y],[xx,yy]]=positions[k];
        const d=path(x,y+e.oy,xx,yy+e.dy);
        const line=route(layer,d,e.tone,e.width||5);
        return {...e,line};
      });
      if(selection) highlight(selection);
    }
    function highlight(keys,play=false){
      selection=keys;
      const accepts=e=>!keys||e.members.some(k=>keys.has(k));
      host.classList.toggle('filtering',!!keys);
      for(const e of drawn){
        const on=accepts(e);
        e.line.classList.toggle('dim',!on);
        e.line.classList.toggle('strong',!!keys&&on);
        if (on && play && !e.line.querySelector('.flight')) transmit(e.line,e.tone,e.second?360:0,500);
      }
      for(const el of host.querySelectorAll('[data-port]')){
        el.classList.toggle('dim',!!keys&&!el.members.some(k=>keys.has(k)));
      }
    }
    function trace(keys){
      if(reduced()||!keys?.size) return;
      redraw();
      for(const e of drawn) if(e.members.some(k=>keys.has(k)) && !e.line.querySelector('.flight')) {
        transmit(e.line,e.tone,e.second?420:0,640);
      }
    }
    const observer=new ResizeObserver(redraw);
    observer.observe(host);
    const onResize=()=>{last='';redraw()};
    window.addEventListener('resize',onResize);
    requestAnimationFrame(redraw);
    return {redraw,highlight,trace,stop(){stopped=true;observer.disconnect();window.removeEventListener('resize',onResize);}};
  }
  root.ProgressGraphics={svg,icon,emblem,connectMap,axis,path,route,tones,transmit,reduced};
})(globalThis);
