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
    get dataset() {
      const out = {};
      for (const [k, v] of this.attributes.entries()) {
        if (k.startsWith("data-")) {
          const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
          out[camel] = v;
        }
      }
      return out;
    }
    get firstChild() { return this.childNodes[0] || null; }
    get previousElementSibling() {
      if (!this.parentNode) return null;
      const siblings = this.parentNode.childNodes.filter((n) => n.nodeType === 1);
      const i = siblings.indexOf(this);
      return i > 0 ? siblings[i - 1] : null;
    }
    get nextElementSibling() {
      if (!this.parentNode) return null;
      const siblings = this.parentNode.childNodes.filter((n) => n.nodeType === 1);
      const i = siblings.indexOf(this);
      return i >= 0 && i + 1 < siblings.length ? siblings[i + 1] : null;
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
    getBoundingClientRect() { return { left: 0, width: 100, top: 0, height: 30 }; }
    closest(sel) {
      const m = /^\[([a-z0-9-]+)\]$/i.exec(sel);
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (m && cur.attributes.has(m[1])) return cur;
        cur = cur.parentNode;
      }
      return null;
    }
    querySelector(sel) {
      const tabBtn = /^\[data-tab="([^"]+)"\]\s+button$/i.exec(sel);
      if (tabBtn) {
        const holder = this.findAll((el) => el.getAttribute("data-tab") === tabBtn[1])[0];
        return holder ? holder.findAll((el) => el.tagName === "BUTTON")[0] || null : null;
      }
      return null;
    }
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

test("V8.S1.01: Router and LeftNavigationRail restore all 8 independent first-class workspaces without hijacking", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let routerMod, wbMod;
  try {
    routerMod = await import("./open_shell/router/spa-router.js?v8s1=1");
    wbMod = await import("./open_shell/open-workbench.js?v8s1=1");
  } finally {
    hooks.deregister();
  }

  const wsPaths = routerMod.PRIMARY_WORKSPACES.map(([p]) => p);
  assert.deepEqual(
    wsPaths,
    ["/", "/images", "/hosts", "/agents", "/skills", "/lab", "/manuscript", "/settings"],
    "PRIMARY_WORKSPACES must expose all 8 first-class workspaces",
  );

  for (const route of ["/images", "/hosts", "/agents", "/skills", "/lab", "/manuscript", "/settings", "/"]) {
    const parsed = routerMod.parseRoute(route);
    assert.equal(parsed.surface, route, `parseRoute(${route}) must preserve independent surface ${route} instead of hijacking`);
  }

  const html = wbMod.renderOpenWorkbenchSnapshot({
    projects: [{ id: "p1", title: "冷冻电镜三维重构" }],
    activeProject: { id: "p1", title: "冷冻电镜三维重构", role: "owner", chats: [{ id: "c1", title: "CTF 估计" }] },
    session: { id: "c1", title: "CTF 估计", messages: [], goals: [] },
  });
  for (const wsPath of wsPaths) {
    assert.match(html, new RegExp(`data-workspace-nav="${wsPath.replace("/", "\\/")}"`), `Sidebar must render independent nav item for ${wsPath}`);
  }
});

