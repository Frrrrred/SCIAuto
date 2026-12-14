import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { RewindSvg } from "./sciauto-icons.js";
import { StudioSelect } from "./studio-primitives.js";

const R = react(), h = R.createElement;
const modes = {
  full_atomic: "全部回退（对话与文件）",
  artifacts_only: "仅恢复文件与成果",
  chat_only: "仅回退对话",
};
const text = v => typeof v === "string" && !!v.trim();
const paths = v => Array.isArray(v) && v.every(text);
const samePaths = (actual, expected) => Array.isArray(actual) && actual.length === expected.length &&
  actual.every((path, i) => path === expected[i]);
const count = v => Number.isSafeInteger(v) && v >= 0;
const checkpoint = (cp, chat) => text(cp?.id) && cp.chatId === chat && text(cp.turnId) && count(cp.fileCount);
const action = (label, onClick, disabled = false) =>
  h(Button, { type:"button", size:"sm", variant:"secondary", onClick, disabled }, label);

function checkList(data, chat) {
  if (!Array.isArray(data?.checkpoints) || !data.checkpoints.every(c => checkpoint(c, chat)) ||
      !Array.isArray(data.forks) || !data.forks.every(f => text(f?.id) && count(f.turnCount) && count(f.fileCount)))
    throw Error("检查点列表不完整或会话不匹配");
  return data;
}

function checkPreview(p, chat, id, mode) {
  if (p?.checkpointId !== id || p.chatId !== chat || p.mode !== mode) throw Error("预演目标不匹配");
  if (p.applicable !== true) throw Error(p.componentStatus || "此范围暂不可回退");
  if (p.chatAffected !== (mode !== "artifacts_only") || p.artifactsAffected !== (mode !== "chat_only"))
    throw Error("预演范围不匹配");
  checkImpact(p);
  if (outsideScope(p)) throw Error("预演结果超出所选范围");
  return p;
}

function outsideScope(p) {
  if (!p.chatAffected && p.turnsToHide.length) return true;
  if (p.mode !== "full_atomic" && p.harnessStateAffected) return true;
  return !p.artifactsAffected && (p.filesToRestore.length || p.filesToRemove.length || p.notebooksAffected || p.figuresAffected);
}

function checkImpact(p) {
  if (!text(p.confirmation) || ![p.filesToRestore,p.filesToRemove,p.skippedBlindLockedFiles,p.turnsToHide].every(paths)
      || !Array.isArray(p.irreversibleExternalEffects) || !count(p.notebooksAffected) || !count(p.figuresAffected)
      || typeof p.harnessStateAffected !== "boolean") throw Error("预演内容不完整，请重新预演");
}

function checkReceipt(r, p) {
  if (r?.activeChat !== p.chatId || r.checkpointId !== p.checkpointId || r.mode !== p.mode || !text(r.forkId)
      || !samePaths(r.restoredFiles, p.filesToRestore) || !samePaths(r.removedFiles, p.filesToRemove)
      || !Array.isArray(r.cleanupPending))
    throw Error("无法核实回退回执，请核对项目状态后重新预演");
  return r;
}

function Changes({ p }) {
  const details = (name, items) => items.length > 0 && h("details", null,
    h("summary", null, name + " " + items.length), h("pre", { className:"whitespace-pre-wrap break-all" }, items.join("\n")));
  return h(R.Fragment, null,
    details("恢复文件", p.filesToRestore), details("移除文件", p.filesToRemove),
    details("跳过盲法锁定文件", p.skippedBlindLockedFiles),
    details("不可撤销的外部操作", p.irreversibleExternalEffects.map(e => e?.description || e?.kind || JSON.stringify(e))));
}

function Impact({ plan:p, submit }) {
  return h("div", { className:"space-y-1.5 rounded-xl border bg-background p-2.5" },
    h("p", { className:"font-medium text-foreground" }, "预演 · " + modes[p.mode]),
    p.filesOnly && h("p", null, p.componentStatus),
    p.chatAffected && h("p", null, "隐藏 " + p.turnsToHide.length + " 轮对话"),
    p.artifactsAffected && !p.filesOnly && h("p", null, "笔记本 " + p.notebooksAffected + " · 图件 " + p.figuresAffected),
    p.harnessStateAffected && h("p", null, "同步恢复研究契约"),
    h(Changes, { p }),
    submit && action("确认执行原子回退", submit));
}

