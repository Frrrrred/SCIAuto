import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ImagesAndVectorsWorkspace:Images},{ConnectorsAndRemoteComputePanel:Connections}] =
  await loadShell("workspaces/images-workspace.js","workspaces/settings-suite.js");

const button = (box,label) => box.all().find(el=>el.tagName==="BUTTON" && el.textContent===label);

const [{OpenWorkbenchApp},{parseRoute},{CapabilitiesAndSettingsWorkspace:Settings}] =
  await loadShell("open-workbench.js","router/spa-router.js","workspaces/settings-workspace.js");
async function workbench(t,path) {
  const v=mount(t), calls=[];
  const initialSnapshot={activeProject:{id:"p",role:"owner",chats:[{id:"c"}]},
    session:{id:"c",messages:[]},catalog:{version:"1",items:[]}};
  v.root.render(h(OpenWorkbenchApp,{initialSnapshot,customRequest:async (op,args)=>{
    calls.push(op);return {items:[],canWrite:true,content:"",version:"1"};
  }}));
  await tick();await tick();
  async function click(label) {
    const control=button(v.box,label);
    assert.ok(control,label);control.fire("click");await tick();await tick();
  }
  await click(({"/skills":"技能","/agents":"智能体","/settings/connectors":"设置"})[path]);
  if (path==="/settings/connectors") await click("连接器");
  return {...v,calls,click};
}

test("skills open the shared import form directly, without loading a second manager or SSH",async t=>{
  const v=await workbench(t,"/skills");
  await v.click("导入与管理");
  assert.ok(v.find("data-mcp-topology-card","true"));
  assert.ok(v.find("data-eco-panel","discover"));
  assert.ok(!v.find("aria-label","粘贴 mcpServers JSON 配置"));
  assert.equal(v.calls.filter(name=>name==="connectors").length,1);
  assert.equal(v.calls.filter(name=>name==="ecosystem").length,1);
  assert.ok(!v.calls.includes("ssh-hosts"));
});
test("manual and discovery links share one inventory and keep drafts across deep links",async t=>{
  const {root,find,box}=mount(t),calls=[];
  const request=async (op,args)=>{
    calls.push([op,args.op]);
    return {items:[],canWrite:true,imported:["sample"]};
  };
  const draw=async initialSection=>{
    root.render(h(Settings,{initialSection,request,project:{id:"p"},writable:true,onNavigateSurface:()=>{}}));
    await tick();await tick();
  };
  const draft=()=>find("aria-label","粘贴 mcpServers JSON 配置");
  const count=name=>calls.filter(([op])=>op===name).length;
  await draw("imports");
  assert.ok(draft());
  assert.equal(count("connectors"),1);
  assert.doesNotMatch(box.textContent,/跨端扩展中心|复合插件整包导入与启停/);
  draft().fire("input",{target:{value:"sample"}});await tick();
  await draw("discover");
  assert.ok(find("data-eco-panel","discover"));
  assert.ok(!draft());
  await draw("imports");
  assert.equal(draft().value,"sample");
  assert.equal(count("ecosystem"),1);
  find("data-eco-action","import-mcp-json").fire("click");await tick();await tick();
  assert.equal(draft().value,"");
  assert.equal(count("connectors"),2);
  assert.equal(count("ecosystem"),3);
  find("data-eco-action","refresh").fire("click");await tick();await tick();
  assert.equal(count("connectors"),3);
  assert.equal(count("ecosystem"),4);
});
test("agents manage the same rules as settings with no duplicate editor",async t=>{
  const v=await workbench(t,"/agents");
  assert.ok(!v.find("aria-label","三层科研指令编辑框"));
  await v.click("管理规则");
  assert.ok(v.find("aria-label","三层科研指令编辑框"));
});
test("SSH management opens the host workspace without an extra registration form",async t=>{
  const v=await workbench(t,"/settings/connectors");
  assert.ok(!v.calls.includes("ssh-hosts"));
  await v.click("管理 SSH 主机");
  assert.ok(v.find("data-ssh-profiles","true"));
  assert.equal(v.calls.filter(name=>name==="ssh-hosts").length,1);
  assert.ok(!v.calls.some(name=>name.startsWith("terminal-")),"opening SSH management should not start a terminal");
  await v.click("打开终端");
  assert.equal(v.calls.filter(name=>name==="terminal-workspace").length,1);
  assert.ok(!v.find("data-mcp-topology-card","true"));
  assert.deepEqual(parseRoute("/hosts/ssh"),{surface:"/hosts",subSection:"ssh",projectId:"",chatId:""});
});

