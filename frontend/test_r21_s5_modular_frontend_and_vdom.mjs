import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

// Minimal deterministic DOM implementation for exercising createRoot reconciliation in Node without external packages
class FakeNode {
  constructor(nodeType, ownerDocument) {
    this.nodeType = nodeType;
    this.ownerDocument = ownerDocument;
    this.parentNode = null;
    this.childNodes = [];
  }
  get firstChild() {
    return this.childNodes[0] || null;
  }
  get lastChild() {
    return this.childNodes[this.childNodes.length - 1] || null;
  }
  get nextSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    return idx >= 0 && idx + 1 < this.parentNode.childNodes.length ? this.parentNode.childNodes[idx + 1] : null;
  }
  _detach() {
    if (this.parentNode) {
      const idx = this.parentNode.childNodes.indexOf(this);
      if (idx >= 0) this.parentNode.childNodes.splice(idx, 1);
      this.parentNode = null;
    }
  }
  appendChild(child) {
    child._detach();
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }
  insertBefore(newNode, refNode) {
    if (!refNode) return this.appendChild(newNode);
    if (newNode === refNode) return newNode;
    if (this.ownerDocument.activeElement === newNode) {
      // Match real Chromium behavior: detaching/moving the focused element via insertBefore blurs it!
      this.ownerDocument.activeElement = null;
    }
    newNode._detach();
    const idx = this.childNodes.indexOf(refNode);
    if (idx < 0) throw new Error("Reference node is not a child of this parent");
    newNode.parentNode = this;
    this.childNodes.splice(idx, 0, newNode);
    return newNode;
  }
  replaceChild(newNode, oldNode) {
    const idx = this.childNodes.indexOf(oldNode);
    if (idx < 0) throw new Error("Old node not found");
    if (this.ownerDocument.activeElement === oldNode) {
      this.ownerDocument.activeElement = null;
    }
    newNode._detach();
    oldNode.parentNode = null;
    newNode.parentNode = this;
    this.childNodes[idx] = newNode;
    return oldNode;
  }
  removeChild(oldNode) {
    const idx = this.childNodes.indexOf(oldNode);
    if (idx < 0) throw new Error("Child not found");
    if (this.ownerDocument.activeElement === oldNode) {
      this.ownerDocument.activeElement = null;
    }
    oldNode.parentNode = null;
    this.childNodes.splice(idx, 1);
    return oldNode;
  }
}

class FakeText extends FakeNode {
  constructor(text, doc) {
    super(3, doc);
    this.nodeValue = String(text);
  }
  get textContent() {
    return this.nodeValue;
  }
}

class FakeElement extends FakeNode {
  constructor(tag, doc, ns = null) {
    super(1, doc);
    this.tagName = ns ? String(tag) : String(tag).toUpperCase();
    this.namespaceURI = ns;
    this.attributes = new Map();
    this.style = {};
    this.listeners = new Map();
    this.className = "";
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
  }
  setAttribute(k, v) {
    this.attributes.set(String(k), String(v));
  }
  getAttribute(k) {
    return this.attributes.has(String(k)) ? this.attributes.get(String(k)) : null;
  }
  hasAttribute(k) {
    return this.attributes.has(String(k));
  }
  removeAttribute(k) {
    this.attributes.delete(String(k));
  }
  addEventListener(ev, fn) {
    if (!this.listeners.has(ev)) this.listeners.set(ev, new Set());
    this.listeners.get(ev).add(fn);
  }
  removeEventListener(ev, fn) {
    this.listeners.get(ev)?.delete(fn);
  }
  dispatchEvent(evObj) {
    const fns = [...(this.listeners.get(evObj.type) || [])];
    for (const fn of fns) fn(evObj);
  }
  focus() {
    this.ownerDocument.activeElement = this;
  }
  get textContent() {
    return this.childNodes.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    this.childNodes.forEach((c) => {
      c.parentNode = null;
    });
    this.childNodes = v ? [new FakeText(v, this.ownerDocument)] : [];
  }
  querySelector(pred) {
    if (pred(this)) return this;
    for (const c of this.childNodes) {
      if (c.nodeType === 1) {
        const hit = c.querySelector(pred);
        if (hit) return hit;
      }
    }
    return null;
  }
  querySelectorAll(pred, out = []) {
    if (pred(this)) out.push(this);
    for (const c of this.childNodes) {
      if (c.nodeType === 1) c.querySelectorAll(pred, out);
    }
    return out;
  }
}

