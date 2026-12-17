import assert from "node:assert/strict";
import { test } from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
import { PRIMARY_WORKSPACES, CONTROL_SURFACES } from "./open_shell/router/spa-router.js";

const [{ TutorialGuideModal, TOUR_STEPS, useTourSpotlight }, { CommandPaletteModal }] = await loadShell(
  "components/tutorial-guide.js", "components/command-palette.js",
);

test("guide follows a workspace switch and only focuses the active composer", async t => {
  const {root} = mount(t);
  const previous = {window:globalThis.window, document:globalThis.document};
  const frames = new Map(), events = [];
  let id = 0;
  globalThis.window = {
    requestAnimationFrame(fn) { frames.set(++id, fn); return id; },
    cancelAnimationFrame(token) { frames.delete(token); },
  };
  globalThis.document = {querySelector: selector => ({
    scrollIntoView: ({block}) => events.push([selector,block]),
    querySelector: tag => ({focus: ({preventScroll}) => events.push([tag,preventScroll])}),
  })};
  t.after(() => {
    for (const [key,value] of Object.entries(previous)) {
      if (value === undefined) delete globalThis[key];
      else globalThis[key] = value;
    }
  });
  function Guide({name, surface}) {
    useTourSpotlight({}, name, surface);
    return null;
  }
  async function show(name, surface) {
    root.render(h(Guide,{name,surface}));
    await tick();
  }
  await show("lab","/lab");
  await show("composer","/");
  assert.equal(frames.size,1);
  frames.get(id)();
  assert.deepEqual(events,[[`[data-tour-anchor="composer"]`,"nearest"],["textarea",true]]);
  await show("context","/lab");
  frames.get(id)();
  assert.deepEqual(events.slice(2),[[`[data-tour-anchor="context"]`,"nearest"]]);
  await show("","/lab");
  assert.equal(frames.size,0);
});

test("stale guide action cannot advance the bookmark or touch the next project",async()=>{
  const [{guideActions}]=await loadShell("components/tutorial-guide.js");
  const events=[];
  const record=value=>events.push(value);
  const initial={tourOpen:true,activeProject:{id:"first"},session:{id:"one"}};
  let snapshot=initial;
  const guide=guideActions({store:{patch:record,getSnapshot:()=>snapshot},tourStep:0,jumpSurface:record,setDraft:record,
    triggerSpotlight:record,ownsSelection:()=>true});
  for (snapshot of [{...initial,activeProject:{id:"second"}},{...initial,session:{id:"two"}},{...initial,tourOpen:false}]) {
    guide.visit({...TOUR_STEPS[0].target,resumeAt:1});
    guide.visit({...TOUR_STEPS[2].target,resumeAt:3});
  }
  assert.deepEqual(events,[]);
});

test("tour preserves drafts, advances after visits and offers an explicit end", async t => {
  const {root, find, box} = mount(t);
  const visits = [];
  const render = (stepIndex, hasDraft = false) => root.render(h(TutorialGuideModal, {
    open:true, stepIndex, hasDraft, onJumpAction:target => visits.push(target),
  }));
  render(0, true);
  assert.match(box.textContent, /草稿/);
  find("data-tour-action","true").fire("click");
  assert.equal(visits[0].prompt, undefined);
  assert.equal(TOUR_STEPS.reduce((n, step) => n + step.minutes, 0), 60);
  for (const i of TOUR_STEPS.keys()) {
    render(i);
    assert.ok(box.textContent.includes(`建议 ${TOUR_STEPS[i].minutes} 分钟`));
    assert.doesNotMatch(box.textContent, /可投稿|100%/);
    assert.equal(find("data-tour-step-dot",String(i)).attrs["aria-current"], "step");
    find("data-tour-action","true").fire("click");
    assert.equal(visits.at(-1).resumeAt, (i+1) % TOUR_STEPS.length);
  }
  assert.match(visits[1].prompt, /^\/plan /);
  assert.match(box.textContent, /完成/);
  assert.match(box.textContent, /Ctrl\+K/);
});

test("the guide exposes named steps and a readable workflow for every topic", t => {
  const {root, box, find} = mount(t);
  const topics = ["方案", "流程", "封存", "交接", "文稿"];
  const selected = [];
  const flows = new Set();
  for (const stepIndex of topics.keys()) {
    root.render(h(TutorialGuideModal, {open:true, stepIndex, onStepChange:i => selected.push(i)}));
    const buttons = box.all().filter(e => "data-tour-step-dot" in e.attrs);
    assert.deepEqual(buttons.map(e => e.textContent), topics);
    assert.deepEqual(buttons.filter(e => e.attrs["aria-current"] === "step"), [buttons[stepIndex]]);
    const flow = find("aria-label", "操作顺序");
    assert.equal(flow.tagName, "OL");
    assert.equal(flow.childNodes.filter(e => e.tagName === "LI" && e.textContent.trim()).length, 3);
    flows.add(flow.textContent);
    assert.doesNotMatch(box.textContent, /五步交互图解|旁路提问|SHA-256/);
    buttons[(stepIndex + 1) % topics.length].fire("click");
  }
  assert.equal(flows.size, topics.length);
  assert.deepEqual(selected, [1, 2, 3, 4, 0]);
  find("data-tour-prev", "true").fire("click");
  assert.equal(selected.at(-1), 3);
});

test("finishing the guide resets its position without opening or sending anything", t => {
  const {root, find} = mount(t);
  const actions = [];
  root.render(h(TutorialGuideModal, {
    open:true, stepIndex:TOUR_STEPS.length - 1,
    onStepChange:idx => actions.push(idx), onClose:() => actions.push("close"),
    onJumpAction:() => actions.push("jump"),
  }));
  find("data-tour-next","true").fire("click");
  assert.deepEqual(actions, [0, "close"]);
});

function tour(t) {
  const {root, box, find} = mount(t);
  const jumps = [];
  return {
    show(stepIndex, context, hasDraft = false) {
      root.render(h(TutorialGuideModal, {open:true, stepIndex, context, hasDraft,
        onJumpAction:target => jumps.push(target)}));
      return box.textContent;
    },
    visit() {
      find("data-tour-action","true").fire("click");
      return jumps.at(-1);
    },
  };
}

test("a missing project keeps the guide position and opens project selection without drafting", t => {
  const {show, visit} = tour(t);
  for (const i of TOUR_STEPS.keys()) {
    assert.match(show(i, {hasProject:false}), /选择或新建项目/);
    assert.deepEqual(visit(), {openProjects:true, resumeAt:i});
  }
  assert.match(show(0, {writable:false}), /只读项目/);
  assert.equal(visit().prompt, undefined);
  assert.match(show(0, {planReady:true}), /方案待确认/);
  assert.equal(visit().prompt, undefined);
  assert.match(show(0, {hasProject:false,writable:false}, true), /返回草稿/);
  assert.deepEqual(visit(), {surface:"/", anchor:"composer", resumeAt:1});
  assert.match(show(0, {}, true), /返回草稿/);
  assert.equal(visit().prompt, undefined);
  show(0, {});
  assert.match(visit().prompt, /^\/plan /);
});

test("guide uses observed workflow and vault state and avoids inferring completion from a visit", t => {
  const {show, visit} = tour(t);
  assert.match(show(1, {gatedCount:2}), /2 个节点待确认/);
  assert.match(show(1, {staleCount:1, gatedCount:2}), /1 个节点需要重新核验/);
  assert.match(show(2, {sealedCount:3}), /已封存 3/);
  assert.doesNotMatch(show(2, {}), /已封存 \d/);
  assert.match(show(4, {}), /完成浏览/);
  visit();
  assert.doesNotMatch(show(1, {}), /节点待确认|已掌握|需要重新核验/);
});

test("handoff lesson reflects the current policy, missing conversation and manual mode", t => {
  const {show, visit} = tour(t);
  assert.match(show(3, {policy:{autoHandoff:true, hardWatermarkPct:91}}), /91%/);
  assert.doesNotMatch(show(3, {policy:null}), /\d+%/);
  assert.doesNotMatch(show(3, {policy:{autoHandoff:true}}), /\d+%|undefined/);
  assert.match(show(3, {policy:{autoHandoff:true, relayDepth:2, maxRelayDepth:2}}), /已达上限/);
  assert.match(show(3, {policy:{autoHandoff:false, hardWatermarkPct:78}}), /自动接续已关闭/);
  assert.match(show(3, {hasChat:false}), /先.*对话/);
  assert.equal(visit().resumeAt, 3);
  assert.doesNotMatch(show(3, {writable:false}), /点「新窗口继续」/);
});

test("the workbench reads the active project state and never drafts in an unopened project", async t => {
  const [{OpenWorkbenchApp}] = await loadShell("open-workbench.js");
  const {root, box, find} = mount(t);
  const openGuide = async initialSnapshot => {
    root.render(h(OpenWorkbenchApp, {initialSnapshot, customRequest:async () => ({})}));
    await tick();
    if (!initialSnapshot.activeProject) {
      find("aria-label","折叠左栏").fire("click");
      await tick();
      assert.equal(find("data-open-workbench","true").attrs["data-left-collapsed"], "true");
    }
    find("data-tour-trigger","true").fire("click");
    await tick();
    return find("data-tutorial-modal","true");
  };
  assert.match((await openGuide({})).textContent, /选择或新建项目/);
  find("data-tour-action","true").fire("click");
  await tick();
  assert.equal(find("data-open-workbench","true").attrs["data-left-collapsed"], "false");
  assert.equal(find("aria-label","研究指令输入框").value, "");
  const modal = await openGuide({
    activeProject:{id:"p", role:"owner", chats:[{id:"c"}]},
    session:{id:"c", messages:[], handoffPolicy:{autoHandoff:true, hardWatermarkPct:86}},
    sealedPaths:["held-out.csv"],
    watermarks:{autoHandoff:true, softWatermarkPct:61, hardWatermarkPct:78},
  });
  find("data-tour-step-dot","2").fire("click");
  await tick();
  assert.match(modal.textContent, /已封存 1/);
  find("data-tour-step-dot","3").fire("click");
  await tick();
  assert.match(modal.textContent, /78%/);
  assert.equal(box.all().find(e => e.attrs.pathLength === "100").attrs["stroke-dashoffset"], "22");
});

test("a fresh project offers model setup before typing and keeps the sample across that trip", async t => {
  const {box, render, input, find, go} = await liveWorkbench(t);
  const button = text => box.all().find(n => n.tagName === "BUTTON" && n.textContent === text);
  const ops = [], project = {id:"p", title:"第一项课题", role:"owner", chats:[]};
  render(async op => {
    ops.push(op);
    if (op === "projects") return [];
    if (op === "ensure-project" || op === "open") return project;
    return {version:"v1", items:[]};
  });
  await t.waitFor(() => assert.ok(ops.includes("draft-models")));
  await tick();
  assert.ok(button("配置模型"));
  button("试用示例").fire("click");
  await tick();
  const draft = input().value;
  assert.match(draft,/虚构数据/);
  assert.match(draft,/样本量/);
  assert.equal(button("数据分析"), undefined);
  assert.equal(box.all().filter(n => n.tagName==="BUTTON" && n.textContent==="配置模型").length,1);
  button("配置模型").fire("click");
  await t.waitFor(() => assert.ok(find("data-model-provider-manager","true")));
  await go("/project/p");
  await t.waitFor(() => assert.equal(input()?.value,draft));
  assert.ok(!ops.some(op => ["send","start","new-chat","send-turn"].includes(op)));
});

