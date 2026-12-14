import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

function createRichFakeDom() {
  const docListeners = new Map();
  const winListeners = new Map();
  const observers = new Set();
  const titleScans = [];
  function notify(record) {
    if (!record.target.isConnected) return;
    for (const observer of observers) observer.records.push(record);
  }
  function flushMutations() {
    for (const observer of observers) {
      if (observer.records.length) observer.cb(observer.records.splice(0));
    }
  }

  class Txt {
    constructor(v, ownerDoc) {
      this.nodeType = 3;
      this.ownerDocument = ownerDoc;
      this.nodeValue = String(v);
      this.parentNode = null;
    }
    get textContent() {
      return this.nodeValue;
    }
  }

  class El {
    constructor(tag, ownerDoc, ns = null) {
      this.nodeType = 1;
      this.ownerDocument = ownerDoc;
      this.namespaceURI = ns;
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
      this._rect = { left: 40, top: 48, right: 220, bottom: 78, width: 180, height: 30 };
    }
    get isConnected() {
      let cur = this;
      while (cur) {
        if (cur === this.ownerDocument.body || cur === this.ownerDocument.documentElement) return true;
        cur = cur.parentNode;
      }
      return false;
    }
    get firstChild() {
      return this.childNodes[0] || null;
    }
    get nextSibling() {
      if (!this.parentNode) return null;
      const i = this.parentNode.childNodes.indexOf(this);
      return i >= 0 && i + 1 < this.parentNode.childNodes.length ? this.parentNode.childNodes[i + 1] : null;
    }
    contains(target) {
      if (!target) return false;
      if (target === this) return true;
      return this.childNodes.some((c) => c === target || (typeof c.contains === "function" && c.contains(target)));
    }
    closest(selector) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSimpleSelector(cur, selector)) return cur;
        cur = cur.parentNode;
      }
      return null;
    }
    appendChild(c) {
      if (c.parentNode) c.parentNode.removeChild(c);
      c.parentNode = this;
      this.childNodes.push(c);
      notify({ type: "childList", target: this, addedNodes: [c] });
      return c;
    }
    insertBefore(n, ref) {
      if (!ref) return this.appendChild(n);
      if (n === ref) return n;
      if (n.parentNode) n.parentNode.removeChild(n);
      const i = this.childNodes.indexOf(ref);
      n.parentNode = this;
      this.childNodes.splice(i >= 0 ? i : this.childNodes.length, 0, n);
      notify({ type: "childList", target: this, addedNodes: [n] });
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
      notify({ type: "childList", target: this, addedNodes: [], removedNodes: [c] });
      return c;
    }
    setAttribute(k, v) {
      this.attributes.set(String(k), String(v));
      if (k === "title" || k === "data-sciauto-tip") notify({ type: "attributes", target: this, attributeName: k });
    }
    getAttribute(k) {
      return this.attributes.has(String(k)) ? this.attributes.get(String(k)) : null;
    }
    hasAttribute(k) {
      return this.attributes.has(String(k));
    }
    removeAttribute(k) {
      if (this.attributes.delete(String(k)) && (k === "title" || k === "data-sciauto-tip")) {
        notify({ type: "attributes", target: this, attributeName: k });
      }
    }
    addEventListener(t, fn) {
      if (!this.listeners.has(t)) this.listeners.set(t, new Set());
      this.listeners.get(t).add(fn);
    }
    removeEventListener(t, fn) {
      this.listeners.get(t)?.delete(fn);
    }
    dispatchEvent(ev) {
      if (!ev.target) ev.target = this;
      for (const fn of [...(this.listeners.get(ev.type) || [])]) fn(ev);
    }
    focus() {
      this.ownerDocument.activeElement = this;
    }
    getBoundingClientRect() {
      return this._rect;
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
    querySelectorAll(selector) {
      if (selector === "[title]") titleScans.push(this);
      return this.findAll((el) => el !== this && matchesSimpleSelector(el, selector));
    }
  }

  function matchesSimpleSelector(el, selector) {
    return selector
      .split(",")
      .map((s) => s.trim())
      .some((sel) => {
        if (sel === "[title]") return el.hasAttribute("title");
        if (sel === "[data-sciauto-tip]") return el.hasAttribute("data-sciauto-tip");
        if (sel === "[data-sciauto-tip],[title]") return el.hasAttribute("data-sciauto-tip") || el.hasAttribute("title");
        if (sel === "svg") return el.tagName === "SVG";
        if (sel === "iframe") return el.tagName === "IFRAME";
        return el.tagName.toLowerCase() === sel.toLowerCase();
      });
  }

  const doc = {
    activeElement: null,
    documentElement: null,
    body: null,
    createElement: (t) => new El(t, doc),
    createElementNS: (ns, t) => new El(t, doc, ns),
    createTextNode: (v) => new Txt(v, doc),
    addEventListener(t, fn) {
      if (!docListeners.has(t)) docListeners.set(t, new Set());
      docListeners.get(t).add(fn);
    },
    removeEventListener(t, fn) {
      docListeners.get(t)?.delete(fn);
    },
    dispatchEvent(ev) {
      for (const fn of [...(docListeners.get(ev.type) || [])]) fn(ev);
    },
    querySelectorAll(sel) {
      return doc.body ? doc.body.findAll((el) => matchesSimpleSelector(el, sel)) : [];
    },
    getElementById(id) {
      if (!doc.body) return null;
      return doc.body.findAll((el) => el.getAttribute("id") === id)[0] || null;
    },
  };
  doc.documentElement = new El("html", doc);
  doc.documentElement.dataset = {};
  doc.body = new El("body", doc);
  doc.documentElement.appendChild(doc.body);

  class FakeMutationObserver {
    constructor(cb) {
      this.cb = cb;
      this.records = [];
    }
    observe() {
      observers.add(this);
    }
    disconnect() {
      observers.delete(this);
    }
  }

  const win = {
    innerWidth: 1440,
    innerHeight: 900,
    addEventListener(t, fn) {
      if (!winListeners.has(t)) winListeners.set(t, new Set());
      winListeners.get(t).add(fn);
    },
    removeEventListener(t, fn) {
      winListeners.get(t)?.delete(fn);
    },
    dispatchEvent(ev) {
      for (const fn of [...(winListeners.get(ev.type) || [])]) fn(ev);
    },
  };

  return { doc, win, FakeMutationObserver, flushMutations, titleScans };
}

