import { n as react } from "./sciauto-jsx-runtime.js";

const h = react().createElement;

// Goal checkpoints also contain model decisions, tool arguments and local paths.
// Only translate known event kinds. Receipt details never enter this view.
const stages = new Map(Object.entries({
  "开始":"目标已启动", "恢复":"目标已恢复", "请求":"已登记模型请求", "模型返回":"模型已返回",
  "计划":"计划已生成", "计划未通过":"计划未通过校验", "并行波次派发":"并行任务已派发",
  "工具派发":"工具已派发", "工具":"工具已返回", "工具结束":"工具执行结束",
  "无法继续":"无法继续", "用户停止":"已请求停止", "额度耗尽":"本轮额度已用尽",
  "分支中止":"分支已中止", "中止":"执行中止", "复现包发布失败":"复现包发布失败", "完成":"目标已完成",
}));

export function GoalActivity({goal}) {
  if (!Array.isArray(goal.events)) return null;
  const recent = [];
  for (let i=goal.events.length-1; i>=0 && recent.length<4; i--) {
    const {kind,sequence} = goal.events[i] || {};
    const label = stages.get(kind);
    if (label && Number.isSafeInteger(sequence) && sequence>0)
      recent.unshift(h("li",{key:i,className:"sciauto-host-tag"},`#${sequence} ${label}`));
  }
  if (!recent.length) return null;
  return h("ol",{"aria-label":"最近目标进度","aria-live":"polite","data-goal-activity":"true",
    className:"flex flex-wrap items-center gap-1.5 text-xs"},recent);
}

const noteStates = new Map(Object.entries({
  waiting:"等待下一次模型请求", bound:"已绑定模型请求", withdrawn:"已撤回", unused:"任务已结束，本条未使用",
}));

function knownNote(note) {
  return typeof note.intent === "string" && note.intent && typeof note.text === "string" && noteStates.has(note.state);
}

function noteList(session) {
  if (!Array.isArray(session?.supplements)) return [];
  const job = session.active ? session.stopId : session.messages?.at(-1)?.turn;
  if (!job) return [];
  return session.supplements.filter(note => note?.job === job && knownNote(note));
}

function message(key, prompt, status) {
  return h("article",{key,className:"sciauto-msg-user space-y-1.5","data-special-prompt":"true"},
    h("div",{className:"whitespace-pre-wrap break-words"},prompt),
    h("div",{className:"text-xs text-muted-foreground",role:"status"},status));
}

function pendingGoal(entry, session) {
  if (entry.goal && session?.goals?.some(goal => goal.id === entry.goal)) return null;
  return message(entry.intent,entry.prompt,entry.accepted ? "目标已受理" : "正在提交目标…");
}

function pendingSupplement(entry, session, notes) {
  if (!entry.job || session?.stopId !== entry.job || notes.some(note => note.intent === entry.intent)) return null;
  return message(entry.intent,entry.prompt,entry.accepted ? "补充要求已受理" : "正在提交补充要求…");
}

function pendingMessage(entry, session, project, notes) {
  if (entry?.project !== project || entry.chat !== (session?.id || "")) return null;
  if (entry.kind === "goal") return pendingGoal(entry,session);
  if (entry.kind === "supplement") return pendingSupplement(entry,session,notes);
  return null;
}

export function SpecialTurnEcho({outgoing, session, project}) {
  if (!project || (session && session.project !== project)) return null;
  const notes = noteList(session);
  const pending = pendingMessage(outgoing,session,project,notes);
  if (!pending && !notes.length) return null;
  return h("div",{className:"space-y-2"},
    notes.map(note => message(note.intent,note.state === "withdrawn" ? "" : note.text,"补充要求 · "+noteStates.get(note.state))),
    pending);
}
