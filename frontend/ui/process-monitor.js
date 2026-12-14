import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";
import { EnvironmentChecks, useEnvironment } from "./environment-checks.js";

const React = react(),
  h = React.createElement;
const NullSvg = () => null;
const ShieldCheckSvg = iconsMod.ShieldCheckSvg || NullSvg;
const RefreshSvg = iconsMod.RefreshSvg || NullSvg;
const CloseXSvg = iconsMod.CloseXSvg || NullSvg;
const StopSvg = iconsMod.StopSvg || NullSvg;
const ActivityPulseSvg = iconsMod.ActivityPulseSvg || NullSvg;

const POOL_META = [
  ["turnsAndDags", "对话与工作流", "/lab"],
  ["subagentSwimlanes", "子智能体", "/agents"],
  ["jupyterKernels", "Jupyter 内核", "notebook"],
  ["terminals", "终端", "/hosts"],
  ["remoteVnc", "远程桌面", "/hosts"],
  ["slurmJobs", "Slurm 作业", "/hosts"],
  ["mcpPools", "MCP 服务", "/settings/connectors"],
];

function poolSummary(rows,issue) {
  if (issue) return "待刷新";
  const count=rows.filter(row=>row.status!=="authorized").length;
  if (count) return count+" 活跃";
  return rows.length ? "已授权" : "空闲";
}

function describePool(snapshot, [key, label, path]) {
  const items = snapshot.pools[key];
  const status = snapshot.poolStates?.[key];
  const issue = status?.issues?.[0]?.reason || (!Array.isArray(items) && "未返回状态");
  const rows = Array.isArray(items) ? items : [];
  return {key, label, path, rows, issue, summary:poolSummary(rows,issue)};
}

const taskStatus = {running:"运行中", ready:"已就绪", busy:"忙碌", authorized:"已授权", unknown:"待确认", queued:"排队中", pending:"等待中"};

function TaskLink({item,projectName,openSession}) {
  if (!openSession || !item.project || !(item.chat || projectName)) return null;
  return h(Button,{size:"sm",variant:"ghost",onClick:()=>openSession(item.project,item.chat || "")},
    item.chat?"查看对话":"切换到项目");
}

function TaskRow({item, pool, openSession, stop, busy, projectName}) {
  const [confirm, setConfirm] = React.useState(false);
  const name = item.label || item.id;
  return h("li", {className:"sciauto-task-detail"},
    h("div", {className:"min-w-0"},
      h("strong", null, name), projectName && h("span",null," · ",projectName),
      h("span", {className:"block text-muted-foreground"}, taskStatus[item.status] || item.status, " · ", item.id.slice(0,12))),
    confirm && stop ? h(React.Fragment, null,
      h("span", {role:"status"}, "停止此任务？"),
      h(Button, {size:"sm", variant:"ghost", onClick:()=>setConfirm(false)}, "取消"),
      h(Button, {size:"sm", variant:"outline", disabled:busy, onClick:()=>{ setConfirm(false); stop(pool,item); }}, "确认停止")
    ) : h(React.Fragment, null,
      h(TaskLink,{item,projectName,openSession}),
      stop && h("button", {type:"button", disabled:busy, "aria-label":"停止 "+name,
        className:"sciauto-icon-action sciauto-icon-action-danger", "data-sciauto-tip":"停止任务",
        onClick:()=>setConfirm(true)}, h(StopSvg, {className:"size-3.5"}))),
  );
}

function poolHeading({key,label,path,summary},openSurface) {
  return h(openSurface ? "button" : "div", {
    "data-monitor-pool":key,className:"sciauto-topo-tile sciauto-pool-link",
    ...(openSurface && {type:"button",onClick:()=>openSurface(path)}),
  }, h("span", null, label), h("span", null, summary, openSurface && " ›"));
}

function TaskPool({pool, openSurface, openSession, stop, busy, current, projects}) {
  const {key, rows, issue} = pool;
  const elsewhere = item=>item.project && item.project!==current;
  const title = poolHeading(pool,rows.some(elsewhere)?null:openSurface);
  const projectLabel=id=>projects.find(p=>p.id===id)?.title || id;
  if (!rows.length && !issue) return title;
  return h("div", {className:"sciauto-pool-section"}, title,
    issue && h("div", {className:"text-muted-foreground px-2 py-1"}, issue),
    rows.length > 0 && h("ul", null, rows.map(item=>h(TaskRow,{
      key:JSON.stringify([item.project,item.chat,item.jobId,item.id]), pool:key, item,
      projectName:elsewhere(item) ? projectLabel(item.project) : "",
      openSession, stop:item.canStop ? stop : null, busy,
    }))));
}

