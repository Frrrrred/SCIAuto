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
    documentElement: { dataset: {}, classList: { toggle() {}, contains: () => true } },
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

test("V9 Stage 3.1: live-execution-hud.js eliminates raw sciauto_* tool names and renders Antigravity Steps k/N + Live Focus HUD and 4-card Context Rail", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in OPEN_MAP) return { url: pathToFileURL(OPEN_MAP[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, hudMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    hudMod = await import("./ui/live-execution-hud.js");
  } finally {
    hooks.deregister();
  }

  assert.doesNotMatch(hudMod.humanizeToolName("sciauto_compile_manuscript"), /sciauto_/);
  assert.doesNotMatch(hudMod.humanizeToolName("sciauto_unknown_internal_helper"), /sciauto_/);
  assert.match(hudMod.humanizeToolName("sciauto_compile_manuscript"), /编译/);

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(
    h(
      "div",
      null,
      h(hudMod.LiveExecutionHud, {
        preview: { step: 2, maxSteps: 3, focus: "sciauto_run_python 拟合弛豫时间常数", elapsedMs: 1800 },
        planSteps: [
          { id: "s1", title: "扣除暗电流基线", status: "completed" },
          { id: "s2", title: "拟合双指数衰减曲线", status: "in_progress" },
          { id: "s3", title: "导出残差分布图", status: "todo" },
        ],
        tools: [{ name: "sciauto_run_python", duration: "1.2s" }],
        streaming: true,
      }),
      h(hudMod.OpenContextFourCardRail, {
        project: { id: "p1", title: "光谱课题", role: "owner" },
        session: { id: "c1", messages: [] },
        railSnap: {
          plan: { revision: 1, steps: [{ id: "s1", title: "核验标定常数", status: "in_progress" }], summary: { total: 1, completed: 0 } },
          persona: { layers: [{ scope: "project", path: "AGENTS.md", active: true }] },
          memory: { proposals: [{ id: "m1", title: "暗噪声均值 1.4 ADU" }] },
          agents: { lanes: [{ id: "a1", role: "统计复核智能体", status: "running", summary: "检验正态性假设" }] },
        },
        writable: true,
        request: async () => ({ ok: true }),
      }),
    ),
  );

  assert.equal(box.findAll((el) => el.getAttribute("data-antigravity-hud") === "true").length, 1);
  assert.equal(box.findAll((el) => el.getAttribute("data-live-step-focus") === "true").length, 1);
  assert.doesNotMatch(box.textContent, /sciauto_run_python/, "Raw sciauto_* identifier must not leak into HUD text");
  assert.match(box.textContent, /2\s*\/\s*3/);
  for (const cardId of ["plan", "rules", "memory", "agents"]) {
    assert.equal(box.findAll((el) => el.getAttribute("data-rail-card") === cardId).length, 1, `Missing 4-card rail card: ${cardId}`);
  }
  root.unmount();
});

test("V9 Stage 3.2: generative-artifacts.js renders zero-CDN local Mermaid SVGs, Carousel slides, strict sandbox='allow-scripts' Generative UI, and Claude v1..vN Artifact slider", async () => {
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

  // 1. Local zero-CDN Mermaid SVG engine across all 5 diagram families
  for (const sample of [
    'flowchart LR\n  A["原始谱图"] --> B["基线扣除"] --> C["洛伦兹拟合"]',
    "sequenceDiagram\n  User->>Solver: 提交矩阵\n  Solver-->>User: 返回特征值",
    "stateDiagram-v2\n  [*] --> 采样\n  采样 --> 收敛",
    "erDiagram\n  SAMPLE ||--o{ SPECTRUM : contains",
    'xychart-beta\n  title "SNR vs Exposure"\n  x-axis [10, 20, 40]\n  bar [18, 26, 35]\n  line [19, 27, 36]',
  ]) {
    const svg = artMod.renderLocalMermaidSvg(sample);
    assert.match(svg, /^<svg[\s>]/, "Must render valid inline SVG markup");
    assert.doesNotMatch(
      svg.replaceAll('xmlns="http://www.w3.org/2000/svg"', ""),
      /https?:\/\//i,
      "Local Mermaid SVG must make zero external CDN requests",
    );
  }

  // 2. Strict Generative UI iframe sandbox security policy
  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  const sampleMessages = [
    {
      role: "assistant",
      turn: "t1",
      content: '初版交互模拟器：\n```html title="干涉条纹模拟器"\n<div><input type="range" id="phase" value="10"/></div>\n```',
    },
    {
      role: "assistant",
      turn: "t2",
      content: '升级版双波长模拟器：\n```html title="干涉条纹模拟器"\n<div><input type="range" id="phase" value="45"/><canvas id="fringe"></canvas></div>\n```',
    },
  ];
  const grouped = artMod.extractTurnArtifacts(sampleMessages);
  assert.equal(grouped.length, 1, "Same-titled artifacts across turns must group into one versioned series");
  assert.equal(grouped[0].versions.length, 2, "Must track v1 and v2 revisions");

  root.render(
    h(
      "div",
      null,
      h(artMod.SandboxedGenerativeWidget, {
        title: "干涉条纹模拟器",
        html: "<div>Interactive Fringe Widget</div>",
        theme: "dark",
      }),
      h(artMod.CarouselCard, {
        title: "消融实验对比",
        slides: ["第一帧：无正则化基线", "第二帧：TV 正则化", "第三帧：物理约束先验"],
      }),
      h(artMod.ClaudeArtifactStudio, {
        artifact: grouped[0],
        theme: "dark",
        writable: true,
        project: { id: "p1" },
        request: async () => ({ ok: true }),
      }),
    ),
  );

  // Verify iframe sandbox is strictly "allow-scripts" WITHOUT "allow-same-origin"
  const iframe = box.findAll((el) => el.tagName === "IFRAME")[0];
  assert.ok(iframe, "SandboxedGenerativeWidget must mount <iframe>");
  assert.equal(iframe.getAttribute("sandbox"), "allow-scripts", "Generative UI iframe sandbox must strictly equal 'allow-scripts'");
  assert.equal(
    String(iframe.getAttribute("sandbox") || "").includes("allow-same-origin"),
    false,
    "Generative UI iframe MUST NEVER grant allow-same-origin",
  );
  assert.match(String(iframe.getAttribute("srcdoc") || ""), /--background/);
  assert.match(String(iframe.getAttribute("srcdoc") || ""), /sciauto-theme-sync/);

  // Verify Carousel navigation 1/3 -> 2/3
  assert.match(box.textContent, /1\s*\/\s*3/);
  const nextSlideBtn = box.findAll((el) => el.getAttribute("data-carousel-next") === "true")[0];
  assert.ok(nextSlideBtn);
  nextSlideBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.match(box.textContent, /2\s*\/\s*3/);
  assert.match(box.textContent, /TV 正则化/);

  // Verify Claude Artifact Studio v1..v2 version scrubber & Preview/Code/Diff modes
  const studio = box.findAll((el) => el.getAttribute("data-claude-artifact-studio") === "true")[0];
  assert.ok(studio);
  assert.match(studio.textContent, /v2/);
  const v1Btn = studio.findAll((el) => el.getAttribute("data-artifact-ver-btn") === "0")[0];
  assert.ok(v1Btn, "ClaudeArtifactStudio must render v1..vN version selector buttons & slider");
  v1Btn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  const codeModeBtn = studio.findAll((el) => el.getAttribute("data-artifact-view-mode") === "code")[0];
  codeModeBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.match(studio.textContent, /value="10"/, "Scrubbing to v1 and switching to code mode must reveal v1 source");

  root.unmount();
});

