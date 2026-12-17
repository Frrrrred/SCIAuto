import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { CheckSvg, ShieldCheckSvg, TargetSvg } from "./sciauto-icons.js";
import { taskStatusLabel } from "../api/turn-submit.js";
import { taskState } from "../store/task-state.js";
import { draftKey } from "../store/draft-store.js";

const React = react(),
  h = React.createElement;

// The workbench owns pending actions, even while the user changes workspaces.
// Keep UI state off the server's goal object and out of serialized requests.
const goalScope = Symbol("goalScope");

function useActionScope(project, session) {
  const [, redraw] = React.useReducer(n => n + 1, 0);
  const scope = React.useMemo(() => ({ pending:new Map(), redraw }), [project, session?.id]);
  React.useLayoutEffect(() => () => scope.pending.clear(), [scope]);
  return scope;
}

export function useSessionGoals(project, session) {
  const scope = useActionScope(project, session);
  return React.useMemo(() => Array.isArray(session?.goals)
    ? session.goals.map(goal => ({...goal, [goalScope]:scope})) : [], [session?.goals, scope]);
}

export function GoalControls({ goal, project, session, writable, request, onRefreshSession }) {
  const standalone = useActionScope(project, session);
  const {pending, redraw} = goal[goalScope] || standalone;
  const feedback = pending.get(goal.id)?.action;
  const allowed = writable && project && session?.project === project && session.id && goal.id &&
    Array.isArray(goal.availableActions) ? goal.availableActions : [];
  const canResume = allowed.includes("resume") &&
    (["ready","resume"].includes(goal.status) || (goal.status === "failed" && goal.retryExport === true));
  const canStop = allowed.includes("stop") && ["running","ready"].includes(goal.status);
  const uncertain = feedback === "unconfirmed";

  async function run(action) {
    if (pending.has(goal.id) || (action === "stop" ? !canStop : !canResume)) return;
    const ticket = {action};
    pending.set(goal.id, ticket);
    redraw();
    try {
      const reply = await request(action + "-goal", {project, chat:session.id, goal:goal.id});
      if (pending.get(goal.id) !== ticket) return;
      if (reply?.ok === false || reply?.id !== goal.id || !inSession(reply,project,session.id) ||
          (action === "resume" && reply.status !== "accepted"))
        throw Error("目标回执不匹配");
      await onRefreshSession?.();
      if (pending.get(goal.id) === ticket) pending.delete(goal.id);
    } catch {
      if (pending.get(goal.id) === ticket) ticket.action = "unconfirmed";
    } finally {
      redraw();
    }
  }
  return h("div", { className:"flex flex-wrap items-center gap-1" },
    h("span", { className:"sciauto-host-tag" }, taskStatusLabel(goal.status)),
    uncertain && h("span", { role:"alert" }, "未确认操作结果，请刷新目标状态。"),
    (uncertain || goal.status === "unknown") && onRefreshSession &&
      h(Button, { size:"sm", variant:"outline", onClick:async () => {
        const ticket = pending.get(goal.id);
        try {
          await onRefreshSession();
          if (ticket?.action === "unconfirmed" && pending.get(goal.id) === ticket) pending.delete(goal.id);
        } catch {
          if (!pending.has(goal.id)) pending.set(goal.id,{action:"unconfirmed"});
        }
        redraw();
      } }, "刷新目标状态"),
    canResume && !uncertain && h(Button, {size:"sm", variant:"secondary", disabled:Boolean(feedback),
      onClick:() => run("resume")}, feedback === "resume" ? "正在提交…" :
      goal.retryExport ? "重试导出" : goal.status === "ready" ? "启动目标" : "继续执行"),
    canStop && !uncertain && h(Button, {size:"sm", variant:"outline", disabled:Boolean(feedback),
      onClick:() => run("stop")}, feedback === "stop" ? "正在请求停止…" : "停止目标"));
}

function inSession(row, project, chat) {
  return (!Object.hasOwn(row,"project") || row.project === project) && (!Object.hasOwn(row,"chat") || row.chat === chat);
}

const revocable = item => item?.status === "allowed" || item?.status === "running";
const permissionScope = Symbol("permissionScope");
const actionKey = item => JSON.stringify([item.id,item.revision]);

function validToolCall(item) {
  if (![item?.id,item?.tool,item?.job,item?.input].every(hasText) ||
      !Number.isSafeInteger(item.revision) || item.revision < 0 || !Number.isFinite(item.expires)) return false;
  // The backend applies expires only to pending decisions. Running grants can still be revoked.
  if (!revocable(item) && (item.status !== "pending" || item.expires * 1000 <= Date.now())) return false;
  try {
    const input = JSON.parse(item.input);
    return input !== null && typeof input === "object" && !Array.isArray(input);
  } catch { return false; }
}