test("V8.S1.02: SessionTabs supports >6 open tabs without truncation, individual × close, drag-and-drop reorder, and scrim-free side-by-side split workbench", async () => {
  const storage = new Map();
  const prevStorage = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: {
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
      removeItem: (k) => storage.delete(k),
    },
  });

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });
  let rtMod, wbMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    wbMod = await import("./open_shell/open-workbench.js?v8s1=tabs");
  } finally {
    hooks.deregister();
  }

  try {
    const eightChats = Array.from({ length: 8 }, (_, idx) => ({
      id: `c${idx + 1}`,
      title: `研究会话 ${idx + 1}`,
      pinned: idx === 0,
    }));
    storage.set("sciauto.tabs.p1", JSON.stringify(eightChats.map((c) => c.id)));

    const React = rtMod.n();
    const h = React.createElement;
    const doc = createFakeDom();
    const box = doc.createElement("div");
    const root = rtMod.createRoot(box);
    const rpcCalls = [];

    root.render(
      h(wbMod.OpenWorkbenchApp, {
        initialSnapshot: {
          projects: [
            { id: "p1", title: "工程甲" },
            { id: "p2", title: "工程乙" },
          ],
          activeProject: { id: "p1", title: "工程甲", role: "owner", chats: eightChats },
          session: {
            id: "c1",
            title: "研究会话 1",
            messages: [
              { role: "user", content: "生成文稿", turn: "u1" },
              {
                role: "assistant",
                turn: "a1",
                content: "已完成初稿。",
                tools: [{ id: "t1", name: "write_manuscript", path: "main.tex", deliverableTitle: "初稿" }],
              },
            ],
            goals: [],
          },
        },
        customRequest: async (op, payload) => {
          rpcCalls.push([op, payload]);
          if (op === "move-sidebar") return { moved: payload.item };
          if (op === "archives") {
            return {
              projects: [{ id: "p_arch", title: "已归档旧课题" }],
              tasks: [{ id: "c_arch", project: "p1", title: "已归档旧会话" }],
            };
          }
          return { ok: true };
        },
      }),
    );

    // 1) All 8 open tabs must render (no 6-tab truncation!) with individual × close buttons and draggable=true
    const tabDivs = box.findAll((el) => el.getAttribute("data-tab") !== null);
    assert.equal(tabDivs.length, 8, "SessionTabs must render all 8 open tabs from sciauto.tabs without 6-item slice cap");
    assert.equal(tabDivs[0].getAttribute("draggable"), "true", "Each session tab must be draggable");

    // 2) Close tab c2 via its × close button -> remaining open tabs become 7
    const closeC2 = box.findAll((el) => el.getAttribute("data-close-tab") === "c2")[0];
    assert.ok(closeC2, "Each tab must render an independent × close button [data-close-tab]");
    closeC2.dispatchEvent({ type: "click", stopPropagation() {} });
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(box.findAll((el) => el.getAttribute("data-tab") !== null).length, 7, "Closing c2 must remove it from open SessionTabs");

    // 3) Drag-and-drop reorder c3 before c1
    const tabC3 = box.findAll((el) => el.getAttribute("data-tab") === "c3")[0];
    const tabC1 = box.findAll((el) => el.getAttribute("data-tab") === "c1")[0];
    const transfer = new Map();
    const dataTransfer = { setData:(type, value) => transfer.set(type, value), getData:type => transfer.get(type) || "" };
    tabC3.dispatchEvent({ type: "dragstart", dataTransfer });
    tabC1.dispatchEvent({ type: "drop", dataTransfer, clientX: 10, currentTarget: tabC1, preventDefault() {} });
    await new Promise((r) => setTimeout(r, 0));
    const reorderedIds = JSON.parse(storage.get("sciauto.tabs.p1") || "[]");
    assert.equal(reorderedIds[0], "c3", "Dropping c3 on left half of c1 must move c3 before c1");

    // 4) Expand right LaTeX split studio -> ZERO data-right-scrim blocking overlay!
    const openLatexBtn = box.findAll((el) => el.getAttribute("data-open-deliverable") === "latex")[0];
    assert.ok(openLatexBtn);
    openLatexBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 0));
    const shellEl = box.findAll((el) => el.getAttribute("data-open-workbench") === "true")[0];
    assert.equal(shellEl.getAttribute("data-right-collapsed"), "false");
    assert.equal(
      box.findAll((el) => el.getAttribute("data-right-scrim") !== null).length,
      0,
      "Desktop split workbench must NEVER render a full-screen blocking scrim over the left chat",
    );

    // 5) Sidebar drag-and-drop task reorder calls move-sidebar RPC, and Archives lists & restores both projects and tasks
    const sidebarTasks = box.findAll((el) => el.getAttribute("data-sidebar-group") === "chats-p1");
    assert.ok(sidebarTasks.length >= 2, "Sidebar tasks must expose data-sidebar-group='chats-p1' for drag-and-drop");
    sidebarTasks.find(el=>el.getAttribute("data-sidebar-item")==="c3").dispatchEvent({type:"dragstart",dataTransfer});
    sidebarTasks[0].dispatchEvent({
      type: "drop",
      preventDefault() {},
      dataTransfer,
    });
    await new Promise((r) => setTimeout(r, 10));
    assert.ok(
      rpcCalls.some(([op, p]) => op === "move-sidebar" && p.kind === "tasks" && p.item === "c3"
        && p.project === "p1" && p.beforeProject === "p1"),
      "Dropping sidebar task must invoke move-sidebar RPC",
    );

    const archBtn = box.findAll((el) => el.getAttribute("aria-label") === "已归档会话箱")[0];
    archBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 20));
    assert.match(box.textContent, /已归档旧课题/, "Archives drawer must display archived projects");
    assert.match(box.textContent, /已归档旧会话/, "Archives drawer must display archived tasks");

    root.unmount();
  } finally {
    if (prevStorage) Object.defineProperty(globalThis, "sessionStorage", prevStorage);
    else delete globalThis.sessionStorage;
  }
});

test("V8.S1.03: Track A (product_files) sciauto-theme.css bundles Geist + Noto Sans SC + JetBrains Mono and conversation.js renders explicit Effort & Multi-Agent bottom-bar pills", () => {
  const themeCss = fs.readFileSync(path.join(HERE, "ui/sciauto-theme.css"), "utf8");
  assert.match(themeCss, /@font-face\s*\{\s*font-family:\s*"Geist"/, "sciauto-theme.css must declare bundled Geist @font-face");
  assert.match(themeCss, /@font-face\s*\{\s*font-family:\s*"JetBrains Mono"/, "sciauto-theme.css must declare bundled JetBrains Mono @font-face");
  assert.match(themeCss, /"Noto Sans SC"/, "sciauto-theme.css must prioritize Noto Sans SC for CJK");

  const convJs = fs.readFileSync(path.join(HERE, "ui/conversation.js"), "utf8");
  const menuJs = fs.readFileSync(path.join(HERE, "ui/session-menu.in.js"), "utf8");
  assert.match(convJs, /StudioModelPicker/, "Track A ChatComposer must render primary StudioModelPicker");
  assert.match(convJs, /SessionMenu/, "Track A ChatComposer must mount consolidated SessionMenu");
  assert.doesNotMatch(convJs, /data-composer-effort-trigger/, "Outer duplicate Effort pill must be merged into SessionMenu");
  assert.doesNotMatch(convJs, /data-composer-agent-trigger/, "Outer duplicate Multi-Agent pill must be merged into SessionMenu");
  assert.match(menuJs, /推理强度/, "Consolidated SessionMenu must provide Reasoning Effort selector");
  assert.match(menuJs, /模式/, "Consolidated SessionMenu must provide Multi-Agent Collaboration selector");
});
