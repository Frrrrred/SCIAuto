// The packaged workbench receives only synthetic workflow data in this offline WebView2 profile.
import {createRoot, n} from "./assets/sciauto-jsx-runtime.js";
import {OpenWorkbenchApp} from "./assets/sciauto-open-app.js";
import scenario from "./scenario.mjs";

const chatId = "2".repeat(32);
const project = {id:"1".repeat(32), title:"合成项目 · 多尺度图像对照与重复运行", role:"owner", generation:2, chats:[{id:chatId,title:"图像重建 · 对照实验"}]};
const revision = "f".repeat(64);
const workflow = {id:"wf1",workflowRevision:revision,status:"complete",chatId,doneCount:1,totalCount:1};
const workflows = [workflow];
const pick = s => document.querySelector(s);
const field = label => pick('[aria-label="'+label+'"]');
const action = name => pick('[data-experiment-action="'+name+'"]');
const historyPanel = () => pick('[data-experiment-history="true"]');
const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
const violations = [];
const inputPath = "合成数据/图像序列 01/"+"reference-frame-".repeat(6)+"001.csv";
const outputPath = "重建结果/合成对照 01/metrics.json";
const baseline = "c".repeat(64), recorded = "b".repeat(64);
const label = "固定输入 · 对照种子 17 · reconstruction-long-series-2026-checkpoint-A";
const reference = "合成工作流 wf1 · 实验版本 "+recorded+"\n"+outputPath+" · "+"d".repeat(64);
const current = {status:"verified",reason:"",reusable:true,changes:[],changedNodes:[]};
const stale = {status:"changed",reason:"上游已有变更",reusable:false,changedNodes:["n"],
  changes:[{node:"n",role:"environment",path:"",status:"changed"},
    {node:"n",role:"input",path:inputPath,status:"changed"},
    {node:"n",role:"output",path:outputPath,status:"missing"}]};
const node = {id:"n",tool:"sciauto_run_python",inputs:{[inputPath]:revision},outputs:{[outputPath]:"d".repeat(64)},
  operationId:"3".repeat(64),attempt:2,codeSha256:"e".repeat(64),argsSha256:revision,parameters:{seed:17},
  runtime:{version:"3.12.14",transport:"host"}};
const existing = {id:baseline,workflowId:workflow.id,workflowRevision:"1".repeat(64),
  label:"种子 18 · 合成对照",createdAt:"2026-12-16T09:00:00Z",status:"verified",reason:"",reusable:true,
  duplicateOf:null,nodeCount:1,outputCount:1};
const fresh = {...existing,id:recorded,workflowRevision:revision,label,createdAt:"2026-12-17T09:00:00Z"};
const items = [existing];
const calls = [];
let changed = false;

function compare(args) {
  if (args.leftId !== recorded || args.rightId !== baseline) fail("Wrong comparison pair");
  return {ok:true,leftId:recorded,rightId:baseline,left:current,right:current,duplicate:false,truncated:false,
    differences:[{node:"n",field:"parameters.seed",before:17,after:18}],
    metrics:[{metric:"RMSE",unit:"px",before:"0.125",after:"0.12500000000000001",delta:"0.00000000000000001",reason:""},
      {metric:"PSNR",unit:"dB",before:null,after:"30",delta:null,reason:"缺少可比指标"}]};
}

function fork({versionId,intent,action,chat,...extra}) {
  if (Object.keys(extra).length || action !== "workflow-experiment-fork" || chat !== chatId) fail("Draft must not authorize execution");
  if (!/^[0-9a-f]{32}$/.test(intent) || workflows.length !== 1) fail("Invalid or repeated draft");
  const draft = {...workflow,id:"wf_"+intent,workflowRevision:"2".repeat(64),status:"ready",doneCount:0,pendingNodes:["n"]};
  workflows.push(draft);
  return {ok:true,versionId,intent,workflowId:draft.id,workflowRevision:draft.workflowRevision,status:"ready",replayed:false};
}

