import assert from "node:assert/strict";
import { test } from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ ContextInsightPanel }] = await loadShell("workspaces/conversation-workspace.js");

test("context reuse shows only scoped counts, never raw tool names or invented token savings",async t=>{
  const {root,box}=mount(t);
  const render=async (toolReuse,project="p",chat="c")=>{
    const session={id:"c",project:"p",contextSample:{source:"sent-request",project,chat,toolReuse}};
    root.render(h(ContextInsightPanel,{project:{id:"p"},session,request:async()=>({})}));
    await tick();
  };
  const row={successes:4,repeats:2,changed:1,repeatedBytes:2100};
  await render({groups:{skill:row,mcp:{...row,repeatedBytes:0},privateTenant:row},excluded:1});
  assert.match(box.textContent,/工具返回.*重复 4 次/);
  assert.match(box.textContent,/技能.*2,100 字节.*MCP.*同参变化/);
  assert.doesNotMatch(box.textContent,/privateTenant|节省.*Token/);
  await render({groups:{mcp:row}},"other");
  assert.doesNotMatch(box.textContent,/工具返回.*重复/);
  await render({groups:{mcp:row}},"p","other");
  assert.doesNotMatch(box.textContent,/工具返回.*重复/);
  await render({groups:{agent:{...row,changed:7}},excluded:0});
  assert.doesNotMatch(box.textContent,/工具返回.*重复/);
  await render(null);
  assert.doesNotMatch(box.textContent,/工具返回.*重复/);
});

test("editor pins the loaded versions and retains its draft on conflict", async t => {
  const { root, box, find } = mount(t);
  const sent = [];
  const request = async (_, {args}) => {
    if (args.action === "process-md") return {content:"Initial", sha256:"one", mirrorSha256:"two"};
    sent.push(args);
    throw Error("文档已更新");
  };
  root.render(h(ContextInsightPanel, {project:{id:"p"}, session:{id:"c"}, request, handoff:async()=>{}}));
  await tick();
  const button = label => box.all().find(n => n.tagName === "BUTTON" && n.textContent.includes(label));
  button("Process.md").fire("click");
  await tick();
  const editor = () => find("aria-label", "编辑 Process.md 交接文档");
  editor().value = "Preserve my notes";
  editor().fire("input");
  await tick();
  button("保存交接单").fire("click");
  await tick();
  assert.equal(sent[0].expectedSha256, "one");
  assert.equal(sent[0].expectedMirrorSha256, "two");
  assert.equal(editor().value, "Preserve my notes");
  assert.match(box.textContent, /文档已更新/);
  assert.ok(button("汇总").disabled || "disabled" in button("汇总").attrs);
});
