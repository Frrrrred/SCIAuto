import assert from "node:assert/strict";
import test from "node:test";
import { registerHooks } from "node:module";
import { ChatState } from "./ui/chat-state.mjs";

function makeStatefulReact() {
  const states = [];
  const refs = [];
  const effects = [];
  let sIdx = 0;
  let rIdx = 0;
  return {
    reset() {
      states.length = 0;
      refs.length = 0;
      effects.length = 0;
      sIdx = 0;
      rIdx = 0;
    },
    beginRender() {
      sIdx = 0;
      rIdx = 0;
      effects.length = 0;
    },
    flushEffects() {
      for (const fn of effects.splice(0)) {
        fn();
      }
    },
    createElement(type, props, ...children) {
      const flat = children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false);
      return { type, props: props || {}, children: flat };
    },
    Fragment: "Fragment",
    createContext: () => ({ Provider: "Provider" }),
    lazy: () => () => null,
    Component: class {
      constructor(props) {
        this.props = props;
      }
    },
    useState(init) {
      const idx = sIdx++;
      if (!(idx in states)) {
        states[idx] = typeof init === "function" ? init() : init;
      }
      const set = (next) => {
        states[idx] = typeof next === "function" ? next(states[idx]) : next;
      };
      return [states[idx], set];
    },
    useReducer(reducer, init) {
      const idx = sIdx++;
      if (!(idx in states)) states[idx] = init;
      return [states[idx], (act) => (states[idx] = reducer(states[idx], act))];
    },
    useRef(init) {
      const idx = rIdx++;
      if (!(idx in refs)) refs[idx] = { current: init ?? null };
      return refs[idx];
    },
    useEffect(fn) {
      effects.push(fn);
    },
    useLayoutEffect() {},
    useCallback(fn) {
      return fn;
    },
    useMemo(fn) {
      return fn();
    },
  };
}

function walkVdom(node, out = []) {
  if (!node || typeof node !== "object") return out;
  if (Array.isArray(node)) {
    for (const item of node) walkVdom(item, out);
    return out;
  }
  out.push(node);
  if (typeof node.type === "function") {
    try {
      const sub = node.type({ ...(node.props || {}), children: node.children });
      walkVdom(sub, out);
    } catch {
      // ignore leaf stubs
    }
  }
  if (Array.isArray(node.children)) {
    for (const c of node.children) walkVdom(c, out);
  }
  return out;
}

function textOf(node) {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  return (node.children || []).map(textOf).join("");
}

