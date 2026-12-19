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
    body: null,
    documentElement: { lang: "zh-CN", dataset: {}, classList: { toggle() {} } },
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
      this.checked = false;
      this.disabled = false;
      this.hidden = false;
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
    contains(target) {
      if (!target) return false;
      if (target === this) return true;
      return this.childNodes.some((c) => c === target || (typeof c.contains === "function" && c.contains(target)));
    }
    setAttribute(k, v) {
      if (String(k) === "type") this.type = String(v);
      this.attributes.set(String(k), String(v));
    }
    getAttribute(k) {
      return this.attributes.has(String(k)) ? this.attributes.get(String(k)) : null;
    }
    hasAttribute(k) {
      return this.attributes.has(String(k));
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
    getBoundingClientRect() {
      return { left: 28, top: 760, right: 220, bottom: 792, width: 192, height: 32 };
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
  doc.body = new El("body", doc);
  return { doc };
}

const tick = () => new Promise((r) => setTimeout(r, 0));

const SAMPLE_RELEASE_PAYLOAD = {
  ok: true,
  productVersion: "1.0.0",
  channel: "desktop-stable",
  controlledWhitelistCount: 14,
  runtime: {
    engineMode: "local-docker",
    containerMode: true,
    hostPairBridged: true,
    applicationCommit: "2c84924c15ceffdeab89ffb02b8931c275f59acb",
    wheelSha256: "9b1a22cc33dd44ee55ff6600778899aabbccddeeff00112233445566778899aa",
    offlineZeroTelemetry: true,
    volumesProtected: true,
    zeroExternalProxyDependency: true,
  },
  verificationCommands: {
    desktopSelfCheck: "SCIAuto.exe --check",
    powershellVerify: "Get-FileHash .\\SCIAuto-1.0.0-windows-x64.exe -Algorithm SHA256",
    posixVerify: "sha256sum -c SHA256SUMS",
  },
  releases: [
    {
      version: "1.0.0",
      date: "2026-12-09",
      channel: "stable",
      zh: {
        title: "SCIAuto v1.0.0 — 自包含多协议模型预算网关、跨端生态扩展中心与原生科研桌面工作台",
        tagline: "手稿、盲法数据与 API 密钥 100% 留在你的电脑里。",
        highlights: [
          "内置原生四协议模型直连网关与 0600 SQLite 日/月美元预算账本。",
          "原生跨端技能、复合插件与 MCP 扩展中心。",
        ],
        breakthroughs: [
          {
            title: "自包含四协议模型网关与日/月流量预算熔断账本",
            pain: "科研长实验容易导致 API 账单失控。",
            mechanism: "内置四协议直连路由与 0600 SQLite 预算账本。",
            result: "纯净新机器开箱即用。",
            route: "settings",
            routeTab: "providers",
            routeLabel: "配置模型网关与预算",
          },
          {
            title: "跨端生态只读迁移与在线创建导出",
            pain: "跨工具重复配置耗时且易泄露密钥。",
            mechanism: "只读扫描四端目录并将敏感凭据自动剥离进 0600 凭据库。",
            result: "一键勾选迁移并安全导出零密钥插件包。",
            route: "skills",
            routeTab: "ecosystem",
            routeLabel: "打开跨端扩展中心",
          },
        ],
        benchmarks: [
          {
            scenario: "纯净新机器模型网关与扩展中心启动前置条件",
            before: "需部署外部代理或手写 JSON",
            after: "100% 内置四协议网关与预算账本",
            change: "0 外部工具依赖",
          },
        ],
        securityAndDataSafety: ["既有科研工程与 35 个 Docker 命名数据卷 100% 无损升级。"],
        limitations: ["应用内版本中心完全离线运行，零后台联网轮询。"],
      },
      en: {
        title: "SCIAuto v1.0.0 — Self-Contained Multi-Protocol Budget Gateway & Cross-IDE Ecosystem Hub",
        tagline: "Manuscripts, blinded data, and API keys stay 100% on your machine.",
        highlights: [
          "Built-in 4-protocol model gateway with 0600 SQLite daily/monthly USD budget ledger.",
          "Native Cross-IDE Skills, Composite Plugins & MCP Hub.",
        ],
        breakthroughs: [
          {
            title: "Self-Contained 4-Protocol Model Gateway & Budget Ledger",
            pain: "Long autonomous sweeps can unexpectedly burn API budgets.",
            mechanism: "Direct 4-protocol routing with 0600 SQLite spend caps.",
            result: "Zero external proxy dependencies on a clean OS.",
            route: "settings",
            routeTab: "providers",
            routeLabel: "Open Model Gateway & Quotas",
          },
        ],
        benchmarks: [
          {
            scenario: "Clean-machine model routing prerequisites",
            before: "External proxy or manual JSON",
            after: "100% built-in 4-protocol gateway",
            change: "0 external tool dependencies",
          },
        ],
        securityAndDataSafety: ["100% Lossless Project & Docker Volume Upgrades."],
        limitations: ["Offline Zero-Telemetry Update Center."],
      },
    },
    {
      version: "0.9.5",
      date: "2026-12-08",
      channel: "milestone",
      zh: {
        title: "SCIAuto v0.9.5 — 十域全套加固与 Studio 原语统一",
        tagline: "输入框一级单点选模与全站 Studio 原语统一。",
        highlights: ["全量迁移至 StudioSelect 与 StudioTooltip。"],
        breakthroughs: [],
        benchmarks: [],
        securityAndDataSafety: ["API Key 严格掩码脱敏。"],
        limitations: ["剪贴板写入需在用户点击上下文中触发。"],
      },
      en: {
        title: "SCIAuto v0.9.5 — Ten-Domain Hardening & Studio UI Primitives",
        tagline: "1-click composer model switching and Studio UI primitives.",
        highlights: ["100% StudioSelect and StudioTooltip primitives."],
        breakthroughs: [],
        benchmarks: [],
        securityAndDataSafety: ["Strict API key masking."],
        limitations: ["Clipboard write requires user click gesture."],
      },
    },
  ],
};

test("V14 Stage 3.1: ReleaseCenterPanel renders offline zero-telemetry release ledger, bilingual zh/en switch, StudioSelect filter, benchmarks, workspace jumps, and copy commands", async () => {
  const releaseSrcPath = path.join(HERE, "ui/release-center.js");
  assert.ok(fs.existsSync(releaseSrcPath), "frontend/ui/release-center.js must exist");
  const rawSrc = fs.readFileSync(releaseSrcPath, "utf8");
  assert.doesNotMatch(rawSrc, /cc\s+switch/i, "release-center.js must have 0 'CC Switch' strings");
  assert.doesNotMatch(rawSrc, /<select\b/, "release-center.js must have 0 native select tags");
  assert.doesNotMatch(
    rawSrc,
    /(?:h|createElement)\s*\(\s*["'`][a-z0-9-]+["'`]\s*,\s*\{[^}]*\btitle\s*:/i,
    "release-center.js must use data-sciauto-tip instead of raw DOM title attributes",
  );
  assert.doesNotMatch(rawSrc, /https?:\/\/api\.github\.com/i, "release-center.js must make 0 external GitHub API polling requests");

  const openMap = {
    "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
    "./sciauto-button-primitive.js": path.join(OPEN_SHELL, "button-primitive.js"),
    "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
    "./studio-primitives.js": path.join(HERE, "ui/studio-primitives.js"),
    "./sciauto-studio-primitives.js": path.join(HERE, "ui/studio-primitives.js"),
  };
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, relMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    relMod = await import("./ui/release-center.js?v14=1");
  } finally {
    hooks.deregister();
  }

  const { doc } = createFakeDom();
  const prevDoc = globalThis.document;
  const prevNav = globalThis.navigator;
  const prevFetch = globalThis.fetch;
  const copiedTexts = [];
  let externalFetchCalls = 0;
  globalThis.document = doc;
  Object.defineProperty(globalThis, "navigator", {
    value: {
      clipboard: {
        writeText: async (txt) => {
          copiedTexts.push(txt);
        },
      },
    },
    configurable: true,
  });
  globalThis.fetch = async (url) => {
    externalFetchCalls += 1;
    throw new Error(`Unexpected global fetch to ${url}`);
  };

  try {
    const React = rtMod.n();
    const h = React.createElement;
    const fallback = doc.createElement("div");
    doc.body.appendChild(fallback);
    rtMod.createRoot(fallback).render(h(relMod.ReleaseCenterPanel, {}));
    await tick();
    assert.match(fallback.textContent, /v1\.0\.0-r20/);
    assert.match(fallback.textContent, /R19.*Docker.*手动/);
    assert.match(fallback.textContent, /数据卷/);
    assert.match(fallback.textContent, /回退/);
    assert.match(fallback.textContent, /依赖清单/);
    assert.match(fallback.textContent, /草稿/);
    for (const feature of ["Codex", "ChatGPT Official", "Crossref", "arXiv", "MCP", "Wiby", "Wikipedia"]) {
      assert.ok(fallback.textContent.includes(feature));
    }
    assert.match(fallback.textContent, /正常退出/);
    assert.match(fallback.textContent, /Linux amd64/);
    assert.match(fallback.textContent, /2026-12-20/);
    assert.match(fallback.textContent, /SCIAutoMemory/);
    assert.match(fallback.textContent, /--download-memory/);
    assert.match(fallback.textContent, /SHA-256/);
    assert.match(fallback.textContent, /Docker/);
    assert.match(fallback.textContent, /默认关闭/);
    assert.match(fallback.textContent, /未提供/);
    assert.doesNotMatch(fallback.textContent, /本地工作区源码|隔离试用/);
    assert.doesNotMatch(fallback.textContent, /无需开启聚合/);
    const language = fallback.findAll(n => n.getAttribute?.("data-release-lang-btn") === "en")[0];
    language.dispatchEvent({ type: "click" });
    await tick();
    assert.match(fallback.textContent, /R19 Docker users.*manual upgrade/);
    assert.match(fallback.textContent, /volume/);
    assert.match(fallback.textContent, /roll back/);
    assert.match(fallback.textContent, /v1\.0\.0-r20/);

    const rpcCalls = [];
    const jumpCalls = [];
    const mockRequest = async (action, payload) => {
      rpcCalls.push([action, payload]);
      if (action === "release-info") return SAMPLE_RELEASE_PAYLOAD;
      return { ok: true };
    };

    const box = doc.createElement("div");
    doc.body.appendChild(box);
    const root = rtMod.createRoot(box);
    root.render(
      h(relMod.ReleaseCenterPanel, {
        project: { id: "proj-v14", title: "Quantum-Materials-Studio" },
        request: mockRequest,
        onNavigateWorkspace: (route, tab) => jumpCalls.push([route, tab]),
      }),
    );
    await tick();
    await tick();

    assert.equal(externalFetchCalls, 0, "ReleaseCenterPanel must trigger 0 external fetch requests");
    assert.equal(rpcCalls[0]?.[0], "release-info", "Must query local /local/release-info RPC");
    assert.equal(box.findAll((n) => n.tagName === "SELECT").length, 0, "Must render 0 native SELECT elements");
    assert.equal(box.findAll((n) => n.hasAttribute?.("title")).length, 0, "Must render 0 raw title attributes");

    // Runtime integrity badges & Chinese content
    const links = box.findAll(n => n.tagName === "A").map(n => n.getAttribute("href"));
    for (const suffix of [".exe", "-offline.exe", "-quick.zip", "-offline-quick.zip"]) {
      assert.ok(links.includes("https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SCIAuto-1.0.0-windows-x64" + suffix));
    }
    assert.ok(links.includes("https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SHA256SUMS"));
    assert.ok(!links.some(href=>href.includes("/download/v1.0.0-r19/")));
    assert.ok(links.includes("https://github.com/Frrrrred/SCIAuto/releases/tag/sciautomemory-v1.1.0-r1"));
    assert.ok(!links.some(href => /\/releases\/(?:download|tag)\/v1\.0\.0-r(?:[3-9]|1[0-3])\b/.test(href)));
    assert.match(box.textContent, /desktop\.env/);
    assert.match(box.textContent, /1\.0\.0/);
    assert.match(box.textContent, /2c84924c15ce/);
    for (const name of ["applicationCommit", "wheelSha256"]) {
      const field = box.findAll((n) => n.getAttribute?.("data-release-fingerprint") === name);
      assert.equal(field[0]?.textContent, SAMPLE_RELEASE_PAYLOAD.runtime[name]);
    }
    assert.doesNotMatch(box.textContent, /隔离试用|安装记录/);
    assert.match(box.textContent, /离线零遥测/);
    assert.match(box.textContent, /无损/);
    assert.match(box.textContent, /0 外部工具依赖/);

    // 1-click feature jump button
    const jumpBtns = box.findAll((n) => n.getAttribute?.("data-release-jump-route") === "skills");
    assert.equal(jumpBtns.length, 1, "Must render jump button for Cross-IDE Ecosystem Hub");
    jumpBtns[0].dispatchEvent({ type: "click" });
    assert.deepEqual(jumpCalls[0], ["skills", "ecosystem"]);

    // 1-click copy verification command
    const copyBtn = box.findAll((n) => n.getAttribute?.("data-release-copy-cmd") === "desktopSelfCheck")[0];
    assert.ok(copyBtn, "Must render copy button for SCIAuto.exe --check");
    copyBtn.dispatchEvent({ type: "click" });
    await tick();
    assert.equal(copiedTexts[0], "SCIAuto.exe --check");

    // Bilingual switch to English
    const enBtn = box.findAll((n) => n.getAttribute?.("data-release-lang-btn") === "en")[0];
    assert.ok(enBtn, "Must render English language toggle button");
    enBtn.dispatchEvent({ type: "click" });
    await tick();
    assert.match(box.textContent, /Lightweight portable ZIP/);
    assert.equal(externalFetchCalls, 0);
    assert.match(box.textContent, /Self-Contained Multi-Protocol Budget Gateway/);
    assert.match(box.textContent, /0 external tool dependencies/);
    const previous = doc.createElement("div");
    doc.body.appendChild(previous);
    const oldRuntime = { buildSource: "setup-profile", wheelSha256: SAMPLE_RELEASE_PAYLOAD.runtime.wheelSha256 };
    rtMod.createRoot(previous).render(h(relMod.ReleaseCenterPanel, {
      request: async () => ({ ...SAMPLE_RELEASE_PAYLOAD, runtime: oldRuntime }),
    }));
    await tick();
    await tick();
    assert.match(previous.textContent, /安装记录/);
    assert.match(previous.textContent, /未提供/);
    assert.ok(previous.textContent.includes(oldRuntime.wheelSha256));
    assert.doesNotMatch(previous.textContent, /隔离试用/);
  } finally {
    globalThis.document = prevDoc;
    Object.defineProperty(globalThis, "navigator", { value: prevNav, configurable: true });
    globalThis.fetch = prevFetch;
  }
});

test("V14 Stage 3.2: trial rail stays minimal and both settings tracks keep release identity and routes", async () => {
  const openMap = {
    "./sciauto-jsx-runtime.js": path.join(OPEN_SHELL, "jsx-runtime.js"),
    "./sciauto-button-primitive.js": path.join(OPEN_SHELL, "button-primitive.js"),
    "./sciauto-icons.js": path.join(HERE, "ui/icons.js"),
    "./studio-primitives.js": path.join(HERE, "ui/studio-primitives.js"),
    "./sciauto-studio-primitives.js": path.join(HERE, "ui/studio-primitives.js"),
  };
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, relMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    relMod = await import("./ui/release-center.js?v14=2");
  } finally {
    hooks.deregister();
  }

  const { doc } = createFakeDom();
  const prevDoc = globalThis.document;
  globalThis.document = doc;
  try {
    const React = rtMod.n();
    const h = React.createElement;
    const jumps = [];
    const box = doc.createElement("div");
    doc.body.appendChild(box);
    const root = rtMod.createRoot(box);
    const request = async () => ({
      ...SAMPLE_RELEASE_PAYLOAD,
      runtime: { ...SAMPLE_RELEASE_PAYLOAD.runtime, isolatedTrial: true, buildSource: "trial" },
    });
    root.render(h(relMod.SidebarUpdateButton, { request, preload: true }));
    await tick();

    const pill = box.findAll((n) => n.getAttribute?.("data-release-badge-trigger") === "true")[0];
    assert.ok(pill, "Sidebar update button must mount");
    assert.equal(pill.textContent, "更新");

    pill.dispatchEvent({ type: "click" });
    await tick();
    await tick();

    assert.equal(doc.body.findAll((n) => n.getAttribute?.("role") === "dialog").length, 0);
    assert.equal(box.textContent, "更新");
    root.render(h(relMod.ReleaseCenterPanel, {request, onNavigateWorkspace: (r, t) => jumps.push([r, t])}));
    await tick();
    const trial = () => box.findAll((n) => n.getAttribute?.("data-release-trial") === "true")[0];
    assert.equal(trial()?.textContent, "隔离试用");
    assert.ok(box.textContent.includes(SAMPLE_RELEASE_PAYLOAD.runtime.applicationCommit));
    assert.ok(box.textContent.includes(SAMPLE_RELEASE_PAYLOAD.runtime.wheelSha256));
    box.findAll((n) => n.getAttribute?.("data-release-lang-btn") === "en")[0].dispatchEvent({ type: "click" });
    await tick();
    assert.equal(trial()?.textContent, "Isolated trial");

    const modelJump = box.findAll((n) => n.getAttribute?.("data-release-jump-route") === "settings")[0];
    assert.ok(modelJump, "Settings must render jump button to Model Gateway");
    modelJump.dispatchEvent({ type: "click" });
    await tick();
    assert.deepEqual(jumps[0], ["settings", "providers"]);
    assert.equal(doc.body.findAll((n) => n.getAttribute?.("data-release-modal") === "true").length, 0);
    root.unmount();
  } finally {
    globalThis.document = prevDoc;
  }

  // Verify dual-track source wiring
  const localAssetsPy = fs.readFileSync(path.join(HERE, "legacy_assets.py"), "utf8");
  assert.match(localAssetsPy, /sciauto-release-center\.js/, "local_assets.py must bundle sciauto-release-center.js");
  const settingsWs = fs.readFileSync(path.join(OPEN_SHELL, "workspaces/settings-workspace.js"), "utf8");
  assert.match(settingsWs, /ReleaseCenterPanel/, "Track B settings-workspace.js must mount ReleaseCenterPanel");
  assert.match(settingsWs, /关于与更新/, "Track B settings-workspace.js must expose '关于与更新' tab");
  const shellChrome = fs.readFileSync(path.join(OPEN_SHELL, "components/shell-chrome.js"), "utf8");
  assert.match(shellChrome, /h\(SidebarUpdateButton,/, "Track B shell-chrome.js must mount SidebarUpdateButton");
  const hostsIn = fs.readFileSync(path.join(HERE, "ui/hosts.in.js"), "utf8");
  assert.match(hostsIn, /ReleaseCenterPanel/, "Track A hosts.in.js must mount ReleaseCenterPanel");
  const shellIn = fs.readFileSync(path.join(HERE, "ui/shell.in.js"), "utf8");
  assert.match(shellIn, /h\(SidebarUpdateButton,/, "Track A shell.in.js must mount SidebarUpdateButton");
});
