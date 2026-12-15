// A bounded visual comparison. Only the current pair and the latest batch of labels are retained.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const React=react(),h=React.createElement;
const row="flex flex-wrap items-center gap-2";
const button=(label,fn,disabled=false)=>h(Button,{type:"button",size:"sm",variant:"outline",onClick:fn,disabled},label);
const validPage=n=>Number.isSafeInteger(n) && n>0 && n<=1000000;
const limit=counts=>counts.every(validPage)?Math.max(...counts):null;
const blank=()=>({through:0,counts:[null,null],rows:[],focus:null});

function verifyImage(image) {
  if (typeof image!=="string" || image.length>12<<20 || image.length<60 ||
      !image.startsWith("iVBORw0KGgo") || !atob(image.slice(-16)).endsWith("IEND\xaeB\x60\x82"))
    throw Error("未收到完整的页面图像。");
  const header=atob(image.slice(0,32));
  const bytes=Uint8Array.from(header,c=>c.charCodeAt(0));
  const view=new DataView(bytes.buffer);
  const width=view.getUint32(16),height=view.getUint32(20);
  if (!width || !height || Math.max(width,height)>8192 || width*height>8000000) throw Error("页面超出对照尺寸限制。");
}

function checkCount(total,n,count) {
  if (total!==null && (!validPage(total) || n>total) || count && total!==count)
    throw Error("返回的页数与当前稿件不符。");
}

async function render(renderPage,pdf,n,count) {
  if (count && n>count) return {count,image:null};
  const result=await renderPage(pdf,n);
  const total=result?.pageCount ?? null;
  if (result?.ok===false || !Array.isArray(result?.pages) || result.pages.length!==1)
    throw Error("页面渲染失败。");
  checkCount(total,n,count);
  verifyImage(result.pages[0]);
  return {count:total,image:result.pages[0]};
}

// Different PNG encoders can produce different byte streams for identical pixels.
async function decode(image) {
  if (typeof Image!=="function") return null;
  const img=new Image();
  img.src="data:image/png;base64,"+image;
  try { await img.decode(); }
  catch { throw Error("无法读取页面图像。"); }
  return img;
}

function pixels(img) {
  const canvas=document.createElement("canvas");
  const width=canvas.width=img.naturalWidth,height=canvas.height=img.naturalHeight;
  const ctx=canvas.getContext("2d",{willReadFrequently:true});
  ctx.drawImage(img,0,0);
  return {width,data:ctx.getImageData(0,0,width,height).data};
}

async function difference(before,after) {
  const left=await decode(before || after);
  if (!before) return "新增页";
  if (!after) return "缺页";
  if (before===after) return "渲染一致";
  if (!left) return "渲染不同";
  const right=await decode(after);
  const a=pixels(left),b=pixels(right);
  const same=a.width===b.width && a.data.length===b.data.length && a.data.every((value,i)=>value===b.data[i]);
  return same?"渲染一致":"渲染不同";
}

async function compare(props,n,counts,active) {
  const first=await render(props.renderPage,props.before,n,counts[0]);
  if (!active()) return null;
  const second=await render(props.renderPage,props.after,n,counts[1]);
  if (!active()) return null;
  const status=await difference(first.image,second.image);
  return {n,status,before:first.image,after:second.image,counts:[first.count,second.count]};
}

function advance(batch,page) {
  const {n,status,counts}=page;
  const focus=!batch.focus || batch.focus.status==="渲染一致" && status!=="渲染一致"?page:batch.focus;
  return {through:n,counts,focus,rows:[...batch.rows,{n,status}]};
}

function batchSize({before,after}) {
  // The renderer receives whole PDFs. Bound base64 request volume as well as page count.
  const size=before.length+after.length;
  return Math.min(6,Math.floor((64<<20)/size));
}

function lastPage(page,single) {
  const total=limit(page.counts);
  return single || !total || page.n>=total;
}

