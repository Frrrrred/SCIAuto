import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

function hexRgb(hex) {
  const clean = hex.replace("#", "");
  const full = clean.length === 3 ? clean.split("").map((c) => c + c).join("") : clean;
  return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16));
}

function hexLuminance(hex) {
  const nums = hexRgb(hex).map((v) => v / 255);
  const lin = nums.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
}

function contrastRatio(hexA, hexB) {
  const l1 = hexLuminance(hexA);
  const l2 = hexLuminance(hexB);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

function parseVars(block) {
  const map = {};
  for (const m of block.matchAll(/--([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,6})\s*;/g)) {
    map[m[1]] = m[2];
  }
  return map;
}

function createFakeDom() {
  const doc = {
    activeElement: null,
    documentElement: { classList: { toggle() {} } },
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

test("UI.POLISH.01: Tokens follow ClawsGo neutral studio palette (matte graphite dark + crisp paper light) with WCAG AA/AAA contrast", () => {
  const tokenCss = fs.readFileSync(path.join(OPEN_SHELL, "styles/tokens.css"), "utf8");
  const rootMatch = tokenCss.match(/:root\s*\{([\s\S]*?)\}/);
  const darkMatch = tokenCss.match(/\.dark\s*\{([\s\S]*?)\}/);
  assert.ok(rootMatch && darkMatch, "tokens.css must define :root and .dark");

  const light = parseVars(rootMatch[1]);
  const dark = parseVars(darkMatch[1]);

  // Reject muddy saturated navy (#090e16) and neon cyan (#14b8a6) primary buttons
  const [dr, dg, db] = hexRgb(dark.background);
  assert.ok(Math.max(dr, dg, db) - Math.min(dr, dg, db) <= 10, `Dark background must be neutral matte graphite, got ${dark.background}`);
  const [pr, pg, pb] = hexRgb(dark.primary);
  assert.ok(Math.max(pr, pg, pb) - Math.min(pr, pg, pb) <= 12 && hexLuminance(dark.primary) > 0.75, `Dark primary CTA must be crisp monochrome light ink, got ${dark.primary}`);
  const [lpr, lpg, lpb] = hexRgb(light.primary);
  assert.ok(Math.max(lpr, lpg, lpb) - Math.min(lpr, lpg, lpb) <= 12 && hexLuminance(light.primary) < 0.05, `Light primary CTA must be crisp studio ink, got ${light.primary}`);

  for (const [modeName, vars] of [["light", light], ["dark", dark]]) {
    assert.ok(contrastRatio(vars.foreground, vars.background) >= 7.0, `${modeName}: foreground/background < 7:1`);
    assert.ok(contrastRatio(vars["muted-foreground"], vars.background) >= 4.5, `${modeName}: muted-foreground/background < 4.5:1`);
    assert.ok(contrastRatio(vars["muted-foreground"], vars.muted) >= 4.5, `${modeName}: muted-foreground/muted < 4.5:1`);
    assert.ok(contrastRatio(vars["primary-foreground"], vars.primary) >= 4.5, `${modeName}: primary-foreground/primary < 4.5:1`);
    assert.ok(contrastRatio(vars["accent-emerald"], vars.background) >= 4.5, `${modeName}: accent-emerald/background < 4.5:1`);
    assert.ok(contrastRatio(vars["accent-emerald"], vars.card) >= 4.5, `${modeName}: accent-emerald/card < 4.5:1`);
    assert.ok(contrastRatio(vars["accent-amber"], vars.background) >= 4.5, `${modeName}: accent-amber/background < 4.5:1`);
    assert.ok(contrastRatio(vars["accent-amber"], vars.card) >= 4.5, `${modeName}: accent-amber/card < 4.5:1`);
    assert.ok(contrastRatio(vars["accent-sky"], vars.background) >= 4.5, `${modeName}: accent-sky/background < 4.5:1`);
    assert.ok(contrastRatio(vars.destructive, vars.background) >= 4.5, `${modeName}: destructive/background < 4.5:1`);
  }
});

test("UI.POLISH.02: Progressive Focus Shell defaults right dock collapsed, renders vertical nav + ClawsGo hero empty stage, avoids fixed bottom-right /btw collision, and preserves <textarea> identity across empty->active transition", async () => {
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

  let rtMod, storeMod, wbMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    storeMod = await import("./open_shell/store/workbench-store.js");
    wbMod = await import("./open_shell/open-workbench.js?polish=1");
  } finally {
    hooks.deregister();
  }

  // 1. Store defaults rightCollapsed to true so launch canvas has breathing room
  const defaultSnap = storeMod.createWorkbenchStore().getSnapshot();
  assert.equal(defaultSnap.rightCollapsed, true, "Right inspector dock must default to collapsed on launch");

  // 2. Empty snapshot renders ClawsGo hero greeting, vertical nav (not grid-cols-2), and integrated /btw button
  const emptyHtml = wbMod.renderOpenWorkbenchSnapshot({
    projects: [{ id: "p1", title: "词序与阅读预测" }],
    activeProject: { id: "p1", title: "词序与阅读预测", role: "owner", chats: [{ id: "c1", title: "新课题探索" }] },
    session: { id: "c1", title: "新课题探索", messages: [], goals: [] },
  });
  assert.match(emptyHtml, /data-right-collapsed="true"/);
  assert.match(emptyHtml, /data-empty-stage="true"/);
  assert.match(emptyHtml, /早上好|下午好|晚上好/);
  assert.match(emptyHtml, /data-composer-sidechat-trigger="true"/);
  assert.doesNotMatch(emptyHtml, /data-floating-btw="true"/, "Top header must not duplicate /btw when composer already mounts /btw");
  assert.match(emptyHtml, /data-workspace-switcher-host="true"/, "Sidebar must render flat single-line workspace switcher");
  assert.match(emptyHtml, /本机/, "Sidebar task rows must render sub-meta host badge");
  assert.match(emptyHtml, /data-task-pill="c1"/, "Top header must render multi-task rounded pill tabs");
  assert.match(emptyHtml, /data-composer-model-trigger="true"/, "Composer must consolidate options into a single inline Model · Effort trigger");
  assert.match(emptyHtml, /data-critical-node-strip="true"[^>]*class="[^"]*\bhidden\b/, "Idle critical node strip must stay completely hidden");

  const shellCss = fs.readFileSync(path.join(OPEN_SHELL, "styles/open-shell.css"), "utf8");
  assert.doesNotMatch(shellCss, /\.sciauto-floating-btw\s*\{[^}]*position:\s*fixed/s, "/btw trigger must not be fixed at bottom-right colliding with right dock");

  const chromeJs = fs.readFileSync(path.join(OPEN_SHELL, "components/shell-chrome.js"), "utf8");
  assert.doesNotMatch(chromeJs, /四大科研工作空间[\s\S]{0,80}grid-cols-2/, "Primary workspaces nav must be a clean vertical list, not a 2x2 boxed grid");

  // 3. <textarea> DOM identity & focus survive transitioning from empty hero stage (0 messages) to active conversation (>=1 message)
  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  const baseProps = {
    projects: [{ id: "p1", title: "测试课题" }],
    activeProject: { id: "p1", title: "测试课题", role: "owner", chats: [{ id: "c1", title: "对话" }] },
  };

  root.render(h(wbMod.OpenWorkbenchApp, {
    initialSnapshot: { ...baseProps, session: { id: "c1", title: "对话", messages: [], goals: [] } },
    customRequest: async () => ({}),
  }));
  const taBefore = box.findAll((el) => el.tagName === "TEXTAREA" && el.getAttribute("aria-label") === "研究指令输入框")[0];
  assert.ok(taBefore);
  taBefore.focus();
  assert.equal(doc.activeElement, taBefore);

  // Open right dock via Context Meter click
  const ctxBtn = box.findAll((el) => el.getAttribute("data-context-meter-pill") === "true")[0];
  assert.ok(ctxBtn);
  ctxBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  const shellNode = box.findAll((el) => el.getAttribute("data-open-workbench") === "true")[0];
  assert.equal(shellNode.getAttribute("data-right-collapsed"), "false", "Clicking context meter must expand right inspector");
  assert.equal(doc.activeElement, taBefore, "Expanding right inspector must not destroy composer textarea");

  // Transition from empty hero stage (0 messages) to active conversation stream (>=1 message) without unmounting <textarea>
  root.render(h(wbMod.OpenWorkbenchApp, {
    initialSnapshot: {
      ...baseProps,
      session: {
        id: "c1",
        title: "对话",
        messages: [
          { role: "user", content: "检验中文词序对阅读注视时间的预测效应", turn: "t1" },
          { role: "assistant", content: "已载入语料库，准备拟合线性混合效应模型。", turn: "t2" },
        ],
        goals: [],
      },
    },
    customRequest: async () => ({}),
  }));
  const mainNode = box.findAll((el) => el.tagName === "MAIN")[0];
  assert.equal(mainNode.getAttribute("data-empty-stage"), "false", "Non-empty session must exit empty hero stage");
  const taAfter = box.findAll((el) => el.tagName === "TEXTAREA" && el.getAttribute("aria-label") === "研究指令输入框")[0];
  assert.equal(taAfter, taBefore, "Composer <textarea> DOM node must stay identical across empty->active stage transition");
  assert.equal(doc.activeElement, taBefore, "Composer <textarea> focus must survive empty->active stage transition");

  root.unmount();
});

test("UI.POLISH.03: Studio dynamic SVG emblem, 3-palette illustrated starter cards, icon-first controls, and dual-entry 5-step interactive tutorial tour with spotlight jump", async () => {
  const tokenCss = fs.readFileSync(path.join(OPEN_SHELL, "styles/tokens.css"), "utf8");
  for (const v of ["--starter-sage-bg", "--starter-brass-bg", "--starter-steel-bg"]) {
    assert.match(tokenCss, new RegExp(`${v}\\s*:\\s*#[0-9a-fA-F]{6}`), `Missing archival starter token ${v}`);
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
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) {
        return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      }
      return next(specifier, context);
    },
  });

  let rtMod, wbMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    wbMod = await import("./open_shell/open-workbench.js?polish=tour");
  } finally {
    hooks.deregister();
  }

  const emptyHtml = wbMod.renderOpenWorkbenchSnapshot({
    projects: [{ id: "p1", title: "量子光谱课题" }],
    activeProject: { id: "p1", title: "量子光谱课题", role: "owner", chats: [{ id: "c1", title: "新探索" }] },
    session: { id: "c1", title: "新探索", messages: [], goals: [], contextPressure: { utilization: 0.42, totalTokens: 42000, windowTokens: 100000 } },
  });

  assert.match(emptyHtml, /data-hero-emblem="true"/, "Empty hero stage must render animated stroke-draw scientific emblem");
  assert.doesNotMatch(emptyHtml, /sciauto-hero-subtitle/, "Verbose hero instructional subtitle must be removed");
  assert.doesNotMatch(emptyHtml, /开启今日探索/, "Cheesy AI greeting suffix must be removed");
  assert.match(emptyHtml, /data-illustrated-starter-deck="true"/, "Must render compact single-row starter pill bar");
  assert.match(emptyHtml, /sciauto-starter-pill-row/);
  for (const quickLbl of ["文献调研", "实验方案", "数据分析", "论文润色", "使用指南"]) {
    assert.match(emptyHtml, new RegExp(quickLbl));
  }
  assert.match(emptyHtml, /data-tour-trigger="true"/, "Top header must expose persistent tutorial guide trigger");
  assert.match(emptyHtml, /data-tour-starter-card="true"/, "Guide pill must act as second tutorial entry");
  assert.match(emptyHtml, /data-radial-meter="true"/, "Context meter must render dynamic SVG radial gauge");
  assert.match(emptyHtml, /data-composer-send="true"/, "Composer must render circular upward-arrow send button");
  assert.doesNotMatch(emptyHtml, /data-tutorial-modal="true"/, "Tutorial modal must default to closed");

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(h(wbMod.OpenWorkbenchApp, {
    initialSnapshot: {
      projects: [{ id: "p1", title: "量子光谱课题" }],
      activeProject: { id: "p1", title: "量子光谱课题", role: "owner", chats: [{ id: "c1", title: "新探索" }] },
      session: { id: "c1", title: "新探索", messages: [], goals: [] },
    },
    customRequest: async () => ({}),
  }));

  const taBefore = box.findAll((el) => el.tagName === "TEXTAREA" && el.getAttribute("aria-label") === "研究指令输入框")[0];
  taBefore.focus();

  // Open tutorial via Warm Brass starter card
  const brassCardBtn = box.findAll((el) => el.getAttribute("data-tour-starter-card") === "true")[0];
  assert.ok(brassCardBtn);
  brassCardBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));

  let modal = box.findAll((el) => el.getAttribute("data-tutorial-modal") === "true")[0];
  assert.ok(modal, "Clicking brass starter card must open interactive tutorial modal");
  assert.match(modal.textContent, /1\s*\/\s*5/);

  // Advance to Step 2 via next button
  const nextBtn = modal.findAll((el) => el.getAttribute("data-tour-next") === "true")[0];
  assert.ok(nextBtn);
  nextBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.match(modal.textContent, /2\s*\/\s*5/);

  // Click "立即跳往实操" on Step 2 -> jumps to /lab, closes modal, and highlights target spotlight
  const actionBtn = modal.findAll((el) => el.getAttribute("data-tour-action") === "true")[0];
  assert.ok(actionBtn);
  actionBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));

  assert.equal(box.findAll((el) => el.getAttribute("data-tutorial-modal") === "true").length, 0, "Action jump must close tutorial modal");
  assert.ok(box.findAll((el) => el.getAttribute("data-tour-spotlight") === "true").length >= 1, "Target area must receive spotlight pulse attribute");

  // Reopen via persistent top-bar icon trigger and jump Step 1 (/plan) back to composer
  const topTrigger = box.findAll((el) => el.getAttribute("data-tour-trigger") === "true")[0];
  topTrigger.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  modal = box.findAll((el) => el.getAttribute("data-tutorial-modal") === "true")[0];
  assert.ok(modal);
  const step0Dot = modal.findAll((el) => el.getAttribute("data-tour-step-dot") === "0")[0];
  step0Dot.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  const step0Action = modal.findAll((el) => el.getAttribute("data-tour-action") === "true")[0];
  step0Action.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));

  const taAfter = box.findAll((el) => el.tagName === "TEXTAREA" && el.getAttribute("aria-label") === "研究指令输入框")[0];
  assert.match(taAfter.value, /^\/plan\s/, "Step 1 tutorial jump must pre-fill /plan prompt into composer");

  root.unmount();
});

