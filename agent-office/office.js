'use strict';

// 原生像素场景。静态建筑、地板和家具只在更换布局或天色时绘制，动作层按工位状态更新。
function pixelBrush(ctx) {
  const R=Math.round;
  function rect(x,y,w,h,color) {
    ctx.fillStyle=color;
    ctx.fillRect(R(x),R(y),w,h);
  }
  function line(x,y,u,v,color,size=1) {
    const n=Math.max(1,Math.abs(u-x),Math.abs(v-y));
    for (let i=0;i<=n;i++) rect(x+(u-x)*i/n,y+(v-y)*i/n,size,size,color);
  }
  function box(x,y,w,h,r,color) {
    rect(x+r,y,w-r*2,h,color);
    rect(x,y+r,r,h-r*2,color);
    rect(x+w-r,y+r,r,h-r*2,color);
    if (r>1) {
      for (let i=1;i<r;i++) {
        rect(x+r-i,y+i,1,h-2*i,color);
        rect(x+w-r+i-1,y+i,1,h-2*i,color);
      }
    }
  }
  function oval(x,y,rx,ry,color) {
    for (let i=-ry;i<=ry;i++) {
      const j=R(rx*Math.sqrt(1-i*i/(ry*ry)));
      rect(x-j,y+i,j*2+1,1,color);
    }
  }
  function glow(x,y,r,color) {
    const g=ctx.createRadialGradient(x,y,0,x,y,r);
    g.addColorStop(0,color);
    g.addColorStop(1,color.slice(0,7)+'00');
    ctx.fillStyle=g;
    ctx.fillRect(x-r,y-r,r*2,r*2);
  }
  function grad(y,h,...colors) {
    const g=ctx.createLinearGradient(0,y,0,y+h);
    colors.forEach((color,i)=>g.addColorStop(i/(colors.length-1),color));
    return g;
  }
  return {rect,line,box,oval,glow,grad};
}

function roomRandom(seed) {
  return n=>{
    seed=(seed*1664525+1013904223)>>>0;
    return Math.floor((seed/4294967296)*n);
  };
}

function botHead(p,x,y,color,style,t,action) {
  const {rect,box,line,glow}=p, ink='#10132a';
  const thinking=action==='thinking', error=action==='error', work=!!action && !thinking && !error;
  // 一格一格地画外壳和遮光罩，头像和工位上的机器人共用同一副造型。
  if (style===1 || style===5) {
    for (const d of [-1,1]) {
      const left=d===1 ? x+7 : x-15;
      for (let i=0;i<9;i++) {
        rect(left+(d===1 ? 8-i:0),y-5+i,i+1,1,ink);
        if (i>2) rect(left+(d===1 ? 9-i:1),y-5+i,i-2,1,color);
      }
    }
  } else {
    const at=x+(style%2 ? 7:-7);
    rect(at-1,y-5,3,7,ink);
    rect(at,y-5,1,6,'#c0d6e8');
    box(at-3,y-8,7,6,2,ink);
    box(at-2,y-7,5,4,1,color);
    rect(at-1,y-7,2,1,'#fff6e1');
    if (action) glow(at,y-5,10,color+'72');
  }
  box(x-17,y,34,27,6,ink);
  box(x-16,y+1,32,25,5,'#62709b');
  box(x-16,y+1,31,23,5,'#b7c6de');
  box(x-15,y+1,29,19,5,'#f2eee9');
  rect(x-11,y+1,20,2,'#fff9eb');
  rect(x-14,y+4,5,1,'#fff9eb');
  rect(x+6,y+3,5,2,color);
  rect(x+12,y+5,1,3,'#a4c6d6');
  for (const d of [-1,1]) {
    const u=x+(d===1 ? 14:-20);
    box(u,y+8,7,13,2,ink);
    box(u+1,y+9,5,10,1,color);
    rect(u+2,y+10,2,5,'#ffffff99');
    rect(u+2,y+17,3,2,'#171e5159');
  }
  box(x-13,y+6,28,17,4,'#8698b6');
  box(x-13,y+6,28,16,4,ink);
  box(x-12,y+7,26,14,3,'#13233d');
  box(x-11,y+8,23,12,2,'#10192f');
  rect(x-9,y+7,9,1,'#4c6688');
  rect(x-11,y+9,3,1,'#526887');
  const blink=t>0 && (t+style*.52)%4.1<.15;
  const look=thinking ? -2 : work ? 2 : t%7>5 ? -1:1;
  const u=x+look, v=y+(thinking ? 10:12);
  for (const d of [-1,1]) {
    const a=u+d*6;
    glow(a,v+2,6,color+'4c');
    if (error) {
      line(a-2,v,a+2,v+4,'#ff777f');
      line(a-2,v+4,a+2,v,'#ff777f');
    } else if (blink) rect(a-2,v+3,5,1,color);
    else {
      box(a-1,v,4,6,1,color);
      rect(a,v,2,2,'#fffbed');
    }
    if (style%3!==0) rect(a-1,v+7,3,1,'#fb8eaaac');
  }
  if (thinking) box(u,v+4,3,3,1,color);
  else if (work) rect(u-1,v+5,4,1,color);
  else {
    rect(u-1,v+6,4,1,color);
    rect(u-2,v+5,1,1,color);
    rect(u+3,v+5,1,1,color);
  }
  if (style===2 || style===6) {
    line(x-18,y+18,x-14,y+24,ink,2);
    rect(x-14,y+24,7,2,ink);
    box(x-9,y+23,5,4,1,color);
  }
  if (style===3 || style===7) {
    box(x-15,y+1,16,4,1,ink);
    box(x-14,y+1,14,3,1,color);
    rect(x-11,y,7,1,color);
    rect(x-13,y+2,4,1,'#fffbd7');
  }
}

