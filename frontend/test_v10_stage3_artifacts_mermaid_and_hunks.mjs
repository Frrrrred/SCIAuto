import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

function createFakeDom() {
  const doc = {
    activeElement: null,
    documentElement: { dataset: {}, classList: { toggle() {}, contains: (cls) => cls === "dark" } },
    createElement: (t) => new El(t, doc),
    createElementNS: (_ns, t) => new El(t, doc),
    createTextNode: (v) => new Txt(v, doc),
    addEventListener() {},
    removeEventListener() {},
  };
  class El {
    constructor(tag, ownerDoc) {
      this.nodeType = 1;
      this.ownerDocument = ownerDoc;
      this.tagName = String(tag).toUpperCase();
      this.attributes = new Map();
      this.childNodes = [];
      this.listeners = new Map();
      this.parentNode = null;
      this.style = {};
      this.className = "";
      this.value = "";
      this.disabled = false;
      this.hidden = false;
    }
    get firstChild() { return this.childNodes[0] || null; }
    get nextSibling() {
      if (!this.parentNode) return null;
      const i = this.parentNode.childNodes.indexOf(this);
      return i >= 0 && i + 1 < this.parentNode.childNodes.length ? this.parentNode.childNodes[i + 1] : null;
    }
    appendChild(c) {
      if (c.parentNode) c.parentNode.removeChild(c);
      c.parentNode = this;
      this.childNodes.push(c);
      return c;
    }
    insertBefore(n, ref) {
      if (!ref) return this.appendChild(n);
      if (n === ref) return n;
      if (n.parentNode) n.parentNode.removeChild(n);
      const i = this.childNodes.indexOf(ref);
      n.parentNode = this;
      this.childNodes.splice(i >= 0 ? i : this.childNodes.length, 0, n);
      return n;
    }
    replaceChild(n, old) {
      const i = this.childNodes.indexOf(old);
      if (n.parentNode) n.parentNode.removeChild(n);
      old.parentNode = null;
      n.parentNode = this;
      if (i >= 0) this.childNodes[i] = n;
      return old;
    }
    removeChild(c) {
      const i = this.childNodes.indexOf(c);
      c.parentNode = null;
      if (i >= 0) this.childNodes.splice(i, 1);
      return c;
    }
    setAttribute(k, v) { this.attributes.set(String(k), String(v)); }
    getAttribute(k) { return this.attributes.has(String(k)) ? this.attributes.get(String(k)) : null; }
    removeAttribute(k) { this.attributes.delete(String(k)); }
    addEventListener(t, fn) {
      if (!this.listeners.has(t)) this.listeners.set(t, new Set());
      this.listeners.get(t).add(fn);
    }
    removeEventListener(t, fn) { this.listeners.get(t)?.delete(fn); }
    dispatchEvent(ev) { for (const fn of [...(this.listeners.get(ev.type) || [])]) fn(ev); }
    focus() { this.ownerDocument.activeElement = this; }
    get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
    set textContent(v) { this.childNodes = v ? [new Txt(v, this.ownerDocument)] : []; }
    findAll(pred, acc = []) {
      if (pred(this)) acc.push(this);
      for (const c of this.childNodes) if (c.findAll) c.findAll(pred, acc);
      return acc;
    }
  }
  class Txt {
    constructor(v, ownerDoc) {
      this.nodeType = 3;
      this.ownerDocument = ownerDoc;
      this.nodeValue = String(v);
    }
    get textContent() { return this.nodeValue; }
  }
  return doc;
}

const OPEN_MAP = {
  "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
  "./sciauto-button-primitive.js": path.join(OPEN_SHELL, "button-primitive.js"),
  "./sciauto-subagents.js": path.join(OPEN_SHELL, "subagents-open.js"),
  "./sciauto-terminal.js": path.join(OPEN_SHELL, "terminal-open.js"),
  "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
  "./sciauto-event-stream.js": path.join(HERE, "ui/event-stream.js"),
  "./sciauto-chat-state.js": path.join(HERE, "ui/chat-state.mjs"),
  "./sciauto-dag-workflow.js": path.join(HERE, "ui/dag-workflow.js"),
  "./sciauto-context-rail-ext.js": path.join(HERE, "ui/context-rail-ext.js"),
  "./sciauto-side-chat.js": path.join(HERE, "ui/side-chat.js"),
  "./sciauto-process-monitor.js": path.join(HERE, "ui/process-monitor.js"),
  "./sciauto-terminal-drawer.js": path.join(HERE, "ui/terminal-drawer.js"),
};

