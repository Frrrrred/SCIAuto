import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{CapabilitiesAndSettingsWorkspace:Settings}]=await loadShell("workspaces/settings-workspace.js");

async function openSettings(t) {
  const original=globalThis.sciautoDesktop;
  const dialog=[], probes=[], replies=[];
  const bridge=globalThis.sciautoDesktop={
    platform:"win32",supportsScienceComponents:true,
    configureEnvironment(...args) {
      dialog.push(args);
      return replies.shift()?.();
    },
  };
  t.after(()=>{
    if (original) globalThis.sciautoDesktop=original;
    else delete globalThis.sciautoDesktop;
  });
  const python={id:"python",label:"Python 环境",status:"ok",detail:"Python 3.13.17",
    sample:{mean:4,stdev:2},executionTarget:"workbench",scienceSelection:"workbench"};
  const report={platform:"win32",containerMode:false,safeMode:false,checks:[python],
    workbenchTools:{pdfText:"verified",timeZones:"verified"},
    scienceCapabilities:{sample:"verified",modules:{numpy:false}}};
  const view=mount(t);
  async function request(op,payload) {
    if (payload?.op!=="r16-doctor") return {items:[],sessions:[],pools:{}};
    probes.push(payload.args);
    if (report.offline) throw Error("没有检测结果");
    return structuredClone(report);
  }
  async function render(writable=true) {
    view.root.render(h(Settings,{request,project:{id:"local"},open:true,writable,initialSection:"environment"}));
    await tick();await tick();
  }
  async function click(node) {
    assert.equal(node?.tagName,"BUTTON");
    node.fire("click");
    await tick();await tick();
  }
  const refresh=()=>click(view.box.all().find(node=>node.tagName==="BUTTON" && node.textContent==="重新检测"));
  await render();
  return {...view,render,report,python,bridge,dialog,probes,replies,click,refresh,
    panel:()=>view.find("aria-label","科研组件"),
    manage:()=>view.find("data-configure-environment","science-components")};
}

test("native science management is explicit, single-flight and transmits only a fixed action",async t=>{
  const v=await openSettings(t), first=Promise.withResolvers();
  assert.equal(v.manage()?.textContent,"管理科研组件…");
  assert.equal(v.find("data-environment-loading","true"),undefined);
  assert.match(v.panel().textContent,/工作台 Python.*离线包/);
  assert.deepEqual(v.dialog,[]);
  v.replies.push(()=>first.promise);
  const button=v.manage();
  button.fire("click");button.fire("click");
  await tick();
  assert.deepEqual(v.dialog,[["science-components"]]);
  assert.equal(v.manage().disabled,true);
  assert.equal(v.manage().attrs["aria-busy"],"true");
  assert.ok(v.find("data-environment-loading","true"));
  assert.match(v.panel().textContent,/桌面窗口/);
  v.python.scienceSelection="managed";
  v.python.executionTarget="external";
  first.resolve("saved");
  await tick();await tick();
  assert.deepEqual(v.probes,[{}, {refresh:true}]);
  assert.match(v.panel().textContent,/已选用科研组件/);
  assert.match(v.box.textContent,/科研组件 Python/);
  assert.match(v.panel().textContent,/新建.*任务.*已有.*内核.*重启/);
  assert.doesNotMatch(v.box.textContent,/外部科研 Python/);
  await v.click(v.find("data-environment-check","python"));
  assert.doesNotMatch(v.box.textContent,/使用上方的外部解释器/);
  v.replies.push(()=>"saved");
  v.python.scienceSelection="workbench";
  v.python.executionTarget="workbench";
  await v.click(v.manage());
  assert.match(v.panel().textContent,/工作台 Python/);
  assert.doesNotMatch(v.panel().textContent,/已选用科研组件/);
});