function roleStyle(id) {
  return {design:1,verification:2,criteria:3,debug:5,mutants:6,auditor:7,gemini:5,gpt:4,
    planner:3,designReview:3,verifyReview:5,resultReview:6,judge:2,final:1}[id] || 0;
}
function officeAvatar(role) {
  const badge=el('span','st-avatar');
  badge.setAttribute('aria-hidden','true');
  if (['eda','scheduler'].includes(role.id)) badge.append(icon(role.id==='eda' ? 'chip':'flow'));
  else {
    const c=el('canvas');
    c.width=c.height=44;
    botHead(pixelBrush(c.getContext('2d')),22,12,role.color,roleStyle(role.actor || role.id),0,'');
    badge.append(c);
  }
  return badge;
}

// 字标使用自绘的 5×7 点阵，避免离线浏览时依赖特定字体。
const roomLetters={
  0:[14,17,19,21,25,17,14], 1:[4,12,4,4,4,4,14], 2:[14,17,1,2,4,8,31], 3:[30,1,1,14,1,1,30],
  4:[2,6,10,18,31,2,2], 5:[31,16,16,30,1,1,30], 6:[14,16,16,30,17,17,14], 7:[31,1,2,4,8,8,8],
  8:[14,17,17,14,17,17,14], 9:[14,17,17,15,1,1,14], F:[31,16,16,30,16,16,16], '-':[0,0,0,31,0,0,0],
  A:[14,17,17,31,17,17,17], U:[17,17,17,17,17,17,14], T:[31,4,4,4,4,4,4], O:[14,17,17,17,17,17,14],
  C:[15,16,16,16,16,16,15], H:[17,17,17,31,17,17,17], I:[31,4,4,4,4,4,31], P:[30,17,17,30,16,16,16],
  E:[31,16,16,30,16,16,31], D:[30,17,17,17,17,17,30], L:[16,16,16,16,16,16,31],
  B:[30,17,17,30,17,17,30], S:[15,16,16,14,1,1,30], Y:[17,17,10,4,4,4,4],
};
function roomText(p,x,y,text,color,scale=1) {
  for (const letter of text) {
    (roomLetters[letter] || []).forEach((bits,row)=>{
      for (let i=0;i<5;i++) if (bits & (16>>i)) p.rect(x+i*scale,y+row*scale,scale,scale,color);
    });
    x+=scale*6;
  }
}

function officeSky(p,night) {
  const {rect,oval,line,glow,grad}=p, random=roomRandom(182);
  rect(0,0,640,118,night ? grad(0,106,'#101443','#344494','#9d69bc') :
    grad(0,102,'#453a91','#a464b0','#ff8c87','#ffcd95'));
  for (let i=0;i<110;i++) {
    const x=random(640),y=random(65);
    rect(x,y,1,1,i%3 ? '#ffe4fb8a':'#fff1db');
    if (i%15===0) {rect(x-1,y,3,1,'#faccf455');rect(x,y-1,1,3,'#d7c8fc55');}
  }
  const sun=night ? '#d1f6ff':'#ffebb7';
  const cx=395,cy=night ? 40:66;
  glow(cx,cy,83,night ? '#74c4ff6b':'#ffb4428c');
  glow(cx,cy,40,night ? '#94f1ff70':'#ffdf8f75');
  oval(cx,cy,night ? 15:21,night ? 15:21,sun);
  if (night) {
    oval(cx+5,cy-3,3,3,'#a6d9f0');
    oval(cx,cy+7,4,3,'#b4e2f5');
    oval(cx-7,cy-8,2,2,'#b4e2f5');
  } else for (const [offset,h] of [[3,1],[8,2],[13,3],[18,3]]) rect(cx-21,cy+offset,42,h,'#ffac87');
  for (let i=0;i<29;i++) {
    const x=random(600),y=20+random(48);
    const tone=night ? '#7567b338':y>47 ? '#ffcbba6c':'#fa9cc046';
    rect(x,y,random(70)+14,1+random(3),tone);
    rect(x+10,y-2,random(32)+5,2,tone);
    rect(x-10,y+4,14,1,tone);
  }
  // 三层城市剪影，楼宇、塔尖和窗灯由固定种子生成，切换主题保持同一条天际线。
  for (let layer=0;layer<3;layer++) {
    let x=56;
    while (x<585) {
      const w=8+random(11+layer*6), d=Math.min(1,Math.abs(x-cx)/90);
      const h=10+random(17)+Math.round(d*(random(43)-layer*8));
      const y=99-h+layer*5;
      const color=(night ? ['#594c93','#303874','#182451']:['#aa5d96','#604881','#2a305f'])[layer];
      const side=(night ? ['#7963ad','#503f86','#213568']:['#ca729a','#87528a','#48417a'])[layer];
      rect(x,y,w,112-y,color);
      rect(x+(x>cx ? 0:w-4),y,4,112-y,side);
      if (random(2)) rect(x+3,y-3,w-7,3,color);
      if (random(4)===0) {
        rect(x+4,y-12,1,12,color);
        rect(x+4,y-12,1,2,'#ffa595');
      }
      if (layer) {
        const accent=['#ff97d1','#72edff','#8d89fd','#ffd48f'][random(4)];
        for (let b=y+3;b<104;b+=4) for (let a=x+2;a<x+w-3;a+=4) {
          if (random(3)===0) rect(a,b,2,random(2)+1,random(3) ? accent+'96':accent);
        }
        if (random(5)===0) rect(x+1,y+1,1,Math.min(h,39),accent);
      }
      x+=w-1+random(5);
    }
  }
  // 远处的高架轨道和楼顶无线电塔。
  rect(66,94,510,4,'#181f48');
  rect(66,93,510,1,'#fa7baf');
  for (let x=76;x<570;x+=49) {
    rect(x,98,4,12,'#141b40');
    line(x+3,104,x+10,97,'#191a41',2);
  }
  const tower='#242754';
  line(229,21,216,99,tower,4);
  line(229,21,240,99,tower,4);
  rect(225,39,11,59,tower);
  rect(228,11,2,27,tower);
  rect(228,14,2,2,'#ff859d');
  boxTower(213,43,35);
  boxTower(218,36,25);
  function boxTower(x,y,w) {
    p.box(x,y,w,6,2,tower);
    rect(x+1,y+1,w-2,1,'#83e8ff');
    rect(x+5,y+4,w-10,1,'#a493ff');
  }
}

