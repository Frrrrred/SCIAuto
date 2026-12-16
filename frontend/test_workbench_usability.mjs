import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
import { createWorkbenchStore } from "./open_shell/store/workbench-store.js";

const [{ProcessMonitorModal}, {CommandPaletteModal}, {OpenWorkbenchApp}] = await loadShell(
  "../ui/process-monitor.js", "components/command-palette.js", "open-workbench.js");
const findButton = (box, label) => box.all().find(n => n.tagName === "BUTTON" && n.textContent.trim() === label);
async function click(node) {
  assert.ok(node, "expected an operable control");
  node.fire("click");
  await tick();
}
const poolKeys = ["turnsAndDags","subagentSwimlanes","jupyterKernels","terminals","remoteVnc","mcpPools"];
const empty = () => Object.fromEntries(poolKeys.map(key => [key,[]]));
const task = {id:"t1", project:"p1", chat:"c1", label:"样本分析", canStop:true, status:"running"};

async function monitor(t, snapshot, options = {}) {
  const {root, box, find} = mount(t);
  const actions = [], stops = [], summaries = [];
  let count = 0;
  const request = async (_, {op,args}) => {
    if (op === "r16-doctor") return {checks:[{id:"python",label:"Python",status:"ok"}]};
    if (args.action === "stop") {
      stops.push(args);
      return options.stop ? options.stop() : {ok:true,requested:args.itemId,pool:args.pool};
    }
    return snapshot(++count);
  };
  const render = (props = {}) => root.render(h(ProcessMonitorModal, {
    project:{id:"p1"}, open:true, writable:true, request, onClose:()=>actions.push("close"),
    onOpenSession:(pid,cid)=>actions.push([pid,cid]), onOpenSurface:path=>actions.push(path),
    onSummaryChange:s=>summaries.push(s), ...props,
  }));
  render();
  await tick(); await tick();
  return {box, find, actions, stops, summaries, render, button:label=>findButton(box,label)};
}

test("monitor folds idle categories into one row and links each to its own workspace",async t=>{
  const v = await monitor(t,()=>({pools:empty(),totalActive:0}));
  assert.match(v.box.textContent,/活跃 0/);
  assert.ok(v.button("查看全部分类"));
  assert.equal(v.find("data-monitor-pool","terminals"),undefined);
  await click(v.button("查看全部分类"));
  for(const key of poolKeys) assert.equal(v.find("data-monitor-pool",key).tagName,"BUTTON");
  assert.equal(v.box.all().filter(el=>el.attrs["data-monitor-pool"]).length,poolKeys.length);
  await click(v.find("data-monitor-pool","mcpPools"));
  assert.deepEqual(v.actions,["close","/settings/connectors"]);
  assert.equal(v.stops.length,0);
});

test("partial snapshots and authorization are never represented as idle or running",async t=>{
  const pools = {...empty(),mcpPools:[{...task,status:"authorized",canStop:false}]};
  const v=await monitor(t,()=>({ok:false,pools,totalActive:null,poolStates:{remoteVnc:{state:"offline",issues:[{reason:"桌面状态待刷新"}]}}}));
  assert.doesNotMatch(v.box.textContent,/活跃 0|1 活跃/);
  assert.match(v.box.textContent,/部分状态待确认/);
  assert.match(v.find("data-monitor-pool","mcpPools").textContent,/已授权/);
  assert.match(v.box.textContent,/桌面状态待刷新/);
  assert.match(v.box.textContent,/待刷新/);
  assert.match(v.box.textContent,/已授权/);
  assert.equal(v.summaries.at(-1).totalActive,null);
  await click(v.button("查看对话"));
  assert.deepEqual(v.actions,["close",["p1","c1"]]);
});

