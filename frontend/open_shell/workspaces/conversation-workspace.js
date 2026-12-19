// Primary Workspace 1: Editorial Research Conversation Stream + Worked-Through Step Timeline + Deliverable Cards + Context Handoff Inspector.
import { n as react, ErrorBoundary } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { DagTopologyGraph, InlineWorkflowsPanel } from "./sciauto-dag-workflow.js";
import { GitForkSvg, SparklesSvg, RefreshSvg, EditPenSvg, RelayWindowSvg, DownloadSvg,
  AgentKnotSvg, ChevronDownSvg, ChevronRightSvg, SearchLensSvg, GlobeSvg, TerminalSvg, ChartSvg,
  BookSvg, CopyCloneSvg, RewindSvg } from "./sciauto-icons.js";
import { triggerBlobDownload } from "../api/rpc-client.js";
import { ProjectFilesInspector } from "../components/files-workstation.js";
import { MemberMetrics, TeamFeedback } from "../components/team-performance.js";
import { ModelComparison } from "../components/model-visual.js";
import { ChatArchive } from "../components/chat-archive.js";
import { renderMarkdownBlocks } from "../components/streaming-markdown.js";
import { CollapsibleThinkingCard } from "../../ui/prose-craft.js";
import { humanizeToolName } from "../../ui/live-execution-hud.js";
import { GoalActivity, SpecialTurnEcho } from "../components/goal-activity.js";
import { LiveTurn } from "../components/live-turn.js";
import { networkReceipt, networkDetails } from "../components/network-receipt.js";
import { taskState } from "../store/task-state.js";
import { extractTurnArtifacts, ArtifactInlineCard } from "../../ui/generative-artifacts.js";
import { PierreSplitDiffReviewer, OpenSessionChangesSummaryBar } from "../../ui/split-diff-reviewer.js";
import { AnimatedHeroEmblem, RadialContextMeter, IllustratedStarterDeck } from "../components/visual-graphics.js";
import { computeContextBreakdown } from "../store/workbench-store.js";
import { GoalControls, ToolPermissionGateCard, AskQuestionDecisionCard, PlanProceedGateCard } from "../gates/plan-and-decision-gate.js";
import { CircuitBreakerGateCard } from "../gates/circuit-breaker-gate.js";

const React = react(),
  h = React.createElement;

function MemorySources({message}) {
  const {memorySources:items, memorySourceStatus:status}=message;
  if (!Array.isArray(items) || !items.length) return null;
  return h("details", {"data-memory-sources":"true",className:"text-xs text-muted-foreground"},
    h("summary", {className:"cursor-pointer"}, "工程记忆 · "+items.length+" 项"),
    items.map((note,i)=>{
      const source=status?.[i];
      const label=source?.filename===note.filename && source?.injectedVersion===note.version && source?.label;
      return h("p",{key:note.filename,className:"break-words py-1"},
        note.title," · ",h("code",{title:note.version},note.version?.slice(0,8)),label && " · "+label);
    }));
}

function studioTimeGreeting() {
  const hr = new Date().getHours();
  if (hr >= 5 && hr < 12) return "早上好";
  if (hr >= 12 && hr < 18) return "下午好";
  return "晚上好";
}

function pickStepGlyph(tool = {}) {
  const s = `${tool.name || ""} ${tool.label || ""} ${tool.summary || ""}`.toLowerCase();
  if (/search|pubmed|arxiv|openalex|scholar|检索|查新/.test(s)) return SearchLensSvg;
  if (/web|url|http|browser|fetch|阅读|网页/.test(s)) return GlobeSvg;
  if (/python|bash|cli|shell|pytest|run|终端|脚本|拟合/.test(s)) return TerminalSvg;
  if (/fig|plot|chart|svg|draw|图/.test(s)) return ChartSvg;
  if (/write|edit|tex|typst|draft|manuscript|写入|手稿|修订/.test(s)) return EditPenSvg;
  return BookSvg;
}

// Full JSON stays in rawVal for the drawer. Keep only fields used by the timeline
// and artifact links, so hidden result tables don't live twice for the whole chat.
function displayRecord(record, command, stdout) {
  if (!record || typeof record !== "object") return record;
  const { effectUnknown, effectState, ok, exitCode, path, output, tool, status, actionId, title,
    diff, hunks, addedLines, deletedLines, duration, summary, label } = record;
  return { effectUnknown, effectState, ok, exitCode, path, output, tool, status, actionId, title,
    diff, hunks, addedLines, deletedLines, duration, summary, label,
    command:record.command, stdout:(command || record.command) && !stdout ? record.stdout : undefined,
    container:Boolean(record.producer?.container), compute:computeSummary(record) };
}

function parseToolRecord(tool, previous) {
  const {id, name, command, stdout} = tool;
  const rawVal = tool.value ?? tool.result ?? "";
  if (previous && previous.rawVal === rawVal && previous.id === id && previous.name === name &&
      previous.command === command && previous.stdout === stdout) return previous;
  let record = rawVal;
  if (typeof rawVal === "string") {
    try { record = JSON.parse(rawVal); }
    catch { record = null; }
  }
  const network = networkReceipt(name,record);
  return { id, name, command, stdout, rawVal, network, record:displayRecord(record,command,stdout), revision:{} };
}

function useToolRecords(messages, project, chat) {
  // Keep only the currently rendered history. Rebuilt snapshots often contain
  // byte-identical receipts, so comparing the array references alone is insufficient.
  const cache = React.useMemo(() => ({ rows:[] }), [project,chat]);
  const rows = messages.map((msg, index) => {
    const tools = Array.isArray(msg.tools) ? msg.tools : msg.tool ? [msg.tool] : [];
    if (!tools.length || msg.role === "user") return null;
    const prior = cache.rows[index];
    const turn = msg.turn || msg.messageId;
    const parsed = tools.map((tool,i) => parseToolRecord(tool, prior?.turn === turn ? prior?.parsed[i] : null));
    return {turn, parsed};
  });
  cache.rows = rows;
  return rows;
}

function executionState(record) {
  if (record?.effectUnknown || record?.effectState === "effect_unknown") return "结果未知";
  if (record?.ok === true && record.exitCode === 0) return "成功";
  const failed = Number.isInteger(record?.exitCode) && record.exitCode !== 0;
  return failed ? "失败（退出码 " + record.exitCode + "）" : record?.ok === false ? "失败" : "未确认";
}

function computeSummary(record) {
  const runtime = record?.runtime;
  const host = {project_rpc:"项目沙箱", staged_docker:"临时容器", host:"本机"}[record?.transport];
  if (!runtime || typeof host !== "string") return "";
  const state = executionState(record);
  const lang = {python:"Python", r:"R"}[runtime.language] || "命令";
  const version = /^\d+\.\d+\.\d+$/.test(runtime.version) ? " " + runtime.version : "";
  const packageType = runtime.projectPackages ? "项目包" : runtime.language==="python" && record.transport==="host" ? "依赖包摘要" : "";
  const packages = packageType && /^[0-9a-f]{64}$/.test(runtime.packageRevision) ? packageType+" "+runtime.packageRevision.slice(0,8) : "";
  return [state, host, lang + version, packages, Number.isFinite(runtime.elapsedMs) && runtime.elapsedMs + " ms"].filter(Boolean).join(" · ");
}

