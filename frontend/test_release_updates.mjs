import test from "node:test";
import assert from "node:assert/strict";
import {getEventListeners} from "node:events";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{SidebarUpdateButton:Badge,ReleaseCenterPanel:Center,preloadReleaseInfo}]=await loadShell("../ui/release-center.js");
const releases="https://github.com/Frrrrred/SCIAuto/releases";
const tags={currentTag:"v1.0.0-r16",latestTag:"v1.0.0-r17"};
const assets=[".exe","-offline.exe","-quick.zip","-offline-quick.zip"].map(s=>"SCIAuto-1.0.0-windows-x64"+s).concat("SHA256SUMS");
function confirmed(patch={}) {
  const time=Math.floor(Date.now()/1000);
  return {status:"available",...tags,checkedAt:time,lastSuccessAt:time,cached:false,assets,
    releaseUrl:releases+"/tag/"+tags.latestTag,...patch};
}
const unchecked={status:"unchecked",currentTag:tags.currentTag,assets:[],checkedAt:0};

async function setup(t,update=unchecked,{trial=false,legacy=false,desktop=true,hostCheck=false,ok=true}={}) {
  const calls=[],checks=[],native=[],results=[],v=mount(t);
  const saved=Object.getOwnPropertyDescriptor(globalThis,"sciautoDesktop");
  const bridge={isDesktopApp:true,platform:"win32",supportsDesktopUpdate:true,supportsHostReleaseCheck:hostCheck,
    configureEnvironment(...args){native.push(args);return results.shift()?.();}};
  Object.defineProperty(globalThis,"sciautoDesktop",{configurable:true,value:desktop ? bridge : undefined});
  t.after(()=>{if(saved) Object.defineProperty(globalThis,"sciautoDesktop",saved); else delete globalThis.sciautoDesktop;});
  const snapshot={ok,productVersion:"1.0.0",runtime:{isolatedTrial:trial},
    releases:[{tag:"v99.0.0",version:"99.0.0",zh:{title:"历史说明"}}],update:legacy ? undefined : update};
  async function request(action,args) {
    calls.push([action,args]);
    if (args.op==="snapshot") return structuredClone(snapshot);
    return checks.shift()?.();
  }
  async function click(node) {
    assert.equal(node?.tagName,"BUTTON");
    node.fire("click",{isTrusted:true});
    await tick();await tick();
  }
  function render(settings=false) {
    v.root.render(h("div",null,h(Badge,{request}),settings ? h(Center,{request}) : null));
  }
  render();
  await tick();
  await preloadReleaseInfo(request);
  await tick();await tick();
  const badge=()=>v.find("data-release-badge-trigger","true");
  return {...v,request,calls,checks,click,badge,snapshot,native,results,bridge,
    open:async()=>{render(true);await tick();await tick();},check:()=>v.find("data-release-check","true"),
    dot:()=>v.find("data-update-indicator","true"),status:()=>v.find("data-update-status","true"),
    links:()=>v.box.all().filter(node=>node.tagName==="A").map(node=>node.attrs.href)};
}

function progressWindow(t,target=new EventTarget()) {
  const saved=Object.getOwnPropertyDescriptor(globalThis,"window");
  const name="sciauto-update-progress";
  Object.defineProperty(globalThis,"window",{configurable:true,value:target});
  t.after(()=>{if(saved) Object.defineProperty(globalThis,"window",saved);else delete globalThis.window;});
  return {emit:detail=>target.dispatchEvent(new CustomEvent(name,{detail})),
    count:()=>getEventListeners(target,name).length};
}