test("UI.POLISH.04: Zero legacy micro-class remnants or sermon workspace descriptions across all open_shell and decoupled ui modules", () => {
  const filesToAudit = [
    ...["components", "gates", "workspaces", "router", "store", "api"].flatMap((sub) =>
      fs.readdirSync(path.join(OPEN_SHELL, sub)).filter((f) => f.endsWith(".js")).map((f) => path.join(OPEN_SHELL, sub, f)),
    ),
    path.join(OPEN_SHELL, "open-workbench.js"),
    ...["dag-workflow.js", "context-rail-ext.js", "side-chat.js", "process-monitor.js", "terminal-drawer.js", "harness-board.js"].map((f) => path.join(HERE, "ui", f)),
  ];

  for (const fp of filesToAudit) {
    const src = fs.readFileSync(fp, "utf8");
    const rel = path.relative(HERE, fp);
    assert.doesNotMatch(src, /\bpy-0\.[12]\b/, `${rel} contains legacy irregular micro-padding py-0.1/0.2`);
    assert.doesNotMatch(src, /\btext-\[9px\]/, `${rel} contains illegible 9px micro-font`);
    assert.doesNotMatch(src, /\bh-[67]\.5\b/, `${rel} contains non-standard button height h-6.5/h-7.5`);
    assert.doesNotMatch(src, /sciauto-workspace-desc/, `${rel} still renders verbose workspace sermon subtitle`);
    assert.doesNotMatch(src, /h\("details",\s*null/, `${rel} renders unstyled raw <details> without sciauto-disclosure`);
  }

  for (const relPath of ["open_shell/components/shell-chrome.js", "open_shell/components/files-workstation.js", "ui/context-rail-ext.js"]) {
    const src = fs.readFileSync(path.join(HERE, relPath), "utf8");
    assert.doesNotMatch(src, /,\s*"[改删]"\s*\)/, `${relPath} still renders raw single-character 改/删 text button instead of vector icon action`);
  }
});

