import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{LabWorkflowWorkspace:Lab},{ManuscriptAndLiteratureWorkspace:Manuscript},{ImagesAndVectorsWorkspace:Images}]=
  await loadShell("workspaces/lab-workspace.js","workspaces/manuscript-workspace.js","workspaces/images-workspace.js");

async function screen(t,Component,routes={}) {
  const {root,box,find}=mount(t),calls=[];
  const request=async (op,payload)=>{
    calls.push([op,payload]);
    return routes[op]?.(payload) ?? {items:[]};
  };
  async function draw(extra={}) {
    root.render(h(Component,{project:{id:"p"},session:{id:"c"},request,writable:true,...extra}));
    await tick();
  }
  const label=name=>find("aria-label",name);
  const button=text=>box.all().find(n=>n.tagName==="BUTTON" && n.textContent===text);
  const fire=async(el,type="click",args={})=>{assert.ok(el,type);el.fire(type,args);await tick();};
  const type=async(name,value)=>{const el=label(name);assert.ok(el,name);el.value=value;await fire(el,"input");};
  await draw();
  return {box,draw,find,label,button,fire,type,calls:op=>calls.filter(([name])=>name===op).map(([,v])=>v)};
}

test("compiler preserves the two draft engines and unsaved bibliography across tabs, only within one conversation",async t=>{
  const v=await screen(t,Manuscript,{"research-desk":({kind})=>({rev:2,source:kind,bibtex:{rev:1,source:""}})});
  assert.equal(v.calls("research-desk").length,0);
  const tab=id=>v.fire(v.find("data-manuscript-subtab",id));
  const src="学术文稿排版源码";
  await tab("compile");
  await v.type(src,"private typst");
  await v.fire(v.button("LaTeX (.tex)"));
  await v.type(src,"private latex");
  await v.type("编辑工程 BibTeX 源码","private bib");
  await tab("gate");await tab("compile");
  assert.equal(v.label(src).value,"private latex");
  assert.equal(v.label("编辑工程 BibTeX 源码").value,"private bib");
  await v.fire(v.button("Typst (.typ)"));
  assert.equal(v.label(src).value,"private typst");
  assert.equal(v.calls("research-desk").length,2);
  assert.equal(v.calls("save-draft").length,0);
  await v.draw({session:{id:"other"}});
  await tab("compile");
  assert.equal(v.label(src).value,"typ");
});

test("shelf memo survives a trip to verification without reloading the library",async t=>{
  const v=await screen(t,Manuscript,{"paper-state":()=>({works:[]}),"reading-history":()=>({memos:[]})});
  const tab=id=>v.fire(v.find("data-manuscript-subtab",id));
  await tab("shelf");
  await v.fire(v.label("新增精读锚点笔记"));
  await v.type("方法学摘录或批判笔记","new note");
  await tab("gate");await tab("shelf");
  assert.equal(v.label("方法学摘录或批判笔记")?.value,"new note");
  assert.equal(v.calls("paper-state").length,1);
  assert.equal(v.calls("reading-memo").length,0);
});

test("notebook drafts survive trips to the workflow graph and recheck their original cells on return",async t=>{
  let source="original";
  const v=await screen(t,Lab,{notebook:()=>({revision:source==="original"?2:3,cells:[{id:"one",source}]})});
  const tab=id=>v.fire(v.find("data-lab-subtab",id));
  const code="Notebook 单元 1 代码";
  await tab("notebook");
  await v.type(code,"private draft");
  await tab("dag");
  source="remote";
  await tab("notebook");
  assert.equal(v.label(code).value,"private draft");
  assert.ok(v.label("全部运行").disabled);
  assert.ok(v.button("使用最新内容"));
  await v.draw({session:{id:"another"}});
  assert.equal(v.label(code).value,"remote");
  assert.ok(!v.label("全部运行").disabled);
  await v.type(code,"other draft");
  await v.draw({session:{id:"another"},project:{id:"other"}});
  assert.equal(v.label(code).value,"remote");
  assert.ok(v.calls("notebook").every(r=>r.op==="open"));
});

async function form(t,submit,read=()=>({workflows:[]})) {
  const v=await screen(t,Lab,{"lab-resources":({args})=>args?.action==="workflow-create" ? submit(args) : read(args)});
  await v.fire(v.label("新建工作流"));
  for(const label of ["配置文件","数据路径","预实验输出","正式输出"]) await v.type(label,label+".dat");
  const editors=v.box.all().filter(n=>n.tagName==="TEXTAREA");
  assert.equal(editors.length,2);
  for(const el of editors){el.value="print(1)";await v.fire(el,"input");}
  return v;
}

