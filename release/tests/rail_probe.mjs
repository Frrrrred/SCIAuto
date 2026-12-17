// Local production bundle, synthetic project inventory, no service or user profile.
import {createRoot, n} from "./assets/sciauto-jsx-runtime.js";
import {OpenWorkbenchApp} from "./assets/sciauto-open-app.js";

const name = "盲测对照组 / Validation dataset ".repeat(6).trim();
const title = "去噪分析 · 采样差异 / Controlled comparison ".repeat(6).trim();
const projects = Array.from({length:50}, (_, i) => ({
  id:"p"+i, role:"owner", title:i === 36 ? name : "合成研究项目 "+i,
  chats:[
    {id:"shared", title:i === 36 ? title : "初步分析 "+i,
      taskState:i === 36 ? {status:"failed", label:"执行失败"} : {status:"idle", label:"空闲"}},
    {id:"second", title:"验证报告 "+i, taskState:{status:"queued", label:"排队中"}},
  ],
}));
const reads = [];
async function request(op, payload={}) {
  if (op === "projects") return projects;
  if (op === "open") return projects.find(p => p.id === payload.project);
  if (op === "navigation") {
    const tasks = projects.flatMap(p => p.chats.map(c => ({...c, project:p.id, projectTitle:p.title})));
    const matches = row => row.title.includes(payload.query);
    return {projects:projects.filter(matches), tasks:tasks.filter(matches)};
  }
  if (op === "conversation") {
    reads.push(payload.project+"/"+payload.chat);
    const project = projects.find(p => p.id === payload.project);
    const chat = project.chats.find(c => c.id === payload.chat);
    return {project:project.id, id:chat.id, taskState:chat.taskState, messages:[]};
  }
  if (op === "mission-control") return {ok:true, summary:{inboxCount:3},
    coverage:{complete:false, unavailableProjects:1, unavailableSources:[]}};
  return {ok:true, version:"fixture", items:[]};
}

const pick = selector => document.querySelector(selector);
const label = name => pick('[aria-label="'+name+'"]');
const trigger = () => label("切换研究空间与工程");
const selected = () => pick('[data-sidebar-chat][aria-current="true"]');
// Studio promotes native titles to its shared tooltip after mutation delivery.
const tip = node => node?.dataset.sciautoTip ?? node?.title;
const pause = () => new Promise(done => requestAnimationFrame(done));
const press = (node, key, extra={}) =>
  node.dispatchEvent(new KeyboardEvent("keydown", {key, bubbles:true, cancelable:true, ...extra}));