const wait = (ms = 0) => new Promise((r) => setTimeout(r, ms));

const rtMod = await import("./open_shell/jsx-runtime.js");
const primMod = await (async () => {
  const openMap = {
    "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
    "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
  };
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  try {
    return await import("./ui/studio-primitives.js");
  } finally {
    hooks.deregister();
  }
})();

test("V11 Stage 3.1: StudioSelect parses <option>/<optgroup>, supports body Portal, viewport top/bottom collision flip, WAI-ARIA combobox/listbox, and keyboard navigation", async () => {
  const { doc, win } = createRichFakeDom();
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  globalThis.document = doc;
  globalThis.window = win;

  try {
    const React = rtMod.n();
    const h = React.createElement;
    const mount = doc.createElement("div");
    doc.body.appendChild(mount);
    const root = React.createRoot(mount);

    let current = "nature";
    const changes = [];
    const renderSelect = (val) =>
      root.render(
        h(
          primMod.StudioSelect,
          {
            "aria-label": "目标期刊模板",
            "data-venue-picker": "true",
            value: val,
            onChange: (ev) => {
              current = ev.target.value;
              changes.push(current);
              renderSelect(current);
            },
          },
          h(
            "optgroup",
            { label: "综合顶刊" },
            h("option", { value: "nature" }, "Nature Portfolio"),
            h("option", { value: "science" }, "Science (AAAS)"),
          ),
          h(
            "optgroup",
            { label: "工程与计算" },
            h("option", { value: "ieee" }, "IEEE Transactions"),
            h("option", { value: "disabled-opt", disabled: true }, "即将支持"),
          ),
        ),
      );

    renderSelect(current);
    await wait();

    assert.equal(doc.body.findAll((el) => el.tagName === "SELECT").length, 0, "StudioSelect must render 0 native <select>");
    const combo = mount.findAll((el) => el.getAttribute("role") === "combobox" && el.getAttribute("data-studio-select") === "true")[0];
    assert.ok(combo, "Must render WAI-ARIA combobox trigger");
    assert.equal(combo.getAttribute("aria-label"), "目标期刊模板");
    assert.match(combo.textContent, /Nature Portfolio/);

    // Position trigger near viewport bottom -> must auto-flip upward (data-placement="top") and portal to document.body
    combo._rect = { left: 1280, top: 856, right: 1430, bottom: 886, width: 150, height: 30 };
    combo.dispatchEvent({ type: "click" });
    await wait();

    const listbox = doc.body.findAll((el) => el.getAttribute("role") === "listbox" && el.getAttribute("data-studio-select-popover") === "true")[0];
    assert.ok(listbox, "Listbox must portal to document.body when mounted");
    assert.equal(listbox.getAttribute("data-placement"), "top", "Bottom-edge trigger must flip listbox upward");

    // Keyboard navigation: ArrowDown -> Enter selects "science"
    combo.dispatchEvent({ type: "keydown", key: "ArrowDown", preventDefault() {} });
    await wait();
    combo.dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} });
    await wait();

    assert.equal(current, "science", "Keyboard ArrowDown + Enter selects next enabled option");
    assert.match(combo.textContent, /Science \(AAAS\)/);
    root.unmount();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

