import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { GaugeMeterSvg, SparklesSvg } from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;
const useMemoSafe = React.useMemo || ((fn) => fn());

function renderProgressRing(pct, radius, boxSize, className, strokeWidth, minPct = 0, warnAt = 75, critAt = 82) {
  const circ = 2 * Math.PI * radius;
  const effPct = pct > 0 ? Math.max(pct, minPct) : 0;
  const dash = Math.min(circ, (effPct / 100) * circ);
  const half = boxSize / 2;
  const stroke = pct >= critAt ? "#FB7185" : pct >= warnAt ? "#F59E0B" : "#2DD4BF";
  return h(
    "svg",
    { viewBox: `0 0 ${boxSize} ${boxSize}`, className, "aria-hidden": "true" },
    h("circle", { cx: half, cy: half, r: radius, fill: "none", stroke: "currentColor", strokeOpacity: minPct ? 0.16 : 0.14, strokeWidth }),
    (minPct ? pct !== null : true) &&
      h("circle", {
        cx: half,
        cy: half,
        r: radius,
        fill: "none",
        stroke,
        strokeWidth,
        strokeLinecap: "round",
        strokeDasharray: `${dash.toFixed(1)} ${circ.toFixed(1)}`,
        transform: `rotate(-90 ${half} ${half})`,
      }),
  );
}

const SEGMENT_META = [
  { key: "system", altKey: "system_and_rules", label: "系统与规则", color: "#38BDF8" },
  { key: "instructions", altKey: null, label: "工程指令", color: "#60A5FA" },
  { key: "memory", altKey: null, label: "证据记忆", color: "#2DD4BF" },
  { key: "tools", altKey: "tool_io", label: "工具与输出", color: "#818CF8" },
  { key: "history", altKey: "conversation", label: "对话历史", color: "#34D399" },
  { key: "attachments", label: "附件文本", color: "#F59E0B" },
  { key: "images", altKey: "figures_vision", label: "发送图片", color: "#FBBF24" },
];

export function parseWindowTokens(windowLabel) {
  if (!windowLabel) return null;
  const text = String(windowLabel).trim().toLowerCase();
  const match = text.match(/^(\d+(?:\.\d+)?)\s*([mk])?(?:\s*tokens?)?$/);
  if (!match) return null;
  const num = Number(match[1]);
  if (!Number.isFinite(num) || num <= 0) return null;
  if (match[2] === "m") return Math.round(num * 1000000);
  if (match[2] === "k") return Math.round(num * 1000);
  return Math.round(num);
}

export function estimateQuickContext(messages = [], telemetry = null, windowLabel = "") {
  const budget = parseWindowTokens(windowLabel);
  let chars = 0;
  for (const msg of messages || []) {
    chars += String(msg?.content || "").length;
    if (msg?.thinking) chars += String(msg.thinking).length;
    if (msg?.tool?.value) chars += String(msg.tool.value).length;
    if (Array.isArray(msg?.tools)) {
      for (const t of msg.tools) chars += String(t?.value || "").length;
    }
  }
  const msgEstimate = chars > 0 ? Math.max(12, Math.ceil(chars / 3.6)) : 0;
  const used = msgEstimate;
  const pct = budget > 0 ? Math.round(used / budget * 1000) / 10 : null;
  return { used, budget, pct };
}