function inferDeliverables(msg, tools, parsed) {
  const out = [];
  const seen = new Set();
  function pushItem(item) {
    if (!item || !item.path) return;
    if (seen.has(item.path)) return;
    seen.add(item.path);
    const low = String(item.path).toLowerCase();
    const kind =
      item.kind ||
      (/\.(tex|typ|pdf|bib)$/.test(low)
        ? "latex"
        : /\.(figure|svg|png|jpg|webp)$/.test(low)
          ? "figure"
          : /\.(ipynb)$/.test(low)
            ? "notebook"
            : "files");
    const badge =
      item.badge ||
      (low.endsWith(".pdf")
        ? "PDF"
        : /\.(tex|typ)$/.test(low)
          ? "TeX"
          : kind === "figure"
            ? "FIG"
            : kind === "notebook"
              ? "NB"
              : "FILE");
    out.push({
      kind,
      badge,
      path: item.path,
      title: item.title || item.path.split("/").pop(),
      subtitle: item.subtitle || item.path,
      content: item.content || "",
      actionId: item.actionId || "",
    });
  }

  for (const d of Array.isArray(msg.deliverables) ? msg.deliverables : []) pushItem(d);
  for (const a of Array.isArray(msg.artifacts) ? msg.artifacts : []) pushItem(typeof a === "string" ? { path: a } : a);

  for (const [index,t] of tools.entries()) {
    const { record } = parsed[index];
    if (t.deliverable) pushItem(t.deliverable);
    const candPath = t.path || record?.output || record?.path || "";
    if (candPath && /\.(pdf|tex|typ|figure|svg|png|ipynb)$/i.test(String(candPath))) {
      const cli = ["sciauto_cli_factory", "bound_scientific_cli"].includes(t.name) || record?.tool === "typst.compile";
      const verified = cli && record?.status === "verified" && record.actionId && record.output && record.container;
      pushItem({
        path: String(candPath),
        title: t.deliverableTitle || record?.title || String(candPath).split("/").pop(),
        subtitle: `${candPath}${verified ? " · Verified Output" : ""}`,
        actionId: verified ? record.actionId : "",
      });
    }
  }
  return out;
}

function ToolOutput({ value, kind, className, revision, network }) {
  const [expanded, setExpanded] = React.useState(null);
  const text = React.useMemo(() => network ? networkDetails(value) :
    typeof value === "string" ? value : JSON.stringify(value), [network, value]);
  const long = text.length > 2048;
  const current = React.useMemo(() => ({}), [revision,text]);
  const full = expanded === current;
  const shown = long && !full ? text.slice(0, 768) + "\n… 已折叠中段 …\n" + text.slice(-512) : text;
  return h("div", null,
    h("pre", { className, tabIndex: 0 }, shown),
    long && h("button", { type: "button", className: "sciauto-steps-toggle", "aria-expanded": full,
      "data-expand-output": kind, onClick: () => setExpanded(full ? null : current) },
      full ? "收起全文" : kind === "terminal" ? "展开全部终端输出" : "展开完整回执"));
}

function WorkedStepsTimeline({ tools = [], parsed, projectId = "", chatId = "", writable = true, request = null, onInsertPrompt = null, onDownloadArtifact }) {
  const [open, setOpen] = React.useState(true);
  const [expandedRow, setExpandedRow] = React.useState(null);

  if (!Array.isArray(tools) || tools.length === 0) return null;

  const index = tools.findIndex((t, i) => t.command || parsed[i].record?.command);
  const terminalSample = tools[index];
  const termParsed = parsed[index];
  const state = executionState(termParsed?.record ?? terminalSample);
  const termCmd = terminalSample?.command || termParsed?.record?.command || "";
  const termStdout = terminalSample?.stdout || termParsed?.record?.stdout || "";

  const diffSamples = tools
    .map((t, i) => {
      const { record } = parsed[i];
      const diffText =
        t.diff ||
        record?.diff ||
        (Array.isArray(record?.hunks)
          ? record.hunks.map((hk) => `${hk.header || "@@"}\n${(hk.lines || []).map((ln) => (typeof ln === "string" ? ln : ln.text || "")).join("\n")}`).join("\n")
          : "");
      if (!diffText) return null;
      return {
        path: t.path || record?.path || t.summary || "变更文件",
        add: Number(t.diffAdd ?? record?.addedLines ?? 0),
        del: Number(t.diffDel ?? record?.deletedLines ?? 0),
        diffText: String(diffText),
      };
    })
    .filter(Boolean);

  return h(
    "div",
    { className: "sciauto-worked-block" },
    h(
      "button",
      {
        type: "button",
        "data-worked-steps": "true",
        "aria-expanded": open,
        onClick: () => setOpen((v) => !v),
        className: "sciauto-steps-toggle",
      },
      h(SparklesSvg, { className: "size-3.5 shrink-0" }),
      h("span", null, `已执行 ${tools.length} 步`),
      open ? h(ChevronDownSvg, { className: "size-3 shrink-0" }) : h(ChevronRightSvg, { className: "size-3 shrink-0" }),
    ),
    open &&
      h(
        "ul",
        { className: "sciauto-worked-list" },
        tools.map((t, ti) => {
          const { rawVal, record, network } = parsed[ti];
          const cli = ["sciauto_cli_factory", "bound_scientific_cli"].includes(t.name) || record?.tool === "typst.compile";
          const verified = cli && record?.status === "verified" && record.actionId && record.output && record.container;
          const StepIcon = pickStepGlyph(t);
          const addLines = Number(t.diffAdd ?? record?.addedLines ?? 0);
          const delLines = Number(t.diffDel ?? record?.deletedLines ?? 0);
          const duration = t.duration || record?.duration || "";
          const rowOpen = expandedRow === parsed[ti].revision;
          const summary = network?.label || humanizeToolName(t.name, t.summary || record?.summary || t.label || record?.label || "");
          return h(
            "li",
            { key: t.id || ti, className: "sciauto-worked-item" },
            h(
              "div",
              { className: "sciauto-worked-row" },
              h(
                "button",
                {
                  type: "button",
                  "aria-expanded": rowOpen,
                  onClick: () => setExpandedRow(rowOpen ? null : parsed[ti].revision),
                  className: "sciauto-worked-hit",
                },
                h(StepIcon, { className: "size-3.5 shrink-0 text-muted-foreground" }),
                h("span", { className: "truncate sciauto-worked-label" }, summary),
              ),
              h(
                "span",
                { className: "sciauto-worked-metrics" },
                addLines > 0 && h("span", { className: "sciauto-diff-add" }, `+${addLines}`),
                delLines > 0 && h("span", { className: "sciauto-diff-del" }, `-${delLines}`),
                record?.compute && h("span", {className:"sciauto-step-duration sciauto-compute-summary"}, record.compute),
                network && h("span", {className:"sciauto-step-duration sciauto-compute-summary","data-network-receipt":"true"},
                  rowOpen && network.details ? network.details : network.summary),
                cli && !verified && h("span", { className: "sciauto-step-duration" }, "包装器预览 · 尚无执行回执"),
                verified &&
                  h(
                    "button",
                    {
                      type: "button",
                      onClick: () => onDownloadArtifact?.(record.actionId),
                      className: "sciauto-step-dl-pill",
                    },
                    h(DownloadSvg, { className: "size-3" }),
                    String(record.output || "").toLowerCase().endsWith(".pdf") ? "下载本次 PDF" : "下载产物",
                  ),
                duration && h("span", { className: "sciauto-step-duration" }, duration),
              ),
            ),
            rowOpen &&
              rawVal &&
              h(ToolOutput, { className: "sciauto-step-raw-drawer", kind:"receipt", value:rawVal, network }),
          );
        }),
      ),
    termCmd &&
      h(
        "div",
        { "data-inline-terminal": "true", className: "sciauto-inline-terminal" },
        h(
          "div",
          { className: "sciauto-inline-term-cmd" },
          h("span", { className: "sciauto-inline-term-prompt" }, "$"),
          h("code", { className: "truncate" }, termCmd),
        ),
        termStdout && h(ToolOutput, { className:"sciauto-inline-term-out", kind:"terminal", value:termStdout, revision:termParsed.revision }),
        h(
          "span",
          { className: "sciauto-inline-term-pill" },
          h("span", { className: state === "成功" ? "sciauto-led sciauto-led-ok" : "sciauto-led" }),
          state,
        ),
      ),
    diffSamples.map((df, dIdx) =>
      h(
        "div",
        { key: `${df.path}-${dIdx}`, "data-inline-file-diff": "true" },
        h(PierreSplitDiffReviewer, {
          project: projectId,
          chat: chatId,
          filePath: df.path,
          hunks: [
            {
              id: `inline-hunk-${dIdx}`,
              header: `@@ ${df.path} @@`,
              added: df.add,
              removed: df.del,
              lines: df.diffText.split(/\r?\n/),
            },
          ],
          writable,
          request,
          onInsertPrompt,
        }),
      ),
    ),
  );
}

