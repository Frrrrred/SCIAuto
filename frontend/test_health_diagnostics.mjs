import test from "node:test";
import assert from "node:assert/strict";
import {rpcRequest} from "./open_shell/api/rpc-client.js";
import {loadShell, h, mount, tick} from "./tests/shell_dom.mjs";

const ids = ["process", "listener", "protocol", "api", "auth", "ready", "business", "consistency"];
const components = ["service", "desktop", "frontend", "wheel", "container", "python", "science", "proxy"];
function health() {
  return {
    schemaVersion:1, checkedAt:1731600000, lastSuccessAt:null, status:"ok", port:45122,
    layers:ids.map(id => ({id, status:"ok", detail:"已核实。", attempted:"已检查。", action:"", impact:""})),
    components:components.map(id => ({id, status:"ok", source:"运行中服务", version:"1.0.9", detail:"已读取。"})),
  };
}

function install(t, key, value) {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, key);
  Object.defineProperty(globalThis, key, {value, configurable:true});
  t.after(() => descriptor ? Object.defineProperty(globalThis, key, descriptor) : delete globalThis[key]);
}

async function panel(t, props) {
  const [{HealthDiagnostics}] = await loadShell("components/health-diagnostics.js");
  const view = mount(t);
  const render = extra => view.root.render(h(HealthDiagnostics, {...props, ...extra}));
  render();
  await tick();
  return {...view, render, click:async action => {
    view.find("data-health-action", action).fire("click");
    await tick();
  }};
}

test("health observes the original RPC failure without automatic session refresh, redirect or error disclosure", async t => {
  let renewals = 0, replies = [
    Response.json({code:"window_session_expired", error:"Bearer private"}, {status:403}),
    new Response("private", {status:200}),
  ];
  install(t, "window", {sciautoDesktop:{refreshSession(){renewals++;}}});
  const calls = [];
  install(t, "fetch", async (path, opts) => {
    calls.push([path, opts.redirect]);
    if (!replies.length) throw Error("private");
    return replies.shift();
  });
  await assert.rejects(rpcRequest("health"), e => e.code === "window_session_expired" && !/private/.test(e.message));
  await assert.rejects(rpcRequest("health"), e => e.status === 200 && !/private/.test(e.message));
  await assert.rejects(rpcRequest("health"), e => e.transportFailure && !/private/.test(e.message));
  assert.equal(renewals, 0);
  assert.deepEqual(calls, Array(3).fill(["/local/health", "error"]));
});

test("user opens one read-only report with actual build evidence, then refreshes or closes", async t => {
  const calls = [];
  install(t, "window", {sciautoDesktop:{version:"1.0.9", build:"abc1234", other:"secret"}});
  install(t, "document", {querySelector:selector => selector.includes("sciauto-build") ? {content:"a".repeat(64)} : null});
  const {box, click, find} = await panel(t, {compact:true, project:"p", request:async (name, payload) => {
    calls.push([name, payload]);
    return health();
  }});
  assert.equal(calls.length, 0);
  await click("open");
  assert.deepEqual(calls, [["health", {project:"p", build:"a".repeat(64), desktopVersion:"1.0.9", desktopBuild:"abc1234"}]]);
  for (const id of ids) assert.equal(find("data-health-layer", id).attrs["data-health-status"], "ok");
  assert.equal(find("data-health-report", "ok").attrs.role, "status");
  assert.match(box.textContent, /45122/);
  assert.match(find("data-health-component", "desktop").textContent, /1\.0\.9/);
  assert.doesNotMatch(box.textContent, /1970|secret/);
  await click("refresh");
  assert.equal(calls.length, 2);
  await click("close");
  assert.equal(find("data-health-layer", "process"), undefined);
});

