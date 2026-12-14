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
    get dataset() {
      const out = {};
      for (const [k, v] of this.attributes.entries()) {
        if (k.startsWith("data-")) {
          out[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = v;
        }
      }
      return out;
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
      if (this.ownerDocument.activeElement === n) this.ownerDocument.activeElement = null;
      if (n.parentNode) n.parentNode.removeChild(n);
      const i = this.childNodes.indexOf(ref);
      n.parentNode = this;
      this.childNodes.splice(i >= 0 ? i : this.childNodes.length, 0, n);
      return n;
    }
    replaceChild(n, old) {
      const i = this.childNodes.indexOf(old);
      if (this.ownerDocument.activeElement === old) this.ownerDocument.activeElement = null;
      if (n.parentNode) n.parentNode.removeChild(n);
      old.parentNode = null;
      n.parentNode = this;
      if (i >= 0) this.childNodes[i] = n;
      return old;
    }
    removeChild(c) {
      const i = this.childNodes.indexOf(c);
      if (this.ownerDocument.activeElement === c) this.ownerDocument.activeElement = null;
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
  "./sciauto-event-stream.js": path.join(HERE, "ui/event-stream.js"),
  "./sciauto-chat-state.js": path.join(HERE, "ui/chat-state.mjs"),
  "./sciauto-dag-workflow.js": path.join(HERE, "ui/dag-workflow.js"),
  "./sciauto-context-rail-ext.js": path.join(HERE, "ui/context-rail-ext.js"),
  "./sciauto-side-chat.js": path.join(HERE, "ui/side-chat.js"),
  "./sciauto-process-monitor.js": path.join(HERE, "ui/process-monitor.js"),
  "./sciauto-terminal-drawer.js": path.join(HERE, "ui/terminal-drawer.js"),
  "./sciauto-tex-labels.js": path.join(HERE, "ui/tex-labels.js"),
  "./sciauto-save-build.js": path.join(HERE, "ui/save-build.js"),
  "./sciauto-notebook-widgets.js": path.join(HERE, "ui/notebook-widgets.js"),
  "./sciauto-mrc-volume.js": path.join(HERE, "ui/mrc-volume.mjs"),
  "./sciauto-molecule-input.js": path.join(HERE, "ui/molecule-input.mjs"),
  "./sciauto-point-cloud.js": path.join(HERE, "ui/point-cloud.mjs"),
  "./sciauto-mesh-metrics.js": path.join(HERE, "ui/mesh-metrics.mjs"),
  "./sciauto-alignment-selection.js": path.join(HERE, "ui/alignment-selection.mjs"),
  "./sciauto-tree-folding.js": path.join(HERE, "ui/tree-folding.mjs"),
  "./sciauto-array-index.js": path.join(HERE, "ui/array-index.mjs"),
};

test("V8.S2.01: SplitLatexPaperStudio deletes hardcoded fake paper, diagnoses missing/duplicate TeX labels, surfaces real compile line errors (never swallowing errors), and renders live inline PDF on success", async () => {
  const splitSrc = fs.readFileSync(path.join(OPEN_SHELL, "components/split-workbench.js"), "utf8");
  assert.doesNotMatch(splitSrc, /buildDefaultLatex|parseLatexToPaperAst|Proposed Studio Estimator/, "Fake hardcoded paper and regex HTML preview must be completely deleted");

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, splitMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    splitMod = await import("./open_shell/components/split-workbench.js?v8s2=latex");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  let shouldFailCompile = true;
  root.render(
    h(splitMod.SplitLatexPaperStudio, {
      project: { id: "p1", title: "测试工程" },
      session: { id: "c1" },
      writable: true,
      request: async (op) => {
        if (op === "members") return { items: [{ name: "main.tex", path: "main.tex", kind: "file" }] };
        if (op === "research-desk") {
          return {
            rev: 1,
            source: "\\documentclass{article}\n\\begin{document}\nSee Fig.~\\ref{fig:missing}.\n\\badmacro\n\\end{document}",
            bibtex: { rev: 1, source: "" },
          };
        }
        if (op === "save-draft") return { rev: 2 };
        if (op === "compile-draft") {
          if (shouldFailCompile) {
            return { ok: false, log: "! Undefined control sequence.\nl.4 \\badmacro" };
          }
          return { ok: true, pdf: Buffer.from("%PDF-1.4\n%%EOF").toString("base64"), log: "Output written on main.pdf (1 page)." };
        }
        return {};
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 30));

  // 1) Must detect missing \ref{fig:missing} via tex-labels.js
  assert.match(box.textContent, /fig:missing/, "Must diagnose missing reference fig:missing");

  // 2) First compile fails with syntax error -> MUST surface error and line 4, NEVER '0 errors'
  const compileBtn = box.findAll((el) => el.tagName === "BUTTON" && el.getAttribute("data-compile-manuscript-btn") === "true")[0];
  assert.ok(compileBtn, "Must expose [data-compile-manuscript-btn='true']");
  compileBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 30));
  assert.doesNotMatch(box.textContent, /0 errors|编译通过/, "Failed compilation must NEVER claim 0 errors");
  assert.match(box.textContent, /Undefined control sequence|第\s*4\s*行|Line\s*4/i, "Must display real compiler error and line number");

  // 3) Fix and re-compile -> renders live inline PDF viewer
  shouldFailCompile = false;
  compileBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 30));
  const pdfViewer = box.findAll((el) => el.getAttribute("data-inline-pdf-viewer") === "true")[0];
  assert.ok(pdfViewer, "Successful compilation must mount live inline PDF viewer [data-inline-pdf-viewer='true']");
  root.unmount();
});

