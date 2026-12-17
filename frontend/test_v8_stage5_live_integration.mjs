import assert from "node:assert/strict";
import path from "node:path";
import { createHash } from "node:crypto";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

function createFakeDom() {
  const doc = {
    activeElement: null,
    visibilityState: "visible",
    documentElement: { classList: { toggle() {} } },
    addEventListener() {},
    removeEventListener() {},
    createElement: (t) => new El(t, doc),
    createElementNS: (_ns, t) => new El(t, doc),
    createTextNode: (v) => new Txt(v, doc),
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
    getBoundingClientRect() { return { left: 0, top: 0, width: 400, height: 300 }; }
    setPointerCapture() {}
    releasePointerCapture() {}
    addEventListener(t, fn) {
      if (!this.listeners.has(t)) this.listeners.set(t, new Set());
      this.listeners.get(t).add(fn);
    }
    removeEventListener(t, fn) { this.listeners.get(t)?.delete(fn); }
    dispatchEvent(ev) { for (const fn of [...(this.listeners.get(ev.type) || [])]) fn(ev); }
    focus() { this.ownerDocument.activeElement = this; }
    setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }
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

const openMap = {
  "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
  "./sciauto-button-primitive.js": path.join(OPEN_SHELL, "button-primitive.js"),
  "./sciauto-subagents.js": path.join(OPEN_SHELL, "subagents-open.js"),
  "./sciauto-terminal.js": path.join(OPEN_SHELL, "terminal-open.js"),
  "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
};

test("V8.S5.01: SplitLatexPaperStudio formats structured {line, message} compile errors without [object Object] and updates disk base sha from host-edit-save newsha", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, splitMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    splitMod = await import("./open_shell/components/split-workbench.js?v8s5=latex");
  } finally {
    hooks.deregister();
  }
  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);
  const saveBases = [];

  root.render(
    h(splitMod.SplitLatexPaperStudio, {
      project: { id: "p1", title: "冷冻电镜" },
      session: { id: "c1" },
      writable: true,
      request: async (op, payload) => {
        if (op === "members") {
          if (!payload.path) return { items: [{ name: "paper", kind: "directory" }] };
          return { items: [{ name: "main.tex", path: "paper/main.tex", kind: "file", ticket: "tk1" }] };
        }
        if (op === "research-desk") return { rev: 1, source: "\\documentclass{article}\n\\begin{document}\nHi\n\\end{document}" };
        if (op === "host-edit-source") return { sha: "sha_v1", text: "\\documentclass{article}\n\\begin{document}\n\\invalidmacro\n\\end{document}" };
        if (op === "host-edit-save") {
          saveBases.push(payload.base);
          return { id: "ev1", path: "paper/main.tex", status: "done", oldsha: payload.base, newsha: `sha_after_${saveBases.length}` };
        }
        if (op === "save-draft" || op === "compile-draft") throw Error("Unexpected chat mutation");
        if (op === "preview-manuscript") {
          const sourceSha256 = createHash("sha256").update(payload.content).digest("hex");
          return { kind:"tex", sourceSha256, ok: false, error: { file: "main.tex", line: 3, message: "Undefined control sequence \\invalidmacro" } };
        }
        return {};
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 35));

  const srcSelect = box.findAll((el) => el.getAttribute("aria-label") === "选择文稿源文件")[0];
  srcSelect.value = "folder:paper";
  srcSelect.dispatchEvent({ type: "change", target: srcSelect });
  await new Promise((r) => setTimeout(r, 30));
  srcSelect.value = "paper/main.tex";
  srcSelect.dispatchEvent({ type: "change", target: srcSelect });
  await new Promise((r) => setTimeout(r, 30));

  const compileBtn = box.findAll((el) => el.getAttribute("data-compile-manuscript-btn") === "true")[0];
  // The digest and subsequent render may finish on different turns under load.
  async function waitForCompile(count) {
    const deadline = performance.now() + 2000;
    while (saveBases.length < count || !box.textContent.includes("Undefined control sequence") ||
           box.textContent.includes("编译中…")) {
      if (performance.now() >= deadline) assert.fail("Compile did not settle: " + box.textContent);
      await new Promise(resolve => setTimeout(resolve, 10));
    }
  }
  compileBtn.dispatchEvent({ type: "click" });
  await waitForCompile(1);

  assert.doesNotMatch(box.textContent, /\[object Object\]/, "Structured compile error must NEVER render [object Object]");
  assert.match(box.textContent, /第\s*3\s*行/, "Structured compile error must surface exact line 3");
  assert.match(box.textContent, /Undefined control sequence/, "Must surface real compiler diagnostic text");

  // Second edit + compile MUST send updated newsha (sha_after_1), NOT stale sha_v1
  compileBtn.dispatchEvent({ type: "click" });
  await waitForCompile(2);
  assert.deepEqual(saveBases, ["sha_v1", "sha_after_1"], "Second host-edit-save must use newsha from previous save");
  root.unmount();
});

