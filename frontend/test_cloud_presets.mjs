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
    await click("provider-input", "protocol");
    await click("option-value", id);
  };
  if (saved) await click("edit-provider", saved.id);
  return {calls, box, input, set, choose, find, click, action:key=>click("provider-action", key)};
}

test("one interface selector starts with a blank Chat Completions endpoint, without supplier presets", async t => {
  const ui = await settings(t);
  assert.ok(!ui.input("cloudPreset"));
  assert.equal(ui.input("baseUrl").value,"");
  assert.equal(ui.input("apiKey").value,"");
  assert.equal(ui.input("name").value,"");
  assert.ok(ui.find("data-provider-action","probe").disabled);
  assert.ok(ui.find("data-provider-action","save").disabled);
  assert.match(ui.input("protocol").textContent,/Chat Completions/);
  await ui.click("provider-input","protocol");
  const options = ui.box.all().filter(e => e.attrs["data-option-value"]);
  assert.deepEqual(options.map(e=>e.attrs["data-option-value"]),
    ["openai_compatible","openai_responses","anthropic_compatible","gemini","ollama"]);
  assert.equal(options[0].attrs["data-selected"],"true");
  assert.doesNotMatch(ui.box.textContent,/DeepSeek|Azure|阿里云|OpenRouter|云平台快捷设置/);
  assert.deepEqual(ui.calls,[]);
});

test("changing API shape clears credentials, manual models and stale probes without replacing the user's endpoint", async t => {
  const task = Promise.withResolvers();
  const ui = await settings(t, {probe:()=>task.promise});
  await ui.set("baseUrl", "https://new-lab.invalid/compatible/v1");
  await ui.set("name", "实验室");
  await ui.set("apiKey", "synthetic-key");
  await ui.set("manualModels", "manual");
  await ui.action("probe");
  await ui.choose("openai_responses");
  task.resolve({models:[{slug:"stale"}]});
  await tick();
  assert.equal(ui.input("apiKey").value, "");
  assert.equal(ui.input("manualModels").value, "");
  assert.equal(ui.input("name").value, "实验室");
  assert.equal(ui.input("baseUrl").value, "https://new-lab.invalid/compatible/v1");
  assert.ok(!ui.find("data-probed-models-list","true"));
  assert.equal(ui.calls.length, 1);
});

const deployment = {slug:"my-deployment", label:"my-deployment → actual-1", responseModel:"actual-1"};

test("an unlisted vendor's deployment alias can be added without claiming a successful test", async t => {
  const ui = await settings(t);
  await ui.set("baseUrl", "https://new-lab.invalid/model-gateway/v1/chat/completions");
  await ui.set("apiKey", "synthetic-key");
  await ui.set("manualModels", "my-deployment=actual-1");
  await ui.action("probe");
  assert.match(ui.box.textContent, /仅.*手动.*未.*验证/);
  assert.equal(ui.find("data-provider-model","my-deployment").attrs.checked,"true");
  await ui.action("save");
  assert.deepEqual(ui.calls.map(c=>c.op), ["probe","save"]);
  for (const {args} of ui.calls) {
    assert.deepEqual(args.models, [deployment]);
    assert.equal(args.protocol, "openai_compatible");
    assert.equal(args.baseUrl, "https://new-lab.invalid/model-gateway/v1/chat/completions");
    assert.ok(!args.id);
  }
});

test("editing an existing provider cannot apply a shortcut or discard a deployment mapping on refresh", async t => {
  const ui = await settings(t, {saved:{id:"saved", name:"custom", protocol:"openai_compatible",
    baseUrl:"https://saved.invalid/v1", hasApiKey:true, models:[deployment]}});
  assert.ok(!ui.input("cloudPreset"));
  assert.match(ui.input("protocol").textContent,/Chat Completions/);
  await ui.action("probe");
  await ui.action("save");
  assert.deepEqual(ui.calls.map(c=>c.op), ["probe","save"]);
  for (const {args} of ui.calls) {
    assert.equal(args.id,"saved");
    assert.equal(args.apiKey,"");
    assert.deepEqual(args.models,[deployment]);
  }
});

test("OpenAI-compatible local URLs allow empty credentials for Chat and Responses only on loopback", async t => {
  const ui = await settings(t);
  for (const protocol of ["openai_compatible","openai_responses"]) {
    if (protocol !== "openai_compatible") await ui.choose(protocol);
    for (const host of ["localhost","127.0.0.1","[::1]"]) {
      await ui.set("baseUrl","http://"+host+":8080/v1");
      assert.match(ui.box.textContent,/API Key（本机.*可留空/);
    }
    for (const host of ["localhost.invalid","host.docker.internal","127.0.0.1@cloud.invalid"]) {
      await ui.set("baseUrl","https://"+host+"/v1");
      assert.doesNotMatch(ui.box.textContent,/API Key（本机.*可留空/);
    }
  }
  await ui.set("baseUrl","http://localhost:9999/v1");
  await ui.set("manualModels","@campus/test-1+2=actual-1@v2");
  assert.ok(!ui.find("data-provider-action","save").disabled);
  await ui.action("save");
  assert.equal(ui.calls.length,1);
  const {args} = ui.calls[0];
  assert.equal(args.apiKey,"");
  assert.equal(args.protocol,"openai_responses");
  assert.equal(args.models[0].slug,"@campus/test-1+2");
  assert.equal(args.models[0].responseModel,"actual-1@v2");
  assert.equal(args.baseUrl,"http://localhost:9999/v1");
});

