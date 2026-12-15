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

test("manual proxy settings explain the single endpoint and lead back to automatic discovery",async t=>{
  for(const custom of [{customBaseUrl:"http://127.0.0.1:17000"},{customKeyMasked:"key••••"}]){
    const v=await panel(t,status({...ready,localProxySource:"custom",...custom}));
    assert.match(v.card().textContent,/仅同步.*手动.*恢复自动检测/);
    await click(v.find("data-toggle-ccswitch-override","true"));
    assert.match(v.find("data-ccswitch-action","reset").textContent,/恢复自动检测/);
    assert.deepEqual(v.events.map(e=>e[1]),["status"]);
  }
  const env=await panel(t,status({...ready,localProxySource:"custom"}));
  assert.match(env.card().textContent,/环境变量.*地址.*密钥/);
  assert.doesNotMatch(env.card().textContent,/恢复自动检测/);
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
