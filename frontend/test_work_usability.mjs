import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ MissionAndAutomationsHub }, { SkillDirectory, SkillsDirectoryWorkspace }, { AgentsCollaborationWorkspace }] =
  await loadShell("../ui/mission-and-automations.js", "workspaces/skills-workspace.js", "workspaces/agents-workspace.js");

const project = { id:"p", role:"owner" };
const button = (scope, label) => scope.all().find(e => e.tagName === "BUTTON" && e.textContent === label);
const click = async e => { assert.ok(e, "expected an actionable button"); e.fire("click"); await tick(); };
const type = async (el, value) => { el.value = value; el.fire("input"); await tick(); };
async function dashboard(t, missions = []) {
  const dom = mount(t), edits = [];
  const request = async (_, {op, args}) => {
    if (op === "delete") { edits.push(args); return {ok:true, deleted:true, id:args.id}; }
    return {ok:true, missions, inbox:[], summary:{inboxCount:0,activeCount:missions.filter(m=>m.status==="running").length},
      items:[{id:"a", projectId:"p", title:"核对文献"}], templates:[]};
  };
  dom.root.render(h(MissionAndAutomationsHub, {project, request, subscribeEvents:()=>()=>{}}));
  await tick();
  return {...dom, edits};
}

test("dashboard counts navigate to their matching lists and preserve unsaved rule text", async t => {
  const {find, box} = await dashboard(t, [{id:"run",status:"running"},{id:"wait",status:"queued"}]);
  await type(find("aria-label","自动化规则标题"), "草稿");
  await click(button(box, "运行中1"));
  assert.equal(button(box,"运行中1").attrs["aria-selected"],"true");
  assert.ok(find("data-mission-card","run"));
  assert.ok(!find("data-mission-card","wait"));
  assert.ok(!find("data-automations-panel","true"));
  await click(button(box, "近期任务2"));
  assert.ok(find("data-mission-card","wait"));
  await click(button(box, "待办事项0"));
  assert.ok(find("data-attention-inbox","true"));
  assert.ok(!find("data-mission-card","run"));
  await click(button(box, "定时规则1"));
  assert.equal(find("aria-label","自动化规则标题").value,"草稿");
  await click(button(box, "定时规则1"));
  assert.ok(find("data-attention-inbox","true"));
  assert.ok(find("data-mission-card","run"));
});

test("empty running filter offers a direct way back to recent missions", async t => {
  const {find,box} = await dashboard(t, [{id:"wait",status:"queued"}]);
  await click(button(box,"运行中0"));
  assert.match(box.textContent,/已读取范围内暂无运行项/);
  await click(button(box,"查看近期任务"));
  assert.ok(find("data-mission-card","wait"));
});

test("the delete icon only asks for confirmation and cancel never deletes a rule", async t => {
  const {find,box,edits} = await dashboard(t);
  await click(find("aria-label","删除规则 核对文献"));
  assert.deepEqual(edits,[]);
  await click(button(box,"取消"));
  assert.ok(!button(box,"确认删除"));
  await click(find("aria-label","删除规则 核对文献"));
  await click(button(box,"确认删除"));
  assert.deepEqual(edits,[{id:"a"}]);
});

function directory(t) {
  const dom = mount(t), inserted = [], edits = [];
  const items = [
    {slug:"stats", name:"统计", _cat:"stats", body:"核验区间", installReceipt:{commit:"v1"}},
    {slug:"plot", name:"绘图", _cat:"figure"},
  ];
  dom.root.render(h(SkillDirectory,{project, catalog:{items, status:"complete", label:2, refresh(){}},
    onInsertSkill:s=>inserted.push(s), request:async (op,args)=>edits.push([op,args])}));
  return {...dom, inserted, edits};
}

test("skill information expands in the clicked card, and search never leaves an unrelated detail visible", async t => {
  const {find,box,inserted} = directory(t);
  await tick();
  const card = () => find("data-builtin-skill","stats");
  await click(button(card(),"统计"));
  assert.match(card().textContent,/核验区间/);
  assert.deepEqual(inserted,[]);
  await click(button(card(),"引用"));
  assert.deepEqual(inserted,["@skill:stats "]);
  await type(find("aria-label","搜索方法学技能"), "missing");
  assert.doesNotMatch(box.textContent,/核验区间/);
  assert.match(box.textContent,/没有匹配的技能/);
  await click(button(box,"清除筛选"));
  assert.ok(card());
  assert.doesNotMatch(box.textContent,/核验区间/);
  await click(button(find("data-builtin-skill","plot"),"详情"));
  assert.match(box.textContent,/暂无详细说明/);
});