test("alternative protocols never prefill credentials or contact a service on selection", async t => {
  const ui = await settings(t);
  for (const protocol of ["openai_responses","anthropic_compatible","gemini","ollama"]) {
    await ui.choose(protocol);
    assert.equal(ui.input("baseUrl").value,"");
    if (protocol==="ollama") assert.ok(!ui.input("apiKey"));
    else assert.equal(ui.input("apiKey").value,"");
  }
  assert.deepEqual(ui.calls,[]);
});

test("manual model IDs are validated consistently for a Responses deployment", async t => {
  const ui = await settings(t);
  await ui.set("baseUrl","https://lab.invalid/v1/responses");
  await ui.set("apiKey","fake");
  await ui.choose("openai_responses");
  await ui.set("manualModels","@account/model-1+2=target/../bad");
  assert.ok(ui.find("data-provider-action","save").disabled);
  await ui.set("manualModels","@account/model-1+2=actual@2026");
  assert.ok(!ui.find("data-provider-action","save").disabled);
  assert.deepEqual(ui.calls,[]);
});

test("editing a manual alias after a probe cannot save both old and new model names", async t => {
  const ui = await settings(t);
  await ui.set("baseUrl","https://lab.invalid/v1");
  await ui.set("apiKey","fake");
  await ui.set("manualModels","old=returned-model");
  await ui.action("probe");
  await ui.set("manualModels","new=returned-model");
  await ui.action("save");
  assert.deepEqual(ui.calls.at(-1).args.models.map(m=>m.slug),["new"]);
});

test("non-OpenAI protocols reject IDs the server would otherwise silently omit", async t => {
  const ui = await settings(t);
  await ui.set("baseUrl","https://lab.invalid/v1");
  for (const proto of ["ollama","gemini","anthropic_compatible"]) {
    await ui.choose(proto);
    for (const invalid of ["foo=alias", "bad/../id", "a//b", "@new"]) {
      await ui.set("manualModels",invalid);
      assert.ok(ui.find("data-provider-action","probe").disabled);
      assert.ok(ui.find("data-provider-action","save").disabled);
    }
    await ui.set("manualModels","local:latest");
    assert.ok(!ui.find("data-provider-action","save").disabled);
  }
});

test("a pending probe cannot restore a manual ID after it was corrected", async t => {
  const task = Promise.withResolvers();
  const ui = await settings(t, {probe:()=>task.promise});
  await ui.set("baseUrl","http://localhost:11434/v1");
  await ui.set("manualModels","wrong");
  await ui.action("probe");
  await ui.set("manualModels","corrected");
  task.resolve({models:[{slug:"wrong"}],manualOnly:true});
  await tick();
  assert.ok(!ui.find("data-probed-models-list","true"));
  await ui.action("save");
  assert.deepEqual(ui.calls.at(-1).args.models.map(m=>m.slug),["corrected"]);
});

test("Harness cannot be repurposed as a direct provider and cannot join fallback", async t => {
  const ui = await settings(t, {saved:{id:"scidsh-lab", name:"Lab", protocol:"deepseek_harness",
    baseUrl:"https://api.deepseek.com/v1", hasApiKey:true, models:[{slug:"example"}]}});
  assert.ok(!ui.input("protocol"));
  assert.ok(ui.input("baseUrl").disabled);
  assert.match(ui.box.textContent,/宿主机.*保存.*密钥/);
  assert.ok(!ui.input("inFailoverQueue"));
  await ui.action("save");
  assert.equal(ui.calls[0].args.protocol,"deepseek_harness");
  assert.equal(ui.calls[0].args.inFailoverQueue,false);
});

test("all discovered models remain available while initial selection stays capped", async t => {
  const catalog = Array.from({length:32}, (_, i)=>({slug:"item-"+i}));
  const ui = await settings(t, {probe:()=>({models:catalog})});
  await ui.set("baseUrl","http://localhost:8888/v1");
  await ui.action("probe");
  assert.ok(ui.find("data-provider-model","item-31"));
  await ui.action("save");
  assert.deepEqual(ui.calls.at(-1).args.models,catalog.slice(0,24));
});

test("a manual deployment stays selected after a large listing without importing unrelated model IDs", async t => {
  const catalog = Array.from({length:32}, (_, i)=>({slug:"other-"+i}));
  const ui = await settings(t, {probe:args=>({models:[...catalog, ...args.models]})});
  await ui.set("baseUrl","https://lab.invalid/v1");
  await ui.set("apiKey","synthetic-key");
  for (const invalid of ["endpoint=", "one=two=three", "a=one,a=two", "bad name=other", "x/../y", "x//y", "model=./x", "@", "x/@/.."]) {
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
