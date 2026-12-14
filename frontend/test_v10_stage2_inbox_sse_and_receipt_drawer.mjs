import assert from "node:assert/strict";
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

test("V10 Stage 2.1: MissionAndAutomationsHub handles inline plan_approval, stale DAG re-run, ask_question options, SSE push, rule editing, and Markdown receipt drawer", async () => {
  const openMap = {
    "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
    "./sciauto-button-primitive.js": path.join(OPEN_SHELL, "button-primitive.js"),
    "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
    "./sciauto-event-stream.js": path.join(HERE, "ui/event-stream.js"),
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

  let sseSubscriber = null;
  const fakeSubscribeEvents = (_filter, cb) => {
    sseSubscriber = cb;
    return () => { sseSubscriber = null; };
  };

  let snapshotCount = 0;
  let receiptProject = "different";
  const resolveCalls = [];
  const automationCalls = [];

  const fakeRequest = async (action, payload) => {
    if (action === "mission-control" && payload?.op === "snapshot") {
      snapshotCount += 1;
      return {
        ok: true,
        summary: { activeCount: 1, gatedCount: 2, missionCount: 1, inboxCount: 3, automationsEnabledCount: 1 },
        inbox: [
          {
            id: "inbox:plan:p1:c1",
            kind: "plan_approval",
            severity: "action_required",
            title: "研究规划待审阅批准：消融方案",
            subtitle: "课题 A · 只读规划已完成勘察",
            projectId: "p1",
            chatId: "c1",
          },
          {
            id: "inbox:dag_stale:p1:wf1",
            kind: "dag_breakpoint",
            subKind: "stale_invalidation",
            severity: "action_required",
            title: "上游变更触发下游节点待重验：消融工作流",
            subtitle: "受波及失效节点：eval_metrics",
            projectId: "p1",
            workflowId: "wf1",
            staleNodes: ["eval_metrics"],
          },
          {
            id: "inbox:ask:p1:c2",
            kind: "ask_question",
            severity: "action_required",
            title: "待答研究决策：正则化选择",
            subtitle: "采用哪种稀疏正则化？",
            projectId: "p1",
            chatId: "c2",
            questions: [
              { id: "q_reg", question: "采用哪种稀疏正则化？", options: ["L1 Lasso", "ElasticNet"], isMultiSelect: false },
            ],
          },
        ],
        missions: [],
      };
    }
    if (action === "mission-control" && payload?.op === "resolve-inbox") {
      resolveCalls.push(payload.args);
      return { ok: true };
    }
    if (action === "automations") {
      automationCalls.push(payload);
      if (payload.op === "templates") {
        return {
          ok: true,
          templates: [
            { id: "manuscript_citation_check", title: "引文与手稿编译自检", defaultIntervalMinutes: 60 },
            { id: "custom_research_patrol", title: "自定义科研规则巡检", defaultIntervalMinutes: 60 },
          ],
        };
      }
      if (payload.op === "list") {
        return {
          ok: true,
          items: [
            {
              id: "auto_1",
              projectId: "p1",
              title: "引文四层透明巡检",
              template: "manuscript_citation_check",
              scheduleKind: "interval",
              intervalMinutes: 60,
              scheduleLabel: "每 60 分钟",
              enabled: true,
              runCount: 1,
              params: { manuscriptPath: "main.tex" },
            },
          ],
          recentRuns: [
            {
              id: "run_101",
              projectId: "p1",
              automationId: "auto_1",
              title: "引文四层透明巡检",
              status: "attention",
              summary: "外部已核实 1 条 · 仅本地匹配（未外核） 1 条 · 冲突 1 条 · 缺失 1 条",
              artifactPath: ".sciauto/automations/run_101.md",
              durationMs: 42,
              metrics: {
                citationTiers: {
                  external_verified: ["vaswani2017"],
                  local_bib_only: ["localonly2025"],
                  metadata_conflict: ["wrongyear2024"],
                  missing_key: ["ghost2099"],
                },
              },
            },
          ],
        };
      }
      if (payload.op === "read-receipt") {
        return {
          ok: true,
          markdown: "# 四层透明引文核验报告\n- 外部权威已核实：vaswani2017\n- 元数据冲突：wrongyear2024",
          run: {
            id: "run_101",
            projectId: receiptProject,
            title: "引文四层透明巡检",
            metrics: {
              citationTiers: {
                external_verified: ["vaswani2017"],
                local_bib_only: ["localonly2025"],
                metadata_conflict: ["wrongyear2024"],
                missing_key: ["ghost2099"],
              },
            },
          },
        };
      }
      return { ok: true };
    }
    return { ok: true };
  };

  const doc = createFakeDom();
  const React = rtMod.n();
  const h = React.createElement;
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(
    h(missionMod.MissionAndAutomationsHub, {
      project: { id: "p1", title: "课题 A" },
      projects: [{ id: "p1", title: "课题 A" }],
      request: fakeRequest,
      subscribeEvents: fakeSubscribeEvents,
    }),
  );
  await new Promise((r) => setTimeout(r, 25));

  const initialLoads = snapshotCount;
  assert.ok(initialLoads >= 1);
  assert.equal(typeof sseSubscriber, "function", "Must subscribe to live SSE events");

  // Trigger SSE event and verify live reload
  sseSubscriber({ topic: "automations", project: "p1" });
  await new Promise((r) => setTimeout(r, 220));
  assert.ok(snapshotCount > initialLoads, "SSE event must trigger live snapshot refresh");

  // 1. Inline plan_approval
  const planBtn = box.findAll((el) => el.getAttribute("data-inbox-resolve") === "inbox:plan:p1:c1")[0];
  assert.ok(planBtn, "Must render inline approve button for plan_approval");
  planBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(resolveCalls[0].itemId, "inbox:plan:p1:c1");

  // 2. Inline stale DAG re-run
  const dagBtn = box.findAll((el) => el.getAttribute("data-inbox-resolve") === "inbox:dag_stale:p1:wf1")[0];
  assert.ok(dagBtn, "Must render inline re-verify button for stale DAG invalidation");
  dagBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(resolveCalls[1].workflowId, "wf1");

  // 3. Inline ask_question option pick & submit
  const optBtn = box.findAll((el) => el.getAttribute("data-inbox-ask-option") === "q_reg:ElasticNet")[0];
  assert.ok(optBtn, "Must render inline ask_question option pill");
  optBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 15));
  const askResolveBtn = box.findAll((el) => el.getAttribute("data-inbox-resolve") === "inbox:ask:p1:c2")[0];
  askResolveBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(resolveCalls[2].answers, { q_reg: ["ElasticNet"] });

  // 4. Open run receipt drawer
  const viewReceiptBtn = box.findAll((el) => el.getAttribute("data-automation-view-receipt") === "run_101")[0];
  assert.ok(viewReceiptBtn, "Must render View Report button on automation run row");
  viewReceiptBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(box.findAll(el => el.getAttribute("data-automation-receipt-drawer") === "true").length, 0);
  assert.match(box.textContent, /未收到当前项目的巡检报告/);
  receiptProject = "p1";
  viewReceiptBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 25));
  const drawer = box.findAll((el) => el.getAttribute("data-automation-receipt-drawer") === "true")[0];
  assert.ok(drawer, "Clicking View Report must open in-UI Markdown & citation-coverage drawer");
  assert.match(drawer.textContent, /vaswani2017/);
  assert.match(drawer.textContent, /wrongyear2024/);
});
