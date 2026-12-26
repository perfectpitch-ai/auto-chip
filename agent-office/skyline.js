'use strict';

// 整栋楼只画可见的三层。房间、门牌、工位共用一套像素坐标。
const towerGeometry={width:800,height:464,top:106,left:85,row:107,col:136};
function towerWindow(count,floor) {
  const top=Math.min(count,Math.max(3,floor+1));
  return Array.from({length:Math.min(count,3)},(_,i)=>top-i);
}
function towerRect(row,col,rows) {
  const g=towerGeometry;
  return {x:g.left+col*g.col,y:g.top+row*g.row+Math.round((3-rows)*g.row/2),w:g.col,h:g.row};
}

function towerSky(p,night) {
  const {rect,line,box,oval,grad,glow}=p, rnd=roomRandom(805);
  rect(0,0,800,464,night ? grad(0,157,'#0e1238','#2e3d8a','#805cac','#254373') :
    grad(0,152,'#3c357d','#9e5caa','#f98691','#ffcc93'));
  const cx=594,cy=night ? 44:64,disc=night ? '#cfedff':'#ffedbf';
  glow(cx,cy,114,night ? '#66caff78':'#ffb269a3');
  glow(cx,cy,54,night ? '#72deff40':'#ffda7d88');
  for (let i=0;i<142;i++) {
    const x=rnd(800),y=rnd(84);
    rect(x,y,1,1,'#f4e5ffd6');
    if (i%10===0) {rect(x-1,y,3,1,'#ffe2f4a8');rect(x,y-1,1,3,'#fae8f9a4');}
  }
  oval(cx,cy,night ? 20:30,night ? 20:30,disc);
  if (night) {
    oval(cx+6,cy-6,5,4,'#a2ceee');
    oval(cx+1,cy+11,5,3,'#b2dbf7');
    oval(cx-9,cy-3,2,3,'#b7dff6');
  } else for (let i=0;i<5;i++) rect(cx-31,cy-1+i*6,62,i<2 ? 1:3,'#ff9898');
  for (let i=0;i<32;i++) {
    const x=rnd(800), y=14+rnd(71), w=rnd(100)+7;
    const c=night ? '#99a0ff2f':y<36 ? '#ef96f63c':'#ffb8ba83';
    rect(x,y,w,2,c);
    rect(x+12,y-3,Math.round(w*.46),3,c);
    rect(x-10,y+3,22,1,c);
  }
  for (let l=0;l<3;l++) {
    let x=-6;
    while (x<800) {
      const w=9+rnd(14+l*8), h=rnd(26)+Math.floor(Math.min(1,Math.abs(x-cx)/135)*rnd(48));
      const y=93-h+l*14;
      const dark=(night ? ['#414b8a','#2e3668','#171f49']:['#ae6296','#664882','#282e60'])[l];
      rect(x,y,w,464-y,dark);
      rect(x+(x<cx ? w-5:0),y,5,464-y,night ? '#828be53f':'#ffd4d032');
      if (!rnd(2)) rect(x+3,y-4,w-6,4,dark);
      if (!rnd(4)) {
        rect(x+4,y-13,1,14,dark);
        rect(x+4,y-13,1,2,'#ff91ab');
      }
      const c=['#ffa7d6','#ffd392','#81fafc','#9e99ff'][rnd(4)];
      for (let b=y+4;b<(x<34 || x+w>772 ? 464:163);b+=6)
        for (let a=x+2;a<x+w-3;a+=5) if (!rnd(3)) rect(a,b,2,2,rnd(2) ? c+'88':c);
      if (!rnd(5)) rect(x+1,y,2,h+12,c+'b0');
      x+=w+rnd(3)-1;
    }
  }
  // 两侧城市的灯带，远处的观景塔。
  for (const [x,y] of [[197,11],[706,21]]) {
    const c='#272950';
    line(x,y+15,x-17,108,c,3);
    line(x,y+15,x+17,108,c,3);
    rect(x-4,y+24,10,74,c);
    rect(x,y,2,25,c);
    rect(x,y,2,2,'#ff8ca9');
    for (const [r,d] of [[10,17],[15,24]]) {
      box(x-r,y+d,r*2+2,7,2,c);
      rect(x-r+2,y+d+1,2*r-2,1,'#a4fcff');
      rect(x-r+4,y+d+5,2*r-6,1,'#fc98d0');
    }
  }
  rect(0,120,800,344,grad(120,342,'#221f4b24','#1517339c','#0b1231'));
}