export function pendingToolCalls(permissions, scope) {
  const {calls, tools, pending} = permissions || {};
  if (!Array.isArray(calls)) {
    // Legacy display-only previews cannot establish a current authorization.
    return Array.isArray(pending) ? pending.filter(Boolean).map(row => ({...row, actionable:false})) : [];
  }
  const ids = new Set(), duplicate = new Set();
  for (const call of calls) {
    if (ids.has(call?.id)) duplicate.add(call?.id);
    ids.add(call?.id);
  }
  return calls.filter(row => row?.status === "pending" || (scope && revocable(row))).map(row => ({
    ...row, [permissionScope]:scope, label:tools?.[row.tool] || row.tool,
    actionable:!duplicate.has(row.id) && validToolCall(row) && (!scope || inSession(row,scope.project,scope.chat)),
  }));
}

export function useSessionTools(project,session) {
  const scope = useActionScope(project,session);
  const [clock, expire] = React.useReducer(n => n+1,0);
  const tools = React.useMemo(() => pendingToolCalls(session?.toolPermissions,
    {...scope,project,chat:session?.id}), [scope,session?.toolPermissions,clock]);
  React.useLayoutEffect(() => {
    const keys = new Set(tools.map(actionKey));
    for (const key of scope.pending.keys()) if (!keys.has(key)) scope.pending.delete(key);
    const deadline = tools.reduce((end,row) => row.actionable && row.status === "pending" ?
      Math.min(end,row.expires * 1000) : end, Infinity);
    if (!Number.isFinite(deadline)) return;
    const timer = setTimeout(expire,Math.max(0,Math.min(2147483647,Math.ceil(deadline-Date.now()))));
    timer?.unref?.();
    return () => clearTimeout(timer);
  },[scope,tools]);
  return {tools, pendingToolsCount:tools.filter(item => !revocable(item) && (item.actionable || !item[permissionScope])).length};
}

function sameRequest(row, item) {
  return row && ["id","tool","job","input","expires"].every(key => row[key] === item[key]);
}

export function toolAnswer({store, request, ownsSelection, loadSession, project, chat}) {
  const matches = state => project && chat && ownsSelection() && state.activeProject?.id === project &&
    ["owner","editor"].includes(state.activeProject.role) && state.session?.project === project && state.session.id === chat;
  if (!matches(store.getSnapshot())) return null;
  return async (item, decision) => {
    const state = store.getSnapshot();
    const rows = state.session?.toolPermissions?.calls?.filter(row => row?.id === item.id);
    if (!matches(state) || rows?.length !== 1 || !sameRequest(rows[0],item) ||
        !inSession(rows[0],project,chat) || rows[0].revision !== item.revision || !validToolCall(rows[0]) ||
        !(revocable(rows[0]) ? decision === "revoke" : ["allow","deny"].includes(decision)))
      throw Error("授权请求已变化");
    const reply = await request("answer-tool", {project, chat, requestId:item.id, decision, revision:item.revision});
    if (!matches(store.getSnapshot())) return;
    const updated = reply?.calls?.filter(row => row?.id === item.id);
    if (reply?.ok === false || updated?.length !== 1 || !sameRequest(updated[0],item) ||
        !inSession(reply,project,chat) || !inSession(updated[0],project,chat) ||
        updated[0].revision !== item.revision + 1 || updated[0].status !== ({allow:"allowed",deny:"denied",revoke:"revoked"})[decision])
      throw Error("授权回执不一致");
    await loadSession(project,chat);
  };
}