async function scan({props,batch,single,active,setProgress,setBatch}) {
  let n=single ?? batch.through+1;
  const size=batchSize(props);
  let next={...batch,rows:[],focus:null};
  try {
    if (!size) throw Error("两份稿件超过对照容量。");
    for(let i=0;i<size;i++,n++) {
      setProgress(n);
      const page=await compare(props,n,next.counts,active);
      if (!active()) break;
      next=single?{...batch,focus:page}:advance(next,page);
      setBatch(next);
      if (lastPage(page,single)) break;
    }
    return "";
  } catch (err) {
    return "第 "+n+" 页未核验。"+(err?.message || "请重试或下载 PDF 核对。");
  }
}

function useComparison(props) {
  const [batch,setBatch]=React.useState(blank), [progress,setProgress]=React.useState(0);
  const [error,setError]=React.useState(""),generation=React.useRef(0),running=React.useRef(false);
  function stop() {
    ++generation.current;
    running.current=false;
    setProgress(0);
  }
  React.useLayoutEffect(()=>{
    running.current=false;
    setBatch(blank());setProgress(0);setError("");
    return ()=>{++generation.current;};
  },[props.before,props.after]);

  async function start(single) {
    if (running.current) return;
    const ticket=++generation.current;
    const active=()=>ticket===generation.current;
    running.current=true;
    setError("");
    const problem=await scan({props,batch,single,active,setProgress,setBatch});
    if (active()) {
      setError(problem);
      stop();
    }
  }
  return {batch,progress,error,start,stop};
}

function Jump({max,start,busy}) {
  const [value,set]=React.useState("1");
  const n=Number(value);
  const valid=validPage(n) && (!max || n<=max);
  return h("div",{className:row},
    h("input",{type:"number",min:1,max:max || 1000000,value,"aria-label":"对照页码",
      className:"w-20 rounded-md border bg-background px-2 py-1",onChange:event=>set(event.target.value)}),
    button("查看指定页",()=>start(n),busy || !valid));
}

function Frame({title,image,n}) {
  return h("figure",{className:"min-w-0 space-y-1",style:{flex:"1 1 260px"}},
    h("figcaption",null,title+" · 第 "+n+" 页"),
    image?h("img",{alt:title+"第 "+n+" 页",src:"data:image/png;base64,"+image,style:{width:"100%",height:"auto"}}):
      h("p",null,title+"无此页"));
}

function Details({batch,busy,start}) {
  const {focus,counts,through,rows}=batch;
  const total=limit(counts);
  return h("div",{className:"space-y-2"},
    h("p",null,"已连续核对至第 "+through+" 页。",total?
      "原稿 "+counts[0]+" 页，修订稿 "+counts[1]+" 页。"+(through<total?"后续页面尚未核验。":""):
      "总页数未知，逐页核对。"),
    h("div",{className:row},rows.map(({n,status})=>h("span",{key:n,className:row},
      button("查看第 "+n+" 页",()=>start(n),busy),status))),
    h(Jump,{max:total,start,busy}),
    h("strong",null,"第 "+focus.n+" 页 · "+focus.status),
    h("div",{className:"flex flex-wrap gap-2"},
      h(Frame,{title:"原稿",image:focus.before,n:focus.n}),
      h(Frame,{title:"修订稿",image:focus.after,n:focus.n})));
}

export function PdfComparison(props) {
  const {batch,progress,error,start,stop}=useComparison(props);
  const pending=batch.through!==limit(batch.counts);
  return h("section",{"aria-label":"修订前后 PDF 对照",className:"space-y-2 border-t pt-2 text-xs"},
    h("p",{className:"text-muted-foreground"},"按相同页码对照渲染图，每批最多 6 页。插页或重排可能影响后续页，文字和结论需人工核对。"),
    progress?h("div",{className:row},h("span",{role:"status"},"正在核对第 "+progress+" 页…"),button("停止核对",stop)):
      pending && button(batch.through?"继续核对":"定位变化页",()=>start()),
    error && h("p",{role:"alert",className:"text-destructive"},error),
    batch.focus && h(Details,{batch,busy:!!progress,start}));
}
