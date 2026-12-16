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

const validCount=value=>Number.isSafeInteger(value) && value>=0;
const observed=r=>!r.usageEstimated && validCount(r.inputTokens);
const hasCache=r=>observed(r) && validCount(r.cacheReadTokens) && r.cacheReadTokens<=r.inputTokens;
const sum=(rows,key)=>rows.reduce((n,r)=>n+r[key],0);

function FamilyUsage({family}) {
  const {parentTokens,children=[],familyTotalTokens,estimatedTokens,incompleteUsageRounds}=family;
  if(family.hasUsage===false) return null;
  const childTokens=sum(children,"totalTokens");
  if(!validCount(parentTokens)||!validCount(childTokens)||familyTotalTokens!==parentTokens+childTokens) return null;
  return h("div",{"data-family-tokens":"true",className:"sciauto-family-usage"},
    h("strong",null,"已记录合计 "+familyTotalTokens.toLocaleString()+" Token"),
    estimatedTokens>0 && h("span",null," · 含估算 "+estimatedTokens.toLocaleString()),
    incompleteUsageRounds>0 && h("span",null," · "+incompleteUsageRounds+" 轮不完整"),
    familyTotalTokens>0 && h("div",{"aria-hidden":"true"},
      h("span",{style:{width:100*parentTokens/familyTotalTokens+"%"}})),
    h("p",null,"主会话 "+parentTokens.toLocaleString()+" · 子任务 "+childTokens.toLocaleString()+"（最近 "+children.length+" 路）"));
}

export function UsageOverview({rows,family,session}) {
  const covered=rows.filter(hasCache);
  const input=sum(covered,"inputTokens");
  const score=input ? sum(covered,"cacheReadTokens")*100/input : null;
  return h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
    h(DonutScoreRing,{label:session?"会话缓存占比":"进程缓存占比",score,size:48,
      meta:"最近窗口 · 缓存实报 "+covered.length+" / "+rows.length+" 轮"}),
    family && h(FamilyUsage,{family}),
    !rows.length && h("span",{className:"text-xs text-muted-foreground"},session?"暂无本会话用量记录":"暂无进程用量记录"));
}

function series(values,xAt,yAt,name,color) {
  let path="";
  const dots=values.map((v,i)=>{
    if(v===null) return null;
    const cx=xAt(i),cy=yAt(v);
    path+=(validCount(values[i-1])?"L":"M")+cx.toFixed(1)+","+cy.toFixed(1);
    return h("circle",{key:i,cx,cy,r:2,fill:color,"data-token-point":name});
  });
  return h("g",null,path && h("path",{d:path,stroke:color,strokeWidth:1.5}),dots);
}

export function TokenCacheSparkline({ rounds = [] }) {
  const pts=Array.isArray(rounds)?rounds.slice(-12):[];
  if(!pts.length) return null;
  const totals=pts.map(r=>observed(r)&&validCount(r.outputTokens)?r.inputTokens+r.outputTokens:null);
  const cached=pts.map(r=>hasCache(r)?r.cacheReadTokens:null);
  const peak=Math.max(1,...totals,...cached);
  const x=i=>pts.length===1?140:8+i*264/(pts.length-1);
  const y=n=>38-n*32/peak;
  return h("div",{"data-token-sparkline":"true",className:"space-y-1"},
    h("div",{className:"sciauto-sparkline-box","aria-hidden":"true"},
      h("svg",{viewBox:"0 0 280 44",preserveAspectRatio:"none",fill:"none",className:"size-full"},
        series(totals,x,y,"total","var(--foreground)"),series(cached,x,y,"cache","var(--accent-emerald)"))),
    h("div",{className:"text-[11px]"},"最近 "+pts.length+" 轮 · 实报输入＋输出",
      h("span",{style:{color:"var(--accent-emerald)"}},"  /  其中缓存读取"),
      h("span",{className:"text-muted-foreground"}," · 缺报或估算处断开")));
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
