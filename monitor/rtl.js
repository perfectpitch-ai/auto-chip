'use strict';

// 分组只描述端口名称。模块例化来自已发布源码，两类节点不混用。
function portFamily(port, byPrefix) {
  const n = port.name.toLowerCase();
  const out = port.direction === 'output';
  if (/(^|_)(clk|clock|rst|reset|rstn|resetn)(_|$)/.test(n)) return '时钟与复位';
  if (byPrefix) return port.name.split('_')[0];
  if (/(^|_)(apb|psel|penable|pwrite|paddr|pwdata|prdata|pready|pslverr|pstrb|pprot)\d*(_|$)/.test(n))
    return out ? 'APB 应答' : 'APB 请求';
  if (/(^|_)(irq|intr|interrupt)(_|$)/.test(n)) return '中断';
  if (/(^|_)(except|exception)(_|$)/.test(n)) return '异常信号';
  if (/(^|_)halted(_|$)/.test(n)) return '停机反馈';
  if (/(^|_)halt(_|$)/.test(n)) return out ? '停机控制' : '停机请求';
  if (/(^|_)events?(_|$)/.test(n)) return '事件信号';
  if (/(^|_)core_id(_|$)/.test(n)) return '核心编号';
  if (/(^|_)trace(_|$)/.test(n)) return 'Trace';
  return port.name.replace(/^(?:i|o|io|in|out)_/i,'').split('_')[0] || port.name;
}

