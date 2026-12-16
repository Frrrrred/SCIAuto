import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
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
    lazy(loader) {
      return { $$lazy: loader };
    },
    Suspense: "Suspense",
    Component: class {
      constructor(props) {
        this.props = props;
      }
    },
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

test("R16 P4.01: Backend process_monitor (6 pools + /doctor), academic_closures (7 closures), ub AST mutation probe, and Library r16 ops", () => {
  const pyCode = [
    "import json, sys, tempfile",
    "from pathlib import Path",
    "root = Path(sys.argv[1])",
    "sys.path[:0] = [str(root), str(root / 'frontend')]",
    "from workbench import process_monitor, academic_closures, ub_quality_and_memory, agent_tools",
    "from local_backend import Library",
    "with tempfile.TemporaryDirectory() as tmp:",
    "    lib = Library(Path(tmp), [])",
    "    proj = lib.create('R16P4Lab')",
    "    pid = proj['id']",
    "    ws = Path(proj['workdir'])",
    "    # 1. Process monitor + /doctor",
    "    mon = lib.lab_resources(pid, 'r16-process-monitor', {'action': 'snapshot'})",
    "    expected_pools = {'turnsAndDags','subagentSwimlanes','jupyterKernels','terminals','remoteVnc','mcpPools'}",
    "    assert expected_pools.issubset(set(mon['pools'].keys())), mon['pools'].keys()",
    "    doc = lib.lab_resources(pid, 'r16-doctor', {})",
    "    assert doc['ok'] == (next(c for c in doc['checks'] if c['id']=='gateway')['status']=='ok') and doc['a6apiCount']==0",
    "    assert {'gateway','python','docker','tex_typst'}.issubset({c['id'] for c in doc['checks']})",
    "    # 2. Academic closures (7 capabilities)",
    "    (ws / 'draft.md').write_text('Based on conversation://123 and Step 2: TODO plan, p = 0.012 [Smith2024]. Furthermore, it is important to note that this delves into key insights.', encoding='utf-8')",
    "    reb = lib.lab_resources(pid, 'r16-academic', {'action': 'rebuttal', 'comments': 'Reviewer 1: Why sample size n=24?\\nReviewer 2: Add ablation table.', 'evidence': 'Power=0.86 at alpha=0.05 (stats.py:L18)'})",
    "    assert reb['ok'] and 'Reviewer 1' in reb['markdown'] and len(reb['items']) >= 2",
    "    repro = lib.lab_resources(pid, 'r16-academic', {'action': 'rigor-repro', 'targetCommand': 'python eval.py'})",
    "    manifest = json.loads((ws / repro['directory'] / 'MANIFEST_SHA256.json').read_text(encoding='utf8'))['files']",
    "    assert {'REPRO_SUMMARY.md','METRIC_EVIDENCE.json'} <= manifest.keys() and repro['resultMatch'] is False",
    "    assert {Path(p).name for p in repro['files']} == set(manifest) | {'MANIFEST_SHA256.json'}",
    "    import hashlib",
    "    assert all(hashlib.sha256((ws / repro['directory'] / p).read_bytes()).hexdigest() == sha for p,sha in manifest.items())",
    "    cot = lib.lab_resources(pid, 'r16-academic', {'action': 'clean-cot', 'path': 'draft.md', 'apply': False})",
    "    assert cot['ok'] and cot['removedCount'] >= 1 and 'conversation://' not in cot['cleanedText']",
    "    pre = lib.lab_resources(pid, 'r16-academic', {'action': 'humanize', 'path': 'draft.md', 'lang': 'en'})",
    "    hum = lib.lab_resources(pid, 'r16-academic', {'action': 'humanize', 'path': 'draft.md', 'lang': 'en', 'apply': True, 'preview': pre['preview']})",
    "    assert hum['ok'] and '0.012' in hum['revisedText'] and '[Smith2024]' in hum['revisedText'] and hum['applied'] is True",
    "    sched = lib.lab_resources(pid, 'r16-academic', {'action': 'submission-plan', 'deadline': '2027-03-15', 'gpuHours': 48, 'teamSize': 2})",
    "    assert sched['ok'] and len(sched['milestones']) >= 4",
    "    pcard = lib.lab_resources(pid, 'r16-academic', {'action': 'paper-card', 'title': 'CryoDRGN', 'claims': ['Continuous heterogeneity'], 'scholars': ['Zhong', 'Scheres']})",
    "    assert pcard['ok'] and 'CryoDRGN' in pcard['markdown'] and len(pcard['scholarComparison']) == 2",
    "    quiz = lib.lab_resources(pid, 'r16-academic', {'action': 'feynman-quiz', 'topic': 'Bayesian FDR', 'userExplanation': 'Controls expected false discovery proportion'})",
    "    assert quiz['ok'] and len(quiz['steps']) == 10",
    "    # 3. UB AST operator mutation probe",
    "    (ws / 'calc.py').write_text('def add_pos(a, b):\\n    if a > 0:\\n        return a + b\\n    return 0\\n', encoding='utf-8')",
    "    ctx = agent_tools.ToolContext(project_path=ws, chat_id='c1', job_id='1'*32)",
    "    qg = ub_quality_and_memory._tool_quality_gate(ctx, {'path': 'calc.py', 'include_mutations': True})",
    "    assert qg['ok'] and len(qg.get('mutationCandidates', [])) >= 2",
    "    # 4. Project clone & permanent chat/project delete + @mentions + permission preset + Vibe scaffold",
    "    chat = lib.new_chat(pid)",
    "    p_preset = lib.lab_resources(pid, 'r16-permission-preset', {'chat': chat['id'], 'preset': 'auto_edit', 'expected':lib.conversation(pid,chat['id'])['toolPermissions']['policyVersion']})",
    "    assert p_preset['preset'] == 'auto_edit'",
    "    scaf = lib.lab_resources(pid, 'r16-handoff', {'action': 'vibe-scaffold', 'topic': '4D-STEM Phase'})",
    "    assert scaf['ok'] and (ws / 'AGENTS.md').is_file() and (ws / 'docs/HANDOFF.md').is_file()",
    "    mentions = lib.lab_resources(pid, 'r16-mentions', {'chat': chat['id'], 'scope': 'file', 'query': 'calc'})",
    "    assert any(it['path'] == 'calc.py' for it in mentions['items'])",
    "    cloned = lib.clone_project(pid, 'R16P4Clone')",
    "    assert cloned['title'] == 'R16P4Clone'",
    "    del_chat = lib.delete_task(pid, chat['id'])",
    "    assert del_chat['deleted'] is True",
    "    del_proj = lib.delete_project(cloned['id'], 'R16P4Clone')",
    "    assert del_proj['deleted'] is True",
    "    print('R16_P4_PY_OK')",
  ].join("\n");
  const res = spawnSync(PY_EXE, ["-c", pyCode, REPO_ROOT], { encoding: "utf8", timeout: 30000 });
  assert.equal(res.status, 0, res.stderr || res.stdout);
  assert.match(res.stdout, /R16_P4_PY_OK/);
});

