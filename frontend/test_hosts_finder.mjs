import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ HostsAndComputeWorkspace }] = await loadShell("workspaces/hosts-workspace.js");
const entry = (name, directory = false) => ({ name, path: name, directory, ticket: name });
const files = [entry("A.txt"), entry("B.txt"), entry("data", true), entry("results", true)];
const listing = (items = files, path = "") => ({ folder: {path, ticket: "signed"}, items });
const settle = async () => { await tick(); await tick(); };

async function fixture(t, handlers = {}) {
  const { root, box, find } = mount(t), calls = [];
  async function request(op, args) {
    calls.push([op, args]);
    if (handlers[op]) return handlers[op](args);
    if (op === "members") return args.path ? listing([], args.path) : listing();
    if (op === "host-file") return {text: args.item.name};
    if (op === "terminal-list") return {sessions: []};
    if (op === "terminal-create") throw Error("disabled");
    return {items: []};
  }
  const render = (id = "p", writable = true) => root.render(h(HostsAndComputeWorkspace, {
    project: {id, title: "Project"}, session: {id:"c"}, writable, request,
  }));
  render();
  await settle();
  const matching = op => calls.filter(([action]) => op === action).map(([,args]) => args);
  const button = label => box.all().find(e => e.tagName === "BUTTON" && e.textContent.startsWith(label));
  const click = label => {
    const el = button(label);
    assert.ok(el, "No button for " + label);
    el.fire("click");
  };
  const preview = () => box.all().find(e => e.attrs["data-finder-preview"]);
  return {click, preview, matching, button, find, render, box, root};
}

test("opening hosts reads the root once, and switching between leaf files does not refetch it", async t => {
  const ui = await fixture(t);
  assert.deepEqual(ui.matching("members").map(a => a.path), [""]);
  ui.click("A.txt"); await settle();
  ui.click("B.txt"); await settle();
  assert.equal(ui.preview().attrs["data-finder-preview"], "B.txt");
  assert.equal(ui.matching("members").length, 1);
});

for (const reject of [false, true]) {
  test("late " + (reject ? "failure" : "reply") + " cannot replace a newer file preview", async t => {
    const slow = Promise.withResolvers();
    const ui = await fixture(t, {"host-file": ({item}) => item.name === "A.txt" ? slow.promise : {text:"fresh"}});
    ui.click("A.txt"); await tick();
    ui.click("B.txt"); await settle();
    assert.match(ui.preview().textContent, /fresh/);
    if (reject) slow.reject(Error("late")); else slow.resolve({text:"obsolete"});
    await settle();
    assert.equal(ui.preview().attrs["data-finder-preview"], "B.txt");
    assert.match(ui.preview().textContent, /fresh/);
  });
}

test("leaving a directory invalidates its pending preview and actionable selection", async t => {
  const slow = Promise.withResolvers();
  const ui = await fixture(t, {
    "host-file": () => slow.promise,
    members: ({path}) => path ? listing([{...entry("C.txt"), path:"data/C.txt"}], path) : listing(),
  });
  ui.click("data"); await settle();
  ui.click("C.txt"); await tick();
  ui.click("Project"); await settle();
  slow.resolve({text: "old"});
  await settle();
  assert.equal(ui.preview(), undefined);
  assert.equal(ui.button("重命名"), undefined);
  assert.equal(ui.find("data-finder-column","1"), undefined);
});

test("an obsolete root traversal cannot start another read or replace the current listing", async t => {
  const slow = Promise.withResolvers();
  let visits = 0;
  const ui = await fixture(t, {members: ({path}) => {
    if (path) return listing([],path);
    return ++visits === 2 ? slow.promise : listing();
  }});
  ui.click("data"); await tick();
  ui.click("results"); await settle();
  slow.resolve(listing([entry("outdated")]));
  await settle();
  assert.ok(ui.button("A.txt"));
  assert.deepEqual(ui.matching("members").map(a=>a.path).filter(Boolean), ["results"]);
});

test("a slow directory poll never overlaps another poll, and manual refresh is queued", async t => {
  const timers = new Map(), original = globalThis.setInterval;
  t.mock.method(globalThis, "setInterval", (fn, ms) => {
    if (ms === 4500) timers.set(ms,fn);
    return original(fn,ms);
  });
  const slow = Promise.withResolvers();
  const ui = await fixture(t, {members: () => slow.promise});
  assert.ok(timers.has(4500));
  timers.get(4500)(); ui.click("刷新状态"); ui.click("刷新状态");
  await tick();
  assert.equal(ui.matching("members").length, 1);
  slow.resolve(listing()); await settle();
  assert.equal(ui.matching("members").length, 2);
});

test("a project switch clears clipboard and cancels the old preview", async t => {
  const slow = Promise.withResolvers();
  const ui = await fixture(t, {"host-file": () => slow.promise});
  ui.click("A.txt"); await tick(); ui.click("复制"); await tick();
  assert.ok(ui.button("粘贴"));
  ui.render("other"); await settle();
  slow.resolve({text:"private"}); await settle();
  assert.equal(ui.button("粘贴"), undefined);
  assert.equal(ui.preview(), undefined);
});

