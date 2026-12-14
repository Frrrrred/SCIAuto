import test from "node:test";
import assert from "node:assert/strict";
import {registerHooks} from "node:module";

const react = {
  createContext:()=>({Provider:"provider"}),
  createElement:(type,props,...children)=>({type,props,children}),
  useReducer:()=>[0,()=>{}],useState:init=>[typeof init==="function"?init():init,()=>{}],
  useRef:()=>({current:null}),useEffect:()=>{},Fragment:"Fragment",
};
globalThis.chatTestReact=react;
const hooks=registerHooks({resolve(s,context,next){
  if(!context.parentURL?.endsWith("/ui/conversation.js"))return next(s,context);
  if(s==="./sciauto-chat-state.js")return next("./chat-state.mjs",context);
  const source=s.includes("jsx-runtime")?"export const n=()=>globalThis.chatTestReact;":
    "export const t='root',n='tooltip-body',h='trigger',r='content',c='group',l='radio',i='markdown',EditorField='editor',AttachmentChips='chips',NativeFiles='files',AddMenu='add',HomeMenus='home-menus',uploadValues=()=>[],fileDrop=()=>{},useSkills=()=>[],selectedSkills=()=>[],MemberPicker='picker',SessionMenu='settings';";
  return {url:"data:text/javascript,"+encodeURIComponent(source),shortCircuit:true};
}});
const {ChatComposer,Reply,Models}=await import("./ui/conversation.js");
hooks.deregister();
function nodes(tree){
  if(!tree || typeof tree!=="object")return [];
  return [tree,...tree.children.flat(Infinity).flatMap(nodes)];
}
test("partial and completed replies use original rich renderer with safe HTML policy",()=>{
  for(const streaming of [false,true]){
    const reply=Reply({text:"**ok**",streaming});
    assert.equal(reply.props.mode,streaming?"streaming":"static");
    assert.equal(reply.props.skipHtml,true);
    assert.equal(reply.props.parseIncompleteMarkdown,streaming);
    assert.deepEqual(reply.children,["**ok**"]);
  }
});
test("the restored editor, attachment picker and compound menu belong to the session",()=>{
  let draft;
  const all=nodes(ChatComposer({initial:{project:"p",id:"c"},project:{id:"p"},draft:"初稿",onDraft:x=>draft=x,reader:true}));
  const field=all.find(n=>n.type==="editor");
  assert.equal(field.props.draft,"初稿"); field.props.onDraft("草稿");assert.equal(draft,"草稿");
  assert.equal(field.props.state.disabled,true);
  assert.equal(all.find(n=>n.type==="settings").props.chat.session.id,"c");
  assert.equal(all.find(n=>n.props?.["aria-label"]==="发送").props.disabled,true);
  assert.equal(all.find(n=>n.type==="files").props.disabled,true);
});
test("conversation submission preserves the staged attachment receipt from the saved draft",async t=>{
  const {ChatState}=await import("./ui/chat-state.mjs");
  const attachment={name:"fixture.txt",stagedPath:"uploads/01020304-fixture.txt",stagedReceipt:"b".repeat(48),
    sha256:"a".repeat(64),size:3,kind:"text",text:"display"};
  const original=Object.getOwnPropertyDescriptor(globalThis,"sessionStorage");
  Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:{
    getItem:key=>key==="sciauto.files.p.c"?JSON.stringify([attachment]):null}});
  t.after(()=>original?Object.defineProperty(globalThis,"sessionStorage",original):delete globalThis.sessionStorage);
  const send=t.mock.method(ChatState.prototype,"send",()=>{});
  const tree=ChatComposer({initial:{project:"p",id:"c"},project:{id:"p"},draft:"summarize",onDraft:()=>{}});
  nodes(tree).find(n=>n.type==="form").props.onSubmit({preventDefault(){}});
  assert.deepEqual(send.mock.calls[0].arguments[2],[attachment]);
});
test("the home menu keeps its published model list and reload-on-open behavior",()=>{
  let opens=0;
  for(const items of [[],[{id:"a",label:"Alpha"}]]){
    const tree=Models({items,model:items[0]?.id,label:items[0]?.label,reload:()=>opens++});
    const radio=nodes(tree).filter(n=>n.type==="radio");
    assert.equal(radio.length,items.length);
    if(radio.length)assert.deepEqual(radio[0].children,["Alpha"]);
    tree.props.onOpenChange(false);tree.props.onOpenChange(true);
  }
  assert.equal(opens,2);
});
