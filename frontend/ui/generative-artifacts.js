// Pure-MIT Zero-CDN Generative Scientific Canvas & Claude v1..vN Multi-Version Artifact Studio:
// 1. Local Mermaid SVG Vector Renderer (flowchart, sequenceDiagram, stateDiagram-v2, erDiagram, xychart-beta)
// 2. Multi-Frame Slide Carousel (<!-- slide -->)
// 3. Strict Cross-Origin Sandboxed Generative UI Frame (sandbox="allow-scripts" ONLY, zero allow-same-origin)
// 4. Claude Artifacts Inline Summary Pill & Right-Pane Preview <-> Code <-> Diff + v1..vN Version Scrubber
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

const NullSvg = () => null;
const CodeSvg = iconsMod.CodeSvg || NullSvg;
const EyeSvg = iconsMod.EyeSvg || NullSvg;
const DownloadSvg = iconsMod.DownloadSvg || NullSvg;
const SaveSvg = iconsMod.SaveSvg || NullSvg;
const CopyCloneSvg = iconsMod.CopyCloneSvg || NullSvg;
const ChevronRightSvg = iconsMod.ChevronRightSvg || NullSvg;

function escXml(str = "") {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function stripQuotes(s = "") {
  const t = String(s).trim();
  if ((t.startsWith('"') && t.endsWith('"')) || (t.startsWith("'") && t.endsWith("'"))) {
    return t.slice(1, -1);
  }
  return t;
}

function calcVisualNodeWidth(label = "", minW = 148, maxW = 252) {
  let px = 34;
  for (const ch of String(label)) {
    px += ch.charCodeAt(0) > 0x2e7f ? 13.2 : 7.4;
  }
  return Math.max(minW, Math.min(maxW, Math.ceil(px)));
}

function renderCarouselInlineNodes(text = "") {
  const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`|\$[^$\n]+\$)/g;
  return String(text)
    .split(tokenRe)
    .filter(Boolean)
    .map((part, idx) => {
      if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
        return h("strong", { key: idx }, part.slice(2, -2));
      }
      if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
        return h("code", { key: idx, className: "sciauto-art-ver-tag" }, part.slice(1, -1));
      }
      if (part.startsWith("$") && part.endsWith("$") && part.length > 2) {
        const cleanMath = part
          .slice(1, -1)
          .replace(/\\mathrm\{([^}]*)\}/g, "$1")
          .replace(/\\AA\b/g, "Å")
          .replace(/\\lambda\b/g, "λ")
          .replace(/\\psi\b/g, "ψ")
          .replace(/\\nabla\b/g, "∇")
          .replace(/\\\|/g, "‖")
          .replace(/\\%/g, "%")
          .replace(/\\,/g, "\u2009")
          .replace(/\^\{?(-?[0-9A-Za-z+-]+)\}?/g, (_, sup) =>
            sup === "2" ? "²" : sup === "3" ? "³" : `^${sup}`,
          )
          .replace(/_\{?([0-9A-Za-z+-]+)\}?/g, "₁" === "_1" ? "₁" : (_, sub) => (sub === "1" ? "₁" : sub === "2" ? "₂" : `_${sub}`));
        return h("span", { key: idx, className: "sciauto-inline-math font-mono" }, cleanMath);
      }
      return part;
    });
}

/* ---------------- 1. Zero-CDN Local Mermaid SVG Vector Engine ---------------- */

function detectDocTheme(explicitTheme) {
  if (explicitTheme === "light" || explicitTheme === "dark") return explicitTheme;
  if (typeof document !== "undefined" && document.documentElement) {
    return document.documentElement.classList.contains("dark") ? "dark" : "light";
  }
  return "dark";
}

function useObservedTheme(explicitTheme) {
  const [docTheme, setDocTheme] = React.useState(() => detectDocTheme(explicitTheme));
  React.useEffect(() => {
    if (explicitTheme === "light" || explicitTheme === "dark") {
      setDocTheme(explicitTheme);
      return;
    }
    if (typeof document === "undefined" || !document.documentElement) return;
    const sync = () => setDocTheme(document.documentElement.classList.contains("dark") ? "dark" : "light");
    sync();
    if (typeof MutationObserver === "undefined") return;
    const obs = new MutationObserver(sync);
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class", "data-theme"] });
    return () => obs.disconnect();
  }, [explicitTheme]);
  return explicitTheme === "light" || explicitTheme === "dark" ? explicitTheme : docTheme;
}

function mermaidPalette(theme = "dark") {
  return theme === "light"
    ? {
        bg: "#ffffff",
        clusterBg: "#f8fafc",
        border: "#cbd5e1",
        fg: "#0f172a",
        muted: "#475569",
        edge: "#64748b",
        sky: "#0369a1",
        emerald: "#047857",
      }
    : {
        bg: "#242427",
        clusterBg: "#1c1c1f",
        border: "#3f3f46",
        fg: "#fafafa",
        muted: "#a1a1aa",
        edge: "#8e8e98",
        sky: "#38bdf8",
        emerald: "#34d399",
      };
}

function splitMermaidLabelLines(label = "") {
  const parts = String(label || "")
    .split(/<br\s*\/?>|\\n/gi)
    .map((s) => s.trim())
    .filter(Boolean);
  return parts.length ? parts : [""];
}

function renderMultilineSvgText(cx, cy, linesArr, fill, fontSize = 12, fontWeight = "500", maxChars = 32) {
  if (!linesArr.length || (linesArr.length === 1 && !linesArr[0])) return "";
  if (linesArr.length === 1) {
    return `<text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="${fontSize}" font-weight="${fontWeight}" fill="${fill}">${escXml(linesArr[0].slice(0, maxChars))}</text>`;
  }
  const lineH = fontSize + 4;
  const startY = cy - ((linesArr.length - 1) * lineH) / 2 + 4;
  const tspans = linesArr
    .map((ln, idx) => `<tspan x="${cx}" dy="${idx === 0 ? 0 : lineH}">${escXml(ln.slice(0, maxChars))}</tspan>`)
    .join("");
  return `<text x="${cx}" y="${startY}" text-anchor="middle" font-size="${fontSize}" font-weight="${fontWeight}" fill="${fill}">${tspans}</text>`;
}

function parseFlowchartOrState(lines, isState = false, theme = "dark") {
  const pal = mermaidPalette(theme);
  const dirLine = lines[0] || "";
  const isLR = /\bLR\b/i.test(dirLine) && !isState;
  const nodes = new Map();
  const edges = [];
  const subgraphs = [];
  const subgraphStack = [];

  function registerInActiveSubgraphs(nodeId) {
    if (!nodeId || !subgraphStack.length) return;
    for (const sg of subgraphStack) {
      sg.nodeIds.add(nodeId);
    }
  }

  function ensureNode(rawToken) {
    const tok = rawToken.trim();
    if (!tok) return null;
    if (tok === "[*]") {
      const starId = edges.length === 0 && !nodes.has("__start__") ? "__start__" : "__end__";
      if (!nodes.has(starId)) nodes.set(starId, { id: starId, label: "●", shape: "circle" });
      registerInActiveSubgraphs(starId);
      return starId;
    }
    const stadiumM = tok.match(/^([A-Za-z0-9_.-]+)\s*\(\[([\s\S]+)\]\)$/);
    if (stadiumM) {
      const id = stadiumM[1];
      nodes.set(id, { id, label: stripQuotes(stadiumM[2]), shape: "stadium" });
      registerInActiveSubgraphs(id);
      return id;
    }
    const cylinderM = tok.match(/^([A-Za-z0-9_.-]+)\s*\[\(([\s\S]+)\)\]$/);
    if (cylinderM) {
      const id = cylinderM[1];
      nodes.set(id, { id, label: stripQuotes(cylinderM[2]), shape: "cylinder" });
      registerInActiveSubgraphs(id);
      return id;
    }
    const diamondM =
      tok.match(/^([A-Za-z0-9_.-]+)\s*\{\{([\s\S]+)\}\}$/) ||
      tok.match(/^([A-Za-z0-9_.-]+)\s*\{([\s\S]+)\}$/);
    if (diamondM) {
      const id = diamondM[1];
      nodes.set(id, { id, label: stripQuotes(diamondM[2]), shape: "diamond" });
      registerInActiveSubgraphs(id);
      return id;
    }
    const rectOrRoundM =
      tok.match(/^([A-Za-z0-9_.-]+)\s*\["([^"]+)"\]$/) ||
      tok.match(/^([A-Za-z0-9_.-]+)\s*\[([\s\S]+)\]$/) ||
      tok.match(/^([A-Za-z0-9_.-]+)\s*\(([\s\S]+)\)$/);
    if (rectOrRoundM) {
      const id = rectOrRoundM[1];
      const shape = tok.includes("[") ? "rect" : "round";
      nodes.set(id, { id, label: stripQuotes(rectOrRoundM[2]), shape });
      registerInActiveSubgraphs(id);
      return id;
    }
    const cleanId = stripQuotes(tok);
    if (!nodes.has(cleanId)) nodes.set(cleanId, { id: cleanId, label: cleanId, shape: isState ? "round" : "rect" });
    registerInActiveSubgraphs(cleanId);
    return cleanId;
  }

  for (const raw of lines.slice(1)) {
    const line = raw.trim();
    if (!line || line.startsWith("%%") || /^(direction|classDef|class|style)\b/i.test(line)) continue;
    const sgMatch = line.match(/^subgraph\s+(.+)$/i);
    if (sgMatch) {
      const sgRest = sgMatch[1].trim();
      const bracketTitle = sgRest.match(/^([A-Za-z0-9_.-]+)\s*\[([^\]]+)\]$/) || sgRest.match(/^([A-Za-z0-9_.-]+)\s+"([^"]+)"$/);
      const sgObj = {
        id: bracketTitle ? bracketTitle[1] : `sg_${subgraphs.length + 1}`,
        title: stripQuotes(bracketTitle ? bracketTitle[2] : sgRest),
        depth: subgraphStack.length,
        nodeIds: new Set(),
      };
      subgraphs.push(sgObj);
      subgraphStack.push(sgObj);
      continue;
    }
    if (/^end\b/i.test(line)) {
      subgraphStack.pop();
      continue;
    }
    // Support chained edges: A --> B --> C and labeled edges A -->|lbl| B or A --> B : lbl
    const colonSplit = isState && line.includes(":") && line.includes("-->") ? line.split(":") : null;
    const chainPart = colonSplit ? colonSplit[0].trim() : line;
    const trailingLabel = colonSplit ? colonSplit.slice(1).join(":").trim() : "";

    const arrowRe = /\s*(--([^->]+)--+>|==+>|-\.-+>|-->)(?:\|([^|]+)\|)?\s*/g;
    if (arrowRe.test(chainPart)) {
      arrowRe.lastIndex = 0;
      const parts = [];
      const edgeMeta = [];
      let lastIdx = 0;
      let match;
      while ((match = arrowRe.exec(chainPart)) !== null) {
        parts.push(chainPart.slice(lastIdx, match.index));
        const rawArrow = match[1] || "-->";
        const edgeStyle = /-\.-+>/.test(rawArrow) ? "dotted" : /==+>/.test(rawArrow) ? "thick" : "solid";
        edgeMeta.push({
          label: stripQuotes(match[3] || match[2] || trailingLabel || ""),
          style: edgeStyle,
        });
        lastIdx = match.index + match[0].length;
      }
      parts.push(chainPart.slice(lastIdx));
      for (let i = 0; i < parts.length - 1; i++) {
        const u = ensureNode(parts[i]);
        const v = ensureNode(parts[i + 1]);
        if (u && v) {
          edges.push({
            from: u,
            to: v,
            label: edgeMeta[i]?.label || "",
            style: edgeMeta[i]?.style || "solid",
          });
        }
      }
    } else {
      ensureNode(line);
    }
  }

  if (nodes.size === 0) nodes.set("empty", { id: "empty", label: "流程图", shape: "rect" });

  // Compute topological rank layers
  const indeg = new Map();
  const rank = new Map();
  for (const id of nodes.keys()) {
    indeg.set(id, 0);
    rank.set(id, 0);
  }
  for (const e of edges) {
    if (e.from !== e.to) indeg.set(e.to, (indeg.get(e.to) || 0) + 1);
  }
  const queue = [...nodes.keys()].filter((id) => (indeg.get(id) || 0) === 0);
  const visited = new Set(queue);
  while (queue.length) {
    const u = queue.shift();
    for (const e of edges) {
      if (e.from === u && e.to !== u) {
        rank.set(e.to, Math.max(rank.get(e.to) || 0, (rank.get(u) || 0) + 1));
        indeg.set(e.to, (indeg.get(e.to) || 1) - 1);
        if ((indeg.get(e.to) || 0) <= 0 && !visited.has(e.to)) {
          visited.add(e.to);
          queue.push(e.to);
        }
      }
    }
  }
  const layers = new Map();
  for (const id of nodes.keys()) {
    const r = rank.get(id) || 0;
    if (!layers.has(r)) layers.set(r, []);
    layers.get(r).push(id);
  }

  const nodeDims = new Map();
  let maxNodeW = 148;
  let maxNodeH = 44;
  for (const [id, node] of nodes.entries()) {
    const labelLines = splitMermaidLabelLines(node.label);
    node.labelLines = labelLines;
    const longestLine = labelLines.reduce((best, cur) => (cur.length > best.length ? cur : best), "");
    let w = calcVisualNodeWidth(longestLine.slice(0, 32), 144, 272);
    let hBox = 30 + labelLines.length * 16;
    if (node.shape === "diamond") {
      w = Math.min(320, Math.ceil(w * 1.32));
      hBox = Math.max(60, hBox + 22);
    } else if (node.shape === "cylinder") {
      hBox += 14;
    }
    nodeDims.set(id, { w, h: hBox });
    if (w > maxNodeW) maxNodeW = w;
    if (hBox > maxNodeH) maxNodeH = hBox;
  }
  const hasSubgraphs = subgraphs.some((sg) => sg.nodeIds.size > 0);
  const nodeW = maxNodeW,
    nodeH = maxNodeH,
    gapMain = hasSubgraphs ? 72 : 56,
    gapCross = 30,
    pad = hasSubgraphs ? 44 : 24;
  const maxLayerCount = Math.max(1, ...[...layers.values()].map((arr) => arr.length));
  const layerKeys = [...layers.keys()].sort((a, b) => a - b);
  const pos = new Map();

  let mainCursor = pad;
  for (let li = 0; li < layerKeys.length; li++) {
    const arr = layers.get(layerKeys[li]);
    const layerMainSpan = isLR
      ? Math.max(...arr.map((id) => nodeDims.get(id)?.w || 148))
      : Math.max(...arr.map((id) => nodeDims.get(id)?.h || 44));
    for (let ni = 0; ni < arr.length; ni++) {
      const dim = nodeDims.get(arr[ni]) || { w: nodeW, h: nodeH };
      const crossOffset = ((maxLayerCount - arr.length) * (isLR ? nodeH + gapCross : nodeW + gapCross)) / 2;
      const x = isLR
        ? mainCursor + (layerMainSpan - dim.w) / 2
        : pad + crossOffset + ni * (nodeW + gapCross) + (nodeW - dim.w) / 2;
      const y = isLR
        ? pad + crossOffset + ni * (nodeH + gapCross) + (nodeH - dim.h) / 2
        : mainCursor + (layerMainSpan - dim.h) / 2;
      pos.set(arr[ni], { x, y, w: dim.w, h: dim.h });
    }
    mainCursor += layerMainSpan + gapMain;
  }

  // Compute subgraph cluster frames
  const subgraphBoxes = [];
  for (const sg of [...subgraphs].sort((a, b) => a.depth - b.depth)) {
    const pts = [...sg.nodeIds].map((nid) => pos.get(nid)).filter(Boolean);
    if (!pts.length) continue;
    const padInset = Math.max(10, 18 - sg.depth * 4);
    const minX = Math.min(...pts.map((p) => p.x)) - padInset;
    const minY = Math.min(...pts.map((p) => p.y)) - (28 - sg.depth * 3);
    const maxX = Math.max(...pts.map((p) => p.x + p.w)) + padInset;
    const maxY = Math.max(...pts.map((p) => p.y + p.h)) + padInset;
    subgraphBoxes.push({ id: sg.id, title: sg.title, x: minX, y: minY, w: maxX - minX, h: maxY - minY });
  }

  let totalW = isLR
    ? Math.max(240, mainCursor - gapMain + pad)
    : pad * 2 + maxLayerCount * nodeW + Math.max(0, maxLayerCount - 1) * gapCross;
  let totalH = isLR
    ? pad * 2 + maxLayerCount * nodeH + Math.max(0, maxLayerCount - 1) * gapCross
    : Math.max(110, mainCursor - gapMain + pad);
  for (const sb of subgraphBoxes) {
    totalW = Math.max(totalW, sb.x + sb.w + 16);
    totalH = Math.max(totalH, sb.y + sb.h + 16);
  }

  const svgParts = [
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${Math.ceil(Math.max(240, totalW))} ${Math.ceil(Math.max(110, totalH))}" width="100%" role="img" aria-label="科研流程图">`,
    `<defs><marker id="sciauto-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="${pal.edge}"/></marker><marker id="sciauto-arrow-thick" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="${pal.sky}"/></marker></defs>`,
  ];

  for (const sb of subgraphBoxes) {
    svgParts.push(
      `<g data-mermaid-subgraph="true" data-subgraph-id="${escXml(sb.id)}"><rect x="${sb.x.toFixed(1)}" y="${sb.y.toFixed(1)}" width="${sb.w.toFixed(1)}" height="${sb.h.toFixed(1)}" rx="10" fill="${pal.clusterBg}" fill-opacity="0.72" stroke="${pal.border}" stroke-width="1.3" stroke-dasharray="5 3"/><text x="${(sb.x + 12).toFixed(1)}" y="${(sb.y + 17).toFixed(1)}" font-size="11.5" font-weight="600" fill="${pal.muted}">${escXml(sb.title.slice(0, 36))}</text></g>`,
    );
  }

  for (const e of edges) {
    const a = pos.get(e.from),
      b = pos.get(e.to);
    if (!a || !b) continue;
    const x1 = isLR ? a.x + a.w : a.x + a.w / 2;
    const y1 = isLR ? a.y + a.h / 2 : a.y + a.h;
    const x2 = isLR ? b.x : b.x + b.w / 2;
    const y2 = isLR ? b.y + b.h / 2 : b.y;
    const cx1 = isLR ? (x1 + x2) / 2 : x1;
    const cy1 = isLR ? y1 : (y1 + y2) / 2;
    const cx2 = isLR ? (x1 + x2) / 2 : x2;
    const cy2 = isLR ? y2 : (y1 + y2) / 2;
    const strokeColor = e.style === "thick" ? pal.sky : pal.edge;
    const strokeW = e.style === "thick" ? "2.6" : "1.6";
    const dashAttr = e.style === "dotted" ? ' stroke-dasharray="5 3"' : "";
    const markerRef = e.style === "thick" ? "url(#sciauto-arrow-thick)" : "url(#sciauto-arrow)";
    svgParts.push(
      `<path d="M ${x1} ${y1} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${x2} ${y2}" fill="none" stroke="${strokeColor}" stroke-width="${strokeW}"${dashAttr} marker-end="${markerRef}"/>`,
    );
    if (e.label) {
      const mx = (x1 + x2) / 2,
        my = (y1 + y2) / 2 - 4;
      const lblText = e.label.slice(0, 24);
      const pillW = Math.max(36, calcVisualNodeWidth(lblText, 36, 180) - 18);
      svgParts.push(
        `<rect x="${(mx - pillW / 2).toFixed(1)}" y="${(my - 11).toFixed(1)}" width="${pillW}" height="16" rx="4" fill="${pal.bg}" fill-opacity="0.92"/>`,
        `<text x="${mx}" y="${my}" text-anchor="middle" font-size="11" fill="${pal.muted}">${escXml(lblText)}</text>`,
      );
    }
  }

  for (const [id, node] of nodes.entries()) {
    const p = pos.get(id);
    if (!p) continue;
    const cx = p.x + p.w / 2;
    const cy = p.y + p.h / 2;
    if (node.shape === "circle") {
      svgParts.push(
        `<circle cx="${cx}" cy="${cy}" r="11" fill="${pal.fg}" stroke="${pal.border}" stroke-width="1.5"/>`,
      );
      continue;
    }
    if (node.shape === "diamond") {
      const pts = `${cx.toFixed(1)},${p.y.toFixed(1)} ${(p.x + p.w).toFixed(1)},${cy.toFixed(1)} ${cx.toFixed(1)},${(p.y + p.h).toFixed(1)} ${p.x.toFixed(1)},${cy.toFixed(1)}`;
      svgParts.push(
        `<polygon points="${pts}" fill="${pal.bg}" stroke="${pal.sky}" stroke-width="1.5"/>`,
        renderMultilineSvgText(cx, cy, node.labelLines || [node.label], pal.fg, 11.5, "500", 28),
      );
      continue;
    }
    if (node.shape === "cylinder") {
      const rx = p.w / 2;
      const ry = 7;
      svgParts.push(
        `<path d="M ${p.x} ${p.y + ry} L ${p.x} ${p.y + p.h - ry} A ${rx} ${ry} 0 0 0 ${p.x + p.w} ${p.y + p.h - ry} L ${p.x + p.w} ${p.y + ry} Z" fill="${pal.bg}" stroke="${pal.border}" stroke-width="1.4"/>`,
        `<ellipse cx="${cx}" cy="${p.y + ry}" rx="${rx}" ry="${ry}" fill="${pal.clusterBg}" stroke="${pal.border}" stroke-width="1.4"/>`,
        renderMultilineSvgText(cx, cy + 3, node.labelLines || [node.label], pal.fg, 12, "500", 30),
      );
      continue;
    }
    const rx = node.shape === "stadium" ? Math.round(p.h / 2) : node.shape === "round" ? 14 : 9;
    svgParts.push(
      `<rect x="${p.x}" y="${p.y}" width="${p.w}" height="${p.h}" rx="${rx}" fill="${pal.bg}" stroke="${pal.border}" stroke-width="1.4"/>`,
      renderMultilineSvgText(cx, cy, node.labelLines || [node.label], pal.fg, 12, "500", 30),
    );
  }

  svgParts.push("</svg>");
  return svgParts.join("");
}

