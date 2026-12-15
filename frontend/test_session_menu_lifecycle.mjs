import assert from "node:assert/strict";
import test from "node:test";
import {registerHooks} from "node:module";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";
import {ChatState} from "./ui/chat-state.mjs";

const [{ResearchComposerDock}]=await loadShell("components/shell-chrome.js");
// Render the full compatibility template at its real file URL. Only adapt its generated imports.
const runtime=new URL("./open_shell/jsx-runtime.js",import.meta.url).href;
const shims={
  "./sciauto-jsx-runtime.js":`export {n} from "${runtime}"; export const t=()=>({})`,
  "./dropdown-menu-Dargi7P8.js":`
    import {n} from "${runtime}";
    const h=n().createElement;
    export const t="section", hTrigger="button", r="div", f="div", m="strong", a="button", p="div", l="button";
    export {hTrigger as h};
    export function c({children,onValueChange}) {
      return h("div",null,[children].flat(Infinity).map(item=>h("button",{
        key:item.key,disabled:item.props.disabled,"data-value":item.props.value,
        onClick:()=>onValueChange(item.props.value)},item.children)));
    }
  `,
  "./sciauto-tool-permissions.js":"export const resolveEffectivePreset=data=>data.preset",
  "./sciauto-command-card.js":"export const CommandCard=()=>null,locateCommand=()=>null",
};
const aliases={"./sciauto-use-read.js":"./ui/use-read.js","./sciauto-prose-craft.js":"./ui/prose-craft.js",
  "./sciauto-icons.js":"./ui/icons.js","./sciauto-button-primitive.js":"./open_shell/button-primitive.js",
  "./sciauto-model-icon.js":"./open_shell/button-primitive.js"};
const hooks=registerHooks({resolve(id,ctx,next){
  if(aliases[id])return {url:new URL(aliases[id],import.meta.url).href,shortCircuit:true};
  if(shims[id])return {url:"data:text/javascript,"+encodeURIComponent(shims[id]),shortCircuit:true};
  return next(id,ctx);
}});
const [{SessionMenu},{GoalCard}]=await Promise.all([
  import("./ui/session-menu.in.js"),import("./ui/goals.js"),
]).finally(()=>hooks.deregister());

const items=[{id:"a",label:"Primary",window:120000},{id:"b",label:"Reviewer"}];
async function restored(t, request, settings={}) {
  const {root,box,find}=mount(t);
  const chat=new ChatState({id:"one",project:"p",model:"a",options:{mode:"research",effort:"high"}},false,
    request,()=>{},()=>{});
  chat.catalog={version:"v",items};
  const draw=async(next=chat)=>{root.render(h(SessionMenu,{chat:next,...settings}));await tick();};
  await draw();
  return {chat,draw,box,choice:id=>find("data-value",id)};
}

test("a failed mode change preserves the current execution flags and exposes the backend error",async t=>{
  const ui=await restored(t,async op=>{if(op==="options")throw Error("connection lost");return {};});
  ui.choice("cluster").fire("click");await tick();
  assert.equal(ui.chat.notice,"connection lost");
  assert.equal(Boolean(ui.chat.clusterMode),false);
});

test("a second mode click or a late save cannot set flags after changing session",async t=>{
  const wait=Promise.withResolvers();
  let count=0;
  const ui=await restored(t,async op=>{if(op!=="options")return {};count++;return wait.promise;});
  ui.choice("delegate").fire("click");
  ui.choice("cluster").fire("click");
  await ui.draw({...ui.chat,scope:{project:"p",chat:"two"}});
  wait.resolve({options:{mode:"research",effort:"high"}});await tick();
  assert.equal(count,1);
  assert.equal(Boolean(ui.chat.clusterMode||ui.chat.delegateMode),false);
});

test("restored template handles missing connector metadata and limits reviewer choices",async t=>{
  const ui=await restored(t,async()=>({canProbe:true,items:[null,{}, {name:"Tool",version:"tool1",config:{type:"sse"}}]}));
  assert.match(ui.box.textContent,/120k/);
  assert.equal(ui.choice("a"),undefined);
  ui.choice("b").fire("click");assert.equal(ui.chat.reviewerMode,"b");
  ui.choice("tool1").fire("click");assert.deepEqual(ui.chat.researchConnector,{name:"Tool",version:"tool1"});
});

