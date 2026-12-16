import { n as react } from "./sciauto-jsx-runtime.js";
import { ModalDialog } from "../components/modal-dialog.js";
import { RefreshSvg, SearchLensSvg } from "./sciauto-icons.js";

const React = react(), h = React.createElement;
const cap = (n, low, high) => Math.min(high, Math.max(low, n));
const byCount = (a,b) => b.mentions-a.mentions || a.label.localeCompare(b.label,"zh");
const bankPattern = /^sciauto-[0-9a-f]{32}$/;

function act(id, label, onClick, content=label, disabled=false) {
  return h("button", { type:"button", "data-hindsight":id, className:"hs-action", "aria-label":label,
    title:label, onClick, disabled }, content);
}

function consoleLink(data) {
  if (!data?.consoleAvailable || data.port !== 8888 || !bankPattern.test(data.bank)) return null;
  const path = data.stats ? "/banks/"+data.bank+"?view=entities" : "/dashboard";
  return h("a", { "data-hindsight":"console", className:"hs-action",
    href:"http://127.0.0.1:9999"+path, target:"_blank", rel:"noopener noreferrer",
    referrerPolicy:"no-referrer", title:"在系统浏览器打开 SCIAutoMemory，原生控制台可切换其他 Bank" },
    "打开原生控制台", h("span",{"aria-hidden":"true"},"↗"));
}

function sameBank(status,data) {
  return bankPattern.test(data.bank) && status.bank===data.bank && data.port===status.port;
}

function useGraph({ pid, request, onStatus }) {
  const [state, set] = React.useState({loading:true});
  const version = React.useRef(0);
  async function load(action="status") {
    const seq = ++version.current;
    const rpc = name => request("lab-resources",{project:pid, op:"r12-memory-hindsight",args:{action:name}});
    set({loading:true});
    try {
      const status = await rpc(action);
      if (seq !== version.current) return;
      if (!status.enabled || status.connected !== true) {
        onStatus(status);
        set({status});
        return;
      }
      const data = await rpc("graph");
      if (seq !== version.current) return;
      if (!sameBank(status,data))
        throw new Error("当前工程的 SCIAutoMemory 连接已变化，请重新检测。");
      onStatus(status);
      set({status, data, at:new Date().toLocaleTimeString()});
    } catch (error) {
      if (seq !== version.current) return;
      set({error:graphError(error)});
    }
  }
  React.useEffect(() => {
    load();
    return () => { version.current++; };
  }, [pid]);
  return [state,load];
}

function graphError(error) {
  return error?.message || "暂时无法获取本工程图谱，请检查 SCIAutoMemory 服务。";
}

// Fixed seeds, fixed iteration count. A layout never adds an edge or merges two labels.
function spread(points) {
  for (let i=0; i<points.length; i++) {
    const a=points[i];
    for (let j=0; j<i; j++) {
      const b=points[j], dx=a.x-b.x, dy=a.y-b.y;
      const d=Math.max(0.1,Math.hypot(dx,dy));
      const f=Math.min(12, 1150/(d*d) + Math.max(0,a.r+b.r+20-d)*0.24)/d;
      a.vx+=dx*f; a.vy+=dy*f;
      b.vx-=dx*f; b.vy-=dy*f;
    }
  }
}

function relax(points, links, cooling) {
  for (const a of points) {
    a.vx=(400-a.x)*.012;
    a.vy=(235-a.y)*.022;
  }
  spread(points);
  for (const [a,b,weight] of links) {
    const dx=b.x-a.x, dy=b.y-a.y, d=Math.hypot(dx,dy)||1;
    const f=(d-122+Math.min(50,Math.log1p(weight)*14))*.029/d;
    a.vx+=dx*f; a.vy+=dy*f;
    b.vx-=dx*f; b.vy-=dy*f;
  }
  for (const a of points) {
    a.x=cap(a.x+cap(a.vx,-15,15)*cooling,56,744);
    a.y=cap(a.y+cap(a.vy,-15,15)*cooling,35,430);
  }
}