function createFakeDocument() {
  const doc = {
    activeElement: null,
    createElement(tag) {
      return new FakeElement(tag, doc, null);
    },
    createElementNS(ns, tag) {
      return new FakeElement(tag, doc, ns);
    },
    createTextNode(text) {
      return new FakeText(text, doc);
    },
  };
  return doc;
}

const flushMicrotasks = () => new Promise((resolve) => setTimeout(resolve, 0));

function hexLuminance(hex) {
  const clean = hex.replace("#", "");
  const full = clean.length === 3 ? clean.split("").map((c) => c + c).join("") : clean;
  const nums = [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16) / 255);
  const lin = nums.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
}

function contrastRatio(hexA, hexB) {
  const l1 = hexLuminance(hexA);
  const l2 = hexLuminance(hexB);
  const hi = Math.max(l1, l2);
  const lo = Math.min(l1, l2);
  return (hi + 0.05) / (lo + 0.05);
}

test("R21.S5.01: jsx-runtime preserves <textarea> DOM identity/focus and sibling component state across conditional falsy slots, supports keyed reordering, serializes boolean aria-*, and isolates faults via ErrorBoundary", async () => {
  const rtMod = await import("./open_shell/jsx-runtime.js");
  const React = rtMod.n();
  const h = React.createElement;

  assert.equal(typeof rtMod.ErrorBoundary, "function", "jsx-runtime must export ErrorBoundary class component");

  // 1. Boolean aria-* serialization in both renderToHtml and createRoot
  const ariaHtml = rtMod.renderToHtml(
    h("button", {
      "aria-expanded": false,
      "aria-selected": false,
      "aria-checked": true,
      disabled: false,
    }, "Tab"),
  );
  assert.match(ariaHtml, /aria-expanded="false"/);
  assert.match(ariaHtml, /aria-selected="false"/);
  assert.match(ariaHtml, /aria-checked="true"/);
  assert.doesNotMatch(ariaHtml, /disabled/);

  // 2. Conditional popover before <textarea> + conditional trigger before stateful Drawer
  const doc = createFakeDocument();
  const container = doc.createElement("div");
  const root = rtMod.createRoot(container);

  let setDraftExternal;
  let setDrawerOpenExternal;
  let setDrawerNoteExternal;
  let drawerUnmounts = 0;

  function StatefulDrawer({ open }) {
    const [note, setNote] = React.useState("initial-note");
    setDrawerNoteExternal = setNote;
    React.useEffect(() => () => {
      drawerUnmounts += 1;
    }, []);
    if (!open) return null;
    return h("aside", { "data-drawer": "true" }, note);
  }

  function ComposerHarness() {
    const [draft, setDraft] = React.useState("");
    const [drawerOpen, setDrawerOpen] = React.useState(false);
    setDraftExternal = setDraft;
    setDrawerOpenExternal = setDrawerOpen;
    const showSlash = draft.startsWith("/") && !draft.includes(" ");
    const showMentions = draft.includes("@");
    return h(
      "div",
      null,
      h(
        "div",
        { "data-composer": "true" },
        showMentions && h("div", { "data-mentions": "true" }, "@skill:mve"),
        showSlash && h("div", { "data-slash": "true" }, "/plan"),
        h("textarea", {
          "aria-label": "composer",
          "aria-expanded": showSlash,
          value: draft,
          onChange: (e) => setDraft(e.target.value),
        }),
      ),
      !drawerOpen && h("button", { "data-open-drawer": "true" }, "Open"),
      h(StatefulDrawer, { open: drawerOpen }),
    );
  }

  root.render(h(ComposerHarness));
  await flushMicrotasks();

  const textareaBefore = container.querySelector((el) => el.tagName === "TEXTAREA");
  assert.ok(textareaBefore);
  assert.equal(textareaBefore.getAttribute("aria-expanded"), "false");
  textareaBefore.focus();
  assert.equal(doc.activeElement, textareaBefore);

  // User types "/" -> showSlash becomes true before <textarea>
  setDraftExternal("/pl");
  await flushMicrotasks();

  const textareaAfterSlash = container.querySelector((el) => el.tagName === "TEXTAREA");
  assert.equal(textareaAfterSlash, textareaBefore, "<textarea> DOM node MUST NOT be replaced when slash menu mounts before it");
  assert.equal(doc.activeElement, textareaBefore, "<textarea> focus MUST remain intact when conditional sibling mounts");
  assert.equal(textareaAfterSlash.getAttribute("aria-expanded"), "true");

  // User types "/pl @s" -> showMentions ALSO mounts before showSlash
  setDraftExternal("/pl @s");
  await flushMicrotasks();
  assert.equal(container.querySelector((el) => el.tagName === "TEXTAREA"), textareaBefore);
  assert.equal(doc.activeElement, textareaBefore);

  // Drawer state survives !drawerOpen button disappearing before it
  setDrawerOpenExternal(true);
  await flushMicrotasks();
  setDrawerNoteExternal("persisted-btw-history");
  await flushMicrotasks();
  setDrawerOpenExternal(false);
  await flushMicrotasks();
  setDrawerOpenExternal(true);
  await flushMicrotasks();
  assert.equal(drawerUnmounts, 0, "StatefulDrawer must NOT unmount when preceding !open button toggles");
  const drawerEl = container.querySelector((el) => el.getAttribute("data-drawer") === "true");
  assert.equal(drawerEl?.textContent, "persisted-btw-history");

  // 3. Keyed child reconciliation reuses exact DOM nodes on reorder
  const listContainer = doc.createElement("ul");
  const listRoot = rtMod.createRoot(listContainer);
  listRoot.render(
    h(
      React.Fragment,
      null,
      ["a", "b", "c"].map((id) => h("li", { key: id, "data-id": id }, id.toUpperCase())),
    ),
  );
  const [liA, liB, liC] = listContainer.childNodes;
  listRoot.render(
    h(
      React.Fragment,
      null,
      ["c", "a", "b"].map((id) => h("li", { key: id, "data-id": id }, id.toUpperCase())),
    ),
  );
  assert.deepEqual(
    listContainer.childNodes.map((n) => n.getAttribute("data-id")),
    ["c", "a", "b"],
  );
  assert.equal(listContainer.childNodes[0], liC, "Keyed node 'c' must be moved, not recreated");
  assert.equal(listContainer.childNodes[1], liA, "Keyed node 'a' must keep exact DOM identity");
  assert.equal(listContainer.childNodes[2], liB, "Keyed node 'b' must keep exact DOM identity");

  // 4. ErrorBoundary catches child render error without crashing sibling UI
  let shouldCrash = true;
  function BrokenWidget() {
    if (shouldCrash) throw new Error("SVG NaN coordinate");
    return h("span", { "data-recovered": "true" }, "Recovered OK");
  }
  const errContainer = doc.createElement("div");
  const errRoot = rtMod.createRoot(errContainer);
  errRoot.render(
    h(
      "div",
      null,
      h("header", { "data-safe-sibling": "true" }, "Healthy Header"),
      h(rtMod.ErrorBoundary, { fallbackTitle: "局部组件异常" }, h(BrokenWidget)),
    ),
  );
  assert.match(errContainer.textContent, /Healthy Header/);
  assert.match(errContainer.textContent, /局部组件异常/);
  const retryBtn = errContainer.querySelector((el) => el.getAttribute("data-error-boundary-retry") === "true");
  assert.ok(retryBtn, "ErrorBoundary must render a retry button");
  shouldCrash = false;
  retryBtn.dispatchEvent({ type: "click" });
  await flushMicrotasks();
  assert.match(errContainer.textContent, /Recovered OK/);
});

