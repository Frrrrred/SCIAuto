import test from "node:test";
import { getEventListeners } from "node:events";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
import { macTypstCommand } from "./ui/mac-typst.js";

const [{ HostsAndComputeWorkspace: Hosts }, { CapabilitiesAndSettingsWorkspace: Settings },
  { ProcessMonitorModal: Monitor }, {OpenWorkbenchApp}] = await loadShell("workspaces/hosts-workspace.js",
    "workspaces/settings-workspace.js", "../ui/process-monitor.js", "open-workbench.js");

function report(containerMode = true) {
  const rows = [
    ["gateway", "模型服务", "ok", "可用模型 9 项"],
    ["python", "Python 环境", "ok", "Python 3.12.16 (/usr/local/bin/python3)"],
    ["r", "R 环境", "optional", "未检测到可执行文件"],
    ["docker", "Docker 引擎", "optional", "未检测到可执行文件"],
    ["tex_typst", "LaTeX / Typst 编译器", "optional", "XeLaTeX 缺失 · Python Typst 就绪",
      [{id:"xelatex", label:"XeLaTeX", ok:false}, {id:"typst", label:"Python Typst", ok:true}]],
  ];
  if (containerMode) rows.push(["container_sidecars", "容器沙箱服务", "warn", "三项服务",
    ["science-runner", "typesetter", "paper-mcp"].map(id => ({id, label:id, ok:id !== "paper-mcp"}))]);
  return {containerMode, checks:rows.map(([id,label,status,detail,components]) => ({id,label,status,detail,components}))};
}

test("image readiness belongs to the inspection that started after a notebook failure", async () => {
  const [{createEnvironmentView}]=await loadShell("../ui/environment-checks.js");
  const view=createEnvironmentView(), pending=Promise.withResolvers(), cli={detail:"Docker 29"};
  assert.equal(view.snapshot().imageSequence,0);
  const running=view.inspect(()=>pending.promise,"p",cli);
  assert.equal(view.snapshot().imageSequence,1);
  assert.equal(view.snapshot().image.sequence,1);
  pending.resolve({state:"ready",detail:"ok",imageId:"bad"});
  await running;
  assert.ok(!view.snapshot().image.ready);
  await view.inspect(async()=>({state:"ready",detail:"available",imageId:"sha256:"+"4".repeat(64)}),"p",cli);
  const image=view.snapshot().image;
  assert.equal(image.sequence,2);
  assert.equal(image.ready,true);
  view.beginProbe(true);
  assert.equal(view.snapshot().image,null);
  assert.equal(view.snapshot().imageSequence,2);
});

test("only the latest explicit recheck can certify an environment for a returning task",async()=>{
  const [{createEnvironmentView}]=await loadShell("../ui/environment-checks.js");
  const view=createEnvironmentView(), doctor=report(false);
  assert.equal(view.snapshot().probeSequence,0);
  const visit=view.beginProbe(false);
  view.finishProbe("p",doctor,visit);
  assert.equal(view.snapshot().probe,null);
  const late=view.beginProbe(true), refresh=view.beginProbe(true);
  view.finishProbe("p",doctor,refresh);
  view.finishProbe("old",report(true),late);
  assert.deepEqual(view.snapshot().probe,{project:"p",doctor,sequence:3});
  view.checkOnReturn("tex_typst");
  const missing=view.beginProbe(false);
  assert.ok(missing.fresh);
  assert.equal(view.snapshot().probe,null);
  view.finishProbe("p",undefined,missing);
  assert.equal(view.snapshot().probe,null);
});

async function screen(t, View, options = {}) {
  const {root, box, find} = mount(t);
  const calls = [], actions = [], diagnostics=[], catalogues=[];
  const request = async (op, payload) => {
    const action=payload?.args?.action || op;
    if (["builtin-skills","lab-catalog","connectors"].includes(action)) catalogues.push(action);
    if (["context-timeline","runtime-catalogue","tool-events"].includes(action)) diagnostics.push(action);
    if (payload?.op === "r16-doctor") {
      calls.push(payload);
      return options.read ? options.read(payload) : report();
    }
    if (op === "terminal-create") throw Error("offline");
    if (op === "tool-events") return [{seq:1,tool:"inspect",kind:"result",callId:"example-call"}];
    return {items:[],sessions:[],pools:{}};
  };
  async function render(extra = {}) {
    root.render(h(View, {request, project:{id:"p"}, session:{id:"s"}, writable:true, open:true,
      initialSection:"environment", onOpenSurface:path => actions.push(path),
      onNavigateSurface:path => actions.push(path), onClose:() => actions.push("close"), ...extra}));
    await tick(); await tick();
  }
  await render(options.props);
  const click = async el => { assert.equal(el?.tagName, "BUTTON"); el.fire("click"); await tick(); };
  const card = id => find("data-environment-check", id);
  const details = () => find("data-environment-detail", "true");
  const button = text => box.all().find(n => n.tagName === "BUTTON" && n.textContent.trim() === text);
  return {box, find, card, details, click, button, render, calls, actions, diagnostics, catalogues};
}

for (const [name, View] of [["主机",Hosts],["运行状态",Monitor]]) {
  test(name+" · direct access without mounting or fetching another environment matrix", async t => {
    const v = await screen(t, View);
    assert.equal(v.calls.length,0);
    assert.equal(v.find("data-doctor-matrix","true"),undefined);
    if (View===Hosts) await v.click(v.button("刷新状态"));
    await v.click(v.button("环境管理") || v.find("data-open-environment","true"));
    assert.deepEqual(v.actions,View===Monitor ? ["close","/settings/environment"] : ["/settings/environment"]);
    assert.equal(v.calls.length,0);
  });
}

test("环境管理 · one keyboard-accessible control per check, no changes on inspection, explicit refresh", async t => {
    const v = await screen(t, Settings);
    assert.equal(v.button("环境管理").attrs["aria-selected"],"true");
    assert.deepEqual(v.diagnostics,[]);
    assert.equal(v.calls.length, 1);
    assert.equal(v.box.all().filter(n => n.attrs["data-environment-check"]).length, 6);
    assert.match(v.card("tex_typst").textContent,/1 \/ 2 就绪/);
    assert.match(v.card("container_sidecars").textContent,/2 \/ 3 就绪/);
    assert.match(v.card("gateway").textContent,/可用模型 9 项/);
    assert.match(v.card("r").textContent,/R 待确认/);
    assert.match(v.card("docker").textContent,/由宿主机管理/);
    assert.match(v.card("python").textContent,/3\.12\.16/);
    for (const {id,label} of report().checks) {
      await v.click(v.card(id));
      assert.equal(v.card(id).attrs["aria-expanded"], "true");
      assert.match(v.details().textContent, new RegExp(label));
      assert.equal(v.box.all().filter(n => n.attrs["data-environment-detail"]).length, 1);
    }
    assert.match(v.details().textContent,/paper-mcp.*离线/);
    assert.deepEqual(v.actions,[]);
    assert.equal(v.calls.length,1);
    await v.click(v.button("重新检测"));
    assert.equal(v.calls.length,2);
    assert.deepEqual(v.calls.at(-1).args,{refresh:true});
    await v.click(v.card("container_sidecars"));
    assert.equal(v.details(),undefined);
    await v.click(v.card("gateway"));
    await v.click(v.button("管理模型连接"));
    assert.deepEqual(v.actions, ["/settings/models"]);
  });

test("the sample is only shown for a checked Python runtime",async t=>{
  const result=report(false);
  const python=result.checks.find(check=>check.id==="python");
  python.sample={mean:4,stdev:2};
  const v=await screen(t,Settings,{read:()=>structuredClone(result)});
  await v.click(v.card("python"));
  assert.match(v.details().textContent,/均值 4.*样本标准差 2/);
  delete python.sample;
  await v.click(v.button("重新检测"));
  assert.doesNotMatch(v.details().textContent,/均值 4/);
});

test("environment can be refreshed directly before expanding a card, preserving an open selection",async t=>{
  const v=await screen(t,Settings);
  assert.match(v.box.textContent,/工作台容器/);
  await v.click(v.button("重新检测"));
  assert.deepEqual(v.calls.map(c=>c.args),[{}, {refresh:true}]);
  await v.click(v.card("r"));
  assert.equal(v.box.all().filter(n=>n.tagName==="BUTTON" && n.textContent==="重新检测").length,1);
  await v.click(v.button("重新检测"));
  assert.match(v.details().textContent,/R 环境/);
});

test("main settings do not duplicate sidebar destinations or fetch unrelated inventories",async t=>{
  const v=await screen(t,Settings,{props:{initialSection:undefined}});
  const tabs=()=>v.find("aria-label","能力与设置子页签").all().filter(n=>n.attrs.role==="tab");
  assert.deepEqual(tabs().map(n=>n.textContent),["模型服务 · 套餐","环境管理","规则","连接器","上下文与诊断","工单","关于与更新"]);
  assert.equal(v.button("规则").attrs["aria-selected"],"true");
  assert.deepEqual(v.catalogues,[]);
  await v.click(v.button("环境管理"));
  await tick();
  assert.deepEqual(v.catalogues,[]);
  assert.equal(v.calls.length,1);
  await v.click(v.button("连接器"));
  await tick();
  assert.deepEqual(v.catalogues,["connectors"]);
  assert.ok(!v.card("python"));
  assert.equal(v.calls.length,1);
});

test("standalone settings tabs keep skill and agent access without eager catalogue loading",async t=>{
  const v=await screen(t,Settings,{props:{onNavigateSurface:undefined}});
  assert.deepEqual(v.catalogues,[]);
  assert.ok(v.button("智能体"));
  assert.ok(v.button("模型服务 · 套餐"));
  await v.click(v.button("技能"));
  await tick();
  assert.ok(v.button("技能 (0)"));
  assert.ok(v.catalogues.includes("builtin-skills"));
  assert.ok(v.catalogues.includes("lab-catalog"));
  assert.ok(v.find("data-ecosystem-hub","true"));
  assert.ok(!v.card("python"));
  await v.render({onNavigateSurface:undefined,initialSection:"agents"});
  assert.equal(v.button("智能体").attrs["aria-selected"],"true");
});