test("a selected model turns the starter into an editable example, leaving existing drafts alone", async t => {
  const [{OpenWorkbenchApp}] = await loadShell("open-workbench.js");
  const {root, box, find} = mount(t);
  const initialSnapshot={activeProject:{id:"p",title:"示例",chats:[]},
    catalog:{version:"v",recommended:"model",items:[{id:"model",label:"M"}]}};
  root.render(h(OpenWorkbenchApp,{initialSnapshot,customRequest:async()=>({})}));
  await tick();
  assert.doesNotMatch(box.textContent,/没有可用模型/);
  const example = () => box.all().find(n=>n.tagName==="BUTTON" && n.textContent==="试用示例");
  assert.ok(example());
  const editor=find("aria-label","研究指令输入框");
  editor.value="保留我写的内容";
  editor.fire("input");
  await tick();
  assert.equal(example(),undefined);
  assert.equal(editor.value,"保留我写的内容");
  editor.value="";
  editor.fire("input");
  await tick();
  example().fire("click");
  await tick();
  assert.match(editor.value,/虚构数据/);
  assert.match(box.textContent,/确认后.*发送/);
});

async function liveWorkbench(t) {
  const [{OpenWorkbenchApp}] = await loadShell("open-workbench.js");
  const {root, find, box} = mount(t);
  const previous = globalThis.window, previousPop = globalThis.PopStateEvent;
  const win = globalThis.window = new EventTarget();
  win.location = {pathname:"/", search:""};
  win.history = {pushState:(state, __, path) => { win.history.state = state; win.location.pathname = path; }};
  globalThis.PopStateEvent = Event;
  t.after(() => {
    if (previous === undefined) delete globalThis.window;
    else globalThis.window = previous;
    if (previousPop === undefined) delete globalThis.PopStateEvent;
    else globalThis.PopStateEvent = previousPop;
  });
  return { find, box, input: () => find("aria-label","研究指令输入框"),
    render: request => root.render(h(OpenWorkbenchApp, {customRequest:request})),
    async go(path) {
      win.history.pushState(null, "", path);
      win.dispatchEvent(new Event("popstate"));
      await tick();
    },
    path: () => win.location.pathname,
  };
}

test("a malformed project inventory does not authorize automatic project creation",async t=>{
  const ui=await liveWorkbench(t),calls=[];
  ui.render(async op=>{
    calls.push(op);
    return op==="projects"?{ok:false}:{};
  });
  await tick();
  assert.ok(!calls.includes("ensure-project"));
  assert.match(ui.box.textContent,/工程清单/);
});

test("replacing a workbench connection retires startup and event listeners from the old bridge",async t=>{
  const ui=await liveWorkbench(t),old=Promise.withResolvers(),reads=[];
  const bridge=source=>async(op,{project,chat})=>{
    if(op==="projects")return source==="old"?old.promise:[{id:"new"}];
    if(op==="open"){reads.push([source,project]);return {id:project,role:"owner",chats:[{id:"one"}]};}
    if(op==="conversation")return {id:chat,project,messages:[]};
    return {version:"v",items:[]};
  };
  ui.render(bridge("old"));await tick();
  ui.render(bridge("new"));await tick();
  old.resolve([{id:"old"}]);await tick();
  assert.deepEqual(reads,[["new","new"]]);
  await ui.go("/project/next/chat/one");
  assert.deepEqual(reads,[["new","new"],["new","next"]]);
});

test("environment shortcuts require the current selection and reject an unrelated URL", async t => {
  const [{useTaskEnvironment}] = await loadShell("workspaces/settings-workspace.js");
  const {root} = mount(t), previous = globalThis.window;
  globalThis.window = {location:{pathname:"/manuscript"}};
  t.after(() => { if (previous === undefined) delete globalThis.window; else globalThis.window = previous; });
  let selected = false, route = {surface:"/hosts",subSection:"ssh"}, task;
  const paths = [], opened = [], cards = [];
  function Probe() {
    task = useTaskEnvironment({
      scope:"p", route, settingsView:{environment:{select:id=>cards.push(id),checkOnReturn(){}}},
      jumpSurface(path) { paths.push(path); route={surface:"/settings"}; },
      store:{patch(){}}, ownsSelection:()=>selected, openRightDock:panel=>opened.push(panel),
    });
    return null;
  }
  root.render(h(Probe,{}));
  await tick();
  task.open("latex")("tex_typst");
  selected = true;
  task.open("latex")("unrecognized");
  assert.deepEqual(paths,[]);
  task.open("latex")("tex_typst");
  await tick();
  root.render(h(Probe,{}));
  await tick();
  selected = false;
  task.back.onClick();
  assert.deepEqual(paths,["/settings/environment"]);
  assert.deepEqual(opened,[]);
  selected = true;
  task.back.onClick();
  assert.deepEqual(paths,["/settings/environment","/hosts"]);
  assert.deepEqual(cards,["tex_typst"]);
  assert.deepEqual(opened,["latex"]);
});

test("direct environment launch waits for project permissions and never discards the first click", async t => {
  const ui=await liveWorkbench(t), opening=Promise.withResolvers(), probes=[];
  const project={id:"p",title:"实验",role:"reader",chats:[]};
  window.history.pushState(null,"","/settings/environment");
  let started=false;
  ui.render(async(op,args)=>{
    if(op==="projects")return [project];
    if(op==="open"){started=true;return opening.promise;}
    if(op==="doctor")probes.push(args.project);
    if(args.op==="r16-doctor"){
      probes.push(args.project);
      return {checks:[{id:"tex_typst",label:"排版工具",status:"optional",components:[{id:"typst",ok:false}]}]};
    }
    return {version:"1",items:[]};
  });
  const card=()=>ui.find("data-environment-check","tex_typst");
  await t.waitFor(()=>assert.equal(started,true));
  await tick();
  assert.deepEqual(probes,[]);
  assert.ok(!card());
  opening.resolve(project);
  await t.waitFor(()=>assert.ok(card()));
  card().fire("click");
  await tick();
  assert.equal(card().attrs["aria-expanded"],"true");
  assert.deepEqual(probes,["p"]);
  assert.ok(!ui.find("data-install-dependency","typst"));
});

test("environment management remains accessible without a project after startup settles",async t=>{
  const ui=await liveWorkbench(t);
  window.history.pushState(null,"","/settings/environment");
  ui.render(async(op,args)=>{
    if(op==="projects")return [];
    if(op==="ensure-project")return null;
    if(args.op==="r16-doctor")return {checks:[{id:"r",label:"R 环境",status:"optional"}]};
    return {};
  });
  await t.waitFor(()=>assert.ok(ui.find("data-environment-check","r")));
});

for (const entry of ["task tab", "sidebar task", "pinned task"]) {
test(`a ${entry} in another workspace opens just the selected conversation in one history step`, async t => {
  const { render, go, find, path } = await liveWorkbench(t);
  globalThis.PopStateEvent = class extends Event {
    constructor(type, options) { super(type); this.state = options.state; }
  };
  const project = { id:"p", chats:[{id:"one", pinned:entry === "pinned task"}, {id:"two"}] };
  const reads = [], entries = [];
  render(async (op, args) => {
    if (op === "projects") return [project];
    if (op === "open" || op === "conversation" || op === "models") reads.push([op, args.chat]);
    if (op === "open") return project;
    if (op === "conversation") return { project:"p", id:args.chat, messages:[] };
    return {version:"v", items:[]};
  });
  await t.waitFor(() => assert.ok(find("data-task-pill","one")));
  await go("/project/p/chat/two");
  await t.waitFor(() => assert.equal(find("data-task-pill","two")?.attrs["data-active"], "true"));
  find("data-workspace-nav","/hosts").fire("click");
  await tick();
  assert.equal(path(), "/hosts");
  reads.length = 0;
  const push = window.history.pushState;
  window.history.pushState = (...args) => { entries.push(args[2]); push(...args); };
  const target = entry === "task tab" ? find("data-task-pill","one")
    : find("data-session-popover-host","one").all().find(e => e.tagName === "BUTTON");
  target.fire("click");
  await t.waitFor(() => assert.equal(find("data-task-pill","one")?.attrs["data-active"], "true"));
  assert.deepEqual(reads, [["conversation","one"], ["models","one"]]);
  assert.deepEqual(entries, ["/project/p/chat/one"]);
});
}

test("reload of a settings page retains its project and chat without reopening on each tab click", async t => {
  const {render, go, box, find, path} = await liveWorkbench(t);
  const projects = ["a", "b"].map(id => ({id,title:id,chats:[{id:"one"},{id:"two"}]}));
  const reads = [];
  const request = async (op,{project,chat}) => {
    if (op === "projects") return projects;
    if (op === "open") return projects.find(p=>p.id===project);
    if (op === "conversation") {
      reads.push([project,chat]);
      return {project,id:chat,messages:[]};
    }
    return {version:"1",items:[]};
  };
  render(request);
  await t.waitFor(()=>assert.ok(find("data-session-popover-host","one")));
  await go("/project/b/chat/two");
  await t.waitFor(()=>assert.ok(find("data-session-popover-host","two")));
  const click = async text => {
    box.all().find(e=>e.tagName==="BUTTON" && e.textContent===text).fire("click");
    await tick();
  };
  await click("设置");
  await click("环境管理");
  assert.equal(path(),"/settings/environment");
  find("data-workspace-nav","/hosts").fire("click");
  await tick();
  window.dispatchEvent(Object.assign(new Event("sciauto-desktop-shortcut"),{detail:{action:"preferences"}}));
  await tick();
  assert.equal(path(),"/settings/environment");
  assert.deepEqual(reads,[["a","one"],["b","two"]]);
  const entry = structuredClone(window.history.state);
  const next = await liveWorkbench(t);
  window.history.pushState(entry,"","/settings/environment");
  next.render(request);
  await t.waitFor(()=>assert.equal(reads.length,3));
  assert.deepEqual(reads.at(-1),["b","two"]);
});

test("mission history restores just its workflow without replaying the previous batch",async t=>{
  const ui=await liveWorkbench(t),reads=[];
  const projects=["a","b"].map(id=>({id,role:"owner",chats:[{id:"one"},{id:"two"}]}));
  const target={projectId:"b",chatId:"two",workflowId:"study"};
  const request=async(op,{project,chat,args})=>{
    if(op==="projects")return projects;
    if(op==="open")return projects.find(p=>p.id===project);
    if(op==="conversation")return {id:chat,project,messages:[]};
    if(op==="mission-control")return {ok:true,summary:{},inbox:[],
      missions:[{...target,id:"dag:study",status:"idle",kind:"dag"}]};
    if(args?.action==="workflows-list")return {workflows:[{id:"another"},{id:"study",status:"ready"}]};
    if(args?.workflowId){
      reads.push([project,args.chat,args.workflowId,args.action]);
      return {nodes:[{id:"measurement",status:"done"}],edges:[]};
    }
    return {ok:true,version:"1",items:[],templates:[]};
  };
  ui.render(request);
  await t.waitFor(()=>assert.ok(ui.find("data-session-popover-host","one")));
  ui.find("data-sidebar-mission-control","true").fire("click");
  await t.waitFor(()=>assert.ok(ui.find("data-open-workflow","study")));
  ui.find("data-open-workflow","study").fire("click");
  await t.waitFor(()=>assert.ok(ui.find("data-dag-node","measurement")));
  assert.equal(ui.path(),"/lab");
  const entry=structuredClone(window.history.state);
  assert.deepEqual(entry.sciautoSelection,target);
  const next=await liveWorkbench(t);
  window.history.pushState(entry,"","/lab");
  next.render(request);
  await t.waitFor(()=>assert.ok(next.find("data-dag-node","measurement")));
  assert.deepEqual(reads,Array(2).fill(["b","two","study","workflow-topology"]));
});

