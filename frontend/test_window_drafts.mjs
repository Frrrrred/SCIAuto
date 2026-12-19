import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{createWindowDrafts, draftScope, useWindowDrafts}]=await loadShell("store/window-drafts.js");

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