test("browser installation choices are scoped to the missing local component", async t => {
  const v = await screen(t, Settings, {read:()=>report(false)});
  const links = () => v.details().all().filter(n=>n.tagName==="A");
  await v.click(v.card("r"));
  assert.match(v.card("r").textContent,/未检测到可执行文件/);
  assert.match(v.card("docker").textContent,/未检测到可执行文件/);
  assert.deepEqual(links().map(n=>n.attrs.href),["https://cran.r-project.org/"]);
  await v.click(v.card("tex_typst"));
  assert.deepEqual(links().map(n=>n.attrs.href),["https://miktex.org/download"]);
  assert.match(v.details().textContent,/Python Typst.*就绪/);
  assert.ok(links().every(a=>a.attrs.rel?.includes("noopener")));
  await v.click(v.card("docker"));
  assert.match(links()[0].attrs.href,/^https:\/\/www\.docker\.com\//);
});

test("successful version probes show versions on cards, tooltips and details without setup reminders", async t=>{
  const sample=report(false);
  const [, , r,docker,tex]=sample.checks;
  const version="Rscript (R) version 4.6.2 (2026-10-29)";
  const engine="XeTeX 3.141592653-2.6-0.999998 (TeX Live 2026)";
  Object.assign(r,{status:"ok",detail:"Rscript.exe (exit 0) "+version});
  Object.assign(docker,{status:"ok",detail:"docker.exe (exit 0) Docker version 29"});
  Object.assign(tex.components[0],{ok:true,detail:"xelatex.exe (exit 0) "+engine});
  Object.assign(tex,{status:"ok",detail:tex.components[0].detail+" · Python Typst 就绪"});
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  const title=id=>v.card(id).all().find(n=>n.attrs.title).attrs.title;
  await v.click(v.card("tex_typst"));
  assert.doesNotMatch(v.details().textContent,/PATH|需安装|exit 0/);
  assert.ok(v.details().textContent.includes(engine) && title("tex_typst").startsWith(engine));
  await v.click(v.card("r"));
  assert.equal(title("r"),version);
  assert.match(v.details().textContent,/工作台可检测到 R/);
  assert.equal(v.details().all().find(n=>n.tagName==="CODE").textContent,version);
  assert.match(v.card("r").textContent,/R 环境Rscript \(R\) version/);
  assert.equal(title("docker"),"Docker version 29");
  assert.doesNotMatch(v.box.textContent,/exit 0|PATH/);
  tex.components[1].ok=false;
  docker.detail="docker.exe (exit 0) ";
  Object.assign(tex,{status:"optional",detail:tex.components[0].detail+" · Python Typst 缺失"});
  await v.click(v.button("重新检测"));
  assert.equal(title("docker"),"docker.exe");
  await v.click(v.card("tex_typst"));
  assert.match(v.details().textContent,/Typst.*工作台.*Python/);
  assert.doesNotMatch(v.details().textContent+title("tex_typst"),/PATH|exit 0/);
});

test("unsuccessful probes keep the original diagnostics and missing XeLaTeX guidance", async t=>{
  const sample=report(false);
  sample.checks[2].detail="Rscript.exe (exit 1) failed";
  sample.checks[4].components[0].detail="xelatex.exe (exit 2) error";
  const v=await screen(t,Settings,{read:()=>sample});
  await v.click(v.card("r"));
  assert.ok(v.card("r").textContent.includes(sample.checks[2].detail));
  assert.ok(v.details().textContent.includes(sample.checks[2].detail));
  assert.match(v.details().textContent,/Rscript 所在目录加入 PATH/);
  await v.click(v.card("tex_typst"));
  assert.match(v.details().textContent,/xelatex.exe \(exit 2\) error.*PATH/);
  assert.doesNotMatch(v.details().textContent,/Typst 需安装/);
});

function focusEvents(t) {
  const previous=globalThis.window;
  globalThis.window=new EventTarget();
  t.after(()=>{if(previous)globalThis.window=previous;else delete globalThis.window;});
  return ()=>globalThis.window.dispatchEvent(new Event("focus"));
}

test("returning from an official download refreshes the selected card exactly once",async t=>{
  const focus=focusEvents(t);
  const v=await screen(t,Settings,{read:payload=>{
    const sample=report(false);
    if (payload.args.refresh) Object.assign(sample.checks[2],{status:"ok",detail:"Rscript 4.5"});
    return sample;
  }});
  await v.click(v.card("r"));
  focus();
  assert.equal(v.calls.length,1);
  v.details().all().find(n=>n.tagName==="A").fire("click");
  await tick();
  assert.equal(v.calls.length,1);
  assert.match(v.details().textContent,/返回.*自动.*检测/);
  focus(); focus(); await tick();
  assert.deepEqual(v.calls.map(p=>p.args),[{}, {refresh:true}]);
  assert.match(v.details().textContent,/Rscript 4.5/);
  assert.doesNotMatch(v.details().textContent,/返回.*自动.*检测/);
  assert.ok(!v.details().all().some(n=>n.tagName==="A"));
});

test("installer rechecks follow the project, survive tabs and consume a manual refresh",async t=>{
  const focus=focusEvents(t);
  const v=await screen(t,Settings,{read:()=>report(false)});
  const open=()=>v.details().all().find(n=>n.tagName==="A").fire("click");
  await v.click(v.card("docker"));
  assert.equal(getEventListeners(window,"focus").length,1);
  open();
  await v.click(v.button("规则"));
  assert.equal(getEventListeners(window,"focus").length,0);
  focus();
  assert.equal(v.calls.length,1);
  await v.click(v.button("环境管理"));
  assert.deepEqual(v.calls.at(-1).args,{refresh:true});
  open();
  await v.click(v.button("重新检测"));
  focus();
  assert.equal(v.calls.length,3);
  open();
  await v.render({project:{id:"other"}});
  focus();
  assert.equal(v.details(),undefined);
  assert.deepEqual(v.calls.map(p=>p.args),[{}, {refresh:true}, {refresh:true}, {}]);
});

test("Mac Typst command accepts only the app's own environment directory names",()=>{
  assert.match(macTypstCommand("venv"),/\/SCIAuto\/venv\/bin\/python"/);
  for (const invalid of [null,["venv"],"venv\n","venv-10","venv-a589beef1c42cc4A","venv/../other","venv$(pwd)"])
    assert.equal(macTypstCommand(invalid),undefined);
});

for (const platform of ["win32","darwin"]) test(platform+" Typst offers a preview and copy only for a verified missing desktop component", async t=>{
  const mac=platform==="darwin", target=mac ? "macVenv" : "windowsVenv";
  const focus=focusEvents(t);
  const old=globalThis.sciautoDesktop, writes=[];
  globalThis.sciautoDesktop={platform};
  t.after(()=>{if(old)globalThis.sciautoDesktop=old;else delete globalThis.sciautoDesktop;});
  const clipboard=Object.getOwnPropertyDescriptor(navigator,"clipboard");
  Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async text=>writes.push(text)}});
  t.after(()=>{if(clipboard)Object.defineProperty(navigator,"clipboard",clipboard);else delete navigator.clipboard;});
  const sample=report(false), part=sample.checks[4].components[1];
  sample.platform=platform;
  sample.safeMode=false;
  Object.assign(part,{ok:false,[target]:"venv-a589beef1c42cc40"});
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  await v.click(v.card("tex_typst"));
  const copy=()=>v.button("复制 Typst 安装命令");
  assert.ok(copy());
  assert.ok(!v.details().all().some(n=>n.attrs.role==="status"));
  assert.deepEqual(writes,[]);
  const command=v.details().all().find(n=>n.tagName==="CODE").textContent;
  if (mac) {
    assert.equal(command,'(py="$HOME/Library/Application Support/SCIAuto/venv-a589beef1c42cc40/bin/python" && "$py" -IB -m ensurepip && "$py" -IB -m pip --isolated --require-virtualenv install --index-url https://pypi.org/simple --only-binary=:all: --no-deps typst==0.15.2)');
    assert.doesNotMatch(v.details().textContent,/PowerShell/);
  } else assert.match(command,/^\S.*"\$env:LOCALAPPDATA\\SCIAuto\\venv-a589beef1c42cc40\\Scripts\\python\.exe".*-I -m ensurepip.*if \(\$\?\).* -I -m pip --isolated --require-virtualenv install .*--only-binary=:all:.*typst==0\.15\.2/);
  await v.click(copy());
  assert.deepEqual(writes,[command]);
  assert.match(v.details().textContent,mac ? /已复制.*终端/ : /已复制.*PowerShell/);
  part.ok=true;
  focus(); await tick();
  assert.deepEqual(v.calls.at(-1).args,{refresh:true});
  assert.ok(!copy());
  assert.deepEqual(v.details().all().filter(n=>n.tagName==="A").map(n=>n.attrs.href),[mac ? "https://tug.org/mactex/" : "https://miktex.org/download"]);
  part.ok=false;
  for (const name of ["venv-abcdef1234567890\n","venv; exit","venv-12","C:\\venv",["venv"],null]) {
    part[target]=name;
    await v.click(v.button("重新检测"));
    assert.ok(!copy());
  }
  part[target]="venv";
  sample.checks[4].status="ok";
  await v.click(v.button("重新检测"));
  assert.ok(!copy());
  sample.checks[4].status="optional";
  await v.click(v.button("重新检测"));
  navigator.clipboard.writeText=()=>{throw Error("denied");};
  await v.click(copy());
  assert.match(v.details().textContent,/手动复制/);
  assert.doesNotMatch(v.details().textContent,/已复制/);
  await v.render({writable:false});
  assert.ok(!copy());
  await v.render();
  for (const [key,bad] of [["platform","linux"],["safeMode",true],["containerMode",true]]) {
    const initial=sample[key];
    sample[key]=bad;
    await v.click(v.button("重新检测"));
    assert.ok(!copy());
    sample[key]=initial;
  }
  delete globalThis.sciautoDesktop;
  await v.click(v.button("重新检测"));
  assert.ok(!copy());
  assert.deepEqual(writes,[command]);
});

function desktopInstallation(t,install,platform="win32") {
  const prior=globalThis.sciautoDesktop, invoked=[];
  globalThis.sciautoDesktop={
    platform,
    configureEnvironment:async id=>{invoked.push("configure:"+id);return "cancelled";},
    installDependency:async id=>{invoked.push(id);return install(id);},
  };
  t.after(()=>{if(prior)globalThis.sciautoDesktop=prior;else delete globalThis.sciautoDesktop;});
  const sample={...report(false),platform,safeMode:false};
  const [xe,typst]=sample.checks[4].components;
  Object.assign(typst,{ok:false,[platform==="darwin" ? "macVenv" : "windowsVenv"]:"venv"});
  return {sample,invoked,typst,xe};
}

for (const container of [false,true]) {
  test("explicit full local image build · "+(container?"Linux container via desktop":"native desktop"),async t=>{
    const {invoked}=desktopInstallation(t);
    const sample={...report(container),platform:container?"linux":"win32",safeMode:false};
    const job=Promise.withResolvers();
    Object.assign(globalThis.sciautoDesktop,{
      supportsLocalImageBuild:true,
      configureEnvironment(...args){invoked.push(args); return job.promise;},
    });
    const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
    const build=()=>v.find("data-configure-environment","docker-build");
    await v.click(v.card("docker"));
    assert.deepEqual(invoked,[]);
    assert.match(v.details().textContent,/工作台.*文献.*计算.*排版.*SCIAutoMemory 镜像可单独获取/);
    assert.match(build().textContent,/从零构建/);
    const button=build();
    button.fire("click"); button.fire("click"); await tick();
    assert.deepEqual(invoked,[["docker-build"]]);
    assert.ok(build().disabled && v.button("配置 Docker").disabled);
    assert.equal(build().attrs["aria-busy"],"true");
    assert.equal(v.find("data-environment-loading","true")?.attrs["aria-hidden"],"true");
    assert.match(v.details().textContent,/等待.*向导/);
    await v.click(v.button("规则")); job.resolve("configured"); await tick();
    await v.click(v.button("环境管理"));
    assert.ok(!v.find("data-environment-loading","true"));
    assert.ok(!build().disabled);
    const receipt=v.find("aria-label","本地镜像构建").all().find(n=>n.attrs.role==="status");
    assert.match(receipt.textContent,/重启.*重新检测/);
    assert.doesNotMatch(v.details().textContent,/镜像已就绪|SCIAutoMemory 已启动|Hindsight/);
    assert.deepEqual(invoked,[["docker-build"]]);
  });
}

test("local image build · inert, fixed CLI fallback on browser, older and non-Windows desktops",async t=>{
  const {sample,invoked}=desktopInstallation(t);
  sample.checks[3].detail="Docker 29 && bogus";
  const v=await screen(t,Settings,{read:()=>sample});
  await v.click(v.card("docker"));
  const win=globalThis.sciautoDesktop;
  for(const bridge of [win,{...win,supportsLocalImageBuild:"true"},
      {...win,platform:"darwin",supportsLocalImageBuild:true},{platform:"win32",supportsLocalImageBuild:true},
      {platform:"linux"},undefined]){
    globalThis.sciautoDesktop=bridge;
    await v.render();
    assert.ok(!v.find("data-configure-environment","docker-build"));
    const fallback=v.find("data-local-build-guide","true");
    assert.match(fallback.textContent,/宿主机.*停止.*--state/);
    const command=fallback.all().find(n=>n.tagName==="CODE").textContent;
    assert.match(command,/local_setup\.py configure --runtime \. --mode local-docker --build-from-source$/);
    assert.doesNotMatch(command,/bogus|--(?:include|download)-memory/);
    assert.match(fallback.textContent,/SCIAutoMemory.*--include-memory/);
    const platform=bridge?.platform || sample.platform;
    if (platform==="darwin") {
      assert.doesNotMatch(fallback.textContent,/--download-memory|fetch-memory|Windows|SCIAuto\.exe/);
    } else if (platform==="win32") {
      assert.match(fallback.textContent,/SCIAuto\.exe --download-memory/);
      assert.doesNotMatch(fallback.textContent,/fetch-memory|--quiet/);
    } else {
      assert.match(fallback.textContent,/Linux.*amd64.*local_setup\.py fetch-memory --runtime \./);
      assert.doesNotMatch(fallback.textContent,/SCIAuto\.exe/);
    }
    assert.doesNotMatch(fallback.textContent,/hindsight/i);
  }
  assert.deepEqual(invoked,[]);
});

