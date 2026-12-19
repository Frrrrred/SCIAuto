import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ModelProviderManagerPanel,GatewayComposerSummaryBar,StudioModelPicker},{OpenWorkbenchApp},{proxyReady,proxyView}] =
  await loadShell("../ui/model-picker.js","open-workbench.js","../ui/local-proxy.js");
const items=[{id:"p-a",label:"Alpha"},{id:"direct",label:"Direct"}];
const ready={localProxyStatus:"ready",localProxyUrl:"http://127.0.0.1:15721",
  localProxyModels:[items[0],{id:"hidden",label:"Hidden"}],localProxyModelCount:2};
const status=gateway=>({ok:true,customProviders:[],gateway});
test("an absent status and stale listeners never count as ready before a successful catalog read",()=>{
  assert.equal(proxyReady(null),false);
  assert.equal(proxyView(null),null);
  assert.equal(proxyReady({running:true,listenPort:15721,mode:"standalone"}),false);
  assert.equal(proxyReady({running:true,listenPort:15721,localProxyStatus:"empty"}),false);
  assert.equal(proxyReady({running:true,listenPort:15721}),false);
  assert.equal(proxyReady({running:true,stackEnabled:true,modelCount:2,listenPort:18021}),true);
  assert.equal(proxyReady({localProxyStatus:"ready",localProxyModels:[]}),false);
  assert.equal(proxyReady({running:true,listenPort:17000,stackEnabled:true,localProxyModelCount:0,modelCount:9}),false);
});
async function click(el) { assert.ok(el,"missing control"); el.fire("click"); await tick();await tick(); }

async function panel(t,data,patch={}) {
  const v=mount(t),events=[];
  const {reply,...props}=patch;
  v.root.render(h(ModelProviderManagerPanel,{request:async (name,p)=>{
    events.push([name,p.op,p.args]);
    return reply ? reply(p) : data;
  },catalogItems:items,onCatalogChanged:()=>events.push(["refresh"]),
    onQuickSelectModel:id=>events.push(["choose",id]),...props}));
  await tick();await tick();
  return {...v,events,card:()=>v.find("data-ccswitch-gateway-card","true")};
}

function activateWindow(t) {
  const previous=globalThis.window;
  const target=globalThis.window=new EventTarget();
  t.after(()=>{if(previous===undefined)delete globalThis.window;else globalThis.window=previous;});
  return ()=>target.dispatchEvent(new Event("focus"));
}

test("loopback diagnostics · no server arguments or implicit sync on returning from the dialog",async t=>{
  const focus=activateWindow(t),job=Promise.withResolvers(),calls=[];
  const prior=globalThis.sciautoDesktop;
  globalThis.sciautoDesktop={platform:"win32",supportsLoopbackDiagnostics:true,
    configureEnvironment(...args){calls.push(args);return job.promise;}};
  t.after(()=>{if(prior)globalThis.sciautoDesktop=prior;else delete globalThis.sciautoDesktop;});
  const gateway={localProxyStatus:"unreachable",customBaseUrl:"http://127.0.0.1:19991",listenPort:19991};
  const v=await panel(t,status(gateway));
  const open=()=>v.find("data-configure-environment","loopback");
  assert.deepEqual(calls,[]);
  await click(open());
  assert.equal(open().disabled,true);
  focus();await tick();
  job.resolve("configured");await tick();focus();await tick();
  assert.deepEqual(calls,[["loopback"]]);
  assert.deepEqual(v.events.map(e=>e[1]),["status"]);
  assert.match(v.card().textContent,/诊断窗口已关闭.*检测并同步/);
  assert.doesNotMatch(v.card().textContent,/已修复|已连接|自动检测。也可点/);
  await click(v.find("data-provider-refresh-live","true"));
  assert.equal(v.events[1][1],"status_live");
  for(const restricted of [
    await panel(t,status(gateway),{writable:false}),
    await panel(t,{...status(gateway),hostPairReadOnly:true,hostGateway:{catalogOnly:true,models:[]}}),
  ]) assert.ok(!restricted.find("data-configure-environment","loopback"));
  const failed=await panel(t,{...status(gateway),hostPairReadOnly:true,
    hostGateway:{localProxyStatus:"host_unreachable"}});
  assert.ok(!failed.find("data-configure-environment","loopback"));
  assert.match(failed.card().textContent,/环境管理.*本机连接诊断/);
});

test("the official installer page leads back to one local discovery without choosing a model",async t=>{
  const focus=activateWindow(t);
  const missing=status({installed:true,localProxyDetected:false,localProxyStatus:"not_found"});
  const v=await panel(t,null,{reply:p=>p.op==="status"?missing:status(ready)});
  const download=v.find("data-ccswitch-download","true");
  assert.equal(download?.tagName,"A");
  assert.equal(download.attrs.href,"https://github.com/farion1231/cc-switch/releases/latest");
  assert.equal(download.attrs.target,"_blank");
  assert.match(download.attrs.rel,/noreferrer/);
  assert.match(v.card().textContent,/聚合模式.*自动检测/);
  assert.equal(v.events.length,1);
  focus();focus();await tick();await tick();
  assert.deepEqual(v.events,[["model-providers","status",{}],["model-providers","status_live",{}],["refresh"]]);
  assert.ok(!v.find("data-ccswitch-download","true"));
  assert.ok(v.find("data-ccswitch-use","true"));
  focus();await tick();
  assert.equal(v.events.length,3);
});

test("offline returns never sync a stale catalog, then guide authentication without losing the editor",async t=>{
  const focus=activateWindow(t);
  let gateway={localProxyStatus:"unreachable",localProxyDetected:true};
  const v=await panel(t,null,{reply:()=>status(gateway)});
  assert.ok(!v.find("data-ccswitch-download","true"));
  focus();await tick();await tick();
  assert.deepEqual(v.events.map(e=>e[1]),["status","status_live"]);
  gateway={localProxyStatus:"auth_required"};
  focus();await tick();await tick();
  assert.ok(v.find("data-ccswitch-input","apiKey"));
  focus();await tick();
  assert.deepEqual(v.events.map(e=>e[1]),["status","status_live","status_live"]);
});

test("host, read-only, disabled, edited and unmounted cards never start a local setup",async t=>{
  const focus=activateWindow(t);
  const missing={localProxyStatus:"not_found"};
  const cards=await Promise.all([
    panel(t,{...status(missing),hostPairActive:true,hostGateway:missing}),
    panel(t,status(missing),{writable:false}),panel(t,status({localProxyStatus:"disabled"})),
    panel(t,status(missing)),panel(t,status(missing)),
    panel(t,{...status(missing),hostGateway:missing}),
    panel(t,{...status(missing),hostPairActive:true})]);
  await click(cards[3].find("data-toggle-ccswitch-override","true"));
  cards[4].root.unmount();
  focus();await tick();
  for(const v of cards){
    assert.ok(!v.find("data-ccswitch-download","true"));
    assert.deepEqual(v.events.map(e=>e[1]),["status"]);
  }
});

test("a configured port and an empty catalog offer guided rechecks without another download",async t=>{
  const focus=activateWindow(t);
  let gateway={localProxyStatus:"unreachable",customBaseUrl:"http://127.0.0.1:19002"};
  const v=await panel(t,null,{reply:()=>status(gateway)});
  assert.ok(!v.find("data-ccswitch-download","true"));
  gateway={localProxyStatus:"empty"};
  focus();await tick();await tick();
  assert.ok(!v.find("data-ccswitch-download","true"));
  assert.match(v.card().textContent,/聚合模式.*配置渠道和模型/);
  gateway=ready;
  focus();await tick();await tick();
  assert.deepEqual(v.events.map(e=>e[1]||e[0]),["status","status_live","status_live","refresh"]);
});

test("leaving during a return probe cannot synchronize the previous project's models",async t=>{
  const focus=activateWindow(t), live=Promise.withResolvers();
  const v=await panel(t,null,{reply:p=>p.op==="status"?status({localProxyStatus:"not_found"}):live.promise});
  focus();await tick();
  assert.deepEqual(v.events.map(e=>e[1]),["status","status_live"]);
  v.root.unmount();
  live.resolve(status(ready));await tick();
  assert.equal(v.events.length,2);
});

const directConfig={
  localProxyStatus:"direct",localProxyDetected:true,listenPort:15721,localProxyUrl:ready.localProxyUrl,
  localProxyProfiles:[
    {profile:"claude",mode:"direct",label:"Claude Code",providerCount:4,official:false},
    {profile:"codex",mode:"direct",label:"Codex",providerCount:5,official:true},
    {profile:"dsh",mode:"client",label:"DeepSeek Harness",providerCount:1,official:false},
  ],
};

const recentModel={profile:"codex",protocol:"responses",id:"lab/recent:small",binding:"abc1".repeat(16)};