function renderSequenceSvg(lines, theme = "dark") {
  const pal = mermaidPalette(theme);
  const actors = [];
  const actorMap = new Map();
  const msgs = [];
  const ensureActor = (id, label = "") => {
    const clean = id.trim();
    if (!actorMap.has(clean)) {
      actorMap.set(clean, label || clean);
      actors.push(clean);
    } else if (label) {
      actorMap.set(clean, label);
    }
  };
  for (const raw of lines.slice(1)) {
    const line = raw.trim();
    if (!line || line.startsWith("%%")) continue;
    const pm = line.match(/^(?:participant|actor)\s+([A-Za-z0-9_.-]+)(?:\s+as\s+(.+))?$/i);
    if (pm) {
      ensureActor(pm[1], stripQuotes(pm[2] || pm[1]));
      continue;
    }
    const mm = line.match(/^([A-Za-z0-9_.-]+)\s*(--?>>?|--?\))\s*([A-Za-z0-9_.-]+)\s*:\s*(.+)$/);
    if (mm) {
      ensureActor(mm[1]);
      ensureActor(mm[3]);
      msgs.push({ from: mm[1], to: mm[3], dashed: mm[2].startsWith("--"), text: mm[4].trim() });
    }
  }
  if (!actors.length) ensureActor("Agent", "科研系统");
  const colW = 165,
    pad = 24,
    headH = 34,
    rowH = 40;
  const totalW = pad * 2 + actors.length * colW;
  const totalH = pad * 2 + headH + msgs.length * rowH + 24;
  const cxOf = (id) => pad + actors.indexOf(id) * colW + colW / 2;

  const out = [
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${totalW} ${totalH}" width="100%" role="img" aria-label="时序交互图">`,
    `<defs><marker id="sciauto-seq-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M 0 1 L 10 5 L 0 9 z" fill="${pal.fg}"/></marker></defs>`,
  ];
  for (const a of actors) {
    const cx = cxOf(a);
    out.push(
      `<line x1="${cx}" y1="${pad + headH}" x2="${cx}" y2="${totalH - pad}" stroke="${pal.border}" stroke-dasharray="4 4"/>`,
      `<rect x="${cx - 62}" y="${pad}" width="124" height="${headH}" rx="8" fill="${pal.bg}" stroke="${pal.border}"/>`,
      `<text x="${cx}" y="${pad + 21}" text-anchor="middle" font-size="12" font-weight="500" fill="${pal.fg}">${escXml(actorMap.get(a).slice(0, 16))}</text>`,
    );
  }
  msgs.forEach((m, idx) => {
    const y = pad + headH + 28 + idx * rowH;
    const x1 = cxOf(m.from),
      x2 = cxOf(m.to);
    out.push(
      `<line x1="${x1}" y1="${y}" x2="${x2}" y2="${y}" stroke="${pal.fg}" stroke-width="1.4" ${m.dashed ? 'stroke-dasharray="5 3"' : ""} marker-end="url(#sciauto-seq-arr)"/>`,
      `<text x="${(x1 + x2) / 2}" y="${y - 6}" text-anchor="middle" font-size="11" fill="${pal.muted}">${escXml(m.text.slice(0, 26))}</text>`,
    );
  });
  out.push("</svg>");
  return out.join("");
}

