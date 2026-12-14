import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import {h,mount,loadShell,tick} from "./tests/shell_dom.mjs";
import { fileURLToPath } from "node:url";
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

test("R19.01: DagTopologyGraph renders Wave columns, cascading stale status, writeScope badges, historicalSnapshots, and rerun/recover buttons", async t => {
  globalThis.r19React = createStatefulReact();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) return { url: "data:text/javascript,export const n=()=>globalThis.r19React;", shortCircuit: true };
      if (specifier.includes("button-")) return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      if (specifier === "./sciauto-icons.js") return { url: "data:text/javascript,const S=()=>null;export const GaugeMeterSvg=S,SparklesSvg=S,PlusSvg=S,SwimlaneSvg=S,PeerReviewSvg=S,SendPromptSvg=S,ShieldCheckSvg=S;", shortCircuit: true };
      if (specifier === "./sciauto-subagents.js") return { url: "data:text/javascript,export const subscribeLanes=()=>()=>{};", shortCircuit: true };
      return next(specifier, context);
    },
  });

  let dagMod, meterMod, extMod;
  try {
    dagMod = await import("./ui/dag-workflow.js?r19=1");
    meterMod = await import("./ui/context-meter.js?r19=1");
    extMod = await import("./ui/context-rail-ext.js?r19=1");
  } finally {
    hooks.deregister();
  }

  const actions = [];
  const dagTree = dagMod.DagTopologyGraph({
    topology: {
      maxConcurrency: 4,
      nodes: [
        {
          id: "prep",
          title: "清洗数据",
          status: "done",
          layer: 0,
          lane: 0,
          writeScope: ["data/clean.csv"],
          historicalCount: 1,
          historicalSnapshots: [{ reason: "manual_rerun", detail: { id: "prep" } }],
        },
        {
          id: "fit",
          title: "谱峰拟合",
          status: "stale",
          layer: 1,
          lane: 0,
          writeScope: [],
          historicalCount: 0,
          historicalSnapshots: [],
        },
      ],
      edges: [{ from: "prep", to: "fit" }],
    },
    writable: true,
    onNodeAction: (id, op) => actions.push([id, op]),
  });

  const dagText = collectText(dagTree);
  assert.match(dagText, /第 1 批/);
  assert.match(dagText, /1 项上游变动待重算/);
  assert.match(dagText, /写入范围：data\/clean\.csv/);
  assert.match(dagText, /重跑并标记后续步骤/);
  assert.match(dagText, /重算受影响的步骤/);
  assert.match(dagText, /展开已留存历史回执快照/);

  const dagNodes = expandVdom(dagTree);
  const rerunBtn = dagNodes.find((n) => n.props?.["aria-label"]?.includes("重跑节点 prep"));
  assert.ok(rerunBtn, "Must render rerun_node button for completed node");
  rerunBtn.props.onClick();
  assert.deepEqual(actions[0], ["prep", "rerun_node"]);

  // ContextAnatomyRing dual watermarks
  const ringTree = meterMod.ContextAnatomyRing({
    anatomy: { totalEstimatedTokens: 78000, modelWindow: 100000, utilizationPct: 78.0, buckets: { system: 10000, conversation: 68000 } },
    softWatermarkPct: 75,
    hardWatermarkPct: 82,
  });
  const ringText = collectText(ringTree);
  assert.match(ringText, /软水位 75%/);
  assert.match(ringText, /硬水位 82%/);

  // LiveMemoryCard hypothesis evolution + microSkills + recallCount
  globalThis.r19React.setOverrides([]);
  const memTree = extMod.LiveMemoryCard({
    memory: {
      autoAdoptPreferences: true,
      directory: {
        canWrite: true,
        entries: [{ filename: "m1.md", version: "v1", title: "波长校准", type: "reference", body: "532 nm", recallCount: 4 }],
      },
      fabric: {
        approved: [{ id: "hyp_1", title: "自适应步长提升收敛", body: "预计收敛轮数下降 30%", claim_type: "working_hypothesis", review_state: "approved" }],
        proposed: [],
        stale: [],
      },
    },
    evolution: {
      microSkills: [{ id: "ms_1", title: "CSV UTF-8 读取规范", rule: "使用 utf-8-sig", evidenceRef: "test.py:L12", hits: 3 }],
    },
    project: { id: "p1", role: "owner" },
    session: { id: "c1" },
    request: async () => ({ ok: true }),
    writable: true,
  });
  const memText = collectText(memTree);
  assert.match(memText, /工作假设演化台/);
  assert.match(memText, /支持→已核观测/);
  assert.match(memText, /证伪→阴性账本/);
  assert.match(memText, /CSV UTF-8 读取规范/);
  assert.match(memText, /唤醒×4/);
  assert.match(memText, /文档引用体检/);

  // The reviewer policy takes priority over a recommendation. Job history is not concurrency.
  const [{LiveAgentsCard}]=await loadShell("../ui/context-rail-ext.js");
  const rail=mount(t);
  const lanes=[
    {childId:"before",role:"甲",status:"completed"},
    {childId:"active",role:"乙",status:"running",stallDetected:true,stallReason:"未收到进展"},
  ];
  const request=async()=>({swimlanes:{jobId:"job",lanes}});
  const cardText=async policy=>{
    rail.root.render(h(LiveAgentsCard,{
      agents:{reviewerPolicy:policy,observedReviewer:{label:"推荐模型"},
        delegatedHistory:[{child:"ch1",role:"Helper",objective:"Quick check",foldedIntoMainLoop:true}]},
      project:{id:"p1"},session:{id:"c1"},writable:false,request,
    }));
    await tick();
    return rail.box.textContent;
  };
  const agText=await cardText();
  assert.doesNotMatch(agText,/自动配对|并发调度/);
  assert.match(agText,/未设置/);
  assert.match(agText,/已合并到主对话 · 1/);
  const off=await cardText({mode:"off"});
  assert.match(off,/已关闭独立审查/);
  assert.doesNotMatch(off,/推荐模型/);
  assert.match(off,/1 项运行中/);
  assert.match(off,/未收到进展/);
  assert.match(await cardText({mode:"model",model:"审核模型"}),/审核模型/);
  assert.match(await cardText({mode:"auto"}),/自动推荐.*推荐模型/);
  // Drive the card rather than injecting hook positions.
  const states = [];
  let slot = 0;
  globalThis.r19React.useState = initial => {
    const i = slot++;
    if (!(i in states)) states[i] = initial;
    return [states[i], value => { states[i] = typeof value === "function" ? value(states[i]) : value; }];
  };
  const draw = () => {
    slot = 0;
    return extMod.AcademicClosuresCard({
      project: { id: "p1", role: "owner" }, session: { id: "c1" }, writable: true,
      request: async () => ({
        passed: false,
        totalViolations: 2,
        counts: {
          em_dashes: 2,
          prose_var_symbols: 0,
          ordinal_templates: 0,
          discussion_consistent_with: 0,
          outline_artifacts: 0,
          textbook_table_notes: 0,
        },
      }),
    });
  };
  const button = label => expandVdom(draw()).find(node => node.props?.onClick && collectText(node) === label);
  button("6维文风门禁").props.onClick();
  const field = expandVdom(draw()).find(node => node.props?.["aria-label"] === "学术闭环主输入 prose-audit");
  field.props.onChange({ target: { value: "First, validate." } });
  await button("立即执行").props.onClick();
  const acText = collectText(draw());
  assert.match(acText, /10 项能力/);
  assert.match(acText, /6维文风门禁/);
  assert.match(acText, /7类缺陷门禁/);
  assert.match(acText, /文献与DOI核验/);
  assert.match(acText, /英文 SCI 6 维学术文风检查/);
});

test("R19.02: Open-Shell exports all 6 SPA routes and general.in.js + app.js wire dynamic 75%/82% watermarks", () => {
  const openSrc = fs.readFileSync(path.join(HERE, "open_shell/open-workbench.js"), "utf8");
  for (const route of ["/", "/skills", "/lab", "/agents", "/hosts", "/images"]) {
    assert.match(openSrc, new RegExp(`\\["${route}",`), `open-workbench.js must declare route ${route}`);
  }
  assert.match(openSrc, /sciauto-dock-resizer/, "open-workbench.js must render resizable right inspector dock");
  assert.match(openSrc, /data-mention-popover/, "open-workbench.js must wire @ fuzzy mention autocomplete");

  const genSrc = fs.readFileSync(path.join(HERE, "ui/general.in.js"), "utf8");
  assert.match(genSrc, /softWatermarkPct/);
  assert.match(genSrc, /hardWatermarkPct/);

  const appSrc = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  assert.match(appSrc, /softWatermarkPct/);
  assert.match(appSrc, /hardWatermarkPct/);
});
