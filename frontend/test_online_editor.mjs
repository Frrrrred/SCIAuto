import test from "node:test";
import assert from "node:assert/strict";
import { loadShell, mount, tick, h } from "./tests/shell_dom.mjs";

const [{ProjectFilesInspector}] = await loadShell("components/files-workstation.js");
const item = {path:"notes.txt", name:"notes.txt", directory:false, ticket:"1".repeat(64)};
const second = {...item, path:"other.txt", name:"other.txt", ticket:"2".repeat(64)};
const fresh = {...item,ticket:"3".repeat(64)};
const source = {sha:"a".repeat(64),text:"first\r\nsecond\r\n",origin:{filekey:"1-2",stamp:"4".repeat(64)}};
const disk = {item:fresh,text:"disk copy",sha:"b".repeat(64),replaced:true};
const changed = () => { throw Object.assign(Error("磁盘更新"),{code:"file_changed",status:409}); };
const done = body => ({id:body.intent,status:"done",path:body.item.path,oldsha:body.base,newsha:"c".repeat(64)});
const settle = async () => { await tick(); await tick(); };

async function inspector(t, handlers = {}) {
  const {root, box, find} = mount(t);
  const calls = [];
  const api = {
    members:() => ({items:[item,second],folder:{path:"",ticket:"d".repeat(64),directory:true}}),
    "host-edit-source":()=>source,
    "host-edit-compare":()=>disk,
    "host-edit-save":done,
    "host-file":() => ({text:"before"}),
    "lab-resources":({args}) => ({path:args.path,added:1,removed:1,hunks:[]}),
    ...handlers,
  };
  const request = async (op, body) => {
    calls.push({op,body});
    return api[op](body);
  };
  const render = async (extra={}) => {
    root.render(h(ProjectFilesInspector,{project:{id:"p"},session:{id:"chat"},writable:true,request,...extra}));
    await settle();
  };
  const aria = label => find("aria-label",label);
  const button = label => aria(label) || box.all().find(n=>n.tagName==="BUTTON" && n.textContent===label);
  const click = async label => { assert.ok(button(label),label); button(label).fire("click"); await settle(); };
  const draft = () => aria("编辑工程文件源码");
  const type = async text => { draft().value = text; draft().fire("input"); await settle(); };
  await render();
  return {box,aria,button,click,draft,type,render,find,api,
    start:()=>click("在线编辑 notes.txt"), saves:()=>calls.filter(c=>c.op==="host-edit-save").map(c=>c.body),
    last:op=>calls.findLast(c=>c.op===op)?.body};
}

test("opening requires a real text version and the latest selected member owns the editor", async t => {
  const slow = Promise.withResolvers();
  const v=await inspector(t,{"host-edit-source":({item:i})=>i===item?slow.promise:{...source,text:"selected"}});
  await v.start();
  await v.click("在线编辑 other.txt");
  await v.type("unsaved");
  slow.resolve(source);
  await settle();
  assert.equal(v.draft().value,"unsaved");
  assert.match(v.box.textContent,/编辑 · other.txt/);
});

test("invalid source payloads and delayed reads after project navigation never open a writable document", async t => {
  const v=await inspector(t);
  for (const data of [undefined, {...source,path:"another.txt"},{...source,text:null},{...source,sha:""},{...source,origin:null}]) {
    v.api["host-edit-source"]=()=>data;
    await v.start();
    assert.equal(v.draft(),undefined);
    assert.ok(v.find("role","alert"));
  }
  const slow=Promise.withResolvers();
  v.api["host-edit-source"]=()=>slow.promise;
  await v.start();
  await v.render({project:{id:"q"}});
  slow.resolve(source);
  await settle();
  assert.equal(v.draft(),undefined);
});

test("a dirty draft needs explicit discard even when closed via the dialog header", async t=>{
  const v=await inspector(t);
  await v.start();
  await v.type("draft");
  await v.click("关闭弹窗");
  assert.equal(v.draft().value,"draft");
  await v.click("继续编辑");
  await v.click("取消");
  await v.click("放弃草稿");
  assert.equal(v.draft(),undefined);
  assert.equal(v.saves().length,0);
});

