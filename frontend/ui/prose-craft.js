// Pure-MIT Claude-inspired Editorial Serif / Geist Sans reading typography, 4 response style presets, and collapsible Thinking duration card.
import { n as react } from "./sciauto-jsx-runtime.js";
import * as iconsMod from "./sciauto-icons.js";

const React = react(),
  h = React.createElement;

const ChevronDownSvg = iconsMod.ChevronDownSvg || (() => null);
const ChevronRightSvg = iconsMod.ChevronRightSvg || (() => null);
const CheckSvg = iconsMod.CheckSvg || (() => null);

const STORAGE_KEY = "sciauto.prose.craft";

export const PROSE_FONTS = [
  ["sans", "现代无衬线", "Geist · 清晰紧凑"],
  ["serif", "学术衬线", "Editorial · 刊物长文"],
];

export const RESPONSE_STYLES = [
  ["concise", "精炼直达", "省去寒暄铺垫，直接给出结论、数据与可执行步骤"],
  ["rigorous", "严谨推导", "完整展开假设前提、数学推导过程与误差边界"],
  ["reviewer", "审稿人视角", "按国际顶刊同行评审标准审视实验设计与统计效力"],
  ["feynman", "费曼启发", "借助直觉类比与递进示例拆解复杂机制"],
];

const STYLE_DIRECTIVES = {
  concise: "【表达风格：精炼直达 — 省略套话铺垫，直接给出核心结论、关键公式与可执行证据】",
  rigorous: "【表达风格：严谨推导 — 明确列出前提假设、完整推导步骤、量纲核对与适用边界】",
  reviewer: "【表达风格：审稿人视角 — 以严格同行评审尺度指出潜在混淆变量、统计效力缺口与替代解释】",
  feynman: "【表达风格：费曼启发 — 先给出清晰的物理/机制直觉，再衔接严格数学与实验表达】",
};

function normalizeCraft(raw = {}) {
  const font = raw?.font === "serif" ? "serif" : "sans";
  const validStyles = new Set(["", "concise", "rigorous", "reviewer", "feynman"]);
  const style = validStyles.has(String(raw?.style || "")) ? String(raw?.style || "") : "";
  return { font, style };
}

export function syncProseCraftDom(craft) {
  const norm = normalizeCraft(craft);
  if (typeof document !== "undefined" && document.documentElement) {
    if (!document.documentElement.dataset) document.documentElement.dataset = {};
    document.documentElement.dataset.sciautoProse = norm.font;
    document.documentElement.dataset.sciautoResponseStyle = norm.style || "default";
  }
  return norm;
}

export function readProseCraft() {
  try {
    const saved = globalThis.localStorage?.getItem(STORAGE_KEY);
    if (saved) return normalizeCraft(JSON.parse(saved));
  } catch {}
  return { font: "sans", style: "" };
}

export function readActiveResponseStyle() {
  const craftStyle = readProseCraft().style;
  if (craftStyle) return craftStyle;
  try {
    const legacy = String(globalThis.localStorage?.getItem?.("sciauto.responseStyle") || "").trim().toLowerCase();
    const aliasMap = {
      concise: "concise",
      rigorous: "rigorous",
      formal_sci: "rigorous",
      reviewer: "reviewer",
      feynman: "feynman",
      explanatory: "feynman",
    };
    return aliasMap[legacy] || "";
  } catch {
    return "";
  }
}

export function writeProseCraft(patch = {}) {
  const current = readProseCraft();
  const next = normalizeCraft({ ...current, ...(typeof patch === "function" ? patch(current) : patch) });
  try {
    globalThis.localStorage?.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {}
  syncProseCraftDom(next);
  if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
    try {
      window.dispatchEvent(new CustomEvent("sciauto-prose-craft-changed", { detail: next }));
    } catch {}
  }
  return next;
}

export function applyResponseStyleDirective(prompt, explicitStyle = null) {
  const text = String(prompt ?? "");
  const trimmed = text.trim();
  if (!trimmed || trimmed.startsWith("/")) return text;
  const activeStyle = explicitStyle !== null ? explicitStyle : readProseCraft().style;
  const directive = activeStyle ? STYLE_DIRECTIVES[activeStyle] : "";
  if (!directive || trimmed.startsWith("【表达风格：")) return text;
  return `${directive}\n${text}`;
}

