// Clean-room academic Markdown & Structured LaTeX Math renderer:
// GFM 3-line booktabs tables, stacked fractions (\frac), overbar radicals (\sqrt), big-operator limits (\sum/\int/\prod/\lim),
// matrices & aligned/cases blocks (\begin{pmatrix|bmatrix|matrix|cases|aligned}), blockquotes, links & code copy.
import { n as react } from "./sciauto-jsx-runtime.js";
import { MermaidDiagramCard, CarouselCard, SandboxedGenerativeWidget } from "../../ui/generative-artifacts.js";

const React = react(),
  h = React.createElement;

const CALLIGRAPHIC_MAP = {
  A: "𝒜", B: "ℬ", C: "𝒞", D: "𝒟", E: "ℰ", F: "ℱ", G: "𝒢", H: "ℋ", I: "ℐ", J: "𝒥", K: "𝒦", L: "ℒ", M: "ℳ",
  N: "𝒩", O: "𝒪", P: "𝒫", Q: "𝒬", R: "ℛ", S: "𝒮", T: "𝒯", U: "𝒰", V: "𝒱", W: "𝒲", X: "𝒳", Y: "𝒴", Z: "𝒵",
};
const BLACKBOARD_MAP = { C: "ℂ", E: "𝔼", N: "ℕ", P: "ℙ", Q: "ℚ", R: "ℝ", Z: "ℤ" };
const ACCENT_COMBINERS = { hat: "\u0302", bar: "\u0304", tilde: "\u0303", vec: "\u20d7", dot: "\u0307" };

const LATEX_SYMBOLS = [
  [/\\mathcal\{([A-Z])\}/g, (_m, ch) => CALLIGRAPHIC_MAP[ch] || ch],
  [/\\mathbb\{([A-Z])\}/g, (_m, ch) => BLACKBOARD_MAP[ch] || ch],
  [/\\(hat|bar|tilde|vec|dot)\{([^{}])\}/g, (_m, acc, ch) => ch + (ACCENT_COMBINERS[acc] || "")],
  [/\\(?:text|mathrm|mathbf|operatorname)\{([^{}]*)\}/g, "$1"],
  [/\\AA(?![a-zA-Z])/g, "Å"],
  [/\\left\s*/g, ""],
  [/\\right\s*/g, ""],
  [/\\\{/g, "{"],
  [/\\\}/g, "}"],
  [/\\\|/g, "‖"],
  [/\\[,;:! ]/g, " "],
  [/\\(ln|log|exp|sin|cos|tan|min|max|sup|inf|arg|det|tr)(?![a-zA-Z])/g, "$1"],
  [/\\alpha(?![a-zA-Z])/g, "α"],
  [/\\beta(?![a-zA-Z])/g, "β"],
  [/\\gamma(?![a-zA-Z])/g, "γ"],
  [/\\delta(?![a-zA-Z])/g, "δ"],
  [/\\(?:varepsilon|epsilon)(?![a-zA-Z])/g, "ε"],
  [/\\zeta(?![a-zA-Z])/g, "ζ"],
  [/\\eta(?![a-zA-Z])/g, "η"],
  [/\\theta(?![a-zA-Z])/g, "θ"],
  [/\\kappa(?![a-zA-Z])/g, "κ"],
  [/\\lambda(?![a-zA-Z])/g, "λ"],
  [/\\mu(?![a-zA-Z])/g, "μ"],
  [/\\nu(?![a-zA-Z])/g, "ν"],
  [/\\xi(?![a-zA-Z])/g, "ξ"],
  [/\\pi(?![a-zA-Z])/g, "π"],
  [/\\rho(?![a-zA-Z])/g, "ρ"],
  [/\\sigma(?![a-zA-Z])/g, "σ"],
  [/\\tau(?![a-zA-Z])/g, "τ"],
  [/\\(?:varphi|phi)(?![a-zA-Z])/g, "φ"],
  [/\\chi(?![a-zA-Z])/g, "χ"],
  [/\\psi(?![a-zA-Z])/g, "ψ"],
  [/\\omega(?![a-zA-Z])/g, "ω"],
  [/\\Gamma(?![a-zA-Z])/g, "Γ"],
  [/\\Delta(?![a-zA-Z])/g, "Δ"],
  [/\\Theta(?![a-zA-Z])/g, "Θ"],
  [/\\Lambda(?![a-zA-Z])/g, "Λ"],
  [/\\Sigma(?![a-zA-Z])/g, "Σ"],
  [/\\Phi(?![a-zA-Z])/g, "Φ"],
  [/\\Psi(?![a-zA-Z])/g, "Ψ"],
  [/\\Omega(?![a-zA-Z])/g, "Ω"],
  [/\\partial(?![a-zA-Z])/g, "∂"],
  [/\\nabla(?![a-zA-Z])/g, "∇"],
  [/\\infty(?![a-zA-Z])/g, "∞"],
  [/\\pm(?![a-zA-Z])/g, "±"],
  [/\\times(?![a-zA-Z])/g, "×"],
  [/\\cdot(?![a-zA-Z])/g, "·"],
  [/\\le(?:q)?(?![a-zA-Z])/g, "≤"],
  [/\\ge(?:q)?(?![a-zA-Z])/g, "≥"],
  [/\\ne(?:q)?(?![a-zA-Z])/g, "≠"],
  [/\\approx(?![a-zA-Z])/g, "≈"],
  [/\\sim(?![a-zA-Z])/g, "∼"],
  [/\\in(?![a-zA-Z])/g, "∈"],
  [/\\subset(?:eq)?(?![a-zA-Z])/g, "⊆"],
  [/\\forall(?![a-zA-Z])/g, "∀"],
  [/\\exists(?![a-zA-Z])/g, "∃"],
  [/\\(?:rightarrow|to)(?![a-zA-Z])/g, "→"],
  [/\\leftarrow(?![a-zA-Z])/g, "←"],
  [/\\Rightarrow(?![a-zA-Z])/g, "⇒"],
];