async function manuscriptDesk(t, routes = {}) {
  const ui = await liveWorkbench(t), calls = [];
  const projects = ["a","b"].map(id => ({id,title:id,chats:[{id:"one"},{id:"two"}]}));
  ui.render(async (op, args) => {
    calls.push(op);
    if (op === "projects") return projects;
    if (op === "open") return projects.find(p=>p.id===args.project);
    if (op === "conversation") return {project:args.project,id:args.chat,messages:[]};
    if (op === "research-desk") return {rev:2,source:args.kind,bibtex:{rev:1,source:""}};
    if (op === "paper-state") return {works:[]};
    return routes[op]?.(args) ?? {version:"1",items:[]};
  });
  await t.waitFor(()=>assert.ok(ui.find("data-session-popover-host","one")));
  const label = name => ui.find("aria-label",name);
  const click = async el => { assert.ok(el); el.fire("click"); await tick(); };
  const type = async (name,value) => {
    const el = label(name);
    el.value = value;
    el.fire("input");
    await tick();
  };
  const open = () => click(ui.find("data-workspace-nav","/manuscript"));
  assert.ok(!calls.includes("research-desk") && !calls.includes("paper-state"));
  await open();
  assert.ok(ui.find("data-manuscript-subtab","gate"));
  return {...ui,calls,label,click,type,open,tab:id=>click(ui.find("data-manuscript-subtab",id))};
}

async function blockedPaper(t) {
  const probes=[];
  const ui=await manuscriptDesk(t,{
    "save-draft":({base})=>({rev:base+1}),
    "compile-draft":({rev})=>({ok:false,rev,error:{message:"缺少排版工具 typst",dependency:"tex_typst"}}),
    "lab-resources":({op,args})=>{
      if(op!=="r16-doctor") return {};
      probes.push(args);
      return {checks:[
        {id:"docker",label:"Docker",status:"optional"},
        {id:"tex_typst",label:"排版工具",status:"optional",components:[{id:"typst",ok:false}]},
      ]};
    },
  });
  await ui.tab("compile");
  await ui.type("学术文稿排版源码","= 实验 42");
  await ui.click(ui.box.all().find(e=>e.tagName==="BUTTON" && e.textContent==="编译 PDF"));
  await ui.click(ui.find("data-manage-dependency","tex_typst"));
  assert.deepEqual(probes,[{refresh:true}]);
  return ui;
}

test("dependency return opens just the requested card and preserves the draft without automatic execution", async t=>{
  const ui=await blockedPaper(t);
  assert.equal(ui.path(),"/settings/environment");
  assert.equal(ui.find("data-environment-check","tex_typst").attrs["aria-expanded"],"true");
  assert.equal(ui.find("data-environment-check","docker").attrs["aria-expanded"],"false");
  const back=ui.find("data-return-environment-task","true");
  assert.equal(back.textContent,"返回文稿编译");
  await ui.click(back);
  assert.equal(ui.path(),"/manuscript");
  assert.equal(ui.label("学术文稿排版源码").value,"= 实验 42");
  for (const op of ["save-draft","compile-draft","conversation"]) assert.equal(ui.calls.filter(x=>x===op).length,1);
  await ui.go("/settings/environment");
  assert.ok(!ui.find("data-return-environment-task","true"));
});

test("task environment navigation never returns to the previous conversation",async t=>{
  const ui=await blockedPaper(t);
  assert.ok(ui.find("data-return-environment-task","true"));
  await ui.go("/project/a/chat/two");
  await ui.go("/settings/environment");
  assert.ok(!ui.find("data-return-environment-task","true"));
  assert.equal(ui.calls.filter(x=>x==="compile-draft").length,1);
});

test("task environment restores the notebook, its other unsaved cell and original subpage on a narrow window",async t=>{
  const runs=[];
  const cells=["a","b"].map(id=>({id,source:"1+1",outputs:[]}));
  const ui=await manuscriptDesk(t,{
    notebook:({op,args})=>{
      const events=[];
      if(op==="run"){
        runs.push(args.cell);
        events.push({id:args.intent,cell:args.cell,result:{status:"unconfirmed",dependency:"docker",message:"Docker 不可用"}});
      }
      return {cells,revision:1,events};
    },
    "lab-resources":({op})=>op==="r16-doctor" ? {checks:[{id:"docker",label:"Docker",status:"optional"}]} : {},
  });
  window.innerWidth=390;
  await ui.go("/hosts/ssh");
  await ui.click(ui.find("data-open-split-studio","notebook"));
  const shell=()=>ui.find("data-open-workbench","true").attrs;
  const label="Notebook 代码单元 2";
  await ui.type(label,"print(42)");
  await ui.click(ui.find("data-run-nb-cell","a"));
  await ui.click(ui.find("data-manage-dependency","docker"));
  assert.equal(ui.path(),"/settings/environment");
  assert.equal(shell()["data-right-collapsed"],"true");
  assert.equal(ui.find("data-environment-check","docker").attrs["aria-expanded"],"true");
  await ui.click(ui.find("data-return-environment-task","true"));
  assert.equal(ui.path(),"/hosts/ssh");
  assert.equal(shell()["data-right-collapsed"],"false");
  assert.equal(ui.label(label).value,"print(42)");
  assert.deepEqual(runs,["a"]);
});

test("task environment restores the split paper editor and does not compile it a second time",async t=>{
  const ui=await manuscriptDesk(t,{
    members:()=>({items:[]}),"save-draft":({base})=>({rev:base+1}),
    "compile-draft":({rev})=>({ok:false,rev,error:{message:"缺少排版工具 xelatex",dependency:"tex_typst"}}),
    "lab-resources":({op})=>op==="r16-doctor" ? {checks:[{id:"tex_typst",label:"排版",status:"optional"}]} : {},
  });
  await ui.go("/project/a/chat/one");
  await ui.click(ui.find("data-open-split-studio","latex"));
  const label=ui.box.all().find(n=>n.tagName==="TEXTAREA" && n.attrs["aria-label"]?.endsWith("源码编辑器")).attrs["aria-label"];
  await ui.type(label,"editor 42");
  await ui.click(ui.find("data-compile-manuscript-btn","true"));
  await ui.click(ui.find("data-manage-dependency","tex_typst"));
  assert.equal(ui.path(),"/settings/environment");
  await ui.click(ui.find("data-return-environment-task","true"));
  assert.equal(ui.path(),"/project/a/chat/one");
  assert.equal(ui.label(label).value,"editor 42");
  assert.equal(ui.calls.filter(x=>x==="compile-draft").length,1);
});

test("manuscript and shelf drafts survive settings, then clear on a chat switch without auto-saving", async t => {
  const ui = await manuscriptDesk(t);
  const source = "学术文稿排版源码", bib = "编辑工程 BibTeX 源码", note = "方法学摘录或批判笔记";
  await ui.tab("shelf");
  await ui.click(ui.label("按 DOI 或 arXiv 批量导入文献"));
  await ui.type("文献标识或论文 URL","10.1234/trial");
  await ui.click(ui.label("新增精读锚点笔记"));
  await ui.type(note,"private note");
  await ui.tab("compile");
  await ui.type(source,"draft");
  await ui.type(bib,"references");
  await ui.go("/settings/environment");
  assert.ok(!ui.label(source) && !ui.label(note));
  assert.ok(!ui.find("data-manuscript-subtab","compile") && !ui.label("文献标识或论文 URL"));
  await ui.open();
  assert.equal(ui.label(source)?.value,"draft");
  assert.equal(ui.label(bib)?.value,"references");
  await ui.tab("shelf");
  assert.equal(ui.label(note)?.value,"private note");
  assert.equal(ui.label("文献标识或论文 URL").value,"10.1234/trial");
  assert.equal(ui.calls.filter(op=>op==="research-desk").length,2);
  assert.ok(!ui.calls.some(op=>["save-draft","bib-save","reading-memo"].includes(op)));
  await ui.go("/project/a/chat/two");
  await ui.open();
  assert.ok(ui.label("学术文献检索词"));
  await ui.tab("compile");
  assert.equal(ui.label(source).value,"typ");
  assert.equal(ui.label(bib).value,"");
  await ui.tab("shelf");
  assert.ok(!ui.label(note));
});

test("a search survives a detour and a citation to chat, with no duplicate dispatch or cross-project results", async t => {
  const pending = Promise.withResolvers(), later = Promise.withResolvers();
  const queue = [pending,later];
  const ui = await manuscriptDesk(t,{"lab-resources":({args})=>args.action==="mcp-research" ? queue.shift().promise : {}});
  const query = "学术文献检索词";
  const submit = () => ui.find("data-academic-omnibar","true").fire("submit");
  await ui.type(query,"trial");
  submit();
  await ui.go("/settings");
  await ui.open();
  assert.equal(ui.label(query).value,"trial");
  submit();
  assert.equal(queue.length,1);
  pending.resolve({items:[{title:"Trial paper",doi:"10.1234/trial"}]});
  await tick();
  await ui.click(ui.label("引用文献 Trial paper"));
  assert.match(ui.input().value,/Trial paper/);
  await ui.open();
  assert.ok(ui.label("核验 DOI 10.1234/trial"));
  await ui.type(query,"new");
  submit();
  await ui.go("/project/b/chat/one");
  await ui.open();
  later.resolve({items:[{title:"Private result"}]});
  await tick();
  assert.equal(ui.label(query).value,"");
  assert.doesNotMatch(ui.box.textContent,/Private result|Trial paper/);
});

async function sidebarDesk(t,respond,role="owner"){
  const ui=await liveWorkbench(t),calls=[];
  const projects=["a","b"].map(id=>({id,title:id,role,chats:[
    {id:"one",title:id+" One"},{id:"two",title:id+" Two",pinned:true,unread:true},
  ]}));
  ui.render(async(op,args)=>{
    calls.push([op,args]);
    const reply=respond(op,args);
    if(reply!==undefined)return reply;
    if(op==="projects")return projects;
    if(op==="open")return projects.find(p=>p.id===args.project);
    if(op==="conversation")return {id:args.chat,project:args.project,messages:[]};
    return {version:"v",items:[]};
  });
  const find=label=>ui.find("aria-label",label);
  const click=async label=>{const b=find(label);assert.ok(b,label);b.fire("click");await tick();};
  await t.waitFor(()=>assert.equal(ui.find("data-task-pill","one")?.attrs["data-active"],"true"));
  return {...ui,calls,click,label:find,async switchProject(){
    await ui.go("/project/b/chat/one");
    await t.waitFor(()=>assert.ok(find("会话操作菜单：b One")));
  }};
}

test("a delayed sidebar pin cannot reopen the previous project or put its error on the next chat",async t=>{
  for(const failed of [false,true]){
    const save=Promise.withResolvers();
    const ui=await sidebarDesk(t,op=>op==="edit-task"?save.promise:undefined);
    await ui.click("会话操作菜单：a One");await ui.click("置顶会话");
    await ui.switchProject();
    if(failed)save.reject(Error("old selection error"));else save.resolve({ok:true});
    await tick();await tick();
    assert.deepEqual(ui.calls.filter(([op])=>op==="open").map(([,a])=>a.project),["a","b"]);
    assert.ok(ui.label("会话操作菜单：b One"));
    assert.doesNotMatch(ui.box.textContent,/old selection error/);
  }
});

test("a sidebar rename form cannot migrate to a project with the same chat id",async t=>{
  const ui=await sidebarDesk(t,()=>{});
  await ui.click("会话操作菜单：a One");await ui.click("重命名会话");
  const submit=ui.label("编辑会话标题").parentNode.events.submit;
  await ui.switchProject();
  assert.ok(!ui.label("编辑会话标题"));
  await submit({preventDefault(){}});
  assert.equal(ui.calls.filter(([op])=>op==="edit-task").length,0);
});

test("a late project-list refresh after cloning never redirects the newer selection",async t=>{
  const list=Promise.withResolvers();
  let cloned=false;
  const ui=await sidebarDesk(t,op=>{
    if(op==="clone-project"){cloned=true;return {id:"copy"};}
    if(op==="projects" && cloned)return list.promise;
  });
  await ui.click("切换研究空间与工程");
  ui.box.all().find(e=>e.tagName==="BUTTON" && e.textContent==="复制项目").fire("click");await tick();
  ui.label("克隆工程名称").parentNode.parentNode.fire("submit");await tick();
  assert.equal(cloned,true);
  await ui.switchProject();
  list.resolve([{id:"copy",title:"late project"}]);await tick();await tick();
  assert.ok(ui.label("会话操作菜单：b One"));
  assert.doesNotMatch(ui.box.textContent,/late project|已复制项目/);
  assert.deepEqual(ui.calls.filter(([op])=>op==="open").map(([,a])=>a.project),["a","b"]);
});

