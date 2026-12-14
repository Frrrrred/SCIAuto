import assert from "node:assert/strict";
import { test } from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ AskQuestionDecisionCard, PlanProceedGateCard }] = await loadShell("gates/plan-and-decision-gate.js");

const answerRef = { sourceJob: "j1", callId: "ask_1", kind: "answer", revision: 0, digest: "d1" };
const planRef = { ...answerRef, kind: "proceed", callId: "" };
const single = { id: "mode", question: "方法", options: ["(Recommended) A", "B"], isMultiSelect: false };
const multi = { id: "metrics", question: "指标", options: ["MAE", "R2"], isMultiSelect: true };
const offer = { ...answerRef, questions: [single, multi] };

function gates(t) {
  const { box, root, find } = mount(t);
  const submitted = [];
  const capture = (...args) => submitted.push(args);
  function render(turnDecision, props = {}) {
    root.render(h("main", null,
      h(AskQuestionDecisionCard, { turnDecision, onSubmitDecision: capture, ...props }),
      h(PlanProceedGateCard, { turnDecision, isPlanReady: true, onApprovePlan: capture, onRevisePlan: capture, ...props }),
    ));
  }
  return {
    render, box, find, submitted,
    choose: async id => find("data-question-option", id).fire("click"),
    input: async (id, value) => find("data-question-custom", id).fire("input", { target: { value } }),
    submit: () => find("data-question-submit", "true"),
    button: text => box.all().find(e => e.tagName === "BUTTON" && e.textContent === text),
  };
}

test("answers require explicit choices, preserve exact options and keep notes in the prompt", async t => {
  const { render, find, submit, choose, input, submitted } = gates(t);
  render(offer);
  assert.equal(find("data-plan-proceed-card", "true"), undefined);
  assert.equal(submit().disabled, true);
  submit().fire("click");
  await input("mode", "方法批注");
  await choose("metrics:MAE");
  submit().fire("click");
  assert.deepEqual(submitted, []);
  await choose("mode:B");
  await choose("mode:(Recommended) A");
  assert.equal(find("data-question-option", "mode:B").attrs["aria-pressed"], "false");
  await choose("metrics:MAE");
  assert.equal(submit().disabled, true);
  await choose("metrics:MAE");
  await choose("metrics:R2");
  await input("metrics", "并附 95% CI");
  render(structuredClone(offer), { sending: true });
  assert.equal(submit().disabled, true);
  await choose("metrics:MAE");
  submit().fire("click");
  assert.deepEqual(submitted, []);
  render(structuredClone(offer));
  assert.equal(submit().disabled, false);
  submit().fire("click");
  assert.equal(submitted.length, 1);
  const [[prompt, decision]] = submitted;
  assert.match(prompt, /方法.*方法批注.*指标.*并附 95% CI/s);
  assert.deepEqual(decision, { ...answerRef, answers: { mode: ["(Recommended) A"], metrics: ["MAE", "R2"] } });
});

test("new decisions and changed questions clear choices and notes before any click", async t => {
  const { render, submit, find, choose, input, submitted } = gates(t);
  for (const change of [
    { sourceJob: "j2" }, { callId: "ask_2" }, { revision: 1 }, { digest: "d2" },
    { questions: [{ ...single, question: "另一种方法" }, multi] },
    { questions: [{ ...single, options: ["X", "Y"] }, multi] },
  ]) {
    render(offer);
    await choose("mode:B");
    await choose("metrics:R2");
    await input("mode", "私有备注");
    assert.equal(submit().disabled, false);
    render({ ...offer, ...change });
    assert.equal(submit().disabled, true);
    assert.equal(find("data-question-custom", "mode").value, "");
    assert.equal(find("data-question-option", "metrics:R2").attrs["aria-pressed"], "false");
    submit().fire("click");
  }
  assert.deepEqual(submitted, []);
});

test("invalid references and duplicate question ids cannot produce a decision", async t => {
  const { render, submit, find, choose, submitted } = gates(t);
  for (const change of [
    { sourceJob: "" }, { digest: "" }, { callId: "" }, { revision: "1" },
    { questions: [multi, multi] }, { questions: [] }, { questions: null },
    ...[null, { id: "" }, { question: "" }, { options: null }, { options: ["A"] },
      { options: ["A", ""] }, { options: ["A", "A"] }]
      .map(change => ({ questions: [change && { ...single, ...change }] })),
  ]) {
    render({ ...offer, ...change });
    assert.ok(find("role", "alert"));
    assert.equal(submit(), undefined);
  }
  render({ ...offer, questions: [{ ...single, id: "__proto__" }] });
  await choose("__proto__:B");
  submit().fire("click");
  assert.deepEqual(submitted[0][1].answers, { ["__proto__"]: ["B"] });
});

test("plan approval requires a ready proceed reference and binds notes to its revision", async t => {
  const { render, box, find, button, submitted } = gates(t);
  const note = () => find("aria-label", "方案行内修订批注");
  const pending = { ...planRef, questions: [] };
  render(pending, { isPlanReady: false });
  assert.equal(box.textContent, "");
  render(null);
  assert.equal(box.textContent, "");
  render({ ...pending, digest: "" });
  assert.equal(button("批准并执行"), undefined);
  render({ ...pending, questions: [multi] });
  assert.equal(button("批准并执行"), undefined);
  render(planRef, { onApprovePlan: null });
  assert.equal(button("批准并执行").disabled, true);
  button("批准并执行").fire("click");
  assert.deepEqual(submitted, []);
  render(pending);
  assert.equal(button("批准并执行").disabled, false);
  assert.doesNotMatch(box.textContent, /研究思路|实验设置|评估指标/);
  note().fire("input", { target: { value: "仅供第一版" } });
  await tick();
  const second = { ...pending, revision: 1 };
  render(second);
  assert.equal(note().value, "");
  note().fire("input", { target: { value: "  保留记录  " } });
  await tick();
  render(second, { sending: true });
  assert.equal(button("批准并执行").disabled, true);
  button("按批注修改").fire("click");
  button("批准并执行").fire("click");
  assert.deepEqual(submitted, []);
  render(second);
  button("批准并执行").fire("click");
  assert.deepEqual(submitted, [["保留记录", { ...planRef, revision: 1 }]]);
  render({ ...second, revision: 2 });
  note().fire("input", { target: { value: "  增加对照  " } });
  await tick();
  button("按批注修改").fire("click");
  assert.deepEqual(submitted[1], ["增加对照"]);
});