function renderErSvg(lines, theme = "dark") {
  const pal = mermaidPalette(theme);
  const entities = new Set();
  const rels = [];
  for (const raw of lines.slice(1)) {
    const line = raw.trim();
    if (!line || line.startsWith("%%")) continue;
    const rm = line.match(/^([A-Za-z0-9_.-]+)\s+\S+--\S+\s+([A-Za-z0-9_.-]+)(?:\s*:\s*(.+))?$/);
    if (rm) {
      entities.add(rm[1]);
      entities.add(rm[2]);
      rels.push({ from: rm[1], to: rm[2], label: stripQuotes(rm[3] || "") });
    }
  }
  const list = [...entities];
  if (!list.length) list.push("ENTITY");
  const boxW = 148,
    boxH = 44,
    gap = 72,
    pad = 24;
  const totalW = pad * 2 + list.length * boxW + Math.max(0, list.length - 1) * gap;
  const out = [`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${totalW} 104" width="100%" role="img" aria-label="实体关系图">`];
  rels.forEach((r) => {
    const i1 = list.indexOf(r.from),
      i2 = list.indexOf(r.to);
    if (i1 < 0 || i2 < 0) return;
    const x1 = pad + i1 * (boxW + gap) + boxW;
    const x2 = pad + i2 * (boxW + gap);
    out.push(
      `<line x1="${x1}" y1="52" x2="${x2}" y2="52" stroke="${pal.edge}" stroke-width="1.5"/>`,
      r.label ? `<text x="${(x1 + x2) / 2}" y="44" text-anchor="middle" font-size="11" fill="${pal.muted}">${escXml(r.label)}</text>` : "",
    );
  });
  list.forEach((e, idx) => {
    const x = pad + idx * (boxW + gap);
    out.push(
      `<rect x="${x}" y="30" width="${boxW}" height="${boxH}" rx="7" fill="${pal.bg}" stroke="${pal.border}" stroke-width="1.4"/>`,
      `<text x="${x + boxW / 2}" y="56" text-anchor="middle" font-size="12" font-weight="600" fill="${pal.fg}">${escXml(e)}</text>`,
    );
  });
  out.push("</svg>");
  return out.join("");
}