function housePlant(p,x,y,size,variant=0) {
  const {rect,line,box,oval}=p;
  const pot=variant ? '#ad716f':'#7c87a5';
  const leaves=variant ? ['#275669','#308c80','#85c994']:['#214465','#146876','#3ed4b3'];
  const r=Math.max(4,Math.floor(size*.32));
  oval(x,y+1,r+3,2,'#13152d88');
  for (let i=-3;i<=3;i++) {
    const u=x+Math.round(size*i*.16), v=y-r-Math.round(size*(.58+(i%2)*.08-.065*Math.abs(i)));
    line(x,y-r,u,v,leaves[0],2);
    for (let j=0;j<6;j++) {
      const a=u+(i<0 ? -1:1)*(2-j*.4);
      rect(a-1,v-4+j,j<2 ? 2:4,2,leaves[(i+3)%3===1 ? 1:2]);
      rect(a+1,v-2+j,2,2,leaves[1]);
    }
  }
  box(x-r+1,y-r+1,2*r-2,r,2,pot);
  rect(x-r,y-r,2*r,3,variant ? '#ffb394':'#c1d1e0');
  rect(x+r-4,y-r+3,3,r-4,'#17284970');
}

function officeInterior(p,night) {
  const {rect,box,line,glow,grad}=p;
  const rnd=roomRandom(512);
  rect(0,110,640,250,grad(110,250,night ? '#222843':'#3b3656','#2b304c','#191e35'));
  for (let y=114;y<360;y+=17) {
    rect(0,y,640,1,'#13183491');
    rect(0,y+1,640,1,'#929fff21');
    for (let x=-rnd(74);x<640;x+=74) {
      rect(x,y+1,1,16,'#0e163064');
      rect(x+1,y+2,73,15,['#7781b20f','#0a0f2615','#7797c611'][rnd(3)]);
      rect(x+6,y+5+rnd(10),rnd(31)+2,1,'#1a183226');
    }
  }
  for (const x of [125,238,351,464]) {
    for (let i=0;i<112;i++) rect(x-i*.27,119+i,84,1,
      (night ? '#757afa':'#ffae7a')+Math.round(32*(1-i/112)).toString(16).padStart(2,'0'));
  }
  // 窗框、反光、窗台。
  for (let x=80;x<568;x+=119) {
    for (let j=0;j<24;j++) line(x+j+55,10,x+j-2,100,'#c5f4ff10');
    for (let j=0;j<7;j++) line(x+j+86,10,x+j+29,100,'#c5f4ff0b');
    rect(x,5,8,101,'#10152f');
    rect(x+1,8,4,95,'#292e53');
    rect(x+6,11,1,90,night ? '#819ade':'#b284ab');
    rect(x+2,14,1,87,'#171d3d');
  }
  rect(0,101,640,17,'#141c34');
  rect(0,102,640,2,'#786388');
  rect(0,105,640,4,'#333c63');
  rect(0,110,640,1,'#617aa1');
  rect(0,115,640,2,night ? '#4779ac':'#bc7895');
  for (const x of [0,552]) {
    rect(x,0,88,117,'#13182f');
    for (let i=2;i<87;i+=8) {
      rect(x+i,0,7,110,'#252b4a');
      rect(x+i,0,1,110,'#373355');
    }
    rect(x ? x+2:81,0,4,115,'#475178');
    rect(x ? x:85,0,1,115,'#ed8aa6');
  }
  // 左墙灯牌和书架。
  box(6,19,69,44,4,'#0d1229');
  box(7,20,67,41,3,'#536487');
  box(8,21,65,39,3,'#131834');
  glow(39,40,38,'#3df2ff32');
  roomText(p,17,26,'AUTO','#63b1ec',2);
  roomText(p,17,25,'AUTO','#8ef7fc',2);
  roomText(p,17,43,'CHIP','#a872ab',2);
  roomText(p,17,42,'CHIP','#ffb1d6',2);
  rect(11,82,61,3,'#996d61');
  rect(10,81,63,1,'#ffc183');
  rect(17,85,3,6,'#151b38');
  rect(65,85,3,6,'#151b38');
  for (let i=0;i<7;i++) {
    const h=11+rnd(7), x=15+i*5;
    rect(x,81-h,4,h,['#687ab4','#9f7084','#d4946c','#428885'][i%4]);
    rect(x,84-h,3,1,'#e6d6ca');
  }
  housePlant(p,61,80,14,1);
  // 右墙信号板。
  box(562,18,70,78,3,'#0d1426');
  box(564,20,66,74,2,'#455479');
  rect(566,22,62,70,'#0b1c34');
  for (let x=568;x<626;x+=6) rect(x,24,1,39,'#182f4c');
  for (let y=24;y<65;y+=6) rect(568,y,58,1,'#182f4c');
  roomText(p,570,27,'SYS','#77e5e5');
  for (let i=0;i<4;i++) rect(611+i*4,34-i*2,2,1+i*2,'#58aea9');
  for (let i=0;i<3;i++) {
    const c=['#8ccdf9','#f6a0bf','#76efd3'][i];
    let y=44+i*9;
    for (let x=569;x<625;x+=7) {
      rect(x,y,7,1,c);
      rect(x+6,y-(y%2 ? 4:0),1,5,c);
      y+=y%2 ? -5:5;
    }
  }
  rect(0,0,640,11,'#11142d');
  rect(0,2,640,6,'#2d3453');
  rect(0,3,640,1,'#435074');
  for (let x=14;x<630;x+=54) {
    rect(x,3,14,5,'#141933');
    rect(x+3,4,8,1,'#566692');
  }
  for (const x of [151,456]) {
    rect(x-1,1,3,20,'#141930');
    box(x-5,16,11,5,1,'#1d2141');
    for (let j=0;j<7;j++) rect(x-6-j,19+j,13+2*j,1,'#18223f');
    rect(x-14,26,29,3,'#4c5071');
    rect(x-12,29,25,2,'#fff6d7');
    glow(x,31,35,night ? '#8fe4ff55':'#ffd69683');
  }
  for (const x of [94,99,103,108,110,514,535,541,545]) {
    const height=6+rnd(24);
    rect(x,8,1,height,'#244456');
    for (let i=0;i<height;i+=5) {
      const u=x+(i%2 ? 0:-3);
      box(u,10+i,4,5,1,i%3 ? '#227065':'#295469');
      rect(u+1,10+i,2,1,'#4b9785');
    }
  }
  for (const x of [13,626]) {
    rect(x-11,106,22,212,'#0d152e5e');
    housePlant(p,x,130,32,x%2);
    housePlant(p,x,240,29,1);
    housePlant(p,x,344,36);
  }
  for (const x of [104,311,539]) housePlant(p,x,102,16,x%2);
  for (const x of [3,631]) rect(x,157,6,48,'#4e4164');
  rect(0,354,640,6,'#11152f');
  rect(0,354,640,1,'#455077');
  rect(0,357,640,1,'#314369');
  for (let i=0;i<11;i++) rect(21+i*58,356,22,2,night ? '#5db5ee':'#b472a3');
}

