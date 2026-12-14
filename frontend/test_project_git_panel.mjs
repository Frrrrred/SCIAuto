import test from "node:test";
import assert from "node:assert/strict";
import {loadShell,mount,tick,h} from "./tests/shell_dom.mjs";

const [{OpenGitPanel}] = await loadShell("components/git-and-tickets-open.js");
const hash = "a".repeat(40), base = "b".repeat(40), anchor = "c".repeat(64);
const commit = {hash,parents:[base],author:"Ada",date:"2026-01-04",refs:["refs/tags/v1"],message:"review notes"};
const snap = {id:"d".repeat(64),created:"2026-01-04 10:30:00"};
const next = {id:"e".repeat(64),created:"2026-02-05 12:45:00"};
const path = "src/实验.md";
const page = (patch={}) => ({repo:true,head:{branch:"topic",hash},state:null,
  changes:[{path,xy:" M",from:null}],branches:[{ref:"refs/heads/topic",hash}],
  commits:[commit],hasMore:false,anchor,...patch});
const patch = {before:{kind:"text",text:"original\n"},after:{kind:"text",text:"edited\n"},
  diff:{added:1,removed:1,lines:[{type:"del",text:"original",ending:"\n"},{type:"add",text:"edited",ending:"\n"}]}};
const settle = async()=>{await tick();await tick();};

async function panel(t,handlers={},props={}) {
  const {root,box,find}=mount(t), calls=[];
  const api={
    "git-view":()=>page(), "git-snapshots":()=>[snap],
    "git-capture":()=>({id:next.id}),
    "git-commit-version":b=>b.path ? patch : {revision:b.revision,base,paths:[path]},
    "git-compare":b=>b.path ? patch : {paths:[path],base},
    ...handlers,
  };
  const request=async(op,body)=>{calls.push({op,body});return api[op](body);};
  const render=async values=>{
    root.render(h(OpenGitPanel,{project:{id:"p"},session:{id:"chat"},writable:true,request,...props,...values}));
    await settle();
  };
  const field=label=>find("aria-label",label);
  const button=label=>field(label)||box.all().find(el=>el.tagName==="BUTTON" && el.textContent.includes(label));
  const click=async label=>{assert.ok(button(label),label+" in "+box.textContent);button(label).fire("click");await settle();};
  const choose=async(label,value)=>{
    await click(label);
    const choice=find("data-option-value",value);
    assert.ok(choice,"missing option "+value);
    choice.fire("click");
    await settle();
  };
  const filter=async value=>{const input=field("筛选 Git 变更文件");input.value=value;input.fire("input");await settle();};
  await render();
  return {box,find,render,api,field,button,click,choose,filter,log:op=>calls.filter(c=>c.op===op).map(c=>c.body)};
}

test("Git topology reflects real checkout, operation, upstream status and session timestamp",async t=>{
  const v=await panel(t,{"git-view":()=>page({state:"rebase",head:{branch:"topic",upstream:"refs/remotes/origin/topic",ahead:3,behind:2}})});
  assert.deepEqual(v.log("git-view"),[{project:"p",scope:"auto",skip:0,anchor:""}]);
  assert.match(v.box.textContent,/变基/);
  assert.match(v.box.textContent,/origin\/topic.*领先 3.*落后 2/);
  assert.match(v.box.textContent,/2026-01-04 10:30:00 UTC/);
  v.api["git-view"]=()=>page({head:{branch:null,hash},commits:[],changes:[]});
  await v.click("刷新 Git");
  assert.match(v.box.textContent,/aaaaaaaa/);
  assert.match(v.box.textContent,/工作区干净/);
  assert.match(v.box.textContent,/尚无提交/);
});