function PermissionRequest({item, onAnswer, onRefresh}) {
  const standalone = useActionScope();
  const {pending,redraw} = item[permissionScope] || standalone;
  const key = actionKey(item);
  const feedback = pending.get(key);
  const unknown = feedback === "unconfirmed";
  const active = revocable(item);
  async function choose(decision) {
    if (pending.has(key) || !item.actionable || !onAnswer) return;
    pending.set(key,"pending");
    redraw();
    try {
      await onAnswer(item, decision);
      if (pending.has(key)) pending.set(key,"answered");
    } catch {
      if (pending.has(key)) pending.set(key,"unconfirmed");
    } finally { redraw(); }
  }
  return h("div", { [active ? "data-active-grant" : "data-permission-request"]:item.id, className:"space-y-2 rounded-xl border bg-background/80 p-2.5" },
    h("strong", {className:"font-mono text-foreground"}, item.label || item.tool || "工具请求"),
    active && h("p",null,item.status === "running" ? "运行中" : "已授权"," · 撤回无法撤销已执行的操作。"),
    item.summary && h("p", {className:"text-[11px] text-muted-foreground"}, item.summary),
    hasText(item.input) && h("pre", {tabIndex:0,className:"max-h-36 overflow-auto whitespace-pre-wrap break-all"}, item.input),
    unknown && h("span",{role:"alert"},"未确认授权结果，请先刷新核对。"),
    !item.actionable && h("span",{role:"status"},"请求信息不完整或已过期。"),
    (unknown || !item.actionable || feedback === "answered") && feedback !== "pending" && onRefresh &&
      h(Button,{size:"sm",variant:"outline",onClick:async()=>{
        if (pending.get(key) === "pending") return;
        pending.set(key,"pending");redraw();
        try { await onRefresh(); pending.delete(key); }
        catch { if (pending.has(key)) pending.set(key,"unconfirmed"); }
        redraw();
      }},"刷新授权状态"),
    item.actionable && onAnswer && !unknown && feedback !== "answered" && (active ?
      h(Button,{size:"sm",variant:"outline",disabled:Boolean(feedback),onClick:()=>choose("revoke")},"撤回本次授权") :
      h("div", {className:"flex items-center gap-1.5"},
        h(Button,{size:"sm",variant:"default",disabled:Boolean(feedback),onClick:()=>choose("allow")},"允许本次"),
        h(Button,{size:"sm",variant:"ghost",disabled:Boolean(feedback),onClick:()=>choose("deny")},"拒绝"))));
}

export function ToolPermissionGateCard({ pendingTools = [], onAnswer, onRefresh }) {
  if (!Array.isArray(pendingTools) || pendingTools.length === 0) return null;
  return h("section", { "data-tool-permission-card":"true", className:"sciauto-rail-card space-y-2 border-amber-500/40 text-xs" },
    h("div", { className:"flex items-center gap-1.5" },
      h(ShieldCheckSvg, { className:"size-3.5 text-amber-500" }), h("strong", { className:"text-foreground" },
        pendingTools.some(revocable) ? "工具授权" : "待授权操作")),
    pendingTools.map((item,index) => h(PermissionRequest,{key:JSON.stringify([item.id,item.revision,item.actionable ? "" : index]),
      item,onAnswer,onRefresh})));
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

export function useSessionStatus({ session, activeProject, railSnap, routeState, outgoing }) {
  const [dismissed, setDismissed] = React.useState({});
  const key = draftKey(activeProject?.id, session?.id);
  const dismissBootstrap = () => setDismissed(prev => ({ ...prev, [key]: true }));
  const messages = Array.isArray(session?.messages) ? session.messages : [];
  const goals = useSessionGoals(activeProject?.id, session);
  const inlineWfs = Array.isArray(railSnap?.evolution?.inlineWorkflows) ? railSnap.evolution.inlineWorkflows : [];
  const {tools:pendingTools,pendingToolsCount} = useSessionTools(activeProject?.id,session);
  const turnDecision = session?.turnDecision || null;
  const handoffBoot = session?.handoffBootstrap && !dismissed[key] ? session.handoffBootstrap : null;
  const phase = taskState(session).status;
  const livePreview = phase !== "unknown" && session?.active && session?.preview ? session.preview : null;
  const gatedWfCount = inlineWfs.reduce((acc, w) => acc + (Array.isArray(w.gatedNodes) ? w.gatedNodes.length : w.status === "awaiting_human_gate" ? 1 : 0), 0);
  const staleWfCount = inlineWfs.reduce((acc, w) => acc + (Array.isArray(w.staleNodes) ? w.staleNodes.length : 0), 0);
  const isPlanReady = session?.options?.mode === "plan" && turnDecision?.kind === "proceed" && !session.active;
  const recentToolErrors = (Array.isArray(messages.at(-1)?.tools) ? messages.at(-1).tools : []).filter((t) => String(t?.value || t?.result || "").includes('"ok": false') || t?.isError).length;
  const circuitTripped = Boolean(session?.preview?.circuitBreaker?.tripped || session?.circuitBreaker?.tripped) || recentToolErrors >= 3;
  const reviewPendingCount = (railSnap?.evolution?.microCandidates?.length || 0) + (railSnap?.memory?.hypothesisProposals?.length || 0);
  const isHomeEmpty = routeState.surface === "/" && !outgoing?.[key] && messages.length === 0 && goals.length === 0 && phase === "idle" && !session?.pendingTurn && !handoffBoot && gatedWfCount === 0 && pendingTools.length === 0 && !turnDecision && !isPlanReady && !circuitTripped;
  return { messages, goals, pendingTools, pendingToolsCount, turnDecision, handoffBoot, dismissBootstrap, livePreview,
    gatedWfCount, staleWfCount, isPlanReady, recentToolErrors, circuitTripped, reviewPendingCount, isHomeEmpty };
}