test("desktop progress is display-only during a trusted update and cannot override the receipt",async t=>{
  const v=await setup(t,unchecked,{hostCheck:true}),progress=progressWindow(t);
  const button=v.badge(),pending=Promise.withResolvers();
  t.after(()=>pending.resolve("cancelled"));
  progress.emit("download");
  button.fire("click",{isTrusted:false});
  assert.equal(progress.count(),0);
  assert.equal(button.textContent,"更新");
  assert.deepEqual(v.native,[]);
  v.results.push(()=>{progress.emit("download");return pending.promise;});
  await v.click(button);
  assert.equal(progress.count(),1);
  assert.equal(button.textContent,"下载中");
  for(const detail of ["updated","manual","__proto__","constructor",["restart"],{status:"prepare"}]) progress.emit(detail);
  await tick();
  assert.equal(button.textContent,"下载中");
  for(const [detail,label,hint] of [["download","下载中",/下载/],["prepare","准备中",/准备更新/],["restart","准备重启",/重启/]]) {
    progress.emit(detail);
    await v.click(button);
    assert.equal(v.badge(),button);
    assert.equal(button.textContent,label);
    assert.match(button.attrs["aria-label"],hint);
    assert.equal(button.attrs["aria-busy"],"true");
    assert.equal(button.attrs["aria-disabled"],"true");
    assert.equal(v.dot(),undefined);
  }
  pending.resolve("busy");
  await tick();await tick();
  assert.equal(progress.count(),0);
  progress.emit("restart");
  await tick();
  assert.match(button.attrs["data-sciauto-tip"],/任务.*终端/);
  assert.equal(button.attrs["aria-busy"],"false");
  assert.equal(button.textContent,"稍后重试");
  assert.deepEqual(v.native,[["desktop-update"]]);
  assert.equal(v.calls.length,1);
});

test("progress detaches on exceptions, timeouts and retries without completing an update",async t=>{
  const v=await setup(t,unchecked,{hostCheck:true}),progress=progressWindow(t);
  const button=v.badge(),pending=Promise.withResolvers();
  v.results.push(()=>{progress.emit("prepare");throw Error("private");},()=>pending.promise,()=>"unavailable");
  await v.click(button);
  assert.equal(progress.count(),0);
  assert.equal(button.textContent,"重试");
  t.mock.timers.enable({apis:["setTimeout"]});
  button.fire("click",{isTrusted:true});
  assert.equal(progress.count(),1);
  progress.emit("prepare");
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(button.textContent,"准备中");
  t.mock.timers.tick(30*60*1000+1);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(progress.count(),0);
  pending.resolve("updated");
  progress.emit("restart");
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(button.textContent,"重试");
  button.fire("click",{isTrusted:true});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(progress.count(),0);
  assert.match(button.attrs["data-sciauto-tip"],/无法.*一键更新/);
  assert.equal(v.native.length,3);
});

test("desktop updates still work without a complete progress event API",async t=>{
  const v=await setup(t,unchecked,{hostCheck:true});
  for (const [name,target] of [["no window",null],["no detach",{addEventListener:assert.fail}],["no attach",{removeEventListener:assert.fail}]]) {
    await t.test(name,async inner=>{
      progressWindow(inner,target);
      v.results.push(()=>"current");
      await v.click(v.badge());
      assert.equal(v.badge().textContent,"暂无更新");
    });
  }
  assert.equal(v.native.length,3);
});

test("host-aware Docker updates use a single trusted native call even without a container version",async t=>{
  const v=await setup(t,{...unchecked,currentTag:""},{hostCheck:true});
  const button=v.badge(),pending=Promise.withResolvers();
  assert.equal(v.box.textContent,"更新");
  assert.deepEqual(v.native,[]);
  v.results.push(()=>pending.promise);
  button.fire("click");
  button.fire("click",{isTrusted:false});
  button.fire("click",{isTrusted:true,nativeEvent:{isTrusted:false}});
  assert.deepEqual(v.native,[]);
  button.fire("click",{isTrusted:true});
  button.fire("click",{isTrusted:true});
  assert.deepEqual(v.native,[["desktop-update"]]);
  await tick();
  assert.equal(v.badge(),button);
  assert.equal(button.attrs["aria-busy"],"true");
  assert.equal(button.attrs["aria-disabled"],"true");
  assert.doesNotMatch(button.attrs["data-sciauto-tip"],/正在下载/);
  await v.open();
  assert.equal(v.check().disabled,true);
  await v.click(v.check());
  pending.resolve("manual");
  await tick();await tick();
  assert.equal(button.attrs["aria-busy"],"false");
  assert.match(button.textContent,/手动/);
  assert.match(button.attrs["data-sciauto-tip"],/新版.*手动/);
  assert.match(v.status().textContent,/新版.*手动/);
  assert.ok(v.dot());
  assert.ok(!v.links().some(url=>url.includes("/download/")));
  assert.deepEqual(v.native,[["desktop-update"]]);
  assert.deepEqual(v.calls,[["release-info",{project:"",op:"snapshot",args:{}}]]);
});