export function graphLayout(nodes, edges) {
  const peak=Math.max(1,...nodes.map(n=>n.mentions));
  const points=[...nodes].sort(byCount).map((n,i)=>{
    const angle=i*2.39996, t=Math.sqrt(i/nodes.length);
    return {...n,r:6+13*Math.sqrt(n.mentions/peak),
      x:400+315*t*Math.cos(angle),y:235+192*t*Math.sin(angle)};
  });
  const byId=new Map(points.map(n=>[n.id,n]));
  const links=edges.map(e=>[byId.get(e.source),byId.get(e.target),e.weight]);
  for(let i=0;i<100;i++) relax(points,links,1-i/105);
  // Fit compact clusters without inflating glyphs or implying a metric distance.
  if(points.length>1) {
    fitAxis(points,"x",400,Math.min(622,180+points.length*63));
    fitAxis(points,"y",222,Math.min(344,55+points.length*36));
  }
  return points;
}

function fitAxis(points,key,center,span) {
  const values=points.map(n=>n[key]);
  const low=Math.min(...values),high=Math.max(...values);
  const scale=Math.min(4,span/Math.max(high-low,1));
  for(const p of points) p[key]=center+(p[key]-(low+high)/2)*scale;
}

function connected(edges,id) {
  const peers = new Map();
  for (const edge of edges) {
    if (edge.source===id) peers.set(edge.target,edge.weight);
    if (edge.target===id) peers.set(edge.source,edge.weight);
  }
  return peers;
}

function labelHeight(n,x,w,placed,points) {
  const overlaps=(p,y)=>Math.abs(x-p.x)<p.w+w+5 && Math.abs(y-p.y)<19;
  const obscures=(p,y)=>p!==n && Math.abs(x-p.x)<p.r+w+2 && Math.abs(y-4-p.y)<p.r+10;
  return [n.y+n.r+17,n.y-n.r-9].find(y=>
    !placed.some(p=>overlaps(p,y)) && !points.some(p=>obscures(p,y)));
}

function shortName(label) {
  const letters=Array.from(label);
  const text=letters.slice(0,13).join("")+(letters.length>13?"…":"");
  const w=Array.from(text).reduce((v,c)=>v+(c.charCodeAt(0)>255?7.5:4.4),4);
  return {text,w};
}

function placeLabels(points, focus, highlight) {
  const placed=[], names=new Map();
  const order=n=>n.id===focus ? 0 : highlight.has(n.id) ? 1 : 2;
  for(const n of [...points].sort((a,b)=>order(a)-order(b))) {
    if (placed.length>=15) break;
    const {text,w}=shortName(n.label);
    const x=cap(n.x,w+5,795-w);
    const y=labelHeight(n,x,w,placed,points);
    if (y || n.id===focus) {
      const label={x,y:y||n.y+n.r+17,w,text};
      placed.push(label);
      names.set(n.id,label);
    }
  }
  return names;
}

function camera(x,y,k) {
  const reach=1-1/k;
  return {x:cap(x,400-400*reach,400+400*reach),y:cap(y,240-240*reach,240+240*reach),k};
}

function useCamera(selected) {
  const [frame,move]=React.useState(camera(400,240,1));
  const drag=React.useRef(null);
  const {x,y,k}=frame;
  React.useEffect(()=>{
    if(selected && k>1) move(camera(selected.x,selected.y,k));
  },[selected]);
  const zoom=step=>move(zoomFrame(frame,selected,step));
  function pan(e) {
    const p=drag.current;
    if(!p || p.id!==e.pointerId) return;
    move(camera(p.x-(e.clientX-p.mx)*p.scale,p.y-(e.clientY-p.my)*p.scale,k));
  }
  function start(e) {
    if(k<=1 || e.button!==0 || e.target.closest("[data-entity]")) return;
    const svg=e.currentTarget,rect=svg.getBoundingClientRect();
    drag.current={id:e.pointerId,x,y,mx:e.clientX,my:e.clientY,scale:Math.max(800/rect.width,480/rect.height)/k};
    svg.setPointerCapture(e.pointerId);
  }
  return {x,y,k,start,pan,zoom,fit:()=>move(camera(400,240,1)),end:()=>{drag.current=null;}};
}

function zoomFrame({x,y,k},selected,step) {
  return camera(selected?.x??x,selected?.y??y,cap(k*step,1,4));
}