for (const result of ["denied", "missing", "valid"]) {
  test("host copy uses a server reservation only: " + result, async t => {
    const ui = await fixture(t, {"reserve-copy": () => {
      if (result === "denied") throw Error("复制被拒绝");
      return result === "valid" ? {intent:"f".repeat(32)} : {};
    }});
    ui.click("A.txt"); await tick(); ui.click("复制"); await tick(); ui.click("粘贴"); await settle();
    assert.equal(ui.matching("reserve-copy").length,1);
    const copy = ui.matching("copy-member");
    if (result === "valid") {
      assert.equal(copy[0].intent, "f".repeat(32));
      assert.equal(copy[0].folder.ticket,"signed");
    } else {
      assert.deepEqual(copy, []);
      assert.match(ui.box.textContent, result === "denied" ? /复制被拒绝/ : /复制/);
    }
  });
}

test("paste waits for the destination listing and never reserves for a synthetic folder", async t => {
  const pending = Promise.withResolvers();
  const ui = await fixture(t, {members: ({path}) => !path ? listing() : pending.promise});
  ui.click("A.txt"); await tick(); ui.click("复制"); await tick(); ui.click("data"); await settle();
  ui.click("粘贴"); await settle();
  assert.equal(ui.matching("reserve-copy").length, 0);
  pending.resolve(listing([],"data")); await settle();
});

test("old metadata invalidates an open preview before a write is offered", async t => {
  let items = files;
  const ui = await fixture(t, {members: () => listing(items)});
  ui.click("A.txt"); await settle();
  assert.ok(ui.preview());
  items = [{...files[0],ticket:"replacement"}];
  ui.click("刷新状态"); await settle();
  assert.equal(ui.preview(), undefined);
  assert.equal(ui.button("重命名"), undefined);
});

test("archiving requires confirmation of the exact member and handles a double click once", async t => {
  const ui = await fixture(t, {"delete-member": () => ({receipt:"stored", path:"A.txt"})});
  ui.click("A.txt"); await settle();
  const trash = () => ui.find("aria-label","移除 A.txt");
  assert.ok(trash()); trash().fire("click"); await tick();
  assert.equal(ui.matching("delete-member").length,0);
  assert.match(ui.find("role","dialog").textContent,/A\.txt/);
  ui.click("取消移除"); await tick();
  assert.equal(ui.find("role","dialog"),undefined);
  trash().fire("click"); await tick();
  const confirm = ui.button("确认移除");
  confirm.fire("click"); confirm.fire("click"); await settle();
  assert.deepEqual(ui.matching("delete-member").map(c=>c.item.ticket),["A.txt"]);
  assert.equal(ui.preview(),undefined);
});

test("losing write access closes pending actions and invalidates stale event callbacks", async t => {
  const ui = await fixture(t);
  ui.click("A.txt"); await settle();
  ui.click("复制"); await tick();
  const paste = ui.button("粘贴").events.click;
  ui.click("新建文件"); await tick();
  ui.render("p", false); await settle();
  assert.equal(ui.box.all().some(el=>el.tagName==="FORM"), false);
  paste({preventDefault(){}}); await settle();
  assert.equal(ui.matching("reserve-copy").length, 0);
});

test("a copy reservation arriving after a project switch is released without writing", async t => {
  const pending = Promise.withResolvers();
  const ui = await fixture(t, {"reserve-copy": () => pending.promise});
  ui.click("A.txt"); await tick(); ui.click("复制"); await tick(); ui.click("粘贴"); await tick();
  ui.render("other"); await settle();
  pending.resolve({intent:"c".repeat(32)}); await settle();
  assert.equal(ui.matching("copy-member").length,0);
  assert.deepEqual(ui.matching("cancel-copy"), [{project:"p", intent:"c".repeat(32)}]);
});

test("keyboard selection previews the active file and ArrowLeft returns to the parent", async t => {
  const ui = await fixture(t);
  const press = async key => {
    ui.find("data-hosts-finder-columns","true").fire("keydown",{key});
    await settle();
  };
  await press("ArrowDown");
  assert.ok(ui.find("data-finder-preview","A.txt"));
  await press("ArrowDown");
  assert.ok(ui.find("data-finder-preview","B.txt"));
  await press("ArrowUp");
  assert.ok(ui.find("data-finder-preview","A.txt"));
  await press("d");
  assert.ok(ui.find("data-finder-column","1"));
  await press("ArrowLeft");
  assert.equal(ui.find("data-finder-column","1"),undefined);
  assert.equal(ui.button("重命名"),undefined);
});

test("a transiently missing member survives one refresh but not two", async t => {
  let visible = true;
  const ui = await fixture(t, {members: () => listing(visible ? files : [])});
  ui.click("A.txt"); await settle();
  for (const present of [false,true,false]) {
    visible = present;
    ui.click("刷新状态"); await settle();
    assert.ok(ui.preview());
  }
  ui.click("刷新状态"); await settle();
  assert.equal(ui.preview(),undefined);
  assert.equal(ui.button("重命名"),undefined);
});

test("a genuine empty file is distinct from an invalid response or denied preview", async t => {
  let answer;
  const ui = await fixture(t, {"host-file": () => answer()});
  for (const [i,[next, expected]] of [
    [() => ({text:""}), ""],
    [() => null, "未收到文件内容，请重试"],
    [() => ({text:0}), "未收到文件内容，请重试"],
    [() => Promise.reject(null), "无法预览，请尝试下载"],
    [() => Promise.reject(Error("权限已变更")), "权限已变更"],
  ].entries()) {
    answer = next;
    ui.click(i % 2 ? "B.txt" : "A.txt"); await settle();
    assert.equal(ui.preview().all().find(el=>el.tagName==="PRE").textContent,expected);
  }
});