test("the native release check distinguishes quota, current version, drafts and install handoff with no fallback",async t=>{
  const v=await setup(t,confirmed({cached:true}),{hostCheck:true});
  await v.open();
  for (const [receipt,tip] of [["limited",/GitHub.*限流/],["current",/没有更新|最新/],["unsaved",/保存草稿/],
    ["busy",/终端/],["invalid",/核验/],["unavailable",/无法/],["updated",/启动/],[{status:"current",url:"private-data"},/未能/]]) {
    v.results.push(()=>receipt);
    const count=v.native.length;
    await v.click(v.badge());
    assert.equal(v.native.length,count+1);
    assert.deepEqual(v.native.at(-1),["desktop-update"]);
    assert.match(v.badge().attrs["data-sciauto-tip"],tip);
    assert.equal(v.dot(),undefined);
    assert.equal(v.badge().attrs["aria-busy"],"false");
    assert.doesNotMatch(v.box.textContent+v.badge().attrs["data-sciauto-tip"],/private-data/);
  }
  assert.equal(v.calls.length,1);
  v.checks.push(()=>({ok:true,update:confirmed()}));
  const before=v.native.length;
  await v.click(v.check());
  assert.equal(v.native.length,before);
  assert.equal(v.calls.at(-1)[1].op,"check-update");
  assert.ok(v.dot());
});

test("trial, malformed snapshots and legacy servers never launch the new bridge",async t=>{
  for (const options of [{trial:true},{legacy:true},{ok:false},{desktop:false}]) {
    const v=await setup(t,unchecked,{hostCheck:true,...options});
    await v.click(v.badge());
    assert.deepEqual(v.native,[]);
    assert.equal(v.calls.length,1);
  }
});

test("legacy checks and settings distinguish GitHub rate limiting from connectivity failure",async t=>{
  const v=await setup(t,unchecked,{hostCheck:"true"});
  await v.open();
  for(const button of [v.badge(),v.check()]) {
    v.checks.push(()=>({ok:true,update:{...unchecked,status:"limited"}}));
    await v.click(button);
    assert.match(v.status().textContent,/GitHub.*限流/);
    if(button===v.badge()) assert.match(button.attrs["data-sciauto-tip"],/GitHub.*限流/);
    assert.deepEqual(v.native,[]);
    assert.equal(v.dot(),undefined);
  }
  assert.equal(v.calls.length,3);
});

test("manual availability expires without a timer query or a stale native receipt",async t=>{
  const v=await setup(t,unchecked,{hostCheck:true});
  await v.open();
  t.mock.timers.enable({apis:["Date","setTimeout"]});
  v.results.push(()=>"manual");
  v.badge().fire("click",{isTrusted:true});
  await new Promise(resolve=>setImmediate(resolve));
  assert.ok(v.dot());
  t.mock.timers.tick(3600100);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(v.dot(),undefined);
  assert.doesNotMatch(v.badge().attrs["data-sciauto-tip"],/检测到新版/);
  assert.equal(v.calls.length,1);
  const pending=Promise.withResolvers();
  v.results.push(()=>pending.promise);
  v.badge().fire("click",{isTrusted:true});
  delete v.bridge.supportsDesktopUpdate;
  pending.resolve("manual");
  await new Promise(resolve=>setImmediate(resolve));
  assert.doesNotMatch(v.status().textContent,/检测到新版/);
  assert.equal(v.calls.length,1);
});

