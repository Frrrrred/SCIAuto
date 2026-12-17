import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{CapabilitiesAndSettingsWorkspace:Settings}]=await loadShell("workspaces/settings-workspace.js");

async function settings(t,containerMode,configureEnvironment) {
  const previous=globalThis.sciautoDesktop;
  globalThis.sciautoDesktop={platform:"win32",supportsLoopbackDiagnostics:true,configureEnvironment};
  t.after(()=>{if(previous)globalThis.sciautoDesktop=previous;else delete globalThis.sciautoDesktop;});
  const sample={containerMode,platform:containerMode?"linux":"win32",safeMode:false,
    checks:[{id:"gateway",label:"模型服务",status:"warn"}]};
  const v=mount(t), calls=[];
  async function request(op,payload) {
    calls.push([op,payload?.op]);
    return payload?.op==="r16-doctor" ? structuredClone(sample) : {items:[],sessions:[],pools:{}};
  }
  async function render(writable=true) {
    v.root.render(h(Settings,{request,project:{id:"p"},open:true,writable,initialSection:"environment"}));
    await tick();await tick();
  }
  await render();
  return {...v,sample,calls,render,open:()=>v.find("data-configure-environment","loopback")};
}

test("loopback diagnostics · desktop discovers the targets, only a dialog receipt comes back",async t=>{
  const invoked=[], job=Promise.withResolvers();
  const responses=[job.promise,"cancelled","busy","unavailable","saved",()=>{throw Error("private-path");}];
  const {box,open,calls}=await settings(t,true,(...args)=>{
    invoked.push(args);
    const result=responses.shift();
    return typeof result==="function" ? result() : result;
  });
  const before=structuredClone(calls);
  assert.deepEqual(invoked,[]);
  assert.match(open()?.textContent ?? "",/本机连接诊断/);
  assert.match(box.textContent,/CC Switch.*SCIAutoMemory.*API.*控制台/);
  assert.match(box.textContent,/防火墙.*逐项确认.*验证.*回退/);
  assert.match(box.textContent,/按端口撤销/);
  const button=open();
  button.fire("click");button.fire("click");await tick();
  assert.ok(open().disabled);
  assert.equal(open().attrs["aria-busy"],"true");
  assert.deepEqual(invoked,[["loopback"]]);
  job.resolve("configured");await tick();
  assert.match(box.textContent,/诊断窗口已关闭/);
  assert.doesNotMatch(box.textContent,/已修复|配置已完成/);
  for(const message of [/已取消/,/稍后重试/,/无法打开/,/未能确认/,/未能确认/]){
    open().fire("click");await tick();
    assert.match(box.textContent,message);
    assert.doesNotMatch(box.textContent,/private-path|配置已保存|已修复/);
    assert.ok(!open().disabled);
  }
  assert.deepEqual(invoked,Array(6).fill(["loopback"]));
  assert.deepEqual(calls,before);
});

test("loopback diagnostics · require Windows bridge capability, writable settings and normal mode",async t=>{
  const invoked=[];
  const {sample,open,render,box}=await settings(t,false,id=>invoked.push(id));
  const win=globalThis.sciautoDesktop;
  assert.ok(open());
  for(const bridge of [undefined,{...win,platform:"darwin"},{...win,supportsLoopbackDiagnostics:false},
      {...win,supportsLoopbackDiagnostics:"true"},{...win,configureEnvironment:null}]){
    globalThis.sciautoDesktop=bridge;
    await render();
    assert.ok(!open());
  }
  globalThis.sciautoDesktop=win;
  await render(false);
  assert.ok(!open());
  await render();
  assert.ok(open());
  sample.safeMode=true;
  box.all().find(n=>n.tagName==="BUTTON" && n.textContent==="重新检测").fire("click");
  await tick();
  assert.ok(!open());
  assert.deepEqual(invoked,[]);
});
