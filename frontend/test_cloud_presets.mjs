import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{GatewayAndQuotaSettingsPanel: Panel}] = await loadShell("../ui/model-picker.js");

async function settings(t, {saved, probe} = {}) {
  const {root, box, find} = mount(t);
  const calls = [];
  const request = async (_, {op, args}) => {
    if (op === "status") return {customProviders: saved ? [saved] : []};
    if (op === "save" || op === "probe") calls.push({op, args});
    if (op === "probe") return probe?.(args) ?? {models:args.models, manualOnly:true};
    if (op === "save") return {ok:true, provider:{id:"saved", ...args}};
    return {};
  };
  root.render(h(Panel, {request}));
  await tick();
  const click = async (attr, value) => {
    const el = find("data-" + attr, value);
    assert.ok(el, attr + " " + value);
    el.fire("click");
    await tick();
  };
  const input = key => find("data-provider-input", key);
  const set = async (key, value) => { input(key).fire("input", {target:{value}}); await tick(); };
  const choose = async id => {
    await click("provider-input", "cloudPreset");
    await click("option-value", id);
  };
  if (saved) await click("edit-provider", saved.id);
  return {calls, box, input, set, choose, find, click, action:key=>click("provider-action", key)};
}

test("cloud shortcuts fill verified endpoints only and never send a request on selection", async t => {
  const ui = await settings(t);
  for (const [id, url] of Object.entries({
    deepseek:"https://api.deepseek.com",
    openai:"https://api.openai.com/v1",
    bailian:"https://dashscope.aliyuncs.com/compatible-mode/v1",
    "bailian-sg":"https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    "bailian-us":"https://dashscope-us.aliyuncs.com/compatible-mode/v1",
    "bailian-hk":"https://cn-hongkong.dashscope.aliyuncs.com/compatible-mode/v1",
    ark:"https://ark.cn-beijing.volces.com/api/v3",
    hunyuan:"https://api.hunyuan.cloud.tencent.com/v1",
    siliconflow:"https://api.siliconflow.cn/v1",
    openrouter:"https://openrouter.ai/api/v1",
    moonshot:"https://api.moonshot.cn/v1",
    bigmodel:"https://open.bigmodel.cn/api/paas/v4",
    zai:"https://api.z.ai/api/paas/v4",
  })) {
    await ui.choose(id);
    assert.equal(ui.input("baseUrl").value, url);
    assert.equal(ui.input("manualModels").value, "");
    assert.ok(ui.input("name").value);
    assert.equal(ui.find("data-provider-protocol","openai_compatible").attrs["data-active"], "true");
  }
  assert.deepEqual(ui.calls, []);
});

test("changing cloud regions clears credentials, models and stale probes without overwriting a custom label", async t => {
  const task = Promise.withResolvers();
  const ui = await settings(t, {probe:()=>task.promise});
  await ui.choose("bailian");
  await ui.set("name", "实验室");
  await ui.set("apiKey", "synthetic-key");
  await ui.set("manualModels", "manual");
  await ui.action("probe");
  await ui.choose("bailian-sg");
  task.resolve({models:[{slug:"stale"}]});
  await tick();
  assert.equal(ui.input("apiKey").value, "");
  assert.equal(ui.input("manualModels").value, "");
  assert.equal(ui.input("name").value, "实验室");
  assert.ok(!ui.find("data-probed-models-list","true"));
  assert.equal(ui.calls.length, 1);
});

const deployment = {slug:"my-deployment", label:"my-deployment → actual-1", responseModel:"actual-1"};

