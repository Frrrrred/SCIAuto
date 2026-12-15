import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { createFakeDom } from "./tests/editor_dom.mjs";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

const OPEN_MAP = {
  "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
  "./sciauto-button-primitive.js": path.join(OPEN_SHELL, "button-primitive.js"),
  "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
  "./sciauto-prose-craft.js": path.join(HERE, "ui/prose-craft.js"),
};

test("V10 Stage 1.1: Monaco Ctrl+I keybinding bridge extracts context window, renders invariant/offline alerts, and applies atomic Monaco edits", async () => {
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

  assert.equal(typeof inlineMod.createMonacoInlineBridge, "function", "Must export createMonacoInlineBridge");

  let docText = "import numpy as np\ndef calc(x, w):\n    return sum(xi * wi for xi, wi in zip(x, w))\nprint('done')\n";
  const targetLine = "    return sum(xi * wi for xi, wi in zip(x, w))";
  const selStart = docText.indexOf(targetLine);
  const selEnd = selStart + targetLine.length;

  const registeredActions = [];
  const executedEdits = [];
  let undoStops = 0;

  function offsetToPos(text, off) {
    const pre = text.slice(0, off).split("\n");
    return { lineNumber: pre.length, column: pre[pre.length - 1].length + 1 };
  }
  function posToOffset(text, pos) {
    const lines = text.split("\n");
    let acc = 0;
    for (let i = 0; i < pos.lineNumber - 1; i++) acc += lines[i].length + 1;
    return acc + (pos.column - 1);
  }

  const fakeMonacoEditor = {
    addAction(act) { registeredActions.push(act); },
    onDidChangeCursorSelection() { return { dispose() {} }; },
    getModel() {
      return {
        getValue: () => docText,
        getOffsetAt: (pos) => posToOffset(docText, pos),
        getPositionAt: (off) => offsetToPos(docText, off),
      };
    },
    getSelection() {
      const s = offsetToPos(docText, selStart);
      const e = offsetToPos(docText, selEnd);
      return {
        startLineNumber: s.lineNumber,
        startColumn: s.column,
        endLineNumber: e.lineNumber,
        endColumn: e.column,
        positionLineNumber: s.lineNumber,
        getStartPosition: () => s,
        getEndPosition: () => e,
      };
    },
    executeEdits(source, edits) {
      executedEdits.push({ source, edits });
      return true;
    },
    pushUndoStop() { undoStops += 1; },
    focus() {},
  };
  const fakeMonacoApi = {
    KeyMod: { CtrlCmd: 2048 },
    KeyCode: { KeyI: 39 },
    Range: class Range {
      constructor(sl, sc, el, ec) {
        this.startLineNumber = sl;
        this.startColumn = sc;
        this.endLineNumber = el;
        this.endColumn = ec;
      }
    },
  };

  const bridge = inlineMod.createMonacoInlineBridge();
  bridge.mount(fakeMonacoEditor, fakeMonacoApi);
  assert.equal(registeredActions.length, 1, "Must register Ctrl+I Monaco action");

  const { doc } = createFakeDom();
  const React = rtMod.n();
  const h = React.createElement;
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);
  let lastRpcArgs = null;

  root.render(
    h(inlineMod.InlineSelectionEditBar, {
      projectId: "proj-1",
      filePath: "paper/calc.py",
      value: docText,
      monacoBridge: bridge,
      defaultOpen: false,
      writable: true,
      onChangeValue: (v) => { docText = v; },
      request: async (_act, payload) => {
        lastRpcArgs = payload.args;
        return {
          ok: true,
          executionMode: "authorized_model",
          requiresModel: false,
          invariantPassed: false,
          invariantWarnings: ["检测到实验数值发生漂移：94.2% -> 97.8%"],
          originalText: payload.args.selectedText,
          transformedText: "    return float(np.dot(x, w))",
          changed: true,
          explanation: "已改写为 NumPy 向量内积",
        };
      },
    }),
  );

  // Pressing Ctrl+I inside Monaco opens the pod!
  registeredActions[0].run();
  await new Promise((r) => setTimeout(r, 10));
  const bar = box.findAll((el) => el.getAttribute("data-ctrl-i-bar") === "true")[0];
  assert.ok(bar, "Pressing Ctrl+I in Monaco must open InlineSelectionEditBar");

  const input = bar.findAll((el) => el.getAttribute("data-ctrl-i-input") === "true")[0];
  input.dispatchEvent({ type: "input", target: { value: "改写为 NumPy 向量内积" } });
  await new Promise((r) => setTimeout(r, 10));
  const runBtn = bar.findAll((el) => el.getAttribute("data-ctrl-i-run") === "true")[0];
  runBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(lastRpcArgs.selectedText, targetLine);
  assert.equal(lastRpcArgs.instruction, "改写为 NumPy 向量内积");
  assert.match(lastRpcArgs.prefixContext, /import numpy as np/);
  assert.match(lastRpcArgs.suffixContext, /print\('done'\)/);

  const warnAlert = box.findAll((el) => el.getAttribute("data-ctrl-i-invariant-warning") === "true")[0];
  assert.ok(warnAlert, "Must render invariant drift warning banner at top of Diff preview");
  assert.match(warnAlert.textContent, /94\.2%/);

  const applyBtn = box.findAll((el) => el.getAttribute("data-ctrl-i-apply") === "true")[0];
  applyBtn.dispatchEvent({ type: "click" });
  box.findAll((el) => el.getAttribute("data-ctrl-i-bar") === "true")[0].dispatchEvent({ type: "keydown", key: "Enter" });
  assert.equal(executedEdits.length, 0, "Click and Enter must wait for explicit review");
  assert.doesNotMatch(docText, /np\.dot/);
  const review = box.findAll((el) => el.getAttribute("data-ctrl-i-review") === "true")[0];
  assert.ok(review, "Acknowledge changes before applying this specific preview");
  review.dispatchEvent({ type: "change", target: { checked: true } });
  await new Promise((r) => setTimeout(r, 10));
  box.findAll((el) => el.getAttribute("data-ctrl-i-apply") === "true")[0].dispatchEvent({ type: "click" });
  assert.equal(executedEdits.length, 1, "Applying preview must call Monaco executeEdits");
  assert.ok(undoStops >= 1, "Must push undo stop in Monaco");
  assert.match(docText, /np\.dot\(x, w\)/);
});