function deskFurniture(p,x,y,index,color) {
  const {rect,box,line,oval,glow,grad}=p;
  const ink='#10152c';
  oval(x,y+32,57,10,'#0e112875');
  oval(x-14,y+29,28,7,'#111631ad');
  // 椅背、扶手与滑轮。
  box(x-35,y-34,42,57,7,ink);
  box(x-33,y-32,38,52,6,'#42456b');
  box(x-31,y-30,34,51,5,'#282e51');
  rect(x-28,y-31,22,2,color+'80');
  rect(x-18,y+21,8,9,ink);
  rect(x-16,y+22,3,7,'#64678a');
  rect(x-30,y+28,31,3,ink);
  for (const i of [-29,-17,-5]) box(x+i,y+30,5,5,1,ink);
  // 桌下抽屉和理线架。
  for (const u of [x-46,x+39]) {
    rect(u,y+9,7,24,ink);
    rect(u+2,y+12,3,19,'#444663');
    rect(u-2,y+31,11,3,ink);
  }
  box(x+19,y+10,26,22,2,ink);
  rect(x+21,y+14,22,16,'#414966');
  for (const v of [15,23]) {
    rect(x+21,y+v,22,7,'#2a3450');
    rect(x+29,y+v+1,7,1,'#8396ac');
  }
  line(x+16,y+18,x+8,y+29,ink,2);
  line(x+8,y+29,x+1,y+20,ink,2);
  // 木质工作台。
  box(x-52,y-4,104,23,3,ink);
  box(x-51,y-4,102,21,2,'#86515f');
  box(x-51,y-5,102,18,2,grad(y-5,17,'#b26b61','#e3a472'));
  rect(x-49,y-5,98,1,'#ffca8f');
  rect(x-50,y+12,100,2,'#fad095');
  rect(x-50,y+14,100,1,'#bb7260');
  rect(x-43,y-1,29,1,'#90506057');
  rect(x+13,y+8,31,1,'#ba696063');
  rect(x-44,y+10,18,1,'#c27663');
  rect(x+26,y+2,20,1,'#edab76');
  // 桌垫、键盘、状态灯。
  box(x-35,y,48,11,2,'#26324b');
  rect(x-31,y+3,29,7,ink);
  rect(x-30,y+3,27,6,'#4a5168');
  for (let i=0;i<9;i++) for (let j=0;j<2;j++) rect(x-29+i*3,y+4+j*2,2,1,'#c3d6d9');
  rect(x-21,y+8,11,1,color);
  box(x+2,y+3,5,6,1,'#98a2bb');
  rect(x+4,y+3,1,2,'#353553');
  rect(x+3,y+15,11,1,color);
  if (index%3===1) housePlant(p,x-43,y+6,12,index%2);
  else {
    box(x-47,y-2,9,10,2,'#4d3549');
    box(x-46,y-2,7,9,1,index%2 ? '#95e1de':'#ffe8d9');
    rect(x-45,y,5,1,'#804b43');
    rect(x-45,y+5,5,1,'#ad91a1');
    rect(x-46,y+1,5,1,'#fff6df');
    rect(x-49,y+1,3,1,'#efcfca');
    rect(x-49,y+2,1,3,'#efcfca');
    rect(x-49,y+5,3,1,'#efcfca');
  }
  // 工程师显示器与支架。
  glow(x+24,y-9,22,color+'24');
  box(x+12,y+2,21,3,1,ink);
  rect(x+19,y-5,7,8,ink);
  rect(x+20,y-4,3,7,'#546184');
  box(x+4,y-28,41,26,2,ink);
  box(x+5,y-27,39,24,1,'#425671');
  rect(x+6,y-26,37,21,'#0b1e33');
  rect(x+6,y-26,37,2,'#24344e');
  rect(x+7,y-25,1,1,color);
  rect(x+9,y-25,1,1,'#ffc37a');
  rect(x+11,y-25,1,1,'#cd9bf7');
  rect(x+39,y-4,3,1,color);
  rect(x+7,y-28,34,1,'#737c99');
}

