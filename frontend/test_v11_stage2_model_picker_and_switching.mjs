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
      lang: "zh-CN",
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
      this.checked = false;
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
    contains(target) {
      if (!target) return false;
      if (target === this) return true;
      return this.childNodes.some((c) => (c === target) || (typeof c.contains === "function" && c.contains(target)));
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
    getBoundingClientRect() {
      return { left: 24, top: 820, right: 200, bottom: 848, width: 176, height: 28 };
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

const tick = () => new Promise((r) => setTimeout(r, 0));

test("V11 Stage 2.1: StudioModelPicker handles empty catalog connect flow, search/group filtering, 1-click switching, and inline provider connect modal with masked API keys", async () => {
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

  // 1) Effort auto-reconciliation
  assert.deepEqual(
    pickerMod.reconcileEffortForModel({ id: "hub-ollama--qwen2.5:14b", supportsEffort: false }, { mode: "research", effort: "xhigh" }),
    { mode: "research", effort: "default" },
  );
  assert.deepEqual(
    pickerMod.reconcileEffortForModel({ id: "codex--gpt-5.3-codex", supportsEffort: true }, { mode: "plan", effort: "xhigh" }),
    { mode: "plan", effort: "xhigh" },
  );

  const { doc, storageApi } = createFakeDom();
  const prevDoc = globalThis.document;
  const prevStorage = globalThis.localStorage;
  globalThis.document = doc;
  globalThis.localStorage = storageApi;

  try {
    const React = rtMod.n();
    const h = React.createElement;
    const box = doc.createElement("div");
    const root = rtMod.n().createRoot(box);

    let chosenModel = "";
    let chosenStage = "locked";
    let reloadCalls = 0;
    const rpcCalls = [];
    const customProviders = [];
    let ccCustomUrl = "";
    let ccKeyMasked = "";

    const mockRequest = async (op, payload = {}) => {
      rpcCalls.push({ op, payload });
      if (op === "model-providers") {
        const subOp = payload.op || "status";
        const args = payload.args || {};
        if (subOp === "status" || subOp === "status_live") {
          return {
            ok: true,
            containerMode: true,
            hostPairActive: true,
            ccSwitch: {
              configured: true,
              running: true,
              listenPort: 15721,
              stackEnabled: true,
              customBaseUrl: ccCustomUrl,
              customKeyMasked: ccKeyMasked,
              modelCount: 2,
              today: { requests: 48, totalTokens: 320000, cacheReadTokens: 1400000, costUsd: 12.4, limitUsd: 20, utilizationPct: 62 },
              month: { requests: 610, totalTokens: 8400000, costUsd: 118.5, limitUsd: 200, utilizationPct: 59.25 },
              quotaTiers: [
                { name: "agy_gemini_five_hour", label: "Antigravity · Gemini (5h)", utilizationPct: 14.5, remainingPct: 85.5, resetsAt: "2026-12-09T02:00:00Z", state: "ok" },
              ],
              providers: [
                { id: "p-codex", appType: "claude", name: "SCIAuto · Codex", isCurrent: true, inActiveStack: true, costMultiplier: 1.0, todayCostUsd: 8.2, monthCostUsd: 64.0 },
              ],
            },
            nativeHosts: [
              {
                host: "cc-switch",
                label: "CC Switch 统一流量与套餐网关",
                installed: true,
                admitted: true,
                running: true,
                listenPort: 15721,
                modelCount: 2,
              },
            ],
            customProviders: [...customProviders],
          };
        }
        if (subOp === "configure_ccswitch") {
          ccCustomUrl = args.reset ? "" : String(args.baseUrl || "");
          ccKeyMasked = args.reset ? "" : args.apiKey ? "ccs••••2026" : ccKeyMasked;
          return { ok: true, ccSwitch: { running: true, customBaseUrl: ccCustomUrl, customKeyMasked: ccKeyMasked } };
        }
        if (subOp === "probe") {
          return {
            ok: true,
            protocol: args.protocol,
            baseUrl: args.baseUrl,
            modelCount: 2,
            models: [
              { slug: "deepseek-reasoner", label: "DeepSeek R1", contextWindow: 128000 },
              { slug: "deepseek-chat", label: "DeepSeek V3", contextWindow: 64000 },
            ],
          };
        }
        if (subOp === "save") {
          assert.ok(!String(args.apiKey || "").includes("masked"), "Save receives user input once");
          const saved = {
            id: "deepseek",
            name: args.name || "DeepSeek",
            protocol: args.protocol,
            baseUrl: args.baseUrl,
            hasApiKey: Boolean(args.apiKey),
            apiKeyMasked: "sk-d••••••••9988",
            enabled: true,
            models: args.models,
          };
          customProviders.splice(0, customProviders.length, saved);
          return { ok: true, provider: saved };
        }
      }
      if (op === "lab-resources" && payload.op === "r12-quota-ledger") {
        return { a6apiBlockedCount: 0, stagePolicies: { final_review: { prefer: ["ccs-claude-a6api--claude-opus-5-5[1m]"], allowDowngrade: false } } };
      }
      return { ok: true };
    };

    // 2) Render with EMPTY catalog -> shows actionable "连接模型" pill & still opens connect modal
    root.render(
      h(pickerMod.StudioModelPicker, {
        items: [],
        activeModelId: "",
        routingStage: chosenStage,
        writable: true,
        projectId: "p-demo",
        request: mockRequest,
        onChooseModel: (id) => {
          chosenModel = id;
        },
        onChooseStage: (st) => {
          chosenStage = st;
        },
        onReloadModels: async () => {
          reloadCalls += 1;
        },
      }),
    );
    await tick();

    const triggerEmpty = box.findAll((el) => el.getAttribute("data-composer-model-trigger") === "true")[0];
    assert.ok(triggerEmpty, "Must render data-composer-model-trigger");
    assert.match(triggerEmpty.textContent, /连接模型/);

    triggerEmpty.dispatchEvent({ type: "click" });
    await tick();
    assert.equal(reloadCalls, 1, "Opening picker triggers catalog reload");

    const openConnectBtn = box.findAll((el) => el.getAttribute("data-open-model-connect") === "true")[0];
    const refreshBtn = box.findAll((el) => el.getAttribute("data-refresh-model-catalog") === "true")[0];
    assert.ok(openConnectBtn, "Empty catalog must still expose inline connect button");
    assert.ok(refreshBtn, "Empty catalog must expose refresh catalog button");

    // 3) Open inline ModelProviderConnectModal, authorize native Codex CLI, and probe + save custom provider
    openConnectBtn.dispatchEvent({ type: "click" });
    await tick();
    await tick();

    const modal = box.findAll((el) => el.getAttribute("data-model-provider-modal") === "true")[0];
    assert.ok(modal, "Clicking connect button opens inline ModelProviderConnectModal");

    // Configure CC Switch endpoint override with masked contract key
    const toggleCcBtn = modal.findAll((el) => el.getAttribute("data-toggle-ccswitch-override") === "true")[0];
    assert.ok(toggleCcBtn, "Must render CC Switch override toggle button");
    toggleCcBtn.dispatchEvent({ type: "click" });
    await tick();

    const ccUrlInput = modal.findAll((el) => el.getAttribute("data-ccswitch-input") === "baseUrl")[0];
    const ccKeyInput = modal.findAll((el) => el.getAttribute("data-ccswitch-input") === "apiKey")[0];
    assert.ok(ccUrlInput && ccKeyInput);
    ccUrlInput.value = "http://127.0.0.1:15721";
    ccUrlInput.dispatchEvent({ type: "input", target: ccUrlInput });
    ccKeyInput.value = "ccs-secret-contract-key-2026";
    ccKeyInput.dispatchEvent({ type: "input", target: ccKeyInput });
    await tick();

    const ccSaveBtn = modal.findAll((el) => el.getAttribute("data-ccswitch-action") === "save")[0];
    ccSaveBtn.dispatchEvent({ type: "click" });
    await tick();
    await tick();
    assert.ok(!modal.textContent.includes("ccs-secret-contract-key-2026"), "CC Switch contract key must never echo in plaintext");
    assert.match(modal.textContent, /ccs••••2026/);
    assert.ok(reloadCalls >= 2, "Saving CC Switch config refreshes model catalog");

    // Open fallback drawer & switch to openai_compatible fallback protocol
    const toggleFallbackBtn = modal.findAll((el) => el.getAttribute("data-toggle-fallback-drawer") === "true")[0];
    if (toggleFallbackBtn && !modal.findAll((el) => el.getAttribute("data-fallback-provider-form") === "true").length) {
      toggleFallbackBtn.dispatchEvent({ type: "click" });
      await tick();
    }
    const oaProtoBtn = modal.findAll((el) => el.getAttribute("data-provider-protocol") === "openai_compatible")[0];
    assert.ok(oaProtoBtn, "Lean fallback exposes openai_compatible option");
    oaProtoBtn.dispatchEvent({ type: "click" });
    await tick();

    const nameInput = modal.findAll((el) => el.getAttribute("data-provider-input") === "name")[0];
    const urlInput = modal.findAll((el) => el.getAttribute("data-provider-input") === "baseUrl")[0];
    const keyInput = modal.findAll((el) => el.getAttribute("data-provider-input") === "apiKey")[0];
    assert.ok(nameInput && urlInput && keyInput);

    nameInput.value = "DeepSeek 课题组";
    nameInput.dispatchEvent({ type: "input", target: nameInput });
    urlInput.value = "https://api.deepseek.com/v1";
    urlInput.dispatchEvent({ type: "input", target: urlInput });
    keyInput.value = "sk-deepseek-secret-9988";
    keyInput.dispatchEvent({ type: "input", target: keyInput });
    await tick();

    const probeBtn = modal.findAll((el) => el.getAttribute("data-provider-action") === "probe")[0];
    assert.ok(probeBtn);
    probeBtn.dispatchEvent({ type: "click" });
    await tick();
    await tick();

    assert.match(modal.textContent, /DeepSeek R1/, "Probed models must render in selection list");

    const saveBtn = modal.findAll((el) => el.getAttribute("data-provider-action") === "save")[0];
    assert.ok(saveBtn);
    saveBtn.dispatchEvent({ type: "click" });
    await tick();
    await tick();

    assert.ok(!modal.textContent.includes("sk-deepseek-secret-9988"), "Saved view must NEVER echo plaintext API key");
    assert.match(modal.textContent, /sk-d••••••••9988/, "Saved provider card must display masked API key");

    // 4) Re-render with populated multi-provider catalog -> test search & 1-click switching
    const populatedItems = [
      { id: "codex--gpt-5.3-codex", label: "GPT-5.3 Codex", window: "272k", supportsEffort: true },
      { id: "agy--claude-sonnet-4-5", label: "Claude Sonnet 4.5", window: "200k", supportsEffort: true },
      { id: "hub-deepseek--deepseek-reasoner", label: "DeepSeek R1（DeepSeek 课题组）", window: "128k", supportsEffort: true },
      { id: "hub-ollama--qwen2.5:14b", label: "qwen2.5:14b (14B)", window: "32k", supportsEffort: false },
    ];
    root.render(
      h(pickerMod.StudioModelPicker, {
        items: populatedItems,
        activeModelId: "codex--gpt-5.3-codex",
        routingStage: chosenStage,
        writable: true,
        projectId: "p-demo",
        request: mockRequest,
        onChooseModel: (id) => {
          chosenModel = id;
        },
        onChooseStage: (st) => {
          chosenStage = st;
        },
        onReloadModels: async () => {
          reloadCalls += 1;
        },
      }),
    );
    await tick();

    const triggerPop = box.findAll((el) => el.getAttribute("data-composer-model-trigger") === "true")[0];
    assert.match(triggerPop.textContent, /GPT-5\.3 Codex/);
    triggerPop.dispatchEvent({ type: "click" });
    await tick();

    const searchInput = box.findAll((el) => el.getAttribute("data-model-picker-search") === "true")[0];
    assert.ok(searchInput, "Model picker popover must include instant search box");
    searchInput.value = "qwen";
    searchInput.dispatchEvent({ type: "input", target: searchInput });
    await tick();

    const radioRows = box.findAll((el) => el.getAttribute("role") === "menuitemradio");
    assert.equal(radioRows.length, 1, "Search filter narrows list to matching Ollama model");
    radioRows[0].dispatchEvent({ type: "click" });
    await tick();
    assert.equal(chosenModel, "hub-ollama--qwen2.5:14b", "Single click switches active model immediately");
  } finally {
    globalThis.document = prevDoc;
    globalThis.localStorage = prevStorage;
  }
});

test("V11 Stage 2.2: ChatState.choose and dispatchWorkbenchPrompt auto-converge effort on fixed-effort models (zero 409) and dual-track Settings expose 模型服务 tab within 520-line open-workbench cap", async () => {
  const { ChatState } = await import("./ui/chat-state.mjs");
  const { dispatchWorkbenchPrompt } = await import("./open_shell/api/turn-submit.js");

  // 1) ChatState switching from reasoning model (effort: xhigh) to fixed-effort model (supportsEffort: false)
  const calls = [];
  const state = new ChatState(
    { project: "p1", id: "c1", model: "codex--gpt-5.3-codex", options: { mode: "research", effort: "xhigh" } },
    false,
    async (op, payload) => {
      calls.push({ op, payload });
      if (op === "choose") {
        return { model: payload.model, label: "Qwen 2.5 14B", options: { mode: "research", effort: "xhigh" }, routingStage: "locked" };
      }
      if (op === "options") {
        return { options: payload.options };
      }
      if (op === "send-turn") {
        assert.equal(payload.options.effort, "default", "send-turn must send effort='default' for supportsEffort=false model");
        return { status: "done" };
      }
      if (op === "conversation") {
        return { project: "p1", id: "c1", model: "hub-ollama--qwen2.5:14b", options: { mode: "research", effort: "default" }, messages: [] };
      }
      return {};
    },
    () => {},
    () => {},
  );
  state.live = true;
  state.catalog = {
    version: "v-cat-1",
    items: [
      { id: "codex--gpt-5.3-codex", label: "GPT-5.3 Codex", supportsEffort: true },
      { id: "hub-ollama--qwen2.5:14b", label: "Qwen 2.5 14B", supportsEffort: false },
    ],
  };

  await state.choose("hub-ollama--qwen2.5:14b");
  assert.equal(state.session.options.effort, "default", "ChatState.choose auto-converges effort to default for fixed-effort model");
  await state.send("解释拉曼位移", () => {});
  assert.ok(calls.some((c) => c.op === "send-turn"), "send-turn succeeded with zero 409 ChoiceError");

  // 2) Track B dispatchWorkbenchPrompt auto-converges stale session.options.effort='max' when active model has supportsEffort=false
  let sentOptions = null;
  await dispatchWorkbenchPrompt({
    rawText: "总结实验参数",
    overrideText: null,
    decisionPayload: null,
    curPid: "p1",
    curCid: "c1",
    activeProject: { id: "p1", title: "课题" },
    session: { id: "c1", model: "hub-ollama--qwen2.5:14b", options: { mode: "research", effort: "max" } },
    catalog: {
      version: "v-cat-1",
      items: [{ id: "hub-ollama--qwen2.5:14b", label: "Qwen 2.5 14B" }],
      capabilities: { "hub-ollama--qwen2.5:14b": { defaults: { mode: "research", effort: "default" }, supportsEffort: false } },
    },
    stagedFiles: [],
    stagedFolder: null,
    homeModel: "hub-ollama--qwen2.5:14b",
    effortLevel: "max",
    agentMode: "single",
    reviewerModel: "",
    req: async (op, payload) => {
      if (op === "send-turn") sentOptions = payload.options;
      return { status: "done" };
    },
    store: { patch() {} },
    draftStore: { clearDraft() {} },
    setDraft() {},
    setStagedFiles() {},
    loadSession: async () => {},
    followProject: async () => {},
    canUseCatalog: () => true,
  });
  assert.equal(sentOptions?.effort, "default", "Track B dispatchWorkbenchPrompt must converge effort to default when supportsEffort === false");

  // 3) Static architectural checks across Track A & Track B integrations
  const homeSrc = fs.readFileSync(path.join(HERE, "ui/home.js"), "utf8");
  const convSrc = fs.readFileSync(path.join(HERE, "ui/conversation.js"), "utf8");
  const generalSrc = fs.readFileSync(path.join(HERE, "ui/general.in.js"), "utf8");
  const shellChromeSrc = fs.readFileSync(path.join(HERE, "open_shell/components/shell-chrome.js"), "utf8");
  const settingsWsSrc = fs.readFileSync(path.join(HERE, "open_shell/workspaces/settings-workspace.js"), "utf8");
  const openWbLines = fs.readFileSync(path.join(HERE, "open_shell/open-workbench.js"), "utf8").split(/\r?\n/).length;

  assert.match(homeSrc, /StudioModelPicker/, "Track A home.js must mount first-level StudioModelPicker");
  assert.match(convSrc, /StudioModelPicker/, "Track A conversation.js must mount first-level StudioModelPicker");
  assert.match(generalSrc, /模型服务/, "Track A PreferencesPanel must expose 模型服务 tab");
  assert.match(shellChromeSrc, /StudioModelPicker/, "Track B shell-chrome.js must mount StudioModelPicker");
  assert.match(settingsWsSrc, /模型服务/, "Track B settings-workspace.js must expose 模型服务 tab");
  assert.ok(openWbLines <= 520, `open-workbench.js must stay <= 520 lines (got ${openWbLines})`);
});