function renderXyChartSvg(lines, theme = "dark") {
  const pal = mermaidPalette(theme);
  let title = "";
  let xLabels = [];
  const bars = [];
  const lineSeries = [];
  const parseArr = (txt) => {
    const m = txt.match(/\[([^\]]+)\]/);
    if (!m) return [];
    return m[1].split(",").map((s) => stripQuotes(s));
  };
  for (const raw of lines.slice(1)) {
    const ln = raw.trim();
    if (/^title\b/i.test(ln)) title = stripQuotes(ln.replace(/^title\s+/i, ""));
    else if (/^x-axis\b/i.test(ln)) xLabels = parseArr(ln);
    else if (/^bar\b/i.test(ln)) bars.push(parseArr(ln).map((v) => Number(v) || 0));
    else if (/^line\b/i.test(ln)) lineSeries.push(parseArr(ln).map((v) => Number(v) || 0));
  }
  const allVals = [...bars.flat(), ...lineSeries.flat(), 1];
  const maxVal = Math.max(...allVals) * 1.12;
  const n = Math.max(1, xLabels.length, bars[0]?.length || 0, lineSeries[0]?.length || 0);
  const w = 480,
    hBox = 220,
    padL = 44,
    padR = 20,
    padT = title ? 36 : 20,
    padB = 34;
  const plotW = w - padL - padR,
    plotH = hBox - padT - padB;
  const slotW = plotW / n;

  const out = [`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${hBox}" width="100%" role="img" aria-label="科研数据图">`];
  if (title) {
    out.push(`<text x="${w / 2}" y="22" text-anchor="middle" font-size="12.5" font-weight="600" fill="${pal.fg}">${escXml(title)}</text>`);
  }
  out.push(
    `<line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + plotH}" stroke="${pal.border}"/>`,
    `<line x1="${padL}" y1="${padT + plotH}" x2="${padL + plotW}" y2="${padT + plotH}" stroke="${pal.border}"/>`,
  );
  if (bars[0]) {
    bars[0].forEach((val, idx) => {
      const bh = Math.max(2, (val / maxVal) * plotH);
      const bx = padL + idx * slotW + slotW * 0.22;
      const by = padT + plotH - bh;
      out.push(`<rect x="${bx.toFixed(1)}" y="${by.toFixed(1)}" width="${(slotW * 0.56).toFixed(1)}" height="${bh.toFixed(1)}" rx="4" fill="${pal.sky}" fill-opacity="0.32" stroke="${pal.sky}"/>`);
    });
  }
  if (lineSeries[0]) {
    const pts = lineSeries[0].map((val, idx) => {
      const px = padL + idx * slotW + slotW / 2;
      const py = padT + plotH - (val / maxVal) * plotH;
      return [px, py];
    });
    out.push(
      `<polyline fill="none" stroke="${pal.emerald}" stroke-width="2" points="${pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ")}"/>`,
      ...pts.map(([x, y]) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" fill="${pal.emerald}"/>`),
    );
  }
  for (let i = 0; i < n; i++) {
    const lx = padL + i * slotW + slotW / 2;
    out.push(`<text x="${lx.toFixed(1)}" y="${padT + plotH + 18}" text-anchor="middle" font-size="11" fill="${pal.muted}">${escXml(xLabels[i] ?? String(i + 1))}</text>`);
  }
  out.push("</svg>");
  return out.join("");
}