test("the two fork buttons share one intent through a lost or foreign reply",async t=>{
  const first=Promise.withResolvers(),calls=[];
  const ui=await sidebarDesk(t,(op,args)=>{
    if(op==="conversation")return {id:args.chat,project:args.project,
      messages:[{role:"assistant",turn:"sample",content:"Synthetic text"}]};
    if(op==="fork-turn"){
      calls.push(args);
      if(calls.length===1)return first.promise;
      return {project:calls.length===2?"b":"a",id:"two"};
    }
  });
  ui.label("从此条回复创建分支探索").fire("click");
  await ui.click("从此轮分叉新会话");
  assert.equal(calls.length,1);
  first.reject(Error("未收到回复"));await tick();
  assert.match(ui.box.textContent,/未收到回复/);
  await ui.click("从此轮分叉新会话");
  assert.match(ui.box.textContent,/未确认分叉/);
  assert.ok(ui.label("会话操作菜单：a One"));
  await ui.click("从此条回复创建分支探索");
  assert.equal(calls.length,3);
  assert.equal(new Set(calls.map(item=>item.intent)).size,1);
  assert.equal(ui.path(),"/project/a/chat/two");
});

test("a late handoff failure cannot surface after a switch to a cloned project",async t=>{
  const lost=Promise.withResolvers();
  const ui=await sidebarDesk(t,(op,args)=>{
    if(op==="conversation")return {id:args.chat,project:args.project,
      messages:[],contextPressure:{utilization:0.9},handoffPolicy:{softWatermarkPct:80}};
    if(args.args?.action==="watermarks")return {softWatermarkPct:80};
    if(args.args?.action==="clean-window-handoff")return lost.promise;
  });
  ui.find("data-handoff-banner","true").all().find(el=>el.tagName==="BUTTON").fire("click");
  await tick();
  assert.equal(ui.calls.filter(([,args])=>args.args?.action==="clean-window-handoff").length,1);
  await ui.switchProject();
  lost.reject(Error("旧窗口交接错误"));await tick();
  assert.doesNotMatch(ui.box.textContent,/旧窗口交接错误/);
});

const permissionCall={id:"ask",tool:"sciauto_run_python",status:"pending",revision:0,job:"sample",
  input:JSON.stringify({code:"print(42)"}),expires:4102444800};

async function permissionDesk(t,respond,{role="owner",row=permissionCall}={}){
  let calls=[row,{...permissionCall,id:"old",status:"done"}];
  const ui=await sidebarDesk(t,(op,args)=>{
    if(op==="conversation")return {id:args.chat,project:args.project,messages:[],
      toolPermissions:{calls,tools:{sciauto_run_python:"运行 Python"},pending:[{id:"legacy",summary:"旧待办"}]}};
    if(op==="answer-tool")return respond(args,reply=>{calls=reply.calls;});
  },role);
  return {...ui,button:text=>ui.box.all().find(e=>e.tagName==="BUTTON"&&e.textContent===text),
    decisions:()=>ui.calls.filter(([op])=>op==="answer-tool").map(([,args])=>args)};
}

test("the workbench answers only the pending call, once, preserving revision zero",async t=>{
  const result=Promise.withResolvers();
  const ui=await permissionDesk(t,async(args,save)=>{
    const reply=await result.promise;
    save(reply);
    return reply;
  });
  const card=ui.find("data-permission-request","ask");
  assert.ok(card);
  assert.match(card.textContent,/运行 Python.*print\(42\)/s);
  assert.ok(!ui.find("data-permission-request","old"));
  assert.doesNotMatch(ui.box.textContent,/本会话始终允许|旧待办/);
  const allow=ui.button("允许本次"),deny=ui.button("拒绝");
  allow.fire("click");deny.fire("click");await tick();
  assert.deepEqual(ui.decisions(),[{project:"a",chat:"one",requestId:"ask",decision:"allow",revision:0}]);
  result.resolve({calls:[{...permissionCall,status:"allowed",revision:1}]});
  await t.waitFor(()=>assert.ok(!ui.find("data-permission-request","ask")));
  assert.equal(ui.calls.filter(([op])=>op==="conversation").length,2);
});

test("ambiguous permission replies require a read; no replay or stale cross-project feedback",async t=>{
  const late=Promise.withResolvers();
  const ui=await permissionDesk(t,args=>args.decision==="deny"?
    {calls:[{...permissionCall,status:"denied",revision:1,input:"{}"}]}:late.promise);
  ui.button("拒绝").fire("click");await tick();
  assert.match(ui.box.textContent,/未确认授权结果/);
  assert.ok(!ui.button("允许本次"));
  ui.button("刷新授权状态").fire("click");await tick();
  assert.equal(ui.decisions().length,1);
  ui.button("允许本次").fire("click");await tick();
  await ui.switchProject();
  const reads=ui.calls.length;
  late.reject(Error("late"));await tick();
  assert.equal(ui.calls.length,reads);
  assert.doesNotMatch(ui.box.textContent,/未确认授权结果|late/);
});

test("a permission receipt explicitly assigned to another project is not a confirmation",async t=>{
  const ui=await permissionDesk(t,()=>({project:"b",calls:[{...permissionCall,status:"denied",revision:1}]}));
  ui.button("拒绝").fire("click");await tick();
  assert.match(ui.box.textContent,/未确认授权结果/);
  assert.equal(ui.calls.filter(([op])=>op==="conversation").length,1);
});

test("reader and incomplete or expired tool calls cannot be approved",async t=>{
  for (const opts of [{role:"reader"},{role:"unknown"},...[{revision:null},{expires:1},{input:""},{job:""}].map(bad=>({row:{...permissionCall,...bad}}))]){
    const ui=await permissionDesk(t,()=>{},opts);
    assert.ok(!ui.button("允许本次")&&!ui.button("拒绝"));
    assert.equal(ui.decisions().length,0);
  }
});

test("permission decisions stay locked across workspace changes until a fresh read",async t=>{
  const late=Promise.withResolvers();
  const ui=await permissionDesk(t,()=>late.promise);
  ui.button("允许本次").fire("click");await tick();
  for(const path of ["/lab","/"]){
    ui.find("data-workspace-nav",path).fire("click");await tick();
  }
  ui.button("拒绝")?.fire("click");await tick();
  assert.equal(ui.decisions().length,1);
  late.reject(Error("lost"));await tick();
  assert.ok(ui.button("刷新授权状态"));
  assert.ok(!ui.button("允许本次"));
});

test("permission actions visibly expire while the conversation stays open",async t=>{
  const ui=await permissionDesk(t,()=>{}, {row:{...permissionCall,expires:Date.now()/1000+1}});
  assert.ok(ui.button("允许本次"));
  await t.waitFor(()=>assert.ok(!ui.button("允许本次")), {timeout:2000});
  assert.match(ui.box.textContent,/已过期/);
  assert.equal(ui.decisions().length,0);
  assert.equal(ui.calls.filter(([op])=>op==="conversation").length,1);
});

test("permission revocation targets only the current allowed or running call, even after the request deadline",async t=>{
  for(const status of ["allowed","running"]){
    const row={...permissionCall,status,expires:1,revision:1};
    const ui=await permissionDesk(t,(args,save)=>{
      const reply={calls:[{...row,status:"revoked",revision:2}]};
      save(reply);return reply;
    },{row});
    const revoke=ui.button("撤回本次授权");
    assert.ok(revoke);
    assert.ok(!ui.button("允许本次")&&!ui.button("拒绝"));
    assert.doesNotMatch(ui.box.textContent,/决策待认/);
    revoke.fire("click");revoke.fire("click");await tick();
    assert.deepEqual(ui.decisions(),[{project:"a",chat:"one",requestId:"ask",decision:"revoke",revision:1}]);
    assert.ok(!ui.button("撤回本次授权"));
  }
});

test("permission revocation never confirms a different status or allows a reader to write",async t=>{
  const row={...permissionCall,status:"running",revision:2};
  const reader=await permissionDesk(t,()=>{}, {row,role:"reader"});
  assert.ok(!reader.button("撤回本次授权"));
  const ui=await permissionDesk(t,()=>({calls:[{...row,status:"done",revision:3}]}),{row});
  ui.button("撤回本次授权").fire("click");await tick();
  assert.ok(ui.button("刷新授权状态"));
  assert.equal(ui.decisions().length,1);
});

test("a goal reply naming another chat cannot clear the current goal lock",async t=>{
  const ui=await sidebarDesk(t,(op,args)=>{
    if(op==="conversation")return {id:args.chat,project:args.project,messages:[],
      goals:[{id:"g",status:"running",availableActions:["stop"]}]};
    if(op==="stop-goal")return {id:"g",chat:"two"};
  });
  const button=label=>ui.box.all().find(el=>el.tagName==="BUTTON"&&el.textContent===label);
  button("停止目标").fire("click");await tick();
  assert.ok(button("刷新目标状态"));
  assert.equal(ui.calls.filter(([op])=>op==="conversation").length,1);
});

test("a rejected sidebar fork shows a useful error without opening an unverified chat",async t=>{
  const ui=await sidebarDesk(t,op=>op==="fork-chat"?{ok:false,id:"old",message:"分叉未获确认"}:undefined);
  await ui.click("会话操作菜单：a One");await ui.click("分叉会话");
  assert.match(ui.box.textContent,/分叉未获确认/);
  assert.deepEqual(ui.calls.filter(([op])=>op==="open").map(([,a])=>a.project),["a"]);
});

test("sidebar filters combine pinned and active rows without rereading the project",async t=>{
  const ui=await sidebarDesk(t,()=>{});
  await ui.click("仅看运行或待办任务");await ui.click("筛选当前项目任务");
  const input=ui.label("搜索研究会话");
  input.value="  TWO ";input.fire("input");await tick();
  assert.ok(ui.label("会话操作菜单：a Two"));
  assert.ok(!ui.label("会话操作菜单：a One"));
  input.value="no match";input.fire("input");await tick();
  ui.box.all().find(e=>e.tagName==="BUTTON" && e.textContent==="清除筛选").fire("click");await tick();
  assert.ok(ui.label("会话操作菜单：a One") && ui.label("会话操作菜单：a Two"));
  assert.equal(ui.calls.filter(([op])=>op==="open").length,1);
});

test("an obsolete archive response cannot replace a reopened list",async t=>{
  let reads=0;
  const previous=Promise.withResolvers();
  const ui=await sidebarDesk(t,op=>op==="archives"?(++reads===1?previous.promise:{tasks:[{id:"new",title:"current archive"}]}):undefined);
  for(let i=0;i<3;i++)await ui.click("已归档会话箱");
  previous.resolve({tasks:[{id:"old",title:"obsolete archive"}]});await tick();
  assert.match(ui.box.textContent,/current archive/);
  assert.doesNotMatch(ui.box.textContent,/obsolete archive/);
  assert.equal(reads,2);
});

