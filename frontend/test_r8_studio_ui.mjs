import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));

test("R8 StudioWorkspace defines 5 tabs including 驾驭与契约, mounts ScientificFileViewer, and routes deep science & harness intents", () => {
  const studioCode = fs.readFileSync(path.join(HERE, "ui/studio-workspace.js"), "utf8");
  assert.match(studioCode, /id:\s*"harness",\s*label:\s*"驾驭与契约"/);
  assert.match(studioCode, /sciauto-science-viewers\.js/);
  assert.match(studioCode, /sciauto-harness-board\.js/);
  assert.match(studioCode, /ScientificFileViewer/);
  assert.match(studioCode, /HarnessBoard/);
});

test("R8 HarnessBoard, Conversation, App, SessionMenu, Laboratory, and local_assets wire thinking, telemetry, catalogue-backed reviewer badge, Paper2Agent, and 8-category viewers", () => {
  const harnessBoard = fs.readFileSync(path.join(HERE, "ui/harness-board.js"), "utf8");
  assert.match(harnessBoard, /批准执行/);
  assert.match(harnessBoard, /ResearchFlow/);
  assert.match(harnessBoard, /evidence\.v2\.zip|repro-bundle/);
  assert.match(harnessBoard, /pptx/);
  assert.match(harnessBoard, /patent/);

  const appCode = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  assert.match(appCode, /sciauto_delegate_parallel/);
  assert.match(appCode, /sciauto_paper2agent/);
  assert.match(appCode, /sciauto_slurm_job/);
  assert.match(appCode, /推理思考过程|data-thinking-block/);

  const convCode = fs.readFileSync(path.join(HERE, "ui/conversation.js"), "utf8");
  assert.match(convCode, /chat\.catalog\.reviewerModel/);
  assert.match(convCode, /Token/i);

  const sessionMenu = fs.readFileSync(path.join(HERE, "ui/session-menu.in.js"), "utf8");
  assert.doesNotMatch(sessionMenu, /\["cluster",\s*"集群",\s*true\]/, "Cluster mode must be unlocked in R8 SessionMenu");

  const assetsPy = fs.readFileSync(path.join(HERE, "legacy_assets.py"), "utf8");
  assert.match(assetsPy, /sciauto-science-viewers\.js/);
  assert.match(assetsPy, /sciauto-harness-board\.js/);
});

