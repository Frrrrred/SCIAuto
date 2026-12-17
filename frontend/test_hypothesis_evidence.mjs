import assert from "node:assert/strict";
import test from "node:test";
import { h, mount, loadShell, tick } from "./tests/shell_dom.mjs";

const [{ LiveMemoryCard }] = await loadShell("../ui/context-rail-ext.js");

async function setup(t, props = {}) {
  const ui = mount(t);
  const actions = [];
  const render = async (revision = 3) => {
    const hyp = { id: "mem_X", title: "试验", body: "假设原文", revision, claim_type: "working_hypothesis",
      review_state: "approved", provenance: { file_line: "notes.md:L1" } };
    ui.root.render(h(LiveMemoryCard, {
      project: { id: "p" }, session: { id: "c" }, writable: true,
      memory: { fabric: { approved: [hyp] }, hypothesisProposals: [
        { proposalId: "pA", proposedOutcome: "tested", memoryId: hyp.id, memoryTitle: hyp.title,
          expectedRevision: 3, evidenceNote: "证据不足", provenance: hyp.provenance },
      ] },
      request: async (_, payload) => { actions.push(payload.args); return { ok: true }; }, ...props,
    }));
    await tick();
  };
  await render();
  const enter = async (name, value) => {
    const field = ui.find("aria-label", name + " mem_X");
    assert.ok(field, name);
    field.value = value;
    field.fire("input");
    await tick();
  };
  return { ...ui, enter, render, actions, button: key => ui.find("data-hypothesis-outcome", key) };
}

test("human opinion is distinct from promotion and binds the displayed version", async t => {
  const { enter, button, actions, box } = await setup(t);
  assert.match(box.textContent, /未显著/);
  await enter("假设核验结论", "尚待复验");
  assert.ok(button("supported").disabled);
  assert.ok(button("falsified").disabled);
  button("tested").fire("click");
  await tick();
  assert.deepEqual(actions, [{ action: "evolve-hypothesis", memoryId: "mem_X", chat: "c",
    expectedRevision: 3, outcome: "tested", evidenceNote: "尚待复验" }]);
});

test("result line is attached on promotion and old drafts do not authorize the next revision", async t => {
  const { enter, button, actions, render } = await setup(t);
  await enter("假设核验结论", "提高 3%");
  await enter("实验结果来源", "trial.txt:L3");
  assert.ok(!button("supported").disabled);
  button("supported").fire("click");
  await tick();
  assert.deepEqual(actions[0], { action: "evolve-hypothesis", memoryId: "mem_X", chat: "c",
    expectedRevision: 3, outcome: "supported", evidenceNote: "提高 3%", provenance: { file_line: "trial.txt:L3" } });
  await enter("假设核验结论", "旧版");
  await enter("实验结果来源", "trial.txt:L3");
  await render(4);
  assert.ok(button("supported").disabled);
});

test("pending review uses proposalId and shows the actual tested outcome", async t => {
  const { find, actions } = await setup(t);
  const area = find("data-hypothesis-proposals", "true");
  assert.match(area.textContent, /人工意见/);
  assert.doesNotMatch(area.textContent, /支持→已核观测/);
  assert.match(area.textContent, /notes.md:L1/);
  area.all().find(n => n.tagName === "BUTTON" && n.textContent.includes("确认")).fire("click");
  await tick();
  assert.deepEqual(actions[0], { action: "review-hypothesis-proposal", proposalId: "pA", chat: "c", decision: "approve" });
});

test("failed review keeps text and result source editable, read-only rail exposes no action", async t => {
  const { enter, button, find } = await setup(t, { request: async () => { throw Error("版本已变化"); } });
  await enter("假设核验结论", "否定该预测");
  await enter("实验结果来源", "trial.txt:L3");
  button("falsified").fire("click");
  await tick();
  assert.equal(find("role", "alert").textContent, "版本已变化");
  assert.equal(find("aria-label", "实验结果来源 mem_X").value, "trial.txt:L3");
  const readOnly = await setup(t, { writable: false });
  assert.equal(readOnly.button("supported"), undefined);
});
