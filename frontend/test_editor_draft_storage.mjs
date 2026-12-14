import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{ProjectFilesInspector}]=await loadShell("components/files-workstation.js");
const item={path:"notes.md",name:"notes.md",directory:false,ticket:"1".repeat(64)};
const source={text:"base",sha:"a".repeat(64),origin:{filekey:"1-2",stamp:"b".repeat(64)}};
const retained={path:item.path,filekey:source.origin.filekey,sha:source.sha,draft:"草稿",version:"c".repeat(32)};
async function inspect(t,saved=null,props={}){
  const {box,root,find}=mount(t),log=[];
  const api={
    members:()=>({items:[item]}),"host-edit-source":()=>source,
    "host-edit-save":b=>({id:b.intent,status:"done",oldsha:b.base,newsha:"d".repeat(64),path:b.item.path}),
    list:()=>({drafts:saved?[{path:saved.path,version:saved.version}]:[]}),
    keep:args=>{
      saved={path:args.item.path,sha:args.sha,filekey:args.filekey,draft:args.draft,version:"e".repeat(32)};
      return {path:saved.path,version:saved.version};
    },
    read:()=>saved,
    clear:args=>{saved=null;return args;},
  };
  async function request(op,args){
    const local=op==="editor-draft";
    log.push([local?args.op:op,local?args.args:args]);
    if(!local)return api[op]?.(args);
    const reply=await api[args.op](args.args);
    if(reply==null)return reply;
    return {op:args.op,project:args.project,chat:args.chat,role:"owner",available:true,...reply};
  }
  let editorView={};
  async function draw(extra={}){
    root.render(h(ProjectFilesInspector,{project:{id:"p",role:"owner"},session:{id:"c"},writable:true,editorView,request,...props,...extra}));
    await tick();
  }
  async function restart(extra={},reset=true){
    root.render(null);await tick();if(reset)editorView={};await draw(extra);
  }
  const label=name=>find("aria-label",name);
  const button=name=>label(name)||box.all().find(el=>el.tagName==="BUTTON"&&el.textContent===name);
  async function click(name){assert.ok(button(name),name);button(name).fire("click");await tick();}
  const input=()=>label("编辑工程文件源码");
  async function type(text){input().value=text;input().fire("input");await tick();}
  await draw();
  return {api,button,box,click,draw,restart,input,type,calls:name=>log.filter(x=>x[0]===name).map(x=>x[1])};
}

test("typing and navigating never persist content until requested, and a fresh app rechecks the file before recovery",async t=>{
  const ui=await inspect(t);
  await ui.click("在线编辑 notes.md");await ui.type("private");
  await ui.restart();
  assert.equal(ui.calls("keep").length,0);
  await ui.click("在线编辑 notes.md");await ui.type("草稿");
  await ui.click("保留到下次启动");
  assert.equal(ui.calls("keep").length,1);
  assert.equal(ui.calls("keep")[0].version,"");
  assert.equal(ui.calls("keep")[0].draft,"草稿");
  await ui.type("newer in memory only");
  await ui.restart();
  assert.equal(ui.calls("keep").length,1);
  assert.equal(ui.calls("read").length,0);
  assert.equal(ui.input(),undefined);
  await ui.click("继续编辑 notes.md");
  assert.equal(ui.calls("host-edit-source").length,3);
  assert.equal(ui.input().value,"草稿");
  assert.equal(ui.calls("host-edit-save").length,0);
  await ui.click("保存修改");
  assert.equal(ui.calls("host-edit-save").length,1);
  assert.deepEqual(ui.calls("clear"),[{path:item.path,version:"e".repeat(32)}]);
  await ui.restart();
  assert.ok(ui.button("在线编辑 notes.md"));
});

test("changed and replaced files stay in conflict until an explicit choice, and a missing source can still be cleared",async t=>{
  const ui=await inspect(t,retained);
  ui.api["host-edit-source"]=()=>({...source,origin:{...source.origin,filekey:"2-3"}});
  await ui.click("继续编辑 notes.md");
  assert.match(ui.box.textContent,/原文件已被替换/);
  assert.equal(ui.button("保存修改"),undefined);
  assert.equal(ui.button("保留到下次启动"),undefined);
  ui.api.members=()=>({items:[]});
  await ui.restart();
  await ui.click("清除保留草稿 notes.md");
  assert.equal(ui.calls("host-edit-save").length,0);
  assert.deepEqual(ui.calls("clear"),[{path:item.path,version:retained.version}]);
  assert.equal(ui.button("清除保留草稿 notes.md"),undefined);
});