function readBracedGroup(str, startIdx) {
  let i = startIdx;
  while (i < str.length && /\s/.test(str[i])) i++;
  if (str[i] !== "{") return null;
  let depth = 0;
  for (let j = i; j < str.length; j++) {
    if (str[j] === "{" && str[j - 1] !== "\\") depth++;
    else if (str[j] === "}" && str[j - 1] !== "\\") {
      depth--;
      if (depth === 0) return { content: str.slice(i + 1, j), end: j + 1 };
    }
  }
  return null;
}

function readScriptArg(str, startIdx) {
  let i = startIdx;
  while (i < str.length && /\s/.test(str[i])) i++;
  if (str[i] === "{") return readBracedGroup(str, i);
  if (i < str.length) return { content: str[i], end: i + 1 };
  return null;
}

const MATRIX_DELIMS = {
  pmatrix: ["(", ")"],
  bmatrix: ["[", "]"],
  Bmatrix: ["{", "}"],
  vmatrix: ["|", "|"],
  Vmatrix: ["‖", "‖"],
  matrix: ["", ""],
  cases: ["{", ""],
  aligned: ["", ""],
  align: ["", ""],
};

const BIG_OPS = { sum: "∑", prod: "∏", int: "∫", oint: "∮", lim: "lim" };

function formatAtomicMath(chunk = "", keyPrefix = "am") {
  let clean = String(chunk);
  for (const [re, rep] of LATEX_SYMBOLS) {
    clean = clean.replace(re, rep);
  }
  const parts = clean.split(/(_\{[^{}]+\}|_[a-zA-Z0-9]|\^\{[^{}]+\}|\^[a-zA-Z0-9+-])/g);
  return parts.filter(Boolean).map((tok, idx) => {
    if (tok.startsWith("_{") && tok.endsWith("}")) {
      return h("sub", { key: `${keyPrefix}-sub-${idx}` }, tok.slice(2, -1));
    }
    if (tok.startsWith("_") && tok.length === 2) {
      return h("sub", { key: `${keyPrefix}-sub-${idx}` }, tok.slice(1));
    }
    if (tok.startsWith("^{") && tok.endsWith("}")) {
      return h("sup", { key: `${keyPrefix}-sup-${idx}` }, tok.slice(2, -1));
    }
    if (tok.startsWith("^") && tok.length >= 2) {
      return h("sup", { key: `${keyPrefix}-sup-${idx}` }, tok.slice(1));
    }
    return tok;
  });
}