function TaskPools({snapshot, ...controls}) {
  const [all,setAll] = React.useState(false);
  const groups = POOL_META.map(meta=>describePool(snapshot,meta));
  const visible = groups.filter(group=>group.issue || group.rows.length);
  const idle = groups.filter(group=>!visible.includes(group));
  const render = pool=>h(TaskPool,{key:pool.key,pool,...controls});
  return h("section", {"aria-label":"7 类后台进程池",className:"space-y-1.5"},
    h("div", {className:"flex items-center justify-between gap-2"},
      h("strong",{className:"text-muted-foreground"}, visible.length ? "后台任务" : "暂无活跃任务"),
      idle.length > 0 && h(Button,{size:"sm",variant:"ghost","aria-expanded":all,onClick:()=>setAll(!all)},
        all ? "收起空闲分类" : "查看全部分类")),
    visible.map(render),
    all && h("div",{className:"sciauto-bento-2"},idle.map(render)));
}

function activeLabel(snapshot) {
  if (!snapshot) return "正在读取";
  return snapshot.totalActive == null ? "部分状态待确认" : "活跃 "+snapshot.totalActive;
}

export function ProcessMonitorTrigger({ totalActive = 0, safeMode = false, onClick }) {
  return h(
    Button,
    {
      type: "button",
      variant: totalActive > 0 || safeMode ? "secondary" : "ghost",
      size: totalActive > 0 || safeMode ? "sm" : "icon-sm",
      "data-process-monitor-trigger": "true",
      "aria-label": "运行状态与后台任务",
      "data-sciauto-tip": (safeMode ? "安全模式 · " : "") +
        (totalActive == null ? "部分任务状态待确认，点击查看" :  "运行状态 · 活跃 "+totalActive),
      onClick,
      className: totalActive > 0 || safeMode ? "h-7 gap-1 rounded-full px-2 text-xs font-medium" : "",
    },
    h(ShieldCheckSvg, { className: `size-3.5 shrink-0 ${safeMode ? "text-amber-500" : ""}`.trim() }),
    safeMode && h("span", { className: "text-[11px] text-amber-500" }, "安全"),
    totalActive > 0 &&
      h(
        "span",
        { className: "sciauto-badge-dot" },
        String(totalActive),
      ),
  );
}

