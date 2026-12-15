import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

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

const hooks = registerHooks({
  resolve(specifier, context, next) {
    if (specifier in openMap) {
      return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});

const rtMod = await import("./open_shell/jsx-runtime.js");
const cbMod = await import("./open_shell/gates/circuit-breaker-gate.js");
const settingsMod = await import("./open_shell/workspaces/settings-workspace.js");
const msMod = await import("./open_shell/workspaces/manuscript-workspace.js");
const wbMod = await import("./open_shell/open-workbench.js");
hooks.deregister();

const React = rtMod.n();
const h = React.createElement;

function createMiniDom() {
  const doc = {
    createElement: (t) => new El(t, doc),
    createElementNS: (_ns, t) => new El(t, doc),
    createTextNode: (v) => new Txt(v, doc),
  };
  class El {
    constructor(tag, ownerDoc) {
      this.nodeType = 1;
      this.ownerDocument = ownerDoc;
      this.tagName = tag.toUpperCase();
      this.attributes = new Map();
      this.children = [];
      this.childNodes = this.children;
      this.listeners = new Map();
      this.parentNode = null;
      this.style = {};
      this.value = "";
    }
    appendChild(c) {
      if (c.parentNode) c.parentNode.removeChild(c);
      c.parentNode = this;
      this.children.push(c);
      return c;
    }
    insertBefore(n, ref) {
      if (!ref) return this.appendChild(n);
      if (n === ref) return n;
      if (n.parentNode) n.parentNode.removeChild(n);
      const i = this.children.indexOf(ref);
      n.parentNode = this;
      this.children.splice(i >= 0 ? i : this.children.length, 0, n);
      return n;
    }
    replaceChild(n, old) {
      const i = this.children.indexOf(old);
      n.parentNode = this;
      if (i >= 0) this.children[i] = n;
      return old;
    }
    removeChild(c) {
      const i = this.children.indexOf(c);
      if (i >= 0) this.children.splice(i, 1);
      return c;
    }
    setAttribute(k, v) {
      this.attributes.set(k, String(v));
    }
    removeAttribute(k) {
      this.attributes.delete(k);
    }
    getAttribute(k) {
      return this.attributes.has(k) ? this.attributes.get(k) : null;
    }
    addEventListener(t, fn) {
      if (!this.listeners.has(t)) this.listeners.set(t, []);
      this.listeners.get(t).push(fn);
    }
    removeEventListener(t, fn) {
      const arr = this.listeners.get(t) || [];
      const i = arr.indexOf(fn);
      if (i >= 0) arr.splice(i, 1);
    }
    dispatchEvent(ev) {
      for (const fn of this.listeners.get(ev.type) || []) fn(ev);
    }
    get textContent() {
      return this.children.map((c) => c.textContent).join("");
    }
    set textContent(v) {
      this.children = v ? [new Txt(v, this.ownerDocument)] : [];
      this.childNodes = this.children;
    }
    findAll(pred, acc = []) {
      if (pred(this)) acc.push(this);
      for (const c of this.children) if (c.findAll) c.findAll(pred, acc);
      return acc;
    }
  }
  class Txt {
    constructor(v, ownerDoc) {
      this.nodeType = 3;
      this.ownerDocument = ownerDoc;
      this.nodeValue = String(v);
    }
    get textContent() {
      return this.nodeValue;
    }
  }
  return doc;
}

test("R22.S4.FE: Dual-view <60% stop-loss card renders switch-route action and Context Timeline renders real rounds/events/family", async () => {
  const prompts = [];
  const doc = createMiniDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);
  root.render(
    h(cbMod.CircuitBreakerGateCard, {
      circuitBreaker: {
        tripped: true,
        lowDualConfidence: true,
        userMessage: "双视角诊断信心均低于 60%，请切换备选路线。",
      },
      onFallbackToPlan: (p) => prompts.push(p),
    }),
  );

  const dualCards = box.findAll((el) => el.getAttribute("data-dual-view-stoploss") === "true");
  assert.equal(dualCards.length, 1, "lowDualConfidence must render [data-dual-view-stoploss='true']");
  assert.match(box.textContent, /60%/);
  const switchBtn = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("切换备选方案"))[0];
  assert.ok(switchBtn, "Must render 切换备选方案 button");
  switchBtn.dispatchEvent({ type: "click" });
  assert.equal(prompts.length, 1);
  assert.match(prompts[0], /备选方案/);

  // Settings workspace context timeline with real rounds, events and parent+child family
  const sBox = doc.createElement("div");
  const sRoot = rtMod.createRoot(sBox);
  sRoot.render(
    h(settingsMod.CapabilitiesAndSettingsWorkspace, {
      initialSection: "runtime",
      project: { id: "proj_1" },
      session: { id: "chat_1" },
      writable: true,
      request: async (_op, payload) => {
        const action = payload?.args?.action;
        if (action === "context-timeline") {
          return {
            cacheHitPct: 72,
            chatTimeline: [{ round: 1, requestedModel: "picked", model: "actual", inputTokens: 1200, cacheReadTokens: 900, outputTokens: 280 }],
            events: [{ afterRound: 1, kind: "skill_loaded", detail: "mve-design" }],
            family: { parent: "chat_1", parentTokens: 1480, familyTotalTokens: 1980, children: [{ chat: "sub_1", totalTokens: 500 }] },
          };
        }
        return { items: [] };
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 20));

  assert.equal(sBox.findAll((el) => el.getAttribute("data-timeline-rounds") === "true").length, 1);
  assert.equal(sBox.findAll((el) => el.getAttribute("data-timeline-events") === "true").length, 1);
  assert.match(sBox.textContent, /1,980|1980/);
  assert.match(sBox.textContent, /skill_loaded: mve-design/);
  assert.match(sBox.textContent, /cache 900/);
  assert.match(sBox.textContent, /picked → actual/);
});

test("R22.S6.FE: Early-boot composer input preserves draft across loadProject and renders single-@ mention popover", async () => {
  const doc = createMiniDom();
  const appBox = doc.createElement("div");
  const appRoot = rtMod.createRoot(appBox);

  appRoot.render(
    h(wbMod.OpenWorkbenchApp, {
      customRequest: async (op, payload) => {
        if (op === "projects") {
          await new Promise((r) => setTimeout(r, 25));
          return [{ id: "proj_default", title: "默认科研工程" }];
        }
        if (op === "open") {
          await new Promise((r) => setTimeout(r, 25));
          return { id: "proj_default", title: "默认科研工程", role: "owner", chats: [{ id: "chat_init", title: "初始会话" }] };
        }
        if (op === "conversation") {
          return { project:"proj_default", id: "chat_init", title: "初始会话", messages: [], goals: [], toolPermissions: { preset: "auto_edit" } };
        }
        if (op === "lab-resources" && payload?.op === "r16-mentions") {
          return { items: [{ kind: "skill", value: "literature-review", label: "@skill:literature-review", detail: "内置科研技能" }] };
        }
        return {};
      },
    }),
  );

  // User/QA fills textarea BEFORE `projects` + `open` finish (`curPid === ""`)
  const ta = appBox.findAll((el) => el.tagName === "TEXTAREA")[0];
  assert.ok(ta, "Composer textarea must exist immediately");
  ta.value = "@skill:";
  ta.dispatchEvent({ type: "input", target: ta });

  // Wait for `projects` -> `open` -> `conversation` -> `r16-mentions` (bounded poll to avoid parallel CPU-load flake)
  let popovers = [];
  let firstBtn = null;
  for (let i = 0; i < 25; i += 1) {
    await new Promise((r) => setTimeout(r, 40));
    popovers = appBox.findAll((el) => el.getAttribute("data-mention-popover") === "true");
    firstBtn = popovers[0]?.findAll((el) => el.tagName === "BUTTON")[0] || null;
    if (firstBtn?.textContent === "@skill:literature-review") break;
  }

  assert.equal(popovers.length, 1, "Mention popover must open once project finishes loading");
  assert.equal(firstBtn?.textContent, "@skill:literature-review", "Mention chip must not double-prefix @skill:@skill:");
  appRoot.unmount();
});

test("R22.S6.MS: Manuscript workspace renders paper_search res.items directly from research_mcp_server contract", async () => {
  const doc = createMiniDom();
  const mBox = doc.createElement("div");
  const mRoot = rtMod.createRoot(mBox);
  mRoot.render(
    h(msMod.ManuscriptAndLiteratureWorkspace, {
      project: { id: "p1" },
      session: { id: "c1" },
      writable: true,
      request: async (_op, payload) => {
        if (payload?.args?.action === "mcp-research" && payload?.args?.tool === "paper_search") {
          return { ok: true, count: 1, items: [{ title: "Attention Is All You Need", doi: "10.48550/arXiv.1706.03762", year: 2017, source: "arxiv" }] };
        }
        return { items: [] };
      },
    }),
  );
  const qIn = mBox.findAll((el) => el.getAttribute("aria-label") === "学术文献检索词")[0];
  qIn.value = "attention is all you need";
  qIn.dispatchEvent({ type: "input", target: qIn });
  await new Promise((r) => setTimeout(r, 10));
  const form = mBox.findAll((el) => el.tagName === "FORM")[0];
  form.dispatchEvent({ type: "submit" });
  await new Promise((r) => setTimeout(r, 25));
  assert.match(mBox.textContent, /Attention Is All You Need/);
  assert.match(mBox.textContent, /10\.48550\/arXiv\.1706\.03762/);
  mRoot.unmount();
});