test("archived clones show their own project and a missing project never restores into the selection",async t=>{
  const tasks=["a","b"].map(project=>({id:"same",project,projectTitle:"工程"+project,title:"同名分析"}));
  tasks.push({id:"same",title:"未标识"});
  const ui=await sidebarDesk(t,op=>op==="archives"?{tasks}:op==="archive"?{archived:false}:undefined);
  await ui.click("已归档会话箱");
  const rows=ui.box.all().filter(el=>el.tagName==="LI" && el.textContent.includes("同名分析"));
  assert.deepEqual(rows.map(row=>row.textContent.includes("工程a")?"a":row.textContent.includes("工程b")?"b":"?"),["a","b"]);
  assert.match(ui.box.textContent,/未标识.*工程未确认/);
  const buttons=ui.box.all().filter(el=>el.attrs["aria-label"]?.startsWith("恢复归档会话"));
  assert.equal(buttons.length,2);
  buttons.find(el=>el.attrs["aria-label"].includes("工程b")).fire("click");
  await tick();
  assert.deepEqual(ui.calls.filter(([op])=>op==="archive"),[["archive",{project:"b",chat:"same",archived:false}]]);
  assert.equal(ui.calls.filter(([op])=>op==="open").length,1);
});

function dragTransfer(){
  const data=new Map();
  return {setData:(type,value)=>data.set(type,value),getData:type=>data.get(type)||""};
}

test("only a live same-project drag can sort tasks, and keyboard sorting scopes both ids",async t=>{
  const ui=await sidebarDesk(t,(op,args)=>{
    if(op==="open")return {id:args.project,role:"owner",chats:[{id:"one",title:args.project+" One"},{id:"two"}]};
    if(op==="move-sidebar")return {moved:args.item};
  });
  const row=id=>ui.find("data-sidebar-item",id);
  const moves=()=>ui.calls.filter(([op])=>op==="move-sidebar").map(([,args])=>args);
  const foreign=dragTransfer();
  foreign.setData("text/plain",JSON.stringify({kind:"tasks",id:"two",group:"chats-a"}));
  row("one").fire("drop",{dataTransfer:foreign});
  assert.deepEqual(moves(),[]);
  const drag=()=>{const dataTransfer=dragTransfer();row("two").fire("dragstart",{dataTransfer});return dataTransfer;};
  const drop=dataTransfer=>row("one").fire("drop",{dataTransfer});
  const cancelled=drag();
  row("two").fire("dragend");
  drop(cancelled);
  const stale=drag();
  await ui.switchProject();
  drop(stale);
  await ui.go("/project/a/chat/one");
  await t.waitFor(()=>assert.ok(ui.label("会话操作菜单：a One")));
  drop(stale);
  drag();
  drop(cancelled);
  assert.deepEqual(moves(),[]);
  const valid=drag();
  drop(valid);drop(valid);await tick();
  const move={kind:"tasks",item:"two",before:"one",project:"a",beforeProject:"a"};
  assert.deepEqual(moves(),[move]);
  const next={sidebarGroup:"chats-a",sidebarItem:"two",sidebarProject:"b"};
  const down=()=>row("one").fire("keydown",{altKey:true,key:"ArrowDown",currentTarget:{nextElementSibling:{dataset:next}}});
  down();
  assert.deepEqual(moves(),[move]);
  next.sidebarProject="a";
  down();
  assert.deepEqual(moves(),[move,move]);
});

test("a duplicate chat id in another project does not inherit open tabs or an unscoped fork",async t=>{
  const previous=Object.getOwnPropertyDescriptor(globalThis,"sessionStorage");
  const tabs=new Map([["sciauto.tabs",JSON.stringify(["one","two"])]]);
  Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:{
    getItem:key=>tabs.get(key)??null,setItem:(key,value)=>tabs.set(key,value),
  }});
  t.after(()=>{if(previous)Object.defineProperty(globalThis,"sessionStorage",previous);else delete globalThis.sessionStorage;});
  const ui=await sidebarDesk(t,op=>op==="fork-chat"?{id:"two"}:undefined);
  await ui.go("/project/a/chat/two");
  await t.waitFor(()=>assert.ok(ui.find("data-tab","two")));
  await ui.switchProject();
  assert.ok(!ui.find("data-tab","two"));
  await ui.click("会话操作菜单：b One");await ui.click("分叉会话");
  assert.match(ui.box.textContent,/未确认分叉/);
  assert.equal(ui.find("data-task-pill","one").attrs["data-active"],"true");
});

test("switching to the lab cannot submit the same goal twice or drop its uncertain result",async t=>{
  const pending=Promise.withResolvers(),actions=[];
  const ui=await sidebarDesk(t,(op,args)=>{
    if(op==="conversation")return {project:args.project,id:args.chat,messages:[],
      goals:[{id:"g",status:"resume",availableActions:["resume"],objective:"合成目标"}]};
    if(op==="resume-goal"){actions.push(args);return pending.promise;}
    if(args.args?.action==="workflows-list")return {workflows:[]};
  });
  const button=text=>ui.box.all().find(el=>el.tagName==="BUTTON"&&el.textContent===text);
  button("继续执行").fire("click");await tick();
  ui.find("data-workspace-nav","/lab").fire("click");await tick();
  button("继续执行")?.fire("click");
  assert.equal(actions.length,1);
  assert.ok(button("正在提交…"));
  pending.reject(Error("lost response"));await tick();
  assert.ok(button("刷新目标状态"));
  await ui.go("/project/b/chat/one");
  assert.ok(button("继续执行"));
  assert.ok(!button("刷新目标状态"));
});

test("goal actions follow verified availability, protect terminal states and explain an ambiguous stop",async t=>{
  const [{ConversationWorkspace}]=await loadShell("workspaces/conversation-workspace.js");
  const {box,root}=mount(t),calls=[],pending=Promise.withResolvers();
  let refreshed=0;
  const render=(status,availableActions,writable=true,project="a")=>{
    const goal={id:"g",status,availableActions,objective:"合成分析"};
    root.render(h(ConversationWorkspace,{activeProject:{id:project},session:{project,id:"one",messages:[]},
      goals:[goal],writable,onRefreshSession:()=>{refreshed++;},
      request:(op,args)=>{calls.push([op,args]);return pending.promise;}}));
  };
  const button=text=>box.all().find(el=>el.tagName==="BUTTON"&&el.textContent===text);
  for (const [status,label] of [["failed","执行失败"],["stopped","已停止"],["done","已完成"],["unknown","状态待确认"]]){
    render(status,[]);
    assert.ok(box.textContent.includes(label),status);
    assert.ok(!button("继续执行")&&!button("停止目标"));
  }
  render("resume",["resume"],false);
  assert.ok(!button("继续执行"));
  render("resume",["resume"]);
  assert.ok(button("继续执行"));
  render("running",["stop"]);
  const stop=button("停止目标");
  stop.fire("click");stop.fire("click");
  assert.deepEqual(calls,[["stop-goal",{project:"a",chat:"one",goal:"g"}]]);
  pending.resolve({id:"other"});await tick();
  assert.match(box.textContent,/未确认.*刷新/);
  assert.equal(refreshed,0);
  render("running",["stop"],true,"b");
  assert.doesNotMatch(box.textContent,/未确认.*刷新/);
});

test("read-only sidebar keyboard and drop controls never dispatch a reorder",async t=>{
  const ui=await sidebarDesk(t,()=>{},"reader");
  const row=ui.find("data-sidebar-item","one"),group=row.attrs["data-sidebar-group"];
  row.fire("keydown",{key:"ArrowUp",altKey:true,currentTarget:{previousElementSibling:{dataset:{sidebarGroup:group,sidebarItem:"other"}}}});
  row.fire("drop",{dataTransfer:{getData:()=>JSON.stringify({kind:"tasks",id:"other",group})}});
  await tick();
  assert.equal(ui.calls.filter(([op])=>op==="move-sidebar").length,0);
});

const mentionReply=value=>({items:[{kind:"file",value,label:"@file:"+value}]});
async function mentionDesk(t,lookup,conversation) {
  const ui=await liveWorkbench(t),calls=[];
  const projects=["a","b"].map(id=>({id,title:id,role:"owner",chats:[{id:"one"},{id:"two"}]}));
  ui.render(async (op,{project,chat,op:action,args},signal)=>{
    if(op==="projects")return projects;
    if(op==="open")return projects.find(p=>p.id===project);
    if(op==="conversation")return conversation?.(project,chat) ?? {project,id:chat,messages:[]};
    if(action==="r16-mentions"){
      calls.push({project,...args,signal});
      return lookup(project,args);
    }
    return {version:"v",items:[]};
  });
  await t.waitFor(()=>assert.equal(ui.find("data-task-pill","one")?.attrs["data-active"],"true"));
  return {...ui,calls,async type(value){ui.input().value=value;ui.input().fire("input");await tick();}};
}

test("file and folder mentions accept Chinese input and preserve pinned tokens through IME and Tab",async t=>{
  const item={kind:"file",value:"观察/结果 A，50%.csv",mentionToken:"@file:观察/结果%20A%EF%BC%8C50%25.csv#v1-123"};
  const ui=await mentionDesk(t,(_project,{scope})=>({items:[scope==="file"?item:
    {kind:"folder",value:"观察 A)"}]}));
  await ui.type("分析 @file:观察/结果");
  await t.waitFor(()=>assert.ok(ui.box.textContent.includes(item.value)));
  assert.equal(ui.calls.at(-1).query,"观察/结果");
  ui.input().fire("keydown",{key:"Enter",isComposing:true});await tick();
  assert.equal(ui.input().value,"分析 @file:观察/结果");
  ui.input().fire("keydown",{key:"Tab"});await tick();
  assert.equal(ui.input().value,"分析 "+item.mentionToken+" ");
  await ui.type("分析 @folder:观察");
  await t.waitFor(()=>assert.ok(ui.box.textContent.includes("观察 A)")));
  ui.input().fire("keydown",{key:"Tab"});await tick();
  assert.equal(ui.input().value,"分析 @folder:"+encodeURIComponent("观察 A")+"%29 ");
});

test("the live composer pins selected memory versions without rewriting typed or legacy references",async t=>{
  const ui=await mentionDesk(t,(_project,{query})=>({items:[query==="new"
    ? {kind:"memory",value:"a#1",version:"v1/a",label:"核准记忆",mentionToken:"@memory:a%231"}
    : {kind:"memory",value:"old",label:"旧记忆"}]}));
  const typed="参考 @memory:原始记录 和 ";
  await ui.type(typed+"@memory:new");
  await t.waitFor(()=>assert.match(ui.box.textContent,/@memory:核准记忆/));
  ui.input().fire("keydown",{key:"Tab"});await tick();
  assert.equal(ui.input().value,typed+"@memory:a%231#v1%2Fa ");
  await ui.type(typed+"@memory:old");
  await t.waitFor(()=>assert.match(ui.box.textContent,/@memory:旧记忆/));
  ui.input().fire("keydown",{key:"Tab"});await tick();
  assert.equal(ui.input().value,typed+"@memory:old ");
});

test("mention suggestions never cross pending chat or project boundaries, even for identical drafts",async t=>{
  const opening=Promise.withResolvers(),hits=Promise.withResolvers();
  let returning=false;
  const ui=await mentionDesk(t,(project,{chat})=>returning?hits.promise:mentionReply(project+"-"+chat+".csv"),
    (project,chat)=>returning && project==="a" && chat==="one" ? opening.promise : undefined);
  const draft="分析 @file:sample";
  await ui.type(draft);
  await t.waitFor(()=>assert.match(ui.box.textContent,/@file:a-one.csv/));
  await ui.go("/project/b/chat/one");await ui.type(draft);
  await t.waitFor(()=>assert.match(ui.box.textContent,/@file:b-one.csv/));
  returning=true;
  await ui.go("/project/a/chat/one");
  await t.waitFor(()=>assert.equal(ui.input().value,draft));
  assert.doesNotMatch(ui.box.textContent,/@file:b-one.csv/);
  ui.input().fire("keydown",{key:"Tab"});await tick();
  assert.equal(ui.input().value,draft);
  assert.deepEqual(ui.calls.map(x=>[x.project,x.chat]),[["a","one"],["b","one"]]);
  opening.resolve({id:"one",project:"a",messages:[]});
  await t.waitFor(()=>assert.equal(ui.calls.length,3));
  hits.resolve(mentionReply("a-current.csv"));
  await t.waitFor(()=>assert.match(ui.box.textContent,/@file:a-current.csv/));
  assert.deepEqual(ui.calls.map(x=>x.chat),["one","one","one"]);
});