test("V8.S2.02: Dedicated ImagesAndVectorsWorkspace + SplitFigureStudio deletes hardcoded dose SVG & static box, wires count/aspectRatio/references/image-provider, and submits real mouse drag-box coordinates to panel-redraw", async () => {
  const splitSrc = fs.readFileSync(path.join(OPEN_SHELL, "components/split-workbench.js"), "utf8");
  const msSuiteSrc = fs.readFileSync(path.join(OPEN_SHELL, "workspaces/manuscript-suite.js"), "utf8");
  assert.doesNotMatch(splitSrc, /Incident Electron Dose|DEFAULT_FIGURE_CODE/, "Hardcoded dose SVG and DEFAULT_FIGURE_CODE must be deleted");
  assert.doesNotMatch(msSuiteSrc, /width:\s*120,\s*height:\s*80/, "Hardcoded box {x:10,y:10,width:120,height:80} must be deleted");

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, imgMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    imgMod = await import("./open_shell/workspaces/images-workspace.js?v8s2=img");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);
  const calls = [];

  root.render(
    h(imgMod.ImagesAndVectorsWorkspace, {
      project: { id: "p1", title: "光学课题" },
      session: { id: "c1" },
      writable: true,
      request: async (op, payload) => {
        calls.push([op, payload]);
        if (op === "vectors") return { items: [{ id: "vec_1", title: "光谱对比图", version: "v1" }] };
        if (op === "vector") {
          return {
            id: "vec_1",
            version: "v1",
            svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"><rect width="400" height="300" fill="#fff"/><text id="A-x" x="120" y="90">Wavelength (nm)</text></svg>',
          };
        }
        if (op === "image-gallery") return { items: [] };
        if (op === "image-provider") return { endpoint: "https://api.example.com/v1", configured: true };
        if (op === "panel-redraw") {
          return { version: "v2", svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"><text x="120" y="90">Updated Axis</text></svg>' };
        }
        return { ok: true };
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 35));

  // Verify consolidated raster generation controls inside unified 生成选项 popover: count 1..4, aspect ratio, provider config trigger
  const rasterBtn = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("概念图 PNG"))[0];
  assert.ok(rasterBtn, "Must expose 概念图 PNG mode tab");
  rasterBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 15));
  const genOptsTrigger = box.findAll((el) => el.getAttribute("data-image-gen-options-trigger") === "true")[0];
  assert.ok(genOptsTrigger, "Must expose unified 生成选项 trigger");
  genOptsTrigger.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 15));
  assert.ok(box.findAll((el) => el.getAttribute("data-image-count-select") === "true").length >= 1, "Must expose count 1..4 selector inside 生成选项");
  assert.ok(box.findAll((el) => el.getAttribute("data-image-ratio-select") === "true").length >= 1, "Must expose aspect ratio selector inside 生成选项");
  assert.ok(box.findAll((el) => el.getAttribute("data-image-provider-btn") === "true").length >= 1, "Must expose image-provider config button inside 生成选项");
  const vectorBtn = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("矢量 SVG"))[0];
  vectorBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 15));

  // Perform real pointer drag-box selection on [data-svg-redraw-canvas='true'] from (60, 45) to (210, 165)
  const canvas = box.findAll((el) => el.getAttribute("data-svg-redraw-canvas") === "true")[0];
  assert.ok(canvas, "Must render interactive [data-svg-redraw-canvas='true']");
  canvas.dispatchEvent({ type: "pointerdown", button: 0, pointerId: 1, clientX: 60, clientY: 45, preventDefault() {} });
  canvas.dispatchEvent({ type: "pointermove", pointerId: 1, clientX: 210, clientY: 165, preventDefault() {} });
  canvas.dispatchEvent({ type: "pointerup", pointerId: 1, clientX: 210, clientY: 165, preventDefault() {} });
  await new Promise((r) => setTimeout(r, 15));

  const noteInput = box.findAll((el) => el.getAttribute("aria-label") === "图表重绘批注" || el.getAttribute("aria-label") === "局部重绘修订指令")[0];
  assert.ok(noteInput, "Must render redraw note input after drag-box selection");
  noteInput.value = "将横轴单位改为 eV";
  noteInput.dispatchEvent({ type: "input", target: noteInput });
  await new Promise((r) => setTimeout(r, 10));

  const redrawSubmit = box.findAll((el) => el.getAttribute("data-submit-panel-redraw") === "true")[0];
  assert.ok(redrawSubmit, "Must expose [data-submit-panel-redraw='true'] button");
  redrawSubmit.dispatchEvent({ type: "click", preventDefault() {} });
  await new Promise((r) => setTimeout(r, 25));

  const redrawCall = calls.find(([op]) => op === "panel-redraw");
  assert.ok(redrawCall, "Must invoke panel-redraw RPC");
  assert.deepEqual(redrawCall[1].box, { x: 60, y: 45, width: 150, height: 120 }, "panel-redraw must receive exact dragged SVG box coordinates");
  root.unmount();
});