export function formatMathTokens(expr = "", keyPrefix = "m") {
  const src = String(expr || "").trim();
  if (!src) return [];
  const nodes = [];
  let plainBuf = "";
  let i = 0;
  let seq = 0;

  const flushPlain = () => {
    if (!plainBuf) return;
    nodes.push(...formatAtomicMath(plainBuf, `${keyPrefix}-p${seq++}`));
    plainBuf = "";
  };

  while (i < src.length) {
    // 1. \begin{pmatrix|bmatrix|matrix|cases|aligned} ... \end{...}
    if (src.startsWith("\\begin{", i)) {
      const envEnd = src.indexOf("}", i + 7);
      if (envEnd > 0) {
        const envName = src.slice(i + 7, envEnd).trim();
        const closeTag = `\\end{${envName}}`;
        const bodyEnd = src.indexOf(closeTag, envEnd + 1);
        if (bodyEnd > 0 && envName in MATRIX_DELIMS) {
          flushPlain();
          const body = src.slice(envEnd + 1, bodyEnd).trim();
          const [lDelim, rDelim] = MATRIX_DELIMS[envName];
          const rows = body
            .split(/\\\\/)
            .map((r) => r.trim())
            .filter(Boolean)
            .map((r) => r.split("&").map((c) => c.trim()));
          const colCount = Math.max(1, ...rows.map((r) => r.length));
          const k = `${keyPrefix}-mat${seq++}`;
          nodes.push(
            h(
              "span",
              { key: k, className: "sciauto-math-matrix" },
              lDelim && h("span", { className: "sciauto-math-delim" }, lDelim),
              h(
                "span",
                {
                  className: "sciauto-math-matrix-grid",
                  style: { gridTemplateColumns: `repeat(${colCount}, auto)` },
                },
                rows.flatMap((rCells, rIdx) =>
                  rCells.map((cellStr, cIdx) =>
                    h(
                      "span",
                      { key: `${k}-${rIdx}-${cIdx}`, className: "sciauto-math-matrix-cell" },
                      ...formatMathTokens(cellStr, `${k}-c${rIdx}_${cIdx}`),
                    ),
                  ),
                ),
              ),
              rDelim && h("span", { className: "sciauto-math-delim" }, rDelim),
            ),
          );
          i = bodyEnd + closeTag.length;
          continue;
        }
      }
    }

    // 2. \frac{num}{den} or \dfrac{num}{den} or \tfrac{num}{den}
    const fracMatch = src.slice(i).match(/^\\(?:d|t)?frac(?![a-zA-Z])/);
    if (fracMatch) {
      const numGrp = readBracedGroup(src, i + fracMatch[0].length);
      const denGrp = numGrp ? readBracedGroup(src, numGrp.end) : null;
      if (numGrp && denGrp) {
        flushPlain();
        const k = `${keyPrefix}-frac${seq++}`;
        nodes.push(
          h(
            "span",
            { key: k, className: "sciauto-math-frac" },
            h("span", { className: "sciauto-math-num" }, ...formatMathTokens(numGrp.content, `${k}-n`)),
            h("span", { className: "sciauto-math-den" }, ...formatMathTokens(denGrp.content, `${k}-d`)),
          ),
        );
        i = denGrp.end;
        continue;
      }
    }

    // 3. \sqrt[idx]{radicand} or \sqrt{radicand}
    if (src.startsWith("\\sqrt", i) && !/[a-zA-Z]/.test(src[i + 5] || "")) {
      let cur = i + 5;
      let rootDeg = "";
      while (cur < src.length && /\s/.test(src[cur])) cur++;
      if (src[cur] === "[") {
        const rb = src.indexOf("]", cur + 1);
        if (rb > 0) {
          rootDeg = src.slice(cur + 1, rb);
          cur = rb + 1;
        }
      }
      const radGrp = readBracedGroup(src, cur);
      if (radGrp) {
        flushPlain();
        const k = `${keyPrefix}-sqrt${seq++}`;
        nodes.push(
          h(
            "span",
            { key: k, className: "sciauto-math-sqrt" },
            rootDeg && h("sup", { className: "text-[10px]" }, rootDeg),
            h("span", { className: "sciauto-math-radic" }, "√"),
            h("span", { className: "sciauto-math-radicand" }, ...formatMathTokens(radGrp.content, `${k}-r`)),
          ),
        );
        i = radGrp.end;
        continue;
      }
    }

    // 4. \sum, \prod, \int, \oint, \lim with _{lower} and ^{upper}
    const opMatch = src.slice(i).match(/^\\(sum|prod|int|oint|lim)(?![a-zA-Z])/);
    if (opMatch) {
      let cur = i + opMatch[0].length;
      let lower = null;
      let upper = null;
      for (let pass = 0; pass < 2; pass++) {
        while (cur < src.length && /\s/.test(src[cur])) cur++;
        if (src[cur] === "_" && lower === null) {
          const sub = readScriptArg(src, cur + 1);
          if (sub) { lower = sub.content; cur = sub.end; continue; }
        }
        if (src[cur] === "^" && upper === null) {
          const sup = readScriptArg(src, cur + 1);
          if (sup) { upper = sup.content; cur = sup.end; continue; }
        }
      }
      flushPlain();
      const k = `${keyPrefix}-op${seq++}`;
      const sym = BIG_OPS[opMatch[1]] || opMatch[1];
      if (lower !== null || upper !== null) {
        nodes.push(
          h(
            "span",
            { key: k, className: "sciauto-math-op-limits" },
            upper !== null && h("span", { className: "sciauto-math-limit" }, ...formatMathTokens(upper, `${k}-u`)),
            h("span", { className: "sciauto-math-op-sym" }, sym),
            lower !== null && h("span", { className: "sciauto-math-limit" }, ...formatMathTokens(lower, `${k}-l`)),
          ),
        );
      } else {
        nodes.push(sym);
      }
      i = cur;
      continue;
    }

    plainBuf += src[i];
    i++;
  }

  flushPlain();
  return nodes;
}