test("duplicate pilot clicks share one attempt, and a refused launch keeps the form editable",async t=>{
  const p=Promise.withResolvers(),calls=[];
  const v=await form(t,args=>{calls.push(args);return p.promise;});
  const run=v.button("启动预实验");
  run.fire("click");run.fire("click");await tick();
  assert.equal(calls.length,1);
  assert.equal(calls[0].executeNow,true);
  assert.ok(calls[0].nodes[1].requiresHumanApproval);
  assert.ok(v.label("预实验脚本").disabled);
  p.resolve({ok:false,error:"拒绝执行"});
  await tick();
  assert.match(v.box.textContent,/拒绝执行/);
  assert.equal(v.label("预实验脚本").value,"print(1)");
  assert.ok(!v.label("预实验脚本").disabled);
});

test("a lost pilot response retries the same submission until a matching receipt arrives",async t=>{
  const calls=[];
  const v=await form(t,args=>{
    calls.push(args);
    if (calls.length===1) throw Error("connection lost");
    return {ok:true,workflowId:calls.length===2?"another":args.workflowId};
  });
  const run=()=>v.fire(v.button("启动预实验"));
  await run();
  assert.match(v.box.textContent,/connection lost/);
  await run();
  assert.match(calls[0].intent,/^[a-f0-9]{32}$/);
  assert.equal(calls[0].workflowId,"wf_"+calls[0].intent);
  assert.match(v.box.textContent,/未确认/);
  await run();
  assert.deepEqual(calls,[calls[0],calls[0],calls[0]]);
  assert.ok(!v.button("启动预实验"));
  await v.fire(v.label("新建工作流"));
  await run();
  assert.notEqual(calls[3].intent,calls[0].intent);
});

test("changing the pilot script or execution choice starts a separate submission",async t=>{
  const calls=[];
  const v=await form(t,args=>{calls.push(args);throw Error("timeout");});
  await v.fire(v.button("启动预实验"));
  await v.type("预实验脚本","print(2)");
  await v.fire(v.button("启动预实验"));
  await v.fire(v.box.all().find(n=>n.tagName==="FORM"),"submit");
  assert.equal(new Set(calls.map(a=>a.intent)).size,3);
  assert.deepEqual(calls.map(a=>a.executeNow),[true,true,false]);
});

test("a keyboard submission creates the workflow without running the pilot, receipt required",async t=>{
  const calls=[];
  const v=await form(t,args=>{calls.push(args);return calls.length===1?{}:{ok:true,workflowId:args.workflowId};});
  const submit=()=>v.fire(v.box.all().find(n=>n.tagName==="FORM"),"submit");
  assert.ok(v.button("仅创建"));
  await submit();
  assert.equal(calls[0].executeNow,false);
  assert.match(v.box.textContent,/未确认/);
  await submit();
  assert.ok(v.label("新建工作流"));
  assert.equal(calls.length,2);
  assert.equal(calls[0].intent,calls[1].intent);
});

test("workflow drafts cannot be submitted after losing the active project or connection",async t=>{
  const calls=[];
  const v=await form(t,args=>{calls.push(args);return {ok:true,workflowId:"wrong"};});
  for(const patch of [{project:null},{request:null},{writable:false}]) {
    await v.draw(patch);
    const run=v.button("启动预实验");
    const save=v.button("仅创建");
    assert.ok(!run || run.disabled);
    assert.ok(!save || save.disabled);
  }
  assert.equal(calls.length,0);
});

test("gallery keyboard search ignores composition, opens the only match and clears in place",async t=>{
  const v=await screen(t,Images,{"image-gallery":()=>({items:[{id:"one"},{id:"two"}]}),"image-data":()=>({png:btoa("abc")})});
  const search="搜索工程图库";
  await v.type(search,"two");
  const key=(key,isComposing=false)=>v.fire(v.label(search),"keydown",{key,isComposing});
  await key("Enter",true);
  assert.match(v.box.textContent,/当前检视图件：one/);
  await key("Enter");
  assert.match(v.box.textContent,/当前检视图件：two/);
  await key("Escape");
  assert.equal(v.label(search).value,"");
  assert.match(v.box.textContent,/当前检视图件：two/);
  assert.equal(v.calls("image-gallery").length,1);
});

test("read-only workflow panels do not invite state changes",async t=>{
  const v=await screen(t,Lab);
  await v.draw({writable:false,goals:[{id:"a",status:"running"},{id:"b",status:"paused"}]});
  assert.ok(!v.label("新建工作流"));
  assert.ok(!v.label("暂停工作流"));
  assert.ok(!v.label("继续执行工作流"));
});

