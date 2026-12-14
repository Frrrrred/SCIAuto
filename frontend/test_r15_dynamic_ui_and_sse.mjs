import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import {h,mount,loadShell,tick} from "./tests/shell_dom.mjs";
import { fileURLToPath } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(HERE, "..");
const PY_EXE =
  process.env.SCIAUTO_PYTHON ||
  (fs.existsSync("E:/envs/research-sci/python.exe") ? "E:/envs/research-sci/python.exe" : "python");

function createStatefulReact(initialOverrides = []) {
  let cursor = 0;
  let stateOverrides = initialOverrides;
  return {
    resetCursor() {
      cursor = 0;
    },
    setOverrides(next) {
      cursor = 0;
      stateOverrides = next;
    },
    createElement(type, props, ...children) {
      const flat = children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false);
      return { type, props: props || {}, children: flat };
    },
    Fragment: "Fragment",
    createContext(def) {
      return { _currentValue: def, Provider: "Provider" };
    },
    useContext(ctx) {
      return ctx?._currentValue;
    },
    useState(init) {
      const idx = cursor++;
      const val =
        idx < stateOverrides.length && stateOverrides[idx] !== undefined
          ? stateOverrides[idx]
          : typeof init === "function"
            ? init()
            : init;
      return [val, () => {}];
    },
    useReducer(_fn, init) {
      return [init, () => {}];
    },
    useRef(v) {
      return { current: v ?? null };
    },
    useEffect() {},
    useLayoutEffect() {},
    useCallback(fn) {
      return fn;
    },
    useMemo(fn) {
      return fn();
    },
    useSyncExternalStore(_sub, getSnap) {
      return getSnap();
    },
  };
}

function expandVdom(node, acc = []) {
  if (!node || typeof node !== "object") return acc;
  if (Array.isArray(node)) {
    for (const item of node) expandVdom(item, acc);
    return acc;
  }
  acc.push(node);
  if (typeof node.type === "function") {
    try {
      expandVdom(node.type({ ...(node.props || {}), children: node.children }), acc);
    } catch {
      // ignore external stubs
    }
  }
  if (Array.isArray(node.children)) {
    for (const c of node.children) expandVdom(c, acc);
  }
  return acc;
}

function collectText(node) {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(collectText).join(" ");
  if (typeof node === "object") {
    if (typeof node.type === "function") {
      try {
        return collectText(node.type({ ...(node.props || {}), children: node.children }));
      } catch {
        return collectText(node.children || []);
      }
    }
    return collectText(node.children || []);
  }
  return "";
}

test("R15 P4.01: event-stream.js parses monotonic SSE revision frames and preserves trailing partial chunks", async () => {
  const evMod = await import("./ui/event-stream.js");
  const parsed = evMod.parseSseChunk(
    'id: 7\nevent: revision\ndata: {"seq":7,"topic":"rail","project":"p1","chat":"c1"}\n\n: keepalive\n\nid: 8\nevent: revision\ndata: {"seq":8,"topic":"files","project":"p1"}\n\nid: 9\ndata: {"seq":9',
  );
  assert.equal(parsed.events.length, 2);
  assert.equal(parsed.events[0].seq, 7);
  assert.equal(parsed.events[0].topic, "rail");
  assert.equal(parsed.events[1].seq, 8);
  assert.equal(parsed.events[1].topic, "files");
  assert.match(parsed.rest, /id: 9/);
});

test("R15 P4.02: event-stream.js pauses background connection when document is hidden and resumes when visible", async () => {
  const evMod = await import("./ui/event-stream.js");
  const received = [];
  const fakeDoc = {
    visibilityState: "hidden",
    listeners: new Set(),
    addEventListener(_t, fn) {
      this.listeners.add(fn);
    },
    removeEventListener(_t, fn) {
      this.listeners.delete(fn);
    },
  };
  let fetchCalls = 0;
  const fakeFetch = async () => {
    fetchCalls++;
    const encoder = new TextEncoder();
    const chunks = [
      encoder.encode('id: 12\nevent: revision\ndata: {"seq":12,"topic":"rail","project":"p1","chat":"c1"}\n\n'),
    ];
    let idx = 0;
    return {
      ok: true,
      body: {
        getReader() {
          return {
            async read() {
              if (idx < chunks.length) return { done: false, value: chunks[idx++] };
              return { done: true, value: undefined };
            },
          };
        },
      },
    };
  };
  const client = evMod.createEventStreamClient({
    fetchImpl: fakeFetch,
    documentRef: fakeDoc,
    getToken: () => "tok_test",
    reconnectDelayMs: 5000,
  });
  const unsub = client.subscribe({ topics: ["rail"], project: "p1" }, (ev) => received.push(ev));
  assert.equal(fetchCalls, 0, "Hidden tab should pause SSE stream until visible");

  fakeDoc.visibilityState = "visible";
  for (const fn of fakeDoc.listeners) fn();
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(fetchCalls, 1);
  assert.equal(received.length, 1);
  assert.equal(received[0].seq, 12);
  unsub();
  client.dispose();
});