test("R21.S5.02: Modular ESM architecture decomposes open_shell into api, store, router, components, gates, workspaces, and styles with AbortController/epoch guards and 120ms SSE coalescing", async () => {
  const requiredModules = [
    "api/rpc-client.js",
    "api/sse-sync.js",
    "store/workbench-store.js",
    "store/draft-store.js",
    "router/spa-router.js",
    "components/error-boundary.js",
    "components/tabs.js",
    "components/modal-dialog.js",
    "components/split-resizer.js",
    "components/streaming-markdown.js",
    "gates/critical-node-strip.js",
    "gates/plan-and-decision-gate.js",
    "gates/blind-vault-gate.js",
    "gates/circuit-breaker-gate.js",
    "workspaces/conversation-workspace.js",
    "workspaces/lab-workspace.js",
    "workspaces/manuscript-workspace.js",
    "workspaces/settings-workspace.js",
    "styles/tokens.css",
    "styles/open-shell.css",
  ];
  for (const rel of requiredModules) {
    assert.ok(fs.existsSync(path.join(OPEN_SHELL, rel)), `Missing required clean-architecture module: open_shell/${rel}`);
  }

  const entryLoc = fs.readFileSync(path.join(OPEN_SHELL, "open-workbench.js"), "utf8").split(/\r?\n/).length;
  assert.ok(entryLoc <= 520, `open-workbench.js must be decomposed from 2,841 LOC monolith (got ${entryLoc} lines)`);

  // Verify Scoped RPC Client aborts stale scope requests & rejects stale epoch commits
  const rpcMod = await import("./open_shell/api/rpc-client.js");
  const abortedSignals = [];
  const client = rpcMod.createScopedRpcClient(async (action, payload, signal) => {
    signal?.addEventListener("abort", () => abortedSignals.push(payload.scopeTag));
    await new Promise((r) => setTimeout(r, payload.delayMs || 5));
    return { action, scopeTag: payload.scopeTag };
  });

  const p1 = client.scopedRequest("project-load", "conversation", { scopeTag: "chat-old", delayMs: 40 });
  const p2 = client.scopedRequest("project-load", "conversation", { scopeTag: "chat-new", delayMs: 5 });
  const [r1, r2] = await Promise.all([p1, p2]);
  assert.equal(abortedSignals.includes("chat-old"), true, "Switching scope must abort superseded in-flight request");
  assert.equal(r1.stale, true, "Superseded scope request must be marked stale so caller skips state mutation");
  assert.equal(r2.stale, false);
  assert.equal(r2.data.scopeTag, "chat-new");

  // Verify 120ms Coalesced SSE Sync collapses burst events into 1 refresh
  const sseMod = await import("./open_shell/api/sse-sync.js");
  const batches = [];
  const coalescer = sseMod.createCoalescedSseSync((merged) => batches.push(merged), { windowMs: 35 });
  coalescer.push({ topic: "turn-progress", payload: { step: 1 } });
  coalescer.push({ topic: "turn-progress", payload: { step: 2 } });
  coalescer.push({ topic: "rail-update", payload: { memory: true } });
  coalescer.push({ topic: "turn-progress", payload: { step: 3 } });
  await new Promise((r) => setTimeout(r, 70));
  assert.equal(batches.length, 1, "4 rapid SSE ticks within window must coalesce into 1 refresh batch");
  assert.equal(batches[0].events.length, 4);
  coalescer.dispose();

  // Verify DraftStore isolates unsent drafts per (projectId, chatId)
  const draftMod = await import("./open_shell/store/draft-store.js");
  const drafts = draftMod.createDraftStore();
  drafts.setDraft("p1", "c1", "/plan MVE for p1/c1");
  drafts.setDraft("p1", "c2", "Analyze spectra in c2");
  assert.equal(drafts.getDraft("p1", "c1"), "/plan MVE for p1/c1");
  assert.equal(drafts.getDraft("p1", "c2"), "Analyze spectra in c2");
  assert.equal(drafts.getDraft("p2", "c1"), "");
});