test("rate-limit hints show bounded local retry times and never reflect raw response fields",async t=>{
  const v=await setup(t);
  await v.open();
  for (const retry of [{retryAt:Math.ceil(Date.now()/1000)+65},{retryAfterSeconds:65}]) {
    v.checks.push(()=>({ok:true,update:{...unchecked,status:"limited",...retry}}));
    await v.click(v.badge());
    assert.match(v.status().textContent,/GitHub.*限流.*\d+:\d\d/);
    assert.match(v.badge().attrs["data-sciauto-tip"],/GitHub.*限流.*\d+:\d\d/);
  }
  v.checks.push(()=>({ok:true,update:{...unchecked,status:"limited",retryAt:"private-host",retryAfterSeconds:9000000}}));
  await v.click(v.check());
  assert.match(v.status().textContent,/GitHub.*限流.*稍后/);
  assert.doesNotMatch(v.box.textContent+v.badge().attrs["data-sciauto-tip"],/private-host|9000000/);
  assert.deepEqual(v.native,[]);
});

test("sidebar is one button, checks once and passes only a fixed action to the native updater",async t=>{
  const v=await setup(t,confirmed({cached:true}));
  const progress=progressWindow(t);
  const button=v.badge();
  assert.equal(button.tagName,"BUTTON");
  assert.equal(button.attrs.type,"button");
  assert.equal(button.attrs["aria-haspopup"],undefined);
  assert.equal(v.box.textContent,"更新");
  assert.equal(v.box.all().filter(n=>n.tagName==="BUTTON").length,1);
  assert.equal(button.attrs["data-update-available"],"true");
  assert.deepEqual(v.calls,[["release-info",{project:"",op:"snapshot",args:{}}]]);
  assert.deepEqual(v.native,[]);
  const pending=Promise.withResolvers(), receipt=Promise.withResolvers();
  v.checks.push(()=>pending.promise);
  v.results.push(()=>receipt.promise);
  button.fire("click",{isTrusted:false});
  button.fire("click",{isTrusted:true,nativeEvent:{isTrusted:false}});
  await tick();
  assert.equal(v.calls.length,1);
  button.fire("click",{isTrusted:true});button.fire("click",{isTrusted:true});await tick();
  assert.equal(progress.count(),0);
  progress.emit("restart");
  await tick();
  assert.equal(v.badge(),button);
  assert.equal(button.attrs["aria-busy"],"true");
  assert.equal(button.attrs["aria-disabled"],"true");
  assert.match(button.textContent,/检查中/);
  assert.deepEqual(v.calls.slice(1),[["release-info",{project:"",op:"check-update",args:{}}]]);
  assert.deepEqual(v.native,[]);
  pending.resolve({ok:true,update:confirmed()});
  await tick();await tick();
  assert.equal(progress.count(),1);
  assert.equal(v.badge(),button);
  assert.match(button.textContent,/更新中/);
  await v.click(button);
  assert.equal(v.calls.length,2);
  assert.deepEqual(v.native,[["desktop-update"]]);
  receipt.resolve("updated");
  await tick();await tick();
  assert.equal(progress.count(),0);
  assert.equal(button.attrs["aria-busy"],"false");
  assert.equal(button.attrs["data-update-available"],"false");
  assert.match(button.textContent,/已启动/);
  assert.doesNotMatch(button.textContent+button.attrs["data-sciauto-tip"],/已更新|更新成功|完成更新/);
  assert.equal(v.links().length,0);
  assert.equal(v.find("data-release-modal","true"),undefined);
  assert.doesNotMatch(v.box.textContent,/v1|版本|日志|GitHub|下载/);
});

test("unverified, unavailable or stale responses never dispatch the native update",async t=>{
  const v=await setup(t);
  const now=Math.floor(Date.now()/1000);
  for (const patch of [{status:"current",latestTag:tags.currentTag},{status:"offline"},{status:"invalid"},
    {status:"unknown"},{cached:true},{currentTag:""},{currentTag:"v1.0.0-r10"},{assets:[]},
    {checkedAt:now-3601,lastSuccessAt:now-3601},{releaseUrl:"https://untrusted.invalid"}]) {
    v.checks.push(()=>({ok:true,update:confirmed(patch)}));
    await v.click(v.badge());
    assert.equal(v.badge().attrs["data-update-available"],"false");
    assert.equal(v.badge().attrs["aria-busy"],"false");
    assert.deepEqual(v.native,[]);
    assert.equal(v.links().length,0);
    assert.doesNotMatch(v.box.textContent,/已更新/);
  }
});