test("local image build · explicit permission and current report required, failures stay private",async t=>{
  const {sample,invoked}=desktopInstallation(t);
  let failure=false;
  const result=Promise.withResolvers();
  Object.assign(globalThis.sciautoDesktop,{
    supportsLocalImageBuild:true,configureEnvironment:id=>{invoked.push(id);return result.promise;},
  });
  const v=await screen(t,Settings,{read:()=>{if(failure)throw Error("offline");return structuredClone(sample);}});
  const build=()=>v.find("data-configure-environment","docker-build");
  await v.click(v.card("docker"));
  await v.render({writable:false});
  assert.ok(!build() && !v.find("data-local-build-guide","true"));
  await v.render();
  for(const safe of [true,undefined,false]) {
    sample.safeMode=safe;
    await v.click(v.button("重新检测"));
    assert.equal(!!build(),safe===false);
  }
  failure=true;
  await v.click(v.button("重新检测"));
  assert.ok(!build() || build().disabled);
  build()?.fire("click");
  await tick();
  failure=false;
  await v.click(v.button("重新检测"));
  assert.deepEqual(invoked,[]);
  await v.click(build());
  result.reject(Error("private host detail")); await tick();
  assert.doesNotMatch(v.details().textContent,/private host detail|配置已完成|镜像已就绪/);
  assert.match(v.details().textContent,/未能|未确认/);
  assert.ok(!build().disabled);
});

test("install only the missing desktop dependency, confirm the specific component by a fresh probe",async t=>{
  const {sample,invoked,typst,xe}=desktopInstallation(t,id=>{
    if(id==="xelatex")xe.ok=true;
    if(id==="typst")typst.ok=true;
    if(id==="docker")Object.assign(sample.checks[3],{status:"ok",detail:"Docker version 29"});
    return "installed";
  });
  const v=await screen(t,Settings,{read:p=>p.args.action ? {state:"offline",detail:"未响应"} : structuredClone(sample)});
  const install=id=>v.find("data-install-dependency",id);
  await v.click(v.card("tex_typst"));
  assert.ok(install("xelatex") && install("typst"));
  assert.ok(!v.button("复制 Typst 安装命令"));
  assert.ok(!v.details().all().some(n=>n.tagName==="A"));
  assert.deepEqual(invoked,[]);
  await v.click(install("typst"));
  assert.ok(!install("typst") && install("xelatex"));
  assert.match(v.details().textContent,/Typst 已就绪/);
  await v.click(install("xelatex"));
  assert.match(v.card("tex_typst").textContent,/2 \/ 2 就绪/);
  assert.match(v.details().textContent,/XeLaTeX 已就绪/);
  await v.click(v.card("docker"));
  await v.click(install("docker"));
  assert.ok(!install("docker"));
  assert.match(v.details().textContent,/Docker 客户端已安装.*引擎未连接.*Docker Desktop/);
  assert.doesNotMatch(v.details().textContent,/引擎已就绪/);
  await v.click(v.card("r"));
  await v.click(install("r"));
  assert.match(v.details().textContent,/仍未检测到 R/);
  assert.ok(install("r") && !install("r").disabled);
  assert.deepEqual(invoked,["typst","xelatex","docker","r"]);
  assert.deepEqual(v.calls.map(p=>p.args),[{},{refresh:true},{refresh:true},{refresh:true},{action:"science-image"},{refresh:true}]);
});

test("a verified Docker install inspects the local engine once, keeps manual retry and ignores late results",async t=>{
  const pending=Promise.withResolvers();
  const {sample,invoked}=desktopInstallation(t,()=>{
    Object.assign(sample.checks[3],{status:"ok",detail:"Docker version 29"});
    return "installed";
  });
  const results=[pending.promise,{state:"ready",detail:"镜像正常",imageId:"sha256:"+"f".repeat(64)}];
  const v=await screen(t,Settings,{read:p=>p.args.action ? results.shift() : structuredClone(sample)});
  await v.click(v.card("docker"));
  await v.click(v.button("安装 Docker Desktop"));
  assert.deepEqual(v.calls.map(p=>p.args),[{},{refresh:true},{action:"science-image"}]);
  assert.ok(v.button("检查中…").disabled);
  await v.click(v.button("检查中…"));
  await v.click(v.button("规则"));
  await v.click(v.button("环境管理"));
  assert.equal(results.length,1);
  pending.resolve({state:"missing",detail:"未找到科学镜像"}); await tick();
  assert.match(v.details().textContent,/Docker 客户端已安装.*引擎可用.*缺少镜像.*配置 Docker/);
  assert.doesNotMatch(v.details().textContent,/启动 Docker Desktop|重新安装/);
  await v.click(v.button("检查科学镜像"));
  assert.match(v.details().textContent,/镜像就绪.*ffffffffffff/);
  assert.deepEqual(invoked,["docker"]);
  assert.equal(results.length,0);
});

test("an unconfirmed CLI or a changed project never launches an automatic image inspection",async t=>{
  const job=Promise.withResolvers();
  const {sample,invoked}=desktopInstallation(t,()=>invoked.length===1?"installed":job.promise);
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  await v.click(v.card("docker"));
  await v.click(v.button("安装 Docker Desktop"));
  assert.match(v.details().textContent,/仍未检测到 Docker Desktop/);
  await v.click(v.button("安装 Docker Desktop"));
  await v.render({project:{id:"other"}});
  Object.assign(sample.checks[3],{status:"ok",detail:"Docker version 29"});
  job.resolve("installed"); await tick();
  assert.deepEqual(v.calls.map(p=>p.args),[{},{refresh:true},{}]);
});

test("a native install and configuration share one lock across cards, tabs and late results",async t=>{
  const job=Promise.withResolvers(),verify=Promise.withResolvers();
  const {sample,invoked}=desktopInstallation(t,()=>job.promise);
  const v=await screen(t,Settings,{read:p=>p.args.refresh?verify.promise:structuredClone(sample)});
  await v.click(v.card("r"));
  const start=v.button("安装 R");
  assert.ok(start);
  start.fire("click");start.fire("click");
  await v.click(v.card("docker"));
  assert.ok(v.button("安装 Docker Desktop").disabled && v.button("配置 Docker").disabled);
  await v.click(v.button("配置 Docker"));
  await v.click(v.button("规则"));
  job.resolve("installed");await tick();
  assert.equal(v.calls.length,1);
  await v.click(v.button("环境管理"));
  assert.deepEqual(v.calls.at(-1).args,{refresh:true});
  await v.click(v.button("规则"));
  await v.click(v.button("环境管理"));
  assert.deepEqual(v.calls.at(-1).args,{refresh:true},"leaving mid-probe must not consume verification");
  Object.assign(sample.checks[2],{status:"ok",detail:"Rscript 4.6"});
  verify.resolve(sample);await tick();
  await v.click(v.card("r"));
  assert.match(v.details().textContent,/R 已就绪/);
  assert.ok(!v.button("安装 R"));
  assert.deepEqual(invoked,["r"]);
});

test("never report success from the installer alone, stale probes, or a different project",async t=>{
  const job=Promise.withResolvers(), stale=Promise.withResolvers();
  const {sample}=desktopInstallation(t,()=>job.promise);
  let reads=0;
  const v=await screen(t,Settings,{read:()=>{
    if (++reads===2)return stale.promise;
    if (reads===3)throw Error("复检服务中断");
    return structuredClone(sample);
  }});
  await v.click(v.card("r"));
  await v.click(v.button("安装 R"));
  await v.click(v.button("重新检测"));
  job.resolve("installed");await tick();
  const old=structuredClone(sample);
  Object.assign(old.checks[2],{status:"ok",detail:"Rscript old"});
  stale.resolve(old);await tick();
  assert.match(v.box.textContent,/复检服务中断/);
  assert.doesNotMatch(v.details().textContent,/R 已就绪|Rscript old/);
  await v.click(v.button("重新检测"));
  const delayed=Promise.withResolvers();
  globalThis.sciautoDesktop.installDependency=()=>delayed.promise;
  await v.click(v.button("安装 R"));
  await v.render({project:{id:"other"}});
  const count=v.calls.length;
  delayed.resolve("installed");await tick();
  assert.equal(v.calls.length,count);
  assert.equal(v.details(),undefined);
});

test("an interrupted automatic recheck retries once on return without trusting a cached success",async t=>{
  const {sample,invoked}=desktopInstallation(t,()=> "installed");
  const v=await screen(t,Settings,{read:p=>{
    const next=structuredClone(sample);
    if (!invoked.length) return next;
    if (p.args.refresh && !next.recovered) throw Error("复检中断");
    if (!p.args.refresh) Object.assign(next.checks[2],{status:"ok",detail:"Rscript old"});
    return next;
  }});
  await v.click(v.card("r"));
  await v.click(v.button("安装 R"));
  assert.match(v.box.textContent,/复检中断/);
  assert.equal(v.calls.length,2);
  await v.click(v.button("规则"));
  sample.recovered=true;
  await v.click(v.button("环境管理"));
  assert.doesNotMatch(v.details().textContent,/R 已就绪|Rscript old/);
  assert.match(v.details().textContent,/仍未检测到 R/);
  assert.deepEqual(v.calls.map(p=>p.args),[{},{refresh:true},{refresh:true}]);
  assert.ok(!v.button("安装 R").disabled);
  assert.deepEqual(invoked,["r"]);
});

test("the original card reports installation and automatic verification while another card is open",async t=>{
  const job=Promise.withResolvers(), verify=Promise.withResolvers();
  const {sample,xe}=desktopInstallation(t,()=>job.promise);
  const v=await screen(t,Settings,{read:p=>p.args.refresh?verify.promise:structuredClone(sample)});
  await v.click(v.card("tex_typst"));
  await v.click(v.button("安装 XeLaTeX"));
  await v.click(v.card("r"));
  assert.match(v.card("tex_typst").textContent,/正在处理 XeLaTeX/);
  assert.match(v.details().textContent,/XeLaTeX/);
  job.resolve("installed"); await tick();
  assert.match(v.card("tex_typst").textContent,/正在重新检测 XeLaTeX/);
  assert.equal(v.card("r").attrs["aria-expanded"],"true");
  xe.ok=true;
  verify.resolve(sample); await tick();
  assert.match(v.card("tex_typst").textContent,/1 \/ 2 就绪/);
  assert.doesNotMatch(v.card("tex_typst").textContent,/正在/);
  await v.click(v.card("tex_typst"));
  assert.match(v.details().textContent,/XeLaTeX 已就绪/);
  assert.doesNotMatch(v.details().textContent,/使用 TinyTeX/);
});

test("Docker command detection after a failed installer does not offer a redundant download or claim engine readiness",async t=>{
  const {sample}=desktopInstallation(t,()=>{
    Object.assign(sample.checks[3],{status:"ok",detail:"Docker version 29"});
    return "error";
  });
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  await v.click(v.card("docker"));
  await v.click(v.button("安装 Docker Desktop"));
  assert.match(v.details().textContent,/安装程序.*Docker 命令已就绪/);
  assert.deepEqual(v.calls.map(p=>p.args),[{},{refresh:true}]);
  assert.doesNotMatch(v.details().textContent,/手动获取|引擎已就绪|安装成功/);
  assert.ok(!v.button("安装 Docker Desktop") && v.button("检查科学镜像"));
});

test("desktop sandbox uses its own setup, never host installers, with legacy service snapshots too",async t=>{
  const {sample,invoked}=desktopInstallation(t,()=> "installed");
  const runner={id:"science-runner",label:"science-runner",ok:false,state:"offline"};
  sample.scienceScope="project";
  sample.checks.push({id:"container_sidecars",label:"容器沙箱服务",status:"warn",components:[runner]});
  Object.assign(sample.checks[1],{status:"error",detail:"计算沙箱 · Python 未通过检测"});
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  await v.click(v.card("python"));
  assert.match(v.details().textContent,/计算沙箱.*重新检测/);
  assert.ok(v.button("配置计算沙箱"));
  assert.equal(v.button("配置本机 Python"),undefined);
  assert.equal(v.details().all().find(n=>n.tagName==="A"),undefined);
  await v.click(v.card("r"));
  assert.match(v.card("r").textContent,/计算沙箱离线/);
  assert.equal(v.button("安装 R"),undefined);
  assert.equal(v.details().all().find(n=>n.tagName==="A"),undefined);
  delete sample.scienceScope;
  await v.click(v.button("重新检测"));
  assert.equal(v.button("安装 R"),undefined);
  await v.render({writable:false});
  assert.equal(v.button("配置计算沙箱"),undefined);
  assert.deepEqual(invoked,[]);
});