test("R21.S5.03: AskQuestion multi-select + q.id keying, DAG writeScope edit preservation + JSON validation + keyboard SVG nodes, Live Step Focus, and WCAG AA token contrast >= 4.5:1", async () => {
  const openMap = {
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
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) {
        return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      }
      return next(specifier, context);
    },
  });

  let rtMod, gatesMod, dagMod, openMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    gatesMod = await import("./open_shell/gates/plan-and-decision-gate.js");
    dagMod = await import("./ui/dag-workflow.js?r21=1");
    openMod = await import("./open_shell/open-workbench.js?r21=1");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDocument();

  // 1. AskQuestionCard: keys by q.id, supports isMultiSelect array + custom note without clobbering
  const submittedDecisions = [];
  const askContainer = doc.createElement("div");
  const askRoot = rtMod.createRoot(askContainer);
  askRoot.render(
    h(gatesMod.AskQuestionDecisionCard, {
      turnDecision: {
        sourceJob:"dec_r21", kind:"answer", callId:"call_r21", revision:2, digest:"d2",
        questions: [
          {
            id: "metrics_q",
            question: "选择需汇报的误差指标",
            isMultiSelect: true,
            options: ["RMSE", "MAE", "R2"],
          },
        ],
      },
      sending: false,
      onSubmitDecision: (prompt, payload) => submittedDecisions.push({ prompt, payload }),
    }),
  );
  const optBtns = askContainer.querySelectorAll((el) => el.getAttribute("data-question-option") != null);
  assert.equal(optBtns.length, 3);
  optBtns[0].dispatchEvent({ type: "click" });
  await flushMicrotasks();
  optBtns[2].dispatchEvent({ type: "click" });
  await flushMicrotasks();

  const customInput = askContainer.querySelector((el) => el.getAttribute("data-question-custom") === "metrics_q");
  assert.ok(customInput, "AskQuestionCard must render separate custom supplement input");
  customInput.dispatchEvent({ type: "input", target: { value: "并附 95% CI" } });
  await flushMicrotasks();

  const confirmBtn = askContainer.querySelector((el) => el.getAttribute("data-question-submit") === "true");
  confirmBtn.dispatchEvent({ type: "click" });
  assert.equal(submittedDecisions.length, 1);
  assert.equal(submittedDecisions[0].payload.sourceJob, "dec_r21");
  assert.deepEqual(submittedDecisions[0].payload.answers.metrics_q, ["RMSE", "R2"]);
  assert.match(submittedDecisions[0].prompt, /并附 95% CI/);

  // 2. DagTopologyGraph: keyboard accessible SVG nodes + invalid override JSON error + per-node steering notes
  const dagActions = [];
  const dagContainer = doc.createElement("div");
  const dagRoot = rtMod.createRoot(dagContainer);
  dagRoot.render(
    h(dagMod.DagTopologyGraph, {
      topology: {
        maxConcurrency: 2,
        nodes: [
          { id: "g1", title: "断点一", status: "awaiting_human_gate", requiresHumanApproval: true, args: { seed: 1 }, writeScope: ["out/a.json"] },
          { id: "g2", title: "断点二", status: "awaiting_human_gate", requiresHumanApproval: true, args: { seed: 2 }, writeScope: ["out/b.json"] },
        ],
        edges: [],
      },
      writable: true,
      onNodeAction: (id, op, extra) => dagActions.push({ id, op, extra }),
    }),
  );
  const svgNodes = dagContainer.querySelectorAll((el) => el.getAttribute("data-dag-node") != null);
  assert.equal(svgNodes[0].getAttribute("tabIndex") || svgNodes[0].getAttribute("tabindex"), "0", "SVG DAG nodes must be keyboard focusable");
  assert.equal(svgNodes[0].getAttribute("role"), "button");

  // Type steering note on g1, then keyboard-select g2 -> g2's steering note must be empty, not g1's!
  const noteInputG1 = dagContainer.querySelector((el) => el.getAttribute("aria-label")?.includes("断点放行批注 g1"));
  noteInputG1.dispatchEvent({ type: "input", target: { value: "g1 专属意见" } });
  await flushMicrotasks();
  svgNodes[1].dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} });
  await flushMicrotasks();
  const noteInputG2 = dagContainer.querySelector((el) => el.getAttribute("aria-label")?.includes("断点放行批注 g2"));
  assert.ok(noteInputG2, "Enter key on SVG node g2 must select g2");
  assert.equal(noteInputG2.value, "", "Steering note must be isolated per nodeId");

  // Invalid JSON in override textarea must surface alert and block broken submission
  const toggleOverrideBtn = dagContainer.querySelector((el) => el.tagName === "BUTTON" && el.textContent.includes("微调节点参数"));
  toggleOverrideBtn.dispatchEvent({ type: "click" });
  await flushMicrotasks();
  const overrideArea = dagContainer.querySelector((el) => el.getAttribute("aria-label")?.includes("覆盖节点参数 g2"));
  overrideArea.dispatchEvent({ type: "input", target: { value: "{broken json" } });
  await flushMicrotasks();
  const approveG2 = dagContainer.querySelector((el) => el.getAttribute("data-dag-approve-gate") === "g2");
  approveG2.dispatchEvent({ type: "click" });
  await flushMicrotasks();
  assert.equal(dagActions.length, 0, "Invalid override JSON must block approve_gate instead of silently sending null");
  assert.match(dagContainer.textContent, /JSON/);

  // InlineWorkflowsPanel: editing an inspected node preserves its writeScope!
  const wfPanelContainer = doc.createElement("div");
  const wfPanelRoot = rtMod.createRoot(wfPanelContainer);
  wfPanelRoot.render(
    h(dagMod.InlineWorkflowsPanel, {
      project: { id: "p1" },
      session: { id: "c1" },
      writable: true,
      request: async (_act, payload) => {
        const a = payload?.args?.action;
        if (a === "workflows-list") {
          return { workflows: [{ id: "wf_1", objective: "测试", status: "running", doneCount: 0, totalCount: 2 }] };
        }
        if (a === "workflow-topology") {
          return {
            nodes: [
              { id: "n1", title: "步骤一", status: "ready", writeScope: ["results/table1.csv", "figs/fig1.svg"], args: { alpha: 0.05 } },
            ],
            edges: [],
          };
        }
        if (a === "workflow-node" && payload?.args?.nodeOp === "inspect") {
          return {
            node: {
              id: "n1",
              title: "步骤一",
              tool: "sciauto_run_python",
              after: [],
              args: { alpha: 0.05 },
              writeScope: ["results/table1.csv", "figs/fig1.svg"],
              requiresHumanApproval: false,
            },
          };
        }
        return {};
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 25));
  const inspectBtn = wfPanelContainer.querySelector((el) => el.getAttribute("aria-label") === "检视节点 n1");
  assert.ok(inspectBtn);
  inspectBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 25));
  const editNodeBtn = wfPanelContainer.querySelector((el) => el.tagName === "BUTTON" && el.textContent === "编辑此节点");
  assert.ok(editNodeBtn);
  editNodeBtn.dispatchEvent({ type: "click" });
  await flushMicrotasks();
  const scopeInput = wfPanelContainer.querySelector((el) => el.getAttribute("aria-label") === "写入范围路径");
  assert.equal(scopeInput.value, "results/table1.csv, figs/fig1.svg", "Editing node MUST preserve existing writeScope");

  // 3. Snapshot rendering of live session.preview + AttentionQueue + HypothesisTree
  const snapHtml = openMod.renderOpenWorkbenchSnapshot({
    projects: [{ id: "p1", title: "超导输运实验" }],
    activeProject: { id: "p1", title: "超导输运实验", role: "owner", chats: [{ id: "c1", title: "临界电流拟合", active: true }] },
    session: {
      id: "c1",
      title: "临界电流拟合",
      active: true,
      stopId: "job_99",
      messages: [{ role: "user", content: "拟合 I-V 曲线并给出置信区间" }],
      preview: {
        step: 2,
        maxSteps: 6,
        activeTool: "sciauto_run_python",
        focus: "正在执行非线性最小二乘拟合与残差检验",
        content: "初步拟合临界电流 Ic = 42.8 mA…",
        circuitBreaker: { tripped: true, reason: "连续 3 次收敛失败，建议检查初值范围" },
      },
    },
    attentionQueue: {
      totalCount: 2,
      items: [{ kind: "dag_gate", title: "MVE 断点待确认", surface: "/lab" }],
    },
  });
  assert.match(snapHtml, /data-live-step-focus="true"/, "Active session must render live step preview");
  assert.match(snapHtml, /正在执行非线性最小二乘拟合与残差检验/);
  assert.match(snapHtml, /待把关事项 2/);
  for (const [attentionQueue, count] of [[{ count: 3, totalCount: 9 }, 3], [{ count: 0, totalCount: 9 }, 0], [{ items: [] }, 0]]) {
    const html = openMod.renderOpenWorkbenchSnapshot({ attentionQueue });
    if (count) assert.match(html, new RegExp("待把关事项 " + count));
    else assert.doesNotMatch(html, /data-attention-queue-pill/);
  }
  assert.match(snapHtml, /data-circuit-breaker-card="true"/, "Tripped preview.circuitBreaker must surface stop-loss card");

  // 4. Mathematical WCAG 2.1 AA Contrast Verification (>= 4.5:1) on both Light (:root) and Dark (.dark) tokens
  const tokenCss = fs.readFileSync(path.join(OPEN_SHELL, "styles/tokens.css"), "utf8");
  const rootMatch = tokenCss.match(/:root\s*\{([\s\S]*?)\}/);
  const darkMatch = tokenCss.match(/\.dark\s*\{([\s\S]*?)\}/);
  assert.ok(rootMatch && darkMatch, "tokens.css must define both :root and .dark token blocks");

  function parseVars(block) {
    const map = {};
    for (const m of block.matchAll(/--([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,6})\s*;/g)) {
      map[m[1]] = m[2];
    }
    return map;
  }

  const light = parseVars(rootMatch[1]);
  const dark = parseVars(darkMatch[1]);
  for (const [modeName, vars] of [["light", light], ["dark", dark]]) {
    assert.ok(contrastRatio(vars.foreground, vars.background) >= 7.0, `${modeName}: foreground vs background < 7:1`);
    assert.ok(contrastRatio(vars["muted-foreground"], vars.background) >= 4.5, `${modeName}: muted-foreground vs background < 4.5:1`);
    assert.ok(contrastRatio(vars["muted-foreground"], vars.muted) >= 4.5, `${modeName}: muted-foreground vs muted < 4.5:1`);
    assert.ok(contrastRatio(vars["primary-foreground"], vars.primary) >= 4.5, `${modeName}: primary-foreground vs primary < 4.5:1`);
    assert.ok(contrastRatio(vars["accent-emerald"], vars.background) >= 4.5, `${modeName}: accent-emerald vs background < 4.5:1`);
    assert.ok(contrastRatio(vars["accent-emerald"], vars.card) >= 4.5, `${modeName}: accent-emerald vs card < 4.5:1`);
    assert.ok(contrastRatio(vars["accent-amber"], vars.background) >= 4.5, `${modeName}: accent-amber vs background < 4.5:1`);
    assert.ok(contrastRatio(vars["accent-amber"], vars.card) >= 4.5, `${modeName}: accent-amber vs card < 4.5:1`);
    assert.ok(contrastRatio(vars.destructive, vars.background) >= 4.5, `${modeName}: destructive vs background < 4.5:1`);
  }
});

