// Pure Monochrome Studio Vector Graphics, Context Rings, Grayscale Sparklines & Quiet Editorial Starter Cards
import { n as react } from "./sciauto-jsx-runtime.js";
import { BookSvg, FlaskMveSvg, ChartSvg, EditPenSvg, CompassGuideSvg } from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;

export function AnimatedHeroEmblem() {
  return h(
    "div",
    { "data-hero-emblem": "true", className: "sciauto-hero-emblem", "aria-hidden": "true" },
    h(
      "svg",
      { xmlns: "http://www.w3.org/2000/svg", viewBox: "0 0 64 64", fill: "none", className: "size-full" },
      h("ellipse", {
        cx: 32,
        cy: 32,
        rx: 22,
        ry: 9.5,
        transform: "rotate(-45 32 32)",
        stroke: "currentColor",
        strokeOpacity: 0.85,
        strokeWidth: 2,
        strokeDasharray: "108",
        style: { "--dash-len": "108" },
        className: "sciauto-draw-path",
      }),
      h("ellipse", {
        cx: 32,
        cy: 32,
        rx: 22,
        ry: 9.5,
        transform: "rotate(45 32 32)",
        stroke: "currentColor",
        strokeOpacity: 0.45,
        strokeWidth: 1.75,
      }),
      h("circle", { cx: 32, cy: 32, r: 3.2, fill: "currentColor" }),
    ),
  );
}

export function RadialContextMeter({ pct = null, softPct = 75, hardPct = 82, size = 16, strokeWidth = 2.1, showCenter = false }) {
  const r = (size - strokeWidth * 2) / 2;
  const circ = 2 * Math.PI * r;
  const clamped = pct === null || !Number.isFinite(pct) ? 0 : Math.max(0, Math.min(100, pct));
  const offset = circ - (clamped / 100) * circ;
  const color =
    pct === null
      ? "var(--muted-foreground)"
      : Number.isFinite(hardPct) && clamped >= hardPct
        ? "var(--destructive)"
        : Number.isFinite(softPct) && clamped >= softPct
          ? "var(--accent-amber)"
          : "var(--foreground)";

  return h(
    "span",
    {
      "data-radial-meter": "true",
      className: "sciauto-radial-wrap",
      style: { width: `${size}px`, height: `${size}px` },
      "aria-hidden": "true",
    },
    h(
      "svg",
      { xmlns: "http://www.w3.org/2000/svg", viewBox: `0 0 ${size} ${size}`, fill: "none", className: "size-full" },
      h("circle", {
        cx: size / 2,
        cy: size / 2,
        r,
        stroke: "currentColor",
        strokeOpacity: 0.24,
        strokeWidth,
      }),
      pct !== null &&
        h("circle", {
          cx: size / 2,
          cy: size / 2,
          r,
          stroke: color,
          strokeWidth,
          strokeLinecap: "round",
          strokeDasharray: circ.toFixed(2),
          strokeDashoffset: offset.toFixed(2),
          transform: `rotate(-90 ${size / 2} ${size / 2})`,
          className: "sciauto-radial-arc",
        }),
    ),
    showCenter &&
      h(
        "span",
        { className: "sciauto-radial-center font-mono tabular-nums" },
        pct === null ? "—" : `${Math.round(clamped)}%`,
      ),
  );
}