function drawDesk(p,desk,t,highlight) {
  const {rect,box,line,oval,glow}=p;
  const {x,y,role,index}=desk;
  const job=role.current, action=job.action, color=role.color;
  const active=job.tone==='active';
  const thinking=action==='thinking';
  const tick=t*10+index*1.7, bob=Math.round(Math.sin(t*2+index)), type=active && !thinking;
  const ink='#111733';
  if (active || highlight) {
    glow(x-9,y-15,52,color+(active ? '55':'28'));
    rect(x-45,y+17,90,1,color);
    glow(x,y+19,28,color+'42');
  }
  box(x-30,y-17,30,20,5,ink);
  box(x-28,y-16,26,17,4,'#a9b9d5');
  box(x-23,y-15,16,14,3,color);
  rect(x-19,y-6,8,4,ink);
  rect(x-17,y-5,4,2,color);
  const lift=type ? Math.round(Math.sin(tick*.5)) : bob;
  botHead(p,x-15+(thinking ? -2:0),y-39+lift,color,roleStyle(role.actor || role.id),t+index*.7,action);
  for (const d of [-1,1]) {
    const xx=x-15+d*11+(type ? Math.round(Math.cos(tick+d)*2):0);
    const yy=y+(d===-1 && thinking ? -11 : type ? 3+Math.round(2*Math.sin(tick*d)):2);
    line(x-17+d*13,y-8,xx-2,yy-1,ink,5);
    box(xx-6,yy-4,11,8,2,ink);
    box(xx-5,yy-3,9,6,2,'#adb9cf');
    rect(xx-3,yy-3,6,3,'#eef3ed');
    rect(xx-3,yy+1,6,1,color);
    if (type) rect(xx-3,y+8,4,1,color);
  }
  const working=type ? Math.floor(tick*.6):0;
  const sx=x+8, sy=y-23;
  if (job.tone==='bad') {
    rect(sx+13,sy+2,5,8,'#ff8190');
    rect(sx+13,sy+12,5,3,'#ff8190');
  } else if (job.status==='SKIPPED' || job.tone==='off') {
    rect(x+16,y-15,15,1,'#335474');
    rect(x+19,y-17,9,1,'#335474');
    rect(x+22,y-19,3,1,'#335474');
  } else if (['verification','debug','mutants'].includes(role.actor || role.id)) {
    for (let i=0;i<3;i++) {
      const c=[color,'#a69bfa','#55dbca'][i];
      const k=i+3;
      for (let j=0;j<32;j++) {
        const high=Math.floor((j+working)/k)%2;
        const v=sy+2+i*5;
        rect(sx+j,v+high*3,1,1,c);
        if ((j+working)%k===0) rect(sx+j,v,1,4,c);
      }
    }
  } else {
    for (let i=0;i<5;i++) {
      const row=(i+working)%7;
      rect(sx,sy+2+i*3,2,1,'#486891');
      rect(sx+4+row%3*2,sy+2+i*3,5+row%5*2,1,row%3 ? color:'#ed90bb');
      rect(sx+21,sy+2+i*3,4+row%4,1,row%2 ? '#f6c088':'#6f89bc');
    }
    if (type) rect(sx+26+working%6,sy+13,2,3,'#a7fff5');
  }
  if (active) {
    glow(x+22,y-16,20,color+'45');
    rect(x+7,y-23+Math.floor(tick*.9)%17,35,1,color+'55');
    const u=x+10,v=y-47+bob;
    box(u-1,v-1,26,15,3,'#0c1936');
    box(u,v,24,13,2,'#f4f1e7');
    rect(u+3,v+12,4,3,'#f4f1e7');
    if (action==='sending') {
      box(u+4,v+2,16,9,1,'#366393');
      line(u+5,v+3,u+12,v+7,'#f6ebcf');
      line(u+12,v+7,u+18,v+3,'#f6ebcf');
    } else if (type && action==='writing') {
      for (const d of [-1,1]) {
        line(u+12+d*5,v+3,u+12+d*8,v+6,ink);
        line(u+12+d*8,v+6,u+12+d*5,v+9,ink);
      }
      line(u+11,v+10,u+14,v+2,'#3574ac');
    } else {
      for (let i=0;i<3;i++) box(u+5+i*6,v+5-(Math.floor(t*4)%3===i ? 2:0),3,3,1,ink);
    }
  }
  if (index%3!==1) for (let i=0;i<2;i++) {
    const v=(Math.floor(t*7)+i*6+index)%12;
    rect(x-44+i*3+Math.sin(v*.7),y-4-v,1,3,v>7 ? '#e4edf94f':'#e4edf985');
  }
}

