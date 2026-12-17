// The production shell runs against in-memory, offline RPC fixtures only.
import {createRoot, n} from "./assets/sciauto-jsx-runtime.js";
import {OpenWorkbenchApp} from "./assets/sciauto-open-app.js";
import {receipts} from "./fixtures.mjs";

const h = n().createElement;
const projects = ["a","b"].map((id, index)=>({
  id, title:index ? "测试复杂任务" : "冷冻电镜图像去噪研究", role:"owner",
  chats:[
    {id:"one", title:"核对不同采样策略得到的体数据与对照实验结果 / validation dataset"},
    {id:"two", title:"核实去噪算法与观测之间的差异"},
  ],
}));
async function request(op, payload = {}) {
  const {project, chat, op:action, args} = payload;
  if(op==="projects") return projects;
  if(op==="open") return projects.find(p=>p.id===project);
  if(op==="conversation") return {project,id:chat,messages:[]};
  if(op==="mission-control") return {ok:true, summary:{inboxCount:0},
    coverage:{complete:true, unavailableProjects:0, unavailableSources:[]}};
  if(op==="paper-state") return {works:[]};
  if(op==="research-desk") return {rev:4,source:chat+" "+payload.kind,bibtex:{rev:2,source:"@book{one}"}};
  if(op==="bib-keys") return [{key:"one"}];
  if(op==="save-draft" || op==="bib-save") return {rev:payload.base+1,source:payload.source};
  if(args?.action==="release-gate") return {passed:false,prose:{passed:true},integrity:receipts.broken};
  if(action==="r16-mentions") return {items:receipts.items.filter(i=>i.kind===args.scope)};
  return {version:"v",items:[]};
}
const root = createRoot(document.querySelector("#fixture"));
root.render(h(OpenWorkbenchApp, {customRequest:request}));

async function until(check) {
  const start=performance.now();
  while(!check()) {
    if(performance.now()-start>6000) throw Error("Timed out: "+check+" "+document.body.innerText.slice(-220));
    await new Promise(resolve=>setTimeout(resolve,30));
  }
}
const label = name=>document.querySelector('[aria-label="'+name+'"]');
const dirty = ()=>!window.dispatchEvent(new Event("sciauto-check-drafts",{cancelable:true}));
function type(name, value) {
  const field = label(name);
  if (!field || field.disabled || field.readOnly) throw Error(name+" unavailable");
  field.value = value;
  field.dispatchEvent(new InputEvent("input", {bubbles:true}));
}
async function openPaper(id) {
  document.querySelector('[data-session-popover-host="'+id+'"] button').click();
  await until(()=>document.querySelector('[data-task-pill="'+id+'"][data-active="true"]'));
  document.querySelector('[data-workspace-nav="/manuscript"]').click();
  await until(()=>document.querySelector('[data-manuscript-subtab="compile"]'));
  document.querySelector('[data-manuscript-subtab="compile"]').click();
  await until(()=>label("学术文稿排版源码") && !label("学术文稿排版源码").disabled);
}
async function interactions() {
  const composer="研究指令输入框", text="学术文稿排版源码", bib="编辑工程 BibTeX 源码";
  type(composer,"分析 @file:结果");
  await until(()=>document.body.innerText.includes("结果 A.csv"));
  label(composer).dispatchEvent(new KeyboardEvent("keydown",{key:"Tab",bubbles:true,cancelable:true}));
  await until(()=>label(composer).value.trim()==="分析 "+receipts.items[0].mentionToken);
  await openPaper("one");
  if (dirty()) throw Error("Spurious warning on load");
  type(text,"待审文稿 α");
  type(bib,"@book{待审}");
  await until(dirty);
  await openPaper("two");
  await until(()=>label(text).value==="two typ" && label(bib).value==="@book{one}");
  await openPaper("one");
  await until(()=>label(text).value==="待审文稿 α" && label(bib).value==="@book{待审}");
  if (!dirty()) throw Error("Lost unsaved indicator");
  document.querySelector('[data-manuscript-subtab="gate"]').click();
  const check=()=>[...document.querySelectorAll("button")].find(b=>b.textContent==="开始检查");
  await until(check);
  check().click();
  await until(()=>label("统计核验明细")?.textContent.includes("语法错误"));
}
window.runInteractions = ()=>interactions().then(()=>window.checked=true).catch(e=>window.failure=String(e));
async function probe() {
  await until(()=>document.querySelector('[data-task-pill="one"][data-active="true"]'));
  await document.fonts.ready;
  const area = document.querySelector("[data-open-workbench]");
  const nav = document.querySelector("[data-sidebar-mission-control]");
  const task = document.querySelector('[data-task-pill="one"]');
  if (!area || !nav || !task || nav.getBoundingClientRect().width<50 ||
      task.getBoundingClientRect().bottom>innerHeight || area.scrollWidth > innerWidth+1)
    throw Error("Navigation clipped at "+innerWidth);
  const rail=label("科研工程与工作空间导航");
  const title=rail.querySelector(".sciauto-task-title");
  if (getComputedStyle(rail).backgroundColor!=="rgb(33, 33, 33)" || rail.offsetWidth!==252)
    throw Error("Unexpected dark navigation baseline at "+innerWidth);
  if (title.scrollWidth<=title.clientWidth || getComputedStyle(title).textOverflow!=="ellipsis")
    throw Error("Expected long mixed-language title to truncate");
  if (!rail.querySelector('[data-workspace-nav="/"][aria-current="page"]') ||
      !rail.querySelector('[data-session-popover-host="one"] button[data-active="true"]'))
    throw Error("Missing active conversation or workspace");
  const paths=Array.from(rail.querySelectorAll("[data-workspace-nav]"),b=>b.textContent.trim());
  if (!paths.join(" ").includes("总控与自动化 对话 图像与矢量 主机与终端 智能体 技能 工作流 文稿 设置"))
    throw Error("Navigation order: "+paths);
  return [innerWidth,innerHeight,devicePixelRatio,getComputedStyle(nav).fontSize,nav.offsetWidth];
}
probe().then(result=>window.result=result).catch(error=>window.failure=String(error));