test("V10 Stage 3.1: canonicalArtifactSeriesId unifies widget/html/generative-ui IDs, preserves v1..v3 multi-turn slider when opened from inline widget, keeps <select> non-blank, and wires Track A onSelectArtifact", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in OPEN_MAP) return { url: pathToFileURL(OPEN_MAP[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, artMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    artMod = await import("./ui/generative-artifacts.js");
  } finally {
    hooks.deregister();
  }

  assert.equal(typeof artMod.canonicalArtifactSeriesId, "function", "Must export canonicalArtifactSeriesId");
  assert.equal(artMod.canonicalArtifactSeriesId("widget", "干涉条纹模拟器"), "generative-ui:干涉条纹模拟器");
  assert.equal(artMod.canonicalArtifactSeriesId("html", "干涉条纹模拟器"), "generative-ui:干涉条纹模拟器");
  assert.equal(artMod.canonicalArtifactSeriesId("generative-ui", "干涉条纹模拟器"), "generative-ui:干涉条纹模拟器");
  assert.equal(artMod.canonicalArtifactSeriesId("mermaid", "收敛判据图"), "mermaid:收敛判据图");

  const multiTurnMessages = [
    {
      role: "assistant",
      turn: "t1",
      content: '第一轮：\n```html title="干涉条纹模拟器"\n<div><input type="range" value="10"/></div>\n```',
    },
    {
      role: "assistant",
      turn: "t2",
      content: '第二轮：\n```generative-ui title="干涉条纹模拟器"\n<div><input type="range" value="40"/></div>\n```\n同时给出架构图：\n```mermaid title="收敛判据图"\nflowchart TD\n  A["采样"] --> B{"残差 < 1e-6?"}\n```',
    },
    {
      role: "assistant",
      turn: "t3",
      content: '第三轮：\n```html title="干涉条纹模拟器"\n<div><input type="range" value="85"/><canvas></canvas></div>\n```',
    },
  ];

  const allArtifacts = artMod.extractTurnArtifacts(multiTurnMessages);
  assert.equal(allArtifacts.length, 2, "html and generative-ui with same title must unify into one series alongside mermaid");
  const widgetSeries = allArtifacts.find((a) => a.title === "干涉条纹模拟器");
  assert.ok(widgetSeries);
  assert.equal(widgetSeries.id, "generative-ui:干涉条纹模拟器");
  assert.equal(widgetSeries.versions.length, 3, "Must preserve v1, v2, v3 across html + generative-ui fences");

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  let openedPayload = null;
  root.render(
    h(artMod.SandboxedGenerativeWidget, {
      title: "干涉条纹模拟器",
      html: "<div><input type='range' value='85'/></div>",
      theme: "dark",
      onOpenArtifact: (payload) => {
        openedPayload = payload;
      },
    }),
  );
  const openBtn = box.findAll((el) => el.getAttribute("data-open-artifact-studio") === "true")[0];
  assert.ok(openBtn, "Inline widget must render open-in-studio button");
  openBtn.dispatchEvent({ type: "click" });
  assert.ok(openedPayload, "Clicking open-in-studio must emit artifact payload");
  assert.equal(
    openedPayload.id,
    widgetSeries.id,
    "Inline widget payload ID must 100% match extractTurnArtifacts series ID (no widget: vs generative-ui: split)",
  );

  // Render ClaudeArtifactStudio with the single-turn inline payload + allArtifacts -> must hydrate full v1..v3 series and non-blank <select>
  let switchedTo = null;
  root.render(
    h(artMod.ClaudeArtifactStudio, {
      artifact: openedPayload,
      allArtifacts,
      theme: "dark",
      onSelectArtifact: (picked) => {
        switchedTo = picked;
      },
    }),
  );

  const selectEl = box.findAll((el) => el.getAttribute("data-studio-select") === "true")[0];
  assert.ok(selectEl, "Must render artifact series StudioSelect combobox when 2+ artifacts exist");
  assert.equal(box.findAll((el) => el.tagName === "SELECT").length, 0, "ClaudeArtifactStudio must render 0 native <select>");
  selectEl.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  const optionNodes = box.findAll((el) => el.getAttribute("role") === "option");
  const optionValues = optionNodes.map((o) => o.getAttribute("data-option-value"));
  assert.ok(optionValues.includes(selectEl.getAttribute("data-value")), `StudioSelect value (${selectEl.getAttribute("data-value")}) must match an existing option (${optionValues.join(", ")})`);

  const verBtns = box.findAll((el) => el.getAttribute("data-artifact-ver-btn") != null);
  assert.equal(verBtns.length, 3, "Studio opened from inline card must hydrate full v1, v2, v3 version history");
  const slider = box.findAll((el) => el.getAttribute("data-artifact-version-slider") === "true")[0];
  assert.ok(slider, "v1..v3 series must render version range slider");

  // Switch StudioSelect to mermaid artifact
  const mermaidOpt = optionNodes.find((o) => o.getAttribute("data-option-value") === "mermaid:收敛判据图");
  assert.ok(mermaidOpt, "StudioSelect listbox must include mermaid series option");
  mermaidOpt.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(switchedTo?.id, "mermaid:收敛判据图", "Choosing option in StudioSelect must invoke onSelectArtifact with picked series");
  root.unmount();

  // Verify Track A studio-workspace.js wires controlled selectedArtifact + onSelectArtifact
  const studioSrc = fs.readFileSync(path.join(HERE, "ui/studio-workspace.js"), "utf8");
  assert.match(studioSrc, /onSelectArtifact\s*:/, "Track A studio-workspace.js must wire onSelectArtifact to ClaudeArtifactStudio");
});