function createStructure() {
  const body = $('rtl-body'), note = $('rtl-notice');
  const pageSize = 7;
  let report, version, loading, design, mode, choice, leftPage, rightPage, query;
  let byName, parents, groups, diagram, inspector;
  const source = mod => latest.files.find(f=>f.id===mod.file_id);
  const incoming = mod => parents.get(mod.name) || [];
  const selectedModule = name => byName.get(name)?.length===1 ? byName.get(name)[0] : null;
  const observer = new ResizeObserver(connect);
  const title = text => el('h3','',text);
  function button(cls,label,action,symbol) {
    const b = el('button',cls);
    if (symbol) b.append(icon(symbol));
    b.append(label);
    b.onclick = action;
    return b;
  }
  function open(mod,line) {
    const f = source(mod);
    if (f && !openFile) preview(f,line);
  }
  function codeLink(mod,line,label) {
    const a = button('rtl-open', label || 'L'+line,()=>open(mod,line));
    a.title = (source(mod)?.name || mod.name)+' · 第 '+line+' 行';
    return a;
  }
  function reset() {
    leftPage = rightPage = 0;
    choice = null;
    query = '';
  }
  function chooseModule(mod) {
    design = mod;
    if (!incoming(mod).length && !mod.instances.length) mode='signals';
    reset();
    render();
  }
  function options() {
    if (mode === 'hierarchy') {
      const node = (parent,inst,left)=>({
        left, label:inst.name, hint:left ? parent.name : inst.module,
        parent, inst, target:left ? parent : selectedModule(inst.module)
      });
      return [...incoming(design).map(p=>node(p.owner,p.inst,true)),
        ...design.instances.map(inst=>node(design,inst,false))];
    }
    const map = new Map();
    for (const port of design.ports) {
      const name = portFamily(port,mode==='prefix');
      const key = port.direction+' '+name;
      if (!map.has(key)) map.set(key,{label:name,left:port.direction!=='output',dir:port.direction,ports:[]});
      map.get(key).ports.push(port);
    }
    const result = [...map.values()];
    for (const g of result) {
      const n = g.ports.length;
      const bus = g.ports.filter(p=>p.width).length;
      g.hint = n===1 ? g.ports[0].name : bus ? bus+' 个向量 · '+(n-bus)+' 个标量' : n+' 个标量';
    }
    return result;
  }
  function connections(g) {
    const target = selectedModule(g.inst.module);
    const top = el('div','rtl-more');
    top.append(title(g.inst.name), el('p','soft-note',g.parent.name+' → '+g.inst.module));
    const actions = el('div','rtl-links');
    actions.append(codeLink(g.parent,g.inst.line,'例化位置 · L'+g.inst.line));
    if (g.target) actions.append(button('rtl-open',g.left?'查看上级模块':'进入子模块',()=>chooseModule(g.target),'chip'));
    else actions.append(el('span','soft-note','模块定义不可用或不唯一'));
    top.append(actions);
    const list = el('div','rtl-list');
    for (const binding of g.inst.connections) {
      const port = target?.ports.find(p=>p.name===binding.port);
      const row = el('div','rtl-binding');
      const from = el('code','',binding.signal || '未连接');
      const to = port ? codeLink(target,port.line,binding.port) : el('code','',binding.port);
      const arrow = {input:'→',output:'←',inout:'↔'}[port?.direction] || '·';
      row.append(from,el('span','',arrow),to);
      list.append(row);
    }
    if (!list.children.length) list.append(el('p','soft-note','未提取到显式端口连接。'));
    inspector.append(top,el('p','rtl-list-label','上级信号　/　实例端口'),list);
  }
  function ports(g) {
    const head = el('div','rtl-more');
    const meta = el('div','rtl-flex');
    meta.append(title(g.label),el('span','rtl-dir',g.dir.toUpperCase()+' · '+g.ports.length));
    head.append(meta);
    if (g.ports.length>1) {
      const names = el('div','rtl-widths');
      const widths = new Map();
      for (const p of g.ports) widths.set(p.width,(widths.get(p.width)||0)+1);
      for (const [w,count] of widths) names.append(el('code','',(w||'1 bit')+' × '+count));
      head.append(names);
    }
    const list = el('div','rtl-list');
    for (const p of g.ports) {
      const row = el('div','rtl-port');
      const top = el('div','rtl-flex');
      top.append(el('code','',p.name),codeLink(design,p.line,'声明 L'+p.line));
      row.append(top);
      const links = el('div','rtl-links');
      links.append(el('span','rtl-width',p.width || '1 bit'));
      if (p.uses.length) {
        links.append(el('small','','引用'));
        for (const n of p.uses) links.append(codeLink(design,n));
      } else links.append(el('small','','未找到引用'));
      row.append(links);
      list.append(row);
    }
    inspector.append(head,list);
  }
  function inspect(g) {
    const h = el('div','panel-head');
    h.append(icon(g?.inst?'flow':'braces'),el('h2','',g?.inst?'实例连接':'端口详情'));
    inspector.replaceChildren(h);
    if (!g) { inspector.append(el('p','empty','没有匹配的记录')); return; }
    inspector.dataset.side = g.left ? 'in' : 'out';
    if (g.inst) connections(g);
    else ports(g);
  }
  function select(g,current) {
    choice = g;
    for (const b of diagram.querySelectorAll('.rtl-node')) b.setAttribute('aria-pressed',b===current);
    inspect(g);
    connect();
    if (matchMedia('(max-width:1000px)').matches) inspector.scrollIntoView({block:'nearest'});
  }
  function column(side) {
    const left = side==='in';
    const col = el('section','rtl-column');
    col.dataset.side = side;
    const list = groups.filter(g=>g.left===left);
    let page = left ? leftPage : rightPage;
    const pageCount = Math.ceil(list.length/pageSize);
    const h = el('div','rtl-column-head');
    const name = mode==='hierarchy' ? (left?'上级例化':'子模块实例') :
      (left ? list.some(g=>g.dir==='inout')?'输入 / 双向':'输入' : '输出');
    const count = mode==='hierarchy' ? list.length : list.reduce((s,g)=>s+g.ports.length,0);
    h.append(el('span','',name),el('b','',count));
    col.append(h);
    const stack=el('div','rtl-stack');
    for (const g of list.slice(page*pageSize,(page+1)*pageSize)) {
      const node=button('rtl-node','',()=>select(g,node));
      if (g.dir) node.dataset.direction=g.dir;
      const words=el('span','rtl-node-label');
      words.append(el('strong','',g.label));
      if (g.hint!==g.label) words.append(el('small','',g.hint));
      node.append(words);
      if (g.ports) node.append(el('b','',g.ports.length));
      else node.append(icon('arrow'));
      node.title = [g.label,g.hint].join(' · ');
      node.setAttribute('aria-pressed',choice===g);
      stack.append(node);
    }
    if (!list.length) stack.append(el('span','soft-note',query?'无匹配':mode==='hierarchy'&&left?'顶层':'无记录'));
    col.append(stack);
    if (pageCount>1) {
      const pager = el('div','rtl-pager');
      function turn(delta) {
        if (left) leftPage+=delta;
        else rightPage+=delta;
        choice=list[(page+delta)*pageSize];
        paint();
      }
      const back=button('','',()=>turn(-1),'arrow');
      const next=button('','',()=>turn(1),'arrow');
      back.setAttribute('aria-label',name+'上一页');
      next.setAttribute('aria-label',name+'下一页');
      back.disabled=!page;next.disabled=page+1>=pageCount;
      pager.append(back,el('span','',(page+1)+' / '+pageCount),next);
      col.append(pager);
    }
    return col;
  }
  function connect() {
    if (!diagram?.isConnected || !diagram.offsetWidth) return;
    const card=diagram.querySelector('.rtl-chip');
    const plane=diagram.querySelector('svg.rtl-wires');
    if (!card || !plane) return;
    plane.replaceChildren();
    if (diagram.clientWidth<600) return;
    const box=plane.getBoundingClientRect(), center=card.getBoundingClientRect();
    for (const col of diagram.querySelectorAll('.rtl-column')) {
      const nodes=col.querySelectorAll('.rtl-node');
      const left = col.dataset.side==='in';
      nodes.forEach((node,i)=>{
        const rect=node.getBoundingClientRect();
        const x1=(left ? rect.right : center.right)-box.left;
        const x2=(left ? center.left : rect.left)-box.left;
        const edgeY=rect.top+rect.height/2-box.top;
        const pinY=center.top-box.top+10+(center.height-20)*(i+1)/(nodes.length+1);
        const y1=left ? edgeY : pinY, y2=left ? pinY : edgeY;
        const active=node.getAttribute('aria-pressed')==='true';
        const group=svgPart('g','rtl-wire',{'data-side':col.dataset.side});
        const delta=(x2-x1)*.49;
        const d='M '+x1+' '+y1+' C '+(x1+delta)+' '+y1+' '+(x2-delta)+' '+y2+' '+(x2-5)+' '+y2;
        group.append(svgPart('path','rtl-path',{d}));
        if (active) {
          group.classList.add('selected');
          group.append(svgPart('path','rtl-dash',{d}));
        }
        if (node.dataset.direction==='inout') group.append(svgPart('path','rtl-pin',{d:'M'+x1+' '+y1+'l6 -3v6z'}));
        else group.append(svgPart('circle','rtl-pin',{cx:x1,cy:y1,r:2.4}));
        group.append(svgPart('path','rtl-pin',{d:'M'+x2+' '+y2+'l-7 -3.5v7z'}));
        plane.append(group);
      });
    }
  }
  function paint() {
    const key = query.toLowerCase().trim();
    if (key && !choice) {
      groups = options().filter(g=>[g.label,g.hint,...(g.ports||[]).map(p=>p.name)]
        .some(s=>s.toLowerCase().includes(key)));
      for (const g of groups) if (g.ports && !g.label.toLowerCase().includes(key)) {
        g.ports = g.ports.filter(p=>p.name.toLowerCase().includes(key));
        g.hint = g.ports[0]?.name || '';
      }
      groups=groups.filter(g=>!g.ports || g.ports.length);
    } else if (!choice) groups = options();
    if (!groups.includes(choice)) {
      const visible = [...groups.filter(g=>g.left).slice(0,pageSize),...groups.filter(g=>!g.left).slice(0,pageSize)];
      choice = visible.find(g=>g.inst&&!g.left || g.ports?.length>=3) || visible[0];
    }
    const chip=el('div','rtl-chip');
    const badge=el('div','rtl-symbol');
    badge.append(icon('chip'));
    chip.append(badge,el('span','rtl-caption','MODULE'),el('strong','',design.name));
    const f=source(design);
    chip.append(codeLink(design,design.line,(f?.name || '源码')+' · L'+design.line));
    chip.append(el('small','',design.ports.length+' 个端口 · '+design.instances.length+' 个子实例'));
    const wires=svgPart('svg','rtl-wires',{'aria-hidden':'true'});
    diagram.replaceChildren(wires,column('in'),chip,column('out'));
    inspect(choice);
    connect();
  }


  function render() {
    observer.disconnect();
    const layout = el('div','rtl-layout'), panel = el('section','panel rtl-design');
    const head=el('div','panel-head'), tabs=el('div','tabs');
    tabs.setAttribute('role','group');
    tabs.setAttribute('aria-label','关系视图');
    head.append(icon('chip'));
    if (report.modules.length>1) {
      const select = el('select','rtl-picker');
      select.setAttribute('aria-label','选择模块');
      report.modules.forEach((m,i)=>{
        const hint=byName.get(m.name).length>1 ? ' · '+source(m)?.name+' L'+m.line : '';
        select.add(new Option(m.name+hint,String(i),false,design===m));
      });
      select.onchange=()=>chooseModule(report.modules[Number(select.value)]);
      head.append(select);
    } else head.append(el('h2','','端口关系'));
    const styles = [['signals','按信号'],['prefix','按前缀']];
    if (design.instances.length || incoming(design).length) styles.push(['hierarchy','实例层次']);
    for (const [key,name] of styles) {
      const b=button('',name,()=>{
        if (mode===key) return;
        mode=key;
        reset();
        render();
      });
      b.setAttribute('aria-pressed',key===mode);
      b.dataset.mode=key;
      tabs.append(b);
    }
    const search=el('input','rtl-search');
    search.type='search';
    search.setAttribute('aria-label', mode==='hierarchy' ? '查找实例名或模块名':'查找当前模块端口');
    search.placeholder=mode==='hierarchy'?'查找实例或模块':'查找端口';
    search.oninput = () => {reset(); query=search.value; paint();};
    head.append(tabs,search);
    diagram=el('div','rtl-diagram');
    inspector=el('aside','panel rtl-inspector');
    const caption=el('p','soft-note rtl-footer',mode==='hierarchy' ?
      '按源码中的例化语句展示上下一级。选择实例查看连接，未展开宏或 generate 循环。' :
      '按端口声明和名称分组，箭头表示端口方向。点选分组查看位宽及源码引用。');
    panel.append(head,diagram,caption);
    layout.append(panel,inspector);
    body.replaceChildren(layout);
    observer.observe(diagram);
    paint();
  }
  function show(next) {
    report=next;
    const modules=report.modules;
    $('rtl-count').textContent=modules.length+' 个模块 · '+modules.reduce((n,m)=>n+m.instances.length,0)+' 处例化';
    note.hidden = !report.warnings.length;
    note.textContent=report.warnings.join(' ');
    if (!modules.length) {
      body.replaceChildren(el('p','panel empty',next.warnings.length?'当前没有可展示的模块。':'等待设计实现阶段发布 RTL 文件。'));
      return;
    }
    byName=new Map();
    parents=new Map();
    for (const mod of modules) {
      if (!byName.has(mod.name)) byName.set(mod.name,[]);
      byName.get(mod.name).push(mod);
      for (const inst of mod.instances) {
        if (!parents.has(inst.module)) parents.set(inst.module,[]);
        parents.get(inst.module).push({owner:mod,inst});
      }
    }
    design=modules.find(m=>m.name===latest.block) ||
      modules.find(m=>!incoming(m).length && m.instances.length) ||
      modules.find(m=>!incoming(m).length) || modules[0];
    mode=design.instances.length?'hierarchy':'signals';
    reset();
    render();
  }
  function hide() {
    loading?.abort();
    loading = null;
  }
  function current() {
    return [latest.run_id,...latest.files.filter(f=>f.path.startsWith('engineering/design/')).map(f=>f.id)].join('/');
  }
  async function sync() {
    if ($('rtl-view').hidden || !latest) return;
    if (demoTimer) {
      hide();
      version=null;
      $('rtl-count').textContent='';
      body.replaceChildren();
      note.hidden=false;
      note.textContent='动效演示结束后可查看已发布 RTL。';
      return;
    }
    const fingerprint=current();
    if (version===fingerprint || loading) return;
    const request=new AbortController();
    loading=request;
    const timer=setTimeout(()=>request.abort(),15000);
    version=null;
    observer.disconnect();
    $('rtl-count').textContent='';
    body.replaceChildren();
    note.hidden=false;
    note.textContent='正在读取当前设计版本…';
    try {
      const response=await monitorFetch('/api/rtl',{signal:request.signal});
      if (!response.ok) throw new Error();
      const next=await response.json();
      if (loading!==request || current()!==fingerprint || latest.run_id!==next.run_id ||
          latest.updated!==next.updated) return;
      show(next);
      version=fingerprint;
    } catch {
      if (loading===request) {
        note.hidden=false;
        note.textContent='暂时无法读取当前 RTL，将自动重试。';
      }
    } finally {
      clearTimeout(timer);
      if (loading===request) loading=null;
    }
  }
  return {sync,hide};
}
