import assert from "node:assert/strict";
import test from "node:test";
import { createHash } from "node:crypto";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{OpenTicketsPanel}] = await loadShell("components/git-and-tickets-open.js");
const options = {types:[{id:"usage",label:"使用咨询"},{id:"proposal",label:"新建议"}],
  maxFiles:1, maxFileBytes:3, maxTitle:16, maxContent:40};
const file = {name:"raw.txt",size:3,sha256:createHash("sha256").update("abc").digest("hex")};
const ticket = {id:"a".repeat(32), intent:"b".repeat(32), seq:42, type:"usage", title:"原始工单", content:"原始说明",
  status:"closed", unread:true, attachments:[file]};
const message = {id:"c".repeat(32),role:"admin",status:"closed",content:"审核结果",attachments:[file]};
const pending = {...ticket,id:null,intent:"d".repeat(32),seq:null,title:"尚未送达",status:"pending",unread:false};
const sent = {id:"e".repeat(32),seq:49}, reply = {id:"f".repeat(32),role:"user",status:"open",content:"用户补充",attachments:[]};
const settle = async () => { await tick(); await tick(); };

async function setup(t, handlers={}, props={}) {
  const {root,box,find} = mount(t);
  const calls = [];
  const api = {
    options:()=>options, list:()=>[ticket], thread:()=>({status:"closed",messages:[message]}),
    seen:({last})=>({seen:last}), prepare:({intent})=>({intent}), send:()=>sent, reply:()=>({id:reply.id}), ...handlers
  };
  const request = async (method,args) => {
    const op=method.replace(/^ticket-/,"");
    calls.push([op,args]);
    assert.equal(method,"ticket-"+op);
    return api[op](args);
  };
  const render = async patch => {
    root.render(h(OpenTicketsPanel,{project:{id:"p"},writable:true,request,...props,...patch}));
    await settle();
  };
  const button = text => box.all().find(el=>el.tagName==="BUTTON" && el.textContent.includes(text));
  const field = label => find("aria-label",label);
  const click = async text => { const b=button(text);assert.ok(b,text); b.fire("click");await settle(); };
  const fill = async (label,value) => {
    const el=field(label); assert.ok(el,label); el.value=value;
    el.fire(el.attrs.role==="combobox"?"change":"input");
    await settle();
  };
  const submit = async (repeat=false) => {
    const form=box.all().find(el=>el.tagName==="FORM");
    const fire=form.events.submit;
    fire({preventDefault(){}});
    if(repeat) fire({preventDefault(){}});
    await settle();
  };
  const draft = async () => {
    await click("新建工单");
    await fill("工单标题","  标题  ");
    await fill("工单详细说明","  复现说明  ");
  };
  await render();
  return {api,render,box,button,click,field,fill,draft,submit,find,log:op=>calls.filter(([k])=>k===op).map(([,v])=>v)};
}