function towerRoof(p,y,night) {
  const {rect,line,box,oval,glow}=p, ink='#10152e', steel='#454c77';
  rect(24,y-10,750,12,ink);
  rect(27,y-9,744,3,'#7676a2');
  rect(29,y-5,740,2,'#2b3058');
  rect(32,y-5,735,1,night ? '#6ab7ff':'#ffada4');
  for (let x=38;x<765;x+=17) rect(x,y-22,2,12,steel);
  rect(37,y-22,716,1,'#202948');
  rect(37,y-21,716,1,'#ae98c1');
  rect(37,y-16,716,1,'#7885a4');
  // 机房、水箱、通风口、信号天线。
  for (const [x,w,h] of [[36,78,25],[128,32,18],[242,48,23],[494,35,19],[637,54,28],[710,46,20]]) {
    const v=y-h-9;
    rect(x,v,w,h,ink);
    rect(x+2,v+2,w-4,h-2,'#313859');
    rect(x+2,v+2,w-4,2,'#8086b0');
    rect(x+w-9,v+4,6,h-4,'#232945');
    for (let i=0;i<w-17;i+=4) rect(x+5+i,v+7,2,h-11,'#151d38');
    rect(x+w-7,v+8,2,2,'#fb91a9');
  }
  for (const x of [69,657]) {
    const u=y-37;
    rect(x,u-26,2,26,ink);
    line(x+1,u-18,x-10,u-1,ink);
    line(x+1,u-18,x+11,u-1,ink);
    rect(x-4,u-16,10,2,ink);
    rect(x-6,u-9,14,2,ink);
    rect(x-1,u-28,4,3,'#ff8c91');
    glow(x,u-28,9,'#fb6a975c');
  }
  for (const x of [119,166,183,222,302,471,619,699]) housePlant(p,x,y-10,11,x%2);
  // 标牌两层描边和发光字。
  for (const x of [328,355,425,450]) rect(x,y-39,4,29,ink);
  box(312,y-52,158,37,5,ink);
  box(314,y-50,154,33,4,'#595a88');
  box(315,y-49,152,31,3,'#161a39');
  rect(320,y-47,142,1,'#383859');
  rect(320,y-21,142,1,'#483559');
  for (const [x,word,c] of [[318,'AUTO','#89fff9'],[394,'CHIP','#ffafd5']]) {
    glow(x+34,y-33,43,c+'33');
    roomText(p,x,y-42,word,c+'70',3);
    roomText(p,x,y-44,word,c,3);
  }
  oval(322,y-33,1,1,'#95dbff');
}

const towerPalettes=[
  ['#354867','#637fa2','#28466b','#86defe','#f0ac97'],
  ['#544065','#866796','#4f426e','#ffabd7','#e3a18c'],
  ['#2d505d','#518791','#234658','#88f9d4','#da967c'],
  ['#48416c','#8173aa','#384168','#c2acff','#daa695'],
  ['#5e455d','#a77385','#49406a','#ffe096','#eca784'],
];