test("R15 P4.03: workbench/event_bus.py enforces bounded ring history, resync on gap, and actor isolation", () => {
  const pyCode = [
    "import sys",
    "sys.path.insert(0, sys.argv[1])",
    "from workbench.event_bus import EventBus, format_sse_frame",
    "bus = EventBus(max_history=32)",
    "bus.publish('rail', project='p1', chat='c1', actor='S-1-5-21-A')",
    "bus.publish('rail', project='p1', chat='c2', actor='S-1-5-21-B')",
    "seq, ev_a = bus.wait_since(0, timeout_sec=0.05, actor='S-1-5-21-A')",
    "assert len(ev_a) == 1 and ev_a[0]['chat'] == 'c1' and 'actor' not in ev_a[0]",
    "for i in range(40):",
    "    bus.publish('turn', project='p1', chat='c1')",
    "_, resync = bus.wait_since(1, timeout_sec=0.05, actor='S-1-5-21-A')",
    "assert resync[0]['topic'] == 'resync'",
    "assert b'event: revision' in format_sse_frame(ev_a[0])",
    "print('BUS_OK')",
  ].join("\n");
  const res = spawnSync(PY_EXE, ["-c", pyCode, REPO_ROOT], { encoding: "utf8", timeout: 15000 });
  assert.equal(res.status, 0, res.stderr || res.stdout);
  assert.match(res.stdout, /BUS_OK/);
});

test("R15 P4.04: studio-workspace.js removes 3s idle polling and subscribes to SSE events", () => {
  const studioSrc = fs.readFileSync(path.join(HERE, "ui/studio-workspace.js"), "utf8");
  assert.doesNotMatch(studioSrc, /setInterval\s*\(\s*refreshSample\s*,\s*3000\s*\)/);
  assert.match(studioSrc, /subscribeEvents/);
});

let studioCached = null;
async function loadStudioModule() {
  if (studioCached) return studioCached;
  globalThis.r15StudioReact = createStatefulReact();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return {
          url: "data:text/javascript,export const n=()=>globalThis.r15StudioReact,t=()=>({jsx:(t,p)=>globalThis.r15StudioReact.createElement(t,p)});",
          shortCircuit: true,
        };
      }
      if (specifier.startsWith("./")) {
        return {
          url: "data:text/javascript,const S=()=>null;export const QuotaObservation=S,SubagentSwimlanesPanel=S,t='Stub',r='Stub',i='Stub',n='Stub',ResearchDesk='Desk',NotebookPanel='NB',DataFigures='DF',AnalysisTool='AT',CleanHistory='CH',FileTabs='FT',FileChangeCard='FC',EditRounds='ER',Replay='RP',GitPanel='GP',Reply='Reply',useRead=()=>({data:null}),ReviewCommentsTray=S,ContextAnatomyRing=S,SemanticCompactPreview=S,ScientificFileViewer=S,isScientificPreviewFile=()=>false,HarnessBoard=S,ContextRail='ContextRailStub',GitBranchSvg=S,DiffSvg=S,EyeSvg=S,HistorySvg=S,EditPenSvg=S,TerminalSvg=S,CodeSvg=S,SlidersSvg=S,ShieldCheckSvg=S,GaugeMeterSvg=S,subscribeEvents=()=>()=>{};",
          shortCircuit: true,
        };
      }
      return next(specifier, context);
    },
  });
  try {
    studioCached = await import("./ui/studio-workspace.js?r15=1");
    return studioCached;
  } finally {
    hooks.deregister();
  }
}