test("restored mode changes wait for the saved wire mode, leaving other settings intact",async t=>{
  const ui=await restored(t,async(op,args)=>op==="options"?{options:args.options}:{});
  ui.choice("delegate").fire("click");await tick();
  assert.equal(ui.chat.delegateMode,true);assert.equal(ui.chat.clusterMode,false);
  await ui.draw();
  ui.choice("plan").fire("click");await tick();
  assert.deepEqual(ui.chat.session.options,{mode:"plan",effort:"high"});
  assert.equal(ui.chat.delegateMode,false);
});

async function dock(t,props={}) {
  const {root,find}=mount(t);
  const draw=async(sessionId="chat")=>{
    root.render(h("section",null,h(ResearchComposerDock,{draft:"",agentMode:"dual",projectId:"p",sessionId,
      writable:true,sessionModel:"a",catalog:{items},...props})));
    await tick();
  };
  await draw();
  find("data-composer-session-options-trigger","true").fire("click");await tick();
  return {draw,find};
}

test("multi-agent selectors submit distinct analyst and review channels even with identical labels",async t=>{
  const choices=[];
  const props={agentMode:"multi",catalogReady:true,sessionModel:"lead",
    catalog:{items:["lead","first","second"].map(id=>({id,label:"demo"}))},
    onSelectTeam:(...args)=>choices.push(args)};
  const ui=await dock(t,props);
  const analyst=ui.find("aria-label","分析模型");
  assert.match(analyst.textContent,/demo · first/);
  analyst.fire("change",{target:{value:"first"}});
  props.teamSelection={analyst:"first"};
  await ui.draw();
  const reviewer=ui.find("aria-label","审校模型");
  assert.doesNotMatch(reviewer.textContent,/demo · (lead|first)/);
  reviewer.fire("change",{target:{value:"second"}});
  assert.deepEqual(choices,[["first",""],["first","second"]]);
});

test("the official default channel keeps three team roles distinct without exposing route IDs in labels",async t=>{
  const choices=[];
  const items=["gpt-main","gpt-analysis","gpt-check"].map(slug=>({
    id:"ccs-via-official--"+slug,label:slug+" · ChatGPT Official · Codex",
  }));
  const [primary,analyst,reviewer]=items.map(row=>row.id);
  const props={agentMode:"multi",catalogReady:true,sessionModel:primary,catalog:{items},
    onSelectTeam:(...args)=>choices.push(args)};
  const ui=await dock(t,props);
  const select=ui.find("aria-label","分析模型");
  assert.match(select.textContent,/gpt-analysis · ChatGPT Official/);
  assert.doesNotMatch(select.textContent,/ccs-via-official|Official · Codex/);
  select.fire("change",{target:{value:analyst}});
  props.teamSelection={analyst};
  await ui.draw();
  const review=ui.find("aria-label","审校模型");
  assert.doesNotMatch(review.textContent,/gpt-main|gpt-analysis|ccs-via-official/);
  assert.match(review.textContent,/gpt-check · ChatGPT Official/);
  review.fire("change",{target:{value:reviewer}});
  assert.deepEqual(choices,[[analyst,""],[analyst,reviewer]]);
});

test("automatic dispatch distinguishes roles, separate contexts and permission checks",async t=>{
  const ui=await dock(t,{agentMode:"multi",catalogReady:true,onSelectTeam(){}});
  const note=ui.find("data-team-policy","auto");
  assert.match(note.textContent,/明确.*并行.*两.*独立/);
  assert.match(note.textContent,/同一主模型.*上下文/);
  assert.match(note.textContent,/权限.*额外.*2 次/);
  assert.match(note.textContent,/不能读取工程文件/);
  assert.match(note.textContent,/次数.*费用.*不自动分派/);
});

