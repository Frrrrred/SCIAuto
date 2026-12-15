// Stage 4 TDD Behavioral Tests: Desktop Bridge Shortcuts & Theme Titlebar Sync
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
    getElementById() { return null; },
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

const flush = async (rounds = 8) => {
  for (let i = 0; i < rounds; i++) {
    await new Promise((r) => setTimeout(r, 5));
  }
};

test("V8.S4.01: OpenWorkbenchApp wires sciautoDesktop theme sync and desktop app shortcuts (Ctrl+N, Ctrl+W, Ctrl+K, Ctrl+,, Ctrl+1..9, Ctrl+Shift+[/])", async () => {
  const storage = new Map([["sciauto.tabs.proj-1", JSON.stringify(["c-1", "c-2", "c-3"])]]);
  const winListeners = new Map();
  const themeSyncCalls = [];
  const doc = createFakeDom();
  const loc = {
    pathname: "/project/proj-1/chat/c-2",
    search: "",
    hash: "",
    get href() { return "http://127.0.0.1:56442" + this.pathname + this.search + this.hash; },
  };
  const fakeWin = {
    location: loc,
    innerWidth: 1440,
    history: {
      state: null,
      pushState(st, _t, url) { this.state = st; loc.pathname = String(url).split("?")[0]; },
      replaceState(st, _t, url) { this.state = st; loc.pathname = String(url).split("?")[0]; },
    },
    sciautoDesktop: {
      isDesktopApp: true,
      platform: "win32",
      setThemeSource: (t) => themeSyncCalls.push(t),
      pickDirectory: async () => "E:/Projects/Demo",
      revealPath: async () => true,
      openLogs: async () => true,
    },
    addEventListener(t, fn) {
      if (!winListeners.has(t)) winListeners.set(t, new Set());
      winListeners.get(t).add(fn);
    },
    removeEventListener(t, fn) { winListeners.get(t)?.delete(fn); },
    dispatchEvent(ev) { for (const fn of [...(winListeners.get(ev.type) || [])]) fn(ev); },
  };
  const prevWin = Object.getOwnPropertyDescriptor(globalThis, "window");
  const prevDoc = Object.getOwnPropertyDescriptor(globalThis, "document");
  const prevHist = Object.getOwnPropertyDescriptor(globalThis, "history");
  const prevStorage = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  const prevPop = Object.getOwnPropertyDescriptor(globalThis, "PopStateEvent");
  Object.defineProperty(globalThis, "window", { configurable: true, value: fakeWin });
  Object.defineProperty(globalThis, "document", { configurable: true, value: doc });
  Object.defineProperty(globalThis, "history", { configurable: true, value: fakeWin.history });
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: {
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
      removeItem: (k) => storage.delete(k),
    },
  });
  Object.defineProperty(globalThis, "PopStateEvent", {
    configurable: true,
    value: class PopStateEvent { constructor(t, init = {}) { this.type = t; this.state = init.state || null; } },
  });

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, openMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    openMod = await import("./open_shell/open-workbench.js?v8s4=1");
  } finally {
    hooks.deregister();
  }

  try {
    const React = rtMod.n();
    const calls = [];
    const chats = [
      { id: "c-1", title: "任务 1" },
      { id: "c-2", title: "任务 2" },
      { id: "c-3", title: "任务 3" },
    ];
    const req = async (action, payload = {}) => {
      calls.push({ action, payload });
      if (action === "appearance") return { theme: "dark", version: 1 };
      if (action === "set-appearance") return { theme: payload.theme, version: 2 };
      if (action === "projects") return [{ id: "proj-1", title: "桌面快捷键工程", role: "owner", chats }];
      if (action === "open") return { id: "proj-1", title: "桌面快捷键工程", role: "owner", chats };
      if (action === "conversation") return { project:payload.project, id: payload.chat || "c-2", title: "会话", model: "gpt-5.4", messages: [], goals: [] };
      if (action === "models") return { version: "v1", recommended: "gpt-5.4", items: [{ id: "gpt-5.4", label: "GPT-5.4" }] };
      if (action === "new-chat") {
        const created = { project:payload.project, id: "c-4", title: "新任务 4" };
        chats.unshift(created);
        return created;
      }
      return {};
    };

    const box = doc.createElement("div");
    const root = rtMod.createRoot(box);
    root.render(React.createElement(openMod.OpenWorkbenchApp, { customRequest: req }));
    await flush(10);

    assert.ok(themeSyncCalls.includes("dark"), "initial dark theme must sync with window.sciautoDesktop.setThemeSource");

    const themeBtn = box.findAll((el) => el.getAttribute("aria-label") === "切换明暗外观")[0];
    assert.ok(themeBtn, "theme toggle button must exist");
    themeBtn.dispatchEvent({ type: "click" });
    await flush(6);
    assert.ok(themeSyncCalls.includes("light"), "toggling theme to light must notify window.sciautoDesktop.setThemeSource('light')");

    fakeWin.dispatchEvent({ type: "sciauto-desktop-shortcut", detail: { action: "preferences" } });
    await flush(5);
    assert.equal(
      box.findAll((el) => el.getAttribute("data-workspace-surface"))[0]?.getAttribute("data-workspace-surface"),
      "/settings",
      "desktop shortcut 'preferences' (Ctrl+,) must navigate to /settings",
    );

    fakeWin.dispatchEvent({ type: "sciauto-desktop-shortcut", detail: { action: "select-tab-index", index: 0 } });
    await flush(6);
    assert.equal(loc.pathname, "/project/proj-1/chat/c-1");

    fakeWin.dispatchEvent({ type: "sciauto-desktop-shortcut", detail: { action: "cycle-tab", delta: 1 } });
    await flush(6);
    assert.equal(loc.pathname, "/project/proj-1/chat/c-2");

    fakeWin.dispatchEvent({ type: "sciauto-desktop-shortcut", detail: { action: "close-tab" } });
    await flush(6);
    assert.equal(loc.pathname, "/project/proj-1/chat/c-3");
    assert.equal(box.findAll((el) => el.getAttribute("data-tab")).length, 2, "closing tab via Ctrl+W must leave remaining 2 tabs open");

    fakeWin.dispatchEvent({ type: "sciauto-desktop-shortcut", detail: { action: "new-task" } });
    await flush(8);
    assert.ok(calls.some((c) => c.action === "new-chat"), "desktop shortcut 'new-task' (Ctrl+N) must invoke new-chat");

    root.unmount();
  } finally {
    if (prevWin) Object.defineProperty(globalThis, "window", prevWin); else delete globalThis.window;
    if (prevDoc) Object.defineProperty(globalThis, "document", prevDoc); else delete globalThis.document;
    if (prevHist) Object.defineProperty(globalThis, "history", prevHist); else delete globalThis.history;
    if (prevStorage) Object.defineProperty(globalThis, "sessionStorage", prevStorage); else delete globalThis.sessionStorage;
    if (prevPop) Object.defineProperty(globalThis, "PopStateEvent", prevPop); else delete globalThis.PopStateEvent;
  }
});

test("V8.S4.02: Track A (ui/app.js + ui/navigation.js) also wires sciautoDesktop theme sync and desktop app shortcut handlers", () => {
  const appSrc = fs.readFileSync(path.join(HERE, "ui", "app.js"), "utf8");
  const navSrc = fs.readFileSync(path.join(HERE, "ui", "navigation.js"), "utf8");
  assert.match(appSrc, /sciautoDesktop\?\.setThemeSource/, "Track A ui/app.js must sync theme with window.sciautoDesktop.setThemeSource");
  assert.match(appSrc, /sciauto-desktop-shortcut/, "Track A ui/app.js must handle sciauto-desktop-shortcut events");
  assert.match(navSrc, /sciauto-desktop-tab-action/, "Track A ui/navigation.js SessionTabs must handle desktop tab close/switch actions");
});
