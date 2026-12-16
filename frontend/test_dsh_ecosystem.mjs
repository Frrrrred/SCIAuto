import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ EcosystemHubPanel }] = await loadShell("../ui/ecosystem-manager.js");
const skillMark = "a".repeat(64), mcpMark = "b".repeat(64);
const basic = {skills:[{sourceEcosystem:"codex",slug:"normal",name:"原有工具"}],
  dsh:{available:false},countsByEcosystem:{codex:1}};
function scanned() {
  const dsh = {sourceEcosystem:"dsh",dshScope:"user-dsh"};
  return { dsh:{available:true,version:"1.2.3",notices:["一项动态配置须手动检查"]},
    countsByEcosystem:{codex:1,dsh:7},
    skills:[...basic.skills,
      {...dsh,slug:"papers",name:"综述",dshScope:"project-dsh",fingerprint:skillMark},
      {...dsh,slug:"dup",name:"重复",conflict:true,fingerprint:skillMark},
      {...dsh,slug:"no-hash",name:"无标记"}],
    mcpServers:[{...dsh,name:"library",transport:"http",summary:"http://127.0.0.1:6400/mcp",fingerprint:mcpMark},
      {...dsh,name:"private",blocked:true,summary:"test-private",hasSecrets:true,fingerprint:mcpMark},
      {...dsh,name:"native",nativeOnly:true,fingerprint:mcpMark}],
    plugins:[{...dsh,slug:"plot",name:"绘图组件",version:"1.0",nativeOnly:true}]};
}

async function panel(t, opts={}) {
  const {box,root,find}=mount(t);
  const calls=[];
  const request=async (action, params)=>{
    if (action==="lab-catalog") return {items:[]};
    calls.push({action,...params});
    if (opts.legacy && action==="lab-resources") return basic;
    assert.equal(action,"ecosystem");
    if (opts.legacy) throw Error("404");
    if (opts.noResponse && params.args.includeDsh) throw null;
    if (params.op==="discover") return params.args.includeDsh ? (opts.scan || scanned)() : basic;
    assert.equal(params.op,"import_discovered");
    if (opts.fail) throw new Error("请求后状态未知");
    return opts.receipt || {ok:true,imported:{skills:params.args.skillSlugs,mcpServers:params.args.mcpNames}};
  };
  async function draw(id) {
    root.render(h(EcosystemHubPanel,{project:{id},request,connectors:[],writable:opts.writable??true}));
    await tick();await tick();
  }
  await draw("p");
  async function click(action) {
    const el=find("data-eco-action",action);
    assert.ok(el,action);
    el.fire("click");
    await tick();await tick();
  }
  return {find,box,draw,calls,click,
    imports:()=>calls.filter(c=>c.op==="import_discovered"),
    scans:()=>calls.filter(c=>c.op==="discover").map(c=>[c.project,!!c.args.includeDsh]),
  };
}

test("DSH scan is explicit, read only and limited to the current project",async t=>{
  const v=await panel(t);
  const filter=v.find("data-eco-source-filter","dsh");
  assert.match(filter?.textContent || "",/DeepSeek Harness \(DSH\)/);
  filter.fire("click");await tick();
  assert.deepEqual(v.scans(),[["p",false]]);
  assert.doesNotMatch(v.box.textContent,/原有工具|绘图组件/);
  await v.click("scan-dsh");
  assert.match(v.box.textContent,/1\.2\.3/);
  assert.match(v.box.textContent,/动态配置须手动检查/);
  assert.match(v.box.textContent,/绘图组件/);
  assert.match(v.box.textContent,/仅限当前工程/);
  assert.match(v.box.textContent,/同名冲突/);
  assert.match(v.box.textContent,/需配置/);
  assert.match(v.box.textContent,/只读/);
  assert.match(v.box.textContent,/可导入/);
  assert.match(v.box.textContent,/127\.0\.0\.1:6400/);
  assert.match(v.box.textContent,/未验证/);
  assert.doesNotMatch(v.box.textContent,/test-private|已验证|密钥自动入库|原有工具/);
  assert.ok(v.find("data-eco-action","import-selected").disabled);
  await v.click("refresh");
  await v.draw("q");
  assert.deepEqual(v.scans(),[["p",false],["p",true],["p",true],["q",false]]);
  assert.doesNotMatch(v.box.textContent,/绘图组件/);
  assert.equal(v.imports().length,0);
});