test("legacy responses, contradictory layers and unsafe component data cannot render a false all-clear", async t => {
  const bad = health();
  bad.layers.pop();
  bad.layers.push({...bad.layers[0]});
  bad.layers[1].detail = "https://user:private@host/path";
  Object.assign(bad.components[0], {version:"C:\\private", source:"token=private", detail:"Bearer private"});
  bad.components.reverse();
  const replies = [{ok:true, checks:["private"]}, bad];
  const {box, click, find} = await panel(t, {autoOpen:true, request:async () => replies.shift()});
  assert.equal(find("data-health-layer","process").attrs["data-health-status"], "unknown");
  await click("refresh");
  for (const id of ["process","consistency"]) assert.equal(find("data-health-layer",id).attrs["data-health-status"], "unknown");
  assert.equal(find("data-health-report","ok"), undefined);
  assert.doesNotMatch(box.textContent, /private/);
});

test("connection, expired window, ordinary 403, older service and backend error stay distinct", async t => {
  const failures = [{transportFailure:true}, {status:403, code:"window_session_expired"}, {status:403}, {status:404}, {status:503}];
  const {box, click, find} = await panel(t, {request:async () => { throw Object.assign(Error("private"), failures.shift()); }});
  for (const [action, layer, pattern] of [
    ["open","protocol", /连接/], ["refresh","auth", /已失效/], ["refresh","api", /拒绝/],
    ["refresh","api", /不支持/], ["refresh","api", /未完成/],
  ]) {
    await click(action);
    assert.match(find("data-health-layer", layer).textContent, pattern);
    assert.match(box.textContent, /影响.*已做.*建议/);
    assert.equal(find("data-health-layer","process").attrs["data-health-status"], "unknown");
    assert.doesNotMatch(box.textContent, /private/);
  }
});

test("stale completion after a project change cannot overwrite a warning or leak a previous result", async t => {
  const pending = [];
  const request = (name, {project}, signal) => new Promise(resolve => pending.push({name, project, signal, resolve}));
  const {box, render, click, find} = await panel(t, {autoOpen:true, project:"a", request});
  render({project:"b"});
  await tick();
  assert.ok(pending[0].signal.aborted);
  assert.equal(pending[1].project,"b");
  const report = health();
  Object.assign(report.components[1], {status:"warning", detail:"桌面组件存在版本冲突。"});
  pending[1].resolve(report);
  await tick();
  pending[0].resolve(health());
  await tick();
  assert.ok(find("data-health-report","warning"));
  assert.match(box.textContent, /版本冲突/);
  await click("refresh");
  assert.doesNotMatch(box.textContent, /版本冲突/);
  await click("close");
  assert.ok(pending[2].signal.aborted);
});

test("settings offers a separate health check in a read-only project without invoking a second environment probe", async t => {
  const [{CapabilitiesAndSettingsWorkspace:Settings}] = await loadShell("workspaces/settings-workspace.js");
  const {root, find} = mount(t);
  const calls = [];
  const request = async (name, payload) => {
    calls.push([name,payload]);
    return name === "health" ? health() : {items:[], checks:[]};
  };
  root.render(h(Settings, {request, project:{id:"readonly"}, writable:false, initialSection:"environment"}));
  await tick(); await tick();
  assert.equal(calls.some(([op]) => op === "health"), false);
  const offset = calls.length;
  find("data-health-action", "open").fire("click");
  await tick();
  assert.deepEqual(calls.slice(offset), [["health",{project:"readonly"}]]);
  assert.ok(find("data-health-report", "ok"));
});

test("unsupported desktop version strings never invalidate an otherwise usable check", async t => {
  install(t,"window",{sciautoDesktop:{version:"not-a-version", build:"wrong!"}});
  install(t,"document",{querySelector:() => ({content:"A".repeat(64)})});
  const calls = [];
  await panel(t, {autoOpen:true, request:async (_,input) => { calls.push(input); return health(); }});
  assert.deepEqual(calls,[{project:null, build:"a".repeat(64)}]);
});

test("eight verified layers remain distinct from an unverified component and a missing component", async t => {
  const report = health();
  report.lastSuccessAt = report.checkedAt;
  for (const component of report.components.slice(-3)) Object.assign(component, {status:"unknown",version:null});
  const {box, find, click} = await panel(t, {autoOpen:true, request:async () => report});
  assert.ok(find("data-health-report","ok"));
  assert.match(box.textContent,/最近通过.*3 项未核实/);
  assert.equal(find("data-health-component","science").attrs["data-health-status"], "unknown");
  report.components[0].status = "bad";
  await click("refresh");
  assert.ok(find("data-health-report","warning"));
  report.components.shift();
  await click("refresh");
  assert.ok(find("data-health-report","warning"));
  assert.match(box.textContent,/组件信息不完整/);
});

