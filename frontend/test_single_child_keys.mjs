import test from "node:test";
import assert from "node:assert/strict";
import { n,renderToHtml } from "./open_shell/jsx-runtime.js";
import { mount,h,tick } from "./tests/shell_dom.mjs";

const React=n();

test("a new root or directly returned key disposes the old instance exactly once",async t=>{
  const {root,box}=mount(t),disposed=[];
  function View({id}) {
    const [held]=React.useState(id);
    React.useLayoutEffect(()=>()=>disposed.push(held),[]);
    return h("b",null,held);
  }
  const Parent=({id})=>h(View,{id,key:id});
  const show=async (key,id)=>{root.render(h(Parent,{key,id}));await tick();return box.firstChild;};
  const first=await show("p","doc");
  assert.equal(await show("p","doc"),first);
  assert.deepEqual(disposed,[]);
  assert.notEqual(await show("p","other"),first);
  assert.equal(box.textContent,"other");
  assert.deepEqual(disposed,["doc"]);
  await show("q","other");
  assert.deepEqual(disposed,["doc","other"]);
});

test("shared HTML render state honors root and directly returned keys",()=>{
  const ctx={componentStore:new Map(),pendingEffects:[],pendingLayoutEffects:[]};
  const Text=({id})=>React.useState(id)[0];
  const Parent=({id,part})=>h(Text,{key:part,id});
  const draw=(key,part,id)=>renderToHtml(h(Parent,{key,part,id}),ctx);
  assert.equal(draw("p","a","first"),"first");
  assert.equal(draw("p","a","again"),"first");
  assert.equal(draw("p","b","second"),"second");
  assert.equal(draw("q","b","third"),"third");
});