function Branches({ project, forks }) {
  return forks.length > 0 && h("details", null, h("summary", null, "回退前的探索分支 · " + forks.length),
    forks.map(f => h("p", { key:f.id, className:"mt-1" },
      [f.createdAt, f.filesOnly ? "仅文件" : modes[f.mode], f.targetCheckpointId?.slice(0,8),
        f.fileCount + " 个文件", f.turnCount + " 轮"].filter(Boolean).join(" · "),
      f.abandonedChat && h("a", { className:"underline", href:"/project/" + encodeURIComponent(project) +
        "/chat/" + encodeURIComponent(f.abandonedChat) }, " 查看原对话"))));
}

function targetId(rows, targetTurn, created) {
  if (created && !rows.some(c => c.id === created)) throw Error("新检查点尚未出现在列表，请重新加载");
  if (!targetTurn || created) return created;
  const matches = rows.filter(c => c.turnId === targetTurn);
  if (matches.length !== 1) throw Error(matches.length ? "本轮有多个快照，请手动选择" : "本轮没有匹配的快照，请手动选择");
  return matches[0].id;
}

async function preview(ctx, id, mode) {
  const { guard, update, rpc, current, chat } = ctx;
  if (!guard.live || guard.locked) return;
  const seq = ++guard.seq;
  update({ id, mode, plan:null, error:"", pending:!!id, notice:"" });
  if (!id) return;
  try {
    const p = await rpc("preview", { checkpointId:id, mode });
    if (current(seq)) update({ pending:false, plan:checkPreview(p, chat, id, mode), seq });
  } catch (err) {
    if (current(seq)) update({ pending:false, error:err.message });
  }
}

// A confirmed write and its follow-up reads have independent outcomes.
async function refresh(ctx, receipt, created, turn) {
  const { guard, current, update, rpc, chat, onRewound, mode } = ctx;
  const seq = ++guard.seq;
  guard.locked = true;
  update({ busy:true, pending:false, list:null, id:"", plan:null, error:"", receipt, created, turn });
  try {
    if (receipt) await onRewound?.(receipt);
    if (!current(seq)) return;
    update({ receipt:null });
    const list = checkList(await rpc("list", { summaryOnly:true }), chat);
    if (!current(seq)) return;
    guard.locked = false;
    update({ list, busy:false, created:null });
    const id = targetId(list.checkpoints, turn, created);
    if (id) await preview(ctx, id, mode);
  } catch (err) {
    if (current(seq)) {
      guard.locked = false;
      update({ busy:false, error:err.message });
    }
  }
}

async function restore(ctx, seq) {
  const { checkpointId, mode, confirmation } = ctx.plan;
  const result = await ctx.rpc("apply", { checkpointId, mode, confirmation, reason:"桌面时间旅行回退" });
  const r = checkReceipt(result, ctx.plan);
  // Only the host that still owns this session may refresh it after the panel closes.
  if (!ctx.current(seq)) return ctx.onDetached?.(r);
  ctx.update({ notice:"已回退 · 恢复 " + r.restoredFiles.length + " 个文件 · 移除 " + r.removedFiles.length +
    " 个文件" + (r.cleanupPending.length ? " · 尚有清理任务，重开项目后重试清理" : "") });
  return refresh(ctx, r);
}

async function create(ctx, seq) {
  const result = await ctx.rpc("checkpoint", { label:ctx.label.trim(), summaryOnly:true });
  if (!ctx.current(seq)) return;
  if (!checkpoint(result?.checkpoint, ctx.chat)) throw Error("无法核实新快照回执，请核对快照列表");
  ctx.update({ notice:"快照已创建", label:"" });
  return refresh(ctx, null, result.checkpoint.id);
}

