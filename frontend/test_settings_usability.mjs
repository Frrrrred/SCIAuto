import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{CapabilitiesAndSettingsWorkspace: Settings},{GatewayAndQuotaSettingsPanel: Models}] =
  await loadShell("workspaces/settings-workspace.js","../ui/model-picker.js");

const layer = {version:"one",content:"原始规则"};
const settle = async () => { await tick(); await tick(); };
async function screen(t, handlers={}, View=Settings) {
  const {box,find,root} = mount(t), calls=[], paths=[];
  const api={"agent-file":()=>layer,"project-instructions":()=>layer,"chat-instructions":()=>layer,
    connectors:()=>({items:[],canWrite:true,canProbe:true}), ...handlers};
  const request = async (method,args) => {
    calls.push([method,args]);
    return api[method]?.(args) ?? {items:[]};
  };
  const render = async (patch={}) => {
    root.render(h(View,{project:{id:"p"},session:{id:"c"},request,writable:true,initialSection:"rules",
      onNavigateSurface:path=>paths.push(path),...patch}));
    await settle();
  };
  const button = label=>box.all().find(n=>n.tagName==="BUTTON" && n.textContent===label);
  const click = async target=>{const el=typeof target==="string"?button(target):target;
    assert.ok(el,String(target));el.fire("click");await settle();};
  const field = ()=>find("aria-label","三层科研指令编辑框");
  const input = async (value,el=field())=>{el.fire("input",{target:{value}});await settle();};
  await render();
  return {box,find,api,paths,button,click,field,input,render,log:op=>calls.filter(([m])=>m===op).map(([,a])=>a)};
}

test("settings tabs retain their route and diagnostics open connector management without testing services",async t=>{
  const v=await screen(t);
  await v.click("上下文与诊断");
  assert.deepEqual(v.paths,["/settings/runtime"]);
  await v.click("管理连接器");
  assert.equal(v.paths.at(-1),"/settings/connectors");
  assert.ok(v.find("data-mcp-topology-card","true"));
  const advanced=v.box.all().find(el=>el.tagName==="DETAILS" && el.textContent.startsWith("批量导入与导出"));
  assert.ok(advanced && !advanced.attrs.open);
  assert.ok(v.box.all().indexOf(advanced)>v.box.all().indexOf(v.find("data-mcp-topology-card","true")));
  assert.equal(v.log("probe-connector").length,0);
  await v.click("新增 MCP 连接器");
  assert.ok(v.find("aria-label","连接器启动命令"));
  assert.equal(v.log("ssh-hosts").length,0);
  assert.ok(!v.find("data-ssh-topology-card","true"));
  await v.click("管理 SSH 主机");
  assert.equal(v.paths.at(-1),"/hosts/ssh");
  await v.click("规则");
  assert.equal(v.paths.at(-1),"/settings/rules");
});

test("an unreadable rule never looks blank and writable, retry only reads the failed layer",async t=>{
  const v=await screen(t,{"project-instructions":()=>{throw Error("目录不可读");}});
  assert.match(v.box.textContent,/目录不可读/);
  assert.ok(v.button("保存").disabled);
  await v.click("全局");
  await v.input("主机草稿");
  await v.click("项目");
  v.api["project-instructions"]=()=>layer;
  await v.click("重新读取");
  assert.equal(v.field().value,layer.content);
  assert.equal(v.log("agent-file").length,1);
  await v.click("全局");
  assert.equal(v.field().value,"主机草稿");
});

test("a bad write receipt preserves a rule draft, next successful save clears dirty state",async t=>{
  const v=await screen(t,{"save-project-instructions":()=>({})});
  assert.ok(v.button("保存").disabled);
  await v.input("新规则");
  assert.match(v.box.textContent,/未保存/);
  await v.click("保存");
  assert.ok(v.find("role","alert"));
  assert.equal(v.field().value,"新规则");
  v.api["save-project-instructions"]=()=>({version:"two",content:"新规则"});
  await v.click("保存");
  assert.match(v.box.textContent,/已保存/);
  assert.ok(v.button("保存").disabled);
  assert.deepEqual(v.log("save-project-instructions").at(-1),{version:"one",project:"p",content:"新规则"});
});

