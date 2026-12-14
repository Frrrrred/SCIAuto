import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { CheckSvg, ShieldCheckSvg, TargetSvg } from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;

export function ToolPermissionGateCard({ pendingTools = [], onAnswer }) {
  if (!Array.isArray(pendingTools) || pendingTools.length === 0) return null;
  return h(
    "section",
    { "data-tool-permission-card": "true", className: "sciauto-rail-card space-y-2 border-amber-500/40 text-xs" },
    h(
      "div",
      { className: "flex items-center gap-1.5" },
      h(ShieldCheckSvg, { className: "size-3.5 text-amber-500" }),
      h("strong", { className: "text-amber-500" }, "待授权操作"),
    ),
    pendingTools.map((item) =>
      h(
        "div",
        { key: item.id, className: "flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-background/80 p-2.5" },
        h(
          "div",
          null,
          h("strong", { className: "font-mono text-foreground" }, item.label || item.tool),
          item.summary && h("p", { className: "text-[11px] text-muted-foreground" }, item.summary),
        ),
        h(
          "div",
          { className: "flex items-center gap-1.5" },
          h(Button, { size: "sm", variant: "default", onClick: () => onAnswer?.(item, "allow") }, "允许本次"),
          h(Button, { size: "sm", variant: "secondary", onClick: () => onAnswer?.(item, "always") }, "本会话始终允许"),
          h(Button, { size: "sm", variant: "ghost", onClick: () => onAnswer?.(item, "deny") }, "拒绝"),
        ),
      ),
    ),
  );
}

const hasText = value => typeof value === "string" && value.trim().length > 0;

// Match workbench.turn_decisions.decision_reference. A plan has no tool call.
function decisionReference({ sourceJob, callId, kind, revision, digest }) {
  if (!hasText(sourceJob) || !hasText(digest) || !Number.isSafeInteger(revision) ||
      typeof callId !== "string" || (kind === "answer" && !hasText(callId))) return null;
  return { sourceJob, callId, kind, revision, digest };
}

function validOptions(options) {
  return Array.isArray(options) && options.length >= 2 && options.every(hasText) &&
    new Set(options).size === options.length;
}

function validQuestions(questions) {
  return Array.isArray(questions) && questions.length > 0 &&
    questions.every(q => hasText(q?.id) && hasText(q.question) && validOptions(q.options)) &&
    new Set(questions.map(q => q.id)).size === questions.length;
}

function invalidDecision() {
  return h("p", { role: "alert", className: "text-xs text-amber-500" }, "确认信息不完整，请刷新会话后重试。");
}

export function AskQuestionDecisionCard({ turnDecision, sending = false, onSubmitDecision }) {
  if (turnDecision?.kind !== "answer") return null;
  const reference = decisionReference(turnDecision);
  const { questions } = turnDecision;
  if (!reference || !validQuestions(questions)) return invalidDecision();

  // Polling may replace the object. Remount the form only for a changed offer.
  const key = JSON.stringify([reference, questions.map(q => [q.id, q.question, q.isMultiSelect, q.options])]);
  return h(
    "section",
    { "data-ask-question-card": "true", className: "sciauto-rail-card space-y-2.5 border-amber-500/40 text-xs" },
    h(QuestionFields, { key, reference, questions, sending, onSubmitDecision }),
  );
}

function nextPicks(picked, option, multi) {
  if (!multi) return [option];
  return picked.includes(option) ? picked.filter(v => v !== option) : [...picked, option];
}

function renderQuestion(q, { picked = [], note = "" } = {}, change, sending) {
  const multi = q.isMultiSelect === true;
  return h(
    "div",
    { key: q.id, role: "group", "aria-label": q.question, className: "space-y-1.5 rounded-xl border bg-background/80 p-2.5" },
    h(
      "div",
      { className: "flex items-center justify-between gap-2" },
      h("p", { className: "font-medium text-foreground" }, q.question),
      h("span", { className: "sciauto-chip" }, multi ? "可多选" : "单选"),
    ),
    h(
      "div",
      { className: "flex flex-wrap gap-1.5" },
      q.options.map(opt => {
        const active = picked.includes(opt);
        return h(Button, {
          key: opt, size: "sm", variant: active ? "default" : "outline", disabled: sending,
          "aria-pressed": active,
          "data-question-option": `${q.id}:${opt}`,
          onClick: () => change(q, current => ({
            picked: nextPicks(current.picked, opt, multi),
          })),
        }, opt.replace(/^\(Recommended\)\s*/, "推荐 · "));
      }),
    ),
    h("input", {
      "aria-label": `补充说明 ${q.question}`, "data-question-custom": q.id,
      placeholder: "补充说明（选填）", value: note, disabled: sending,
      onChange: e => change(q, () => ({ note: e.target.value })),
      className: "w-full text-xs",
    }),
  );
}