test("old host results cannot certify a disconnected or incapable science service",async t=>{
  const sample=report(false);
  Object.assign(sample.checks[1],{sample:{mean:4,stdev:2}});
  const runner={id:"science-runner",label:"science-runner",ok:false,state:"offline"};
  sample.checks.push({id:"container_sidecars",label:"容器沙箱服务",status:"warn",components:[runner]});
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  await v.click(v.card("python"));
  assert.doesNotMatch(v.details().textContent,/3\.12\.16|示例数据.*通过/);
  Object.assign(runner,{state:"ready",ok:true,capabilities:{python:false}});
  await v.click(v.button("重新检测"));
  assert.match(v.details().textContent,/Python.*未通过检测/);
  assert.doesNotMatch(v.details().textContent,/3\.12\.16|示例数据.*通过/);
});

test("desktop sandbox observation cannot confirm the installation of a local R",async t=>{
  const {sample}=desktopInstallation(t,()=> "installed");
  const v=await screen(t,Settings,{read:p=>{
    if(!p.args.refresh)return structuredClone(sample);
    const runner={id:"science-runner",label:"science-runner",ok:true,state:"ready",capabilities:{Rscript:true}};
    const switched=structuredClone(sample);
    switched.scienceScope="project";
    switched.checks.push({id:"container_sidecars",label:"容器沙箱服务",status:"ok",components:[runner]});
    Object.assign(switched.checks[2],{status:"ok",detail:"沙箱 Rscript"});
    return switched;
  }});
  await v.click(v.card("r"));
  await v.click(v.button("安装 R"));
  assert.match(v.details().textContent,/无法确认本机/);
  assert.doesNotMatch(v.details().textContent,/R 已就绪|安装成功/);
});

test("scientific capabilities distinguish discovered, missing and unchecked modules without more requests",async t=>{
  const sample={...report(false),scienceCapabilities:{sample:"verified",projectR:null,
    modules:{numpy:true,scipy:false,pandas:true,private:true}}};
  sample.checks[1].sample={mean:4,stdev:2};
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  const summary=()=>v.find("aria-label","科研能力");
  assert.match(summary().textContent,/工作台.*基础样例通过/);
  assert.match(summary().textContent,/已检测到.*NumPy.*pandas/);
  assert.match(summary().textContent,/未安装.*SciPy/);
  assert.match(summary().textContent,/未核验.*Matplotlib.*pyreadstat/);
  assert.doesNotMatch(summary().textContent,/private/);
  assert.equal(v.calls.length,1);
  sample.scienceScope="service";
  sample.scienceCapabilities.projectR=true;
  await v.click(v.button("重新检测"));
  assert.match(summary().textContent,/仅服务/);
  assert.doesNotMatch(summary().textContent,/项目 Rscript 已检测到/);
  sample.scienceScope="unmapped";
  await v.click(v.button("重新检测"));
  assert.match(summary().textContent,/仅工作台/);
  assert.doesNotMatch(summary().textContent,/项目 Rscript 已检测到/);
  assert.equal(v.calls.length,3);
  assert.deepEqual(v.actions,[]);
});

test("project sandbox evidence never certifies an unverified or disconnected interpreter",async t=>{
  const sample={...report(false),scienceScope:"project",
    scienceCapabilities:{sample:"unverified",projectR:true,modules:{numpy:true,scipy:true}}};
  const runner={id:"science-runner",label:"science-runner",state:"ready",ok:true,capabilities:{python:true,Rscript:true}};
  sample.checks.push({id:"container_sidecars",label:"容器沙箱服务",status:"ok",components:[runner]});
  sample.checks[2].status="ok";
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  const summary=()=>v.find("aria-label","科研能力").textContent;
  assert.match(summary(),/项目计算沙箱.*基础样例未核验.*项目 Rscript 已检测到/);
  assert.doesNotMatch(summary(),/样例通过/);
  runner.ok=false;
  sample.scienceCapabilities.sample="verified";
  await v.click(v.button("重新检测"));
  assert.match(summary(),/Python 未通过检测/);
  assert.doesNotMatch(summary(),/基础样例通过|项目 Rscript 已检测到|已检测到.*NumPy/);
  assert.equal(v.calls.length,2);
});

test("unmapped project shows host checks and an explicit sandbox recovery path",async t=>{
  const sample={...report(false),scienceScope:"unmapped"};
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  await v.click(v.card("python"));
  assert.match(v.box.textContent,/当前项目未接入计算沙箱.*项目目录/);
  assert.match(v.details().textContent,/3\.12\.16/);
  assert.equal(v.find("aria-label","项目包管理"),undefined);
});

test("a container observation cannot confirm a Windows installation",async t=>{
  const {sample}=desktopInstallation(t,()=> "installed");
  const v=await screen(t,Settings,{read:p=>{
    if (!p.args.refresh) return structuredClone(sample);
    const container=report(true);
    Object.assign(container.checks[2],{status:"ok",detail:"Rscript in container"});
    return container;
  }});
  await v.click(v.card("r"));
  await v.click(v.button("安装 R"));
  assert.match(v.details().textContent,/Rscript in container/);
  assert.doesNotMatch(v.details().textContent,/R 已就绪|安装成功/);
  assert.match(v.details().textContent,/无法确认本机/);
});

for (const platform of ["win32","darwin"]) test(platform+" dependency buttons honor the local runtime, write access and trusted venv",async t=>{
  const {sample,invoked,typst}=desktopInstallation(t,()=> "installed",platform);
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  await v.click(v.card("tex_typst"));
  assert.ok(v.button("安装 Typst"));
  const mac=platform==="darwin";
  typst[mac ? "macVenv" : "windowsVenv"]="arbitrary";
  typst[mac ? "windowsVenv" : "macVenv"]="venv";
  await v.click(v.button("重新检测"));
  assert.ok(!v.button("安装 Typst") && v.button("安装 XeLaTeX"));
  await v.render({writable:false});
  assert.ok(!v.button("安装 XeLaTeX"));
  await v.render();
  await v.click(v.card("r"));
  for(const [field,value] of [["safeMode",true],["containerMode",true],["platform","linux"]]){
    const previous=sample[field];
    sample[field]=value;await v.click(v.button("重新检测"));
    assert.ok(!v.button("安装 R"));
    sample[field]=previous;
  }
  globalThis.sciautoDesktop.platform=mac ? "win32" : "darwin";
  await v.click(v.button("重新检测"));
  assert.ok(!v.button("安装 R"));
  assert.deepEqual(invoked,[]);
});

test("Mac installer verifies all three scientific tools on the running workbench and never installs Docker",async t=>{
  const job=Promise.withResolvers();
  const {sample,invoked,typst,xe}=desktopInstallation(t,id=>{
    if (id==="r") return job.promise;
    if (id==="typst") typst.ok=true;
    if (id==="xelatex") xe.ok=true;
    return "installed";
  },"darwin");
  globalThis.sciautoDesktop.openRuntimePicker=()=>true;
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  const install=id=>v.find("data-install-dependency",id);
  await v.click(v.card("docker"));
  assert.ok(!install("docker") && v.details().textContent.includes("下载 Docker Desktop"));
  await v.click(v.card("r"));
  assert.deepEqual(invoked,[]);
  await v.click(install("r"));
  assert.match(v.card("r").textContent,/正在处理 R/);
  assert.match(v.details().textContent,/确认安装 R，结束后自动检测/);
  await v.click(v.card("tex_typst"));
  assert.ok(install("typst").disabled && install("xelatex").disabled && v.button("切换运行方式…").disabled);
  assert.match(v.details().textContent,/BasicTeX/);
  assert.doesNotMatch(v.details().textContent,/Windows|PowerShell|TinyTeX|复制 Typst/);
  Object.assign(sample.checks[2],{status:"ok",detail:"Rscript 4.6"});
  job.resolve("installed");await tick();
  await v.click(v.card("r"));
  assert.match(v.details().textContent,/R 已就绪/);
  assert.ok(!install("r"));
  await v.click(v.card("tex_typst"));
  await v.click(install("typst"));
  assert.match(v.details().textContent,/Typst 已就绪/);
  assert.ok(!install("typst") && install("xelatex"));
  await v.click(install("xelatex"));
  assert.match(v.details().textContent,/XeLaTeX 已就绪/);
  assert.match(v.card("tex_typst").textContent,/2 \/ 2 就绪/);
  assert.deepEqual(invoked,["r","typst","xelatex"]);
  assert.deepEqual(v.calls.map(p=>p.args),[{},{refresh:true},{refresh:true},{refresh:true}]);
});

test("Mac installation cancellation, failed verification and recovery stay specific to each tool",async t=>{
  const results=["cancelled","error","unavailable","error","installed","restart"];
  const {sample,invoked}=desktopInstallation(t,()=>results.shift(),"darwin");
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  const links=()=>v.details().all().filter(n=>n.tagName==="A").map(n=>n.attrs.href);
  await v.click(v.card("r"));
  await v.click(v.button("安装 R"));
  assert.match(v.details().textContent,/已取消安装/);
  assert.deepEqual(links(),[]);
  await v.click(v.button("安装 R"));
  assert.deepEqual(links(),["https://cran.r-project.org/bin/macosx/"]);
  await v.click(v.card("tex_typst"));
  await v.click(v.button("安装 XeLaTeX"));
  assert.deepEqual(links(),["https://tug.org/mactex/"]);
  await v.click(v.button("安装 Typst"));
  assert.ok(v.button("复制 Typst 安装命令"));
  assert.deepEqual(links(),[], "the recovery command replaces the generic PyPI link");
  assert.match(v.details().textContent,/「终端」/);
  await v.click(v.button("安装 Typst"));
  assert.match(v.details().textContent,/仍未检测到 Typst/);
  assert.doesNotMatch(v.details().textContent,/Typst 已就绪/);
  await v.click(v.button("安装 XeLaTeX"));
  assert.doesNotMatch(v.details().textContent,/Windows|已就绪/);
  assert.deepEqual(invoked,["r","r","xelatex","typst","typst","xelatex"]);
  assert.equal(v.calls.filter(p=>p.args.refresh).length,6);
});

test("a Windows probe cannot satisfy a pending macOS install receipt",async t=>{
  const {sample}=desktopInstallation(t,()=> "installed","darwin");
  const v=await screen(t,Settings,{read:p=>{
    if (!p.args.refresh) return structuredClone(sample);
    const other=structuredClone(sample);
    other.platform="win32";
    Object.assign(other.checks[2],{status:"ok",detail:"Rscript on Windows"});
    return other;
  }});
  await v.click(v.card("r"));
  await v.click(v.button("安装 R"));
  assert.match(v.details().textContent,/无法确认本机/);
  assert.doesNotMatch(v.details().textContent,/R 已就绪/);
});

test("installer failures recheck once and keep a manual path for recovery",async t=>{
  const replies=["restart","busy","cancelled","unavailable","unknown",Error("internal")];
  const {sample}=desktopInstallation(t,()=>{
    const response=replies.shift();
    if(response instanceof Error)throw response;
    return response;
  });
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  await v.click(v.card("docker"));
  for (const expected of [/重启/,/稍后重试/,/已取消/,/无法启动/,/未能完成/,/未能完成/]) {
    await v.click(v.button("安装 Docker Desktop"));
    assert.match(v.details().textContent,expected);
    assert.doesNotMatch(v.details().textContent,/已就绪|internal/);
    assert.deepEqual(v.calls.at(-1).args,{refresh:true});
  }
  assert.equal(v.calls.length,7);
  assert.match(v.details().all().find(n=>n.tagName==="A").attrs.href,/docker\.com/);
});