test("stopping is explicit, scoped and cancellable and stale rows are not stoppable",async t=>{
  const v=await monitor(t,i=>{
    if(i===2) throw Error("状态暂不可用");
    return {pools:{...empty(),turnsAndDags:[task]},totalActive:1};
  });
  await click(v.find("aria-label","停止 样本分析"));
  assert.match(v.find("data-monitor-pool","turnsAndDags").textContent,/1 活跃/);
  assert.equal(v.stops.length,0);
  await click(v.button("取消"));
  assert.equal(v.stops.length,0);
  await click(v.find("aria-label","停止 样本分析"));
  await click(v.button("确认停止"));
  assert.deepEqual(v.stops,[{action:"stop",itemId:"t1",project:"p1",chat:"c1",jobId:"",pool:"turnsAndDags"}]);
  assert.match(v.box.textContent,/状态暂不可用/);
  assert.match(v.box.textContent,/已请求停止 样本分析/);
  assert.ok(!v.find("aria-label","停止 样本分析") || v.find("aria-label","停止 样本分析").attrs.disabled !== undefined);
  await click(v.button("重试"));
  assert.doesNotMatch(v.box.textContent,/状态暂不可用/);
  v.render({writable:false});
  await tick();
  assert.equal(v.find("aria-label","停止 样本分析"),undefined);
});

test("an explicit refusal to stop stays visible without a success notice",async t=>{
  const v=await monitor(t,()=>({pools:{...empty(),turnsAndDags:[task]},totalActive:1}),
    {stop:()=>({ok:false,error:"任务已结束"})});
  await click(v.find("aria-label","停止 样本分析"));
  await click(v.button("确认停止"));
  assert.match(v.box.textContent,/任务已结束/);
  assert.doesNotMatch(v.box.textContent,/已请求停止/);
});

test("a kernel outside the current project offers an explicit switch, not an unrelated notebook",async t=>{
  const kernel={id:"k",project:"p2",label:"Notebook 内核",status:"busy"};
  const v=await monitor(t,()=>({pools:{...empty(),jupyterKernels:[kernel]},totalActive:1}));
  v.render({projects:[{id:"p2",title:"对照组"}]});
  await tick();
  assert.match(v.box.textContent,/对照组/);
  assert.notEqual(v.find("data-monitor-pool","jupyterKernels").tagName,"BUTTON");
  await click(v.button("切换到项目"));
  assert.deepEqual(v.actions,["close",["p2",""]]);
});

test("a mismatched stop receipt is not accepted as confirmation",async t=>{
  const v=await monitor(t,()=>({pools:{...empty(),turnsAndDags:[task]},totalActive:1}),
    {stop:()=>({ok:true,requested:"other",pool:"turnsAndDags"})});
  await click(v.find("aria-label","停止 样本分析"));
  await click(v.button("确认停止"));
  assert.match(v.box.textContent,/未能确认停止请求/);
});

test("a receipt for another category or no receipt cannot confirm a stop",async t=>{
  const responses=[{ok:true,requested:task.id,pool:"terminals"},undefined];
  const v=await monitor(t,()=>({pools:{...empty(),turnsAndDags:[task]},totalActive:1}),{stop:()=>responses.shift()});
  for(let i=0;i<2;i++){
    await click(v.find("aria-label","停止 样本分析"));
    await click(v.button("确认停止"));
    assert.match(v.box.textContent,/未能确认停止请求/);
  }
});

test("when some attachment receipts are missing, keep successful files and name the failed ones",async t=>{
  const {root,box,find}=mount(t);
  const snapshot={activeProject:{id:"p",chats:[]},catalog:{version:"1",items:[]}};
  root.render(h(OpenWorkbenchApp,{initialSnapshot:snapshot,customRequest:async (op,{name})=>
    op==="stage-attachment" && name==="valid.csv" ? {attachment:{id:"1"}} : {}}));
  const files=["valid.csv","incomplete.txt","missing.doc"].map(name=>({name,arrayBuffer:async()=>new ArrayBuffer(1)}));
  find("data-tour-anchor","composer").fire("drop",{dataTransfer:{files}});
  await tick();
  assert.match(box.textContent,/valid\.csv/);
  assert.match(box.textContent,/incomplete\.txt.*missing\.doc/);
});