function serverBank(p,x,y,color) {
  const {rect,box,oval}=p;
  oval(x,y+30,52,8,'#11142a94');
  box(x-43,y-42,86,74,4,'#0b1528');
  box(x-41,y-41,82,71,3,'#475472');
  rect(x-40,y-40,80,2,'#848ba4');
  rect(x-39,y-37,78,65,'#1b233f');
  roomText(p,x-35,y-34,'EDA','#8abccf');
  rect(x-13,y-32,46,2,'#0e1b30');
  for (let i=0;i<5;i++) {
    const v=y-24+10*i;
    box(x-36,v,72,9,1,'#0e182e');
    rect(x-35,v,70,1,'#4b5979');
    for (let j=0;j<3;j++) {
      const u=x-33+19*j;
      rect(u,v+2,17,5,'#344361');
      rect(u+2,v+3,4,1,color);
      for (let k=0;k<5;k++) rect(u+7+k*2,v+3,1,3,'#152038');
    }
  }
}

function lounge(p,x,y) {
  const {rect,oval,box}=p;
  oval(x,y+32,54,9,'#0b112660');
  box(x-44,y-26,88,54,6,'#1a1b36');
  box(x-42,y-24,84,45,5,'#834965');
  for (let i=0;i<3;i++) {
    const u=x-37+25*i;
    box(u,y-22,24,24,3,'#ba6974');
    rect(u+3,y-21,18,1,'#ee9b8b');
    box(u,y,24,14,2,'#d2847c');
    rect(u+2,y+13,20,1,'#f4ab8f');
  }
  for (const u of [x-45,x+34]) {
    box(u,y-12,12,32,2,'#8a495d');
    box(u,y-12,12,15,2,'#df8579');
    rect(u+2,y-10,8,1,'#f6a28a');
  }
  box(x-33,y-9,17,17,2,'#fec274');
  rect(x-30,y-7,11,1,'#ffdfa0');
  housePlant(p,x+49,y+32,28,1);
}

// 地面巡游的猫与清洁机器人用于环境动效，不表示 Agent 在执行任务。
function officeCat(p,x,y,t,dir) {
  const {rect,box,line,oval}=p;
  const ink='#241b39', ginger='#e89554';
  const px=(xx,yy,w,h,c)=>rect(x+(dir>0 ? xx:1-xx-w),y+yy,w,h,c);
  const step=Math.floor(t*7)%4;
  oval(x,y,16,3,'#0b102481');
  for (let i=0;i<4;i++) {
    const dx=i<2 ? -9:3;
    const v=(step+i)%4;
    px(dx+v*2,-6,4,v===1 ? 5:7,ink);
    px(dx+v*2+1,-6,2,v===1 ? 4:6,i%2 ? '#ffc07a':ginger);
    px(dx+v*2+1,v===1 ? -3:-1,2,1,'#ffebcd');
  }
  const bounce=step%2;
  box(x-11,y-13+bounce,22,11,4,ink);
  box(x-10,y-12+bounce,20,9,3,ginger);
  for (const i of [-6,-2,2]) px(i,-12+bounce,2,4,'#a95641');
  px(-6,-5+bounce,13,2,'#ffdca1');
  const tail=Math.round(Math.sin(t*4)*2);
  for (let i=0;i<12;i++) {
    const xx=-10-Math.round(Math.sin(i*.27)*5)+Math.round(tail*i/10);
    px(xx-2,-9-i,5,4,ink);
    px(xx-1,-8-i,3,3,i>8 ? '#ffdda6':i%4>1 ? '#bc603a':ginger);
  }
  const a=x+dir*9,b=y-14+bounce;
  box(a-7,b-4,15,13,3,ink);
  box(a-6,b-4,13,12,3,'#ffb264');
  for (const d of [-1,1]) {
    line(a+d*5,b-8,a+d*5,b-3,ink,2);
    line(a+d*5,b-7,a+d,b-3,ink);
    line(a+d*5,b-5,a+d*3,b-3,ginger,2);
    rect(a+d*3+dir,b,2,3,ink);
  }
  box(a-3+dir,b+3,8,4,1,'#ffe3b7');
  rect(a+dir,b+3,2,1,'#9e473d');
}
function roomTraffic(p,t,night) {
  const {rect,glow}=p;
  for (let i=0;i<3;i++) {
    const x=(i*123+t*8)%440+96,y=20+i*11;
    rect(x,y,4,1,'#f4c8dd');
    rect(x-13,y,12,1,'#fcbeeb55');
  }
  for (const [x,y] of [[230,12],[485,26],[184,48],[115,27],[434,17]]) {
    const size=(Math.floor(t*2)+x)%4;
    if (size<2) continue;
    rect(x,y,1,1,'#fff0c5');
    rect(x-1,y,3,1,'#ffe8ac9f');
    rect(x,y-1,1,3,'#ffe8ac9f');
  }
  const pos=(t*29%880)-100;
  for (let i=0;i<5;i++) {
    const x=pos-i*37;
    p.box(x,85,36,8,2,night ? '#7a9bcb':'#e998a6');
    rect(x+1,87,34,4,'#303b69');
    for (let k=0;k<6;k++) rect(x+3+k*5,88,3,2,'#ffe8aa');
    if (!i) {
      rect(x+35,90,2,1,'#fffac9');
      glow(x+36,90,9,'#ffec9277');
    }
  }
}