test("a verified empty project still supports pre-chat mentions and IME composition never accepts a suggestion",async t=>{
  const ui=await liveWorkbench(t),opened=Promise.withResolvers(),requests=[];
  const project={id:"empty",role:"owner",chats:[]};
  ui.render(async(op,payload)=>{
    if(op==="projects")return [project];
    if(op==="open")return opened.promise;
    if(payload.op==="r16-mentions"){
      requests.push(payload);
      return mentionReply("table.csv");
    }
    return {version:"v",items:[]};
  });
  ui.input().value="@file:tab";ui.input().fire("input");await tick();
  assert.deepEqual(requests,[]);
  opened.resolve(project);
  await t.waitFor(()=>assert.match(ui.box.textContent,/@file:table.csv/));
  assert.deepEqual(requests,[{project:"empty",op:"r16-mentions",args:{chat:"",scope:"file",query:"tab",limit:8}}]);
  ui.input().fire("keydown",{key:"Enter",isComposing:true});await tick();
  assert.equal(ui.input().value,"@file:tab");
  ui.input().fire("keydown",{key:"Enter"});await tick();
  assert.equal(ui.input().value,"@file:table.csv ");
});

test("reopening the same chat waits for a verified conversation before looking up an existing mention",async t=>{
  const delayed=Promise.withResolvers(),reply=Promise.withResolvers();
  let reopening=false;
  const ui=await mentionDesk(t,()=>reopening?mentionReply("fresh.csv"):reply.promise,
    ()=>reopening?delayed.promise:undefined);
  await ui.type("@file:study");
  await t.waitFor(()=>assert.equal(ui.calls.length,1));
  await ui.go("/hosts");
  assert.equal(ui.calls[0].signal.aborted,true);
  reopening=true;
  await ui.go("/project/a/chat/one");
  reply.resolve(mentionReply("stale.csv"));await tick();
  assert.equal(ui.input().value,"@file:study");
  assert.equal(ui.calls.length,1);
  assert.doesNotMatch(ui.box.textContent,/@file:(stale|fresh).csv/);
  delayed.resolve({project:"a",id:"one",messages:[]});
  await t.waitFor(()=>assert.match(ui.box.textContent,/@file:fresh.csv/));
  assert.equal(ui.calls.length,2);
});

test("only a change to the active mention needs another lookup and late matches cannot replace it",async t=>{
  const slow=Promise.withResolvers();
  const ui=await mentionDesk(t,(_,args)=>args.query==="old"?slow.promise:mentionReply(args.query+".csv"));
  await ui.type("原文 @file:old");
  await ui.type("另一段文字 @file:old");
  assert.equal(ui.calls.length,1);
  await ui.type("另一段文字 @file:new");
  assert.ok(ui.calls[0].signal.aborted);
  await t.waitFor(()=>assert.match(ui.box.textContent,/@file:new.csv/));
  slow.resolve(mentionReply("old.csv"));await tick();
  assert.doesNotMatch(ui.box.textContent,/@file:old.csv/);
  await ui.type("保持换行\n@file:new");
  assert.deepEqual(ui.calls.map(x=>[x.scope,x.query,x.limit]),[["file","old",8],["file","new",8]]);
  ui.input().fire("keydown",{key:"Tab"});await tick();
  assert.equal(ui.input().value,"保持换行\n@file:new.csv ");
});

test("changing the active query immediately retires selectable hits and Escape is local to this chat",async t=>{
  const slow=Promise.withResolvers();
  const ui=await mentionDesk(t,(_,args)=>args.query==="pending" && args.chat==="one"?slow.promise:mentionReply(args.chat+".csv"));
  await ui.type("@file:study");
  await t.waitFor(()=>assert.match(ui.box.textContent,/@file:one.csv/));
  await ui.type("@file:pending");
  assert.doesNotMatch(ui.box.textContent,/@file:one.csv/);
  slow.resolve(mentionReply("first.csv"));
  await t.waitFor(()=>assert.match(ui.box.textContent,/@file:first.csv/));
  ui.input().fire("keydown",{key:"Escape"});await tick();
  assert.ok(!ui.find("data-mention-popover","true"));
  await ui.go("/project/a/chat/two");await ui.type("@file:pending");
  await t.waitFor(()=>assert.match(ui.box.textContent,/@file:two.csv/));
  assert.doesNotMatch(ui.box.textContent,/@file:first.csv/);
});

test("a draft typed during project loading stays with that project through navigation and retry", async t => {
  const {render, input, go, find} = await liveWorkbench(t);
  const slow = Promise.withResolvers(), entered = Promise.withResolvers();
  const a = {id:"a", chats:[{id:"first"}]}, b = {id:"b", chats:[{id:"second"}]};
  let loading = true;
  render(async (op, {project,chat}) => {
    if (op === "projects") return [a,b];
    if (op === "open") {
      if (project === "b") return b;
      if (!loading) return a;
      loading = false;
      entered.resolve();
      return slow.promise;
    }
    if (op === "conversation") return {project,id:chat,messages:[]};
    if (op === "models") return {version:"v",items:[]};
    return {};
  });
  await entered.promise;
  await tick();
  input().value = "private draft A";
  input().fire("input");
  await tick();
  await go("/project/b");
  await t.waitFor(() => assert.ok(find("data-session-popover-host","second")));
  assert.equal(input().value, "");
  input().value = "private draft B";
  input().fire("input");
  slow.resolve(a);
  await tick();
  assert.equal(input().value, "private draft B");
  await go("/project/a");
  await t.waitFor(() => assert.equal(input().value, "private draft A"));
  await go("/project/b/chat/second");
  await t.waitFor(() => assert.equal(input().value, "private draft B"));
});

for (const nextDraft of ["保留已编辑的下一条", ""]) test("an interrupted first send keeps the attachment with " +
  (nextDraft ? "an edited draft" : "a cleared draft"),async t=>{
  const ui=await liveWorkbench(t),calls=[],response=Promise.withResolvers();
  let intent, released=false;
  ui.render(async (op,body)=>{
    const {project,chat}=body;
    if(op==="projects")return [{id:"a"}];
    if(op==="open")return {id:project,role:"owner",chats:intent?[{id:"one"}]:[],
      pendingHome:intent&&!released?[{id:"one",intent}]:[]};
    if(op==="conversation")return {project,id:chat,messages:[],model:"m",active:released?null:"unknown",
      unconfirmedJob:released?null:"job",pendingTurn:null};
    if(op==="stage-attachment")return {attachment:{stagedReceipt:"file"}};
    if(op==="start-home-turn"){
      calls.push(op); intent=body.intent;
      await response.promise;
      return {project,id:"one",status:"unknown",intent};
    }
    if(op==="release-unconfirmed-turn"){
      calls.push(op);released=true;
      return {...body,released:true,homeIntent:intent};
    }
    return {version:"v",recommended:"m",items:[{id:"m"}]};
  });
  const button=name=>ui.box.all().find(el=>el.tagName==="BUTTON" && el.textContent===name);
  await t.waitFor(()=>assert.ok(ui.find("data-tour-anchor","composer")));
  await tick();
  const file={name:"trial.txt",arrayBuffer:async()=>new Uint8Array([1]).buffer};
  ui.find("data-tour-anchor","composer").fire("drop",{dataTransfer:{files:[file]}});
  await t.waitFor(()=>assert.ok(ui.find("aria-label","移除附件 trial.txt")));
  ui.input().value="首发";ui.input().fire("input");await tick();
  ui.input().fire("keydown",{key:"Enter"});await tick();
  assert.ok(intent);
  ui.input().value=nextDraft;ui.input().fire("input");await tick();
  response.resolve();
  await t.waitFor(()=>assert.ok(button("解除本地占用")));
  assert.equal(ui.input().value,nextDraft);
  assert.ok(ui.find("aria-label","移除附件 trial.txt"));
  button("解除本地占用").fire("click");await tick();
  button("确认解除").fire("click");
  await t.waitFor(()=>assert.ok(ui.find("aria-label","发送研究指令")));
  assert.equal(ui.input().value,nextDraft);
  assert.ok(ui.find("aria-label","移除附件 trial.txt"));
  assert.deepEqual(calls,["start-home-turn","release-unconfirmed-turn"]);
});

async function unresolvedDesk(t,{role="owner",job="job",home=false}={}){
  const ui=await liveWorkbench(t), calls=[], reply=Promise.withResolvers();
  const item={id:"one",intent:"a".repeat(32)};
  let released=false;
  ui.render(async (op,body)=>{
    const {project,chat}=body;
    if(op==="projects")return [{id:"a"},{id:"b"}];
    if(op==="open")return {id:project,role,chats:[{id:"one",active:released?null:"unknown"}],
      pendingHome:home&&!released?[item]:[]};
    if(op==="conversation")return {project,id:chat,messages:[],active:released?null:"unknown",
      unconfirmedJob:released?null:job,pendingTurn:released||home?null:item};
    if(op==="release-unconfirmed-turn"){
      calls.push(body);
      const result=await reply.promise;
      if(result===true){
        released=true;
        return {...body,released:true,[home?"homeIntent":"turnIntent"]:item.intent};
      }
      return result;
    }
    if(["send-turn","start-home-turn","add-supplement","ack-turn","ack-home-turn"].includes(op))calls.push(op);
    return {version:"v",items:[]};
  });
  const button=name=>ui.box.all().find(el=>el.tagName==="BUTTON" && el.textContent===name);
  await t.waitFor(()=>assert.ok(ui.find("data-session-popover-host","one")));
  await tick();
  ui.input().value="保留我的草稿";ui.input().fire("input");await tick();
  return {...ui,button,calls,reply};
}

for(const home of [true,false])test("an unknown "+(home?"first":"ordinary")+" turn offers a scoped manual release without replay",async t=>{
  const ui=await unresolvedDesk(t,{home});
  assert.ok(!ui.find("data-hero-greeting","true"));
  assert.doesNotMatch(ui.box.textContent,/核对首发状态|核对发送状态|任务尚未确认结束|运行中/);
  assert.match(ui.box.textContent,/可能已执行.*计费/);
  ui.input().fire("keydown",{key:"Enter"});
  ui.button("解除本地占用").fire("click");await tick();
  assert.match(ui.box.textContent,/不会重新发送/);
  ui.button("取消").fire("click");await tick();
  assert.deepEqual(ui.calls,[]);
  ui.button("解除本地占用").fire("click");await tick();
  const confirm=ui.button("确认解除");
  confirm.fire("click");confirm.fire("click");await tick();
  assert.deepEqual(ui.calls,[{project:"a",chat:"one",job:"job"}]);
  ui.reply.resolve(true);
  await t.waitFor(()=>assert.ok(ui.find("data-hero-greeting","true")));
  assert.equal(ui.input().value,"保留我的草稿");
  assert.doesNotMatch(ui.box.textContent,/待核对|核对首发状态|核对发送状态|状态待确认|解除本地占用/);
  assert.equal(ui.calls.length,1);
});

for(const options of [{role:"reader"},{job:null}])test("unknown turns need write permission and job binding "+JSON.stringify(options),async t=>{
  const ui=await unresolvedDesk(t,options);
  assert.ok(ui.button("刷新任务状态"));
  assert.ok(!ui.button("解除本地占用"));
  assert.ok(!ui.find("data-hero-greeting","true"));
});

test("a release cannot apply a mismatched receipt to the current chat",async t=>{
  const ui=await unresolvedDesk(t);
  ui.button("解除本地占用").fire("click");await tick();
  ui.button("确认解除").fire("click");
  ui.reply.resolve({project:"a",chat:"one",job:"other",released:true});await tick();
  assert.match(ui.box.textContent,/未确认解除/);
  assert.ok(ui.button("解除本地占用"));
  assert.equal(ui.input().value,"保留我的草稿");
});