async function until(predicate) {
  const start = performance.now();
  while (!predicate()) {
    if (performance.now()-start > 4000) throw Error("Timeout "+predicate+" "+reads.join(",")+" "+
      (pick("[data-command-palette]")?.innerText.slice(0,180) || document.activeElement?.className));
    await new Promise(done => setTimeout(done, 20));
  }
  return predicate();
}
function type(input, text) {
  input.value = text;
  input.dispatchEvent(new InputEvent("input", {bubbles:true}));
}
function inView(child, parent) {
  const a = child.getBoundingClientRect(), b = parent.getBoundingClientRect();
  if (a.height < 16 || a.top < b.top-1 || a.bottom > b.bottom+1 || a.left < b.left-1 || a.right > b.right+1 ||
      b.top < 0 || b.bottom > innerHeight + 1 || parent.scrollWidth > parent.clientWidth+1)
    throw Error("Clipped "+child.className+" "+JSON.stringify([a,b,parent.scrollWidth,parent.clientWidth]));
}
function truncated(element) {
  if (element.clientWidth < 24 || element.scrollWidth <= element.clientWidth ||
      getComputedStyle(element).textOverflow !== "ellipsis") throw Error("Missing ellipsis on "+element.className);
}
async function search() {
  press(window, "k", {ctrlKey:true});
  const field = await until(() => label("全局搜索课题、会话与工作台动作"));
  await until(() => document.activeElement === field);
  type(field, "采样差异");
  const chosen = () => pick('#sciauto-search-list [role="option"][aria-selected="true"]');
  const result = await until(() => pick("#sciauto-search-list [role=option]")?.textContent.includes("采样差异") && pick("#sciauto-search-list [role=option]"));
  if (result !== chosen() || tip(result) !== title)
    throw Error("Unexpected search title or cursor "+result.outerHTML.slice(0,350));
  if (!result.textContent.includes("执行失败")) throw Error("Status missing in search");
  truncated(result.querySelector("strong"));
  press(field, "Enter", {isComposing:true});
  await pause();
  if (!result.isConnected) throw Error("Input composition selected a conversation");
  press(field, "Enter");
  await until(() => tip(trigger()) === name && tip(selected()) === title && reads.at(-1) === "p36/shared");
}
async function switcher() {
  trigger().click();
  const current = await until(() => pick('[data-switch-project="p36"]'));
  await until(() => document.activeElement === current);
  const menu = label("研究空间菜单");
  if (tip(current) !== name || current.getAttribute("aria-current") !== "true")
    throw Error("Missing switcher title or selection");
  inView(current, menu);
  press(current, "ArrowDown");
  const neighbor = pick('[data-switch-project="p37"]');
  if (document.activeElement !== neighbor) throw Error("Arrow key skipped project");
  inView(neighbor, menu);
  press(neighbor, "Escape");
  await until(() => document.activeElement === trigger() && !label("研究空间菜单"));
}
async function filter() {
  label("筛选当前项目任务").click();
  const field = await until(() => label("搜索研究会话"));
  await until(() => document.activeElement === field);
  type(field, "验证报告");
  await until(() => !pick('[data-sidebar-chat="shared"]'));
  press(field, "Enter");
  await until(() => selected()?.dataset.sidebarChat === "second" && reads.at(-1) === "p36/second");
  press(field, "Escape");
  await until(() => document.activeElement === label("筛选当前项目任务"));
  trigger().click();
  const next = await until(() => pick('[data-switch-project="p37"]'));
  next.click();
  await until(() => reads.at(-1) === "p37/shared" && tip(selected()) === "初步分析 37");
  if (selected().dataset.taskState === "failed") throw Error("Leaked task state between projects");
}

async function probe() {
  createRoot(pick("#fixture")).render(n().createElement(OpenWorkbenchApp, {customRequest:request}));
  await until(() => reads.at(-1) === "p0/shared" && selected());
  await document.fonts.ready;
  await search();
  // WorkbenchProbe runs its final callback only at the last size. Exercise the
  // full project round trip here as well, before capturing each viewport.
  await filter();
  await search();
  await switcher();
  await pause();
  const rail = label("科研工程与工作空间导航");
  if (rail.offsetWidth !== 252 || getComputedStyle(rail).backgroundColor !== "rgb(33, 33, 33)")
    throw Error("Navigation baseline changed");
  if (pick("[data-inbox-badge]")?.textContent !== "3+") throw Error("Incomplete inbox shown as exact");
  const task = selected();
  inView(task, pick(".sciauto-rail-tree-scroll"));
  truncated(trigger().querySelector("strong"));
  truncated(task.querySelector(".sciauto-task-title"));
  const rows = Array.from(rail.querySelectorAll('[data-sidebar-group="projects"]'));
  if (rows.map(row => row.dataset.sidebarItem).join() !== projects.map(p => p.id).join())
    throw Error("Project order changed on selection");
  if (task.dataset.taskState !== "failed" || !task.textContent.includes("执行失败"))
    throw Error("Wrong task state");
  return [innerWidth, innerHeight, devicePixelRatio, rows[36].dataset.sidebarItem,
    task.dataset.sidebarChat, task.dataset.taskState, rail.offsetWidth];
}
window.runInteractions = () => filter().then(() => window.checked=true).catch(e => window.failure=String(e));
probe().then(value => window.result=value).catch(e => window.failure=String(e));
