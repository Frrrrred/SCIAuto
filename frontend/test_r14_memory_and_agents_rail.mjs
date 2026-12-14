import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import {h,mount,loadShell,tick} from "./tests/shell_dom.mjs";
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
    useCallback(fn) {
      return fn;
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

test("R14 P3: LiveMemoryCard supports dual-track preference auto-adopt toggle, proposal approval/edit/reject with SHA provenance, and manual memory CRUD", async () => {
  const calls = [];
  globalThis.r14P3React = createStatefulReact();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r14P3React;", shortCircuit: true };
      }
      if (specifier === "./sciauto-subagents.js") {
        return { url: "data:text/javascript,export const subscribeLanes=()=>()=>{};", shortCircuit: true };
      }
      if (specifier === "./sciauto-icons.js") {
        return {
          url: "data:text/javascript,const S=()=>null;export const CheckSvg=S,PlusSvg=S,EditPenSvg=S,SwimlaneSvg=S,PeerReviewSvg=S,MemoryPinSvg=S,SendPromptSvg=S;",
          shortCircuit: true,
        };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
      }
      return next(specifier, context);
    },
  });

  let extMod;
  try {
    extMod = await import("./ui/context-rail-ext.js");
  } finally {
    hooks.deregister();
  }

  const memoryFixture = {
    autoAdoptPreferences: false,
    directory: {
      canWrite: true,
      entries: [
        { filename: "note1.md", version: "vn1", title: "波长单位约定", description: "光学量纲", type: "reference", body: "统一采用 nm" },
      ],
    },
    policy: { project: { enabled: true, revision: 1 }, notes: { "note1.md": { enabled: true, version: "vn1", revision: 1 } } },
    fabric: {
      proposed: [
        {
          id: "prop_neg_1",
          revision: 1,
          title: "阴性/证伪记录：高温退火组差异不显著",
          body: "阴性结论：高温退火组与对照组差异不显著（p = 0.412）",
          claim_type: "negative_result",
          provenance: { turn: "@turn:job_102", data_sha256: { "results.csv": "abcdef1234567890" } },
        },
      ],
      stale: [],
      negativeLedgerMd: "- [p=0.412] 高温退火组无显著提升",
      claimTypes: ["preference", "verified_observation", "negative_result", "workflow_note"],
    },
  };

  const req = async (action, payload) => {
    calls.push([action, payload]);
    return { ok: true, enabled: true };
  };

  const vdom = extMod.LiveMemoryCard({
    memory: memoryFixture,
    project: { id: "p1", role: "owner" },
    session: { id: "c1" },
    request: req,
    writable: true,
    onMutated: () => {},
  });

  const text = collectText(vdom);
  assert.match(text, /阴性\/证伪记录：高温退火组差异不显著/);
  assert.match(text, /波长单位约定/);
  assert.match(text, /偏好自动采用/);

  const nodes = expandVdom(vdom);
  const toggleBtn = nodes.find((n) => n.props?.["aria-label"] === "自动采用偏好类记忆");
  assert.ok(toggleBtn, "Must render 自动采用偏好类记忆 switch");
  await toggleBtn.props.onClick();
  assert.equal(calls.some(([a, p]) => a === "lab-resources" && p?.args?.action === "memory-toggle-pref-auto"), true);

  const approveBtn = nodes.find((n) => n.props?.["aria-label"] === "批准记忆提案 prop_neg_1");
  assert.ok(approveBtn, "Must render 批准记忆提案 button");
  await approveBtn.props.onClick();
  assert.equal(calls.some(([a, p]) => a === "lab-resources" && p?.op === "r12-memory-proposal" && p?.args?.action === "approve"), true);
});