test("only an aggregate catalog can supply CC Switch choices, even with old credentials and model hints",async t=>{
  for(const localProxyStatus of ["aggregation_required","manual","inactive","direct"]){
    const data={...status({...directConfig,localProxyStatus,localProxyModels:items,
      localModelHints:[recentModel],manualModels:[recentModel],suggestedModels:[recentModel]}),
      linkedAccounts:[{id:"old",name:"Legacy",models:["demo"]}]};
    const v=await panel(t,data);
    assert.match(v.card().textContent,/聚合模式.*检测并同步/);
    assert.doesNotMatch(v.card().textContent,/供应商|账号|近期使用|手动补充|Legacy|Claude Code|15721/);
    assert.ok(!v.find("data-ccswitch-use","true"));
    assert.ok(!v.find("data-ccswitch-open-direct","true"));
    assert.ok(!v.find("data-cc-accounts","open"));
    await click(v.find("data-toggle-ccswitch-override","true"));
    assert.doesNotMatch(v.card().textContent,/近期使用|手动补充|recent/);
    await click(v.find("data-ccswitch-action","save"));
    assert.deepEqual(v.events.filter(([name])=>name==="model-providers").map(([,op,args])=>[op,args]),
      [["status",{}],["configure_ccswitch",{enabled:true,apiKey:"",baseUrl:""}]]);
  }
});

test("returning from aggregate setup reads the live directory, syncs exactly once and requires explicit selection",async t=>{
  const focus=activateWindow(t);
  const v=await panel(t,null,{reply:p=>status(p.op==="status"?{localProxyStatus:"aggregation_required"}:ready)});
  assert.ok(!v.find("data-ccswitch-download","true"));
  assert.ok(!v.find("data-ccswitch-use","true"));
  focus();focus();await tick();await tick();
  assert.deepEqual(v.events,[["model-providers","status",{}],["model-providers","status_live",{}],["refresh"]]);
  assert.match(v.card().textContent,/聚合模式/);
  await click(v.find("data-ccswitch-use","true"));
  assert.deepEqual(v.events.at(-1),["choose","p-a"]);
});

test("a catalog requiring authentication guides editing the local aggregate proxy key only",async t=>{
  const v=await panel(t,status({localProxyStatus:"auth_required"}));
  assert.match(v.card().textContent,/聚合.*代理.*密钥/);
  assert.match(v.card().textContent,/不要填写上游/);
  assert.ok(v.find("data-ccswitch-input","apiKey"));
  assert.ok(!v.find("data-ccswitch-use","true"));
});

test("unchecking a model hint wins over manual input and clearing every pick never imports all models",async t=>{
  const v=await panel(t,null,{reply:p=>p.op==="probe"
    ? {ok:true,models:[{slug:"only-a"},{slug:"only-b"}]}:status(directConfig)});
  await click(v.find("data-toggle-fallback-drawer","true"));
  await click(v.find("data-provider-input","protocol"));
  await click(v.find("data-option-value","openai_responses"));
  for (const [k,x] of Object.entries({baseUrl:"https://example.invalid",apiKey:"demo",manualModels:"only-a"}))
    await setText(v.find("data-provider-input",k),x);
  await click(v.find("data-provider-action","probe"));
  assert.doesNotMatch(v.box.textContent,/2 个可用模型/);
  const check=async (slug,on)=>{
    const item=v.find("data-provider-model",slug);
    item.checked=on; item.fire("input"); await tick();
  };
  await check("only-a",false);
  await check("only-b",false);
  assert.equal(v.find("data-provider-action","save").disabled,true);
  await check("only-b",true);
  await click(v.find("data-provider-action","save"));
  const args=v.events.find(([,op])=>op==="save")[2];
  assert.deepEqual(args.models.map(m=>m.slug),["only-b"]);
});

test("a saved independent provider can retry a rejected catalog sync without resaving the key",async t=>{
  let synced=0;
  const v=await panel(t,null,{reply:p=>p.op==="save"
    ? {ok:true,provider:{id:"fresh",name:"Fresh",models:[{slug:"m"}]}}
    : status(directConfig),onCatalogChanged:()=>++synced>1});
  await click(v.find("data-toggle-fallback-drawer","true"));
  assert.match(v.find("data-provider-input","protocol").textContent,/Chat Completions/);
  await setText(v.find("data-provider-input","baseUrl"),"https://example.invalid/v1");
  await click(v.find("data-provider-action","save"));
  assert.match(v.box.textContent,/已保存.*模型列表未同步/);
  assert.ok(!v.find("data-quick-switch-saved-model","hub-fresh--m"));
  await click(v.find("data-direct-retry-catalog","true"));
  assert.equal(synced,2);
  assert.deepEqual(v.events.map(e=>e[1]),["status","save","status"]);
  assert.doesNotMatch(v.box.textContent,/模型列表未同步/);
  await click(v.find("data-toggle-fallback-drawer","true"));

  assert.ok(!v.find("data-ccswitch-open-direct","true"));
});

test("older missing snapshots suppress placeholder ports while explicit endpoints remain visible",async t=>{
  const listener=await panel(t,status({running:true,listenPort:15721}));
  assert.match(listener.card().textContent,/尚未检测/);
  assert.doesNotMatch(listener.card().textContent,/已读取目录|15721/);
  const down=await panel(t,status({localProxyDetected:true,localProxyStatus:"unreachable"}));
  assert.match(down.card().textContent,/无法连接.*端口/);
  const old=await panel(t,status({localProxyStatus:"not_found",listenPort:15721,localProxyUrl:ready.localProxyUrl}));
  assert.doesNotMatch(old.card().textContent,/15721/);
  const disabled=await panel(t,status({...directConfig,localProxyStatus:"disabled",customBaseUrl:"http://127.0.0.1:18888",localProxyUrl:""}));
  assert.match(disabled.card().textContent,/已停用/);
  assert.equal(disabled.find("data-ccswitch-input","baseUrl").value,"http://127.0.0.1:18888");
  assert.ok(!disabled.find("data-ccswitch-open-direct","true"));
});
test("the picker distinguishes usable independent models from configured providers with no proxy",async t=>{
  const v=mount(t);
  for (const localProxyStatus of ["direct","inactive","aggregation_required"]) {
    const gateway={...directConfig,localProxyStatus,providers:[{id:"unusable"}]};
    v.root.render(h(GatewayComposerSummaryBar,{gateway,modelCount:0}));
    assert.doesNotMatch(v.box.textContent,/在线|状态未知/);
    v.root.render(h(GatewayComposerSummaryBar,{gateway,modelCount:1}));
    assert.match(v.box.textContent,/内置多渠道网关 · 在线/);
    assert.ok(v.find("data-ccswitch-online","false"));
  }
});

test("a direct channel does not imply that CC Switch is connected, even in the picker",async t=>{
  const snap={running:true,mode:"standalone",listenPort:15721,modelCount:1,localProxyStatus:"unreachable"};
  const v=await panel(t,status(snap));
  assert.match(v.card().textContent,/CC Switch/);
  assert.match(v.card().textContent,/无法连接/);
  assert.doesNotMatch(v.card().textContent,/已连|在线/);
  assert.deepEqual(v.events,[["model-providers","status",{}]]);
  v.root.render(h(GatewayComposerSummaryBar,{gateway:snap}));
  assert.doesNotMatch(v.box.textContent,/本机聚合网关|15721/);
  assert.ok(v.find("data-ccswitch-online","false"));
});

test("paired costs are shown only for the host, absence of a ledger is never presented as zero",async t=>{
  const data={...status({today:{costUsd:53}}),hostPairActive:true,hostGateway:{...ready,today:{costUsd:7}}};
  const v=await panel(t,data);
  assert.match(v.find("data-ccswitch-kpi","today").textContent,/\$7/);
  const limited=await panel(t,{...data,hostGateway:ready});
  assert.ok(!limited.find("data-ccswitch-kpi","today"));
  assert.match(limited.box.textContent,/暂无用量/);
});

test("composer cannot show the first channel as selected when sending requires a choice",async t=>{
  const [{ResearchComposerDock},{sendModel}] = await loadShell("components/shell-chrome.js","api/turn-submit.js");
  const v=mount(t);
  const catalog={items,recommended:null,version:"test"};
  assert.equal(sendModel({},catalog),"");
  v.root.render(h(ResearchComposerDock,{draft:"Test",catalog,catalogReady:true,writable:true,
    request:async()=>status(ready)}));
  await tick();
  const trigger=v.find("data-composer-model-trigger","true");
  assert.match(trigger.textContent,/选择模型/);
  assert.doesNotMatch(trigger.attrs["data-sciauto-tip"],/当前模型|Alpha/);
});

test("picker cannot lock a missing selection or activate an unavailable recommendation",async t=>{
  const v=mount(t), stages=[];
  v.root.render(h(StudioModelPicker,{items,request:async()=>status(ready),onChooseStage:x=>stages.push(x),
    recommendations:{balanced:{model:"unpublished"}}}));
  await click(v.find("data-composer-model-trigger","true"));
  for(const name of ["locked","balanced"]) {
    const button=v.find("data-stage-choice",name);
    assert.ok(button.disabled);
    await click(button);
  }
  assert.deepEqual(stages,[]);
});

