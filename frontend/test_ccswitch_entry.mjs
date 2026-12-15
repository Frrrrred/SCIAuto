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
  assert.equal(proxyReady({running:true,listenPort:15721}),true);
});
async function click(el) { assert.ok(el,"missing control"); el.fire("click"); await tick();await tick(); }

test("direct credentials require per-account consent before linking, trial, selection and revocation",async t=>{
  const candidate={ref:"r1",name:"Lab",app:"Codex",protocol:"openai_responses",baseUrl:"https://api.example.org/v1",models:["alpha"]};
  const active={...candidate,id:"ccref-42"};
  const mid="hub-ccref-42--alpha";
  const v=await panel(t,null,{catalogItems:[{id:mid,label:"Alpha"}],reply:p=>{
    if(p.op==="cc_list")return {ok:true,accounts:[candidate],linked:[]};
    if(p.op==="cc_attach")return {ok:true,linked:[active]};
    if(p.op==="cc_trial")return {ok:true,milliseconds:51};
    if(p.op==="cc_revoke")return {ok:true,linked:[]};
    return status(directConfig);
  }});
  assert.deepEqual(v.events.map(r=>r[1]),["status"]);
  await click(v.find("data-cc-accounts","open"));
  assert.match(v.card().textContent,/api.example.org/);
  assert.ok("disabled" in v.find("data-cc-accounts","attach").attrs);
  v.find("data-cc-accounts","consent").fire("input",{target:{checked:true}});
  await tick();
  assert.ok(!("disabled" in v.find("data-cc-accounts","attach").attrs));
  await click(v.find("data-cc-accounts","attach"));
  assert.deepEqual(v.events.find(r=>r[1]==="cc_attach")[2],{ref:"r1",models:["alpha"],protocol:"openai_responses",confirmed:true});
  assert.ok(!v.events.some(r=>r[1]==="cc_trial" || r[0]==="choose"));
  await click(v.find("data-cc-trial","ccref-42"));
  assert.deepEqual(v.events.find(r=>r[1]==="cc_trial")[2],{model:mid,confirmed:true});
  assert.match(v.card().textContent,/51 ms/);
  await click(v.find("data-cc-use","ccref-42"));
  assert.deepEqual(v.events.at(-1),["choose",mid]);
  await click(v.find("data-cc-revoke","ccref-42"));
  assert.deepEqual(v.events.find(r=>r[1]==="cc_revoke")[2],{id:"ccref-42"});
  assert.ok(!v.find("data-cc-use","ccref-42"));
});

test("paired and read-only panels cannot start local credential grants",async t=>{
  const a=await panel(t,status(directConfig),{writable:false});
  assert.ok(!a.find("data-cc-accounts","open"));
  const b=await panel(t,{...status(directConfig),hostPairActive:true,hostGateway:directConfig});
  assert.ok(!b.find("data-cc-accounts","open"));
});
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