test("adaptive teaming is opt-in, starts with no extra models and distinguishes duplicate labels",async t=>{
  const changes=[];
  const props={agentMode:"multi",catalogReady:true,sessionModel:"a",catalog:{version:"v",items:[
    {id:"a",label:"Primary"},{id:"b",label:"Other"},{id:"c",label:"Other"}]},
    onSelectTeam(){},onSelectAdaptive:value=>changes.push(value)};
  const ui=await dock(t,props);
  const toggle=()=>ui.find("aria-label","按任务自动组队");
  assert.equal(toggle().attrs["aria-checked"],"false");
  assert.equal(ui.find("data-adaptive-model","b"),undefined);
  toggle().fire("click");
  assert.deepEqual(changes,[{maxAgents:2,models:[]}]);
  const refresh=async()=>{
    props.teamSelection={mode:"adaptive",primary:"a",project:"p",chat:"chat",version:"v",...changes.at(-1)};
    await ui.draw();
  };
  await refresh();
  assert.equal(ui.find("aria-label","分析模型"),undefined);
  assert.equal(ui.find("data-adaptive-model","a"),undefined);
  const limit=ui.find("aria-label","本轮最多角色数");
  assert.match(limit.textContent,/2.*3.*4/);
  limit.fire("change",{target:{value:"4"}});
  await refresh();
  const option=ui.find("data-adaptive-model","b");
  assert.equal(option.attrs["aria-checked"],"false");
  assert.match(option.textContent,/Other · b/);
  option.fire("click");
  await refresh();
  assert.equal(ui.find("data-adaptive-model","b").attrs["aria-checked"],"true");
  assert.equal(ui.find("data-adaptive-model","c").attrs["aria-checked"],"false");
  assert.deepEqual(changes.at(-1),{maxAgents:4,models:["b"]});
  const note=ui.find("data-team-policy","adaptive").textContent;
  assert.match(note,/仅本轮.*主模型/);
  assert.match(note,/目标文字.*工程文件/);
  assert.match(note,/额外.*4 次/);
  toggle().fire("click");
  assert.equal(changes.at(-1),null);
});

test("typing /goal exposes a one-turn choice without switching mode or hiding a user's reviewer",async t=>{
  for(const agentMode of ["single","dual"]){
    const props={agentMode,draft:"/goal 分析图像",catalogReady:true,onSelectAdaptive(){}};
    const ui=await dock(t,props);
    assert.equal(ui.find("aria-label","按任务自动组队").attrs["aria-checked"],"false");
    assert.equal(ui.find("aria-label","分析模型"),undefined);
    if(agentMode==="dual") assert.ok(ui.find("data-session-opt-reviewer","b"));
    props.draft="普通消息";
    await ui.draw();
    assert.equal(ui.find("aria-label","按任务自动组队"),undefined);
  }
});

test("adaptive options respect read-only mode, the extra model cap and expired catalogues",async t=>{
  const items=["a",...Array.from({length:9},(_,i)=>"m"+i)].map(id=>({id}));
  const props={agentMode:"multi",catalogReady:true,sessionModel:"a",catalog:{version:"v",items},
    onSelectTeam(){},onSelectAdaptive(){},writable:false};
  const ui=await dock(t,props);
  assert.ok("disabled" in ui.find("aria-label","按任务自动组队").attrs);
  props.writable=true;
  props.teamSelection={mode:"adaptive",primary:"a",project:"p",chat:"chat",version:"v",
    maxAgents:3,models:items.slice(1,9).map(m=>m.id)};
  await ui.draw();
  assert.ok("disabled" in ui.find("data-adaptive-model","m8").attrs);
  assert.equal("disabled" in ui.find("data-adaptive-model","m0").attrs,false);
  props.catalog.version="changed";
  await ui.draw();
  assert.equal(ui.find("data-adaptive-model","m0"),undefined);
  assert.equal(ui.find("aria-label","本轮最多角色数"),undefined);
});