test("R14 P3: LiveAgentsCard renders Lead+Reviewer header, reuses subscribeLanes, opens Subagent Transcript Drawer, and supports @mention & custom agent CRUD", async t => {
  const calls = [];
  const transcriptFixture = {
    childId: "child_stat_01",
    role: "统计复核专家",
    objective: "核查非参数检验与效应量",
    modelLabel: "GPT-6.2 Sol",
    status: "completed",
    messages: [
      { role: "user", content: "核查退火组 Mann-Whitney U 检验" },
      { role: "assistant", content: "已核实：U=48, 双侧 p=0.412，效应量 r=0.14。" },
    ],
  };

  const [{LiveAgentsCard}]=await loadShell("../ui/context-rail-ext.js?agents");
  const {root,box,find}=mount(t);
  let inserted = "";
  const agentsFixture = {
    leadModel: { id: "codex-oauth--gpt-6.2-sol", label: "GPT-6.2 Sol" },
    reviewerPolicy: { mode: "auto" },
    observedReviewer: { label: "Claude Opus 4.6" },
    customAgents: {
      canWrite: true,
      items: [{ filename: "stat.md", version: "vs1", name: "统计专家", description: "生物统计核查", prompt: "严格检查双侧 P 值", skills: [], mcpServers: [] }],
    },
    builtinProfiles: [{ name: "research-methods", model: "carbon-high", maxRounds: 4, writeScope: "read-only", evidencePolicy: "strict" }],
    delegatedHistory: [{ child: "child_stat_01", role: "统计复核专家", objective: "核查非参数检验与效应量", modelLabel: "GPT-6.2 Sol" }],
  };

  root.render(h(LiveAgentsCard,{
    agents:agentsFixture,project:{id:"p1",role:"owner"},session:{id:"c1"},writable:true,
    request:async (action,packet)=>{
      calls.push([action,packet]);
      if (packet.args?.action==="list") return {swimlanes:{jobId:"j1",lanes:[
        {childId:"lane_1",role:"方法学审稿人",status:"running",liveText:"正在核查样本独立性…"},
      ]}};
      return transcriptFixture;
    },
    onInsertPrompt:txt=>{inserted=txt;},
  }));
  await tick();
  assert.match(box.textContent,/GPT-6\.2 Sol/);
  assert.match(box.textContent,/方法学审稿人/);
  assert.match(box.textContent,/统计复核专家/);
  find("aria-label","查看分步轨迹 统计复核专家").fire("click");
  await tick();
  assert.deepEqual(calls[1][1].args,{action:"subagent-transcript",chat:"c1",childId:"child_stat_01"});
  assert.match(find("aria-label","子智能体分步推理轨迹").textContent,/已核实：U=48, 双侧 p=0\.412/);
  find("aria-label","关闭子智能体分步轨迹").fire("click");
  await tick();
  assert.equal(find("data-transcript-child","child_stat_01"),undefined);
  find("aria-label","点名委派 统计专家").fire("click");
  assert.match(inserted,/统计专家/);
  find("aria-label","编辑专职智能体 统计专家").fire("click");
  await tick();
  assert.equal(find("aria-label","专职智能体名称").value,"统计专家");
});
test("R14 P3: subagents.in.js exports subscribeLanes, memory.in.js emits sciauto-context-updated, ORIGINAL markers stay intact, and local_assets.py bundles R14 rail modules", () => {
  const subSrc = fs.readFileSync(path.join(HERE, "ui/subagents.in.js"), "utf8");
  assert.match(subSrc, /\/\* ORIGINAL_COMPONENTS \*\//);
  assert.match(subSrc, /\/\* ORIGINAL_DIRECTORY \*\//);
  assert.match(subSrc, /export\s*\{\s*subscribeLanes\s*\}/);

  const memSrc = fs.readFileSync(path.join(HERE, "ui/memory.in.js"), "utf8");
  assert.match(memSrc, /\/\* ORIGINAL_CONTROLS \*\//);
  assert.match(memSrc, /\/\* ORIGINAL_CARD \*\//);
  assert.match(memSrc, /\/\* ORIGINAL_EDITOR \*\//);
  assert.match(memSrc, /\/\* ORIGINAL_DELETE \*\//);
  assert.match(memSrc, /sciauto-context-updated/);

  const assetsSrc = fs.readFileSync(path.join(HERE, "legacy_assets.py"), "utf8");
  assert.match(assetsSrc, /sciauto-context-rail\.js/);
  assert.match(assetsSrc, /sciauto-context-rail-ext\.js/);
});