test("settings and rail serialize checks and ignore clicks without a trusted event",async t=>{
  const v=await setup(t);
  const progress=progressWindow(t);
  await v.open();
  const slow=Promise.withResolvers();
  v.badge().fire("click");
  assert.equal(v.calls.length,1);
  v.checks.push(()=>slow.promise);
  await v.click(v.check());
  await v.click(v.badge());
  assert.equal(progress.count(),0);
  slow.resolve({ok:true,update:confirmed()});
  await tick();await tick();
  assert.equal(v.calls.length,2);
  assert.deepEqual(v.native,[]);
  const receipt=Promise.withResolvers();
  v.results.push(()=>receipt.promise);
  v.checks.push(()=>({ok:true,update:confirmed()}));
  await v.click(v.badge());
  assert.equal(v.check().disabled,true);
  const refresh=v.find("data-release-refresh","true");
  assert.equal(refresh.disabled,true);
  await v.click(refresh);
  await v.click(v.check());
  assert.equal(v.calls.length,3);
  assert.deepEqual(v.native,[["desktop-update"]]);
  receipt.resolve("unsaved");
  await tick();await tick();
  assert.equal(v.check().disabled,false);
  assert.match(v.badge().textContent,/请保存/);
});

test("a late, valid check cannot launch after the native bridge disappears",async t=>{
  const v=await setup(t);
  const slow=Promise.withResolvers();
  v.checks.push(()=>slow.promise);
  await v.click(v.badge());
  delete v.bridge.supportsDesktopUpdate;
  slow.resolve({ok:true,update:confirmed()});
  await tick();await tick();
  assert.deepEqual(v.native,[]);
  assert.match(v.badge().attrs["data-sciauto-tip"],/不支持/);
  assert.equal(v.badge().attrs["data-update-available"],"false");
});

test("temporary feedback returns to the compact label without a timer requesting any update",async t=>{
  const v=await setup(t);
  t.mock.timers.enable({apis:["setTimeout"]});
  v.checks.push(()=>({ok:true,update:confirmed({status:"current",latestTag:tags.currentTag})}));
  v.badge().fire("click",{isTrusted:true});
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(v.badge().textContent,/暂无更新/);
  t.mock.timers.tick(4100);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(v.badge().textContent,"更新");
  assert.match(v.badge().attrs["data-sciauto-tip"],/没有更新/);
  assert.equal(v.calls.length,2);
  assert.deepEqual(v.native,[]);
});

test("native outcomes remain distinct and never surface raw errors or install without an explicit retry",async t=>{
  const v=await setup(t);
  for (const [result,tip] of [["busy",/终端|稍后/],["unsaved",/草稿|保存/],["cancelled",/取消/],
    ["offline",/网络|连接/],["invalid",/核验|校验/],["current",/没有更新|最新/],
    ["unavailable",/不支持|无法/],["error",/失败|无法|未能/],["private-data",/失败|无法|未能/],
    [null,/失败|无法|未能/]]) {
    v.checks.push(()=>({ok:true,update:confirmed()}));
    v.results.push(()=>{if(result===null) throw Error("private-data");return result;});
    await v.click(v.badge());
    assert.match(v.badge().attrs["data-sciauto-tip"],tip);
    assert.equal(v.badge().attrs["aria-busy"],"false");
    assert.doesNotMatch(v.box.textContent+v.badge().attrs["data-sciauto-tip"],/private-data|已更新/);
    assert.equal(v.native.length,v.calls.length-1);
  }
});

test("unsupported hosts and trial builds keep a single quiet, focusable update button",async t=>{
  for (const options of [{trial:true},{legacy:true},{desktop:false},{old:true},{other:true}]) {
    const v=await setup(t,confirmed({cached:true}),options);
    if(options.old) delete v.bridge.supportsDesktopUpdate;
    if(options.other) v.bridge.platform="darwin";
    if(options.old || options.other) {v.root.render(h(Badge,{request:v.request}));await tick();}
    await v.click(v.badge());
    assert.equal(v.badge().attrs["data-update-available"],"false");
    assert.equal(v.badge().attrs["aria-disabled"],"true");
    assert.match(v.badge().attrs["data-sciauto-tip"],/不支持|试用|Windows/);
    assert.equal(v.box.textContent,"更新");
    assert.equal(v.calls.length,1);
    assert.deepEqual(v.native,[]);
  }
});