test("Windows Python setup uses one native entry while other hosts keep the download option", async t=>{
  const old=globalThis.sciautoDesktop, invoked=[];
  globalThis.sciautoDesktop={platform:"win32",configureEnvironment:async id=>{invoked.push(id);return "cancelled";}};
  t.after(()=>{if(old)globalThis.sciautoDesktop=old;else delete globalThis.sciautoDesktop;});
  const sample=report(false);
  Object.assign(sample.checks[1],{status:"optional",detail:"未找到 Python"});
  const v=await screen(t, Settings,{read:()=>sample});
  const download=()=>v.details().all().find(n=>n.tagName==="A");
  await v.click(v.card("python"));
  assert.match(v.details().textContent,/一键配置.*下载并配置.*SCIAuto 专用 Python.*不修改 PATH/);
  assert.match(v.details().textContent,/停止服务并退出/);
  assert.equal(download(),undefined);
  assert.deepEqual(invoked,[]);
  await v.click(v.button("配置本机 Python"));
  assert.deepEqual(invoked,["python"]);
  await v.render({writable:false});
  assert.doesNotMatch(v.details().textContent,/一键配置/);
  assert.equal(download().attrs.href,"https://www.python.org/downloads/");
  await v.render();
  sample.containerMode=true;
  await v.click(v.button("重新检测"));
  assert.doesNotMatch(v.details().textContent,/一键配置/);
  assert.match(v.details().textContent,/当前解释器位于工作台容器/);
  sample.containerMode=false;
  await v.click(v.button("重新检测"));
  await v.click(v.card("r"));
  assert.doesNotMatch(v.details().textContent,/一键配置/);
  assert.equal(download().attrs.href,"https://cran.r-project.org/");
  await v.click(v.card("python"));
  globalThis.sciautoDesktop.platform="darwin";
  await v.render();
  assert.equal(download().attrs.href,"https://www.python.org/downloads/");
  assert.doesNotMatch(v.details().textContent,/一键配置/);
});

test("Docker inspection separates the workbench CLI from the physical host and sidecar readiness", async t => {
  const v = await screen(t, Settings);
  await v.click(v.card("docker"));
  assert.match(v.details().textContent,/宿主机/);
  assert.doesNotMatch(v.card("docker").textContent,/未安装|未检测到可执行文件/);
  await v.click(v.card("r"));
  assert.match(v.details().textContent,/计算沙箱/);
  assert.match(v.details().textContent,/science-runner/);
  assert.ok(!v.details().all().some(n => n.tagName === "A"));
  await v.click(v.card("tex_typst"));
  assert.match(v.details().textContent,/typesetter/);
  assert.ok(!v.details().all().some(n => n.tagName === "A"));
});

test("native actions are explicit, restricted, deduplicated, and saving is not a running-service result", async t => {
  const seen = [];
  let finish;
  const prior = globalThis.sciautoDesktop;
  t.after(()=>{ if (prior) globalThis.sciautoDesktop=prior; else delete globalThis.sciautoDesktop; });
  globalThis.sciautoDesktop = {configureEnvironment: id => new Promise(resolve=>{seen.push(id);finish=resolve;})};
  const v = await screen(t, Settings);
  for (const id of ["python","r","tex_typst","docker","container_sidecars"]) {
    await v.click(v.card(id));
    assert.ok(!seen.includes(id));
    const button = v.find("data-configure-environment",id);
    assert.ok(button);
    assert.equal(button.disabled,false);
    assert.doesNotMatch(button.textContent,/等待配置/);
    assert.ok(!v.details().all().some(n=>n.attrs.role === "status"));
    button.fire("click"); button.fire("click");
    await tick();
    assert.equal(v.find("data-configure-environment",id).disabled,true);
    assert.match(v.details().textContent,/等待配置/);
    assert.equal(seen.filter(x=>x===id).length,1);
    finish(id === "r" ? "saved" : "cancelled");
    await tick();
    if (id === "r") assert.match(v.details().textContent,/下次.*构建/);
  }
  await v.render({writable:false});
  assert.ok(!v.find("data-configure-environment","container_sidecars"));
});

test("a failed refresh keeps its last sample labelled, and retry replaces it", async t => {
  let count = 0;
  const v = await screen(t, Settings, {read:()=>{
    const result=report(false);
    if (++count === 2) throw Error("检测暂不可用");
    if (count === 3) Object.assign(result.checks[2], {status:"ok",detail:"Rscript 4.5.0"});
    return result;
  }});
  await v.click(v.card("r"));
  await v.click(v.button("重新检测"));
  assert.match(v.box.textContent,/检测暂不可用/);
  await v.click(v.button("重新检测"));
  assert.match(v.details().textContent,/Rscript 4.5.0/);
  assert.doesNotMatch(v.box.textContent,/检测暂不可用/);
  assert.ok(!v.details().all().some(n=>n.tagName==="A"));
});

test("settings routes mount environment and diagnostics independently and keep raw tool events collapsed", async t => {
  const v = await screen(t, Settings, {props:{initialSection:"rules"}});
  assert.equal(v.calls.length,0);
  assert.deepEqual(v.diagnostics,[]);
  assert.ok(!v.find("data-system-diagnostics","true"));
  await v.click(v.button("环境管理"));
  await tick();
  assert.deepEqual(v.actions,["/settings/environment"]);
  assert.deepEqual(v.diagnostics,[]);
  assert.equal(v.calls.length,1);
  await v.click(v.card("python"));
  assert.match(v.details().textContent,/Python 3.12.16/);
  assert.ok(!v.find("data-tool-history","true"));
  await v.click(v.button("上下文与诊断"));
  await tick();
  assert.deepEqual(v.diagnostics,["context-timeline","runtime-catalogue","tool-events"]);
  assert.equal(v.calls.length,1);
  assert.ok(!v.find("data-doctor-matrix","true"));
  const logs = v.find("data-tool-history","true");
  assert.equal(logs?.tagName,"DETAILS");
  assert.ok(!logs.open);
  assert.match(logs.textContent,/example-call/);
});

test("a manual retry cannot publish an old sample over the next project", async t => {
  let release;
  const v = await screen(t, Settings, {read:payload=>{
    if (payload.args.refresh) return new Promise(resolve=>{release=resolve;});
    return report(payload.project === "p");
  }});
  await v.click(v.card("r"));
  await v.click(v.button("重新检测"));
  assert.match(v.box.textContent,/检测中/);
  await v.render({project:{id:"next"}});
  release(report());
  await tick();
  assert.ok(!v.card("container_sidecars"));
  assert.equal(v.calls.at(-1).project,"next");
  assert.equal(v.details(),undefined);
});

test("a malformed first response can be retried, and local Typst and TeX are independent", async t => {
  const sample = report(false);
  const tex = sample.checks[4].components;
  tex[0].ok=true; tex[1].ok=false;
  const v = await screen(t, Settings, {read:payload=>payload.args.refresh ? sample : null});
  assert.match(v.box.textContent,/未收到环境检查结果/);
  await v.click(v.button("重新检测"));
  await v.click(v.card("tex_typst"));
  const links = v.details().all().filter(n=>n.tagName==="A");
  assert.deepEqual(links.map(n=>n.attrs.href),["https://pypi.org/project/typst/0.15.2/"]);
  assert.match(v.details().textContent,/托盘图标/);
});

test("only named controls open the bridge and unsuccessful configuration is never shown as applied", async t => {
  const results = ["configured","busy","unavailable","broken",Error("interrupted")];
  const answers = [/配置已完成.*重启服务/,/另一项配置/,/托盘/,/未能完成配置/,/未能完成配置/];
  const prior = globalThis.sciautoDesktop;
  t.after(()=>{ if (prior) globalThis.sciautoDesktop=prior; else delete globalThis.sciautoDesktop; });
  globalThis.sciautoDesktop = {configureEnvironment:async()=>{
    const value=results.shift();
    if (value instanceof Error) throw value;
    return value;
  }};
  const sample = report(false);
  sample.checks.push({id:"unexpected", label:"扩展组件",status:"optional"});
  const v = await screen(t, Settings, {read:()=>sample});
  await v.click(v.card("unexpected"));
  assert.match(v.card("unexpected").textContent,/可选/);
  assert.ok(!v.find("data-configure-environment","unexpected"));
  assert.equal(v.details().all().filter(n=>n.tagName==="A").length,0);
  await v.click(v.card("python"));
  for (const answer of answers) {
    await v.click(v.find("data-configure-environment","python"));
    assert.match(v.details().textContent,answer);
  }
});

test("ready container commands use the actual version and an empty failure has a retry", async t => {
  const sample = report();
  sample.checks[2] = {...sample.checks[2], status:"ok",detail:"Rscript 4.4"};
  sample.checks[3] = {...sample.checks[3], status:"ok",detail:"Docker 26"};
  const v = await screen(t, Settings, {read:payload=>payload.args.refresh ? sample : Promise.reject(null)});
  assert.match(v.box.textContent,/无法读取运行环境/);
  await v.click(v.button("重新检测"));
  assert.match(v.card("r").textContent,/Rscript 4.4/);
  assert.match(v.card("docker").textContent,/Docker 26/);
  assert.doesNotMatch(v.box.textContent,/无法读取运行环境/);
});

test("Docker command detection never claims engine health and Python explains the restart constraint", async t => {
  const sample=report(false);
  Object.assign(sample.checks[3], {status:"ok",detail:"Docker version 29"});
  const v=await screen(t,Settings,{read:()=>sample});
  assert.match(v.card("docker").textContent,/Docker 命令.*Docker version 29/);
  assert.doesNotMatch(v.card("docker").textContent,/引擎/);
  await v.click(v.card("docker"));
  assert.match(v.details().textContent,/只检查 Docker 命令.*本机引擎.*不会自动下载/);
  assert.ok(!v.details().all().some(n=>n.tagName==="A"));
  await v.click(v.card("python"));
  assert.match(v.details().textContent,/停止服务并退出.*配置 SCIAuto 环境/);
});

test("a container separates tools from their sidecars and rechecks the specific offline role",async t=>{
  const sample=report();
  const parts=sample.checks.at(-1).components;
  const invoked=[],old=globalThis.sciautoDesktop;
  globalThis.sciautoDesktop={configureEnvironment:async id=>{invoked.push(id);return "cancelled";}};
  t.after(()=>{if(old)globalThis.sciautoDesktop=old;else delete globalThis.sciautoDesktop;});
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  assert.match(v.card("r").textContent,/计算沙箱在线.*R 待确认/);
  assert.match(v.card("tex_typst").textContent,/排版沙箱在线.*1 \/ 2 就绪/);
  await v.click(v.card("r"));
  assert.match(v.details().textContent,/服务在线/);
  assert.doesNotMatch(v.details().textContent,/请.*勾选/);
  parts[0].ok=false;parts[2].ok=true;
  await v.click(v.button("重新检测"));
  assert.match(v.card("r").textContent,/计算沙箱离线/);
  assert.match(v.details().textContent,/服务离线.*重新检测/);
  await v.click(v.card("container_sidecars"));
  assert.match(v.details().textContent,/离线计算沙箱.*science-runner.*离线/);
  assert.match(v.details().textContent,/排版沙箱.*typesetter.*就绪/);
  assert.deepEqual(invoked,[]);
  await v.click(v.button("配置计算沙箱"));
  assert.deepEqual(invoked,["r"]);
  parts[0].ok=true;parts[1].ok=false;
  await v.click(v.button("重新检测"));
  assert.doesNotMatch(v.details().textContent,/已取消/);
  await v.click(v.button("配置排版沙箱"));
  assert.deepEqual(invoked,["r","tex_typst"]);
});

test("no container services reported still gives one management entry without inventing service failures",async t=>{
  const sample=report();
  sample.checks.pop();
  const v=await screen(t,Settings,{read:()=>sample});
  assert.match(v.card("container_sidecars").textContent,/未检测到已配置的服务/);
  await v.click(v.card("container_sidecars"));
  assert.doesNotMatch(v.details().textContent,/服务离线|服务在线/);
  assert.match(v.details().textContent,/托盘图标/);
  await v.click(v.card("r"));
  assert.match(v.details().textContent,/未收到服务检测结果.*离线计算沙箱/);
});

test("invalid observations never replace a valid sample or turn truthy error values into ready badges",async t=>{
  const v=await screen(t,Settings,{read:payload=>{
    const sample=report();
    if (payload.args.refresh) sample.checks.at(-1).components[2].ok="false";
    return sample;
  }});
  await v.click(v.card("container_sidecars"));
  await v.click(v.button("重新检测"));
  assert.match(v.box.textContent,/保留上次检测结果/);
  assert.match(v.details().textContent,/paper-mcp.*离线/);
  assert.match(v.card("container_sidecars").textContent,/2 \/ 3 就绪/);
});

