import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const UI_DIR = path.join(HERE, "ui");
const OPEN_DIR = path.join(HERE, "open_shell");

function createFakeDom() {
  const storage = new Map();
  const doc = {
    activeElement: null,
    documentElement: {
      dataset: {},
      classList: { toggle() {} },
    },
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
    get firstChild() {
      return this.childNodes[0] || null;
    }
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
    setAttribute(k, v) {
      this.attributes.set(String(k), String(v));
    }
    getAttribute(k) {
      return this.attributes.has(String(k)) ? this.attributes.get(String(k)) : null;
    }
    removeAttribute(k) {
      this.attributes.delete(String(k));
    }
    addEventListener(t, fn) {
      if (!this.listeners.has(t)) this.listeners.set(t, new Set());
      this.listeners.get(t).add(fn);
    }
    removeEventListener(t, fn) {
      this.listeners.get(t)?.delete(fn);
    }
    dispatchEvent(ev) {
      for (const fn of [...(this.listeners.get(ev.type) || [])]) fn(ev);
    }
    focus() {
      this.ownerDocument.activeElement = this;
    }
    get textContent() {
      return this.childNodes.map((c) => c.textContent).join("");
    }
    set textContent(v) {
      this.childNodes = v ? [new Txt(v, this.ownerDocument)] : [];
    }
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
    get textContent() {
      return this.nodeValue;
    }
  }
  const storageApi = {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
    clear: () => storage.clear(),
  };
  return { doc, storageApi };
}