test("Azure requires a real resource URL and deployment, manual probe does not claim verification", async t => {
  const ui = await settings(t);
  await ui.choose("azure");
  assert.equal(ui.input("baseUrl").value, "");
  await ui.set("baseUrl", "https://wrong.invalid/openai/v1");
  assert.ok(ui.find("data-provider-action", "probe").disabled);
  await ui.set("baseUrl", "https://example.openai.azure.com/openai/v1/");
  await ui.set("apiKey", "synthetic-key");
  assert.ok(ui.find("data-provider-action", "save").disabled);
  await ui.set("manualModels", "my-deployment=actual-1");
  await ui.action("probe");
  assert.match(ui.box.textContent, /仅.*手动.*未.*验证/);
  assert.equal(ui.find("data-provider-model","my-deployment").attrs.checked,"true");
  await ui.action("save");
  assert.deepEqual(ui.calls.map(c=>c.op), ["probe","save"]);
  for (const {args} of ui.calls) {
    assert.deepEqual(args.models, [deployment]);
    assert.equal(args.protocol, "openai_compatible");
    assert.ok(!args.id);
  }
});

test("editing an existing provider cannot apply a shortcut or discard a deployment mapping on refresh", async t => {
  const ui = await settings(t, {saved:{id:"saved", name:"custom", protocol:"openai_compatible",
    baseUrl:"https://saved.invalid/v1", hasApiKey:true, models:[deployment]}});
  assert.ok(!ui.input("cloudPreset"));
  assert.ok(ui.find("data-provider-protocol","deepseek_harness").disabled);
  await ui.action("probe");
  await ui.action("save");
  assert.deepEqual(ui.calls.map(c=>c.op), ["probe","save"]);
  for (const {args} of ui.calls) {
    assert.equal(args.id,"saved");
    assert.equal(args.apiKey,"");
    assert.deepEqual(args.models,[deployment]);
  }
});

test("DeepSeek Harness has a separate key, locked URL and no model inheritance in either direction", async t => {
  const ui = await settings(t);
  await ui.choose("deepseek");
  await ui.set("apiKey","synthetic-api");
  await ui.set("manualModels","sample");
  await ui.click("provider-protocol", "deepseek_harness");
  assert.equal(ui.input("baseUrl").value, "https://api.deepseek.com/v1");
  assert.ok(ui.input("baseUrl").disabled);
  assert.equal(ui.input("apiKey").value, "");
  assert.equal(ui.input("manualModels").value, "");
  assert.match(ui.box.textContent, /宿主机.*保存.*密钥/);
  await ui.set("apiKey","synthetic-dsh");
  await ui.choose("deepseek");
  assert.equal(ui.input("apiKey").value,"");
  assert.equal(ui.input("baseUrl").value,"https://api.deepseek.com");
});

test("Harness cannot be repurposed as a direct provider and cannot join fallback", async t => {
  const ui = await settings(t, {saved:{id:"scidsh-lab", name:"Lab", protocol:"deepseek_harness",
    baseUrl:"https://api.deepseek.com/v1", hasApiKey:true, models:[{slug:"example"}]}});
  assert.ok(ui.find("data-provider-protocol","openai_compatible").disabled);
  assert.ok(!ui.input("inFailoverQueue"));
  await ui.action("save");
  assert.equal(ui.calls[0].args.protocol,"deepseek_harness");
  assert.equal(ui.calls[0].args.inFailoverQueue,false);
});

test("a manual deployment stays selected after a large listing without importing unrelated model IDs", async t => {
  const catalog = Array.from({length:32}, (_, i)=>({slug:"other-"+i}));
  const ui = await settings(t, {probe:args=>({models:[...catalog, ...args.models]})});
  await ui.choose("ark");
  await ui.set("apiKey","synthetic-key");
  for (const invalid of ["endpoint=", "one=two=three", "a=one,a=two", "bad name=other"]) {
    await ui.set("manualModels",invalid);
    assert.ok(ui.find("data-provider-action","save").disabled,invalid);
    assert.ok(ui.find("data-provider-action","probe").disabled,invalid);
  }
  await ui.set("manualModels","my-deployment = actual-1");
  await ui.action("probe");
  assert.equal(ui.find("data-provider-model","my-deployment").attrs.checked,"true");
  await ui.action("save");
  assert.deepEqual(ui.calls.at(-1).args.models,[deployment]);
});