test("R16 P4.02: 12 unified / slash commands, 6 @ mention scopes, read-only Plan Mode, KV-cache hint, and retired delegateMode prompt splitting", () => {
  const editorSrc = fs.readFileSync(path.join(HERE, "ui/editor.in.js"), "utf8");
  for (const cmd of ["plan", "goal", "btw", "compact", "handoff", "doctor", "terminal", "permissions", "vibe-init", "rebuttal", "humanize", "clear"]) {
    assert.match(editorSrc, new RegExp(`slug:\\s*["']${cmd}["']`), `editor.in.js must register /${cmd}`);
  }

  const homeSrc = fs.readFileSync(path.join(HERE, "ui/home.js"), "utf8");
  assert.doesNotMatch(homeSrc, /请按需调用 sciauto_delegate_subagent 拆分子任务/, "home.js must retire unconditional delegateMode prompt splitting");
  assert.doesNotMatch(homeSrc, /clusterPrompt|clusterMode/);
  assert.match(homeSrc, /r16-mentions/, "home.js must support @file/@folder/@memory/@agent/@turn fuzzy search");

  const convSrc = fs.readFileSync(path.join(HERE, "ui/conversation.js"), "utf8");
  assert.doesNotMatch(convSrc, /请按需调用 sciauto_delegate_subagent \/ sciauto_delegate_parallel 拆分子任务/, "conversation.js must retire unconditional delegateMode prompt splitting");
  assert.doesNotMatch(convSrc, /clusterPrompt|clusterMode/);

  const menuSrc = fs.readFileSync(path.join(HERE, "ui/session-menu.in.js"), "utf8");
  assert.match(menuSrc, /\["plan",\s*"只读规划/, "session-menu.in.js must offer native read-only Plan Mode");
  assert.match(menuSrc, /KV Cache|缓存前缀/, "session-menu.in.js must surface KV-cache impact advisory on mid-session model/effort switch");
});

test("R16 P4.03: ChatState unlocks mid-turn steering & agentWorkflow /goal, tool-permissions wires 3-tier presets, and app.js wires Proceed, ask_question, Step k/N focus, and Process.md banner", async () => {
  const chatMod = await import("./ui/chat-state.mjs?r16=1");
  const calls = [];
  const state = new chatMod.ChatState(
    { project: "p1", id: "c1", model: "m1", active: "sent", stopId: "job_live_1", options: { mode: "research", effort: "high" }, messages: [] },
    false,
    async (act, payload) => {
      calls.push([act, payload]);
      return { id: "c1", project: "p1", model: "m1", status: "done", items: [{ id: "m1", label: "Model 1" }], version: "v1" };
    },
    () => {},
    () => {},
  );
  state.catalog = { version: "v1", items: [{ id: "m1", label: "Model 1" }] };
  assert.equal(state.canSteerActive, true, "Active research turn with stopId must allow mid-turn composer steering");
  let cleared = false;
  await state.send("请改用 Mann-Whitney U 检验", () => {
    cleared = true;
  });
  assert.equal(cleared, true);
  assert.equal(calls.some(([a, p]) => a === "add-supplement" && p.job === "job_live_1" && p.text === "请改用 Mann-Whitney U 检验"), true);

  const permsSrc = fs.readFileSync(path.join(HERE, "ui/tool-permissions.in.js"), "utf8");
  assert.match(permsSrc, /r16-permission-preset/);
  assert.match(permsSrc, /auto_edit/);
  assert.match(permsSrc, /sandbox_auto/);

  const appSrc = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  assert.doesNotMatch(appSrc, /placeholder:"补充下一轮要求"/, "Secondary raw <input> supplement box must be retired in favor of main composer");
  assert.match(appSrc, /data-live-step-focus/, "app.js must render live Step k/N focus indicator during streaming");
  assert.match(appSrc, /data-plan-proceed-card/, "app.js must render inline Plan Mode Proceed card");
  assert.match(appSrc, /data-ask-question-card/, "app.js must render inline sciauto_ask_question card");
  assert.match(appSrc, /data-handoff-banner/, "app.js must render >=80% Process.md clean-window handoff banner");
});

test("R16 P4.04: New side-chat.js, dag-workflow.js, process-monitor.js, and terminal-drawer.js render VDOM cleanly and integrate into goals.js & harness-board.js", async () => {
  globalThis.r16React = createStatefulReact();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r16React;", shortCircuit: true };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      }
      if (specifier === "./sciauto-terminal.js") {
        return { url: "data:text/javascript,export const HostTerminal='HostTerminalStub';", shortCircuit: true };
      }
      if (specifier === "./sciauto-icons.js") {
        return { url: "data:text/javascript,const S=()=>null;export const TerminalSvg=S,ShieldCheckSvg=S,PlaySvg=S,StopSvg=S,RestartSvg=S,CheckSvg=S,PlusSvg=S,SparklesSvg=S;", shortCircuit: true };
      }
      return next(specifier, context);
    },
  });

  let sideMod, dagMod, procMod, termMod;
  try {
    sideMod = await import("./ui/side-chat.js");
    dagMod = await import("./ui/dag-workflow.js");
    procMod = await import("./ui/process-monitor.js");
    termMod = await import("./ui/terminal-drawer.js");
  } finally {
    hooks.deregister();
  }

  const sideVdom = sideMod.SideChatDrawer({ open: true, project: { id: "p1" }, session: { id: "c1", model: "m1" }, request: async () => ({}), onClose: () => {} });
  assert.equal(sideVdom.props["data-side-chat-drawer"], "true");

  const dagVdom = dagMod.DagTopologyGraph({
    topology: {
      nodes: [
        { id: "n1", title: "清洗谱图", status: "done", layer: 0, lane: 0, x: 24, y: 24 },
        { id: "n2", title: "并行拟合", status: "running", layer: 1, lane: 0, x: 240, y: 24 },
      ],
      edges: [{ from: "n1", to: "n2" }],
    },
    writable: true,
    onNodeAction: () => {},
  });
  const dagNodes = expandVdom(dagVdom);
  assert.equal(dagNodes.some((n) => n.type === "svg"), true, "DagTopologyGraph must render interactive <svg>");
  assert.match(collectText(dagVdom), /并行拟合/);

  globalThis.r16React.setOverrides([
    {
      pools: {
        turnsAndDags: [{ id: "j1", label: "主推理回合", status: "running" }],
        subagentSwimlanes: [],
        jupyterKernels: [],
        terminals: [],
        remoteVnc: [],
        mcpPools: [],
      },
      totalActive: 1,
    },
  ]);
  const procVdom = procMod.ProcessMonitorModal({ open: true, project: { id: "p1" }, request: async () => ({}), onClose: () => {}, onOpenSurface:()=>{} });
  assert.match(collectText(procVdom), /环境管理/);
  assert.doesNotMatch(collectText(procVdom), /Python 科研环境/);

  globalThis.r16React.setOverrides([]);
  const termVdom = termMod.TerminalDrawer({ open: true, heightPx: 260, request: async () => ({}), onToggle: () => {}, onHeightChange: () => {} });
  assert.equal(termVdom.props["data-terminal-drawer"], "true");

  const goalsSrc = fs.readFileSync(path.join(HERE, "ui/goals.js"), "utf8");
  assert.match(goalsSrc, /sciauto-dag-workflow\.js/);

  const harnessSrc = fs.readFileSync(path.join(HERE, "ui/harness-board.js"), "utf8");
  assert.doesNotMatch(harnessSrc, /setInterval\s*\(/, "harness-board.js must replace 800ms setInterval with SSE");
  assert.match(harnessSrc, /选择全周期科研契约模板/, "harness-board.js must consolidate 12 contract cards into template selector");
});