test("V9 Stage 3.3: Track B mounts 336px 4-card Context Rail vs 48% Artifact Split Canvas and renders inline Mermaid/Carousel/Generative UI", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in OPEN_MAP) return { url: pathToFileURL(OPEN_MAP[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, wbMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    wbMod = await import("./open_shell/open-workbench.js?v9s3=1");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(
    h(wbMod.OpenWorkbenchApp, {
      initialSnapshot: {
        projects: [{ id: "p1", title: "纳米光子课题" }],
        activeProject: { id: "p1", title: "纳米光子课题", role: "owner", chats: [{ id: "c1", title: "超表面优化" }] },
        session: {
          id: "c1",
          project: "p1",
          title: "超表面优化",
          messages: [
            { role: "user", content: "绘制优化流程图并构建相位响应小组件", turn: "t1" },
            {
              role: "assistant",
              turn: "t2",
              tools: [{ name: "sciauto_run_python", duration: "0.9s" }],
              content: [
                "流程图如下：",
                "```mermaid",
                'flowchart LR\n  A["入射波"] --> B["超表面单元"] --> C["透射相位"]',
                "```",
                "````carousel",
                "结构 A：圆柱谐振器",
                "<!-- slide -->",
                "结构 B：椭圆柱各向异性单元",
                "````",
                '```generative-ui title="相位调谐交互器"',
                "<div><input type='range' min='0' max='360' value='180'/></div>",
                "```",
              ].join("\n"),
            },
          ],
        },
      },
      customRequest: async () => ({ ok: true }),
    }),
  );

  // Zero raw sciauto_* tool identifiers in rendered chat stream
  assert.doesNotMatch(box.textContent, /sciauto_run_python/);
  assert.equal(box.findAll((el) => el.getAttribute("data-mermaid-diagram") === "true").length, 1);
  assert.equal(box.findAll((el) => el.getAttribute("data-carousel-card") === "true").length, 1);
  assert.ok(box.findAll((el) => el.getAttribute("data-artifact-inline-card") === "true").length >= 1);

  // Open right dock on Context tab -> narrow 336px mode (data-wide-split="false") with 4 cards
  const ctxToggle = box.findAll((el) => el.getAttribute("data-context-meter-pill") === "true")[0];
  ctxToggle.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  const shellEl = box.findAll((el) => el.getAttribute("data-open-workbench") === "true")[0];
  assert.equal(shellEl.getAttribute("data-right-collapsed"), "false");
  assert.equal(shellEl.getAttribute("data-wide-split"), "false", "Context tab must stay compact narrow rail");

  // Click inline Artifact card -> expands to wide split Artifact canvas (data-wide-split="true")
  const openArtBtn = box.findAll((el) => el.getAttribute("data-open-artifact-studio") === "true")[0];
  assert.ok(openArtBtn, "Inline artifact card must expose button to open right Artifact Studio");
  openArtBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(shellEl.getAttribute("data-wide-split"), "true", "Artifact tab must expand right pane to wide split canvas");
  assert.equal(box.findAll((el) => el.getAttribute("data-claude-artifact-studio") === "true").length, 1);

  root.unmount();
});
