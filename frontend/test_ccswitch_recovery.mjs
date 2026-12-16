import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{StudioModelPicker:Picker,ModelProviderManagerPanel:Manager}]=await loadShell("../ui/model-picker.js");
const items=[{id:"proxy",label:"Proxy"},{id:"direct",label:"Direct"}];
const status=(localProxyStatus,models=[])=>({ok:true,customProviders:[],
  gateway:{localProxyStatus,localProxyModels:models}});
const ready=status("ready",[items[0]]);
const offline=status("unreachable");
const click=async el=>{assert.ok(el,"missing action");el.fire("click");await tick();await tick();};

async function picker(t,respond,sync=()=>true) {
  const ui=mount(t),calls=[];
  async function request(api,{op,project}) {
    calls.push([project,op]);
    return respond(op,project);
  }
  const show=async projectId=>{
    ui.root.render(h(Picker,{projectId,items,request,onManageModels:()=>calls.push([projectId,"settings"]),
      onReloadModels:()=>{calls.push([projectId,"sync"]);return sync();}}));
    await tick();
  };
  const trigger=()=>ui.find("data-composer-model-trigger","true");
  await show("a");await click(trigger());
  return {...ui,show,calls,trigger,refresh:()=>ui.find("data-refresh-model-catalog","true"),
    filter:()=>ui.find("data-filter-proxy","true")};
}

test("disconnected picker performs one live probe before reloading the session catalog",async t=>{
  const live=Promise.withResolvers();
  const ui=await picker(t,op=>op==="status"?offline:live.promise);
  assert.match(ui.box.textContent,/CC Switch.*无法连接/);
  const button=ui.refresh();
  button.fire("click");button.fire("click");await tick();
  assert.deepEqual(ui.calls,[["a","status"],["a","status_live"]]);
  assert.ok(ui.refresh().disabled);
  assert.match(ui.box.textContent,/检测中/);
  live.resolve(ready);await tick();await tick();
  assert.deepEqual(ui.calls,[["a","status"],["a","status_live"],["a","sync"]]);
  assert.ok(ui.filter());
  assert.ok(!ui.refresh().disabled);
});

test("an older cached model status cannot replace a completed live probe",async t=>{
  const cached=Promise.withResolvers();
  const ui=await picker(t,op=>op==="status"?cached.promise:ready);
  await click(ui.refresh());
  assert.ok(ui.filter());
  cached.resolve(offline);await tick();
  assert.ok(ui.filter());
});

test("closing or changing the picker retires a pending probe without syncing the old project",async t=>{
  for(const leave of ["close","move"]){
    const live=Promise.withResolvers();
    const ui=await picker(t,op=>op==="status"?offline:live.promise);
    await click(ui.refresh());
    if(leave==="move")await ui.show("b");
    else {await click(ui.trigger());await click(ui.trigger());}
    live.resolve(ready);await tick();await tick();
    assert.ok(!ui.filter());
    assert.ok(!ui.calls.some(([,op])=>op==="sync"));
    assert.ok(!ui.refresh().disabled);
  }
});

test("a failed picker refresh hides stale proxy filters and recovers without exposing an error payload",async t=>{
  let fail=true;
  const ui=await picker(t,op=>{
    if(fail && op==="status_live")throw Error("sensitive-detail");
    return ready;
  });
  assert.ok(ui.filter());
  await click(ui.filter());
  assert.ok(!ui.find("data-model-choice","direct"));
  await click(ui.refresh());
  assert.ok(!ui.filter());
  assert.ok(ui.find("data-model-choice","direct"));
  assert.equal(ui.refresh().textContent,"重新检测");
  assert.match(ui.find("role","alert").textContent,/重新检测/);
  assert.doesNotMatch(ui.box.textContent,/sensitive-detail/);
  fail=false;
  await click(ui.refresh());
  assert.ok(ui.filter());
  assert.ok(!ui.find("role","alert"));
});

test("an unconfirmed picker catalog disables stale options until the next successful sync",async t=>{
  let synced=false;
  const ui=await picker(t,()=>ready,()=>synced);
  await click(ui.refresh());
  assert.ok(ui.find("data-model-choice","proxy").disabled);
  assert.match(ui.find("role","alert").textContent,/未同步/);
  synced=true;
  await click(ui.refresh());
  assert.ok(!ui.find("data-model-choice","proxy").disabled);
  assert.ok(ui.filter());
});

