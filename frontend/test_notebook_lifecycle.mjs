import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{InteractiveNotebookAndCleanSuite: Suite}] = await loadShell("workspaces/lab-suite.js");
const book = (source = "draft") => ({revision: 2, cells: [{id:"a",source}, {id:"b",source:"second"}]});
const done = args => ({...book(),revision:args.revision+1,events:[{id:args.intent,result:{status:"ok"}}]});

async function panel(t, request, writable = true, notebookDrafts) {
  const {root, box, find} = mount(t);
  const show = (id = "p") => root.render(h("div",null,h(Suite, {key:id, project:{id}, session:{id:"chat"}, request, writable, notebookDrafts})));
  const label = value => find("aria-label", value);
  const button = value => box.all().find(el => el.tagName === "BUTTON" && el.textContent === value);
  show();
  await tick();
  return {root, box, show, label, button};
}

test("two synchronous clicks run one batch, and stop prevents another cell even if the first finishes", async t => {
  const job = Promise.withResolvers(), requests = [];
  const {label} = await panel(t, async (_, {op, args}) => {
    if (op === "open") return book();
    requests.push([op,args]);
    if (requests.length === 1) await job.promise;
    return done(args);
  });
  const run = label("全部运行");
  run.fire("click");
  run.fire("click");
  await tick();
  assert.equal(requests.length,1);
  label("中断执行").fire("click");
  await tick();
  job.resolve();
  await tick();
  assert.deepEqual(requests.map(([op]) => op), ["run","stop"]);
  assert.equal(requests[1][1].intent,requests[0][1].intent);
  assert.ok(!label("中断执行"));
});

test("a project switch cannot enqueue the rest of an old batch or reuse its draft", async t => {
  const job = Promise.withResolvers(), requests = [];
  const {label,show} = await panel(t, async (_, {project,op,args}) => {
    if (op === "open") return book(project);
    requests.push([project,op,args.cell]);
    await job.promise;
    return done(args);
  });
  label("全部运行").fire("click");
  await tick();
  show("other");
  await tick();
  job.resolve();
  await tick();
  assert.equal(label("Notebook 单元 1 代码").value,"other");
  assert.deepEqual(requests,[["p","run","a"]]);
});

test("late notebook open cannot replace the more recent view", async t => {
  const first = Promise.withResolvers();
  let reads = 0;
  const {button,label} = await panel(t, async op => {
    if (op === "notebook") return ++reads === 1 ? first.promise : book("latest");
    return {items:[]};
  });
  button("数据清洗").fire("click");
  await tick();
  button("笔记本").fire("click");
  await tick();
  first.resolve(book("old"));
  await tick();
  assert.equal(label("Notebook 单元 1 代码").value,"latest");
});

test("editing before saving carries the latest acknowledged revision and renders server output", async t => {
  const sent = [];
  const {label,box} = await panel(t, async (_, {op,args}) => {
    if (op === "open") return book();
    sent.push([op,args]);
    return {...book("changed"),revision:args.revision+1,file:op==="save"?"study.ipynb":null};
  });
  label("Notebook 单元 1 代码").fire("input",{target:{value:"changed"}});
  await tick();
  label("保存 .ipynb").fire("click");
  await tick();
  assert.deepEqual(sent,[["edit",{revision:2,cell:"a",code:"changed"}],["save",{revision:3}]]);
  assert.match(box.textContent,/study.ipynb/);
});