test("V10 Stage 3.2: renderLocalMermaidSvg renders true <polygon> diamond nodes, stadium/cylinder shapes, subgraph cluster frames, <br/> multiline tspans, dashed/thick edges, and 3-compartment classDiagram SVGs", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in OPEN_MAP) return { url: pathToFileURL(OPEN_MAP[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let artMod;
  try {
    artMod = await import("./ui/generative-artifacts.js");
  } finally {
    hooks.deregister();
  }

  const richFlowchart = [
    "flowchart TD",
    "  subgraph 预处理与校验",
    '    S(["加载原始光谱"]) ==> DB[("标定数据库")]',
    '    DB --> D{"信噪比 > 20 dB?<br/>且无饱和峰"}',
    "  end",
    '  D -.->|未达标| R["自适应重采样"]',
    '  D ==>|达标| F["非线性最小二乘拟合"]',
  ].join("\n");

  for (const theme of ["dark", "light"]) {
    const svg = artMod.renderLocalMermaidSvg(richFlowchart, theme);
    assert.match(svg, /^<svg[\s>]/);
    assert.match(svg, /<polygon\b[^>]*points=/, "Decision node {..} must render true geometric <polygon> diamond");
    assert.match(svg, /data-mermaid-subgraph="true"/, "subgraph block must render grouped subgraph container");
    assert.match(svg, /预处理与校验/, "subgraph title must appear in SVG");
    assert.match(svg, /<tspan\b/, "<br/> line breaks in node labels must render multi-line <tspan> elements");
    assert.match(svg, /stroke-dasharray=/, "Dotted edge -.-> must render stroke-dasharray");
    assert.match(svg, /stroke-width="2\.[4-9]"/, "Thick edge ==> must render heavier stroke-width");
    assert.doesNotMatch(svg.replaceAll('xmlns="http://www.w3.org/2000/svg"', ""), /https?:\/\//i);
  }

  const classSample = [
    "classDiagram",
    "  class BaseSolver {",
    "    +int maxIter",
    "    +checkConvergence()",
    "  }",
    "  class LorentzSolver {",
    "    +float gamma",
    "    +float center",
    "    +fitSpectrum()",
    "  }",
    "  class CalibrationVault {",
    "    +str sha256",
    "    +verify()",
    "  }",
    "  BaseSolver <|-- LorentzSolver : 继承",
    "  LorentzSolver *-- CalibrationVault : 绑定真值",
  ].join("\n");

  for (const theme of ["dark", "light"]) {
    const cSvg = artMod.renderLocalMermaidSvg(classSample, theme);
    assert.match(cSvg, /^<svg[\s>]/);
    assert.match(cSvg, /data-mermaid-class="BaseSolver"/, "classDiagram must render structured class boxes");
    assert.match(cSvg, /LorentzSolver/);
    assert.match(cSvg, /\+float gamma/);
    assert.match(cSvg, /\+fitSpectrum\(\)/);
    assert.match(cSvg, /继承/);
    assert.doesNotMatch(cSvg.replaceAll('xmlns="http://www.w3.org/2000/svg"', ""), /https?:\/\//i);
  }
});

test("V10 Stage 3.3: Track B OpenSessionChangesSummaryBar wires per-hunk selection, r12-hunk-apply selective accept, and full hunk revert while preserving open-workbench.js <= 520 LOC", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in OPEN_MAP) return { url: pathToFileURL(OPEN_MAP[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, diffMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    diffMod = await import("./ui/split-diff-reviewer.js");
  } finally {
    hooks.deregister();
  }

  const rpcCalls = [];
  let appliedCount = 0;

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  const display = event => root.render(
    h(diffMod.OpenSessionChangesSummaryBar, {
      project: "proj_1",
      chat: "chat_1",
      writable: true,
      fileChanges: [
        { id: event, path: "analysis/fit.py", status: "pending", added: 2, removed: 2 },
      ],
      onApplied: () => {
        appliedCount += 1;
      },
      request: async (route, payload) => {
        rpcCalls.push({ route, payload });
        if (payload?.op === "r12-hunk-diff") {
          const {page,row,column} = payload.args;
          return {
            page,row,column,count:2,path:"analysis/fit.py",next:page===0?[1,0,0]:null,
            baseSha: "sha_base_001",
            proposedSha: "sha_prop_002",
            hunks: [
              {
                id: "hk-0",
                index: 0,
                header: "@@ -1,1 +1,1 @@",
                added: 1,
                removed: 1,
                lines: [
                  { type: "del", oldLine: 1, newLine: null, text: "lr = 1e-2" },
                  { type: "add", oldLine: null, newLine: 1, text: "lr = 3e-4" },
                ],
              },
              {
                id: "hk-1",
                index: 1,
                header: "@@ -10,1 +10,1 @@",
                added: 1,
                removed: 1,
                lines: [
                  { type: "del", oldLine: 10, newLine: null, text: "seed = 0" },
                  { type: "add", oldLine: null, newLine: 10, text: "seed = 42" },
                ],
              },
            ].slice(page,page+1),
          };
        }
        if (payload?.op === "r12-hunk-apply") {
          return { event: payload.args.event, status: "done", checkpointId: "cp_01", remainingHunks: 0 };
        }
        return {};
      },
    }),
  );

  display("ev_1");
  // Expand split diff review
  const expandBtn = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("双栏审阅"))[0];
  assert.ok(expandBtn);
  expandBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 25));

  const next = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("下一页"))[0];
  assert.ok(next);
  next.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 25));
  // Toggle hunk hk-1 OFF (skip index 1, keep index 0)
  const toggleHk1 = box.findAll((el) => el.getAttribute("data-hunk-accept-toggle") === "hk-1")[0];
  assert.ok(toggleHk1, "Track B OpenSessionChangesSummaryBar must pass onToggleHunk so per-hunk accept toggle renders");
  toggleHk1.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 10));

  const applyBtn = box.findAll((el) => el.getAttribute("data-apply-selected-hunks") === "ev_1")[0];
  assert.ok(applyBtn, "Must render apply-selected-hunks button for pending file change");
  applyBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 25));

  const applyCalls = rpcCalls.filter((c) => c.payload?.op === "r12-hunk-apply");
  assert.equal(applyCalls.length, 1);
  assert.deepEqual(applyCalls[0].payload.args, {
    chat: "chat_1",
    event: "ev_1",
    excludedRanges: [[1, 1]],
    baseSha: "sha_base_001",
    proposedSha: "sha_prop_002",
    finishReview: true,
  });
  assert.equal(appliedCount, 1, "Applying selected hunks must trigger onApplied session refresh");

  // A finished event cannot be written a second time. Reject another proposal from its first page.
  assert.equal(box.findAll((el) => el.getAttribute("data-revert-all-hunks") === "ev_1").length, 0);
  display("ev_2");
  await new Promise((r) => setTimeout(r, 25));
  const revertBtn = box.findAll((el) => el.getAttribute("data-revert-all-hunks") === "ev_2")[0];
  assert.ok(revertBtn, "Must render revert-all-hunks button for pending file change");
  revertBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 25));

  const applyCallsAfterRevert = rpcCalls.filter((c) => c.payload?.op === "r12-hunk-apply");
  assert.equal(applyCallsAfterRevert.length, 2);
  assert.deepEqual(applyCallsAfterRevert[1].payload.args.excludedRanges, [[0, 1]], "Revert-all must exclude all hunk indices [0, 1]");
  root.unmount();

  const entryLoc = fs.readFileSync(path.join(OPEN_SHELL, "open-workbench.js"), "utf8").split(/\r?\n/).length;
  assert.ok(entryLoc <= 520, `open-workbench.js must remain <= 520 lines (got ${entryLoc})`);
});