test("sidebar stays neutral with local notes, then only an explicit settings check can offer a newer package",async t=>{
  const v=await setup(t);
  assert.match(v.badge().textContent,/更新/);
  assert.doesNotMatch(v.badge().textContent,/更新日志/);
  assert.equal(v.dot(),undefined);
  assert.equal(v.badge().attrs["data-update-available"],"false");
  await v.open();
  assert.match(v.box.textContent,/更新日志/);
  assert.match(v.box.textContent,/GitHub/);
  assert.ok(v.links().includes(releases));
  assert.ok(!v.links().some(url=>url.includes("/download/")));
  assert.deepEqual(v.calls,[["release-info",{op:"snapshot",project:"",args:{}}]]);
  const pending=Promise.withResolvers();
  v.checks.push(()=>pending.promise);
  const check=v.check();
  check.fire("click");check.fire("click");await tick();
  assert.equal(v.check().disabled,true);
  assert.match(v.status().textContent,/检查中|正在检查/);
  assert.equal(v.calls.length,2);
  assert.deepEqual(v.calls[1],["release-info",{op:"check-update",project:"",args:{}}]);
  pending.resolve({ok:true,update:confirmed()});
  await tick();await tick();
  assert.match(v.status().textContent,/v1\.0\.0-r17/);
  assert.ok(v.dot());
  assert.equal(v.badge().attrs["data-update-available"],"true");
  for (const name of assets) assert.ok(v.links().includes(releases+"/download/"+tags.latestTag+"/"+name));
  assert.match(v.box.textContent,/保存.*草稿.*退出/);
  assert.match(v.box.textContent,/发布信息.*下载.*文件/);
  assert.match(v.box.textContent,/可选.*SHA256SUMS/);
  const details = v.find("data-release-build-details", "true");
  assert.equal(details?.tagName, "DETAILS");
  assert.ok(!("open" in details.attrs));
  assert.equal(details.all().filter(n => n.attrs?.["data-release-fingerprint"]).length, 2);
  assert.match(v.box.textContent, /自动校验轻量安装包/);
  assert.deepEqual(v.native,[]); // The settings check is always read-only.
  assert.equal(v.calls.length,2);
  assert.ok(v.dot());
});

test("a fresh cached update is shared between settings and the sidebar, then a failed check clears it",async t=>{
  const v=await setup(t,confirmed({cached:true}));
  assert.ok(v.dot());
  const settings=mount(t);
  settings.root.render(h(Center,{request:v.request}));
  await tick();await tick();
  assert.match(settings.find("data-update-status","true").textContent,/v1\.0\.0-r17/);
  v.checks.push(()=>{throw Error("private-host");});
  await v.click(settings.find("data-release-check","true"));
  assert.equal(v.dot(),undefined);
  assert.match(settings.find("data-update-status","true").textContent,/重试/);
  assert.doesNotMatch(settings.box.textContent,/private-host/);
  assert.equal(v.calls.length,2);
});

test("no notification for a downgrade, malformed or stale evidence, missing assets or a failed response",async t=>{
  const v=await setup(t);
  await v.open();
  const now=Math.floor(Date.now()/1000);
  for (const patch of [{latestTag:tags.currentTag,releaseUrl:releases+"/tag/"+tags.currentTag},
    {currentTag:"v1.0.0-r23"},{currentTag:""},{latestTag:"sciautomemory-v1.1.0-r2"},
    {assets:[...assets,"unknown"]},{assets:assets.slice(1)},{assets:[...assets.slice(1),assets[1]]},
    {releaseUrl:"https://private.invalid/release"},{latestTag:"v1.0.0-r17/../other"},
    {currentTag:"v1.0.0-r1"},{checkedAt:now,lastSuccessAt:now-1},
    {lastSuccessAt:"not-a-time",checkedAt:"not-a-time"},
    {checkedAt:now-3602,lastSuccessAt:now-3602},{checkedAt:now+3600,lastSuccessAt:now+3600},
    {status:"offline"},{status:"invalid"},{status:"unknown"}]) {
    v.checks.push(()=>({ok:true,update:confirmed(patch)}));
    await v.click(v.check());
    assert.equal(v.dot(),undefined);
    assert.ok(!v.links().some(url=>url.includes("/download/") || url.includes("private.invalid")));
    assert.doesNotMatch(v.status().textContent,/已是最新|可更新至|private.invalid/);
  }
  v.checks.push(()=>({ok:false,update:confirmed()}));
  await v.click(v.check());
  assert.equal(v.dot(),undefined);
});