test("the draft survives write access loss but stale callbacks cannot save", async t=>{
  const v=await inspector(t);
  await v.start();
  await v.type("draft");
  const stale=v.button("保存修改").events.click;
  await v.render({writable:false});
  stale({preventDefault(){}});
  await settle();
  assert.equal(v.saves().length,0);
  assert.equal(v.draft().value,"draft");
  assert.match(v.box.textContent,/只读/);
  assert.equal(v.button("初始化目录"),undefined);
  await v.render();
  await v.click("保存修改");
  assert.equal(v.saves()[0].content,"draft");
});

test("same-turn double click is one write and ambiguous retry reuses the exact intent", async t=>{
  const pending=Promise.withResolvers();
  const v=await inspector(t,{"host-edit-save":()=>pending.promise});
  await v.start();
  await v.type("new");
  const save=v.button("保存修改");
  save.fire("click"); save.fire("click");
  await settle();
  assert.equal(v.saves().length,1);
  await v.click("关闭弹窗");
  assert.equal(v.draft().value,"new");
  pending.reject(Error("连接中断"));
  await settle();
  v.api["host-edit-save"]=done;
  await v.click("保存修改");
  assert.deepEqual(v.saves()[1],v.saves()[0]);
  assert.match(v.saves()[0].intent,/^[0-9a-f]{32}$/);
  assert.equal(v.draft(),undefined);
});

test("reject malformed write receipts, editing again starts a distinct intent", async t=>{
  const v=await inspector(t);
  await v.start();
  await v.type("new");
  for (const change of [{id:"other"},{oldsha:"z"},{path:"other.txt"},{status:"pending"},{newsha:""}]) {
    v.api["host-edit-save"]=body=>({...done(body),...change});
    await v.click("保存修改");
    assert.equal(v.draft().value,"new");
    assert.match(v.box.textContent,/回执/);
  }
  assert.equal(new Set(v.saves().map(r=>r.intent)).size,1);
  await v.type("revised");
  v.api["host-edit-save"]=()=>({id:null,status:"unchanged"});
  await v.click("保存修改");
  assert.notEqual(v.saves().at(-1).intent,v.saves()[0].intent);
  assert.equal(v.draft(),undefined);
  assert.match(v.box.textContent,/无变化|未变化|无需写入/);
});

test("adopting the disk version rebinds both the diff baseline and the member ticket", async t=>{
  const v=await inspector(t,{"host-edit-save":changed});
  await v.start();
  await v.type("mine");
  await v.click("保存修改");
  assert.deepEqual(v.last("host-edit-compare"),{project:"p",path:item.path,origin:source.origin,content:"mine"});
  await v.click("采用磁盘版本");
  assert.equal(v.draft().value,disk.text);
  await v.type("after adoption");
  await v.click("对比改动");
  assert.equal(v.last("lab-resources").args.before,disk.text);
  v.api["host-edit-save"]=done;
  await v.click("保存修改");
  assert.deepEqual(v.saves()[1].item,fresh);
  assert.equal(v.saves()[1].base,disk.sha);
  assert.notEqual(v.saves()[1].intent,v.saves()[0].intent);
});

test("only a current, matching conflict can authorize overwrite and a second change invalidates it", async t=>{
  const v=await inspector(t,{"host-edit-save":changed});
  await v.start();
  await v.type("keep");
  await v.click("保存修改");
  assert.equal(v.button("保存修改"),undefined);
  v.api["host-edit-compare"]=()=>({...disk,item:second});
  await v.click("以当前草稿覆盖保存");
  assert.equal(v.saves()[1].item.ticket,fresh.ticket);
  assert.equal(v.saves()[1].base,disk.sha);
  assert.equal(v.button("以当前草稿覆盖保存"),undefined);
  assert.ok(v.find("role","alert"));
  assert.equal(v.draft().value,"keep");
  v.api["host-edit-compare"]=()=>({...disk,sha:"e".repeat(64)});
  await v.click("重新核对磁盘");
  assert.equal(v.saves().length,2);
  v.api["host-edit-save"]=done;
  await v.click("以当前草稿覆盖保存");
  assert.equal(v.saves()[2].base,"e".repeat(64));
});