function experiment(args) {
  const kind = args.action.slice("workflow-experiment-".length);
  calls.push(kind);
  if (kind === "list") return {ok:true,items:[...items],total:items.length,offset:0,limit:20};
  if (kind === "record") {
    if (args.workflowId !== workflow.id || args.workflowRevision !== revision || args.label !== label || items.length !== 1)
      fail("Wrong experiment or repeated record");
    items.unshift(fresh);
    return {ok:true,item:fresh,existing:false};
  }
  if (kind === "compare") return compare(args);
  if (args.versionId !== recorded) fail("Wrong experiment version");
  if (kind === "check") return {ok:true,item:fresh,current:changed ? stale : current,nodes:[node],
    metrics:[{metric:"RMSE",unit:"px",value:"0.125"}]};
  if (changed) fail("A changed input was reused");
  if (kind === "reuse") return {ok:true,versionId:recorded,reference,outputs:[{path:outputPath,sha256:"d".repeat(64)}]};
  if (kind === "fork") return fork(args);
  fail("Unexpected history request "+kind);
}

function fail(text) {
  violations.push(text);
  throw Error(text);
}

async function until(predicate) {
  const start = performance.now();
  while (!predicate()) {
    if (violations.length) throw Error(violations[0]);
    if (performance.now()-start > 3500)
      throw Error(scenario+" "+predicate+" "+document.body.innerText.slice(-350));
    await new Promise(resolve => setTimeout(resolve, 20));
  }
  return predicate();
}

async function click(control) {
  const el = await until(control);
  el.scrollIntoView({block:"center",inline:"nearest"});
  await frame();
  const r = el.getBoundingClientRect();
  if (el.disabled || r.width <= 0 || r.height <= 0 ||
      !el.contains(document.elementFromPoint(r.left+r.width/2, r.top+r.height/2))) {
    fail("Inaccessible control "+control+" "+JSON.stringify(r));
  }
  el.click();
  await frame();
}

function workflowReply(args) {
  if (args.action === "workflows-list") return {workflows:[...workflows]};
  if (args.action === "workflow-topology") {
    const wf = workflows.find(item => item.id === args.workflowId);
    if (!wf) fail("Wrong workflow");
    return {workflowId:wf.id,workflowRevision:wf.workflowRevision,status:wf.status,edges:[],
      nodes:[{id:"n",tool:"sciauto_run_python",title:"计算误差",status:wf.status === "complete" ? "done" : "pending"}]};
  }
  if (args.action.startsWith("workflow-experiment-")) return experiment(args);
  fail("Unexpected execution "+args.action);
}

async function request(op, p={}) {
  if (op === "projects") return [project];
  if (op === "open") return project;
  if (op === "conversation") return {project:p.project,id:p.chat,messages:[]};
  if (op === "models" || op === "draft-models") return {version:"fixture",items:[]};
  if (op === "members") return {items:[],folder:{path:"",ticket:"b".repeat(64)}};
  if (op === "editor-draft" && p.op === "list") return {available:false};
  if (op === "lab-resources" && p.op === "r18-front" && p.args?.action?.startsWith("workflow")) {
    if (p.project !== project.id || p.args.chat !== chatId) fail("Wrong project or chat");
    return workflowReply(p.args);
  }
  return {ok:true,items:[],canWrite:true,content:"",version:"1",sessions:[]};
}

function notAvailable(key) {
  const el = action(key);
  if (el && !el.disabled) fail("Unverified control enabled: "+key);
}

function checkGeometry(panel) {
  const bounds = panel.getBoundingClientRect();
  if (bounds.width < 140 || bounds.left < -1 || bounds.right > innerWidth+1 || panel.scrollWidth > panel.clientWidth+1)
    fail("History overflow "+JSON.stringify(bounds)+" width "+panel.scrollWidth);
  for (const parent of [panel.closest("[data-inline-dag-panel]"),panel.closest(".sciauto-stream-scroll")]) {
    if (parent && parent.scrollWidth > parent.clientWidth+1)
      fail("Horizontal overflow "+parent.className+" "+parent.scrollWidth+"/"+parent.clientWidth);
  }
  for (const el of panel.querySelectorAll("button, input, textarea, select, [role=combobox]")) {
    const r = el.getBoundingClientRect();
    if (r.width && (r.left < bounds.left-1 || r.right > bounds.right+1))
      fail("Overflow in "+el.tagName+" "+JSON.stringify(r));
  }
}