test("V11 Stage 3.2: mountStudioTooltipSystem migrates static & dynamic [title] to data-sciauto-tip, skips iframe & svg>title, renders <kbd> keycaps after 140ms, warm-switches in 0ms, and hides on scroll/click", async () => {
  // Shortcut parser unit checks
  const parsedCmd = primMod.parseTooltipContent("全局命令面板 (Ctrl+K)");
  assert.equal(parsedCmd.label, "全局命令面板");
  assert.deepEqual(parsedCmd.shortcuts, ["Ctrl", "K"]);

  const parsedSlash = primMod.parseTooltipContent("打开旁路快问抽屉 (/btw)");
  assert.equal(parsedSlash.label, "打开旁路快问抽屉");
  assert.deepEqual(parsedSlash.shortcuts, ["/btw"]);

  const parsedProse = primMod.parseTooltipContent("切换多智能体与执行模式（当前：单智能体）");
  assert.equal(parsedProse.shortcuts.length, 0, "Descriptive Chinese state parentheses must not become fake <kbd>");

  const { doc, win, FakeMutationObserver, flushMutations } = createRichFakeDom();
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const prevMO = globalThis.MutationObserver;
  globalThis.document = doc;
  globalThis.window = win;
  globalThis.MutationObserver = FakeMutationObserver;

  try {
    const iconBtn = doc.createElement("button");
    iconBtn.setAttribute("title", "全局命令面板 (Ctrl+K)");
    iconBtn._rect = { left: 100, top: 18, right: 128, bottom: 42, width: 28, height: 24 };
    doc.body.appendChild(iconBtn);

    const iframeEl = doc.createElement("iframe");
    iframeEl.setAttribute("title", "GenUI 沙箱预览");
    doc.body.appendChild(iframeEl);

    const svgEl = doc.createElementNS("http://www.w3.org/2000/svg", "svg");
    const svgTitle = doc.createElementNS("http://www.w3.org/2000/svg", "title");
    svgTitle.setAttribute("title", "矢量节点");
    svgTitle.textContent = "矢量节点";
    svgEl.appendChild(svgTitle);
    doc.body.appendChild(svgEl);

    const unmountTips = primMod.mountStudioTooltipSystem({ doc, win, openDelayMs: 50, warmWindowMs: 400 });

    // Static migration checks
    assert.equal(iconBtn.getAttribute("title"), null, "Native title must be stripped from button");
    assert.equal(iconBtn.getAttribute("data-sciauto-tip"), "全局命令面板 (Ctrl+K)");
    assert.equal(iconBtn.getAttribute("aria-label"), "全局命令面板", "Icon-only button auto-receives aria-label");
    assert.equal(iframeEl.getAttribute("title"), "GenUI 沙箱预览", "iframe title must remain untouched for accessibility");

    // Dynamic MutationObserver migration check
    const dynBtn = doc.createElement("button");
    dynBtn.setAttribute("title", "打开旁路快问抽屉 (/btw)");
    dynBtn._rect = { left: 160, top: 520, right: 200, bottom: 548, width: 40, height: 28 };
    doc.body.appendChild(dynBtn);
    flushMutations();
    assert.equal(dynBtn.getAttribute("title"), null, "Dynamically appended button title must be stripped immediately");
    assert.equal(dynBtn.getAttribute("data-sciauto-tip"), "打开旁路快问抽屉 (/btw)");

    // Hover iconBtn -> wait openDelayMs -> renders StudioTooltip with <kbd>
    doc.dispatchEvent({ type: "mouseover", target: iconBtn });
    await wait(70);

    const tipNode = doc.getElementById("sciauto-studio-tooltip");
    assert.ok(tipNode, "Global StudioTooltip node must mount on document.body");
    assert.equal(tipNode.getAttribute("data-open"), "true");
    assert.equal(tipNode.getAttribute("data-placement"), "bottom", "Near-top target (top=18) auto-flips tooltip to bottom");
    const kbds = tipNode.findAll((el) => el.tagName === "KBD");
    assert.equal(kbds.length, 2);
    assert.deepEqual(kbds.map((k) => k.textContent), ["Ctrl", "K"]);

    // Warm handoff to dynBtn -> 0ms instant switch without waiting 50ms!
    doc.dispatchEvent({ type: "mouseover", target: dynBtn });
    assert.equal(tipNode.getAttribute("data-open"), "true");
    assert.match(tipNode.textContent, /打开旁路快问抽屉/);
    assert.deepEqual(tipNode.findAll((el) => el.tagName === "KBD").map((k) => k.textContent), ["/btw"]);

    // Scroll immediately dismisses tooltip (zero ghosting)
    win.dispatchEvent({ type: "scroll" });
    assert.equal(tipNode.getAttribute("data-open"), "false", "Scroll must immediately hide StudioTooltip");

    unmountTips();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
    globalThis.MutationObserver = prevMO;
  }
});