function drawNode(n,label,picked,active,select) {
    return h("g",{key:n.id, "data-entity":n.id,role:"button",tabIndex:0,
      "aria-label":n.label+"，提及 "+n.mentions+" 次","aria-pressed":picked,
      className:"hs-node"+(picked?" hs-picked":""),opacity:active?1:.16,
      onClick:()=>select(n.id),onKeyDown:e=>{if(["Enter"," "].includes(e.key)){e.preventDefault();select(n.id);}}},
      h("title",null,n.label+" · "+n.mentions+" 次提及"),
      h("circle",{cx:n.x,cy:n.y,r:n.r+4,className:"hs-halo"}),
      h("circle",{cx:n.x,cy:n.y,r:n.r,className:"hs-dot"}),
      label && h("text",{x:label.x,y:label.y,textAnchor:"middle"},label.text));
}

function drawEdges(points,edges,selected,hits) {
  const byId=new Map(points.map(n=>[n.id,n]));
  return edges.map((e,i)=>{
    const a=byId.get(e.source), b=byId.get(e.target);
    const link=selected && (selected===a || selected===b);
    return h("line",{key:i,x1:a.x,y1:a.y,x2:b.x,y2:b.y,strokeWidth:Math.min(4,.65+Math.log1p(e.weight)*.7),
      className:link?"hs-link hs-on":"hs-link",opacity:link ? .95 : (selected || hits) ? .12 : .56});
  });
}

function Network({ points, edges, selected, peers, select, hits }) {
  const {x,y,k,start,pan,end,zoom,fit}=useCamera(selected);
  const names=placeLabels(points,selected?.id,hits || peers);
  const active=n=>hits ? hits.has(n.id) : !selected || n===selected || peers.has(n.id);
  return h("section",{className:"hs-map","aria-label":"实体共现网络"},
    h("svg",{viewBox:[x-400/k,y-240/k,800/k,480/k].join(" "),role:"group","aria-label":"选择任一实体查看共现关系",
      onPointerDown:start,onPointerMove:pan,onLostPointerCapture:end,
      style:{cursor:k>1?"grab":"default"}},
      drawEdges(points,edges,selected,hits),
      points.map(n=>drawNode(n,names.get(n.id),n===selected,active(n),select))),
    h("div",{className:"hs-zoom"},
      act("minus","缩小",()=>zoom(.75),"−",k<=1),
      act("fit","适应画布",fit,Math.round(k*100)+"%"),
      act("plus","放大",()=>zoom(4/3),"+",k>=4)),
    h("div",{className:"hs-legend"},h("span",null,"提及次数"),h("span",null,"共现次数")));
}

function EntityList({points,selected,select,peers,query,setQuery,filtered}) {
  function item(n, related) {
    const count=related ? peers.get(n.id) : n.mentions;
    const title=related ? "共现" : "提及";
    return h("button",{key:n.id,type:"button",className:"hs-item",
      "data-hindsight":(related?"neighbor-":"entity-")+n.id,onClick:()=>select(n.id),
      title:n.label+" · "+title+" "+count+" 次"},
      h("span",null,n.label),h("b",null,count));
  }
  if(selected) {
    const neighbors=points.filter(n=>peers.has(n.id)).sort((a,b)=>peers.get(b.id)-peers.get(a.id));
    return h("aside",{className:"hs-explorer"},
      act("reset","全部实体",()=>select(null),"←  全部实体"),
      h("div",{className:"hs-focus"},h("strong",null,selected.label),
        h("span",null,"提及 "+selected.mentions+" 次 · 图中关联 "+neighbors.length+" 个实体")),
      h("div",{className:"hs-caption"},"关联实体",h("span",null,"共现次数")),
      h("div",{className:"hs-list",key:selected.id},neighbors.length ?
        neighbors.map(n=>item(n,true)) : h("p",null,"当前图中暂无共现记录。")));
  }
  return h("aside",{className:"hs-explorer"},
    h("label",{className:"hs-find"},h(SearchLensSvg,{className:"size-3.5"}),
      h("input",{type:"search","aria-label":"查找图中实体","data-hindsight":"find",
        placeholder:"查找图中实体",value:query,onInput:e=>setQuery(e.target.value)})),
    h("div",{className:"hs-caption"},"图中实体 · "+filtered.length,h("span",null,"提及次数")),
    h("div",{className:"hs-list",key:"results"},filtered.length ?
      filtered.map(n=>item(n,false)) : h("p",null,"图中没有匹配的实体。")));
}