async function refreshDraft(t, latest, afterAdd) {
  let current=book();
  const writes=[];
  const ui=await panel(t, async (api,{op,args})=>{
    if (api!=="notebook") return {items:[]};
    if (op==="open") return current;
    writes.push([op,args]);
    assert.equal(args.revision,current.revision);
    const cells=current.cells.map(c=>c.id===args.cell && op==="edit" ? {...c,source:args.code} : c);
    if (op==="add") cells.push({id:"new",source:args.code});
    current={cells,revision:current.revision+1};
    if (op==="add") await afterAdd?.();
    return current;
  },true,{current:{}});
  const type=async(n,code)=>{
    ui.label("Notebook 单元 "+n+" 代码").fire("input",{target:{value:code}});
    await tick();
  };
  await type(1,"mine");
  await type(2,"second draft");
  ui.button("数据清洗").fire("click");
  await tick();
  current=latest;
  ui.button("笔记本").fire("click");
  await tick();
  return {...ui,writes,type};
}

test("concurrent notebook edits require a choice before any implicit save, without discarding other cells",async t=>{
  const {label,box,button,writes}=await refreshDraft(t,{...book("remote version"),revision:3});
  assert.equal(label("Notebook 单元 1 代码").value,"mine");
  label("新增代码单元").fire("click");
  await tick();
  assert.deepEqual(writes,[]);
  assert.ok(label("全部运行").disabled);
  assert.match(box.textContent,/remote version/);
  button("使用最新内容").fire("click");
  await tick();
  assert.equal(label("Notebook 单元 1 代码").value,"remote version");
  label("新增代码单元").fire("click");
  await tick();
  assert.deepEqual(writes,[["edit",{cell:"b",code:"second draft",revision:3}],["add",{revision:4,code:""}]]);
});

test("merging a notebook conflict needs explicit confirmation and does not itself write",async t=>{
  const {label,button,writes,type}=await refreshDraft(t,{...book("remote"),revision:3});
  await type(1,"mine + remote");
  assert.ok(label("保存 .ipynb").disabled);
  button("保留本地草稿").fire("click");
  await tick();
  assert.deepEqual(writes,[]);
  label("保存 .ipynb").fire("click");
  await tick();
  assert.deepEqual(writes,[["edit",{revision:3,cell:"a",code:"mine + remote"}],
    ["edit",{revision:4,cell:"b",code:"second draft"}],["save",{revision:5}]]);
});

test("a remotely removed notebook cell can be recovered without auto-saving other drafts",async t=>{
  const {label,button,writes,box}=await refreshDraft(t,{cells:book().cells.slice(1),revision:3});
  assert.ok(label("全部运行").disabled);
  assert.match(box.textContent,/mine/);
  button("恢复为新单元").fire("click");
  await tick();
  assert.deepEqual(writes,[["add",{revision:3,code:"mine"}]]);
  assert.equal(label("Notebook 单元 1 代码").value,"second draft");
  assert.equal(label("Notebook 单元 2 代码").value,"mine");
  assert.ok(!label("全部运行").disabled);
});

