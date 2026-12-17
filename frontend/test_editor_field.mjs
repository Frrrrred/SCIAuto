import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import test from "node:test";
import { setImmediate as tick } from "node:timers/promises";
import { h, mount } from "./tests/shell_dom.mjs";

// Mount the original home component. Only the packaged rich editor and popup are stand-ins.
const home = new URL("./ui/home.js", import.meta.url).href;
const runtime = new URL("./open_shell/jsx-runtime.js", import.meta.url).href;
const widgets = "data:text/javascript," + encodeURIComponent(`
  export let HomeMenus,t,h,r,a,c,l,Editor,Suggestions,taskIcon,ContextStrip,MemberPicker;
  export const commands=[{slug:"plan"}];
  export function bind(field, popup) { Editor=field; Suggestions=popup; }
`);
(await import(widgets)).bind(
  ({ref, ...props}) => { if(ref.current) ref.current.input = props; return null; },
  ({sections, term, onPick}) => h("div", {"aria-label":term}, sections.flatMap(s => s.items).map(row =>
    h("button", {key:row.id, onClick:()=>onPick(row)}, row.primary)))
);
const hooks = registerHooks({
  resolve(id, context, next) {
    if (context.parentURL !== home) return next(id, context);
    return {shortCircuit:true, url:id === "./sciauto-jsx-runtime.js" ? runtime : widgets};
  },
});
const {EditorField} = await import(home).finally(() => hooks.deregister());

function field(t) {
  t.mock.timers.enable({apis:["setTimeout"]});
  const {box, root} = mount(t);
  const requests = [], picks = [], edits = [];
  const editor = {current:{
    applyMentionToken:value=>picks.push(value), applyPick:row=>picks.push(row.kind),
    setText:(text, preserve)=>edits.push([text, preserve]),
  }};
  const state = {
    setup:{target:"p"}, tasks:[{id:"1", title:"实验任务"}], skills:[{slug:"plot",label:"绘图"}],
    members:{upload:()=>picks.push("upload")},
    request(op, body, signal) {
      const call = Promise.withResolvers();
      requests.push({op, body, signal, ...call});
      return call.promise;
    },
  };
  const props = {
    editor, state, draft:"原稿", onDraft:text=>edits.push(text),
    form:{current:{requestSubmit:()=>picks.push("submit")}}, remember:row=>picks.push(row.id),
  };
  function render() { root.render(h(EditorField, props)); }
  render();
  return {
    requests, picks, edits, state, props, box, render, root,
    input:()=>editor.current.input,
    trigger:async (query, char="@") => { editor.current.input.onTriggerChange({query,char,key:char}); await tick(); },
    fire:()=>t.mock.timers.tick(120),
    pick:label=>box.all().find(el=>el.tagName==="BUTTON" && el.textContent===label).fire("click"),
  };
}

function reply(req, name) {
  req.resolve({items:[{kind:"file",label:name,value:"观测/"+name}]});
  return tick();
}

test("search waits for typing to settle and drops old references before the next query", async t=>{
  const f=field(t);
  assert.equal(f.input().onPanelKey({key:"Tab"}),false);
  assert.match(f.input().placeholder,/输入研究问题/);
  await f.trigger("a");
  t.mock.timers.tick(119);
  await f.trigger("ab");
  assert.equal(f.box.firstChild.firstChild.attrs["aria-label"],"@ ab");
  f.fire();
  assert.equal(f.requests.length,1);
  const first=f.requests[0];
  assert.equal(first.op,"lab-resources");
  assert.deepEqual(first.body,{project:"p",op:"r16-mentions",args:{query:"ab", chat:"", limit:14}});
  await reply(first,"ab.csv");
  assert.equal(f.box.textContent,"ab.csv");
  await f.trigger("abc");
  assert.equal(f.box.textContent,"");
  await f.trigger("ab");
  assert.equal(f.box.textContent,"");
  f.fire();
  await reply(f.requests[1],"ab 2.csv");
  f.pick("ab 2.csv");
  await tick();
  assert.deepEqual(f.picks,["@file:"+encodeURIComponent("观测/ab 2.csv")]);
  assert.equal(f.box.textContent,"");
});

test("autocomplete binds the selected memory revision and leaves legacy and file references unchanged", async t=>{
  const f=field(t);
  for (const item of [
    {kind:"memory",value:"a#1",version:"v1/x",label:"核准版"},
    {kind:"memory",value:"old",label:"旧记录"},
    {kind:"file",value:"raw.csv",version:"ignore",label:"文件"},
  ]) {
    await f.trigger(item.label);
    f.fire();
    f.requests.at(-1).resolve({items:[item]});
    await tick();
    f.pick(item.label);
    await tick();
  }
  assert.deepEqual(f.picks,["@memory:a%231#v1%2Fx","@memory:old","@file:raw.csv"]);
});

test("legacy editor preserves the backend's versioned file and directory mention tokens", async t=>{
  const f=field(t);
  const tokens=[];
  for (const kind of ["file","folder"]) {
    const mentionToken="@"+kind+":观察%20A#v1-123";
    tokens.push(mentionToken);
    await f.trigger(kind);
    f.fire();
    f.requests.at(-1).resolve({items:[{kind,value:"观察 A",label:kind,mentionToken}]});
    await tick();
    f.pick(kind);
    await tick();
  }
  assert.deepEqual(f.picks,tokens);
});

