import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { forWindow } from "./sciauto-agent-instructions.js";
import * as iconsMod from "./sciauto-icons.js";

const React = react(), h = React.createElement;
const PlusSvg = iconsMod.PlusSvg || (() => null);
const EditPenSvg = iconsMod.EditPenSvg || (() => null);
const ShieldCheckSvg = iconsMod.ShieldCheckSvg || (() => null);
const ExternalSvg = iconsMod.ExternalSvg || (() => null);

function makeLazyLoader(specifier) {
  let cached = null, pending = null;
  return (onLoaded) => {
    if (cached) { onLoaded?.(cached); return cached; }
    if (!pending) pending = import(specifier).then((mod) => (cached = mod)).catch(() => null);
    if (onLoaded) pending.then((mod) => mod && onLoaded(mod));
    return null;
  };
}
const loadEventStream = makeLazyLoader("./sciauto-event-stream.js");
const loadExtModule = makeLazyLoader("./sciauto-context-rail-ext.js");

const STEP_STATUS_META = {
  todo: { label: "待执行", next: "in_progress", badgeCls: "sciauto-step-pill-todo" },
  in_progress: { label: "进行中", next: "completed", badgeCls: "sciauto-step-pill-running" },
  pending_review: { label: "待人工放行", next: "completed", badgeCls: "sciauto-step-pill-gate" },
  completed: { label: "已完成", next: "todo", badgeCls: "sciauto-step-pill-done" },
  blocked: { label: "受阻", next: "in_progress", badgeCls: "sciauto-step-pill-blocked" },
};
const SOURCE_LABELS = { agent: "智能体", human: "人工", trajectory: "轨迹" };
const SCOPE_LABELS = { host: "主机", project: "工程", directory: "子目录", chat: "会话" };

export function emitContextUpdated() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event("sciauto-context-updated"));
}

