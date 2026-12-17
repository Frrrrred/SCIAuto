import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
import { InstructionEditor } from "./ui/instruction-editor.mjs";

const [{ OpenContextFourCardRail: Rail }, { ThreeLayerInstructionsPanel: Settings }] =
  await loadShell("../ui/live-execution-hud.js", "workspaces/settings-suite.js");
const initial = { content: "first", version: "base", canWrite: true, path: ".sciauto/AGENTS.md" };

async function view(t, request, Component=Rail, windowDrafts) {
  const { root, box, find } = mount(t);
  const render = (id,rpc=request,extra={})=>root.render(h(Component, { project: {id}, session:{id:"c"}, request:rpc, windowDrafts, ...extra }));
  const button = label=>box.all().find(n=>n.tagName==="BUTTON" && n.textContent===label);
  const click = async label=>{ assert.ok(button(label),label); button(label).fire("click"); await tick(); };
  const editor = ()=>find("aria-label", "编辑工程级规则指令");
  const input = async value=>{ editor().fire("input", {target:{value}}); await tick(); };
  render("p");
  await tick();
  return {render, box, find, button, click, editor, input};
}

test("the rule rail shows the primary file and retains merged provenance in its tooltip",async t=>{
  const v=await view(t,async()=>initial);
  const hit={scope:"工程根契约",path:"AGENTS.md",sha256:"abcdef123456",duplicates:[{path:"SCIAuto.md"}]};
  v.render("p",undefined,{railSnap:{persona:{hits:[hit]}}});
  await tick();
  assert.equal(v.find("title","AGENTS.md · 合并同文 SCIAuto.md · abcdef1234").textContent,"AGENTS.md");
  v.render("p",undefined,{railSnap:{persona:{layers:[{scope:"chat",active:false}]}}});
  await tick();
  assert.match(v.box.textContent,/chat \(未启用\)/);
});

test("a second window cannot give an old HUD draft the new base version", async t=>{
  const calls=[];
  let stored=initial;
  const v=await view(t,async(op,args)=>{
    calls.push([op,args]);
    if(op==="project-instructions") return stored;
    if(args.version!==stored.version) throw Error("版本冲突");
    return {...args,version:"saved"};
  });
  await v.click("修订指令");
  await v.input("mine");
  stored={...initial, content:"other", version:"newer"};
  await v.click("保存规则");
  assert.deepEqual(calls,[
    ["project-instructions",{project:"p"}],
    ["save-project-instructions",{project:"p",version:"base",content:"mine"}],
  ]);
  assert.equal(v.editor().value,"mine");
  assert.match(v.box.textContent,/版本冲突/);
  assert.match(v.box.textContent,/\.sciauto\/AGENTS.md/);
  await v.click("收起");
  await v.click("修订指令");
  assert.equal(v.editor().value,"mine");
});

test("failed and malformed reads cannot open a blank writable HUD editor",async t=>{
  const results=[new Error("读取失败"),{}, {...initial,canWrite:false}];
  const v=await view(t,async(op)=>{
    assert.equal(op,"project-instructions");
    const value=results.shift();
    if(value instanceof Error) throw value;
    return value;
  });
  for(let i=0;i<3;i++){
    await v.click("修订指令");
    assert.ok(v.find("role","alert"));
    assert.ok(!v.editor() || v.editor().disabled);
    assert.ok(!v.button("保存规则") || v.button("保存规则").disabled);
  }
});

test("a stale load cannot open another project's editor and a bad receipt preserves the draft", async t=>{
  let release;
  const v=await view(t,async(op,args)=>{
    if(args.project==="p") return new Promise(resolve=>{release=resolve;});
    if(op==="project-instructions") return initial;
    return {...initial,content:"unrelated"};
  });
  await v.click("修订指令");
  v.render("q");
  release(initial);
  await tick();
  assert.ok(!v.editor());
  await v.click("修订指令");
  await v.input("second");
  await v.click("保存规则");
  assert.equal(v.editor().value,"second");
  assert.ok(v.find("role","alert"));
});

test("settings distinguishes the write target, rule paths, merged sources and previous send", async t=>{
  const v=await view(t,async op=>op==="lab-resources"
    ? {hits:[{path:"AGENTS.md",scope:"工程根契约",sha256:"1234567890abc",duplicates:[{path:"SCIAuto.md"}]}],
       sentHits:[{path:"prior/AGENTS.md",sha256:"deadbee0"}]}
    : initial,Settings);
  assert.match(v.box.textContent,/\.sciauto\/AGENTS.md/);
  v.box.all().find(n=>n.tagName==="FORM").fire("submit");
  await tick();
  assert.match(v.box.textContent,/SCIAuto.md/);
  assert.match(v.box.textContent,/12345678/);
  assert.match(v.box.textContent,/prior\/AGENTS.md/);
});