const workflows=[{id:"A",status:"ready"},{id:"B",status:"failed"}];
const graph=id=>({workflowId:id,nodes:[{id,title:id,status:"ready"}],edges:[]});
const listing=({action,workflowId})=>action==="workflows-list"?{workflows}:graph(workflowId);
async function pick(v,id) {
  const select=v.label("选择实验工作流");
  select.value=id;
  await v.fire(select,"change");
}

async function failedPilot(t,visible=()=>true) {
  let created;
  const v=await form(t,args=>{
    created=args.workflowId;
    return {ok:false,workflowId:created,status:"failed"};
  },({action,workflowId})=>action==="workflows-list"
      ? {workflows:created && visible() ? [...workflows,{id:created,status:"failed"}] : workflows}
      : graph(workflowId));
  await v.fire(v.button("启动预实验"));
  return {...v,created};
}

test("failed pilot was already created, focus its ID and do not offer duplicate submission",async t=>{
  const v=await failedPilot(t);
  assert.match(v.box.textContent,new RegExp("已创建.*"+v.created+".*预实验"));
  assert.ok(!v.button("启动预实验"));
  assert.ok(v.find("data-dag-node",v.created));
});

test("a malformed workflow ID is not a confirmed creation",async t=>{
  const v=await form(t,()=>({ok:true,workflowId:{}}));
  await v.fire(v.button("启动预实验"));
  assert.match(v.box.textContent,/未确认/);
  assert.ok(v.label("预实验脚本"));
});

test("when a saved workflow is still missing, refresh the list without rerunning a new workflow",async t=>{
  let appeared=false;
  const v=await failedPilot(t,()=>appeared);
  assert.ok(!v.button("启动预实验"));
  assert.ok(!v.find("data-dag-node","A"));
  appeared=true;
  await v.fire(v.button("刷新清单"));
  assert.ok(v.find("data-dag-node",v.created));
});

test("workflows list once, select once, and ignore superseded topologies",async t=>{
  const delay=Promise.withResolvers(),reads=[];
  const v=await screen(t,Lab,{"lab-resources":({args})=>{
    reads.push(args.action);
    return args.workflowId==="A"?delay.promise:listing(args);
  }});
  await pick(v,"B");
  delay.resolve(graph("A"));await tick();
  assert.ok(v.find("data-dag-node","B"));
  assert.deepEqual(reads.filter(r=>r==="workflows-list" || r==="workflow-topology"),
    ["workflows-list","workflow-topology","workflow-topology"]);
});

test("node drafts remain scoped when switching and survive an unconfirmed save",async t=>{
  const sent=[];
  const v=await screen(t,Lab,{"lab-resources":({args})=>{
    if (args.action!=="workflow-node")return listing(args);
    if(args.nodeOp==="inspect")return {ok:true,node:{id:"A",title:"original"}};
    sent.push(args.workflowId);return {ok:false};
  }});
  await v.fire(v.label("检视节点 A"));
  await v.fire(v.button("编辑此节点"));
  await v.type("节点标题","edited A");
  await pick(v,"B");
  assert.ok(!v.label("节点标题"));
  assert.ok(!v.button("编辑此节点"));
  await pick(v,"A");
  assert.equal(v.label("节点标题")?.value,"edited A");
  await v.fire(v.box.all().find(n=>n.tagName==="FORM"),"submit");
  assert.deepEqual(sent,["A"]);
  assert.equal(v.label("节点标题")?.value,"edited A");
});

test("late inspection from another workflow cannot replace the current view or editor",async t=>{
  const wait=Promise.withResolvers();
  const v=await screen(t,Lab,{"lab-resources":({args})=>args.action==="workflow-node"?wait.promise:listing(args)});
  await v.fire(v.label("检视节点 A"));
  await pick(v,"B");
  await v.fire(v.button("+ 新增节点"));
  await v.type("节点标题","draft B");
  wait.resolve({ok:true,node:{id:"A",title:"late"},topology:graph("A")});
  await tick();
  assert.ok(v.find("data-dag-node","B"));
  assert.ok(!v.button("编辑此节点"));
  assert.equal(v.label("节点标题").value,"draft B");
});

test("an older save acknowledgement never clears a newer draft",async t=>{
  const wait=Promise.withResolvers();
  const v=await screen(t,Lab,{"lab-resources":({args})=>args.action==="workflow-node"?wait.promise:listing(args)});
  await v.fire(v.button("+ 新增节点"));
  await v.type("节点标题","saved A");
  await v.fire(v.box.all().find(n=>n.tagName==="FORM"),"submit");
  await v.type("节点标题","updated A");
  wait.resolve({ok:true,topology:graph("A")});
  await tick();
  assert.equal(v.label("节点标题")?.value,"updated A");
});