test("pending rules cannot overwrite another project and read-only rules are identified",async t=>{
  const pending=Promise.withResolvers();
  const v=await screen(t,{"project-instructions":({project})=>project==="p"?pending.promise:{...layer,canWrite:false}});
  assert.ok(v.button("保存").disabled);
  await v.render({project:{id:"q"}});
  pending.resolve({version:"old",content:"前一个项目"});
  await settle();
  assert.equal(v.field().value,layer.content);
  assert.match(v.box.textContent,/只读/);
  assert.ok(v.button("保存").disabled);
});

test("rule drafts survive visits to other settings sections without writing",async t=>{
  const v=await screen(t);
  await v.input("跨标签草稿");
  await v.click("上下文与诊断");
  await v.click("规则");
  assert.equal(v.field().value,"跨标签草稿");
  assert.equal(v.log("save-project-instructions").length,0);
});

test("connector status links to the matching registration without issuing a probe",async t=>{
  const v=await screen(t,{connectors:()=>({items:[{name:"papers",version:"v1"}],canProbe:true})});
  await v.click("上下文与诊断");
  await v.click(v.find("aria-label","管理连接器 papers"));
  assert.equal(v.paths.at(-1),"/settings/connectors");
  assert.ok(v.find("data-mcp-topology-card","true"));
  assert.equal(v.log("probe-connector").length,0);
});

test("a saved provider can be edited from the row and an unconfirmed removal is cancellable",async t=>{
  const provider = {name:"示例模型",id:"example",baseUrl:"https://example.invalid",models:[]};
  const v=await screen(t,{"model-providers":()=>({customProviders:[provider]})},Models);
  await v.click(v.find("aria-label","编辑模型渠道 示例模型"));
  assert.equal(v.find("data-provider-input","name").value,provider.name);
  await v.click(v.find("data-delete-provider",provider.id));
  assert.equal(v.log("model-providers").length,1);
  await v.click("取消移除");
  assert.equal(v.log("model-providers").length,1);
  assert.ok(v.find("data-saved-provider","example"));
  await v.click("取消编辑");
  await v.click("新增直连渠道");
  assert.notEqual(v.find("data-provider-input","baseUrl").value,provider.baseUrl);
  await v.click(v.find("data-delete-provider",provider.id));
  await v.click("确认移除");
  assert.equal(v.log("model-providers").at(-1).op,"delete");
  assert.ok(v.find("data-provider-banner","error"));
});

test("empty model form can collapse and invalid probe or save does not clear entered data",async t=>{
  const v=await screen(t,{"model-providers":({op})=>op==="status"?{customProviders:[]}:{}},Models);
  const toggle=()=>v.find("data-toggle-fallback-drawer","true");
  const form=()=>v.find("data-fallback-provider-form","true");
  assert.ok(form());
  await v.click(toggle());
  assert.ok(!form());
  await v.click(toggle());
  const key=()=>v.find("data-provider-input","apiKey");
  await v.input("sample-text",key());
  await v.click(v.find("data-provider-action","probe"));
  assert.ok(v.find("data-provider-banner","error"));
  await v.click(v.find("data-provider-action","save"));
  assert.ok(v.find("data-provider-banner","error"));
  assert.equal(key().value,"sample-text");
});

test("gateway failure has a local retry and a successful read clears only that failure",async t=>{
  const v=await screen(t,{"model-providers":()=>{throw Error("服务不可用");}},Models);
  assert.match(v.box.textContent,/服务不可用/);
  assert.doesNotMatch(v.box.textContent,/独立运行/);
  v.api["model-providers"]=()=>({customProviders:[]});
  await v.click("重新读取");
  assert.doesNotMatch(v.box.textContent,/服务不可用/);
  assert.deepEqual(v.log("model-providers").map(a=>a.op),["status","status"]);
});