test("V15.S2.01: Track A SessionMenu eliminates hardcoded '256k' & no-op () => {}, drops duplicate model submenus, and integrates mode, reviewer, 6-tier effort, permissions, prose craft & dynamic context", () => {
  const menuSrc = fs.readFileSync(path.join(UI_DIR, "session-menu.in.js"), "utf8");
  assert.doesNotMatch(menuSrc, /["']256k["']/, "session-menu.in.js must not hardcode static '256k' window literal");
  assert.doesNotMatch(menuSrc, /change\s*:\s*\(\)\s*=>\s*\{\s*\}/, "session-menu.in.js must not wire dead no-op () => {} submenu callbacks");
  assert.doesNotMatch(menuSrc, /label\s*:\s*["']模型["']/, "SessionMenu must not duplicate the outer StudioModelPicker '模型' submenu");
  assert.doesNotMatch(menuSrc, /label\s*:\s*["']选模策略["']/, "SessionMenu must not duplicate the outer StudioModelPicker '选模策略' submenu");

  // Must preserve ORIGINAL_TRIGGER template contract while integrating all consolidated session options
  assert.match(menuSrc, /\/\* ORIGINAL_TRIGGER \*\//, "Must preserve ORIGINAL_TRIGGER build anchor");
  assert.match(menuSrc, /模式/, "SessionMenu must include execution/collaboration mode");
  assert.match(menuSrc, /评审配对/, "SessionMenu must include independent reviewer pairing");
  assert.match(menuSrc, /推理强度/, "SessionMenu must include 6-tier reasoning effort");
  for (const tier of ["default", "low", "medium", "high", "xhigh", "max"]) {
    assert.match(menuSrc, new RegExp(`["']${tier}["']`), `SessionMenu must support effort tier '${tier}'`);
  }
  assert.match(menuSrc, /执行权限/, "SessionMenu must integrate tool execution permission presets");
  assert.match(menuSrc, /阅读字体/, "SessionMenu must integrate reading font (Sans / Editorial Serif)");
  assert.match(menuSrc, /回复风格/, "SessionMenu must integrate response style presets");
});

test("V15.S2.02: Track A ChatComposer and HomeControls converge to clean 5-control bottom bar without outer duplicate Agent/Effort/Permission/Prose/Paired pills", () => {
  const convSrc = fs.readFileSync(path.join(UI_DIR, "conversation.js"), "utf8");
  const homeSrc = fs.readFileSync(path.join(UI_DIR, "home.js"), "utf8");

  for (const [name, src] of [["conversation.js", convSrc], ["home.js", homeSrc]]) {
    assert.doesNotMatch(src, /data-composer-agent-trigger/, `${name} must merge outer agent mode pill into SessionMenu`);
    assert.doesNotMatch(src, /data-composer-effort-trigger/, `${name} must merge outer effort pill into SessionMenu`);
    assert.doesNotMatch(src, /ProseCraftPopoverTrigger/, `${name} must merge outer Aa prose pill into SessionMenu`);
    assert.doesNotMatch(src, /⇄\s*\$\{/, `${name} must remove outer ⇄ paired reviewer badge pill`);
    assert.match(src, /StudioModelPicker/, `${name} must preserve primary 1-click StudioModelPicker below input`);
    assert.match(src, /SessionMenu/, `${name} must mount consolidated SessionMenu`);
    assert.match(src, /data-composer-sidechat-trigger/, `${name} must preserve compact /btw trigger`);
  }
  assert.doesNotMatch(convSrc, /PermissionPopoverTrigger/, "conversation.js must merge outer PermissionPopoverTrigger pill into SessionMenu");
});

test("V15.S2.03: Track B ResearchComposerDock converges to 5-control bar with interactive unified '会话选项' popover (mode, reviewer, 6-tier effort, permissions, Aa prose craft, dynamic context) and deduplicates header /btw", async () => {
  const openMap = {
    "./sciauto-jsx-runtime.js": path.join(OPEN_DIR, "jsx-runtime.js"),
    "./sciauto-button-primitive.js": path.join(OPEN_DIR, "button-primitive.js"),
    "./sciauto-subagents.js": path.join(OPEN_DIR, "subagents-open.js"),
    "./sciauto-terminal.js": path.join(OPEN_DIR, "terminal-open.js"),
    "./sciauto-icons.js": path.join(UI_DIR, "icons.js"),
    "./sciauto-event-stream.js": path.join(UI_DIR, "event-stream.js"),
    "./sciauto-chat-state.js": path.join(UI_DIR, "chat-state.mjs"),
    "./sciauto-dag-workflow.js": path.join(UI_DIR, "dag-workflow.js"),
    "./sciauto-context-rail-ext.js": path.join(UI_DIR, "context-rail-ext.js"),
    "./sciauto-side-chat.js": path.join(UI_DIR, "side-chat.js"),
    "./sciauto-process-monitor.js": path.join(UI_DIR, "process-monitor.js"),
    "./sciauto-terminal-drawer.js": path.join(UI_DIR, "terminal-drawer.js"),
  };
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, wbMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    wbMod = await import("./open_shell/open-workbench.js?v15s2=1");
  } finally {
    hooks.deregister();
  }

  const { doc, storageApi } = createFakeDom();
  const prevDoc = globalThis.document;
  const prevStorage = globalThis.localStorage;
  globalThis.document = doc;
  globalThis.localStorage = storageApi;

  try {
    const React = rtMod.n();
    const h = React.createElement;
    const sentCalls = [];
    const box = doc.createElement("div");
    const root = rtMod.createRoot(box);

    root.render(
      h(wbMod.OpenWorkbenchApp, {
        initialSnapshot: {
          projects: [{ id: "p1", title: "冷冻电镜构象课题" }],
          activeProject: { id: "p1", title: "冷冻电镜构象课题", role: "owner", chats: [] },
          session: { id: "", project: "p1", messages: [], goals: [] },
          catalog: {
            version: "cat-v15",
            recommended: "m-pro",
            items: [
              { id: "m-pro", label: "Gemini 2.5 Pro", window: "1M" },
              { id: "m-rev", label: "Claude Sonnet 4.5", window: "200k" },
            ],
            capabilities: {
              "m-pro": { supportsEffort: true },
              "m-rev": { supportsEffort: true },
            },
          },
        },
        customRequest: async (op, payload) => {
          sentCalls.push([op, payload]);
          if (op === "new-chat") return { id: "c-new" };
          if (op === "start-home-turn") return { id: "c-home", project: payload.project, status: "done" };
          return { items: [] };
        },
      }),
    );

    // 1) Outer composer bar has primary Model Picker + unified 会话选项 + ContextMicroRing + /btw + Send, ZERO scattered duplicate pills
    assert.equal(box.findAll((el) => el.getAttribute("data-composer-model-trigger") === "true").length, 1);
    const sessionOptsBtn = box.findAll((el) => el.getAttribute("data-composer-session-options-trigger") === "true")[0];
    assert.ok(sessionOptsBtn, "Track B composer must render unified 会话选项 trigger");
    assert.match(sessionOptsBtn.textContent, /会话选项/);

    assert.equal(box.findAll((el) => el.getAttribute("data-composer-effort-trigger") === "true").length, 0, "Outer duplicate effort pill must not render when menu is closed");
    assert.equal(box.findAll((el) => el.getAttribute("data-composer-agent-trigger") === "true").length, 0, "Outer duplicate agent pill must not render when menu is closed");
    assert.equal(box.findAll((el) => el.getAttribute("data-composer-perm-trigger") === "true").length, 0, "Outer duplicate permission pill must not render when menu is closed");
    assert.equal(box.findAll((el) => el.getAttribute("data-prose-craft-trigger") === "true").length, 0, "Outer duplicate Aa prose pill must not render on composer bar");

    // Header /btw is suppressed when composer is mounted so there is only ONE /btw button on the chat screen
    assert.equal(box.findAll((el) => el.getAttribute("data-composer-sidechat-trigger") === "true").length, 1);
    assert.equal(box.findAll((el) => el.getAttribute("data-floating-btw") === "true").length, 0, "Top header must not duplicate /btw when composer already mounts /btw");

    // 2) Switch primary model via StudioModelPicker
    const modelBtn = box.findAll((el) => el.getAttribute("data-composer-model-trigger") === "true")[0];
    modelBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));
    const revModelOpt = box.findAll((el) => el.getAttribute("role") === "menuitemradio" && el.textContent.includes("Claude Sonnet 4.5"))[0];
    assert.ok(revModelOpt);
    revModelOpt.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));

    // 3) Open unified 会话选项 popover -> displays dynamic 200k context window for Claude Sonnet 4.5 (not hardcoded 256k!), 6 effort tiers, collaboration modes, permissions, and Aa prose craft
    sessionOptsBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));
    const pop = box.findAll((el) => el.getAttribute("data-composer-popover") === "session-options")[0];
    assert.ok(pop, "Clicking 会话选项 must open unified session-options popover");
    assert.match(pop.textContent, /200k/, "Popover must display dynamic model context window (200k) rather than static 256k");
    assert.doesNotMatch(pop.textContent, /256k/);

    // Switch mode to 双智能体, effort to 极限 (max), font to 学术衬线, style to 严谨推导
    const dualBtn = pop.findAll((el) => el.getAttribute("data-session-opt-agent") === "dual")[0];
    assert.ok(dualBtn, "Unified popover must offer 双智能体 mode");
    dualBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));

    const maxEffortBtn = pop.findAll((el) => el.getAttribute("data-session-opt-effort") === "max")[0];
    const xhighEffortBtn = pop.findAll((el) => el.getAttribute("data-session-opt-effort") === "xhigh")[0];
    assert.ok(maxEffortBtn && xhighEffortBtn, "Unified popover must offer full 6-tier effort including both xhigh (极高) and max (极限)");
    maxEffortBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));

    const serifBtn = pop.findAll((el) => el.getAttribute("data-prose-font-choice") === "serif")[0];
    assert.ok(serifBtn, "Unified popover must offer Editorial Serif toggle");
    serifBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(doc.documentElement.dataset.sciautoProse, "serif");

    const rigorousBtn = pop.findAll((el) => el.getAttribute("data-response-style-choice") === "rigorous")[0];
    assert.ok(rigorousBtn, "Unified popover must offer response style presets");
    rigorousBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(doc.documentElement.dataset.sciautoResponseStyle, "rigorous");

    // Trigger badge reflects active non-default collaboration mode concisely
    assert.match(sessionOptsBtn.textContent, /双智能体/);

    // 4) Submit the chosen model, effort, reviewer policy and response style.
    const ta = box.findAll((el) => el.tagName === "TEXTAREA")[0];
    ta.value = "分析构象自由能面误差";
    ta.dispatchEvent({ type: "input", target: ta });
    await new Promise((r) => setTimeout(r, 0));
    const sendBtn = box.findAll((el) => el.getAttribute("data-composer-send") === "true")[0];
    sendBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 20));
    const homeCall = sentCalls.find(([op]) => op === "start-home-turn");
    assert.ok(homeCall, "Must dispatch start-home-turn");
    assert.equal(homeCall[1].model, "m-rev");
    assert.equal(homeCall[1].options.effort, "max");
    assert.equal(homeCall[1].options.responseStyle, "rigorous");
    assert.deepEqual(homeCall[1].reviewer, { mode: "model", model: "m-pro" });

    root.unmount();
  } finally {
    globalThis.document = prevDoc;
    globalThis.localStorage = prevStorage;
  }
});