test("a changed draft invalidates its diff and Ctrl+I targets the actual text selection", async t=>{
  const v=await inspector(t);
  await v.start();
  await v.type("first\nsecond");
  await v.click("对比改动");
  assert.equal(v.last("lab-resources").args.before,"first\nsecond\n");
  assert.match(v.box.textContent,/改动统计/);
  await v.type("first\nrevised");
  assert.doesNotMatch(v.box.textContent,/改动统计/);
  const el=v.draft();
  el.selectionStart=6; el.selectionEnd=13;
  el.fire("keydown",{ctrlKey:true,key:"i"});
  await settle();
  assert.ok(v.find("data-ctrl-i-bar","true"));
  assert.match(v.box.textContent,/第 2 行/);
  v.api["inline-edit"]=()=>({ok:true,transformedText:"updated"});
  v.box.all().find(el=>el.attrs["data-ctrl-i-preset"]).fire("click");
  await settle();
  assert.equal(v.last("inline-edit").args.selectedText,"revised");
  assert.equal(v.last("inline-edit").args.chat,"chat");
});

test("refresh uses the newly issued member and a failed refresh does not offer a second save", async t=>{
  const v=await inspector(t);
  await v.click("notes.txt");
  await v.start();
  await v.type("confirmed");
  v.api.members=()=>{throw Error("成员刷新失败");};
  await v.click("保存修改");
  assert.equal(v.draft(),undefined);
  assert.match(v.box.textContent,/已保存/);
  assert.match(v.box.textContent,/成员刷新失败/);
  v.api.members=()=>({items:[fresh],folder:{path:"",directory:true}});
  v.api["host-file"]=({item:i})=>{assert.equal(i.ticket,fresh.ticket); return {text:"fresh preview"};};
  await v.click("重新刷新");
  assert.match(v.box.textContent,/fresh preview/);
  assert.equal(v.saves().length,1);
});

async function setField(v,label,value) {
  const field=v.aria(label);
  field.value=value;
  field.fire("input");
  await settle();
}

test("creating a file verifies byte size, preserves draft on failure and prevents duplicate submissions", async t=>{
  const deferred=Promise.withResolvers(), writes=[];
  const v=await inspector(t,{"create-member":body=>{writes.push(body);return deferred.promise;}});
  await v.click("新文件");
  await setField(v,"新文件名称","α.txt");
  await setField(v,"新文件内容","草稿");
  const form=v.aria("新文件名称").parentNode;
  form.fire("submit"); form.fire("submit");
  await settle();
  assert.equal(writes.length,1);
  assert.equal(writes[0].folder.path,"");
  deferred.resolve({kind:"file",name:"α.txt",size:2});
  await settle();
  assert.match(v.box.textContent,/回执/);
  assert.equal(v.aria("新文件内容").value,"草稿");
  v.api["create-member"]=()=>({kind:"file",name:"α.txt",size:6});
  v.aria("新文件名称").parentNode.fire("submit");
  await settle();
  assert.match(v.box.textContent,/已创建/);
  assert.equal(v.aria("新文件名称"),undefined);
});

test("folder operations require a valid directory and a currently writable project", async t=>{
  const v=await inspector(t,{members:()=>({items:[item]})});
  await v.click("新文件");
  await setField(v,"新文件名称","empty.txt");
  const submit=v.aria("新文件名称").parentNode.events.submit;
  submit({preventDefault(){}});
  await settle();
  assert.equal(v.last("create-member"),undefined);
  assert.match(v.box.textContent,/目录/);
  await v.render({writable:false});
  submit({preventDefault(){}});
  await settle();
  assert.equal(v.last("create-member"),undefined);
  assert.equal(v.button("创建"),undefined);
  assert.equal(v.button("初始化目录"),undefined);
  await v.render();
  assert.equal(v.aria("新文件名称").value,"empty.txt");
});