export function ContextAnatomyRing({ anatomy, onCompact, compacting = false, embedded = false, softWatermarkPct = 75, hardWatermarkPct = 82 }) {
  if(anatomy?.unavailable)return h("p",{role:"alert","data-context-anatomy":"unavailable"},"读取发送样本失败，请重新打开或刷新");
  if (!anatomy) return h("p", { role: "status", className: "text-xs text-muted-foreground" }, "尚无本会话的实际发送记录");
  if(anatomy.stale)return h("p",{role:"status","data-context-anatomy":"stale"},"历史样本，等待当前请求");
  const budget = Number(anatomy.modelWindow || anatomy.budgetTokens || 0);
  const total = Number(anatomy.totalEstimatedTokens || anatomy.totalTokens || 0);
  const pct = Number.isFinite(anatomy.utilizationPct) ? Math.round(anatomy.utilizationPct*10)/10 : null;
  const softW = Number(anatomy.softWatermarkPct || softWatermarkPct || 75);
  const hardW = Number(anatomy.hardWatermarkPct || hardWatermarkPct || 82);
  const rawSegs = anatomy.segments || anatomy.buckets || {};

  const rows = SEGMENT_META.map((m) => {
    const rawVal = rawSegs[m.key] ?? (m.altKey ? rawSegs[m.altKey] : 0);
    const tokens = typeof rawVal === "object" && rawVal !== null ? Number(rawVal.tokens || 0) : Number(rawVal || 0);
    return { ...m, tokens };
  }).filter((r) => r.tokens > 0);

  return h(
    "section",
    {
      "aria-label": "上下文构成解剖仪",
      "data-context-anatomy": "true",
      className: embedded ? "space-y-2 text-xs" : "space-y-2.5 rounded-2xl border bg-card/50 p-3 text-xs",
    },
    h(
      "div",
      { className: "flex items-center justify-between gap-3" },
      h(
        "div",
        { className: "flex items-center gap-2.5" },
        renderProgressRing(pct, 18, 44, "size-10 shrink-0", 4, 0, softW, hardW),
        h(
          "div",
          { className: "min-w-0" },
          h(
            "div",
            { className: "flex items-center gap-1.5 font-medium whitespace-nowrap text-foreground" },
            h(GaugeMeterSvg, { className: "size-3.5 shrink-0 text-teal-400" }),
            h("span", null, "上下文构成解剖"),
          ),
          h(
            "p",
            { className: "font-mono text-[11px] tabular-nums text-muted-foreground" },
            anatomy.stale ? "历史样本，等待当前请求" : budget && pct!==null ? `${total.toLocaleString()} / ${budget.toLocaleString()} tokens (${pct}%)` : `${total.toLocaleString()} tokens（估算，窗口尚未报告）`,
          ),
        ),
      ),
      onCompact
        ? h(
            Button,
            {
              type: "button",
              size: "sm",
              variant: "outline",
              disabled: compacting,
              onClick: onCompact,
              "aria-label": "语义级压缩上下文",
              className: "h-7 shrink-0 gap-1.5 rounded-full px-2.5 text-xs whitespace-nowrap",
            },
            h(SparklesSvg, { className: "size-3.5" }),
            h("span", null, compacting ? "整理中…" : "语义整理"),
          )
        : null,
    ),
    rows.length > 0
      ? h(
          "div",
          { className: embedded ? "grid grid-cols-2 gap-1.5" : "grid grid-cols-2 gap-1.5 sm:grid-cols-3" },
          rows.map((r) =>
            h(
              "div",
              { key: r.key, className: "flex items-center justify-between gap-1.5 rounded-lg border bg-background/60 px-2 py-1" },
              h(
                "span",
                { className: "inline-flex items-center gap-1.5 truncate text-[11px]" },
                h("span", { className: "size-2 shrink-0 rounded-full", style: { backgroundColor: r.color } }),
                r.label,
              ),
              h("code", { className: "font-mono text-[11px] tabular-nums text-muted-foreground" }, r.tokens.toLocaleString()),
            ),
          ),
        )
      : null,
    h(
      "div",
      { "data-dual-watermark-bar": "true", className: "space-y-1 rounded-xl border bg-background/50 px-2.5 py-1.5 text-[11px]" },
      h(
        "div",
        { className: "relative h-2 w-full overflow-hidden rounded-full bg-muted" },
        pct !== null &&
          h("div", {
            className: pct >= hardW ? "h-full bg-rose-500" : pct >= softW ? "h-full bg-amber-500" : "h-full bg-teal-500",
            style: { width: `${Math.min(100, Math.max(0, pct))}%` },
          }),
        h("span", { title: `软预警水位 ${softW}%`, className: "absolute top-0 bottom-0 w-0.5 bg-amber-400", style: { left: `${softW}%` } }),
        h("span", { title: `硬临界水位 ${hardW}%`, className: "absolute top-0 bottom-0 w-0.5 bg-rose-400", style: { left: `${hardW}%` } }),
      ),
      h(
        "div",
        { className: "flex flex-wrap items-center justify-between gap-1 font-mono text-[10px] text-muted-foreground tabular-nums" },
        h("span", null, `软水位 ${softW}% · 静默维护 Process.md`),
        h("span", null, `硬水位 ${hardW}% · 步边界切净窗续跑`),
      ),
    ),
  );
}