test("the official installer page leads back to one local discovery without choosing a model",async t=>{
  const focus=activateWindow(t);
  const missing=status({installed:true,localProxyDetected:false,localProxyStatus:"not_found"});
  const v=await panel(t,null,{reply:p=>p.op==="status"?missing:status(ready)});
  const download=v.find("data-ccswitch-download","true");
  assert.equal(download?.tagName,"A");
  assert.equal(download.attrs.href,"https://github.com/farion1231/cc-switch/releases/latest");
  assert.equal(download.attrs.target,"_blank");
  assert.match(download.attrs.rel,/noreferrer/);
  assert.match(v.card().textContent,/开启本地代理.*自动检测/);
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
  assert.match(v.card().textContent,/配置渠道和模型/);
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
test("host direct mode lists app configurations without implying a discovered URL or usable models",async t=>{
  const v=await panel(t,{...status(ready),hostPairActive:true,hostGateway:directConfig});
  const text=v.card().textContent;
  assert.match(text,/宿主机/);
  assert.match(text,/Claude Code.*直连.*4 个供应商/);
  assert.match(text,/Codex.*直连.*5 个供应商/);
  assert.match(text,/DeepSeek Harness.*独立客户端/);
  assert.doesNotMatch(text,/DeepSeek Harness.*1 个供应商/);
  assert.match(text,/官方登录.*API 密钥/);
  assert.match(text,/「路由」.*无需聚合/);
  assert.doesNotMatch(text,/15721|未检测到|手动补充|个模型|在线/);
  assert.ok(!v.find("data-ccswitch-use","true"));
  await click(v.find("data-ccswitch-open-direct","true"));
  const input=key=>v.find("data-provider-input",key);
  for(const k of ["name","baseUrl","apiKey","manualModels"])assert.equal(input(k).value,"");
  assert.match(v.find("data-fallback-provider-form","true").textContent,/当前 SCIAuto/);
  await click(v.find("data-provider-protocol","openai_compatible"));
  assert.equal(input("baseUrl").value,"");
  assert.ok(v.find("data-provider-action","probe").disabled);
  await setText(input("baseUrl"),"https://example.invalid/v1");
  await setText(input("apiKey"),"draft");
  await click(v.find("data-toggle-fallback-drawer","true"));
  await click(v.find("data-ccswitch-open-direct","true"));
  assert.equal(input("apiKey").value,"draft");
  assert.equal(input("baseUrl").value,"https://example.invalid/v1");
  assert.deepEqual(v.events,[["model-providers","status",{}]]);
  await click(v.find("data-toggle-ccswitch-override","true"));
  assert.doesNotMatch(v.card().textContent,/手动补充代理模型/);
});

test("profile hints need a manual choice and never bring in accounts or endpoints",async t=>{
  const gateway={...directConfig,localModelHints:[{profile:"claude",id:"lab/alpha"}]};
  const v=await panel(t,{...status(ready),hostPairActive:true,hostGateway:gateway});
  assert.match(v.card().textContent,/开始路由/);
  assert.match(v.card().textContent,/官方订阅/);
  assert.ok(!v.find("data-cc-model-hint","lab/alpha"));
  await click(v.find("data-ccswitch-open-direct","true"));
  await click(v.find("data-provider-protocol","openai_responses"));
  const input=key=>v.find("data-provider-input",key);
  assert.equal(input("manualModels").value,"");
  await setText(input("manualModels"),"previous");
  await click(v.find("data-cc-model-hint","lab/alpha"));
  assert.equal(input("manualModels").value,"previous, lab/alpha");
  assert.equal(input("apiKey").value,"");
  assert.equal(input("baseUrl").value,"");
  assert.deepEqual(v.events,[["model-providers","status",{}]]);
});

test("unchecking a model hint wins over manual input and clearing every pick never imports all models",async t=>{
  const v=await panel(t,null,{reply:p=>p.op==="probe"
    ? {ok:true,models:[{slug:"only-a"},{slug:"only-b"}]}:status(directConfig)});
  await click(v.find("data-ccswitch-open-direct","true"));
  await click(v.find("data-provider-protocol","openai_responses"));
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
  assert.equal(args.inFailoverQueue,false);
});

test("inactive profiles do not allege direct routing and mixed profiles preserve the working proxy",async t=>{
  const inactive={...directConfig,localProxyStatus:"inactive",localProxyProfiles:[
    {profile:"dsh",label:"DeepSeek Harness",mode:"client",providerCount:1}]};
  const v=await panel(t,status(inactive));
  assert.match(v.card().textContent,/代理未启用/);
  assert.match(v.card().textContent,/DeepSeek Harness/);
  assert.doesNotMatch(v.card().textContent,/15721|未检测到|手动补充|直连模式/);
  const mixed=await panel(t,status({...directConfig,...ready}));
  assert.match(mixed.card().textContent,/Claude Code.*直连/);
  assert.match(mixed.card().textContent,/15721/);
  assert.doesNotMatch(mixed.card().textContent,/代理未启用/);
  await click(mixed.find("data-ccswitch-use","true"));
  assert.deepEqual(mixed.events.at(-1),["choose","p-a"]);
});

test("direct profile actions and host details respect permissions, stale reads and existing edits",async t=>{
  const pair={...status(ready),hostPairActive:true,hostGateway:directConfig};
  for (const v of [
    await panel(t,{...pair,hostPairReadOnly:true}),
    await panel(t,status(directConfig),{writable:false}),
    await panel(t,{...status(directConfig),hostPairNotice:"offline"}),
  ]) {
    assert.ok(!v.find("data-ccswitch-open-direct","true"));
    assert.doesNotMatch(v.card().textContent,/Claude Code|DeepSeek Harness|15721/);
  }
  const editing=await panel(t,{...pair,customProviders:[{id:"keep",name:"Untouched"}]});
  await click(editing.find("data-edit-provider","keep"));
  assert.ok(!editing.find("data-ccswitch-open-direct","true"));
  assert.equal(editing.find("data-provider-input","name").value,"Untouched");
  const stale=await panel(t,null,{reply:p=>p.op==="status"?pair:{ok:false}});
  await click(stale.find("data-provider-refresh-live","true"));
  assert.ok(!stale.find("data-ccswitch-open-direct","true"));
});

test("a saved independent provider can retry a rejected catalog sync without resaving the key",async t=>{
  let synced=0;
  const v=await panel(t,null,{reply:p=>p.op==="save"
    ? {ok:true,provider:{id:"fresh",name:"Fresh",models:[{slug:"m"}]}}
    : status(directConfig),onCatalogChanged:()=>++synced>1});
  await click(v.find("data-ccswitch-open-direct","true"));
  await click(v.find("data-provider-protocol","openai_compatible"));
  await setText(v.find("data-provider-input","baseUrl"),"https://example.invalid/v1");
  await click(v.find("data-provider-action","save"));
  assert.match(v.box.textContent,/已保存.*模型列表未同步/);
  assert.ok(!v.find("data-quick-switch-saved-model","hub-fresh--m"));
  await click(v.find("data-direct-retry-catalog","true"));
  assert.equal(synced,2);
  assert.deepEqual(v.events.map(e=>e[1]),["status","save","status"]);
  assert.doesNotMatch(v.box.textContent,/模型列表未同步/);
  await click(v.find("data-ccswitch-open-direct","true"));
  assert.equal(v.find("data-provider-input","baseUrl").value,"");
});

test("a direct setup opened from the standalone modal starts with no implied API endpoint",async t=>{
  const v=await panel(t,status(directConfig),{catalogItems:undefined});
  await click(v.find("data-ccswitch-open-direct","true"));
  assert.equal(v.find("data-provider-input","baseUrl").value,"");
  assert.ok(v.find("data-provider-action","save").disabled);
  await setText(v.find("data-provider-input","baseUrl"),"https://host.invalid");
  assert.ok(v.find("data-provider-action","save").disabled);
  await click(v.find("data-provider-protocol","anthropic_compatible"));
  assert.ok(!v.find("data-provider-action","save").disabled);
});

test("older missing snapshots suppress placeholder ports while explicit endpoints remain visible",async t=>{
  const old=await panel(t,status({localProxyStatus:"not_found",listenPort:15721,localProxyUrl:ready.localProxyUrl}));
  assert.doesNotMatch(old.card().textContent,/15721/);
  const disabled=await panel(t,status({...directConfig,localProxyStatus:"disabled",customBaseUrl:"http://127.0.0.1:18888",localProxyUrl:""}));
  assert.match(disabled.card().textContent,/已停用/);
  assert.equal(disabled.find("data-ccswitch-input","baseUrl").value,"http://127.0.0.1:18888");
  assert.ok(!disabled.find("data-ccswitch-open-direct","true"));
});
test("the picker distinguishes usable independent models from configured providers with no proxy",async t=>{
  const v=mount(t);
  for (const localProxyStatus of ["direct","inactive"]) {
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
  v.root.render(h(StudioModelPicker,{items,request:async()=>status(ready),onManageModels:()=>{},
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
const partial={localProxyStatus:"ready",localProxyModels:fullList,localProxyIssues:["Gemini · 请检查代理授权"]};
async function setText(el,value){
  assert.ok(el,"missing input");
  el.value=value;el.fire("input");await tick();
}

test("settings search all published models by label or exact ID and keep partial results usable",async t=>{
  const v=await panel(t,status(partial),{catalogItems:fullList});
  assert.match(v.card().textContent,/Gemini · 请检查代理授权/);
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
  {profile:"gemini",label:"Gemini",status:"auth_required",count:0},
  {profile:"claude-desktop",label:"Claude Desktop",status:"invalid_catalog",count:0},
];

test("per-channel results explain partial failures and preserve working choices",async t=>{
  const snap={...ready,customBaseUrl:"http://127.0.0.1:17000",localProxyChannels:channels};
  const v=await panel(t,status(snap));
  assert.match(v.card().textContent,/Claude Code · 2 个模型/);
  assert.match(v.card().textContent,/Codex · 目录为空/);
  assert.match(v.card().textContent,/Gemini · 请检查代理授权/);
  assert.match(v.card().textContent,/Claude Desktop · 目录格式异常/);
  assert.match(v.card().textContent,/聚合/);
  await click(v.find("data-ccswitch-use","true"));
  assert.deepEqual(v.events.at(-1),["choose","p-a"]);
  const empty=await panel(t,status({localProxyStatus:"empty",localProxyChannels:channels.slice(1)}));
  assert.match(empty.card().textContent,/Codex · 目录为空/);
  assert.match(empty.card().textContent,/手动补充/);
  assert.ok(!empty.find("data-ccswitch-use","true"));
});

test("proxy-only manual entries bind each ID to one supported route and never send test prompts",async t=>{
  const v=await panel(t,status({...ready,manualModels:[]}));
  await click(v.find("data-toggle-ccswitch-override","true"));
  assert.match(v.card().textContent,/手动补充.*未验证/);
  assert.match(v.card().textContent,/不要填.*上游/);
  await click(v.find("data-ccswitch-action","add-model"));
  const save=()=>v.find("data-ccswitch-action","save");
  assert.ok(save().disabled);
  await click(v.find("aria-label","代理协议 1"));
  await click(v.find("data-option-value","codex:responses"));
  await setText(v.find("aria-label","代理模型 ID 1"),"  lab/query:next  ");
  assert.ok(!save().disabled);
  await click(save());
  assert.deepEqual(v.events,[["model-providers","status",{}],
    ["model-providers","configure_ccswitch",{enabled:true,baseUrl:"",apiKey:"",
      manualModels:[{profile:"codex",protocol:"responses",id:"lab/query:next"}]}],["refresh"]]);
});

test("remove or correct stored entries without leaking edits to other channels",async t=>{
  const saved={profile:"claude-desktop",protocol:"messages",id:"original"};
  const v=await panel(t,status({...ready,manualModels:[saved]}));
  await click(v.find("data-toggle-ccswitch-override","true"));
  assert.match(v.find("aria-label","代理协议 1").textContent,/Claude Desktop/);
  await click(v.find("data-ccswitch-action","add-model"));
  await setText(v.find("aria-label","代理模型 ID 2"),"with space");
  assert.ok(v.find("data-ccswitch-action","save").disabled);
  await click(v.find("aria-label","移除代理模型 2"));
  await click(v.find("aria-label","移除代理模型 1"));
  await click(v.find("data-ccswitch-action","save"));
  assert.deepEqual(v.events[1][2].manualModels,[]);
});

test("duplicate IDs within an app, invalid IDs and cross-endpoint saves are handled explicitly",async t=>{
  const gemini={profile:"gemini",protocol:"gemini",id:"models/lab-1"};
  const v=await panel(t,status({...ready,manualModels:[gemini]}));
  await click(v.find("data-toggle-ccswitch-override","true"));
  await setText(v.find("data-ccswitch-input","baseUrl"),"18002");
  assert.match(v.card().textContent,/手动模型.*新地址/);
  assert.match(v.find("data-ccswitch-action","reset").textContent,/清除.*手动模型/);
  await click(v.find("data-ccswitch-action","add-model"));
  const id=()=>v.find("aria-label","代理模型 ID 2"), save=()=>v.find("data-ccswitch-action","save");
  await setText(id(),"lab-1");
  assert.ok(!save().disabled);
  await click(v.find("aria-label","代理协议 2"));
  await click(v.find("data-option-value","gemini:gemini"));
  assert.ok(save().disabled);
  assert.match(v.card().textContent,/重复/);
  await setText(id(),"x".repeat(385));assert.ok(save().disabled);
  await setText(id(),"valid-model");assert.ok(!save().disabled);
  await click(save());
  assert.deepEqual(v.events[1][2],{baseUrl:"18002",apiKey:"",enabled:true,
    manualModels:[gemini,{profile:"gemini",protocol:"gemini",id:"valid-model"}]});
});

test("a new local key can be scoped to exactly one app and is cleared on endpoint change",async t=>{
  const v=await panel(t,status({...ready,customKeyMasked:"abc•••xyz",apiKeyProfile:"codex"}));
  const scope=()=>v.find("aria-label","密钥所属渠道"), key=()=>v.find("data-ccswitch-input","apiKey");
  assert.match(v.card().textContent,/Codex.*abc•••xyz/);
  await click(v.find("data-toggle-ccswitch-override","true"));
  assert.ok(!scope());
  await setText(key(),"local-secret");
  await click(scope());
  for(const app of ["codex","claude","claude-desktop","gemini","agy","grokbuild"]) assert.ok(v.find("data-option-value",app));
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

test("Antigravity and Grok Build manual records preserve their wire protocols",async t=>{
  const v=await panel(t,status(ready));
  await click(v.find("data-toggle-ccswitch-override","true"));
  const rows=[
    {profile:"agy",protocol:"gemini",id:"lab-v1"},
    {profile:"agy",protocol:"chat",id:"lab/llm-v2"},
    {profile:"grokbuild",protocol:"responses",id:"other"},
  ];
  for(const [i,{profile,protocol,id}] of rows.entries()){
    await click(v.find("data-ccswitch-action","add-model"));
    await click(v.find("aria-label","代理协议 "+(i+1)));
    await click(v.find("data-option-value",profile+":"+protocol));
    await setText(v.find("aria-label","代理模型 ID "+(i+1)),id);
  }
  await click(v.find("data-ccswitch-action","save"));
  assert.deepEqual(v.events[1][2].manualModels,rows);
});

test("manual routes stay explicitly unverified and stale bindings explain how to reconnect even when empty",async t=>{
  const manualModels=[{profile:"codex",protocol:"responses",id:"lab-v2"}];
  const configured=await panel(t,status({...ready,manualModels}));
  assert.match(configured.card().textContent,/手动模型未验证/);
  assert.doesNotMatch(configured.card().textContent,/已读取 2 个模型/);
  const stale=await panel(t,status({localProxyStatus:"empty",manualModels,
    localProxyIssues:["Codex · 端口已变更，请重新保存手动模型"]}));
  assert.match(stale.card().textContent,/端口已变更，请重新保存/);
  assert.ok(!stale.find("data-ccswitch-use","true"));
});

test("a manual-only proxy allows an explicit choice without reporting a confirmed connection",async t=>{
  const model={id:"ccs-via-responses--lab/test",label:"lab/test · 手动"};
  const snap={localProxyStatus:"manual",localProxyModels:[model],
    localProxyChannels:[{profile:"codex",label:"Codex",status:"manual",count:1}]};
  const v=await panel(t,status(snap),{catalogItems:[model]});
  assert.equal(proxyReady(snap),false);
  assert.match(v.card().textContent,/手动 · 未验证/);
  assert.match(v.card().textContent,/Codex · 手动 · 未验证.*1 个模型/);
  assert.doesNotMatch(v.card().textContent,/已读取|已连接|在线/);
  assert.ok(!v.card().all().some(el=>/\bis-ok\b/.test(el.attrs.class || el.className || "")));
  await click(v.find("data-ccswitch-use","true"));
  assert.deepEqual(v.events.at(-1),["choose",model.id]);
  v.root.render(h(GatewayComposerSummaryBar,{gateway:snap}));
  assert.ok(v.find("data-ccswitch-online","false"));
  assert.match(v.box.textContent,/手动 · 未验证/);
  const retry=await panel(t,status(snap),{catalogItems:[model],onCatalogChanged:async()=>false});
  await click(retry.find("data-provider-refresh-live","true"));
  assert.ok(retry.find("data-provider-retry-catalog","true"));
  assert.ok(!retry.find("data-ccswitch-use","true"));
});

test("Gemini and Antigravity generation entries accept the same model IDs and effort suffix",async t=>{
  for(const profile of ["gemini","agy"]){
    const v=await panel(t,status({...ready,manualModels:[{profile,protocol:"gemini",id:"models/engine@effort-high"}]}));
    await click(v.find("data-toggle-ccswitch-override","true"));
    const save=()=>v.find("data-ccswitch-action","save");
    assert.ok(!save().disabled);
    for(const bad of ["models/_invalid","models/other/model","@effort-default"]) {
      await setText(v.find("aria-label","代理模型 ID 1"),bad);
      assert.ok(save().disabled);
    }
    await setText(v.find("aria-label","代理模型 ID 1"),"engine:2@effort-low");
    assert.ok(!save().disabled);
  }
});

const recentModel={profile:"codex",protocol:"responses",id:"lab/recent:small",binding:"abc1".repeat(16)};
test("recent IDs fill drafts only, both with and without a published directory",async t=>{
  for(const gateway of [ready,{localProxyStatus:"empty"},{localProxyStatus:"invalid_catalog"}]){
    const v=await panel(t,status({...gateway,suggestedModels:[{...recentModel,unused:"secret-field"}]}));
    assert.match(v.card().textContent,/连接设置.*近期使用/);
    assert.doesNotMatch(v.card().textContent,/lab\/recent|abc1|secret-field/);
    assert.ok(!v.find("data-ccswitch-suggestion","0"));
    await click(v.find("data-toggle-ccswitch-override","true"));
    assert.match(v.card().textContent,/近期使用 · 待确认/);
    assert.match(v.card().textContent,/可能已失效.*核对模型与协议.*保存后/);
    assert.match(v.card().textContent,/Codex · Responses.*lab\/recent:small/);
    assert.doesNotMatch(v.card().textContent,/abc1|secret-field/);
    await click(v.find("data-ccswitch-suggestion","0"));
    assert.equal(v.find("aria-label","代理模型 ID 1").value,recentModel.id);
    assert.match(v.find("aria-label","代理协议 1").textContent,/Codex · Responses/);
    assert.ok(v.find("data-ccswitch-suggestion","0").disabled);
    assert.deepEqual(v.events,[["model-providers","status",{}]]);
    await click(v.find("data-ccswitch-action","save"));
    assert.deepEqual(v.events,[["model-providers","status",{}],["model-providers","configure_ccswitch",
      {enabled:true,apiKey:"",baseUrl:"",manualModels:[recentModel]}],["refresh"]]);
  }
});

test("changing the proxy address drops old suggestions and their draft bindings, not regular edits",async t=>{
  const original={profile:"claude",protocol:"messages",id:"manual-entry"};
  const v=await panel(t,status({...ready,manualModels:[original],suggestedModels:[recentModel]}));
  await click(v.find("data-toggle-ccswitch-override","true"));
  await click(v.find("data-ccswitch-suggestion","0"));
  await setText(v.find("data-ccswitch-input","baseUrl"),"12341");
  assert.ok(!v.find("data-ccswitch-suggestion","0"));
  assert.ok(!v.find("aria-label","代理模型 ID 2"));
  assert.doesNotMatch(v.card().textContent,/lab\/recent|abc1/);
  await click(v.find("data-ccswitch-action","save"));
  assert.deepEqual(v.events[1][2],{enabled:true,apiKey:"",baseUrl:"12341",manualModels:[original]});
});

test("pending bindings follow same-app protocol corrections but never move to other apps or IDs",async t=>{
  for (const [route,id,bound] of [["codex:chat",recentModel.id,true],["claude:messages",recentModel.id,false],
      ["codex:responses","a-new-model",false]]) {
    const v=await panel(t,status({...ready,suggestedModels:[recentModel]}));
    await click(v.find("data-toggle-ccswitch-override","true"));
    await click(v.find("data-ccswitch-suggestion","0"));
    await click(v.find("aria-label","代理协议 1"));
    await click(v.find("data-option-value",route));
    await setText(v.find("aria-label","代理模型 ID 1"),id);
    await click(v.find("data-ccswitch-action","save"));
    const [profile,protocol]=route.split(":");
    assert.deepEqual(v.events[1][2].manualModels,[{profile,protocol,id,...(bound?{binding:recentModel.binding}:{})}]);
  }
});

test("stored routes stay pinned on key or address changes, including when a recent draft is discarded",async t=>{
  const first={profile:"claude",protocol:"messages",id:"lab/first"};
  const second={profile:"codex",protocol:"responses",id:"lab/second"};
  const manualBindings={claude:"e1".repeat(32),codex:"f2".repeat(32)};
  const gateway={...ready,manualModels:[first,second],manualBindings,suggestedModels:[recentModel]};
  for(const name of ["apiKey","baseUrl"]){
    const v=await panel(t,status(gateway));
    await click(v.find("data-toggle-ccswitch-override","true"));
    if(name==="baseUrl") await click(v.find("data-ccswitch-suggestion","0"));
    await setText(v.find("data-ccswitch-input",name),name==="baseUrl"?"18081":"local-key");
    if(name==="baseUrl") assert.match(v.card().textContent,/先移除.*手动模型.*新地址.*重新添加/);
    assert.doesNotMatch(v.card().textContent,/e1e1|f2f2|local-key/);
    await click(v.find("data-ccswitch-action","save"));
    assert.deepEqual(v.events[1][2].manualModels,[{...first,binding:manualBindings.claude},{...second,binding:manualBindings.codex}]);
  }
});

test("saved bindings survive same-app protocol and whitespace changes, never an actual ID or app edit",async t=>{
  const entry={profile:"codex",protocol:"responses",id:"lab/known"};
  const binding="e4".repeat(32);
  for(const [route,id,pinned] of [["codex:chat"," lab/known ",true],["claude:messages",entry.id,false],
    ["codex:responses","lab/changed",false]]){
    const v=await panel(t,status({...ready,manualModels:[entry],manualBindings:{codex:binding}}));
    await click(v.find("data-toggle-ccswitch-override","true"));
    await click(v.find("aria-label","代理协议 1"));
    await click(v.find("data-option-value",route));
    await setText(v.find("aria-label","代理模型 ID 1"),id);
    await click(v.find("data-ccswitch-action","save"));
    const [profile,protocol]=route.split(":");
    assert.deepEqual(v.events[1][2].manualModels,[{profile,protocol,id:id.trim(),...(pinned?{binding}:{})}]);
  }
});

test("a missing or malformed route stamp cannot silently rebind a stored ID",async t=>{
  const entry={profile:"codex",protocol:"responses",id:"lab/known"};
  for(const manualBindings of [{},{codex:"invalid-binding"}]){
    const v=await panel(t,status({...ready,manualModels:[entry],manualBindings}));
    await click(v.find("data-toggle-ccswitch-override","true"));
    assert.ok(v.find("data-ccswitch-action","save").disabled);
    assert.match(v.card().textContent,/移除过期项并保存/);
    assert.doesNotMatch(v.card().textContent,/invalid-binding/);
    await click(v.find("aria-label","移除代理模型 1"));
    await click(v.find("data-ccswitch-action","save"));
    assert.deepEqual(v.events[1][2].manualModels,[]);
  }
});

test("stale routes and invalid entries show local recovery advice without replaying or echoing backend text",async t=>{
  for (const [code,expected] of [["stale_cc_route",/供应商或端口.*移除过期项并保存.*核对新渠道后重新添加/],
    ["invalid_cc_model",/手动模型.*协议.*ID/],["invalid_cc_profile",/密钥所属渠道/]]) {
    const v=await panel(t,null,{reply:p=>{
      if (p.op==="status") return status({...ready,suggestedModels:[recentModel]});
      if (code==="invalid_cc_profile") return {ok:false,code,error:"private-error"};
      throw Object.assign(new Error("private-error"),{code});
    }});
    await click(v.find("data-toggle-ccswitch-override","true"));
    await click(v.find("data-ccswitch-suggestion","0"));
    await click(v.find("data-ccswitch-action","save"));
    assert.match(v.find("data-provider-banner","error").textContent,expected);
    assert.doesNotMatch(v.box.textContent,/private-error|abc1/);
    assert.deepEqual(v.events.map(e=>e[1]),["status","configure_ccswitch"]);
  }
});

test("manual rows never source a binding from untrusted inline fields",async t=>{
  const v=await panel(t,status({localProxyStatus:"empty",manualModels:[{...recentModel,pending:true}]}));
  assert.match(v.card().textContent,/非聚合.*连接设置.*手动补充/);
  await click(v.find("data-toggle-ccswitch-override","true"));
  await click(v.find("data-ccswitch-action","save"));
  const {id,profile,protocol}=recentModel;
  assert.deepEqual(v.events[1][2].manualModels,[{profile,protocol,id}]);
});

test("the recent list is bounded and rejects malformed bindings and unsupported routes",async t=>{
  const other=Array.from({length:15},(_,i)=>({profile:"agy",protocol:"chat",id:"recent-"+i}));
  const suggestedModels=[{...recentModel,id:"wrong-key",binding:"broken"},
    {...recentModel,id:"wrong-protocol",protocol:"messages"},...other];
  const v=await panel(t,status({...ready,suggestedModels}));
  await click(v.find("data-toggle-ccswitch-override","true"));
  assert.doesNotMatch(v.card().textContent,/wrong-key|wrong-protocol|recent-12/);
  assert.ok(v.find("data-ccswitch-suggestion","11"));
  assert.ok(!v.find("data-ccswitch-suggestion","12"));
  await click(v.find("data-ccswitch-suggestion","0"));
  await click(v.find("data-ccswitch-action","save"));
  assert.deepEqual(v.events[1][2].manualModels,[other[0]]);
});

test("manually supplied models stay filterable without changing the gateway health indicator",async t=>{
  const snap={localProxyStatus:"manual",localProxyModels:[items[0]]};
  const v=mount(t);
  v.root.render(h(StudioModelPicker,{items,request:async()=>status(snap),onManageModels:()=>{}}));
  await click(v.find("data-composer-model-trigger","true"));
  await click(v.find("data-filter-proxy","true"));
  assert.ok(!v.find("data-model-choice","direct"));
  assert.ok(v.find("data-model-choice","p-a"));
  assert.ok(v.find("data-ccswitch-online","false"));
  assert.match(v.box.textContent,/手动 · 未验证/);
  await click(v.find("data-filter-proxy","true"));
  assert.ok(v.find("data-model-choice","direct"));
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