test("05 & 17: HarnessBoard 3 research entrypoints and ChatState /goal share reviewer policy, dedup fingerprint, and 5-state blocking gate", async () => {
  const react = makeStatefulReact();
  globalThis.__dynReact = react;
  const storageMap = new Map();
  globalThis.sessionStorage = {
    getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => storageMap.set(k, String(v)),
    removeItem: (k) => storageMap.delete(k),
  };

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier === "./sciauto-chat-state.js") return next("./chat-state.mjs", context);
      if (specifier === "./sciauto-icons.js") return next("./icons.js", context);
      if (specifier.includes("jsx-runtime")) {
        return {
          url: "data:text/javascript,export const n=()=>globalThis.__dynReact,t=()=>({jsx:globalThis.__dynReact.createElement,jsxs:globalThis.__dynReact.createElement});",
          shortCircuit: true,
        };
      }
      const stub =
        "export const t='ButtonStub',MemberPicker='MemberPicker',subscribeEvents=()=>()=>{},DagTopologyGraph=()=>null;";
      return { url: "data:text/javascript," + encodeURIComponent(stub), shortCircuit: true };
    },
  });

  let boardMod;
  try {
    boardMod = await import("./ui/harness-board.js");
  } finally {
    hooks.deregister();
  }

  const goalPayloads = [];
  const request = async (route, args) => {
    if (route === "models") {
      return { items: [{ id: "m-main", label: "Main" }, { id: "m-rev", label: "Rev" }], version: "v1" };
    }
    if (route === "lab-resources" && args.op === "harness-list") {
      return { packages: [], contracts: [{ id: "hypothesis-mve", title: "假设检验", summary: "s" }], specialists: [] };
    }
    if (route === "start-goal") {
      goalPayloads.push(args);
      return { id: "g-" + goalPayloads.length, status: "accepted" };
    }
    if (route === "conversation") {
      return { id: "c1", project: "p1", model: "m-main", goals: [] };
    }
    return {};
  };

  const baseSession = {
    id: "c1",
    project: "p1",
    model: "m-main",
    reviewerPolicy: { mode: "model", model: "m-saved" },
    goals: [],
  };

  const renderBoard = (sessionOverride = baseSession, reviewerModeProp = undefined) => {
    react.beginRender();
    const tree = boardMod.HarnessBoard({
      project: { id: "p1" },
      session: sessionOverride,
      request,
      writable: true,
      reviewerMode: reviewerModeProp,
    });
    return walkVdom(tree);
  };

  let nodes = renderBoard();
  react.flushEffects();
  await new Promise((r) => setTimeout(r, 10));
  nodes = renderBoard();
  const goalInput = nodes.find((n) => n.props?.["aria-label"] === "本轮研究目标");
  const pathInput = nodes.find((n) => n.props?.["aria-label"] === "本轮科研输入");
  goalInput.props.onChange({ target: { value: "检验晶格畸变假设" } });
  pathInput.props.onChange({ target: { value: "data/sample.csv" } });

  // Test all 4 reviewer modes across Composer ChatState AND all 3 HarnessBoard buttons
  for (const [modeChoice, expectedReviewer] of [
    ["inherit", undefined],
    ["off", { mode: "off" }],
    ["m-rev", { mode: "model", model: "m-rev" }],
    ["auto", { mode: "auto" }],
  ]) {
    if (modeChoice === "inherit") storageMap.delete("sciauto.reviewer.p1.c1");
    else storageMap.set("sciauto.reviewer.p1.c1", modeChoice);

    const cs = new ChatState({ ...baseSession }, false, request, () => {}, () => {});
    await cs.models();
    if (modeChoice !== "inherit") cs.reviewerMode = modeChoice;
    await cs.send("/goal 检验晶格畸变假设", () => {}, []);
    const composerSent = goalPayloads.at(-1);
    assert.deepEqual(composerSent.reviewer, expectedReviewer, `Composer reviewer mismatch for ${modeChoice}`);

    for (const btnLabel of ["启动选题反证与 MVE", "五位专家并发审查", "启动 hypothesis-mve 科研契约"]) {
      nodes = renderBoard(baseSession, modeChoice === "inherit" ? null : modeChoice);
      const btn = nodes.find((n) => n.props?.["aria-label"] === btnLabel);
      assert.ok(btn, `Missing button ${btnLabel}`);
      assert.equal(Boolean(btn.props.disabled), false, `${btnLabel} should be enabled`);
      await btn.props.onClick();
      const boardSent = goalPayloads.at(-1);
      assert.deepEqual(boardSent.reviewer, expectedReviewer, `${btnLabel} reviewer mismatch for ${modeChoice}`);
    }
  }

  // Verify changing reviewer policy rotates intent dedup ID even when network fails
  let failStart = true;
  const failReq = async (route, args) => {
    if (route === "models") return { items: [{ id: "m-main", label: "Main" }], version: "v1" };
    if (route === "start-goal") {
      goalPayloads.push(args);
      if (failStart) throw new Error("network interrupted");
      return { id: "g-ok", status: "accepted" };
    }
    return {};
  };
  const boardFail = (revMode) => {
    react.beginRender();
    return walkVdom(
      boardMod.HarnessBoard({
        project: { id: "p1" },
        session: baseSession,
        request: failReq,
        writable: true,
        reviewerMode: revMode,
      }),
    );
  };
  await boardFail("off").find((n) => n.props?.["aria-label"] === "启动选题反证与 MVE").props.onClick();
  const intentOff1 = goalPayloads.at(-1).intent;
  await boardFail("off").find((n) => n.props?.["aria-label"] === "启动选题反证与 MVE").props.onClick();
  const intentOff2 = goalPayloads.at(-1).intent;
  assert.equal(intentOff1, intentOff2, "Same policy retry must keep same intent");
  await boardFail("m-rev").find((n) => n.props?.["aria-label"] === "启动选题反证与 MVE").props.onClick();
  const intentRev = goalPayloads.at(-1).intent;
  assert.notEqual(intentOff1, intentRev, "Changing reviewer policy must generate a new intent");
  failStart = false;

  // Issue 17: Test all 5 goal states (ready, running, resume, unknown -> disabled + locate banner; complete -> enabled)
  for (const [st, shouldDisable] of [
    ["ready", true],
    ["running", true],
    ["resume", true],
    ["unknown", true],
    ["complete", false],
  ]) {
    const sess = {
      ...baseSession,
      goals: [{ id: "goal-" + st, objective: "已有研究", status: st, outputs: {} }],
    };
    const stNodes = renderBoard(sess, "auto");
    for (const btnLabel of ["启动选题反证与 MVE", "五位专家并发审查", "启动 hypothesis-mve 科研契约"]) {
      const b = stNodes.find((n) => n.props?.["aria-label"] === btnLabel);
      assert.equal(Boolean(b.props.disabled), shouldDisable, `Goal state ${st} button ${btnLabel} disabled mismatch`);
    }
    const blockerBanner = stNodes.find((n) => n.props?.["data-blocking-goal"] === "goal-" + st);
    assert.equal(Boolean(blockerBanner), shouldDisable, `Blocking goal locator banner mismatch for state=${st}`);
  }
});

