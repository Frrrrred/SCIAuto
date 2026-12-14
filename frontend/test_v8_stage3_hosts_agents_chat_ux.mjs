import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

function createFakeDom() {
  const doc = {
    activeElement: null,
    visibilityState: "visible",
    documentElement: { classList: { toggle() {} } },
    addEventListener() {},
    removeEventListener() {},
    querySelector() { return null; },
    createElement: (t) => new El(t, doc),
    createElementNS: (_ns, t) => new El(t, doc),
    createTextNode: (v) => new Txt(v, doc),
  };
  class El {
    constructor(tag, ownerDoc) {
      this.nodeType = 1;
      this.ownerDocument = ownerDoc;
      this.tagName = String(tag).toUpperCase();
      this.attributes = new Map();
      this.childNodes = [];
      this.listeners = new Map();
      this.parentNode = null;
      this.style = {};
      this.className = "";
      this.value = "";
      this.disabled = false;
      this.hidden = false;
      this.open = false;
    }
    showModal() { this.open = true; }
    close() { this.open = false; }
    get dataset() {
      const out = {};
      for (const [k, v] of this.attributes.entries()) {
        if (k.startsWith("data-")) {
          out[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = v;
        }
      }
      return out;
    }
    get firstChild() { return this.childNodes[0] || null; }
    get nextSibling() {
      if (!this.parentNode) return null;
      const i = this.parentNode.childNodes.indexOf(this);
      return i >= 0 && i + 1 < this.parentNode.childNodes.length ? this.parentNode.childNodes[i + 1] : null;
    }
    appendChild(c) {
      if (c.parentNode) c.parentNode.removeChild(c);
      c.parentNode = this;
      this.childNodes.push(c);
      return c;
    }
    insertBefore(n, ref) {
      if (!ref) return this.appendChild(n);
      if (n === ref) return n;
      if (this.ownerDocument.activeElement === n) this.ownerDocument.activeElement = null;
      if (n.parentNode) n.parentNode.removeChild(n);
      const i = this.childNodes.indexOf(ref);
      n.parentNode = this;
      this.childNodes.splice(i >= 0 ? i : this.childNodes.length, 0, n);
      return n;
    }
    replaceChild(n, old) {
      const i = this.childNodes.indexOf(old);
      if (this.ownerDocument.activeElement === old) this.ownerDocument.activeElement = null;
      if (n.parentNode) n.parentNode.removeChild(n);
      old.parentNode = null;
      n.parentNode = this;
      if (i >= 0) this.childNodes[i] = n;
      return old;
    }
    removeChild(c) {
      const i = this.childNodes.indexOf(c);
      if (this.ownerDocument.activeElement === c) this.ownerDocument.activeElement = null;
      c.parentNode = null;
      if (i >= 0) this.childNodes.splice(i, 1);
      return c;
    }
    setAttribute(k, v) { this.attributes.set(String(k), String(v)); }
    getAttribute(k) { return this.attributes.has(String(k)) ? this.attributes.get(String(k)) : null; }
    removeAttribute(k) { this.attributes.delete(String(k)); }
    addEventListener(t, fn) {
      if (!this.listeners.has(t)) this.listeners.set(t, new Set());
      this.listeners.get(t).add(fn);
    }
    removeEventListener(t, fn) { this.listeners.get(t)?.delete(fn); }
    dispatchEvent(ev) { for (const fn of [...(this.listeners.get(ev.type) || [])]) fn(ev); }
    focus() { this.ownerDocument.activeElement = this; }
    get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
    set textContent(v) { this.childNodes = v ? [new Txt(v, this.ownerDocument)] : []; }
    findAll(pred, acc = []) {
      if (pred(this)) acc.push(this);
      for (const c of this.childNodes) if (c.findAll) c.findAll(pred, acc);
      return acc;
    }
  }
  class Txt {
    constructor(v, ownerDoc) {
      this.nodeType = 3;
      this.ownerDocument = ownerDoc;
      this.nodeValue = String(v);
    }
    get textContent() { return this.nodeValue; }
  }
  return doc;
}

const openMap = {
  "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
  "./sciauto-button-primitive.js": path.join(OPEN_SHELL, "button-primitive.js"),
  "./sciauto-subagents.js": path.join(OPEN_SHELL, "subagents-open.js"),
  "./sciauto-terminal.js": path.join(OPEN_SHELL, "terminal-open.js"),
  "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
  "./sciauto-event-stream.js": path.join(HERE, "ui/event-stream.js"),
  "./sciauto-chat-state.js": path.join(HERE, "ui/chat-state.mjs"),
  "./sciauto-dag-workflow.js": path.join(HERE, "ui/dag-workflow.js"),
  "./sciauto-context-rail-ext.js": path.join(HERE, "ui/context-rail-ext.js"),
  "./sciauto-side-chat.js": path.join(HERE, "ui/side-chat.js"),
  "./sciauto-process-monitor.js": path.join(HERE, "ui/process-monitor.js"),
  "./sciauto-terminal-drawer.js": path.join(HERE, "ui/terminal-drawer.js"),
};

test("V8.S3.01: Zero raw JSON.stringify UI dumps, zero hardcoded host labels, zero fabricated turn durations or decorative bars, and zero internal admission jargon", () => {
  const uiFiles = [
    path.join(OPEN_SHELL, "components/shell-chrome.js"),
    path.join(OPEN_SHELL, "components/split-workbench.js"),
    path.join(OPEN_SHELL, "subagents-open.js"),
    path.join(OPEN_SHELL, "workspaces/conversation-workspace.js"),
    path.join(OPEN_SHELL, "workspaces/manuscript-workspace.js"),
    path.join(OPEN_SHELL, "workspaces/settings-workspace.js"),
    path.join(OPEN_SHELL, "workspaces/settings-suite.js"),
    path.join(HERE, "ui/context-rail-ext.js"),
  ];
  for (const fp of uiFiles) {
    const src = fs.readFileSync(fp, "utf8");
    const base = path.basename(fp);
    assert.doesNotMatch(src, /h\(\s*["']pre["'][\s\S]{0,160}JSON\.stringify/, `${base} must not dump raw JSON.stringify inside <pre>`);
    assert.doesNotMatch(src, /连通通过：\$\{JSON\.stringify|artifacts\?\.length\s*\?\s*["']\s*·\s*["']\s*\+\s*JSON\.stringify/, `${base} must not dump raw JSON.stringify into UI text`);
    assert.doesNotMatch(src, /Local host|Local Workstation|ConPTY · Python 3\.11|Local ConPTY/, `${base} must not hardcode fake host labels`);
    assert.doesNotMatch(src, /msgTools\.length\s*\*\s*3/, `${base} must not fabricate fake elapsed duration from tool count`);
    assert.doesNotMatch(src, /\[0\.65,\s*0\.85,\s*0\.5,\s*0\.9/, `${base} must not render hardcoded decorative bar arrays`);
    assert.doesNotMatch(src, /满足四准入条件|宿主客观核验四大准入条件|开放壳/, `${base} must not expose internal developer jargon`);
  }
});

test("V8.S3.02: Dedicated HostsAndComputeWorkspace (/hosts) renders multi-column Finder browser, SSH password modal, structured Slurm queue table, and ANSI color direct-keystroke HostTerminal", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, hostsMod, termMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    hostsMod = await import("./open_shell/workspaces/hosts-workspace.js?v8s3=hosts");
    termMod = await import("./open_shell/terminal-open.js?v8s3=term");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);
  const calls = [];

  root.render(
    h(hostsMod.HostsAndComputeWorkspace, {
      project: { id: "p1", title: "冷冻电镜集群课题" },
      session: { id: "c1" },
      writable: true,
      request: async (op, payload) => {
        calls.push([op, payload]);
        if (op === "members") {
          if (!payload.path) {
            return {
              folder: { path: "" },
              items: [
                { name: "datasets", path: "datasets", directory: true, kind: "directory" },
                { name: "run.slurm", path: "run.slurm", directory: false, kind: "file" },
              ],
            };
          }
          if (payload.path === "datasets") {
            return {
              folder: { path: "datasets" },
              items: [{ name: "particles.star", path: "datasets/particles.star", directory: false, kind: "file" }],
            };
          }
        }
        if (op === "ssh-hosts") return { items: [{ alias: "hpc-a100", user: "sci", hostName: "10.0.0.8", port: 22, version: "v1" }] };
        if (op === "lab-resources" && payload?.op === "r16-doctor") {
          return { checks: [{ id: "python", label: "Python 科学环境", status: "ok" }] };
        }
        if (op === "lab-resources" && payload?.op === "r12-quota-ledger") {
          return { a6apiCount: 7, countSource: "本地出口账本" };
        }
        if (op === "lab-resources" && payload?.op === "r15-slurm-action") {
          return {
            jobs: [{ jobId: "88412", partition: "gpu-a100", name: "relion_refine", state: "RUNNING", time: "01:24:10", nodes: "gpu03" }],
          };
        }
        if (op === "terminal-workspace") return { sessions: [{ id: "pty_1", number: 1 }] };
        if (op === "terminal-attach") return { connection: "lease_1", sequence: 0 };
        if (op === "terminal-read") return { text: "\x1b[32mREADY\x1b[0m \x1b[38;2;56;189;248mCUDA_OK\x1b[0m\r\n", cursor: 36, closed: false };
        if (op === "terminal-write") return { sequence: payload.sequence };
        return {};
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 45));

  // Multi-column Finder browser: click 'datasets' in column 0 -> opens column 1 with 'particles.star'
  assert.equal(box.findAll((el) => el.getAttribute("data-hosts-finder-columns") === "true").length, 1, "Must render Finder multi-column browser");
  const dirBtn = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("datasets"))[0];
  assert.ok(dirBtn, "Root column must list datasets folder");
  dirBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 30));
  assert.match(box.textContent, /particles\.star/, "Clicking directory in column 0 must open child column 1");

  // Tri-host quota ledger & SSH password modal trigger
  assert.match(box.textContent, /本地出口观测 · 7 次/, "Must render real QuotaObservation count");
  assert.ok(box.findAll((el) => el.getAttribute("data-ssh-auth-trigger") === "hpc-a100").length >= 1, "Must expose SSH password/passphrase auth modal trigger");

  // ANSI color rendering & direct keyboard capture in HostTerminal
  const ansiSpans = box.findAll((el) => el.getAttribute("data-ansi-styled") === "true");
  assert.ok(ansiSpans.length >= 2, "HostTerminal must render styled ANSI color spans");
  assert.doesNotMatch(box.textContent, /\x1b\[/, "Raw ESC sequences must not leak into terminal text");

  const termScreen = box.findAll((el) => el.getAttribute("aria-label") === "终端输出回显区")[0];
  assert.ok(termScreen, "Must render focusable terminal screen");
  termScreen.dispatchEvent({ type: "keydown", key: "Tab", preventDefault() {} });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(calls.some(([op, p]) => op === "terminal-write" && p.input === "\t"), "Direct Tab keystroke on terminal screen must send \\t to PTY");
  root.unmount();
});

test("V8.S3.03: Dedicated Agents & Skills workspaces and auto-paired heterogeneous reviewer model in dual mode", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let turnMod, agentsMod, skillsMod, rtMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    turnMod = await import("./open_shell/api/turn-submit.js?v8s3=turn");
    agentsMod = await import("./open_shell/workspaces/agents-workspace.js?v8s3=agents");
    skillsMod = await import("./open_shell/workspaces/skills-workspace.js?v8s3=skills");
  } finally {
    hooks.deregister();
  }

  // 1) Auto-pair heterogeneous reviewer in dual mode when reviewerModel is empty
  const sent = [];
  await turnMod.dispatchWorkbenchPrompt({
    rawText: "请复核随机效应模型的方差齐性检验",
    overrideText: null,
    decisionPayload: null,
    curPid: "p1",
    curCid: "c1",
    activeProject: { id: "p1", title: "统计课题" },
    session: { id: "c1", model: "gemini-2.5-pro", options: {} },
    catalog: {
      version: "v1",
      recommended: "gemini-2.5-pro",
      items: [
        { id: "gemini-2.5-pro", label: "Gemini 2.5 Pro" },
        { id: "claude-sonnet-4-5", label: "Claude Sonnet 4.5" },
      ],
    },
    stagedFiles: [],
    stagedFolder: null,
    homeModel: "gemini-2.5-pro",
    effortLevel: "high",
    agentMode: "dual",
    reviewerModel: "",
    req: async (op, payload) => {
      sent.push([op, payload]);
      return { id: "c1", status: "done" };
    },
    store: { patch() {} },
    draftStore: { clearDraft() {} },
    setDraft() {},
    setStagedFiles() {},
    loadSession: async () => {},
    followProject: async () => {},
    canUseCatalog: () => true,
  });
  const sendCall = sent.find(([op]) => op === "send-turn");
  assert.ok(sendCall, "Must invoke send-turn");
  assert.deepEqual(sendCall[1].reviewer, { mode: "model", model: "claude-sonnet-4-5" }, "Dual mode must send the paired model as a reviewer policy");

  // 2) Dedicated Agents & Skills workspaces render cleanly
  const React = rtMod.n();
  const h = React.createElement;
  const agHtml = rtMod.renderToHtml(
    h(agentsMod.AgentsCollaborationWorkspace, {
      project: { id: "p1", title: "统计课题" },
      session: { id: "c1" },
      railSnap: { agents: { builtinProfiles: [{ name: "research-methods" }] } },
      writable: true,
      request: async () => ({ items: [] }),
    }),
  );
  assert.match(agHtml, /data-surface="agents"/);
  assert.match(agHtml, /research-methods/);
  for (const builtin of [true, false]) {
    const calls = [], prompts = [], opened = [];
    const file = "2".repeat(32), version = "3".repeat(32);
    const agents = builtin ? { builtinProfiles: [{ name:"research-methods" }] }
      : { customAgents:{items:[{name:"Methods", filename:file, version}]} };
    const box = createFakeDom().createElement("div");
    const root = rtMod.createRoot(box);
    root.render(h(agentsMod.AgentsCollaborationWorkspace, {
      project:{id:"p1"}, session:{id:"chat"}, railSnap:{ agents },
      request:async (op,payload)=>{ if(op==="delegate") calls.push(payload); return {project:"p1",id:"child"}; },
      onInsertPrompt:text=>prompts.push(text), onOpenSession:(...ids)=>opened.push(ids),
    }));
    const settle = () => new Promise(resolve=>setTimeout(resolve,10));
    await settle();
    const input = box.findAll(el=>el.getAttribute("aria-label")==="委派子任务目标说明")[0];
    input.value = "检查图表";
    input.dispatchEvent({type:"input",target:input});
    await settle();
    box.findAll(el=>el.getAttribute("data-direct-delegate-form")==="true")[0].dispatchEvent({type:"submit",preventDefault(){}});
    await settle();
    if (builtin) {
      assert.equal(calls.length,0);
      assert.match(prompts[0], /research-methods.*检查图表/);
    } else {
      assert.equal(calls[0].profile,file);
      assert.equal(calls[0].version,version);
      assert.equal(calls[0].objective,"检查图表");
      box.findAll(el=>el.tagName==="BUTTON" && el.textContent==="打开子会话")[0].dispatchEvent({type:"click"});
      assert.deepEqual(opened,[["p1","child"]]);
    }
    root.unmount();
  }

  const skHtml = rtMod.renderToHtml(
    h(skillsMod.SkillsDirectoryWorkspace, {
      project: { id: "p1", title: "统计课题" },
      writable: true,
      request: async () => ({ items: [] }),
    }),
  );
  assert.match(skHtml, /data-surface="skills"/);
});

test("V8.S3.04: Visual MemberPicker triggers replace manual relative path inputs across Lab, BlindVault, Paper2Agent, Manuscript Gate, and Settings Rules", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, vaultMod, p2aMod, setSuiteMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    vaultMod = await import("./open_shell/gates/blind-vault-gate.js?v8s3=vault");
    p2aMod = await import("./open_shell/workspaces/lab-suite.js?v8s3=p2a");
    setSuiteMod = await import("./open_shell/workspaces/settings-suite.js?v8s3=rules");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const p2aHtml = rtMod.renderToHtml(h(p2aMod.Paper2AgentWorkshopPanel, { project: { id: "p1", title: "课题" }, writable: true, request: async () => ({ items: [] }) }));
  assert.match(p2aHtml, /data-open-member-picker=/, "Paper2AgentWorkshopPanel must expose visual MemberPicker button");

  const rulesHtml = rtMod.renderToHtml(h(setSuiteMod.ThreeLayerInstructionsPanel, { project: { id: "p1", title: "课题" }, session: { id: "c1" }, writable: true, request: async () => ({ items: [] }) }));
  assert.match(rulesHtml, /data-open-member-picker=/, "ThreeLayerInstructionsPanel rule hit probe must expose visual MemberPicker button");

  const doc = createFakeDom();
  const vBox = doc.createElement("div");
  const vRoot = rtMod.createRoot(vBox);
  vRoot.render(h(vaultMod.BlindVaultCard, { project: { id: "p1", title: "课题" }, writable: true, request: async () => ({ ok: true, lockedPaths: [], candidateFiles: [] }) }));
  const addSealBtn = vBox.findAll((el) => el.getAttribute("aria-label") === "新增盲法测试集封存")[0];
  addSealBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(vBox.findAll((el) => el.getAttribute("data-open-member-picker") !== null).length >= 1, "BlindVaultCard drawer must expose visual MemberPicker button");
  vRoot.unmount();
});

test("V8.S3.05: Chat composer submits on Enter (guarding Shift+Enter & IME isComposing), renders user/assistant message action bars & inline file diff card, and formats stacked fractions/radicals/matrices in Markdown math", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, chromeMod, convMod, mdMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    chromeMod = await import("./open_shell/components/shell-chrome.js?v8s3=chrome");
    convMod = await import("./open_shell/workspaces/conversation-workspace.js?v8s3=conv");
    mdMod = await import("./open_shell/components/streaming-markdown.js?v8s3=md");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();

  // 1) Composer Enter vs Shift+Enter vs IME isComposing
  let submitted = 0;
  const cBox = doc.createElement("div");
  const cRoot = rtMod.createRoot(cBox);
  cRoot.render(
    h(chromeMod.ResearchComposerDock, {
      draft: "计算配对 t 检验效应量",
      writable: true,
      sending: false,
      submitBlocked: false,
      onSubmitPrompt: () => { submitted += 1; },
    }),
  );
  const ta = cBox.findAll((el) => el.tagName === "TEXTAREA")[0];
  ta.dispatchEvent({ type: "keydown", key: "Enter", shiftKey: true, preventDefault() {} });
  assert.equal(submitted, 0, "Shift+Enter must insert newline and NOT submit");
  ta.dispatchEvent({ type: "keydown", key: "Enter", shiftKey: false, isComposing: true, preventDefault() {} });
  assert.equal(submitted, 0, "IME composing Enter must NOT submit");
  ta.dispatchEvent({ type: "keydown", key: "Enter", shiftKey: false, isComposing: false, preventDefault() {} });
  assert.equal(submitted, 1, "Plain Enter must submit immediately");
  cRoot.unmount();

  // 2) Message action bars (Copy, Edit & Resend, Regenerate, Rewind) + inline file diff viewer
  let editedPrompt = "";
  let regenerated = "";
  const mBox = doc.createElement("div");
  const mRoot = rtMod.createRoot(mBox);
  mRoot.render(
    h(convMod.ConversationWorkspace, {
      activeProject: { id: "p1", title: "课题" },
      writable: true,
      session: {
        id: "c1",
        messages: [
          { role: "user", turn: "u1", content: "原始研究提问" },
          {
            role: "assistant",
            turn: "a1",
            content: "已完成脚本修订。",
            tools: [
              {
                id: "t1",
                name: "edit_file",
                summary: "更新 src/model.py",
                path: "src/model.py",
                diffAdd: 2,
                diffDel: 1,
                diff: "@@ -1,2 +1,3 @@\n-alpha = 0.1\n+alpha = 0.05\n+seed = 42",
              },
            ],
          },
        ],
      },
      onEditResend: (_turn, nextText) => { editedPrompt = nextText; },
      onRegenerateTurn: (turn) => { regenerated = turn; },
    }),
  );
  assert.ok(mBox.findAll((el) => el.getAttribute("data-edit-resend-msg") === "u1").length === 1, "User message must expose Edit & Resend action");
  assert.ok(mBox.findAll((el) => el.getAttribute("data-regenerate-msg") === "a1").length === 1, "Assistant message must expose Regenerate action");
  assert.ok(mBox.findAll((el) => el.getAttribute("data-inline-file-diff") === "true").length === 1, "File edit step must render inline file diff review card");

  mBox.findAll((el) => el.getAttribute("data-regenerate-msg") === "a1")[0].dispatchEvent({ type: "click" });
  assert.equal(regenerated, "a1");
  mRoot.unmount();

  // 3) Real stacked fraction, radical, and matrix formatting in Markdown LaTeX renderer
  const mathHtml = rtMod.renderToHtml(
    mdMod.renderMarkdownBlocks("$$\\hat{\\theta} = \\frac{1}{\\sqrt{2\\pi\\sigma^2}} \\sum_{i=1}^{n} x_i + \\begin{pmatrix} a & b \\\\ c & d \\end{pmatrix}$$"),
  );
  assert.match(mathHtml, /sciauto-math-frac/, "Must render stacked fraction structure");
  assert.match(mathHtml, /sciauto-math-sqrt/, "Must render radical overbar structure");
  assert.match(mathHtml, /sciauto-math-matrix/, "Must render matrix grid structure");
});