function useRailMutation() {
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  async function run(guard, task, fallbackMsg, afterOk) {
    if (!guard || busy) return;
    setBusy(true); setError("");
    try {
      const res = await task();
      emitContextUpdated();
      afterOk?.(res);
    } catch (err) {
      setError(err?.message || fallbackMsg);
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, run };
}

function railCard(id, card, left, right, ...body) {
  const hdrCls = card === "plan" ? "flex items-start justify-between gap-2" : "flex items-center justify-between gap-2";
  return h("article", { id, "data-rail-card": card, className: "sciauto-rail-card" }, h("header", { className: hdrCls }, left, right), ...body);
}

function InlineScopeInstructionEditor({ label, ariaPrefix, request, project, chat, writable, onSaved }) {
  const editor = forWindow(request, project, chat);
  const state = React.useSyncExternalStore(editor.subscribe, () => editor.state);
  React.useEffect(() => {
    editor.refresh?.();
    return () => editor.flush?.();
  }, [editor]);
  const isDirty = typeof editor.dirty === "function" ? editor.dirty() : false;
  const canEdit = writable && !!state.data?.version && state.data.canWrite !== false && !state.readFailed;
  async function saveNow() {
    await editor.flush?.();
    emitContextUpdated();
    onSaved?.();
  }
  const verLabel = state.busy ? "保存中…" : isDirty ? "未保存草稿（轮询已锁定保护）" : state.data?.version ? String(state.data.version).slice(0, 8) : "空";

  return h(
    "div",
    { className: "mt-2 space-y-1.5 rounded-xl border border-border/60 bg-background/70 p-2.5" },
    h("div", { className: "flex items-center justify-between gap-2 text-[11px]" },
      h("span", { className: "font-medium text-foreground/90" }, label),
      h("span", { className: "font-mono text-[10px] text-muted-foreground tabular-nums" }, verLabel)),
    h("textarea", {
      "aria-label": `${ariaPrefix}行内编辑`,
      value: state.text ?? "",
      disabled: !canEdit || state.busy,
      rows: 3,
      placeholder: chat ? "输入仅对当前会话生效的临时约束、格式或实验口径…" : "输入跨会话共享的工程级学科规范…",
      onChange: (e) => editor.change(e.target.value),
      onBlur: () => isDirty && saveNow(),
      className: "w-full resize-y rounded-lg border bg-background px-2.5 py-1.5 text-xs leading-relaxed text-foreground",
    }),
    state.error && h("div", { role: "alert", className: "flex flex-wrap items-center justify-between gap-1.5 text-xs" },
      h("span", null, state.error),
      state.readFailed && h(Button, { type:"button", size:"sm", variant:"outline", onClick:()=>editor.refresh() }, "重新读取"),
      state.conflict && h(Button, { type: "button", size: "sm", variant: "outline", onClick: () => editor.reloadDisk?.() }, "载入最新磁盘版")),
    writable && h("div", { className: "flex items-center justify-end gap-1.5" },
      h(Button, { type: "button", size: "sm", variant: isDirty ? "secondary" : "ghost", "aria-label": `保存${ariaPrefix}`, disabled: !canEdit || state.busy, onClick: saveNow, className: "h-6.5 rounded-full px-2.5 text-[11px]" }, isDirty ? "保存指令" : canEdit ? "已同步" : "保存指令")),
  );
}

export function LivePlanCard({ plan, project, session, request, writable, onMutated, onOpenTab }) {
  const [newStepTitle, setNewStepTitle] = React.useState("");
  const [newStepGate, setNewStepGate] = React.useState(false);
  const [editingStepId, setEditingStepId] = React.useState("");
  const [editingStepTitle, setEditingStepTitle] = React.useState("");
  const [editingTitle, setEditingTitle] = React.useState(false);
  const [titleDraft, setTitleDraft] = React.useState("");
  const { busy, error, run } = useRailMutation();

  const steps = Array.isArray(plan?.steps) ? plan.steps : [];
  const summary = plan?.summary || { total: steps.length, completed: 0, inProgress: 0, pendingReview: 0, blocked: 0 };
  const pct = summary.total > 0 ? Math.round((summary.completed / summary.total) * 100) : 0;
  const activePkgs = Array.isArray(plan?.activeHarnessPackages) ? plan.activeHarnessPackages : [];
  const hasScope = Boolean(project?.id && session?.id);
  const expectedRevision = Number(plan?.revision || 0);

  const runPlanOp = (opArgs) =>
    run(hasScope, () => request("lab-resources", { project: project.id, op: "r14-context-rail", args: { action: "plan-save", chat: session.id, expectedRevision, ...opArgs } }), "更新计划失败", (res) => onMutated?.(res?.plan));
  const promotePlan = () =>
    run(hasScope, () => request("lab-resources", { project: project.id, op: "r14-context-rail", args: { action: "plan-promote", chat: session.id, expectedRevision } }), "升级契约失败", (res) => onMutated?.(res?.plan));
  const stepBtn = (label, ariaLabel, onClick, extraCls = "hover:text-foreground") =>
    h("button", { type: "button", "aria-label": ariaLabel, disabled: busy, onClick, className: `rounded px-1 hover:bg-muted ${extraCls}` }, label);

  return railCard(
    "sciauto-rail-plan",
    "plan",
    h("div", { className: "min-w-0 flex-1" },
      h("div", { className: "flex items-center gap-1.5" },
        h("h3", { className: "text-xs font-semibold text-foreground" }, "计划"),
        h("span", { className: "rounded-full bg-muted px-1.5 py-0.2 font-mono text-[10px] text-muted-foreground tabular-nums" }, `${summary.completed}/${summary.total}`),
        plan?.revision > 0 && h("span", { className: "font-mono text-[10px] text-muted-foreground tabular-nums" }, `r${plan.revision}`)),
      editingTitle
        ? h("form", { className: "mt-1 flex items-center gap-1", onSubmit: async (e) => { e.preventDefault(); await runPlanOp({ op: "set_title", title: titleDraft }); setEditingTitle(false); } },
            h("input", { "aria-label": "编辑计划总标题", value: titleDraft, onChange: (e) => setTitleDraft(e.target.value), className: "min-w-0 flex-1 rounded-lg border bg-background px-2 py-0.5 text-xs" }),
            h(Button, { type: "submit", size: "sm", variant: "secondary", className: "h-6 rounded-full px-2 text-[11px]" }, "保存"))
        : h("p", { className: "mt-0.5 truncate text-xs text-muted-foreground", title: plan?.title || "随多步科研任务自动拆解并推进" },
            plan?.title || "随多轮对话自动拆解步骤，也可手动编排",
            writable && plan?.title && h("button", { type: "button", "aria-label": "重命名计划标题", onClick: () => { setTitleDraft(plan?.title || ""); setEditingTitle(true); }, className: "ml-1.5 text-[11px] text-muted-foreground underline hover:text-foreground" }, "改名"))),
    h("div", { className: "flex shrink-0 items-center gap-1" },
      steps.length > 0 && writable && h(Button, { type: "button", size: "sm", variant: "outline", "aria-label": "升级为正式契约", title: "将当前实时计划一键密封为受写门保护的 SCIAutoHarness 契约包", disabled: busy, onClick: promotePlan, className: "h-6.5 gap-1 rounded-full px-2 text-[11px]" },
        h(ShieldCheckSvg, { className: "size-3" }), h("span", null, plan?.harnessTaskId ? "同步契约" : "升级契约"))),
    summary.total > 0 && h("div", { className: "mt-2 h-1.5 w-full overflow-hidden rounded-full bg-muted", "aria-label": "计划完成进度" },
      h("div", { className: "sciauto-rail-progress-fill h-full rounded-full transition-all", style: { width: `${pct}%` } })),
    (plan?.harnessTaskId || activePkgs.length > 0) && h("div", { className: "mt-2 flex flex-wrap items-center justify-between gap-1.5 rounded-lg border border-border/60 bg-muted/30 px-2.5 py-1 text-[11px]" },
      h("span", { className: "truncate font-mono text-foreground/90" }, `关联契约 · ${plan?.harnessTaskId || activePkgs[0]?.taskId}`),
      onOpenTab && h("button", { type: "button", "aria-label": "打开驾驭面板审阅契约", onClick: () => onOpenTab("harness"), className: "inline-flex items-center gap-0.5 text-[11px] font-medium text-foreground underline" }, "打开驾驭", h(ExternalSvg, { className: "size-3" }))),
    error && h("div", { role: "alert", className: "mt-2 flex items-center justify-between gap-2 text-xs" },
      h("span", null, error), h(Button, { type: "button", size: "sm", variant: "ghost", onClick: () => onMutated?.() }, "刷新最新计划")),
    steps.length > 0
      ? h("ol", { className: "mt-2.5 space-y-1.5" },
          steps.map((step, idx) => {
            const meta = STEP_STATUS_META[step.status] || STEP_STATUS_META.todo;
            const liProps = { key: step.id, "data-step-id": step.id, "data-step-status": step.status, className: "sciauto-rail-step rounded-xl border border-border/60 bg-background/60 px-2.5 py-2 text-xs" };
            if (editingStepId === step.id) {
              return h("li", liProps,
                h("form", { className: "space-y-1.5", onSubmit: async (e) => { e.preventDefault(); await runPlanOp({ op: "rename_step", stepId: step.id, stepTitle: editingStepTitle }); setEditingStepId(""); } },
                  h("input", { "aria-label": `编辑步骤标题 ${step.id}`, value: editingStepTitle, onChange: (e) => setEditingStepTitle(e.target.value), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
                  h("div", { className: "flex justify-end gap-1" },
                    h(Button, { type: "button", size: "sm", variant: "ghost", onClick: () => setEditingStepId(""), className: "h-6 px-2 text-[11px]" }, "取消"),
                    h(Button, { type: "submit", size: "sm", variant: "secondary", className: "h-6 px-2 text-[11px]" }, "保存步骤"))));
            }
            return h("li", liProps,
              h("div", { className: "space-y-1" },
                h("div", { className: "flex items-start justify-between gap-1.5" },
                  h("button", { type: "button", disabled: !writable || busy, "aria-label": `切换步骤状态 ${step.title}`, title: `点击切换状态（当前：${meta.label}）`, onClick: () => runPlanOp({ op: "set_status", stepId: step.id, status: meta.next }), className: "flex min-w-0 flex-1 items-start gap-1.5 text-left" },
                    h("span", { className: `mt-0.5 shrink-0 rounded-full px-1.5 py-0.2 text-[10px] font-medium ${meta.badgeCls}` }, meta.label),
                    h("span", { className: step.status === "completed" ? "leading-snug text-muted-foreground line-through" : "font-medium leading-snug text-foreground" }, step.title))),
                step.note && h("p", { className: "pl-1 text-[11px] text-muted-foreground" }, step.note),
                h("div", { className: "flex flex-wrap items-center justify-between gap-1 pt-0.5 text-[10px] text-muted-foreground" },
                  h("div", { className: "flex items-center gap-1" },
                    h("span", { className: "rounded border border-border/50 px-1.5 py-0.1" }, SOURCE_LABELS[step.source] || "会话"),
                    writable && h("button", { type: "button", "aria-label": `切换必审门 ${step.title}`, "aria-pressed": Boolean(step.gate), disabled: busy, onClick: () => runPlanOp({ op: "toggle_gate", stepId: step.id }), className: step.gate ? "sciauto-gate-chip-on rounded-full border px-1.5 py-0.1 font-medium" : "rounded-full border border-border/50 px-1.5 py-0.1 hover:text-foreground" }, step.gate ? "必审门已开" : "设必审门")),
                  writable && h("div", { className: "flex items-center gap-1" },
                    idx > 0 && stepBtn("↑", `上移步骤 ${step.title}`, () => runPlanOp({ op: "reorder_step", stepId: step.id, direction: "up" })),
                    idx < steps.length - 1 && stepBtn("↓", `下移步骤 ${step.title}`, () => runPlanOp({ op: "reorder_step", stepId: step.id, direction: "down" })),
                    stepBtn("改", `编辑步骤 ${step.title}`, () => { setEditingStepId(step.id); setEditingStepTitle(step.title); }),
                    stepBtn("删", `移除步骤 ${step.title}`, () => runPlanOp({ op: "delete_step", stepId: step.id }), "hover:text-destructive")))));
          }))
      : h("p", { className: "mt-2 rounded-xl border border-dashed border-border/60 px-3 py-3 text-xs leading-relaxed text-muted-foreground" },
          "发起多步研究或数据分析后，智能体会在此实时更新执行步骤；你也可在下方预先写好步骤并开启「必审门」。"),
    writable && h("form", {
      className: "mt-2.5 flex items-center gap-1.5",
      onSubmit: async (e) => {
        e.preventDefault();
        const trimmed = newStepTitle.trim();
        if (!trimmed) return;
        await runPlanOp({ op: "add_step", step: { title: trimmed, status: "todo", gate: newStepGate } });
        setNewStepTitle(""); setNewStepGate(false);
      },
    },
      h("input", { "aria-label": "添加计划步骤输入框", value: newStepTitle, disabled: busy, placeholder: "添加一步计划或人工核验节点…", onChange: (e) => setNewStepTitle(e.target.value), className: "min-w-0 flex-1 rounded-lg border bg-background px-2.5 py-1 text-xs" }),
      h("button", { type: "button", "aria-label": "新步骤设为必审门", "aria-pressed": newStepGate, title: "开启后智能体执行到此步必须停靠等待人工确认", onClick: () => setNewStepGate((v) => !v), className: newStepGate ? "sciauto-gate-chip-on shrink-0 rounded-lg border px-2 py-1 text-[11px] font-medium" : "shrink-0 rounded-lg border border-border/60 bg-background px-2 py-1 text-[11px] text-muted-foreground" }, "必审"),
      h(Button, { type: "submit", size: "sm", variant: "secondary", "aria-label": "添加计划步骤", disabled: busy || !newStepTitle.trim(), className: "h-7 shrink-0 rounded-lg px-2.5 text-xs" }, "添加")),
  );
}

export function LivePersonaCard({ persona, project, session, request, writable, onMutated }) {
  const [openScope, setOpenScope] = React.useState("");
  const [customForm, setCustomForm] = React.useState(null);
  const { busy, error, run } = useRailMutation();

  const hits = Array.isArray(persona?.hits) ? persona.hits : [];
  const sentHits = Array.isArray(persona?.sentHits) ? persona.sentHits : [];
  const suggestions = Array.isArray(persona?.suggestions) ? persona.suggestions : [];
  const presets = Array.isArray(persona?.presets) ? persona.presets : [];
  const chatContent = String(persona?.chatInstruction?.content || "").trim();
  const projContent = String(persona?.projectInstruction?.content || "").trim();

  const callPersona = (guard, args, fallbackMsg, afterOk) =>
    run(guard, () => request("lab-resources", { project: project.id, op: "r14-context-rail", args }), fallbackMsg, () => { afterOk?.(); onMutated?.(); });

  const saveCustomPersona = (e) => {
    e.preventDefault();
    return callPersona(Boolean(project?.id && customForm), { action: "persona-save-custom", chat: session?.id || "", title: customForm?.title?.trim() || "", summary: (customForm?.summary || "").trim(), content: customForm?.content?.trim() || "" }, "保存自定义学科人格失败", () => setCustomForm(null));
  };

  const scopeRow = (scopeKey, title, summaryText, btnAria) =>
    h("div", { className: "flex items-center justify-between gap-2 rounded-xl border border-border/60 bg-background/50 px-2.5 py-1.5 text-xs" },
      h("div", { className: "min-w-0 flex-1" }, h("span", { className: "font-medium text-foreground" }, title), h("p", { className: "truncate text-[11px] text-muted-foreground" }, summaryText)),
      h(Button, { type: "button", size: "sm", variant: openScope === scopeKey ? "secondary" : "ghost", "aria-label": btnAria, onClick: () => setOpenScope((s) => (s === scopeKey ? "" : scopeKey)), className: "h-6.5 shrink-0 gap-1 rounded-full px-2 text-[11px]" },
        h(EditPenSvg, { className: "size-3" }), h("span", null, openScope === scopeKey ? "收起" : "修订")));

  return railCard(
    "sciauto-rail-persona",
    "persona",
    h("div", { className: "flex items-center gap-1.5" },
      h("h3", { className: "text-xs font-semibold text-foreground" }, "人格与指令"),
      h("span", { className: "rounded-full bg-muted px-1.5 py-0.2 font-mono text-[10px] text-muted-foreground tabular-nums" }, `${hits.length} 层生效`)),
    sentHits.length > 0 && h("span", { title: sentHits.map((s) => `${s.scope}:${String(s.sha256 || "").slice(0, 8)}`).join(", "), className: "rounded-full border border-border/60 bg-muted/40 px-2 py-0.2 text-[10px] text-muted-foreground" }, `最近可确认发送 ${sentHits.length} 层`),
    hits.length > 0 && h("div", { className: "mt-2 flex flex-wrap gap-1" },
      hits.map((it, idx) => h("span", { key: `${it.scope}-${idx}`, title: `${it.path || it.scope} (${it.triggerReason || it.trigger || "active"})`, className: "inline-flex items-center gap-1 rounded-full border border-border/60 bg-background/70 px-2 py-0.5 text-[10px]" },
        h("span", { className: "font-medium text-foreground/90" }, SCOPE_LABELS[it.scope] || it.scope),
        it.sha256 && h("code", { className: "font-mono text-[9px] text-muted-foreground tabular-nums" }, String(it.sha256).slice(0, 6))))),
    suggestions.length > 0 && h("div", { className: "mt-2.5 space-y-1.5" },
      suggestions.map((sug) => h("div", { key: sug.id, "data-directive-suggestion": sug.id, className: "sciauto-rail-proposal rounded-xl border px-2.5 py-2 text-xs" },
        h("div", { className: "flex items-center justify-between gap-1 text-[10px] font-medium" }, h("span", null, "对话检出长期指令建议"), h("code", { className: "font-mono text-muted-foreground" }, sug.sourceTurn)),
        h("p", { className: "mt-1 leading-snug text-foreground" }, sug.text),
        writable && h("div", { className: "mt-1.5 flex flex-wrap items-center gap-1" },
          [["adopt_chat", "secondary", "合入会话指令", "合入会话指令", ""],
           ...(persona?.projectInstruction?.canWrite !== false ? [["adopt_project", "outline", "合入工程指令", "合入工程指令", ""]] : []),
           ["dismiss", "ghost", "忽略指令建议", "忽略", "text-muted-foreground"]].map(([dec, variant, aria, text, cls]) =>
            h(Button, {
              key: dec, type: "button", size: "sm", variant, "aria-label": aria, disabled: busy,
              onClick: () => callPersona(Boolean(project?.id && session?.id), { action: "persona-decide-suggestion", chat: session.id, suggestionId: sug.id, decision: dec, expectedVersion: dec === "adopt_chat" ? persona?.chatInstruction?.version : persona?.projectInstruction?.version }, "处理指令建议失败"),
              className: `h-6 rounded-full px-2 text-[10px] ${cls}`.trim(),
            }, text)))))),
    writable && h("div", { className: "mt-2.5 space-y-1.5" },
      h("div", { className: "flex items-center justify-between gap-1" },
        h("p", { className: "text-[11px] text-muted-foreground" }, "快捷注入科研人格预设（追加至当前会话）"),
        !project?.personal && h("button", { type: "button", "aria-label": "新建自定义人格预设", onClick: () => setCustomForm((f) => (f ? null : { title: "", summary: "", content: "" })), className: "inline-flex items-center gap-0.5 rounded-full border border-border/60 px-2 py-0.2 text-[10px] text-foreground/90 hover:bg-muted" },
          h(PlusSvg, { className: "size-2.5" }), h("span", null, customForm ? "收起" : "自定义人格"))),
      customForm && h("form", { onSubmit: saveCustomPersona, className: "space-y-1.5 rounded-xl border border-border/60 bg-background/80 p-2 text-xs" },
        h("input", { "aria-label": "自定义人格名称", required: true, placeholder: "学科人格名称（如：晶体学精修审稿人）", value: customForm.title, onChange: (e) => setCustomForm({ ...customForm, title: e.target.value }), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
        h("input", { "aria-label": "自定义人格简介", placeholder: "简短说明（选填）", value: customForm.summary, onChange: (e) => setCustomForm({ ...customForm, summary: e.target.value }), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
        h("textarea", { "aria-label": "自定义人格指令内容", required: true, rows: 2, placeholder: "输入该学科人格的方法学要求、术语规范与核查重点…", value: customForm.content, onChange: (e) => setCustomForm({ ...customForm, content: e.target.value }), className: "w-full rounded-lg border bg-background px-2 py-1 text-xs" }),
        h("div", { className: "flex justify-end gap-1" },
          h(Button, { type: "button", size: "sm", variant: "ghost", onClick: () => setCustomForm(null), className: "h-6 px-2 text-[11px]" }, "取消"),
          h(Button, { type: "submit", size: "sm", variant: "secondary", disabled: busy, className: "h-6 px-2 text-[11px]" }, "保存人格"))),
      presets.length > 0 && h("div", { className: "flex flex-wrap gap-1" },
        presets.map((p) => h("span", { key: p.id, className: "inline-flex items-center gap-0.5 rounded-full border border-border/60 bg-background/70 px-2 py-0.5 text-[11px]" },
          h("button", { type: "button", "aria-label": `套用人格预设 ${p.title}`, title: p.summary, disabled: busy, onClick: () => callPersona(Boolean(project?.id && session?.id), { action: "persona-apply-preset", chat: session.id, scope: "chat", presetId: p.id }, "套用学科人格失败"), className: "text-foreground/90 transition-colors hover:underline" }, p.title),
          p.custom && !project?.personal && h("button", { type: "button", "aria-label": `删除自定义人格 ${p.title}`, disabled: busy, onClick: () => callPersona(Boolean(project?.id), { action: "persona-delete-custom", chat: session?.id || "", presetId: p.id }, "删除自定义学科人格失败"), className: "ml-0.5 text-[10px] text-muted-foreground hover:text-destructive" }, "×"))))),
    error && h("p", { role: "alert", className: "mt-2 text-xs" }, error),
    h("div", { className: "mt-2.5 space-y-1.5" },
      scopeRow("chat", "当前会话指令", chatContent || "未设置（点击右侧就地编写）", "展开会话指令编辑器"),
      openScope === "chat" && project?.id && session?.id && h(InlineScopeInstructionEditor, { label: "当前会话指令（优先于工程与主机指令）", ariaPrefix: "会话指令", request, project: project.id, chat: session.id, writable, onSaved: onMutated }),
      !project?.personal && scopeRow("project", "工程共享指令", projContent || "未编写 .sciauto/AGENTS.md 工程准则", "展开工程指令编辑器"),
      openScope === "project" && project?.id && !project.personal && h(InlineScopeInstructionEditor, { label: "工程级共享指令（仅写入 .sciauto/AGENTS.md）", ariaPrefix: "工程指令", request, project: project.id, chat: null, writable: writable && persona?.projectInstruction?.canWrite !== false, onSaved: onMutated })),
  );
}

export function ContextRail({ project, session, request, writable = true, onOpenTab, onInsertPrompt, onRefresh, extModule = null }) {
  const [snapshot, setSnapshot] = React.useState(null);
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState("");
  const [rev, reload] = React.useReducer((n) => n + 1, 0);
  const [loadedExt, setLoadedExt] = React.useState(() => extModule || loadExtModule());

  React.useEffect(() => { if (!loadedExt) loadExtModule((mod) => setLoadedExt(mod)); }, [loadedExt]);

  const msgCount = session?.messages?.length || 0;
  const activeStopId = session?.stopId || "";
  const fileChangeCount = session?.fileChanges?.length || 0;

  React.useEffect(() => {
    if (typeof window === "undefined") return;
    const onSync = () => reload();
    window.addEventListener("sciauto-context-updated", onSync);
    window.addEventListener("sciauto-settings-closed", onSync);
    let unsub = null, cancelled = false;
    loadEventStream((mod) => {
      if (!cancelled && typeof mod?.subscribeEvents === "function") {
        unsub = mod.subscribeEvents({ topics: ["rail", "turn", "subagents", "supervision"], project: project?.id, chat: session?.id }, onSync);
      }
    });
    return () => {
      cancelled = true;
      window.removeEventListener("sciauto-context-updated", onSync);
      window.removeEventListener("sciauto-settings-closed", onSync);
      unsub?.();
    };
  }, [project?.id, session?.id]);

  React.useEffect(() => {
    if (!project?.id || !request) return;
    let alive = true;
    setLoading(() => !snapshot && true);
    request("lab-resources", { project: project.id, op: "r14-context-rail", args: { action: "snapshot", chat: session?.id || "" } })
      .then((data) => { if (alive) { setSnapshot(data); setError(""); setLoading(false); } })
      .catch((err) => { if (alive) { setError(err?.message || "读取会话脉络失败"); setLoading(false); } });
    return () => { alive = false; };
  }, [project?.id, session?.id, msgCount, activeStopId, fileChangeCount, rev]);

  const ext = extModule || loadedExt;
  const { LiveMemoryCard, LiveAgentsCard, AcademicClosuresCard } = ext || {};
  const planSum = snapshot?.plan?.summary || { total: 0, completed: 0 };
  const ruleCount = snapshot?.persona?.hits?.length || 0;
  const fabEntries = Array.isArray(snapshot?.memory?.fabric?.entries) ? snapshot.memory.fabric.entries : [];
  const pendingMem = fabEntries.filter((e) => e.review_state === "proposed").length;
  const approvedMem = (snapshot?.memory?.directory?.entries?.length || 0) || fabEntries.filter((e) => e.review_state === "approved").length;
  const agentCount = (snapshot?.agents?.customAgents?.items?.length || 0) + (snapshot?.agents?.delegatedHistory?.length || 0);
  const canEdit = writable && snapshot?.writable !== false;
  const refreshAll = () => { reload(); onRefresh?.(); };

  return h(
    "section",
    { "aria-label": "会话脉络领航栏", "data-context-rail": "true", className: "sciauto-context-rail flex h-full min-h-0 min-w-0 flex-1 flex-col overflow-hidden" },
    h("nav", { "aria-label": "脉络四栏快捷定位", className: "flex shrink-0 items-center justify-between gap-1 border-b border-border/60 bg-muted/20 px-2.5 py-1.5" },
      h("div", { className: "flex min-w-0 flex-wrap items-center gap-1" },
        [["sciauto-rail-plan", "计划", planSum.total ? `${planSum.completed}/${planSum.total}` : "0"],
         ["sciauto-rail-persona", "人格", String(ruleCount)],
         ["sciauto-rail-memory", "记忆", pendingMem ? `${approvedMem}+${pendingMem}待审` : String(approvedMem)],
         ["sciauto-rail-agents", "智能体", String(agentCount)],
         ["sciauto-rail-academic", "闭环", "10"]].map(([targetId, label, badge]) =>
          h("button", {
            key: targetId, type: "button", "aria-label": `定位到${label}卡片`,
            onClick: () => typeof document !== "undefined" && document.getElementById(targetId)?.scrollIntoView?.({ behavior: "smooth", block: "nearest" }),
            className: "inline-flex items-center gap-1 rounded-full border border-border/50 bg-background/80 px-2 py-0.5 text-[11px] font-medium text-foreground/90 hover:bg-muted",
          }, h("span", null, label), h("span", { className: "font-mono text-[10px] text-muted-foreground tabular-nums" }, badge)))),
      h("button", { type: "button", "aria-label": "刷新会话脉络", title: "立即同步四栏最新状态", onClick: reload, className: "shrink-0 rounded-full px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground" }, "同步")),
    h("div", { className: "min-h-0 min-w-0 flex-1 space-y-2.5 overflow-y-auto p-2.5" },
      error && h("p", { role: "alert", className: "text-xs" }, error),
      loading && !snapshot && h("p", { role: "status", className: "px-2 py-4 text-center text-xs text-muted-foreground" }, "正在同步会话脉络…"),
      snapshot && h(LivePlanCard, {
        plan: snapshot.plan, project, session, request, writable: canEdit, onOpenTab,
        onMutated: (nextPlan) => { if (nextPlan) setSnapshot((prev) => (prev ? { ...prev, plan: nextPlan } : prev)); else reload(); onRefresh?.(); },
      }),
      snapshot && h(LivePersonaCard, { persona: snapshot.persona, project, session, request, writable: canEdit, onMutated: refreshAll }),
      snapshot && LiveMemoryCard && h(LiveMemoryCard, { memory: snapshot.memory, evolution: snapshot.evolution, project, session, request, writable: canEdit, onMutated: refreshAll }),
      snapshot && LiveAgentsCard && h(LiveAgentsCard, { agents: snapshot.agents, project, session, request, writable: canEdit, onInsertPrompt, onMutated: refreshAll }),
      snapshot && AcademicClosuresCard && h(AcademicClosuresCard, { project, session, request, writable: canEdit, onInsertPrompt, onMutated: refreshAll })),
  );
}
