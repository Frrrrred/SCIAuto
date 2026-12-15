import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ LiveMemoryCard }] = await loadShell("../ui/context-rail-ext.js?hindsight");

function panel(t) {
  const { box, root, find } = mount(t);
  const requests = [], drafts = [];
  const note = { filename: "fabric:abc", version: "4", title: "稳健回归", body: "核对模型", sourceKind: "fabric" };
  const responses = {
    status: { enabled: false, port: 8888 },
    enable: { enabled: true, port: 8888, bank: "sciauto-a" },
    monitor: { stats: { documents: 2, facts: 5, pending: 1, failed: 3 } },
    preview: { approval: "single", content: "稳健回归\n核对模型" },
    retain: { retained: true },
    recall: { hits: [{ filename: "fabric:abc", version: "4" }, { filename: "bad", version: "2", body: "external" }] },
    disable: { enabled: false },
  };
  const render = (id, canManageHindsight=true) => root.render(h(LiveMemoryCard, {
    project: { id }, writable: true, session: { id: "c" }, onInsertPrompt: text => drafts.push(text),
    memory: { directory: { entries: [note] }, canManageHindsight }, evolution: {},
    request: async (route, packet) => {
      assert.equal(route, "lab-resources");
      assert.equal(packet.op, "r12-memory-hindsight");
      requests.push(packet);
      const response = responses[packet.args.action];
      if (response instanceof Error) throw response;
      return response;
    },
  }));
  render("one");
  const elem = action => find("data-hindsight", action);
  async function click(action) {
    assert.ok(elem(action), action);
    elem(action).fire("click");
    await tick();
  }
  return { box, render, elem, click, requests, drafts, responses, note };
}

test("memory rail sends one reviewed version only and exposes bank health, pending and failed operations", async t => {
  const { elem, click, requests, box, drafts } = panel(t);
  assert.equal(requests.length, 0);
  await click("open");
  assert.equal(elem("retain"), undefined);
  await click("enable");
  await click("monitor");
  assert.match(box.textContent, /文档 2.*事实 5.*待处理 1.*失败 3/);
  await click("preview");
  assert.deepEqual(requests.at(-1).args, { action: "preview", filename: "fabric:abc", version: "4" });
  assert.match(box.textContent, /稳健回归\n核对模型/);
  assert.equal(requests.some(p => p.args.action === "retain"), false);
  await click("retain");
  assert.deepEqual(requests.at(-1).args, { action: "retain", approval: "single", confirmed: true });
  assert.equal(elem("retain"), undefined);
  elem("query").fire("input", { target: { value: "回归" } });
  await tick();
  await click("recall");
  assert.equal(requests.at(-1).args.query, "回归");
  assert.doesNotMatch(box.textContent, /external/);
  assert.deepEqual(drafts, []);
  await click("insert");
  assert.deepEqual(drafts, ["@memory:abc "]);
  await click("disable");
  assert.equal(elem("insert"), undefined);
  assert.match(box.textContent, /保留/);
});

test("stale or switched project cannot apply hits or carry over Hindsight previews", async t => {
  const { elem, click, render, responses, box, note } = panel(t);
  await click("open");
  await click("enable");
  await click("preview");
  note.version = "5";
  render("one");
  assert.equal(elem("retain"), undefined);
  responses.monitor = new Error("服务不可达");
  await click("monitor");
  assert.match(box.textContent, /服务不可达/);
  render("two");
  assert.equal(elem("retain"), undefined);
  assert.equal(elem("monitor"), undefined);
  render("three", false);
  assert.equal(elem("open"), undefined);
});
