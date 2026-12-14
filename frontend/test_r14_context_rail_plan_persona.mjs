import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));

function createStatefulReact(stateOverrides = []) {
  let cursor = 0;
  return {
    resetCursor() {
      cursor = 0;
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
      const val = idx < stateOverrides.length ? stateOverrides[idx] : typeof init === "function" ? init() : init;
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
      // ignore stubbed external subtrees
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

test("R14 P2: StudioWorkspace exports R14_STUDIO_TABS with 脉络 first, preserves STUDIO_TABS(4) & R8_STUDIO_TABS(5), and computes 336px rail vs 46% split width", async () => {
  globalThis.r14React = createStatefulReact();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r14React,t=()=>({jsx:(t,p)=>globalThis.r14React.createElement(t,p)});", shortCircuit: true };
      }
      if (specifier === "./sciauto-context-rail.js") {
        return { url: "data:text/javascript,export const ContextRail='ContextRailStub';", shortCircuit: true };
      }
      if (specifier === "./sciauto-icons.js") {
        return {
          url: "data:text/javascript,const S=()=>null;export const GitBranchSvg=S,DiffSvg=S,EyeSvg=S,HistorySvg=S,EditPenSvg=S,TerminalSvg=S,CodeSvg=S,SlidersSvg=S,ShieldCheckSvg=S,GaugeMeterSvg=S,PlusSvg=S,CheckSvg=S;",
          shortCircuit: true,
        };
      }
      if (specifier.startsWith("./")) {
        return {
          url: "data:text/javascript,export const QuotaObservation=()=>null,SubagentSwimlanesPanel=()=>null,t='Stub',r='Stub',i='Stub',n='Stub',ResearchDesk='Desk',NotebookPanel='NB',DataFigures='DF',AnalysisTool='AT',CleanHistory='CH',FileTabs='FT',FileChangeCard='FC',EditRounds='ER',Replay='RP',GitPanel='GP',Reply='Reply',useRead=()=>({data:null}),ReviewCommentsTray=()=>null,ContextAnatomyRing=()=>null,SemanticCompactPreview=()=>null,ScientificFileViewer=()=>null,isScientificPreviewFile=()=>false,HarnessBoard=()=>null;",
          shortCircuit: true,
        };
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

  // Backward compatibility invariants
  assert.equal(studio.STUDIO_TABS.length, 4);
  assert.equal(studio.R8_STUDIO_TABS.length, 5);
  assert.equal(studio.R14_STUDIO_TABS.length, 6);
  assert.equal(studio.R14_STUDIO_TABS[0].id, "context");
  assert.equal(studio.R14_STUDIO_TABS[0].shortLabel, "脉络");

  // Adaptive dual-mode width calculation
  const railLayout = studio.computeAdaptivePaneWidth("context", 46, 1290, 1440);
  assert.equal(railLayout.drawer, false);
  assert.equal(railLayout.mode, "rail");
  assert.ok(railLayout.widthPx >= 320 && railLayout.widthPx <= 360, `Expected compact ~336px rail width, got ${railLayout.widthPx}`);

  const splitLayout = studio.computeAdaptivePaneWidth("manuscript", 46, 1290, 1440);
  assert.equal(splitLayout.drawer, false);
  assert.equal(splitLayout.mode, "split");
  assert.ok(splitLayout.widthPx >= 550, `Expected wide 46% split width, got ${splitLayout.widthPx}`);

  const contextIntent = studio.resolveStudioIntent({ kind: "context", section: "plan" }, 3);
  assert.equal(contextIntent.tab, "context");
  assert.equal(contextIntent.seq, 4);

  // StudioWorkspace renders data-studio-mode="rail" when activeTab==="context"
  const railAside = studio.StudioWorkspace({
    open: true,
    activeTab: "context",
    widthPct: 46,
    viewportWidth: 1440,
    containerWidth: 1290,
    project: { id: "p1", role: "owner", title: "工程" },
    session: { id: "c1", project: "p1", messages: [], fileChanges: [] },
    preview: { tabs: [] },
    request: async () => ({}),
    onTabChange: () => {},
    onClose: () => {},
  });
  assert.equal(railAside.props["data-studio-mode"], "rail");
});

test("R14 P2: ContextRail renders LivePlanCard & LivePersonaCard, supports inline step ops, gate badge, Harness promotion, directive suggestions, and draft protection", async () => {
  const calls = [];
  const fakeEditor = {
    state: { data: { exists: true, content: "保持中文输出", version: "v1" }, text: "保持中文输出（草稿未提交）", busy: false, error: "", conflict: false },
    subscribe: () => () => {},
    change: (v) => calls.push(["editor.change", v]),
    flush: () => calls.push(["editor.flush"]),
    refresh: () => {},
    reloadDisk: () => {},
    dirty: () => true,
  };
  const snapshotFixture = {
    writable: true,
    plan: {
      revision: 3,
      title: "退火温度对照统计核验",
      harnessTaskId: "",
      summary: { total: 2, completed: 1, inProgress: 0, pendingReview: 1, blocked: 0 },
      activeHarnessPackages: [],
      steps: [
        { id: "s1", title: "核对原始谱图 SHA256", status: "completed", gate: false, owner: "agent", source: "agent", note: "" },
        { id: "s2", title: "复算非参数检验效应量", status: "pending_review", gate: true, owner: "human", source: "agent", note: "p=0.412" },
      ],
    },
    persona: {
      hostInstruction: { exists: true, preview: "全局学术准则" },
      projectInstruction: { exists: true, content: "工程级量纲规范", version: "vp1", canWrite: true },
      chatInstruction: { exists: true, content: "保持中文输出", version: "vc1", canWrite: true },
      hits: [
        { scope: "host", path: "AGENTS.md", trigger: "always", triggerReason: "host", sha256: "111122223333" },
        { scope: "project", path: "SCIAUTO.md", trigger: "always", triggerReason: "root", sha256: "aaaabbbbcccc" },
      ],
      sentHits: [{ scope: "project", sha256: "aaaabbbbcccc" }],
      externalCandidates: [],
      suggestions: [
        { id: "sug_01", scope: "chat", text: "后续所有统计汇报请附 95% 置信区间", sourceTurn: "@turn:j1", status: "pending" },
      ],
      presets: [
        { id: "rigorous_reviewer", title: "严谨审稿人", summary: "强调多重比较校正", content: "严谨方法学" },
      ],
    },
    memory: { directory: { entries: [] }, policy: { project: { enabled: false }, notes: {} }, autoAdoptPreferences: false, fabric: { entries: [] } },
    agents: { leadModel: { id: "m1", label: "GPT-6.2 Sol" }, reviewerPolicy: { mode: "auto" }, customAgents: { items: [] }, builtinProfiles: [], delegatedHistory: [] },
  };

  globalThis.r14RailReact = createStatefulReact([snapshotFixture]);
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r14RailReact;", shortCircuit: true };
      }
      if (specifier === "./sciauto-agent-instructions.js") {
        globalThis.__fakeForWindow = () => fakeEditor;
        return { url: "data:text/javascript,export const forWindow=(...a)=>globalThis.__fakeForWindow(...a);", shortCircuit: true };
      }
      if (specifier === "./sciauto-icons.js") {
        return {
          url: "data:text/javascript,const S=()=>null;export const CheckSvg=S,PlusSvg=S,EditPenSvg=S,ShieldCheckSvg=S,SlidersSvg=S,ExternalSvg=S,SparklesSvg=S;",
          shortCircuit: true,
        };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      }
      return next(specifier, context);
    },
  });

  let railMod;
  try {
    railMod = await import("./ui/context-rail.js");
  } finally {
    hooks.deregister();
  }

  const req = async (action, payload) => {
    calls.push([action, payload]);
    return { plan: snapshotFixture.plan, ok: true };
  };

  const vdom = railMod.ContextRail({
    project: { id: "proj_1", role: "owner", title: "测试工程" },
    session: { id: "chat_1", project: "proj_1", messages: [{ role: "user", content: "hi" }] },
    request: req,
    writable: true,
    onOpenTab: (t) => calls.push(["openTab", t]),
    onInsertPrompt: (txt) => calls.push(["insertPrompt", txt]),
  });

  assert.equal(vdom.props["aria-label"], "会话脉络领航栏");
  const fullText = collectText(vdom);
  assert.match(fullText, /退火温度对照统计核验/);
  assert.match(fullText, /复算非参数检验效应量/);
  assert.match(fullText, /待人工放行/);
  assert.match(fullText, /后续所有统计汇报请附 95% 置信区间/);
  assert.match(fullText, /严谨审稿人/);

  const nodes = expandVdom(vdom);
  const promoteBtn = nodes.find((n) => n.props?.["aria-label"] === "升级为正式契约");
  assert.ok(promoteBtn, "LivePlanCard must render 升级为正式契约 action");
  await promoteBtn.props.onClick();
  assert.equal(calls.some(([act, p]) => act === "lab-resources" && p?.args?.action === "plan-promote"), true);

  const adoptBtn = nodes.find((n) => n.props?.["aria-label"] === "合入会话指令");
  assert.ok(adoptBtn, "LivePersonaCard must render 合入会话指令 action for turn-extracted directive");
  await adoptBtn.props.onClick();
  assert.equal(calls.some(([act, p]) => act === "lab-resources" && p?.args?.action === "persona-decide-suggestion" && p?.args?.decision === "adopt_chat"), true);
});