test("updated listeners replace callbacks without retaining removed actions or SVG attributes", async () => {
  const {createRoot, n} = await import("./open_shell/jsx-runtime.js");
  const h = n().createElement, box = createFakeDocument().createElement("div");
  const root = createRoot(box), calls = [];
  const draw = (fn, props) => root.render(h("svg", {onClick: fn, ...props}));
  draw(() => calls.push(1), {strokeWidth: 4, "aria-hidden": false});
  const svg = box.firstChild, listener = [...svg.listeners.get("click")][0];
  draw(() => calls.push(2), {});
  svg.dispatchEvent({type: "click"});
  const next = [...svg.listeners.get("click")][0];
  draw(undefined, {});
  svg.dispatchEvent({type: "click"});
  assert.deepEqual(calls, [2]);
  assert.equal(svg.hasAttribute("stroke-width"), false);
  assert.equal(next, listener);
  root.unmount();
});

test("unmount releases refs and stale setters, including portal descendants", async () => {
  const {createRoot, createPortal, n} = await import("./open_shell/jsx-runtime.js");
  const React = n(), h = React.createElement, doc = createFakeDocument();
  const host = doc.createElement("aside"), root = createRoot(doc.createElement("main"));
  const ref = {current: null}, calls = [];
  let setOld, renders = 0;
  function Old() {
    setOld = React.useState(0)[1];
    return h("section", null, createPortal(h("button", {ref, onClick: () => calls.push("old")}), host));
  }
  function Next() { renders++; return h("input", {ref: value => calls.push(value ? "live" : "cleared")}); }
  root.render(h(Old));
  const detached = ref.current;
  assert.ok(detached);
  root.render(h(Next));
  detached.dispatchEvent({type:"click"});
  assert.equal(ref.current, null);
  setOld(42);
  await Promise.resolve();
  assert.equal(renders, 1);
  root.render(null);
  assert.deepEqual(calls, ["live", "cleared"]);
  root.unmount();
});

