import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import {h,mount,loadShell,tick} from "./tests/shell_dom.mjs";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));

function createReactStub(stateQueue = []) {
  let idx = 0;
  return {
    createElement(type, props, ...children) {
      const flat = children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false);
      return { type, props: props || {}, children: flat };
    },
    Fragment: "Fragment",
    useState(init) {
      const i = idx++;
      if (i < stateQueue.length && stateQueue[i] !== undefined) {
        return [stateQueue[i], () => {}];
      }
      return [typeof init === "function" ? init() : init, () => {}];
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

function collectText(node) {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(collectText).join(" ");
  if (typeof node === "object") return collectText(node.children);
  return "";
}

function flatten(node, acc = []) {
  if (!node || typeof node !== "object") return acc;
  if (Array.isArray(node)) {
    for (const item of node) flatten(item, acc);
    return acc;
  }
  acc.push(node);
  if (Array.isArray(node.children)) {
    for (const c of node.children) flatten(c, acc);
  }
  return acc;
}

test("R13 P3: compact lanes distinguish pending, idle and actionable states", async t => {
  const [{SubagentSwimlanesPanel}] = await loadShell("subagents-open.js");
  const {root,box,find} = mount(t);
  const wait = Promise.withResolvers();
  const props = {project:"p1",chat:"c1",writable:true,compactWhenIdle:true,request:()=>wait.promise};
  root.render(h(SubagentSwimlanesPanel,props));
  assert.match(box.textContent,/正在读取子任务/);
  wait.resolve({swimlanes:{lanes:[]}});
  await tick();
  assert.equal(box.textContent,"");
  const lanes = [{childId:"ch1",role:"统计方法核查",status:"running",liveText:"正在核对自由度…"}];
  root.render(h(SubagentSwimlanesPanel,{...props,request:async()=>({swimlanes:{jobId:"j1",lanes}})}));
  await tick();
  assert.match(box.textContent,/正在核对自由度/);
  assert.match(find("aria-label","统计方法核查 纠偏指令").className,/rounded/);
});
test("R13 P3: SupervisedMemoryFabricTray compacts when empty and formats proposal provenance cleanly without raw JSON dump", () => {
  const src = fs.readFileSync(path.join(HERE, "ui/memory.in.js"), "utf8");
  assert.doesNotMatch(src, /证据绑定记忆织体/, "Replace internal jargon 证据绑定记忆织体 with researcher-friendly copy");

  const start = src.indexOf("function SupervisedMemoryFabricTray");
  const end = src.indexOf("function ProjectMemory", start);
  assert.ok(start >= 0 && end > start);
  const fnCode = src.slice(start, end);

  const Z = createReactStub();
  const renderEmpty = new Function(
    "Z",
    "useRead",
    `${fnCode}\nreturn SupervisedMemoryFabricTray;`,
  )(Z, () => ({ data: { proposed: [], stale: [], negativeLedgerMd: "" } }));
  const emptyTree = renderEmpty({ project: "p1", request: async () => ({}), canWrite: true, revision: 0, onRefresh: () => {} });
  assert.equal(emptyTree.props?.["data-memory-tray-compact"], "true", "Empty memory tray must render in compact mode");
  assert.match(collectText(emptyTree), /阴性结论/, "Compact memory tray must retain negative-result ledger entry");

  const ZProp = createReactStub();
  const renderProp = new Function(
    "Z",
    "useRead",
    `${fnCode}\nreturn SupervisedMemoryFabricTray;`,
  )(ZProp, () => ({
    data: {
      proposed: [
        {
          id: "m1",
          revision: 1,
          title: "电镜剂量上限",
          claim_type: "constraint",
          body: "总电子剂量控制在 40 e-/A^2 以内。",
          provenance: { chat: "chat-01", turn: 4, sourceSha256: "1234567890abcdef" },
        },
      ],
      stale: [],
      negativeLedgerMd: "",
    },
  }));
  const propTree = renderProp({ project: "p1", request: async () => ({}), canWrite: true, revision: 0, onRefresh: () => {} });
  const rawPres = flatten(propTree).filter((n) => n.type === "pre" && collectText(n).includes('"sourceSha256"'));
  assert.equal(rawPres.length, 0, "Proposal provenance should render structured chips instead of raw JSON.stringify <pre>");
});

test("R13 P3: TriHostQuotaAndCatalogCard uses researcher-friendly gateway copy while keeping VM slice & catalog details invariants", () => {
  const file = fs.readFileSync(path.join(HERE, "ui/hosts.in.js"), "utf8");
  const part = file.slice(file.indexOf("function TriHostQuotaAndCatalogCard"), file.indexOf("function HostSummary"));
  const quota = {
    catalog: [
      { status: "admitted", label: "Verified fixture", group: "Local", id: "m1" },
      { status: "unverified", label: "Channel unverified", group: "CC Switch", id: "m2" },
    ],
    a6apiCount: 0,
    a6apiBlockedCount: 0,
    unverifiedBlockedCount: 1,
    countSource: "process ledger",
    pools: { agy_claude: { label: "Claude", usedTokens: 0, rounds: 1, partialRounds: 1, unreportedRounds: 0 } },
  };
  const h = (tag, attrs, ...children) => ({ tag, attrs: attrs || {}, children: children.flat() });
  const Q = { useState: (initial) => [initial === null ? quota : initial, () => {}], useEffect: () => {} };
  const observation=fs.readFileSync(path.join(HERE,"ui/quota-observation.js"),"utf8").replace(/^import[^;]+;/,"").replace("export function","function");
  const QuotaObservation=vm.runInNewContext(observation+";QuotaObservation",{react:()=>({createElement:h})});
  const mount=(tag,props,...children)=>typeof tag==="function"?tag(props):h(tag,props,...children);
  const render = vm.runInNewContext(part + ";TriHostQuotaAndCatalogCard", { h:mount, Q, GaugeMeterSvg: "svg", QuotaObservation });
  const tree = render({});
  const serialized = JSON.stringify(tree);
  assert.doesNotMatch(serialized, /A6API:\s*0/, "Visible card text must replace raw A6API: 0 prefix with friendly gateway badge");
  assert.match(serialized, /本地出口观测/);
  assert.doesNotMatch(serialized,/零中转计费/);
  assert.match(serialized, /至少 0 tok/);
  assert.match(serialized, /1 个回合仅报告单边用量/);
  assert.equal(tree.children.filter((c) => c?.tag === "details").length, 2);
});

test("R13 P3: icons.js exports ContextRingSvg & PeerReviewSvg, and HarnessBoard / RulesInspector refine form & copy polish", async () => {
  globalThis.r13P3React = createReactStub();
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier.includes("jsx-runtime")) {
        return { url: "data:text/javascript,export const n=()=>globalThis.r13P3React;", shortCircuit: true };
      }
      if (specifier.includes("button-")) {
        return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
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
  for (const name of ["ContextRingSvg", "PeerReviewSvg"]) {
    assert.equal(typeof icons[name], "function", `Expected ${name} in frontend/ui/icons.js`);
    const svg = icons[name]({});
    assert.equal(svg.type, "svg");
    assert.equal(svg.props["aria-hidden"], "true");
  }

  const instrSrc = fs.readFileSync(path.join(HERE, "ui/agent-instructions.in.js"), "utf8");
  assert.match(instrSrc, /生效指令与渐进规则链/);

  const harnessSrc = fs.readFileSync(path.join(HERE, "ui/harness-board.js"), "utf8");
  assert.match(harnessSrc, /"aria-label":\s*"本轮研究目标"[\s\S]{0,160}rounded-xl border/);
});

test("conversation and inspector share a scoped lane read until the last observer leaves",async()=>{
  const [{subscribeLanes:subscribe}]=await loadShell("subagents-open.js");
  const calls=[],seenA=[],seenB=[];
  const request=(_,args,signal)=>new Promise(resolve=>calls.push({args,signal,resolve}));
  const leaveA=subscribe(request,"project","chat",v=>seenA.push(v));
  const leaveB=subscribe(request,"project","chat",v=>seenB.push(v));
  assert.equal(calls.length,1);
  calls[0].resolve({revision:"1",swimlanes:{lanes:[{childId:"worker",status:"running"}]}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(seenA,seenB);assert.equal(seenB.length,1);
  assert.equal(calls[1].args.args.afterRevision,"1");
  const leaveC=subscribe(request,"project","other",()=>{});
  assert.equal(calls.length,3);assert.equal(calls[2].args.args.chat,"other");
  leaveA();assert.equal(calls[1].signal.aborted,false);
  leaveB();assert.equal(calls[1].signal.aborted,true);
  assert.equal(calls[2].signal.aborted,false);leaveC();
});
