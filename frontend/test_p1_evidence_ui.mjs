import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {registerHooks} from "node:module";
import {fileURLToPath} from "node:url";
import test from "node:test";

const root=fileURLToPath(new URL("../",import.meta.url));
const moduleUrl=code=>"data:text/javascript,"+encodeURIComponent(code);
const hooks=registerHooks({resolve(name,context,next){
  if(name.endsWith("sciauto-jsx-runtime.js"))return {shortCircuit:true,url:moduleUrl("export const n=()=>globalThis.uiHooks;export const ErrorBoundary='Boundary'")};
  if(name.endsWith("sciauto-button-primitive.js"))return {shortCircuit:true,url:moduleUrl("export const t='button'")};
  if(name.endsWith("sciauto-context-rail-ext.js"))return {shortCircuit:true,url:new URL("ui/context-rail-ext.js",import.meta.url).href};
  if(name.endsWith("sciauto-icons.js"))return {shortCircuit:true,url:new URL("ui/icons.js",import.meta.url).href};
  if(name.endsWith("sciauto-subagents.js"))return {shortCircuit:true,url:moduleUrl("export {}")};
  if(name.endsWith("/components/tabs.js"))return {shortCircuit:true,url:moduleUrl("export const AccessibleTabs='Tabs', WorkspaceHeader='Header'")};
  return next(name,context);
}});
let state=[],cursor=0,effects=[];
globalThis.uiHooks={
  createElement:(type,props,...children)=>({type,props:props||{},children:children.flat(Infinity)}),
  useState(initial){const k=cursor++;if(!(k in state))state[k]=typeof initial==="function"?initial():initial;
    return [state[k],v=>{state[k]=typeof v==="function"?v(state[k]):v}];},
  useRef(initial){const k=cursor++;return state[k]??=( {current:initial} );},
  useEffect(fn,deps){const k=cursor++;if(!state[k]||deps.some((d,i)=>d!==state[k][i])){state[k]=deps;effects.push(fn);}},
  useLayoutEffect(fn,deps){this.useEffect(fn,deps);},
  useMemo(fn){return fn();}, useCallback(fn){return fn;}
};
const {AcademicClosuresCard}=await import("./ui/context-rail-ext.js");
const {CapabilitiesAndSettingsWorkspace}=await import("./open_shell/workspaces/settings-workspace.js");
const skillModule = await import("./open_shell/workspaces/skills-workspace.js");
hooks.deregister();
function render(component,props){
  cursor=0;
  const tree=component(props);
  for(const node of nodes(tree)){
    if (skillModule.SkillDirectory && node.type===skillModule.SkillDirectory) node.children=[node.type(node.props)];
  }
  for(const effect of effects.splice(0))effect();
  return tree;
}
function nodes(item){return item&&typeof item==="object"?[item,...item.children.flatMap(nodes)]:[];}
function body(item){return typeof item==="string"?item:(item?.children||[]).map(body).join(" ");}
const tick=()=>new Promise(r=>setImmediate(r));

test("the methods directory waits for explicit expansion before scanning external tools",()=>{
  state=[];
  const props={project:{id:"test"}, catalog:{items:[],status:"complete",label:0}};
  const tree=render(skillModule.SkillDirectory,props);
  assert.equal(nodes(tree).some(n=>n.props.initialZone==="discover"),false);
  const details=nodes(tree).find(n=>n.props["data-skill-imports"]);
  details.props.onToggle({currentTarget:{open:true}});
  assert.ok(nodes(render(skillModule.SkillDirectory,props)).some(n=>n.props.initialZone==="discover"));
});

