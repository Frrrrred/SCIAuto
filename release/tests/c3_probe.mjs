// Production WebView2 components with offline data. Do not delegate to the real file manager or a worker.
import {createRoot,n} from "./assets/sciauto-jsx-runtime.js";
import {OpenWorkbenchApp} from "./assets/sciauto-open-app.js";
import scenario from "./scenario.mjs";

const project={id:"p",title:"合成数据 · 跨会话核对",role:"owner",chats:[{id:"c",title:"对照实验"}]};
const decisions=[],folders=[],healthChecks=[];
const unknown={kind:"unknown_job",id:"unknown",jobId:"job",projectId:"p",chatId:"c",title:"等待重新核对的实验",
  severity:"warn",subtitle:"本机记录与作业状态尚未核对",status:"unknown",taskState:{status:"unknown",label:"状态待核对"}};
const tasks=Array.from({length:21},(_,i)=>({id:"run-"+i,projectId:"p",chatId:"c",title:"演示任务 "+i,status:"running"}));
const inbox=Array.from({length:51},(_,i)=>({
  id:"perm-"+i,projectId:"p",chatId:i===50?"chat-1000":"c",requestId:"req-"+i,revision:i,
  kind:"tool_permission",title:i===50?"第 1000 个会话 · 读取实验记录":"申请读取模拟输入 "+(i+1),
  subtitle:"合成数据 · 仅限本次授权",severity:"action_required",
}));
inbox.push(unknown);

function page(rows,offset,limit) {
  const total=rows.length;
  return {total,limit,offset,nextOffset:offset+limit<total?offset+limit:null};
}

function snapshot({inboxOffset=0,inboxLimit=50,missionFilter,missionOffset=0}={}) {
  const running=missionFilter==="running";
  const recent=[{...unknown,kind:"session",status:"running",stopId:"job"}];
  return {ok:true,coverage:{complete:true},summary:{inboxCount:inbox.length,activeCount:tasks.length,
    missionCount:recent.length,allMissionCount:tasks.length+recent.length},
    inboxPage:page(inbox,inboxOffset,inboxLimit),inbox:inbox.slice(inboxOffset,inboxOffset+inboxLimit),
    missions:running?tasks.slice(missionOffset,missionOffset+20):recent,
    ...(running && {missionPage:{filter:"running",...page(tasks,missionOffset,20)}})};
}

function health(payload) {
  healthChecks.push(payload.project);
  const ids=["process","listener","protocol","api","auth","ready","business","consistency"];
  const services=["service","desktop","frontend","wheel","container","python","science","proxy"];
  return {schemaVersion:1,status:"warning",port:45122,checkedAt:1731600000,lastSuccessAt:null,
    layers:ids.map(id=>({id,status:id==="consistency"?"warning":"ok",detail:"离线测试数据",attempted:"已核对本次读取"})),
    components:services.map(id=>({id,status:"ok",source:"模拟环境",version:"1.0.9",detail:"已读取"}))};
}

async function request(op,p={}) {
  if(op==="projects") return [project];
  if(op==="open") return project;
  if(op==="conversation") return {project:p.project,id:p.chat,messages:[]};
  if(op==="models" || op==="draft-models") return {version:"fixture",items:[]};
  if(op==="members") return {items:[],folder:{path:"",ticket:"b".repeat(64)}};
  if(op==="editor-draft" && p.op==="list") return {available:false};
  if(op==="health") return health(p);
  if(op==="host-open") throw Error("Unsupported legacy folder route");
  if(op==="open-project-folder") {
    folders.push(p);
    if(folders.length%2) throw Error("文件管理器不可用");
    return {project:p.project,requested:true};
  }
  if(op==="mission-control") {
    if(p.op==="snapshot") return snapshot(p.args);
    if(p.op==="resolve-inbox") {
      decisions.push(p.args);
      inbox.splice(inbox.findIndex(row=>row.id===p.args.itemId),1);
      return {ok:true};
    }
    throw Error("Unexpected mission operation "+p.op);
  }
  if(op==="automations") return {ok:true,items:[],recentRuns:[],templates:[]};
  return {ok:true,items:[],canWrite:true,content:"",version:"1",sessions:[]};
}

const pick=s=>document.querySelector(s);
const all=s=>[...document.querySelectorAll(s)];
const field=name=>pick('[aria-label="'+name+'"]');
const button=name=>all("button").find(n=>n.textContent.trim()===name || n.getAttribute("aria-label")===name);
const frame=()=>new Promise(resolve=>requestAnimationFrame(resolve));
async function until(predicate) {
  const start=performance.now();
  while(!predicate()) {
    if(performance.now()-start>3200)
      throw Error(scenario+" "+predicate+" "+document.body.innerText.slice(-250));
    await new Promise(resolve=>setTimeout(resolve,25));
  }
  return predicate();
}

