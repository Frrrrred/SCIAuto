import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));

function createReactStub() {
  return {
    createElement: (type, props, ...children) => ({ type, props: props || {}, children }),
    Fragment: "Fragment",
    useState: (init) => [typeof init === "function" ? init() : init, () => {}],
    useEffect: () => {},
    useMemo: (fn) => fn(),
    useCallback: (fn) => fn,
    useRef: (v) => ({ current: v }),
    useReducer: (_fn, init) => [init, () => {}],
    useSyncExternalStore: (_sub, get) => get(),
  };
}

test("R12 icons.js exports new supervision, hunk, comment, rewind, memory, and quota SVG icons", async () => {
  globalThis.r12React = createReactStub();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if(specifier==="./sciauto-quota-observation.js")return next("./quota-observation.js", context);
      if (specifier === "./sciauto-subagents.js" && context.parentURL?.includes("studio-workspace.js")) {
        return {url:"data:text/javascript,export const SubagentSwimlanesPanel=()=>null",shortCircuit:true};
      }
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r12React,t=()=>({jsx:globalThis.r12React.createElement,jsxs:globalThis.r12React.createElement});", shortCircuit: true };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub',r=()=>'btn';", shortCircuit: true };
      }
      return next(specifier, context);
    },
  });
  let icons;
  try {
    icons = await import("./ui/icons.js");
  } finally {
    hooks.deregister();
  }

  for (const name of [
    "RewindSvg",
    "CommentPinSvg",
    "GaugeMeterSvg",
    "BrainMemorySvg",
    "SwimlaneSvg",
    "HunkCheckSvg",
    "HunkRejectSvg",
    "OnionSkinSvg",
  ]) {
    assert.equal(typeof icons[name], "function", `Expected R12 icon ${name} in frontend/ui/icons.js`);
    const el = icons[name]({});
    assert.equal(el.type, "svg");
    assert.equal(el.props["aria-hidden"], "true");
  }
});

test("R12 review-comments.js and context-meter.js exist and render cross-modal review basket, context ring, and 3-column compact preview", async () => {
  const commentsPath = path.join(HERE, "ui/review-comments.js");
  const meterPath = path.join(HERE, "ui/context-meter.js");
  assert.equal(fs.existsSync(commentsPath), true, "frontend/ui/review-comments.js must exist");
  assert.equal(fs.existsSync(meterPath), true, "frontend/ui/context-meter.js must exist");

  globalThis.r12React = createReactStub();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if(specifier==="./sciauto-quota-observation.js")return next("./quota-observation.js", context);
      if (specifier === "./sciauto-subagents.js" && context.parentURL?.includes("studio-workspace.js")) {
        return {url:"data:text/javascript,export const SubagentSwimlanesPanel=()=>null",shortCircuit:true};
      }
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r12React,t=()=>({jsx:globalThis.r12React.createElement,jsxs:globalThis.r12React.createElement});", shortCircuit: true };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub',r=()=>'btn';", shortCircuit: true };
      }
      if (specifier.includes("sciauto-icons.js")) {
        return { url: new URL("./ui/icons.js", import.meta.url).href, shortCircuit: true };
      }
      return next(specifier, context);
    },
  });

  let reviewMod, meterMod;
  try {
    reviewMod = await import("./ui/review-comments.js");
    meterMod = await import("./ui/context-meter.js");
  } finally {
    hooks.deregister();
  }

  assert.equal(typeof reviewMod.ReviewCommentsTray, "function");
  assert.equal(typeof reviewMod.InlineCommentComposer, "function");
  assert.equal(typeof meterMod.ContextAnatomyRing, "function");
  assert.equal(typeof meterMod.SemanticCompactPreview, "function");

  const ringEl = meterMod.ContextAnatomyRing({
    anatomy: {
      totalTokens: 12400,
      budgetTokens: 200000,
      utilizationPct: 6.2,
      buckets: { system_and_rules: 1800, conversation: 4200, tool_io: 5000, figures_vision: 1400 },
    },
  });
  assert.ok(ringEl, "ContextAnatomyRing must return valid VDOM node");
});

