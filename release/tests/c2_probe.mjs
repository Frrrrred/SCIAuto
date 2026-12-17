// Run the real Open Shell with an offline RPC adapter. Never contact an SSH host or metadata provider.
import {createRoot, n} from "./assets/sciauto-jsx-runtime.js";
import {OpenWorkbenchApp} from "./assets/sciauto-open-app.js";
import scenario from "./scenario.mjs";

const project={id:"p", title:"合成数据 · 复核实验", role:"owner", chats:[{id:"c",title:"验证科研回执"}]};
const rule={id:"a",projectId:"p",template:"manuscript_citation_check",enabled:true,title:"引文核对",params:{}};
const run={id:"r",projectId:"p",automationId:"a",title:"引文核对",status:"attention",summary:"有文件未能核对",
  metrics:{coverage:{candidateCount:25,checkedCount:24,uncheckedCount:1,complete:false,
    unchecked:[{path:"实验 25.tex",reason:"文件不可读"}]}}};
const hypothesis={id:"mem_X",title:"对照试验",body:"待核对的合成假设",revision:3,
  review_state:"approved",claim_type:"working_hypothesis",provenance:{file_line:"notes.md:L1"}};
const host={alias:"lab",version:"v1",user:"test",hostName:"fixture.invalid",port:22};
const remoteId="b".repeat(32), created=[], decisions=[], commands=[];
let commandStatus;
const terminals=new Map();

function terminalReply(scope,op,args) {
  const id=terminals.get(scope);
  if (op==="workspace") return {sessions:id?[{id,number:1}]:[]};
  if (op==="create") {
    terminals.set(scope,"fixture-"+scope);
    return {session:terminals.get(scope)};
  }
  if (op==="attach" && id && args.session===id) return {connection:"lease-"+id,sequence:0};
  if (op==="read" && id && args.session==="lease-"+id)
    return {text:args.cursor?"":"离线测试终端 · "+scope,cursor:1,closed:false};
  if (op==="detach" || op==="resize") return {detached:op==="detach"};
  throw Error("Unexpected terminal operation "+op);
}
function remote(op,target) {
  if (op==="migrate") return {remoteId,source:"p",files:{"run.py":"c".repeat(64)}};
  if (op==="run-command") {
    commands.push(target);
    const verification={status:"failed",attempt:target.commandAttempt,remoteId,host:"compute",
      cwd:"/home/test/sciauto-r3-"+remoteId+"/files",script:"run.py",generation:1,exitCode:0,
      inputsSha256:"f".repeat(64),scriptSha256:"c".repeat(64),evidenceSha256:"a".repeat(64),
      inputsStable:true,outputs:[{path:"结果 1.json",check:"json",state:"missing",valid:false}]};
    commandStatus={state:"finished",attempt:target.commandAttempt,exitCode:0,verification};
    return {remoteId,...target,exitCode:0,stdout:"ok",verification};
  }
  if (op==="list-artifacts") return {remoteId,artifacts:[{path:"files/run.py"}],commandStatus};
  if (op==="copy-history") return {items:[]};
  throw Error("Unexpected remote operation "+op);
}

async function request(op,p={}) {
  if (op==="projects") return [project];
  if (op==="open") return project;
  if (op==="conversation") return {project:p.project,id:p.chat,messages:[]};
  if (op==="models" || op==="draft-models") return {version:"fixture",items:[]};
  if (op==="ssh-hosts") return {items:[host]};
  if (op==="ssh-identity") return {...host,host:"compute"};
  if (op==="ssh-project") return remote(p.op,p.target);
  if (op.startsWith("terminal-")) return terminalReply("local",op.slice(9),p);
  if (op==="ssh-terminal") {
    if (p.version!==host.version || p.alias!==host.alias || !p.args.direct || p.project!==project.id)
      throw Error("Wrong terminal destination");
    return terminalReply(p.alias,p.op,p.args);
  }
  if (op==="mission-control") return {ok:true,inbox:[],summary:{},missions:[]};
  if (op==="automations") {
    if (p.op==="create") created.push(p.args.params.onlineVerify);
    return {ok:true,items:[rule],recentRuns:[run],run,markdown:"仅对已读取的文稿完成核验。",
      templates:[{id:rule.template,title:"手稿引文与学术表达巡检"}],automation:{...rule,...p.args}};
  }
  if (p.args?.action==="evolve-hypothesis") decisions.push(p.args);
  if (p.op==="r14-context-rail") return {ok:true,memory:{fabric:{approved:[hypothesis]}}};
  return {ok:true,items:[]};
}

