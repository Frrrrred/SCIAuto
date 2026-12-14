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
  const doc = {
    activeElement: null,
    documentElement: { dataset: {}, classList: { toggle() {} } },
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
    getBoundingClientRect() {
      return { left: 0, top: 0, width: 400, height: 300 };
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
  return doc;
}

test("V15.S3.01: Track A images.in.js & vectors.in.js lift project + SVG/PNG mode to workspace header, retire select-D0WNNTAV & static 'GPT Image 2' / '大模型 SVG 引擎', remove duplicate config buttons, and consolidate single '生成选项'", () => {
  const imgSrc = fs.readFileSync(path.join(UI_DIR, "images.in.js"), "utf8");
  const vecSrc = fs.readFileSync(path.join(UI_DIR, "vectors.in.js"), "utf8");

  // Preserves mandatory local_panels.py template anchors
  assert.match(imgSrc, /\/\* ORIGINAL_EMPTY \*\//);
  assert.match(imgSrc, /\/\* ORIGINAL_TEMPLATE_DIALOG \*\//);
  assert.match(vecSrc, /\/\* ORIGINAL_EDITOR_WINDOW \*\//);

  // Retires old select-D0WNNTAV chunk mixing and static fake labels / jargon
  assert.doesNotMatch(imgSrc, /select-D0WNNTAV\.js/, "images.in.js must use StudioSelect instead of legacy select-D0WNNTAV.js");
  assert.match(imgSrc, /StudioSelect/, "images.in.js must mount unified StudioSelect");
  assert.doesNotMatch(imgSrc, /["']GPT Image 2["']/, "images.in.js must not hardcode static 'GPT Image 2' fallback label");
  assert.doesNotMatch(imgSrc, /非\s*A6API/i, "images.in.js must not expose internal '非 A6API' jargon");
  assert.doesNotMatch(vecSrc, /大模型\s*SVG\s*引擎/, "vectors.in.js must replace static '大模型 SVG 引擎' text with dynamic model label");

  // Single header + single consolidated 生成选项 (no duplicate upper/lower 配置生图 buttons)
  assert.match(imgSrc, /data-image-studio-header/, "Track A Images must render unified top workspace header");
  assert.match(imgSrc, /生成选项/, "Track A Images composer must consolidate format & provider into single '生成选项'");
  assert.match(imgSrc, /use-hub/, "Track A Images must support 1-click ProviderHub channel reuse via op:'use-hub'");
  assert.doesNotMatch(imgSrc, /切换科研矢量图/, "Duplicate inline '切换科研矢量图' banner button must be removed now that mode segmented control is in header");
});

test("V15.S3.02: Track B ImagesAndVectorsWorkspace + SplitFigureStudio + ManuscriptSuite fix d.png & batch img.id hydration, eliminate fake '(publication-grade HD)' prompt mutation, and wire unified '生成选项' with ProviderHub reuse & real set-quality", async () => {
  const imgWsSrc = fs.readFileSync(path.join(OPEN_DIR, "workspaces/images-workspace.js"), "utf8");
  const figureSrc = fs.readFileSync(path.join(OPEN_DIR, "workspaces/figure-io.js"), "utf8");
  const msSrc = fs.readFileSync(path.join(OPEN_DIR, "workspaces/manuscript-suite.js"), "utf8");

  assert.doesNotMatch(imgWsSrc, /publication-grade HD/, "Must never mutate user prompt with fake '(publication-grade HD)' suffix");
  assert.doesNotMatch(imgWsSrc, /op:\s*["']read["']/, "Must not send invalid image-provider op:'read'");
  for (const [name, src] of [
    ["figure-io.js", figureSrc],
    ["manuscript-suite.js", msSrc],
  ]) {
    assert.match(src, /\.png\b/, `${name} must read d.png returned by local_images.py image-data`);
  }

  const openMap = {
    "./sciauto-jsx-runtime.js": path.join(OPEN_DIR, "jsx-runtime.js"),
    "./sciauto-button-primitive.js": path.join(OPEN_DIR, "button-primitive.js"),
    "./sciauto-icons.js": path.join(UI_DIR, "icons.js"),
  };
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (specifier in openMap) return { url: pathToFileURL(openMap[specifier]).href, shortCircuit: true };
      return next(specifier, context);
    },
  });

  let rtMod, imgMod;
  try {
    rtMod = await import("./open_shell/jsx-runtime.js");
    imgMod = await import("./open_shell/workspaces/images-workspace.js?v15s3=1");
  } finally {
    hooks.deregister();
  }

  const React = rtMod.n();
  const h = React.createElement;
  const doc = createFakeDom();
  const prevDoc = globalThis.document;
  globalThis.document = doc;

  try {
    const box = doc.createElement("div");
    const root = rtMod.createRoot(box);
    const rpcCalls = [];
    let providerState = {
      configured: false,
      source: "none",
      baseUrl: "",
      model: "",
      quality: "medium",
      dispatchStatus: "unverified",
      hubCandidates: [
        {
          id: "lab-gw",
          name: "实验室多模态网关",
          baseUrl: "https://img-gw.example.edu/v1",
          apiKeyMasked: "sk-••••9876",
          models: [{ slug: "gpt-image-1", label: "GPT Image 1" }],
        },
      ],
    };

    root.render(
      h(imgMod.ImagesAndVectorsWorkspace, {
        project: { id: "p1", title: "冷冻电镜课题" },
        session: { id: "c1" },
        writable: true,
        request: async (op, payload) => {
          rpcCalls.push([op, payload]);
          if (op === "vectors") return { items: [] };
          if (op === "image-gallery") {
            return {
              items: [
                { id: "batch01.0", intent: "batch01", prompt: "第一张分子构象", state: "ready" },
                { id: "batch01.1", intent: "batch01", prompt: "第二张分子构象", state: "ready" },
              ],
              providerStatus: providerState,
            };
          }
          if (op === "image-data") {
            return {
              png: payload.intent === "batch01.1" ? "BBB_PNG_BASE64" : "AAA_PNG_BASE64",
              sha256: "deadbeef",
            };
          }
          if (op === "image-provider") {
            if (payload.op === "status") return providerState;
            if (payload.op === "use-hub") {
              providerState = {
                ...providerState,
                configured: true,
                source: "saved",
                hubProviderId: payload.fields.providerId,
                baseUrl: "https://img-gw.example.edu/v1",
                model: payload.fields.model || "gpt-image-1",
                dispatchStatus: "admitted",
              };
              return providerState;
            }
            if (payload.op === "set-quality") {
              providerState = { ...providerState, quality: payload.fields.quality };
              return providerState;
            }
            if (payload.op === "save") {
              providerState = {
                ...providerState,
                configured: true,
                source: "saved",
                baseUrl: payload.fields.baseUrl,
                model: payload.fields.model,
                dispatchStatus: "admitted",
              };
              return providerState;
            }
          }
          if (op === "generate-image-batch") return { id: "newbatch" };
          return { items: [] };
        },
      }),
    );

    await new Promise((r) => setTimeout(r, 40));

    // 1) Each selected batch child must resolve its own image-data by id, not the parent intent.
    const reads = () => rpcCalls.filter(([op]) => op === "image-data").map(([, p]) => p.intent);
    const shown = () => box.findAll(el => el.tagName === "IMG").map(el => el.getAttribute("src"));
    assert.deepEqual(reads(), ["batch01.0"]);
    assert.deepEqual(shown(), ["data:image/png;base64,AAA_PNG_BASE64"]);
    const second = box.findAll(el => el.tagName === "BUTTON" && el.textContent.includes("第二张分子构象"))[0];
    second.dispatchEvent({type:"click"});
    await new Promise(resolve => setTimeout(resolve, 0));
    assert.deepEqual(reads(), ["batch01.0", "batch01.1"]);
    assert.deepEqual(shown(), ["data:image/png;base64,BBB_PNG_BASE64"]);

    // 2) Switch mode to 概念图 PNG -> single unified 生成选项 trigger is mounted (no scattered outer selects)
    const rasterTab = box.findAll((el) => el.tagName === "BUTTON" && el.textContent.includes("概念图 PNG"))[0];
    assert.ok(rasterTab);
    rasterTab.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 15));

    const genOptsBtn = box.findAll((el) => el.getAttribute("data-image-gen-options-trigger") === "true")[0];
    assert.ok(genOptsBtn, "Track B raster composer must render unified 生成选项 trigger");
    genOptsBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 15));

    const pop = box.findAll((el) => el.getAttribute("data-image-gen-options-popover") === "true")[0];
    assert.ok(pop, "Clicking 生成选项 must open consolidated options popover");

    // 3) Reuse ProviderHub channel in 1 click, set quality='high', ratio='16:9', count=2
    const hubBtn = pop.findAll((el) => el.getAttribute("data-image-use-hub") === "lab-gw")[0];
    assert.ok(hubBtn, "生成选项 must list ProviderHub compatible channel for 1-click reuse");
    hubBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 20));

    const highBtn = pop.findAll((el) => el.getAttribute("data-image-opt-quality") === "high")[0];
    assert.ok(highBtn);
    highBtn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 20));

    const ratio169Btn = pop.findAll((el) => el.getAttribute("data-image-opt-ratio") === "16:9")[0];
    assert.ok(ratio169Btn);
    ratio169Btn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 10));

    const count2Btn = pop.findAll((el) => el.getAttribute("data-image-opt-count") === "2")[0];
    assert.ok(count2Btn);
    count2Btn.dispatchEvent({ type: "click" });
    await new Promise((r) => setTimeout(r, 10));

    // Verify real RPCs fired for use-hub and set-quality
    assert.ok(rpcCalls.some(([op, p]) => op === "image-provider" && p.op === "use-hub" && p.fields.providerId === "lab-gw"));
    assert.ok(rpcCalls.some(([op, p]) => op === "image-provider" && p.op === "set-quality" && p.fields.quality === "high"));

    // 4) Submit prompt -> clean prompt without '(publication-grade HD)' tampering!
    const promptInput = box.findAll((el) => el.getAttribute("aria-label") === "图件生成描述")[0];
    assert.ok(promptInput);
    promptInput.value = "纳米脂质体跨膜递送示意图";
    promptInput.dispatchEvent({ type: "input", target: promptInput });
    await new Promise((r) => setTimeout(r, 10));

    const form = box.findAll((el) => el.tagName === "FORM")[0];
    form.dispatchEvent({ type: "submit", preventDefault() {} });
    await new Promise((r) => setTimeout(r, 25));

    const genCall = rpcCalls.find(([op]) => op === "generate-image-batch");
    assert.ok(genCall, "Must invoke generate-image-batch");
    assert.equal(genCall[1].prompt, "纳米脂质体跨膜递送示意图");
    assert.equal(genCall[1].aspectRatio, "16:9");
    assert.equal(genCall[1].count, 2);

    root.unmount();
  } finally {
    globalThis.document = prevDoc;
  }
});