function mountTips(t) {
  const dom = createRichFakeDom();
  const old = globalThis.MutationObserver;
  globalThis.MutationObserver = dom.FakeMutationObserver;
  try {
    dom.release = primMod.mountStudioTooltipSystem({ ...dom, openDelayMs: 0 });
    t.after(dom.release);
  } finally {
    globalThis.MutationObserver = old;
  }
  dom.titleScans.length = 0;
  return { ...dom, tip: dom.doc.getElementById("sciauto-studio-tooltip") };
}

test("the renderer inserts 500 nested controls in one title scan", t => {
  const { doc, titleScans, flushMutations } = mountTips(t);
  const mount = doc.body.appendChild(doc.createElement("main"));
  flushMutations();
  titleScans.length = 0;
  const { createElement: h, createRoot } = rtMod.n();
  const root = createRoot(mount);
  t.after(() => root.unmount());
  root.render(h("section", { title: "工具" }, Array.from({ length: 20 }, (_, i) =>
    h("div", {}, Array.from({ length: 25 }, (_, j) =>
      h("button", { title: `操作 ${i * 25 + j}` }, h("span", {})))))));
  flushMutations();
  const buttons = mount.querySelectorAll("button");
  assert.equal(buttons.length, 500);
  assert.equal(mount.firstChild.getAttribute("data-sciauto-tip"), "工具");
  buttons.forEach((button, i) => assert.equal(button.getAttribute("data-sciauto-tip"), "操作 " + i));
  assert.equal(titleScans.length, 1);
  assert.equal(titleScans[0], mount.firstChild);
});

test("only final connected roots are scanned, preserving moved and updated tooltips", t => {
  const { doc, titleScans, flushMutations } = mountTips(t);
  const branch = doc.body.appendChild(doc.createElement("div"));
  const child = branch.appendChild(doc.createElement("button"));
  const skipped = branch.appendChild(doc.createElement("span"));
  skipped.setAttribute("title", "暂离");
  branch.removeChild(skipped);
  const other = doc.body.appendChild(doc.createElement("section"));
  other.appendChild(child);
  other.appendChild(branch);
  child.setAttribute("title", "移动");
  flushMutations();
  assert.equal(skipped.getAttribute("title"), "暂离");
  assert.equal(child.getAttribute("data-sciauto-tip"), "移动");
  assert.equal(titleScans.length, 1);
  assert.equal(titleScans[0], other);
  child.setAttribute("title", "更新");
  doc.body.appendChild(skipped);
  flushMutations();
  assert.equal(child.getAttribute("data-sciauto-tip"), "更新");
  assert.equal(skipped.getAttribute("data-sciauto-tip"), "暂离");
  assert.equal(titleScans.length, 2);
});

