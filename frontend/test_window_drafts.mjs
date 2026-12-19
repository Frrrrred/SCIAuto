import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{createWindowDrafts, draftScope, useWindowDrafts}]=await loadShell("store/window-drafts.js");

async function composer(t) {
  const [{OpenWorkbenchApp}]=await loadShell("open-workbench.js");
  const previous=globalThis.window;
  const win=globalThis.window=Object.assign(new EventTarget(),{location:{pathname:"/",search:""}});
  t.after(()=>{if(previous===undefined)delete globalThis.window;else globalThis.window=previous;});
  const {root,find}=mount(t), pending=Promise.withResolvers();
  const request=async op=>op==="stage-attachment" ? pending.promise : {items:[]};
  const show=chat=>root.render(h(OpenWorkbenchApp,{initialSnapshot:{
    activeProject:{id:"p",chats:chat?[{id:chat}]:[]},catalog:{version:"1",items:[]},
    session:chat ? {project:"p",id:chat,messages:[]} : null},customRequest:request}));
  const blocked=()=>{
    const ready=new Event("sciauto-draft-guard");
    win.dispatchEvent(ready);
    assert.equal(ready.present,true);
    const cancel=type=>!win.dispatchEvent(new Event(type,{cancelable:true}));
    const result=cancel("sciauto-check-drafts");
    assert.equal(cancel("beforeunload"),result);
    return result;
  };
  const text=()=>find("aria-label","研究指令输入框");
  const type=value=>{text().value=value;text().fire("input");};
  show("");
  await tick();
  return {show,blocked,text,type,pending,find};
}

test("first-run model-free composer prevents update until every chat draft is cleared",async t=>{
  const v=await composer(t);
  assert.equal(v.blocked(),false);
  v.type("KeepDraft19");
  assert.equal(v.blocked(),true);
  await tick();
  v.show("other");
  await tick();
  assert.equal(v.text().value,"");
  assert.equal(v.blocked(),true);
  v.show("");
  await tick();
  assert.equal(v.text().value,"KeepDraft19");
  v.type("");
  await tick();
  assert.equal(v.blocked(),false);
});

test("an uncommitted IME composition blocks updates and cancellation clears the guard",async t=>{
  const v=await composer(t);
  v.text().fire("compositionstart");
  assert.equal(v.blocked(),true);
  v.text().fire("compositionend",{data:""});
  assert.equal(v.blocked(),false);
  v.text().fire("compositionstart");
  v.type("研究");
  v.text().fire("compositionend",{data:"研究"});
  assert.equal(v.blocked(),true);
  v.type("");
  await tick();
  assert.equal(v.blocked(),false);
});

test("attachment-only drafts prevent updates through staging and release on removal",async t=>{
  const v=await composer(t);
  const file={name:"draft.png",type:"image/png",arrayBuffer:async()=>new ArrayBuffer(1)};
  v.text().fire("paste",{clipboardData:{files:[file]}});
  await tick();
  assert.equal(v.blocked(),true);
  v.pending.resolve({attachment:{id:"asset"}});
  await tick();await tick();
  assert.equal(v.blocked(),true);
  v.find("aria-label","移除附件 draft.png").fire("click");
  await tick();
  assert.equal(v.blocked(),false);
});

test("one beforeunload warning protects all unsaved scopes but never view state or a disposed workbench",()=>{
  const target=new EventTarget(), drafts=createWindowDrafts(target);
  const updateReady=()=>{
    const readiness=new Event("sciauto-draft-guard");
    target.dispatchEvent(readiness);
    return readiness.present===true;
  };
  assert.equal(updateReady(),true);
  const warns=()=>{
    const blocked=name=>!target.dispatchEvent(new Event(name,{cancelable:true}));
    const browser=blocked("beforeunload");
    assert.equal(blocked("sciauto-check-drafts"),browser);
    return browser;
  };
  drafts.views.set("a","typ");
  assert.equal(warns(),false);
  drafts.set("a","draft");
  drafts.set("b","");
  assert.equal(warns(),true);
  drafts.set("a",null);
  assert.equal(warns(),true);
  drafts.set("b",null);
  assert.equal(warns(),false);
  drafts.set("c","unsaved");
  drafts.dispose();
  assert.equal(updateReady(),false);
  drafts.set("c","late");
  assert.equal(warns(),false);
  assert.equal(drafts.get("c"),undefined);
  assert.equal(drafts.views.size,0);
});

test("an owner or transport change resets drafts, and a child never disposes the shared store",t=>{
  const {root}=mount(t);
  const key=(override={},part="compiler")=>draftScope({id:"p"},{id:"c",actor:"a",generation:2,...override},part);
  const scopes=[key(),key({actor:"b"}),key({generation:3}),key({id:"other"}),key({},"split")];
  assert.equal(new Set(scopes).size,scopes.length);
  let current;
  function Child({store,owner,request}) {
    current=useWindowDrafts(store,owner,request);
    return h("div");
  }
  const show=(owner,request,store)=>root.render(h(Child,{owner,request,store}));
  show("one","request");
  const first=current;
  first.set(key(),"secret");
  show("one","request");
  assert.equal(current.get(key()),"secret");
  show("two","request");
  assert.notEqual(first.id,current.id);
  assert.equal(first.get(key()),undefined);
  assert.equal(current.get(key()),undefined);
  current.set(key(),"new");
  show("two","new transport");
  assert.equal(current.get(key()),undefined);
  const shared=createWindowDrafts();
  shared.set(key(),"shared");
  show("two","new transport",shared);
  assert.equal(current,shared);
  show("two","new transport");
  assert.equal(shared.get(key()),"shared");
});

test("workbench restores edits only for the original project, session and authorization generation",async t=>{
  const [{OpenWorkbenchApp}]=await loadShell("open-workbench.js");
  const {root,find}=mount(t), writes=[];
  const request=async(op,args)=>{
    if(op==="research-desk")return {rev:1,source:args.kind,bibtex:{rev:0,source:""}};
    if(op==="save-draft"||op==="bib-save")writes.push(args);
    return {items:[]};
  };
  const click=async el=>{assert.ok(el);el.fire("click");await tick();};
  const editor=()=>find("aria-label","学术文稿排版源码");
  async function show(id,chat,generation,customRequest=request) {
    const initialSnapshot={activeProject:{id,chats:[{id:chat}]},
      session:{id:chat,project:id,messages:[],toolEventStream:{generation,head:0}}};
    root.render(h(OpenWorkbenchApp,{initialSnapshot,customRequest}));
    await click(find("data-workspace-nav","/manuscript"));
    await click(find("data-manuscript-subtab","compile"));
  }
  await show("p","a",3);
  editor().value="private";
  editor().fire("input");await tick();
  for(const args of [["p","b",3],["other","a",3],["p","a",4]]) {
    await show(...args);
    assert.equal(editor().value,"typ");
  }
  await show("p","a",3);
  assert.equal(editor().value,"private");
  await show("p","a",3,(...args)=>request(...args));
  assert.equal(editor().value,"typ");
  assert.deepEqual(writes,[]);
});
