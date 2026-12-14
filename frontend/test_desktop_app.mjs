import assert from "node:assert/strict";
import {registerHooks} from "node:module";
import {setImmediate as tick} from "node:timers/promises";
import test from "node:test";

// Load the unmodified desktop entry. Only its external renderer and RPC boundary are simulated.
const app = new URL("./ui/app.js", import.meta.url).href;
const stub = `
export const n=()=>globalThis.renderer, createRoot=()=>({render:tree=>globalThis.root=tree}),
  useDesktop=()=>({}), subscribeEvents=(f,fn)=>globalThis.events(f,fn),
  resolveStudioIntent=(intent,seq)=>({...intent,tab:"changes",subview:intent.kind,seq:seq+1}),
  Shell="Shell",LinkTransport={},r=0,s=0,t=0,o=0,p=0,h=0,g=0,i=0,a=0;
export let downloadFile,Completion,Actions,ToolCard,HomeEditor,draftTarget,Workbench,ChatComposer,Reply,
  SearchDialog,TaskEdit,SessionTabs,Archives,SubagentSwimlanesPanel,ChatInstructions,flushInstructions,
  quitFromWindow,StudioWorkspace,StudioToggleBar,CompactSources,GitForkSvg,BookSvg,TerminalSvg,ChartSvg,
  DiffSvg,ExternalSvg,AttachmentFormatIcon,PlusSvg,GoalCard,FileChangeCard,EditFile,ToolPermissions;`;
const hooks = registerHooks({resolve(name,context,next) {
  if (context.parentURL?.startsWith(app))
    return {shortCircuit:true, url:"data:text/javascript,"+encodeURIComponent(stub)};
  return next(name,context);
}});
test.after(()=>hooks.deregister());

function makeRenderer() {
  let cursor, state = [], effects = [], model;
  const initialize = value => typeof value === "function" ? value() : value;
  return {
    Component:class {}, setTheme(){},
    createElement(type, props, ...children) {
      if (type === "Shell") model=props.model;
      return {type,props,children};
    },
    useRef(current){return state[cursor++] ??= {current};},
    useState(initial) {
      const k=cursor++;
      if (!(k in state)) state[k]=initialize(initial);
      return [state[k], value=>state[k]=typeof value==="function" ? value(state[k]) : value];
    },
    useEffect(start,deps) {
      const k=cursor++, last=state[k];
      if (last && deps.every((d,i)=>Object.is(d,last.deps[i]))) return;
      effects.push(()=>{last?.stop?.(); state[k]={deps,stop:start()};});
    },
    draw() {
      cursor=0;
      globalThis.root.children[0].children[0].type();
      for (const effect of effects.splice(0)) effect();
      return model;
    },
    stop(){for(const item of state) item?.stop?.();}
  };
}

let instance=0;
async function mount(t,storage=new Map()) {
  const renderer=makeRenderer(), subscriptions=new Set(), calls=[];
  const win=Object.assign(new EventTarget(),{innerWidth:1300});
  const responses={
    navigation:()=>({projects:[],tasks:[]}), open:({project})=>({id:project}),
    conversation:({chat,project})=>({id:chat,project}),
    "mission-control":()=>({ok:true,summary:{inboxCount:2}}),appearance:()=>({theme:"light"})
  };
  const local={getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)};
  Object.assign(globalThis,{
    renderer,window:win,location:new URL("https://local.test/project/p/chat/c"),document:{getElementById(){}},
    localStorage:local,sessionStorage:local,history:{state:null},BroadcastChannel:class extends EventTarget {},
    events(filter,fn){const sub={filter,fn}; subscriptions.add(sub);return ()=>subscriptions.delete(sub);},
    async fetch(url,{body,signal}) {
      const action=url.slice(7), args=JSON.parse(body);
      calls.push({action,args,signal});
      const data=await responses[action](args);
      return {ok:true,json:async()=>data};
    }
  });
  await import(app+"?test="+ ++instance);
  t.after(()=>{renderer.stop();assert.equal(subscriptions.size,0);});
  async function settle() {renderer.draw(); await tick(); renderer.draw(); await tick();return renderer.draw();}
  const model=await settle();
  assert.equal(model.project?.id,"p");
  function emit(topic){
    for(const {filter,fn} of subscriptions)
      if(topic==="resync"||!filter.topics||filter.topics.includes(topic)) fn({topic,project:"p",chat:"c"});
  }
  return {renderer,model,calls,responses,emit,settle,win};
}