test("component identity and reducer updates survive switching between same-named views", async () => {
  const {createRoot, n} = await import("./open_shell/jsx-runtime.js");
  const React = n(), h = React.createElement, box = createFakeDocument().createElement("div");
  const root = createRoot(box);
  let change;
  const view = initial => function Panel({step}) {
    const [value, dispatch] = React.useReducer((prev, n) => prev + step*n, initial);
    change = dispatch;
    return h("p", null, String(value));
  };
  const A = view(0), B = view(10);
  root.render(h(A, {step:1}));
  const first = change;
  root.render(h(A, {step:3}));
  first(2);
  await Promise.resolve();
  assert.equal(box.textContent, "6");
  assert.equal(change, first);
  root.render(h(B, {step:3}));
  assert.equal(box.textContent, "10");
  root.unmount();
});

test("unmount cancels queued effects without disturbing surviving instances", async () => {
  const {createRoot, n} = await import("./open_shell/jsx-runtime.js");
  const React = n(), h = React.createElement;
  const root = createRoot(createFakeDocument().createElement("div"));
  const events = [];
  function Probe({name, version}) {
    React.useEffect(() => {
      events.push("start " + name + version);
      return () => events.push("stop " + name + version);
    }, [version]);
    return h("span", null, name);
  }
  const scene = (...items) => h("section", null, ...items.map(([name,version]) => h(Probe,{key:name,name,version})));
  root.render(scene(["a",1], ["b",1]));
  root.render(scene(["b",1]));
  await Promise.resolve();
  assert.deepEqual(events, ["start b1"]);
  root.render(scene(["b",2]));
  root.unmount();
  root.render(scene(["a",2]));
  await Promise.resolve();
  root.unmount();
  assert.deepEqual(events, ["start b1","stop b1","start a2","stop a2"]);
});
