import test from "node:test";
import assert from "node:assert/strict";
import { h,loadShell,mount,tick } from "./tests/shell_dom.mjs";
const [{HostsAndComputeWorkspace:Hosts}]=await loadShell("workspaces/hosts-workspace.js");
const settle=async()=>{await tick();await tick();};

async function fixture(t) {
  const {box,root,find}=mount(t),hostState={},calls=[];
  let fail=true;
  const request=async(op,args)=>{
    calls.push(op);
    if(op==="ssh-hosts" && fail){fail=false;throw Error("主机清单不可用");}
    if(op==="members") return {folder:{path:args.path},items:args.path?[]:[{name:"实验",path:"实验",directory:true,ticket:"fresh"}]};
    if(op==="terminal-workspace")return {sessions:[]};
    return {items:[]};
  };
  const render=async(section="ssh",writable=true)=>{
    root.render(section==="away"?null:h(Hosts,{hostState,project:{id:"p"},session:{id:"c"},request,writable,initialSection:section}));
    await settle();
  };
  const click=async label=>{
    const b=box.all().find(el=>el.tagName==="BUTTON" && el.textContent.startsWith(label));
    assert.ok(b,label); b.fire("click"); await settle();
  };
  return {box,find,calls,hostState,render,click};
}

test("SSH management does not read files or start a terminal and retries only the missing host list", async t=>{
  const v=await fixture(t);
  await v.render();
  assert.equal(v.find("data-hosts-finder-columns","true"),undefined);
  assert.match(v.box.textContent,/主机清单不可用/);
  assert.doesNotMatch(v.box.textContent,/请先添加远程/);
  const first=v.calls.length;
  await v.click("重新读取主机");
  assert.deepEqual(v.calls.slice(first),["ssh-hosts"]);
  assert.match(v.box.textContent,/尚未配置 SSH/);
  assert.ok(!v.calls.some(x=>x==="members" || x.startsWith("terminal-")));
  await v.render("hosts");
  await v.render("ssh");
  assert.match(v.box.textContent,/打开终端/);
  assert.equal(v.find("data-hosts-finder-columns","true"),undefined);
});

test("the SSH profile draft and folder survive page changes without persisting credentials or file tickets",async t=>{
  const v=await fixture(t);
  await v.render();
  await v.click("添加 SSH 主机");
  const name=v.find("aria-label","SSH 主机别名");
  name.value="node1";name.fire(name.events.input?"input":"change");await settle();
  await v.render("away"); await v.render("hosts");
  assert.equal(v.find("aria-label","SSH 主机别名")?.value,"node1");
  await v.click("实验"); await v.render("away");await v.render("hosts");
  assert.ok(v.find("data-finder-column","1"));
  assert.doesNotMatch(JSON.stringify(v.hostState),/fresh|password|auth/);
  await v.render("away");await v.render("ssh",false);
  assert.equal(v.find("aria-label","SSH 主机别名"),undefined);
});

async function profileDesk(t,readHosts=items=>({items})) {
  const ui=mount(t),hostState={},writes=[],calls=[];
  let rows=[];
  async function request(op,args) {
    calls.push(op);
    if (op==="ssh-hosts") return readHosts(rows);
    if (op!=="put-ssh") return {};
    const job=Promise.withResolvers();
    writes.push({...job,fields:args.fields,version:args.version});
    const receipt=await job.promise;
    if(receipt?.version) rows=[receipt];
    return receipt;
  }
  async function render(id="c",extra={}) {
    ui.root.render(id?h(Hosts,{hostState,project:{id:"p"},session:{id},request,writable:true,initialSection:"ssh",...extra}):null);
    await settle();
  }
  const alias=()=>ui.find("aria-label","SSH 主机别名");
  const form=()=>ui.box.all().find(el=>el.tagName==="FORM"&&el.all().includes(alias()));
  async function click(label) {
    const button=ui.box.all().find(el=>el.tagName==="BUTTON"&&el.textContent.includes(label));
    assert.ok(button,label);
    button.fire("click");
    await settle();
  }
  async function fill(name) {
    await click("添加 SSH 主机");
    for(const [field,value] of [["主机别名",name],["用户名","local-fixture"],["主机地址","node.invalid"]]){
      ui.find("aria-label","SSH "+field).fire("input",{target:{value}});
      await settle();
    }
  }
  async function finish(index=0) {
    writes[index].resolve({...writes[index].fields,version:"v"+index});await settle();
  }
  await render();await fill("node1");
  return {...ui,alias,form,render,fill,finish,click,writes,calls,hostState};
}

test("editing a host retains its alias and version when a cloud command is pasted",async t=>{
  const ui=await profileDesk(t);
  ui.form().fire("submit");await settle();await ui.finish();
  ui.find("aria-label","编辑 SSH 主机 node1").fire("click");await settle();
  assert.equal(ui.alias().value,"node1");
  assert.ok(ui.alias().disabled);
  ui.find("aria-label","粘贴 SSH 连接信息").value="Host external\nHostName 2001:db8::7\nUser test\nProxyJump relay\nPort 2626";
  await ui.click("填入表单");
  ui.form().fire("submit");await settle();
  assert.equal(ui.writes[1].version,"v0");
  assert.deepEqual(ui.writes[1].fields,{alias:"node1",hostName:"2001:db8::7",port:2626,user:"test",note:"",proxyJump:"relay"});
  await ui.finish(1);
  assert.ok(!ui.alias());
  assert.match(ui.box.textContent,/经 relay/);
  assert.equal(ui.calls.includes("drop-ssh"),false);
  assert.equal(ui.calls.includes("ssh-identity"),false);
});