test("V10 Stage 1.2: Track B turn-submit.js reads sciauto.prose.craft and sends clean unpolluted prompt with options.responseStyle", async () => {
  const { doc, storageApi } = createFakeDom();
  const prevDoc = globalThis.document;
  const prevStorage = globalThis.localStorage;
  globalThis.document = doc;
  globalThis.localStorage = storageApi;

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in OPEN_MAP) return { url: pathToFileURL(OPEN_MAP[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  try {
    const proseMod = await import("./ui/prose-craft.js");
    const submitMod = await import("./open_shell/api/turn-submit.js");

    proseMod.writeProseCraft({ font: "serif", style: "reviewer" });
    assert.equal(proseMod.readActiveResponseStyle(), "reviewer");

    const sentCalls = [];
    await submitMod.dispatchWorkbenchPrompt({
      rawText: "请审阅表 2 消融实验显著性水平",
      overrideText: null,
      decisionPayload: null,
      curPid: "proj-1",
      curCid: "chat-1",
      activeProject: { id: "proj-1", title: "课题" },
      session: { id: "chat-1", model: "codex-oauth--gpt-5.4", options: { mode: "research", effort: "high" } },
      catalog: {
        version: "v1",
        items: [{ id: "codex-oauth--gpt-5.4", label: "GPT-5.4" }],
        capabilities: { "codex-oauth--gpt-5.4": { supportsEffort: true, defaults: { mode: "research", effort: "high" } } },
      },
      stagedFiles: [],
      stagedFolder: null,
      homeModel: "codex-oauth--gpt-5.4",
      effortLevel: "high",
      agentMode: "single",
      reviewerModel: "",
      req: async (op, payload) => {
        sentCalls.push({ op, payload });
        return { status: "done" };
      },
      store: { patch() {} },
      draftStore: { clearDraft() {} },
      setDraft() {},
      setStagedFiles() {},
      loadSession: async () => {},
      followProject: async () => {},
    });

    assert.equal(sentCalls.length, 1);
    assert.equal(sentCalls[0].op, "send-turn");
    assert.equal(sentCalls[0].payload.prompt, "请审阅表 2 消融实验显著性水平", "User bubble prompt must NOT be polluted!");
    assert.equal(sentCalls[0].payload.options.responseStyle, "reviewer", "Track B must pass options.responseStyle!");
  } finally {
    hooks.deregister();
    globalThis.document = prevDoc;
    globalThis.localStorage = prevStorage;
  }
});