function officePlan(roles) {
  const work=roles.filter(r=>r.id!=='scheduler');
  const split=Math.ceil(work.length/2);
  const desks=[], empty=[];
  [work.slice(0,split),work.slice(split)].forEach((row,i)=>{
    const y=i ? 279:166;
    const count=Math.max(3,row.length);
    const space=584/count;
    for (let j=0;j<count;j++) {
      const x=Math.round(28+space*(j+.5));
      if (row[j]) desks.push({x,y,role:row[j],index:desks.length});
      else empty.push({x,y});
    }
    if (count<5) for (let j=1;j<count;j++) empty.push({x:Math.round(28+space*j),y,plant:true});
  });
  return {desks,empty};
}

function officeLayers(plan,night) {
  function make(draw) {
    const canvas=el('canvas');
    canvas.width=640; canvas.height=360;
    draw(pixelBrush(canvas.getContext('2d')));
    return canvas;
  }
  const accent=['#78dcff','#ffa1c6','#7af3d4','#ba9eff','#ffc684'][plan.paint];
  const sky=make(p=>{
    officeSky(p,night);
    if (accent) p.rect(0,0,640,108,accent+'14');
  });
  const room=make(p=>{
    officeInterior(p,night);
    if (plan.door && accent) {
      // 门牌和地灯与剖面里的房间配色对应。留出原有大窗和监控面板。
      p.rect(0,114,640,1,accent);
      p.box(562,72,70,22,3,'#0c1831');
      p.box(563,73,68,20,2,accent+'50');
      p.rect(564,74,66,18,'#111e36');
      const scale=plan.door.length>5 ? 1:2;
      p.glow(597,83,26,accent+'33');
      roomText(p,597-plan.door.length*3*scale,83-Math.ceil(3.5*scale),plan.door,accent,scale);
      for (let i=0;i<7;i++) {
        const x=27+i*84;
        p.rect(x,337,77,1,accent+'52');
        p.rect(x,341,77,1,accent+'32');
        p.rect(x,335,7,1,accent+'99');
      }
      for (const x of [151,456]) p.glow(x,34,47,accent+'38');
    }
    for (const {x,y,plant} of plan.empty) {
      if (plant) housePlant(p,x,y+25,23,x%2);
      else lounge(p,x,y);
    }
    for (const {x,y,index,role} of plan.desks) {
      if (role.id==='eda') serverBank(p,x,y,role.color);
      else deskFurniture(p,x,y,index,role.color);
    }
  });
  return {sky,room};
}

function officeEnvelope(p,flight,time) {
  const {from,to,color,start}=flight;
  const t=Math.min(1,(time-start)/.92);
  const arc=Math.min(62,Math.abs(to.x-from.x)*.2+20);
  const at=s=>[from.x+(to.x-from.x)*s,from.y+(to.y-from.y)*s-Math.sin(s*Math.PI)*arc];
  for (let i=1;i<=5 && t>i*.034;i++) {
    const [x,y]=at(t-i*.034);
    p.rect(x,y,3,2,color+'b0');
  }
  const [x,y]=at(t);
  p.glow(x,y,18,color+'96');
  p.box(x-9,y-6,19,13,2,'#171c3c');
  p.box(x-8,y-5,17,11,1,color);
  p.line(x-7,y-4,x,y+1,'#37436a');
  p.line(x,y+1,x+7,y-4,'#37436a');
}