test("picker filters CC Switch models in place and a rejected choice remains retryable",async t=>{
  const v=mount(t), reloads=[];
  const synced={...ready,localProxyModels:[items[0]],localProxyModelCount:1};
  v.root.render(h(StudioModelPicker,{items,request:async()=>status(synced),onManageModels:()=>{},
    onReloadModels:()=>reloads.push("retry"),onChooseModel:async()=>false}));
  await click(v.find("data-composer-model-trigger","true"));
  assert.equal(reloads.length,0);
  await click(v.find("data-filter-proxy","true"));
  assert.ok(!v.find("data-model-choice","direct"));
  await click(v.find("data-model-choice","p-a"));
  assert.ok(v.find("data-model-choice","p-a"));
  await click(v.find("data-filter-proxy","true"));
  assert.ok(v.find("data-model-choice","direct"));
});

const alternatives=[
  {id:"ccs-via-responses--lab/atlas:small",label:"Atlas"},
  {id:"ccs-via-claude-desktop--lab/atlas:large",label:"Atlas"},
];
const fullList=Array.from({length:35},(_,i)=>({id:"lab/"+i,label:"Lab "+i})).concat(alternatives);
const partial={localProxyStatus:"ready",localProxyModels:fullList,localProxyIssues:["Antigravity · 请检查代理授权"]};
async function setText(el,value){
  assert.ok(el,"missing input");
  el.value=value;el.fire("input");await tick();
}

test("settings search all published models by label or exact ID and keep partial results usable",async t=>{
  const v=await panel(t,status(partial),{catalogItems:fullList});
  assert.match(v.card().textContent,/Antigravity · 请检查代理授权/);
  assert.doesNotMatch(v.card().textContent,/启用对应渠道/);
  const search=v.find("aria-label","搜索代理模型");
  await setText(search,"no match");
  assert.ok(!v.find("data-ccswitch-use","true"));
  await setText(search,"ATLAS");
  await click(v.find("aria-label","选择代理模型"));
  for(const model of alternatives)assert.ok(v.find("data-option-value",model.id).textContent.includes(model.id));
  await click(v.find("data-option-value",alternatives[0].id));
  await setText(search,"lab/atlas:large");
  await click(v.find("data-ccswitch-use","true"));
  assert.deepEqual(v.events.at(-1),["choose",alternatives[1].id]);
});

test("the composer keeps an explicit proxy filter during search and disambiguates identical names",async t=>{
  const v=mount(t),choices=[];
  const direct={id:"hub-direct--atlas",label:"Atlas"};
  v.root.render(h(StudioModelPicker,{items:[direct,...fullList],request:async()=>status(partial),
    onChooseModel:id=>choices.push(id)}));
  await click(v.find("data-composer-model-trigger","true"));
  await click(v.find("data-filter-proxy","true"));
  await setText(v.find("data-model-picker-search","true"),"Atlas");
  assert.ok(!v.find("data-model-choice",direct.id));
  for(const model of alternatives)assert.ok(v.find("data-model-choice",model.id).textContent.includes(model.id));
  await setText(v.find("data-model-picker-search","true"),"lab/atlas:large");
  assert.ok(!v.find("data-model-choice",alternatives[0].id));
  await click(v.find("data-model-choice",alternatives[1].id));
  assert.deepEqual(choices,[alternatives[1].id]);
});

test("custom proxy settings distinguish the local address from the published channels",async t=>{
  for(const custom of [{customBaseUrl:"http://127.0.0.1:17000"},{customKeyMasked:"key••••"}]){
    const v=await panel(t,status({...ready,localProxySource:"custom",...custom}));
    assert.doesNotMatch(v.card().textContent,/仅同步/);
    assert.match(v.card().textContent,/手动.*恢复自动检测/);
    await click(v.find("data-toggle-ccswitch-override","true"));
    assert.match(v.find("data-ccswitch-action","reset").textContent,/恢复自动检测/);
    assert.deepEqual(v.events.map(e=>e[1]),["status"]);
  }
  const env=await panel(t,status({...ready,localProxySource:"custom"}));
  assert.match(env.card().textContent,/环境变量.*地址.*密钥/);
  assert.doesNotMatch(env.card().textContent,/恢复自动检测/);
});

const channels=[
  {profile:"claude",label:"Claude Code",status:"ready",count:2},
  {profile:"codex",label:"Codex",status:"empty",count:0},
  {profile:"agy",label:"Antigravity",status:"auth_required",count:0},
  {profile:"claude-desktop",label:"Claude Desktop",status:"invalid_catalog",count:0},
];

const officialRow={id:"ccs-via-official--gpt-demo",label:"GPT Demo · ChatGPT Official · Codex"};
const nativeRow={id:"ccs-via-official--~native~bb2277aaaaff1188~gpt-demo",label:"GPT Native · ChatGPT Official · 本机 Codex"};
const nativeGateway=(state="disabled",proxy={})=>({
  localProxyStatus:"not_found",localProxyModels:[],...proxy,
  nativeCodex:{enabled:state!=="disabled",status:state,count:state==="ready"?1:0,models:state==="ready"?[nativeRow]:[]},
});

test("a clean profile offers native Codex, aggregation and API/Ollama without probing or changing accounts",async t=>{
  const ui=await panel(t,status(nativeGateway()),{catalogItems:[]});
  const area=ui.find("data-native-codex","true");
  assert.ok(area);
  assert.match(area.textContent,/Codex.*ChatGPT/);
  assert.match(area.textContent,/无需 CC Switch/);
  assert.match(area.textContent,/codex login/);
  assert.match(area.textContent,/不发送.*消息/);
  assert.match(area.textContent,/Skills.*MCP.*SCIAuto/);
  assert.match(ui.box.textContent,/API.*Ollama/);
  for (const doc of ["cli","auth"]) {
    assert.equal(ui.find("data-codex-help",doc).attrs.href,"https://developers.openai.com/codex/"+doc+"/");
    assert.match(ui.find("data-codex-help",doc).attrs.style,/color:\s*var\(--foreground\)/);
  }
  assert.ok(ui.find("data-ccswitch-download","true"));
  assert.ok(!ui.find("data-native-use","true"));
  assert.deepEqual(ui.events,[["model-providers","status",{}]]);
});

test("native toggle is explicit, does not submit proxy keys, and syncs even when aggregation is disabled",async t=>{
  let enabled=false;
  const ui=await panel(t,null,{catalogItems:[nativeRow],reply:p=>{
    if (p.op==="configure_ccswitch") enabled=p.args.nativeCodex;
    return status(nativeGateway(enabled?"ready":"disabled",{localProxyStatus:"aggregation_required"}));
  }});
  await click(ui.find("data-native-toggle","true"));
  assert.deepEqual(ui.events,[["model-providers","status",{}],["model-providers","configure_ccswitch",{nativeCodex:true}],["refresh"]]);
  assert.match(ui.find("data-native-codex","true").textContent,/目录.*1 个模型.*尚未验证.*对话/);
  assert.doesNotMatch(ui.find("data-native-codex","true").textContent,/本机 Codex · Codex|ChatGPT Official · Codex|bb2277aaaaff1188/);
  assert.ok(!ui.find("data-ccswitch-use","true"));
  await click(ui.find("data-native-use","true"));
  assert.deepEqual(ui.events.at(-1),["choose",nativeRow.id]);
  await click(ui.find("data-native-toggle","false"));
  assert.deepEqual(ui.events.slice(-2),[["model-providers","configure_ccswitch",{nativeCodex:false}],["refresh"]]);
  assert.ok(!ui.find("data-native-use","true"));
});

test("a slow window-focus probe cannot swallow the first native click or overwrite its receipt",async t=>{
  const focus=activateWindow(t),live=Promise.withResolvers(),save=Promise.withResolvers();
  const ui=await panel(t,null,{reply:p=>{
    if (p.op==="status_live") return live.promise;
    if (p.op==="configure_ccswitch") return save.promise;
    return status(nativeGateway());
  }});
  focus();focus();await tick();
  assert.equal(ui.find("data-native-toggle","true").disabled,false);
  await click(ui.find("data-native-toggle","true"));
  assert.equal(ui.find("data-native-toggle","true").disabled,true);
  focus();await tick();
  assert.deepEqual(ui.events,[["model-providers","status",{}],["model-providers","status_live",{}],
    ["model-providers","configure_ccswitch",{nativeCodex:true}]]);
  save.resolve(status(nativeGateway("cli_missing")));await tick();await tick();
  live.resolve(status(nativeGateway("disabled",ready)));await tick();await tick();
  assert.match(ui.find("data-native-codex","true").textContent,/未找到 Codex CLI/);
  assert.equal(ui.find("data-native-toggle","false").disabled,false);
  assert.deepEqual(ui.events.slice(3),[["refresh"]]);
});