test("a newer development build does not suggest a downgrade and a recheck is available",async t=>{
  const v=await setup(t,confirmed({status:"current",currentTag:"v1.0.0-r19",assets:[],releaseUrl:""}));
  await v.open();
  assert.match(v.status().textContent,/没有更新的正式版/);
  assert.equal(v.dot(),undefined);
  assert.equal(v.check().disabled,false);
  assert.ok(!v.links().some(url=>url.includes("/download/")));
});

test("expiry clears update links and indicator without an online timer request",async t=>{
  const v=await setup(t);
  await v.open();
  const now=Math.floor(Date.now()/1000);
  t.mock.timers.enable({apis:["Date","setTimeout"],now:now*1000});
  v.checks.push(()=>({ok:true,update:confirmed({checkedAt:now-3599,lastSuccessAt:now-3599})}));
  v.check().fire("click");
  await new Promise(resolve=>setImmediate(resolve));
  assert.ok(v.dot());
  t.mock.timers.tick(1100);
  await new Promise(resolve=>setImmediate(resolve));
  assert.ok(!v.dot());
  assert.match(v.status().textContent,/过期/);
  assert.ok(!v.links().some(url=>url.includes("/download/")));
  assert.equal(v.calls.length,2);
});

test("a clipboard denial never displays a false success",async t=>{
  const nav=Object.getOwnPropertyDescriptor(globalThis,"navigator");
  Object.defineProperty(globalThis,"navigator",{configurable:true,value:{clipboard:{writeText(){throw Error("blocked");}}}});
  t.after(()=>{ if(nav) Object.defineProperty(globalThis,"navigator",nav); else delete globalThis.navigator; });
  const v=await setup(t);
  await v.open();
  const copy=v.find("data-release-copy-cmd","powershellVerify");
  await v.click(copy);
  assert.match(copy.textContent,/复制失败/);
  assert.doesNotMatch(copy.textContent,/已复制/);
});

test("an unresponsive local preview remains recoverable without fetching a package",async t=>{
  const v=mount(t),calls=[],waiting=Promise.withResolvers();
  const request=async(action,data)=>{calls.push([action,data.op]);return waiting.promise;};
  t.mock.timers.enable({apis:["setTimeout"]});
  v.root.render(h(Center,{request}));
  await new Promise(resolve=>setImmediate(resolve));
  t.mock.timers.tick(46000);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(v.find("data-release-refresh","true").disabled,false);
  assert.doesNotMatch(v.box.textContent,/有更新|可更新至/);
  assert.deepEqual(calls,[["release-info","snapshot"]]);
  assert.ok(!v.box.all().some(node=>node.attrs.href?.includes("/download/")));
});

test("manual timeout allows retry and ignores a stale late success",async t=>{
  const v=await setup(t);
  await v.open();
  t.mock.timers.enable({apis:["setTimeout"]});
  const waiting=Promise.withResolvers();
  v.checks.push(()=>waiting.promise);
  v.check().fire("click");
  await new Promise(resolve=>setImmediate(resolve));
  t.mock.timers.tick(46000);
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(v.status().textContent,/重试/);
  assert.equal(v.check().disabled,false);
  waiting.resolve({ok:true,update:confirmed()});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(v.dot(),undefined);
  assert.equal(v.calls.length,2);
});

test("trial and legacy snapshots keep offline notes without attempting an online check",async t=>{
  for (const options of [{trial:true},{legacy:true}]) {
    const v=await setup(t,confirmed(),options);
    await v.open();
    assert.equal(v.dot(),undefined);
    assert.ok(!v.check() || v.check().disabled);
    assert.match(v.box.textContent,/历史说明/);
    assert.equal(v.calls.length,1);
  }
});