export function ContextMicroRing({
  project,
  chatId,
  modelId="",
  sampleRevision="",
  messages = [],
  telemetry = null,
  telemetrySummary = "",
  windowLabel = "",
  onCompact,
  request,
  disabled = false,
}) {
  const [open, setOpen] = React.useState(false);
  const scope = `${project || ""}\0${chatId || ""}\0${modelId || ""}\0${sampleRevision || ""}\0${messages.length}\0${messages.at(-1)?.turn ?? ""}`;
  const [received, setReceived] = React.useState(null);
  const remoteAnatomy=received?.scope===scope ? received.anatomy : null;
  const failed=received?.scope===scope && received.failed;
  const [compacting, setCompacting] = React.useState(false);
  const wrapRef = React.useRef(null);

  React.useEffect(() => {
    setOpen(false);
  }, [project, chatId,modelId]);

  React.useEffect(() => {
    let active = true;
    if (project && chatId && typeof request === "function") {
      request("lab-resources", { project, op: "r12-context-anatomy", args: { chat: chatId,model:modelId } })
        .then((res) => {
          if (active && res) setReceived({scope,anatomy:res.anatomy || null});
        })
        .catch(() => {if(active)setReceived({scope,anatomy:null,failed:true});});
    }
    return () => { active = false; };
  }, [scope, request]);

  React.useEffect(() => {
    if (!open || typeof document === "undefined") return;
    function handleOutside(event) {
      if (wrapRef.current && !wrapRef.current.contains(event.target)) setOpen(false);
    }
    function handleKey(event) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleKey);
    };
  }, [open]);

  const quick = useMemoSafe(() => estimateQuickContext(messages, telemetry, windowLabel), [messages, telemetry, windowLabel]);
  const livePct = failed || remoteAnatomy?.stale ? null : remoteAnatomy
    ? (Number.isFinite(remoteAnatomy.utilizationPct)?Math.round(remoteAnatomy.utilizationPct*10)/10:null)
    : quick.pct;
  const showNumericBadge = livePct >= 65;

  async function triggerCompact() {
    if (compacting || disabled || !onCompact) return;
    setCompacting(true);
    try {
      await Promise.resolve(onCompact());
      setOpen(false);
    } finally {
      setCompacting(false);
    }
  }

  const fallbackAnatomy =
    remoteAnatomy ||
    (quick.used > 0
      ? {
          totalEstimatedTokens: quick.used,
          modelWindow: quick.budget,
          utilizationPct: quick.pct,
          buckets: { conversation: quick.used },
        }
      : null);

  const state=failed?"读取失败":remoteAnatomy?.stale?"历史样本，等待当前请求":remoteAnatomy?"最近发送样本，token 估算":"当前文本估算";
  const tipText="上下文窗口 "+(livePct===null?"未知":livePct+"%")+" · "+state+(telemetrySummary?" · "+telemetrySummary:"");
  return h(
    "div",
    { ref: wrapRef, className: "relative inline-flex items-center" },
    h(
      "button",
      {
        type: "button",
        "data-context-micro-ring": "true",
        "aria-label": "上下文与用量诊断",
        "aria-expanded": open,
        title: tipText,
        onClick: () => setOpen((v) => !v),
        className:
          "sciauto-composer-pill inline-flex h-7.5 items-center gap-1 rounded-full px-1.5 text-xs text-muted-foreground transition-colors hover:bg-muted/70 hover:text-foreground",
      },
      renderProgressRing(livePct, 7, 20, "size-4.5 shrink-0", 2.2, 4, 75, 82),
      showNumericBadge
        ? h(
            "span",
            {
              className: `font-mono text-[11px] tabular-nums ${livePct >= 82 ? "text-rose-400" : "text-amber-400"}`,
            },
            `${livePct}%`,
          )
        : null,
    ),
    open
      ? h(
          "div",
          {
            role: "dialog",
            "aria-label": "上下文与 Token 用量浮层",
            className:
              "sciauto-popover-panel absolute right-0 bottom-full z-[75] mb-2 w-[min(23.5rem,calc(100vw-2rem))] space-y-2.5 rounded-2xl border bg-popover p-3 text-xs text-popover-foreground shadow-xl",
          },
          h(
            "div",
            { className: "flex items-center justify-between gap-2 border-b pb-2" },
            h(
              "div",
              { className: "flex items-center gap-1.5 font-medium text-foreground" },
              h("span", null, "上下文窗口与会话用量"),
              windowLabel
                ? h("code", { className: "rounded-full border bg-muted/50 px-1.5 py-0.2 font-mono text-[10px] text-muted-foreground" }, windowLabel)
                : null,
            ),
            h(
              "button",
              {
                type: "button",
                "aria-label": "关闭用量浮层",
                onClick: () => setOpen(false),
                className: "inline-flex size-6 items-center justify-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground",
              },
              "×",
            ),
          ),
          h(ContextAnatomyRing, {
            anatomy: failed?{unavailable:true}:fallbackAnatomy,
            onCompact: !disabled && onCompact ? triggerCompact : null,
            compacting,
            embedded: true,
          }),
          telemetrySummary
            ? h(
                "div",
                { className: "rounded-xl border bg-muted/35 px-2.5 py-1.5 font-mono text-[11px] tabular-nums text-muted-foreground" },
                telemetrySummary,
              )
            : null,
        )
      : null,
  );
}