test("UI.POLISH.05: Open-shell bundle enforces 100% JS module reachability, zero proprietary chunk imports/brands, and zero undefined CSS classes", () => {
  const pyCandidates = [process.env.SCIAUTO_PYTHON, "E:\\envs\\research-sci\\python.exe", "python"].filter(Boolean);
  const pyCode = [
    "import json, re, sys",
    "sys.path[:0] = ['.', '..']",
    "import local_assets",
    "files = local_assets.open_shell_files()",
    "js_files = {k: v.decode('utf8') for k, v in files.items() if k.endswith(('.js', '.mjs'))}",
    "css_text = files['assets/sciauto-open-shell.css'].decode('utf8') + '\\n' + files['assets/sciauto-theme.css'].decode('utf8')",
    "imp_re = re.compile(r'(?:from\\s+|import\\s*\\(\\s*)[\"\"]\\./([^\"\"]+\\.(?:js|mjs))[\"\"]'.replace('\"\"', '\"\\''))",
    "seen, queue, missing = set(), ['assets/sciauto-open-app.js'], []",
    "while queue:",
    "    cur = queue.pop()",
    "    if cur in seen: continue",
    "    seen.add(cur)",
    "    for m in imp_re.finditer(js_files.get(cur, '')):",
    "        tgt = 'assets/' + m.group(1)",
    "        if tgt not in js_files: missing.append([cur, tgt])",
    "        elif tgt not in seen: queue.append(tgt)",
    "unreachable = sorted(set(js_files) - seen)",
    "prop_hits = []",
    "for k, code in js_files.items():",
    "    if 'clawsgo' in code.lower(): prop_hits.append([k, 'clawsgo'])",
    "    for m in imp_re.finditer(code):",
    "        if not m.group(1).startswith('sciauto-'): prop_hits.append([k, m.group(1)])",
    "defined = {m.group(1).replace('\\\\', '') for m in re.finditer(r'\\.((?:\\\\.|[A-Za-z0-9_-])+)', css_text)}",
    "used = {}",
    "tok_re = re.compile(r'^[a-z][A-Za-z0-9_./:\\[\\]-]*$')",
    "for k, code in js_files.items():",
    "    for m in re.finditer(r'className\\s*:\\s*([\"\\'])(.*?)\\1', code):",
    "        for tok in m.group(2).split():",
    "            if tok_re.match(tok): used.setdefault(tok, []).append(k)",
    "    for m in re.finditer(r'className\\s*:\\s*`([^`]*)`', code):",
    "        for tok in re.sub(r'\\$\\{[^}]*\\}', ' ', m.group(1)).split():",
    "            if tok_re.match(tok): used.setdefault(tok, []).append(k)",
    "undef = sorted([t, sorted(set(srcs))] for t, srcs in used.items() if t not in defined)",
    "print(json.dumps({'js': len(js_files), 'reachable': len(seen), 'unreachable': unreachable, 'missing': missing, 'prop': prop_hits, 'undef': undef}))",
  ].join("\n");

  let report = null;
  for (const bin of pyCandidates) {
    const proc = spawnSync(bin, ["-B", "-c", pyCode], { cwd: HERE, encoding: "utf8" });
    if (proc.status === 0 && proc.stdout.trim()) {
      report = JSON.parse(proc.stdout.trim());
      break;
    }
  }
  assert.ok(report, "Python open_shell_files() bundle inspection must succeed");
  assert.ok(report.js >= 45, `Expected >=45 bundled JS modules, got ${report.js}`);
  assert.deepEqual(report.missing, [], `Broken relative bundle imports: ${JSON.stringify(report.missing)}`);
  assert.deepEqual(report.unreachable, [], `Unreachable zombie JS files in bundle: ${JSON.stringify(report.unreachable)}`);
  assert.deepEqual(report.prop, [], `Proprietary chunk or brand leak in bundle: ${JSON.stringify(report.prop)}`);
  assert.deepEqual(report.undef, [], `Undefined CSS classes referenced in open_shell bundle: ${JSON.stringify(report.undef)}`);
});

