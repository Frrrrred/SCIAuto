import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OPEN_SHELL = path.join(HERE, "open_shell");

function createDom() {
  const doc = {
    activeElement: null,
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
    }
    appendChild(c) {
      if (c.parentNode) c.parentNode.removeChild(c);
      c.parentNode = this;
      this.childNodes.push(c);
      return c;
    }
    insertBefore(n, ref) {
      if (!ref) return this.appendChild(n);
      if (n.parentNode) n.parentNode.removeChild(n);
      const i = this.childNodes.indexOf(ref);
      n.parentNode = this;
      this.childNodes.splice(i >= 0 ? i : this.childNodes.length, 0, n);
      return n;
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
      return { left: 32, top: 816, right: 208, bottom: 844, width: 176, height: 28 };
    }
    get textContent() {
      return this.childNodes.map((c) => c.textContent).join("");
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
  return { doc };
}

const tick = () => new Promise((r) => setTimeout(r, 0));

test("V12 Stage 2.1: StudioModelPicker renders CC Switch traffic/package summary bar, 80% warn & 95% danger quota meters, reset countdowns, channel stack grouping, and 0 raw title attributes", async () => {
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

  let rtMod, pickerMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    pickerMod = await import("./ui/model-picker.js");
  } finally {
    hooks.deregister();
  }

  // Keep Chat Completions and Responses explicit and independently selectable.
  assert.deepEqual(
    pickerMod.PROVIDER_PROTOCOLS.map(([k]) => k),
    ["openai_compatible", "openai_responses", "anthropic_compatible", "gemini", "ollama"],
  );

  // Threshold & countdown helpers
  const group = pickerMod.classifyModelGroup;
  assert.equal(group({id:"ccs-via-responses--ccs-remote-a/team/x", description:"Codex · 65536 tokens"}).channelName,"remote-a");
  assert.equal(group({id:"ccs-via-chat--ccs-lab-b/another", description:"Codex · 本机聚合网关 · Route"}).channelName,"lab-b");
  assert.equal(group({id:"ccs-claude-newco--org/local:8b"}).channelName,"newco");
  assert.equal(group({id:"ccs-via-agy-gemini--models/ccs-lab--alpha"}).channelName,"lab");
  assert.equal(group({id:"hub-research--x", description:"Codex · 本地服务"}).key,"hub-research");
  assert.doesNotMatch(group({id:"hub-research--x", description:"本地服务"}).label,/Ollama/);
  assert.equal(group({id:"ccs-via-official--demo"}).channelName,"ChatGPT Official");
  assert.equal(pickerMod.quotaToneClass(12, "ok"), "is-ok");
  assert.equal(pickerMod.quotaToneClass(82, "ok"), "is-warn");
  assert.equal(pickerMod.quotaToneClass(96, "ok"), "is-danger");
  assert.equal(pickerMod.quotaToneClass(100, "exceeded"), "is-danger");
  const nowFixed = Date.parse("2026-12-08T12:00:00Z");
  assert.equal(pickerMod.formatResetCountdown("2026-12-08T15:38:00Z", nowFixed), "3h 38m");

  const { doc } = createDom();
  const prevDoc = globalThis.document;
  globalThis.document = doc;

  try {
    const React = rtMod.n();
    const h = React.createElement;
    const box = doc.createElement("div");
    const root = React.createRoot(box);

    const future3h = new Date(Date.now() + 3 * 3600 * 1000 + 25 * 60 * 1000).toISOString();
    const future4d = new Date(Date.now() + 4 * 86400 * 1000).toISOString();

    const mockCcSwitch = {
      configured: true,
      running: true,
      listenPort: 15721,
      stackEnabled: true,
      modelCount: 3,
      today: { requests: 1613, totalTokens: 12372070, cacheReadTokens: 377570481, costUsd: 16.8, limitUsd: 20.0, utilizationPct: 84.0 },
      month: { requests: 5000, totalTokens: 224396047, costUsd: 478.76, limitUsd: 600.0, utilizationPct: 79.8 },
      quotaTiers: [
        { name: "agy_gemini_five_hour", label: "Antigravity · Gemini (5h)", utilizationPct: 7.6, remainingPct: 92.4, resetsAt: future3h, state: "ok" },
        { name: "agy_gemini_weekly", label: "Antigravity · Gemini (周配额)", utilizationPct: 83.5, remainingPct: 16.5, resetsAt: future4d, state: "warn" },
        { name: "agy_third_party_weekly", label: "Antigravity · Claude/第三方 (周配额)", utilizationPct: 100.0, remainingPct: 0.0, resetsAt: future4d, state: "exceeded" },
      ],
      codexQuotaProtection: { enabled: true, fiveHourThreshold: 95, weeklyThreshold: 98 },
      providers: [
        { id: "p-a6", appType: "claude", name: "A6API", isCurrent: true, inActiveStack: true, costMultiplier: 1.0, todayRequests: 210, todayCostUsd: 12.1, monthCostUsd: 310.2, limitDailyUsd: 20.0, dailyUtilizationPct: 60.5 },
        { id: "p-cx", appType: "claude", name: "SCIAuto · Codex", isCurrent: false, inFailoverQueue: true, costMultiplier: 1.0, todayRequests: 80, todayCostUsd: 4.7, monthCostUsd: 168.56 },
      ],
      byModel: [
        { model: "claude-opus-5-5", providerId: "p-a6", providerName: "A6API", todayTokens: 4200000, todayCostUsd: 12.1, monthTokens: 98000000, monthCostUsd: 310.2 },
      ],
    };

    const items = [
      { id: "ccs-claude-a6api--claude-opus-5-5[1m]", label: "claude-opus-5-5（A6API）", description: "A6API · claude-opus-5-5 · 1M", window: "1M", supportsEffort: true },
      { id: "ccs-claude-openai--gpt-6.2-sol", label: "gpt-6.2-sol（SCIAuto · Codex）", description: "SCIAuto · Codex · gpt-6.2-sol · 272K", window: "272K", supportsEffort: true },
      { id: "hub-local-ollama--qwen2.5:14b", label: "qwen2.5:14b (14B)", description: "本机 Ollama", window: "32k", supportsEffort: false },
    ];

    let pickedModel = "";
    const mockReq = async (op, payload = {}) => {
      if (op === "model-providers") {
        return {
          ok: true,
          containerMode: true,
          hostPairActive: true,
          ccSwitch: mockCcSwitch,
          nativeHosts: [{ host: "cc-switch", running: true, listenPort: 15721 }],
          customProviders: [],
        };
      }
      if (op === "lab-resources" && payload.op === "r12-quota-ledger") {
        return {
          a6apiBlockedCount: 2,
          balancedRecommendedModel: "ccs-claude-a6api--claude-opus-5-5[1m]",
          stagePolicies: {
            final_review: { prefer: ["ccs-claude-a6api--claude-opus-5-5[1m]"], allowDowngrade: false },
          },
        };
      }
      return { ok: true };
    };

    root.render(
      h(pickerMod.StudioModelPicker, {
        items,
        activeModelId: "ccs-claude-a6api--claude-opus-5-5[1m]",
        writable: true,
        projectId: "p1",
        request: mockReq,
        onChooseModel: (id) => {
          pickedModel = id;
        },
      }),
    );
    await tick();

    const trigger = box.findAll((el) => el.getAttribute("data-composer-model-trigger") === "true")[0];
    assert.equal(trigger.getAttribute("title"), null, "Trigger must not use raw HTML title");
    assert.ok(trigger.getAttribute("data-sciauto-tip"), "Trigger must use data-sciauto-tip");

    trigger.dispatchEvent({ type: "click" });
    await tick();
    await tick();

    const summaryBar = box.findAll((el) => el.getAttribute("data-ccswitch-summary-bar") === "true")[0];
    assert.ok(summaryBar, "Popover must embed top gateway summary bar");
    assert.match(summaryBar.textContent, /宿主桥 · 本机聚合网关 :15721/, "Container HostPair state must display neutral bridge badge");
    assert.match(summaryBar.textContent, /\$16\.80 \/ \$20\.00/, "Summary bar must display today USD vs package limit");

    const warnTier = box.findAll((el) => el.getAttribute("data-ccswitch-quota-mini") === "agy_gemini_weekly")[0];
    const dangerTier = box.findAll((el) => el.getAttribute("data-ccswitch-quota-mini") === "agy_third_party_weekly")[0];
    assert.equal(warnTier?.getAttribute("data-quota-tone"), "is-warn", "83.5% weekly quota must render amber warn tone");
    assert.equal(dangerTier?.getAttribute("data-quota-tone"), "is-danger", "100% weekly quota must render danger tone");

    // Verify channel stack grouping & multiplier / failover badges
    assert.ok(box.findAll((el) => el.getAttribute("data-model-group") === "ccs-a6api").length === 1);
    assert.ok(box.findAll((el) => el.getAttribute("data-model-group") === "ccs-sciauto-codex").length === 1);
    assert.match(box.textContent, /1\.0×/, "Model row must display CC Switch cost multiplier");
    assert.match(box.textContent, /容灾/, "Failover queue model must display failover badge");

    // Verify 1-click switch
    const codexRow = box.findAll((el) => el.getAttribute("data-model-choice") === "ccs-claude-openai--gpt-6.2-sol")[0];
    codexRow.dispatchEvent({ type: "click" });
    await tick();
    assert.equal(pickedModel, "ccs-claude-openai--gpt-6.2-sol");

    // Render unified CCSwitchAndModelSettingsPanel directly & verify all 4 unified blocks + 0 raw title
    root.render(
      h(pickerMod.CCSwitchAndModelSettingsPanel, {
        request: mockReq,
        projectId: "p1",
        writable: true,
      }),
    );
    await tick();
    await tick();

    assert.ok(box.findAll((el) => el.getAttribute("data-ccswitch-gateway-card") === "true").length === 1);
    assert.ok(box.findAll((el) => el.getAttribute("data-ccswitch-quota-matrix") === "true").length === 1);
    assert.ok(box.findAll((el) => el.getAttribute("data-ccswitch-model-ledger") === "true").length === 1);
    assert.ok(box.findAll((el) => el.getAttribute("data-ccswitch-fallback-section") === "true").length === 1);
    assert.match(box.textContent, /Codex 配额保护：5h 95% · 周 98%/);
    assert.match(box.textContent, /claude-opus-5-5/);

    const rawTitles = box.findAll((el) => el.hasAttribute("title"));
    assert.equal(rawTitles.length, 0, "CCSwitchAndModelSettingsPanel must emit 0 raw title attributes");
  } finally {
    globalThis.document = prevDoc;
  }
});

test("V12 Stage 2.2: Dual-track Settings mount unified CCSwitchAndModelSettingsPanel (ModelProviderManagerPanel) without duplicate usage tabs", () => {
  const generalSrc = fs.readFileSync(path.join(HERE, "ui/general.in.js"), "utf8");
  const settingsWsSrc = fs.readFileSync(path.join(HERE, "open_shell/workspaces/settings-workspace.js"), "utf8");
  const quotaObsSrc = fs.readFileSync(path.join(HERE, "ui/quota-observation.js"), "utf8");

  assert.match(generalSrc, /模型服务 · 套餐/, "Track A Settings exposes unified 模型服务 · 套餐 tab");
  assert.match(settingsWsSrc, /模型服务 · 套餐/, "Track B Settings exposes unified 模型服务 · 套餐 tab");
  assert.doesNotMatch(settingsWsSrc, /"主机与用量"/, "Track B Settings eliminates duplicate 主机与用量 label");
  assert.doesNotMatch(quotaObsSrc, /\btitle\s*:/, "QuotaObservation uses data-sciauto-tip instead of raw title");
});