function towerInterior(p,rect,room,night) {
  const {x,y,w}=rect, {rect:r,line,box,glow,grad}=p;
  const ink='#10162f', palette=towerPalettes[(room?.paint || 0)%5];
  const [wall,light,deep,lamp,wood]=palette;
  r(x,y,w,107,ink);
  r(x+2,y+2,w-4,98,room ? grad(y,100,wall,deep,'#232943'):'#212945');
  r(x+2,y+4,w-4,17,'#10192b');
  r(x+3,y+22,w-6,1,room ? lamp+'b5':'#394564');
  // 一排落地窗和分格架。
  for (let i=0;i<4;i++) {
    const u=x+12+28*i;
    r(u,y+25,27,24,ink);
    r(u+1,y+26,25,21,night ? grad(y+26,22,'#31396f',light) : grad(y+26,22,light,'#f19d9d'));
    r(u+2,y+27,23,3,'#27325050');
    r(u+3,y+26,2,18,'#f1f7ff2c');
    for (let j=0;j<5;j++) line(u+12+j,y+26,u+1+j,y+37,'#fff8f822');
  }
  for (let i=0;i<3;i++) {
    const u=x+23+43*i;
    r(u-8,y+23,16,3,ink);
    r(u-7,y+25,14,1,lamp);
    glow(u,y+26,16,lamp+'69');
  }
  for (let j=0;j<4;j++) {
    r(x+3,y+54+j*12,w-6,1,'#909bb12b');
    for (let k=0;k<4;k++) r(x+14+k*31+j%2*12,y+55+j*12,1,10,'#0d173537');
  }
  r(x+1,y,1,101,'#616687');
  r(x+w-3,y,2,101,'#131830');
  r(x,y+100,w,2,'#60638b');
  r(x,y+102,w,3,'#2d3657');
  for (const start of [x+6,x+102]) r(start,y+103,14,1,'#545576');
  const n=room?.agents.length || 0;
  if (!n) {
    // 未分配的房间保留休息区，绝不画虚构的在岗工位。
    const u=x+32,v=y+61;
    box(u-1,v-2,62,28,3,ink);
    box(u,v,60,24,3,'#664563');
    for (let i=0;i<3;i++) {
      box(u+4+18*i,v+1,16,12,2,'#ae6982');
      box(u+4+18*i,v+13,16,6,2,'#cd8387');
      r(u+5+18*i,v+1,14,1,'#ffaf9d');
    }
    box(u+6,v+6,9,9,2,'#ffbe85');
    housePlant(p,x+109,y+86,26);
    housePlant(p,x+16,y+82,18,1);
    r(x+3,y+22,w-6,78,'#12193176');
    return;
  }
  if (n<6) {
    housePlant(p,x+13,y+58,16);
    housePlant(p,x+122,y+58,14,1);
    for (let j=0;j<4;j++) {
      r(x+30+j*19,y+43,17,11,ink);
      r(x+31+j*19,y+44,15,1,light);
      r(x+33+j*19,y+47,6,1,lamp);
      r(x+33+j*19,y+50,9,1,light);
    }
  }
  room.agents.forEach((seat,i)=>{
    const {u,v}=towerStation(rect,i,n);
    r(u-11,v+1,22,4,ink);
    r(u-10,v+4,2,4,ink);
    r(u+8,v+4,2,4,ink);
    r(u-11,v+1,22,1,wood);
    r(u-10,v+2,20,1,'#a86f70');
    r(u+4,v-5,2,6,ink);
    box(u+1,v-10,11,9,1,ink);
    r(u+2,v-9,9,6,'#152540');
    if (seat.tone==='active') glow(u+4,v-6,13,seat.color+'4f');
  });
  for (const u of [x+6,x+129]) housePlant(p,u,y+95,8,u%2);
}

function towerStation(rect,i,total) {
  const split=total>5 ? Math.ceil(total/2):0;
  const row=i<split ? split:total-split;
  const j=i<split ? i:i-split;
  return {u:rect.x+Math.round((j+.5)*122/row)+7,v:rect.y+(i<split ? 54:87)};
}