test("return to the original task without waiting for or replacing a recheck",async t=>{
  const [{EnvironmentChecks,createEnvironmentView}]=await loadShell("../ui/environment-checks.js");
  const environment={view:createEnvironmentView(),pending:true};
  let returned=0;
  const v=await screen(t,EnvironmentChecks,{props:{environment,taskReturn:{label:"返回文稿编译",onClick:()=>returned++}}});
  const back=v.find("data-return-environment-task","true");
  assert.equal(back?.textContent,"返回文稿编译");
  assert.ok(v.button("检测中…").disabled);
  await v.click(back);
  assert.equal(returned,1);
  await v.render({environment});
  assert.ok(!v.find("data-return-environment-task","true"));
});

function dockerReport() {
  const sample=report(false);
  Object.assign(sample.checks[3],{status:"ok",detail:"Docker version 29"});
  return sample;
}

function dockerStartup(t,launch=async()=>"opened") {
  const {sample}=desktopInstallation(t,()=>{throw Error("must not reinstall");});
  Object.assign(sample.checks[3],{status:"ok",detail:"Docker version 29"});
  const state={desktop:true,wsl:"2.7.3.0"};
  const counts={read:0,launch:0};
  Object.assign(globalThis.sciautoDesktop,{
    dockerFirstRun:async()=>{counts.read++;return {...state};},
    openDockerDesktop:async (...args)=>{counts.launch++;assert.deepEqual(args,[]);return launch();},
  });
  return {sample,state,counts};
}

test("Docker setup follows the engine and image, keeping diagnostics after cancelling configuration",async t=>{
  const {sample}=dockerStartup(t);
  const results=[{state:"missing",detail:"镜像不存在"},{state:"ready",detail:"镜像就绪",imageId:"sha256:"+"a".repeat(64)}];
  const v=await screen(t,Settings,{read:p=>p.args.action ? results.shift() : sample});
  await v.click(v.card("docker"));
  const progress=()=>v.find("data-docker-steps","true")?.textContent || "";
  assert.match(progress(),/客户端.*Docker version 29.*引擎.*待检查.*科学镜像.*待检查/);
  assert.equal(v.calls.length,1);
  await v.click(v.button("检查科学镜像"));
  assert.match(progress(),/引擎.*已连接.*科学镜像.*缺少/);
  assert.match(v.details().textContent,/停止服务并退出.*配置 SCIAuto 环境.*离线计算沙箱.*保存并配置/);
  await v.click(v.button("配置 Docker"));
  assert.match(progress(),/科学镜像.*缺少/);
  assert.match(v.details().textContent,/已取消/);
  await v.click(v.button("检查科学镜像"));
  assert.match(progress(),/引擎.*已连接.*科学镜像.*就绪/);
  assert.doesNotMatch(v.details().textContent,/已取消|停止服务并退出|缺少镜像/);
  assert.equal(v.calls.length,3);
});

test("Docker setup offers the correct recovery for access and Windows engine problems",async t=>{
  const {sample,counts}=dockerStartup(t);
  const states=[{state:"offline",cause:"permission",detail:"本机 Docker 访问被拒绝"},
    {state:"windows",detail:"当前使用 Windows 容器"}];
  const v=await screen(t,Settings,{read:p=>p.args.action ? states.shift() : sample});
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  assert.match(v.card("docker").textContent,/访问受限/);
  assert.match(v.details().textContent,/权限/);
  await v.click(v.button("检查科学镜像"));
  assert.match(v.card("docker").textContent,/Windows 容器/);
  assert.match(v.details().textContent,/切换.*Linux 容器/);
  assert.doesNotMatch(v.details().textContent,/缺少镜像|确认许可|打开 Docker Desktop/);
  assert.equal(counts.read,0);
  assert.equal(counts.launch,0);
});

test("Docker setup copies only the applicable WSL command and checks once on return",async t=>{
  const focus=focusEvents(t), {sample,state,counts}=dockerStartup(t),writes=[];
  const clipboard=Object.getOwnPropertyDescriptor(navigator,"clipboard");
  Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async text=>writes.push(text)}});
  t.after(()=>{if(clipboard)Object.defineProperty(navigator,"clipboard",clipboard);else delete navigator.clipboard;});
  state.wsl="2.1.2";
  const v=await screen(t,Settings,{read:p=>p.args.action ? {state:"offline",detail:"离线"} : sample});
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  await v.click(v.button("复制 WSL 更新命令"));
  assert.deepEqual(writes,["wsl --update"]);
  assert.match(v.details().textContent,/已复制.*返回.*自动检查/);
  state.wsl="2.7.3";
  focus();focus();await tick();await tick();
  assert.equal(v.calls.length,3);
  assert.match(v.details().textContent,/WSL 2\.7\.3/);
  assert.ok(!v.button("复制 WSL 更新命令"));
  state.wsl="unexpected";
  await v.click(v.button("检查科学镜像"));
  await v.click(v.button("复制 WSL 检查命令"));
  assert.deepEqual(writes,["wsl --update","wsl --version"]);
  await v.render({writable:false});
  focus();await tick();
  assert.equal(v.calls.length,4);
  assert.equal(counts.launch,0);
});

test("first run separates a local Docker client, the installed WSL package and engine status",async t=>{
  const focus=focusEvents(t);
  const {sample,state,counts}=dockerStartup(t);
  const v=await screen(t,Settings,{read:p=>p.args.action ? {state:"offline",detail:"引擎未连接"} : sample});
  await v.click(v.card("docker"));
  assert.equal(counts.read,0);
  const inspect=async()=>v.click(v.button("检查科学镜像"));
  await inspect();
  assert.match(v.details().textContent,/WSL 2\.7\.3/);
  assert.match(v.details().textContent,/许可/);
  assert.ok(v.button("打开 Docker Desktop"));
  assert.equal(v.find("data-wsl-guide","true").attrs.href,"https://learn.microsoft.com/zh-cn/windows/wsl/install");
  assert.doesNotMatch(v.details().textContent,/wsl --update|wsl --install|引擎可用/);
  state.wsl="2.1.4.0";
  await inspect();
  assert.match(v.details().textContent,/wsl --update/);
  state.wsl="";
  state.desktop=false;
  await inspect();
  assert.match(v.details().textContent,/未确认.*WSL.*wsl --version.*wsl --install --no-distribution/);
  assert.match(v.details().textContent,/管理员.*重启/);
  assert.ok(!v.button("打开 Docker Desktop"));
  assert.match(v.details().textContent,/未找到 Docker Desktop/);
  for (const bad of [false,1,"true",["true"]]) {
    Object.assign(state,{desktop:bad,wsl:"2.7.3 ; remove"});
    await inspect();
    assert.doesNotMatch(v.details().textContent,/remove/);
    assert.ok(!v.button("打开 Docker Desktop"));
  }
  focus();await tick();
  assert.equal(counts.launch,0);
  assert.equal(v.calls.length,8);
});

test("WSL version boundaries and unavailable native launch leave manual recovery available",async t=>{
  const {sample,state}=dockerStartup(t,()=>{throw Error("offline trust check");});
  const v=await screen(t,Settings,{read:p=>p.args.action ? {state:"offline",detail:"离线"} : sample});
  await v.click(v.card("docker"));
  for (const [version,expected] of [
    ["1.9.7",/wsl --update/],["2.0.8",/wsl --update/],["2.1.5",/虚拟化/],["3.0.0",/虚拟化/],
    [["2.7.3"],/未确认 WSL/],["2.7.3 ; remove",/未确认 WSL/],
  ]) {
    state.wsl=version;
    await v.click(v.button("检查科学镜像"));
    assert.match(v.details().textContent,expected);
    assert.doesNotMatch(v.details().textContent,/remove/);
  }
  await v.click(v.button("打开 Docker Desktop"));
  assert.match(v.details().textContent,/从开始菜单手动启动/);
  assert.ok(!v.button("检查科学镜像").disabled);
});

test("start Docker only after an explicit click and inspect once on return to the desktop",async t=>{
  const focus=focusEvents(t), job=Promise.withResolvers();
  const {sample,counts}=dockerStartup(t,()=>job.promise);
  const results=[{state:"offline",detail:"未连接"},{state:"ready",detail:"镜像就绪",imageId:"sha256:"+"f".repeat(64)}];
  const v=await screen(t,Settings,{read:p=>p.args.action ? results.shift() : sample});
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  const button=v.button("打开 Docker Desktop");
  button.fire("click");button.fire("click");await tick();
  assert.equal(counts.launch,1);
  focus();await tick();
  assert.equal(v.calls.length,2);
  job.resolve("opened");await tick();
  assert.match(v.details().textContent,/返回.*自动检查/);
  focus();focus();await tick();
  assert.equal(v.calls.length,3);
  assert.equal(v.calls.at(-1).args.action,"science-image");
  assert.match(v.card("docker").textContent,/镜像就绪/);
  assert.ok(!v.button("打开 Docker Desktop"));
  assert.equal(counts.read,1);
});

function startupClock(t) {
  const focus=focusEvents(t), timers=new Map(), schedule=globalThis.setTimeout, cancel=globalThis.clearTimeout;
  let now=Date.now();
  t.mock.method(Date,"now",()=>now);
  t.mock.method(globalThis,"setTimeout",(fn,ms,...args)=>{
    if (!ms) return schedule(fn,ms,...args);
    const token={};
    timers.set(token,{at:now+ms,fn});
    return token;
  });
  t.mock.method(globalThis,"clearTimeout",id=>{if (!timers.delete(id)) cancel(id);});
  const advance=async ms=>{
    now+=ms;
    for (const [id,{at,fn}] of [...timers]) if (at<=now && timers.delete(id)) fn();
    await tick();await tick();
  };
  return {focus,advance};
}

async function startingEngine(t,probe) {
  const clock=startupClock(t);
  const {sample,counts}=dockerStartup(t);
  const offline={state:"offline",detail:"无法读取本机 Docker 引擎，请检查服务状态和访问权限。"};
  let attempts=0;
  const v=await screen(t,Settings,{read:p=>{
    if (!p.args.action) return sample;
    assert.equal(p.args.action,"science-image");
    return ++attempts===1 ? offline : probe(attempts-1,offline);
  }});
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  await v.click(v.button("打开 Docker Desktop"));
  return {...clock,...v,counts,sample,tries:()=>attempts-1};
}

test("slow engine starts without a focus change and stops at a missing science image",async t=>{
  const v=await startingEngine(t,(n,offline)=>n<3 ? offline : {state:"missing",detail:"镜像不存在"});
  assert.match(v.card("docker").textContent,/正在连接/);
  assert.ok(!v.button("打开 Docker Desktop"));
  await v.advance(4999);
  assert.equal(v.tries(),0);
  await v.advance(1);
  assert.equal(v.tries(),1);
  v.focus();v.focus();await tick();
  assert.equal(v.tries(),1);
  await v.advance(10000);
  assert.equal(v.tries(),2);
  await v.advance(15000);
  assert.match(v.card("docker").textContent,/引擎可用.*缺少镜像/);
  assert.ok(!v.button("停止自动检查"));
  await v.advance(100000);
  assert.equal(v.tries(),3);
  assert.equal(v.counts.launch,1);
});

test("Docker setup can resume checks without reopening Desktop and updates WSL while waiting",async t=>{
  const v=await startingEngine(t,(n,offline)=>n===2 ? {state:"missing",detail:"镜像缺失"} : offline);
  globalThis.sciautoDesktop.dockerFirstRun=async()=>({desktop:true,wsl:"2.9.1"});
  await v.advance(5000);
  assert.match(v.details().textContent,/WSL 2\.9\.1/);
  await v.click(v.button("停止自动检查"));
  await v.advance(60000);
  assert.equal(v.tries(),1);
  await v.click(v.button("继续自动检查"));
  await v.advance(5000);
  assert.equal(v.tries(),2);
  assert.equal(v.counts.launch,1);
  assert.match(v.card("docker").textContent,/缺少镜像/);
  assert.ok(!v.button("停止自动检查"));
});