test("official paper and image turns wait for all attachment receipts, even on an immediate Enter",async t=>{
  const {root,box,find}=mount(t);
  const model="ccs-via-official--gpt-synthetic";
  const initialSnapshot={activeProject:{id:"p",chats:[{id:"c"}]},
    session:{id:"c",model,messages:[]},catalog:{version:"v",items:[{id:model}]}};
  const pending=new Map(["paper.pdf","figure.png"].map(name=>[name,Promise.withResolvers()]));
  const sent=[];
  root.render(h(OpenWorkbenchApp,{initialSnapshot,customRequest:async (op,args)=>{
    if(op==="stage-attachment")return pending.get(args.name).promise;
    if(op==="send-turn")sent.push(args);
    return {status:"done"};
  }}));
  const text=()=>find("aria-label","研究指令输入框");
  text().value="图与论文是否一致？";
  text().fire("input");
  await tick();
  for(const name of pending.keys())
    find("data-tour-anchor","composer").fire("drop",{dataTransfer:{files:[{name,arrayBuffer:async()=>new ArrayBuffer(1)}]}});
  text().fire("keydown",{key:"Enter"});
  await tick();
  assert.equal(sent.length,0);
  assert.match(box.textContent,/正在准备附件/);
  assert.doesNotMatch(box.textContent,/当前模型不可用/);
  pending.get("figure.png").resolve({attachment:{stagedReceipt:"figure"}});
  await tick();
  assert.ok("disabled" in find("data-composer-send","true").attrs);
  text().fire("keydown",{key:"Enter"});
  await tick();
  assert.equal(sent.length,0);
  pending.get("paper.pdf").resolve({attachment:{stagedReceipt:"paper"}});
  await tick();
  assert.doesNotMatch(box.textContent,/正在准备附件/);
  assert.equal(text().value,"图与论文是否一致？");
  text().fire("keydown",{key:"Enter"});
  await tick();
  assert.equal(sent.length,1);
  assert.equal(sent[0].model,model);
  assert.deepEqual(sent[0].files.map(ref=>ref.stagedReceipt).sort(),["figure","paper"]);
});

test("pasting a screenshot stages only image files and preserves native mixed-text paste",async t=>{
  const {root,box,find}=mount(t),calls=[];
  const initialSnapshot={activeProject:{id:"p",chats:[]},catalog:{version:"1",items:[]}};
  root.render(h(OpenWorkbenchApp,{initialSnapshot,customRequest:async (op,args)=>{
    if (op==="stage-attachment")calls.push(args.name);
    return {attachment:{stagedReceipt:"figure"}};
  }}));
  const files=[{name:"figure.png",type:"image/png"},{name:"other.txt",type:"text/plain"}]
    .map(f=>({...f,arrayBuffer:async()=>new ArrayBuffer(1)}));
  const editor=find("aria-label","研究指令输入框");
  const forbid=()=>assert.fail("native text paste belongs to the editor");
  editor.fire("paste",{clipboardData:{files,getData:forbid},preventDefault:forbid});
  editor.fire("paste",{clipboardData:{files:[],getData:forbid},preventDefault:forbid});
  await tick();
  assert.deepEqual(calls,["figure.png"]);
  assert.match(box.textContent,/figure\.png/);
});

test("a late paper receipt stays with its original draft across a chat change",async t=>{
  const {root,box,find}=mount(t);
  const wait=Promise.withResolvers();
  const request=async op=>op==="stage-attachment"?wait.promise:{};
  async function open(id) {
    const initialSnapshot={activeProject:{id:"p",chats:[{id:"one"},{id:"two"}]},session:{id,messages:[]}};
    root.render(h(OpenWorkbenchApp,{initialSnapshot,customRequest:request}));
    await tick();
  }
  await open("one");
  find("data-tour-anchor","composer").fire("drop",{dataTransfer:{files:[{name:"paper.pdf",arrayBuffer:async()=>new ArrayBuffer(1)}]}});
  await tick();
  assert.match(box.textContent,/正在准备附件/);
  await open("two");
  assert.doesNotMatch(box.textContent,/正在准备附件/);
  wait.resolve({attachment:{stagedReceipt:"paper"}});
  await tick();
  assert.doesNotMatch(box.textContent,/paper\.pdf/);
  await open("one");
  assert.ok(find("aria-label","移除附件 paper.pdf"));
});