test("adaptive proposals show complexity, every role's rationale, synthesis and the single-model fallback",async t=>{
  const [{ConversationWorkspace}]=await loadShell("workspaces/conversation-workspace.js");
  const {root,box}=mount(t);
  const members=Array.from({length:4},(_,i)=>({role:"角色"+i,label:"渠道"+i,model:"m"+i,reason:"分派依据"+i}));
  const goal={id:"g",objective:"实验分析",requests:0,reviewRequests:0,status:"running",team:{
    adaptive:true,automatic:true,sameModel:false,complexity:"综合研究",reason:"需要分头复核",members}};
  async function draw(){
    root.render(h(ConversationWorkspace,{activeProject:{id:"p"},session:{project:"p",id:"chat",messages:[]},goals:[goal]}));
    await tick();
    return box.textContent;
  }
  const waiting=await draw();
  assert.match(waiting,/按任务自动组队.*综合研究.*4 个角色.*需要分头复核/);
  for(const m of members) assert.ok(waiting.includes(m.reason));
  assert.doesNotMatch(waiting,/已完成|已调用|综合意见/);
  goal.team.opinions=members.map((m,i)=>({role:m.role,label:m.label,model:m.model,summary:"意见"+i}));
  goal.team.summary="汇总结果";
  goal.status="complete";goal.requests=1;goal.reviewRequests=4;
  const complete=await draw();
  assert.match(complete,/子任务已占用 4 次请求.*综合意见\s*汇总结果/);
  for(const [i,m] of members.entries()){
    assert.ok(complete.includes(m.reason));
    assert.ok(complete.includes("意见"+i));
    assert.equal(complete.split(m.role).length,2);
  }
  delete goal.team;
  goal.reviewRequests=0;
  goal.adaptive={reason:"一个问题即可回答",complexity:"单项任务",maxAgents:4};
  const single=await draw();
  assert.match(single,/按任务自动组队.*单项任务.*主模型.*一个问题即可回答/);
  assert.doesNotMatch(single,/4 个角色|综合意见/);
});

test("restored goal cards show both budgets even when only a child has run",async t=>{
  const {root,box}=mount(t);
  const goal={id:"g",objective:"核查",requests:0,status:"failed",events:[],outputs:{},tasks:{}};
  async function draw(extra){
    root.render(h(GoalCard,{goal:{...goal,...extra},session:{project:"p",id:"chat"}}));
    await tick();
    return box.textContent;
  }
  const team={automatic:true,sameModel:true,reason:"两路只读目标"};
  const text=await draw({reviewRequests:1,team});
  assert.match(text,/执行失败.*主任务已占用 0 次请求.*子任务已占用 1 次请求/);
  assert.match(text,/自动分派.*同一模型.*上下文.*两路只读目标/);
  assert.doesNotMatch(text,/独立验证|已完成/);
  assert.match(await draw({}),/执行失败.*0 次模型请求/);
});

test("planned parallel roles and observed request budgets remain distinct from completed results",async t=>{
  const [{ConversationWorkspace}]=await loadShell("workspaces/conversation-workspace.js");
  const {root,box}=mount(t);
  const goal={id:"goal",objective:"审查科研结果",requests:0,reviewRequests:0,status:"running",
    team:{lead:"主模型",automatic:true,sameModel:true,reason:"核查两项独立证据",members:[
      {role:"方法审查",model:"a",label:"研究助手"},{role:"图件审查",model:"a",label:"研究助手"}],opinions:[]}};
  async function draw(){
    root.render(h(ConversationWorkspace,{activeProject:{id:"p"},session:{project:"p",id:"chat",messages:[]},goals:[goal]}));
    await tick();
    return box.textContent;
  }
  const before=await draw();
  assert.match(before,/自动分派.*同一模型.*上下文/);
  assert.match(before,/核查两项独立证据/);
  assert.match(before,/方法审查.*研究助手.*图件审查.*研究助手/);
  assert.match(before,/子任务已占用 0 次请求/);
  assert.doesNotMatch(before,/独立验证|已完成|已调用|综合意见/);
  goal.status="failed";goal.reviewRequests=1;
  assert.match(await draw(),/子任务已占用 1 次请求/);
  assert.doesNotMatch(box.textContent,/已完成|综合意见/);
  goal.status="complete";goal.reviewRequests=2;goal.requests=1;
  goal.team.summary="已汇总两份意见";
  goal.team.opinions=goal.team.members.map(m=>({...m,summary:"建议进一步核查"}));
  const complete=await draw();
  assert.match(complete,/主任务已占用 1 次请求.*子任务已占用 2 次请求/);
  assert.match(complete,/已汇总两份意见/);
  assert.equal(complete.match(/方法审查/g).length,1);
});