function renderClassDiagramSvg(lines, theme = "dark") {
  const pal = mermaidPalette(theme);
  const classes = new Map();
  const rels = [];
  const ensureCls = (rawName) => {
    const id = stripQuotes(String(rawName || "").trim());
    if (!id) return null;
    if (!classes.has(id)) {
      classes.set(id, { id, stereotype: "", attrs: [], methods: [] });
    }
    return classes.get(id);
  };
  const pushMember = (cls, rawMember) => {
    const m = String(rawMember || "").trim();
    if (!m) return;
    if (/^<<.+>>$/.test(m)) {
      cls.stereotype = m;
    } else if (m.includes("(")) {
      cls.methods.push(m);
    } else {
      cls.attrs.push(m);
    }
  };

  let activeClass = null;
  for (const raw of lines.slice(1)) {
    const line = raw.trim();
    if (!line || line.startsWith("%%") || /^direction\b/i.test(line)) continue;
    if (activeClass) {
      if (line === "}") {
        activeClass = null;
      } else {
        pushMember(activeClass, line);
      }
      continue;
    }
    const blockStart = line.match(/^class\s+([A-Za-z0-9_.-]+)\s*\{\s*$/);
    if (blockStart) {
      activeClass = ensureCls(blockStart[1]);
      continue;
    }
    const inlineBlock = line.match(/^class\s+([A-Za-z0-9_.-]+)\s*\{([^}]*)\}\s*$/);
    if (inlineBlock) {
      const cls = ensureCls(inlineBlock[1]);
      inlineBlock[2].split(";").forEach((seg) => pushMember(cls, seg));
      continue;
    }
    const bareCls = line.match(/^class\s+([A-Za-z0-9_.-]+)\s*$/);
    if (bareCls) {
      ensureCls(bareCls[1]);
      continue;
    }
    const relMatch = line.match(
      /^([A-Za-z0-9_.-]+)\s*(<\|--|--\|>|\*--|--\*|o--|--o|<\|\.\.|\.\.\|>|<--|-->|\.\.>|<\.\.|--)\s*([A-Za-z0-9_.-]+)(?:\s*:\s*(.+))?$/,
    );
    if (relMatch) {
      ensureCls(relMatch[1]);
      ensureCls(relMatch[3]);
      rels.push({
        from: relMatch[1],
        to: relMatch[3],
        op: relMatch[2],
        label: stripQuotes(relMatch[4] || ""),
      });
      continue;
    }
    const colonMember = line.match(/^([A-Za-z0-9_.-]+)\s*:\s*(.+)$/);
    if (colonMember) {
      const cls = ensureCls(colonMember[1]);
      if (cls) pushMember(cls, colonMember[2]);
    }
  }

  if (!classes.size) ensureCls("ResearchModel");
  const list = [...classes.values()];
  const cols = Math.min(3, Math.max(1, list.length));
  const gapX = 68,
    gapY = 58,
    pad = 24;

  const boxDims = list.map((cls) => {
    const allTexts = [cls.id, cls.stereotype, ...cls.attrs, ...cls.methods].filter(Boolean);
    const widest = allTexts.reduce((best, cur) => (cur.length > best.length ? cur : best), cls.id);
    const w = calcVisualNodeWidth(widest.slice(0, 32), 168, 260);
    const headH = cls.stereotype ? 44 : 32;
    const attrH = Math.max(22, cls.attrs.length * 18 + 10);
    const methH = Math.max(22, cls.methods.length * 18 + 10);
    return { w, headH, attrH, methH, h: headH + attrH + methH };
  });

  const colW = Math.max(...boxDims.map((d) => d.w));
  const rowCount = Math.ceil(list.length / cols);
  const rowHeights = Array.from({ length: rowCount }, (_, r) =>
    Math.max(...boxDims.slice(r * cols, (r + 1) * cols).map((d) => d.h)),
  );

  const pos = new Map();
  let yCursor = pad;
  for (let r = 0; r < rowCount; r++) {
    for (let c = 0; c < cols; c++) {
      const idx = r * cols + c;
      if (idx >= list.length) break;
      const cls = list[idx];
      const dim = boxDims[idx];
      const x = pad + c * (colW + gapX) + (colW - dim.w) / 2;
      pos.set(cls.id, { ...dim, x, y: yCursor });
    }
    yCursor += rowHeights[r] + gapY;
  }

  const totalW = pad * 2 + cols * colW + Math.max(0, cols - 1) * gapX;
  const totalH = Math.max(130, yCursor - gapY + pad);

  const out = [
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${Math.ceil(totalW)} ${Math.ceil(totalH)}" width="100%" role="img" aria-label="类结构图">`,
    `<defs>`,
    `<marker id="sciauto-cls-inherit" viewBox="0 0 12 12" refX="1" refY="6" markerWidth="8" markerHeight="8" orient="auto"><polygon points="1,6 11,1 11,11" fill="${pal.bg}" stroke="${pal.sky}" stroke-width="1.5"/></marker>`,
    `<marker id="sciauto-cls-inherit-end" viewBox="0 0 12 12" refX="11" refY="6" markerWidth="8" markerHeight="8" orient="auto"><polygon points="11,6 1,1 1,11" fill="${pal.bg}" stroke="${pal.sky}" stroke-width="1.5"/></marker>`,
    `<marker id="sciauto-cls-comp" viewBox="0 0 14 10" refX="1" refY="5" markerWidth="9" markerHeight="7" orient="auto"><polygon points="1,5 7,1 13,5 7,9" fill="${pal.fg}"/></marker>`,
    `<marker id="sciauto-cls-agg" viewBox="0 0 14 10" refX="1" refY="5" markerWidth="9" markerHeight="7" orient="auto"><polygon points="1,5 7,1 13,5 7,9" fill="${pal.bg}" stroke="${pal.fg}" stroke-width="1.4"/></marker>`,
    `<marker id="sciauto-cls-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M 0 1 L 10 5 L 0 9 z" fill="${pal.edge}"/></marker>`,
    `</defs>`,
  ];

  for (const r of rels) {
    const a = pos.get(r.from),
      b = pos.get(r.to);
    if (!a || !b) continue;
    const sameRow = Math.abs(a.y - b.y) < 10;
    const x1 = sameRow ? (a.x < b.x ? a.x + a.w : a.x) : a.x + a.w / 2;
    const y1 = sameRow ? a.y + a.h / 2 : a.y < b.y ? a.y + a.h : a.y;
    const x2 = sameRow ? (a.x < b.x ? b.x : b.x + b.w) : b.x + b.w / 2;
    const y2 = sameRow ? b.y + b.h / 2 : a.y < b.y ? b.y : b.y + b.h;
    const dashed = r.op.includes("..") ? ' stroke-dasharray="5 3"' : "";
    let markerStart = "";
    let markerEnd = "";
    if (r.op === "<|--" || r.op === "<|..") markerStart = ' marker-start="url(#sciauto-cls-inherit)"';
    else if (r.op === "--|>" || r.op === "..|>") markerEnd = ' marker-end="url(#sciauto-cls-inherit-end)"';
    else if (r.op === "*--") markerStart = ' marker-start="url(#sciauto-cls-comp)"';
    else if (r.op === "o--") markerStart = ' marker-start="url(#sciauto-cls-agg)"';
    else if (r.op.endsWith(">")) markerEnd = ' marker-end="url(#sciauto-cls-arrow)"';

    out.push(
      `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${pal.edge}" stroke-width="1.5"${dashed}${markerStart}${markerEnd}/>`,
    );
    if (r.label) {
      const mx = (x1 + x2) / 2;
      const my = (y1 + y2) / 2 - 6;
      out.push(
        `<text x="${mx.toFixed(1)}" y="${my.toFixed(1)}" text-anchor="middle" font-size="11" fill="${pal.muted}">${escXml(r.label.slice(0, 22))}</text>`,
      );
    }
  }

  for (const cls of list) {
    const p = pos.get(cls.id);
    if (!p) continue;
    const yAttr = p.y + p.headH;
    const yMeth = yAttr + p.attrH;
    out.push(
      `<g data-mermaid-class="${escXml(cls.id)}">`,
      `<rect x="${p.x.toFixed(1)}" y="${p.y.toFixed(1)}" width="${p.w}" height="${p.h}" rx="8" fill="${pal.bg}" stroke="${pal.border}" stroke-width="1.5"/>`,
      cls.stereotype
        ? `<text x="${(p.x + p.w / 2).toFixed(1)}" y="${p.y + 15}" text-anchor="middle" font-size="10" fill="${pal.muted}">${escXml(cls.stereotype)}</text>`
        : "",
      `<text x="${(p.x + p.w / 2).toFixed(1)}" y="${p.y + (cls.stereotype ? 32 : 21)}" text-anchor="middle" font-size="12.5" font-weight="600" fill="${pal.fg}">${escXml(cls.id)}</text>`,
      `<line x1="${p.x.toFixed(1)}" y1="${yAttr}" x2="${(p.x + p.w).toFixed(1)}" y2="${yAttr}" stroke="${pal.border}"/>`,
    );
    cls.attrs.forEach((attr, idx) => {
      out.push(
        `<text x="${(p.x + 10).toFixed(1)}" y="${yAttr + 17 + idx * 18}" font-size="11" font-family="ui-monospace,monospace" fill="${pal.muted}">${escXml(attr.slice(0, 32))}</text>`,
      );
    });
    out.push(
      `<line x1="${p.x.toFixed(1)}" y1="${yMeth}" x2="${(p.x + p.w).toFixed(1)}" y2="${yMeth}" stroke="${pal.border}"/>`,
    );
    cls.methods.forEach((meth, idx) => {
      out.push(
        `<text x="${(p.x + 10).toFixed(1)}" y="${yMeth + 17 + idx * 18}" font-size="11" font-family="ui-monospace,monospace" fill="${pal.fg}">${escXml(meth.slice(0, 32))}</text>`,
      );
    });
    out.push(`</g>`);
  }

  out.push("</svg>");
  return out.join("");
}

