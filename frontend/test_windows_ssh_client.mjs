import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";
const [{HostsAndComputeWorkspace:Hosts}]=await loadShell("workspaces/hosts-workspace.js");
const settle=async()=>{await tick();await tick();};

async function fixture(t,offline=true,writable=true) {
  const ui=mount(t),calls=[],client={ready:false,offline};
  const wait=Promise.withResolvers();
  async function request(op,data) {
    calls.push([op,data]);
    if(op==="ssh-hosts") return {client:{...client},items:[{alias:"lab",version:"v1",hostName:"fixture.invalid",user:"qa",port:22}]};
    if(op==="ssh-install-client") return wait.promise;
    return {};
  }
  ui.root.render(h(Hosts,{project:{id:"p"},session:{id:"c"},request,writable,initialSection:"ssh"}));
  await settle();
  return {...ui,calls,client,wait,button:()=>ui.find("data-ssh-install-client","true"),auth:()=>ui.find("data-ssh-auth-trigger","lab")};
}

test("one explicit install re-reads inventory before enabling authentication and preserves the draft",async t=>{
  const v=await fixture(t);
  assert.ok(v.button());
  assert.ok(v.auth().disabled);
  assert.match(v.box.textContent,/预览版/);
  v.box.all().find(n=>n.tagName==="BUTTON" && n.textContent.includes("添加 SSH 主机")).fire("click");
  await settle();
  v.find("aria-label","SSH 主机别名").fire("input",{target:{value:"draft"}});
  await settle();
  v.button().fire("click");v.button().fire("click");await settle();
  assert.ok(v.button().disabled);
  assert.deepEqual(v.calls.filter(([op])=>op==="ssh-install-client"),[["ssh-install-client",{}]]);
  v.client.ready=true;
  v.wait.resolve({ready:true,source:"managed"});await settle();
  assert.equal(v.calls.at(-1)[0],"ssh-hosts");
  assert.match(v.box.textContent,/复检通过/);
  assert.ok(!v.auth().disabled && !v.button());
  assert.equal(v.find("aria-label","SSH 主机别名").value,"draft");
  assert.ok(!v.calls.some(([op])=>op==="ssh-identity"));
});

test("a receipt alone cannot enable authentication or claim success",async t=>{
  const v=await fixture(t);
  v.button().fire("click");await settle();
  v.wait.resolve({ready:true});await settle();
  assert.match(v.box.textContent,/尚未检测到/);
  assert.ok(v.auth().disabled && !v.button().disabled);
  assert.doesNotMatch(v.box.textContent,/复检通过/);
});

test("failed restore stays actionable and a missing payload offers a manual recheck",async t=>{
  const v=await fixture(t);
  v.button().fire("click");await settle();
  v.wait.reject(Error("安装包校验失败"));await settle();
  assert.match(v.box.textContent,/安装包校验失败/);
  assert.ok(v.auth().disabled && !v.button().disabled);
});

test("manual system installation and older packages can be rechecked without running setup",async t=>{
  const v=await fixture(t,false);
  assert.match(v.box.textContent,/可选功能/);
  assert.ok(!v.button());
  v.client.ready=true;
  v.box.all().find(n=>n.tagName==="BUTTON" && n.textContent.includes("重新检测")).fire("click");await settle();
  assert.ok(!v.auth().disabled);
  assert.ok(!v.calls.some(([op])=>op==="ssh-install-client"));
});

test("read only workspaces do not offer installation",async t=>{
  const v=await fixture(t,true,false);
  assert.ok(!v.button());
});
