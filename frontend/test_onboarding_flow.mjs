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
  assert.equal(input().value, "second");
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
  chat.resolve({id:"c", messages:[]});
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
