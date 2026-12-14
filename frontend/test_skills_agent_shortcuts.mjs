import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{SkillDirectory},{AgentsCollaborationWorkspace:Agents}] =
  await loadShell("workspaces/skills-workspace.js","workspaces/agents-workspace.js");
const project={id:"p"};
async function type(el,value) { el.value=value;el.fire("input");await tick(); }
async function click(el){ assert.ok(el,"control must be available"); el.fire("click"); await tick(); }
const button=(box,name)=>box.all().find(n=>n.tagName==="BUTTON" && n.textContent===name);

function skillPage(t,overrides={}) {
  const dom=mount(t), events=[];
  const catalog={status:"complete",label:2,items:[{slug:"power",name:"统计功效"},{slug:"plot",name:"统计图"}]};
  dom.root.render(h(SkillDirectory,{project,catalog,onInsertSkill:s=>events.push(s),
    onManageImports:()=>events.push("imports"),request:async name=>events.push(name),...overrides}));
  return {...dom,events};
}
test("the skills page links to one import manager and the summary is the only details toggle",async t=>{
  const {box,find,events}=skillPage(t);
  assert.equal(find("data-skill-imports","true"),undefined);
  assert.ok(!button(box,"详情"));
  await click(find("aria-label","查看技能 统计功效"));
  assert.ok(find("data-skill-readable","power"));
  await click(button(box,"导入与管理"));
  assert.deepEqual(events,["imports"]);
});
test("Enter cites a single filtered skill without committing IME or ambiguous searches",async t=>{
  const {find,events}=skillPage(t);
  const search=find("aria-label","搜索方法学技能");
  await type(search,"统计");
  search.fire("keydown",{key:"Enter"});
  await type(search,"功效");
  search.fire("keydown",{key:"Enter",isComposing:true});
  search.fire("keydown",{key:"Enter",repeat:true});
  assert.deepEqual(events,[]);
  search.fire("keydown",{key:"Enter"});
  assert.deepEqual(events,["@skill:power "]);
});
test("read-only skill search cannot insert or show dead installation controls",async t=>{
  const {find,events}=skillPage(t,{writable:false});
  assert.ok(!find("aria-label","Git 技能仓库提交 URL"));
  const search=find("aria-label","搜索方法学技能");
  await type(search,"功效");
  search.fire("keydown",{key:"Enter"});
  assert.deepEqual(events,[]);
});
test("a catalog refresh cannot cite a stale skill from the previous list",async t=>{
  const {find,events}=skillPage(t,{catalog:{status:"loading",items:[{slug:"plot",name:"绘图"}]}});
  const search=find("aria-label","搜索方法学技能");
  await type(search,"绘图");
  search.fire("keydown",{key:"Enter"});
  assert.deepEqual(events,[]);
});

function experts(t,request) {
  const dom=mount(t),delegationDrafts=new Map(),actions=[];
  const profile={filename:"stats",name:"统计",version:"v1"};
  const render=async(id="a",items=[profile])=>{
    dom.root.render(h(Agents,{key:id,project,session:{id},railSnap:{agents:{customAgents:{items}}},
      delegationDrafts,onManageRules:()=>actions.push("rules"),request}));
    await tick();
  };
  return {...dom,render,delegationDrafts,actions,input:()=>dom.find("aria-label","委派子任务目标说明"),
    submit:()=>dom.find("data-direct-delegate-form","true").fire("submit")};
}
test("choosing from the directory updates the existing delegation form without overwriting the draft",async t=>{
  const calls=[],v=experts(t,async(op,args)=>{calls.push([op,args]);return {};});
  const users=[{filename:"one",version:"a",name:"统计"},{filename:"two",version:"b",name:"审稿"}];
  await v.render("a",users);
  await type(v.input(),"检查结论");
  await click(v.find("aria-label","选择专家 审稿"));
  assert.equal(v.input().value,"检查结论");
  assert.equal(v.find("aria-label","选择委派专家角色").attrs["data-value"],"two");
  assert.ok(!calls.some(([op])=>op==="delegate"));
});