test("Docker setup goes from a missing client through first launch to a verified image",async t=>{
  const {advance}=startupClock(t);
  const {sample,invoked}=desktopInstallation(t,()=>{
    Object.assign(sample.checks[3],{status:"ok",detail:"Docker 29"});
    return "installed";
  });
  const bridge=globalThis.sciautoDesktop;
  bridge.dockerFirstRun=async()=>({desktop:true,wsl:"2.5.1"});
  bridge.openDockerDesktop=async()=>{invoked.push("open");return "opened";};
  const states=[{state:"offline",detail:"引擎离线"},{state:"missing",detail:"缺少镜像"},
    {state:"ready",detail:"镜像就绪",imageId:"sha256:"+"b".repeat(64)}];
  const v=await screen(t,Settings,{read:p=>p.args.action ? states.shift() : structuredClone(sample)});
  await v.click(v.card("docker"));
  await v.click(v.button("安装 Docker Desktop"));
  assert.match(v.details().textContent,/许可.*WSL 2\.5\.1/);
  assert.deepEqual(invoked,["docker"]);
  await v.click(v.button("打开 Docker Desktop"));
  await advance(5000);
  assert.match(v.details().textContent,/离线计算沙箱/);
  await v.click(v.button("配置 Docker"));
  await v.click(v.button("检查科学镜像"));
  assert.match(v.details().textContent,/镜像就绪.*bbbbbbbbbbbb/);
  assert.deepEqual(invoked,["docker","open","configure:docker"]);
  assert.equal(states.length,0);
  assert.equal(v.calls.length,5);
});

test("slow Docker startup has a hard retry budget and preserves the engine's last diagnostic",async t=>{
  const v=await startingEngine(t,(n,offline)=>offline);
  v.focus();await tick();
  for(let i=0;i<5;i++) await v.advance(15000);
  assert.match(v.details().textContent,/访问权限/);
  assert.match(v.details().textContent,/已停止自动检查/);
  assert.ok(v.button("打开 Docker Desktop"));
  v.focus();await v.advance(100000);
  assert.equal(v.tries(),5);
  await v.click(v.button("检查科学镜像"));
  assert.equal(v.tries(),6);
  assert.equal(v.counts.launch,1);
});

test("pause Docker checks off-page, resume once, then expire even while off-page",async t=>{
  const v=await startingEngine(t,(n,offline)=>offline);
  await v.click(v.button("规则"));
  v.focus();await v.advance(20000);
  assert.equal(v.tries(),0);
  await v.click(v.button("环境管理"));await tick();await v.advance(1);
  assert.equal(v.tries(),1);
  await v.click(v.button("规则"));
  await v.advance(70000);
  await v.click(v.button("环境管理"));await tick();await v.advance(1);
  assert.match(v.details().textContent,/已停止自动检查/);
  assert.equal(v.tries(),1);
});

test("a late successful response after the off-page deadline cannot certify a stale engine",async t=>{
  const pending=Promise.withResolvers();
  const v=await startingEngine(t,()=>pending.promise);
  v.focus();await tick();
  await v.click(v.button("规则"));
  await v.advance(90000);
  pending.resolve({state:"ready",detail:"镜像已就绪",imageId:"sha256:"+"a".repeat(64)});
  await tick();
  await v.click(v.button("环境管理"));await tick();
  assert.match(v.details().textContent,/已停止自动检查/);
  assert.doesNotMatch(v.details().textContent,/镜像已就绪/);
  assert.equal(v.tries(),1);
});

test("the installer receipt cannot mask an invalid image configuration or start an engine",async t=>{
  const {sample,invoked}=desktopInstallation(t,()=>{
    Object.assign(sample.checks[3],{status:"ok",detail:"Docker version 29"});
    return "installed";
  });
  const v=await screen(t,Settings,{read:p=>p.args.action ? {state:"invalid",detail:"科学计算镜像配置无效"} : sample});
  await v.click(v.card("docker"));
  await v.click(v.button("安装 Docker Desktop"));
  assert.match(v.details().textContent,/Docker 客户端已安装.*镜像配置无效/);
  assert.deepEqual(invoked,["docker"]);
  assert.equal(v.calls.length,3);
});

for (const action of ["stop","timeout","read-only","refresh"]) {
  test("a late Docker check cannot restart after "+action,async t=>{
    const pending=Promise.withResolvers();
    const v=await startingEngine(t,()=>pending.promise);
    v.focus();v.focus();await v.advance(20000);
    assert.equal(v.tries(),1);
    assert.equal(v.button("检查中…").disabled,true);
    if(action==="stop") await v.click(v.button("停止自动检查"));
    if(action==="timeout") await v.advance(70000);
    if(action==="read-only") await v.render({writable:false});
    if(action==="refresh") await v.click(v.button("重新检测"));
    pending.resolve({state:"ready",detail:"镜像已就绪",imageId:"sha256:"+"a".repeat(64)});
    await tick();v.focus();await v.advance(100000);
    assert.doesNotMatch(v.details().textContent,/镜像已就绪|正在连接/);
    assert.ok(!v.button("停止自动检查"));
    assert.equal(v.tries(),1);
  });
}

test("a cancelled Docker launch never starts a probe and a late receipt cannot revive a previous check",async t=>{
  const focus=focusEvents(t),job=Promise.withResolvers();
  const {sample,counts}=dockerStartup(t,()=>counts.launch===1 ? "cancelled" : job.promise);
  const v=await screen(t,Settings,{read:p=>p.args.action ? {state:"offline",detail:"离线"} : sample});
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  await v.click(v.button("打开 Docker Desktop"));
  focus();await tick();
  assert.equal(v.calls.length,2);
  assert.match(v.details().textContent,/已取消/);
  await v.click(v.button("打开 Docker Desktop"));
  await v.click(v.button("重新检测"));
  job.resolve("opened"); await tick(); focus();await tick();
  assert.equal(v.calls.length,3);
  assert.ok(!v.button("打开 Docker Desktop"));
  await v.render({writable:false});
  await v.click(v.button("检查科学镜像"));
  assert.ok(!v.button("打开 Docker Desktop"));
  assert.equal(counts.read,1);
});

test("missing Docker command offers setup before an engine or image check",async t=>{
  const v=await screen(t,Settings,{read:()=>report(false)});
  await v.click(v.card("docker"));
  assert.ok(!v.button("检查科学镜像"));
  assert.match(v.details().textContent,/下载 Docker Desktop/);
  assert.equal(v.calls.length,1);
});

test("keep a pending check across workspaces, distinguish engine and image, and clear on deliberate refresh",async t=>{
  const snapshot={activeProject:{id:"p",role:"owner",chats:[{id:"s"}]},session:{id:"s",messages:[]},catalog:{version:"v",items:[]}};
  const job=Promise.withResolvers();
  const results=[job.promise,{state:"missing",detail:"缺少镜像"},{state:"ready",detail:"镜像已就绪",imageId:"sha256:"+"a".repeat(64)}];
  const v=await screen(t,OpenWorkbenchApp,{props:{initialSnapshot:snapshot,customRequest:async(op,payload)=>{
    if (payload?.op!=="r16-doctor") return {items:[],version:"1",content:""};
    return payload.args.action ? results.shift() : dockerReport();
  }}});
  await v.click(v.button("设置"));
  await v.click(v.button("环境管理"));
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  await v.click(v.button("对话"));
  await v.click(v.button("设置"));
  assert.ok(v.button("检查中…")?.disabled);
  assert.equal(results.length,2);
  job.resolve({state:"offline",detail:"无法读取引擎"});
  await tick();
  assert.match(v.card("docker").textContent,/引擎未连接/);
  assert.match(v.details().textContent,/无法读取引擎.*启动.*权限/);
  await v.click(v.button("检查科学镜像"));
  assert.match(v.card("docker").textContent,/引擎可用.*缺少镜像/);
  assert.match(v.details().textContent,/配置 Docker.*计算沙箱/);
  await v.click(v.button("对话"));
  await v.click(v.button("设置"));
  assert.match(v.details().textContent,/上次检查.*缺少镜像/);
  await v.click(v.button("检查科学镜像"));
  assert.match(v.card("docker").textContent,/引擎可用.*镜像就绪/);
  assert.doesNotMatch(v.details().textContent,/启动本机引擎|确认当前用户/);
  await v.click(v.button("重新检测"));
  assert.doesNotMatch(v.details().textContent,/上次检查|引擎可用/);
  assert.equal(results.length,0);
});

test("a Docker image check cannot turn a malformed result into a healthy engine",async t=>{
  const states=[{state:"ready",imageId:"bad",detail:"不可信"},null,{state:"other",detail:"不可信"},
    {state:["ready"],detail:"不可信"},{state:"ready",imageId:["sha256:"+"c".repeat(64)],detail:"不可信"},
    {state:"unavailable",detail:"找不到命令"},{state:"invalid",detail:"镜像 ID 不符"},
    {state:"unsupported",detail:"容器内不可用"}];
  const v=await screen(t,Settings,{read:p=>p.args.action ? states.shift() : dockerReport()});
  await v.click(v.card("docker"));
  for (let i=0;i<5;i++) {
    await v.click(v.button("检查科学镜像"));
    assert.match(v.details().textContent,/未收到有效的镜像检查结果/);
    assert.match(v.card("docker").textContent,/镜像待核实/);
    assert.doesNotMatch(v.box.textContent,/引擎可用|不可信/);
  }
  for (const text of [/命令不可用/,/镜像配置需检查/,/由宿主机管理/]) {
    await v.click(v.button("检查科学镜像"));
    assert.match(v.card("docker").textContent,text);
  }
});

test("local Docker checks the science image only on demand, once per click, without losing configuration",async t=>{
  let release;
  const old=globalThis.sciautoDesktop;
  globalThis.sciautoDesktop={configureEnvironment:async()=>"cancelled"};
  t.after(()=>{if(old)globalThis.sciautoDesktop=old;else delete globalThis.sciautoDesktop;});
  const v=await screen(t,Settings,{read:p=>p.args.action ? new Promise(r=>{release=r;}) : dockerReport()});
  await v.click(v.card("docker"));
  assert.equal(v.calls.length,1);
  const button=v.button("检查科学镜像");
  assert.ok(button);
  button.fire("click");button.fire("click");
  await tick();
  assert.equal(v.calls.length,2);
  assert.deepEqual(v.calls[1],{project:"p",op:"r16-doctor",args:{action:"science-image"}});
  assert.ok(v.button("检查中…").disabled);
  release({state:"ready",detail:"科学计算镜像已就绪",imageId:"sha256:"+"1234567890abcdef".repeat(4)});
  await tick();
  assert.match(v.details().textContent,/科学计算镜像已就绪.*1234567890ab/);
  assert.doesNotMatch(v.details().textContent,/1234567890abc|sha256:/);
  assert.ok(v.button("配置 Docker"));
});

test("science image errors can be retried and hidden in container mode",async t=>{
  let container=false;
  const results=[Error("检查超时"),{state:"missing",detail:"缺少本地镜像"},{state:"ready",detail:"已恢复",imageId:"sha256:"+"b".repeat(64)}];
  const v=await screen(t,Settings,{read:p=>{
    if (!p.args.action) return container ? report(true) : dockerReport();
    const answer=results.shift();
    if (answer instanceof Error) throw answer;
    return answer;
  }});
  await v.click(v.card("docker"));
  for (const text of [/检查超时/,/缺少本地镜像/,/已恢复/]) {
    await v.click(v.button("检查科学镜像"));
    assert.match(v.details().textContent,text);
  }
  assert.doesNotMatch(v.details().textContent,/检查超时|缺少本地镜像/);
  container=true;
  await v.click(v.button("重新检测"));
  assert.ok(!v.button("检查科学镜像"));
  assert.doesNotMatch(v.details().textContent,/已恢复/);
});

test("a deliberate refresh or project change discards pending science image results",async t=>{
  const pending=[];
  const v=await screen(t,Settings,{read:p=>p.args.action ? new Promise(r=>pending.push(r)) : dockerReport()});
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  await v.click(v.button("重新检测"));
  await v.click(v.button("检查科学镜像"));
  await v.render({project:{id:"q"}});
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  pending.pop()({state:"missing",detail:"当前结果"});
  await tick();
  pending.forEach(resolve=>resolve({state:"ready",detail:"旧结果"}));
  await tick();
  assert.match(v.details().textContent,/当前结果/);
  assert.doesNotMatch(v.details().textContent,/旧结果/);
});