test("V8.S2.03: SplitNotebookStudio deletes fake boolean table and executes real multi-cell Python kernel RPC", async () => {
  const splitSrc = fs.readFileSync(path.join(OPEN_SHELL, "components/split-workbench.js"), "utf8");
  assert.doesNotMatch(splitSrc, /38\.64\s*±\s*0\.62|setRan\(true\)/, "Fake hardcoded notebook table and setRan(true) must be deleted");

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, splitMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    splitMod = await import("./open_shell/components/split-workbench.js?v8s2=nb");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);
  const nbOps = [];

  root.render(
    h(splitMod.SplitNotebookStudio, {
      project: { id: "p1" },
      session: { id: "c1" },
      writable: true,
      request: async (op, payload) => {
        if (op === "notebook") {
          nbOps.push([payload.op, payload.args]);
          if (payload.op === "open") {
            return { revision: 1, epoch: "k1", cells: [{ id: "cell_1", source: "print(6 * 7)", execution_count: null, outputs: [] }], events: [] };
          }
          if (payload.op === "run") {
            return {
              revision: 2,
              epoch: "k1",
              cells: [{ id: "cell_1", source: "print(6 * 7)", execution_count: 1, outputs: [{ output_type: "stream", text: "KERNEL_RESULT_42\n" }] }],
              events: [{ id: "ev1", cell: "cell_1", epoch: "k1", result: { status: "ok" } }],
            };
          }
        }
        return {};
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 25));
  assert.ok(nbOps.some(([op]) => op === "open"), "SplitNotebookStudio must open real project notebook via RPC");

  const runCellBtn = box.findAll((el) => el.getAttribute("data-run-nb-cell") === "cell_1")[0];
  assert.ok(runCellBtn, "Must render real cell run button [data-run-nb-cell='cell_1']");
  runCellBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 25));
  assert.ok(nbOps.some(([op]) => op === "run"), "Clicking run must invoke notebook run RPC");
  assert.match(box.textContent, /KERNEL_RESULT_42/, "Must render real Python kernel stdout");
  root.unmount();
});