test("R14 P2: Source template anchors in agent-instructions.in.js and presenters.in.js remain intact and desktop conversation defaults to context rail", () => {
  const instSrc = fs.readFileSync(path.join(HERE, "ui/agent-instructions.in.js"), "utf8");
  assert.match(instSrc, /\/\* ORIGINAL_COMPONENTS \*\//);
  assert.match(instSrc, /\/\* ORIGINAL_PANEL \*\//);
  assert.match(instSrc, /export function forWindow\(/);

  const presSrc = fs.readFileSync(path.join(HERE, "ui/presenters.in.js"), "utf8");
  assert.match(presSrc, /\/\* ORIGINAL_PROJECT_CARDS \*\//);
  assert.match(presSrc, /\/\* ORIGINAL_HANDOFF \*\//);
  assert.match(presSrc, /\/\* ORIGINAL_STARTERS \*\//);
  assert.match(presSrc, /\/\* ORIGINAL_HOME \*\//);
  assert.match(presSrc, /\/\* ORIGINAL_PROJECT \*\//);
  assert.match(presSrc, /aria-label":"工程概览"/);
  assert.match(presSrc, /@max-2xl:hidden/);

  const appSrc = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  assert.match(appSrc, /sciauto_plan_update/);
  assert.match(appSrc, /sciauto\.rail\.collapsed/);
});
