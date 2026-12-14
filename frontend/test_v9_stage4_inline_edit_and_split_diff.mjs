import assert from "node:assert/strict";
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
      this.selectionStart = 0;
      this.selectionEnd = 0;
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
    setSelectionRange(s, e) { this.selectionStart = s; this.selectionEnd = e; }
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

test("V9 Stage 4.1: inline-selection-edit.js performs Ctrl+I localized selection transform with red/green preview and zero non-selected byte drift", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in OPEN_MAP) return { url: pathToFileURL(OPEN_MAP[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, inlineMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    inlineMod = await import("./ui/inline-selection-edit.js");
  } finally {
    hooks.deregister();
  }

  const prefix = "% Header line 1 untouched\n\\section{Introduction}\n";
  const target = "Furthermore, it is important to note that our solver delves into dispersion.";
  const suffix = "\n% Footer equation $E = mc^2$ untouched\n";
  const originalDoc = prefix + target + suffix;

  const start = prefix.length;
  const end = prefix.length + target.length;

  let currentText = originalDoc;
  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(
    h(inlineMod.InlineSelectionEditBar, {
      projectId: "p1",
      filePath: "main.tex",
      value: currentText,
      initialRange: { start, end },
      defaultOpen: true,
      writable: true,
      onChangeValue: (nextVal) => {
        currentText = nextVal;
      },
      request: async (act, payload) => {
        assert.equal(act, "inline-edit");
        assert.equal(payload.args.selectedText, target);
        return {
          ok: true,
          changed: true,
          originalText: target,
          transformedText: "Our solver examines dispersion.",
          explanation: "已精简冗余套话并锁定学术术语",
        };
      },
    }),
  );

  const bar = box.findAll((el) => el.getAttribute("data-ctrl-i-bar") === "true")[0];
  assert.ok(bar, "Must mount Ctrl+I floating selection bar");

  // Trigger naturalize preset
  const presetBtn = bar.findAll((el) => el.getAttribute("data-ctrl-i-preset") === "naturalize")[0];
  assert.ok(presetBtn, "Must render naturalize preset pill");
  presetBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 10));

  // Verify inline red/green diff preview rendered before applying
  const preview = box.findAll((el) => el.getAttribute("data-ctrl-i-diff-preview") === "true")[0];
  assert.ok(preview, "Must show inline red/green diff preview before mutating document");
  assert.equal(currentText, originalDoc, "Document must remain unchanged until Enter / Apply is confirmed");

  // Confirm Apply -> ONLY target slice replaced, prefix and suffix 100% byte-identical!
  const applyBtn = box.findAll((el) => el.getAttribute("data-ctrl-i-apply") === "true")[0];
  assert.ok(applyBtn);
  applyBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));

  assert.equal(currentText, prefix + "Our solver examines dispersion." + suffix);
  assert.equal(currentText.startsWith(prefix), true, "Prefix outside selection must have zero byte drift");
  assert.equal(currentText.endsWith(suffix), true, "Suffix outside selection must have zero byte drift");
  root.unmount();
});