test("tree preserves nested folders, rename sources, conflicts and exact status without invented flags",async t=>{
  const changes=[{path,xy:"R ",from:"OLD/file.md"},{path:"src/lib/a",xy:"??"},{path:"src/lib/b",xy:"D "},
    {path:"src/merged",xy:"UU"},{path:"src/sibling",xy:" M"},{path:"z",xy:"??"},{path:"src",xy:"D "}];
  const v=await panel(t,{"git-view":()=>page({changes})});
  await v.click("树状视图");
  assert.deepEqual(v.box.all().filter(n=>n.tagName==="SUMMARY").map(n=>n.textContent),["src","lib"]);
  assert.ok(v.find("data-path","src"));
  assert.match(v.box.textContent,/合并冲突 \(1\)/);
  assert.equal(v.find("data-path","src/lib/a").textContent.endsWith("??"),true);
  await v.filter(" old/ ");
  assert.match(v.box.textContent,/OLD\/file.md → src\/实验.md/);
  assert.doesNotMatch(v.box.textContent,/src\/merged/);
  await v.filter("none-found");
  assert.match(v.box.textContent,/没有匹配/);
  v.api["git-view"]=()=>page();
  await v.click("刷新 Git");
  assert.ok(v.find("data-path",path));
});

test("commit inspection discovers paths lazily, then displays both sides of the patch",async t=>{
  const v=await panel(t);
  await v.click("review notes");
  assert.match(v.box.textContent,/Ada.*v1/);
  assert.equal(v.log("git-commit-version").length,0);
  await v.click("查看提交补丁");
  assert.deepEqual(v.log("git-commit-version"),[{project:"p",chat:"chat",revision:hash,path:""}]);
  await v.click(path);
  assert.deepEqual(v.log("git-commit-version").at(-1),{project:"p",chat:"chat",revision:hash,path});
  assert.match(v.box.textContent,/新增 1.*删除 1/);
  assert.match(v.box.textContent,/original.*edited/s);
  await v.click(path);
  assert.doesNotMatch(v.box.textContent,/original/);
  await v.click("收起提交补丁");
  await v.click("review notes");
  assert.doesNotMatch(v.box.textContent,/Ada/);
});

test("an unrelated revision or a malformed patch cannot be presented as the requested commit",async t=>{
  const v=await panel(t,{"git-commit-version":()=>({revision:base,paths:["other.txt"]})});
  await v.click("review notes");
  await v.click("查看提交补丁");
  assert.match(v.box.textContent,/提交.*不符/);
  assert.doesNotMatch(v.box.textContent,/other.txt/);
  v.api["git-commit-version"]=b=>b.path?{after:{kind:"text",text:"misleading"}}:{revision:hash,paths:[path]};
  await v.click("重试");
  await v.click(path);
  assert.match(v.box.textContent,/补丁.*不完整/);
  assert.doesNotMatch(v.box.textContent,/misleading/);
});

test("snapshot comparison uses immutable ids and handles binary notices and empty file lists",async t=>{
  const v=await panel(t,{"git-snapshots":()=>[next,snap],
    "git-compare":b=>b.left ? {paths:[]} : b.path ? {before:{kind:"missing"},after:{kind:"binary",size:3},notice:"二进制文件，仅显示版本摘要"} : {paths:[path]}});
  await v.choose("查看快照",next.id);
  await v.click(path);
  assert.deepEqual(v.log("git-compare").at(-1),{project:"p",chat:"chat",right:next.id,left:"",path});
  assert.match(v.box.textContent,/二进制文件/);
  await v.choose("比较基准",snap.id);
  assert.deepEqual(v.log("git-compare").at(-1),{project:"p",chat:"chat",right:next.id,left:snap.id,path:""});
  assert.match(v.box.textContent,/没有变更文件/);
  assert.doesNotMatch(v.box.textContent,/二进制文件/);
});

test("appending validates the page anchor and keeps the first page changes",async t=>{
  const second={...commit,hash:base,message:"older"};
  const v=await panel(t,{"git-view":b=>b.skip?page({anchor:"other",commits:[second],changes:[]}):page({hasMore:true})});
  await v.click("加载更多提交");
  assert.deepEqual(v.log("git-view").at(-1),{project:"p",scope:"auto",anchor,skip:1});
  assert.match(v.box.textContent,/刷新/);
  assert.doesNotMatch(v.box.textContent,/older/);
  v.api["git-view"]=()=>page({commits:[second],changes:[]});
  const load=v.button("加载更多提交");
  load.fire("click");load.fire("click");
  await settle();
  assert.equal(v.log("git-view").length,3);
  assert.match(v.box.textContent,/older/);
  assert.ok(v.find("data-path",path));
  assert.equal(v.button("加载更多提交"),undefined);
});