test("team opinions and the synthesis are visible in the conversation",async t=>{
  const [{ConversationWorkspace}]=await loadShell("workspaces/conversation-workspace.js");
  const {root,box}=mount(t);
  const team={summary:"综合意见",opinions:[
    {model:"first",role:"独立分析",label:"渠道一",summary:"分析结论"},
    {model:"second",role:"独立审校",label:"渠道二",summary:"审校结论"}]};
  root.render(h(ConversationWorkspace,{activeProject:{id:"p"},session:{project:"p",id:"chat",messages:[]},
    goals:[{id:"goal",status:"complete",objective:"独立对照",team}]}));
  await tick();
  for(const text of ["综合意见","分析结论","审校结论","渠道一","渠道二"]) assert.ok(box.textContent.includes(text),text);
});

test("open composer excludes its primary from reviewers and closes options on session change",async t=>{
  const ui=await dock(t);
  assert.equal(ui.find("data-session-opt-reviewer","a"),undefined);
  assert.ok(ui.find("data-session-opt-reviewer","b"));
  await ui.draw("other");
  assert.equal(ui.find("data-composer-popover","session-options"),undefined);
});

test("a stale reviewer remains unselected until explicitly cleared, including a single-model catalogue",async t=>{
  const selections=[];
  for(const available of [items,items.slice(0,1)]){
    const ui=await dock(t,{catalog:{items:available},reviewerModel:"retired",onChangeReviewer:id=>selections.push(id)});
    const reset=ui.find("data-session-opt-reviewer","");
    assert.equal(reset.attrs["data-active"],"false");
    reset.fire("click");await tick();
  }
  assert.deepEqual(selections,["",""]);
});

test("fixed effort is respected when only the model row carries the capability",async t=>{
  const ui=await dock(t,{catalog:{items:[{id:"a",supportsEffort:false}]}});
  assert.equal(ui.find("data-session-opt-effort","default").attrs["data-active"],"true");
  assert.ok("disabled" in ui.find("data-session-opt-effort","max").attrs);
});

test("read-only sessions cannot change agent, reviewer, effort or tool policy",async t=>{
  const ui=await dock(t,{writable:false});
  for(const [kind,value] of [["agent","single"],["reviewer","b"],["effort","high"],["perm","ask"]])
    assert.ok("disabled" in ui.find("data-session-opt-"+kind,value).attrs,kind);
});

const [{saveSessionOptions,resolveReviewerModel}]=await loadShell("api/turn-submit.js");
test("dual pairing is suggested only when the user has not chosen any reviewer",()=>{
  assert.equal(resolveReviewerModel("a",{items},"","dual"),"b");
  assert.equal(resolveReviewerModel("a",{items},"a","dual"),null);
  assert.equal(resolveReviewerModel("a",{items},"retired","dual"),null);
  assert.equal(resolveReviewerModel("a",{items:[items[0]]},"a","dual"),null);
  assert.equal(resolveReviewerModel("a",{items},"","single"),null);
});
function fixture(request) {
  const patches=[],active={current:true};
  const context={req:request,store:{patch:x=>patches.push(x)},curPid:"p",curCid:"c",session:{model:"a",options:{mode:"plan",effort:"high"}},
    writable:true,ownsSelection:()=>active.current,canUseCatalog:()=>true,catalog:{version:"v",items},
    lock:{current:null},loadSession:()=>patches.push("reload")};
  return {context,patches,active};
}
test("open settings only publish one matching save and ignore delayed responses",async()=>{
  for(const failed of [false,true]){
    const wait=Promise.withResolvers(),requests=[];
    const {context,patches,active}=fixture((op,args)=>{requests.push(args);return wait.promise;});
    const saving=saveSessionOptions(context,{effort:"low"},{effortLevel:"low"});
    await saveSessionOptions(context,{effort:"max"},{effortLevel:"max"});
    assert.equal(requests.length,1);
    assert.deepEqual(requests[0].options,{mode:"plan",effort:"low"});
    active.current=false;
    if(failed)wait.reject(Error("old error"));else wait.resolve({options:requests[0].options});
    await saving;
    assert.deepEqual(patches,[]);
  }
});
test("unconfirmed or failed saves preserve settings and a retry can succeed",async()=>{
  let attempt=0;
  const {context,patches}=fixture(async(op,args)=>{
    if(!attempt++)throw Error("failed");
    return attempt===2?{options:{mode:"plan"}}:{options:args.options};
  });
  for(let i=0;i<3;i++)await saveSessionOptions(context,{mode:"research"},{agentMode:"dual"});
  assert.ok(patches[0].errorBanner);
  assert.ok(patches[1].errorBanner);
  assert.deepEqual(patches.slice(2),[{agentMode:"dual"},"reload"]);
});