test("15: TurnTool preserves sciauto_csv_summary figure and JSON buttons across empty, default, and extended descriptors", async () => {
  const react = makeStatefulReact();
  globalThis.__appReact = react;
  globalThis.location = new URL("http://127.0.0.1:56442/project/p1/chat/c1");
  globalThis.history = { state: null, replaceState() {}, pushState() {} };
  globalThis.window = {
    innerWidth: 1440,
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {},
  };
  globalThis.document = {
    documentElement: { lang: "zh-CN" },
    getElementById: () => ({}),
  };
  globalThis.BroadcastChannel = class {
    addEventListener() {}
    removeEventListener() {}
    postMessage() {}
  };
  globalThis.sciautoText = (s) => s;

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return {
          url: "data:text/javascript,export const n=()=>globalThis.__appReact,t=()=>({jsx:globalThis.__appReact.createElement,jsxs:globalThis.__appReact.createElement});",
          shortCircuit: true,
        };
      }
      if (specifier === "./sciauto-react.js") {
        return { url: "data:text/javascript,export const createRoot=()=>({render(){}});", shortCircuit: true };
      }
      if (specifier === "./sciauto-actions.js") {
        return {
          url: "data:text/javascript,export const Actions='Actions',ToolCard=({label,children})=>globalThis.__appReact.createElement('section',{'data-tool-card':label},children);",
          shortCircuit: true,
        };
      }
      const exportsList = [
        "t",
        "n",
        "r",
        "s",
        "o",
        "p",
        "h",
        "g",
        "i",
        "a",
        "downloadFile",
        "PreferencesPanel",
        "Tickets",
        "useDesktop",
        "Completion",
        "Hosts",
        "HomeEditor",
        "draftTarget",
        "Workbench",
        "ChatComposer",
        "Reply",
        "LinkTransport",
        "Shell",
        "SearchDialog",
        "TaskEdit",
        "SessionTabs",
        "Archives",
        "AgentDialog",
        "ProjectSettings",
        "SubagentSwimlanesPanel",
        "ChatInstructions",
        "flushInstructions",
        "quitFromWindow",
        "StudioWorkspace",
        "StudioToggleBar",
        "CompactSources",
        "resolveStudioIntent",
        "subscribeEvents",
        "SideChatDrawer",
        "ProcessMonitorModal",
        "ProcessMonitorTrigger",
        "TerminalDrawer",
        "GitForkSvg",
        "BookSvg",
        "TerminalSvg",
        "ChartSvg",
        "DiffSvg",
        "ExternalSvg",
        "AttachmentFormatIcon",
        "PlusSvg",
        "MemberPicker",
        "GoalCard",
        "FileChangeCard",
        "EditFile",
        "ToolPermissions",
      ];
      const modSrc = exportsList.map((k) => `export const ${k} = ${JSON.stringify(k)};`).join("\n");
      return { url: "data:text/javascript," + encodeURIComponent(modSrc), shortCircuit: true };
    },
  });

  let appMod;
  try {
    appMod = await import("./ui/app.js");
  } finally {
    hooks.deregister();
  }
  assert.equal(typeof appMod.TurnTool, "function", "app.js should export TurnTool for direct verification");

  const defaultDescriptors = {
    sciauto_csv_summary: { label: "CSV 列统计与点图", studioTab: "figures", category: "figure" },
  };
  const extendedDescriptors = {
    ...defaultDescriptors,
    custom_lab_analyzer: { label: "扩展谱图分析器", studioTab: "notebook", category: "custom" },
  };

  for (const descMap of [{}, defaultDescriptors, extendedDescriptors]) {
    const openedFigures = [];
    const openedFiles = [];
    for (const figId of ["job-A", "job-B"]) {
      react.beginRender();
      const vdom = appMod.TurnTool({
        tool: {
          name: "sciauto_csv_summary",
          value: JSON.stringify({
            attachment: `${figId}.csv`,
            column: "intensity",
            rows: 10,
            sum: "55",
            mean: "5.5",
            min: "1",
            max: "10",
            figure: figId,
          }),
        },
        project: "p1",
        chat: "c1",
        job: "j-" + figId,
        toolDescriptors: descMap,
        open: (f) => openedFiles.push(f),
        openStudio: (payload) => openedFigures.push(payload),
      });
      const all = walkVdom(vdom);
      const figBtn = all.find((n) => typeof n.props?.onClick === "function" && textOf(n) === "打开图表");
      const jsonBtn = all.find((n) => typeof n.props?.onClick === "function" && textOf(n) === "查看计算记录");
      assert.ok(figBtn, `CSV card missing 打开图表 button under descriptors=${Object.keys(descMap).join(",")}`);
      assert.ok(jsonBtn, `CSV card missing 查看计算记录 button under descriptors=${Object.keys(descMap).join(",")}`);
      figBtn.props.onClick();
      jsonBtn.props.onClick();
    }
    assert.deepEqual(openedFigures, [
      { kind: "figure", figureId: "job-A" },
      { kind: "figure", figureId: "job-B" },
    ]);
    assert.deepEqual(
      openedFiles.map((f) => f.id),
      ["job-A-data", "job-B-data"],
    );
  }

  // Ordinary custom descriptor tool still works
  const studioCalls = [];
  react.beginRender();
  const extVdom = appMod.TurnTool({
    tool: { name: "custom_lab_analyzer", value: JSON.stringify({ ok: true, path: "spectra/out.json" }) },
    project: "p1",
    chat: "c1",
    job: "j-ext",
    toolDescriptors: extendedDescriptors,
    open: () => {},
    openStudio: (p) => studioCalls.push(p),
  });
  const extBtn = walkVdom(extVdom).find(
    (n) => typeof n.props?.onClick === "function" && textOf(n).includes("在右侧查看"),
  );
  assert.ok(extBtn, "Ordinary descriptor tool must keep 在右侧查看 action");
  extBtn.props.onClick();
  assert.equal(studioCalls[0].toolName, "custom_lab_analyzer");
});