test("wrong-scope, version and path receipts cannot open a retained document",async t=>{
  const ui=await inspect(t,retained);
  ui.api.read=()=>null;
  await ui.click("继续编辑 notes.md");
  assert.match(ui.box.textContent,/保留草稿的回执不符/);
  for(const patch of [{project:"q"},{chat:"foreign"},{role:"reader"},{path:"other.md"},{version:"9".repeat(32)},{sha:"bad"},{filekey:""}]){
    ui.api.read=()=>({...retained,...patch});
    await ui.click("继续编辑 notes.md");
    assert.equal(ui.input(),undefined);
    assert.ok(ui.box.all().some(el=>el.attrs.role==="alert"));
  }
  assert.equal(ui.calls("host-edit-save").length,0);
});

test("an unverified save never clears a snapshot and a failed clear never invites a duplicate file save",async t=>{
  const ui=await inspect(t,retained);
  await ui.click("继续编辑 notes.md");
  const save=ui.api["host-edit-save"];
  ui.api["host-edit-save"]=()=>({id:"wrong",status:"done"});
  await ui.click("保存修改");
  assert.equal(ui.calls("clear").length,0);
  ui.api["host-edit-save"]=save;
  ui.api.clear=()=>({path:"wrong",version:retained.version});
  await ui.click("保存修改");
  assert.equal(ui.input(),undefined);
  assert.match(ui.box.textContent,/草稿未清除/);
  assert.ok(ui.button("清除保留草稿 notes.md"));
});

test("a suspended editor never adopts a newer snapshot revision from another window",async t=>{
  const ui=await inspect(t,retained);
  await ui.click("继续编辑 notes.md");
  await ui.type("当前窗口");
  await ui.click("稍后继续");
  ui.api.list=()=>({drafts:[{path:item.path,version:"9".repeat(32)}]});
  await ui.restart({},false);
  await ui.click("继续编辑 notes.md");
  assert.equal(ui.input().value,"当前窗口");
  assert.equal(ui.button("更新保留草稿"),undefined);
  assert.match(ui.box.textContent,/另一窗口/);
  await ui.click("保存修改");
  assert.equal(ui.calls("clear").length,0);
});

test("snapshot creation, replacement and clearing require matching receipts",async t=>{
  const ui=await inspect(t);
  await ui.click("在线编辑 notes.md");
  await ui.type("draft");
  const keep=ui.api.keep;
  for(const patch of [{available:false},{op:"list"},{path:"other"},{version:"wrong"}]){
    ui.api.keep=()=>({path:item.path,version:retained.version,...patch});
    await ui.click("保留到下次启动");
    assert.ok(ui.button("保留到下次启动"));
  }
  ui.api.keep=keep;
  await ui.click("保留到下次启动");
  await ui.type("edited");
  await ui.click("更新保留草稿");
  assert.ok(ui.button("更新保留草稿"));
  await ui.type("draft");
  const clear=ui.api.clear;
  ui.api.clear=()=>({path:item.path,version:retained.version});
  await ui.click("清除保留草稿");
  assert.ok(ui.button("清除保留草稿"));
  ui.api.clear=clear;
  await ui.click("清除保留草稿");
  assert.equal(ui.input().value,"draft");
  assert.ok(ui.button("保留到下次启动"));
  assert.equal(ui.calls("host-edit-save").length,0);
});

test("an unsupported or read-only surface keeps the existing session-only workflow",async t=>{
  const ui=await inspect(t,null,{writable:false});
  assert.equal(ui.calls("list").length,0);
  ui.api.list=()=>({available:false});
  await ui.draw({writable:true});
  await ui.click("在线编辑 notes.md");await ui.type("temporary");
  assert.equal(ui.button("保留到下次启动"),undefined);
  assert.ok(ui.button("稍后继续"));
});

test("an invalid index fails closed and leaves the ordinary file editor usable",async t=>{
  const ui=await inspect(t);
  for(const drafts of [null,[{}],[{path:item.path,version:"bad"}],[retained,retained]]){
    ui.api.list=()=>({drafts});
    await ui.restart();
    assert.match(ui.box.textContent,/暂时无法读取本机草稿/);
    await ui.click("在线编辑 notes.md");
    await ui.type("ordinary edit");
    assert.equal(ui.button("保留到下次启动"),undefined);
    assert.ok(ui.button("保存修改"));
    assert.equal(ui.calls("read").length,0);
  }
});

test("hiding a duplicate download panel preserves the file action and the parent queue",async t=>{
  const queue={enqueued:[],enqueue(file){this.enqueued.push(file);},subscribe:()=>()=>{},getSnapshot:()=>({rows:[]})};
  const ui=await inspect(t,null,{hideDownloads:true,downloads:queue});
  assert.equal(ui.button("项目下载"),undefined);
  await ui.click("下载 notes.md");
  assert.deepEqual(queue.enqueued,[item]);
});
