/* Procedural silicon artwork. The still layer is only rebuilt on a camera
 * or state change. Light packets use time and arc length, never frame counts. */
window.SpaceArt=function SpaceArt(plate,lights) {
  'use strict';
  const S=window.SpaceModel;
  const {mix,clamp,smooth,at,digit,shortTime,token,position}=S;
  const PI=Math.PI,TAU=2*PI;
  const palette={
    green:['#56f1c6','#0c8c91','#bbffed','#17625d'],
    blue:['#57d9ff','#3365ff','#d4fbff','#2154a4'],
    violet:['#c39aff','#7352ff','#f7dcff','#6846be'],
    amber:['#ffbf74','#ed6819','#fff2c7','#965a27'],
    red:['#ff8899','#f44376','#fff2f0','#982d56'],
    grey:['#8ca3c1','#4c648b','#c7d8ec','#2b425f']
  };
  const fg=t=>palette[t][0];
  const alpha=(hex,a)=>hex+Math.round(clamp(a)*255).toString(16).padStart(2,'0');
  const mid='#a6b8d0',dim='#8095b0',ink='#f4f8ff',voidInk='#09121f';
  const font='-apple-system,BlinkMacSystemFont,"Helvetica Neue","PingFang SC","Microsoft YaHei",sans-serif';
  const mono='ui-monospace,"SFMono-Regular",Menlo,Consolas,monospace';
  const digitFont='"Helvetica Neue",Arial,"PingFang SC",sans-serif';
  const buffer=(s,h=s)=>{const c=document.createElement('canvas');c.width=s;c.height=h;return c;};
  const ctx=plate.getContext('2d'), fx=lights.getContext('2d');
  const sprites=new Map(),glints=new Map();
  let viewport,cam,scene,dpr=1,paths=[],halos=[],hits=[],bursts=[],labels=[],fans=[],needFrames=false;
  const grad=(c,x1,y1,x2,y2,...cols)=>{
    const g=c.createLinearGradient(x1,y1,x2,y2);
    cols.forEach((v,i)=>g.addColorStop(i/(cols.length-1),v));return g;
  };
  function haze(c,x,y,w,h,col,strength) {
    c.save();c.translate(x,y);c.scale(w,h);
    const g=c.createRadialGradient(0,0,0,0,0,1);
    g.addColorStop(0,alpha(col,strength));g.addColorStop(.45,alpha(col,strength*.38));g.addColorStop(1,alpha(col,0));
    c.fillStyle=g;c.fillRect(-1,-1,2,2);c.restore();
  }
  function stroke(c,color,w=1) {
    c.strokeStyle=color;c.lineWidth=w;c.stroke();
  }
  function box(c,x,y,w,h,r,bg,border,sw=1){
    if(w<=0||h<=0)return;
    c.beginPath();c.roundRect(x,y,w,h,r);
    if(bg){c.fillStyle=bg;c.fill();}
    if(border)stroke(c,border,sw);
  }
  function dot(c,x,y,r,col){
    c.beginPath();c.arc(x,y,r,0,TAU);c.fillStyle=col;c.fill();
  }
  function seg(c,points,col,w=1,fill){
    c.beginPath();c.moveTo(points[0][0],points[0][1]);
    for(let i=1;i<points.length;i++)c.lineTo(points[i][0],points[i][1]);
    if(fill){c.closePath();c.fillStyle=fill;c.fill();}
    if(col)stroke(c,col,w);
  }
  function bevel(c,d,fill,col,w=1){
    const path=new Path2D(d);
    if(fill){c.fillStyle=fill;c.fill(path);}
    if(col){c.lineWidth=w;c.strokeStyle=col;c.stroke(path);}
  }
  function star(c,x,y,r,col){
    c.save();c.translate(x,y);
    haze(c,0,0,r*2,r,col,.28);
    seg(c,[[-r,0],[-.13*r,-.1*r],[0,-.7*r],[.13*r,-.1*r],[r,0],[.13*r,.1*r],[0,.7*r],[-.13*r,.1*r]],null,0,col);
    c.restore();
  }
  function sprite(type,tone) {
    const key=type+tone;
    if(sprites.has(key))return sprites.get(key);
    const [a,b,hi,low]=palette[tone];
    const muted=tone==='grey';
    const img=buffer(512),c=img.getContext('2d');
    c.setTransform(2,0,0,2,256,256);
    c.lineJoin='round';c.lineCap='round';
    const edge=grad(c,-55,-65,52,36,hi,a,alpha(a,.58),hi);
    const glass=grad(c,-42,-86,30,20,alpha(hi,.69),alpha(a,.34),alpha(b,.56),alpha(a,.82));
    const iso=(u,v,z=0)=>[u-v,(u+v)*.475+z];
    const diamond=(w,y)=>[[0,y-w*.475],[w,y],[0,y+w*.475],[-w,y]];
    function layer(w,y,thick,amount,shine=false) {
      const h=w*.475,v=y+h;
      const left=grad(c,-w,y,0,v,alpha(a,.64),alpha(b,.65),alpha(low,.86),alpha(a,.5));
      const right=grad(c,w,y,0,v,alpha(hi,.57),alpha(a,.22),'#0e223e',alpha(b,.75));
      seg(c,[[-w,y],[0,v],[0,v+thick],[-w,y+thick]],alpha(a,.69),.85,left);
      seg(c,[[w,y],[0,v],[0,v+thick],[w,y+thick]],alpha(a,.55),.85,right);
      seg(c,diamond(w,y),shine?edge:alpha(a,.77),shine?1.9:1.1,
        grad(c,-w*.75,y-h,w*.73,y+h,alpha(hi,.62*amount),alpha(a,.29*amount),alpha(b,.5*amount),alpha(a,.6*amount)));
      seg(c,[[-w,y],[0,v],[w,y]],alpha(hi,shine?.94:.68),shine?1.7:1.06);
      if(thick>2.5){
        for(const s of [-1,1])for(let j=1;j<13;j++){
          const k=j/13,x=s*w*k,top=v-h*k;
          seg(c,[[x,top+1.3],[x,top+thick-1]],alpha(hi,.56),.7);
        }
      }
    }
    // Engraved interposer and four banks of pins, shared by all stations.
    haze(c,0,43,119,67,b,muted?.2:.42);
    haze(c,0,41,91,43,a,muted?.16:.36);
    seg(c,diamond(90,45),alpha(a,.22),.9,'#060f1bc7');
    for(let f=0;f<4;f++){
      const v=(f%2?1:-1);
      const p=(u,w)=>f<2?iso(u,w*v,46):iso(w*v,u,46);
      for(let i=-6;i<=6;i++){
        const s=i*5;
        const l=40+Math.abs((i*17+f*7)%12);
        const start=p(s,33),finish=p(s,39);
        seg(c,[start,finish],alpha(a,.55),2.4);
        seg(c,[finish,p(s,l)],alpha(a,.32),.88);
        if((i+f)%4===0)dot(c,...p(s,l),1.2,alpha(hi,.72));
      }
    }
    layer(73,36,7,.45);
    seg(c,diamond(64,36),alpha(a,.7),1.05,'#0b1a2b');
    layer(68,29,5,.82,true);
    seg(c,diamond(60,29),alpha(hi,.64),.9,'#091829ad');
    for(let i=-3;i<=3;i++){
      for(const k of [-1,1]){
        seg(c,[iso(i*7,k*25,29),iso(i*7,k*30,29)],alpha(a,.55),1);
        seg(c,[iso(k*25,i*7,29),iso(k*30,i*7,29)],alpha(a,.55),1);
      }
    }
    seg(c,diamond(47,29),alpha(a,.68),1.3,alpha(a,.14));
    haze(c,0,14,81,50,b,.48);
    haze(c,0,24,65,24,a,.44);
    for(const [x,y] of diamond(62,29)){
      dot(c,x,y,2.4,'#0d2435');dot(c,x,y,1.4,hi);
    }
    if(type===0){
      // A glass requirements sheet with an inset checklist and a folded leaf.
      const pane='M-35 -75 L15 -84 40 -65 40 7 Q40 12 35 13 L-31 26 Q-36 27 -36 21 Z';
      c.save();c.translate(-7,3);bevel(c,pane,alpha(b,.38),alpha(a,.82),1.3);c.restore();
      bevel(c,pane,grad(c,-28,-75,33,21,alpha(hi,.68),alpha(a,.42),alpha(b,.71),alpha(a,.6)),edge,2);
      bevel(c,'M15 -84 L15 -63 Q15 -60 20 -61 L40 -65 Z',alpha(hi,.62),hi,1.3);
      seg(c,[[-25,-55],[-2,-59.5]],hi,3);
      for(let j=0;j<3;j++){
        const y=-34+j*17;
        seg(c,[[-25,y],[-22,y+3],[-16,y-5]],hi,2.2);
        seg(c,[[-8,y-3],[j===2?14:26,y-(j===2?7.5:9.6)]],alpha(hi,.89),2.1);
      }
      seg(c,[[-34,-73],[11,-81],[-35,-16]],null,0,'#ffffff1c');
      star(c,-33,-74,9,hi);star(c,38,5,5,hi);
    }else if(type===1){
      // The two authors supply independent planes above a common die.
      for(let i=0;i<3;i++){
        const y=7-i*27;
        for(const [x,v] of diamond(49,y)){
          c.setLineDash([2,4]);seg(c,[[x,v+6],[x,v+23]],alpha(hi,.58),1);c.setLineDash([]);
        }
        layer(57,y,5,1.25,true);
        if(i<2)continue;
        seg(c,diamond(43,y),alpha(hi,.8),1,'#19417b4f');
        for(let j=-2;j<=2;j++)for(let k=-2;k<=2;k++){
          const [x,v]=iso(j*7.5,k*7.5,y);
          seg(c,diamond(5.6,v).map(p=>[p[0]+x,p[1]]),alpha(hi,.68),.66,alpha(hi,(j+k)%3===0?.85:.28));
        }
        star(c,-56,y,12,hi);star(c,18,y-16,6,hi);
      }
    }else if(type===2){
      c.save();c.transform(1,-.16,0,1,0,-26);
      box(c,-55,-38,103,76,8,alpha(b,.38),alpha(a,.62),1.5);
      box(c,-50,-35,104,76,7,glass,edge,2);
      box(c,-43,-27,90,57,4,'#081a34c4',alpha(a,.55),1.3);
      for(let i=-3;i<=3;i++)seg(c,[[i*12+2,-26],[i*12+2,29]],alpha(a,.22),.8);
      for(let i=-2;i<=2;i++)seg(c,[[-41,i*11+2],[45,i*11+2]],alpha(a,.24),.8);
      const signal=[[-39,14],[-28,14],[-28,-11],[-10,-11],[-10,14],[6,14],[6,-11],[24,-11],[24,14],[42,14]];
      c.shadowBlur=12;c.shadowColor=a;seg(c,signal,a,4);c.shadowBlur=0;seg(c,signal,hi,2.35);
      for(let i=0;i<3;i++)dot(c,41-6*i,35,1.3,hi);
      star(c,51,-31,9,hi);c.restore();
    }else if(type===3){
      const shield='M0 -86 L46 -68 44 -30 Q40 4 0 25 Q-40 4 -44 -30 L-46 -68 Z';
      bevel(c,shield,glass,edge,2);
      c.save();c.translate(0,-6);c.scale(.82,.82);bevel(c,shield,alpha(low,.76),hi,1.2);c.restore();
      seg(c,[[-40,-65],[0,-80],[0,17],[-30,-12]],null,0,alpha(a,.18));
      seg(c,[[-21,-32],[-5,-17],[22,-49]],hi,5);
      star(c,1,-84,10,hi);
    }else if(type===4){
      const w=49,y=-54,h=23,d=56;
      seg(c,[[0,y-h],[0,y-h+d],[-w,y+d],[0,y+h+d],[w,y+d],[0,y-h+d]],alpha(a,.8),1);
      seg(c,[[-w,y],[0,y+h],[0,y+h+d],[-w,y+d]],edge,2,glass);
      seg(c,[[w,y],[0,y+h],[0,y+h+d],[w,y+d]],edge,1.7,grad(c,0,-35,w,0,alpha(b,.7),alpha(a,.24)));
      seg(c,diamond(w,y),edge,2,grad(c,-40,y,50,y,alpha(hi,.75),alpha(a,.44),alpha(b,.65)));
      seg(c,[[-31,y-8],[17,y+15],[17,y+35],[28,y+30],[28,y+10],[-20,y-14]],alpha(hi,.72),1,alpha(hi,.28));
      for(let j=0;j<3;j++)seg(c,[[-37,-27+6*j],[-16,-17+6*j]],hi,1.2);
      seg(c,[[0,y+h],[0,y+h+d]],hi,1.5);
      star(c,0,y+h,11,hi);
    }else if(type===5){
      const hex=Array.from({length:6},(_,i)=>[48*Math.sin(i*PI/3),-30+48*Math.cos(i*PI/3)]);
      seg(c,hex,edge,2,glass);
      bevel(c,'M5 -67 -19 -24 -2 -24 -9 6 23 -39 5 -39 13 -67Z',hi,a,1.2);
    }else if(type===7){
      // The planner makes one selection and fans out to separate seats.
      c.save();c.transform(1,-.105,0,1,0,-31);
      for(const x of [-45,0,45]){
        seg(c,[[0,-24],[0,-4],[x,-4],[x,22]],alpha(b,.6),7);
        seg(c,[[0,-24],[0,-4],[x,-4],[x,22]],hi,2.4);
        box(c,x-15,15,30,25,5,glass,edge,2);
        seg(c,[[x-9,27],[x+8,27]],hi,2.1);
      }
      seg(c,[[0,-54],[26,-33],[0,-12],[-26,-33],[0,-54]],hi,2.1,glass);
      dot(c,0,-33,5.5,hi);star(c,25,-32,10,hi);c.restore();
    }else if(type===8){
      // Source preparation and compilation, before waveform measurement.
      c.save();c.transform(1,-.135,0,1,0,-29);
      box(c,-56,-42,101,76,7,alpha(b,.63),alpha(a,.88),1.4);
      box(c,-49,-35,104,79,7,glass,edge,2);
      box(c,-44,-17,94,55,3,'#081e34ce',alpha(a,.78),1.4);
      for(let j=0;j<3;j++)dot(c,-37+j*9,-26,2.1,hi);
      for(const side of [-1,1])seg(c,[[side*20,-1],[side*34,11],[side*20,23]],hi,4.8);
      seg(c,[[8,-6],[-6,28]],hi,4.4);star(c,49,-35,8,hi);c.restore();
    }else if(type===9){
      // A loupe over an examination grid for an independent check.
      c.save();c.translate(-10,-41);
      seg(c,[[21,22],[55,56]],low,19);
      seg(c,[[23,21],[55,55]],edge,14);
      seg(c,[[26,19],[58,51]],hi,2.2);
      dot(c,-3,-1,44,alpha(b,.6));
      dot(c,0,0,43,glass);c.beginPath();c.arc(0,0,43,0,TAU);stroke(c,edge,2.8);
      dot(c,0,0,34,'#0d243beb');c.beginPath();c.arc(0,0,34,0,TAU);stroke(c,hi,1.9);
      for(let j=-2;j<=2;j++)for(let k=-2;k<=2;k++)if(j*j+k*k<=5)dot(c,j*11,k*11,1.5,alpha(a,.45));
      seg(c,[[-18,0],[-6,12],[17,-14]],hi,4.8);
      star(c,-30,-30,13,hi);c.restore();
    }else if(type===10){
      // Balance beam for the controller's decision, distinct from a review.
      c.save();c.translate(0,-30);
      box(c,-25,35,50,9,4,glass,edge,1.8);
      box(c,-4,-39,8,74,3,glass,hi,1.7);
      seg(c,[[-46,-20],[46,-41]],a,6);seg(c,[[-46,-22],[46,-43]],hi,1.9);
      for(const k of [-1,1]){
        const x=k*39,y=-30-9*k;
        seg(c,[[x-21,y+40],[x,y],[x+21,y+40]],hi,2.1);
        c.save();c.translate(x,y+40);bevel(c,'M-23 0H23Q17 18 0 18Q-17 18 -23 0Z',glass,hi,1.9);c.restore();
        dot(c,x,y,3.3,hi);
      }
      dot(c,0,-30,10,hi);dot(c,0,-30,6,b);star(c,44,-41,9,hi);c.restore();
    }else if(type===11){
      c.save();c.transform(1,-.15,0,1,0,-34);
      box(c,-30,-41,65,93,5,glass,edge,2);
      box(c,-22,-32,49,84,3,'#102e47',hi,2);
      seg(c,[[-47,6],[56,6]],a,11);seg(c,[[-47,6],[56,6]],hi,4);
      seg(c,[[35,-16],[57,6],[35,28]],a,11);seg(c,[[35,-16],[57,6],[35,28]],hi,4);
      star(c,-27,-39,10,hi);c.restore();
    }else if(type===12){
      c.save();c.translate(-2,-30);c.transform(1,-.10,0,1,0,0);
      dot(c,-4,0,49,alpha(b,.74));dot(c,0,0,48,glass);
      for(const r of [48,34,19]){
        c.beginPath();c.arc(0,0,r,0,TAU);stroke(c,hi,r===48?2.4:3.3);
      }
      dot(c,0,0,7,hi);
      seg(c,[[0,0],[53,-52]],low,9);seg(c,[[0,0],[53,-52]],hi,3.6);
      bevel(c,'M27 -26L28 -43 48 -61 48 -46 64 -46 44 -27Z',glass,hi,1.9);
      star(c,0,0,11,hi);c.restore();
    }else{
      bevel(c,'M-45 -75H29Q35 -75 35 -69V-29Q35 -23 29 -23H-18L-33 -9V-23H-45Q-51 -23 -51 -29V-69Q-51 -75 -45 -75Z',glass,edge,2);
      bevel(c,'M-20 -45H46Q52 -45 52 -39V-1Q52 5 46 5H38V19L21 5H-20Q-26 5 -26 -1V-39Q-26 -45 -20 -45Z',grad(c,-23,-40,42,5,b,low,a),edge,2);
      for(let j=0;j<3;j++)dot(c,-3+16*j,-19,3,hi);
      seg(c,[[-39,-60],[11,-60]],hi,3);
    }
    if(!muted){
      star(c,-53,39,8,hi);
      for(let j=0;j<26;j++){
        const x=(j%2?1:-1)*(39+((j*37)%47)),y=17-((j*29)%88);
        dot(c,x,y,.5+(j%4)*.28,alpha(a,(j%3)*.13+.32));
      }
    }
    sprites.set(key,img);
    return img;
  }


  function resize(v) {
    viewport=v;
    dpr=Math.min(devicePixelRatio||1,2,Math.sqrt(7700000/Math.max(1,v.width*v.height)));
    const width=Math.round(v.width*dpr),height=Math.round(v.height*dpr);
    // Heading/toolbar changes move the camera center without changing the
    // backing store. Reassigning even an identical width discards its pixels.
    if(plate.width===width&&plate.height===height&&lights.width===width&&lights.height===height)return;
    for(const c of [plate,lights]){
      c.width=width;c.height=height;
    }
    ctx.lineCap=ctx.lineJoin=fx.lineCap=fx.lineJoin='round';
    ctx.imageSmoothingQuality='high';
  }
  function text(value,x,y,size,color=ink,weight=500,align='left',max=Infinity,family=font) {
    if(value==null||max<=0)return;
    let s=String(value);
    ctx.font=weight+' '+size+'px '+family;
    ctx.fillStyle=color;ctx.textAlign=align;ctx.textBaseline='middle';
    if(Number.isFinite(max)&&ctx.measureText(s).width>max){
      let l=0,r=s.length;
      while(l<r){
        const m=Math.ceil((l+r)/2);
        if(ctx.measureText(s.slice(0,m)+'…').width<max)l=m;else r=m-1;
      }
      s=s.slice(0,l).trimEnd()+'…';
    }
    ctx.fillText(s,x,y);
  }
  function pill(s,x,y,tone='blue',size=15,align='left',max=Infinity) {
    ctx.font='540 '+size+'px '+font;
    const w=Math.min(max,ctx.measureText(s).width+size*2.45);
    const h=size*2.08,xx=x-(align==='right'?w:align==='center'?w/2:0);
    box(ctx,xx,y-h/2,w,h,h/2,alpha(fg(tone),.085),alpha(fg(tone),.2));
    dot(ctx,xx+size*.92,y,size*.215,fg(tone));
    text(s,xx+size*1.54,y+.5,size,fg(tone),540,'left',w-size*2.2);
    return w;
  }
  const saved=(a,fn)=>{
    if(a<.003)return;
    ctx.save();ctx.globalAlpha*=clamp(a);fn();ctx.restore();
  };
  const screen=(x,y)=>[originX+x*cam.z,originY+y*cam.z];
  const id=(m,kind,target)=>m.key+':'+kind+':'+(target?.id??target?.i??'');
  const hovered=(m,kind,target)=>scene.hover===id(m,kind,target);
  function hit(m,kind,target,x,y,w,h,title,sub) {
    const [left,top]=screen(x,y);
    const width=w*cam.z,height=h*cam.z;
    if(left>viewport.width||top>viewport.height||left+width<0||top+height<0)return;
    hits.push({id:id(m,kind,target),kind,target,m,title,sub,x:left,y:top,width,height});
  }
  function glint(tone) {
    if(glints.has(tone))return glints.get(tone);
    const c=buffer(56),p=c.getContext('2d'),v=fg(tone);
    const g=p.createRadialGradient(28,28,0,28,28,28);
    for(const [k,a] of [[0,1],[.1,.66],[.23,.32],[.55,.085],[1,0]])g.addColorStop(k,alpha(v,a));
    p.fillStyle=g;p.fillRect(0,0,56,56);glints.set(tone,c);return c;
  }

  // Path sampling is done once per static frame. The particle layer can then
  // travel at constant speed through arbitrary bends without querying the DOM.
  function rounded(points,r=22) {
    points=points.filter(([x,y],i)=>!i||x!==points[i-1][0]||y!==points[i-1][1]);
    const p=[points[0]];
    for(let i=1;i<points.length-1;i++){
      const a=points[i-1],b=points[i],c=points[i+1];
      const left=Math.hypot(b[0]-a[0],b[1]-a[1]),right=Math.hypot(b[0]-c[0],b[1]-c[1]);
      const size=Math.min(left*.46,right*.46,r);
      if(size<.05)continue;
      const before=b.map((x,k)=>mix(x,a[k],size/left)),after=b.map((x,k)=>mix(x,c[k],size/right));
      p.push(before);
      for(let j=1;j<=10;j++){
        const k=j/10;
        p.push(b.map((v,q)=>mix(mix(before[q],v,k),mix(v,after[q],k),k)));
      }
    }
    p.push(points.at(-1));return p;
  }
  function strand(x,y,X,Y,start,end,k) {
    const points=[];
    for(let i=0;i<=32;i++){
      const t=i/32;
      points.push([mix(x,X,t),mix(y,Y,smooth(t))+Math.sin(t*PI)*(mix(start,end,smooth(t))+k*Math.cos(TAU*t))]);
    }
    return points;
  }
  function arrow(points,color,w=6,t=.98) {
    const i=clamp(Math.round((points.length-1)*t),1,points.length-1);
    const [x,y]=points[i],a=points[i-1];
    ctx.save();ctx.translate(x,y);ctx.rotate(Math.atan2(y-a[1],x-a[0]));
    seg(ctx,[[-w,-w*.58],[0,0],[-w,w*.58]],color,1.7);
    ctx.restore();
  }
  function register(points,tone,power,kind='flow') {
    if(scene.moving||ctx.globalAlpha<.035||!power)return;
    const dst=[];
    let d=0;
    for(const p of points){
      const [x,y]=screen(...p),last=dst.at(-1);
      if(last)d+=Math.hypot(x-last.x,y-last.y);
      dst.push({x,y,d});
    }
    if(d<2)return;
    const count=clamp(Math.ceil(d/2.8),18,900),line=new Float32Array(4*(count+1));
    for(let i=0,j=1;i<=count;i++){
      const t=i/count*d;
      while(j<dst.length-1&&dst[j].d<t)j++;
      const a=dst[j-1],b=dst[j],len=Math.max(.001,b.d-a.d);
      const q=(t-a.d)/len;
      line.set([mix(a.x,b.x,q),mix(a.y,b.y,q),(a.y-b.y)/len,(b.x-a.x)/len],i*4);
    }
    paths.push({line,count,d,tone,power,kind,alpha:ctx.globalAlpha});
  }
  function line(points,tone,lit=false,passing=false,ghost=false,width=1.65) {
    const col=fg(tone);
    const scale=1/Math.max(.6,cam.z);
    if(lit||passing) {
      seg(ctx,points,alpha(col,lit?.048:.024),width*9);
      seg(ctx,points,alpha(col,lit?.11:.06),width*4);
    }
    if(ghost)ctx.setLineDash([4*scale,6*scale]);
    seg(ctx,points,alpha(col,ghost?.31:lit?.97:passing?.73:.54),width*scale);
    ctx.setLineDash([]);
    arrow(points,alpha(col,ghost?.55:1),Math.max(4.3,width*3.5)*scale,1);
    if(lit)register(points,tone,width>2?1.42:.96,tone==='violet'?'return':'flow');
  }
  function ribbon(x,y,X,Y,tone,live=false,scale=1) {
    const col=fg(tone),skip=tone==='grey';
    const w=Math.max(.65,scale);
    const points=strand(x,y,X,Y,0,0,0);
    if(skip){
      ctx.setLineDash([3,7]);seg(ctx,points,'#7395c569',1.5*w);ctx.setLineDash([]);
      arrow(points,'#829dc796',6,.58);
      return;
    }
    seg(ctx,points,alpha(col,.03),w*34);
    seg(ctx,points,alpha(col,.075),w*16);
    seg(ctx,points,alpha(col,.16),w*5);
    for(let i=-5;i<=5;i++){
      const pts=strand(x,y,X,Y,3.2*i*w,-3.2*i*w,1.3*i*w);
      seg(ctx,pts,alpha(col,i===0?.89:.16+.18*Math.cos(i*.33)),i===0?1.95:1);
    }
    arrow(points,palette[tone][2],8*w,.58);
    dot(ctx,x,y,2.9,col);dot(ctx,X,Y,2.9,col);
    if(live)register(points,tone,1.72*scale);
  }
  function orbit(x,y,r,tone,dimmed=false) {
    const col=fg(tone);
    ctx.save();ctx.translate(x,y);
    haze(ctx,0,-2,r*1.8,r*1.47,col,dimmed?.09:.18);
    const radius=r*.87;
    ctx.beginPath();ctx.arc(0,0,radius,0,TAU);
    stroke(ctx,alpha(col,.17),.95);
    for(let i=0;i<100;i++){
      const a=i*TAU/100, major=i%5===0;
      const a1=radius+5,a2=a1+(major?4:1.4);
      seg(ctx,[[Math.cos(a)*a1,Math.sin(a)*a1],[Math.cos(a)*a2,Math.sin(a)*a2]],alpha(col,major?.55:.3),major?1.5:1);
    }
    ctx.restore();
    if(!dimmed&&ctx.globalAlpha>.02){
      const [u,v]=screen(x,y);
      halos.push({x:u,y:v,r:radius*cam.z,tone,alpha:ctx.globalAlpha,chip:true});
    }
  }
  function chip(x,y,r,symbol,tone,hot=false,hover=false) {
    const v=hover?1.052:1;
    if(hot||hover)orbit(x,y,r*v,tone,!hot);
    else haze(ctx,x,y,r*1.23,r*1.05,fg(tone),tone==='grey'?.032:.092);
    const d=r*1.13*v;
    saved(tone==='grey'?.72:1,()=>ctx.drawImage(sprite(symbol,tone),x-d,y-d,2*d,2*d));
  }
  function ring(c,x,y,r,progress,tone,sw=2) {
    c.beginPath();c.arc(x,y,r,0,TAU);stroke(c,'#8da7ce36',sw);
    if(progress>0){c.beginPath();c.arc(x,y,r,-PI/2,mix(-PI/2,1.5*PI,clamp(progress)));
      stroke(c,fg(tone),sw);}
  }
  function corners(x,y,w,h,tone,len=10) {
    for(const [u,v] of [[0,0],[1,0],[0,1],[1,1]]){
      const xx=x+u*w,yy=y+v*h;
      seg(ctx,[[xx+(u?-len:len),yy],[xx,yy],[xx,yy+(v?-len:len)]],alpha(fg(tone),.75),1.6);
    }
  }
  // The two grids repeat. Rasterizing a seamless tile once keeps wheel zoom
  // independent of the number of dots in a large module or a high-DPI window.
  function gridTile(step,size,fill,cross=false) {
    const side=step*6,canvas=buffer(side),c=canvas.getContext('2d');
    c.fillStyle=fill;
    for(let x=step/2;x<side;x+=step)for(let y=step/2;y<side;y+=step)
      c.fillRect(x-size/2,y-size/2,size,size);
    if(cross){
      const x=step/2;
      seg(c,[[x-7,x],[x+7,x]],'#85bfff29',2);
      seg(c,[[x,x-7],[x,x+7]],'#85bfff29',2);
    }
    return ctx.createPattern(canvas,'repeat');
  }
  const backdropTile=gridTile(56,2.62,'#89aed525',true);
  const surfaceTile=gridTile(40,2.4,'#b3daff0f');
  function grid(pattern,scale,x,y,w,h){
    ctx.save();ctx.translate(x,y);ctx.scale(scale,scale);
    ctx.fillStyle=pattern;ctx.fillRect(-x/scale,-y/scale,w/scale,h/scale);
    ctx.restore();
  }
  function backdrop() {
    const {cx,cy,width,height}=viewport;
    const z=cam.z,l=cam.l;
    const top=cy-cam.y*z,left=cx-cam.x*z;
    // The grid is anchored in world space, changing octave with the lens.
    const spacing=28*z*Math.pow(2,Math.ceil(Math.log2(18/(28*z))));
    const mod=(n,d)=>((n%d)+d)%d;
    const major=spacing*6;
    grid(backdropTile,spacing/56,mod(left,major)-spacing/2,mod(top,major)-spacing/2,width,height);
  }
  function surface(w,h,m,hover) {
    const c=ctx,t=m.view.tone,col=fg(t);
    const normal=hover||scene.focus===m&&cam.l>.3;
    const bg=grad(c,0,0,w*.7,h*1.2,'#111f31f7','#0d1929f5','#0b1626f7','#0d1929f4');
    const edge=grad(c,0,0,w,h,alpha(col,normal?.44:.26),'#8baad03c','#6b93bf2c','#a5c4eb41');
    box(c,0,0,w,h,26,bg,edge,normal?1.65:1.13);
    c.save();c.clip();
    haze(c,0,0,w*.39,h*1.3,col,.05);
    if(cam.z>.36)grid(surfaceTile,.5,10,10,w,h);
    const gloss=grad(c,0,0,w,0,alpha(col,0),alpha(col,.4),'#d2ebff20','#a6ccff00');
    seg(c,[[36,1],[w-36,1]],gloss,1.35);
    c.restore();
  }
  function condensed(m,w,h) {
    const t=m.view.tone;
    const scale=1/cam.z;
    if(w*cam.z<100||h*cam.z<32){
      box(ctx,0,0,w,h,36,alpha(fg(t),.11),alpha(fg(t),.52),2.3*scale);
      box(ctx,0,0,w*.055,h,22,fg(t));
      return;
    }
    surface(w,h,m,hovered(m,'module'));
    const s=clamp(15*scale,32,h*.25);
    text(m.name,48,h*.33,s,ink,590,'left',w*.66);
    text(m.view.label,w-48,h*.33,s*.78,fg(t),510,'right',w*.25);
    if(scale<4.4)text(m.headline,48,h*.61,s*.71,mid,460,'left',w-96);
    const cell=(w-96)/(m.groups.length||1);
    for(const g of m.groups)box(ctx,48+cell*g.i,h*.79,Math.max(1,cell-10),h*.068,7,alpha(fg(g.tone),g.tone==='grey'?.25:.94));
  }


  function leftLabel(m,h,phone) {
    const {view:v,source:s,analysis:a}=m;
    const t=v.tone, round=s.collab?.round;
    const flow=s.workflow_id||s.flow;
    const hover=hovered(m,'module');
    const caption=[round?'第 '+round+' 轮':'',m.loops.length?m.loops.length+' 次退回':''].filter(Boolean).join(' · ');
    if(phone){
      text(m.name,24,37,23,ink,600,'left',240);
      text(m.headline,24,71,17,fg(t),560,'left',268);
      const current=a.m?shortTime(a.m.elapsed_ms):v.label;
      const method=flow==='infinity'?'Infinity':flow==='collab'?'Collab':'';
      text([method,current].filter(Boolean).join(' · '),456,38,16,mid,510,'right',176);
      text(v.externalProblem||caption||v.label,456,71,15,v.externalProblem?fg('amber'):mid,500,'right',160);
      return;
    }
    const x=43;
    const handle=flow||m.key||'模块';
    dot(ctx,x+4,64,4,fg(t));
    text(String(handle||'').toUpperCase(),x+18,64,14,mid,520,'left',214,mono);
    text(m.name,x,111,32,ink,600,'left',249);
    pill(m.headline,x,164,t,17,'left',246);
    text(v.externalProblem||caption||v.label,x,211,16,v.externalProblem?fg('amber'):mid,460,'left',254);
    const cost=token(a.m?.usage,s.demo);
    const caption2=[a.m?shortTime(a.m.elapsed_ms):'',cost&&s.demo&&a.m.usage.total==null?'':cost].filter(Boolean).join('  ·  ');
    const hoveredCost=hovered(m,'cost');
    const key=caption2||m.nodes.length+' 个任务';
    ring(ctx,x+8,264,8,m.nodes.filter(n=>n.tone==='green').length/Math.max(m.nodes.filter(n=>n.status!=='SKIPPED').length,1),t,2);
    text(key,x+25,265,15.5,hoveredCost?fg('blue'):mid,500,'left',229);
    seg(ctx,[[312,46],[312,h-46]],grad(ctx,0,46,0,h-46,'#aecbff07','#a3caff30','#aecbff07'),1);
    if(hover){
      seg(ctx,[[274,100],[285,100],[285,111]],mid,1.8);seg(ctx,[[285,100],[272,113]],mid,1.8);
    }
    if(m.run&&cam.l<.43)hit(m,'cost',null,32,241,269,48,'耗时与 Token',key);
  }
  function moduleTitle(m,w) {
    const {source:s,view:v,analysis:a}=m,t=v.tone;
    const name=m.headline;
    text(name,52,55,32,ink,600,'left',396);
    const end=Math.min(ctx.measureText(name).width,396);
    if(m.headline!==v.label)pill(v.label,75+end,54,t,17,'left',282);
    const active=m.nodes.filter(n=>n.status==='RUNNING');
    const here=active.length?active.map(n=>n.name).join('   +   '):
      m.source.wait||m.nodes.filter(n=>n.status==='DONE'||n.status==='REUSED').length+' 项任务已完成';
    text(here,52,94,16,mid,470,'left',730);
    const stats=[['总历时',shortTime(a.m?.elapsed_ms)],['Token',a.m?.usage?.total!=null?
      (a.m.usage.partial?'≥ ':'')+a.m.usage.total.toLocaleString('zh-CN'):s.demo?'模拟执行':'未上报'],
      ['审批记录',a.dispatch?String(a.gates.length)+' 条':'查看记录']];
    let x=w-52;
    for(let i=stats.length-1;i>=0;i--){
      const mode=i===2?'decisions':'cost';
      const [k,val]=stats[i],hover=hovered(m,mode);
      text(k,x,44,15.5,hover?fg('blue'):mid,460,'right');
      text(val,x,82,24,hover?fg('blue'):ink,560,'right',206,digitFont);
      const width=Math.max(140,ctx.measureText(val).width+30);
      if(cam.l>.65&&cam.l<1.4)hit(m,mode,null,x-width,22,width+12,86,mode==='cost'?'耗时与 Token':'逐步审批',val);
      x-=width+36;
    }
  }
  function loopLabel(m,loop,x,y,small=false) {
    const compact=m.layout.phone&&cam.l<.5;
    const title='第 '+(loop.i+1)+' 次退回';
    const s=compact?title:loop.closed?title+(small?'':' · 已复验'):title+' · '+loop.title;
    const size=compact?14:small?15:16;
    ctx.font='530 '+size+'px '+font;
    const w=Math.min(290,ctx.measureText(s).width+size*3.1);
    x=clamp(x,w/2+10,at(m.layout.width,cam.l)-w/2-10);
    const hover=hovered(m,'loop',loop),col=fg('violet');
    box(ctx,x-w/2,y-16,w,32,16,hover?'#493879':'#221f42',alpha(col,hover?.92:.45),1.2);
    ctx.save();ctx.translate(x-w/2+18,y);
    ctx.beginPath();ctx.arc(0,0,6.1,-2.45,PI*.93);stroke(ctx,col,1.7);
    seg(ctx,[[-4,-9],[-6,-3],[-.5,-3]],col,1.7);ctx.restore();
    text(s,x+10,y+.6,size,'#dacbff',550,'center',w-36);
    if(ctx.globalAlpha>.5)hit(m,'loop',loop,x-w/2-2,y-20,w+4,40,title,'沿实际派发记录回放');
    const [u,v]=screen(x-w/2,y-16);
    labels.push([u,v,w*cam.z,32*cam.z,16*cam.z]);
  }
  function collapsed(m,w,h) {
    const {phone,count,ov,left}=m.layout;
    const n=m.groups.length;
    const y=phone?177:151;
    if(!n){
      text(m.view.state==='offline'?'记录暂时不可用':'还没有已登记的任务',w*.6,y,24,mid,480,'center');
      return;
    }
    const size=(w-left-25)/n;
    if(size<(phone?26:50)){
      const perRow=Math.floor((w-left-30)/(phone?36:52));
      const rows=Math.ceil(n/perRow);
      const dh=Math.min((phone?123:157)/rows,22);
      for(const g of m.groups){
        const x=left+(g.i%perRow)*(w-left-30)/perRow;
        const yy=y+(Math.floor(g.i/perRow)-rows/2)*dh;
        box(ctx,x,yy,(w-left-30)/perRow-5,dh*.72,2,alpha(fg(g.tone),g.tone==='grey'?.35:.85));
      }
    }else {
      const named=m.infinity&&!phone&&size>=130;
      const r=Math.min(named?61:49,size*(m.infinity?.345:.42));
      const cy=named?y-20:y;
      for(const g of m.groups){
        const x=left+(g.i+.5)*size,prev=m.groups[g.i-1];
        if(m.infinity&&prev&&prev.stage.epoch===g.stage.epoch&&size>47){
          const hot=g.focus.length>0&&g.tone==='blue';
          const tone=advanceTone(prev,g,hot);
          const a=x-size+r*.97,b=x-r*.97;
          if(named)ribbon(a,cy,b,cy,tone,hot,.68);
          else line([[a,cy],[b,cy]],tone,hot,true,false,1.35);
        }
        chip(x,cy,r,g.icon,g.tone,!!g.focus.length);
        if(named)text(g.name,x,cy+r+31,19.5,g.tone==='blue'?fg('blue'):ink,570,'center',size-10);
        else if(!phone)text(digit(g.i+1),x,cy+r+20,15,mid,500,'center',Infinity,mono);
      }
    }
    const units=m.infinity||m.origin==='workflow'?' 个阶段':' 个依赖组';
    text(n+units+'   ·   '+m.nodes.length+' 个任务   ·   点击展开',left+(w-left-25)/2,h-45,phone?17:18,mid,510,'center');
  }
  function phoneStages(m,w,level,loop) {
    const v=m.view,stats=m.analysis.m;
    text(m.headline,26,41,23,ink,580,'left',302);
    text(shortTime(stats?.elapsed_ms),w-25,42,18,fg(v.tone),540,'right');
    text([stats?.usage?.total!=null?token(stats.usage):'',
      m.loops.length?m.loops.length+' 次退回':'',m.groups.length+' 个阶段'].filter(Boolean).join('  ·  '),26,79,16,mid,470);
    seg(ctx,[[26,107],[w-26,107]],'#bce2ff28');
    for(const e of m.joins){
      if(e.to.i!==e.from.i+1)continue;
      const from=e.from,to=e.to,hot=to.tone==='blue'&&!m.open;
      const t=hot?'blue':to.tone==='green'?'green':'grey';
      const x=85;
      line([[x,from.y[1]+47],[x,to.y[1]-52]],t,hot,t==='green',t==='grey',1.9);
    }
    if(loop?.edges.length){
      const {from,to}=loop.edges[0];
      const x=440,y=from.group.y[1],yy=to.group.y[1];
      const points=y===yy?[[400,y+18],[x,y+18],[x,y-18],[400,y-18]]:
        [[403,y],[x,y],[x,yy],[403,yy]];
      line(rounded(points,17),'violet',!loop.closed&&m.view.state==='active',true,false,2.1);
      if(level<1.5)hit(m,'loop',loop,406,Math.min(y,yy)-34,67,Math.abs(y-yy)+68,'第 '+(loop.i+1)+' 次退回','查看返修路径');
    }
    for(const g of m.groups){
      const y=g.y[1],x=166;
      const state=g.label,stats=g.stats;
      text(g.name,x,y-30,21,ink,580,'left',230);
      text([state,stats.active!=null?shortTime(stats.active):''].filter(Boolean).join(' · '),x,y+4,17,fg(g.tone),520,'left',222);
      const unit=193/g.tasks.length;
      for(let j=0;j<g.tasks.length;j++){
        const n=g.tasks[j];
        box(ctx,x+unit*j,y+33,unit*.91,6,3,alpha(fg(n.tone),n.tone==='grey'?.34:.89));
      }
      if(level>.52&&level<1.5)hit(m,'group',g,20,y-58,379,116,g.name,g.label);
    }
  }
  // The two lobes stand for planning and measuring. A packet only orbits
  // when a new frontier is being chosen or a recorded change is replayed.
  function infinityMark(x,y,r,live){
    const pts=[],hue=ctx.createLinearGradient(x-r,0,x+r,0);
    hue.addColorStop(0,'#78f1d1');hue.addColorStop(.48,'#58d5ff');hue.addColorStop(1,'#b39bff');
    for(let i=0;i<=112;i++){
      const a=i/112*TAU;
      pts.push([x+r*Math.cos(a),y+r*.49*Math.sin(2*a)]);
    }
    seg(ctx,pts,'#49beff14',15);seg(ctx,pts,'#49beff32',8);seg(ctx,pts,hue,4.1);
    seg(ctx,pts.slice(78,91),'#102740',8);seg(ctx,pts.slice(76,93),hue,4.1);
    if(live)register(pts,'blue',1.08);
  }
  function infHeader(m,w,groups,focus,trace){
    const slim=m.layout.phone;
    const scope=focus?groups.slice(0,focus.i+1):groups;
    const facts=S.receipts(scope);
    const done=facts.acceptance==='PASS',fail=facts.acceptance==='FAIL';
    const selected=focus?.stage;
    const title=selected?.name||(done?'验收通过':fail?'验收未通过':m.headline);
    const current=groups.at(-1);
    const first=scope.find(g=>g.stage.epoch===scope.at(-1).stage.epoch&&g.stage.evidence?.functional<100&&g.stage.evidence.functional!=null);
    const gains=first&&facts.functional===100?'功能覆盖率从 '+first.stage.evidence.functional+'% 提升到 100%':'';
    const reason=selected?.reason||(done?gains||'全部必经检查已通过，工程与验收证据已冻结。':
      fail?'交付复核未通过，请查看最后一步的验收记录。':m.source.wait||current.stage.reason||'根据新证据选择下一步。');
    const waiting=current.stage.action==='planning'&&current.stage.status==='RUNNING';
    if(slim){
      infinityMark(52,47,27,waiting);
      text(title,100,46,25,ink,630,'left',347);
      text(reason,29,89,17,mid,460,'left',422);
      const metric=v=>v===null?'缺证':v==null?'待测':v+'%';
      text('代码  '+metric(facts.code)+'     功能  '+metric(facts.functional)+'     门槛  100%',29,126,16,fg('blue'),510,'left',422);
      if(cam.l>.77&&cam.l<1.35)hit(m,'conditions',null,15,13,w-30,130,'查看放行条件','覆盖率和逐次实测证据');
      seg(ctx,[[24,146],[w-24,146]],'#6db4d430');
      return;
    }
    infinityMark(83,67,38,waiting||!!trace);
    text(title,149,49,29,ink,610,'left',530);
    const status=selected?focus.label:done?'已冻结':fail?'有缺口':m.view.label;
    const width=Math.min(ctx.measureText(title).width,530);
    pill(status,170+width,49,selected?focus.tone:done?'green':fail?'red':m.view.tone,15,'left',168);
    text(reason,150,90,17.5,mid,460,'left',659);
    const compile=facts.build,lint=facts.check_lint;
    const value=k=>facts[k]===null?'缺证':facts[k]==null?'待测':facts[k]+'%';
    const color=k=>facts[k]===undefined?'grey':facts[k]===100?'green':'red';
    const tools=compile&&compile!=='PASS'||lint&&lint!=='PASS'?'未通过':compile?'通过':'待测';
    const badges=[[lint?'构建与 lint':'工程构建',tools,tools==='通过'?'green':tools==='待测'?'grey':'red'],
      ['代码覆盖率',value('code'),color('code')],['功能覆盖率',value('functional'),color('functional')],
      ['故障检出',facts.mutants?facts.killed+' / '+facts.mutants:'待测',facts.mutants?facts.killed===facts.mutants?'green':'red':'grey']];
    for(const [i,[label,v,t]] of badges.entries()){
      const x=w-554+i*155;
      text(label,x,45,16,mid,470,'center',150);
      text(v,x,85,24,fg(t),580,'center',148,digitFont);
      if(i)seg(ctx,[[x-77,42],[x-77,86]],'#94cada24');
    }
    if(cam.l>.77&&cam.l<1.35)hit(m,'conditions',null,w-630,15,618,96,'查看放行条件','按配置与种子分别核验，显示最低值');
    seg(ctx,[[42,123],[w-42,123]],'#76c6f228');
  }
  function stationLabel(g){
    const e=g.stage.evidence;
    if(e?.scenarios==='FAIL')return '必测场景未通过';
    if(e?.functional!=null&&e.functional<100)return '功能 '+e.functional+'% · 未通过';
    if(e?.code!=null&&e.code<100)return '代码 '+e.code+'% · 未通过';
    if(e?.functional===100&&e?.code===100&&e.gate==='PASS')return '双覆盖 100%';
    if(g.stage.action==='consult'&&g.stage.status==='DONE')return new Set(g.tasks.filter(n=>n.role==='expert').map(n=>n.task)).size+' 项专项分析';
    if(g.focus.length>1&&g.tone==='blue')return g.focus.length+' 项并行中';
    if(g.stage.action==='coauthor'&&g.stats.parallel>0)return '双侧并行';
    return g.label;
  }
  // Use the free row for the dispatches behind the newest decision. A
  // pictured task always points to the corresponding recorded occurrence.
  function phaseDispatch(m,g,w,h,level){
    const slots=g.tasks.filter(n=>n.status!=='CANCELLED'&&n.status!=='SKIPPED');
    if(!slots.length)return;
    const band=g.y[1]+136,room=h-band>420?200:h-band;
    if(room<152||level<.93||level>1.25)return;
    const y=band+room*.5,wide=room>310;
    const height=wide?185:128;
    const visible=slots.length<=5?slots:[slots[0],...slots.slice(-4)];
    const label=slots.length>visible.length?'显示 '+visible.length+' / '+slots.length+' 项':
      g.focus.length>1?g.focus.length+' 项并行中':g.stats.parallel>0?'并行重叠 '+shortTime(g.stats.parallel):
      g.stage.status==='RUNNING'?'当前工作':'本阶段记录';
    const start=299,width=(w-64-start)/visible.length;
    const fill=alpha(fg(g.tone),.034);
    box(ctx,59,y-height/2,w-118,height,20,fill,'#a3cbe327',1.5);
    text('阶段 '+digit(g.i+1)+'  ·  '+slots.length+' 项任务',94,y-17,19,ink,580,'left',197);
    text(label,94,y+22,16.5,fg(g.tone),480,'left',188);
    for(const [j,n] of visible.entries()){
      const u=start+j*width;
      const live=n.status==='RUNNING';
      const tone=n.tone;
      const color=fg(tone);
      const title=n.role==='planner'?n.status==='DONE'?'确定下一步':'分析已有证据':n.name;
      const elapsed=shortTime(n.stats.active);
      const sub=[n.label,elapsed==='—'?'':elapsed].filter(Boolean).join('  ·  ');
      const hoveredTask=hovered(m,'dispatch',n);
      seg(ctx,[[u,y-height*.25],[u,y+height*.25]],'#92b7d333',1.25);
      if(hoveredTask)box(ctx,u+9,y-height/2+8,width-19,height-16,15,alpha(color,.073),alpha(color,.24));
      if(live){
        haze(ctx,u+42,y,76,66,color,.11);
        ring(ctx,u+38,y,13,.88,tone,1.6);
        if(!scene.moving){
          const [x1,y1]=screen(u+38,y);
          halos.push({x:x1,y:y1,r:18*cam.z,tone,alpha:ctx.globalAlpha,chip:true});
        }
      }
      dot(ctx,u+38,y,5.1,color);
      const cx=u+67;
      const meta=[n.actor,n.stats.usage.total!=null?token(n.stats.usage):''].filter(Boolean).join('  ·  ');
      text(meta,cx,y-(wide?39:32),16.5,mid,480,'left',width-80);
      text(title,cx,y,22,ink,575,'left',width-80);
      text(sub,cx,y+(wide?39:32),16.5,color,520,'left',width-80);
      hit(m,'dispatch',n,u+7,y-height/2+8,width-16,height-16,title,sub);
    }
  }
  function advanceTone(prev,next,live){
    return prev.tone==='violet'||next.stage.action==='revise'?'violet':
      prev.tone==='red'?'red':live?'blue':next.tone==='grey'?'grey':'green';
  }
  function growingScene(m,w,h,level,trace){
    const {phone,columns}=m.layout;
    const expand=smooth(level-1),alphaStage=1-smooth((level-1.03)/.6);
    const visible=trace?.wave?.stage?m.groups.slice(0,trace.wave.stage.i+1):m.groups;
    const last=visible.at(-1);
    const focus=visible.find(g=>hovered(m,'group',g))||trace?.wave?.stage;
    const pos=g=>({x:at(g.x,level),y:at(g.y,level),r:at(g.radius,level)});
    const opacity=smooth((level-.38)/.53)*alphaStage;
    saved(1-smooth(level/.6),()=>{leftLabel(m,h,phone);collapsed(m,w,h);});
    saved(opacity,()=>{
      infHeader(m,w,visible,focus,trace);
      if(!phone)phaseDispatch(m,last,w,h,level);
      for(let i=1;i<visible.length;i++){
        const g=visible[i],prior=visible[i-1];
        if(g.stage.epoch!==prior.stage.epoch)continue;
        const p=pos(prior),q=pos(g),bend=i%columns===0;
        const live=g===trace?.wave?.stage||(!trace&&g.focus.length>0&&g.tone==='blue');
        const tone=advanceTone(prior,g,live);
        if(phone){
          const pts=[[p.x,p.y+p.r*.89],[q.x,q.y-q.r*.96]];
          line(pts,tone,live,true,false,1.55);
        }else if(bend){
          const sign=(i/columns)%2?1:-1,side=p.x+sign*156;
          const pts=rounded([[p.x+sign*p.r*.93,p.y],[side,p.y],[side,q.y],[q.x+sign*q.r*.98,q.y]],49);
          line(pts,tone,live,true,false,1.92);
        }else{
          const sign=q.x>=p.x?1:-1;
          ribbon(p.x+sign*p.r*.94,p.y,q.x-sign*q.r*.99,q.y,tone,live,.77);
        }
      }
      const spare=columns-1-last.i%columns;
      if(!phone&&spare>0&&level>.91){
        const {x,y}=pos(last);
        const sign=Math.floor(last.i/columns)%2?-1:1;
        const left=sign>0?x+154:74,right=sign>0?w-74:x-154;
        const next=last.stage.outlook?.[0];
        const approval=last.stage.evidence?.acceptance;
        const isEnd=!!approval&&last===m.groups.at(-1);
        const color=isEnd?last.tone:'blue',v=fg(color);
        const xx=left+26,ww=right-left;
        if(isEnd||next||!trace){
          if(!isEnd)ctx.setLineDash([5,6]);
          box(ctx,left,y-36,ww,132,19,alpha(v,.032),alpha(v,.26),1.4);ctx.setLineDash([]);
          const active=last.focus.filter(n=>n.status==='RUNNING'&&n.role!=='planner');
          const showTeam=!isEnd&&active.length&&ww>625&&h-last.y[1]<280;
          const planning=last.stage.action==='planning';
          const heading=showTeam?'当前分工  ·  '+active.length+' 项执行中':next?'后续候选  ·  待规划':
            planning?'AI 正在规划':'下一步  ·  等待新证据';
          text(isEnd?'最终核验  ·  '+(approval==='PASS'?'通过':'未通过'):heading,
            xx,y-3,18,v,560,'left',ww-45);
          const detail=showTeam?active.map(n=>n.name).join('   /   '):next||last.stage.goal||'本轮完成后重新规划';
          const explanation=showTeam&&next?'后续候选  ·  '+next:next?'候选不计入执行路径':
            planning?'提案核验通过后派发工作':'收到结果后选择下一步';
          text(isEnd?m.analysis.gates.length+' 条审批与控制记录':detail,xx,y+35,22,ink,590,'left',ww-48);
          text(isEnd?'查看每次决定和对应证据  →':explanation,xx,y+70,16,mid,470,'left',ww-45);
          if(isEnd&&level<1.35)hit(m,'decisions',null,left,y-36,ww,132,'逐步审批','查看每次决定和对应证据');
        }
      }
    });
    for(const g of visible){
      const {x,y,r}=pos(g);
      const hot=g===trace?.wave?.stage||!trace&&g.focus.length>0&&g.tone==='blue';
      const hover=hovered(m,'group',g),t=trace&&!trace.wave.stage?trace.groups.get(g)?.tone||'grey':g.tone;
      const sub=stationLabel(g),when=shortTime(g.stats.active);
      const info=[sub,when==='—'?'':when].filter(Boolean).join('  ·  ');
      saved(opacity,()=>{
        if(hover||hot)haze(ctx,x,y,132,117,fg(t),.14);
        const number=digit(g.i+1),col=t==='green'?mid:fg(t);
        if(phone){
          text(number,142,y-18,15,fg(t),540,'left',36,mono);
          text(g.name,181,y-18,22,ink,590,'left',257);
          text(info,142,y+18,17,col,470,'left',290);
          if(level>.61&&level<1.5)hit(m,'group',g,21,y-56,w-42,112,g.name,info);
        }else{
          const size=21;
          ctx.font='580 '+size+'px '+font;
          const length=Math.min(190,ctx.measureText(g.name).width);
          text(number,x-length/2-16,y+74,15,fg(t),560,'left',33,mono);
          text(g.name,x-length/2+15,y+73,size,hover?fg(t):ink,580,'left',192);
          text(info,x,y+104,16.2,col,480,'center',255);
          if(level>.58&&level<1.5)hit(m,'group',g,x-123,y-59,246,181,g.name,g.stage.reason||info);
        }
      });
      if(level>1&&level<2&&m===scene.focus){
        const [u,v]=screen(x,y);
        for(const n of g.tasks){
          const [xx,yy]=screen(n.x,n.y);
          if(visible.length<26||g===scene.phase||Math.abs(xx-viewport.cx)<viewport.width*.62)
            fans.push({u,v,xx,yy,p:level-1,tone:t,rank:n.rank,j:n.col,selected:scene.phase===g});
        }
      }
      saved(smooth((level-.39)/.55),()=>chip(mix(x,g.x[2]-g.width[2]*.5+49,expand),y,r,g.icon,t,hot&&expand<.42,hover));
    }
  }
  function stageScene(m,w,h,level,loop,trace) {
    if(m.infinity)return growingScene(m,w,h,level,trace);
    const {phone,count}=m.layout;
    const b=smooth(level),expand=smooth(level-1),compact=phone&&level<.5;
    const weight=1-smooth((level-1.04)/.58);
    const shift=level<1?smooth((level-.15)/.69):1;
    const mini=m.groups.length>count;
    saved((1-shift)*weight,()=>leftLabel(m,h,phone));
    const vertical=phone?smooth((level-.22)/.54):0;
    if(phone)saved(vertical*weight,()=>phoneStages(m,w,level,loop));
    else saved(shift*weight,()=>moduleTitle(m,w));
    if(mini&&level<.64){
      saved(1-smooth(level/.65),()=>collapsed(m,w,h));
      if(level<.37)return;
    }
    const stagePos=g=>({
      x:at(g.x,level),y:at(g.y,level),r:at(g.radius,level)
    });
    const hide=mini?smooth((level-.37)/.65):1;
    saved(weight*hide*(1-vertical),()=>{
      for(const e of m.joins){
        const a=stagePos(e.from),b=stagePos(e.to);
        const live=e.to.tasks.some(n=>n.status==='RUNNING')&&e.links.some(l=>l.from.tone==='green')&&
          !m.open?.targets.some(n=>n.group===e.to);
        const passed=e.links.some(l=>l.to.tone==='green'&&l.from.tone==='green');
        const tone=live?'blue':passed?'green':'grey';
        if(e.to.i===e.from.i+1)ribbon(a.x+a.r*.76,a.y,b.x-b.r*.76,b.y,tone,live,compact?.55:1);
        else{
          const row=Math.max(20,Math.min(a.y-a.r,b.y-b.r)-12);
          line(rounded([[a.x,a.y-a.r*.78],[a.x,row],[b.x,row],[b.x,b.y-b.r*.81]]),tone,live,passed,!passed&&!live);
        }
      }
      if(loop?.edges.length){
        const {from,to}=loop.edges[0];
        const a=stagePos(from.group),b=stagePos(to.group),self=from.group===to.group;
        const r=compact?37:63;
        const y=mix(phone?108:40,142,smooth(level));
        const start=a.x+(self?r*.74:0),end=b.x-(self?r*.74:0);
        const t1=a.y-a.r*(self?.5:.78),t2=b.y-b.r*(self?.5:.86);
        const p=rounded([[start,t1],[start,y],[end,y],[end,t2]],self?25:43);
        line(p,'violet',m.view.state==='active'&&!loop.closed&&loop.targets.some(n=>n.status==='RUNNING')||hovered(m,'loop',loop),true,false,compact?1.6:2.15);
        loopLabel(m,loop,(start+end)/2,y);
      }
    });
    for(const g of m.groups){
      const {x,y,r}=stagePos(g),area=at(g.width,level);
      const active=!!g.focus.length;
      const hover=hovered(m,'group',g);
      const live=active&&g.tone==='blue';
      const y1=y+r*(compact?1.24:1.15);
      const size=compact?14.9:mix(19,23,b);
      saved(weight*hide*(1-vertical),()=>{
        if(hover)haze(ctx,x,y+r*.35,r*1.55,r*1.8,fg(g.tone),.12);
        const label=(compact||area<223)?g.short:g.name;
        const color=active?fg(g.tone):g.tone==='grey'&&!hover?'#acbed6':ink;
        text(label,x,y1,size,color,580,'center',area-9);
        const t=g.stats.active!=null?shortTime(g.stats.active):g.label;
        if(compact){
          text(active?g.label:t,x,y1+28,14,active?fg(g.tone):mid,500,'center',area-7);
        }else{
          const sub=active?g.label+(g.stats.active!=null?'  ·  '+t:''):g.stats.active!=null?g.label+'  ·  '+t:t;
          text(sub,x,y1+mix(35,41,b),mix(16,17,b),active?fg(g.tone):mid,460,'center',area-18);
        }
        saved(shift,()=>{
          const yy=y1+86;
          const width=Math.min(area-62,213),unit=(width+4)/g.tasks.length;
          for(let j=0;j<g.tasks.length;j++){
            const n=g.tasks[j],col=fg(n.tone);
            box(ctx,x-width/2+j*unit,yy,unit-Math.min(unit*.18,4),6,3,alpha(col,n.tone==='grey'?.24:.84));
          }
          const sum=token(g.stats.usage,m.source.demo);
          const desc=[g.done+' / '+g.count+' 项完成',sum&&!m.source.demo?sum:''].filter(Boolean).join('  ·  ');
          text(desc,x,yy+38,16,mid,480,'center',area-12);
        });
        if(level<1.52)hit(m,'group',g,x-area*.475,y-r*.97,area*.95,r*2.85+shift*102,
          g.name,[g.label,t!==g.label?t:'',token(g.stats.usage,m.source.demo)].filter(Boolean).join(' · '));
      });
      const color=trace?trace.groups.get(g)?.tone||'grey':g.tone;
      if(level>1&&level<2&&m===scene.focus&&fans.length<130){
        // Particles end on the precise task slots belonging to this stage.
        // Reversing the lens runs the same projection backwards.
        const [u,v]=screen(x,y);
        for(const n of g.tasks){
          const [xx,yy]=screen(n.x,n.y);
          fans.push({u,v,xx,yy,p:level-1,tone:color,rank:n.rank,j:n.col,selected:scene.phase===g});
        }
      }
      saved(hide,()=>chip(mix(x,g.x[2]-g.width[2]*.5+49,expand),y,r,g.icon,color,live&&!trace&&expand<.39,hover));
    }
  }


  function taskPath(m,e) {
    const a=e.from,b=e.to;
    if(a.moved||b.moved){
      const moved=S.reroute(m,a,b);
      if(moved)return rounded(moved,15);
    }
    const p=a.group,q=b.group;
    const east=p.x[2]+p.width[2]/2,west=q.x[2]-q.width[2]/2;
    const top=b.y-b.h/2-3,base=a.y+a.h/2+2;
    const rt=a.x+a.w/2+2,lt=b.x-b.w/2-3;
    if(p===q&&p.rows[a.rank].length>3){
      const sign=a.bank?1:-1;
      const port=a.x+sign*(a.w/2+1);
      const x=p.x[2]+sign*(p.width[2]/2-14);
      return rounded([[port,a.y+11],[x,a.y+11],[x,top-9],[b.x,top-9],[b.x,top]],13);
    }
    if(p===q&&p.rows[b.rank].length>3){
      const sign=b.bank?1:-1;
      const x=q.x[2]+sign*(q.width[2]/2-4);
      return rounded([[a.x,base],[a.x,base+8],[x,base+8],[x,b.y-11],[b.x+sign*(b.w/2+1),b.y-11]],13);
    }
    if(p===q&&b.rank===a.rank+1) {
      const y=(base+top)/2;
      return rounded([[a.x,base],[a.x,y],[b.x,y],[b.x,top]],17);
    }
    if(p===q){
      const x=east-10;
      return rounded([[rt,a.y],[x,a.y],[x,b.y],[b.x+b.w/2+2,b.y]],14);
    }
    const right=p.i<q.i;
    const x1=right?east-10:east-p.width[2]+10;
    const x2=right?west+9:west+q.width[2]-9;
    // When a fork spans several visual rows, distribute on the outer
    // channels. No wire crosses through an unrelated review card.
    if(q.rows[b.rank].length>3&&p!==q){
      if(!b.bank)return rounded([[rt,a.y],[west-2,a.y],[west-2,b.y-10],[lt,b.y-10]],12);
      const topLane=q.lanes[0][0].y-q.lanes[0][0].h/2-15;
      const xx=q.x[2]+q.width[2]/2-4;
      return rounded([[rt,a.y],[west-2,a.y],[west-2,topLane],[xx,topLane],[xx,b.y-11],[b.x+b.w/2+2,b.y-11]],15);
    }
    if(p.rows[a.rank].length>3&&p!==q){
      const exit=p.lanes.at(-1)[0].y+a.h/2+13;
      const xx=p.x[2]+(a.bank?1:-1)*(p.width[2]/2-14);
      const xx2=b.bank?west+8:west-5;
      if(!a.bank){
        return rounded([[a.x-a.w/2,a.y+10],[xx,a.y+10],[xx,exit],[xx2,exit],[xx2,b.y],[lt,b.y]],14);
      }
      return rounded([[rt,a.y+10],[xx,a.y+10],[xx,top-12],[b.x,top-12],[b.x,top]],13);
    }
    const onRight=a.bank+1===p.lanes[a.lane].length;
    const rowCross=b.col!==0||!onRight;
    const source=onRight?[[rt,a.y]]:[[a.x,base],[a.x,base+13],[x1,base+13]];
    const target=b.col===0?[[lt,b.y]]:[[x2,top-14],[b.x,top-14],[b.x,top]];
    if(q.i===p.i+1) {
      const x=west+(e.secondary?9:-3);
      const sy=onRight?a.y:base+13,ty=b.col===0?b.y:top-14;
      return rounded([...source,[x,sy],[x,ty],...target],rowCross?13:24);
    }
    const lane=161;
    return rounded([...source,[x1,source.at(-1)[1]],[x1,lane],[x2,lane],[x2,target[0][1]],...target],17);
  }
  function returnPath(m,loop,trace) {
    if(!loop?.edges.length)return;
    const p=loop.edges[0].from;
    const sx=p.x+p.w/2+2,edge=p.group.x[2]+p.group.width[2]/2-14;
    const y=157;
    const live=trace?trace.wave.loop===loop:!loop.closed&&m.view.state==='active'&&loop.targets.some(n=>n.status==='RUNNING')||hovered(m,'loop',loop);
    let center=0;
    for(const [i,e] of loop.edges.entries()){
      const a=e.from,b=e.to;
      const xx=a===p?edge:a.x+a.w/2+15;
      const end=b.y-b.h/2-3;
      const far=xx-b.x;
      let pts;
      if(a.moved||b.moved){
        const u=a.x+a.w/2+8;
        pts=[[a.x+a.w/2,a.y],[u,a.y],[u,y],[b.x,y],[b.x,end]];
      }else if(b.rank){
        const left=b.group.x[2]-b.group.width[2]/2+10;
        pts=[[a.x+a.w/2+1,a.y],[xx,a.y],[xx,y],[left,y],[left,end-13],[b.x,end-13],[b.x,end]];
      }else pts=[[a.x+a.w/2+1,a.y],[xx,a.y],[xx,y],[b.x,y],[b.x,end]];
      const path=rounded(pts,24);
      seg(ctx,path,'#132039',5.5);
      line(path,'violet',live,true,false,2.28);
      center+=b.x;
      if(!i)dot(ctx,sx,p.y,3,fg('violet'));
    }
    center/=loop.edges.length;
    loopLabel(m,loop,(center+edge)*.5,y,true);
  }
  function iconSmall(c,sym,x,y,tone,size=1){
    const col=fg(tone);
    c.save();c.translate(x,y);c.scale(size,size);
    if(sym==='eda'){
      seg(c,[[-10,0],[-6,0],[-6,-6],[0,-6],[0,5],[5,5],[5,0],[10,0]],col,1.9);
    }else if(sym==='scheduler'){
      seg(c,[[0,-9],[9,0],[0,9],[-9,0]],col,1.75,alpha(col,.13));dot(c,0,0,2,col);
    }else if(['gpt','gemini','auditor','designReview','verifyReview','resultReview'].includes(sym)){
      bevel(c,'M0 -9 L8 -6 Q9 5 0 9 Q-9 5 -8 -6 Z',alpha(col,.12),col,1.6);
      seg(c,[[-3,0],[-1,2],[3,-3]],col,1.45);
    }else{
      seg(c,[[0,-9],[8,-4],[8,4],[0,9],[-8,4],[-8,-4]],col,1.6,alpha(col,.09));
      seg(c,[[-3,-2],[3,-2]],col,1.9);seg(c,[[-2,2],[2,2]],col,1.65);
    }
    c.restore();
  }
  function taskCard(m,n,trace,selected) {
    const hover=selected===n;
    const hot=trace?trace.active.has(n):n.status==='RUNNING';
    const state=trace?.state.get(n);
    const t=trace?state?.tone||'grey':n.tone;
    const col=fg(t),muted=t==='grey';
    const skipped=!trace&&n.status==='SKIPPED';
    const x=n.x-n.w/2,y=n.y-n.h/2,w=n.w,h=n.h;
    const slim=w<200;
    const metrics=state?.metric?window.CollabModel.collect([state.metric]):!trace?n.stats:null;
    const label=trace?state?.label||(trace.remaining.has(n)?'尚未回放':'本段未执行'):n.label;
    const clock=metrics?.active!=null?taskTime(metrics.active):'';
    const tick=trace?state?.metric?.attempt:Math.max(n.stats.tasks.length,n.events.length);
    const textWidth=w-(slim?19:59);
    const pulse=hot||hover;
    const dimmed=trace&&!state;
    const alpha0=dimmed&&!hover?.48:skipped&&!hover?.61:1;
    const meter=scene.focus===m&&scene.measurements,entry=meter?.values?.get(n);
    const peak=entry&&meter.top===n;
    saved(alpha0,()=>{
      if(pulse||peak)haze(ctx,n.x,n.y,w*.86,85,peak?'#ffc282':col,.21);
      const fill=grad(ctx,x,y,x+w,y+h,hot?palette[t][3]:'#18283d',hot?'#10294b':'#101d2f');
      if(skipped)ctx.setLineDash([4,5]);
      box(ctx,x,y,w,h,14,'#0e1929',null);
      box(ctx,x,y,w,h,14,fill,peak?'#f8c588':alpha(col,hover||hot?.97:muted?.27:.51),hover||hot||peak?1.85:1.05);
      ctx.setLineDash([]);
      if(hover)corners(x-4,y-4,w+8,h+8,t,8);
      if(n.moved){
        const number=digit(n.group.i+1);
        box(ctx,x+8,y-9,29,17,6,'#203956','#7997bd',.8);
        text(number,x+22.5,y,12.5,'#d6ebff',570,'center',26,mono);
      }
      if(!slim){
        box(ctx,x+11,y+18,34,34,10,alpha(col,.1),alpha(col,.21));
        iconSmall(ctx,n.role,x+28,y+35,t);
      }
      const x0=x+(slim?12:55);
      const size=slim?16:18;
      text(n.name,x0,y+23,size,muted?'#c0cee3':ink,570,'left',textWidth-3);
      if(meter){
        const label=entry?entry.label:meter.kind==='tokens'?n.stats.usage.jobs?'未上报':'—':'未记录';
        text(label,x0,y+46,slim?13.8:15,peak?'#ffcf8d':entry?ink:dim,500,'left',textWidth-5);
        if(entry){
          const len=(textWidth-7)*entry.ratio*scene.amount;
          const fill=peak?'#ffc886':'#74dcff';
          box(ctx,x0,y+59,textWidth-7,4,2,'#88afe438');
          if(len>0)box(ctx,x0,y+59,Math.max(2,len),4,2,grad(ctx,x0,0,x0+len,0,peak?'#f48560':'#677efd',fill));
        }
      }else{
        const sub=[label,clock].filter(Boolean).join(' · ');
        dot(ctx,x0+3,y+49,3.1,col);
        text(sub,x0+12,y+50,slim?13.5:14.8,muted?mid:col,480,'left',textWidth-16);
      }
      if(tick>1&&(!muted||hover)){
        ctx.font='580 12px '+font;
        const num=trace?'第 '+tick+' 次':'×'+tick;
        const dx=ctx.measureText(num).width+12;
        box(ctx,x+w-dx-9,y-8,dx,17,6,'#1b2e49','#466280',.8);
        text(num,x+w-dx/2-9,y+.5,12.5,'#bdd3ec',550,'center',dx,mono);
      }
      if(pulse){
        const [u,v]=screen(n.x,n.y);
        halos.push({x:u,y:v,w:w*cam.z,h:h*cam.z,tone:t,chip:false,alpha:ctx.globalAlpha});
      }
    });
    if(cam.l>1.52){
      const subtitle=[n.task,n.actor,label,clock,token(metrics?.usage,m.source.demo)].filter(Boolean).join('  ·  ');
      hit(m,'task',n,x-2,y-3,w+4,h+6,n.name,subtitle);
    }
  }
  function taskTime(ms){
    if(ms<60000)return shortTime(ms);
    return (ms>=3600000?Math.floor(ms/3600000)+':':'')+digit(Math.floor(ms/60000)%60)+':'+digit(Math.floor(ms/1000)%60);
  }
  function taskScene(m,w,h,trace,loop,chosen) {
    const d=smooth((cam.l-1.18)/.82);
    if(!d)return;
    const z=cam.z;
    const selected=m.nodes.find(n=>hovered(m,'task',n))||chosen;
    saved(d,()=>{
      for(const g of m.groups){
        const x=g.x[2],width=g.width[2]-16;
        const sx=originX+x*z;
        if(sx+width*z/2<-12||sx-width*z/2>viewport.width+12)continue;
        const hover=hovered(m,'phase',g)||scene.phase===g;
        const record=trace?.groups.get(g);
        const t=trace?record?.tone||'grey':g.tone;
        box(ctx,x-width/2,18,width,h-37,18,alpha(fg(t),hover?.067:.019),
          alpha(fg(t),hover?.34:.1),1);
        const right=x+width/2,mark=x-width/2+78;
        const wide=width>271&&m.groups.length<=5;
        text(g.name,mark,52,width<216?18:20,ink,580,'left',width-(wide?129:86));
        if(wide)text(digit(g.i+1),right-19,52,15,dim,540,'right',40,mono);
        // A small glyph is the same moving object as the larger stage emblem.
        const stats=trace?record?.stats:g.stats,metric=stats&&taskTime(stats.active);
        const count=trace?(record?.count||0)+' 次':g.done+' / '+g.count;
        const info=g.unit?'子模块':stats?.active!=null?metric:trace?record?'已记录':'—':g.label;
        text(info,mark,85,16,t==='grey'?mid:fg(t),510,'left',width-(width>248?159:88));
        if(width>248)text(count,right-20,85,15,mid,490,'right',70,mono);
        if(!m.source.demo&&stats?.usage.total!=null)text(token(stats.usage),x,119,15,mid,480,'center',width-22);
        if(cam.l>1.52)hit(m,'phase',g,x-width/2,18,width,114,g.name,'查看阶段耗时和每次执行');
      }
      // Keep less important prerequisites behind the main route.
      for(const e of m.links){
        const {from:a,to:b}=e;
        const incident=a===selected||b===selected;
        if(e.secondary&&!incident)continue;
        if(!a.moved&&!b.moved&&
           (originX+Math.max(a.group.x[2]+a.group.width[2]/2,b.group.x[2]+b.group.width[2]/2)*z<-22||
            originX+Math.min(a.group.x[2]-a.group.width[2]/2,b.group.x[2]-b.group.width[2]/2)*z>viewport.width+22))continue;
        // A failed check is the reason for the next dispatch. Connect that
        // actual handoff even though the previous node was not a pass.
        const through=trace?trace.links.has(a.id+'>'+b.id):m.infinity?!!(a.start&&b.start):
          a.tone==='green'&&['green','blue','amber','red'].includes(b.tone);
        const lit=trace?through&&trace.active.has(b):through&&b.status==='RUNNING'&&!m.open?.targets.includes(b);
        const prior=trace?trace.state.get(a)?.tone:a.tone;
        const handoff=m.infinity&&through&&(['violet','red'].includes(prior)?prior:null);
        const t=incident?'blue':handoff|| (lit?'blue':through&&!a.prior?'green':'grey');
        const quiet=selected&&!incident;
        const muted=trace&&!through||(!incident&&!through);
        saved(quiet?.22:e.secondary?.65:1,()=>line(taskPath(m,e),t,lit,through||incident,e.secondary||muted,incident?2:1.67));
      }
      for(const e of m.children){
        const a=e.owner,b=e.to;
        ctx.setLineDash([4,6]);
        seg(ctx,rounded([[a.x,a.y+a.h/2],[a.x,h-22],[b.x[2],h-22],[b.x[2],h-44]]),'#92b5ef99',1.55);
        ctx.setLineDash([]);
      }
      returnPath(m,loop,trace);
      if(scene.drag&&m.lookup.get(scene.drag.id)===scene.drag){
        const n=scene.drag;
        ctx.setLineDash([5,6]);
        box(ctx,n.ox-n.w/2,n.oy-n.h/2,n.w,n.h,13,'#87baff08','#89bfee73',1.4);
        seg(ctx,[[n.ox,n.oy],[n.x,n.y]],'#91ceff94',1.2);
        ctx.setLineDash([]);
      }
      for(const n of m.nodes){
        const [x,y]=screen(n.x,n.y);
        if(x+n.w*z<0||x-n.w*z>viewport.width||y+n.h*z<0||y-n.h*z>viewport.height)continue;
        if(d<1){
          const t=smooth((cam.l-1.25-Math.min(n.rank,5)*.027)/.61);
          if(!t)continue;
          saved(t,()=>{
            ctx.translate(n.x,n.y);ctx.scale(.74+.26*t,.65+.35*t);
            ctx.translate(-n.x,-n.y+19*(1-t));
            taskCard(m,n,trace,selected);
          });
        }else taskCard(m,n,trace,selected);
      }
      if(!m.nodes.length)text('尚无可展开的任务',w/2,h/2,24,mid,500,'center');
    });
  }


  let originX=0,originY=0;
  function paint(next) {
    scene=next;cam=scene.camera;
    const {width,height,cx,cy}=viewport;
    const {x,y,z,l}=cam;
    ctx.imageSmoothingQuality=scene.moving?'low':'high';
    ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,width,height);
    if(!scene.moving||z>.16)backdrop();
    paths=[];halos=[];hits=[];labels=[];fans=[];
    for(const m of scene.modules){
      const r=position(m,l),w=r.w,h=r.h;
      originX=cx+(r.x-x-w/2)*z;
      originY=cy+(r.y-y-h/2)*z;
      if(originX>width+5||originY>height+5||originX+w*z<0||originY+h*z<0)continue;
      const focus=scene.focus===m;
      const trace=focus?scene.trace:null;
      const loop=trace?trace.back:m.open||m.loops.at(-1);
      ctx.setTransform(z*dpr,0,0,z*dpr,originX*dpr,originY*dpr);
      hit(m,'module',null,0,0,w,h,m.name,m.headline+' · '+m.nodes.length+' 项任务');
      if(z<(m.layout.phone?.42:.46)&&l<.6){
        condensed(m,w,h);
        continue;
      }
      surface(w,h,m,hovered(m,'module'));
      if(!m.nodes.length){
        const offline=m.view.state==='offline';
        const center=w/2,cy=h/2;
        if(m.source.workflow_id==='infinity'&&m.source.status==='NOT_STARTED'){
          const slim=m.layout.phone||l<.85;
          const first=slim?cy-94:cy-119;
          infinityMark(center,first,slim?46:66,false);
          text(l<.85?m.name:'等待第一份运行记录',center,cy-14,slim?25:32,ink,590,'center',w-56);
          text('Infinity  ·  AI 将根据证据逐段规划',center,cy+36,slim?18:22,fg('blue'),500,'center',w-56);
          text(slim?'构建、双覆盖 100% 与独立评审  →':'RTL 编译或 lint 通过    ·    代码和功能覆盖率均达 100%    ·    独立评审通过',
            center,cy+86,slim?17:20,mid,470,'center',w-46);
          continue;
        }
        text(m.name,center,cy-36,m.layout.phone?24:29,ink,590,'center',w-64);
        text(offline?'运行记录暂时不可用':'等待调度器生成任务',center,cy+13,m.layout.phone?20:23,fg(m.view.tone),520,'center',w-56);
        text(offline?'检查运行目录和监控权限':'有新记录时自动更新',center,cy+51,17,mid,450,'center',w-56);
        continue;
      }
      stageScene(m,w,h,l,loop,trace);
      taskScene(m,w,h,trace,loop,scene.task?.group&&m.groups.includes(scene.task.group)?scene.task:null);
    }
    ctx.setTransform(dpr,0,0,dpr,0,0);
    needFrames=paths.length+halos.length>0;
    return hits;
  }
  function light(c,x,y,r,tone,opacity=1) {
    c.globalAlpha=clamp(opacity);
    c.drawImage(glint(tone),x-r,y-r,2*r,2*r);
  }
  function packet(p,time,index,step=0) {
    const {line:a,count:n,d,tone,power,alpha:o}=p;
    const speed=clamp(d*.5+70,75,285);
    const replay=!!scene.trace;
    const wave=replay?clamp(p.kind==='return'?step*1.16:step*1.97,0,.9999):(time*speed/d+index*.317)%1;
    const gain=Math.min(1,d/80);
    const size=clamp(Math.sqrt(cam.z),.6,1.7);
    const length=clamp(d*.36,20,115);
    const drift=length/d;
    const runs=replay?1:d>380?3:d>155?2:1;
    for(let k=0;k<runs;k++){
      const head=(wave+k/runs)%1;
      const intensity=Math.min(1,head*10,(1-head)*12)*o;
      if(intensity<.004)continue;
      const i=Math.floor(head*n)*4,f=head*n%1;
      const x=mix(a[i],a[i+4],f),y=mix(a[i+1],a[i+5],f);
      if(x<-140||x>viewport.width+140||y<-140||y>viewport.height+140)continue;
      light(fx,x,y,(replay?49:35)*power*size,tone,intensity*.8);
      light(fx,x,y,13*size,tone,intensity);
      // A narrow, tapered core keeps the direction visible between sparks.
      for(let j=1;j<=10;j++){
        const ti=Math.floor(Math.max(0,head-j*drift*.075)*n)*4;
        const tj=Math.floor(Math.max(0,head-(j-1)*drift*.075)*n)*4;
        fx.globalAlpha=intensity*(1-j*.088);
        seg(fx,[[a[ti],a[ti+1]],[a[tj],a[tj+1]]],fg(tone),size*(3.3-j*.26));
      }
      fx.globalAlpha=intensity;
      dot(fx,x,y,1.65*size,palette[tone][2]);
      const count=Math.round(power*(replay?82:51)*gain);
      for(let j=0;j<count;j++){
        const off=(j*.618034)%1,loc=head-drift*off*off;
        if(loc<0)continue;
        const t=Math.floor(loc*n)*4,f=loc*n%1;
        const width=power*size*(1+off*(replay?14:10))*gain;
        const normal=Math.sin(j*18.49+time*3.35)*width*Math.sin(j*94.122);
        const u=mix(a[t],a[t+4],f)+a[t+2]*normal,v=mix(a[t+1],a[t+5],f)+a[t+3]*normal;
        fx.globalAlpha=clamp(intensity*(1-off*.86)*(.56+.33*Math.sin(time*5+j*8.17)));
        dot(fx,u,v,(j%4===0?1.39:.79)*size,j%3===0?palette[tone][2]:fg(tone));
      }
    }
  }
  function sparkOrbit(b,time,j) {
    const {x,y,r,tone,alpha:a}=b;
    if(x+r*2<0||x-r*2>viewport.width||y+r*2<0||y-r*2>viewport.height)return;
    const col=fg(tone),k=time*.91+j*1.5;
    const strength=.5+.5*Math.sin(k*3);
    light(fx,x,y,r*1.8,tone,a*(.09+.08*strength));
    for(let i=0;i<3;i++){
      const a0=i*TAU/3+k;
      fx.globalAlpha=a*.63;
      fx.beginPath();fx.arc(x,y,r,a0-.43,a0);stroke(fx,col,1.45);
      const u=x+Math.cos(a0)*r,v=y+Math.sin(a0)*r;
      light(fx,u,v,13,tone,a*.96);dot(fx,u,v,1.68,palette[tone][2]);
    }
    // Fragments converge on the station receiving work.
    for(let i=0;i<64;i++){
      const age=(i*.618034+time*(.22+(i%7)*.027))%1;
      const t=i*97.234-k*.58+age*.53;
      const dist=r*(.85+.58*(1-age)**2);
      const u=x+Math.cos(t)*dist,v=y+Math.sin(t)*dist;
      const gain=Math.sin(PI*age)*a;
      if(i%7===0)light(fx,u,v,5,tone,gain*.71);
      fx.globalAlpha=clamp(gain*(.48+.35*Math.sin(i+time*2)));
      dot(fx,u,v,i%4?.83:1.25,col);
    }
  }
  function relay(b,time,index) {
    const {x,y,w,h,tone,alpha:a}=b;
    const k=(time*.86+index*.27)%1;
    const r=Math.min(h*.16,13),len=2*(w+h-4*r)+TAU*r;
    fx.beginPath();fx.roundRect(x-w/2,y-h/2,w,h,r);
    fx.setLineDash([len*.11,len*.89]);fx.lineDashOffset=-k*len;
    fx.globalAlpha=.89*a;stroke(fx,palette[tone][2],1.58);fx.setLineDash([]);
    light(fx,x-w*.32,y,h*1.3,tone,.15*a*(.7+.25*Math.sin(time*3)));
  }
  function fanOut(b,index){
    const {u,v,xx,yy,tone,p,rank,j,selected}=b;
    const z=clamp(cam.z,.5,1.55),size=selected?1.2:.92;
    const amount=selected?68:34;
    const col=fg(tone),hi=palette[tone][2];
    const angle=j%2?-1:1;
    const stagger=Math.min(rank,5)*.021;
    const t=smooth((p-.04-stagger)/.75);
    const x=mix(u,xx,t),y=mix(v,yy,t);
    light(fx,x,y,z*79,tone,Math.sin(PI*t)*.29);
    for(let k=0;k<amount;k++){
      const speed=.51+((k*7)%17)*.012;
      const q=clamp((p-.035-stagger-(k%7)*.016)/speed);
      if(q<=0||q>=1)continue;
      const r=Math.sin(PI*q);
      const a=k*2.39996+angle*q*3.2+index;
      const rad=(19+((k*13)%61))*size*z;
      const go=smooth(q);
      const px=mix(u,xx,go)+Math.sin(a)*rad*r+angle*32*r;
      const py=mix(v,yy,go)+Math.cos(a)*rad*r*.64;
      const sz=(.8+(k%5)*.29)*size*z;
      if(k%7===0)light(fx,px,py,sz*9,tone,r*.72);
      fx.globalAlpha=r*(k%3===0?.98:.68);
      fx.fillStyle=k%3?col:hi;
      fx.fillRect(px,py,sz,sz*(1+1.67*r));
    }
  }
  function burst(target,tone='blue',kind='land',t=performance.now()) {
    if(!target)return;
    const {x,y,width:w,height:h}=target;
    const count=kind==='split'?88:48;
    // The seed is deterministic so replay scrubbing doesn't flicker.
    const rays=Array.from({length:count},(_,i)=>{
      const phi=TAU*i*.61803;
      const d=(.2+.8*(Math.sin(i*317.47)+1)/2)*Math.min(158,(w+h)*.48);
      return [Math.cos(phi)*d,Math.sin(phi)*d*.72,.6+1.3*(i%5)/4,i%17/52];
    });
    const station=target.kind==='group'&&target.m?.infinity;
    const mobile=station&&target.m.layout.phone;
    // Emission is anchored at the actual chip, away from the text in a mobile row.
    const cx=x+w*(mobile?57/(target.m.layout.width[1]-42):.5);
    const cy=y+h*(mobile?.5:station?59/181:target.kind==='group'?.37:.5);
    bursts.push({t,x:cx,y:cy,rays,tone,kind});
    if(bursts.length>10)bursts.shift();
  }
  function drawLights(timestamp,reduced,step=0) {
    fx.setTransform(dpr,0,0,dpr,0,0);
    fx.clearRect(0,0,viewport.width,viewport.height);
    if(reduced){bursts=[];return false;}
    const time=scene?.trace?step*2:timestamp*.001;
    fx.globalCompositeOperation='lighter';
    if(!scene?.moving){
      for(let j=0;j<paths.length;j++)packet(paths[j],time,j,step);
      for(let j=0;j<halos.length;j++){
        const b=halos[j];
        if(b.chip)sparkOrbit(b,time,j);else relay(b,time,j);
      }
    }
    for(let j=0;j<fans.length;j++)fanOut(fans[j],j);
    bursts=bursts.filter(b=>timestamp-b.t<1020);
    for(const b of bursts){
      const age=(timestamp-b.t)*.001;
      if(age<0)continue;
      light(fx,b.x,b.y,135,b.tone,(1-age)**3*.43);
      for(const [dx,dy,size,delay] of b.rays){
        const u=clamp((age-delay)/.69);
        if(!u||u>=1)continue;
        const v=b.kind==='land'?(1-u)**2:1-(1-u)**3;
        const x=b.x+dx*v,y=b.y+dy*v;
        const a=Math.sin(PI*u)*.83;
        if(size>1.5)light(fx,x,y,8,b.tone,a*.46);
        fx.globalAlpha=a;
        fx.fillStyle=fg(b.tone);
        fx.fillRect(x,y,size*(1.1-u*.5),size*(1.1-u*.5));
      }
    }
    fx.globalCompositeOperation='source-over';fx.globalAlpha=1;
    if(labels.length){
      fx.save();fx.globalCompositeOperation='destination-out';
      for(const args of labels)box(fx,...args,'#000');
      fx.restore();
    }
    return needFrames&&!scene.trace||!!bursts.length;
  }
  return {resize,paint,drawLights,burst,clear:()=>{bursts=[];},fg,sprite};
};
