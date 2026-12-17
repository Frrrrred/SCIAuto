import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ LeftNavigationRail }, { CommandPaletteModal }] =
  await loadShell("components/shell-chrome.js", "components/command-palette.js");

const title = "超长项目：冷冻电镜图像去噪分析 · High resolution benchmark ".repeat(5);
const task = "同一项任务 / Re-examine the measurements ".repeat(6);
const projects = [{ id: "a", title: "甲" }, { id: "b", title }, { id: "c", title: "第三个项目" }];
const chats = [
  { id: "one", project: "b", title: task, turnCount: 8,
    taskState: { status: "failed", label: "失败", running: false, needsAttention: true } },
  { id: "two", project: "b", title: "第二项", active: 1 },
  { id: "three", project: "b", title: "第三项", taskState: { status: "idle", label: "就绪" } },
];

function rail(t, props = {}) {
  const ui = mount(t), calls = [];
  const request = async (op, args) => {
    calls.push([op, args]);
    return { ok: true, moved: args.item };
  };
  const render = changes => ui.root.render(h(LeftNavigationRail, {
    projects, activeProject: { ...projects[1], chats }, curPid: "b", curCid: "one",
    request, writable: true, routeSurface: "/", ...props, ...changes,
  }));
  render();
  return { ...ui, render, calls, byLabel: label => ui.find("aria-label", label),
    projectOrder: () => ui.box.all().filter(n => n.attrs["data-sidebar-group"] === "projects").map(n => n.attrs["data-sidebar-item"]),
  };
}

const open = async el => { el.fire("click"); await tick(); };

test("active folder keeps the persisted slot, hides archived items, and does not duplicate the selected project", async t => {
  const ui = rail(t, { projects: [...projects, { id: "p", personal: true }, { id: "bad", archived: true }] });
  assert.deepEqual(ui.projectOrder(), ["a", "b", "c"]);
  const switcher = ui.byLabel("切换研究空间与工程");
  assert.equal(switcher.attrs["data-sciauto-tip"], title);
  await open(switcher);
  const menu = ui.byLabel("研究空间菜单");
  assert.match(menu.attrs.style, /overflow-y:auto/);
  assert.deepEqual(menu.all().filter(n => n.attrs["data-switch-project"]).map(n => n.attrs["data-switch-project"]), ["a", "b", "c"]);
  assert.equal(ui.find("data-switch-project", "b").attrs["aria-current"], "true");
  assert.equal(ui.find("data-switch-project", "b").attrs.title, title);
  ui.render({ projects: [projects[2],projects[0],projects[1]] });
  await tick();
  assert.deepEqual(ui.projectOrder(), ["c","a","b"]);
});

test("selection is scoped to the visible project and stays independent of task state", async t => {
  const entries = [...chats, {id:"foreign", project:"a", title:"cross-project"}, {id:"gone",archived:true,title:"archived"}];
  const ui = rail(t, { activeProject: { ...projects[1], chats: entries } });
  assert.doesNotMatch(ui.box.textContent, /cross-project|archived/);
  const selected = ui.find("data-sidebar-chat", "one");
  assert.equal(selected.attrs["aria-current"], "true");
  assert.equal(selected.attrs.title, task);
  assert.equal(selected.attrs["data-task-state"], "failed");
  assert.match(selected.textContent, /失败/);
  assert.equal(ui.find("data-sidebar-chat", "two").attrs["data-task-state"], "running");
  ui.render({ chatFilter: "attention" });
  await tick();
  assert.ok(ui.find("data-sidebar-chat","one"));
  assert.ok(ui.find("data-sidebar-chat","two"));
  assert.equal(ui.find("data-sidebar-chat","three"), undefined);
  ui.render({ curPid: "c" });
  await tick();
  assert.equal(ui.find("data-sidebar-chat","one"), undefined);
  assert.equal(ui.byLabel("切换研究空间与工程").attrs["data-sciauto-tip"], undefined);
});

test("switcher keyboard navigation focuses the project, scrolls it into view and restores focus on Escape", async t => {
  const ui = rail(t);
  const trigger = ui.byLabel("切换研究空间与工程");
  let focused = "", scrolled = "";
  const proto = Object.getPrototypeOf(trigger);
  proto.focus = function() { focused = this.attrs["data-switch-project"] || this.attrs["aria-label"]; };
  proto.scrollIntoView = function() { scrolled = this.attrs["data-switch-project"]; };
  await open(trigger);
  assert.equal(focused, "b");
  assert.equal(scrolled, "b");
  const menu = ui.byLabel("研究空间菜单");
  menu.fire("keydown", {key: "ArrowDown", target:ui.find("data-switch-project","b"), currentTarget:menu});
  assert.equal(focused, "c");
  menu.fire("keydown", {key:"Escape", target:ui.find("data-switch-project","c"), currentTarget:menu});
  await tick();
  assert.equal(focused, "切换研究空间与工程");
  assert.equal(ui.byLabel("研究空间菜单"), undefined);
});