export function ProcessMonitorModal({ open, project, projects=[], session, request, writable, onClose, onSummaryChange, onManageModels, onOpenSurface, onOpenSession }) {
  const [snapshot, setSnapshot] = React.useState(null);
  const [legacyEnvironment,showLegacyEnvironment]=React.useState(false);
  const environment=useEnvironment(request,project?.id || "",open && !onOpenSurface && legacyEnvironment);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");

  const [feedback,setFeedback] = React.useState(null);
  const generation = React.useRef(0);
  const refresh = React.useCallback(async () => {
    if (!request) return;
    const id = ++generation.current;
    setBusy(true);
    setError("");
    try {
      const next = await request("lab-resources", {
        project: project?.id || "", op: "r16-process-monitor", args: { action: "snapshot" },
      });
      if (!next?.pools || typeof next.pools !== "object") throw Error("未收到后台任务状态");
      if (id === generation.current) setSnapshot(next);
    } catch (err) {
      if (id === generation.current) {
        setSnapshot(null);
        setError(err?.message || "读取后台进程失败");
      }
    } finally {
      if (id === generation.current) setBusy(false);
    }
  }, [project?.id, request]);

  React.useEffect(() => {
    setSnapshot(null);
    showLegacyEnvironment(false);
    setFeedback(null);
    if (open) refresh();
    return () => { ++generation.current; };
  }, [open, refresh]);

  React.useEffect(() => {
    if (open && (snapshot || error)) onSummaryChange?.({
      totalActive: snapshot?.totalActive ?? null,
      safeMode: Boolean(snapshot?.safeMode),
    });
  }, [snapshot, error]);

  React.useEffect(() => {
    if (!open || typeof window === "undefined") return;
    function onKey(e) {
      if (e.key === "Escape") {
        e.preventDefault?.();
        onClose?.();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  async function stopItem(poolKey, item) {
    if (!request || busy || !item.canStop || !writable) return;
    const ticket = ++generation.current;
    setFeedback(null);
    setBusy(true);
    setError("");
    try {
      const result = await request("lab-resources", {
        project: item.project || project?.id || "",
        op: "r16-process-monitor",
        args: {
          action: "stop",
          pool: poolKey,
          itemId: item.id,
          project: item.project || project?.id || "",
          chat: item.chat || (item.project === project?.id ? session?.id : "") || "",
          jobId: item.jobId || "",
        },
      });
      if (ticket !== generation.current) return;
      if (!result?.ok || result.requested!==item.id || result.pool!==poolKey) throw Error(result?.error || "未能确认停止请求");
      setFeedback({text:"已请求停止 "+(item.label || item.id)});
      await refresh();
    } catch (err) {
      if (ticket !== generation.current) return;
      setFeedback({error:true,text:err?.message || "停止后台项目失败"});
      setBusy(false);
    }
  }

  const leave = action => action && ((...args) => {onClose?.(); action(...args);});

  return h(
    "div",
    {
      role: "dialog",
      "aria-modal": "true",
      "aria-label": "运行状态",
      "data-process-monitor-modal": "true",
      className: "sciauto-modal-backdrop fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-[2px]",
      onClick: (e) => {
        if (e.target === e.currentTarget) onClose?.();
      },
    },
    h(
      "div",
      {
        className:
          "sciauto-modal-panel flex max-h-[85vh] w-[min(46rem,calc(100vw-2rem))] flex-col overflow-hidden rounded-2xl border bg-popover text-xs text-popover-foreground shadow-2xl",
        style: { maxWidth: "48rem" },
      },
      h(
        "header",
        { className: "flex items-center justify-between gap-2 border-b px-4 py-2.5" },
        h(
          "div",
          { className: "flex flex-wrap items-center gap-2" },
          h("span", { className: "sciauto-icon-badge" }, h(ActivityPulseSvg, { className: "size-3.5" })),
          h("h2", { className: "text-sm font-semibold text-foreground" }, "运行状态"),
          h("span", { className: "sciauto-chip font-mono tabular-nums" }, error ? "读取失败" : activeLabel(snapshot)),
          snapshot?.safeMode &&
            h(
              "span",
              { className: "rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] text-amber-600 dark:text-amber-300" },
              "安全模式",
            ),
        ),
        h(
          "div",
          { className: "flex items-center gap-1" },
          h(
            "button",
            {
              type: "button",
              disabled: busy,
              "aria-label": "刷新运行状态",
              "data-sciauto-tip": busy ? "刷新中…" : "刷新运行状态",
              onClick: () => { setFeedback(null); refresh(); },
              className: "sciauto-icon-action",
            },
            h(RefreshSvg, { className: "size-3.5" }),
          ),
          h(
            "button",
            {
              type: "button",
              "aria-label": "关闭进程监控",
              "data-sciauto-tip": "关闭 (Esc)",
              onClick: onClose,
              className: "sciauto-icon-action",
            },
            h(CloseXSvg, { className: "size-3.5" }),
          ),
        ),
      ),
      h(
        "div",
        { className: "min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5" },
        feedback && h("p",{role:feedback.error?"alert":"status",className:feedback.error?"sciauto-banner-error":"text-muted-foreground"},feedback.text),
        error && h("div", { role:"alert", className:"sciauto-banner-error rounded-lg px-3 py-1.5" }, error,
          h(Button,{size:"sm",variant:"ghost",onClick:refresh},"重试")),
        snapshot && h(TaskPools, {
          key:project?.id, current:project?.id, projects, snapshot, busy, stop:writable ? stopItem : null,
          openSession:leave(onOpenSession), openSurface:leave(onOpenSurface),
        }),
        h("div",{className:"flex items-center justify-between gap-2 border-t pt-2"},
          h("span",{className:"text-muted-foreground"},"运行环境与依赖"),
          h(Button,{size:"sm",variant:"outline","data-open-environment":"true",
            onClick:()=>onOpenSurface ? leave(onOpenSurface)("/settings/environment") : showLegacyEnvironment(v=>!v)},
            legacyEnvironment ? "收起" : "环境管理")),
        !onOpenSurface && legacyEnvironment && h(EnvironmentChecks,{key:project?.id,environment,writable,onManageModels:leave(onManageModels)}),
      ),
    ),
  );
}