test("scope switches ignore delayed pages and a removed branch can return to the current branch",async t=>{
  const slow=Promise.withResolvers();
  const v=await panel(t,{"git-view":b=>b.skip ? slow.promise : page({hasMore:true})});
  await v.click("加载更多提交");
  await v.choose("Git 历史范围","all");
  assert.equal(v.log("git-view").at(-1).scope,"all");
  slow.resolve(page({commits:[{...commit,hash:base,message:"stale commit"}]}));
  await settle();
  assert.doesNotMatch(v.box.textContent,/stale commit/);
  v.api["git-view"]=b=>{if(b.scope!=="auto") throw Error("本地分支已删除");return page();};
  await v.choose("Git 历史范围","refs/heads/topic");
  assert.match(v.box.textContent,/分支已删除/);
  await v.click("返回当前分支");
  assert.equal(v.log("git-view").at(-1).scope,"auto");
  assert.match(v.box.textContent,/review notes/);
});

test("old sessions and projects cannot replace snapshot lists or publish late errors",async t=>{
  const first=Promise.withResolvers();
  const v=await panel(t,{"git-snapshots":b=>b.chat==="chat"?first.promise:[next]});
  await v.render({session:{id:"new"}});
  assert.deepEqual(v.log("git-snapshots").at(-1),{project:"p",chat:"new"});
  assert.match(v.box.textContent,/2026-02-05/);
  first.resolve([snap]);await settle();
  assert.doesNotMatch(v.box.textContent,/2026-01-04 10/);
  const slow=Promise.withResolvers();
  v.api["git-view"]=b=>b.project==="old"?slow.promise:{repo:false};
  await v.render({project:{id:"old"}});
  await v.render({project:{id:"new"}});
  slow.reject(Error("old error"));await settle();
  assert.doesNotMatch(v.box.textContent,/old error|review notes/);
  assert.match(v.box.textContent,/尚未初始化/);
});

test("snapshot failures do not mask history or get misrepresented as an empty repository", async t=>{
  const v=await panel(t,{"git-snapshots":()=>{throw Error("快照不可用");}});
  assert.match(v.box.textContent,/快照不可用/);
  assert.match(v.box.textContent,/review notes/);
  v.api["git-view"]=()=>{throw Error("读取超时");};
  await v.click("刷新 Git");
  assert.match(v.box.textContent,/读取超时/);
  assert.doesNotMatch(v.box.textContent,/尚未初始化|review notes/);
});

test("invalid pages are not reported as clean worktrees",async t=>{
  const v=await panel(t);
  for(const result of [null,page({changes:null}),page({changes:[{path}]}),page({commits:[null]}),page({hasMore:true,anchor:""})]){
    v.api["git-view"]=()=>result;
    await v.click("刷新 Git");
    assert.ok(v.find("role","alert"));
    assert.doesNotMatch(v.box.textContent,/工作区干净|尚未初始化/);
  }
});

test("capturing coalesces double clicks and verifies the saved id against the refreshed list",async t=>{
  let saved=false;
  const v=await panel(t,{"git-snapshots":()=>saved?[next,snap]:[snap],"git-capture":()=>{saved=true;return {id:next.id};}});
  const capture=v.button("存快照");
  capture.fire("click");capture.fire("click");await settle();
  assert.deepEqual(v.log("git-capture"),[{project:"p",chat:"chat"}]);
  assert.match(v.box.textContent,/已保存/);
  assert.match(v.box.textContent,/2026-02-05/);
  for(const ack of [null,{id:"a".repeat(64)}]){
    v.api["git-capture"]=()=>ack;
    await v.click("存快照");
    assert.ok(v.find("role","alert"));
    assert.doesNotMatch(v.box.textContent,/已保存/);
  }
});

