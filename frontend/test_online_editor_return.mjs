import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{ProjectFilesInspector}]=await loadShell("components/files-workstation.js");
const file={name:"notes.txt",path:"notes.txt",directory:false,ticket:"1".repeat(64)};
const source={path:file.path,text:"original",sha:"a".repeat(64),origin:{filekey:"one",stamp:"b".repeat(64)}};
const done=body=>({id:body.intent,status:"done",oldsha:body.base,newsha:"c".repeat(64),path:file.path});
async function files(t){
  const {root,box,find}=mount(t),editorView={},calls=[];
  const api={members:()=>({items:[file]}),"host-edit-source":()=>source,"host-edit-save":done,
    "inline-edit":()=>({ok:true,transformedText:"proposed text"})};
  const request=async(op,args)=>{calls.push({op,args});return api[op]?.(args);};
  async function draw(extra={}){
    root.render(h(ProjectFilesInspector,{project:{id:"p"},session:{id:"c"},writable:true,editorView,request,...extra}));
    await tick();
  }
  async function leave(){root.render(null);await tick();}
  const button=name=>find("aria-label",name) || box.all().find(el=>el.tagName==="BUTTON" && el.textContent===name);
  async function click(name){assert.ok(button(name),name);button(name).fire("click");await tick();}
  const input=()=>find("aria-label","编辑工程文件源码");
  async function type(value){input().value=value;input().fire("input");await tick();}
  await draw();
  await click("在线编辑 notes.txt");
  await type("未保存的中文草稿");
  return {box,api,input,button,type,draw,click,leave,calls:op=>calls.filter(x=>x.op===op).map(x=>x.args)};
}

test("the file drawer offers an explicit resume from the fresh directory without a background save",async t=>{
  const v=await files(t);
  await v.leave();
  const updated={...file,ticket:"2".repeat(64)};
  v.api.members=()=>({items:[updated]});
  await v.draw();
  assert.equal(v.input(),undefined);
  assert.equal(v.calls("host-edit-source").length,1);
  assert.ok(v.button("下载 notes.txt"));
  await v.click("继续编辑 notes.txt");
  assert.equal(v.calls("host-edit-source").at(-1).item.ticket,updated.ticket);
  assert.equal(v.input().value,"未保存的中文草稿");
  assert.equal(v.calls("host-edit-save").length,0);
  await v.click("保存修改");
  assert.equal(v.calls("host-edit-save")[0].item.ticket,updated.ticket);
  assert.equal(v.calls("host-edit-save")[0].base,source.sha);
  await v.leave();await v.draw();
  assert.equal(v.button("继续编辑 notes.txt"),undefined);
});

test("switching chats in one project detaches the old editor, selection and write controls",async t=>{
  const v=await files(t);
  const stale=v.button("保存修改").events.click;
  const el=v.input();el.selectionStart=0;el.selectionEnd=3;
  el.fire("keydown",{ctrlKey:true,key:"i"});await tick();
  assert.ok(v.box.all().some(n=>n.attrs["data-ctrl-i-bar"]));
  await v.draw({session:{id:"other"}});
  assert.equal(v.input(),undefined);
  stale({});await tick();
  assert.equal(v.calls("host-edit-save").length,0);
  assert.equal(v.button("继续编辑 notes.txt"),undefined);
  await v.click("在线编辑 notes.txt");
  assert.equal(v.input().value,"original");
  assert.equal(v.calls("inline-edit").length,0);
  v.input().selectionStart=0;v.input().selectionEnd=8;
  v.input().fire("keydown",{ctrlKey:true,key:"i"});await tick();
  v.box.all().find(n=>n.attrs["data-ctrl-i-preset"]).fire("click");await tick();
  const [{args}]=v.calls("inline-edit");
  assert.equal(args.chat,"other");
  assert.equal(args.selectedText,"original");
});

for(const [change,pattern] of [
  [{text:"edited",sha:"d".repeat(64)},/磁盘版本冲突/],
  [{origin:{...source.origin,filekey:"two"}},/原文件已被替换/],
]){
  test("restoring against a changed source requires a fresh conflict decision "+pattern,async t=>{
    const v=await files(t);
    await v.leave();await v.draw();
    v.api["host-edit-source"]=()=>({...source,...change});
    await v.click("继续编辑 notes.txt");
    assert.match(v.box.textContent,pattern);
    assert.equal(v.input().value,"未保存的中文草稿");
    assert.equal(v.button("保存修改"),undefined);
    await v.leave();await v.draw();
    await v.click("继续编辑 notes.txt");
    assert.match(v.box.textContent,pattern);
    await v.click("采用磁盘版本");
    assert.equal(v.input().value,change.text??source.text);
    await v.leave();await v.draw();
    assert.equal(v.button("继续编辑 notes.txt"),undefined);
    assert.equal(v.calls("host-edit-save").length,0);
  });
}