test("home mode and permission choices preserve synchronous setters, typography, and effort",async t=>{
  const changes=[];
  const permissionControl={preset:"ask",onSelectPreset:preset=>changes.push(preset)};
  const ui=await restored(t,async()=>({}),{permissionControl});
  const home={...ui.chat,configure:options=>changes.push(options),
    setDelegateMode:flag=>changes.push(["delegate",flag]),
    setClusterMode:flag=>changes.push(["cluster",flag]),
    setReviewerMode:mode=>changes.push(["reviewer",mode])};
  await ui.draw(home);
  ui.choice("cluster").fire("click");await tick();
  ui.choice("auto_edit").fire("click");
  ui.choice("b").fire("click");
  ui.choice("serif").fire("click");await tick();
  assert.match(ui.box.textContent,/学术衬线/);
  ui.choice("low").fire("click");
  assert.deepEqual(changes,[{mode:"research",effort:"high"},["delegate",false],["cluster",true],
    "auto_edit",["reviewer","b"],{mode:"research",effort:"low"}]);
});

test("read-only and stale catalog settings cannot send writes",async()=>{
  const {context,patches}=fixture(()=>assert.fail("should not request options"));
  context.writable=false;
  await saveSessionOptions(context,{effort:"low"},{effortLevel:"low"});
  assert.deepEqual(patches,[]);
  context.writable=true;
  context.canUseCatalog=()=>false;
  await saveSessionOptions(context,{effort:"low"},{effortLevel:"low"});
  assert.match(patches[0].errorBanner,/模型目录/);
  context.curCid="";
  await saveSessionOptions(context,{effort:"low"},{effortLevel:"low"});
  assert.deepEqual(patches[1],{effortLevel:"low"});
});


test("explicit reviewer survives only while present in the model directory",()=>{
  assert.equal(resolveReviewerModel("a",{items},"b","multi"),"b");
  assert.equal(resolveReviewerModel("a",{items},"retired","multi"),null);
});

test("an absent saved option never enables a local mode or leaks a JavaScript exception",async t=>{
  const ui=await restored(t,async op=>op==="options"?{options:null}:{});
  ui.choice("cluster").fire("click");await tick();
  assert.equal(Boolean(ui.chat.clusterMode),false);
  assert.doesNotMatch(ui.chat.notice,/null|undefined|TypeError/);
});
test("queued and empty prompts do not touch the workbench store",async()=>{
  const {dispatchWorkbenchPrompt}=await import("./open_shell/api/turn-submit.js");
  const {draftKey}=await import("./open_shell/store/draft-store.js");
  for(const [rawText,curPid,sendingKeys] of [["","p",[]],["draft","",[]],["draft","p",[draftKey("p","c")]]]){
    const patches=[];
    await dispatchWorkbenchPrompt({curPid,curCid:"c",rawText,store:{getSnapshot:()=>({sendingKeys}),patch:state=>patches.push(state)}});
    assert.equal(patches.length,0);
  }
});