test("broken host pairing does not sync a fallback provider and model-only grants do not prompt local setup",async t=>{
  let paired=false;
  const ui=await picker(t,()=>paired
    ? {hostPairActive:true,hostGateway:{catalogOnly:true,models:items}}
    : {...ready,hostPairNotice:"offline"});
  await click(ui.refresh());
  assert.ok(!ui.calls.some(([,op])=>op==="sync"));
  assert.match(ui.box.textContent,/宿主机连接中断/);
  paired=true;
  await click(ui.refresh());
  assert.match(ui.box.textContent,/宿主机授权模型/);
  assert.doesNotMatch(ui.box.textContent,/接入 CC Switch/);
});

test("a broken host pair hides cached host models, retains local routes, and clears diagnostics on repair",async t=>{
  let repaired=false;
  const ui=await picker(t,()=>repaired ? {...ready,hostPairActive:true,hostGateway:ready.gateway} :
    {...ready,hostPairNotice:"private-fixture",hostPairProblem:"pair_permission",
      gateway:{localProxySource:"none",models:[items[1]]},hostPairActive:false,hostPairReadOnly:true});
  assert.match(ui.box.textContent,/配对权限/);
  assert.ok(!ui.find("data-model-choice","proxy"));
  assert.ok(ui.find("data-model-choice","direct"));
  assert.doesNotMatch(ui.box.textContent,/private-fixture/);
  repaired=true;
  await click(ui.refresh());
  assert.ok(ui.find("data-model-choice","proxy"));
  assert.doesNotMatch(ui.box.textContent,/配对权限/);
  assert.equal(ui.calls.filter(([,op])=>op==="sync").length,1);
});

async function manager(t,reply,sync) {
  const ui=mount(t),calls=[];
  const request=async(api,{op})=>{calls.push(op);return reply(op);};
  const show=async(projectId="p",writable=true)=>{
    ui.root.render(h(Manager,{request,projectId,writable,catalogItems:items,onQuickSelectModel:id=>calls.push(id),
      onCatalogChanged:()=>{calls.push("sync");return sync?.();}}));
    await tick();await tick();
  };
  await show();
  return {...ui,calls,show};
}

test("an unsynced provider catalog cannot choose a stale model and retries only the catalog",async t=>{
  let synced=false;
  const ui=await manager(t,()=>ready,()=>synced);
  await click(ui.find("data-provider-refresh-live","true"));
  assert.ok(!ui.find("data-ccswitch-use","true"));
  assert.match(ui.box.textContent,/未同步/);
  const retry=ui.find("data-provider-retry-catalog","true");
  assert.ok(!ui.find("data-provider-refresh-live","true"));
  assert.match(ui.box.textContent,/待同步/);
  assert.doesNotMatch(ui.box.textContent,/请重新检测/);
  synced=true;
  retry.fire("click");retry.fire("click");await tick();await tick();
  assert.deepEqual(ui.calls,["status","status_live","sync","sync"]);
  assert.doesNotMatch(ui.box.textContent,/未同步/);
  await click(ui.find("data-ccswitch-use","true"));
  assert.equal(ui.calls.at(-1),"proxy");
});

test("authentication failures expose the editable key immediately, with no false success",async t=>{
  const auth=status("auth_required");
  const ui=await manager(t,()=>auth);
  const key=ui.find("data-ccswitch-input","apiKey");
  assert.ok(key);
  key.fire("input",{target:{value:"local-secret"}});await tick();
  await click(ui.find("data-ccswitch-action","save"));
  assert.ok(!ui.find("data-provider-banner","ok"));
  assert.match(ui.box.textContent,/密钥/);
  assert.doesNotMatch(ui.box.textContent,/local-secret/);
  await ui.show("other",false);
  assert.ok(!ui.find("data-ccswitch-input","apiKey"));
});