test("desktop burst refresh has one active read and one trailing read per resource",async t=>{
  const {calls,emit,responses,renderer}=await mount(t);
  const gate=Promise.withResolvers();
  const counts=()=>["mission-control","conversation"].map(action=>calls.filter(c=>c.action===action).length);
  let revision=3;
  responses["mission-control"]=async()=>{const inboxCount=revision;await gate.promise;return {ok:true,summary:{inboxCount}};};
  responses.conversation=async()=>{await gate.promise;return {id:"c",project:"p"};};
  calls.length=0;
  emit("turn");
  await tick();
  revision=7;
  for(let i=0;i<100;i++)emit("turn");
  await tick();
  assert.deepEqual(counts(),[1,1]);
  gate.resolve();
  await tick();
  assert.deepEqual(counts(),[2,2]);
  assert.equal(renderer.draw().inboxCount,7);
});

test("a resync updates both surfaces, teardown cancels requests and suppresses queued reads",async t=>{
  const {calls,responses,emit,renderer}=await mount(t);
  const gate=Promise.withResolvers();
  responses["mission-control"]=responses.conversation=()=>gate.promise;
  calls.length=0;
  emit("resync");
  await tick();
  emit("turn");
  renderer.stop();
  gate.resolve({});
  await tick();
  assert.equal(calls.length,2);
  assert.ok(calls.every(c=>c.signal?.aborted));
});

test("clean-window handoff deduplicates clicks and cannot navigate over a later route",async t=>{
  const {win,responses,calls,settle}=await mount(t);
  const gate=Promise.withResolvers();
  responses["lab-resources"]=()=>gate.promise;
  const handoff=()=>win.dispatchEvent(new CustomEvent("sciauto-trigger-handoff",{detail:{}}));
  const navigations=[];
  history.pushState=(_,__,path)=>navigations.push(path);
  handoff(); handoff();
  location.pathname="/project/q/chat/d";
  win.dispatchEvent(new Event("popstate"));
  await settle();
  gate.resolve({id:"successor",project:"p",bootstrapPrompt:"keep me"});
  await tick();
  assert.equal(calls.filter(c=>c.action==="lab-resources").length,1);
  assert.deepEqual(navigations,[]);
  assert.equal(sessionStorage.getItem("sciauto.draft.successor"),"keep me");
});

test("an unconfirmed handoff retries the same intent and rejects mismatched receipts",async t=>{
  const {win,responses,calls}=await mount(t);
  const paths=[];
  history.pushState=(_,__,path)=>paths.push(path);
  globalThis.PopStateEvent=Event;
  const handoff=()=>win.dispatchEvent(new CustomEvent("sciauto-trigger-handoff",{detail:{note:"keep"}}));
  responses["lab-resources"]=()=>({project:"foreign",sourceChat:"c",id:"wrong",bootstrapPrompt:"ignore"});
  handoff();
  await tick();
  assert.deepEqual(paths,[]);
  assert.equal(sessionStorage.getItem("sciauto.draft.wrong"),undefined);
  responses["lab-resources"]=()=>({project:"p",sourceChat:"c",id:"confirmed"});
  handoff();
  await tick();
  const intents=calls.filter(c=>c.action==="lab-resources").map(c=>c.args.args.intent);
  assert.match(intents[0],/^[a-f0-9]{32}$/);
  assert.equal(intents[0],intents[1]);
  assert.deepEqual(paths,["/project/p/chat/confirmed"]);
});

test("desktop keeps the existing rail storage keys, bounds widths and restores the saved preference",async t=>{
  const saved=new Map();
  const {model,renderer}=await mount(t,saved);
  assert.equal(model.studio.open,true);
  assert.equal(model.studio.activeTab,"context");
  model.setRailWidth(740);
  model.closeStudio();
  assert.equal(localStorage.getItem("sciauto.rail.width"),"520");
  assert.equal(localStorage.getItem("sciauto.rail.collapsed"),"1");
  assert.equal(renderer.draw().studio.open,false);
  const reopened=await mount(t,saved);
  assert.equal(reopened.model.studio.open,false);
  assert.equal(reopened.model.studio.railWidthPx,520);
  reopened.model.toggleStudio({id:"c"});
  assert.equal(localStorage.getItem("sciauto.rail.collapsed"),undefined);
  reopened.model.setRailWidth(175);
  assert.equal(reopened.renderer.draw().studio.railWidthPx,300);
});

test("explicit terminal close stays closed and changing projects forgets old studio intent",async t=>{
  const {win,model,renderer,settle}=await mount(t);
  const terminal=open=>win.dispatchEvent(new CustomEvent("sciauto-toggle-terminal",{detail:{open}}));
  terminal(false);
  assert.equal(renderer.draw().terminalOpen,false);
  terminal(true);
  assert.equal(renderer.draw().terminalOpen,true);
  terminal(false);
  model.toggleGit("c");
  assert.equal(renderer.draw().gitSession,"c");
  location.pathname="/project/next/chat/c";
  win.dispatchEvent(new Event("popstate"));
  const next=await settle();
  assert.equal(next.project.id,"next");
  assert.equal(next.studio.intent,null);
  assert.equal(next.studio.activeTab,"context");
});