export function renderLocalMermaidSvg(code = "", theme = "dark") {
  const resolvedTheme = detectDocTheme(theme);
  const lines = String(code || "")
    .trim()
    .split(/\r?\n/);
  const head = (lines[0] || "").trim().toLowerCase();
  if (head.startsWith("sequencediagram")) return renderSequenceSvg(lines, resolvedTheme);
  if (head.startsWith("statediagram")) return parseFlowchartOrState(lines, true, resolvedTheme);
  if (head.startsWith("classdiagram")) return renderClassDiagramSvg(lines, resolvedTheme);
  if (head.startsWith("erdiagram")) return renderErSvg(lines, resolvedTheme);
  if (head.startsWith("xychart")) return renderXyChartSvg(lines, resolvedTheme);
  return parseFlowchartOrState(lines, false, resolvedTheme);
}

export function MermaidDiagramCard({ code, title = "科研架构与流程图", theme, onOpenArtifact }) {
  const [zoom, setZoom] = React.useState(100);
  const activeTheme = useObservedTheme(theme);
  const svgMarkup = React.useMemo(() => renderLocalMermaidSvg(code, activeTheme), [code, activeTheme]);
  const dataUri = React.useMemo(
    () => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svgMarkup)}`,
    [svgMarkup],
  );

  function exportSvg() {
    if (typeof document === "undefined" || typeof Blob === "undefined" || typeof URL === "undefined") return;
    const url = URL.createObjectURL(new Blob([svgMarkup], { type: "image/svg+xml;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${title.replace(/\s+/g, "-")}.svg`;
    a.click?.();
    setTimeout(() => URL.revokeObjectURL?.(url), 1200);
  }

  return h(
    "div",
    { "data-mermaid-diagram": "true", className: "sciauto-art-frame" },
    h(
      "div",
      { className: "sciauto-art-bar" },
      h("strong", { className: "sciauto-art-title truncate" }, title),
      h(
        "div",
        { className: "sciauto-art-actions" },
        h(
          "button",
          { type: "button", "aria-label": "缩小图表", onClick: () => setZoom((z) => Math.max(60, z - 20)), className: "sciauto-art-mini-btn" },
          "−",
        ),
        h("code", { className: "sciauto-art-ver-tag" }, `${zoom}%`),
        h(
          "button",
          { type: "button", "aria-label": "放大图表", onClick: () => setZoom((z) => Math.min(180, z + 20)), className: "sciauto-art-mini-btn" },
          "+",
        ),
        h(
          "button",
          { type: "button", "aria-label": "导出矢量 SVG", onClick: exportSvg, className: "sciauto-art-mini-btn" },
          h(DownloadSvg, { className: "size-3" }),
          "SVG",
        ),
        onOpenArtifact &&
          h(
            "button",
            {
              type: "button",
              "data-open-artifact-studio": "true",
              onClick: () =>
                onOpenArtifact({
                  id: canonicalArtifactSeriesId("mermaid", title),
                  kind: "mermaid",
                  title,
                  content: code,
                  versions: [{ version: 1, content: code }],
                }),
              className: "sciauto-art-mini-btn",
            },
            "在画布打开",
          ),
      ),
    ),
    h(
      "div",
      { className: "sciauto-art-canvas" },
      h("img", {
        src: dataUri,
        alt: title,
        style: { width: `${zoom}%`, maxWidth: "none", display: "block", margin: "0 auto" },
      }),
    ),
  );
}

/* ---------------- 2. Multi-Frame Slide Carousel Card ---------------- */

export function CarouselCard({ slides = [], title = "多帧实验对照", renderSlide }) {
  const validSlides = Array.isArray(slides) ? slides.filter((s) => String(s || "").trim()) : [];
  const [idx, setIdx] = React.useState(0);
  if (!validSlides.length) return null;
  const cur = Math.min(idx, validSlides.length - 1);

  return h(
    "div",
    {
      "data-carousel-card": "true",
      tabIndex: 0,
      onKeyDown: (e) => {
        if (e.key === "ArrowRight") setIdx((i) => (i + 1) % validSlides.length);
        else if (e.key === "ArrowLeft") setIdx((i) => (i - 1 + validSlides.length) % validSlides.length);
      },
      className: "sciauto-art-frame",
    },
    h(
      "div",
      { className: "sciauto-art-bar" },
      h("strong", { className: "sciauto-art-title truncate" }, title),
      h(
        "div",
        { className: "sciauto-art-actions" },
        h(
          "button",
          {
            type: "button",
            "data-carousel-prev": "true",
            "aria-label": "上一帧",
            onClick: () => setIdx((i) => (i - 1 + validSlides.length) % validSlides.length),
            className: "sciauto-art-mini-btn",
          },
          "‹",
        ),
        h("code", { className: "sciauto-art-ver-tag" }, `${cur + 1} / ${validSlides.length}`),
        h(
          "button",
          {
            type: "button",
            "data-carousel-next": "true",
            "aria-label": "下一帧",
            onClick: () => setIdx((i) => (i + 1) % validSlides.length),
            className: "sciauto-art-mini-btn",
          },
          "›",
        ),
      ),
    ),
    h(
      "div",
      { className: "sciauto-art-slide-body" },
      typeof renderSlide === "function"
        ? renderSlide(validSlides[cur], cur)
        : h("div", { className: "sciauto-art-slide-text" }, ...renderCarouselInlineNodes(validSlides[cur])),
    ),
  );
}

/* ---------------- 3. Strict Cross-Origin Sandboxed Generative UI Frame ---------------- */

export const STRICT_SANDBOX_POLICY = "allow-scripts";
export const AIRGAPPED_GENUI_CSP =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none';";

export function parseBoundedGenUiHeightMessage(ev, expectedWindow) {
  if (!expectedWindow || !ev || ev.source !== expectedWindow) return null;
  const data = ev.data;
  if (!data || data.type !== "sciauto-genui-height") return null;
  const raw = Number(data.height);
  if (!Number.isFinite(raw) || raw <= 0) return null;
  return Math.min(1600, Math.max(120, Math.round(raw)));
}

export function buildSandboxedWidgetSrcdoc(rawHtml = "", theme = "dark") {
  const isDark = theme !== "light";
  const palette = isDark
    ? {
        "--background": "#171717",
        "--card": "#242424",
        "--card-border": "#2e2e2e",
        "--border": "#2e2e2e",
        "--foreground": "#fafafa",
        "--muted-foreground": "#adadad",
        "--primary": "#ebebeb",
        "--primary-foreground": "#171717",
        "--accent-emerald": "#34d399",
        "--accent-amber": "#fbbf24",
        "--accent-sky": "#60a5fa",
        "--chart-1": "#60a5fa",
        "--chart-2": "#34d399",
        "--chart-3": "#fbbf24",
      }
    : {
        "--background": "#ffffff",
        "--card": "#fafafa",
        "--card-border": "#e5e5e5",
        "--border": "#e5e5e5",
        "--foreground": "#0a0a0a",
        "--muted-foreground": "#595959",
        "--primary": "#171717",
        "--primary-foreground": "#fafafa",
        "--accent-emerald": "#047857",
        "--accent-amber": "#a15007",
        "--accent-sky": "#0369a1",
        "--chart-1": "#0369a1",
        "--chart-2": "#047857",
        "--chart-3": "#a15007",
      };
  const cssVars = Object.entries(palette)
    .map(([k, v]) => `${k}:${v};`)
    .join("");

  const bridgeScript = `<script>
(function(){
  window.addEventListener("message", function(ev){
    var d = ev && ev.data;
    if (!d || d.type !== "sciauto-theme-sync") return;
    document.documentElement.className = d.theme === "light" ? "light" : "dark";
    if (d.vars) {
      for (var k in d.vars) document.documentElement.style.setProperty(k, d.vars[k]);
    }
    window.dispatchEvent(new CustomEvent("themechange", { detail: d }));
  });
  function reportHeight(){
    var rawH = document.body ? (document.body.offsetHeight + 12) : (document.documentElement.scrollHeight || 160);
    var h = Math.min(1600, Math.max(120, rawH));
    parent.postMessage({ type: "sciauto-genui-height", height: h }, "*");
  }
  window.addEventListener("load", reportHeight);
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(reportHeight).observe(document.documentElement);
})();
</script>`;

  return `<!doctype html><html class="${isDark ? "dark" : "light"}" style="color-scheme:${isDark ? "dark" : "light"}"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${AIRGAPPED_GENUI_CSP}"><style>:root{color-scheme:${isDark ? "dark" : "light"};${cssVars}}*{box-sizing:border-box}html,body{margin:0;background:var(--card);color:var(--foreground)}body{padding:8px 10px;font:13.5px/1.5 system-ui,-apple-system,sans-serif}</style>${bridgeScript}</head><body>${rawHtml}</body></html>`;
}