test("UI.POLISH.06: Lease-synced HostTerminal, booktabs + LaTeX streaming Markdown, null-safe DonutScoreRing, dual-mode DAG tokens, and all 5 clean-room workstation suites", async () => {
  const tokenCss = fs.readFileSync(path.join(OPEN_SHELL, "styles/tokens.css"), "utf8");
  assert.match(tokenCss, /--dag-canvas-bg\s*:/, "tokens.css must define dual-mode --dag-canvas-bg");
  const dagSrc = fs.readFileSync(path.join(HERE, "ui/dag-workflow.js"), "utf8");
  assert.match(dagSrc, /var\(--dag-node-running-bg/, "dag-workflow.js must use adaptive --dag-* semantic tokens");
  assert.doesNotMatch(fs.readFileSync(path.join(OPEN_SHELL, "styles/open-shell.css"), "utf8"), /\.sciauto-dag-canvas\s*\{[^}]*#161619/s);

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

  let rtMod, termMod, mdMod, vgMod, cmdMod, filesMod, labMod, msMod, setMod, setSuiteMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    termMod = await import("./open_shell/terminal-open.js?gate=6");
    mdMod = await import("./open_shell/components/streaming-markdown.js?gate=6");
    vgMod = await import("./open_shell/components/visual-graphics.js?gate=6");
    cmdMod = await import("./open_shell/components/command-palette.js?gate=6");
    filesMod = await import("./open_shell/components/files-workstation.js?gate=6");
    labMod = await import("./open_shell/workspaces/lab-workspace.js?gate=6");
    msMod = await import("./open_shell/workspaces/manuscript-workspace.js?gate=6");
    setMod = await import("./open_shell/workspaces/settings-workspace.js?gate=6");
    setSuiteMod = await import("./open_shell/workspaces/settings-suite.js?gate=6");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;

  // 1. DonutScoreRing renders "—" for unmeasured null score rather than fake 0%
  const unmeasuredHtml = rtMod.renderToHtml(h(vgMod.DonutScoreRing, { score: null, label: "文风去腔" }));
  assert.match(unmeasuredHtml, />—</, "Null score must render em-dash placeholder");
  assert.doesNotMatch(unmeasuredHtml, />0%</);

  // 2. Academic Markdown renders GFM 3-line booktabs tables, LaTeX math, and code copy header
  const mdSample = [
    "| Method | PSNR (dB) |",
    "| :--- | ---: |",
    "| Proposed | 38.42 |",
    "",
    "Inline $x_i + \\alpha^2$ and block:",
    "$$\\mathcal{L} = \\sum_i y_i$$",
    "```python",
    "print('reproducible')",
    "```",
  ].join("\n");
  const mdHtml = rtMod.renderToHtml(h("div", null, mdMod.renderMarkdownBlocks(mdSample)));
  assert.match(mdHtml, /sciauto-booktabs-table/);
  assert.match(mdHtml, /38\.42/);
  assert.match(mdHtml, /sciauto-math-inline/);
  assert.match(mdHtml, /sciauto-math-block/);
  assert.match(mdHtml, /sciauto-code-copy-btn/);

  // 3. HostTerminal performs terminal-attach lease handshake, reads snap.text, and increments sequence on write
  const calls = [];
  const doc = createFakeDom();
  const tBox = doc.createElement("div");
  const tRoot = rtMod.createRoot(tBox);
  tRoot.render(
    h(termMod.HostTerminal, {
      request: async (op, payload) => {
        calls.push([op, payload]);
        if (op === "terminal-workspace") return { sessions: [{ id: "pty_1", number: 1 }] };
        if (op === "terminal-attach") return { connection: "lease_99", sequence: 0 };
        if (op === "terminal-read") return { text: "PS E:\\SCIAuto> ok\r\n", cursor: 20, closed: false };
        if (op === "terminal-write") return { sequence: payload.sequence };
        return {};
      },
    }),
  );
  await new Promise((r) => setTimeout(r, 40));
  assert.ok(calls.some(([op, p]) => op === "terminal-attach" && p.session === "pty_1"), "Must call terminal-attach with sessionId");
  assert.ok(calls.some(([op, p]) => op === "terminal-read" && p.session === "lease_99"), "Must read using lease connection token");
  assert.match(tBox.textContent, /PS E:\\SCIAuto> ok/);
  const cmdInput = tBox.findAll((el) => el.getAttribute("aria-label") === "终端命令输入")[0];
  cmdInput.value = "pytest -q";
  cmdInput.dispatchEvent({ type: "input", target: cmdInput });
  await new Promise((r) => setTimeout(r, 10));
  const form = tBox.findAll((el) => el.tagName === "FORM")[0];
  form.dispatchEvent({ type: "submit", preventDefault() {} });
  await new Promise((r) => setTimeout(r, 25));
  const writeCall = calls.find(([op]) => op === "terminal-write");
  assert.ok(writeCall, "Submitting terminal command must call terminal-write");
  assert.equal(writeCall[1].session, "lease_99");
  assert.equal(writeCall[1].sequence, 1);
  tRoot.unmount();

  // 4. Verify all 5 new workstation suites render cleanly
  const paletteHtml = rtMod.renderToHtml(h(cmdMod.CommandPaletteModal, { open: true, request: async () => ({ results: [] }), onClose() {} }));
  assert.match(paletteHtml, /data-command-palette="true"/);

  const filesHtml = rtMod.renderToHtml(h(filesMod.ProjectFilesInspector, { project: { id: "p1" }, session: { id: "c1" }, writable: true, request: async () => ({ items: [] }) }));
  assert.match(filesHtml, /data-rail-card="files"/);
  assert.match(filesHtml, /历史快照/);

  const labHtml = rtMod.renderToHtml(h(labMod.LabWorkflowWorkspace, { project: { id: "p1" }, session: { id: "c1" }, writable: true, request: async () => ({ items: [] }) }));
  assert.match(labHtml, /流程图/);
  assert.match(labHtml, /工具箱/);
  assert.match(labHtml, /笔记本/);

  const msHtml = rtMod.renderToHtml(h(msMod.ManuscriptAndLiteratureWorkspace, { project: { id: "p1" }, session: { id: "c1" }, writable: true, request: async () => ({ items: [] }) }));
  assert.match(msHtml, /data-structured-study-form="true"/);
  assert.match(msHtml, /书架/);
  assert.match(msHtml, /编译/);
  assert.match(msHtml, />—</, "Manuscript release gate rings must start at unmeasured em-dash");

  const setHtml = rtMod.renderToHtml(h(setMod.CapabilitiesAndSettingsWorkspace, { project: { id: "p1" }, session: { id: "c1" }, writable: true, request: async () => ({ items: [] }) }));
  assert.match(setHtml, /规则/);
  assert.match(setHtml, /连接器/);
  assert.match(setHtml, /data-skill-archive-installer="true"/);
  assert.match(msHtml, /data-academic-omnibar="true"/);
  assert.match(msHtml, /sciauto-blueprint-grid/);

  // 5. TokenCacheSparkline + DonutScoreRing micro-bars + Collapsible MCP/SSH Topology Tiles
  const sparkHtml = rtMod.renderToHtml(
    h(vgMod.TokenCacheSparkline, {
      rounds: [
        { round: 1, inputTokens: 1200, cacheReadTokens: 600, outputTokens: 200 },
        { round: 2, inputTokens: 2400, cacheReadTokens: 1800, outputTokens: 320 },
      ],
    }),
  );
  assert.match(sparkHtml, /data-token-sparkline="true"/);
  assert.match(sparkHtml, /<path /);

  const ringBarsHtml = rtMod.renderToHtml(
    h(vgMod.DonutScoreRing, {
      score: 92,
      label: "引文保真",
      bars: [{ ratio: 1, state: "ok" }, { ratio: 0.6, state: "warn" }],
    }),
  );
  assert.match(ringBarsHtml, /sciauto-micro-bars/);

  const connDefaultHtml = rtMod.renderToHtml(
    h(setSuiteMod.ConnectorsAndRemoteComputePanel, {
      project: { id: "p1" },
      session: { id: "c1" },
      connectors: [{ name: "zotero-local", version: "v1", catalogue: { status: "complete" } }],
      writable: true,
      request: async () => ({ items: [] }),
    }),
  );
  assert.match(connDefaultHtml, /data-mcp-topology-card="true"/);
  assert.match(connDefaultHtml, /data-ssh-topology-card="true"/);
  assert.doesNotMatch(connDefaultHtml, /新连接器名称/, "MCP CRUD form must collapse behind + drawer by default");
  assert.doesNotMatch(connDefaultHtml, /SSH 主机别名/, "SSH CRUD form must collapse behind + drawer by default");
});

test("UI.POLISH.07: Editorial stream renders collapsible Worked-Through N Steps timeline, inline $ terminal, deliverable card opening 50/50 LaTeX+Paper and Figure|Code Split Workbench", async () => {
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

  let rtMod, wbMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    wbMod = await import("./open_shell/open-workbench.js?polish=split");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(
    h(wbMod.OpenWorkbenchApp, {
      initialSnapshot: {
        projects: [{ id: "p1", title: "叠层衍射相位恢复" }],
        activeProject: {
          id: "p1",
          title: "叠层衍射相位恢复",
          role: "owner",
          chats: [
            { id: "c1", title: "低剂量误差上界", pinned: true, turnCount: 2 },
            { id: "c2", title: "图 1 置信带重绘", active: true },
          ],
        },
        session: {
          id: "c1",
          title: "低剂量误差上界",
          label: "SCIAuto",
          messages: [
            { role: "user", content: "检索近五年低剂量叠层衍射文献并拟合随机效应误差模型，生成结果手稿。", turn: "u1" },
            {
              role: "assistant",
              turn: "a1",
              elapsedLabel: "14s",
              content: "已完成文献效应量提取与随机效应模型拟合，封存验证集 RMSE 下降 24.6%。",
              tools: [
                { id: "s1", name: "paper_search", summary: "检索低剂量相位恢复对照研究 (n=18)", duration: "3.2s" },
                {
                  id: "s2",
                  name: "sciauto_run_python",
                  summary: "拟合随机效应回归 fit_random_effects.py",
                  command: "python scripts/fit_random_effects.py --holdout sealed",
                  stdout: "Holdout ΔRMSE = -24.6% (95% CI [-29.1%, -19.8%], p < 0.001)",
                  duration: "8.4s",
                },
                {
                  id: "s3",
                  name: "write_manuscript",
                  summary: "写入 manuscript/results_draft.tex",
                  path: "manuscript/results_draft.tex",
                  deliverableTitle: "低剂量相位恢复 — 定量结果初稿",
                  diffAdd: 64,
                  diffDel: 12,
                  duration: "1.9s",
                },
              ],
            },
          ],
          goals: [],
        },
      },
      customRequest: async () => ({ items: [] }),
    }),
  );

  assert.match(box.textContent, /已执行 3 步/, "Must aggregate tool calls into Worked-Through N Steps timeline");
  assert.match(box.textContent, /\+64/, "Must render added line diff count");
  assert.match(box.textContent, /-12/, "Must render deleted line diff count");
  assert.equal(box.findAll((el) => el.getAttribute("data-inline-terminal") === "true").length, 1, "Must render inline $ terminal block");
  assert.equal(box.findAll((el) => el.getAttribute("data-deliverable-cards") === "true").length, 1, "Must render horizontal deliverable card");

  // Click [打开] on the LaTeX deliverable card -> expands right Split Workbench in wide 50/50 mode!
  const openBtn = box.findAll((el) => el.getAttribute("data-open-deliverable") === "latex")[0];
  assert.ok(openBtn, "Deliverable card must expose data-open-deliverable='latex' button");
  openBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));

  const shellNode = box.findAll((el) => el.getAttribute("data-open-workbench") === "true")[0];
  assert.equal(shellNode.getAttribute("data-right-collapsed"), "false");
  assert.equal(shellNode.getAttribute("data-wide-split"), "true", "LaTeX tab must activate wide 50/50 split workbench");
  assert.equal(box.findAll((el) => el.getAttribute("data-split-latex-studio") === "true").length, 1);
  assert.match(box.textContent, /待编译/);

  // Switch Split Workbench tab to 图表 (figure)
  const figTabBtn = box.findAll((el) => el.tagName === "BUTTON" && el.getAttribute("role") === "tab" && el.textContent.includes("图表"))[0];
  assert.ok(figTabBtn);
  figTabBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(box.findAll((el) => el.getAttribute("data-split-figure-studio") === "true").length, 1);
  assert.equal(box.findAll((el) => el.getAttribute("data-figure-mode-toggle") === "true").length, 1);
  assert.equal(box.findAll((el) => el.getAttribute("data-figure-annotation-popover") === "true").length, 1);

  root.unmount();
});