test("R15 P4.05: studio-workspace.js supports [300..520px] Context Rail drag resize while preserving default 336px rail", async () => {
  const studio = await loadStudioModule();
  const defRail = studio.computeAdaptivePaneWidth("context", 46, 1290, 1440);
  assert.ok(defRail.widthPx >= 320 && defRail.widthPx <= 360);
  assert.equal(studio.computeAdaptivePaneWidth("context", 46, 1290, 1440, 480).widthPx, 480);
  assert.equal(studio.computeAdaptivePaneWidth("context", 46, 1290, 1440, 900).widthPx, 520);
  assert.equal(studio.computeAdaptivePaneWidth("context", 46, 1290, 1440, 180).widthPx, 300);

  const railAside = studio.StudioWorkspace({
    open: true,
    activeTab: "context",
    widthPct: 46,
    railWidthPx: 440,
    viewportWidth: 1440,
    containerWidth: 1290,
    project: { id: "p1", role: "owner", title: "工程" },
    session: { id: "c1", project: "p1", messages: [], fileChanges: [] },
    preview: { tabs: [] },
    request: async () => ({}),
    onTabChange: () => {},
    onClose: () => {},
    onRailWidthChange: () => {},
  });
  assert.equal(railAside.props.style.width, "440px");
  assert.ok(expandVdom(railAside).some((n) => n.props?.role === "separator"));
});

test("R15 P4.06: studio-workspace.js routes CIF/mmCIF, PCD, ZSAV, Office, sciauto_activate_toolpack, and dynamic uiDescriptor", async () => {
  const studio = await loadStudioModule();
  assert.equal(studio.resolveStudioIntent({ path: "crystal.cif" }, 1).subview, "preview");
  assert.equal(studio.resolveStudioIntent({ path: "complex.mmcif" }, 2).subview, "preview");
  assert.equal(studio.resolveStudioIntent({ path: "lidar.pcd" }, 3).subview, "preview");
  assert.equal(studio.resolveStudioIntent({ path: "cohort.zsav" }, 4).tab, "notebook");
  assert.equal(studio.resolveStudioIntent({ toolName: "sciauto_activate_toolpack" }, 5).tab, "context");
  assert.equal(studio.resolveStudioIntent({ toolName: "mcp__chem__dock", uiDescriptor: { studioTab: "figures" } }, 6).tab, "figures");
});

let viewersCached = null;
async function loadViewersModule() {
  if (viewersCached) return viewersCached;
  globalThis.r15SciReact = createStatefulReact();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if(specifier==="./sciauto-mrc-volume.js")return next("./mrc-volume.mjs",context);
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r15SciReact;", shortCircuit: true };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      }
      return next(specifier, context);
    },
  });
  try {
    viewersCached = await import("./ui/science-viewers.js?r15=1");
    return viewersCached;
  } finally {
    hooks.deregister();
  }
}

test("R15 P4.07: science-viewers.js recognizes .cif/.mmcif and renders PDB altLoc, MODEL frame, and multi-SDF selectors", async () => {
  const viewers = await loadViewersModule();
  assert.equal(viewers.isScientificPreviewFile("structure.cif"), true);
  assert.equal(viewers.isScientificPreviewFile("ribosome.mmcif"), true);

  globalThis.r15SciReact.setOverrides([
    {},
    {
      loading: false,
      error: "",
      data: {
        category: "molecule",
        atomCount: 2,
        bondCount: 1,
        bondSource: "record",
        modelCount: 3,
        selectedModel: 1,
        availableAltLocs: ["A", "B"],
        selectedAltLoc: "A",
        moleculeCount: 2,
        selectedMolecule: 0,
        atoms: [
          { name: "CA", element: "C", x: 0, y: 0, z: 0 },
          { name: "O", element: "O", x: 1.2, y: 0, z: 0 },
        ],
        bonds: [[0, 1]],
      },
    },
  ]);
  const molNodes = expandVdom(viewers.ScientificFileViewer({ project: "p1", file: { path: "model.pdb" }, request: async () => ({}) }));
  assert.ok(molNodes.some((n) => n.props?.["aria-label"] === "PDB 备选构象 altLoc"));
  assert.ok(molNodes.some((n) => n.props?.["aria-label"] === "PDB 模型帧"));
  assert.ok(molNodes.some((n) => n.props?.["aria-label"] === "SDF 分子序号"));
});