test("manual detection owns the foreground lock and ignores a late failure from window focus",async t=>{
  const focus=activateWindow(t),live=Promise.withResolvers(),manual=Promise.withResolvers();
  let probes=0;
  const ui=await panel(t,null,{reply:p=>p.op!=="status_live"?status(nativeGateway()):
    ++probes===1?live.promise:manual.promise});
  focus();await tick();
  await click(ui.find("data-provider-refresh-live","true"));
  assert.equal(probes,2);
  live.reject(Error("expired read"));await tick();await tick();
  assert.equal(ui.find("data-native-toggle","true").disabled,true);
  assert.doesNotMatch(ui.box.textContent,/expired read/);
  manual.resolve(status(nativeGateway("disabled",ready)));await tick();await tick();
  assert.equal(ui.find("data-native-toggle","true").disabled,false);
  assert.ok(ui.find("data-ccswitch-use","true"));
  assert.deepEqual(ui.events.slice(3),[["refresh"]]);
});

test("a delayed return sync cannot lock native setup or report failure after a newer save",async t=>{
  const focus=activateWindow(t),sync=Promise.withResolvers();
  let calls=0;
  const ui=await panel(t,null,{reply:p=>status(p.op==="status_live"?nativeGateway("disabled",ready):
    nativeGateway(p.op==="configure_ccswitch"?"cli_missing":"disabled")),
    onCatalogChanged:()=>++calls===1?sync.promise:true});
  focus();await tick();await tick();
  assert.equal(calls,1);
  assert.equal(ui.find("data-native-toggle","true").disabled,false);
  await click(ui.find("data-native-toggle","true"));
  sync.resolve(false);await tick();await tick();
  assert.equal(calls,2);
  assert.match(ui.find("data-native-codex","true").textContent,/未找到 Codex CLI/);
  assert.doesNotMatch(ui.box.textContent,/未同步|重试同步/);
});

test("native discovery errors use bounded recovery guidance and never re-offer stale rows",async t=>{
  for(const [state,reason] of [["cli_missing",/安装/],["login_required",/登录/],["route_mismatch",/路由/],["unavailable",/重新检测/]]){
    const gateway=nativeGateway(state);
    Object.assign(gateway.nativeCodex,{stage:"catalog",version:"1.2.3",error:"private",source:"private",models:[nativeRow],count:1});
    const ui=await panel(t,status(gateway),{catalogItems:[nativeRow]});
    const area=ui.find("data-native-codex","true");
    assert.match(area.textContent,reason);
    assert.match(area.textContent,/v1\.2\.3/);
    assert.doesNotMatch(area.textContent,/private|已连接|GPT Native/);
    assert.ok(!ui.find("data-native-use","true"));
    assert.deepEqual(ui.events,[["model-providers","status",{}]]);
  }
});

test("native activation requires a capable writable host and a matching confirmation",async t=>{
  const snap=nativeGateway();
  for (const ui of [
    await panel(t,status(snap),{writable:false}),
    await panel(t,status({localProxyStatus:"not_found"})),
    await panel(t,{...status(snap),hostPairReadOnly:true,hostPairActive:true,hostGateway:snap}),
    await panel(t,{...status(snap),hostPairNotice:"lost",hostPairProblem:"host_unreachable"}),
  ]) assert.ok(!ui.find("data-native-codex","true"));
  const paired=await panel(t,{...status(ready),hostPairActive:true,hostGateway:snap});
  assert.match(paired.find("data-native-codex","true").textContent,/宿主机/);
  await click(paired.find("data-native-toggle","true"));
  assert.match(paired.box.textContent,/未确认.*Codex/);
  assert.ok(!paired.find("data-native-use","true"));
  assert.equal(paired.events.length,2);
});

test("an unpaired container cannot enable native Codex on its own",async t=>{
  const gateway=nativeGateway();
  gateway.nativeCodex.status="host_required";
  const ui=await panel(t,status(gateway));
  assert.match(ui.find("data-native-codex","true").textContent,/配对宿主机/);
  assert.ok(!ui.find("data-native-toggle","true"));
  assert.deepEqual(ui.events,[["model-providers","status",{}]]);
});

test("native setup is discoverable from the empty session, with login recovery on explicit refresh",async t=>{
  const v=mount(t),events=[];
  v.root.render(h(StudioModelPicker,{items:[],request:async(_,p)=>{
    events.push(p.op);
    return status(nativeGateway(p.op==="status_live" ? "login_required" : "disabled"));
  },onManageModels:()=>events.push("manage")}));
  await click(v.find("data-composer-model-trigger","true"));
  assert.match(v.find("data-open-model-connect","true").textContent,/Codex.*管理模型/);
  assert.match(v.find("data-model-picker-empty","true").textContent,/API.*Ollama/);
  assert.doesNotMatch(v.find("data-gateway-summary-bar","true").textContent,/未找到/);
  await click(v.find("data-refresh-model-catalog","true"));
  assert.match(v.box.textContent,/codex login/);
  await click(v.find("data-open-model-connect","true"));
  assert.deepEqual(events,["status","status_live","manage"]);
});

test("native sync can be retried without re-enabling, and an offline refresh hides cached choices",async t=>{
  let attempts=0;
  const ui=await panel(t,null,{catalogItems:[nativeRow],onCatalogChanged:()=>++attempts>1,reply:p=>{
    if (p.op==="status_live") throw Error("offline");
    return status(nativeGateway(p.op==="configure_ccswitch" ? "ready" : "disabled"));
  }});
  await click(ui.find("data-native-toggle","true"));
  assert.ok(!ui.find("data-native-use","true"));
  assert.match(ui.find("data-native-refresh","true").textContent,/重试同步/);
  await click(ui.find("data-native-refresh","true"));
  assert.equal(attempts,2);
  assert.ok(ui.find("data-native-use","true"));
  await click(ui.find("data-native-refresh","true"));
  assert.ok(!ui.find("data-native-use","true"));
  assert.match(ui.find("data-native-codex","true").textContent,/状态未知/);
  assert.deepEqual(ui.events.map(e=>e[1]),["status","configure_ccswitch","status_live"]);
});

test("native and aggregate rows with the same display name retain separate routing controls",async t=>{
  const same={...nativeRow,label:officialRow.label};
  const v=mount(t);
  const gateway=nativeGateway("ready",{localProxyStatus:"ready",localProxyModels:[officialRow]});
  v.root.render(h(StudioModelPicker,{items:[same,officialRow],request:async()=>status(gateway)}));
  await click(v.find("data-composer-model-trigger","true"));
  const group=v.find("data-model-group","codex-native");
  assert.match(group.textContent,/GPT Demo/);
  assert.doesNotMatch(group.textContent,/~native~/);
  await click(v.find("data-filter-proxy","true"));
  assert.ok(v.find("data-model-choice",officialRow.id));
  assert.ok(!v.find("data-model-choice",same.id));
});

test("native identity changes require explicit selection and never become an automatic reviewer or fallback",async t=>{
  const [{resolveReviewerModel,sendModel}]=await loadShell("api/turn-submit.js");
  const catalog={items:[nativeRow,items[1]],recommended:nativeRow.id};
  assert.equal(sendModel({},catalog),"");
  assert.equal(sendModel({model:nativeRow.id.replace("bb22","aa22")},catalog),"");
  assert.equal(sendModel({},catalog,nativeRow.id),nativeRow.id);
  assert.equal(resolveReviewerModel(items[1].id,catalog,"","dual"),null);
  assert.equal(resolveReviewerModel(items[1].id,catalog,nativeRow.id,"dual"),nativeRow.id);
  const v=mount(t);
  v.root.render(h(StudioModelPicker,{items:[nativeRow],activeModelId:nativeRow.id,
    request:async()=>status(nativeGateway("ready"))}));
  await click(v.find("data-composer-model-trigger","true"));
  assert.equal(v.find("data-model-choice",nativeRow.id).attrs["data-sciauto-tip"],"gpt-demo");
  const trigger=v.find("data-composer-model-trigger","true");
  assert.doesNotMatch(trigger.attrs["data-sciauto-tip"],/bb2277aaaaff1188|ChatGPT Official · 本机/);
  const {officialName}= (await loadShell("../ui/local-proxy.js"))[0];
  assert.equal(officialName({...nativeRow,label:"GPT Native · 本机 Codex"}),"GPT Native");
  assert.equal(officialName({...nativeRow,label:nativeRow.id}),"gpt-demo");
});

test("native rows stay independent of proxy readiness and disappear when disabled",async t=>{
  for (const state of ["ready","disabled","login_required"]){
    const v=mount(t),events=[];
    const snap=nativeGateway(state,{localProxyStatus:"aggregation_required",localProxyModels:[officialRow]});
    v.root.render(h(StudioModelPicker,{items:[nativeRow,officialRow,items[1]],request:async()=>status(snap),
      onManageModels:()=>{},onReloadModels:()=>events.push("sync"),onChooseModel:id=>events.push(id)}));
    await click(v.find("data-composer-model-trigger","true"));
    assert.ok(!v.find("data-model-choice",officialRow.id));
    assert.ok(v.find("data-model-choice",items[1].id));
    if(state!=="ready"){
      assert.ok(!v.find("data-model-choice",nativeRow.id));
      continue;
    }
    const group=v.find("data-model-group","codex-native");
    assert.match(group.textContent,/Codex.*GPT Native/);
    assert.doesNotMatch(group.textContent,/~native~/);
    await click(v.find("data-model-choice",nativeRow.id));
    assert.equal(events.at(-1),nativeRow.id);
  }
});