async function delayedProvider(t) {
  const provider={id:"example",name:"示例",baseUrl:"https://example.invalid",models:[{slug:"sample"}]};
  const pending=Promise.withResolvers();
  const view=await screen(t,{"model-providers":({op})=>op.startsWith("status")
    ? {customProviders:[provider],gateway:{customBaseUrl:"http://127.0.0.1:15721"}} : pending.promise},Models);
  await view.click(view.find("data-edit-provider",provider.id));
  await view.click(view.find("data-toggle-ccswitch-override","true"));
  return {...view, pending, provider, ops:()=>view.log("model-providers").map(row=>row.op)};
}

test("confirming removal blocks same-frame writes and prevents a stale editor from recreating the channel",async t=>{
  const v=await delayedProvider(t);
  await v.click(v.find("data-delete-provider",v.provider.id));
  v.button("确认移除").fire("click");
  v.find("data-provider-action","save").fire("click");
  v.find("data-ccswitch-action","reset").fire("click");
  await settle();
  assert.deepEqual(v.ops(),["status","delete"]);
  assert.ok(v.find("data-provider-action","save").disabled);
  assert.ok(v.find("data-provider-action","probe").disabled);
  assert.ok(v.find("data-provider-input","name").disabled);
  assert.ok(v.find("data-ccswitch-action","save").disabled);
  v.pending.resolve({ok:true,deleted:v.provider.id});
  await settle();
  assert.ok(!v.find("data-provider-input","name"));
  assert.deepEqual(v.ops(),["status","delete","status"]);
});

test("pending saves freeze the submitted values, guard double clicks and release on failure",async t=>{
  const v=await delayedProvider(t);
  const name=()=>v.find("data-provider-input","name");
  await v.input("未写入的草稿",name());
  const save=v.find("data-provider-action","save");
  save.fire("click");
  save.fire("click");
  await settle();
  assert.deepEqual(v.ops(),["status","save"]);
  assert.ok(name().disabled);
  assert.ok(v.find("data-provider-input","apiKey").disabled);
  v.pending.reject(Error("保存中断"));
  await settle();
  assert.ok(!name().disabled);
  assert.equal(name().value,"未写入的草稿");
  assert.match(v.box.textContent,/保存中断/);
  v.api["model-providers"]=({op})=>op==="save"?{ok:true,provider:v.provider}:{customProviders:[v.provider]};
  await v.click(v.find("data-provider-action","save"));
  assert.deepEqual(v.ops(),["status","save","save","status"]);
});

test("a pending gateway reset locks its inputs and all provider actions",async t=>{
  const v=await delayedProvider(t);
  await v.click(v.find("data-ccswitch-action","reset"));
  assert.ok(v.find("data-ccswitch-action","save").disabled);
  assert.ok(v.find("data-ccswitch-input","apiKey").disabled);
  assert.ok(v.find("data-provider-action","save").disabled);
  v.pending.resolve({ok:true});
  await settle();
  assert.ok(!v.find("data-provider-action","save").disabled);
  assert.deepEqual(v.ops(),["status","configure_ccswitch","status_live"]);
});

test("a confirmed removal stays removed if the follow-up status request fails",async t=>{
  const v=await delayedProvider(t);
  v.api["model-providers"]=({op})=>{
    if (op==="delete") return {ok:true,deleted:v.provider.id};
    throw Error("刷新中断");
  };
  await v.click(v.find("data-delete-provider",v.provider.id));
  await v.click("确认移除");
  assert.match(v.box.textContent,/刷新中断/);
  assert.ok(!v.find("data-edit-provider",v.provider.id));
  assert.ok(!v.find("data-provider-input","name"));
});

test("a superseded probe finishing during a save cannot release its lock",async t=>{
  const v=await delayedProvider(t);
  const probe=Promise.withResolvers();
  v.api["model-providers"]=({op})=>op==="probe"?probe.promise:v.pending.promise;
  await v.click(v.find("data-provider-action","probe"));
  await v.input("other-key",v.find("data-provider-input","apiKey"));
  await v.click(v.find("data-provider-action","save"));
  probe.resolve({models:[{slug:"old"}]});
  await settle();
  v.find("data-ccswitch-action","save").fire("click");
  assert.deepEqual(v.ops(),["status","probe","save"]);
  assert.ok(v.find("data-provider-input","name").disabled);
  v.pending.reject(Error("保存失败"));
  await settle();
  assert.ok(!v.find("data-provider-input","name").disabled);
});