export function SemanticCompactPreview({ preview, collapseWhenEmpty = false }) {
  if (!preview?.diffReport) return null;
  const { kept = [], foldedTurns = [], memoryCandidates = [] } = preview.diffReport;
  const imageBudget = preview.state?.imageBudget;
  const totalCount = kept.length + foldedTurns.length + memoryCandidates.length;

  if (collapseWhenEmpty && totalCount === 0) {
    return h(
      "div",
      {
        "aria-label": "语义压缩三栏预览",
        "data-semantic-compact-preview": "true",
        "data-compact-empty": "true",
        className: "flex flex-wrap items-center justify-between gap-2 rounded-xl border border-dashed bg-card/25 px-3 py-2 text-xs text-muted-foreground",
      },
      h("span", null, "尚未执行上下文压缩 · 触发语义整理后将自动保留阴性结论与 @turn 原文索引"),
      imageBudget
        ? h("span", { className: "font-mono text-[11px] tabular-nums" }, `图件保留上限 ${imageBudget.maxKept ?? imageBudget.kept ?? 0}`)
        : null,
    );
  }

  const column = (title, items, emptyText) =>
    h(
      "div",
      { className: "space-y-1 rounded-xl border bg-background/60 p-2" },
      h("h4", { className: "font-medium text-foreground" }, `${title} (${items.length})`),
      items.length === 0
        ? h("p", { className: "text-[11px] text-muted-foreground" }, emptyText)
        : h(
            "ul",
            { className: "max-h-32 space-y-1 overflow-y-auto text-[11px] text-muted-foreground" },
            items.map((txt, idx) => h("li", { key: idx, className: "break-words" }, String(txt))),
          ),
    );

  return h(
    "section",
    {
      "aria-label": "语义压缩三栏预览",
      "data-semantic-compact-preview": "true",
      className: "space-y-2 rounded-2xl border bg-card/40 p-3 text-xs",
    },
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h("strong", { className: "font-medium text-foreground" }, "上下文压缩对照（保留阴性结论与 @turn 唤回）"),
      imageBudget
        ? h(
            "span",
            { className: "font-mono text-[11px] tabular-nums text-muted-foreground" },
            `图件预算：保留 ${imageBudget.kept} 项 · 仅保留历史引用 ${imageBudget.downgraded} 张`,
          )
        : null,
    ),
    h(
      "div",
      { className: "grid gap-2 md:grid-cols-3" },
      column("钉住保留", kept, "尚无钉住约束或阴性结论"),
      column("折叠轮次", foldedTurns, "尚无被折叠历史轮次"),
      column("记忆入库候选", memoryCandidates.map((m) => m.title || m), "尚无待提取记忆候选"),
    ),
  );
}