test("a late proxy save cannot update the next project's model list",async t=>{
  const pending=Promise.withResolvers();
  const ui=await manager(t,op=>op==="status"?offline:pending.promise);
  await click(ui.find("data-toggle-ccswitch-override","true"));
  await click(ui.find("data-ccswitch-action","save"));
  await ui.show("other");
  pending.resolve(ready);await tick();await tick();
  assert.deepEqual(ui.calls,["status","configure_ccswitch","status"]);
  assert.match(ui.box.textContent,/无法连接/);
  assert.ok(!ui.find("data-ccswitch-use","true"));
});

test("embedded pickers can refresh a supplied gateway or use a status-only bridge",async t=>{
  const catalog=mount(t),statusOnly=mount(t);
  let syncs=0;
  catalog.root.render(h(Picker,{items,gateway:ready.gateway,onManageModels:()=>{},onReloadModels:()=>{syncs++;}}));
  statusOnly.root.render(h(Picker,{items,request:async()=>ready}));
  await tick();
  for(const ui of [catalog,statusOnly]){
    await click(ui.find("data-composer-model-trigger","true"));
    await click(ui.find("data-refresh-model-catalog","true"));
    assert.ok(ui.find("data-filter-proxy","true"));
    assert.ok(!ui.find("role","alert"));
  }
  assert.equal(syncs,1);
});

test("a stale supplied snapshot cannot hide newly published aggregate models on reopen",async t=>{
  const ui=mount(t),calls=[];
  let result=status("aggregation_required");
  const request=async(api,{op})=>{calls.push(op);return result;};
  const show=rows=>ui.root.render(h(Picker,{items:rows,gateway:offline.gateway,request,onManageModels:()=>{},
    onReloadModels:()=>{calls.push("sync");show(items);}}));
  show([items[1]]);
  const toggle=()=>click(ui.find("data-composer-model-trigger","true"));
  await toggle();
  await click(ui.find("data-refresh-model-catalog","true"));
  assert.deepEqual(calls,["status","status_live"]);
  await toggle();
  result=ready;
  await toggle();
  assert.deepEqual(calls,["status","status_live","status","sync"]);
  await click(ui.find("data-filter-proxy","true"));
  assert.ok(ui.find("data-model-choice","proxy"));
  assert.ok(!ui.find("data-model-choice","direct"));
});

test("old manually supplied models cannot be selected from the aggregate card or the composer",async t=>{
  const manual={id:"manual-legacy",label:"Legacy",manual:true};
  const response=status("ready",[manual,items[0]]);
  const ui=mount(t),catalog=[...items,{id:manual.id,label:manual.label}];
  ui.root.render(h(Manager,{request:async()=>response,catalogItems:catalog,onQuickSelectModel:()=>{}}));
  await tick();await tick();
  const card=ui.find("data-ccswitch-gateway-card","true");
  assert.match(card.textContent,/共 1 个模型/);
  assert.ok(!ui.find("aria-label","搜索代理模型"));
  ui.root.render(h(Picker,{items:catalog,request:async()=>response}));
  await click(ui.find("data-composer-model-trigger","true"));
  assert.ok(!ui.find("data-model-choice",manual.id));
  assert.ok(ui.find("data-model-choice","direct"));
  await click(ui.find("data-filter-proxy","true"));
  assert.ok(ui.find("data-model-choice","proxy"));
  assert.ok(!ui.find("data-model-choice",manual.id));
});

test("non-aggregate discovery cannot refresh an old proxy catalog into the session",async t=>{
  const ui=await manager(t,()=>status("aggregation_required"));
  await click(ui.find("data-provider-refresh-live","true"));
  assert.deepEqual(ui.calls,["status","status_live"]);
  assert.ok(!ui.find("data-ccswitch-use","true"));
});

test("an added aggregate model triggers sync even if another ID still matches",async t=>{
  const second={id:"ccs-via-responses--ccs-new/demo",label:"New"};
  const ui=await picker(t,()=>status("ready",[items[0],second]));
  assert.deepEqual(ui.calls,[["a","status"],["a","sync"]]);
});

test("leaving aggregation hides previously published choices but leaves independent models",async t=>{
  const ui=mount(t);
  const older=[{id:"ccs-claude-lab--study",label:"Retired"},items[0]];
  ui.root.render(h(Picker,{items:[...older,items[1]],gateway:status("ready",older).gateway,
    request:async()=>status("aggregation_required"),onManageModels:()=>{}}));
  await click(ui.find("data-composer-model-trigger","true"));
  for (const row of older) assert.ok(!ui.find("data-model-choice",row.id));
  assert.ok(ui.find("data-model-choice","direct"));
});