test("a saved host stays unconfirmed until a fresh list matches both its alias and version",async t=>{
  let next;
  const ui=await profileDesk(t,items=>next ? next(items) : {items});
  ui.form().fire("submit");await settle();
  next=()=>({items:[]});
  await ui.finish();
  assert.match(ui.box.textContent,/node1.*保存回执/);
  assert.doesNotMatch(ui.box.textContent,/尚未配置 SSH/);
  assert.equal(ui.alias().value,"node1");
  ui.form().fire("submit");await settle();
  assert.equal(ui.writes.length,1);
  const before=ui.calls.length;
  for (const change of [{alias:"another"},{version:"v1"}]) {
    next=([row])=>({items:[{...row,...change}]});
    await ui.click("重新读取主机");
    assert.match(ui.box.textContent,/保存回执/);
  }
  next=null;
  await ui.click("重新读取主机");
  assert.deepEqual(ui.calls.slice(before),["ssh-hosts","ssh-hosts","ssh-hosts"]);
  assert.ok(ui.find("data-ssh-auth-trigger","node1"));
  assert.doesNotMatch(ui.box.textContent,/保存回执/);
  await ui.click("添加 SSH 主机");
  assert.equal(ui.alias().value,"");
});

test("a failed read after a save preserves the draft and a later read cannot erase newer edits",async t=>{
  const pending=Promise.withResolvers();
  let retry=false;
  const ui=await profileDesk(t,items=>{
    if (!items.length) return {items};
    if (!retry) throw Error("清单不可用");
    return pending.promise.then(()=>({items}));
  });
  ui.form().fire("submit");await settle();await ui.render(null);
  await ui.finish();await ui.render();
  assert.match(ui.box.textContent,/node1.*保存回执.*清单不可用/);
  assert.equal(ui.alias().value,"node1");
  retry=true;
  await ui.click("重新读取主机");
  assert.match(ui.box.textContent,/正在核对 node1/);
  ui.alias().fire("input",{target:{value:"node2"}});await settle();
  pending.resolve();await settle();
  assert.equal(ui.alias().value,"node2");
  assert.equal(ui.writes.length,1);
  assert.doesNotMatch(ui.box.textContent,/保存回执|清单不可用/);
});

test("leaving and returning while an SSH profile is saving joins the same write and refreshes only hosts",async t=>{
  const ui=await profileDesk(t);
  ui.form().fire("submit");ui.form().fire("submit");await settle();
  assert.equal(ui.writes.length,1);
  await ui.render(null);await ui.render();
  assert.match(ui.box.textContent,/正在保存 SSH 主机/);
  assert.equal(ui.alias().value,"node1");
  assert.ok(ui.alias().disabled);
  ui.form().fire("submit");await settle();
  assert.equal(ui.writes.length,1);
  const before=ui.calls.length;
  await ui.finish();
  assert.deepEqual(ui.calls.slice(before),["ssh-hosts"]);
  assert.ok(!ui.alias());
  assert.ok(ui.find("data-ssh-auth-trigger","node1"));
  await ui.render(null);await ui.render();
  assert.equal(ui.writes.length,1);
  assert.ok(!ui.alias());
});

test("a failed SSH save while away leaves an editable draft with a retryable error",async t=>{
  const ui=await profileDesk(t);
  ui.form().fire("submit");await settle();await ui.render(null);
  ui.writes[0].resolve({version:"invalid"});await settle();
  await ui.render();
  assert.match(ui.box.textContent,/回执不符/);
  assert.equal(ui.alias().value,"node1");
  assert.ok(!ui.alias().disabled);
  ui.form().fire("submit");await settle();
  assert.equal(ui.writes.length,2);
  await ui.finish(1);
  assert.doesNotMatch(ui.box.textContent,/回执不符/);
  assert.ok(!ui.alias());
});

test("a retired SSH save neither refreshes an old project nor takes over a new session draft",async t=>{
  const ui=await profileDesk(t);
  ui.form().fire("submit");await settle();
  await ui.render("different");
  assert.ok(!ui.alias());
  await ui.fill("node2");
  const before=ui.calls.length;
  await ui.finish();
  assert.equal(ui.calls.length,before);
  assert.equal(ui.alias().value,"node2");
  await ui.render(null);await ui.render("different");
  assert.equal(ui.alias().value,"node2");
  assert.doesNotMatch(JSON.stringify(ui.hostState),/password|secret|auth|ticket/);
});

test("a confirmed SSH save while away never starts a background read or restores the old draft",async t=>{
  const ui=await profileDesk(t);
  ui.form().fire("submit");await settle();await ui.render(null);
  const before=ui.calls.length;
  await ui.finish();
  assert.equal(ui.calls.length,before);
  await ui.render();
  assert.ok(!ui.alias());
  assert.ok(ui.find("data-ssh-auth-trigger","node1"));
});

test("a new host view cannot inherit in-flight writes after a project role change",async t=>{
  const ui=await profileDesk(t);
  ui.form().fire("submit");await settle();
  await ui.render("c",{project:{id:"p",role:"editor"}});
  assert.ok(!ui.alias());
  await ui.fill("node2");
  ui.writes[0].reject(Error("old owner failure"));await settle();
  assert.equal(ui.alias().value,"node2");
  assert.doesNotMatch(ui.box.textContent,/old owner/);
});