function createOffice(pick, onControls) {
  const get=id=>$('tw-'+id);
  const room=get('room'), art=get('art'), floor=get('floor'), seats=get('desks');
  const ctx=art.getContext('2d'), pen=pixelBrush(ctx);
  const buttons=new Map();
  let plan, layers, identity='', active='', night=false, visible=false, paused=reduced.matches;
  let timer=0, t=0, last=0, centered='', flights=[];
  function position() {
    if (!floor.clientWidth || !floor.clientHeight) return;
    const width=Math.min(Math.max(650,floor.clientWidth),Math.floor(floor.clientHeight*16/9));
    get('scene').style.width=width+'px';
    const target=buttons.get(centered);
    if (target) floor.scrollLeft=target.offsetLeft-floor.clientWidth/2;
  }
  new ResizeObserver(position).observe(floor);
  const motion=get('motion'), sky=get('sky');

  function draw() {
    if (!layers) return;
    ctx.drawImage(layers.sky,0,0);
    roomTraffic(pen,t,night);
    ctx.drawImage(layers.room,0,0);
    for (const desk of plan.desks) {
      const {x,y,role}=desk;
      if (role.id!=='eda') drawDesk(pen,desk,t,role.id===active);
      else {
        for (let i=0;i<5;i++) {
          const lit=(Math.floor(t*2)+i*3)%5<3;
          const c=role.current.tone==='bad' ? '#ff7789':lit ? '#60f5dd':'#366886';
          pen.rect(x+26,y-21+i*10,3,3,c);
          pen.rect(x+31,y-21+i*10,2,3,'#f2b776');
          if (role.current.action) pen.glow(x+27,y-20+i*10,9,c+'7f');
        }
        if (active===role.id) pen.rect(x-36,y+28,72,1,role.color);
      }
    }
    const pos=(t*23+113)%1080;
    officeCat(pen,Math.round(50+(pos<540 ? pos:1080-pos)),344,t,pos<540 ? 1:-1);
    const u=569+Math.floor((t*12)%56);
    pen.rect(u,40,1,27,'#b0fff586');
    pen.glow(u,54,9,'#81e0fc2a');
    flights=flights.filter(f=>t-f.start<.92);
    for (const flight of flights) officeEnvelope(pen,flight,t);
  }
  function transfer(items,roles) {
    if (paused) return;
    const position=role=>{
      if (role?.id==='scheduler') return {x:596,y:53};
      const desk=plan.desks.find(d=>d.role.id===role?.id);
      return desk && {x:desk.x+17,y:desk.y-29};
    };
    for (const item of items) {
      const source=roles.find(r=>r.id===item.source), target=roles.find(r=>r.id===item.target);
      const from=position(source), to=position(target);
      if (source && target && from && to && source.id!==target.id) {
        flights.push({from,to,start:t,color:item.back ? '#c9aeff':item.message ? '#82eeff':'#ffdf98'});
      }
    }
  }
  function stop() {
    clearTimeout(timer);
    timer=last=0;
  }
  function animate() {
    stop();
    if (!visible || document.hidden) return;
    const tick=()=>{
      const now=performance.now();
      if (last) t+=Math.min(.16,(now-last)/1000);
      last=now;
      draw();
      if (!paused && !document.body.classList.contains('stale')) timer=setTimeout(tick,65);
      else timer=0;
    };
    tick();
  }
  function controls() {
    room.classList.toggle('st-paused',paused);
    const action=paused ? '继续动画':'暂停动画';
    motion.replaceChildren(icon(paused ? 'play':'pause'),el('span','',action));
    motion.title=action+'，不影响任务和数据刷新';
    motion.setAttribute('aria-label',action);
    sky.replaceChildren(icon(night ? 'moon':'sun'),el('span','',night ? '月夜':'黄昏'));
    sky.title='切换至'+(night ? '黄昏':'月夜');
    sky.setAttribute('aria-label',sky.title);
    onControls({night,paused});
  }
  function setPaused(value) {
    paused=value;
    flights=[];
    controls();
    animate();
  }
  motion.onclick=()=>setPaused(!paused);
  sky.onclick=()=>{
    night=!night;
    controls();
    if (plan) layers=officeLayers(plan,night);
    draw();
  };
  controls();
  reduced.addEventListener('change',()=>setPaused(reduced.matches));
  document.addEventListener('visibilitychange',animate);
  new MutationObserver(()=>{
    if (!visible) return;
    if (document.body.classList.contains('stale')) { flights=[]; stop(); }
    else if (!timer) animate();
  }).observe(document.body,{attributes:true,attributeFilter:['class']});

  function station(role,x,y) {
    const scheduler=role.id==='scheduler';
    let button=buttons.get(role.id);
    if (!button) {
      button=el('button',scheduler ? 'st-desk st-console':'st-desk');
      button.dataset.role=role.id;
      button.style.left=x/640*100+'%';
      button.style.top=y/360*100+'%';
      button.style.setProperty('--role',role.color);
      seats.append(button);
      buttons.set(role.id,button);
    }
    const job=role.current;
    button.dataset.tone=job.tone;
    button.setAttribute('aria-pressed',role.id===active);
    button.setAttribute('aria-label',role.name+' · '+job.label+' · '+job.node.title);
    button.title=role.name+' · '+job.label+' · '+job.node.id+' '+job.node.title;
    const label=el('span','st-desk-label');
    label.append(el('i'),el('b','',role.name));
    if (!scheduler && ['active','wait','bad'].includes(job.tone)) label.append(el('small','',job.label));
    button.replaceChildren(label);
    button.onclick=()=>pick(job.node.id,role.id);
  }
  function show(view,roles,selected,follow) {
    visible=true;
    active=selected;
    const id=JSON.stringify([view.run_id,view.door,view.paint,!!view.visits,...roles.map(r=>[r.id,r.color])]);
    plan={...officePlan(roles),door:view.door,paint:view.paint};
    if (identity!==id) {
      identity=id;
      flights=[];
      seats.replaceChildren();
      buttons.clear();
      layers=officeLayers(plan,night);
      centered='';
    }
    for (const {role,x,y} of plan.desks) station(role,x,y);
    const scheduler=roles.find(r=>r.id==='scheduler');
    if (scheduler) station(scheduler,597,75);
    const next=follow ? selected:'';
    if (centered!==next) {
      centered=next;
      position();
    }
    if (!timer) animate();
    else draw();
  }
  function hide() {
    visible=false;
    flights=[];
    stop();
  }
  return {show,hide,transfer};
}