export function SandboxedGenerativeWidget({ html, title = "交互式科研小组件", theme, heightPx = 220, onOpenArtifact }) {
  const iframeRef = React.useRef(null);
  const [frameH, setFrameH] = React.useState(heightPx);
  const activeTheme = useObservedTheme(theme);
  const srcdoc = React.useMemo(() => buildSandboxedWidgetSrcdoc(html, activeTheme), [html, activeTheme]);

  React.useEffect(() => {
    if (typeof window === "undefined") return;
    const onMsg = (ev) => {
      const nextH = parseBoundedGenUiHeightMessage(ev, iframeRef.current?.contentWindow || null);
      if (nextH !== null) {
        setFrameH(nextH);
      }
    };
    window.addEventListener("message", onMsg);
    return () => window.removeEventListener("message", onMsg);
  }, []);

  React.useEffect(() => {
    const win = iframeRef.current?.contentWindow;
    if (win?.postMessage) {
      win.postMessage({ type: "sciauto-theme-sync", theme }, "*");
    }
  }, [theme]);

  return h(
    "div",
    { "data-generative-widget": "true", className: "sciauto-art-frame" },
    h(
      "div",
      { className: "sciauto-art-bar" },
      h("strong", { className: "sciauto-art-title truncate" }, title),
      h(
        "div",
        { className: "sciauto-art-actions" },
        h("code", { className: "sciauto-art-ver-tag" }, "隔离沙箱"),
        onOpenArtifact &&
          h(
            "button",
            {
              type: "button",
              "data-open-artifact-studio": "true",
              onClick: () =>
                onOpenArtifact({
                  id: canonicalArtifactSeriesId("generative-ui", title),
                  kind: "generative-ui",
                  title,
                  content: html,
                  versions: [{ version: 1, content: html }],
                }),
              className: "sciauto-art-mini-btn",
            },
            "在画布打开",
          ),
      ),
    ),
    h("iframe", {
      ref: iframeRef,
      title,
      sandbox: STRICT_SANDBOX_POLICY,
      referrerPolicy: "no-referrer",
      srcDoc: srcdoc,
      srcdoc,
      style: { width: "100%", height: `${frameH}px`, border: "none", display: "block", background: "transparent" },
    }),
  );
}

/* ---------------- 4. Claude Artifacts Extraction, Inline Card & v1..vN Studio ---------------- */

const WIDGET_KIND_ALIASES = new Set([
  "widget",
  "html",
  "generative-ui",
  "genui",
  "generative_ui",
  "html-widget",
  "sciauto-ui",
]);

export function canonicalArtifactKind(rawKind = "") {
  const k = String(rawKind || "").trim().toLowerCase();
  if (WIDGET_KIND_ALIASES.has(k)) return "generative-ui";
  return k || "generative-ui";
}

export function canonicalArtifactSeriesId(kind = "generative-ui", title = "") {
  const normKind = canonicalArtifactKind(kind);
  const normTitle = String(title || "科研生成产物").trim() || "科研生成产物";
  return `${normKind}:${normTitle}`;
}

export function extractTurnArtifacts(messages = []) {
  const byKey = new Map();
  const fenceRe = /```(generative-ui|genui|generative_ui|html-widget|sciauto-ui|html|mermaid|svg|latex|tex|typst|python)([^\n]*)\n([\s\S]*?)```/gi;

  (Array.isArray(messages) ? messages : []).forEach((msg, mIdx) => {
    if (msg?.role !== "assistant") return;
    const text = String(msg?.content || "");
    let m;
    fenceRe.lastIndex = 0;
    let blockIdx = 0;
    while ((m = fenceRe.exec(text)) !== null) {
      const rawLang = m[1].toLowerCase();
      const lang = canonicalArtifactKind(rawLang);
      const meta = m[2] || "";
      const body = m[3].trim();
      if (!body) continue;
      const titleMatch = meta.match(/(?:title|name|path)=["']([^"']+)["']/i);
      const isRichVisual =
        ["mermaid", "svg"].includes(lang) ||
        (rawLang !== "html" && lang === "generative-ui") ||
        (rawLang === "html" && /<(div|canvas|svg|input|button|script|style)\b/i.test(body));
      if (!isRichVisual && !titleMatch) continue;
      const title = titleMatch
        ? titleMatch[1]
        : lang === "mermaid"
          ? "科研架构流程图"
          : lang === "svg"
            ? "矢量科研图件"
            : lang === "generative-ui"
              ? "交互式科研小组件"
              : `${lang} 科研产物`;
      const seriesKey = canonicalArtifactSeriesId(lang, title);
      if (!byKey.has(seriesKey)) {
        byKey.set(seriesKey, {
          id: seriesKey,
          kind: lang,
          badge: lang === "mermaid" ? "MERMAID" : lang === "svg" ? "SVG" : lang === "generative-ui" ? "WIDGET" : lang.toUpperCase(),
          title,
          path: titleMatch && /\.[a-z0-9]+$/i.test(titleMatch[1]) ? titleMatch[1] : `${title.replace(/\s+/g, "_")}.${lang === "mermaid" ? "mmd" : lang === "generative-ui" ? "html" : lang}`,
          versions: [],
        });
      }
      const entry = byKey.get(seriesKey);
      entry.versions.push({
        version: entry.versions.length + 1,
        turn: msg.turn || `turn_${mIdx + 1}`,
        blockIdx: blockIdx++,
        content: body,
      });
    }
  });

  return [...byKey.values()].map((art) => ({
    ...art,
    content: art.versions[art.versions.length - 1]?.content || "",
  }));
}

export function ArtifactInlineCard({ artifact, onOpen }) {
  if (!artifact) return null;
  const verCount = Array.isArray(artifact.versions) && artifact.versions.length ? artifact.versions.length : 1;
  return h(
    "div",
    { "data-artifact-inline-card": "true", className: "sciauto-art-inline-pill" },
    h(
      "div",
      { className: "sciauto-art-inline-meta" },
      h("span", { className: "sciauto-art-badge" }, artifact.badge || "ARTIFACT"),
      h("strong", { className: "sciauto-art-title truncate" }, artifact.title || "科研生成产物"),
      h("code", { className: "sciauto-art-ver-tag" }, `v${verCount}`),
    ),
    h(
      Button,
      {
        size: "sm",
        variant: "secondary",
        "data-open-artifact-studio": "true",
        onClick: () => onOpen?.(artifact),
      },
      "打开画布",
      h(ChevronRightSvg, { className: "size-3" }),
    ),
  );
}

function buildVersionLineDiff(prevText = "", curText = "") {
  const a = String(prevText || "").split(/\r?\n/);
  const b = String(curText || "").split(/\r?\n/);
  const rows = [];
  const maxLen = Math.max(a.length, b.length);
  for (let i = 0; i < maxLen; i++) {
    const la = a[i];
    const lb = b[i];
    if (la === lb) {
      rows.push({ kind: "ctx", text: `  ${lb ?? ""}` });
    } else {
      if (la !== undefined) rows.push({ kind: "del", text: `- ${la}` });
      if (lb !== undefined) rows.push({ kind: "add", text: `+ ${lb}` });
    }
  }
  return rows;
}

