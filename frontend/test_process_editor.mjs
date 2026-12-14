import assert from "node:assert/strict";
import { test } from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ ContextInsightPanel }] = await loadShell("workspaces/conversation-workspace.js");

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