test("rename and trash require receipts for the exact target path", async t=>{
  const v=await inspector(t,{"rename-member":()=>({...fresh,name:"new.txt",path:"wrong/new.txt"}),
    "delete-member":()=>({path:"wrong",receipt:"other"})});
  await v.click("重命名 notes.txt");
  await setField(v,"重命名工程成员","new.txt");
  const rename=async()=>{v.aria("重命名工程成员").parentNode.fire("submit"); await settle();};
  await rename();
  assert.ok(v.find("role","alert"));
  assert.equal(v.aria("重命名工程成员").value,"new.txt");
  v.api["rename-member"]=()=>({...fresh,name:"new.txt",path:"new.txt"});
  await rename();
  assert.match(v.box.textContent,/已重命名/);
  await v.click("删除 other.txt");
  await v.click("确认删除");
  assert.ok(v.find("role","alert"));
  assert.ok(v.button("确认删除"));
  v.api["delete-member"]=()=>({path:second.path,receipt:"deleted-"+ "f".repeat(32)});
  await v.click("确认删除");
  assert.match(v.box.textContent,/已移入/);
  assert.equal(v.button("确认删除"),undefined);
});

test("a batch upload reports partial success including zero-byte files and refreshes members", async t=>{
  let members=0;
  const v=await inspector(t,{
    members:()=>{members++;return {items:[item],folder:{path:"",ticket:"d".repeat(64),directory:true}};},
    "upload-member":b=>({name:b.name,size:0,sha256:"d".repeat(64)}),
  });
  const pick=v.box.all().find(el=>el.tagName==="INPUT"&&(el.attrs.type==="file"||el.type==="file"));
  const file=(name,data)=>({name,size:data.length,arrayBuffer:async()=>new Uint8Array(data).buffer});
  pick.fire("input",{target:{files:[file("empty",[]),file("not-empty",[1])]}});
  await settle();
  assert.match(v.box.textContent,/已上传 1/);
  assert.match(v.box.textContent,/not-empty/);
  assert.ok(v.find("role","alert"));
  assert.equal(members,2);
});

test("folder navigation invalidates an earlier preview and an in-flight editor", async t=>{
  const folder={directory:true,path:"sub",name:"sub",ticket:"a".repeat(64)};
  const read=Promise.withResolvers(),load=Promise.withResolvers();
  const v=await inspector(t,{
    members:({path})=>path?{items:[],folder}:{items:[item,folder]},
    "host-file":()=>read.promise,"host-edit-source":()=>load.promise,
  });
  await v.click("notes.txt");
  await v.start();
  await v.click("sub");
  read.resolve({text:"late preview"}); load.resolve(source);
  await settle();
  assert.equal(v.draft(),undefined);
  assert.doesNotMatch(v.box.textContent,/late preview/);
  assert.match(v.box.textContent,/\/sub/);
});

test("foreign diff and malformed conflict responses leave an editable draft and cannot authorize a write", async t=>{
  const v=await inspector(t,{"host-edit-save":changed,"lab-resources":()=>({path:second.path,added:0,removed:0,hunks:[]})});
  await v.start();
  await v.type("retained");
  await v.click("对比改动");
  assert.ok(v.find("role","alert"));
  assert.equal(v.button("收起"),undefined);
  v.api["host-edit-compare"]=()=>({...disk,item:{...fresh,directory:true}});
  await v.click("保存修改");
  assert.equal(v.button("以当前草稿覆盖保存"),undefined);
  assert.equal(v.draft().value,"retained");
  assert.equal(v.saves().length,1);
});

test("an empty file and nested directory can be created with zero-sized receipts", async t=>{
  const folder={path:"sub",name:"sub",ticket:"a".repeat(64),directory:true};
  const v=await inspector(t,{
    members:({path})=>path?{items:[],folder}:{items:[folder]},
    "create-member":({name,kind})=>({name,kind,size:0}),
  });
  await v.click("sub");
  for (const [label,name,kind] of [["新目录","new","directory"],["新文件","empty","file"]]) {
    await v.click(label);
    await setField(v,label+"名称",name);
    v.aria(label+"名称").parentNode.fire("submit");
    await settle();
    assert.deepEqual(v.last("create-member"),{project:"p",folder,name,kind,text:""});
    assert.equal(v.aria(label+"名称"),undefined);
    assert.match(v.box.textContent,/已创建/);
  }
});