test("V8.S2.04: ProjectFilesInspector integrates 30+ scientific file viewers (volume, molecule, array, alignment) and GitPanel", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, filesMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    filesMod = await import("./open_shell/components/files-workstation.js?v8s2=sci");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(
    h(filesMod.ProjectFilesInspector, {
      project: { id: "p1", title: "结构生物学工程" },
      session: { id: "c1" },
      writable: true,
      request: async (op, payload) => {
        if (op === "members") {
          return {
            folder: { path: "" },
            items: [
              { name: "map.mrc", path: "map.mrc", kind: "file", ticket: "tk1" },
              { name: "protein.pdb", path: "protein.pdb", kind: "file", ticket: "tk2" },
            ],
          };
        }
        if (op === "science-inspect") {
          if (payload.item?.path === "map.mrc") {
            return {
              category: "volume",
              format: "mrc",
              path: "map.mrc",
              member: {path: "map.mrc", ticket: "tk1"}, sourceSha256: "a".repeat(64),
              dimensions: [8, 8, 8],
              spacing: [1.1, 1.1, 1.1],
              unit: "Å",
              sliceIndices: { x: 4, y: 4, z: 4 },
              selectedValue: 0.825,
              slices: { xy: [[0.1, 0.9], [0.4, 0.7]], xz: [[0.2, 0.8]], yz: [[0.3, 0.6]] },
              sampleCoordinates: { xy: { rows: [0, 1], cols: [0, 1] }, xz: { rows: [0], cols: [0, 1] }, yz: { rows: [0], cols: [0, 1] } },
            };
          }
          return {
            category: "molecule",
            path: "protein.pdb",
            member: {path: "protein.pdb", ticket: "tk2"}, sourceSha256: "b".repeat(64),
            atomCount: 2,
            bondCount: 1,
            bondSource: "distance",
            atoms: [{ name: "CA", element: "C", x: 0, y: 0, z: 0 }, { name: "N", element: "N", x: 1.4, y: 0, z: 0 }],
            bonds: [[0, 1]],
          };
        }
        if (op === "git-view") {
          return {
            repo: true,
            head: { branch: "main", hash: "abc1234" },
            branches: [{ ref: "refs/heads/main" }],
            changes: [{ path: "map.mrc", xy: " M" }],
            commits: [{ hash: "abc123456789", message: "Add cryo-EM density map", author: "Researcher", date: "2026-12-08", refs: ["refs/heads/main"], parents: [] }],
            hasMore: false,
          };
        }
        return { items: [] };
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 30));

  // Click map.mrc -> opens VolumeViewer [data-science-viewer='volume']
  const mrcBtn = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("map.mrc"))[0];
  assert.ok(mrcBtn, "Must list map.mrc in ProjectFilesInspector");
  mrcBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(box.findAll((el) => el.getAttribute("data-science-viewer") === "volume").length, 1, "Clicking .mrc must mount VolumeViewer");
  assert.match(box.textContent, /8 × 8 × 8/);

  // Click protein.pdb -> opens MoleculeViewer [data-science-viewer='molecule']
  const pdbBtn = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("protein.pdb"))[0];
  pdbBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(box.findAll((el) => el.getAttribute("data-science-viewer") === "molecule").length, 1, "Clicking .pdb must mount MoleculeViewer");

  // Switch to Git tab -> mounts OpenGitPanel and renders branch + commit history
  const gitTab = box.findAll((el) => el.tagName === "BUTTON" && el.getAttribute("role") === "tab" && el.textContent === "Git")[0];
  assert.ok(gitTab, "ProjectFilesInspector must expose Git tab");
  gitTab.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 30));
  assert.match(box.textContent, /Add cryo-EM density map/, "Git tab must render real commit graph from git-view RPC");
  root.unmount();
});