const toolGroups = {agent:"Agent",skill:"技能",mcp:"MCP",router:"工具路由"};

function reuseCounts(row) {
  if (!row) return false;
  return [row.successes,row.changed,row.repeats,row.repeatedBytes].every(n=>Number.isSafeInteger(n) && n>=0)
    && row.repeats+row.changed<row.successes && (row.repeats>0 || row.repeatedBytes===0);
}

function ToolReuse({session,project}) {
  const sample=session?.contextSample;
  if (!project?.id || !session?.id || sample?.project!==project.id || sample.chat!==session.id) return null;
  const report=sample?.source==="sent-request" && sample.toolReuse;
  if (!report?.groups) return null;
  const rows=Object.keys(toolGroups).filter(key=>reuseCounts(report.groups[key]));
  const total=field=>rows.reduce((count,key)=>count+report.groups[key][field],0);
  if (!total("repeats") && !total("changed")) return null;
  return h("details",{className:"space-y-1 text-[11px] text-muted-foreground"},
    h("summary",{className:"cursor-pointer"},"工具返回 · 重复 "+total("repeats")+" 次 · 同参变化 "+total("changed")+" 次"),
    rows.map(key=>{
      const row=report.groups[key];
      return h("p",{key},toolGroups[key]+" · 重复 "+row.repeats+" 次（"+row.repeatedBytes.toLocaleString("en-US")+
        " 字节） · 同参变化 "+row.changed+" 次");
    }),
    Number.isSafeInteger(report.excluded) && report.excluded>0 && h("p",null,"另有 "+report.excluded+" 次未计入。"),
    h("p",null,"仅统计本次请求。相同工具和参数与上次成功返回的文本比较，不会自动复用结果。"));
}