test("a recovered draft still belongs to its opening version after another project and a failed reread", async t=>{
  let current=initial, failed=false;
  const attempts=[], cache=new Map();
  const v=await view(t,async(op,args)=>{
    if (op==="save-project-instructions") {attempts.push(args);throw Error("conflict");}
    if (failed) throw Error("offline");
    return args.project==="p" ? current : {...initial,content:"other project"};
  },Rail,cache);
  await v.click("修订指令");
  await v.input("mine");
  v.render("q"); await tick();
  await v.click("修订指令");
  assert.equal(v.editor().value,"other project");
  current={...initial,version:"new",content:"theirs"};
  v.render("p"); await tick();
  await v.click("修订指令");
  assert.equal(v.editor().value,"mine");
  assert.match(v.box.textContent,/磁盘版本已改变/);
  await v.click("保存规则");
  assert.equal(attempts[0].version,"base");
  failed=true;
  await v.click("放弃草稿并重读");
  assert.equal(v.editor().value,"mine");
  assert.ok(v.button("保存规则").disabled);
  failed=false;
  await v.click("放弃草稿并重读");
  assert.equal(v.editor().value,"theirs");
  assert.equal([...cache.values()].filter(Boolean).length,0);
});

test("an RPC replacement with a failed initial read cannot inherit the old settings state",async t=>{
  const v=await view(t,async()=>initial,Settings);
  v.render("p",async()=>{throw Error("offline");});
  await tick();
  assert.ok(!v.find("aria-label","三层科研指令编辑框"));
  assert.ok(v.button("保存").disabled);
});

test("legacy editor rejects an invalid snapshot and keeps edits after an unverified write",async()=>{
  let read={};
  const editor=new InstructionEditor(async op=>op==="agent-file"?read:{...initial,content:"unexpected"});
  await editor.refresh();
  assert.equal(editor.state.data,null);
  assert.ok(editor.state.error);
  read=initial;
  await editor.refresh();
  editor.change("mine");
  await editor.flush();
  assert.equal(editor.state.text,"mine");
  assert.ok(editor.state.error);
  assert.ok(editor.dirty());
});

test("a reader cannot see or discard a writer's draft, restored only after a fresh authorized read", async t=>{
  const cache=new Map();
  const owner=async()=>initial;
  const v=await view(t,owner,Settings,cache);
  const field=()=>v.find("aria-label","三层科研指令编辑框");
  field().fire("input",{target:{value:"private draft"}}); await tick();
  for(const [request,extra] of [[owner,{writable:false}], [async()=>({...initial,canWrite:false}),{}]]){
    v.render("p",request,extra); await tick();
    assert.equal(field().value,"first");
    assert.ok(!v.button("放弃草稿并重读"));
    assert.ok(v.button("保存").disabled);
    v.render("p",owner); await tick();
    assert.equal(field().value,"private draft");
  }
});

test("settings submits a single selected path with a comma unchanged",async t=>{
  let paths;
  const v=await view(t,async(op,payload)=>{
    if (op==="lab-resources"){paths=payload.args.targetPaths;return {hits:[]};}
    return initial;
  },Settings);
  v.find("aria-label","测试规则命中文件路径").fire("input",{target:{value:"实验,1/a.csv"}});
  await tick();
  v.box.all().find(n=>n.tagName==="FORM").fire("submit"); await tick();
  assert.deepEqual(paths,["实验,1/a.csv"]);
});

test("late preview never exposes a previous grant's source list",async t=>{
  const pending=Promise.withResolvers();
  const request=async op=>op==="lab-resources" ? pending.promise : initial;
  const v=await view(t,request,Settings);
  const render=generation=>v.render("p",request,{session:{id:"c",toolEventStream:{generation}}});
  render(4); await tick();
  v.box.all().find(n=>n.tagName==="FORM").fire("submit"); await tick();
  render(5); await tick();
  pending.resolve({hits:[{path:"private/AGENTS.md"}]}); await tick();
  assert.doesNotMatch(v.box.textContent,/private\/AGENTS.md/);
});