test("R8 StudioWorkspace exports 5 R8_STUDIO_TABS while preserving 4-tab STUDIO_TABS baseline and routes harness & MRC intents", async () => {
  const { registerHooks } = await import("node:module");
  globalThis.r8React = {
    createElement: (type, props, ...children) => ({ type, props: props || {}, children }),
    useState: (init) => [typeof init === "function" ? init() : init, () => {}],
    useEffect: () => {},
    useCallback: (fn) => fn,
    useRef: (init = null) => ({ current: init }),
    Fragment: "Fragment",
  };
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if(specifier==="./sciauto-quota-observation.js")return next("./quota-observation.js", context);
      if (specifier === "./sciauto-subagents.js" && context.parentURL?.includes("studio-workspace.js")) {
        return {url:"data:text/javascript,export const SubagentSwimlanesPanel=()=>null",shortCircuit:true};
      }
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.startsWith("./") && !specifier.endsWith("studio-workspace.js")) {
        let stub;
        if (specifier.includes("jsx-runtime")) {
          stub = "export const n=()=>globalThis.r8React;";
        } else if (specifier.endsWith("sciauto-science-viewers.js")) {
          stub = "export const ScientificFileViewer='ScientificFileViewerStub'; export const isScientificPreviewFile=(s)=>/\\.(mrc|pdb|xlsx|drawio)$/i.test(String(s||''));";
        } else if (specifier.endsWith("sciauto-icons.js")) {
          stub = "const S=()=>null; export const GitBranchSvg=S, DiffSvg=S, EyeSvg=S, HistorySvg=S, EditPenSvg=S, TerminalSvg=S, CodeSvg=S, SlidersSvg=S, ShieldCheckSvg=S;";
        } else {
          stub = "export const t='Root', r='List', i='Trigger', n='Content', ResearchDesk='Desk', NotebookPanel='NB', DataFigures='DF', AnalysisTool='AT', CleanHistory='CH', FileTabs='FT', FileChangeCard='FC', EditRounds='ER', Replay='RP', GitPanel='GP', Reply='Reply', useRead=()=>({data:null}); export default 'Stub';";
        }
        return { url: "data:text/javascript," + encodeURIComponent(stub), shortCircuit: true };
      }
      return next(specifier, context);
    },
  });
  let studio;
  try {
    studio = await import("./ui/studio-workspace.js");
  } finally {
    hooks.deregister();
  }
  assert.equal(studio.STUDIO_TABS.length, 4);
  assert.equal(studio.R8_STUDIO_TABS.length, 5);
  assert.equal(studio.R8_STUDIO_TABS[4].id, "harness");
  assert.equal(studio.resolveStudioIntent({ kind: "tool", toolName: "sciauto_paper2agent" }, 1).tab, "harness");
  const mrcIntent = studio.resolveStudioIntent({ kind: "attachment", name: "ribosome_map.mrc" }, 2);
  assert.equal(mrcIntent.tab, "changes");
  assert.equal(mrcIntent.subview, "preview");

  function collectTypes(node, acc = []) {
    if (!node || typeof node !== "object") return acc;
    if (Array.isArray(node)) {
      for (const c of node) collectTypes(c, acc);
      return acc;
    }
    acc.push(node);
    if (typeof node.type === "function") {
      collectTypes(node.type({ ...(node.props || {}), children: node.children }), acc);
    } else if (Array.isArray(node.children)) {
      collectTypes(node.children, acc);
    }
    return acc;
  }

  // Uploaded scientific attachment (has non-empty text summary, no edit-round sha) MUST mount ScientificFileViewer!
  const treeUploaded = studio.StudioWorkspace({
    open: true,
    activeTab: "changes",
    intent: { tab: "changes", subview: "preview", seq: 1 },
    project: { id: "p1", role: "owner", title: "测试工程" },
    session: { id: "c1", project: "p1", messages: [], fileChanges: [] },
    preview: {
      tabs: [
        {
          id: "0-0",
          name: "cryoem_stem_map.mrc",
          path: "cryoem_stem_map.mrc",
          text: "[工程内路径: uploads/9a9c7510-cryoem_stem_map.mrc | 类型: binary]",
        },
      ],
      active: "0-0",
      open: () => {},
      close: () => {},
      keep: () => {},
      activate: () => {},
    },
    request: async () => ({}),
    onTabChange: () => {},
    onClose: () => {},
    onWidthChange: () => {},
    onRefresh: async () => {},
  });
  const nodesUploaded = collectTypes(treeUploaded);
  assert.equal(
    nodesUploaded.some((n) => n.type === "ScientificFileViewerStub"),
    true,
    "Uploaded scientific file with text metadata must route to ScientificFileViewer",
  );

  // Edit-round snapshot (has sha) must still render <pre data-snapshot-sha=...>
  const treeSnapshot = studio.StudioWorkspace({
    open: true,
    activeTab: "changes",
    intent: { tab: "changes", subview: "preview", seq: 2 },
    project: { id: "p1", role: "owner", title: "测试工程" },
    session: { id: "c1", project: "p1", messages: [], fileChanges: [] },
    preview: {
      tabs: [{ id: "ev-before", name: "diagram.drawio", text: "<mxGraphModel/>", sha: "deadbeef" }],
      active: "ev-before",
      open: () => {},
      close: () => {},
      keep: () => {},
      activate: () => {},
    },
    request: async () => ({}),
    onTabChange: () => {},
    onClose: () => {},
    onWidthChange: () => {},
    onRefresh: async () => {},
  });
  const nodesSnap = collectTypes(treeSnapshot);
  assert.equal(nodesSnap.some((n) => n.type === "pre" && n.props?.["data-snapshot-sha"] === "deadbeef"), true);
});

test("generated placeholder effect tolerates teardown and updates only a live changed placeholder",
  {skip: !process.env.SCIAUTO_TEST_RENDERER}, () => {
    const editor = fs.readFileSync(path.join(process.env.SCIAUTO_TEST_RENDERER, "sciauto-editor.js"), "utf8");
    const start = editor.lastIndexOf("(0, D.useEffect)(() => {", editor.indexOf("extensionManager?.extensions.find("));
    const end = editor.indexOf("}, [g, t])", start);
    assert.ok(start >= 0 && end > start);
    const invoke = new Function("g", "t", "D", editor.slice(start, end + "}, [g, t])".length));
    const hooks = {useEffect: action => action()};
    const placeholder = {name:"placeholder", options:{placeholder:"old"}};
    let dispatched = 0;
    const live = {extensionManager:{extensions:[placeholder]}, state:{tr:"transaction"},
      view:{dispatch(tr){assert.equal(tr,"transaction"); dispatched++;}}};
    invoke(live, "new", hooks);
    invoke(live, "new", hooks);
    invoke({extensionManager:null}, "other", hooks);
    assert.equal(placeholder.options.placeholder, "new");
    assert.equal(dispatched, 1);
});

test("conversation token text distinguishes missing, reported zero and partial rounds", () => {
  const source = fs.readFileSync(path.join(HERE,"ui/conversation.js"),"utf8");
  const fn = source.slice(source.indexOf("function reportedTokens("),source.indexOf("export function ChatComposer("));
  const display = new Function(fn+"return reportedTokens;")();
  assert.match(display({rounds:0}), /尚未观测/);
  assert.match(display({rounds:1,inputReportedRounds:1,outputReportedRounds:1,totalTokens:0,inputTokens:0,outputTokens:0}),
    /合计 0（输入 0，输出 0）/);
  assert.match(display({rounds:2,inputReportedRounds:1,outputReportedRounds:0,incompleteUsageRounds:2,totalTokens:17,inputTokens:17}),
    /输入 17，输出 未报告，2 轮报告不完整/);
});
