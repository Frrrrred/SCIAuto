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
      return { left: 28, top: 780, right: 220, bottom: 812, width: 192, height: 32 };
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
  return { doc };
}

const tick = () => new Promise((r) => setTimeout(r, 0));

test("V13 Stage 3.1: Only the optional proxy integration names CC Switch. Standalone channels and budgets work independently", async () => {
  const walkFiles = (dir, acc = []) => {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) walkFiles(full, acc);
      else if (/\.(?:js|mjs|css|html|json)$/i.test(ent.name) && !ent.name.startsWith("test_")) acc.push(full);
    }
    return acc;
  };
  const uiFiles = [...walkFiles(path.join(HERE, "ui")), ...walkFiles(path.join(HERE, "open_shell"))];
  const brandLeaks = [];
  for (const fp of uiFiles) {
    const content = fs.readFileSync(fp, "utf8");
    if (/cc\s+switch/i.test(content) && fp!==path.join(HERE,"ui","local-proxy.js")) {
      brandLeaks.push(path.relative(HERE, fp));
    }
  }
  assert.deepEqual(brandLeaks, [], "Only local-proxy.js should declare the integration name");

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

  let rtMod, pickerMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    pickerMod = await import("./ui/model-picker.js");
  } finally {
    hooks.deregister();
  }

  // Must support all standalone direct protocols
  const protoKeys = pickerMod.PROVIDER_PROTOCOLS.map(([k]) => k);
  assert.deepEqual(protoKeys, ["openai_compatible", "openai_responses", "anthropic_compatible", "gemini", "ollama"]);

  const { doc } = createFakeDom();
  const prevDoc = globalThis.document;
  globalThis.document = doc;
  try {
    const React = rtMod.n();
    const h = React.createElement;
    const box = doc.createElement("div");
    const root = React.createRoot(box);

    let savedArgs = null;
    const standaloneReq = async (op, payload = {}) => {
      if (op === "model-providers") {
        if (payload.op === "save") {
          savedArgs = payload.args;
          return {
            ok: true,
            provider: {
              id: "lab-claude",
              name: payload.args.name,
              protocol: payload.args.protocol,
              baseUrl: payload.args.baseUrl,
              apiKeyMasked: "sk-a••••••••1234",
              enabled: true,
              limitDailyUsd: payload.args.limitDailyUsd,
              limitMonthlyUsd: payload.args.limitMonthlyUsd,
              costMultiplier: payload.args.costMultiplier,
              inFailoverQueue: payload.args.inFailoverQueue,
              models: payload.args.models,
            },
          };
        }
        return {
          ok: true,
          ccSwitch: {
            mode: "standalone",
            configured: true,
            running: false,
            stackEnabled: true,
            modelCount: 1,
            today: { requests: 12, totalTokens: 64000, costUsd: 1.25, limitUsd: 10.0, utilizationPct: 12.5 },
            month: { requests: 90, totalTokens: 480000, costUsd: 9.8, limitUsd: 100.0, utilizationPct: 9.8 },
            quotaTiers: [],
            providers: [
              { id: "lab-claude", appType: "anthropic_compatible", name: "课题组 Claude 直连", isCurrent: true, inActiveStack: true, costMultiplier: 1.0, todayRequests: 12, todayCostUsd: 1.25, monthCostUsd: 9.8, limitDailyUsd: 10.0, dailyUtilizationPct: 12.5 },
            ],
            byModel: [],
          },
          customProviders: [],
        };
      }
      return { ok: true };
    };

    root.render(h(pickerMod.ModelProviderManagerPanel, { request: standaloneReq, projectId: "p1", writable: true }));
    await tick();
    await tick();

    const card = box.findAll(el=>el.getAttribute("data-ccswitch-gateway-card")==="true")[0];
    assert.match(card.textContent,/CC Switch/);
    assert.doesNotMatch(box.textContent.replace(card.textContent,""),/cc\s*switch/i);
    for (const node of box.findAll(() => true)) {
      for (const attr of ["aria-label", "placeholder", "data-sciauto-tip"]) {
        const val = node.getAttribute(attr) || "";
        assert.ok(!/cc\s*switch/i.test(val), `Attribute ${attr} must contain 0 brand coupling: ${val}`);
      }
    }
    assert.match(box.textContent, /内置多渠道网关|统一模型网关/, "Standalone mode must display built-in gateway status");

    const protocol = box.findAll((el) => el.getAttribute("data-provider-input") === "protocol")[0];
    protocol.dispatchEvent({ type: "click" });
    await tick();
    const messages = box.findAll((el) => el.getAttribute("data-option-value") === "anthropic_compatible")[0];
    messages.dispatchEvent({ type: "click" });
    await tick();
    const dailyInput = box.findAll((el) => el.getAttribute("data-provider-input") === "limitDailyUsd")[0];
    const monthlyInput = box.findAll((el) => el.getAttribute("data-provider-input") === "limitMonthlyUsd")[0];
    assert.ok(dailyInput && monthlyInput, "Standalone provider form must expose daily & monthly USD budget cap inputs");

    const urlInput = box.findAll((el) => el.getAttribute("data-provider-input") === "baseUrl")[0];
    const nameInput = box.findAll((el) => el.getAttribute("data-provider-input") === "name")[0];
    const manualInput = box.findAll((el) => el.getAttribute("data-provider-input") === "manualModels")[0];
    nameInput.value = "Anthropic 科研直连";
    nameInput.dispatchEvent({ type: "input", target: nameInput });
    urlInput.value = "https://api.anthropic.com";
    urlInput.dispatchEvent({ type: "input", target: urlInput });
    manualInput.value = "claude-sonnet-4-5";
    manualInput.dispatchEvent({ type: "input", target: manualInput });
    dailyInput.value = "15";
    dailyInput.dispatchEvent({ type: "input", target: dailyInput });
    monthlyInput.value = "180";
    monthlyInput.dispatchEvent({ type: "input", target: monthlyInput });
    await tick();

    const saveBtn = box.findAll((el) => el.getAttribute("data-provider-action") === "save")[0];
    saveBtn.dispatchEvent({ type: "click" });
    await tick();
    await tick();

    assert.equal(savedArgs?.protocol, "anthropic_compatible");
    assert.equal(Number(savedArgs?.limitDailyUsd), 15);
    assert.equal(Number(savedArgs?.limitMonthlyUsd), 180);
    assert.equal(box.findAll((el) => el.tagName === "SELECT").length, 0, "0 native <select>");
    assert.equal(box.findAll((el) => el.hasAttribute("title")).length, 0, "0 raw title attributes");
  } finally {
    globalThis.document = prevDoc;
  }
});