function checkOfficialCapabilities(text) {
  assert.match(text,/沿用本机 Codex 的全局指令/);
  assert.match(text,/图片.*模型支持/);
  assert.match(text,/论文.*提取.*正文/);
  assert.match(text,/工具.*Skills.*MCP.*SCIAuto.*权限/);
  assert.doesNotMatch(text,/仅文本|不支持调用工具和附件/);
}
function officialGateway(state,rows=[]) {
  const official={status:state,count:state==="ready"?1:0};
  const codex={...channels[1],official};
  if (official.count) Object.assign(codex,{count:1,status:"ready"});
  return {localProxyStatus:rows.length?"ready":"empty",localProxyModels:rows,localProxyChannels:[codex]};
}

test("the default official Codex provider has specific recovery guidance, with no fabricated choices",async t=>{
  for (const [state,action] of [
    ["login_required",/登录/],["route_mismatch",/CC Switch.*路由/],["unavailable",/Codex CLI/],
    ["unsupported",/版本/],["no_models",/模型权限/],
  ]) {
    const gateway=officialGateway(state);
    const data={...status(ready),hostPairActive:true,hostGateway:gateway};
    const ui=await panel(t,data);
    const v=mount(t);
    v.root.render(h(StudioModelPicker,{items:[officialRow],request:async()=>data}));
    await click(v.find("data-composer-model-trigger","true"));
    for(const surface of [ui.card(),v.box]){
      assert.match(surface.textContent,/Codex 默认.*ChatGPT Official/);
      assert.match(surface.textContent,action);
      assert.doesNotMatch(surface.textContent,/配置渠道和模型|添加直连渠道|GPT Demo|需要密钥/);
    }
    assert.ok(!ui.find("data-ccswitch-use","true"));
    assert.ok(!v.find("data-model-choice",officialRow.id));
  }
});

test("official recovery distinguishes CLI, configuration, launch, protocol and catalogue problems",async t=>{
  for(const [state,action] of [
    ["cli_missing",/未找到 Codex CLI/],["cli_invalid",/可执行文件/],["cli_denied",/执行权限/],
    ["config_missing",/未找到.*config\.toml/],["config_invalid",/config\.toml.*格式/],
    ["config_denied",/config\.toml.*读取权限/],["launch_failed",/启动失败/],
    ["startup_timeout",/启动超时/],["catalog_timeout",/目录.*超时/],
    ["busy",/正在检测/],["protocol_error",/协议/],["cli_exited",/提前退出/],
  ]){
    const v=await panel(t,status(officialGateway(state)));
    assert.match(v.card().textContent,action,state);
    assert.ok(v.find("data-provider-refresh-live","true"));
    assert.ok(!v.find("data-ccswitch-use","true"));
    assert.doesNotMatch(v.card().textContent,/推理成功|需要密钥|配置渠道和模型/);
  }
});

test("official setup uses fixed help links and host instructions, never an automatic installation or login",async t=>{
  const focus=activateWindow(t);
  for(const [state,doc] of [["cli_missing","cli"],["login_required","auth"]]){
    const gateway=officialGateway(state);
    Object.assign(gateway.localProxyChannels[0].official,{url:"file:///private",command:"untrusted",stage:"cli"});
    const v=await panel(t,status(gateway));
    const link=v.find("data-codex-help",doc);
    assert.equal(link?.tagName,"A");
    assert.equal(link.attrs.href,"https://developers.openai.com/codex/"+doc+"/");
    assert.equal(link.attrs.target,"_blank");
    assert.match(link.attrs.rel,/noopener noreferrer/);
    assert.match(v.card().textContent,state==="cli_missing" ? /SCIAUTO_CODEX_EXE.*绝对路径/ : /codex login.*ChatGPT/);
    assert.doesNotMatch(v.card().textContent,/private|untrusted/);
    focus();await tick();
    assert.deepEqual(v.events.map(e=>e[1]),["status"]);
  }
});

test("official help can be copied when the system browser or clipboard is unavailable",async t=>{
  const writes=[],saved=Object.getOwnPropertyDescriptor(navigator,"clipboard");
  Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async url=>writes.push(url)}});
  t.after(()=>{if(saved)Object.defineProperty(navigator,"clipboard",saved);else delete navigator.clipboard;});
  const v=await panel(t,status(officialGateway("cli_missing")));
  assert.deepEqual(writes,[]);
  await click(v.find("data-copy-codex-help","cli"));
  assert.deepEqual(writes,["https://developers.openai.com/codex/cli/"]);
  assert.match(v.card().textContent,/已复制/);
  assert.ok(v.card().all().some(el=>el.attrs.role==="status" && el.textContent==="已复制链接"));
  navigator.clipboard.writeText=()=>{throw Error("private");};
  const login=await panel(t,status(officialGateway("login_required")));
  await click(login.find("data-copy-codex-help","auth"));
  assert.ok(login.card().textContent.includes("https://developers.openai.com/codex/auth/"));
  assert.doesNotMatch(login.card().textContent,/已复制|private/);
  assert.deepEqual(login.events.map(e=>e[1]),["status"]);
});

test("official diagnostics show only known metadata and clear stale failures on a deliberate recheck",async t=>{
  const gateway=officialGateway("startup_timeout"),job=Promise.withResolvers();
  Object.assign(gateway.localProxyChannels[0].official,{
    stage:"initialize",source:"npm",elapsedMs:20001,version:"0.178.0",message:"token=private",path:"C:/private",
  });
  const v=await panel(t,null,{catalogItems:[officialRow],reply:p=>p.op==="status"?status(gateway):job.promise});
  const detail=v.find("data-codex-diagnostics","true");
  assert.equal(detail?.tagName,"DETAILS");
  assert.equal(detail.attrs.open,undefined);
  assert.match(detail.textContent,/初始化.*npm.*0\.178\.0.*20001 ms/);
  assert.doesNotMatch(v.card().textContent,/private/);
  const refresh=v.find("data-provider-refresh-live","true");
  await click(refresh);
  assert.ok(refresh.disabled);
  await click(refresh);
  assert.deepEqual(v.events.map(e=>e[1]),["status","status_live"]);
  const recovered=officialGateway("ready",[officialRow]);
  Object.assign(recovered.localProxyChannels[0].official,{stage:"catalog",source:"C:/private",version:"0.9.0 token=private",elapsedMs:-123});
  job.resolve(status(recovered));await tick();await tick();
  assert.doesNotMatch(v.card().textContent,/超时|private|推理成功|-123/);
  assert.match(v.card().textContent,/1 个模型/);
  assert.ok(v.find("data-ccswitch-use","true"));
});

test("Codex proxy errors remain visible with zero official models, even alongside a working channel",async t=>{
  for(const [state,hint] of [["auth_required",/代理授权/],["unreachable",/无法连接/],["invalid_catalog",/目录格式/]]){
    for(const partial of [false,true]){
      const gateway=officialGateway("proxy_unavailable",partial?[items[0]]:[]);
      gateway.localProxyChannels[0].status=state;
      if(!partial)gateway.localProxyStatus=state;
      const v=await panel(t,status(gateway));
      assert.match(v.card().textContent,/Codex · /);
      assert.match(v.card().textContent,hint);
      assert.match(v.card().textContent,/ChatGPT Official.*代理/);
      assert.doesNotMatch(v.card().textContent,/Codex CLI|codex login/);
      assert.equal(Boolean(v.find("data-ccswitch-use","true")),partial);
    }
  }
});

test("an official login issue does not block another channel, and refreshing restores a separate official group",async t=>{
  const ui=mount(t),events=[];
  const getData=live=>status(live ? officialGateway("ready",[officialRow,items[0]]) : officialGateway("login_required",[items[0]]));
  ui.root.render(h(StudioModelPicker,{items:[officialRow,items[0]],request:async(_,p)=>getData(p.op==="status_live"),
    onManageModels:()=>{},onReloadModels:()=>events.push("sync"),onChooseModel:id=>events.push(id)}));
  await click(ui.find("data-composer-model-trigger","true"));
  assert.match(ui.box.textContent,/ChatGPT Official.*登录/);
  assert.ok(!ui.find("data-model-choice",officialRow.id));
  assert.ok(!ui.find("data-model-choice",items[0].id).disabled);
  await click(ui.find("data-refresh-model-catalog","true"));
  assert.doesNotMatch(ui.box.textContent,/登录/);
  const group=ui.find("data-model-group","ccs-codex-official");
  checkOfficialCapabilities(group.textContent);
  assert.equal(group.textContent.split("ChatGPT Official").length,2);
  assert.match(ui.find("data-model-choice",officialRow.id).textContent,/GPT Demo/);
  assert.deepEqual(events,["sync"]);
  await click(ui.find("data-model-choice",officialRow.id));
  assert.deepEqual(events,["sync",officialRow.id]);
});

