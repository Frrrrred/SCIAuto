import { test } from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ InlineSelectionEditBar }] = await loadShell("../ui/inline-selection-edit.js");
const result = { ok: true, executionMode: "authorized_model", selectedModel: "chosen",
  transformedText: "edited", invariantPassed: true };

async function preview(t, request) {
  const { box, root, find } = mount(t);
  const applied = [];
  const render = (modelId) => root.render(h(InlineSelectionEditBar, {
    projectId: "proj", chatId: "chat", modelId, filePath: "paper.tex", defaultOpen: true,
    value: "before", request, onChangeValue: text => applied.push(text),
  }));
  render("chosen");
  find("data-ctrl-i-preset", "polish").fire("click");
  await tick(10);
  return { box, render, find, applied };
}

for (const status of [403, 404, 503, undefined]) {
  test("Ctrl+I does not replay a denied or uncertain request (" + status + ")", async t => {
    const calls = [];
    const { box } = await preview(t, async method => {
      calls.push(method);
      throw Object.assign(new Error("未完成"), { status });
    });
    assert.deepEqual(calls, ["inline-edit"]);
    assert.match(box.textContent, /未完成/);
  });
}

test("Ctrl+I supports missing legacy endpoint and invalidates stale model previews", async t => {
  const calls = [];
  const { box, render, find, applied } = await preview(t, async (method, {args}) => {
    calls.push([method, args.model]);
    if (method === "inline-edit") throw Object.assign(new Error("无此本地接口"), { status: 404 });
    return result;
  });
  assert.deepEqual(calls, [["inline-edit", "chosen"], ["lab-resources", "chosen"]]);
  assert.match(box.textContent, /chosen/);
  render("changed");
  find("data-ctrl-i-apply", "true").fire("click");
  await tick(10);
  assert.deepEqual(applied, []);
  assert.match(box.textContent, /模型.*变化/);
});

test("Ctrl+I rejects a response labelled with another model", async t => {
  const { box } = await preview(t, async () => ({...result, selectedModel: "different"}));
  assert.match(box.textContent, /模型.*不一致/);
});