test("project or chat changes immediately remove previously selectable references", async t=>{
  const f=field(t);
  await f.trigger("");
  for (const [i, patch] of [{setup:{target:"q"}},{project:"r",chat:"a"},{chat:"b"}].entries()) {
    f.fire();
    await reply(f.requests[i],"secret.csv");
    assert.equal(f.box.textContent,"secret.csv实验任务");
    Object.assign(f.state,patch);
    f.render();
    assert.equal(f.box.textContent,"实验任务");
    await tick();
  }
  f.fire();
  assert.equal(f.requests.at(-1).body.project,"r");
  assert.equal(f.requests.at(-1).body.args.chat,"b");
  f.requests.at(-1).reject(Error("offline"));
  await tick();
  f.pick("实验任务");
  assert.deepEqual(f.picks,["1","conversation"]);
});

test("obsolete requests are aborted and transports ignoring cancellation cannot replace the active list", async t=>{
  const f=field(t);
  await f.trigger("old"); f.fire();
  await f.trigger("new"); f.fire();
  assert.equal(f.requests[0].signal?.aborted,true);
  await reply(f.requests[1],"new.csv");
  await reply(f.requests[0],"old.csv");
  assert.equal(f.box.textContent,"new.csv");
  await f.trigger("blur"); f.fire();
  f.input().onBlur();
  await tick();
  assert.equal(f.requests[2].signal.aborted,true);
  await reply(f.requests[2],"blur.csv");
  assert.equal(f.box.textContent,"");
  await f.trigger("last"); f.fire();
  f.root.unmount();
  assert.equal(f.requests[3].signal.aborted,true);
});

test("the slash menu, attachments and selection-preserving draft updates still work", async t=>{
  const f=field(t), events=[];
  const descriptor=Object.getOwnPropertyDescriptor(globalThis,"window");
  Object.defineProperty(globalThis,"window",{configurable:true,value:{dispatchEvent:e=>events.push(e.type)}});
  t.after(()=>descriptor ? Object.defineProperty(globalThis,"window",descriptor) : delete globalThis.window);
  await f.trigger("pl","/");
  f.fire();
  assert.equal(f.requests.length,0);
  assert.deepEqual(events,["sciauto-skills-changed"]);
  assert.equal(f.box.textContent,"/plan/plot");
  f.pick("/plot");
  f.input().onAddFiles([]);
  f.input().onSubmit();
  assert.deepEqual(f.picks,["plot","skill","upload","submit"]);
  f.input().onTextChange("输入");
  f.props.draft="输入"; f.render();
  f.props.draft+="附加"; f.render();
  f.props.draft="新稿"; f.state.disabled=true; f.render();
  assert.equal(f.input().onAddFiles,undefined);
  assert.deepEqual(f.edits,["输入",["输入附加",true],["新稿",false]]);
});

test("switching transports drops the prior list and unavailable search keeps local tasks",async t=>{
  const f=field(t);
  delete f.state.setup;
  f.state.placeholder="下一轮"; f.render();
  assert.equal(f.input().placeholder,"下一轮");
  await f.trigger(""); f.fire();
  assert.equal(f.requests[0].body.project,"");
  await reply(f.requests[0],"old.csv");
  f.state.request=async()=>({items:{}});
  f.render();
  assert.equal(f.box.textContent,"实验任务");
  await tick(); f.fire(); await tick();
  assert.equal(f.box.textContent,"实验任务");
  f.state.request=undefined; f.render(); await tick(); f.fire();
  f.pick("实验任务");
  assert.deepEqual(f.picks,["1","conversation"]);
});

test("a draft append during IME composition preserves the committed input and cursor",async t=>{
  const f=field(t);
  // Invoke the wrapper's capture callbacks around the editor's final input event.
  const wrapper=f.box.firstChild;
  wrapper.fire("compositionstartcapture");
  f.props.draft="原稿附注"; f.render();
  assert.deepEqual(f.edits,[]);
  wrapper.fire("compositionendcapture");
  f.input().onTextChange("原稿已修改");
  await tick();
  assert.deepEqual(f.edits,["原稿已修改",["原稿已修改附注",true],"原稿已修改附注"]);
});

test("a queued composition cannot overwrite a newer draft replacement",async t=>{
  const f=field(t);
  f.box.firstChild.fire("compositionstartcapture");
  f.props.draft="原稿附注"; f.render();
  f.box.firstChild.fire("compositionendcapture");
  f.props.draft="新稿"; f.render();
  await tick();
  assert.deepEqual(f.edits,[["新稿",false]]);
});

test("a new composition postpones a queued replacement and a detached editor drops it",async t=>{
  const f=field(t), wrapper=f.box.firstChild;
  wrapper.fire("compositionstartcapture");
  f.props.draft="替换"; f.render();
  wrapper.fire("compositionendcapture");
  wrapper.fire("compositionstartcapture");
  await tick();
  assert.deepEqual(f.edits,[]);
  wrapper.fire("compositionendcapture");
  await tick();
  assert.deepEqual(f.edits,[["替换",false],"替换"]);
  wrapper.fire("compositionstartcapture");
  f.props.draft="另一个稿件"; f.render();
  wrapper.fire("compositionendcapture");
  f.props.editor.current=null;
  await tick();
  f.props.draft="关闭"; f.render();
  assert.deepEqual(f.edits,[["替换",false],"替换"]);
});