test("global search takes a concrete need to the right setting or inspector",async t=>{
  const {root,find}=mount(t), actions=[];
  root.render(h(CommandPaletteModal,{open:true,onSelectSurface:p=>actions.push(p),onRunQuickAction:a=>actions.push(a)}));
  const input=find("role","combobox");
  for (const [q,path] of [["SSH","/hosts/ssh"],["跳板机","/hosts/ssh"],["批量导入","/settings/imports"]]) {
    input.value=q;input.fire("input");await tick();
    input.fire("keydown",{key:"Enter"});
    assert.equal(actions.at(-1),path,q);
  }
  for (const [q,expected] of [["MCP","/settings/connectors"],["API Key","/settings/models"],["环境诊断","/settings/environment"],["Docker","/settings/environment"],["/doctor","/settings/environment"],["运行状态","doctor"],["CC Switch","/settings/models"],["ccswitch","/settings/models"],["项目文件","files"],["研究记忆","memory"],["规则","/settings/rules"]]){
    input.value=q;
    input.fire("input");
    await tick();
    input.fire("keydown",{key:"Enter"});
    assert.equal(actions.at(-1),expected,q);
  }
});

function app(t, overrides={}) {
  const v=mount(t), calls=[];
  const x={activeProject:{id:"p",role:"owner",title:"材料",chats:[{id:"c",title:"文献对照"}]},
    session:{id:"c",messages:[]},catalog:{version:"v",items:[]},...overrides};
  v.root.render(h(OpenWorkbenchApp,{initialSnapshot:x,customRequest:async (op,args)=>{
    calls.push([op,args]); return {items:[]};
  }}));
  return {...v,calls,button:label=>findButton(v.box,label)};
}

test("an unavailable model offers setup without sending, and returning restores the draft",async t=>{
  const v=app(t);
  const text=()=>v.find("aria-label","研究指令输入框");
  text().value="保留这段草稿";
  text().fire("input");
  await tick();
  assert.match(v.box.textContent,/没有可用模型/);
  await click(v.button("配置模型"));
  assert.ok(v.find("data-workspace-surface","/settings"));
  assert.ok(v.find("data-model-provider-manager","true"));
  await click(v.button("对话"));
  assert.equal(text().value,"保留这段草稿");
  assert.ok(!v.calls.some(([op])=>op==="send-turn"));
});

test("choosing a model waits for the selected model receipt, keeps the old choice on refusal and never sends mid-switch",async t=>{
  const {root,box,find}=mount(t);
  const first=Promise.withResolvers();
  let changes=0;
  const models=[{id:"old",name:"原模型"},{id:"new",name:"新模型"}];
  const initialSnapshot={activeProject:{id:"p",chats:[{id:"c"}]},
    session:{id:"c",model:"old",messages:[{role:"user",text:"比较"}]},
    catalog:{version:"v",items:models}};
  root.render(h(OpenWorkbenchApp,{initialSnapshot, customRequest:async op=>{
    if(op==="choose") return ++changes===1 ? first.promise : {model:"new",options:{}};
    if(op==="send-turn") assert.fail("must not send");
    return {};
  }}));
  const input=find("aria-label","研究指令输入框");
  input.value="请比较这两种情况";
  input.fire("input");
  await tick();
  const choose=async()=>{
    await click(find("data-composer-model-trigger","true"));
    await click(find("data-model-choice","new"));
  };
  await choose();
  assert.doesNotMatch(box.textContent,/已切换模型/);
  assert.ok("disabled" in find("data-composer-send","true").attrs);
  first.resolve({model:"old"});
  await tick();
  assert.match(box.textContent,/未确认切换/);
  assert.doesNotMatch(box.textContent,/已切换模型/);
  await click(find("data-model-choice","new"));
  assert.ok(!find("data-model-choice","new"));
  assert.match(box.textContent,/已切换模型/);
  assert.doesNotMatch(box.textContent,/未确认切换/);
  assert.equal(input.value,"请比较这两种情况");
});