function towerMini(p,u,v,seat,t) {
  const {rect,box}=p, ink='#0d1733', active=seat.tone==='active', bad=seat.tone==='bad';
  const accent=bad ? '#ff8695':seat.tone==='wait' ? '#ffbd6b':seat.color;
  const k=t+seat.number*.61, work=Math.floor(k*6);
  const x=u-5, y=v-17-(active && Math.sin(k*5)>.55 ? 1:0);
  rect(x-4,v-6,9,7,ink);
  rect(x-3,v-5,7,5,accent);
  box(x-7,y,14,12,2,ink);
  box(x-6,y+1,12,10,2,seat.tone==='off' ? '#929ab6':'#dee8ee');
  box(x-5,y+3,10,6,1,'#101d35');
  if (seat.number%4===0) {
    for (const d of [-1,1]) rect(x+4*d-1,y-1,3,3,accent);
  } else {
    rect(x-2,y-3,1,4,ink);
    rect(x-3,y-3,3,2,accent);
  }
  for (const dx of [-7,5]) {
    rect(x+dx,y+5,2,4,accent);
    rect(x+(dx<0 ? -3:2),y+5,2,k%3.3<.21 ? 1:3,accent);
    rect(x+dx+1,v-2-(active && (work+dx/2)%3>1 ? 1:0),3,2,'#f2edf0');
  }
  const c=active ? '#89f8ff':bad ? '#ff8097':seat.tone==='wait' ? '#ffb763':seat.tone==='done' ? '#70dfb6':'#495c7e';
  if (bad || seat.tone==='wait') {
    rect(u+6,v-9,2,3,c);
    rect(u+6,v-5,2,1,c);
  } else {
    for (let j=0;j<3;j++) rect(u+3,v-9+j*2,2+((active ? work:0)+j+seat.number)%6,1,j===1 ? accent:c);
    if (active) rect(u+5+work%4,v-4,2,1,'#efffff');
  }
  rect(u-5,v+7,9,1,c);
  if (active) rect(u-5+work%7,v+7,3,1,'#fff8dd');
}

function towerBase(p,rows,night) {
  const {rect,box,line,glow}=p;
  const top=towerRect(0,0,rows.length).y, bottom=top+rows.length*107;
  towerSky(p,night);
  towerRoof(p,top,night);
  rect(25,top,748,bottom-top+5,'#0f172f');
  rect(29,top,51,bottom-top,'#222848');
  for (const x of [31,76,767]) {
    rect(x,top,2,bottom-top,'#444d77');
    rect(x,top,1,bottom-top,'#a3b5de');
  }
  rows.forEach((floor,i)=>{
    const {y}=towerRect(i,0,rows.length);
    rect(35,y+2,39,102,'#131930');
    rect(37,y+4,35,19,'#293554');
    for (let k=0;k<8;k++) rect(41+k*4,y+29,1,66,k%2 ? '#363d5e':'#252c4b');
    rect(36,y+96,37,3,'#414a6c');
    for (let j=0;j<5;j++) towerInterior(p,towerRect(i,j,rows.length),floor.rooms[j],night);
  });
  rect(19,bottom,761,5,'#616891');
  rect(20,bottom+2,759,3,'#19223f');
  rect(21,bottom+5,757,3,'#303757');
  rect(23,bottom+8,753,2,'#131930');
  if (bottom<406) {
    rect(35,bottom+10,726,435-bottom,'#171d39');
    for (let x=43;x<758;x+=28) {
      rect(x,bottom+12,26,422-bottom,'#242d4e');
      rect(x,bottom+12,2,422-bottom,'#343c65');
      rect(x+7,bottom+19,14,4,'#759bb8');
      glow(x+14,bottom+24,32,'#56b7fe40');
    }
    for (const x of [78,138,229,568,632,721]) housePlant(p,x,426,38,x%2);
    for (const x of [290,377,464]) {
      box(x,386,78,43,2,'#0d1932');
      rect(x+3,389,72,38,'#27375e');
      line(x+6,421,x+25,393,'#4e678b',3);
      line(x+16,421,x+31,396,'#394e76',2);
      rect(x+38,389,3,38,'#101931');
    }
  }
  rect(0,438,800,26,'#161c38');
  rect(0,438,800,1,'#8984a5');
  rect(0,454,800,2,'#434c6c');
  rect(0,456,800,2,'#0e142b');
  for (let i=0;i<800;i+=19) rect(i,460,12,2,'#475070');
}