export function ContextInsightPanel({ session, project, watermarks, spotlight = false, request, handoff, onHandoffCreated }) {
  const [busy, setBusy] = React.useState(false);
  const [statusMsg, setStatusMsg] = React.useState("");
  const [statusTone, setStatusTone] = React.useState("ok");
  const [processMd, setProcessMd] = React.useState(null);
  const [editingMd, setEditingMd] = React.useState(false);
  const writable = project?.role !== "reader";
  const [mdDraft, setMdDraft] = React.useState("");
  const [relayNote, setRelayNote] = React.useState("");
  const { utilization, totalTokens, windowTokens, segments } = computeContextBreakdown(session);
  const pct = Number.isFinite(utilization) ? Math.round(utilization * 1000) / 10 : null;
  const policy = watermarks || session?.handoffPolicy;
  const depth = session?.handoffPolicy?.relayDepth ?? policy?.relayDepth;
  const relayLabels = {
    pending: "续作待发",
    accepted: "续作已受理",
    effect_unknown: "续作效果待核",
    stopped: "续作已取消",
    revoked: "授权已改变",
    conflict: "续作负载冲突",
    failed: "续作失败",
    blocked: "续作已阻塞",
    manual: "手动接续",
  };
  const softPct = policy?.softWatermarkPct ?? null;
  const hardPct = policy?.hardWatermarkPct ?? null;

  const loadProcessMd = React.useCallback(async () => {
    if (!project?.id || !request) return;
    try {
      const pmd = await request("lab-resources", { project: project.id, op: "r18-front", args: { action: "process-md" } });
      if (pmd) setProcessMd(pmd);
    } catch (err) {
      setProcessMd(null);
      setStatusTone("error");
      setStatusMsg(err?.message || "读取交接单失败，请重新读取。");
    }
  }, [project?.id, request]);

  React.useEffect(() => {
    loadProcessMd();
  }, [project?.id, session?.id]);

  async function refreshAutoProcessMd() {
    if (!project?.id || !request || busy || editingMd || !writable) return;
    setBusy(true);
    setStatusMsg("");
    try {
      await request("lab-resources", {
        project: project.id,
        op: "r16-handoff",
        args: { action: "maintain", chat: session?.id || "", utilization },
      });
      setStatusTone("ok");
      setStatusMsg("已更新 Process.md");
      await loadProcessMd();
    } catch (err) {
      setStatusTone("error");
      setStatusMsg(err?.message || "刷新交接单失败");
    } finally {
      setBusy(false);
    }
  }

  async function saveEditedProcessMd() {
    if (!project?.id || !request || busy || !mdDraft.trim() || !processMd || !writable) return;
    setBusy(true);
    setStatusMsg("");
    try {
      const res = await request("lab-resources", {
        project: project.id,
        op: "r18-front",
        args: { action: "save-process-md", chat: session?.id || "", content: mdDraft,
                expectedSha256: processMd.sha256, expectedMirrorSha256: processMd.mirrorSha256 },
      });
      setProcessMd(res);
      setEditingMd(false);
      setStatusTone("ok");
      setStatusMsg("已保存 Process.md");
    } catch (err) {
      setStatusTone("error");
      setStatusMsg(err?.message || "保存 Process.md 失败");
    } finally {
      setBusy(false);
    }
  }

  async function triggerCleanWindowRelay() {
    if (!project?.id || !session?.id || !request || busy) return;
    setBusy(true);
    setStatusMsg("");
    try {
      const next = await handoff(project.id, session.id, relayNote);
      setRelayNote("");
      setStatusTone("ok");
      setStatusMsg("交接已完成");
      await onHandoffCreated?.(next);
    } catch (err) {
      setStatusTone("error");
      setStatusMsg(err?.message || "切换干净窗口失败");
    } finally {
      setBusy(false);
    }
  }

  const rows = [
    ["system", "系统与工程规则", "sciauto-ctx-seg-system"],
    ["instructions", "工程指令", "sciauto-ctx-seg-system"],
    ["history", "对话历史", "sciauto-ctx-seg-assistant"],
    ["attachments", "文字附件", "sciauto-ctx-seg-user"],
    ["images", "图像附件", "sciauto-ctx-seg-user"],
    ["tools", "工具接口定义", "sciauto-ctx-seg-tools"],
    ["skills", "激活方法技能", "sciauto-ctx-seg-skills"],
    ["memory", "已核研究记忆", "sciauto-ctx-seg-memory"],
    ["user", "提问与附件", "sciauto-ctx-seg-user"],
    ["assistant", "推理与结论", "sciauto-ctx-seg-assistant"],
    ["results", "脚本与数据回执", "sciauto-ctx-seg-results"],
  ].filter(([key]) => key in segments);

  return h(
    "article",
    {
      "data-rail-card": "context-insight",
      "data-tour-anchor": "context",
      "data-tour-spotlight": spotlight ? "true" : undefined,
      className: "sciauto-rail-card space-y-2.5 text-xs",
    },
    h(
      "div",
      { className: "flex items-center justify-between gap-2" },
      h(
        "div",
        { className: "flex items-center gap-2 min-w-0" },
        h(RadialContextMeter, { pct, softPct, hardPct, size: 38, strokeWidth: 2.8, showCenter: true }),
        h(
          "div",
          { className: "min-w-0" },
          h("strong", { className: "block truncate font-semibold text-foreground" }, "上下文用量"),
          h(
            "span",
            { className: "block truncate text-[11px] text-muted-foreground" },
            pct === null
              ? "容量未知"
              : `${pct}%${Number.isFinite(totalTokens) ? ` · ${Number(totalTokens).toLocaleString("en-US")}` : ""} · ${session?.contextSample?.source === "sent-request" ? "已发送请求的估算值" : "估算值"}`,
          ),
        ),
      ),
    ),
    h(ToolReuse,{session,project}),
    policy?.autoHandoff === false && h("p", { role: "status", className: "sciauto-chip" }, "自动接续已关闭"),
    depth >= policy?.maxRelayDepth && h("p", { role: "status", className: "sciauto-chip" }, "接续深度已达上限"),
    session?.handoffPublication && h("p", { role: "status", className: "text-[11px] text-muted-foreground" }, "交接单 " + session.handoffPublication),
    session?.continuationStatus &&
      h(
        "p",
        { role: "status", className: "text-[11px] text-muted-foreground" },
        (relayLabels[session.continuationStatus] || session.continuationStatus) + " " + (session.continuationJobId || "") + " " + (session.reason || ""),
      ),
    session?.handoffTargetChat && h(Button, { size: "sm", onClick: () => onHandoffCreated?.(session.handoffTargetChat) }, "打开交接会话"),
    session?.continuationStatus === "pending" &&
      h(
        Button,
        {
          size: "sm",
          onClick: async () => {
            try {
              const out = await request("lab-resources", {
                project: project.id,
                op: "r16-handoff",
                args: { action: "cancel-continuation", chat: session.handoffTargetChat || session.id },
              });
              setStatusTone("ok");
              setStatusMsg(relayLabels[out.continuationStatus] || out.continuationStatus);
            } catch (err) {
              setStatusTone("error");
              setStatusMsg(err.message);
            }
          },
        },
        "取消待发续作",
      ),
    h(
      "div",
      { className: "sciauto-ctx-bar-wrap" },
      h(
        "div",
        { className: "sciauto-ctx-bar", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 },
        rows.map(([key, label, cls]) => {
          const val = Math.max(0, Number(segments[key]) || 0);
          const widthPct = windowTokens > 0 ? Math.min(100, (val / windowTokens) * 100) : 0;
          return widthPct > 0
            ? h("div", { key, className: cls, title: `${label}: ${val} tokens`, style: { width: `${widthPct.toFixed(2)}%` } })
            : null;
        }),
      ),
      softPct !== null && h("span", { className: "sciauto-ctx-tick sciauto-ctx-tick-soft", title: `自动维护线 ${softPct}%`, style: { left: `${softPct}%` } }),
      hardPct !== null && h("span", { className: "sciauto-ctx-tick sciauto-ctx-tick-hard", title: `切换净窗线 ${hardPct}%`, style: { left: `${hardPct}%` } }),
    ),
    h(
      "div",
      { className: "flex items-center justify-between font-mono text-[10px] text-muted-foreground" },
      h("span", null, softPct === null ? "交接设置未读取" : `整理 ${softPct}%`),
      hardPct !== null && h("span", null, `交接 ${hardPct}%`),
    ),
    h(
      "div",
      { className: "flex flex-wrap gap-1.5" },
      h(
        Button,
        { size: "sm", variant: "outline", disabled: busy || editingMd || !writable || !project?.id, onClick: refreshAutoProcessMd, className: "rounded-full gap-1" },
        h(RefreshSvg, { className: "size-3" }),
        "汇总",
      ),
      h(
        Button,
        {
          size: "sm",
          variant: "outline",
          disabled: busy || !project?.id,
          onClick: () => {
            if (!processMd || editingMd) {
              setEditingMd(false);
              setProcessMd(null);
              setStatusMsg("");
              return loadProcessMd();
            }
            setMdDraft(processMd.content || "# Process.md\n\n## 已完成\n- \n\n## 关键决策\n- \n\n## 待办\n- [ ] \n");
            setEditingMd(true);
          },
          className: "rounded-full gap-1",
        },
        h(EditPenSvg, { className: "size-3" }),
        editingMd ? "取消" : processMd ? "Process.md" : "重新读取",
      ),
    ),
    editingMd &&
      h(
        "div",
        { "data-process-md-editor": "true", className: "space-y-1.5 rounded-xl border bg-background p-2" },
        h("textarea", {
          "aria-label": "编辑 Process.md 交接文档",
          rows: 8,
          value: mdDraft,
          readOnly: !writable || busy,
          onChange: (e) => setMdDraft(e.target.value),
          className: "w-full font-mono text-[11px]",
        }),
        h(
          "div",
          { className: "flex justify-end gap-1" },
          writable && h(Button, { size: "sm", variant: "default", disabled: busy || !mdDraft.trim(), onClick: saveEditedProcessMd }, "保存交接单"),
        ),
      ),
    session?.id &&
      h(
        "div",
        { className: "flex items-center gap-1.5 rounded-xl border bg-background/70 p-1.5" },
        h("input", {
          "aria-label": "新窗口续跑补充叮嘱",
          placeholder: "补充说明（选填）…",
          value: relayNote,
          onChange: (e) => setRelayNote(e.target.value),
          className: "min-w-0 flex-1 text-xs",
        }),
        h(
          Button,
          {
            size: "sm",
            variant: "secondary",
            disabled: busy || editingMd || !handoff || !session?.id,
            title: "携带 Process.md 在新窗口继续",
            onClick: triggerCleanWindowRelay,
            className: "shrink-0 rounded-full gap-1",
          },
          h(RelayWindowSvg, { className: "size-3" }),
          "新窗口继续",
        ),
      ),
    statusMsg &&
      h(
        "p",
        {
          role: statusTone === "error" ? "alert" : "status",
          className: `rounded-lg px-2.5 py-1 text-[11px] ${statusTone === "error" ? "sciauto-banner-error" : "sciauto-banner-ok"}`,
        },
        statusMsg,
      ),
    !editingMd &&
      processMd?.exists &&
      h(
        "details",
        { open: true, className: "sciauto-disclosure" },
        h("summary", null, `Process.md 摘要 (${processMd.lineCount} 行)`),
        h("pre", { className: "mt-1.5 max-h-36 overflow-auto whitespace-pre-wrap font-mono text-[10px] text-muted-foreground" }, processMd.content),
      ),
    h(
      "details",
      { className: "sciauto-disclosure" },
      h("summary", null, `占用明细 (${totalTokens?.toLocaleString() ?? "未知"} / ${windowTokens?.toLocaleString() ?? "未知"})`),
      h(
        "ul",
        { className: "mt-1.5 space-y-1" },
        rows.map(([key, label, cls]) =>
          h(
            "li",
            { key, className: "flex items-center justify-between" },
            h(
              "span",
              { className: "inline-flex items-center gap-1.5" },
              h("span", { className: `${cls} inline-block rounded-full`, style: { width: "7px", height: "7px" } }),
              label,
            ),
            h("span", { className: "font-mono tabular-nums text-foreground" }, `${(Number(segments[key]) || 0).toLocaleString()}`),
          ),
        ),
      ),
    ),
  );
}