async function click(name) {
  const node=await until(()=>button(name));
  if(node.disabled) throw Error(name+" disabled");
  node.click();
  await frame();
}
async function action(action) {
  const node=await until(()=>pick('[data-health-action="'+action+'"]'));
  node.click();
  await frame();
}

async function mission() {
  pick("[data-sidebar-mission-control]").click();
  await until(()=>button("待办事项52"));
  if(all("[data-inbox-resolve]").length!==50 || !pick('[data-inbox-resolve="perm-5"]')) throw Error("Truncated inbox");
  await click("待办下一页");
  const row=await until(()=>pick('[data-inbox-item="unknown"]'));
  if(row.querySelector("[data-inbox-resolve]") || !row.innerText.includes("前往会话") || button("停止运行"))
    throw Error("Unverified job treated as active or actionable");
  await click("待办上一页");
  await until(()=>pick('[data-inbox-item="perm-5"]'));
  await click("待办末页");
  await until(()=>pick('[data-inbox-item="perm-50"]'));
  await click("运行中21");
  await click("运行任务下一页");
  await until(()=>pick('[data-mission-card="run-20"]'));
  await click("查看近期任务");
  await until(()=>pick('[data-mission-card="unknown"]'));
  await click("总览");
  await until(()=>pick('[data-inbox-item="perm-50"]'));
  return pick("[data-attention-inbox]");
}

async function report() {
  await until(()=>pick('[data-health-report="warning"]'));
  if(all("[data-health-layer]").length!==8 || !pick('[data-health-layer="consistency"][data-health-status="warning"]') ||
     !pick('[data-health-component="desktop"][data-health-status="ok"]')) throw Error("Missing health evidence");
}

async function healthEntries() {
  window.dispatchEvent(new CustomEvent("sciauto-desktop-shortcut",{detail:{action:"health"}}));
  await report();
  await action("close");
  await click("设置");
  await click("环境管理");
  await action("open");
  await report();
  await action("refresh");
  await report();
  await action("close");
  pick("[data-sidebar-mission-control]").click();
  await until(()=>pick("[data-mission-hub]"));
  await action("open");
  await report();
  if(healthChecks.length!==4 || healthChecks.some(id=>id!==project.id)) throw Error("Unexpected health target");
  return field("工作台健康检查");
}

async function openFolder(label,menu) {
  for(const expected of ["文件管理器不可用","已请求本机文件管理器"]) {
    if(menu) await click(menu);
    await click(label);
    await until(()=>document.body.innerText.includes(expected));
  }
}
async function folderEntries() {
  await openFolder("打开目录","切换研究空间与工程");
  await click("知道了");
  await click("主机与终端");
  await openFolder("打开本地目录");
  await click("图像与矢量");
  await click("打开项目文件");
  const label="在操作系统文件管理器中打开课题目录";
  await openFolder(label);
  if(folders.length!==6 || folders.some(p=>p.project!=="p")) throw Error("Incorrect folder requests");
  return field(label).parentElement;
}

async function check() {
  createRoot(pick("#fixture")).render(n().createElement(OpenWorkbenchApp,{customRequest:request}));
  await until(()=>pick('[data-task-pill="c"][data-active="true"]'));
  const el=await ({mission,health:healthEntries,folders:folderEntries})[scenario]();
  el.scrollIntoView({block:"center"});
  await document.fonts.ready;
  await frame();
  const rect=el.getBoundingClientRect(),rail=field("科研工程与工作空间导航");
  if(getComputedStyle(rail).backgroundColor!=="rgb(33, 33, 33)" || rail.offsetWidth!==252 ||
     rect.width<100 || rect.left<0 || rect.right>innerWidth+1 || rect.top>=innerHeight || rect.bottom<=0 ||
     el.scrollWidth>el.clientWidth+1) throw Error(scenario+" layout "+JSON.stringify(rect));
  return [innerWidth,innerHeight,devicePixelRatio,scenario,rail.offsetWidth];
}

async function verifyAction() {
  pick('[data-inbox-resolve="perm-50"]').click();
  await until(()=>button("待办事项51"));
  if(decisions.length!==1 || decisions[0].chatId!=="chat-1000" || decisions[0].revision!==50)
    throw Error("Decision used a different session or revision");
}
window.runInteractions=async ()=>{
  try {
    if(scenario==="mission") await verifyAction();
    window.checked=true;
  } catch(err) {window.failure=String(err);}
};
check().then(value=>window.result=value).catch(err=>window.failure=String(err));