test("R16 P4.05: Studio 3-pill consolidation, 3D WebGL viewer toggle, diarization unlocked, SSE convergence, i18n, and local_assets.py bundle", () => {
  const studioSrc = fs.readFileSync(path.join(HERE, "ui/studio-workspace.js"), "utf8");
  assert.match(studioSrc, /版本与监督|监督与历史/, "ChangesTabBody consolidates primary pills cleanly");
  assert.match(studioSrc, /data-dictionary|CleanStart|启动数据清洗/, "NotebookTabBody exposes CleanStart and .sav dictionary entry");

  const viewersSrc = fs.readFileSync(path.join(HERE, "ui/science-viewers.js"), "utf8");
  assert.match(viewersSrc, /MoleculeViewer-CmnpWh9h\.js/);
  assert.match(viewersSrc, /VolumeViewer-C53yuTYk\.js/);
  assert.match(viewersSrc, /MeshViewer-BZ7Z3byB\.js/);

  const resSrc = fs.readFileSync(path.join(HERE, "ui/research.js"), "utf8");
  assert.doesNotMatch(resSrc, /entry==="software:faster-whisper"&&/, "research.js must unlock speaker diarization button by default");

  const compSrc = fs.readFileSync(path.join(HERE, "ui/completion.js"), "utf8");
  assert.match(compSrc, /subscribeEvents/, "completion.js subscribes to SSE instead of 650ms blind polling");

  const assetsSrc = ["local_assets.py", "legacy_assets.py"].map(file => fs.readFileSync(path.join(HERE, file), "utf8")).join("\n");
  for (const modName of ["sciauto-side-chat.js", "sciauto-dag-workflow.js", "sciauto-process-monitor.js", "sciauto-terminal-drawer.js"]) {
    assert.match(assetsSrc, new RegExp(modName.replace(".", "\\.")), `local_assets.py must bundle ${modName}`);
  }
  assert.match(assetsSrc, /SCIAUTO_DIST_DIR|SCIAUTO_RENDERER_DIR/, "local_assets.py must support prebuilt dist/ or SCIAUTO_RENDERER_DIR");
});