test("an invalid or missing listening port downgrades the listener only, without comparing the ingress", async t => {
  const report = health();
  const {find, click} = await panel(t, {request:async () => report});
  for (const port of [0, "8080", -1, 65536, 1.5, null, undefined]) {
    report.port = port;
    await click(port === 0 ? "open" : "refresh");
    assert.ok(find("data-health-report","warning"));
    assert.equal(find("data-health-layer","listener").attrs["data-health-status"],"unknown");
    assert.equal(find("data-health-layer","api").attrs["data-health-status"],"ok");
  }
  report.port = 65535;
  await click("refresh");
  assert.ok(find("data-health-report","ok"));
});

test("a timed-out diagnosis aborts only its own read and ignores a late success", async t => {
  t.mock.timers.enable({apis:["setTimeout"]});
  const [{HealthDiagnostics}] = await loadShell("components/health-diagnostics.js");
  const {root, box} = mount(t);
  const pending = Promise.withResolvers();
  let controller;
  root.render(h(HealthDiagnostics, {autoOpen:true, request:(_, input, signal) => {controller=signal;return pending.promise;}}));
  await new Promise(resolve => setImmediate(resolve));
  t.mock.timers.tick(8001);
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(controller.aborted);
  pending.resolve(health());
  await new Promise(resolve => setImmediate(resolve));
  assert.match(box.textContent,/诊断连接超时/);
});

async function failedStartup(t, reason) {
  const [{OpenWorkbenchApp}] = await loadShell("open-workbench.js");
  const win = new EventTarget();
  win.location = {pathname:"/",search:""};
  win.history = {pushState:() => assert.fail("health should not navigate")};
  install(t,"window",win);
  const {root, box, find} = mount(t);
  const probes = [];
  const customRequest = async (op, payload) => {
    if (op === "projects") throw Object.assign(Error("private connection"), reason);
    if (op === "health") { probes.push(payload); return health(); }
    return {};
  };
  root.render(h(OpenWorkbenchApp,{customRequest}));
  await tick(); await tick();
  assert.doesNotMatch(box.textContent, /private connection/);
  assert.equal(probes.length,0);
  return {box, find, probes, win};
}

for (const [reason, hint] of [
  [{status:403, code:"window_session_expired"}, "窗口身份已失效"],
  [{status:403}, "工作台拒绝访问"],
  [{status:503}, "初始化工作台失败"],
]) {
  test("startup diagnosis never discloses raw RPC text for " + hint, async t => {
    const {box, find} = await failedStartup(t, reason);
    assert.ok(box.textContent.includes(hint));
    assert.ok(find("data-health-action","diagnose"));
  });
}

test("startup connection failure and desktop shortcut both open the report without changing workspace", async t => {
  const {win, find, probes} = await failedStartup(t, {transportFailure:true});
  find("data-health-action","diagnose").fire("click");
  await tick();
  assert.ok(find("data-health-report","ok"));
  find("data-health-action","close").fire("click");
  await tick();
  assert.equal(find("data-health-report","ok"),undefined);
  win.dispatchEvent(new CustomEvent("sciauto-desktop-shortcut", {detail:{action:"health"}}));
  await tick();
  assert.ok(find("data-health-report","ok"));
  assert.deepEqual(probes, [{project:null},{project:null}]);
  const tray = new CustomEvent("sciauto-desktop-shortcut", {cancelable:true, detail:{action:"health"}});
  assert.equal(win.dispatchEvent(tray),false,"handled health shortcut must prevent a native page reload");
  assert.ok(tray.defaultPrevented);
  assert.equal(win.dispatchEvent(new CustomEvent("sciauto-desktop-shortcut",
    {cancelable:true,detail:{action:"unrecognized"}})),true);
});
