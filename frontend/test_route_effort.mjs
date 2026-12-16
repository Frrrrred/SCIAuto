import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";
import {ChatState} from "./ui/chat-state.mjs";

const [{ResearchComposerDock},api,picker] = await loadShell(
  "components/shell-chrome.js", "api/turn-submit.js", "../ui/model-picker.js");
const route = "ccs-test--account-a/orbit";
const other = "ccs-test--account-b/orbit";
const caps = (levels, reason="") => ({
  supportsEffort:true, effortLevels:levels, effortReason:reason,
  defaults:{mode:"quick",effort:"default"},
});
function catalog(){
  return {
    version:"v1",recommended:route,items:[route,other].map(id=>({id,label:"Orbit",supportsEffort:true})),
    capabilities:{[route]:caps(["low","high"]),[other]:caps(["medium"])},
  };
}
async function dock(t,capabilities,effortLevel){
  const {root,box,find}=mount(t);
  const spec=catalog();
  spec.capabilities[route]=capabilities;
  root.render(h("section",null,h(ResearchComposerDock,{draft:"",projectId:"p",sessionId:"c",sessionModel:route,
    catalog:spec, catalogReady:true,writable:true,effortLevel})));
  await tick();
  find("data-composer-session-options-trigger","true").fire("click");
  await tick();
  return {text:box.textContent,choice:value=>find("data-session-opt-effort",value)};
}
test("a restricted route exposes only the supported settings and describes unavailable choices",async t=>{
  const ui=await dock(t,caps(["low","high"],"渠道仅提供低和高两档"),"max");
  assert.equal(ui.choice("default").attrs["data-active"],"true");
  assert.match(ui.text,/渠道仅提供低和高两档/);
  for(const value of ["default","low","high"])assert.ok(!("disabled" in ui.choice(value).attrs));
  for(const value of ["medium","xhigh","max"])assert.ok("disabled" in ui.choice(value).attrs);
});
test("missing, malformed or empty declarations cannot unlock the six-level control",async t=>{
  for(const levels of [null,[],["default","rocket"],"high"]){
    const ui=await dock(t,caps(levels,"未获渠道确认"),"high");
    assert.ok("disabled" in ui.choice("high").attrs);
    assert.match(ui.text,/未获渠道确认/);
  }
});
async function submit({model=route,session,effortLevel,catalogue=catalog()}={}){
  const calls=[];
  await api.dispatchWorkbenchPrompt({
    rawText:"compare group means",curPid:"p",curCid:session?"chat":"",session,
    homeModel:model,effortLevel,catalog:catalogue,stagedFiles:[],
    req:async(name,args)=>{calls.push([name,args.model,args.options]);return {id:"chat"};},
    store:{patch(){}},setStagedFiles(){},followProject(){},
  });
  assert.equal(calls.length,1);
  return calls[0];
}
test("the first request uses route defaults and an unbound chat honors explicit low",async()=>{
  assert.deepEqual(await submit(),["start-home-turn",route,{mode:"research",effort:"default"}]);
  assert.deepEqual(await submit({session:{},effortLevel:"low"}),["send-turn",route,{mode:"quick",effort:"low"}]);
});
test("rerouted requests cannot carry unsupported saved tiers to a same-label model",async()=>{
  const session={model:other,options:{mode:"solo",effort:"high",responseStyle:"reviewer"}};
  assert.deepEqual(await submit({session}),["send-turn",other,{mode:"solo",effort:"default",responseStyle:"reviewer"}]);
  assert.deepEqual(await submit({model:other,effortLevel:"medium"}),["start-home-turn",other,{mode:"research",effort:"medium"}]);
});
test("switching an existing chat reconciles against the new route on both shells",async()=>{
  const options={mode:"research",effort:"high"};
  const choices=[];
  const req=async(action,body)=>{
    if(action==="choose")return {model:body.model,options};
    assert.equal(action,"options");
    choices.push(body.options.effort);
    return {model:body.model,options:body.options};
  };
  const original={id:"c",project:"p",model:route,options};
  const ctx={writable:true,ownsSelection:()=>true,canUseCatalog:()=>true,curPid:"p",curCid:"c",catalog:catalog(),
    req,loadSession:async()=>{},lock:{current:false},session:original};
  let state={session:original};
  ctx.store={getSnapshot:()=>state,patch:patch=>{state={...state,...patch};}};
  assert.equal(await api.chooseComposerModel(ctx,other),true);
  assert.equal(state.session.options.effort,"default");
  const chat=new ChatState(original,false,req,()=>{},()=>{});
  chat.catalog=catalog();
  assert.equal(await chat.choose(other),true);
  assert.equal(chat.session.options.effort,"default");
  assert.deepEqual(choices,["default","default"]);
});
test("legacy picker and dispatch retain compatible choices and discard stale ones",()=>{
  const model={id:other,...caps(["medium"])};
  const old={mode:"plan",effort:"high"};
  assert.deepEqual(picker.reconcileEffortForModel(model,old),{mode:"plan",effort:"default"});
  assert.equal(picker.reconcileEffortForModel(model,{...old,effort:"medium"}).effort,"medium");
  assert.equal(old.effort,"high");
});

test("home effort selection belongs to one project, draft, catalogue and exact model",async()=>{
  const state={homeModel:route,catalog:catalog(),activeProject:{id:"p"}};
  const ctx={writable:true,ownsSelection:()=>true,canUseCatalog:()=>true,curPid:"p",curCid:"",
    catalog:state.catalog,lock:{current:false},store:{patch:data=>Object.assign(state,data)}};
  await api.changeComposerEffort(ctx,route,"low");
  assert.equal(api.composerEffort(state),"low");
  await api.changeComposerEffort(ctx,route,"max");
  assert.equal(api.composerEffort(state),"low");
  for(const change of [{homeModel:other},{activeProject:{id:"q"}},{session:{id:"another"}},
      {catalog:{...state.catalog,version:"v2"}}])assert.equal(api.composerEffort({...state,...change}),undefined);
});
