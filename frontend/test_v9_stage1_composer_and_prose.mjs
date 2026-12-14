import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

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

test("V9 Stage 1.1: prose-craft.js implements Claude Editorial Serif toggle, 4 response style presets, and CollapsibleThinkingCard", async () => {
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

  let rtMod, proseMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    proseMod = await import("./ui/prose-craft.js");
  } finally {
    hooks.deregister();
  }

  assert.equal(proseMod.PROSE_FONTS.length, 2);
  assert.equal(proseMod.RESPONSE_STYLES.length, 4);
  assert.deepEqual(
    proseMod.RESPONSE_STYLES.map((r) => r[0]),
    ["concise", "rigorous", "reviewer", "feynman"],
  );

  const { doc, storageApi } = createFakeDom();
  const prevDoc = globalThis.document;
  const prevStorage = globalThis.localStorage;
  globalThis.document = doc;
  globalThis.localStorage = storageApi;
  try {
    const updated = proseMod.writeProseCraft({ font: "serif", style: "rigorous" });
    assert.equal(updated.font, "serif");
    assert.equal(updated.style, "rigorous");
    assert.equal(doc.documentElement.dataset.sciautoProse, "serif");
    assert.equal(doc.documentElement.dataset.sciautoResponseStyle, "rigorous");

    const styledPrompt = proseMod.applyResponseStyleDirective("推导洛伦兹峰半高宽误差传递", "rigorous");
    assert.match(styledPrompt, /严谨推导/);
    assert.match(styledPrompt, /推导洛伦兹峰半高宽误差传递$/);
    assert.equal(proseMod.applyResponseStyleDirective("/plan 检查实验", "rigorous"), "/plan 检查实验");

    const React = rtMod.n();
    const h = React.createElement;
    const box = doc.createElement("div");
    const root = rtMod.createRoot(box);
    root.render(
      h(
        "div",
        null,
        h(proseMod.ProseCraftPopoverTrigger, { disabled: false }),
        h(proseMod.CollapsibleThinkingCard, {
          thinking: "先核对基线噪声，再比较 AIC 与 BIC 准则。",
          elapsedSeconds: 4.2,
          streaming: false,
        }),
      ),
    );

    const aaBtn = box.findAll((el) => el.getAttribute("data-prose-craft-trigger") === "true")[0];
    assert.ok(aaBtn, "ProseCraftPopoverTrigger must render Aa trigger");
    aaBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));
    const pop = box.findAll((el) => el.getAttribute("data-prose-craft-popover") === "true")[0];
    assert.ok(pop, "Clicking Aa trigger must open prose craft popover");
    assert.match(pop.textContent, /学术衬线/);
    assert.match(pop.textContent, /审稿人视角/);

    const thinkCard = box.findAll((el) => el.getAttribute("data-claude-thinking-card") === "true")[0];
    assert.ok(thinkCard, "CollapsibleThinkingCard must render Claude-style thinking disclosure");
    assert.match(thinkCard.textContent, /思考过程 · 4\.2s/);
    // Committed thinking card is collapsed by default
    assert.equal(box.findAll((el) => el.getAttribute("data-thinking-body") === "true").length, 0);
    const thinkToggle = box.findAll((el) => el.getAttribute("data-thinking-toggle") === "true")[0];
    thinkToggle.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(box.findAll((el) => el.getAttribute("data-thinking-body") === "true").length, 1);
    root.unmount();
  } finally {
    globalThis.document = prevDoc;
    globalThis.localStorage = prevStorage;
  }
});