test("R12 studio-workspace.js normalizeCompactPreview adapts backend object diffReport.kept for SemanticCompactPreview", async () => {
  globalThis.r12React = createReactStub();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if(specifier==="./sciauto-quota-observation.js")return next("./quota-observation.js", context);
      if (specifier === "./sciauto-subagents.js" && context.parentURL?.includes("studio-workspace.js")) {
        return {url:"data:text/javascript,export const SubagentSwimlanesPanel=()=>null",shortCircuit:true};
      }
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r12React,t=()=>({jsx:globalThis.r12React.createElement,jsxs:globalThis.r12React.createElement});", shortCircuit: true };
      }
      if (specifier.includes("sciauto-icons.js")) {
        return { url: new URL("./ui/icons.js", import.meta.url).href, shortCircuit: true };
      }
      if (specifier.includes("sciauto-context-meter.js")) {
        return { url: new URL("./ui/context-meter.js", import.meta.url).href, shortCircuit: true };
      }
      if (specifier.startsWith("./")) {
        return {
          url: "data:text/javascript,const S=()=>null;export const t=S,r=S,i=S,n=S,ResearchDesk=S,NotebookPanel=S,DataFigures=S,AnalysisTool=S,CleanHistory=S,FileTabs=S,FileChangeCard=S,EditRounds=S,Replay=S,GitPanel=S,Reply=S,useRead=()=>({data:null});",
          shortCircuit: true,
        };
      }
      return next(specifier, context);
    },
  });

  let studioMod, meterMod;
  try {
    studioMod = await import("./ui/studio-workspace.js");
    meterMod = await import("./ui/context-meter.js");
  } finally {
    hooks.deregister();
  }

  assert.equal(typeof studioMod.normalizeCompactPreview, "function");
  const backendPayload = {
    state: {
      pinnedNegativeFindings: ["学习率 1e-2 发散 (@turn:2)"],
      imageBudget: { maxKept: 4, kept: 2, downgraded: 1 },
    },
    diffReport: {
      kept: {
        objective: "冷冻电镜构象分类稳健性评估",
        pinnedNegativeCount: 1,
        datasets: ["raw/particles.csv"],
        verifiedKeyNumbers: ["fsc_res==2.85"],
      },
      foldedTurns: [{ turn: "@turn:1", preview: "初始化基线参数" }],
      memoryCandidates: [{ title: "学习率 1e-2 发散" }],
    },
  };
  const normalized = studioMod.normalizeCompactPreview(backendPayload);
  assert.equal(Array.isArray(normalized.diffReport.kept), true);
  assert.equal(normalized.diffReport.kept.length >= 3, true);
  assert.equal(Array.isArray(normalized.diffReport.foldedTurns), true);
  assert.match(normalized.diffReport.foldedTurns[0], /@turn:1/);
  const previewVdom = meterMod.SemanticCompactPreview({ preview: normalized });
  assert.ok(previewVdom, "SemanticCompactPreview must render cleanly without items.map TypeError");
});