export function DonutScoreRing({ score = 0, label = "", meta = "", tone = "emerald", size = 50, bars = null }) {
  const strokeWidth = 3.8;
  const r = (size - strokeWidth * 2) / 2;
  const circ = 2 * Math.PI * r;
  const unmeasured = score === null || score === undefined || Number.isNaN(Number(score));
  const clamped = unmeasured ? 0 : Math.max(0, Math.min(100, Number(score)));
  const offset = circ - (clamped / 100) * circ;
  const strokeColor = tone === "danger" ? "var(--destructive)" : tone === "amber" ? "var(--accent-amber)" : "var(--foreground)";
  return h(
    "div",
    { "data-donut-ring": "true", className: "sciauto-donut-card" },
    h(
      "div",
      { className: "sciauto-radial-wrap", style: { width: `${size}px`, height: `${size}px` }, "aria-hidden": "true" },
      h(
        "svg",
        { xmlns: "http://www.w3.org/2000/svg", viewBox: `0 0 ${size} ${size}`, fill: "none", className: "size-full" },
        h("circle", { cx: size / 2, cy: size / 2, r, stroke: "currentColor", strokeOpacity: 0.14, strokeWidth }),
        !unmeasured &&
          h("circle", {
            cx: size / 2,
            cy: size / 2,
            r,
            stroke: strokeColor,
            strokeWidth,
            strokeLinecap: "round",
            strokeDasharray: circ.toFixed(2),
            strokeDashoffset: offset.toFixed(2),
            transform: `rotate(-90 ${size / 2} ${size / 2})`,
            className: "sciauto-radial-arc",
          }),
      ),
      h(
        "span",
        { className: "sciauto-radial-center font-mono text-[11px] font-semibold tabular-nums text-foreground" },
        unmeasured ? "—" : `${Math.round(clamped)}%`,
      ),
    ),
    h(
      "div",
      { className: "min-w-0 flex-1 space-y-1" },
      h("strong", { className: "block truncate text-xs font-medium text-foreground" }, label),
      Array.isArray(bars) && bars.length > 0 &&
        h(
          "div",
          { className: "sciauto-micro-bars", "aria-hidden": "true" },
          bars.map((b, bi) =>
            h("span", {
              key: bi,
              style: { height: `${Math.max(3, Math.min(11, Math.round((b.ratio ?? 0.45) * 11)))}px` },
              className: `sciauto-micro-bar ${b.state === "ok" ? "sciauto-micro-bar-ok" : b.state === "warn" ? "sciauto-micro-bar-warn" : ""}`.trim(),
            }),
          ),
        ),
      meta && h("span", { className: "block truncate text-[10px] font-mono text-muted-foreground" }, meta),
    ),
  );
}