test("the advertised type, limits and encoded files are prepared once, then the acknowledged thread opens", async t=>{
  let stored;
  const v=await setup(t,{
    prepare:a=>{stored=a;return {intent:a.intent};},
    list:()=>stored?[{...stored.draft,...sent,intent:stored.intent,status:"open",attachments:[file]}]:[],
    thread:()=>({status:"open",messages:[]})
  });
  await v.draft();
  await v.fill("工单类型","proposal");
  const upload=v.field("工单附件");
  upload.fire(upload.events.change ? "change" : "input",{target:{files:[new File(["abc"],file.name)]}});
  await settle();
  await v.submit(true);
  assert.equal(v.log("prepare").length,1);
  assert.match(stored.intent,/^[a-f0-9]{32}$/);
  assert.deepEqual(stored.draft,{type:"proposal",title:"标题",content:"复现说明",attachments:[{name:file.name,data:"YWJj"}]});
  assert.deepEqual(v.log("send"),[{project:"p",intent:stored.intent}]);
  assert.deepEqual(v.log("thread"),[{project:"p",receipt:sent.id}]);
  assert.match(v.box.textContent,/#49.*标题.*复现说明/);
  assert.equal(v.field("工单标题"),undefined);
});

test("an invalid preparation cannot send or clear the draft and an unchanged retry reuses its intent", async t=>{
  const v=await setup(t,{prepare:()=>({intent:pending.intent})});
  await v.draft();
  await v.submit();
  assert.equal(v.log("send").length,0);
  assert.ok(v.find("role","alert"));
  assert.equal(v.field("工单标题").value.trim(),"标题");
  await v.submit();
  assert.equal(v.log("prepare")[0].intent,v.log("prepare")[1].intent);
  await v.fill("工单标题","另一请求");
  await v.submit();
  assert.notEqual(v.log("prepare")[1].intent,v.log("prepare")[2].intent);
});

test("delivery failure preserves the durable outbox entry and only retries send with the same intent", async t=>{
  let item;
  const v=await setup(t,{
    prepare:({intent,draft})=>{item={...pending,...draft,intent};return {intent};},
    list:()=>item?[item]:[], send:()=>{throw Error("回执丢失");},
  });
  await v.draft();
  await v.submit();
  assert.match(v.box.textContent,/回执丢失/);
  assert.match(v.box.textContent,/待投递/);
  assert.equal(v.field("工单标题"),undefined);
  v.api.send=()=>{item={...item,...sent,status:"open"};return sent;};
  await v.click("重试投递");
  assert.equal(v.log("prepare").length,1);
  assert.deepEqual(v.log("send"),Array(2).fill({project:"p",intent:item.intent}));
  assert.equal(v.log("thread")[0].receipt,sent.id);
});

test("pending status filter, invalid acknowledgement, and refresh failure never replay an accepted send", async t=>{
  const v=await setup(t,{list:()=>[pending,ticket],send:()=>({id:"bad"})});
  await v.fill("工单状态筛选","pending");
  assert.doesNotMatch(v.box.textContent,/原始工单/);
  await v.click("重试投递");
  assert.match(v.box.textContent,/回执/);
  assert.equal(v.log("thread").length,0);
  v.api.send=()=>sent;
  v.api.list=()=>{throw Error("暂时离线");};
  await v.click("重试投递");
  assert.match(v.box.textContent,/暂时离线/);
  assert.equal(v.button("重试投递"),undefined);
  v.api.list=()=>[{...pending,...sent,status:"open"}];
  await v.click("刷新");
  assert.equal(v.log("send").length,2);
  assert.match(v.box.textContent,/尚未送达/);
});

test("actual messages and attachments are visible, read marking follows rendering, and closed tickets may reopen", async t=>{
  const v=await setup(t);
  assert.match(v.box.textContent,/未读/);
  await v.click("查看会话");
  assert.match(v.box.textContent,/#42.*原始工单.*原始说明.*审核结果/);
  assert.match(v.box.textContent,/重新开启/);
  assert.equal(v.box.all().filter(n=>n.tagName==="BUTTON" && n.textContent.includes(file.name)).length,2);
  assert.deepEqual(v.log("seen"),[{project:"p",receipt:ticket.id,last:message.id}]);
  await v.fill("工单补充回复","用户补充");
  v.api.thread=()=>({status:"open",messages:[message,reply]});
  await v.submit(true);
  assert.equal(v.log("reply").length,1);
  assert.equal(v.log("reply")[0].receipt,ticket.id);
  assert.equal(v.log("reply")[0].content,"用户补充");
  assert.match(v.box.textContent,/原始说明.*审核结果.*用户补充/);
  assert.doesNotMatch(v.box.textContent,/重新开启/);
  assert.equal(v.log("thread").length,2);
});

test("an uncertain reply retains text and intent, and retrying a failed follow-up read does not replay it", async t=>{
  const v=await setup(t,{reply:()=>({})});
  await v.click("查看会话");
  await v.fill("工单补充回复","用户补充");
  await v.submit();
  assert.equal(v.field("工单补充回复").value,"用户补充");
  assert.match(v.box.textContent,/回执/);
  v.api.reply=()=>({id:reply.id});
  v.api.thread=()=>{throw Error("读取失败");};
  await v.submit();
  assert.equal(v.log("reply")[1].intent,v.log("reply")[0].intent);
  assert.match(v.box.textContent,/读取失败/);
  v.api.thread=()=>({status:"open",messages:[message,reply]});
  await v.click("刷新");
  assert.equal(v.log("reply").length,2);
  assert.match(v.box.textContent,/用户补充/);
});

test("a delayed list or thread from a previous project cannot replace the current project", async t=>{
  const delayed=Promise.withResolvers(), detail=Promise.withResolvers();
  const v=await setup(t,{list:({project})=>project==="p"?delayed.promise:[{...ticket,title:project}],thread:()=>detail.promise});
  await v.render({project:{id:"next"}});
  delayed.resolve([ticket]); await settle();
  assert.doesNotMatch(v.box.textContent,/原始工单/);
  await v.click("查看会话");
  await v.render({project:{id:"later"}});
  detail.resolve({status:"closed",messages:[message]});await settle();
  assert.match(v.box.textContent,/later/);
  assert.doesNotMatch(v.box.textContent,/审核结果/);
  assert.equal(v.log("seen").length,0);
});

test("losing write access before prepare completes prevents delivery and marking messages read", async t=>{
  const delayed=Promise.withResolvers();
  const v=await setup(t,{prepare:()=>delayed.promise});
  await v.draft();
  await v.submit();
  await v.render({writable:false});
  delayed.resolve({intent:v.log("prepare")[0].intent}); await settle();
  assert.equal(v.log("send").length,0);
  assert.equal(v.button("新建工单"),undefined);
  await v.click("查看会话");
  assert.match(v.box.textContent,/审核结果/);
  assert.equal(v.field("工单补充回复"),undefined);
  assert.equal(v.log("seen").length,0);
});

test("a failed list is not an empty list, and failed settings can be retried while existing tickets remain readable", async t=>{
  const v=await setup(t,{list:()=>({}),options:()=>null});
  assert.ok(v.find("role","alert"));
  assert.doesNotMatch(v.box.textContent,/暂无工单/);
  v.api.list=()=>[ticket];
  await v.click("刷新");
  assert.match(v.box.textContent,/原始工单/);
  assert.equal(v.button("新建工单"),undefined);
  v.api.options=()=>options;
  await v.click("刷新");
  assert.ok(v.button("新建工单"));
  assert.equal(v.find("role","alert"),undefined);
});

test("no selected project cannot create tickets, and a selected reader can only inspect", async t=>{
  const v=await setup(t,{}, {project:null,projects:[{id:"a",role:"reader",title:"A"}]});
  assert.equal(v.button("新建工单"),undefined);
  await v.fill("选择工单所属工程","a");
  assert.equal(v.log("list")[0].project,"a");
  assert.equal(v.button("新建工单"),undefined);
  assert.match(v.box.textContent,/原始工单/);
});

test("the server's current attachment and title limits prevent an oversized preparation", async t=>{
  const v=await setup(t);
  await v.draft();
  await v.fill("工单标题","x".repeat(options.maxTitle+1));
  await v.submit();
  assert.equal(v.log("prepare").length,0);
  assert.ok(v.find("role","alert"));
  await v.fill("工单标题","标题");
  const upload=v.field("工单附件");
  upload.fire(upload.events.change ? "change" : "input",{target:{files:[new File(["large"],"data.bin")]}});
  await settle();
  assert.match(v.box.textContent,/附件/);
  assert.equal(v.log("prepare").length,0);
});

test("new and reply drafts follow their own ticket even when a thread is visited mid-edit", async t=>{
  const v=await setup(t);
  await v.draft();
  await v.click("查看会话");
  assert.equal(v.field("工单补充回复").value,"");
  await v.fill("工单补充回复","回复草稿");
  await v.click("返回列表");
  await v.click("新建工单");
  assert.equal(v.field("工单标题").value.trim(),"标题");
  await v.click("收起");
  await v.click("查看会话");
  assert.equal(v.field("工单补充回复").value,"回复草稿");
});

test("a corrupt attachment never reaches the download and reply files are scoped to their message", async t=>{
  const bad=()=>({...file,data:"ZGVm"});
  const v=await setup(t,{file:bad,"reply-file":bad});
  await v.click("查看会话");
  const downloads=()=>v.box.all().filter(n=>n.tagName==="BUTTON" && n.textContent.includes(file.name));
  downloads()[0].fire("click");
  await t.waitFor(()=>assert.match(v.box.textContent,/附件内容/));
  assert.deepEqual(v.log("file"),[{project:"p",receipt:ticket.id,index:0}]);
  downloads()[1].fire("click");
  await settle();
  assert.deepEqual(v.log("reply-file"),[{project:"p",receipt:ticket.id,reply:message.id,index:0}]);
});

test("overlapping refreshes only accept the latest settings and records", async t=>{
  const old=Promise.withResolvers(), config=Promise.withResolvers();
  const v=await setup(t,{list:()=>old.promise,options:()=>config.promise});
  v.api.list=()=>[ticket];
  v.api.options=()=>options;
  await v.click("刷新");
  old.resolve([]);config.reject(Error("过期结果"));
  await settle();
  assert.match(v.box.textContent,/原始工单/);
  assert.ok(v.button("新建工单"));
  assert.doesNotMatch(v.box.textContent,/过期结果/);
});

test("reply with attachments alone and reject a refreshed thread missing the recorded reply", async t=>{
  const v=await setup(t);
  await v.click("查看会话");
  const el=v.field("工单附件");
  el.fire(el.events.change ? "change":"input",{target:{files:[new File(["abc"],file.name)]}});
  await settle();
  await v.submit();
  assert.deepEqual(v.log("reply")[0].attachments,[{name:file.name,data:"YWJj"}]);
  assert.match(v.box.textContent,/尚未读到/);
  assert.equal(v.field("工单补充回复"),undefined);
  v.api.thread=()=>({status:"open",messages:[message,{...reply,content:"",attachments:[file]}]});
  await v.click("刷新");
  assert.equal(v.log("reply").length,1);
  assert.ok(v.field("工单补充回复"));
});

test("empty preparation and reply responses yield contextual errors and preserve exact text", async t=>{
  const v=await setup(t,{prepare:()=>null,reply:()=>null});
  await v.draft();
  await v.submit();
  assert.match(v.box.textContent,/工单准备回执不符/);
  assert.equal(v.field("工单标题").value.trim(),"标题");
  assert.equal(v.log("send").length,0);
  await v.click("查看会话");
  await v.fill("工单补充回复","未提交");
  await v.submit();
  assert.match(v.box.textContent,/未收到有效回复回执/);
  assert.equal(v.field("工单补充回复").value,"未提交");
});

test("a changed row cannot be opened with the prior identifier or sequence", async t=>{
  const v=await setup(t);
  v.api.list=()=>[{...ticket,seq:43}];
  await v.click("查看会话");
  assert.match(v.box.textContent,/核对工单回执/);
  assert.equal(v.log("thread").length,0);
  await v.click("返回列表");
  await v.click("查看会话");
  assert.match(v.box.textContent,/#43/);
});

test("a rejected read receipt shows an explicit error and a refresh retries it after rendering", async t=>{
  const v=await setup(t,{seen:()=>({seen:ticket.id})});
  await v.click("查看会话");
  assert.match(v.box.textContent,/未能确认工单已读状态/);
  v.api.seen=({last})=>({seen:last});
  await v.click("刷新");
  assert.equal(v.log("seen").length,2);
  assert.doesNotMatch(v.box.textContent,/未能确认工单已读状态/);
});

async function addFile(v) {
  const input=v.field("工单附件");
  input.fire(input.events.change?"change":"input",{target:{files:[new File(["abc"], file.name)]}});
  await settle();
}

test("same-project write suspension keeps draft, file and intent while invalidating the original confirmation", async t=>{
  const before=Promise.withResolvers(), later=Promise.withResolvers();
  const v=await setup(t,{prepare:()=>before.promise});
  await v.draft();
  await addFile(v);
  await v.submit();
  const first=v.log("prepare")[0];
  await v.render({writable:false});
  assert.equal(v.field("工单标题"),undefined);
  assert.doesNotMatch(v.box.textContent,/复现说明|raw.txt/);
  await v.render({writable:true});
  assert.equal(v.field("工单标题")?.value.trim(),"标题");
  assert.equal(v.field("工单详细说明").value.trim(),"复现说明");
  assert.match(v.box.textContent,/raw.txt/);
  v.api.prepare=()=>later.promise;
  await v.submit();
  assert.deepEqual(v.log("prepare")[1],first);
  before.resolve({intent:first.intent});
  await settle();
  assert.equal(v.log("send").length,0);
  later.resolve({intent:"invalid"});
  await settle();
  assert.match(v.box.textContent,/准备回执/);
  await v.render({project:{id:"other"}});
  await v.click("新建工单");
  assert.equal(v.field("工单标题").value,"");
  assert.doesNotMatch(v.box.textContent,/raw.txt/);
});

test("temporary read-only access preserves an unsent reply and ignores delayed delivery and stale options", async t=>{
  const before=Promise.withResolvers(), late=Promise.withResolvers();
  const v=await setup(t,{reply:()=>before.promise});
  await v.click("查看会话");
  await v.fill("工单补充回复","未发出的草稿");
  await addFile(v);
  await v.submit();
  await v.render({writable:false});
  assert.equal(v.field("工单补充回复"),undefined);
  v.api.options=()=>late.promise;
  await v.render({writable:true});
  await v.render({writable:false});
  v.api.options=()=>options;
  await v.render({writable:true});
  before.resolve({id:reply.id});late.reject(Error("过期配置"));
  await settle();
  assert.equal(v.field("工单补充回复")?.value,"未发出的草稿");
  assert.ok(v.button("移除"));
  assert.doesNotMatch(v.box.textContent,/已收到回复回执|过期配置/);
  assert.equal(v.log("reply").length,1);
});

test("a refreshed server policy can revoke a draft type without discarding the draft or silently changing its type", async t=>{
  const v=await setup(t);
  await v.draft();
  await v.fill("工单类型","proposal");
  v.api.options=()=>({...options,types:[options.types[0]]});
  await v.click("刷新");
  await v.submit();
  assert.equal(v.log("prepare").length,0);
  assert.match(v.box.textContent,/重新选择工单类型/);
  assert.equal(v.field("工单详细说明").value.trim(),"复现说明");
});

test("a thread request that completes after rights return cannot replace an active new draft", async t=>{
  const delayed=Promise.withResolvers();
  const v=await setup(t,{thread:()=>delayed.promise});
  await v.click("查看会话");
  await v.render({writable:false});
  v.api.thread=()=>({status:"closed",messages:[message]});
  await v.render({writable:true});
  if(v.button("返回列表")) await v.click("返回列表");
  await v.draft();
  delayed.resolve({status:"closed",messages:[message]});
  await settle();
  assert.equal(v.field("工单标题").value.trim(),"标题");
  assert.doesNotMatch(v.box.textContent,/审核结果/);
});