async function write(ctx, operation) {
  const { guard, update } = ctx;
  if (!guard.live || guard.locked || !ctx.canSave) return;
  if (operation === restore && !ctx.current(ctx.seq)) return;
  guard.locked = true;
  const seq = ++guard.seq;
  update({ busy:true, pending:false, plan:null, error:"", notice:"" });
  try {
    await operation(ctx, seq);
  } catch (err) {
    if (ctx.current(seq)) {
      guard.locked = false;
      update({ busy:false, error:err.message });
    }
  }
}

function useHistory(props) {
  const [state, set] = R.useState({ mode:"full_atomic", label:"" });
  const guard = R.useRef({ seq:0, locked:false, live:false }).current;
  const { project, chat, request, target } = props;
  const ctx = { ...props, ...state, guard,
    update:patch => set(old => ({ ...old, ...patch })),
    current:seq => guard.live && seq === guard.seq,
    rpc:(op,args) => request("lab-resources", { project, op:"r12-rewind-" + op, args:{ chat, ...args } }),
  };
  R.useLayoutEffect(() => {
    guard.live = true;
    refresh(ctx, null, null, target?.turn);
    return () => { guard.live = false; ++guard.seq; };
  }, [target]);
  return ctx;
}

function NewCheckpoint({ ctx }) {
  return h("div", { className:"flex items-center gap-1.5" },
    h(RewindSvg, { className:"size-3.5" }),
    h("input", { "aria-label":"检查点备注名称", placeholder:"快照备注（可选）", value:ctx.label, disabled:!!ctx.busy,
      onChange:e => ctx.update({ label:e.target.value }), className:"min-w-0 flex-1 text-xs" }),
    action("新建快照", () => write(ctx,create), !!ctx.busy || !ctx.list));
}

function Choices({ ctx:s }) {
  const rows = s.list.checkpoints;
  if (!rows.length) return h("p", null, "本会话还没有快照");
  const select = (name, value, change, options) => h(StudioSelect, { "aria-label":name, value, className:"w-full text-xs",
    disabled:!!s.busy, onChange:e => change(e.target.value) }, options.map(([id, label]) => h("option", { key:id, value:id }, label)));
  return h(R.Fragment, null,
    select("选择要恢复的时间点快照", s.id, id => preview(s,id,s.mode),
      [["", "选择检查点（共 " + rows.length + " 个）"], ...rows.map(c => [c.id,
        [c.label || "快照", c.createdAt, c.fileCount + " 文件", c.id.slice(0,8)].filter(Boolean).join(" · ")])]),
    s.id && select("选择原子回退范围", s.mode, m => preview(s,s.id,m), Object.entries(modes)),
    s.id && s.error && action("重新预演", () => preview(s,s.id,s.mode)));
}

function Feedback({ ctx:s }) {
  return h(R.Fragment, null,
    s.notice && h("p", { role:"status" }, s.notice),
    s.error && h("p", { role:"alert", className:"text-destructive" }, s.error),
    !s.list && !s.busy && action(s.receipt ? "重新刷新" : "重新加载检查点", () => refresh(s,s.receipt,s.created,s.turn)),
    (s.busy || s.pending) && h("p", { role:"status" }, s.pending ? "正在预演…" : "正在处理快照…"));
}

function HistoryPanel(props) {
  const ctx = useHistory(props);
  return h("section", { "aria-label":"CAS 时间旅行检查点", "data-rewind-drawer":"true", className:"space-y-2 text-xs" },
    ctx.canSave && h(NewCheckpoint, { ctx }),
    h(Feedback, { ctx }),
    ctx.list && h(Choices, { ctx }),
    ctx.plan && ctx.filesBusy && ctx.plan.artifactsAffected
      ? h("p", { role:"alert" }, "请先返回文件页处理未保存的草稿或等待文件操作完成，再重新预演。")
      : ctx.plan && h(Impact, { plan:ctx.plan, submit:ctx.canSave && (() => write(ctx,restore)) }),
    ctx.list && h(Branches, { project:ctx.project, forks:ctx.list.forks }));
}

export function TimeTravelDrawer(props) {
  const { project, chat, canSave } = props;
  if (!project || !chat) return h("p", { role:"status" }, "请先选择需要查看历史的会话");
  return h(HistoryPanel, { ...props, key:JSON.stringify([project,chat,!!canSave]) });
}
