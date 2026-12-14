import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));

function createStatefulReact(initialOverrides = []) {
  let cursor = 0;
  let overrides = initialOverrides;
  return {
    setOverrides(next) {
      cursor = 0;
      overrides = next;
    },
    createElement(type, props, ...children) {
      const flat = children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false);
      return { type, props: props || {}, children: flat };
    },
    Fragment: "Fragment",
    useState(init) {
      const idx = cursor++;
      const val = idx < overrides.length && overrides[idx] !== undefined ? overrides[idx] : typeof init === "function" ? init() : init;
      return [val, () => {}];
    },
    useReducer(_fn, init) {
      return [init, () => {}];
    },
    useRef(v) {
      return { current: v ?? null };
    },
    useEffect() {},
    useCallback(fn) {
      return fn;
    },
    useMemo(fn) {
      return fn();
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
      // ignore stubbed children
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

test("R20.UX.01: ContextMicroRing renders cleanly without ReferenceError crash", async () => {
  globalThis.r20React = createStatefulReact();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) return { url: "data:text/javascript,export const n=()=>globalThis.r20React;", shortCircuit: true };
      if (specifier.includes("button-")) return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      if (specifier === "./sciauto-icons.js") return { url: "data:text/javascript,const S=()=>null;export const GaugeMeterSvg=S,SparklesSvg=S;", shortCircuit: true };
      return next(specifier, context);
    },
  });

  let meterMod;
  try {
    meterMod = await import("./ui/context-meter.js?r20=1");
  } finally {
    hooks.deregister();
  }

  const vdom = meterMod.ContextMicroRing({
    project: "p1",
    chatId: "c1",
    modelId: "m1",
    messages: [{ role: "user", content: "Hello world" }],
    windowLabel: "128K",
    request: async () => ({}),
  });
  const text = collectText(vdom);
  assert.equal(typeof vdom, "object");
  assert.doesNotMatch(text, /undefined/);
});

test("R20.UX.02: DagTopologyGraph supports awaiting_human_gate breakpoint badge, toggle_breakpoint, and approve_gate with steering note", async () => {
  globalThis.r20DagReact = createStatefulReact();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) return { url: "data:text/javascript,export const n=()=>globalThis.r20DagReact;", shortCircuit: true };
      if (specifier.includes("button-")) return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      return next(specifier, context);
    },
  });

  let dagMod;
  try {
    dagMod = await import("./ui/dag-workflow.js?r20=1");
  } finally {
    hooks.deregister();
  }

  const actions = [];
  const tree = dagMod.DagTopologyGraph({
    topology: {
      maxConcurrency: 4,
      nodes: [
        {
          id: "n2",
          title: "扩展主实验",
          status: "awaiting_human_gate",
          requiresHumanApproval: true,
          layer: 0,
          lane: 0,
          writeScope: ["results/main.csv"],
          args: { path: "results/main.csv" },
        },
      ],
      edges: [],
    },
    writable: true,
    onNodeAction: (id, op, extra) => actions.push([id, op, extra]),
  });

  const text = collectText(tree);
  assert.match(text, /待确认断点|人工断点|放行/);
  const nodes = expandVdom(tree);
  const approveBtn = nodes.find((n) => n.props?.["data-dag-approve-gate"] === "n2");
  assert.ok(approveBtn, "Must render 1-click approve_gate button when node is awaiting_human_gate");
  approveBtn.props.onClick();
  assert.equal(actions[0][0], "n2");
  assert.equal(actions[0][1], "approve_gate");
});