test("a lost restoration receipt offers only newly matching cells for review without repeating the add",async t=>{
  const latest={revision:3,cells:[book().cells[1],{id:"previous",source:"mine"}]};
  const {button,label,writes,box}=await refreshDraft(t,latest,()=>{throw Error("恢复回执丢失");});
  button("恢复为新单元").fire("click");
  await tick();
  assert.ok(!button("恢复为新单元"));
  assert.ok(label("全部运行").disabled);
  assert.match(box.textContent,/新单元 #3/);
  assert.doesNotMatch(box.textContent,/新单元 #2/);
  button("重新核对").fire("click");
  await tick();
  button("使用已有单元").fire("click");
  await tick();
  assert.ok(!label("全部运行").disabled);
  assert.equal(label("Notebook 单元 1 代码").value,"second draft");
  assert.equal(label("Notebook 单元 3 代码").value,"mine");
  assert.deepEqual(writes,[["add",{revision:3,code:"mine"}]]);
});

test("leaving the notebook while restoring still checks the new cell before offering another write",async t=>{
  const receipt=Promise.withResolvers();
  const v=await refreshDraft(t,{cells:book().cells.slice(1),revision:3},()=>receipt.promise);
  v.button("恢复为新单元").fire("click");
  await tick();
  v.root.render(h("div"));
  await tick();
  v.show();
  await tick();
  receipt.resolve();
  await tick();
  assert.ok(!v.button("恢复为新单元"));
  assert.match(v.box.textContent,/新单元 #2/);
  v.button("使用已有单元").fire("click");
  await tick();
  assert.equal(v.writes.length,1);
  assert.equal(v.label("Notebook 单元 2 代码").value,"mine");
});

test("a revision change that already contains the same edit does not trigger a conflicting write",async t=>{
  const {label,writes}=await refreshDraft(t,{...book("mine"),revision:3});
  label("保存 .ipynb").fire("click");
  await tick();
  assert.deepEqual(writes,[["edit",{revision:3,cell:"b",code:"second draft"}],["save",{revision:4}]]);
});

const digest = "b".repeat(64);
const clean = {id:"src",path:"file.csv",version:2,fields:[{name:"x",storage:"numeric",missing:[-1]}],
  versions:[{n:2,digest,size:1,rule:{reason:"initial"}}],changed:[]};
async function cleaning(t, handler, writable = true) {
  const ui = await panel(t, async (op,args) => {
    if (op === "notebook") return book();
    if (op === "members") return {items:[]};
    if (op === "clean-list") return {items:[clean]};
    if (op === "clean-view" && args.version === null) return clean;
    return handler(op,args);
  }, writable);
  ui.button("数据清洗").fire("click");
  await tick();
  return ui;
}

test("replay requires evidence for the selected version, even in read-only mode", async t => {
  let reply;
  const {button,box} = await cleaning(t,async () => reply,false);
  for (const result of [{version:1,digest,size:1},{version:2,digest:"c".repeat(64),size:1},
    {version:2,digest,size:0},{version:2}, {version:2,digest,size:1}]) {
    reply = result;
    button("逐步复算校验").fire("click");
    await tick();
    assert.equal(box.textContent.includes("逐步复算核验一致"),result.digest===digest && result.size===1 && result.version===2);
  }
});

test("a stale file listing cannot hide a newly started, checksum-bound clean record", async t => {
  const pending = Promise.withResolvers();
  const item = {name:"file.csv",path:"file.csv",ticket:"token"};
  let loads = 0;
  const {button,box} = await panel(t, async (op,args) => {
    if (op==="notebook") return book();
    if (op==="members") return {items:[item, {name:"folder.csv",directory:true}, {name:"note.txt"}]};
    if (op==="clean-list") return ++loads === 1 ? pending.promise : {items:[clean]};
    if (op==="data-fields") return {path:item.path,sha256:digest};
    if (op==="clean-start") {
      assert.equal(args.checksum,digest);
      return {id:clean.id};
    }
    if (op==="clean-view") return clean;
    assert.fail(op);
  });
  button("数据清洗").fire("click");
  await tick();
  assert.doesNotMatch(box.textContent,/folder.csv|note.txt/);
  button("清洗").fire("click");
  await tick();
  pending.resolve([]);
  await tick();
  assert.match(box.textContent,/当前版本 v2/);
});

test("an interrupted clean apply retries with its original intent and only accepts the new revision", async t => {
  const ids = [];
  const {box} = await cleaning(t,async (op,args) => {
    if (op === "clean-apply") {
      ids.push(args.intent);
      if(ids.length === 1) throw Error("connection lost");
      return {version:3};
    }
    assert.equal(args.version,3);
    return {...clean,version:3,changed:[1]};
  });
  box.all().find(el=>"required" in el.attrs).fire("input",{target:{value:"missing signal"}});
  await tick();
  for(let i=0;i<2;i++){
    box.all().find(el=>el.tagName==="FORM").fire("submit");
    await tick();
  }
  assert.equal(ids.length,2);
  assert.equal(ids[0],ids[1]);
  assert.match(box.textContent,/已保存 v3，影响 1 行/);
});