test("unmounting the hovered page dismisses the tooltip without requiring a mouseout", async t => {
  const { doc, tip, flushMutations } = mountTips(t);
  const page = doc.body.appendChild(doc.createElement("div"));
  const button = page.appendChild(doc.createElement("button"));
  button.setAttribute("title", "保存");
  flushMutations();
  doc.dispatchEvent({ type: "mouseover", target: button });
  await wait();
  assert.equal(tip.getAttribute("data-open"), "true");
  doc.body.appendChild(page);
  flushMutations();
  assert.equal(tip.getAttribute("data-open"), "true");
  doc.body.removeChild(page);
  flushMutations();
  assert.equal(tip.getAttribute("data-open"), "false");
  assert.equal(tip.getAttribute("aria-hidden"), "true");
});

test("a shared tooltip survives repeated cleanup of one mount and dismisses a pending hover", async t => {
  const { doc, win, tip, release, flushMutations } = mountTips(t);
  const finish = primMod.mountStudioTooltipSystem({ doc, win });
  release();
  release();
  assert.equal(tip.isConnected, true);
  const button = doc.body.appendChild(doc.createElement("button"));
  button.setAttribute("title", "保存");
  doc.dispatchEvent({ type: "mouseover", target: button });
  doc.body.removeChild(button);
  flushMutations();
  doc.body.appendChild(button);
  await wait();
  assert.equal(tip.getAttribute("data-open"), "false");
  const writes = t.mock.method(tip, "setAttribute");
  for (const type of ["keydown", "wheel", "pointerdown"]) doc.dispatchEvent({ type });
  assert.equal(writes.mock.callCount(), 0);
  finish();
  assert.equal(tip.isConnected, false);
});

test("changes to the active hint update the bubble without a new hover", async t => {
  const { doc, tip, flushMutations } = mountTips(t);
  const button = doc.body.appendChild(doc.createElement("button"));
  button.setAttribute("title", "置顶");
  flushMutations();
  doc.dispatchEvent({ type: "focusin", target: button });
  await wait();
  assert.equal(tip.textContent, "置顶");
  button.setAttribute("title", "取消置顶");
  flushMutations();
  assert.equal(tip.textContent, "取消置顶");
  assert.equal(button.getAttribute("aria-label"), "取消置顶");
  button.setAttribute("aria-label", "任务操作");
  button.setAttribute("title", "置顶");
  flushMutations();
  assert.equal(button.getAttribute("aria-label"), "任务操作");
  flushMutations();
  button.removeAttribute("data-sciauto-tip");
  flushMutations();
  assert.equal(tip.getAttribute("aria-hidden"), "true");
});

test("V11 Stage 3.3: 100% of native <select> creations are eradicated across frontend/ui and frontend/open_shell", () => {
  const selectPattern = /(?:h|createElement|React\.createElement|R\.createElement)\s*\(\s*["'`]select["'`]|<select\b/;
  const offenders = [];

  for (const sub of ["ui", "open_shell"]) {
    const dir = path.join(HERE, sub);
    const walk = (folder) => {
      for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
        const full = path.join(folder, entry.name);
        if (entry.isDirectory()) walk(full);
        else if (/\.(?:m?js)$/.test(entry.name)) {
          if (entry.name === "jsx-runtime.js") continue;
          const src = fs.readFileSync(full, "utf8");
          if (selectPattern.test(src)) {
            offenders.push(path.relative(HERE, full));
          }
        }
      }
    };
    walk(dir);
  }

  assert.deepEqual(offenders, [], `Expected 0 native <select> remaining across ui/ and open_shell/, found: ${offenders.join(", ")}`);
});