test("a missing official model triggers one editable host sync even with another matching model",async t=>{
  const gateway=officialGateway("ready",[items[0],officialRow]);
  const ui=await panel(t,{...status(ready),hostPairActive:true,hostGateway:gateway});
  assert.match(ui.card().textContent,/ChatGPT Official.*1 个模型/);
  checkOfficialCapabilities(ui.card().textContent);
  assert.deepEqual(ui.events.map(row=>row[1] || row[0]),["status","refresh"]);
  assert.doesNotMatch(ui.card().textContent,/GPT Demo/);
  const v=mount(t);
  v.root.render(h(StudioModelPicker,{items:[],request:async()=>status(gateway),onReloadModels:()=>true}));
  await click(v.find("data-composer-model-trigger","true"));
  assert.match(v.box.textContent,/ChatGPT Official.*1 个模型.*会话/);
  assert.ok(!v.find("data-model-choice",officialRow.id));
});

test("the default official channel works on its own, with no duplicate status or automatic choice",async t=>{
  const gateway=officialGateway("ready",[officialRow]);
  const ui=await panel(t,status(gateway),{catalogItems:[officialRow]});
  const text=ui.card().textContent;
  assert.doesNotMatch(text,/Codex · 1 个模型|ccs-via-official|同步目录|检查聚合/);
  assert.equal(text.split("全局指令").length,2);
  assert.deepEqual(ui.events.map(e=>e[1]),["status"]);
  await click(ui.find("data-ccswitch-use","true"));
  assert.deepEqual(ui.events.at(-1),["choose",officialRow.id]);
});

test("disabled aggregation suppresses stale official channel reports",async t=>{
  const gateway={...officialGateway("ready",[officialRow]),localProxyStatus:"aggregation_required"};
  const ui=await panel(t,status(gateway));
  assert.doesNotMatch(ui.card().textContent,/ChatGPT Official|GPT Demo/);
  assert.ok(!ui.find("data-ccswitch-use","true"));
});

test("a restricted pair never shows official login details in settings or the composer",async t=>{
  const data={...status(ready),hostPairActive:true,hostPairReadOnly:true,hostGateway:officialGateway("login_required")};
  const ui=await panel(t,data);
  const v=mount(t);
  v.root.render(h(StudioModelPicker,{items:[],request:async()=>data}));
  await click(v.find("data-composer-model-trigger","true"));
  for (const surface of [ui.card(),v.box]) assert.doesNotMatch(surface.textContent,/ChatGPT Official|登录/);
});

test("per-channel results explain partial failures and preserve working choices",async t=>{
  const snap={...ready,customBaseUrl:"http://127.0.0.1:17000",localProxyChannels:channels};
  const v=await panel(t,status(snap));
  assert.match(v.card().textContent,/Claude Code · 2 个模型/);
  assert.match(v.card().textContent,/Codex · 目录为空/);
  assert.match(v.card().textContent,/Antigravity · 请检查代理授权/);
  assert.match(v.card().textContent,/Claude Desktop · 目录格式异常/);
  assert.match(v.card().textContent,/聚合/);
  await click(v.find("data-ccswitch-use","true"));
  assert.deepEqual(v.events.at(-1),["choose","p-a"]);
  const empty=await panel(t,status({localProxyStatus:"empty",localProxyChannels:channels.slice(1)}));
  assert.match(empty.card().textContent,/Codex · 目录为空/);
  assert.match(empty.card().textContent,/聚合模式/);
  assert.doesNotMatch(empty.card().textContent,/手动补充/);
  assert.ok(!empty.find("data-ccswitch-use","true"));
});

test("the paired host supplies key scopes, names and example port without choosing a key owner",async t=>{
  const backend={localProxyDefaultPort:27128,localProxyStatus:"auth_required",customKeyMasked:"abc•••xyz",
    localProxyUrl:"http://127.0.0.1:27128",apiKeyProfile:"lab",
    localProxyProfiles:[{id:"lab",label:"Lab client"},{id:"cloud-ai",label:"Cloud AI"},{id:"lab",label:"Duplicate"}],
    localProxyChannels:[{profile:"lab",status:"auth_required",count:0,error:"secret-reply"}]};
  for(const explicit of [true,false]){
    const ui=await panel(t,{...status(ready),hostGateway:backend,hostPairActive:true});
    assert.match(ui.card().textContent,/Lab client · abc•••xyz/);
    assert.match(ui.card().textContent,/Lab client · 请检查代理授权/);
    assert.match(ui.find("data-ccswitch-input","baseUrl").attrs.placeholder,/27128/);
    await setText(ui.find("data-ccswitch-input","apiKey"),"test-api-key");
    await click(ui.find("aria-label","密钥所属渠道"));
    assert.ok(ui.find("data-option-value","lab"));
    assert.equal(ui.find("data-option-value","cloud-ai")?.textContent,"Cloud AI");
    assert.ok(!ui.find("data-option-value","claude"));
    assert.doesNotMatch(ui.card().textContent,/Duplicate|undefined|secret-reply|test-api-key|15721/);
    await click(ui.find("data-option-value",explicit?"cloud-ai":""));
    await click(ui.find("data-ccswitch-action","save"));
    assert.deepEqual(ui.events.find(([,op])=>op==="configure_ccswitch")[2],
      {enabled:true,baseUrl:"",apiKey:"test-api-key",...(explicit&&{apiKeyProfile:"cloud-ai"})});
  }
});

test("legacy channel names still work without inventing a default listener or exposing response data",async t=>{
  const ui=await panel(t,status({localProxyStatus:"auth_required",localProxyDefaultPort:80000,
    localProxyChannels:[{profile:"lab",label:"Lab client",status:"empty",count:0,apiKey:"test-secret"},
      {profile:"r2",label:"Research",status:"unreachable",count:0}]}));
  assert.doesNotMatch(ui.find("data-ccswitch-input","baseUrl").attrs.placeholder,/80000|15721/);
  await setText(ui.find("data-ccswitch-input","apiKey"),"local-secret");
  await click(ui.find("aria-label","密钥所属渠道"));
  assert.equal(ui.find("data-option-value","lab")?.textContent,"Lab client");
  assert.match(ui.card().textContent,/Lab client · 目录为空.*未发布/);
  assert.match(ui.card().textContent,/Research · 无法连接/);
  assert.doesNotMatch(ui.card().textContent,/test-secret|local-secret/);
});

test("an invalid or empty scope list cannot publish secrets, default channels or guesses",async t=>{
  const ui=await panel(t,status({localProxyStatus:"auth_required",localProxyDetected:true,
    localProxyProfiles:[null,{id:"x/y",label:"Bad scope"},{id:"lab",label:"Bearer private-text"}],
    localProxyUrl:"http://127.0.0.1:18818",customKeyMasked:"unmasked-value",apiKeyProfile:"lab",
    localProxyIssues:[null,"Authorization: Bearer private-text","apiKey=private-reply"]}));
  await setText(ui.find("data-ccswitch-input","apiKey"),"local-secret");
  await click(ui.find("aria-label","密钥所属渠道"));
  assert.equal(ui.find("data-option-value","lab")?.textContent,"lab");
  assert.doesNotMatch(ui.card().textContent,/private-text|private-reply|unmasked-value|Bad scope|Claude Code|local-secret/);
  const empty=await panel(t,status({localProxyStatus:"auth_required",localProxyProfiles:[]}));
  await setText(empty.find("data-ccswitch-input","apiKey"),"local-secret");
  assert.ok(!empty.find("aria-label","密钥所属渠道"));
});

test("a pending host pair waits for the desktop instead of configuring the container's own listener",async t=>{
  const ui=await panel(t,{...status(ready),hostPairPending:true,hostPairReadOnly:true,
    hostGateway:{localProxyStatus:"pair_pending",localProxyModels:[],localProxyModelCount:0}});
  assert.match(ui.card().textContent,/配对.*未就绪.*宿主机/);
  assert.doesNotMatch(ui.card().textContent,/15721|开启聚合模式|需开启聚合模式/);
  assert.ok(ui.find("data-provider-refresh-live","true"));
  assert.ok(!ui.find("data-toggle-ccswitch-override","true"));
  assert.ok(!ui.find("data-ccswitch-use","true"));
});