function isSafeHref(url = "") {
  const s = String(url).trim();
  return /^(https?:\/\/|mailto:|\/|#|file:\/\/\/)/i.test(s);
}

function renderInline(line = "", keyPrefix = "in") {
  const tokenRe = /(`[^`]+`|\$\$[^$]+\$\$|\$(?!\s)[^$\n]+?(?<!\s)\$|\\\([\s\S]+?\\\)|\*\*[^*]+\*\*|\*(?!\s)[^*\n]+?(?<!\s)\*|\[[^\]]+\]\([^)]+\))/g;
  const parts = String(line).split(tokenRe);
  return parts.filter((p) => p !== "").map((tok, i) => {
    const k = `${keyPrefix}-${i}`;
    if (tok.startsWith("`") && tok.endsWith("`") && tok.length >= 2) {
      return h("code", { key: k }, tok.slice(1, -1));
    }
    if ((tok.startsWith("$$") && tok.endsWith("$$")) || (tok.startsWith("\\(") && tok.endsWith("\\)"))) {
      const inner = tok.slice(2, -2);
      return h("span", { key: k, role: "math", title: inner, className: "sciauto-math-inline" }, ...formatMathTokens(inner, k));
    }
    if (tok.startsWith("$") && tok.endsWith("$") && tok.length > 2) {
      const inner = tok.slice(1, -1);
      return h("span", { key: k, role: "math", title: inner, className: "sciauto-math-inline" }, ...formatMathTokens(inner, k));
    }
    if (tok.startsWith("**") && tok.endsWith("**") && tok.length > 4) {
      return h("strong", { key: k, className: "font-semibold text-foreground" }, ...renderInline(tok.slice(2, -2), `${k}-b`));
    }
    if (tok.startsWith("*") && tok.endsWith("*") && tok.length > 2) {
      return h("em", { key: k }, tok.slice(1, -1));
    }
    if (tok.startsWith("[") && tok.includes("](") && tok.endsWith(")")) {
      const splitIdx = tok.indexOf("](");
      const label = tok.slice(1, splitIdx);
      const href = tok.slice(splitIdx + 2, -1).trim();
      if (isSafeHref(href)) {
        return h(
          "a",
          {
            key: k,
            href,
            target: href.startsWith("http") ? "_blank" : undefined,
            rel: href.startsWith("http") ? "noopener noreferrer" : undefined,
            className: "sciauto-md-link",
          },
          label,
        );
      }
    }
    return tok;
  });
}

function FencedCodeCard({ lang, codeBody }) {
  const [copied, setCopied] = React.useState(false);
  async function copyCode() {
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(codeBody);
        setCopied(true);
        setTimeout(() => setCopied(false), 1600);
      }
    } catch {
      // ignore clipboard sandbox deny
    }
  }
  return h(
    "div",
    { className: "sciauto-code-wrap" },
    h(
      "div",
      { className: "sciauto-code-header" },
      h("span", { className: "font-mono text-[10px] text-muted-foreground" }, lang || "code"),
      h(
        "button",
        {
          type: "button",
          "aria-label": "复制代码片段",
          onClick: copyCode,
          className: "sciauto-code-copy-btn",
        },
        copied ? "已复制" : "复制",
      ),
    ),
    h("pre", null, h("code", null, codeBody)),
  );
}

function splitTableCells(rowLine = "") {
  const stripped = rowLine.trim().replace(/^\|/, "").replace(/\|$/, "");
  return stripped.split("|").map((c) => c.trim());
}

function isTableSeparator(line = "") {
  const trimmed = line.trim();
  if (!trimmed.includes("|") && !trimmed.includes("-")) return false;
  const cells = splitTableCells(trimmed);
  return cells.length >= 2 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function parseTableAlignments(sepLine = "") {
  return splitTableCells(sepLine).map((c) => {
    if (c.startsWith(":") && c.endsWith(":")) return "center";
    if (c.endsWith(":")) return "right";
    return "left";
  });
}

export function renderMarkdownBlocks(text = "", opts = {}) {
  const { theme = "dark", onOpenArtifact = null } = opts || {};
  const src = String(text || "");
  if (!src.trim()) return h("span", { className: "text-muted-foreground" }, "（正在生成回复…）");

  const segments = src.split(/(````carousel[\s\S]*?````|```[\s\S]*?```|\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\])/g);
  return h(
    "div",
    { className: "sciauto-md space-y-2 text-sm" },
    segments.map((seg, idx) => {
      if (!seg) return null;
      if (seg.startsWith("````carousel") && seg.endsWith("````")) {
        const innerCarousel = seg.slice(12, -4);
        const firstNl = innerCarousel.indexOf("\n");
        const firstLine = firstNl >= 0 ? innerCarousel.slice(0, firstNl).trim() : "";
        const titleMatch = firstLine.match(/(?:title|name)=["']([^"']+)["']/i);
        const slideBody = firstNl >= 0 && (!firstLine || titleMatch) ? innerCarousel.slice(firstNl + 1) : innerCarousel;
        const slides = slideBody
          .split(/<!--\s*slide\s*-->/i)
          .map((s) => s.trim())
          .filter(Boolean);
        return h(CarouselCard, {
          key: `carousel-${idx}`,
          title: titleMatch?.[1] || "多帧实验对照",
          slides,
          renderSlide: (slideMd) => renderMarkdownBlocks(slideMd, opts),
        });
      }
      if (seg.startsWith("```") && seg.endsWith("```")) {
        const inner = seg.slice(3, -3).replace(/^\r?\n/, "");
        const firstNl = inner.indexOf("\n");
        const rawHead = firstNl >= 0 ? inner.slice(0, firstNl).trim() : "";
        const headMatch = firstNl >= 0 && firstNl < 160 ? rawHead.match(/^([a-zA-Z0-9_+#.-]+)(?:\s+(.+))?$/) : null;
        const hasLang = Boolean(headMatch);
        const lang = hasLang ? headMatch[1].trim() : "";
        const lowLang = lang.toLowerCase();
        const fenceMeta = hasLang ? headMatch[2] || "" : "";
        const titleMatch = fenceMeta.match(/(?:title|name|path)=["']([^"']+)["']/i);
        const codeBody = hasLang ? inner.slice(firstNl + 1) : inner;
        if (lowLang === "mermaid") {
          return h(MermaidDiagramCard, {
            key: `mermaid-${idx}`,
            code: codeBody,
            title: titleMatch?.[1] || "科研架构流程图",
            onOpenArtifact,
          });
        }
        if (
          ["generative-ui", "genui", "generative_ui", "html-widget", "sciauto-ui"].includes(lowLang) ||
          (lowLang === "html" && (titleMatch || /<(div|canvas|svg|input|button|script|style)\b/i.test(codeBody)))
        ) {
          return h(SandboxedGenerativeWidget, {
            key: `widget-${idx}`,
            html: codeBody,
            title: titleMatch?.[1] || "交互式科研小组件",
            theme,
            onOpenArtifact,
          });
        }
        return h(FencedCodeCard, { key: `code-${idx}`, lang, codeBody });
      }
      if ((seg.startsWith("$$") && seg.endsWith("$$")) || (seg.startsWith("\\[") && seg.endsWith("\\]"))) {
        const expr = seg.slice(2, -2).trim();
        return h(
          "div",
          { key: `math-${idx}`, role: "math", title: expr, className: "sciauto-math-block" },
          ...formatMathTokens(expr, `mb-${idx}`),
        );
      }

      const blocks = [];
      let ulBuf = [];
      let olBuf = [];
      let quoteBuf = [];

      const flushListsAndQuotes = (k) => {
        if (ulBuf.length) {
          blocks.push(
            h(
              "ul",
              { key: `ul-${idx}-${k}` },
              ulBuf.map((item, li) => h("li", { key: li }, ...renderInline(item, `ul-${idx}-${k}-${li}`))),
            ),
          );
          ulBuf = [];
        }
        if (olBuf.length) {
          blocks.push(
            h(
              "ol",
              { key: `ol-${idx}-${k}` },
              olBuf.map((item, li) => h("li", { key: li }, ...renderInline(item, `ol-${idx}-${k}-${li}`))),
            ),
          );
          olBuf = [];
        }
        if (quoteBuf.length) {
          blocks.push(
            h(
              "blockquote",
              { key: `bq-${idx}-${k}`, className: "sciauto-blockquote" },
              quoteBuf.map((qLine, qi) => h("p", { key: qi }, ...renderInline(qLine, `bq-${idx}-${k}-${qi}`))),
            ),
          );
          quoteBuf = [];
        }
      };

      const rawLines = seg.split(/\r?\n/);
      for (let lIdx = 0; lIdx < rawLines.length; lIdx++) {
        const raw = rawLines[lIdx];
        const trimmed = raw.trim();
        if (!trimmed) {
          flushListsAndQuotes(lIdx);
          continue;
        }

        if (trimmed.includes("|") && lIdx + 1 < rawLines.length && isTableSeparator(rawLines[lIdx + 1])) {
          flushListsAndQuotes(lIdx);
          const headers = splitTableCells(trimmed);
          const aligns = parseTableAlignments(rawLines[lIdx + 1]);
          const bodyRows = [];
          lIdx += 2;
          while (lIdx < rawLines.length && rawLines[lIdx].trim().includes("|")) {
            bodyRows.push(splitTableCells(rawLines[lIdx]));
            lIdx++;
          }
          lIdx--;
          blocks.push(
            h(
              "div",
              { key: `tbl-wrap-${idx}-${lIdx}`, className: "overflow-x-auto my-2.5" },
              h(
                "table",
                { className: "sciauto-booktabs-table" },
                h(
                  "thead",
                  null,
                  h(
                    "tr",
                    null,
                    headers.map((hd, hi) =>
                      h(
                        "th",
                        { key: hi, style: { textAlign: aligns[hi] || "left" } },
                        ...renderInline(hd, `th-${idx}-${lIdx}-${hi}`),
                      ),
                    ),
                  ),
                ),
                h(
                  "tbody",
                  null,
                  bodyRows.map((rCells, ri) =>
                    h(
                      "tr",
                      { key: ri },
                      headers.map((_, ci) =>
                        h(
                          "td",
                          { key: ci, style: { textAlign: aligns[ci] || "left" } },
                          ...renderInline(rCells[ci] ?? "", `td-${idx}-${lIdx}-${ri}-${ci}`),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          );
          continue;
        }

        if (/^[-*+]\s+/.test(trimmed)) {
          if (olBuf.length || quoteBuf.length) flushListsAndQuotes(lIdx);
          ulBuf.push(trimmed.replace(/^[-*+]\s+/, ""));
          continue;
        }
        if (/^\d+\.\s+/.test(trimmed)) {
          if (ulBuf.length || quoteBuf.length) flushListsAndQuotes(lIdx);
          olBuf.push(trimmed.replace(/^\d+\.\s+/, ""));
          continue;
        }
        if (trimmed.startsWith(">")) {
          if (ulBuf.length || olBuf.length) flushListsAndQuotes(lIdx);
          quoteBuf.push(trimmed.replace(/^>\s?/, ""));
          continue;
        }

        flushListsAndQuotes(lIdx);
        if (/^(-{3,}|\*{3,})$/.test(trimmed)) {
          blocks.push(h("hr", { key: `hr-${idx}-${lIdx}`, className: "sciauto-md-hr" }));
        } else if (trimmed.startsWith("#### ")) {
          blocks.push(h("h4", { key: `h5-${idx}-${lIdx}`, className: "font-semibold text-foreground" }, ...renderInline(trimmed.slice(5), `h5-${idx}-${lIdx}`)));
        } else if (trimmed.startsWith("### ")) {
          blocks.push(h("h4", { key: `h4-${idx}-${lIdx}`, className: "font-semibold text-foreground" }, ...renderInline(trimmed.slice(4), `h4-${idx}-${lIdx}`)));
        } else if (trimmed.startsWith("## ")) {
          blocks.push(h("h3", { key: `h3-${idx}-${lIdx}`, className: "font-semibold text-foreground" }, ...renderInline(trimmed.slice(3), `h3-${idx}-${lIdx}`)));
        } else if (trimmed.startsWith("# ")) {
          blocks.push(h("h2", { key: `h2-${idx}-${lIdx}`, className: "font-semibold text-foreground" }, ...renderInline(trimmed.slice(2), `h2-${idx}-${lIdx}`)));
        } else {
          blocks.push(h("p", { key: `p-${idx}-${lIdx}`, className: "whitespace-pre-wrap" }, ...renderInline(raw, `p-${idx}-${lIdx}`)));
        }
      }
      flushListsAndQuotes("end");
      return blocks;
    }),
  );
}