test("select visible excludes blocked and native rows and pins only DSH items",async t=>{
  const v=await panel(t);
  await v.click("scan-dsh");
  for(const [type,name] of [["skill","dup"],["skill","no-hash"],["mcp","private"],["mcp","native"]]){
    const item=v.find("data-eco-check-"+type,name);
    assert.ok(item.disabled,name);
    item.fire("input",{target:{checked:true}});
  }
  await tick();
  assert.ok(v.find("data-eco-action","import-selected").disabled);
  await v.click("select-visible");
  await v.click("import-selected");
  const [receipt]=v.imports();
  assert.deepEqual(receipt.args,{scope:"project",skillSlugs:["normal","papers"],mcpNames:["library"],
    subagentNames:[],ruleIds:[],dshSelections:{skills:{papers:skillMark},mcpServers:{library:mcpMark}}});
  assert.match(v.box.textContent,/MCP 连接器.*探测/);
  assert.ok(v.find("data-eco-action","import-selected").disabled);
  assert.equal(v.calls.filter(c=>c.op!=="discover").length,1);
});

test("changing target scope cannot export a project DSH skill to the host",async t=>{
  const v=await panel(t);
  await v.click("scan-dsh");
  const skill=v.find("data-eco-check-skill","papers");
  skill.fire("input",{target:{checked:true}});
  await tick();
  assert.ok(!v.find("data-eco-action","import-selected").disabled);
  v.find("aria-label","同步导入目标位置").fire("change",{target:{value:"host"}});
  await tick();
  assert.ok(v.find("data-eco-check-skill","papers").disabled);
  assert.ok(v.find("data-eco-action","import-selected").disabled);
  await v.click("import-selected");
  assert.deepEqual(v.imports(),[]);
});

test("a refreshed inventory always requires a new selection and may stop scanning",async t=>{
  const v=await panel(t);
  await v.click("scan-dsh");await v.click("select-visible");await v.click("refresh");
  await v.click("import-selected");
  assert.deepEqual(v.imports(),[]);
  await v.click("stop-dsh");
  assert.deepEqual(v.scans().at(-1),["p",false]);
  assert.doesNotMatch(v.box.textContent,/绘图组件/);
});

test("a late DSH snapshot cannot replace the next project's catalogue",async t=>{
  const late=Promise.withResolvers();
  const v=await panel(t,{scan:()=>late.promise});
  await v.click("scan-dsh");
  await v.draw("q");
  late.resolve(scanned());await tick();
  assert.deepEqual(v.scans(),[["p",false],["p",true],["q",false]]);
  assert.doesNotMatch(v.box.textContent,/绘图组件/);
  assert.match(v.box.textContent,/原有工具/);
});

test("missing import receipts cannot turn discovery into a successful installation",async t=>{
  const v=await panel(t,{receipt:{ok:true,imported:{skills:["normal"]}}});
  await v.click("scan-dsh");await v.click("select-visible");await v.click("import-selected");
  assert.match(v.find("data-eco-banner","error")?.textContent || "",/未确认/);
  assert.doesNotMatch(v.box.textContent,/同步完成/);
});

test("an uncertain DSH write never retries through a different route",async t=>{
  const v=await panel(t,{fail:true});
  await v.click("scan-dsh");await v.click("select-visible");await v.click("import-selected");
  assert.deepEqual(v.calls.filter(c=>c.op!=="discover").map(c=>c.action),["ecosystem"]);
  assert.match(v.find("data-eco-banner","error").textContent,/状态未知/);
  assert.ok(v.find("data-eco-action","import-selected").disabled);
});

test("legacy discovery remains readable, failed scans leave no stale selections",async t=>{
  const old=await panel(t,{legacy:true});
  assert.match(old.box.textContent,/原有工具/);
  assert.equal(old.calls[1].op,"v13-ecosystem");
  const v=await panel(t,{noResponse:true});
  await v.click("select-visible");await v.click("scan-dsh");
  assert.equal(v.find("data-eco-banner","error")?.textContent,"读取扩展中心目录失败");
  assert.ok(v.find("data-eco-action","import-selected").disabled);
  assert.doesNotMatch(v.box.textContent,/原有工具/);
});

test("manual DSH skill selection sends only the pinned skill and no MCP entry",async t=>{
  const v=await panel(t);
  await v.click("scan-dsh");
  v.find("data-eco-check-skill","papers").fire("input",{target:{checked:true}});
  await tick();
  await v.click("import-selected");
  assert.deepEqual(v.imports()[0].args.dshSelections,{skills:{papers:skillMark},mcpServers:{}});
  assert.deepEqual(v.imports()[0].args.skillSlugs,["papers"]);
  assert.deepEqual(v.imports()[0].args.mcpNames,[]);
  assert.doesNotMatch(v.find("data-eco-banner","ok").textContent,/MCP/);
});