test("settings aliases resolve to real panels without starting hidden diagnostics",async()=>{
  for(const [initialSection,activeId] of [["rules","instructions"],["providers","models"],["unknown","skills"]]){
    state=[]; const calls=[];
    const props={initialSection,project:{id:"alpha"},session:{id:"chat"},request:async(op,payload)=>{
      calls.push(payload?.args?.action||payload?.op||op);return {items:[]};
    }};
    render(CapabilitiesAndSettingsWorkspace,props);await tick();
    const tabs=nodes(render(CapabilitiesAndSettingsWorkspace,props)).find(n=>n.type==="Tabs");
    assert.equal(tabs.props.activeId,activeId);
    assert.deepEqual(calls.filter(op=>["context-timeline","runtime-catalogue","tool-events","r16-doctor"].includes(op)),[]);
    tabs.props.onSelect("environment");
    render(CapabilitiesAndSettingsWorkspace,props);await tick();
    assert.equal(calls.filter(x=>x==="r16-doctor").length,1);
    assert.ok(!calls.includes("tool-events"));
    tabs.props.onSelect("runtime");
    render(CapabilitiesAndSettingsWorkspace,props);await tick();
    assert.ok(calls.includes("tool-events"));
    assert.equal(calls.filter(x=>x==="r16-doctor").length,1);
  }
});

test("neither skills entry keeps another project's details or permits a read-only removal",async()=>{
  for (const component of [skillModule.SkillsDirectoryWorkspace, CapabilitiesAndSettingsWorkspace]){
    state=[];
    const props={writable:false,project:{id:"alpha"},request:async(name,payload)=>{
      if(name==="lab-catalog")return {items:[{slug:"local",body:"alpha-only",installReceipt:{commit:"v1"}}]};
      return {items:[]};
    }};
    const draw=()=>render(component,props);
    draw(); await tick(); let tree=draw();
    nodes(tree).find(n=>n.type==="button"&&body(n).trim()==="详情").props.onClick();
    tree=draw(); assert.ok(body(tree).includes("alpha-only"));
    const remove=nodes(tree).find(n=>n.type==="button"&&body(n).includes("未修改"));
    assert.equal(remove.props.disabled,true);
    props.project={id:"beta"};
    assert.ok(!body(draw()).includes("alpha-only"));
    await tick(); // Let this fixture's pending catalog settle before replacing the mock hook state.
  }
});

test("T12 settings preserve the loaded project policy and discard another project's draft",async()=>{
  state=[];const saved=[];
  const request=async(name,packet)=>{if(packet.args?.action==="set-watermarks")saved.push(packet);return {items:[]};};
  const props={initialSection:"runtime",writable:true,request};
  const show=(id,policy)=>nodes(render(CapabilitiesAndSettingsWorkspace,{...props,project:{id},watermarks:policy}));
  const policy={softWatermarkPct:60,hardWatermarkPct:80,autoHandoff:false,version:"v1"};
  const find=(rows,type)=>rows.find(n=>n.props.type===type);
  let rows=show("a",{autoHandoff:null});
  assert.equal(find(rows,"submit").props.disabled,true);
  await rows.find(n=>n.type==="form").props.onSubmit({preventDefault(){}});
  assert.equal(saved.length,0);
  rows=show("a",policy);assert.equal(find(rows,"checkbox").props.checked,false);
  find(rows,"number").props.onChange({target:{value:61}});
  rows=show("a",policy);
  await rows.find(n=>n.type==="form").props.onSubmit({preventDefault(){}});
  assert.deepEqual(saved[0].args,{action:"set-watermarks",softWatermarkPct:61,hardWatermarkPct:80,autoHandoff:false,version:"v1"});
  rows=show("b",{...policy,softWatermarkPct:55});
  assert.equal(find(rows,"number").props.value,55);
});