export { ProjectFilesInspector };

function HandoffCard({ session, project, handoffBoot, onDismissBootstrap, onRefreshSession, request, writable, sending }) {
  const [continuation, setContinuation] = React.useState(null);
  const [showFirst, setShowFirst] = React.useState("");
  const [feedback, setFeedback] = React.useState("");
  const flight = React.useRef(null);
  React.useLayoutEffect(() => () => { flight.current = null; }, []);
  const currentContinuation = session?.ownContinuation?.continuationStatus ? session.ownContinuation : continuation;
  const inspect = Boolean(currentContinuation?.continuationJobId || currentContinuation?.continuationStatus || feedback);

  async function continueFirst() {
    if (flight.current || sending || !session?.id || !project || (session.project && session.project !== project)) return;
    const chat = session.id;
    const ticket = flight.current = {};
    setFeedback("pending");
    try {
      if (!inspect) {
        if (!writable) return;
        const out = await request("lab-resources", { project, op:"r16-handoff", args:{action:"continue-first",chat} });
        if (flight.current !== ticket) return;
        if (out?.ok === false || !out?.continuationStatus || (out.project && out.project !== project) ||
            (out.chat && out.chat !== chat)) throw Error("续作回执不匹配");
        setContinuation(out);
      }
      setShowFirst(chat);
      await onRefreshSession?.();
      if (flight.current === ticket) setFeedback("");
    } catch {
      if (flight.current === ticket) setFeedback("unconfirmed");
    } finally {
      if (flight.current === ticket) flight.current = null;
    }
  }

  return h(
        "section",
        { "data-handoff-bootstrap-card": "true", className: "sciauto-rail-card space-y-2 text-xs" },
        h(
          "div",
          { className: "flex flex-wrap items-center justify-between gap-2" },
          h("strong", { className: "text-foreground" }, `继承自 ${handoffBoot.handoffPath || "Process.md"}`),
          h(
            "div",
            { className: "flex items-center gap-1.5" },
            h(
              Button,
              {
                size: "sm",
                variant: "outline",
                onClick: () => {
                  onDismissBootstrap?.(session.id);
                  document.querySelector(".sciauto-composer textarea,textarea[placeholder]")?.focus();
                },
              },
              "忽略",
            ),
            h(
              Button,
              {
                size: "sm",
                variant: "default",
                disabled: sending || feedback === "pending" || (!writable && !inspect),
                onClick: continueFirst,
              },
              currentContinuation?.reason === "done"
                ? "查看结果"
                : inspect
                  ? "查看状态"
                  : "继续执行",
            ),
          ),
        ),
        feedback === "unconfirmed" && h("p",{role:"alert"},"续作结果未确认，请查看状态后再决定是否继续。"),
        showFirst === session?.id &&
          currentContinuation &&
          h(
            "article",
            { role: "status", "aria-label": "首续作结果" },
            h("p", null, [currentContinuation.continuationJobId, currentContinuation.continuationStatus, currentContinuation.reason].filter(Boolean).join(" · ")),
            (session?.messages || [])
              .filter((m) => m.turn === currentContinuation.continuationJobId)
              .map((m, i) => h("p", { key: i }, typeof m.content === "string" ? m.content : m.text)),
          ),
        h("p", { className: "line-clamp-2 text-muted-foreground" }, handoffBoot.bootstrapPrompt.slice(0, 220)),
      );
}

function AssignmentNote({team,adaptive}) {
  const info=team || adaptive;
  const parts=[];
  if (!team) parts.push("按任务自动组队",info.complexity,"本轮由主模型处理");
  else if (team.adaptive) {
    parts.push("按任务自动组队",info.complexity);
    if (team.members?.length) parts.push(team.members.length+" 个角色");
  }
  else parts.push("自动分派");
  if (team?.sameModel) parts.push("同一模型，使用不同上下文");
  if (info.reason) parts.push(info.reason);
  return h("p",{className:"text-xs text-muted-foreground"},parts.filter(Boolean).join(" · "));
}

function TeamBudget({requests,reviewRequests}) {
  if (!Number.isInteger(reviewRequests)) return null;
  return h("p",{className:"text-xs text-muted-foreground",role:"status"},
    Number.isInteger(requests) && "主任务已占用 "+requests+" 次请求 · ",
    "子任务已占用 "+reviewRequests+" 次请求");
}

function Opinion({opinion,goal,access}) {
  const {role,model,label,summary}=opinion;
  const member=goal.team.members?.find(m=>m.role===role && m.model===model);
  return h("details",{className:"break-words"},
    h("summary",{className:"cursor-pointer text-xs",title:model},
      [role,label,member?.reason].filter(Boolean).join(" · "),
      h(MemberMetrics,{member,adaptive:goal.adaptive})),
    h("div",{className:"whitespace-pre-wrap"},summary),
    summary?.trim() && h(TeamFeedback,{goal,member,access}));
}