test("sidebar filter supports immediate focus, Enter, IME and Escape", async t => {
  const chosen = [];
  const ui = rail(t, {onSelectChat: cid => chosen.push(cid)});
  let focus;
  Object.getPrototypeOf(ui.box).focus = function() { focus = this; };
  const trigger = ui.byLabel("筛选当前项目任务");
  await open(trigger);
  const input = ui.byLabel("搜索研究会话");
  assert.ok(focus === input);
  input.fire("keydown",{key:"Enter", isComposing:true});
  assert.deepEqual(chosen, []);
  input.fire("keydown",{key:"Enter"});
  assert.deepEqual(chosen, ["one"]);
  input.fire("keydown", {key:"Escape"});
  await tick();
  assert.ok(focus === trigger);
});

test("project and task search carry complete titles and scoped outcomes, with no stale archived results", async t => {
  const { root, box, find } = mount(t), chosen = [];
  const request = async () => ({ projects: [...projects, {id:"z", title:"归档项目", archived:true}],
    tasks: [...chats, {id:"old",project:"z",title:"归档子任务"},{id:"old",project:"b",title:"归档会话",archived:true}] });
  root.render(h(CommandPaletteModal, {open:true, request, onSelectProjectChat:(pid,cid)=>chosen.push([pid,cid])}));
  await t.waitFor(() => assert.ok(box.textContent.includes(task)));
  assert.doesNotMatch(box.textContent,/归档项目|归档子任务|归档会话/);
  assert.ok(find("title", title));
  const result = find("title", task);
  assert.match(result.textContent,/失败/);
  result.fire("click");
  assert.deepEqual(chosen, [["b","one"]]);
});

test("mission badge distinguishes unknown, incomplete, verified zero and confirmed counts", async t => {
  const ui = rail(t, { inboxCount:null, inboxCoverage:null });
  const badge = () => ui.find("data-inbox-badge","true");
  assert.equal(badge()?.textContent, "?");
  const partial = { complete:false, unavailableProjects:2, unavailableSources:["tasks"] };
  ui.render({ inboxCount:0, inboxCoverage:partial }); await tick();
  assert.match(badge().attrs.title,/部分/);
  ui.render({ inboxCount:3, inboxCoverage:partial }); await tick();
  assert.equal(badge().textContent,"3+");
  ui.render({ inboxCount:0, inboxCoverage:{complete:true} }); await tick();
  assert.ok(!badge());
  ui.render({ inboxCount:3, inboxCoverage:{complete:true} }); await tick();
  assert.equal(badge().textContent,"3");
});

test("an empty inventory cannot resurrect a stale project, and a personal task stays accessible without exposing the personal directory", async t => {
  const ui = rail(t, { projects:[] });
  assert.deepEqual(ui.projectOrder(), []);
  assert.ok(!ui.find("data-sidebar-chat", "one"));
  const personal = { id:"b", title:".personal-internal-name", personal:true, chats };
  ui.render({ projects:[projects[0],projects[2]], activeProject:personal });
  await tick();
  assert.equal(ui.find("data-sidebar-chat", "one")?.attrs["aria-current"], "true");
  assert.equal(ui.byLabel("切换研究空间与工程").attrs["data-sciauto-tip"], "个人任务");
  assert.deepEqual(ui.projectOrder(), ["a","c"]);
  await open(ui.byLabel("切换研究空间与工程"));
  assert.doesNotMatch(ui.box.textContent, /\.personal-|归档项目/);
});

test("an Alt-arrow at the end of the task list cannot reorder its parent project", async t => {
  const ui = rail(t);
  const last = ui.find("data-sidebar-item", "three");
  let propagated = true;
  last.fire("keydown", {altKey:true, key:"ArrowDown", currentTarget:last, stopPropagation:()=>{propagated=false;}});
  assert.equal(propagated, false);
  assert.deepEqual(ui.calls, []);
  const folder = ui.find("data-sidebar-item", "b");
  folder.nextElementSibling = {dataset:{sidebarItem:"c",sidebarGroup:"projects"}};
  folder.fire("keydown", {altKey:true, key:"ArrowDown", currentTarget:folder});
  await tick();
  assert.deepEqual(ui.calls, [["move-sidebar",{kind:"projects",item:"c",before:"b"}]]);
});