test("package verification, import, environment verification and an override are distinct",async t=>{
  const v=await openSettings(t);
  for (const [result,message] of [["opened",/离线包校验通过/],["installed",/已导入.*选用/],
    ["compared",/已比对依赖清单.*未.*选用/],["exported",/已复核候选.*导出依赖清单/],
    ["configured",/科研环境复核通过/],["busy",/另一项/],["cancelled",/已取消/],["unavailable",/无法打开/]]) {
    v.replies.push(()=>result);
    await v.click(v.manage());
    assert.match(v.panel().textContent,message);
    assert.doesNotMatch(v.panel().textContent,/已选用科研组件|切换成功|全部就绪/);
  }
  v.python.scienceSelection="external";
  v.python.executionTarget="external";
  v.replies.push(()=>"saved");
  await v.click(v.manage());
  assert.match(v.panel().textContent,/SCIAUTO_PYTHON.*优先/);
  assert.doesNotMatch(v.panel().textContent,/已选用科研组件/);
  await v.click(v.find("data-environment-check","python"));
  assert.match(v.box.textContent,/使用上方的外部解释器/);
  delete v.python.scienceSelection;
  await v.refresh();
  assert.match(v.box.textContent,/外部科研 Python.*使用上方的外部解释器/);
  assert.doesNotMatch(v.panel().textContent,/SCIAUTO_PYTHON/);
});

test("invalid environments, lost receipts and failed rechecks have a safe recovery path",async t=>{
  const v=await openSettings(t);
  v.python.scienceSelection="invalid";
  v.python.status="error";
  await v.refresh();
  assert.match(v.panel().textContent,/异常.*切回/);
  for (const response of [()=>{ throw Error("private-path"); },()=>({raw:"private-path"}),()=>"private-path",()=>"__proto__"]) {
    v.replies.push(response);
    await v.click(v.manage());
    assert.match(v.panel().textContent,/未能确认.*复核/);
    assert.doesNotMatch(v.panel().textContent,/private-path|已导入|复核通过/);
  }
  v.python.scienceSelection="managed";
  v.python.status="ok";
  await v.refresh();
  v.report.offline=true;
  v.replies.push(()=>"saved");
  await v.click(v.manage());
  assert.match(v.panel().textContent,/重新检测/);
  assert.doesNotMatch(v.panel().textContent,/已选用科研组件/);
  assert.ok(!v.manage() || v.manage().disabled);
  const count=v.dialog.length;
  if (v.manage()) await v.click(v.manage());
  assert.equal(v.dialog.length,count);
  v.report.offline=false;
  await v.refresh();
  assert.match(v.panel().textContent,/已选用科研组件/);
  assert.equal(v.manage().disabled,false);
});

test("unrecognized or absent component observations never assert a usable environment",async t=>{
  const v=await openSettings(t);
  const summary=()=>v.find("aria-label","科研能力").textContent;
  v.python.scienceSelection="managed";
  v.python.status="error";
  await v.refresh();
  assert.match(v.panel().textContent,/未通过检测.*复核/);
  assert.doesNotMatch(v.panel().textContent,/已选用科研组件/);
  v.python.status="ok";
  v.python.scienceSelection="";
  v.python.executionTarget="external";
  await v.refresh();
  assert.match(summary(),/Python 来源未核验/);
  assert.doesNotMatch(summary(),/外部科研 Python|工作台 Python/);
  v.report.checks=[{id:"gateway",label:"模型服务",status:"ok"}];
  await v.refresh();
  assert.match(summary(),/Python 来源未核验/);
  assert.match(v.panel().textContent,/当前选择未核验/);
});

test("read-only, safe, browser, legacy and non-local hosts cannot enter the native workflow",async t=>{
  const v=await openSettings(t);
  await v.render(false);
  assert.ok(!v.manage());
  v.report.safeMode=true;
  await v.render();
  await v.refresh();
  assert.ok(!v.manage());
  v.report.safeMode=false;
  delete v.bridge.supportsScienceComponents;
  await v.refresh();
  assert.ok(!v.manage());
  assert.match(v.panel().textContent,/更新.*桌面/);
  v.bridge.supportsScienceComponents="true";
  await v.refresh();
  assert.ok(!v.manage());
  v.bridge.supportsScienceComponents=true;
  const launch=v.bridge.configureEnvironment;
  delete v.bridge.configureEnvironment;
  await v.refresh();
  assert.ok(!v.manage());
  v.bridge.configureEnvironment=launch;
  delete globalThis.sciautoDesktop;
  await v.refresh();
  assert.ok(!v.manage());
  globalThis.sciautoDesktop=v.bridge;
  v.bridge.supportsScienceComponents=true;
  v.report.containerMode=true;
  await v.refresh();
  assert.ok(!v.manage());
  v.report.containerMode=false;
  v.report.platform="darwin";
  await v.refresh();
  assert.ok(!v.manage());
  assert.deepEqual(v.dialog,[]);
});