test("read-only and missing chat modes refuse stale capture callbacks, still allowing history",async t=>{
  const v=await panel(t);
  const save=v.button("存快照").events.click;
  await v.render({writable:false});
  save({});await settle();
  assert.equal(v.log("git-capture").length,0);
  assert.equal(v.button("存快照"),undefined);
  await v.render({session:null});
  assert.match(v.box.textContent,/review notes/);
  assert.equal(v.button("存快照"),undefined);
  await v.click("review notes");
  assert.equal(v.button("查看提交补丁"),undefined);
  await v.render({project:null});
  assert.doesNotMatch(v.box.textContent,/review notes/);
});

test("duplicate history, invalid snapshot and malformed comparison pages show recoverable errors", async t=>{
  const v=await panel(t,{"git-view":()=>page({hasMore:true}),"git-snapshots":()=>[{id:snap.id}]});
  assert.match(v.box.textContent,/快照列表不完整/);
  await v.click("加载更多提交");
  assert.match(v.box.textContent,/重复/);
  assert.equal(v.box.all().filter(n=>n.attrs["data-commit"]===hash).length,1);
  v.api["git-snapshots"]=()=>[snap];
  v.api["git-compare"]=()=>({paths:[null]});
  await v.click("重试");
  await v.choose("查看快照",snap.id);
  assert.match(v.box.textContent,/变更文件列表不完整/);
  v.api["git-compare"]=b=>b.path ? {...patch,diff:{added:1,removed:-1}} : {paths:[path]};
  await v.click("重试");
  await v.click(path);
  assert.match(v.box.textContent,/补丁统计不完整/);
});

test("a delayed file reply cannot replace a different selection or display after the pane closes",async t=>{
  const pending=Promise.withResolvers();
  const v=await panel(t,{"git-commit-version":b=>b.path===path?pending.promise:b.path?patch:{revision:hash,paths:[path,"other.md"]}});
  await v.click("review notes");
  await v.click("查看提交补丁");
  await v.click(path);
  await v.click("other.md");
  pending.reject(Error("stale read"));
  await settle();
  assert.match(v.box.textContent,/edited/);
  assert.doesNotMatch(v.box.textContent,/stale read/);
});

test("an upstream removed by Git is reported and a late capture never reloads the old project",async t=>{
  const pending=Promise.withResolvers();
  const v=await panel(t,{"git-capture":()=>pending.promise,
    "git-view":()=>page({head:{branch:"topic",upstream:"refs/remotes/origin/topic",upstreamGone:true}})});
  assert.match(v.box.textContent,/origin\/topic 已移除/);
  await v.click("存快照");
  await v.render({project:{id:"other",role:"reader"}});
  pending.resolve({id:next.id});await settle();
  assert.equal(v.log("git-view").length,2);
  assert.equal(v.button("存快照"),undefined);
  assert.doesNotMatch(v.box.textContent,/已保存/);
});

test("a missing anchor on the first page cannot be used to fetch a second page",async t=>{
  const v=await panel(t,{"git-view":()=>page({hasMore:true,anchor:""}),"git-snapshots":()=>[]});
  assert.equal(v.button("加载更多提交"),undefined);
  assert.match(v.box.textContent,/分页标识/);
  v.api["git-view"]=()=>page({commits:[{...commit,parents:[base,hash],message:""}]});
  await v.click("刷新 Git");
  await v.click("(无提交说明)");
  assert.match(v.box.textContent,/Ada/);
  assert.equal(v.field("查看快照"),undefined);
});

test("a null revision receipt reports a contextual commit error and retry reads the original selection",async t=>{
  const v=await panel(t,{"git-commit-version":()=>null});
  await v.click("review notes");
  await v.click("查看提交补丁");
  assert.match(v.box.textContent,/提交版本不符/);
  v.api["git-commit-version"]=()=>({revision:hash,paths:[path]});
  await v.click("重试");
  assert.ok(v.button(path));
  const calls=v.log("git-commit-version");
  assert.equal(calls.length,2);
  assert.deepEqual(calls[0],calls[1]);
});