test("compact navigation responds to screen changes and Escape and still supports restoring the desktop layout", async t=>{
  const previous=globalThis.window;
  const media=new EventTarget();
  const win=new EventTarget();
  media.matches=true;
  win.matchMedia=()=>media;
  win.location={pathname:"/",search:""};
  globalThis.window=win;
  t.after(()=>{if(previous===undefined)delete globalThis.window;else globalThis.window=previous;});
  const v=app(t);
  await tick();
  await click(v.find("aria-label","展开左栏"));
  assert.ok(v.find("aria-label","收起导航"));
  win.dispatchEvent(Object.assign(new Event("keydown"),{key:"Escape"}));
  await tick();
  assert.ok(v.find("aria-label","展开左栏"));
  media.matches=false;
  media.dispatchEvent(new Event("change"));
  await tick();
  assert.ok(v.find("aria-label","折叠左栏"));
});

test("the session connector shortcut lands on the connector tab",async t=>{
  const v=app(t);
  await click(v.find("data-composer-session-options-trigger","true"));
  await click(v.button("科研连接器 / MCP"));
  const selected=v.box.all().filter(n=>n.attrs["aria-selected"]==="true");
  assert.ok(selected.some(n=>n.textContent.startsWith("连接器")));
});

test("clearing a sidebar filter restores hidden conversations without creating new ones",async t=>{
  const v=app(t);
  await click(v.find("aria-label","筛选当前项目任务"));
  const input=v.find("aria-label","搜索研究会话");
  input.value="xyz";
  input.fire("input");
  await tick();
  await click(v.find("aria-label","仅看运行或待办任务"));
  assert.match(v.box.textContent,/没有符合条件的对话/);
  await click(v.button("清除筛选"));
  assert.match(v.box.textContent,/文献对照/);
  assert.equal(v.button("清除筛选"),undefined);
  assert.ok(!v.calls.some(([op])=>op==="new-chat"));
});

test("compact windows show one drawer at a time and restore the desktop split after resize",()=>{
  const s=createWorkbenchStore({});
  const panels=()=>[s.getSnapshot().leftCollapsed,s.getSnapshot().rightCollapsed];
  s.patch({rightCollapsed:false});
  s.patch({compact:true});
  assert.deepEqual(panels(),[true,true]);
  s.patch({leftCollapsed:false});
  assert.deepEqual(panels(),[false,true]);
  s.patch({rightCollapsed:false,rightTab:"files"});
  assert.deepEqual(panels(),[true,false]);
  s.patch({routeState:{surface:"/agents"}});
  assert.deepEqual(panels(),[true,true]);
  s.patch({leftCollapsed:false});
  s.patch({cmdPaletteOpen:true});
  assert.deepEqual(panels(),[true,true]);
  s.patch({compact:false});
  assert.deepEqual(panels(),[false,false]);
});

test("opening a new chat from another workspace is single-flight, preserves work on failure and can retry",async t=>{
  const {root,box,find}=mount(t);
  let calls=0;
  const pending=Promise.withResolvers();
  root.render(h(OpenWorkbenchApp,{initialSnapshot:{activeProject:{id:"p",chats:[]}},customRequest:async op=>{
    if(op==="new-chat") return ++calls===1 ? pending.promise : {project:"p",id:"created"};
    return {items:[]};
  }}));
  await click(findButton(box,"技能"));
  const create=()=>find("aria-label","新建研究会话");
  create().fire("click"); create().fire("click");
  assert.equal(calls,1);
  pending.reject(Error("保存被拒绝"));
  await tick();
  assert.ok(find("data-workspace-surface","/skills"));
  assert.match(box.textContent,/保存被拒绝/);
  await click(create());
  assert.equal(calls,2);
  assert.ok(find("data-workspace-surface","/"));
});
