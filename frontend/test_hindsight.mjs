import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ LiveMemoryCard }] = await loadShell("../ui/context-rail-ext.js?hindsight");

const online = { enabled: true, port: 8888, bank: "sciauto-a", connected: true,
  autoRecall: false, shareWithAgents: false, transport: "host", lastRecall: null, notice: "" };

function panel(t) {
  const { box, root, find } = mount(t);
  const requests = [], drafts = [];
  const note = { filename: "fabric:abc", version: "4", title: "稳健回归", body: "核对模型", sourceKind: "fabric" };
  const responses = {
    status: { enabled: false, port: 8888 },
    enable: online,
    monitor: { ...online, stats: { documents: 2, facts: 5, pending: 1, failed: 3 } },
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
  assert.match(box.textContent, /未启用/);
  assert.equal(elem("retain"), undefined);
  await click("enable");
  assert.deepEqual(requests.map(r => r.args.action), ["status","enable"]);
  assert.match(box.textContent, /已启用.*已连通.*宿主机/);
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

test("unreachable service, unchecked connection and successful refresh are different states", async t => {
  const { elem, click, box, responses, requests } = panel(t);
  await click("open");
  responses.enable = { ...online, connected: false, notice: "宿主服务未启动" };
  await click("enable");
  assert.match(box.textContent, /已启用.*未连接.*宿主服务未启动.*本地记忆仍可用/);
  assert.doesNotMatch(box.textContent, /已连通|服务就绪/);
  assert.equal(elem("preview"), undefined);
  assert.equal(elem("recall"), undefined);
  assert.ok(elem("disable"));
  await click("monitor");
  assert.match(box.textContent, /已连通.*文档 2/);
  assert.doesNotMatch(box.textContent, /宿主服务未启动/);
  await click("preview");
  responses.monitor = new Error("连接超时");
  await click("monitor");
  assert.equal(elem("retain"), undefined);
  assert.doesNotMatch(box.textContent, /文档 2|已连通/);
  assert.match(box.textContent, /连接超时/);
  assert.match(box.textContent, /本地记忆仍可用/);
  await click("disable");
  assert.equal(elem("monitor"), undefined);
  await click("open");
  responses.status = { ...online, connected: null, transport: "local" };
  await click("open");
  assert.match(box.textContent, /尚未检测/);
  assert.doesNotMatch(box.textContent, /已连通|宿主机/);
  assert.equal(requests.at(-1).args.action, "status");
});

test("automatic recall and read-only agent access require independent owner actions and server receipts", async t => {
  const { elem, click, requests, responses, box } = panel(t);
  await click("open");
  await click("enable");
  for (const action of ["auto","share"]) {
    assert.equal(elem(action).attrs.role, "switch");
    assert.equal(elem(action).attrs["aria-checked"], "false");
  }
  assert.match(box.textContent, /脱敏.*512/);
  assert.match(box.textContent, /不自动写入/);
  assert.match(box.textContent, /只读子智能体/);
  assert.match(box.textContent, /本轮已授权/);
  assert.match(box.textContent, /普通研究会话.*完整读取权限.*自动引用.*\/goal/);
  responses.auto_on = { ...online, autoRecall: true };
  await click("auto");
  assert.equal(elem("auto").attrs["aria-checked"], "true");
  assert.equal(elem("share").attrs["aria-checked"], "false");
  responses.share_on = new Error("拒绝共享");
  await click("share");
  assert.match(box.textContent, /拒绝共享/);
  assert.equal(elem("share").attrs["aria-checked"], "false");
  responses.share_on = { ...online, autoRecall: true, shareWithAgents: true };
  await click("share");
  assert.equal(elem("share").attrs["aria-checked"], "true");
  responses.monitor = { ...responses.share_on, lastRecall:{ status:"ok", count:2 } };
  await click("monitor");
  assert.match(box.textContent, /最近自动召回.*2 条/);
  responses.monitor = { ...responses.share_on, connected:false, lastRecall:{ status:"fallback", count:0 } };
  await click("monitor");
  assert.match(box.textContent, /最近自动召回.*本地/);
  responses.auto_off = { ...responses.monitor, autoRecall:false };
  await click("auto");
  assert.equal(elem("auto").attrs["aria-checked"], "false");
  assert.equal(elem("share").attrs["aria-checked"], "true");
  responses.share_off = { ...responses.auto_off, shareWithAgents:false };
  await click("share");
  assert.equal(elem("share").attrs["aria-checked"], "false");
  assert.deepEqual(requests.map(r => r.args), [
    "status","enable","auto_on","share_on","share_on","monitor","monitor","auto_off","share_off"
  ].map(action=>({action})));
  await click("disable");
  assert.equal(elem("auto"), undefined);
  assert.equal(elem("share"), undefined);
});

test("reopening fetches the latest recall outcome and permissions for this project", async t => {
  const { elem, click, requests, responses, box } = panel(t);
  responses.status = { ...online, autoRecall:true, lastRecall:{ status:"ok",count:1 } };
  await click("open");
  assert.match(box.textContent, /最近自动召回.*1 条/);
  await click("open");
  responses.status = { ...online, lastRecall:{ status:"fallback",count:0 } };
  await click("open");
  assert.match(box.textContent, /最近自动召回.*本地/);
  assert.doesNotMatch(box.textContent, /匹配 1 条/);
  assert.equal(elem("auto").attrs["aria-checked"], "false");
  assert.deepEqual(requests.map(r => r.args.action), ["status","status"]);
});

test("an interrupted retain cannot be replayed and requires a fresh health check", async t => {
  const { elem, click, requests, responses, box } = panel(t);
  await click("open");
  await click("enable");
  await click("preview");
  responses.retain = new Error("写入可能已完成");
  await click("retain");
  assert.match(box.textContent, /写入可能已完成/);
  assert.doesNotMatch(box.textContent, /已连通/);
  await click("monitor");
  assert.equal(elem("retain"), undefined);
  assert.equal(requests.filter(r=>r.args.action==="retain").length, 1);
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