test("R12 Stage 4 UI templates preserve ORIGINAL markers while wiring Hunk review, 3-mode Rewind, Swimlanes, Memory Tray, Rules Inspector, Skill Tokens, and Quota Bar", () => {
  // 1. Preserve all ORIGINAL markers in .in.js templates
  const markerContracts = [
    ["ui/subagents.in.js", ["/* ORIGINAL_COMPONENTS */", "/* ORIGINAL_DIRECTORY */"]],
    ["ui/memory.in.js", ["/* ORIGINAL_CONTROLS */", "/* ORIGINAL_CARD */", "/* ORIGINAL_EDITOR */", "/* ORIGINAL_DELETE */"]],
    ["ui/agent-instructions.in.js", ["/* ORIGINAL_COMPONENTS */", "/* ORIGINAL_PANEL */"]],
    ["ui/agent-skills.in.js", ["/* ORIGINAL_PARTS */", "/* ORIGINAL_LIST */"]],
    ["ui/tool-permissions.in.js", ["/* ORIGINAL_PERMISSION_CARD */"]],
    ["ui/hosts.in.js", ["/* ORIGINAL_HOSTS */"]],
  ];
  for (const [rel, markers] of markerContracts) {
    const content = fs.readFileSync(path.join(HERE, rel), "utf8");
    for (const marker of markers) {
      assert.equal(content.includes(marker), true, `${rel} must preserve ${marker}`);
    }
  }

  // 2. Hunk-level review & SVG/CSV semantic diff in edit-conflict.js + file-changes.js
  const editConflict = fs.readFileSync(path.join(HERE, "ui/edit-conflict.js"), "utf8");
  assert.match(editConflict, /HunkReviewList/);
  assert.match(editConflict, /SemanticDiffSummary/);

  const fileChanges = fs.readFileSync(path.join(HERE, "ui/file-changes.js"), "utf8");
  assert.match(fileChanges, /useFileReview/);
  const sharedReview = fs.readFileSync(path.join(HERE, "ui/split-diff-reviewer.js"), "utf8");
  assert.match(sharedReview, /r12-hunk-apply/);
  assert.match(fileChanges, /sciauto-review-comments\.js/);

  // 3. 3-mode /rewind & fork trail in git-snapshots.js + edit-rounds.js
  const snapshots = fs.readFileSync(path.join(HERE, "ui/git-snapshots.js"), "utf8");
  assert.match(snapshots, /import \{TimeTravelDrawer\} from "\.\/checkpoint-history\.js"/);
  const history = fs.readFileSync(path.join(HERE, "ui/checkpoint-history.js"), "utf8");
  assert.match(history, /rpc\("preview"/);
  for (const mode of ["full_atomic","chat_only","artifacts_only"]) assert.ok(history.includes(mode));

  const rounds = fs.readFileSync(path.join(HERE, "ui/edit-rounds.js"), "utf8");
  assert.match(rounds, /探索分叉/);

  // Chat and inspector import the same subscription and evidence renderer.
  const subagents = fs.readFileSync(path.join(HERE, "open_shell/subagents-open.js"), "utf8");
  assert.match(subagents, /r12-subagent-control/);
  assert.match(subagents, /共识与分歧矩阵/);

  // 5. Auto-Memory approval tray & negative-result ledger in memory.in.js
  const memory = fs.readFileSync(path.join(HERE, "ui/memory.in.js"), "utf8");
  assert.match(memory, /r12-memory-proposal/);
  assert.match(memory, /阴性结论/);

  // 6. Active rules inspector in agent-instructions.in.js & skill token badges in agent-skills.in.js
  const instructions = fs.readFileSync(path.join(HERE, "ui/agent-instructions.in.js"), "utf8");
  assert.match(instructions, /r12-rules-inspect/);

  const skills = fs.readFileSync(path.join(HERE, "ui/agent-skills.in.js"), "utf8");
  assert.match(skills, /Token/i);

  // 7. 4-tier ownership & hook guard badge in tool-permissions.in.js + 3-host quota bar in hosts.in.js + supervision hub in studio-workspace.js
  const perms = fs.readFileSync(path.join(HERE, "ui/tool-permissions.in.js"), "utf8");
  assert.match(perms, /归属与护栏/);

  const hosts = fs.readFileSync(path.join(HERE, "ui/hosts.in.js"), "utf8");
  assert.match(hosts, /r12-quota-ledger/);

  const studio = fs.readFileSync(path.join(HERE, "ui/studio-workspace.js"), "utf8");
  assert.match(studio, /sciauto-review-comments\.js/);
  assert.match(studio, /sciauto-context-meter\.js/);
});