test("returning to settings restores the active card with a new observation, never the last image result",async t=>{
  let version=0;
  const snapshot={activeProject:{id:"p",role:"owner",chats:[{id:"s"}]},session:{id:"s",messages:[]},catalog:{version:"v",items:[]}};
  const v=await screen(t,OpenWorkbenchApp,{props:{initialSnapshot:snapshot,customRequest:async(op,payload)=>{
    if (payload?.op!=="r16-doctor") return {items:[],version:"1",content:""};
    if (payload.args.action) return {state:"missing",detail:"上一次的检查"};
    const sample=dockerReport();
    sample.checks[3].detail="Docker v"+(++version);
    return sample;
  }}});
  await v.click(v.button("设置"));
  await v.click(v.button("环境管理"));
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  assert.match(v.details().textContent,/上一次的检查/);
  await v.click(v.button("对话"));
  await v.click(v.button("设置"));
  assert.equal(v.card("docker")?.attrs["aria-expanded"],"true");
  assert.match(v.details().textContent,/Docker v2/);
  assert.doesNotMatch(v.box.textContent,/上一次的检查/);
  await v.click(v.button("对话"));
  const composer=v.find("aria-label","研究指令输入框");
  composer.value="测试草稿";
  composer.fire("input"); await tick();
  await v.click(v.button("配置模型"));
  assert.ok(v.find("data-model-provider-manager","true"));
  await v.click(v.button("环境管理"));
  assert.match(v.details().textContent,/Docker v3/);
  await v.click(v.card("docker"));
  await v.click(v.button("对话"));
  await v.click(v.button("设置"));
  assert.equal(v.card("docker").attrs["aria-expanded"],"false");
});

test("a running desktop wizard and its receipt follow the original target across navigation", async t=>{
  const old=globalThis.sciautoDesktop, calls=[], job=Promise.withResolvers();
  globalThis.sciautoDesktop={configureEnvironment:id=>{calls.push(id);return job.promise;}};
  t.after(()=>{if(old)globalThis.sciautoDesktop=old;else delete globalThis.sciautoDesktop;});
  const v=await screen(t,Settings);
  const action=id=>v.find("data-configure-environment",id);
  await v.click(v.card("python"));
  await v.click(action("python"));
  await v.click(v.card("docker"));
  assert.ok(action("docker").disabled);
  assert.match(v.details().textContent,/请先完成当前的运行环境配置/);
  await v.click(v.button("重新检测"));
  assert.ok(action("docker").disabled);
  await v.click(v.button("规则"));
  await v.click(v.button("环境管理"));
  await v.click(v.card("python"));
  assert.ok(action("python").disabled);
  assert.match(action("python").textContent,/等待配置/);
  await v.click(v.button("规则"));
  job.resolve("configured"); await tick();
  await v.click(v.button("环境管理"));
  assert.match(v.details().textContent,/配置已完成/);
  assert.equal(action("python").disabled,false);
  await v.click(v.button("重新检测"));
  assert.doesNotMatch(v.details().textContent,/配置已完成/);
  await v.click(v.card("docker"));
  assert.doesNotMatch(v.details().textContent,/配置已完成/);
  assert.equal(action("docker").disabled,false);
  await v.render({project:{id:"other"}});
  assert.equal(v.details(),undefined);
  await v.click(v.card("python"));
  assert.doesNotMatch(v.details().textContent,/配置已完成/);
  assert.deepEqual(calls,["python"]);
});

test("macOS environment offers Mac downloads, rechecks after returning and keeps container advice separate", async t=>{
  const focus=focusEvents(t);
  const previous=globalThis.sciautoDesktop;
  globalThis.sciautoDesktop={platform:"darwin"};
  t.after(()=>{if(previous)globalThis.sciautoDesktop=previous;else delete globalThis.sciautoDesktop;});
  let container=false;
  const v=await screen(t,Settings,{read:payload=>{
    const sample={...report(container),platform:container ? "linux" : "darwin",safeMode:false};
    if (!container && payload.args.refresh) Object.assign(sample.checks[2],{status:"ok",detail:"Rscript 4.5"});
    return sample;
  }});
  const link=()=>v.details().all().find(n=>n.tagName==="A");
  await v.click(v.card("r"));
  assert.equal(link().attrs.href,"https://cran.r-project.org/bin/macosx/");
  assert.match(v.details().textContent,/Apple Silicon/);
  link().fire("click");
  focus(); focus(); await tick();
  assert.equal(v.calls.length,2);
  assert.equal(link(),undefined);
  assert.match(v.details().textContent,/Rscript 4\.5/);
  await v.click(v.card("tex_typst"));
  assert.equal(link().attrs.href,"https://tug.org/mactex/");
  assert.match(v.details().textContent,/MacTeX/);
  await v.click(v.card("docker"));
  assert.match(link().attrs.href,/docker\.com/);
  assert.match(v.details().textContent,/Docker.app|应用程序/);
  await v.click(v.card("python"));
  assert.doesNotMatch(v.details().textContent,/Windows|开始菜单|托盘/);
  assert.match(v.details().textContent,/切换运行方式/);
  container=true;
  await v.click(v.button("重新检测"));
  await v.click(v.card("tex_typst"));
  assert.equal(link(),undefined);
  assert.match(v.details().textContent,/沙箱/);
  assert.doesNotMatch(v.details().textContent,/Windows|MacTeX|开始菜单|托盘/);
});

test("Mac menu guidance matches the native Docker role selector even with a Linux container",async t=>{
  const previous=globalThis.sciautoDesktop;
  globalThis.sciautoDesktop={platform:"darwin"};
  t.after(()=>{if(previous)globalThis.sciautoDesktop=previous;else delete globalThis.sciautoDesktop;});
  let container=false;
  const v=await screen(t,Settings,{read:payload=>{
    if (payload.args.action) return {state:"missing",detail:"缺少科学镜像"};
    const sample={...report(container),platform:container?"linux":"darwin",safeMode:false};
    if (!container) Object.assign(sample.checks[3],{status:"ok",detail:"Docker 29"});
    return sample;
  }});
  await v.click(v.card("docker"));
  await v.click(v.button("检查科学镜像"));
  assert.match(v.details().textContent,/科学计算/);
  assert.doesNotMatch(v.details().textContent,/配置 Docker|开始菜单|Windows/);
  container=true;
  await v.click(v.button("重新检测"));
  await v.click(v.card("tex_typst"));
  assert.match(v.details().textContent,/LaTeX 排版/);
  await v.click(v.card("r"));
  assert.match(v.details().textContent,/科学计算/);
  assert.equal(v.details().all().filter(n=>n.tagName==="A").length,0);
});

test("macOS cards open the native picker without changing modes or claiming the user accepted",async t=>{
  const previous=globalThis.sciautoDesktop, opened=[];
  globalThis.sciautoDesktop={platform:"darwin",openRuntimePicker:id=>{opened.push(id);return true;}};
  t.after(()=>{if(previous)globalThis.sciautoDesktop=previous;else delete globalThis.sciautoDesktop;});
  const v=await screen(t,Settings,{read:()=>{
    const sample={...report(true),platform:"linux",safeMode:false};
    sample.checks.at(-1).components.forEach(part=>{part.ok=part.id!=="typesetter";});
    return sample;
  }});
  const ids=["python","docker","r","tex_typst","container_sidecars"];
  for (const id of ids) {
    await v.click(v.card(id));
    assert.ok(!opened.includes(id));
    const button=v.find("data-configure-environment",id);
    assert.equal(button?.textContent,"切换运行方式…");
    await v.click(button);
    assert.equal(opened.at(-1),id);
    assert.ok(v.find("data-configure-environment",id));
    assert.doesNotMatch(v.details().textContent,/已保存|已完成|等待配置|安装成功/);
  }
  assert.deepEqual(opened,ids);
  assert.equal(v.calls.length,1);
  await v.render({writable:false});
  assert.equal(v.find("data-configure-environment","container_sidecars"),undefined);
  assert.match(v.details().textContent,/只读/);
  assert.deepEqual(opened,ids);
});

test("a disconnected Mac picker keeps the native menu fallback",async t=>{
  const previous=globalThis.sciautoDesktop;
  globalThis.sciautoDesktop={platform:"darwin",openRuntimePicker:()=>{throw Error("private detail");}};
  t.after(()=>{if(previous)globalThis.sciautoDesktop=previous;else delete globalThis.sciautoDesktop;});
  const v=await screen(t,Settings,{read:()=>({...report(false),platform:"darwin",safeMode:false})});
  await v.click(v.card("python"));
  await v.click(v.find("data-configure-environment","python"));
  assert.match(v.details().textContent,/菜单栏/);
  assert.doesNotMatch(v.details().textContent,/private detail|已完成/);
  globalThis.sciautoDesktop.openRuntimePicker=()=>false;
  await v.click(v.card("r"));
  await v.click(v.find("data-configure-environment","r"));
  assert.match(v.details().textContent,/菜单栏/);
  assert.doesNotMatch(v.details().textContent,/已完成|已保存/);
});

test("fresh desktop separates document checks from the external analysis interpreter",async t=>{
  const sample={...report(false),workbenchTools:{pdfText:"missing",timeZones:"verified"},
    scienceCapabilities:{sample:"verified",modules:{numpy:true,scipy:false}}};
  Object.assign(sample.checks[1],{executionTarget:"external",sample:{mean:4,stdev:2}});
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  const summary=()=>v.find("aria-label","科研能力").textContent;
  assert.match(summary(),/工作台.*PDF 正文缺失.*时区通过/);
  assert.match(summary(),/外部科研 Python.*基础样例通过/);
  assert.match(summary(),/常用科研包.*未安装 SciPy/);
  assert.match(summary(),/完整 Docker.*未启用/);
  await v.click(v.button("核对 Python"));
  assert.match(v.details().textContent,/3\.12\.16.*pypdf/);
  await v.click(v.button("核对 Docker"));
  assert.equal(v.card("docker").attrs["aria-expanded"],"true");
  assert.equal(v.calls.length,1);
  assert.deepEqual(v.actions,[]);
  sample.workbenchTools={pdfText:"verified",timeZones:"failed"};
  await v.click(v.button("重新检测"));
  assert.match(summary(),/PDF 正文通过.*时区失败/);
  sample.workbenchTools={pdfText:"private",timeZones:false};
  await v.click(v.button("重新检测"));
  assert.match(summary(),/PDF 正文未核验.*时区未核验/);
  assert.doesNotMatch(summary(),/private/);
});

test("container summary requires the mapped project and authenticated tool observations",async t=>{
  const sample={...report(true),scienceScope:"project",workbenchTools:{pdfText:"verified",timeZones:"verified"},
    scienceCapabilities:{sample:"verified",projectR:true,modules:{numpy:true,scipy:true,pandas:true,matplotlib:true}}};
  sample.checks[1].sample={mean:4,stdev:2};
  sample.checks[2].status="ok";
  sample.checks[3].status="ok";
  const services=sample.checks[5];
  services.status="ok";
  const [science,typeset,paper]=services.components;
  for (const s of services.components) Object.assign(s,{ok:true,state:"ready"});
  science.capabilities={python:true,Rscript:true};
  typeset.capabilities={typst:true,xelatex:true};
  const v=await screen(t,Settings,{read:()=>structuredClone(sample)});
  const summary=()=>v.find("aria-label","科研能力").textContent;
  assert.match(summary(),/完整 Docker.*待核验.*文献/);
  await v.click(v.button("核对 Docker"));
  assert.equal(v.card("container_sidecars").attrs["aria-expanded"],"true");
  paper.toolCount=12;
  await v.click(v.button("重新检测"));
  assert.match(summary(),/完整 Docker.*服务检测通过/);
  assert.doesNotMatch(summary(),/全部就绪|Notebook 已就绪/);
  sample.checks[2].status="optional";
  await v.click(v.button("重新检测"));
  assert.match(summary(),/完整 Docker.*待核验.*计算/);
  sample.checks[2].status="ok";
  typeset.capabilities.xelatex=false;
  await v.click(v.button("重新检测"));
  assert.match(summary(),/完整 Docker.*待核验.*排版/);
  typeset.capabilities.xelatex=true;
  delete sample.scienceCapabilities.modules.numpy;
  await v.click(v.button("重新检测"));
  assert.match(summary(),/完整 Docker.*待核验.*计算/);
  sample.scienceScope="service";
  await v.click(v.button("重新检测"));
  assert.doesNotMatch(summary(),/服务检测通过/);
  assert.match(summary(),/完整 Docker.*未核对项目/);
  assert.deepEqual(v.actions,[]);
});