test("V9 Stage 1.2: Track A de-duplicates SessionMenu model pill, enforces single-row Composer & 5px scrollbars, and removes duplicate Home TopBar title", () => {
  const sessionMenuSrc = fs.readFileSync(path.join(HERE, "ui/session-menu.in.js"), "utf8");
  assert.match(sessionMenuSrc, /const\s+rn\s*=\s*false\s*,\s*an\s*=\s*false/, "SessionMenu trigger must omit duplicate mode/effort suffix");
  assert.match(sessionMenuSrc, /\/\* ORIGINAL_TRIGGER \*\//, "Must preserve ORIGINAL_TRIGGER anchor");

  const homeSrc = fs.readFileSync(path.join(HERE, "ui/home.js"), "utf8");
  assert.doesNotMatch(homeSrc, /描述你的科研任务，支持 \/plan · \/goal/, "Verbose 92-char multi-line placeholder must be retired");
  assert.match(homeSrc, /输入研究问题，\/ 调用命令，@ 引用上下文…/, "Concise single-line placeholder must be used");
  assert.match(homeSrc, /flex-nowrap/, "HomeControls toolbar must enforce single-row flex-nowrap");
  assert.doesNotMatch(homeSrc, /ProseCraftPopoverTrigger/, "HomeControls merges Aa prose craft into consolidated SessionMenu");

  const convSrc = fs.readFileSync(path.join(HERE, "ui/conversation.js"), "utf8");
  assert.match(convSrc, /flex-nowrap/, "ChatComposer toolbar must enforce single-row flex-nowrap");
  assert.doesNotMatch(convSrc, /ProseCraftPopoverTrigger/, "ChatComposer merges Aa prose craft into consolidated SessionMenu");
  assert.match(sessionMenuSrc, /PROSE_FONTS/, "SessionMenu must integrate PROSE_FONTS");
  assert.match(sessionMenuSrc, /RESPONSE_STYLES/, "SessionMenu must integrate RESPONSE_STYLES");

  const appSrc = fs.readFileSync(path.join(HERE, "ui/app.js"), "utf8");
  assert.match(appSrc, /title\s*!==\s*"SCIAuto"\s*\|\|\s*!open\s*\|\|\s*isMobile/, "TopBar must suppress duplicate SCIAuto label when desktop sidebar is open");
  assert.match(appSrc, /CollapsibleThinkingCard/, "Track A MessageRow must render CollapsibleThinkingCard");

  const themeCss = fs.readFileSync(path.join(HERE, "ui/sciauto-theme.css"), "utf8");
  assert.match(themeCss, /width:\s*5px;\s*height:\s*5px;/, "Global scrollbar must use 5px thin geometry");
  assert.match(themeCss, /:placeholder-shown\s*\{[\s\S]*?overflow-y:\s*hidden/, "Empty composer textarea must hide vertical scrollbar");
  assert.match(themeCss, /\[data-sciauto-prose="serif"\]/, "sciauto-theme.css must define Editorial Serif reading rules");
});

test("V9 Stage 1.3: Track B single-row Composer supports keyboard / slash & 6-scope @ mentions, Aa prose craft, /btw, 18px ContextMicroRing popover, and all 12 slash commands", async () => {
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
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, routerMod, wbMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    routerMod = await import("./open_shell/router/spa-router.js");
    wbMod = await import("./open_shell/open-workbench.js?v9s1=1");
  } finally {
    hooks.deregister();
  }

  // Verify all 12 unified R16 slash commands are registered in Track B SLASH_COMMANDS
  const slashSlugs = routerMod.SLASH_COMMANDS.map(([cmd]) => cmd.trim().slice(1));
  for (const required of ["plan", "goal", "btw", "compact", "handoff", "doctor", "terminal", "permissions", "vibe-init", "rebuttal", "humanize", "clear"]) {
    assert.ok(slashSlugs.includes(required), `Track B SLASH_COMMANDS missing /${required}`);
  }

  const openCss = fs.readFileSync(path.join(OPEN_SHELL, "styles/open-shell.css"), "utf8");
  assert.match(openCss, /\.sciauto-composer-toolbar\s*\{[\s\S]*?flex-wrap:\s*nowrap/, "Track B composer toolbar must stay single-row (flex-wrap: nowrap)");
  assert.match(openCss, /width:\s*5px;\s*height:\s*5px;/, "Track B open-shell.css must enforce 5px thin scrollbars");

  const { doc, storageApi } = createFakeDom();
  const prevDoc = globalThis.document;
  const prevStorage = globalThis.localStorage;
  globalThis.document = doc;
  globalThis.localStorage = storageApi;
  try {
    const React = rtMod.n();
    const h = React.createElement;
    const box = doc.createElement("div");
    const root = rtMod.createRoot(box);
    root.render(
      h(wbMod.OpenWorkbenchApp, {
        initialSnapshot: {
          projects: [{ id: "p1", title: "超快光谱课题" }],
          activeProject: { id: "p1", title: "超快光谱课题", role: "owner", chats: [{ id: "c1", title: "主会话" }] },
          session: {
            id: "c1",
            project: "p1",
            title: "主会话",
            messages: [
              { role: "user", content: "检查瞬态吸收光谱信噪比", turn: "t1" },
              {
                role: "assistant",
                content: "信噪比为 42.6 dB。",
                thinking: "计算基线均方根与峰值比。",
                elapsedMs: 3100,
                turn: "t2",
              },
            ],
            handoffPolicy: { softWatermarkPct: 72, hardWatermarkPct: 81, autoHandoff: true },
            contextPressure: {
              utilization: 0.81,
              totalTokens: 162000,
              windowTokens: 200000,
              segments: { system_and_rules: 18000, instructions: 8000, conversation: 96000, tool_io: 40000 },
            },
          },
        },
        customRequest: async () => ({}),
      }),
    );

    // 1. Composer mounts unified 会话选项 (integrating Aa prose craft), /btw trigger, and 18px ContextMicroRing trigger
    const sessionOptsTrigger = box.findAll((el) => el.getAttribute("data-composer-session-options-trigger") === "true")[0];
    assert.ok(sessionOptsTrigger, "Track B Composer must mount unified 会话选项 trigger");
    assert.equal(box.findAll((el) => el.getAttribute("data-prose-craft-trigger") === "true").length, 0, "Outer Aa pill must be consolidated into 会话选项");
    sessionOptsTrigger.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(box.findAll((el) => el.getAttribute("data-prose-font-choice") === "serif").length, 1, "会话选项 must expose Aa Editorial Serif choice");
    sessionOptsTrigger.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(box.findAll((el) => el.getAttribute("data-composer-sidechat-trigger") === "true").length, 1);
    const microRing = box.findAll((el) => el.getAttribute("data-context-micro-ring") === "true")[0];
    assert.ok(microRing, "Track B Composer must mount 18px ContextMicroRing");
    assert.match(microRing.textContent, /81%/);

    // 2. The session supplies its own handoff thresholds, including the exact hard boundary.
    const handoffBanner = box.findAll((el) => el.getAttribute("data-handoff-banner") === "true")[0];
    assert.ok(handoffBanner);
    assert.match(handoffBanner.textContent, /已达 81%/);
    assert.match(handoffBanner.textContent, /Process\.md/);

    // 3. Claude-style CollapsibleThinkingCard rendered on assistant turn
    const thinkCard = box.findAll((el) => el.getAttribute("data-claude-thinking-card") === "true")[0];
    assert.ok(thinkCard);
    assert.match(thinkCard.textContent, /3\.1s/);

    // 4. Keyboard ArrowDown + Enter navigation on / slash popover
    const ta = box.findAll((el) => el.tagName === "TEXTAREA" && el.getAttribute("aria-label") === "研究指令输入框")[0];
    assert.ok(ta);
    ta.value = "/p";
    ta.dispatchEvent({ type: "input", target: ta });
    await new Promise((r) => setTimeout(r, 0));
    const slashPop = box.findAll((el) => el.getAttribute("data-slash-popover") === "true")[0];
    assert.ok(slashPop, "Typing /p must open slash command popover");
    ta.dispatchEvent({ type: "keydown", key: "ArrowDown", preventDefault() {} });
    await new Promise((r) => setTimeout(r, 0));
    ta.dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} });
    await new Promise((r) => setTimeout(r, 0));
    assert.match(ta.value, /^\/(plan|permissions)/, "Enter on slash suggestion must apply selected command");

    // 5. Typing @ opens 6-category mention scope popover with keyboard selection
    ta.value = "请核对 @";
    ta.dispatchEvent({ type: "input", target: ta });
    await new Promise((r) => setTimeout(r, 0));
    const mentionPop = box.findAll((el) => el.getAttribute("data-mention-popover") === "true")[0];
    assert.ok(mentionPop, "Typing @ must open 6-category mention scope popover");
    assert.match(mentionPop.textContent, /@file:/);
    assert.match(mentionPop.textContent, /@memory:/);

    root.unmount();
  } finally {
    globalThis.document = prevDoc;
    globalThis.localStorage = prevStorage;
  }
});