export function TokenCacheSparkline({ rounds = [] }) {
  const pts = Array.isArray(rounds) ? rounds.slice(-12) : [];
  if (!pts.length) return null;
  const W = 280, H = 44;
  const maxTok = Math.max(1, ...pts.map((r) => Number(r.inputTokens || 0) + Number(r.outputTokens || 0)));
  const xAt = (i) => (pts.length === 1 ? W / 2 : 8 + (i / (pts.length - 1)) * (W - 16));
  const yTok = (v) => H - 6 - (Math.min(maxTok, Math.max(0, v)) / maxTok) * (H - 12);
  const totalCoords = pts.map((r, i) => [xAt(i), yTok(Number(r.inputTokens || 0) + Number(r.outputTokens || 0))]);
  const cacheCoords = pts.map((r, i) => [xAt(i), yTok(Number(r.cacheReadTokens || 0))]);
  const lineD = (arr) => arr.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const areaD = (arr) => `${lineD(arr)} L${arr.at(-1)[0].toFixed(1)},${H - 4} L${arr[0][0].toFixed(1)},${H - 4} Z`;

  return h(
    "div",
    { "data-token-sparkline": "true", className: "sciauto-sparkline-box", "aria-hidden": "true" },
    h(
      "svg",
      { xmlns: "http://www.w3.org/2000/svg", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", fill: "none", className: "size-full" },
      pts.length > 1 && h("path", { d: areaD(totalCoords), fill: "var(--foreground)", fillOpacity: 0.08 }),
      pts.length > 1 && h("path", { d: areaD(cacheCoords), fill: "var(--foreground)", fillOpacity: 0.16 }),
      pts.length > 1 && h("path", { d: lineD(totalCoords), stroke: "var(--muted-foreground)", strokeWidth: 1.4, strokeLinecap: "round" }),
      pts.length > 1 && h("path", { d: lineD(cacheCoords), stroke: "var(--foreground)", strokeWidth: 1.5, strokeLinecap: "round" }),
      totalCoords.map(([cx, cy], idx) => h("circle", { key: `t-${idx}`, cx, cy, r: 1.8, fill: "var(--muted-foreground)" })),
      cacheCoords.map(([cx, cy], idx) => h("circle", { key: `c-${idx}`, cx, cy, r: 1.8, fill: "var(--foreground)" })),
    ),
  );
}

export function EmptyStateGraphic({ kind = "files", title = "暂无记录", hint = "", action = null }) {
  const artwork =
    kind === "figures"
      ? [
          h("rect", { key: 1, x: 8, y: 10, width: 32, height: 26, rx: 5, stroke: "currentColor", strokeOpacity: 0.35, strokeWidth: 1.5 }),
          h("path", { key: 2, d: "M14 29l7-8 6 5 7-10", stroke: "currentColor", strokeOpacity: 0.75, strokeWidth: 1.6, strokeLinecap: "round", strokeLinejoin: "round" }),
        ]
      : kind === "papers"
        ? [
            h("rect", { key: 1, x: 11, y: 8, width: 22, height: 28, rx: 3.5, stroke: "currentColor", strokeOpacity: 0.35, strokeWidth: 1.5 }),
            h("line", { key: 2, x1: 16, y1: 15, x2: 28, y2: 15, stroke: "currentColor", strokeOpacity: 0.5, strokeWidth: 1.5, strokeLinecap: "round" }),
            h("line", { key: 3, x1: 16, y1: 21, x2: 25, y2: 21, stroke: "currentColor", strokeOpacity: 0.35, strokeWidth: 1.5, strokeLinecap: "round" }),
          ]
        : kind === "memory"
          ? [
              h("circle", { key: 1, cx: 16, cy: 24, r: 4, stroke: "currentColor", strokeOpacity: 0.65, strokeWidth: 1.5 }),
              h("circle", { key: 2, cx: 32, cy: 15, r: 3.5, stroke: "currentColor", strokeOpacity: 0.45, strokeWidth: 1.5 }),
              h("circle", { key: 3, cx: 32, cy: 32, r: 3.5, stroke: "currentColor", strokeOpacity: 0.45, strokeWidth: 1.5 }),
              h("path", { key: 4, d: "M19.8 22l8.8-5.2M19.8 25.8l8.8 4.6", stroke: "currentColor", strokeOpacity: 0.3, strokeWidth: 1.4 }),
            ]
          : [
              h("path", {
                key: 1,
                d: "M9 15a3 3 0 0 1 3-3h7l3 3h14a3 3 0 0 1 3 3v14a3 3 0 0 1-3 3H12a3 3 0 0 1-3-3V15Z",
                stroke: "currentColor",
                strokeOpacity: 0.38,
                strokeWidth: 1.5,
              }),
              h("path", { key: 2, d: "M24 20v8M20 24h8", stroke: "currentColor", strokeOpacity: 0.72, strokeWidth: 1.6, strokeLinecap: "round" }),
            ];

  return h(
    "div",
    { "data-empty-graphic": kind, className: "sciauto-empty-graphic" },
    h(
      "div",
      { className: "sciauto-empty-icon-box", "aria-hidden": "true" },
      h("svg", { xmlns: "http://www.w3.org/2000/svg", viewBox: "0 0 48 48", fill: "none", className: "size-8" }, ...artwork),
    ),
    h("strong", { className: "text-xs font-medium text-foreground" }, title),
    hint && h("span", { className: "text-[11px] text-muted-foreground" }, hint),
    action,
  );
}

export const FIRST_TASK_SAMPLE = "请用下面两组虚构数据练习分析。A 组（秒）为 8、9、10、9、14，B 组（秒）为 6、8、7、9、10。请列出各组样本量、平均值和中位数，比较差异，并解释样本量对结论的限制。只在对话中回答，无需读取或修改文件。";

export function IllustratedStarterDeck({ onSelectPrompt, onOpenTour, firstTask = false, sampleReady = false }) {
  const actions = [
    ...(firstTask ? [["试用示例", FlaskMveSvg, onSelectPrompt, FIRST_TASK_SAMPLE]] : []),
    ["文献调研", BookSvg, onSelectPrompt, "检索当前课题近五年代表性文献，整理研究方法与主要结论。"],
    ...(!firstTask ? [["实验方案", FlaskMveSvg, onSelectPrompt, "/plan 围绕当前研究问题设计对照实验方案、样本划分与评估指标。"]] : []),
    ["数据分析", ChartSvg, onSelectPrompt, "/goal 读取项目数据，完成统计检验并绘制矢量图表。"],
    ["论文润色", EditPenSvg, onSelectPrompt, "核对当前文稿中的数据结论与引用格式，并优化学术表达。"],
    ["使用指南", CompassGuideSvg, onOpenTour, 0, { "data-tour-starter-card": "true" }],
  ].filter(([, , run]) => typeof run === "function");
  if (!actions.length) return null;

  return h("section", {
    "data-illustrated-starter-deck": "true",
    "aria-label": "快捷开始",
    className: "sciauto-starter-deck",
  },
    sampleReady && h("p", { role:"status", className:"text-center text-xs text-muted-foreground mb-2" },
      "示例已填入，可直接修改。确认后点击发送，查看两组数据的差异。"),
    h("div", { className: "sciauto-starter-pill-row" },
      actions.map(([label, Icon, run, value, attrs]) =>
        h("button", {
          key: label,
          type: "button",
          className: "sciauto-starter-action",
          ...attrs,
          onClick: () => run(value),
        }, h(Icon), label),
      ),
    ),
  );
}