test("expert removal is cancellable, guarded against rapid clicks and checks the receipt",async t=>{
  const calls=[],pending=Promise.withResolvers();
  const v=experts(t,async(op,args)=>{
    if(op==="delete-subagent"){calls.push(args);return pending.promise;}
    return {lanes:[]};
  });
  await v.render();
  const remove=()=>v.find("aria-label","删除专职智能体 统计");
  await click(remove());
  assert.equal(calls.length,0);
  await click(button(v.box,"取消移除"));
  assert.equal(calls.length,0);
  await click(remove());
  const confirm=button(v.box,"确认移除");
  confirm.fire("click");confirm.fire("click");await tick();
  assert.deepEqual(calls,[{project:"p",filename:"stats",version:"v1"}]);
  pending.resolve({removed:false});await tick();
  assert.match(v.box.textContent,/未确认移除/);
});
test("an updated profile invalidates an earlier removal confirmation without blocking other edits",async t=>{
  const v=experts(t,async()=>({lanes:[]}));
  await v.render();
  await click(v.find("aria-label","删除专职智能体 统计"));
  await v.render("a",[{filename:"stats",name:"统计",version:"v2"}]);
  assert.ok(!button(v.box,"确认移除"));
  assert.ok(!v.find("aria-label","编辑专职智能体 统计").disabled);
});
test("pending expert edits cannot be discarded or treated as saved without a valid acknowledgement",async t=>{
  const calls=[],pending=Promise.withResolvers();
  const v=experts(t,async(op,args)=>{
    if(op==="save-subagent"){calls.push(args);return pending.promise;}
    return {lanes:[]};
  });
  await v.render();
  await click(v.find("aria-label","编辑专职智能体 统计"));
  const input=()=>v.find("aria-label","专职智能体职责简述");
  await type(input(),"核查样本");
  const form=v.box.all().find(n=>n.tagName==="FORM" && n!==v.find("data-direct-delegate-form","true"));
  form.fire("submit");form.fire("submit");await tick();
  assert.equal(calls.length,1);
  assert.ok(input().disabled);
  pending.resolve({filename:"wrong",version:"v2"});await tick();
  assert.equal(input().value,"核查样本");
  assert.match(v.box.textContent,/未确认保存/);
});
test("rules opens the shared settings and preserves delegation only within the same conversation",async t=>{
  const v=experts(t,async()=>{throw Error("unexpected delegation");});
  await v.render();
  await type(v.input(),"核对基线");
  assert.ok(!v.find("aria-label","智能体工作区视图"));
  await click(button(v.box,"管理规则"));
  assert.deepEqual(v.actions,["rules"]);
  await v.render("b");
  assert.equal(v.input().value,"");
  await v.render("a",[{filename:"stats",name:"统计",version:"v2"}]);
  assert.equal(v.input().value,"核对基线");
  assert.match(v.box.textContent,/重新选择专家/);
});
test("delegation is single-flight and keeps the same intent when retrying after navigation",async t=>{
  const calls=[], pending=Promise.withResolvers();
  const v=experts(t,async (op,args)=>{
    if(op!=="delegate")return {};
    calls.push(args);
    return calls.length===1 ? pending.promise : {project:"p",id:"child"};
  });
  await v.render();await type(v.input(),"核对数据");
  v.submit();v.submit();await tick();
  assert.equal(calls.length,1);
  pending.reject(Error("重试"));await tick();
  await v.render("b");await v.render("a");
  assert.equal(v.input().value,"核对数据");
  v.submit();await tick();
  assert.equal(calls.length,2);
  assert.equal(calls[0].intent,calls[1].intent);
  assert.equal(v.delegationDrafts.size,0);
  assert.equal(v.input().value,"");
});
test("a late delegation receipt cannot discard the revised objective after a round trip",async t=>{
  const delayed=Promise.withResolvers();
  const v=experts(t,()=>delayed.promise);
  await v.render();await type(v.input(),"提交前的目标");v.submit();
  await v.render("b");await v.render("a");await type(v.input(),"改过的目标");
  delayed.resolve({project:"p",id:"child"});await tick();
  await v.render("b");await v.render("a");
  assert.equal(v.input().value,"改过的目标");
  await type(v.input(),"");
  assert.equal(v.delegationDrafts.size,0);
});