test("a late release failure cannot affect another project with the same chat and job",async t=>{
  const ui=await unresolvedDesk(t);
  ui.button("解除本地占用").fire("click");await tick();
  ui.button("确认解除").fire("click");
  await ui.go("/project/b/chat/one");
  ui.reply.reject(Error("former project"));await tick();
  assert.doesNotMatch(ui.box.textContent,/former project|未确认解除/);
  assert.equal(ui.input().value,"");
  assert.ok(ui.button("解除本地占用"));
});

async function activeTurnDesk(t,stop,role="owner"){
  const ui=await liveWorkbench(t),stops=[],reads=[];
  const projects=["a","b"].map(id=>({id,title:id,role,chats:[{id:"one",title:"Task",active:true}]}));
  let active=true,stopId="job";
  ui.render(async(op,payload)=>{
    const {project,chat}=payload;
    if(op==="projects")return projects;
    if(op==="open")return projects.find(p=>p.id===project);
    if(op==="conversation"){
      reads.push([project,chat]);
      return {id:chat,project,active,stopId:active?stopId:null,messages:[]};
    }
    if(op==="stop-turn"){stops.push(payload);return stop();}
    return {version:"v",items:[]};
  });
  const label=name=>ui.find("aria-label",name);
  await t.waitFor(()=>assert.ok(label("发送补充")));
  ui.input().value="未发送补充";ui.input().fire("input");await tick();
  return {...ui,label,reads,stops,finish(){active=null;},unconfirmed(){active="sent";stopId=null;}};
}

test("a dismissed handoff belongs to a project as well as a chat",async t=>{
  const ui=await liveWorkbench(t);
  const projects=["a","b"].map(id=>({id,role:"owner",chats:[{id:"one"}]}));
  ui.render(async(op,{project,chat})=>{
    if(op==="projects")return projects;
    if(op==="open")return projects.find(p=>p.id===project);
    if(op==="conversation")return {project,id:chat,messages:[],handoffBootstrap:{bootstrapPrompt:"handoff-"+project}};
    return {version:"v",items:[]};
  });
  await t.waitFor(()=>assert.match(ui.box.textContent,/handoff-a/));
  const previous=globalThis.document;
  try{
    globalThis.document={querySelector:()=>null};
    ui.box.all().find(e=>e.tagName==="BUTTON" && e.textContent==="忽略").fire("click");
  }finally{if(previous===undefined)delete globalThis.document;else globalThis.document=previous;}
  await tick();
  assert.doesNotMatch(ui.box.textContent,/handoff-a/);
  await ui.go("/project/b/chat/one");
  assert.match(ui.box.textContent,/handoff-b/);
  await ui.go("/project/a/chat/one");
  assert.doesNotMatch(ui.box.textContent,/handoff-a/);
});

test("after a stop the server can retire the stop token before confirming the job has ended",async t=>{
  const ui=await activeTurnDesk(t,()=>({requested:true}));
  ui.unconfirmed();
  ui.label("停止当前回合").fire("click");await tick();
  const refresh=ui.box.all().find(e=>e.tagName==="BUTTON"&&e.textContent==="刷新任务状态");
  assert.ok(refresh);
  assert.ok(!ui.label("停止当前回合"));
  assert.match(ui.box.textContent,/任务尚未确认结束/);
  ui.input().fire("keydown",{key:"Enter"});await tick();
  assert.equal(ui.input().value,"未发送补充");
  ui.finish();
  refresh.fire("click");await tick();
  assert.ok(ui.label("发送研究指令"));
});

test("an accepted stop awaiting completion is not an empty workspace or a model setup problem",async t=>{
  const ui=await activeTurnDesk(t,()=>({requested:true}));
  ui.label("停止当前回合").fire("click");await tick();
  await t.waitFor(()=>assert.ok(ui.label("等待任务停止")));
  assert.ok(ui.find("data-empty-stage","false"));
  assert.match(ui.box.textContent,/任务尚未确认结束/);
  assert.doesNotMatch(ui.box.textContent,/配置模型/);
  ui.input().fire("keydown",{key:"Enter"});await tick();
  assert.equal(ui.input().value,"未发送补充");
  ui.finish();
  ui.box.all().find(e=>e.tagName==="BUTTON" && e.textContent==="刷新任务状态").fire("click");
  await t.waitFor(()=>assert.ok(ui.label("发送研究指令")));
  assert.equal(ui.stops.length,1);
  assert.doesNotMatch(ui.box.textContent,/任务尚未确认结束/);
});

test("stop uses one request and refreshes the sidebar without discarding the unsent supplement",async t=>{
  const reply=Promise.withResolvers(),ui=await activeTurnDesk(t,()=>reply.promise);
  const button=ui.label("停止当前回合");
  button.fire("click");button.fire("click");await tick();
  assert.deepEqual(ui.stops,[{project:"a",chat:"one",job:"job"}]);
  assert.ok(ui.label("正在请求停止"));
  ui.finish();reply.resolve({requested:true});
  await t.waitFor(()=>assert.ok(ui.label("发送研究指令")));
  assert.doesNotMatch(ui.find("data-session-popover-host","one").textContent,/运行中/);
  assert.equal(ui.input().value,"未发送补充");
  assert.equal(ui.reads.length,2);
});

test("rejected and interrupted stops preserve input and allow a deliberate retry",async t=>{
  let attempts=0;
  const ui=await activeTurnDesk(t,()=>{
    if(++attempts===1)return {requested:false};
    if(attempts===2)throw Error("connection interrupted");
    return {requested:true};
  });
  for(let i=0;i<2;i++){
    ui.label("停止当前回合").fire("click");await tick();
    assert.match(ui.box.textContent,/未确认停止/);
    assert.equal(ui.input().value,"未发送补充");
    assert.equal(ui.reads.length,1);
  }
  ui.finish();ui.label("停止当前回合").fire("click");
  await t.waitFor(()=>assert.ok(ui.label("发送研究指令")));
  assert.equal(attempts,3);
});

test("a stop receipt arriving after reopening cannot reload a newer selection of the same task",async t=>{
  const late=Promise.withResolvers(),ui=await activeTurnDesk(t,()=>late.promise);
  ui.label("停止当前回合").fire("click");
  await ui.go("/project/b/chat/one");await ui.go("/project/a/chat/one");
  const count=ui.reads.length;
  late.resolve({requested:true});await tick();await tick();
  assert.equal(ui.reads.length,count);
  assert.equal(ui.input().value,"未发送补充");
});

test("distinct projects can wait for stop confirmation independently even with the same job and chat ids",async t=>{
  const ui=await activeTurnDesk(t,()=>({requested:true}));
  ui.label("停止当前回合").fire("click");await tick();
  await t.waitFor(()=>assert.ok(ui.label("等待任务停止")));
  await ui.go("/project/b/chat/one");
  ui.label("停止当前回合").fire("click");await tick();
  await t.waitFor(()=>assert.ok(ui.label("等待任务停止")));
  await ui.go("/project/a/chat/one");
  assert.ok(ui.label("等待任务停止"));
  assert.deepEqual(ui.stops.map(a=>a.project),["a","b"]);
});

test("readers have no control for stopping an active turn",async t=>{
  const ui=await activeTurnDesk(t,()=>({requested:true}),"reader");
  assert.ok(!ui.label("停止当前回合"));
  assert.deepEqual(ui.stops,[]);
});

test("Enter immediately echoes the draft and a delayed reply advances even without SSE",async t=>{
  const ui=await liveWorkbench(t),send=Promise.withResolvers(),reads=[];
  const pid="workspace",cid="chat",prompt="展示中间输出";
  let final=false;
  ui.render(async(op,{project,chat})=>{
    if(op==="projects")return [{id:pid}];
    if(op==="open")return {id:project,chats:[{id:cid}]};
    if(op==="conversation")return {project,id:chat,model:"m",messages:final?[
      {role:"user",turn:"one",content:prompt},{role:"assistant",turn:"one",content:"分段输出完毕"}]:[]};
    if(op==="models")return {version:"v",items:[{id:"m"}]};
    if(op==="send-turn")return send.promise;
    if(op==="turn-preview"){
      reads.push([project,chat]);
      if(reads.length===1)throw Error("temporarily disconnected");
      return {project,id:chat,active:"sent",stopId:"one",preview:{prompt,text:"分段输出"}};
    }
    return {};
  });
  await t.waitFor(()=>assert.ok(ui.find("data-session-popover-host",cid)));
  const feed=ui.find("data-workspace-surface","/");
  Object.assign(feed,{scrollTop:0,scrollHeight:900,clientHeight:300});
  ui.input().value=prompt;
  ui.input().fire("input"); await tick();
  ui.input().fire("keydown",{key:"Enter"}); await tick();
  assert.equal(ui.find("data-turn-prompt","true")?.textContent,prompt);
  assert.equal(ui.input().value,"","the submitted prompt moves into the transcript immediately");
  assert.ok(ui.find("data-empty-stage","false"));
  assert.ok(feed.scrollTop>=600);
  feed.scrollTop=100;feed.fire("scroll");
  await tick();
  assert.ok(ui.find("aria-label","回到实时输出"));
  await t.waitFor(()=>assert.match(ui.find("data-turn-reply","true")?.textContent||"",/分段输出/),{timeout:4200});
  assert.equal(feed.scrollTop,100,"reading earlier messages must pause auto-follow");
  assert.deepEqual(reads.slice(0,2),[[pid,cid],[pid,cid]]);
  assert.ok(ui.find("aria-label","停止当前回合"));
  final=true;send.resolve({status:"done"});
  await t.waitFor(()=>assert.match(ui.box.textContent,/分段输出完毕/));
  assert.equal(ui.find("data-turn-prompt","true"),undefined);
  assert.equal(ui.find("data-turn-reply","true"),undefined);
  assert.equal(ui.box.textContent.split(prompt).length,2);
  assert.equal(feed.scrollTop,100,"completion must not jump away from earlier messages");
});

test("pending submissions block duplicate sends only in the originating conversation", async t => {
  const {render, input, go, find, box} = await liveWorkbench(t);
  const calls = [], replies = {a:Promise.withResolvers(), b:Promise.withResolvers()};
  const projects = ["a","b"].map(id => ({id,title:id,chats:[{id:"chat",title:id}]}));
  render(async (op,{project,chat,prompt}) => {
    if (op === "projects") return projects;
    if (op === "open") return projects.find(p => p.id === project);
    if (op === "conversation") return {project,id:chat,model:"m",messages:[]};
    if (op === "models") return {version:"v", items:[{id:"m"}]};
    if (op === "send-turn") {
      calls.push([project,chat,prompt]);
      return replies[project].promise;
    }
    return {};
  });
  const attempt = async value => {
    input().value = value;
    input().fire("input");
    await tick();
    input().fire("keydown", {key:"Enter"});
    input().fire("keydown", {key:"Enter"});
    await tick();
  };
  await t.waitFor(() => assert.ok(find("data-session-popover-host","chat")));
  await attempt("first");
  assert.deepEqual(calls, [["a","chat","first"]]);
  await go("/project/b/chat/chat");
  await attempt("second");
  assert.deepEqual(calls, [["a","chat","first"], ["b","chat","second"]]);
  await go("/project/a/chat/chat");
  assert.ok(find("aria-label","提交中"));
  await go("/project/b/chat/chat");
  replies.a.reject(Error("private error A"));
  await tick();
  assert.equal(input().value, "");
  assert.equal(find("data-turn-prompt","true").textContent,"second");
  assert.ok(find("aria-label","提交中"));
  assert.doesNotMatch(box.textContent, /private error A/);
  replies.b.resolve({status:"done"});
  await t.waitFor(() => assert.equal(input().value, ""));
  await go("/project/a/chat/chat");
  assert.equal(input().value, "first");
  assert.ok(find("aria-label","发送研究指令"));
});