test("V8.S5.02: SplitNotebookStudio uses exact interactive_book RPC keys (add:{revision,code}, edit:{revision,cell,code}, run:{revision,cell,intent}, delete:{revision,cell})", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, splitMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    splitMod = await import("./open_shell/components/split-workbench.js?v8s5=nb");
  } finally {
    hooks.deregister();
  }
  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);
  const calls = [];
  let rev = 0;
  let cells = [];

  root.render(
    h(splitMod.SplitNotebookStudio, {
      project: { id: "p1" },
      session: { id: "c1" },
      writable: true,
      request: async (op, payload) => {
        if (op === "members") return { items: [] };
        if (op === "notebook") {
          calls.push([payload.op, payload.args]);
          if (payload.op === "open") return { revision: rev, epoch: "ep1", cells, events: [] };
          if (payload.op === "add") {
            assert.equal(typeof payload.args.code, "string", "add must pass code string");
            rev += 1;
            cells = [...cells, { id: `c_${rev}`, source: payload.args.code, execution_count: null, outputs: [] }];
            return { revision: rev, epoch: "ep1", cells, events: [] };
          }
          if (payload.op === "edit") {
            assert.equal(typeof payload.args.cell, "string", "edit must pass cell id");
            assert.equal(typeof payload.args.code, "string", "edit must pass code string");
            rev += 1;
            cells = cells.map((c) => (c.id === payload.args.cell ? { ...c, source: payload.args.code } : c));
            return { revision: rev, epoch: "ep1", cells, events: [] };
          }
          if (payload.op === "run") {
            assert.equal(typeof payload.args.cell, "string", "run must pass cell id");
            assert.match(String(payload.args.intent || ""), /^[0-9a-f]{32}$/, "run must pass 32-hex intent");
            rev += 1;
            cells = cells.map((c) => (c.id === payload.args.cell ? { ...c, execution_count: 1, outputs: [{ output_type: "stream", text: "DOSE_OK\n" }] } : c));
            return { revision: rev, epoch: "ep1", cells, events: [] };
          }
          if (payload.op === "delete") {
            assert.equal(typeof payload.args.cell, "string", "delete must pass cell id");
            rev += 1;
            cells = cells.filter((c) => c.id !== payload.args.cell);
            return { revision: rev, epoch: "ep1", cells, events: [] };
          }
        }
        return {};
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 25));

  // Click "+ 加单元"
  const addBtn = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("加单元"))[0];
  addBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  addBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));

  // Type code into cell 1 WITHOUT blur and click Run -> must auto-sync via edit first then run!
  const ta = box.findAll((el) => el.tagName === "TEXTAREA" && el.getAttribute("aria-label") === "Notebook 代码单元 1")[0];
  ta.value = "print('DOSE_OK')";
  ta.dispatchEvent({ type: "input", target: ta });
  await new Promise((r) => setTimeout(r, 10));

  const runBtn = box.findAll((el) => el.getAttribute("data-run-nb-cell") === "c_1")[0];
  runBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 30));

  assert.ok(calls.some(([op]) => op === "edit"), "Running unsaved cell draft must sync via edit first");
  assert.ok(calls.some(([op]) => op === "run"), "Must call run with 32-hex intent");
  assert.match(box.textContent, /DOSE_OK/);

  const delBtn = box.findAll((el) => el.getAttribute("aria-label") === "删除代码单元")[0];
  delBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(calls.some(([op]) => op === "delete"), "Deleting cell must invoke 'delete' op");
  root.unmount();
});

test("V8.S5.03: ImagesAndVectorsWorkspace discovers project disk .svg files and persists drag-box local SVG redraw via host-edit-save", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, imgMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    imgMod = await import("./open_shell/workspaces/images-workspace.js?v8s5=disksvg");
  } finally {
    hooks.deregister();
  }
  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);
  const savedSvgs = [];

  root.render(
    h(imgMod.ImagesAndVectorsWorkspace, {
      project: { id: "p1", title: "冷冻电镜" },
      session: { id: "c1" },
      writable: true,
      request: async (op, payload) => {
        if (op === "vectors") return { items: [] };
        if (op === "image-gallery") return { items: [] };
        if (op === "members") {
          if (!payload.path) return { items: [{ name: "figures", kind: "directory" }] };
          if (payload.path === "figures") return { items: [{ name: "fsc_curve.svg", path: "figures/fsc_curve.svg", kind: "file", ticket: "tk_svg" }] };
          return { items: [] };
        }
        if (op === "host-edit-source") {
          return {
            sha: "svg_sha_1",
            text: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" width="400" height="300"><rect width="400" height="300" fill="#18181b"/><text x="120" y="90" fill="#e4e4e7">FSC = 0.143</text></svg>',
          };
        }
        if (op === "host-edit-save") {
          savedSvgs.push(payload);
          return { id: "ev_svg", path: payload.item.path, status: "done", oldsha: payload.base, newsha: "svg_sha_2" };
        }
        return {};
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 40));

  const canvas = box.findAll((el) => el.getAttribute("data-svg-redraw-canvas") === "true")[0];
  assert.ok(canvas, "Disk figures/fsc_curve.svg must be discovered and mounted on [data-svg-redraw-canvas='true']");

  canvas.dispatchEvent({ type: "pointerdown", button: 0, pointerId: 1, clientX: 80, clientY: 60, preventDefault() {} });
  canvas.dispatchEvent({ type: "pointermove", pointerId: 1, clientX: 240, clientY: 140, preventDefault() {} });
  canvas.dispatchEvent({ type: "pointerup", pointerId: 1, clientX: 240, clientY: 140, preventDefault() {} });
  await new Promise((r) => setTimeout(r, 15));

  const noteInput = box.findAll((el) => el.getAttribute("aria-label") === "图表重绘批注")[0];
  noteInput.value = "Gold-Standard FSC = 0.143 (2.84 A)";
  noteInput.dispatchEvent({ type: "input", target: noteInput });
  await new Promise((r) => setTimeout(r, 10));

  const redrawBtn = box.findAll((el) => el.getAttribute("data-submit-panel-redraw") === "true")[0];
  redrawBtn.dispatchEvent({ type: "click", preventDefault() {} });
  await new Promise((r) => setTimeout(r, 30));

  assert.equal(savedSvgs.length, 1, "Redrawing disk .svg must save updated vector SVG to disk via host-edit-save");
  assert.match(savedSvgs[0].content, /2\.84 A/, "Updated SVG must reflect user revision inside selected region");
  root.unmount();
});