export function ClaudeArtifactStudio({
  artifact,
  allArtifacts = [],
  theme = "dark",
  writable = true,
  project = null,
  request = null,
  onSelectArtifact,
}) {
  const normalizedIncomingId = artifact
    ? canonicalArtifactSeriesId(
        artifact.kind || String(artifact.id || "").split(":")[0] || "generative-ui",
        artifact.title || String(artifact.id || "").replace(/^[^:]+:/, ""),
      )
    : "";
  const matchedSeries =
    (artifact && allArtifacts.find((a) => a.id === artifact.id || a.id === normalizedIncomingId)) || null;
  const activeArt =
    matchedSeries && (!Array.isArray(artifact?.versions) || (matchedSeries.versions?.length || 0) >= artifact.versions.length)
      ? matchedSeries
      : artifact
        ? { ...artifact, id: matchedSeries?.id || normalizedIncomingId || artifact.id }
        : allArtifacts[allArtifacts.length - 1] || null;
  const selectOptions =
    activeArt && allArtifacts.length > 0 && !allArtifacts.some((a) => a.id === activeArt.id)
      ? [activeArt, ...allArtifacts]
      : allArtifacts;
  const versions =
    Array.isArray(activeArt?.versions) && activeArt.versions.length > 0
      ? activeArt.versions
      : activeArt
        ? [{ version: 1, content: activeArt.content || "" }]
        : [];
  const [verIdx, setVerIdx] = React.useState(() => Math.max(0, versions.length - 1));
  const [viewMode, setViewMode] = React.useState("preview"); // "preview" | "code" | "diff"
  const [saveNotice, setSaveNotice] = React.useState("");
  const [copied, setCopied] = React.useState(false);

  React.useEffect(() => {
    setVerIdx(Math.max(0, versions.length - 1));
    setSaveNotice("");
  }, [activeArt?.id, versions.length]);

  if (!activeArt) {
    return h(
      "div",
      { "data-claude-artifact-studio": "true", className: "sciauto-art-studio-empty" },
      "对话中生成的 Mermaid 流程图、交互式 HTML 小组件或矢量科研图件将在此处汇集，支持预览、源码与 v1..vN 多版本滑块对比。",
    );
  }

  const safeIdx = Math.min(Math.max(0, verIdx), versions.length - 1);
  const curVer = versions[safeIdx] || { version: 1, content: activeArt.content || "" };
  const prevVer = safeIdx > 0 ? versions[safeIdx - 1] : null;
  const diffRows = viewMode === "diff" && prevVer ? buildVersionLineDiff(prevVer.content, curVer.content) : [];

  async function saveToProject() {
    if (!project?.id || typeof request !== "function" || !writable) return;
    const filename = (activeArt.path || `${activeArt.title || "artifact"}.html`).split("/").pop();
    try {
      await request("create-member", {
        project: project.id,
        folder: "",
        name: filename,
        kind: "file",
        text: curVer.content,
      });
      setSaveNotice(`已保存 v${curVer.version} 至工程文件 ${filename}`);
    } catch (err) {
      setSaveNotice(err?.message || "保存至工程失败");
    }
  }

  async function copySource() {
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(curVer.content);
        setCopied(true);
        setTimeout(() => setCopied(false), 1400);
      }
    } catch {}
  }

  return h(
    "section",
    { "data-claude-artifact-studio": "true", className: "sciauto-art-studio" },
    h(
      "header",
      { className: "sciauto-art-studio-head" },
      h(
        "div",
        { className: "sciauto-art-inline-meta" },
        h("span", { className: "sciauto-art-badge" }, activeArt.badge || "ARTIFACT"),
        selectOptions.length > 1
          ? h(
              StudioSelect,
              {
                "aria-label": "切换会话生成产物",
                value: activeArt.id,
                onChange: (e) => {
                  const picked = selectOptions.find((a) => a.id === e.target.value);
                  if (picked) onSelectArtifact?.(picked);
                },
                className: "sciauto-art-select",
              },
              selectOptions.map((a) => h("option", { key: a.id, value: a.id }, `${a.title} (v${a.versions?.length || 1})`)),
            )
          : h("strong", { className: "sciauto-art-title truncate" }, activeArt.title),
      ),
      h(
        "div",
        { "data-artifact-mode-toggle": "true", className: "sciauto-art-mode-tabs" },
        [
          ["preview", "预览", EyeSvg],
          ["code", "源码", CodeSvg],
          ...(versions.length > 1 ? [["diff", "版本对比", null]] : []),
        ].map(([id, lbl, IconComp]) =>
          h(
            "button",
            {
              key: id,
              type: "button",
              "data-artifact-view-mode": id,
              "data-active": String(viewMode === id),
              onClick: () => setViewMode(id),
              className: "sciauto-art-mode-btn",
            },
            IconComp && h(IconComp, { className: "size-3.5" }),
            lbl,
          ),
        ),
      ),
    ),

    /* v1 .. vN Historical Version Scrubber Bar */
    h(
      "div",
      { "data-artifact-version-bar": "true", className: "sciauto-art-ver-bar" },
      h(
        "div",
        { className: "sciauto-art-actions" },
        versions.map((v, i) =>
          h(
            "button",
            {
              key: v.version,
              type: "button",
              "data-artifact-ver-btn": String(i),
              "data-active": String(i === safeIdx),
              onClick: () => setVerIdx(i),
              className: "sciauto-art-ver-pill",
            },
            `v${v.version}`,
          ),
        ),
        versions.length > 1 &&
          h("input", {
            type: "range",
            "data-artifact-version-slider": "true",
            "aria-label": "拖动切换历史版本",
            min: 0,
            max: versions.length - 1,
            value: safeIdx,
            onChange: (e) => setVerIdx(Number(e.target.value) || 0),
            className: "sciauto-art-slider",
          }),
      ),
      h(
        "div",
        { className: "sciauto-art-actions" },
        h(
          Button,
          { size: "sm", variant: "ghost", onClick: copySource },
          h(CopyCloneSvg, { className: "size-3.5" }),
          copied ? "已复制" : "复制",
        ),
        writable &&
          project?.id &&
          request &&
          h(
            Button,
            { size: "sm", variant: "outline", onClick: saveToProject },
            h(SaveSvg, { className: "size-3.5" }),
            "保存至工程",
          ),
      ),
    ),

    saveNotice && h("p", { role: "status", className: "sciauto-art-notice" }, saveNotice),

    /* Main Preview / Code / Version Diff Canvas */
    h(
      "div",
      { className: "sciauto-art-studio-body" },
      viewMode === "code"
        ? h("pre", { className: "sciauto-art-code-pre" }, h("code", null, curVer.content))
        : viewMode === "diff" && prevVer
          ? h(
              "div",
              { "data-artifact-version-diff": "true", className: "sciauto-art-diff-box" },
              h("div", { className: "sciauto-art-diff-head" }, `版本差异对照：v${prevVer.version} → v${curVer.version}`),
              diffRows.map((r, ri) =>
                h(
                  "div",
                  { key: ri, "data-diff-line": r.kind, className: "sciauto-art-diff-line" },
                  r.text,
                ),
              ),
            )
          : activeArt.kind === "mermaid"
            ? h(MermaidDiagramCard, { code: curVer.content, title: `${activeArt.title} · v${curVer.version}`, theme })
            : activeArt.kind === "svg"
              ? h("img", {
                  src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(curVer.content)}`,
                  alt: activeArt.title,
                  style: { maxWidth: "100%", display: "block", margin: "0 auto" },
                })
              : activeArt.kind === "generative-ui"
                ? h(SandboxedGenerativeWidget, {
                    html: curVer.content,
                    title: `${activeArt.title} · v${curVer.version}`,
                    theme,
                    heightPx: 340,
                  })
                : h("pre", { className: "sciauto-art-code-pre" }, h("code", null, curVer.content)),
    ),
  );
}