function towerTraffic(p,rows,selected,t,night,lift) {
  const {rect,box,glow,line}=p;
  const top=towerRect(0,0,rows.length).y;
  const carY=top+lift*107+42;
  box(36,carY,37,54,3,'#0e1530');
  box(37,carY+1,35,51,2,'#7795b9');
  rect(39,carY+3,31,47,'#344167');
  for (const x of [40,55]) {
    rect(x,carY+9,14,38,'#586a93');
    rect(x+2,carY+11,10,25,'#223455');
    line(x+3,carY+25,x+9,carY+14,'#7386a2');
    rect(x,carY+9,14,1,'#9aacf2');
  }
  rect(42,carY+5,25,2,'#7cf5fe');
  glow(55,carY+4,18,'#7ddcffa0');
  rows.forEach((floor,i)=>{
    const {y}=towerRect(i,0,rows.length);
    if (floor.number===selected) {
      rect(28,y+4,2,95,'#56e6fb');
      rect(770,y+4,2,95,'#56e6fb');
      rect(81,y+103,680,1,'#59dafa');
    }
    floor.rooms.forEach((room,j)=>{
      const tile=towerRect(i,j,rows.length);
      room.agents.forEach((a,index)=>{
        const {u,v}=towerStation(tile,index,room.agents.length);
        towerMini(p,u,v,a,t);
      });
    });
  });
  // 城市通勤列车与飞艇只承载装饰动画。
  const pos=(t*56+367)%1230-46;
  for (let i=0;i<5;i++) {
    const x=pos-i*76,c=night ? '#84bfde':'#e8abb9';
    box(x,439,75,15,3,'#0a142f');
    box(x+1,440,73,12,2,c);
    rect(x+1,442,72,7,'#273756');
    for (let j=0;j<8;j++) rect(x+4+j*9,443,6,4,'#ffcf94');
    rect(x+2,450,69,1,'#8a4464');
    if (!i) {rect(x+72,448,3,2,'#ffe9a6');glow(x+74,448,17,'#ffe5a997');}
  }
  const drone=(t*10+65)%900-52,v=18+Math.floor(Math.sin(t*.69)*3);
  box(drone,v,33,11,5,'#21284c');
  box(drone+3,v+1,28,6,3,'#afb3db');
  rect(drone+8,v+2,17,1,'#f1d4eb');
  rect(drone+12,v+10,11,4,'#24244a');
  rect(drone+14,v+11,7,1,'#95ffff');
  rect(drone-2,v-2,4,13,'#35406c');
  rect(drone-2,v-1,3,3,'#ffad9a');
  if (Math.floor(t*2)%2) for (const x of [69,657]) {
    rect(x,top-65,2,2,'#fff3b5');
    glow(x,top-65,9,'#ff85a686');
  }
}

function createSkyline(canvas) {
  const bg=el('canvas'), ctx=canvas.getContext('2d'), p=pixelBrush(ctx);
  bg.width=canvas.width; bg.height=canvas.height;
  const base=pixelBrush(bg.getContext('2d'));
  let rows=[], selected, night, paused=true, stamp='', timer, last=0, t=0, lift, to;
  function stop() {
    clearTimeout(timer);
    timer=last=0;
  }
  function paint() {
    const now=performance.now();
    if (last) t+=Math.min(.16,(now-last)/1000);
    last=now;
    lift=paused || Math.abs(to-lift)<.02 ? to : lift+(to-lift)*.32;
    ctx.drawImage(bg,0,0);
    towerTraffic(p,rows,selected,t,night,lift);
    if (!paused && !document.hidden) timer=setTimeout(paint,85);
  }
  function show(visible,current,dark,freeze) {
    rows=visible; selected=current; night=dark; paused=freeze;
    to=rows.findIndex(f=>f.number===selected);
    if (lift==null || lift>=rows.length) lift=to;
    const key=JSON.stringify([night,rows.map(f=>f.rooms.map(room=>[room.paint,
      room.agents.map(a=>[a.color,a.tone==='active'])]))]);
    if (stamp!==key) {
      stamp=key;
      towerBase(base,rows,night);
    }
    stop();
    paint();
  }
  return {show,stop};
}