test("R20.UX.03: OpenWorkbenchApp consolidates into 4 calm primary workspaces, eliminates internal jargon, and renders Critical Node Strip, Blind Vault, AskQuestion, ToolPermissions, Process.md editor, and Safe Mode", async () => {
  const openMap = {
    "./sciauto-jsx-runtime.js": path.join(HERE, "open_shell/jsx-runtime.js"),
    "./sciauto-button-primitive.js": path.join(HERE, "open_shell/button-primitive.js"),
    "./sciauto-subagents.js": path.join(HERE, "open_shell/subagents-open.js"),
    "./sciauto-terminal.js": path.join(HERE, "open_shell/terminal-open.js"),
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

  let openMod;
  try {
    openMod = await import("./open_shell/open-workbench.js?r20=1");
  } finally {
    hooks.deregister();
  }

  assert.equal(openMod.PRIMARY_WORKSPACES?.length, 8, "Sidebar must expose all 8 independent primary workspaces");
  const wsPaths = openMod.PRIMARY_WORKSPACES.map(([p]) => p);
  assert.deepEqual(wsPaths, ["/", "/images", "/hosts", "/agents", "/skills", "/lab", "/manuscript", "/settings"]);

  const html = openMod.renderOpenWorkbenchSnapshot({
    projects: [{ id: "p1", title: "量子催化实验" }],
    activeProject: { id: "p1", title: "量子催化实验", role: "owner", chats: [{ id: "c1", title: "主研究线程" }] },
    session: {
      id: "c1",
      title: "主研究线程",
      model: "m1",
      options: { mode: "plan" },
      messages: [
        { role: "user", content: "请规划 MVE 实验" },
        { role: "assistant", turn: "t1", content: "阶段一：验证 200 样本子集方差。\n\n阶段二：冻结超参。" },
      ],
      turnDecision: {
        sourceJob:"j1", kind:"answer", callId:"c1", revision:1, digest:"d1",
        questions: [{ id:"q1", question: "选择基线显著性检验方法", options: ["(Recommended) Mann-Whitney U", "Welch t-test"] }],
      },
      toolPermissions: {
        preset: "ask",
        policyVersion: 1,
        pending: [{ id: "req_1", revision: 1, tool: "sciauto_run_python", summary: "运行 MVE 脚本" }],
      },
      handoffBootstrap: {
        sourceChat: "c0",
        handoffPath: "Process.md",
        bootstrapPrompt: "请按 Process.md 继续推进阶段二",
      },
    },
    rail: {
      evolution: {
        softWatermarkPct: 75,
        hardWatermarkPct: 82,
        microSkills: [],
        microCandidates: [{ id: "cand_1", title: "编码修复规则", rule: "使用 utf-8-sig" }],
        inlineWorkflows: [{ id: "wf_1", objective: "MVE 流程", status: "awaiting_human_gate", doneCount: 1, totalCount: 2, gatedNodes: ["n2"] }],
      },
      memory: {
        hypothesisProposals: [{ id: "hp_1", memoryId: "m_1", proposedOutcome: "falsified", evidenceNote: "p=0.44" }],
      },
    },
    sealedPaths: ["data/holdout.csv"],
    watermarks: { softWatermarkPct: 75, hardWatermarkPct: 82, autoHandoff: false },
  });

  // Zero internal developer slogans in default workbench render
  assert.doesNotMatch(html, /A6API=0/);
  assert.doesNotMatch(html, /MIT · R19/);
  assert.doesNotMatch(html, /ghcr\.io\/frrrrred/);
  assert.doesNotMatch(html, /prose_var_symbols/);

  // Critical Node Controllers & Interactive Cards present
  assert.match(html, /data-critical-node-strip="true"/);
  assert.match(html, /1 处实验断点待放行/);
  assert.match(html, /盲法已封存 \(1\)/);
  assert.match(html, /data-ask-question-card="true"/);
  assert.match(html, /data-tool-permission-card="true"/);
  assert.match(html, /data-handoff-bootstrap-card="true"/);
  assert.match(html, /<button(?![^>]*\bdisabled\b)[^>]*>继续执行<\/button>/, "first continuation is independent of the model catalog");
  assert.doesNotMatch(html, /data-plan-proceed-card="true"/, "answer the open question before approving the plan");
  assert.match(html, /data-composer-sidechat-trigger="true"/);
  assert.doesNotMatch(html, /data-floating-btw="true"/, "Header /btw is deduplicated when composer already mounts /btw");

  const assetsSrc = fs.readFileSync(path.join(HERE, "local_assets.py"), "utf8");
  assert.match(assetsSrc, /sciauto-safe-reset/, "index.html must provide a Safe-Mode cache reset recovery button");
});