test("paired bridge diagnostics distinguish repairable faults without surfacing paths, proxy secrets or fallback models",async t=>{
  for(const [code,expected] of [
    ["pair_permission",/配对.*权限.*安装/],["pair_invalid",/配对.*无效.*宿主机/],
    ["pair_expired",/配对已过期/],["pair_untrusted",/配对.*身份.*核对/],
    ["host_unreachable",/无法连接宿主机.*桥接/],["bad-fixture",/宿主机连接中断/],
  ]){
    const v=await panel(t,{...status(ready),hostPairActive:false,hostPairReadOnly:true,
      hostPairProblem:code,hostPairNotice:"private-fixture",hostGateway:{...ready,localProxyStatus:code}});
    assert.match(v.card().textContent,expected);
    assert.doesNotMatch(v.card().textContent,/private-fixture|bad-fixture|Alpha|15721|开启聚合模式/);
    assert.ok(v.find("data-provider-refresh-live","true"));
    assert.ok(!v.find("data-toggle-ccswitch-override","true"));
    assert.ok(!v.find("data-ccswitch-use","true"));
  }
});

test("declared capabilities do not turn missing listeners into non-aggregate profiles",async t=>{
  const profiles={localProxyProfiles:[{id:"next",label:"New Client"}],localProxyDetected:true};
  const ui=await panel(t,status({...profiles,localProxyStatus:"inactive"}));
  assert.match(ui.card().textContent,/未找到代理端口/);
  assert.doesNotMatch(ui.card().textContent,/需开启聚合模式/);
  const other=await panel(t,status({...profiles,localProxyStatus:"aggregation_required",
    localProxyChannels:[{profile:"next",status:"aggregation_required",count:0}]}));
  assert.match(other.card().textContent,/New Client · 需开启聚合模式/);
  assert.ok(!other.find("data-ccswitch-use","true"));
});

test("a new local key can be scoped to exactly one app and is cleared on endpoint change",async t=>{
  const v=await panel(t,status({...ready,customKeyMasked:"abc•••xyz",apiKeyProfile:"codex"}));
  const scope=()=>v.find("aria-label","密钥所属渠道"), key=()=>v.find("data-ccswitch-input","apiKey");
  assert.match(v.card().textContent,/Codex.*abc•••xyz/);
  await click(v.find("data-toggle-ccswitch-override","true"));
  assert.ok(!scope());
  await setText(key(),"local-secret");
  await click(scope());
  for(const app of ["codex","claude","claude-desktop","agy"]) assert.ok(v.find("data-option-value",app));
  for(const app of ["gemini","grokbuild"]) assert.ok(!v.find("data-option-value",app));
  await click(v.find("data-option-value","agy"));
  await setText(v.find("data-ccswitch-input","baseUrl"),"18000");
  assert.ok(!scope());
  await setText(key(),"second-secret");
  assert.match(scope().textContent,/首个/);
  await click(scope());
  await click(v.find("data-option-value","codex"));
  await click(v.find("data-ccswitch-action","save"));
  assert.deepEqual(v.events[1][2],{apiKey:"second-secret",apiKeyProfile:"codex",baseUrl:"18000",enabled:true});
  assert.doesNotMatch(v.box.textContent,/local-secret|second-secret/);
  assert.ok(!scope());
});


test("a rejected key scope shows local recovery advice without echoing backend text",async t=>{
  const v=await panel(t,null,{reply:p=>p.op==="status"?status(ready):
    {ok:false,code:"invalid_cc_profile",error:"private-error"}});
  await click(v.find("data-toggle-ccswitch-override","true"));
  await click(v.find("data-ccswitch-action","save"));
  assert.match(v.find("data-provider-banner","error").textContent,/密钥所属渠道/);
  assert.doesNotMatch(v.box.textContent,/private-error/);
  assert.deepEqual(v.events.map(e=>e[1]),["status","configure_ccswitch"]);
});

test("restricted host views omit diagnostics, private endpoint, manual entries and masked key",async t=>{
  const hostGateway={...ready,catalogOnly:true,models:[items[0]],localProxyChannels:channels,
    manualModels:[{id:"hidden-id",profile:"claude",protocol:"messages"}],customKeyMasked:"private-mask",
    suggestedModels:[recentModel]};
  const v=await panel(t,{...status(ready),hostGateway,hostPairReadOnly:true,hostPairActive:true});
  assert.doesNotMatch(v.card().textContent,/Claude Code|Gemini|15721|hidden-id|private-mask|手动补充|近期使用|lab\/recent/);
  assert.ok(!v.find("data-toggle-ccswitch-override","true"));
  assert.ok(v.find("data-ccswitch-use","true"));
});

test("long provider IDs stay searchable in full and only the visible label is abbreviated",async t=>{
  const id="ccs-codex--open-lab/"+"long-model-name-".repeat(6)+"model:latest";
  const rows=[...alternatives,{id,label:"Atlas"}];
  const data=status({localProxyStatus:"ready",localProxyModels:rows});
  const v=await panel(t,data,{catalogItems:rows});
  assert.match(v.card().textContent,/启用对应渠道/);
  await setText(v.find("aria-label","搜索代理模型"),id);
  const selected=v.find("aria-label","选择代理模型");
  assert.ok(selected.textContent.endsWith("model:latest"));
  assert.ok(selected.textContent.length<id.length);
  assert.equal(selected.attrs["data-sciauto-tip"],id);
  await click(v.find("data-ccswitch-use","true"));
  assert.deepEqual(v.events.at(-1),["choose",id]);
  v.root.render(h(StudioModelPicker,{items:rows,activeModelId:id,request:async()=>data}));
  const trigger=v.find("data-composer-model-trigger","true");
  assert.ok(trigger.attrs["data-sciauto-tip"].includes(id));
  await click(trigger);
  await setText(v.find("data-model-picker-search","true"),id);
  assert.equal(v.find("data-model-choice",id).attrs["data-sciauto-tip"],id);
});

test("a selected proxy model reaches the workbench turn without rewriting its ID",async t=>{
  const v=mount(t),calls=[];
  const snapshot={activeProject:{id:"p",role:"owner",chats:[{id:"c",title:"Chat"}]},
    session:{id:"c",model:alternatives[0].id,messages:[]},catalog:{version:"v",items:fullList}};
  const request=async (op,p)=>{
    if(op==="model-providers")return status(partial);
    if(op==="choose" || op==="send-turn")calls.push([op,p.model]);
    if(op==="choose")return {model:p.model};
    if(op==="send-turn")return {status:"done"};
    return {};
  };
  v.root.render(h(OpenWorkbenchApp,{initialSnapshot:snapshot,customRequest:request}));
  await click(v.find("data-composer-model-trigger","true"));
  await click(v.find("data-model-choice",alternatives[1].id));
  await setText(v.find("aria-label","研究指令输入框"),"check");
  await click(v.find("data-composer-send","true"));
  assert.deepEqual(calls,[["choose",alternatives[1].id],["send-turn",alternatives[1].id]]);
});

test("showing usage on demand is the only way to request the secondary ledger",async t=>{
  const v=await panel(t,status(ready));
  const more=v.box.all().find(n=>n.tagName==="DETAILS" && n.textContent.includes("用量与配额"));
  more.open=true;more.fire("toggle",{currentTarget:more});await tick();
  assert.deepEqual(v.events.map(e=>e[1]),["status","r12-quota-ledger"]);
});

test("host connection uses only authorized session entries and sync never writes or chooses",async t=>{
  const v=await panel(t,{...status({localProxyStatus:"unreachable"}),hostPairActive:true,hostGateway:ready});
  assert.match(v.card().textContent,/宿主机/);
  assert.match(v.card().textContent,/15721/);
  assert.match(v.card().textContent,/Alpha/);
  assert.doesNotMatch(v.card().textContent,/Hidden|Direct/);
  const sync=v.find("data-provider-refresh-live","true");
  sync.fire("click");sync.fire("click");await tick();await tick();
  assert.deepEqual(v.events.map(e=>e[1]||e[0]),["status","status_live","refresh"]);
  await click(v.find("data-ccswitch-use","true"));
  assert.deepEqual(v.events.at(-1),["choose","p-a"]);
});
test("a model-only grant offers authorized choices, never host editing or a synthetic proxy",async t=>{
  const gateway={catalogOnly:true,modelCount:1,models:[items[0]]};
  const data={...status(ready),hostPairActive:true,hostPairReadOnly:true,hostGateway:gateway};
  const v=await panel(t,data);
  assert.match(v.card().textContent,/宿主机授权模型/);
  assert.match(v.card().textContent,/Alpha/);
  assert.doesNotMatch(v.card().textContent,/Direct|CC Switch|15721|中断/);
  assert.ok(!v.find("data-toggle-ccswitch-override","true"));
  assert.ok(!v.box.textContent.includes("宿主机用量与配额"));
  await click(v.find("data-provider-refresh-live","true"));
  await click(v.find("data-ccswitch-use","true"));
  assert.deepEqual(v.events.map(e=>e[1]||e[0]),["status","status_live","refresh","p-a"]);
  const viewer=await panel(t,data,{writable:false});
  assert.ok(!viewer.find("data-ccswitch-use","true"));
  const empty=await panel(t,{...data,hostGateway:{catalogOnly:true,modelCount:0,models:[]}});
  assert.match(empty.card().textContent,/暂无授权模型/);
  assert.ok(!empty.find("data-ccswitch-use","true"));
  const active=await panel(t,{...data,hostGateway:ready});
  assert.ok(!active.find("data-toggle-ccswitch-override","true"));
  assert.ok(active.find("data-ccswitch-use","true"));
  v.root.render(h(GatewayComposerSummaryBar,{gateway,hostPairActive:true}));
  assert.match(v.box.textContent,/宿主机授权模型/);
  assert.ok(v.find("data-ccswitch-online","false"));
});