const pick=s=>document.querySelector(s);
const field=name=>pick('[aria-label="'+name+'"]');
const button=name=>[...document.querySelectorAll("button")].find(el=>el.textContent.trim()===name);
async function until(predicate) {
  const start=performance.now();
  while (!predicate()) {
    if (performance.now()-start>4500)
      throw Error(scenario+": "+predicate+" "+document.body.innerText.slice(-420));
    await new Promise(done=>setTimeout(done,30));
  }
  return predicate();
}
function type(label,value) {
  const input=field(label);
  input.value=value;
  input.dispatchEvent(new InputEvent("input",{bubbles:true}));
}
async function click(text) {
  const node=await until(()=>button(text));
  if (node.disabled) throw Error(text+" disabled");
  node.click();
}

async function patrol() {
  pick("[data-sidebar-mission-control]").click();
  const toggle=await until(()=>field("允许在线核验引文"));
  if (toggle.checked) throw Error("Consent must default to local");
  await click("添加定时规则");
  await until(()=>created.length===1 && !toggle.disabled);
  toggle.click();
  await until(()=>toggle.checked);
  await click("添加定时规则");
  await until(()=>created.length===2 && !toggle.checked);
  if (created[0]!==false || created[1]!==true) throw Error("Incorrect consent");
  await click("查看报告");
  return until(()=>pick("[data-automation-receipt-drawer]")?.textContent.includes("实验 25.tex") &&
    pick("[data-automation-receipt-drawer]"));
}
async function memory() {
  field("展开右栏")?.click();
  await click("记忆");
  const promote=()=>pick('[data-hypothesis-outcome="supported"]');
  await until(promote);
  type("假设核验结论 mem_X","合成实验的观测记录");
  await new Promise(resolve=>requestAnimationFrame(resolve));
  if (!promote().disabled) throw Error("Allowed promotion without evidence");
  type("实验结果来源 mem_X","trial.txt:L3");
  await until(()=>!promote().disabled);
  return pick("[data-hypothesis-evolution]");
}
async function compute() {
  pick('[data-workspace-nav="/hosts"]').click();
  await click("认证测试");
  await click("测试连通");
  await click("进入终端");
  await until(()=>field("终端输出回显区")?.textContent.includes("离线测试终端 · lab"));
  await click("同步工程");
  await until(()=>field("预期输出"));
  type("预期输出","结果 1.json");
  await new Promise(resolve=>requestAnimationFrame(resolve));
  await click("提交计算");
  const report=await until(()=>field("输出核验"));
  if (!field("终端输出回显区")?.textContent.includes("离线测试终端 · lab"))
    throw Error("Terminal switched during remote execution");
  if (commands.length!==1 || commands[0].expectedOutputs?.[0]?.check!=="json" ||
      !report.textContent.includes("缺失") || document.body.innerText.includes("计算完成"))
    throw Error("Invalid completion message "+report.textContent);
  return report;
}

async function check() {
  createRoot(pick("#fixture")).render(n().createElement(OpenWorkbenchApp,{customRequest:request}));
  await until(()=>pick('[data-task-pill="c"][data-active="true"]'));
  const el=await ({patrol,memory,remote:compute})[scenario]();
  el.scrollIntoView({block:"center"});
  await document.fonts.ready;
  await new Promise(resolve=>requestAnimationFrame(resolve));
  const rect=el.getBoundingClientRect();
  const rail=field("科研工程与工作空间导航");
  if (/终端列表无效|模型列表读取失败|终端创建失败|终端连接失败/.test(document.body.innerText))
    throw Error("Incomplete workspace fixture");
  if (getComputedStyle(rail).backgroundColor!=="rgb(33, 33, 33)" || rail.offsetWidth!==252 ||
      rect.width<100 || rect.left<0 || rect.right>innerWidth+1 || rect.top>=innerHeight || rect.bottom<=0 ||
      el.scrollWidth>el.clientWidth+1) throw Error(scenario+" layout "+JSON.stringify(rect));
  return [innerWidth,innerHeight,devicePixelRatio,scenario,rail.offsetWidth];
}
window.runInteractions=async ()=>{
  try {
    if (scenario==="memory") {
      pick('[data-hypothesis-outcome="supported"]').click();
      await until(()=>decisions.length);
      const payload=decisions[0];
      if (payload.expectedRevision!==3 || payload.provenance?.file_line!=="trial.txt:L3")
        throw Error("Wrong version or evidence");
    }
    window.checked=true;
  } catch (err) {window.failure=String(err);}
};
check().then(value=>window.result=value).catch(err=>window.failure=String(err));