test("a delayed editor opening cannot interrupt file creation, and stale form callbacks cannot write", async t=>{
  const slow=Promise.withResolvers();
  const v=await inspector(t,{"host-edit-source":()=>slow.promise,
    "create-member":({name,kind})=>({name,kind,size:0})});
  await v.start();
  await v.click("新文件");
  await setField(v,"新文件名称","tmp");
  const stale=v.aria("新文件名称").parentNode.events.submit;
  slow.resolve(source);
  await settle();
  assert.equal(v.draft(),undefined);
  await v.click("取消");
  stale({preventDefault(){}});
  await settle();
  assert.equal(v.last("create-member"),undefined);
});

test("old directory controls cannot start writes or previews while another directory is loading", async t=>{
  const load=Promise.withResolvers(), folder={path:"sub",name:"sub",ticket:"a".repeat(64),directory:true};
  const v=await inspector(t,{
    members:({path})=>path?load.promise:{items:[item,folder],folder:{path:"",directory:true,ticket:"d".repeat(64)}},
    "create-member":({name,kind})=>({name,kind,size:0}),
  });
  const create=v.button("新文件").events.click;
  await v.click("sub");
  create({});
  await settle();
  await v.click("notes.txt");
  await v.start();
  if (v.aria("新文件名称")) await setField(v,"新文件名称","wrong.txt");
  load.resolve({items:[],folder});
  await settle();
  v.aria("新文件名称")?.parentNode.fire("submit");
  await settle();
  for (const op of ["create-member","host-edit-source","host-file"]) assert.equal(v.last(op),undefined,op);
  assert.equal(v.aria("新文件名称"),undefined);
  assert.match(v.box.textContent,/\/sub/);
  await v.click("新文件");
  assert.ok(v.aria("新文件名称"));
});

test("a rejected navigation unlocks the same directory and an incomplete download reports failure",async t=>{
  const folder={path:"sub",name:"sub",ticket:"a".repeat(64),directory:true};
  const v=await inspector(t,{
    members:({path})=>path?{items:[],folder:{...folder,path:"another"}}:{items:[item,folder],folder:{...folder,path:""}},
    "host-download":()=>({name:item.name}),
  });
  await v.click("sub");
  assert.match(v.box.textContent,/目录路径/);
  await v.click("下载 notes.txt");
  assert.match(v.box.textContent,/下载.*(不完整|失败)/);
  await v.click("新目录");
  assert.ok(v.aria("新目录名称"));
});

test("member references require the selected path, ticket and stamp and never follow a changed conversation",async t=>{
  const v=await inspector(t), refs=[];
  const props={onAttachMember:r=>refs.push(r)}, click=()=>v.click("引用 notes.txt 到对话输入");
  const valid={...item,stamp:"5".repeat(64)};
  await v.render(props);
  for (const response of [null,item,{...valid,path:second.path},{...valid,ticket:second.ticket}]) {
    v.api["select-member"]=()=>response;
    await click();
    assert.equal(refs.length,0);
    assert.match(v.box.textContent,/引用回执/);
  }
  const slow=Promise.withResolvers();
  v.api["select-member"]=()=>slow.promise;
  await click();
  await v.render({...props,session:{id:"another"}});
  slow.resolve(valid);
  await settle();
  assert.equal(refs.length,0);
  v.api["select-member"]=()=>valid;
  await click();
  assert.deepEqual(refs.map(r=>r.ref),[valid]);
});

test("the comments tab without a conversation prompts for selection, and returning can preview a text file",async t=>{
  const v=await inspector(t);
  await v.render({session:null});
  await v.click("批注");
  assert.match(v.box.textContent,/请先选择对话/);
  await v.click("文件");
  await v.click("notes.txt");
  assert.match(v.box.textContent,/before/);
});

test("disconnecting a mounted directory leaves old preview controls idle until reconnection",async t=>{
  const v=await inspector(t);
  await v.render({request:null});
  await v.click("notes.txt");
  assert.equal(v.last("host-file"),undefined);
  assert.equal(v.find("role","alert"),undefined);
  await v.render();
  await v.click("notes.txt");
  assert.equal(v.last("host-file").item.path,item.path);
});