test("a failed catalog refresh is visible even when discovery has responded",async t=>{
  const v=await panel(t,status(ready),{onCatalogChanged:async()=>false});
  await click(v.find("data-provider-refresh-live","true"));
  assert.match(v.find("data-provider-banner","error").textContent,/未同步/);
});

test("choose a second model using the same studio selector as other settings",async t=>{
  const v=await panel(t,status(ready),{catalogItems:[items[0],{id:"hidden",label:"Second"}]});
  const select=v.find("aria-label","选择代理模型");
  assert.equal(select.attrs.role,"combobox");
  await click(select);
  await click(v.find("data-option-value","hidden"));
  await click(v.find("data-ccswitch-use","true"));
  assert.deepEqual(v.events.at(-1),["choose","hidden"]);
});
test("broken host pairing cannot surface or overwrite a container proxy",async t=>{
  const v=await panel(t,{...status(ready),hostPairActive:false,hostPairNotice:"配对中断"});
  assert.match(v.card().textContent,/宿主/);
  assert.doesNotMatch(v.card().textContent,/Alpha|15721/);
  assert.ok(!v.find("data-ccswitch-use","true"));
  assert.ok(!v.find("data-toggle-ccswitch-override","true"));
});
test("a short port saves once and shows auth recovery without exposing a secret",async t=>{
  const v=await panel(t,null,{reply:p=>p.op==="status"?status({localProxyStatus:"not_found"}):
    status({localProxyStatus:"auth_required",customBaseUrl:"http://127.0.0.1:17000"})});
  await click(v.find("data-toggle-ccswitch-override","true"));
  const input=async(name,value)=>{
    const el=v.find("data-ccswitch-input",name);el.value=value;el.fire("input");await tick();
  };
  await input("apiKey","do-not-forward");await input("baseUrl","17000");
  await click(v.find("data-ccswitch-action","save"));
  assert.deepEqual(v.events[1],["model-providers","configure_ccswitch",{enabled:true,baseUrl:"17000",apiKey:""}]);
  assert.equal(v.events.filter(e=>e[0]==="model-providers").length,2);
  assert.match(v.card().textContent,/密钥/);
  assert.doesNotMatch(v.box.textContent,/do-not-forward|已连接/);
});
test("rejected writes retain the editor and never signal success",async t=>{
  const v=await panel(t,null,{reply:p=>p.op==="status"?status(ready):{ok:false,error:"sensitive-data"}});
  await click(v.find("data-toggle-ccswitch-override","true"));
  await click(v.find("data-ccswitch-action","save"));
  assert.ok(v.find("data-provider-banner","error"));
  assert.doesNotMatch(v.box.textContent,/sensitive-data|已保存设置/);
  assert.equal(v.events.length,2);
});
test("a bridge failure during save points to the host, never to a proxy credential",async t=>{
  const v=await panel(t,null,{reply:p=>p.op==="status"?{...status(ready),hostGateway:ready,hostPairActive:true}:
    {ok:false,code:"host_unreachable",error:"private-fixture"}});
  await click(v.find("data-toggle-ccswitch-override","true"));
  await click(v.find("data-ccswitch-action","save"));
  const banner=v.find("data-provider-banner","error");
  assert.match(banner.textContent,/宿主机.*桥接/);
  assert.doesNotMatch(banner.textContent,/private-fixture|密钥/);
});
test("catalog mismatch and read-only projects never offer an unusable switch",async t=>{
  const v=await panel(t,status(ready),{catalogItems:[items[1]],writable:false});
  assert.ok(!v.find("data-ccswitch-use","true"));
  assert.ok(!v.find("data-toggle-ccswitch-override","true"));
  assert.doesNotMatch(v.card().textContent,/Hidden|Direct/);
});
test("unmatched catalog explains how to recover and reveals no unlisted model",async t=>{
  const v=await panel(t,status(ready),{catalogItems:[items[1]]});
  assert.match(v.card().textContent,/没有匹配的模型/);
  assert.doesNotMatch(v.card().textContent,/Hidden|Direct/);
  assert.ok(!v.find("data-ccswitch-use","true"));
});
test("picker opens one settings surface and returns with the draft only after an acknowledged choice",async t=>{
  const v=mount(t),calls=[];
  const snapshot={activeProject:{id:"p",role:"owner",chats:[{id:"c",title:"Chat"}]},
    session:{id:"c",model:"direct",messages:[]},catalog:{version:"v",items}};
  let accepted=false;
  v.root.render(h(OpenWorkbenchApp,{initialSnapshot:snapshot,customRequest:async (op,p)=>{
    calls.push([op,p]);if(op==="model-providers")return status(ready);
    if(op==="choose")return {model:accepted?p.model:"direct"};
    return {};
  }}));
  const draft=()=>v.find("aria-label","研究指令输入框");
  draft().value="保留草稿";draft().fire("input");await tick();
  await click(v.find("data-composer-model-trigger","true"));
  const entry=v.find("data-open-model-connect","true");
  assert.match(entry.textContent,/CC Switch/);
  await click(entry);
  assert.ok(v.find("data-workspace-surface","/settings"));
  assert.ok(!v.find("data-model-provider-modal","true"));
  await click(v.find("data-ccswitch-use","true"));
  assert.ok(v.find("data-workspace-surface","/settings"));
  accepted=true;
  await click(v.find("data-ccswitch-use","true"));
  assert.ok(!v.find("data-workspace-surface","/settings"));
  assert.equal(draft().value,"保留草稿");
  assert.deepEqual(calls.filter(([op])=>op==="choose").map(([,p])=>p.model),["p-a","p-a"]);
  assert.ok(!calls.some(([op])=>op==="send-turn"));
});

test("the active stack does not promise failover",async t=>{
  const ui=mount(t);
  ui.root.render(h(GatewayComposerSummaryBar,{gateway:{...ready,stackEnabled:true,running:true}}));
  await tick();
  assert.match(ui.box.textContent,/聚合模式/);
  assert.doesNotMatch(ui.box.textContent,/多渠道容灾/);
});

test("a published but empty Codex catalog shows the backend explanation and never implies a successful save or setup",async t=>{
  const reason="Codex · 聚合模式已开启，但本地目录返回 0 个模型。请检查已加入的渠道。";
  const data=status({localProxyStatus:"empty",localProxyDetected:true,stackEnabled:true,localProxyModels:[],
    localProxyChannels:[{profile:"codex",label:"Codex",status:"empty",count:0}],localProxyIssues:[reason]});
  const ui=await panel(t,data);
  const verify=()=>{
    assert.equal(ui.find("role","alert")?.textContent,reason);
    assert.equal(ui.card().textContent.split(reason).length,2);
    assert.doesNotMatch(ui.card().textContent,/需开启聚合|开启聚合模式|配置渠道和模型|已保存|已读取目录/);
    assert.ok(!ui.find("data-ccswitch-download","true"));
    assert.ok(!ui.find("data-ccswitch-use","true"));
    assert.ok(!ui.find("data-provider-banner","ok"));
  };
  verify();
  await click(ui.find("data-provider-refresh-live","true"));
  verify();
  await click(ui.find("data-toggle-ccswitch-override","true"));
  await click(ui.find("data-ccswitch-action","save"));
  verify();
  const view=mount(t);
  view.root.render(h(StudioModelPicker,{items:[],request:async()=>data,onManageModels:()=>{}}));
  await click(view.find("data-composer-model-trigger","true"));
  assert.equal(view.find("role","alert")?.textContent,reason);
  assert.ok(view.find("data-ccswitch-online","false"));
  assert.doesNotMatch(view.box.textContent,/开启聚合模式|接入 CC Switch 聚合模式/);
});

test("an active aggregate profile without a listener prompts a port check, including after window focus",async t=>{
  const focus=activateWindow(t);
  const inactive=status({localProxyDetected:true,localProxyStatus:"inactive",localProxyModels:[],listenPort:15721});
  const ui=await panel(t,null,{reply:p=>p.op==="status"?inactive:status(ready)});
  assert.match(ui.card().textContent,/代理.*端口/);
  assert.doesNotMatch(ui.card().textContent,/开启聚合模式|官方下载|15721/);
  assert.ok(!ui.find("data-ccswitch-use","true"));
  focus();await tick();await tick();
  assert.deepEqual(ui.events.map(e=>e[1] || e[0]),["status","status_live","refresh"]);
  assert.ok(ui.find("data-ccswitch-use","true"));
});