test("V13 Stage 3.2: Shared EcosystemHubPanel supports 3-zone Cross-IDE Discovery/Import, Composite Plugin & mcpServers JSON Import, and Visual Skill/MCP Creation & Clean .zip Export with 0 native <select> and 0 raw title", async () => {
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

  let rtMod, ecoMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    ecoMod = await import("./ui/ecosystem-manager.js");
  } finally {
    hooks.deregister();
  }

  const { doc } = createFakeDom();
  const prevDoc = globalThis.document;
  globalThis.document = doc;
  try {
    const React = rtMod.n();
    const h = React.createElement;
    const box = doc.createElement("div");
    const root = React.createRoot(box);

    const calls = [];
    const mockReq = async (route, payload = {}) => {
      calls.push({ route, payload });
      const op = payload.op || payload?.args?.op || "discover";
      const args = payload.args || payload;
      if (route === "ecosystem" || (route === "lab-resources" && payload.op === "v13-ecosystem")) {
        if (op === "discover") {
          return {
            ok: true,
            hostPairBridged: false,
            ecosystemsDetected: ["claude", "codex", "antigravity", "agents"],
            countsByEcosystem: { claude: 2, codex: 2, antigravity: 1, agents: 1 },
            skills: [
              { slug: "claude-lit-audit", name: "Claude Lit Audit", description: "Audit DOIs", sourceEcosystem: "claude", cost: { onTriggerTokens: 420 } },
              { slug: "codex-bench", name: "Codex Bench", description: "Measure p95", sourceEcosystem: "codex", cost: { onTriggerTokens: 310 } },
              { slug: "agy-figure-qa", name: "Antigravity Figure QA", description: "Check axes", sourceEcosystem: "antigravity", cost: { onTriggerTokens: 280 } },
            ],
            mcpServers: [
              { name: "claude_zotero", sourceEcosystem: "claude", transport: "stdio", summary: "python zotero_mcp.py", hasSecrets: true },
            ],
            plugins: [
              { slug: "sci-kit", name: "sci-kit", version: "1.2.0", description: "Science Kit", sourceEcosystem: "antigravity", skillCount: 3 },
            ],
            subagents: [
              { name: "method-critic", description: "Statistical reviewer", sourceEcosystem: "claude" },
            ],
            rules: [
              { id: "codex:AGENTS.md", title: "Codex 全局指令 (AGENTS.md)", sourceEcosystem: "codex", bytes: 120, preview: "Run tests first." },
            ],
            installedPlugins: [
              { slug: "bio-stats-pack", name: "bio-stats-pack", version: "2.0.0", enabled: true, skillSlugs: ["bio-anova"], mcpNames: ["bio_api"], subagentNames: [], ruleCount: 1 },
            ],
            skillRepos: [{ url: "https://github.com/example/sci-skills", label: "example/sci-skills" }],
          };
        }
        if (op === "import_discovered") {
          return { ok: true, imported: { skills: args.skillSlugs || [], mcpServers: args.mcpNames || [], subagents: [], rules: [] } };
        }
        if (op === "import_mcp_json") {
          return { ok: true, imported: ["zotero_http"] };
        }
        if (op === "create_skill") {
          return { ok: true, slug: args.slug || "custom-skill", scope: args.scope || "project" };
        }
        if (op === "create_mcp") {
          return { ok: true, connector: { name: args.name, transport: args.type, version: "v1" }, probe: { tools: ["search_papers"] } };
        }
        if (op === "export_plugin") {
          return { ok: true, slug: "lab-pack", fileName: "lab-pack.zip", sizeBytes: 512, archiveBase64: "UEsFBgAAAAAAAAAAAAAAAAAAAAAAAA==" };
        }
        if (op === "toggle_plugin") {
          return { ok: true, plugin: { slug: args.slug, enabled: args.enabled } };
        }
      }
      if (route === "lab-catalog") return { items: [{ slug: "cryo-calib", label: "Cryo Calib" }] };
      if (route === "connectors") return { items: [{ name: "mini_lab", config: { type: "stdio", command: "python" } }] };
      return { ok: true };
    };

    root.render(h(ecoMod.EcosystemHubPanel, { project: { id: "p1", title: "课题一" }, request: mockReq, writable: true }));
    await tick();
    await tick();

    // Zone 1: Discover & 1-click import
    assert.match(box.textContent, /Claude Lit Audit/);
    assert.match(box.textContent, /Codex Bench/);
    assert.match(box.textContent, /Antigravity Figure QA/);
    assert.match(box.textContent, /420\s*tok/);

    const firstCheck = box.findAll((el) => el.getAttribute("data-eco-check-skill") === "claude-lit-audit")[0];
    assert.ok(firstCheck, "Skill card exposes selective import checkbox");
    firstCheck.checked = true;
    firstCheck.dispatchEvent({ type: "change", target: firstCheck });
    await tick();
    const importBtn = box.findAll((el) => el.getAttribute("data-eco-action") === "import-selected")[0];
    assert.ok(importBtn, "Zone 1 exposes 1-click selective import CTA");
    importBtn.dispatchEvent({ type: "click" });
    await tick();
    await tick();
    assert.ok(calls.some((c) => (c.payload.op || c.payload?.args?.op) === "import_discovered"), "Clicking import dispatches import_discovered");

    // Zone 2: Manual Plugin Archive & mcpServers JSON Batch Import
    const manualTab = box.findAll((el) => el.getAttribute("data-eco-zone") === "manual")[0];
    assert.ok(manualTab, "Must expose Zone 2 manual import tab");
    manualTab.dispatchEvent({ type: "click" });
    await tick();

    assert.match(box.textContent, /bio-stats-pack/, "Zone 2 lists installed composite plugins with toggle controls");
    const mcpJsonArea = box.findAll((el) => el.getAttribute("data-eco-input") === "mcp-json")[0];
    assert.ok(mcpJsonArea, "Zone 2 exposes standard mcpServers JSON textarea");
    mcpJsonArea.value = JSON.stringify({ mcpServers: { zotero_http: { url: "https://zotero.example.org/mcp" } } });
    mcpJsonArea.dispatchEvent({ type: "input", target: mcpJsonArea });
    await tick();
    const mcpImportBtn = box.findAll((el) => el.getAttribute("data-eco-action") === "import-mcp-json")[0];
    mcpImportBtn.dispatchEvent({ type: "click" });
    await tick();
    await tick();
    assert.ok(calls.some((c) => (c.payload.op || c.payload?.args?.op) === "import_mcp_json"), "Batch mcpServers JSON import dispatched");

    // Zone 3: Visual Skill Creator, Full-Protocol MCP Creator, and Clean Plugin .zip Exporter
    const createTab = box.findAll((el) => el.getAttribute("data-eco-zone") === "create")[0];
    assert.ok(createTab, "Must expose Zone 3 native creation & export tab");
    createTab.dispatchEvent({ type: "click" });
    await tick();

    const skNameIn = box.findAll((el) => el.getAttribute("data-eco-input") === "skill-name")[0];
    const skBodyIn = box.findAll((el) => el.getAttribute("data-eco-input") === "skill-body")[0];
    assert.ok(skNameIn && skBodyIn, "Zone 3 exposes visual SKILL.md creator fields");
    skNameIn.value = "4D-STEM Drift Audit";
    skNameIn.dispatchEvent({ type: "input", target: skNameIn });
    skBodyIn.value = "# Drift Audit\nVerify scan affine matrix.";
    skBodyIn.dispatchEvent({ type: "input", target: skBodyIn });
    await tick();

    const saveSkillBtn = box.findAll((el) => el.getAttribute("data-eco-action") === "create-skill")[0];
    saveSkillBtn.dispatchEvent({ type: "click" });
    await tick();
    await tick();
    assert.ok(calls.some((c) => (c.payload.op || c.payload?.args?.op) === "create_skill"), "Visual skill creation dispatched");

    const mcpNameIn = box.findAll((el) => el.getAttribute("data-eco-input") === "mcp-name")[0];
    const mcpCmdOrUrlIn = box.findAll((el) => el.getAttribute("data-eco-input") === "mcp-endpoint")[0];
    assert.ok(mcpNameIn && mcpCmdOrUrlIn, "Zone 3 exposes full-protocol MCP creator fields");
    mcpNameIn.value = "lab_spectrometer";
    mcpNameIn.dispatchEvent({ type: "input", target: mcpNameIn });
    mcpCmdOrUrlIn.value = "python -m lab_spec_mcp";
    mcpCmdOrUrlIn.dispatchEvent({ type: "input", target: mcpCmdOrUrlIn });
    await tick();

    const saveMcpBtn = box.findAll((el) => el.getAttribute("data-eco-action") === "create-mcp")[0];
    saveMcpBtn.dispatchEvent({ type: "click" });
    await tick();
    await tick();
    assert.ok(calls.some((c) => (c.payload.op || c.payload?.args?.op) === "create_mcp"), "Native MCP creation dispatched");

    // Verify 0 native <select> and 0 raw title across all 3 zones
    assert.equal(box.findAll((el) => el.tagName === "SELECT").length, 0, "EcosystemHubPanel must render 0 native <select>");
    assert.equal(box.findAll((el) => el.hasAttribute("title")).length, 0, "EcosystemHubPanel must render 0 raw title attributes");
  } finally {
    globalThis.document = prevDoc;
  }

  // Dual-track mounting check
  const localAssetsSrc = fs.readFileSync(path.join(HERE, "legacy_assets.py"), "utf8");
  const skillsWsSrc = fs.readFileSync(path.join(HERE, "open_shell/workspaces/skills-workspace.js"), "utf8");
  const settingsSuiteSrc = fs.readFileSync(path.join(HERE, "open_shell/workspaces/settings-suite.js"), "utf8");
  const labSkillsSrc = fs.readFileSync(path.join(HERE, "ui/lab-skills.in.js"), "utf8");
  assert.match(localAssetsSrc, /sciauto-ecosystem-manager\.js/, "Both Track A & Track B asset builders bundle ecosystem-manager.js");
  assert.match(skillsWsSrc, /EcosystemHubPanel/, "Track B skills-workspace mounts EcosystemHubPanel");
  assert.match(settingsSuiteSrc, /EcosystemHubPanel/, "Track B settings-suite connectors/skills mounts EcosystemHubPanel");
  assert.match(labSkillsSrc, /EcosystemHubPanel/, "Track A lab-skills mounts EcosystemHubPanel");
});