test("V9 Stage 4.2: split-diff-reviewer.js toggles Split <-> Unified with intraline word diff, per-hunk toggle, and line-gutter '+' comment basket", async () => {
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

  const savedComments = [];
  let bundledPrompt = "";
  const sampleHunks = [
    {
      id: "hunk-01",
      index: 0,
      header: "@@ -10,2 +10,2 @@",
      added: 1,
      removed: 1,
      old_start: 10,
      new_start: 10,
      lines: [
        { type: "del", oldLine: 10, newLine: null, text: "threshold = 0.05" },
        { type: "add", oldLine: null, newLine: 10, text: "threshold = 0.01" },
        { type: "ctx", oldLine: 11, newLine: 11, text: "bonferroni = True" },
      ],
    },
  ];

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(
    h(
      "div",
      null,
      h(diffMod.PierreSplitDiffReviewer, {
        project: "p1",
        chat: "c1",
        filePath: "analysis/stats.py",
        hunks: sampleHunks,
        selectedIds: ["hunk-01"],
        writable: true,
        onInsertPrompt: (p) => {
          bundledPrompt = p;
        },
        request: async (_act, payload) => {
          if (payload?.op === "r12-comment-manage" && payload.args?.action === "add") {
            const c = {
              id: `cmt_${savedComments.length + 1}`,
              targetPath: payload.args.targetPath,
              anchor: payload.args.anchor,
              body: payload.args.body,
              status: "open",
            };
            savedComments.push(c);
            return { ok: true, comment: c };
          }
          if (payload?.op === "r12-comment-manage" && payload.args?.action === "list") {
            return { ok: true, items: savedComments };
          }
          if (payload?.op === "r12-comment-manage" && payload.args?.action === "bundle") {
            return {
              ok: true,
              count: savedComments.length,
              prompt: `请按如下行级批注修订 ${savedComments[0]?.targetPath}:L${savedComments[0]?.anchor?.line} — ${savedComments[0]?.body}`,
            };
          }
          return { ok: true };
        },
      }),
    ),
  );

  await new Promise((r) => setTimeout(r, 10));

  // Default is Split view with intraline word highlight
  const reviewer = box.findAll((el) => el.getAttribute("data-pierre-split-diff") === "true")[0];
  assert.ok(reviewer);
  assert.equal(reviewer.getAttribute("data-diff-layout"), "split");
  assert.ok(reviewer.findAll((el) => el.getAttribute("data-word-changed") === "true").length >= 2, "Must highlight intraline changed words");

  // Toggle to Unified view and back to Split view
  const unifiedBtn = reviewer.findAll((el) => el.getAttribute("data-diff-view-toggle") === "unified")[0];
  unifiedBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(reviewer.getAttribute("data-diff-layout"), "unified");

  const splitBtn = reviewer.findAll((el) => el.getAttribute("data-diff-view-toggle") === "split")[0];
  splitBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(reviewer.getAttribute("data-diff-layout"), "split");

  // Click line-gutter '+' on line 10 -> enter comment -> submit to Review Comment Basket -> 1-click bundle rework
  const linePlusBtn = reviewer.findAll((el) => el.getAttribute("data-line-comment-plus") === "10")[0];
  assert.ok(linePlusBtn, "Split diff gutter must expose '+' line-comment button");
  linePlusBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));

  const cmtInput = reviewer.findAll((el) => el.getAttribute("data-line-comment-input") === "true")[0];
  assert.ok(cmtInput, "Clicking '+' must open inline line-anchored comment input");
  cmtInput.value = "请补充多重比较校正后的 p 值说明";
  cmtInput.dispatchEvent({ type: "input", target: cmtInput });
  await new Promise((r) => setTimeout(r, 0));

  const saveCmtBtn = reviewer.findAll((el) => el.getAttribute("data-line-comment-submit") === "true")[0];
  saveCmtBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 15));

  assert.equal(savedComments.length, 1);
  assert.equal(savedComments[0].targetPath, "analysis/stats.py");
  assert.equal(savedComments[0].anchor.line, 10);

  const bundleBtn = box.findAll((el) => el.getAttribute("data-bundle-review-comments") === "true")[0];
  assert.ok(bundleBtn, "Floating review comment basket must expose 1-click bundle rework button");
  bundleBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 15));
  assert.match(bundledPrompt, /analysis\/stats\.py:L10/);

  root.unmount();
});

test("V9 Stage 4.3: Track B mounts OpenSessionChangesSummaryBar, inline PierreSplitDiffReviewer, and SplitLatexPaperStudio Ctrl+I trigger", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in OPEN_MAP) return { url: pathToFileURL(OPEN_MAP[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, wbMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    wbMod = await import("./open_shell/open-workbench.js?v9s4=1");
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
        projects: [{ id: "p1", title: "量子光学课题" }],
        activeProject: { id: "p1", title: "量子光学课题", role: "owner", chats: [{ id: "c1", title: "谐振腔参数修订" }] },
        session: {
          id: "c1",
          project: "p1",
          title: "谐振腔参数修订",
          fileChanges: [
            {
              id: "chg_1",
              path: "manuscript/main.tex",
              added: 1,
              removed: 1,
              hunks: [
                {
                  id: "hk_1",
                  header: "@@ -4,1 +4,1 @@",
                  added: 1,
                  removed: 1,
                  lines: [
                    { type: "del", oldLine: 4, newLine: null, text: "Q = 1.2e5" },
                    { type: "add", oldLine: null, newLine: 4, text: "Q = 2.4e5" },
                  ],
                },
              ],
            },
          ],
          messages: [
            { role: "user", content: "更新腔体品质因数", turn: "t1" },
            {
              role: "assistant",
              turn: "t2",
              content: "已更新手稿数值。",
              deliverables: [{ kind: "latex", path: "manuscript/main.tex", title: "main.tex", content: "\\section{Method}\nQ = 2.4e5\n" }],
              tools: [
                {
                  name: "sciauto_edit_file",
                  path: "manuscript/main.tex",
                  diffAdd: 1,
                  diffDel: 1,
                  diff: "@@ -4,1 +4,1 @@\n-Q = 1.2e5\n+Q = 2.4e5",
                },
              ],
            },
          ],
        },
      },
      customRequest: async () => ({ ok: true, rev: 1, source: "\\section{Method}\nQ = 2.4e5\n" }),
    }),
  );

  // Inline tool diff uses PierreSplitDiffReviewer & bottom SessionChangesSummary bar renders CAS rewind shortcut
  assert.ok(box.findAll((el) => el.getAttribute("data-pierre-split-diff") === "true").length >= 1);
  assert.equal(box.findAll((el) => el.getAttribute("data-session-changes-summary") === "true").length, 1);
  assert.equal(box.findAll((el) => el.getAttribute("data-quick-cas-rewind") === "true").length, 1);

  // Open deliverable into SplitLatexPaperStudio -> verify Ctrl+I trigger pill mounted
  const openDeliv = box.findAll((el) => el.getAttribute("data-open-deliverable") === "latex")[0];
  openDeliv.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 15));
  assert.ok(box.findAll((el) => el.getAttribute("data-ctrl-i-trigger") === "true").length >= 1);

  root.unmount();
});