test("UI.POLISH.08: Bundled offline Geist + JetBrains Mono WOFF2 + Noto Sans SC font stack and explicit Model / Effort / Multi-Agent composer controls", async () => {
  const tokensCss = fs.readFileSync(path.join(OPEN_SHELL, "styles/tokens.css"), "utf8");
  assert.match(tokensCss, /@font-face\s*\{\s*font-family:\s*"Geist"/);
  assert.match(tokensCss, /@font-face\s*\{\s*font-family:\s*"JetBrains Mono"/);
  const notoIdx = tokensCss.indexOf('"Noto Sans SC"');
  const yaheiIdx = tokensCss.indexOf('"Microsoft YaHei UI"');
  assert.ok(notoIdx > 0 && yaheiIdx > notoIdx, "Noto Sans SC must precede Microsoft YaHei UI in --font-sans");

  const geistBytes = fs.readFileSync(path.join(OPEN_SHELL, "fonts/geist-latin.woff2"));
  const jbBytes = fs.readFileSync(path.join(OPEN_SHELL, "fonts/jetbrains-mono-latin.woff2"));
  assert.equal(geistBytes.subarray(0, 4).toString("ascii"), "wOF2");
  assert.equal(jbBytes.subarray(0, 4).toString("ascii"), "wOF2");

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

  let rtMod, wbMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    wbMod = await import("./open_shell/open-workbench.js?polish=composer-v7");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const sentCalls = [];
  const doc = createFakeDom();
  const box = doc.createElement("div");
  const root = rtMod.createRoot(box);

  root.render(
    h(wbMod.OpenWorkbenchApp, {
      initialSnapshot: {
        projects: [{ id: "p1", title: "光谱拟合课题" }],
        activeProject: { id: "p1", title: "光谱拟合课题", role: "owner", chats: [] },
        session: { id: "", project: "p1", messages: [], goals: [] },
        catalog: {
          version: "cat-v7",
          recommended: "m-pro",
          items: [
            { id: "m-pro", label: "Gemini 2.5 Pro" },
            { id: "m-rev", label: "Claude Sonnet 4.5" },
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

  // Primary Model Picker + consolidated 会话选项 trigger must be rendered directly on the composer bar with zero raw <select>
  const modelBtn = box.findAll((el) => el.getAttribute("data-composer-model-trigger") === "true")[0];
  const sessionOptsBtn = box.findAll((el) => el.getAttribute("data-composer-session-options-trigger") === "true")[0];
  assert.ok(modelBtn, "Model switcher trigger must be visible on composer bar");
  assert.ok(sessionOptsBtn, "Unified 会话选项 trigger must be visible on composer bar");
  assert.equal(box.findAll((el) => el.getAttribute("data-composer-effort-trigger") === "true").length, 0);
  assert.equal(box.findAll((el) => el.getAttribute("data-composer-agent-trigger") === "true").length, 0);
  const composerNode = box.findAll((el) => el.getAttribute("data-tour-anchor") === "composer")[0];
  assert.equal(composerNode.findAll((el) => el.tagName === "SELECT").length, 0, "Composer must not use native <select>");

  // 1) Switch model on empty home screen -> updates displayed model immediately
  modelBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  const revOption = box.findAll((el) => el.getAttribute("role") === "menuitemradio" && el.textContent.includes("Claude Sonnet 4.5"))[0];
  assert.ok(revOption);
  revOption.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.match(modelBtn.textContent, /Claude Sonnet 4\.5/);

  // 2) Open unified 会话选项 popover -> switch reasoning effort to 极限 (max) and collaboration mode to 双智能体 (dual)
  sessionOptsBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  const maxOpt = box.findAll((el) => el.getAttribute("data-session-opt-effort") === "max")[0];
  assert.ok(maxOpt);
  maxOpt.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));

  const dualOpt = box.findAll((el) => el.getAttribute("data-session-opt-agent") === "dual")[0];
  assert.ok(dualOpt);
  dualOpt.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 0));
  assert.match(sessionOptsBtn.textContent, /双智能体/);

  // 4) Submit home prompt with the chosen model, effort and reviewer policy.
  const ta = box.findAll((el) => el.tagName === "TEXTAREA")[0];
  ta.value = "分析拉曼峰位漂移";
  ta.dispatchEvent({ type: "input", target: ta });
  await new Promise((r) => setTimeout(r, 0));
  const sendBtn = box.findAll((el) => el.getAttribute("data-composer-send") === "true")[0];
  sendBtn.dispatchEvent({ type: "click" });
  await new Promise((r) => setTimeout(r, 20));
  const homeCall = sentCalls.find(([op]) => op === "start-home-turn");
  assert.ok(homeCall, "Must dispatch start-home-turn");
  assert.equal(homeCall[1].model, "m-rev");
  assert.equal(homeCall[1].options.effort, "max");
  assert.deepEqual(homeCall[1].reviewer, { mode: "model", model: "m-pro" });

  root.unmount();
});

test("UI.POLISH.09: Zero banned AI jargon phrases across the entire bundled open_shell application", () => {
  const pyCandidates = [process.env.SCIAUTO_PYTHON, "E:\\envs\\research-sci\\python.exe", "python"].filter(Boolean);
  const pyCode = [
    "import json, sys",
    "sys.path[:0] = ['.', '..']",
    "import local_assets",
    "files = local_assets.open_shell_files()",
    "banned = ['主舞台', '分层契约', '拓扑与沙箱', '最小判别', '级联重审', '零衰减', '零污染', '定稿三联', '三联核验', '零色度', '工具工坊', '三层指令', '双引擎排版', '开启今日探索', '假设蓝图账本', '去 AI 腔', '去腔']",
    "hits = []",
    "for k, raw in sorted(files.items()):",
    "    if not k.endswith(('.js', '.mjs', '.html', '.css')): continue",
    "    txt = raw.decode('utf8')",
    "    for b in banned:",
    "        if b in txt: hits.append([k, b])",
    "    if k.startswith('assets/sciauto-open-') and 'MVE' in txt:",
    "        hits.append([k, 'MVE'])",
    "print(json.dumps({'hits': hits}))",
  ].join("\n");
  let report = null;
  for (const bin of pyCandidates) {
    const proc = spawnSync(bin, ["-B", "-c", pyCode], { cwd: HERE, encoding: "utf8" });
    if (proc.status === 0 && proc.stdout.trim()) {
      report = JSON.parse(proc.stdout.trim());
      break;
    }
  }
  assert.ok(report, "Bundle jargon audit must execute");
  assert.deepEqual(report.hits, [], `Banned AI jargon phrases found in bundle: ${JSON.stringify(report.hits)}`);
});