function QuestionFields({ reference, questions, sending, onSubmitDecision }) {
  const [responses, setResponses] = React.useState(() => new Map());
  const remaining = questions.filter(q => !responses.get(q.id)?.picked.length).length;
  const disabled = sending || remaining > 0 || !onSubmitDecision;

  function change(q, update) {
    if (sending) return;
    setResponses(prev => {
      const current = prev.get(q.id) || { picked: [], note: "" };
      return new Map(prev).set(q.id, { ...current, ...update(current) });
    });
  }

  function confirm() {
    if (disabled) return;
    const answers = Object.fromEntries(questions.map(q => [q.id, responses.get(q.id).picked]));
    const summary = questions.map(q => {
      const note = responses.get(q.id).note.trim();
      return `${q.question}：${answers[q.id].join("、")}${note ? `\n补充说明：${note}` : ""}`;
    });
    // The tool result accepts offered options only. Notes travel in the user's prompt.
    onSubmitDecision(`我确认以下选择\n${summary.join("\n")}`, { ...reference, answers });
  }

  return h(
    React.Fragment,
    null,
    h(
      "div",
      { className: "flex items-center gap-1.5" },
      h(TargetSvg, { className: "size-3.5 text-amber-500" }),
      h("strong", { className: "text-amber-500" }, "确认选择"),
      h("span", { "aria-live": "polite", className: "text-muted-foreground" }, remaining ? `还有 ${remaining} 题未选` : "已全部选择"),
    ),
    questions.map(q => renderQuestion(q, responses.get(q.id), change, sending)),
    h("div", { className: "flex justify-end" },
      h(Button, { size: "sm", "data-question-submit": "true", disabled, onClick: confirm }, "确认选择并继续")),
  );
}

export function PlanProceedGateCard({ isPlanReady, turnDecision, sending = false, onRevisePlan, onApprovePlan }) {
  if (!isPlanReady || turnDecision?.kind !== "proceed") return null;
  const reference = decisionReference(turnDecision);
  if (!reference || turnDecision.questions?.length) return invalidDecision();
  return h(
    "section",
    { "data-plan-proceed-card": "true", className: "sciauto-rail-card space-y-2.5 border-teal-500/40 text-xs" },
    h(PlanFields, { key: JSON.stringify(reference), reference, sending, onRevisePlan, onApprovePlan }),
  );
}

function PlanFields({ reference, sending, onRevisePlan, onApprovePlan }) {
  const [note, setNote] = React.useState("");
  const trimmed = note.trim();
  return h(
    React.Fragment,
    null,
    h(
      "span",
      { className: "inline-flex items-center gap-1.5 font-semibold text-foreground" },
      h(TargetSvg, { className: "size-3.5 text-emerald-600" }),
      "方案待确认",
    ),
    h("input", {
      "aria-label": "方案行内修订批注",
      placeholder: "输入修订批注（选填）…",
      value: note,
      disabled: sending,
      onChange: e => setNote(e.target.value),
      className: "w-full text-xs",
    }),
    h(
      "div",
      { className: "flex flex-wrap justify-end gap-1.5" },
      trimmed && onRevisePlan && h(Button, {
        size: "sm", variant: "outline", disabled: sending,
        onClick: () => !sending && onRevisePlan(trimmed),
      }, "按批注修改"),
      h(Button, {
        size: "sm", disabled: sending || !onApprovePlan,
        onClick: () => !sending && onApprovePlan?.(trimmed, reference),
      }, h(CheckSvg, { className: "size-3" }), "批准并执行"),
    ),
  );
}