test("an empty gallery opens project files and can refresh after a file is added",async t=>{
  const {box,root}=mount(t);
  const calls=[];
  let opened=0;
  const request=async op=>{
    calls.push(op);
    if (op==="image-gallery" && opened) return {items:[{id:"plot"}]};
    if (op==="image-data") return {png:btoa("plot")};
    return {items:[]};
  };
  root.render(h(Images,{project:{id:"p"},request,onOpenProjectFiles:()=>opened++}));
  await tick();
  const before=calls.length;
  assert.ok(button(box,"打开项目文件"));
  button(box,"打开项目文件").fire("click");
  await tick();
  assert.equal(opened,1);
  assert.equal(calls.length,before);
  button(box,"刷新图库").fire("click");
  await tick();
  assert.match(box.textContent,/当前检视图件：plot/);
  assert.ok(!button(box,"打开项目文件"));
});

test("read-only gallery offers viewing without upload instructions or a dead shortcut",async t=>{
  const {box,root}=mount(t);
  let opened=0;
  const props={project:{id:"p"},writable:false,request:async()=>({items:[]})};
  root.render(h(Images,{...props,onOpenProjectFiles:()=>opened++}));
  await tick();
  assert.ok(button(box,"查看项目文件"));
  assert.doesNotMatch(box.textContent,/将图片放入/);
  button(box,"查看项目文件").fire("click");
  assert.equal(opened,1);
  root.render(h(Images,props));
  await tick();
  assert.ok(!button(box,"查看项目文件"));
  assert.ok(button(box,"刷新图库"));
});

test("connection imports load on first expansion and keep drafts only in the current project",async t=>{
  const {root,box,find}=mount(t);
  const calls=[];
  const request=async (op,args)=>{calls.push([op,args]);return {items:[]};};
  const render=async id=>{
    root.render(h(Connections,{project:{id},request}));
    await tick();
  };
  const toggle=async open=>{
    const panel=box.all().find(el=>el.tagName==="DETAILS" && el.textContent.startsWith("批量导入与导出"));
    panel.open=open;
    panel.fire("toggle",{currentTarget:panel});
    await tick();
  };
  const draft=()=>find("aria-label","粘贴 mcpServers JSON 配置");
  const discoveries=()=>calls.filter(([op])=>op==="ecosystem").map(([,args])=>[args.project,args.op]);
  await render("p");
  assert.deepEqual(calls.map(([op])=>op),["ssh-hosts"]);
  assert.ok(!draft());
  await toggle(true);
  assert.deepEqual(discoveries(),[["p","discover"]]);
  assert.equal(calls.filter(([op])=>op==="connectors").length,1);
  draft().fire("input",{target:{value:"draft"}});
  await tick();
  await toggle(false);
  await toggle(true);
  assert.equal(draft().value,"draft");
  assert.equal(discoveries().length,1);
  await render("q");
  assert.ok(!draft());
  assert.equal(discoveries().length,1);
  await toggle(true);
  assert.deepEqual(discoveries(),[["p","discover"],["q","discover"]]);
  assert.deepEqual(calls.filter(([op])=>op==="connectors").map(([,arg])=>arg.project),["p","q"]);
  assert.equal(draft().value,"");
});