test("handoff feedback reflects manual mode, rejected thresholds and changing project",async()=>{
  state=[];
  const props={initialSection:"runtime",writable:true,project:{id:"a"},
    watermarks:{softWatermarkPct:60,hardWatermarkPct:61,autoHandoff:false,version:"1"},
    request:async()=>props.watermarks};
  const show=()=>render(CapabilitiesAndSettingsWorkspace,props);
  await nodes(show()).find(n=>n.type==="form").props.onSubmit({preventDefault(){}});
  assert.match(body(show()),/61%.*手动/);
  props.project={id:"b"};
  assert.doesNotMatch(body(show()),/已保存/);
  props.watermarks = {...props.watermarks, watermarkBounds:{minSoft:55,maxSoft:80,maxHard:91}};
  const rows=nodes(show());
  const [soft,hard]=rows.filter(n=>n.props.type==="number");
  assert.deepEqual([soft.props.min,soft.props.max,hard.props.min,hard.props.max],[55,80,61,91]);
  rows.find(n=>n.props.type==="number").props.onChange({target:{value:61}});
  assert.equal(nodes(show()).find(n=>n.props.type==="submit").props.disabled,true);
});

test("T22 public submission controls send the task graph and render the RPC milestones",async()=>{
  state=[];const project={id:"p"};let received;
  const props={project,session:{id:"c"},writable:true,request:async(_name,packet)=>{
    const script="import sys,json,tempfile;from pathlib import Path;sys.path[:0]=['frontend','.'];from local_backend import Library\nwith tempfile.TemporaryDirectory() as d:\n lib=Library(Path(d),[]);pid=lib.create('ui')['id']; print(json.dumps(lib.lab_resources(pid,'r16-academic',json.load(sys.stdin)),ensure_ascii=True))";
    const proc=spawnSync(process.env.SCIAUTO_PYTHON||"python",["-B","-c",script],{cwd:root,input:JSON.stringify(packet.args),encoding:"utf8"});
    assert.equal(proc.status,0,proc.stderr);received=JSON.parse(proc.stdout);return received;
  }};
  const draw=()=>render(AcademicClosuresCard,props);
  nodes(draw()).find(n=>n.props.onClick&&body(n)==="截稿倒排").props.onClick();
  let view=draw();
  nodes(view).find(n=>n.props["aria-label"]==="学术闭环主输入 submission-plan").props.onChange({target:{value:"2027-03-15"}});
  const calendar={timezone_name:"UTC",as_of:"2027-01-01T00:00:00Z",capacity:{author:4},
    tasks:[{id:"fit",hours:16,resource:"author"},{id:"audit",hours:4,resource:"author",depends_on:["fit"]}],
    alternatives:[{tier:"match",venue:"Fixture meeting",date:"2027-03-22"}]};
  nodes(view).find(n=>n.props.placeholder?.includes('"timezone_name"')).props.onChange({target:{value:JSON.stringify(calendar)}});
  view=draw();await nodes(view).find(n=>n.props.onClick&&body(n)==="立即执行").props.onClick();
  const shown=body(draw());assert.deepEqual(received.criticalPath.criticalPath,["fit","audit"]);
  assert.ok(shown.includes("fit → audit"));assert.ok(shown.includes("假设窗口"));
  for(const m of received.milestones)assert.ok(shown.includes(m.targetDate));
});

test("T23 public skills retain the last complete list through failure and distinguish true empty",async()=>{
  state=[];let outcome="complete",source=[{slug:"one",name:"One",description:"one"}];
  const project={id:"p"},session={id:"c"},props={project,session,request:async(name,packet)=>{
    if(name==="lab-catalog")return {items:[]};
    if(packet?.args?.action==="builtin-skills"){
      if(outcome==="failed")throw Error("offline");
      return {items:source};
    }
    return {items:[]};
  }};
  const draw=()=>render(CapabilitiesAndSettingsWorkspace,props);
  draw();await tick();let view=draw();
  const label=t=>nodes(t).find(n=>n.type==="Tabs").props.items[0][1];
  assert.ok(label(view).includes("(1)"));
  outcome="failed";props.session={id:"d"};draw();await tick();view=draw();
  assert.ok(label(view).includes("加载失败"));assert.ok(body(view).includes("one")||body(view).includes("One"));
  source=[];outcome="complete";props.session={id:"e"};draw();await tick();view=draw();
  assert.ok(label(view).includes("(0)"));assert.ok(!label(view).includes("12"));
});
