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
  const source = { filename:note.filename, version:note.version, title:note.title };
  const card = { filename:"review.md", version:"v2", revision:2, title:"排除极端值", body:"旧正文",
    query:"如何复核？", modified:1000, sources:[source], status:"current" };
  const responses = {
    status: { enabled: false, port: 8888 },
    enable: online,
    monitor: { ...online, stats: { documents: 2, facts: 5, pending: 1, failed: 3 } },
    preview: { approval: "single", content: "稳健回归\n核对模型" },
    retain: { retained: true },
    recall: { hits: [{ filename: "fabric:abc", version: "4" }, { filename: "bad", version: "2", body: "external" }] },
    disable: { enabled: false },
    reflect_preview: { approval:"send", content:"如何复核？", bank:online.bank },
    reflect: { text:"<img src=x>待核对点", sources:[source], unmatched:0, canAdopt:true, approval:"save", usage:{total_tokens:64} },
    knowledge: { cards:[card] },
    history: { cards:[card, { ...card, version:"v1", revision:1, body:"首版内容" }] },
    adopt: { card:{ ...card, filename:"new.md", title:"新建", body:"已修改", version:"n1", revision:1 } },
    archive: { card:{ ...card, version:"v3", revision:3, status:"archived" } },
    restore: { card:{ ...card, version:"v4", revision:4, body:"首版内容" } },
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
  async function field(action, value) {
    const el = elem(action);
    assert.ok(el, action);
    el.fire(el.tagName === "SELECT" ? "change" : "input", { target:{ value } });
    await tick();
  }
  return { box, render, elem, click, requests, drafts, responses, note, field, card };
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
  assert.deepEqual(drafts, ["@memory:abc#4 "]);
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

async function startReview(p) {
  await p.click("open");
  await p.click("enable");
  await p.click("reflection");
  await p.field("question", p.card.query);
  await p.click("reflect_preview");
}

test("reflection previews the exact question, requires confirmation and saves only edited plain text locally", async t => {
  const p = panel(t);
  const { elem, click, requests, box, drafts, field } = p;
  await startReview(p);
  assert.deepEqual(requests.map(r=>r.args), [{action:"status"}, {action:"enable"}, {action:"reflect_preview",query:p.card.query}]);
  assert.match(box.textContent, /sciauto-a.*旧版本.*外部模型.*计费.*如何复核？/);
  await field("question","问题修改");
  assert.equal(elem("reflect"), undefined);
  await field("question",p.card.query);
  await click("reflect_preview");
  await click("reflect");
  assert.deepEqual(requests.at(-1).args,{action:"reflect",approval:"send",confirmed:true});
  assert.equal(elem("reflect"),undefined);
  assert.match(box.textContent,/待核假设.*<img src=x>待核对点.*64/);
  assert.equal(box.all().some(node=>node.tagName==="IMG"),false);
  assert.deepEqual(drafts,[]);
  await click("edit");
  assert.equal(elem("target").value,"");
  assert.equal(elem("body").value,p.responses.reflect.text);
  await field("title","新建");
  await field("body","已修改");
  await click("adopt_review");
  assert.match(box.textContent,/新建.*已修改/);
  assert.equal(requests.some(r=>r.args.action==="adopt"),false);
  await click("adopt");
  assert.deepEqual(requests.at(-1).args,{action:"adopt",approval:"save",confirmed:true,title:"新建",body:"已修改",filename:null,version:null});
  assert.match(box.textContent,/已保存.*新建/);
  assert.equal(elem("adopt"),undefined);
  assert.deepEqual(drafts,[]);
});

test("updating a card compares the original text and sources and pins the selected version", async t => {
  const p = panel(t);
  const { field, click, responses, box, requests, card, elem } = p;
  responses.reflect.sources = [{filename:"other.md",version:"v7",title:"新来源"}];
  await startReview(p);
  await click("reflect");
  await click("edit");
  await field("target",card.filename);
  await field("title","替换");
  await field("body","复核后的正文");
  await click("adopt_review");
  assert.match(box.textContent,/更新前.*排除极端值.*旧正文.*更新后.*替换.*复核后的正文/);
  assert.match(box.textContent,/新增.*新来源/);
  assert.match(box.textContent,/移除.*稳健回归/);
  await click("back");
  assert.equal(elem("adopt"),undefined);
  await click("adopt_review");
  responses.adopt = new Error("版本已变化");
  await click("adopt");
  assert.match(box.textContent,/版本已变化/);
  assert.deepEqual(requests.at(-1).args,{ action:"adopt", approval:"save", confirmed:true, title:"替换", body:"复核后的正文", filename:"review.md", version:"v2" });
  assert.equal(elem("adopt"),undefined);
  assert.doesNotMatch(box.textContent,/已保存/);
  assert.ok(elem("monitor"));
});

test("unmatched evidence cannot be adopted, switching projects clears reviews and approvals", async t => {
  const p = panel(t);
  const { render, click, elem, box, responses, requests } = p;
  Object.assign(responses.reflect, { unmatched:2, usage:null, canAdopt:false, approval:null });
  await startReview(p);
  await click("reflect");
  assert.match(box.textContent,/2 条.*未匹配.*不可采用/);
  assert.equal(elem("edit"),undefined);
  render("another");
  assert.doesNotMatch(box.textContent,/待核对点|如何复核/);
  await click("open");
  assert.equal(elem("reflection"),undefined);
  assert.equal(requests.at(-1).project,"another");
});

test("local knowledge remains available offline with version review, explicit archive and rollback", async t => {
  const { click, elem, requests, drafts, box, responses, card, field } = panel(t);
  await click("open");
  await click("knowledge");
  assert.match(box.textContent,/排除极端值.*旧正文.*稳健回归/);
  await click("cite");
  assert.deepEqual(drafts,["@memory:review.md#v2 "]);
  await click("archive_review");
  assert.equal(requests.at(-1).args.action,"knowledge");
  await click("archive");
  assert.deepEqual(requests.at(-1).args,{action:"archive", filename:"review.md",version:"v2",confirmed:true});
  assert.equal(elem("cite"),undefined);
  assert.match(box.textContent,/已归档/);
  assert.equal(elem("card").childNodes.length,1);
  responses.history.cards.unshift(responses.archive.card);
  await click("history");
  assert.deepEqual(requests.at(-1).args,{action:"history",filename:card.filename});
  await field("prior","v1");
  assert.match(box.textContent,/首版内容/);
  await click("restore_review");
  assert.equal(requests.at(-1).args.action,"history");
  assert.match(box.textContent,/旧正文.*首版内容/);
  await click("restore");
  assert.deepEqual(requests.at(-1).args,{action:"restore",filename:"review.md",version:"v3",target:"v1",confirmed:true});
  assert.match(box.textContent,/已恢复.*首版内容/);
  assert.ok(elem("cite"));
});

test("stale sources block citations and rollback, but allow reopening a query without sending it", async t => {
  const { click, elem, box, responses, requests, card } = panel(t);
  await click("open");
  await click("enable");
  await click("knowledge");
  assert.ok(elem("cite"));
  card.status = "stale";
  responses.history.cards[1].status = "stale";
  await click("refresh");
  assert.equal(elem("cite"),undefined);
  assert.match(box.textContent,/来源已变更或失效/);
  await click("history");
  assert.match(box.textContent,/首版内容/);
  assert.match(box.textContent,/来源版本未变/);
  assert.equal(elem("restore_review"),undefined);
  await click("rethink");
  assert.equal(elem("question").value,card.query);
  assert.equal(elem("reflect"),undefined);
  assert.equal(requests.at(-1).args.action,"history");
  responses.reflect = new Error("反思超时");
  await click("reflect_preview");
  await click("reflect");
  assert.match(box.textContent,/反思超时/);
  assert.equal(elem("reflect"),undefined);
  assert.doesNotMatch(box.textContent,/已连通/);
  assert.ok(elem("refresh"));
});

test("a fresh history cannot resurrect a stale reference on closing and changing versions cancels pending approval", async t => {
  const { click, elem, box, responses, field, card } = panel(t);
  responses.history.cards[0] = { ...card, status:"stale" };
  responses.history.cards.push({ ...card, revision:0, version:"v0", status:"archived" });
  await click("open");
  await click("knowledge");
  await click("history");
  assert.equal(elem("cite"),undefined);
  await click("restore_review");
  assert.ok(elem("restore"));
  await field("prior","v0");
  assert.equal(elem("restore"),undefined);
  assert.equal(elem("restore_review"),undefined);
  await click("history");
  assert.equal(elem("cite"),undefined);
  assert.match(box.textContent,/来源.*失效/);
});

test("selecting a second card clears pending archive, disconnects leave local history usable", async t => {
  const { click, elem, field, responses, card, requests } = panel(t);
  responses.knowledge.cards.push({ ...card, filename:"second", version:"alt", title:"另一个问题" });
  await click("open");
  await click("enable");
  await click("knowledge");
  await click("archive_review");
  await field("card","second");
  assert.equal(elem("archive"),undefined);
  await click("reflection");
  await field("question","核对数据");
  await click("reflect_preview");
  responses.monitor = new Error("连接已中断");
  await click("monitor");
  assert.equal(elem("reflect"),undefined);
  assert.ok(elem("history"));
  await click("history");
  assert.deepEqual(requests.at(-1).args,{action:"history",filename:"second"});
});

test("a citation pins an encoded filename and version, including reserved characters", async t => {
  const { note, responses, click, field, drafts } = panel(t);
  note.filename = "示例#1.md";
  note.version = "v1/a";
  responses.recall.hits = [note];
  await click("open");
  await click("enable");
  await field("query","示例");
  await click("recall");
  await click("insert");
  assert.deepEqual(drafts,["@memory:%E7%A4%BA%E4%BE%8B%231.md#v1%2Fa "]);
});

test("synthesis cards bypass legacy edit, delete and indexing actions but can opt into this version only", async t => {
  const { note, card, render, box, elem, click } = panel(t);
  Object.assign(note, card, { sourceKind:"synthesis" });
  render("one");
  const labels = box.all().map(e=>e.attrs["aria-label"] || "").join(" ");
  assert.doesNotMatch(labels,/(编辑|删除)记忆 排除极端值/);
  assert.match(labels,/自动注入记忆 排除极端值/);
  assert.match(box.textContent,/自动注入：按需/);
  assert.match(box.textContent,/长期知识/);
  await click("open");
  await click("enable");
  assert.equal(elem("preview"),undefined);
});

test("a changed version of a source is identified even when the source name stays the same", async t => {
  const p = panel(t);
  const { card, click, field, responses, box, elem } = p;
  responses.knowledge.cards.push({ ...card, filename:"retired", status:"archived" });
  responses.reflect.sources = [{...card.sources[0],version:"5"}];
  await startReview(p);
  await click("reflect");
  await click("edit");
  assert.doesNotMatch(elem("target").textContent,/已归档/);
  assert.equal(elem("adopt_review").disabled,true);
  await field("target",card.filename);
  await field("title","版本切换");
  await click("adopt_review");
  assert.match(box.textContent,/新增来源.*稳健回归 · 5.*移除来源.*稳健回归 · 4/);
});