test("a delayed source read never restores the previous chat or hands its draft to a new role",async t=>{
  const v=await files(t);
  await v.leave();await v.draw();
  const wait=Promise.withResolvers();
  v.api["host-edit-source"]=()=>wait.promise;
  await v.click("继续编辑 notes.txt");
  await v.draw({session:{id:"other"}});
  wait.resolve(source);await tick();
  assert.equal(v.input(),undefined);
  await v.draw({project:{id:"p",role:"reader"},writable:false});
  assert.equal(v.button("继续编辑 notes.txt"),undefined);
  await v.draw();
  assert.equal(v.button("继续编辑 notes.txt"),undefined);
});

test("an ambiguous save keeps its intent across navigation, and explicit discard retires the draft",async t=>{
  const v=await files(t);
  v.api["host-edit-save"]=()=>{throw Error("timeout");};
  await v.click("保存修改");
  await v.leave();await v.draw();await v.click("继续编辑 notes.txt");
  assert.equal(v.calls("host-edit-save").length,1);
  await v.click("保存修改");
  const [a,b]=v.calls("host-edit-save");
  assert.equal(a.intent,b.intent);
  await v.click("取消");await v.click("放弃草稿");
  await v.leave();await v.draw();
  assert.equal(v.button("继续编辑 notes.txt"),undefined);
  await v.click("在线编辑 notes.txt");
  assert.equal(v.input().value,"original");
});

test("a user can put aside a draft and verify it against a changed file before explicitly overwriting",async t=>{
  const v=await files(t);
  await v.click("稍后继续");
  assert.equal(v.input(),undefined);
  const updated={...source,sha:"f".repeat(64),text:"new content"};
  v.api["host-edit-source"]=()=>updated;
  await v.click("继续编辑 notes.txt");
  assert.equal(v.calls("host-edit-save").length,0);
  await v.click("以当前草稿覆盖保存");
  const [body]=v.calls("host-edit-save");
  assert.equal(body.base,updated.sha);
  assert.equal(body.content,"未保存的中文草稿");
  assert.equal(v.button("继续编辑 notes.txt"),undefined);
});

test("a late write receipt retires only its own suspended draft",async t=>{
  const v=await files(t);
  const wait=Promise.withResolvers();
  v.api["host-edit-save"]=()=>wait.promise;
  await v.click("保存修改");
  await v.leave();
  wait.resolve(done(v.calls("host-edit-save")[0]));await tick();
  await v.draw();
  assert.equal(v.button("继续编辑 notes.txt"),undefined);
  assert.ok(v.button("在线编辑 notes.txt"));
  assert.equal(v.calls("host-edit-save").length,1);
});

test("an old save does not retire a newer draft for the same file",async t=>{
  const v=await files(t);
  const wait=Promise.withResolvers();
  v.api["host-edit-save"]=()=>wait.promise;
  await v.click("保存修改");
  await v.leave();await v.draw();
  await v.click("继续编辑 notes.txt");
  await v.type("updated draft");
  await v.leave();
  wait.resolve(done(v.calls("host-edit-save")[0]));await tick();
  await v.draw();
  await v.click("继续编辑 notes.txt");
  assert.equal(v.input().value,"updated draft");
  assert.equal(v.calls("host-edit-save").length,1);
});

test("a temporary missing session cannot access a draft and a failed source verification does not erase it",async t=>{
  const v=await files(t);
  await v.draw({session:null});
  assert.equal(v.input(),undefined);
  assert.equal(v.button("继续编辑 notes.txt"),undefined);
  await v.draw();
  v.api["host-edit-source"]=()=>({...source,path:"unrelated.txt"});
  await v.click("继续编辑 notes.txt");
  assert.equal(v.input(),undefined);
  assert.match(v.box.textContent,/版本不完整/);
  v.api["host-edit-source"]=()=>source;
  await v.click("继续编辑 notes.txt");
  assert.equal(v.input().value,"未保存的中文草稿");
});