test("R15 P4.08: science-viewers.js renders complex64/128 magnitude/phase/real/imag view switcher", async () => {
  const viewers = await loadViewersModule();
  globalThis.r15SciReact.setOverrides([
    {},
    {
      loading: false,
      error: "",
      data: {
        category: "array",
        path: "wave.npy",
        arrays: [],
        shape: [2, 2],
        dtype: "complex128",
        isComplex: true,
        complexView: "magnitude",
        index: [],
        slice: [
          [5.0, 1.0],
          [2.0, 3.0],
        ],
        sampleCoordinates: { rows: [0, 1], cols: [0, 1] },
        nonfinite: { NaN: 0, "+Inf": 0, "-Inf": 0 },
      },
    },
  ]);
  const arrNodes = expandVdom(viewers.ScientificFileViewer({ project: "p1", file: { path: "wave.npy" }, request: async () => ({}) }));
  assert.ok(arrNodes.some((n) => n.props?.["aria-label"] === "复数数组视图"));
});

test("R15 P4.09: science-viewers.js OfficePrecisionView renders expand toggle when IEEE-754 warnings exceed 8", async () => {
  const viewers = await loadViewersModule();
  const twelveWarnings = Array.from({ length: 12 }, (_, i) => ({
    sheet: "Sheet1",
    cell: `A${i + 1}`,
    displayedAs: "0.12",
    numberFormat: "0.00",
    rawValue: "0.123456789",
  }));
  globalThis.r15SciReact.setOverrides([
    {},
    { loading: false, error: "", data: { category: "office", format: "xlsx", precisionWarnings: twelveWarnings, sheets: [] } },
  ]);
  const offTree = viewers.ScientificFileViewer({ project: "p1", file: { path: "audit.xlsx" }, request: async () => ({}) });
  assert.match(collectText(offTree), /展开全部\s*12/);
});

let railBundle = null;
async function loadRailModules() {
  if (railBundle) return railBundle;
  globalThis.r15ExtReact = createStatefulReact();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r15ExtReact;", shortCircuit: true };
      }
      if (specifier === "./sciauto-subagents.js") {
        return { url: "data:text/javascript,export const subscribeLanes=()=>()=>{};", shortCircuit: true };
      }
      if (specifier === "./sciauto-icons.js") {
        return {
          url: "data:text/javascript,const S=()=>null;export const CheckSvg=S,PlusSvg=S,EditPenSvg=S,SwimlaneSvg=S,PeerReviewSvg=S,MemoryPinSvg=S,SendPromptSvg=S,ShieldCheckSvg=S,SlidersSvg=S,ExternalSvg=S;",
          shortCircuit: true,
        };
      }
      if (specifier === "./sciauto-agent-instructions.js") {
        return {
          url: "data:text/javascript,export const forWindow=()=>({state:{},subscribe:()=>()=>{},dirty:()=>false});",
          shortCircuit: true,
        };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      }
      return next(specifier, context);
    },
  });
  try {
    railBundle = {
      extMod: await import("./ui/context-rail-ext.js?r15=1"),
      railMod: await import("./ui/context-rail.js?r15=1"),
    };
    return railBundle;
  } finally {
    hooks.deregister();
  }
}

test("R15 P4.10: LiveAgentsCard displays all 5 builtin specialists without 4-item truncation and expands >5 delegated tasks", async t => {
  const [{LiveAgentsCard}]=await loadShell("../ui/context-rail-ext.js");
  const {root,box}=mount(t);
  const fiveBuiltins = [
    "research-methods",
    "research-statistics",
    "research-reproducibility",
    "research-literature",
    "research-manuscript-review",
  ].map((name) => ({ name, evidencePolicy: "strict" }));
  const sevenDelegated = Array.from({ length: 7 }, (_, i) => ({ child: `c_${i}`, role: `子任务_${i + 1}`, objective: "核查" }));
  root.render(h(LiveAgentsCard,{
    agents: { leadModel: { label: "GPT-6.2 Sol" }, reviewerPolicy: { mode: "auto" }, customAgents: { canWrite: true, items: [] }, builtinProfiles: fiveBuiltins, delegatedHistory: sevenDelegated },
    project: { id: "p1", role: "owner" },
    session: { id: "c1" },
    request:async()=>({swimlanes:{lanes:[]}}),writable:true,
  }));
  await tick();
  assert.match(box.textContent,/research-manuscript-review/);
  assert.match(box.textContent,/展开全部\s*7/);
  box.all().find(node=>node.tagName==="BUTTON" && node.textContent.includes("展开全部")).fire("click");
  await tick();
  assert.match(box.textContent,/子任务_7/);
});
test("R15 P4.11: LiveMemoryCard expands >6 directory memories and >140-char memory bodies", async () => {
  const { extMod } = await loadRailModules();
  globalThis.r15ExtReact.setOverrides([]);
  const nineMems = Array.from({ length: 9 }, (_, i) => ({
    filename: `m${i}.md`,
    version: `v${i}`,
    title: `实验规范 ${i + 1}`,
    type: "reference",
    body: i === 0 ? "长正文".repeat(60) : "短正文",
  }));
  const out = extMod.LiveMemoryCard({
    memory: { autoAdoptPreferences: false, directory: { canWrite: true, entries: nineMems }, policy: { notes: {} }, fabric: { proposed: [], stale: [] } },
    project: { id: "p1", role: "owner" },
    session: { id: "c1" },
    request: async () => ({}),
    writable: true,
  });
  const txt = collectText(out);
  assert.match(txt, /展开全部\s*9/);
  assert.match(txt, /展开全文/);
});