test("opening settings fills a missing session once and never chooses a model automatically",async t=>{
  const ui=mount(t),calls=[];
  const request=async(api,{op})=>{calls.push(op);return ready;};
  const show=catalogItems=>ui.root.render(h(Manager,{projectId:"p",request,catalogItems,
    onCatalogChanged:()=>{calls.push("sync");show(items);return true;},onQuickSelectModel:id=>calls.push(id)}));
  show([items[1]]);await tick();await tick();
  assert.deepEqual(calls,["status","sync"]);
  assert.ok(ui.find("data-ccswitch-use","true"));
  assert.doesNotMatch(ui.box.textContent,/未同步|没有匹配的模型/);
  show(items.slice());await tick();
  assert.deepEqual(calls,["status","sync"]);
});

test("an empty versioned session remains visibly unmatched after one sync and cannot trigger a refresh loop",async t=>{
  const ui=mount(t),calls=[];
  const request=async(api,{op})=>{calls.push(op);return ready;};
  const show=()=>ui.root.render(h(Manager,{projectId:"p",request,catalogItems:[],
    onCatalogChanged:()=>{calls.push("sync");if(calls.length<4)show();return true;},onQuickSelectModel:id=>calls.push(id)}));
  show();await tick();await tick();
  assert.deepEqual(calls,["status","sync"]);
  assert.match(ui.box.textContent,/没有匹配的模型.*检测并同步/);
  assert.ok(!ui.find("data-ccswitch-use","true"));
  assert.ok(!ui.find("data-provider-banner","ok"));
  await click(ui.find("data-toggle-ccswitch-override","true"));
  await click(ui.find("data-ccswitch-action","save"));
  assert.ok(!ui.find("data-provider-banner","ok"));
  assert.deepEqual(calls,["status","sync","configure_ccswitch","sync"]);
});

test("partial settings catalogs explain the discrepancy but keep matching selections usable",async t=>{
  const ui=await manager(t,()=>status("ready",[items[0],{id:"new",label:"Private"}]));
  assert.match(ui.box.textContent,/当前会话.*1.*检测并同步/);
  assert.doesNotMatch(ui.box.textContent,/Private/);
  await click(ui.find("data-ccswitch-use","true"));
  assert.equal(ui.calls.at(-1),"proxy");
});

test("a previously synchronized session cannot claim a successful save after its new catalog turns empty",async t=>{
  const ui=mount(t),calls=[];
  const request=async(api,{op})=>{calls.push(op);return ready;};
  const show=rows=>ui.root.render(h(Manager,{projectId:"p",request,catalogItems:rows,
    onCatalogChanged:()=>{calls.push("sync");show([]);return true;},onQuickSelectModel:id=>calls.push(id)}));
  show(items);await tick();await tick();
  await click(ui.find("data-toggle-ccswitch-override","true"));
  await click(ui.find("data-ccswitch-action","save"));
  assert.deepEqual(calls,["status","configure_ccswitch","sync"]);
  assert.ok(!ui.find("data-provider-banner","ok"));
  assert.match(ui.box.textContent,/没有匹配的模型/);
  assert.doesNotMatch(ui.find("role","status").attrs.class || "",/is-ok/);
});

test("Docker settings sync the active host catalog once without selecting a model",async t=>{
  for (const readOnly of [false,true]) {
    const ui=mount(t),calls=[];
    const response={...offline,hostPairActive:true,hostPairReadOnly:readOnly,hostGateway:ready.gateway};
    const request=async(api,{op})=>{calls.push(op);return response;};
    const show=catalogItems=>ui.root.render(h(Manager,{projectId:"p",request,catalogItems,
      onCatalogChanged:()=>{calls.push("sync");show(items);return true;},onQuickSelectModel:id=>calls.push(id)}));
    show([]);await tick();await tick();
    assert.deepEqual(calls,readOnly?["status"]:["status","sync"]);
    assert.equal(Boolean(ui.find("data-ccswitch-use","true")),!readOnly);
  }
});