test("16: PermissionPopoverTrigger distinguishes inherit, matching preset, custom override, and restored preset", async () => {
  const react = makeStatefulReact();
  globalThis.__permReact = react;
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier === "./sciauto-chat-state.js") return next("./chat-state.mjs", context);
      if (specifier === "./sciauto-icons.js") return next("./icons.js", context);
      if (specifier.includes("jsx-runtime")) {
        return {
          url: "data:text/javascript,export const n=()=>globalThis.__permReact,t=()=>({jsx:globalThis.__permReact.createElement,jsxs:globalThis.__permReact.createElement});",
          shortCircuit: true,
        };
      }
      return { url: "data:text/javascript,export const t='Stub';", shortCircuit: true };
    },
  });
  let permsMod;
  try {
    permsMod = await import("./ui/tool-permissions.in.js");
  } finally {
    hooks.deregister();
  }

  const tools = {
    terminal: "科研终端",
    sciauto_write_file: "写入工程文件",
    sciauto_read_file: "读取工程文件",
  };

  const renderTrigger = (toolPermissions) => {
    react.beginRender();
    return walkVdom(
      permsMod.PermissionPopoverTrigger({
        session: { project: "p1", id: "c1", toolPermissions },
        request: async () => ({}),
        update: () => {},
        refresh: async () => {},
        writable: true,
      }),
    );
  };

  // Open the popover once
  let nodes = renderTrigger({
    preset: "inherit",
    tools,
    policies: {
      terminal: { mode: "project", revision: 0 },
      sciauto_write_file: { mode: "project", revision: 0 },
      sciauto_read_file: { mode: "project", revision: 0 },
    },
    calls: [],
  });
  nodes.find((n) => n.props?.["data-composer-guardrail-trigger"] === "true").props.onClick();

  // 1) Initial inherit -> zero preset buttons pressed
  nodes = renderTrigger({
    preset: "inherit",
    tools,
    policies: {
      terminal: { mode: "project", revision: 0 },
      sciauto_write_file: { mode: "project", revision: 0 },
      sciauto_read_file: { mode: "project", revision: 0 },
    },
    calls: [],
  });
  assert.equal(
    nodes.filter((n) => n.props?.["data-permission-preset"] && n.props["aria-pressed"] === true).length,
    0,
    "Inherit state must not claim any preset is active",
  );

  // 2) Matching ask preset -> ask pressed
  nodes = renderTrigger({
    preset: "ask",
    tools,
    policies: {
      terminal: { mode: "ask", revision: 1 },
      sciauto_write_file: { mode: "ask", revision: 1 },
      sciauto_read_file: { mode: "allow", revision: 1 },
    },
    calls: [],
  });
  assert.equal(
    nodes.find((n) => n.props?.["data-permission-preset"] === "ask")?.props["aria-pressed"],
    true,
  );

  // 3) Terminal changed to allow while write_file stays ask -> custom state, ask MUST NOT remain pressed!
  nodes = renderTrigger({
    preset: "custom",
    tools,
    policies: {
      terminal: { mode: "allow", revision: 2 },
      sciauto_write_file: { mode: "ask", revision: 1 },
      sciauto_read_file: { mode: "allow", revision: 1 },
    },
    calls: [],
  });
  for (const presetId of ["ask", "auto_edit", "sandbox_auto"]) {
    assert.equal(
      nodes.find((n) => n.props?.["data-permission-preset"] === presetId)?.props["aria-pressed"],
      false,
      `Custom state must not claim ${presetId} is active`,
    );
  }
  const triggerText = textOf(nodes.find((n) => n.props?.["data-composer-guardrail-trigger"] === "true"));
  assert.match(triggerText, /自定义/);

  // 4) Restored ask preset -> ask pressed again
  nodes = renderTrigger({
    preset: "ask",
    tools,
    policies: {
      terminal: { mode: "ask", revision: 3 },
      sciauto_write_file: { mode: "ask", revision: 2 },
      sciauto_read_file: { mode: "allow", revision: 1 },
    },
    calls: [],
  });
  assert.equal(
    nodes.find((n) => n.props?.["data-permission-preset"] === "ask")?.props["aria-pressed"],
    true,
  );
});