test("packaged skills can be found by Chinese purpose or original ID, with source separate from readable details", async t => {
  const {root,box,find} = mount(t), inserted = [];
  const dir = new URL("../sciauto/builtin_skills/", import.meta.url);
  const items = readdirSync(dir).filter(slug=>slug.startsWith("sciauto-")).map(slug=>({
    slug, name:slug, description:"Original English", body:readFileSync(new URL(slug+"/SKILL.md",dir),"utf8"),
  }));
  assert.ok(items.length >= 12);
  root.render(h(SkillsDirectoryWorkspace,{project,onInsertSkill:s=>inserted.push(s),
    request:async op=>({items:op === "lab-resources" ? items : []})}));
  await tick();
  const card = slug => find("data-builtin-skill",slug);
  for (const {slug} of items) assert.match(card(slug).all().find(e=>e.tagName==="STRONG").textContent, /[一-龥]/);
  const search = () => find("aria-label","搜索方法学技能");
  const slug = "sciauto-idea-mve";
  await type(search(),"最小可行实验");
  assert.ok(card(slug));
  await type(search(),slug);
  await click(button(card(slug),"详情"));
  const source = card(slug).all().find(el=>el.tagName === "DETAILS");
  assert.ok(source.textContent.includes(items.find(sk=>sk.slug===slug).body));
  assert.ok(!source.attrs.open);
  const body = find("data-skill-readable",slug).textContent;
  assert.match(body,/When to Activate/);
  assert.doesNotMatch(body,/## When to Activate/);
  assert.doesNotMatch(body,/license: MIT/);
  await click(button(card(slug),"引用"));
  assert.deepEqual(inserted,["@skill:"+slug+" "]);
});

test("a project skill sharing an identifier keeps its own display name and purpose", async t => {
  const {root,find} = mount(t), slug = "sciauto-idea-mve";
  root.render(h(SkillsDirectoryWorkspace,{project,request:async op=>({
    items:op === "lab-resources" ? [{slug}] : [{slug,name:"课题助手",description:"试点记录"}],
  })}));
  await tick();
  assert.match(find("data-builtin-skill",slug).textContent,/课题助手试点记录/);
});

test("skill removal requires explicit confirmation and carries the installed revision", async t => {
  const {box, edits} = directory(t);
  await tick();
  await click(button(box,"移除未修改的安装文件"));
  assert.deepEqual(edits,[]);
  await click(button(box,"取消"));
  assert.ok(!button(box,"确认移除"));
  await click(button(box,"移除未修改的安装文件"));
  await click(button(box,"确认移除"));
  assert.deepEqual(edits,[["uninstall-project-skill",{project:"p",slug:"stats",version:"v1"}]]);
});

test("a refreshed profile list cannot silently redirect a draft to another expert", async t => {
  const {root,box,find} = mount(t), attempts = [];
  const draw = async name => {
    root.render(h(AgentsCollaborationWorkspace, {project,session:{id:"c"},
      railSnap:{agents:{builtinProfiles:[{name}]}}, onInsertPrompt:s=>attempts.push(s)}));
    await tick();
  };
  await draw("统计");
  await type(find("aria-label","委派子任务目标说明"),"检查方法");
  await draw("绘图");
  await type(find("aria-label","委派子任务目标说明"),"检查方法和数据");
  assert.match(box.textContent,/重新选择专家/);
  find("data-direct-delegate-form","true").fire("submit");
  assert.deepEqual(attempts,[]);
  assert.equal(find("aria-label","委派子任务目标说明").value,"检查方法和数据");
});

test("a custom expert revision change needs an explicit new choice", async t => {
  const {root, box, find} = mount(t);
  const render = async version => {
    const agents = {customAgents:{items:[{name:"复核员",filename:"stats",version}]}};
    root.render(h(AgentsCollaborationWorkspace, {project,railSnap:{agents}}));
    await tick();
  };
  await render("a");
  await type(find("aria-label","委派子任务目标说明"), "核查");
  await render("b");
  assert.match(box.textContent,/重新选择专家/);
});

test("delegation shows role context and preserves the objective and intent for retry", async t => {
  const {root,box,find} = mount(t), intents = [];
  const agents = {customAgents:{items:[{name:"核查员", filename:"x",version:"a",description:"核对统计方法"}]}};
  root.render(h(AgentsCollaborationWorkspace, {project,session:{id:"c"},railSnap:{agents},
    request:async(op, args) => {
      if (op !== "delegate") return {};
      intents.push(args.intent);
      if (intents.length === 1) throw Error("连接中断");
      return {id:"child",project:"p"};
    }}));
  await tick();
  const form = () => find("data-direct-delegate-form","true");
  assert.match(form().textContent,/核对统计方法/);
  await type(find("aria-label","委派子任务目标说明"),"核查结果");
  form().fire("submit");
  await tick();
  assert.ok(button(box,"重新委派"));
  assert.equal(find("aria-label","委派子任务目标说明").value,"核查结果");
  form().fire("submit");
  await tick();
  assert.equal(intents.length,2);
  assert.equal(intents[0],intents[1]);
  assert.match(box.textContent,/创建子会话/);
});