export function ProseCraftPopoverTrigger({ disabled = false }) {
  const [open, setOpen] = React.useState(false);
  const [craft, setCraft] = React.useState(() => syncProseCraftDom(readProseCraft()));
  const hostRef = React.useRef(null);

  React.useEffect(() => {
    syncProseCraftDom(craft);
    if (typeof window === "undefined") return;
    const onSync = () => setCraft(syncProseCraftDom(readProseCraft()));
    window.addEventListener("sciauto-prose-craft-changed", onSync);
    return () => window.removeEventListener("sciauto-prose-craft-changed", onSync);
  }, []);

  React.useEffect(() => {
    if (!open || typeof document === "undefined") return;
    const onDown = (ev) => {
      if (hostRef.current?.contains && !hostRef.current.contains(ev.target)) setOpen(false);
    };
    const onKey = (ev) => {
      if (ev.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const activeStyleRow = RESPONSE_STYLES.find(([id]) => id === craft.style);
  const selectFont = (fontId) => setCraft(writeProseCraft({ font: fontId }));
  const selectStyle = (styleId) => setCraft(writeProseCraft({ style: craft.style === styleId ? "" : styleId }));

  return h(
    "div",
    { ref: hostRef, "data-prose-craft-host": "true", className: "sciauto-prose-wrap" },
    h(
      "button",
      {
        type: "button",
        "data-prose-craft-trigger": "true",
        "aria-label": "阅读排版与表达风格",
        "aria-expanded": open,
        disabled,
        "data-sciauto-tip": `阅读排版：${craft.font === "serif" ? "学术衬线" : "现代无衬线"}${activeStyleRow ? ` · 风格：${activeStyleRow[1]}` : ""}`,
        onClick: () => setOpen((v) => !v),
        className: "sciauto-prose-trigger",
      },
      h(
        "span",
        { className: craft.font === "serif" ? "sciauto-prose-font-sample-serif" : "sciauto-prose-font-sample" },
        "Aa",
      ),
      activeStyleRow && h("span", { className: "sciauto-prose-badge" }, activeStyleRow[1]),
    ),
    open &&
      h(
        "div",
        {
          role: "dialog",
          "aria-label": "阅读排版与表达风格设置",
          "data-prose-craft-popover": "true",
          className: "sciauto-prose-popover",
        },
        h(
          "div",
          { className: "sciauto-prose-head" },
          h("span", null, "阅读排版与回复风格"),
          h(
            "button",
            {
              type: "button",
              "aria-label": "关闭排版浮层",
              onClick: () => setOpen(false),
              className: "sciauto-prose-close",
            },
            "×",
          ),
        ),
        h("div", { className: "sciauto-prose-section-title" }, "阅读区字体"),
        h(
          "div",
          { className: "sciauto-prose-font-grid" },
          PROSE_FONTS.map(([id, title, subtitle]) =>
            h(
              "button",
              {
                key: id,
                type: "button",
                "data-prose-font-choice": id,
                "data-active": String(craft.font === id),
                "aria-pressed": craft.font === id,
                onClick: () => selectFont(id),
                className: "sciauto-prose-font-card",
              },
              h(
                "span",
                { className: id === "serif" ? "sciauto-prose-font-sample-serif" : "sciauto-prose-font-sample" },
                "Aa 科研",
              ),
              h("strong", { className: "sciauto-prose-font-meta" }, title),
              h("span", { className: "sciauto-prose-style-desc" }, subtitle),
            ),
          ),
        ),
        h("div", { className: "sciauto-prose-section-title" }, "回复表达风格（再次点击恢复默认）"),
        h(
          "div",
          { className: "sciauto-prose-style-list" },
          RESPONSE_STYLES.map(([id, title, desc]) => {
            const active = craft.style === id;
            return h(
              "button",
              {
                key: id,
                type: "button",
                "data-response-style-choice": id,
                "data-active": String(active),
                "aria-pressed": active,
                onClick: () => selectStyle(id),
                className: "sciauto-prose-style-row",
              },
              h(
                "span",
                { className: "sciauto-prose-font-meta" },
                h("strong", null, title),
                h("span", { className: "sciauto-prose-style-desc" }, desc),
              ),
              active && h(CheckSvg, { className: "size-3.5 shrink-0" }),
            );
          }),
        ),
      ),
  );
}

export function CollapsibleThinkingCard({ thinking, elapsedSeconds = null, elapsedMs = null, streaming = false }) {
  const text = String(thinking || "").trim();
  const [open, setOpen] = React.useState(() => Boolean(streaming));

  React.useEffect(() => {
    if (!streaming) setOpen(false);
  }, [streaming]);

  if (!text) return null;

  const explicitSec =
    Number.isFinite(Number(elapsedSeconds)) && Number(elapsedSeconds) > 0
      ? Number(elapsedSeconds)
      : Number.isFinite(Number(elapsedMs)) && Number(elapsedMs) > 0
        ? Number(elapsedMs) / 1000
        : null;
  const estSec = Math.max(0.8, Math.min(45, Math.round((text.length / 85) * 10) / 10));
  const secLabel = explicitSec !== null ? `${explicitSec.toFixed(1)}s` : `${estSec.toFixed(1)}s`;
  const lines = text.split(/\r?\n/).filter((l) => l.trim()).length;

  return h(
    "div",
    {
      "data-thinking-block": "true",
      "data-claude-thinking-card": "true",
      "data-streaming": String(Boolean(streaming)),
      className: "sciauto-thinking-card",
    },
    h(
      "button",
      {
        type: "button",
        "data-thinking-toggle": "true",
        "aria-expanded": open,
        onClick: () => setOpen((v) => !v),
        className: "sciauto-thinking-toggle",
      },
      h("span", { className: "sciauto-thinking-dot" }),
      h("span", null, streaming ? "正在思考推理过程…" : `思考过程 · ${secLabel}`),
      h("span", { className: "sciauto-thinking-meta" }, `${lines} 段推导`),
      open ? h(ChevronDownSvg, { className: "size-3 shrink-0" }) : h(ChevronRightSvg, { className: "size-3 shrink-0" }),
    ),
    open &&
      h(
        "pre",
        {
          "data-thinking-body": "true",
          className: "sciauto-thinking-body",
        },
        text,
      ),
  );
}