test("archive loading and malformed replies cannot display a verified empty archive", async t => {
  const loading = Promise.withResolvers();
  let reads = 0;
  const ui = rail(t, {request:async () => ++reads === 1 ? loading.promise : { projects:[], tasks:[] }});
  const trigger = ui.byLabel("已归档会话箱");
  await open(trigger);
  assert.match(ui.box.textContent, /正在读取归档/);
  assert.doesNotMatch(ui.box.textContent, /暂无归档/);
  loading.resolve({ projects:[],tasks:"invalid" });
  await tick();
  assert.match(ui.box.textContent, /无法核实归档/);
  assert.doesNotMatch(ui.box.textContent, /暂无归档/);
  await open(trigger);
  await open(trigger);
  assert.match(ui.box.textContent, /暂无归档/);
});

test("only a confirmed scoped archive removes the selected chat from the next selection", async t => {
  const refresh = [], calls = [];
  const ui = rail(t, {request:async (op,args) => {
    calls.push([op,args]);
    return {archived:calls.length > 1};
  },onMutateChats:cid=>refresh.push(cid)});
  async function archive() {
    await open(ui.byLabel("会话操作菜单：" + task));
    await open(ui.byLabel("归档会话"));
  }
  await archive();
  assert.deepEqual(refresh, []);
  assert.match(ui.box.textContent, /归档结果未确认/);
  await archive();
  assert.deepEqual(refresh, ["one"]);
  assert.deepEqual(calls[1], ["archive",{project:"b",chat:"one",archived:true}]);
});

test("restores report exact scope to the inventory even without a current selection", async t => {
  const actions = [];
  const rows = {projects:[{id:"p",title:"课题"}],tasks:[{id:"same",project:"q",title:"任务"}]};
  const ui = rail(t, {activeProject:null, curPid:"", curCid:"", projects:[], writable:false,
    request:async op=>op==="archives" ? rows : {archived:false},
    onMutateProjects:(pid,cid)=>actions.push([pid,cid])});
  await open(ui.byLabel("已归档会话箱"));
  await open(ui.byLabel("恢复归档工程 课题"));
  await open(ui.byLabel("恢复归档会话 任务 · q"));
  assert.deepEqual(actions,[["p",null],["q","same"]]);
});

test("a partial archive preserves available rows, offers retry and never claims an empty list", async t => {
  let read = 0;
  const ui = rail(t, {request:async () => ({projects:[], tasks:++read===2 ? [{id:"x",project:"b",title:"可恢复记录"}] : [],
    unavailableProjects:read<3 ? 2 : 0})});
  await open(ui.byLabel("已归档会话箱"));
  assert.match(ui.box.textContent, /2 个项目未能核实/);
  assert.doesNotMatch(ui.box.textContent,/暂无归档/);
  await open(ui.byLabel("重新读取归档"));
  assert.match(ui.box.textContent,/可恢复记录/);
  assert.match(ui.box.textContent, /2 个项目未能核实/);
  await open(ui.byLabel("重新读取归档"));
  assert.match(ui.box.textContent,/暂无归档/);
  assert.doesNotMatch(ui.box.textContent,/未能核实/);
});

test("search distinguishes unavailable projects from no matches without hiding confirmed results", async t => {
  const {root,box,find} = mount(t);
  let reads = 0;
  const request = async () => ({projects:[],tasks:++reads===2?[chats[1]]:[],unavailableProjects:reads<3?1:0});
  root.render(h(CommandPaletteModal,{open:true,request}));
  await t.waitFor(()=>assert.match(box.textContent,/1 个项目未能核实/),{timeout:600});
  await open(box.all().find(el=>el.attrs.role==="tab" && el.textContent.startsWith("对话")));
  assert.doesNotMatch(box.textContent,/暂无结果/);
  await open(find("aria-label","重新搜索项目和对话"));
  await t.waitFor(()=>assert.match(box.textContent,/第二项/));
  assert.match(box.textContent,/1 个项目未能核实/);
  await open(find("aria-label","重新搜索项目和对话"));
  await t.waitFor(()=>assert.match(box.textContent,/暂无结果/));
  assert.doesNotMatch(box.textContent,/未能核实/);
});