test("the file dock reopens the last confirmed folder with fresh items, recovery and project isolation", async t => {
  const {render,go,find,box}=await liveWorkbench(t);
  const projects=["a","b"].map(id=>({id,chats:[{id:"chat"}]}));
  const reads=[],slow=Promise.withResolvers();
  let file="first.txt";
  render(async (op,{project,chat,path})=>{
    if(op==="projects")return projects;
    if(op==="open")return projects.find(p=>p.id===project);
    if(op==="conversation")return {project,id:chat,messages:[]};
    if(op!=="members")return {items:[]};
    reads.push([project,path]);
    if(path==="data/sub")return slow.promise;
    if(path&&!file)throw Error("目录已移除");
    const dir={name:"sub",path:"data/sub",directory:true};
    return {folder:{path,directory:true},items:path?[{name:file,path:path+"/"+file},dir]:[{name:"data",path:"data",directory:true}]};
  });
  await t.waitFor(()=>assert.ok(find("data-session-popover-host","chat")));
  const button=(label,scope=box)=>scope.all().find(el=>el.tagName==="BUTTON"&&el.textContent===label);
  const click=async (label,scope)=>{button(label,scope).fire("click");await tick();};
  const dock=label=>click(label,find("aria-label","右栏检视页签"));
  await dock("文件");
  await click("data");
  assert.ok(button("first.txt"));
  await click("sub");
  await dock("脉络");
  slow.resolve({folder:{path:"data/sub"},items:[]});
  file="fresh.txt";
  await dock("文件");
  assert.deepEqual(reads.at(-1),["a","data"]);
  assert.ok(button(file)&&!button("first.txt"));
  await dock("脉络");
  file="";
  await dock("文件");
  assert.ok(!button("初始化目录"));
  await click("重试");
  await click("返回根目录");
  assert.ok(button("data"));
  file="again.txt";
  await click("data");
  await dock("脉络");
  await go("/project/b/chat/chat");
  await dock("文件");
  assert.deepEqual(reads.at(-1),["b",""]);
  assert.ok(!button(file));
});

test("file inspector reports actual initialization results including recovery paths", async t => {
  const [{ProjectFilesInspector}] = await loadShell("components/files-workstation.js");
  const {root, box} = mount(t);
  const reports = [
    {ok:true, created:["new.md"], updated:["a","b"], unchanged:["x","y","z"], recoveryPaths:["recover.md"]},
    {ok:true, created:["old","legacy"]},
    {ok:false, error:"fixture unavailable"},
  ];
  root.render(h(ProjectFilesInspector, {project:{id:"p"}, request: async op =>
    op === "members" ? {items:[]} : reports.shift()}));
  const controls = () => box.all().filter(el => el.tagName === "BUTTON" && el.textContent === "初始化目录");
  assert.equal(controls().length,0);
  await tick();
  const apply = async pattern => {
    assert.equal(controls().length,1);
    controls()[0].fire("click");
    await t.waitFor(() => assert.match(box.textContent, pattern));
  };
  await apply(/新建 1.*更新 2.*未改动 3.*recover\.md/);
  await apply(/已核对 2/);
  await apply(/fixture unavailable/);
  assert.doesNotMatch(box.textContent, /已核对|新建 1/);
});

async function exercisePendingChat(t, from) {
  const {render, find, input, go, path} = await liveWorkbench(t);
  const project = {id:"p", title:"study", chats:[{id:"c", title:"first"}]};
  const chat = Promise.withResolvers();
  let opens = 0;
  const reopen = Promise.withResolvers();
  const request = async action => {
    if (action === "projects") return [project];
    if (action === "open") return ++opens === 1 ? project : reopen.promise;
    if (action === "conversation") return chat.promise;
    if (action === "models") return {version:"v", items:[]};
    return {};
  };
  render(request);
  await t.waitFor(() => assert.ok(find("data-session-popover-host","c")));
  input().value = "unsent";
  input().fire("input");
  await tick();
  if (from !== "/") await go(from);
  find("data-tour-trigger","true").fire("click");
  await tick();
  const action = find("data-tour-action","true");
  assert.equal(action.textContent, "返回草稿");
  action.fire("click");
  await tick();
  assert.equal(input().value, "unsent");
  if (from === "/") assert.equal(opens, 1);
  else assert.equal(path(), "/project/p/chat/c");
  reopen.resolve(project);
  chat.resolve({project:"p",id:"c", messages:[]});
  await tick();
  assert.equal(input().value, "unsent");
}

test("returning to the visible draft keeps the pending chat read", t => exercisePendingChat(t, "/"));
test("returning from a workspace before chat load preserves the editor identity", t => exercisePendingChat(t, "/lab"));

test("guide keyboard navigation respects IME, boundaries, focus and dismissal", async t => {
  const previous = globalThis.window;
  const previousDocument = globalThis.document;
  const keyboard = globalThis.window = new EventTarget();
  t.after(() => {
    if (previous === undefined) delete globalThis.window;
    else globalThis.window = previous;
    if (previousDocument === undefined) delete globalThis.document;
    else globalThis.document = previousDocument;
  });
  const {root, find} = mount(t);
  const actions = [];
  const show = (stepIndex, open = true) => root.render(h(TutorialGuideModal, {
    open, stepIndex, onStepChange:i => actions.push(i), onClose:() => actions.push("closed"),
  }));
  const press = (key, extra) => keyboard.dispatchEvent(Object.assign(new Event("keydown", {cancelable:true}), {key, ...extra}));
  show(0);
  const modal = find("data-tutorial-modal", "true");
  const focus = name => ({focus:() => actions.push(name)});
  globalThis.document = modal.ownerDocument;
  modal.ownerDocument.activeElement = focus("trigger");
  const buttons = [focus("first"), focus("last")];
  modal.querySelectorAll = () => buttons;
  modal.querySelector = () => focus("current");
  modal.contains = el => buttons.includes(el);
  await tick();
  assert.deepEqual(actions, ["current"]);
  modal.fire("click", {target:modal.firstChild, currentTarget:modal});
  press("ArrowLeft");
  press("ArrowRight", {isComposing:true});
  press("ArrowRight");
  modal.ownerDocument.activeElement = buttons[1];
  press("Tab");
  modal.ownerDocument.activeElement = buttons[0];
  press("Tab", {shiftKey:true});
  show(1);
  await tick();
  press("ArrowLeft");
  press("Escape");
  show(1, false);
  await tick();
  press("Escape");
  assert.deepEqual(actions, ["current",1,"current","first","last",0,"current","closed","trigger"]);
});

test("guide closes only on the backdrop, even when shown without navigation callbacks", t => {
  const {root, find} = mount(t);
  let closed = 0;
  const backdrop = onClose => {
    root.render(h(TutorialGuideModal, {open:true,onClose}));
    const modal = find("data-tutorial-modal","true");
    modal.fire("click", {currentTarget:modal});
  };
  backdrop(() => closed++);
  assert.equal(closed,1);
  backdrop();
});

test("search uses a single input header, keyboard scopes and one compact option per result", async t => {
  const {root, box} = mount(t);
  const workdir = "D:\\Research\\2026\\Dept\\Collaborations\\Materials\\Interfaces";
  const request = async () => ({projects:[{id:"p", title:"薄膜", workdir}],tasks:[{project:"p",id:"1",title:"已置顶",pinned:true}]});
  root.render(h(CommandPaletteModal,{open:true,request}));
  await t.waitFor(() => assert.match(box.textContent, /已置顶/));
  const all = () => box.all();
  assert.equal(all().find(el => el.attrs.title === workdir).textContent, "…\\Materials\\Interfaces");
  const input = all().find(el => el.attrs.role === "combobox");
  assert.ok(all().find(el => el.tagName === "HEADER").all().includes(input));
  const tabs = () => all().filter(el => el.attrs.role === "tab");
  assert.equal(tabs().length, 5);
  tabs()[0].fire("keydown",{key:"ArrowRight"});
  await tick();
  assert.equal(tabs()[1].attrs["aria-selected"],"true");
  assert.equal(all().filter(el => el.attrs.role === "option").length,1);
  tabs()[1].fire("keydown",{key:"End"});
  await tick();
  assert.equal(tabs().at(-1).attrs["aria-selected"],"true");
  assert.match(box.textContent,/新手指南/);
  assert.doesNotMatch(box.textContent,/已置顶/);
});

test("palette exposes all workspaces and ignores outdated results and IME confirmation", async t => {
  const {root, find, box} = mount(t);
  const targets = [];
  const request = async (_, {query}) => {
    if (query) throw Error("fixture unavailable");
    return {projects:[{id:"p", title:"旧查询"}],tasks:[{id:"c", project:"p", pinned:true, title:"已置顶"}]};
  };
  root.render(h(CommandPaletteModal, {open:true, request, onSelectProjectChat:(pid,cid) => targets.push([pid,cid]),
    onSelectSurface:p => targets.push(p), onRunQuickAction:op => targets.push(op)}));
  await t.waitFor(() => assert.match(box.textContent, /已置顶/));
  const input = box.all().find(el => el.tagName === "INPUT");
  for (const [, label] of [...PRIMARY_WORKSPACES, ...CONTROL_SURFACES]) assert.ok(box.textContent.includes(label), label);
  const enter = extra => input.fire("keydown", {key:"Enter", ...extra});
  enter({isComposing:true});
  assert.deepEqual(targets, []);
  input.value = "新手";
  input.fire("input");
  await tick();
  assert.doesNotMatch(box.textContent, /旧查询|已置顶/);
  enter();
  assert.deepEqual(targets, ["tour"]);
  await t.waitFor(() => assert.match(box.textContent, /fixture unavailable/));
  assert.doesNotMatch(box.textContent, /旧查询/);
  input.value = "模型";
  input.fire("input");
  await tick();
  enter();
  assert.equal(targets.at(-1), "/settings/models");
  input.value = "终端";
  input.fire("input");
  await tick();
  enter();
  assert.equal(targets.at(-1), "terminal");
});

test("the conversations filter includes pinned results, keeps total count and resets on reopen", async t => {
  const {root, box} = mount(t);
  const targets = [];
  const request = async () => ({projects:[], tasks:[
    {project:"a",id:"same",title:"主项目",pinned:true},
    {project:"b",id:"same",title:"对照组"},
  ]});
  const show = open => root.render(h(CommandPaletteModal, {open,request,
    onSelectProjectChat:(project, chat) => targets.push([project,chat])}));
  show(true);
  await t.waitFor(() => assert.match(box.textContent, /对照组/));
  const tab = label => box.all().find(el => el.attrs.role === "tab" && el.textContent.startsWith(label));
  const total = tab("全部").textContent;
  tab("对话").fire("click");
  await tick();
  assert.equal(tab("全部").textContent, total);
  assert.match(box.textContent, /主项目/);
  assert.match(box.textContent, /对照组/);
  const input = box.all().find(el => el.tagName === "INPUT");
  input.fire("keydown", {key:"ArrowDown"});
  await tick();
  input.fire("keydown", {key:"Enter"});
  assert.deepEqual(targets, [["b","same"]]);
  show(false);
  show(true);
  await tick();
  assert.equal(tab("全部").attrs["aria-selected"], "true");
});

test("users can retry a failed search and navigate after the library recovers", async t => {
  const {root, box} = mount(t);
  let attempts = 0;
  const request = async () => {
    if (!attempts++) throw Error("服务暂不可用");
    return {projects:[{id:"a",title:"已恢复"}],tasks:[]};
  };
  root.render(h(CommandPaletteModal,{open:true,request}));
  await t.waitFor(() => assert.match(box.textContent, /服务暂不可用/));
  box.all().find(el => el.tagName === "BUTTON" && el.textContent === "重试").fire("click");
  await t.waitFor(() => assert.match(box.textContent, /已恢复/));
  assert.doesNotMatch(box.textContent, /服务暂不可用/);
  assert.equal(attempts,2);
});