test("R15 P4.12: LivePersonaCard supports custom project persona creation and deletion buttons", async () => {
  const { railMod } = await loadRailModules();
  globalThis.r15ExtReact.setOverrides([]);
  const out = railMod.LivePersonaCard({
    persona: {
      hits: [],
      sentHits: [],
      suggestions: [],
      presets: [{ id: "custom_xrd", title: "XRD 精修专家", summary: "Rietveld", custom: true }],
      chatInstruction: { content: "" },
      projectInstruction: { content: "", canWrite: true },
    },
    project: { id: "p1", role: "owner" },
    session: { id: "c1" },
    request: async () => ({}),
    writable: true,
  });
  const nodes = expandVdom(out);
  assert.ok(nodes.some((n) => String(n.props?.["aria-label"] || "").includes("自定义人格")));
  assert.ok(nodes.some((n) => n.props?.["aria-label"] === "删除自定义人格 XRD 精修专家"));
});

test("R15 P4.13: data-figures.js and presenters.in.js provide expand-all toggles for >16 vectors and >5 overview items", () => {
  const figSrc = fs.readFileSync(path.join(HERE, "ui/data-figures.js"), "utf8");
  assert.match(figSrc, /showAllVectors/);
  assert.match(figSrc, /展开全部 \$\{extraVectors\.length\} 项矢量图/);

  const presSrc = fs.readFileSync(path.join(HERE, "ui/presenters.in.js"), "utf8");
  assert.match(presSrc, /expandedLists/);
  assert.match(presSrc, /展开全部 \$\{rows\.length\} 项/);
  assert.match(presSrc, /\/\* ORIGINAL_PROJECT_CARDS \*\//);
  assert.match(presSrc, /\/\* ORIGINAL_STARTERS \*\//);
  assert.match(presSrc, /\/\* ORIGINAL_HOME \*\//);
  assert.match(presSrc, /\/\* ORIGINAL_PROJECT \*\//);
});

test("R15 P4.14: app.js renders sciauto_activate_toolpack summary, full tool output drawer, and persists railWidthPx", () => {
  const appSrc = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  assert.match(appSrc, /sciauto_activate_toolpack/);
  assert.match(appSrc, /data-full-tool-output/);
  assert.match(appSrc, /sciauto\.rail\.width/);
  assert.match(appSrc, /onRailWidthChange:setRailWidth/);
});

test("R15 P4.15: connectors.in.js wires DynamicMcpBench with r15-mcp-tools & r15-mcp-call while preserving ORIGINAL anchors", () => {
  const connSrc = fs.readFileSync(path.join(HERE, "ui/connectors.in.js"), "utf8");
  assert.match(connSrc, /import .*DynamicMcpBench.*from ".\/sciauto-dynamic-mcp\.js"/);
  assert.match(connSrc, /el\(DynamicMcpBench,/);
  const bench = fs.readFileSync(path.join(HERE, "ui/dynamic-mcp.js"), "utf8");
  assert.match(bench, /r15-mcp-tools/);
  assert.match(bench, /r15-mcp-call/);
  assert.match(connSrc, /\/\* ORIGINAL_PARTS \*\//);
  assert.match(connSrc, /\/\* ORIGINAL_DIRECTORY \*\//);
});

test("R15 P4.16: subagents.in.js wires parameterized Slurm (allowMixed, GPUs, walltime, script) and >8 lane expand while preserving ORIGINAL anchors", () => {
  const subSrc = fs.readFileSync(path.join(HERE, "ui/subagents.in.js"), "utf8");
  assert.match(subSrc, /r15-slurm-action/);
  assert.match(subSrc, /allowMixed/);
  assert.match(subSrc, /自定义 Slurm 作业脚本/);
  assert.match(fs.readFileSync(path.join(HERE,"open_shell/subagents-open.js"),"utf8"), /showAllLanes/);
  assert.match(subSrc, /\/\* ORIGINAL_COMPONENTS \*\//);
  assert.match(subSrc, /\/\* ORIGINAL_DIRECTORY \*\//);
});

test("R15 P4.17: images.in.js & local_assets.py wire dynamic provider model label, quality selector, and sciauto-event-stream.js bundle", () => {
  const imgSrc = fs.readFileSync(path.join(HERE, "ui/images.in.js"), "utf8");
  assert.match(imgSrc, /providerStatus\?\.model/);
  assert.match(imgSrc, /set-quality/);
  assert.match(imgSrc, /\/\* ORIGINAL_EMPTY \*\//);
  assert.match(imgSrc, /\/\* ORIGINAL_TEMPLATE_DIALOG \*\//);

  const assetsSrc = fs.readFileSync(path.join(HERE, "legacy_assets.py"), "utf8");
  assert.match(assetsSrc, /sciauto-event-stream\.js/);
});

test("R15 P4.18: Live backend /local/events SSE auth & revision push, r15-bootstrap registries, and set-quality round-trip", () => {
  const pyCode = [
    "import json, sys, tempfile, threading, urllib.request, urllib.error",
    "from pathlib import Path",
    "root = Path(sys.argv[1])",
    "sys.path[:0] = [str(root), str(root / 'frontend')]",
    "import local_server",
    "from local_backend import Library",
    "with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as www:",
    "    (Path(www) / 'index.html').write_text('<!doctype html>', encoding='utf-8')",
    "    lib = Library(Path(tmp), [])",
    "    proj = lib.create('R15SSE')",
    "    srv, url = local_server.server_for(Path(www), lib, port=0)",
    "    t = threading.Thread(target=srv.serve_forever, daemon=True)",
    "    t.start()",
    "    try:",
    "        host = f'127.0.0.1:{srv.server_port}'",
    "        token = url.split('#', 1)[1]",
    "        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))",
    "        try:",
    "            opener.open(urllib.request.Request(f'http://{host}/local/events?once=1', headers={'Host': host}), timeout=5)",
    "            raise AssertionError('Expected 403')",
    "        except urllib.error.HTTPError as e:",
    "            assert e.code == 403",
    "        cur_ver = lib.project_instructions(proj['id'])['version']",
    "        lib.save_project_instructions(proj['id'], cur_ver, 'SI units')",
    "        req = urllib.request.Request(f'http://{host}/local/events?cursor=0&once=1&timeout=0.5', headers={'Host': host, 'Authorization': 'Bearer ' + token})",
    "        body = opener.open(req, timeout=5).read().decode('utf-8')",
    "        assert 'event: revision' in body and '\"topic\":\"rail\"' in body",
    "        boot = lib.lab_resources(proj['id'], 'r15-bootstrap', {})",
    "        assert boot['scientificFormatRegistry']['extensions']['.cif'] == 'molecule'",
    "        assert boot['scientificFormatRegistry']['extensions']['.mmcif'] == 'molecule'",
    "        assert 'sciauto_activate_toolpack' in boot['toolUiDescriptors']",
    "        q_res = lib.image_provider('set-quality', {'quality': 'high'})",
    "        assert q_res['quality'] == 'high'",
    "        assert boot['quotaCatalog']['a6apiCount'] == 0",
    "        print('OK')",
    "    finally:",
    "        srv.shutdown()",
    "        srv.server_close()",
  ].join("\n");
  const res = spawnSync(PY_EXE, ["-c", pyCode, REPO_ROOT], { encoding: "utf8", timeout: 30000 });
  assert.equal(res.status, 0, `Python SSE test failed: ${res.stderr || res.stdout}`);
  assert.match(res.stdout, /OK/);
});