test("18: useDesktop resolves server-vs-browser conflict deterministically, migrates uninitialized legacy setting once, and re-reads backend truth on save failure", async () => {
  const react = makeStatefulReact();
  globalThis.__prefReact = react;
  const localStore = new Map();
  globalThis.localStorage = {
    getItem: (k) => (localStore.has(k) ? localStore.get(k) : null),
    setItem: (k, v) => localStore.set(k, String(v)),
    removeItem: (k) => localStore.delete(k),
  };
  globalThis.document = { documentElement: { lang: "zh-CN" } };
  globalThis.window = { addEventListener() {}, removeEventListener() {} };

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return {
          url: "data:text/javascript,export const n=()=>globalThis.__prefReact,t=()=>({jsx:globalThis.__prefReact.createElement,jsxs:globalThis.__prefReact.createElement});",
          shortCircuit: true,
        };
      }
      const stub =
        "export const play=()=>{},applyLocale=()=>{},tr=s=>s,downloadFolder=async()=>({path:'',version:null});";
      return { url: "data:text/javascript," + encodeURIComponent(stub), shortCircuit: true };
    },
  });

  let prefMod;
  try {
    prefMod = await import("./ui/preferences.js");
  } finally {
    hooks.deregister();
  }

  let serverPrefs = { locale: "zh-CN", sound: "marimba", notifications: false, autoHandoff: false, version: null };
  let failSetPref = false;
  const request = async (route, args) => {
    if (route === "preferences") return { ...serverPrefs };
    if (route === "set-preference") {
      if (failSetPref) throw new Error("写入设置失败");
      if (args.version !== serverPrefs.version) throw new Error("版本冲突");
      serverPrefs = { ...serverPrefs, [args.name]: args.value, version: "v-" + Math.random().toString(16).slice(2, 8) };
      return { ...serverPrefs };
    }
    return {};
  };
  const channel = { addEventListener() {}, removeEventListener() {}, postMessage() {} };

  // A) Uninitialized server (version === null) + legacy localStorage="1" -> migrates to server!
  localStore.set("sciauto.autoHandoff", "1");
  react.reset();
  react.beginRender();
  let desk = prefMod.useDesktop(request, channel);
  react.flushEffects();
  await new Promise((r) => setTimeout(r, 20));
  react.beginRender();
  desk = prefMod.useDesktop(request, channel);
  assert.equal(serverPrefs.autoHandoff, true);
  assert.equal(desk.state.autoHandoff, true);

  // B) Server has explicit version !== null (false) vs stale browser localStorage="1" -> server wins!
  react.reset();
  serverPrefs = { ...serverPrefs, autoHandoff: false, version: "v-explicit" };
  localStore.set("sciauto.autoHandoff", "1");
  react.beginRender();
  let desk2 = prefMod.useDesktop(request, channel);
  react.flushEffects();
  await new Promise((r) => setTimeout(r, 20));
  react.beginRender();
  desk2 = prefMod.useDesktop(request, channel);
  assert.equal(desk2.state.autoHandoff, false, "Explicit server state must win over stale localStorage");
  assert.equal(localStore.get("sciauto.autoHandoff"), "0");

  // C) Failed set-preference request re-reads server truth so UI stays false matching backend!
  failSetPref = true;
  await assert.rejects(() => desk2.change("autoHandoff", true), /写入设置失败/);
  await new Promise((r) => setTimeout(r, 10));
  react.beginRender();
  desk2 = prefMod.useDesktop(request, channel);
  assert.equal(desk2.state.autoHandoff, false, "Failed toggle must keep UI aligned with server truth");
});