function GraphBody({data}) {
  const [id,select]=React.useState(null);
  const [query,setQuery]=React.useState("");
  const {nodes,edges}=data.graph;
  const points=React.useMemo(()=>graphLayout(nodes,edges),[nodes,edges]);
  const selected=points.find(n=>n.id===id);
  const peers=connected(edges,id);
  const q=query.trim().toLocaleLowerCase();
  const filtered=q?points.filter(n=>n.label.toLocaleLowerCase().includes(q)):points;
  const hits=q&&!id?new Set(filtered.map(n=>n.id)):null;
  return h("div",{className:"hs-grid"},
    h(Network,{points,edges,selected,peers,select,hits}),
    h(EntityList,{points,selected,select,peers,query,setQuery,filtered}));
}

function Empty({title,description,action,alert}) {
  return h("div",{className:"hs-empty",role:alert?"alert":"status"},
    h("strong",null,title),h("p",null,description),action);
}

function Summary({data}) {
  const {graph:g,stats:s}=data;
  function metric(label,value,warning) {
    return h("div",null,h("dt",null,label),h("dd",{className:warning?"hs-warning":""},value??"—"));
  }
  const visible=(items,total)=>data.graphUnavailable?"—":
    items.length===total?String(total):items.length+" / "+total;
  return h("dl",{className:"hs-summary"},
    metric("文档",s.documents),metric("事实",s.facts),
    metric("实体",visible(g.nodes,g.totalEntities)),metric("共现关系",visible(g.edges,g.totalEdges)),
    metric("待处理",s.pending),metric("处理失败",s.failed,s.failed>0));
}

function Dashboard({state,load}) {
  const {loading,error,status,data}=state;
  if(loading) return h(Empty,{title:"正在检查本工程的记忆库…"});
  if(error) return h(Empty,{title:"未能读取记忆图谱",description:error,alert:true});
  if(!status.enabled) return h(Empty,{title:"本工程尚未启用 SCIAutoMemory",
    description:"启用后将从本机服务读取本工程的统计和实体关系。不会自动写入对话或工程文件。",
    action:act("visual-enable","为本工程启用并查看图谱",()=>load("enable"))});
  if(!data) return h(Empty,{title:"本机 SCIAutoMemory 尚未连接",
    description:"请确认服务已运行、宿主已配对，然后刷新连接。"});
  if(!data.stats) return h(Empty,{title:"本工程的记忆库尚未建立",
    description:"请先在 SCIAutoMemory 管理中预览并确认写入一条已批准的记忆。"});
  return h(Available,{data});
}

function Available({data}) {
  const {graph:g}=data;
  return h(React.Fragment,null,h(Summary,{data}),
    data.graphUnavailable ? h(Empty,{title:"当前服务不支持图谱接口",description:"仍可查看记忆库统计，或使用可用的原生控制台。"}):
    g.nodes.length ? h(GraphBody,{data}):
    h(Empty,{title:"还没有可展示的实体",description:"服务从记忆中提取实体后，可刷新查看。"}),
    !data.graphUnavailable && g.nodes.length>0 && h("div",{className:"hs-key"},
      g.truncated && h("strong",null,"仅展示部分图谱，数字为图中数量 / 服务报告数量。"),
      "节点越大，提及越多。连线越粗，共现越多。共现不代表因果。"));
}

export function HindsightWorkspace(props) {
  const [state,load]=useGraph(props);
  const {status,data,at,loading}=state;
  const external=consoleLink(data);
  const refresh=()=>load(status?.enabled && status.connected!==true ? "monitor":"status");
  const modal=h(ModalDialog,{open:true,title:"SCIAutoMemory · 记忆图谱",subtitle:props.title,
    dataAttr:"data-hindsight-workspace",maxWidth:"78rem",onClose:props.onClose,
    headerExtra:h(React.Fragment,null,
      act("visual-refresh","刷新图谱",refresh,h(RefreshSvg,{className:"size-3.5"}),!!loading),external),
    footer:data && h("footer",{className:"hs-foot"},
      h("code",null,data.bank),
      external ? h("span",null,"原生控制台将通过浏览器打开，可切换其他 Bank。") :
        h("span",null,"本机原生控制台不可用。"),
      h("span",null,"更新于 "+at))},
    h(Dashboard,{state,load}));
  return typeof document!=="undefined" && document.body ? React.createPortal(modal,document.body) : modal;
}
