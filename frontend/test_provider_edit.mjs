import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{GatewayAndQuotaSettingsPanel: Panel}] = await loadShell("../ui/model-picker.js");
const baseUrl = "https://saved.invalid/v1";

async function edit(t) {
  const {root, box, find} = mount(t);
  const calls = [], probes = [];
  const provider = {id:"saved", name:"One", protocol:"openai_compatible", baseUrl, hasApiKey:true,
    models:[{slug:"original", label:"Original"}]};
  const request = async (_, {op,args}) => {
    if (op === "status") return {customProviders:[provider, {...provider, id:"second", baseUrl:"https://two.invalid"}]};
    if (op === "probe") {
      const task = Promise.withResolvers();
      probes.push(task);
      return task.promise;
    }
    if (op === "save") calls.push(args);
    return {};
  };
  root.render(h(Panel, {request}));
  await tick();
  const click = async (type, value) => {find("data-" + type, value).fire("click"); await tick();};
  const input = key => find("data-provider-input", key);
  const set = async (key, value) => {input(key).fire("input", {target:{value}}); await tick();};
  await click("edit-provider", "saved");
  return {box, input, set, click, probes, calls, action:key => click("provider-action",key),
    list:() => find("data-probed-models-list","true")};
}

test("moving to a new URL clears saved model selections and key, keeping explicit manual input", async t => {
  const ui = await edit(t);
  assert.match(ui.box.textContent, /API Key（留空/);
  await ui.set("manualModels", "mine");
  await ui.set("apiKey", "previous-key");
  await ui.set("baseUrl", baseUrl + "/");
  assert.equal(ui.input("apiKey").value,"previous-key");
  await ui.set("baseUrl", "https://other.invalid");
  assert.equal(ui.input("apiKey").value,"");
  assert.equal(ui.list(),undefined);
  assert.doesNotMatch(ui.box.textContent, /API Key（留空/);
  await ui.set("apiKey","next-key");
  await ui.action("save");
  assert.deepEqual(ui.calls[0].models,[{slug:"mine",label:"mine"}]);
  assert.equal(ui.calls[0].apiKey,"next-key");
});

test("switching protocol clears a key even across a keyless local provider", async t => {
  const ui = await edit(t);
  await ui.set("apiKey","previous-key");
  await ui.click("provider-input","protocol");
  await ui.click("option-value","ollama");
  assert.equal(ui.list(),undefined);
  await ui.click("provider-input","protocol");
  await ui.click("option-value","gemini");
  assert.equal(ui.input("apiKey").value,"");
  assert.doesNotMatch(ui.box.textContent, /API Key（留空/);
});

test("late results from a different endpoint cannot replace a fresh listing, even after returning", async t => {
  const ui = await edit(t);
  await ui.action("probe");
  await ui.set("baseUrl","https://other.invalid");
  await ui.set("baseUrl",baseUrl);
  await ui.action("probe");
  ui.probes[1].resolve({models:[{slug:"new", label:"New result"}]});
  await tick();
  ui.probes[0].resolve({models:[{slug:"stale", label:"Old result"}]});
  await tick();
  assert.match(ui.list().textContent,/New result/);
  assert.doesNotMatch(ui.list().textContent,/Old result/);
});

test("editing another record isolates manual entries and ignores prior probe errors", async t => {
  const ui = await edit(t);
  await ui.set("manualModels","mine");
  await ui.action("probe");
  await ui.click("edit-provider","second");
  ui.probes[0].reject(new Error("stale provider error"));
  await tick();
  assert.doesNotMatch(ui.box.textContent,/stale provider error/);
  assert.equal(ui.input("manualModels").value,"");
});

test("current probe errors show the service message or a fallback without exposing stale failures", async t => {
  const ui = await edit(t);
  await ui.action("probe");
  ui.probes[0].reject(new Error("service unavailable"));
  await tick();
  assert.match(ui.box.textContent,/service unavailable/);
  await ui.action("probe");
  ui.probes[1].reject();
  await tick();
  assert.match(ui.box.textContent,/探测直连模型渠道失败/);
});