test("a completed import from a departed project cannot restart an opted-in scan",async t=>{
  const late=Promise.withResolvers();
  const v=await panel(t,{receipt:late.promise});
  await v.click("scan-dsh");await v.click("select-visible");await v.click("import-selected");
  await v.draw("q");
  late.resolve({ok:true,imported:{skills:["normal","papers"],mcpServers:["library"]}});
  await tick();await tick();
  assert.deepEqual(v.scans(),[["p",false],["p",true],["q",false]]);
});

test("plugin discovery is searchable and never offers an install control",async t=>{
  const v=await panel(t);
  await v.click("scan-dsh");
  v.find("aria-label","筛选扩展资产类型").fire("change",{target:{value:"plugins"}});
  await tick();
  const item=v.find("data-eco-kind","plugin");
  assert.match(item.textContent,/DSH.*绘图组件.*1\.0.*只读/);
  assert.doesNotMatch(v.box.textContent,/原有工具|综述/);
  assert.equal(item.all().filter(el=>["BUTTON","INPUT"].includes(el.tagName)).length,0);
  assert.ok(v.find("data-eco-action","select-visible").disabled);
  v.find("data-eco-input","discover-search").fire("input",{target:{value:"absent"}});
  await tick();
  assert.doesNotMatch(v.box.textContent,/绘图组件/);
});

test("only public loopback and HTTPS MCP endpoints are searchable for DSH",async t=>{
  const v=await panel(t,{scan:()=>{
    const view=scanned();
    const source=view.mcpServers[0];
    view.mcpServers.push({...source,name:"remote",summary:"https://papers.example.org:8443/mcp"});
    view.mcpServers.push({...source,name:"plain",summary:"https://books.example.org/mcp"});
    view.mcpServers.push({...source,name:"blocked",summary:"https://test-private.example/mcp",blocked:true});
    ["http://127.0.0.1:9000/mcp?token=test-private","https://u:test-private@host/mcp",
      "https://test-private.host/mcp#fragment","https://test-private.host/elsewhere",
      "https://test-private.host:65536/mcp","https://test-private..host/mcp",
      "http://test-private.host/mcp"].forEach((summary,i)=>view.mcpServers.push({...source,name:"invalid"+i,summary}));
    return view;
  }});
  await v.click("scan-dsh");
  assert.doesNotMatch(v.box.textContent,/test-private/);
  assert.match(v.box.textContent,/https:\/\/papers\.example\.org:8443\/mcp/);
  assert.match(v.box.textContent,/https:\/\/books\.example\.org\/mcp/);
  const search=v.find("data-eco-input","discover-search");
  search.fire("input",{target:{value:"6400"}});await tick();
  assert.match(v.box.textContent,/MCP · library/);
  search.fire("input",{target:{value:"test-private"}});await tick();
  assert.doesNotMatch(v.box.textContent,/MCP · (invalid|private)/);
});

test("DSH destination notice precedes confirmation and never follows a project switch",async t=>{
  const v=await panel(t);
  await v.click("scan-dsh");
  const choose=async()=>{
    v.find("data-eco-check-mcp","library").fire("input",{target:{checked:true}});
    await tick();
  };
  await choose();
  const msg="同时登记本机同名连接器用于信任校验，不会自动运行";
  assert.ok(v.box.textContent.includes(msg));
  assert.ok(v.box.textContent.indexOf(msg)<v.box.textContent.indexOf("一键同步导入"));
  v.find("aria-label","同步导入目标位置").fire("change",{target:{value:"host"}});
  await tick();await choose();
  assert.ok(!v.box.textContent.includes(msg));
  assert.match(v.box.textContent,/仅登记本机连接器，不会自动运行/);
  await v.draw("q");
  assert.ok(v.find("data-eco-action","import-selected").disabled);
  assert.doesNotMatch(v.box.textContent,/信任校验|仅登记本机连接器|library/);
  await v.click("scan-dsh");
  await v.click("import-selected");
  assert.deepEqual(v.imports(),[]);
});

test("read only and legacy discovery keep their existing permissions and payload",async t=>{
  const readonly=await panel(t,{writable:false});
  await readonly.click("scan-dsh");
  assert.ok(readonly.find("data-eco-check-skill","papers").disabled);
  assert.ok(readonly.find("data-eco-action","select-visible").disabled);
  const writable=await panel(t);
  await writable.click("select-visible");await writable.click("import-selected");
  assert.deepEqual(writable.imports()[0].args,{scope:"project",skillSlugs:["normal"],mcpNames:[],subagentNames:[],ruleIds:[]});
});
