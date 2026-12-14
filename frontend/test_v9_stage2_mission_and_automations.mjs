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
    documentElement: { dataset: {}, classList: { toggle() {} } },
    createElement: (t) => new El(t, doc),
    createElementNS: (_ns, t) => new El(t, doc),
    createTextNode: (v) => new Txt(v, doc),
    addEventListener() {},
    removeEventListener() {},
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
      if (n.parentNode) n.parentNode.removeChild(n);
      const i = this.childNodes.indexOf(ref);
      n.parentNode = this;
      this.childNodes.splice(i >= 0 ? i : this.childNodes.length, 0, n);
      return n;
    }
    replaceChild(n, old) {
      const i = this.childNodes.indexOf(old);
      if (n.parentNode) n.parentNode.removeChild(n);
      old.parentNode = null;
      n.parentNode = this;
      if (i >= 0) this.childNodes[i] = n;
      return old;
    }
    removeChild(c) {
      const i = this.childNodes.indexOf(c);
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

test("V9 Stage 2.1: mission-and-automations.js renders Mission Control cards, Attention Inbox inline actions, and Automations Run Now", async () => {
  const openMap = {
    "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
    "./sciauto-button-primitive.js": path.join(OPEN_SHELL, "button-primitive.js"),
    "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
  };
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, missionMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    missionMod = await import("./ui/mission-and-automations.js");
  } finally {
    hooks.deregister();
  }

  const rpcCalls = [];
  const fakeRequest = async (action, payload) => {
    rpcCalls.push([action, payload]);
    if (action === "mission-control" && payload?.op === "snapshot") {
      return {
        ok: true,
        summary: { activeCount: 1, gatedCount: 1, inboxCount: 2, automationsEnabledCount: 1 },
        inbox: [
          {id:"decision",kind:"ask_question",title:"请选择分组",projectId:"p1",chatId:"c1",
           questions:[{id:"group",question:"使用哪组",options:["组甲","组乙"]}]},
          {
            id: "inbox:mem:1",
            kind: "memory_proposal",
            severity: "action_required",
            title: "待审假设提案：低温退火降低晶界缺陷",
            subtitle: "超快光谱课题 · 置信度 0.88",
            projectId: "p1",
            proposalId: "prop_1",
          },
          {
            id: "inbox:auto:1",
            kind: "automation_alert",
            severity: "warn",
            title: "引文完备性巡检发现缺失键 MissingKey2026",
            subtitle: "main.tex · 刚刚",
            projectId: "p1",
            alertId: "al_1",
          },
        ],
        missions: [
          {
            id: "m:c1",
            kind: "session",
            projectId: "p1",
            projectTitle: "超快光谱课题",
            chatId: "c1",
            title: "飞秒瞬态吸收全局拟合",
            model: "GPT-5.4",
            status: "running",
            stepProgress: { done: 2, total: 4, label: "2 / 4" },
            focus: "执行奇异值分解与动力学组分拟合",
            diffStats: { filesChanged: 2, additions: 48, deletions: 9 },
            elapsedLabel: "1m 24s",
          },
        ],
      };
    }
    if (action === "automations" && payload?.op === "list") {
      return {
        ok: true,
        items: [
          {
            id: "auto_1",
            title: "每日手稿引文自检",
            template: "manuscript_citation_check",
            scheduleKind: "manual", intervalMinutes: 720, scheduleLabel: "仅手动运行",
            enabled: true,
            runCount: 3,
            lastStatus: "attention",
            lastSummary: "发现 1 处未定义引文键 MissingKey2026",
          },
        ],
        recentRuns: [
          {
            id: "run_1",
            automationId: "auto_1",
            title: "每日手稿引文自检",
            status: "attention",
            durationMs: 42,
            summary: "发现 1 处未定义引文键 MissingKey2026",
            artifactPath: ".sciauto/automations/run_1.md",
          },
        ],
      };
    }
    if (action === "automations" && payload?.op === "templates") {
      return {
        ok: true,
        templates: [
          { id: "manuscript_citation_check", title: "引文与手稿编译自检", defaultIntervalMinutes: 60 },
          { id: "literature_watch", title: "前沿文献定时追踪", defaultIntervalMinutes: 720 },
        ],
      };
    }
    if (action === "automations" && payload?.op === "run-now") {
      return { ok: true, skippedInFlight: true, message: "巡检已在运行，跳过重复触发" };
    }
    if (action === "automations" && payload?.op === "update") {
      return {ok:true, automation:{id:payload.args.id}};
    }
    if (action === "mission-control" && payload?.op === "resolve-inbox") {
      return { ok: true };
    }
    return { ok: true };
  };

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(
    h(missionMod.MissionAndAutomationsHub, {
      project: { id: "p1", title: "超快光谱课题", role: "owner" },
      projects: [{ id: "p1", title: "超快光谱课题", role: "owner" }],
      request: fakeRequest,
      onOpenSession: () => {},
    }),
  );
  await new Promise((r) => setTimeout(r, 20));

  assert.equal(box.findAll((el) => el.getAttribute("data-mission-control-wall") === "true").length, 1);
  assert.equal(box.findAll((el) => el.getAttribute("data-attention-inbox") === "true").length, 1);
  assert.equal(box.findAll((el) => el.getAttribute("data-automations-panel") === "true").length, 1);
  assert.match(box.textContent, /飞秒瞬态吸收全局拟合/);
  assert.match(box.textContent, /\+48/);
  assert.match(box.textContent, /-9/);
  assert.match(box.textContent, /MissingKey2026/);
  const resolveQuestion = () => box.findAll(el=>el.getAttribute("data-inbox-resolve")==="decision")[0];
  resolveQuestion().dispatchEvent({type:"click"});
  await new Promise(r=>setTimeout(r,10));
  assert.ok(!rpcCalls.some(([,p])=>p?.op==="resolve-inbox" && p.args.itemId==="decision"),
    "No answer can be submitted without a selection");
  for (let n = 0; n < 2; n++) {
    root.render(h(missionMod.MissionAndAutomationsHub, {
      project:{id:"p1",title:"超快光谱课题",role:"owner"},request:fakeRequest,
      onSummaryChange:()=>{},
    }));
    await new Promise(r=>setTimeout(r,15));
  }
  assert.equal(rpcCalls.filter(([act,p])=>act==="mission-control" && p.op==="snapshot").length,1);
  box.findAll(el=>el.getAttribute("data-inbox-ask-option")==="group:组乙")[0].dispatchEvent({type:"click"});
  await new Promise(r=>setTimeout(r,10));
  resolveQuestion().dispatchEvent({type:"click"});
  await new Promise(r=>setTimeout(r,10));
  const response=rpcCalls.find(([,p])=>p?.op==="resolve-inbox" && p.args.itemId==="decision");
  assert.deepEqual(response[1].args.answers, {group:["组乙"]});

  // Click Run Now on auto_1
  const runBtn = box.findAll((el) => el.getAttribute("data-automation-run-now") === "auto_1")[0];
  assert.ok(runBtn, "Automation card must expose Run Now button");
  runBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(rpcCalls.some(([act, p]) => act === "automations" && p?.op === "run-now" && p?.args?.id === "auto_1"));

  assert.match(box.textContent, /跳过重复触发/);
  box.findAll(el => el.getAttribute("data-automation-edit") === "auto_1")[0].dispatchEvent({type:"click"});
  await new Promise(r => setTimeout(r, 10));
  box.findAll(el => el.getAttribute("data-automation-edit-form") === "auto_1")[0].dispatchEvent({type:"submit"});
  await new Promise(r => setTimeout(r, 10));
  const edited = rpcCalls.find(([,p]) => p.op === "update")[1].args;
  assert.deepEqual(edited, {id:"auto_1", title:"每日手稿引文自检"}, "renaming must not rewrite manual scheduling or hidden params");

  // Click inline approve on inbox:mem:1
  const approveBtn = box.findAll((el) => el.getAttribute("data-inbox-resolve") === "inbox:mem:1")[0];
  assert.ok(approveBtn, "Inbox row must expose inline resolve action");
  approveBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(rpcCalls.some(([act, p]) => act === "mission-control" && p?.op === "resolve-inbox"));

  root.unmount();
});

test("V9 Stage 2.2: Track A and Track B sidebars, routers, and command palette mount Mission Control & Inbox count badge", async () => {
  const shellInSrc = fs.readFileSync(path.join(HERE, "ui/shell.in.js"), "utf8");
  assert.match(shellInSrc, /data-sidebar-mission-control/, "Track A shell.in.js must expose Mission Control sidebar entry");
  assert.match(shellInSrc, /data-inbox-badge/, "Track A shell.in.js must render live Inbox count badge when > 0");
  assert.match(shellInSrc, /\/\* NAVIGATION \*\//, "Track A shell.in.js must preserve NAVIGATION anchor");

  const appSrc = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  assert.match(appSrc, /\/mission-control/, "Track A app.js must route /mission-control");

  const routerSrc = fs.readFileSync(path.join(OPEN_SHELL, "router/spa-router.js"), "utf8");
  assert.match(routerSrc, /\/mission-control/, "Track B spa-router.js must register /mission-control primary workspace");

  const paletteSrc = fs.readFileSync(path.join(OPEN_SHELL, "components/command-palette.js"), "utf8");
  assert.match(paletteSrc, /\/mission-control/, "Track B CommandPaletteModal must expose /mission-control quick surface");
});