function TeamResults({goal,...access}) {
  const {team,adaptive}=goal;
  if (!team && goal.teamSuggestion?.length) return h("p",{className:"text-xs text-muted-foreground"},
    "协作建议 · "+goal.teamSuggestion.join("、")+" · 未派发。需要分工时，可在新目标中明确指定并行任务。");
  if (!team) return h(AssignmentNote,{adaptive});
  const opinions=team.opinions || [];
  const members=team.members || [];
  const planned=members.filter(m=>!opinions.some(o=>o.role===m.role));
  return h("section",{"aria-label":"协作分派与结果",className:"space-y-2 text-sm"},
    (team.automatic || team.adaptive) && h(AssignmentNote,{team}),
    adaptive?.maxOutputTokens && h("p",{className:"text-xs text-muted-foreground"},
      "每路输出目标 "+adaptive.maxOutputTokens+" Token · "+(adaptive.learn?"已启用本工程历史表现优化":"未启用历史表现优化")),
    planned.length>0 && h("div",{className:"break-words text-xs"},
      "计划分工",planned.map(m=>h("div",{key:m.role,title:m.model},[m.role,m.label,m.reason].filter(Boolean).join(" · "),
        h(MemberMetrics,{member:m,adaptive})))),
    h(TeamBudget,{requests:goal.requests,reviewRequests:goal.reviewRequests}),
    team.summary && h("div",{className:"whitespace-pre-wrap break-words"},
      h("strong",null,"综合意见",team.lead?" · "+team.lead:""),"\n",team.summary),
    opinions.map(opinion=>h(Opinion,{key:JSON.stringify([opinion.role,opinion.model]),opinion,goal,access})));
}

function UnconfirmedTurn({sending,onRefresh,onRelease,previousGrant}) {
  const [confirm,setConfirm] = React.useState(false);
  return h("section",{role:"status",className:"sciauto-rail-card space-y-2 text-sm"},
    h("strong",null,previousGrant || "上次请求没有收到完整回复"),
    h("p",null,previousGrant ? "旧授权下的请求尚未确认结束，当前授权无法停止或解除该请求。请核对原任务后刷新。"
      : "远端可能已执行请求或计费。请先核对供应商记录和工具执行结果，以免重复操作。"),
    confirm && h("p",null,"只解除当前对话的本地占用，不会重新发送请求或取消远端操作。草稿和附件会保留。"),
    h("div",{className:"flex flex-wrap gap-2"},
      confirm && onRelease
        ? h(React.Fragment,null,
            h(Button,{size:"sm",disabled:sending,onClick:()=>{setConfirm(false);onRelease();}},"确认解除"),
            h(Button,{size:"sm",variant:"ghost",onClick:()=>setConfirm(false)},"取消"))
        : h(React.Fragment,null,
            h(Button,{size:"sm",variant:"outline",disabled:sending,onClick:onRefresh},"刷新任务状态"),
            onRelease && h(Button,{size:"sm",disabled:sending,onClick:()=>setConfirm(true)},"解除本地占用"))));
}