function checkRail() {
  const rail = field("科研工程与工作空间导航");
  const order = [...rail.querySelectorAll("[data-workspace-nav]")].map(el => el.dataset.workspaceNav);
  if (order.join(" ") !== "/mission-control / /images /hosts /agents /skills /lab /manuscript /settings")
    fail("Changed navigation order "+JSON.stringify(order));
  if (!rail.querySelector('[data-workspace-nav="/lab"][aria-current="page"]') ||
      getComputedStyle(rail).backgroundColor !== "rgb(33, 33, 33)" || rail.offsetWidth !== 252)
    fail("Unexpected navigation appearance or selection");
  return rail.offsetWidth;
}

async function recordAndCompare() {
  const editor = await until(() => field("实验版本说明"));
  editor.value = label;
  editor.dispatchEvent(new Event("input",{bubbles:true}));
  await frame();
  await click(() => action("record"));
  await until(() => calls.includes("record") && action("compare") && !action("compare").disabled);
  await click(() => action("compare"));
  await until(() => historyPanel()?.textContent.includes("0.00000000000000001"));
  const text = historyPanel().textContent;
  if (!/seed.*17.*18/.test(text) || !text.includes("缺少可比指标")) fail("Incorrect comparison");
  const left = field("实验基准版本").getBoundingClientRect();
  const right = field("实验对照版本").getBoundingClientRect();
  if (right.left > left.right && Math.abs(right.top-left.top) > 2) fail("Misaligned version selectors");
  checkGeometry(historyPanel());
  notAvailable("reuse");
}

async function reuse() {
  await click(() => action("verify"));
  await until(() => historyPanel()?.textContent.includes(inputPath));
  await click(() => pick('[data-experiment-check="verified"] details > summary'));
  if (!historyPanel().innerText.includes(inputPath)) fail("Missing expanded input evidence");
  checkGeometry(historyPanel());
  await click(() => action("reuse"));
  const ref = await until(() => pick('[data-experiment-reference="true"]'));
  if (ref.value !== reference || !action("copy")) fail("Incorrect provenance reference");
  checkGeometry(historyPanel());
  return ref;
}

async function invalidate() {
  changed = true;
  await click(() => action("verify"));
  await until(() => historyPanel()?.textContent.includes(stale.reason));
  if (!historyPanel().innerText.includes("运行环境已变更")) fail("Missing environment change");
  if (pick('[data-experiment-reference="true"]') || !historyPanel().textContent.includes("缺失"))
    fail("Stale output was not invalidated");
  checkGeometry(historyPanel());
  notAvailable("reuse");
  notAvailable("create");
}

async function exercise() {
  await recordAndCompare();
  if (scenario === "compare") return historyPanel();
  const ref = await reuse();
  if (scenario === "reference") return ref;
  await invalidate();
  if (scenario === "blocked") return historyPanel();
  changed = false;
  await click(() => action("verify"));
  await until(() => action("create") && !action("create").disabled);
  await click(() => action("create"));
  await until(() => /待审.*未执行/.test(document.body.textContent));
  if (workflows.length !== 2 || calls.filter(kind => kind === "fork").length !== 1) fail("Missing draft");
  return historyPanel() || pick('[data-inline-dag-panel="true"]');
}

async function check() {
  createRoot(pick("#fixture")).render(n().createElement(OpenWorkbenchApp,{customRequest:request}));
  await until(() => pick('[data-task-pill="'+chatId+'"][data-active="true"]'));
  await click(() => pick('[data-workspace-nav="/lab"]'));
  await until(() => pick('[data-inline-dag-panel="true"]'));
  if (calls.length) fail("Unrequested history read");
  await click(() => action("open"));
  await until(historyPanel);
  const target = await exercise();
  if (violations.length) throw Error(violations[0]);
  await document.fonts.ready;
  target.scrollIntoView({block:"center",inline:"nearest"});
  await frame();
  checkGeometry(historyPanel() || target);
  const rect = target.getBoundingClientRect();
  if (rect.top >= innerHeight || rect.bottom <= 0) fail("Experiment result not visible");
  return [innerWidth,innerHeight,devicePixelRatio,scenario,checkRail()];
}

window.runInteractions = () => {
  if (violations.length) window.failure = violations[0];
  else window.checked = true;
};
check().then(result => window.result = result).catch(err => window.failure = String(err));