export function ConversationWorkspace({
  downloads,
  activeProject,
  session,
  outgoing,
  onOpenLiveChat,
  goals = [],
  gatedWfCount = 0,
  handoffBoot = null,
  pendingTools = [],
  turnDecision = null,
  isPlanReady = false,
  recentToolErrors = 0,
  writable = true,
  sending = false,
  modelSubmitBlocked = false,
  hideStarterDeck = false,
  theme = "dark",
  planSteps = [],
  request,
  onSetDraft,
  onDismissBootstrap,
  onSubmitPrompt,
  onForkTurn,
  onEditResend,
  onRegenerateTurn,
  onRewindTurn,
  onAnswerTool,
  onRefreshSession,
  onReleaseUnconfirmed,
  onApprovePlan,
  onOpenDeliverable,
  onOpenArtifact,
}) {
  const [receiptError, setReceiptError] = React.useState("");
  const [editingTurnKey, setEditingTurnKey] = React.useState("");
  const [editingDraft, setEditingDraft] = React.useState("");
  const [copiedTurnKey, setCopiedTurnKey] = React.useState("");

  async function downloadReceiptArtifact(actionId) {
    try {
      const result = await request("lab-resources", {
        project: activeProject.id,
        op: "r18-front",
        args: { action: "mcp-research", tool: "bound_scientific_cli", toolArgs: { action: "artifact", actionId } },
      });
      triggerBlobDownload(result.name || `${actionId}.bin`, result.blob || result.base64, result.mime || "");
      setReceiptError("");
    } catch (error) {
      setReceiptError(error.message);
    }
  }

  const messages = Array.isArray(session?.messages) ? session.messages : [];
  const last = messages.at(-1);
  const pending = outgoing && !outgoing.kind && outgoing.project === activeProject?.id && outgoing.chat === (session?.id || "") &&
    outgoing.priorTurn === last?.turn ? outgoing : null;
  const state = taskState(session);
  const livePreview = state.status==="unknown" ? null : (session?.active && session.preview) || pending?.preview;
  const phase = ["awaiting_human","queued","stopping"].includes(state.status) ? state.label : null;
  const prompt = livePreview?.prompt || pending?.prompt;
  const echoed = last?.role === "user" && last.content === prompt && (!last.turn || last.turn === session?.stopId);
  const sessionArtifacts = React.useMemo(() => extractTurnArtifacts(messages), [messages]);
  const receipts = useToolRecords(messages, activeProject?.id, session?.id);
  const goalCard = goal =>
      h(
        ErrorBoundary,
        { key: JSON.stringify([activeProject?.id, session?.id, goal.id]), fallbackTitle: `目标工作流 ${goal.id} 渲染异常` },
        h(
          "div",
          { className: "sciauto-rail-card space-y-2" },
          h(
            "div",
            { className: "flex flex-wrap items-center justify-between gap-2 text-xs" },
            h("strong", { className: "text-foreground" }, `工作流 · ${goal.objective || goal.id}`),
            h(GoalControls, { goal, session, project:activeProject?.id, writable, request, onRefreshSession }),
          ),
          h(GoalActivity,{goal}),
          (goal.team || goal.adaptive || goal.teamSuggestion?.length) && h(TeamResults,{goal,project:activeProject?.id,session,writable,request,onRefreshSession}),
          h(DagTopologyGraph, {
            goal,
            topology: goal.topology,
            writable,
            onNodeAction: (nodeId, action, extra) =>
              request("goal-node-action", { project: activeProject.id, chat: session.id, goal: goal.id, node: nodeId, action, ...(extra || {}) }).then(
                onRefreshSession,
              ),
          }),
        ),
      );

  return h(
    "div",
    { "data-surface": "workbench", className: "sciauto-reading-column" },
    receiptError && h("p", { role: "alert", className: "sciauto-banner-error rounded-lg px-3 py-1.5 text-xs" }, receiptError),
    handoffBoot?.bootstrapPrompt && h(HandoffCard,{
      key: JSON.stringify([activeProject?.id, session?.id, handoffBoot.sourceChat]),
      session, project:activeProject?.id, handoffBoot, onDismissBootstrap, onRefreshSession, request, writable, sending,
    }),

    gatedWfCount > 0 &&
      h(
        ErrorBoundary,
        { fallbackTitle: "实验断点面板加载异常" },
        h(InlineWorkflowsPanel, { downloads, project: activeProject, session, request, writable }),
      ),

    h(ModelComparison,{key:JSON.stringify([activeProject?.id,session?.id]),goals}),
    goals.filter(goal=>goal.status!=="running").map(goalCard),

    messages.length === 0 && goals.length === 0 && state.status==="idle" && !livePreview && !pending
      ? h(
          "section",
          { "data-hero-greeting": "true", className: "space-y-3 py-1" },
          h(
            "div",
            { className: "sciauto-hero-greeting" },
            h(AnimatedHeroEmblem),
            h("h1", { className: "sciauto-hero-title" }, studioTimeGreeting()),
            activeProject?.title &&
              h(
                "span",
                { className: "sciauto-hero-project-pill", title: activeProject.title },
                activeProject.title,
              ),
          ),
          !hideStarterDeck && h(IllustratedStarterDeck, { onSelectPrompt: onSetDraft }),
        )
      : messages.map((msg, idx) => {
          const turnKey = msg.turn || `msg-${idx}`;
          const isUser = msg.role === "user";
          const copyMessageText = (textToCopy) => {
            try {
              navigator?.clipboard?.writeText?.(String(textToCopy || ""));
            } catch {
              // ignore sandbox clipboard errors
            }
            setCopiedTurnKey(turnKey);
            setTimeout(() => setCopiedTurnKey((cur) => (cur === turnKey ? "" : cur)), 1400);
          };

          if (isUser) {
            const isEditing = editingTurnKey === turnKey;
            return h(
              "article",
              { key: turnKey, className: "sciauto-msg-user space-y-1.5" },
              isEditing
                ? h(
                    "div",
                    { className: "space-y-1.5" },
                    h("textarea", {
                      "aria-label": "编辑并重发提问",
                      rows: 3,
                      value: editingDraft,
                      onChange: (e) => setEditingDraft(e.target.value),
                      className: "w-full text-xs",
                    }),
                    h(
                      "div",
                      { className: "flex justify-end gap-1.5" },
                      h(Button, { size: "sm", variant: "ghost", onClick: () => setEditingTurnKey("") }, "取消"),
                      h(
                        Button,
                        {
                          size: "sm",
                          variant: "default",
                          disabled: sending || !editingDraft.trim(),
                          onClick: () => {
                            const nextPrompt = editingDraft.trim();
                            setEditingTurnKey("");
                            if (onEditResend) onEditResend(msg.turn || turnKey, nextPrompt);
                            else onSubmitPrompt?.(nextPrompt);
                          },
                          className: "rounded-full",
                        },
                        "重新发送",
                      ),
                    ),
                  )
                : h(ErrorBoundary, { fallbackTitle: "提问渲染异常" }, renderMarkdownBlocks(msg.content)),
              Array.isArray(msg.files) &&
                msg.files.length > 0 &&
                h(
                  "div",
                  { className: "flex flex-wrap gap-1 pt-1" },
                  msg.files.map((f, fi) =>
                    h("code", { key: f.name || fi, className: "sciauto-host-tag font-mono" }, f.name || "附件"),
                  ),
                ),
              !isEditing &&
                h(
                  "div",
                  { className: "sciauto-msg-actions justify-end" },
                  h(
                    "button",
                    {
                      type: "button",
                      "data-copy-msg": turnKey,
                      "aria-label": "复制提问内容",
                      onClick: () => copyMessageText(msg.content),
                      className: "sciauto-msg-action-btn",
                    },
                    h(CopyCloneSvg, { className: "size-3" }),
                    copiedTurnKey === turnKey ? "已复制" : "复制",
                  ),
                  writable &&
                    h(
                      "button",
                      {
                        type: "button",
                        "data-edit-resend-msg": turnKey,
                        "aria-label": "编辑并重新发送",
                        onClick: () => {
                          setEditingTurnKey(turnKey);
                          setEditingDraft(String(msg.content || ""));
                        },
                        className: "sciauto-msg-action-btn",
                      },
                      h(EditPenSvg, { className: "size-3" }),
                      "编辑重发",
                    ),
                ),
            );
          }

          const msgTools = Array.isArray(msg.tools) ? msg.tools : msg.tool ? [msg.tool] : [];
          const parsed = receipts[idx]?.parsed;
          const deliverables = inferDeliverables(msg, msgTools, parsed);
          const elapsedText =
            msg.elapsedLabel ||
            (Number.isFinite(msg.elapsedMs) && msg.elapsedMs > 0 ? `${(msg.elapsedMs / 1000).toFixed(1)}s` : "");
          const prevUserPrompt = (() => {
            for (let k = idx - 1; k >= 0; k--) {
              if (messages[k]?.role === "user" && messages[k]?.content) return messages[k].content;
            }
            return "";
          })();

          return h(
            "article",
            { key: msg.turn || `msg-${idx}`, className: "sciauto-msg-assistant space-y-2.5" },
            h(
              "header",
              { className: "sciauto-turn-byline" },
              h(
                "span",
                { className: "inline-flex items-center gap-1.5 font-medium text-foreground" },
                h(AgentKnotSvg, { className: "size-3.5 shrink-0" }),
                h("span", null, session?.label || "SCIAuto"),
              ),
              h(
                "span",
                { className: "inline-flex items-center gap-2 text-muted-foreground" },
                elapsedText && h("span", { className: "font-mono text-[11px]" }, elapsedText),
                msg.turn &&
                  writable &&
                  h(
                    "button",
                    {
                      type: "button",
                      "aria-label": "从此条回复创建分支探索",
                      title: "从此条回复分叉新线程",
                      onClick: () => onForkTurn?.(msg.turn),
                      className: "sciauto-turn-fork-btn",
                    },
                    h(GitForkSvg, { className: "size-3" }),
                  ),
              ),
            ),
            h(MemorySources,{message:msg}),
            Array.isArray(msg.toolLoad?.names) && msg.toolLoad.names.length > 0 &&
              h("details", {className:"text-xs text-muted-foreground", "data-loaded-tools":"true"},
                h("summary", {className:"cursor-pointer"}, "主模型首批可用工具 " + msg.toolLoad.names.length +
                  " 项 · 定义约 " + msg.toolLoad.schemaTokens + " Token"),
                h("div", {className:"break-words py-1"}, msg.toolLoad.names.join("、"))),
            msgTools.length > 0 &&
              h(WorkedStepsTimeline, {
                key: JSON.stringify([activeProject?.id, session?.id, msg.turn || idx]),
                tools: msgTools, parsed,
                projectId: activeProject?.id || "",
                chatId: session?.id || "",
                writable,
                request,
                onInsertPrompt: (p) => onSetDraft?.((d) => (d ? `${d}\n${p}` : p)),
                onDownloadArtifact: downloadReceiptArtifact,
              }),
            msg.thinking &&
              h(CollapsibleThinkingCard, {
                thinking: msg.thinking,
                elapsedMs: msg.elapsedMs,
                streaming: false,
              }),
            h(
              ErrorBoundary,
              { fallbackTitle: "消息正文渲染异常" },
              renderMarkdownBlocks(msg.content, { theme, onOpenArtifact }),
            ),
            (() => {
              const turnTag = msg.turn || `turn_${idx + 1}`;
              const turnArts = sessionArtifacts.filter((art) => art.versions.some((v) => v.turn === turnTag));
              if (!turnArts.length) return null;
              return h(
                "div",
                { className: "space-y-1.5" },
                turnArts.map((art) =>
                  h(ArtifactInlineCard, {
                    key: `${turnTag}-${art.id}`,
                    artifact: art,
                    onOpen: (picked) => onOpenArtifact?.(picked),
                  }),
                ),
              );
            })(),
            Array.isArray(msg.files) &&
              msg.files.length > 0 &&
              h(
                "div",
                { className: "flex flex-wrap gap-1 pt-1" },
                msg.files.map((f, fi) =>
                  h("code", { key: f.name || fi, className: "sciauto-host-tag font-mono" }, f.name || "附件"),
                ),
              ),
            deliverables.length > 0 &&
              h(
                "div",
                { "data-deliverable-cards": "true", className: "sciauto-deliverables" },
                deliverables.map((d) =>
                  h(
                    "div",
                    { key: d.path, className: "sciauto-deliverable-card" },
                    h(
                      "div",
                      { className: "flex min-w-0 items-center gap-2.5" },
                      h("span", { className: "sciauto-deliverable-badge" }, d.badge),
                      h(
                        "div",
                        { className: "min-w-0" },
                        h("strong", { className: "block truncate sciauto-deliverable-title" }, d.title),
                        h("span", { className: "block truncate sciauto-deliverable-sub" }, d.subtitle),
                      ),
                    ),
                    h(
                      "div",
                      { className: "flex items-center gap-1.5 shrink-0" },
                      d.actionId &&
                        h(
                          "button",
                          {
                            type: "button",
                            onClick: () => downloadReceiptArtifact(d.actionId),
                            title: "下载已核验产物",
                            className: "sciauto-icon-action",
                          },
                          h(DownloadSvg, { className: "size-3.5" }),
                        ),
                      h(
                        "button",
                        {
                          type: "button",
                          "data-open-deliverable": d.kind,
                          onClick: () => onOpenDeliverable?.(d),
                          className: "sciauto-deliverable-open",
                        },
                        "打开",
                      ),
                    ),
                  ),
                ),
              ),
            h(
              "div",
              { className: "sciauto-msg-actions" },
              h(
                "button",
                {
                  type: "button",
                  "data-copy-msg": turnKey,
                  "aria-label": "复制回复全文",
                  onClick: () => copyMessageText(msg.content),
                  className: "sciauto-msg-action-btn",
                },
                h(CopyCloneSvg, { className: "size-3" }),
                copiedTurnKey === turnKey ? "已复制" : "复制全文",
              ),
              writable &&
                h(
                  "button",
                  {
                    type: "button",
                    "data-regenerate-msg": turnKey,
                    "aria-label": "重新生成本轮回复",
                    disabled: sending,
                    onClick: () => {
                      if (onRegenerateTurn) onRegenerateTurn(msg.turn || turnKey, prevUserPrompt);
                      else if (prevUserPrompt) onSubmitPrompt?.(prevUserPrompt);
                    },
                    className: "sciauto-msg-action-btn",
                  },
                  h(RefreshSvg, { className: "size-3" }),
                  "重新生成",
                ),
              msg.turn &&
                writable &&
                onForkTurn &&
                h(
                  "button",
                  {
                    type: "button",
                    "aria-label": "从此轮分叉新会话",
                    onClick: () => onForkTurn(msg.turn),
                    className: "sciauto-msg-action-btn",
                  },
                  h(GitForkSvg, { className: "size-3" }),
                  "分叉探索",
                ),
              writable &&
                onRewindTurn &&
                h(
                  "button",
                  {
                    type: "button",
                    "data-rewind-turn": turnKey,
                    "aria-label": "回退到此轮快照",
                    onClick: () => onRewindTurn(msg.turn || turnKey),
                    className: "sciauto-msg-action-btn",
                  },
                  h(RewindSvg, { className: "size-3" }),
                  "按轮回退",
                ),
            ),
          );
        }),

    goals.filter(goal=>goal.status==="running").map(goalCard),
    session?.active === "unknown" && h(UnconfirmedTurn,{
      key:JSON.stringify([activeProject?.id,session.id,session.unconfirmedJob,state.reason]),
      previousGrant:state.reason==="previous_grant" && state.label,
      sending,onRefresh:onRefreshSession,onRelease:state.reason==="previous_grant" ? null : onReleaseUnconfirmed,
    }),
    state.status!=="idle" && !pending && !livePreview && session?.active!=="unknown" &&
      h("p",{role:"status","data-conversation-state":state.status,className:"text-xs text-muted-foreground"},state.label),
    state.status!=="unknown" && h(LiveTurn,{pending,preview:livePreview,echoed,planSteps,onOpenLiveChat,phase}),
    h(SpecialTurnEcho,{outgoing,session,project:activeProject?.id}),
    h(ToolPermissionGateCard, { key:JSON.stringify([activeProject?.id,session?.id]), pendingTools,
      onAnswer:writable ? onAnswerTool : null, onRefresh:onRefreshSession }),
    h(AskQuestionDecisionCard, {
      turnDecision,
      sending: sending || modelSubmitBlocked,
      onSubmitDecision: (prompt, payload) => onSubmitPrompt?.(prompt, payload),
    }),
    h(PlanProceedGateCard, {
      key: turnDecision?.sourceJob,
      isPlanReady,
      turnDecision,
      sending: sending || modelSubmitBlocked,
      onRevisePlan: (note) => onSubmitPrompt?.(`/plan 请根据我的如下审阅意见修订上述方案，暂不写盘执行：${note}`),
      onApprovePlan,
    }),
    h(CircuitBreakerGateCard, {
      circuitBreaker: session?.preview?.circuitBreaker || session?.circuitBreaker || null,
      recentToolErrors,
      onFallbackToPlan: (prompt) => onSetDraft?.(prompt),
    }),
    h(ChatArchive, {key:JSON.stringify(["archive",activeProject?.id,session?.id]), project:activeProject?.id, session}),
    h(OpenSessionChangesSummaryBar, {
      project: activeProject?.id || "",
      chat: session?.id || "",
      fileChanges: session?.fileChanges || [],
      writable,
      request,
      onInsertPrompt: (p) => onSetDraft?.((d) => (d ? `${d}\n${p}` : p)),
      onOpenRewind: onRewindTurn ? () => onRewindTurn("") : null,
      onApplied: onRefreshSession,
    }),
  );
}
