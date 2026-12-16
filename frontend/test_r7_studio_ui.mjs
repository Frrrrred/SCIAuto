import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));

const mockReact = {
  createContext: (init) => ({ Provider: "provider", _currentValue: init }),
  createElement: (type, props, ...children) => ({ type, props: props || {}, children }),
  useReducer: (reducer, init) => [typeof init === "function" ? init() : init, () => {}],
  useState: (init) => [typeof init === "function" ? init() : init, () => {}],
  useRef: (init = null) => ({ current: init }),
  useEffect: () => {},
  useLayoutEffect: () => {},
  useMemo: (fn) => fn(),
  useCallback: (fn) => fn,
  useContext: (ctx) => ctx?._currentValue ?? null,
  Fragment: "Fragment",
};
globalThis.r7StudioReact = mockReact;

function flattenNodes(node) {
  if (!node || typeof node !== "object") return [];
  const kids = Array.isArray(node.children) ? node.children.flat(Infinity) : [];
  return [node, ...kids.flatMap(flattenNodes)];
}

function collectVisibleText(node) {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(collectVisibleText).join(" ");
  if (typeof node === "object") {
    if (typeof node.type === "function") {
      try {
        return collectVisibleText(node.type({ ...(node.props || {}), children: node.children }));
      } catch {
        return collectVisibleText(node.children);
      }
    }
    return collectVisibleText(node.children);
  }
  return "";
}

test("studio-workspace module provides 4 BaseUI tabs, monotonic deep-link routing, responsive split clamp, and digest compaction", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if(specifier==="./sciauto-quota-observation.js")return next("./quota-observation.js", context);
      if (specifier === "./sciauto-subagents.js" && context.parentURL?.includes("studio-workspace.js")) {
        return {url:"data:text/javascript,export const SubagentSwimlanesPanel=()=>null",shortCircuit:true};
      }
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier === "./sciauto-studio-workspace.js") return next("./studio-workspace.js", context);
      if (specifier.startsWith("./") && !specifier.endsWith("studio-workspace.js")) {
        const stub = specifier.includes("jsx-runtime")
          ? "export const n=()=>globalThis.r7StudioReact, t=()=>({});"
          : [
              "export const t='StubRoot', r='StubList', i='StubTrigger', n='StubContent', a='StubValue', o='StubHeader', s='StubTitle', c='StubGroup', l='StubRadio', f='StubSub', m='StubSubTrigger', p='StubSubContent', h='StubMenuTrigger';",
              "export const ResearchDesk='ResearchDesk', ProjectNotebook='ProjectNotebook', NotebookPanel='NotebookPanel', DataFigures='DataFigures', DataFiguresPanel='DataFiguresPanel';",
              "export const AnalysisTool='AnalysisTool', CleanHistory='CleanHistory', FileChangeCard='FileChangeCard', EditFile='EditFile', EditRounds='EditRounds', Replay='Replay', GitPanel='GitPanel', FileTabs='FileTabs', Reply='Reply';",
              "export const useRead=()=>({data:null,error:''});",
              "export default 'DefaultStub';",
            ].join("\n");
        return { url: "data:text/javascript," + encodeURIComponent(stub), shortCircuit: true };
      }
      return next(specifier, context);
    },
  });

  let studio;
  try {
    studio = await import("./ui/studio-workspace.js");
  } finally {
    hooks.deregister();
  }

  assert.deepEqual(
    studio.STUDIO_TABS.map((t) => t.id),
    ["manuscript", "notebook", "figures", "changes"],
  );
  assert.deepEqual(
    studio.STUDIO_TABS.map((t) => t.label),
    ["文稿与文献", "数据与分析", "图件与重绘", "文件与变更"],
  );

  // Monotonic deep-link resolution
  const first = studio.resolveStudioIntent({ kind: "file-change", path: "main.tex" }, 0);
  const second = studio.resolveStudioIntent({ kind: "file-change", path: "main.tex" }, first.seq);
  assert.equal(first.tab, "changes");
  assert.equal(second.tab, "changes");
  assert.ok(second.seq > first.seq, "repeat click on identical card must increment seq");

  assert.equal(studio.resolveStudioIntent({ kind: "tool", toolName: "sciauto_compile_manuscript" }, 2).tab, "manuscript");
  assert.equal(studio.resolveStudioIntent({ kind: "tool", toolName: "sciauto_run_python" }, 3).tab, "notebook");
  assert.equal(studio.resolveStudioIntent({ kind: "figure", figureId: "abc" }, 4).tab, "figures");
  assert.equal(studio.resolveStudioIntent({ kind: "attachment", name: "cohort.sav" }, 5).tab, "notebook");
  assert.equal(studio.resolveStudioIntent({ kind: "attachment", name: "paper.tex" }, 6).tab, "manuscript");

  // Container-aware desktop split vs 480px mobile drawer
  const desktop = studio.clampStudioWidth(46, 1100, 1280);
  assert.equal(desktop.drawer, false);
  assert.ok(desktop.widthPx >= 380 && desktop.widthPx <= Math.round(1100 * 0.64));

  const extreme = studio.clampStudioWidth(95, 1000, 1280);
  assert.equal(extreme.drawer, false);
  assert.ok(extreme.widthPx <= 640);

  const mobile = studio.clampStudioWidth(46, 480, 480);
  assert.equal(mobile.drawer, true);

  // Render StudioWorkspace in mobile drawer mode: must show 返回对话 and zero <dialog>
  const tree = studio.StudioWorkspace({
    open: true,
    activeTab: "manuscript",
    widthPct: 46,
    viewportWidth: 480,
    containerWidth: 480,
    project: { id: "p1", role: "owner", title: "测试工程" },
    session: { id: "c1", project: "p1", messages: [], fileChanges: [] },
    preview: { tabs: [], active: null, open: () => {}, close: () => {}, keep: () => {}, activate: () => {} },
    request: async () => ({}),
    onTabChange: () => {},
    onClose: () => {},
    onWidthChange: () => {},
    onRefresh: async () => {},
  });
  const all = flattenNodes(tree);
  assert.equal(all.some((n) => n.type === "dialog"), false);
  assert.match(collectVisibleText(tree), /返回对话/);

  // Digest compaction helper
  const sha = "a1b2c3d4".repeat(8);
  const badge = studio.CompactSources({
    instructionSources: [{ scope: "project", sha256: sha }],
    skillSources: [{ slug: "nature-writing", scope: "host", version: "local", source: sha }],
    memorySources: [{ filename:"sample",title:"仪器标定规则",version:sha }],
    memorySourceStatus: [{ filename:"sample",injectedVersion:sha,label:"本地标题匹配 · 版本已更新" }],
  });
  const visible = collectVisibleText(badge);
  assert.match(visible,/本地标题匹配 · 版本已更新/);
  assert.equal(visible.includes(sha), false, "64-char SHA-256 must not leak into visible text");
  assert.equal(visible.includes("a1b2c3d4"), true, "8-char short digest badge should be shown");
});

test("home.js uploadValues supports legacy sync text mode AND stages >64 KiB / binary files up to 16 MiB via stage-attachment", async () => {
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if(specifier==="./sciauto-quota-observation.js")return next("./quota-observation.js", context);
      if (specifier === "./sciauto-subagents.js" && context.parentURL?.includes("studio-workspace.js")) {
        return {url:"data:text/javascript,export const SubagentSwimlanesPanel=()=>null",shortCircuit:true};
      }
      if (!context.parentURL?.endsWith("/ui/home.js")) return next(specifier, context);
      const stub = specifier.includes("jsx-runtime")
        ? "export const n=()=>globalThis.r7StudioReact;"
        : "export const t='root', h='trigger', r='body', a='item', c='group', l='radio', HomeMenus='menus', Editor='editor', Suggestions='suggestions', commands=[], taskIcon='icon', ContextStrip='strip', MemberPicker='picker', SessionMenu='session-menu';";
      return { url: "data:text/javascript," + encodeURIComponent(stub), shortCircuit: true };
    },
  });

  let homeMod;
  try {
    homeMod = await import("./ui/home.js");
  } finally {
    hooks.deregister();
  }

  // 1. Legacy call without options still works for small UTF-8 files
  const smallText = new TextEncoder().encode("x,y\n1,2\n");
  const legacyFile = {
    name: "mini.csv",
    size: smallText.byteLength,
    type: "text/csv",
    arrayBuffer: async () => smallText.buffer,
  };
  const legacyOut = await homeMod.uploadValues([legacyFile]);
  assert.deepEqual(legacyOut, [{ name: "mini.csv", text: "x,y\n1,2\n" }]);

  // 2. Multimodal / >64 KiB staging via /local/stage-attachment + auto ensure-project
  const stagedCalls = [];
  const fakeRequest = async (action, payload) => {
    stagedCalls.push([action, payload]);
    if (action === "ensure-project") return { id: "proj-default", title: "默认科研工程" };
    if (action === "stage-attachment") {
      assert.deepEqual(Object.keys(payload).sort(), ["encoded", "name", "project"]);
      const raw = Buffer.from(payload.encoded, "base64");
      return {
        project: payload.project,
        attachment: {
          name: payload.name,
          stagedPath: "uploads/" + payload.name,
          stagedReceipt: "b".repeat(48),
          size: raw.length,
          sha256: "0".repeat(64),
          kind: payload.name.endsWith(".pdf") ? "pdf" : "csv",
          text: `[已上传附件 ${payload.name} (${raw.length} B)]`,
        },
      };
    }
    throw new Error("unexpected route " + action);
  };

  // 100 KiB CSV (exercises chunked base64 without RangeError) + binary PDF with NUL byte
  const bigCsvBytes = Buffer.alloc(100 * 1024, "a");
  const pdfBytes = Buffer.from("%PDF-1.7\n\0binary-stream-payload\n%%EOF", "latin1");
  const bigCsv = {
    name: "large_dataset.csv",
    size: bigCsvBytes.length,
    type: "text/csv",
    arrayBuffer: async () => bigCsvBytes.buffer.slice(bigCsvBytes.byteOffset, bigCsvBytes.byteOffset + bigCsvBytes.byteLength),
  };
  const pdfFile = {
    name: "manuscript.pdf",
    size: pdfBytes.length,
    type: "application/pdf",
    arrayBuffer: async () => pdfBytes.buffer.slice(pdfBytes.byteOffset, pdfBytes.byteOffset + pdfBytes.byteLength),
  };

  const staged = await homeMod.uploadValues([bigCsv, pdfFile], { request: fakeRequest, project: "" });
  assert.equal(staged.length, 2);
  assert.equal(staged[0].stagedPath, "uploads/large_dataset.csv");
  const body = homeMod.bodyFor({files: staged, skills: {}, target: "proj-default"}, "summarize");
  assert.equal(body.files[0].stagedReceipt, "b".repeat(48));
  assert.equal(body.files[0].sha256, "0".repeat(64));
  assert.equal(stagedCalls[0][0], "ensure-project");
  assert.equal(stagedCalls[1][0], "stage-attachment");
  assert.equal(stagedCalls[1][1].project, "proj-default");
  assert.equal(Buffer.from(stagedCalls[1][1].encoded, "base64").length, 100 * 1024);
  assert.equal(Buffer.from(stagedCalls[2][1].encoded, "base64").equals(pdfBytes), true);

  // 3. Rejects > 16 MiB before calling stage-attachment
  const tooLarge = {
    name: "huge.bin",
    size: 16 * 1024 * 1024 + 1,
    type: "application/octet-stream",
    arrayBuffer: async () => new ArrayBuffer(8),
  };
  await assert.rejects(
    () => homeMod.uploadValues([tooLarge], { request: fakeRequest, project: "proj-default" }),
    /16\s*MiB|超过/,
  );
});

test("Phase 4 UI modules satisfy embedded Studio, SessionMenu unlock, BaseUI Select/Dialog, and declutter contracts", () => {
  const readUI = (name) => fs.readFileSync(path.join(HERE, "ui", name), "utf8");

  const appSrc = readUI("app.js");
  assert.match(appSrc, /sciauto-studio-workspace\.js/, "app.js must integrate StudioWorkspace");
  assert.equal(appSrc.includes('["mine","我的"]'), false, "obsolete team '我的' filter must be removed");
  assert.match(appSrc, /data-sciauto-hosts-view/, "app.js must tag /hosts FeatureView container");

  const homeSrc = readUI("home.js");
  const convSrc = readUI("conversation.js");
  assert.match(homeSrc, /f\.ticket\?f:/, "home.js must preserve full f.ticket (including stamp) for member attachments");
  assert.match(convSrc, /f\.ticket\s*\?\s*f\s*:/, "conversation.js must preserve full f.ticket (including stamp) for member attachments");
  assert.match(convSrc, /import\s+\*\s+as\s+\w+\s+from\s+"\.\/sciauto-agent-instructions\.js"/, "conversation.js must use namespace import for test_chat_controls.mjs compatibility");

  const themeCss = readUI("sciauto-theme.css");
  assert.match(themeCss, /\[data-sciauto-hosts-view="true"\]\s+section:not\(\[class\]\)/, "sciauto-theme.css C8 rule must be scoped to /hosts view");

  const menuSrc = readUI("session-menu.in.js");
  assert.equal(menuSrc.includes('["delegate","主从",true]'), false, "delegate mode must be unlocked in SessionMenu");
  assert.match(menuSrc, /科研（多轮工具）/);
  assert.match(menuSrc, /compact|压缩上下文/);

  for (const modName of ["research.js", "notebook.js", "data-figures.js"]) {
    const src = readUI(modName);
    assert.match(src, /embedded/, `${modName} must support embedded inline Studio rendering`);
  }

  const imagesSrc = readUI("images.in.js");
  const vectorsSrc = readUI("vectors.in.js");
  assert.match(imagesSrc, /StudioSelect/, "images.in.js must use unified StudioSelect instead of raw <select>");
  assert.doesNotMatch(imagesSrc, /select-D0WNNTAV\.js/, "images.in.js must retire legacy select-D0WNNTAV.js mixing");
  assert.equal(/h\("select"/.test(imagesSrc), false, "images.in.js must not render raw <select> controls");
  assert.match(imagesSrc, /image-provider.*fields:/s, "images.in.js must wire /local/image-provider with exact fields key");
  assert.match(imagesSrc, /ensure-project|ensureDefaultProjectOnce/, "images.in.js must auto-ensure default project when empty");
  assert.match(vectorsSrc, /大模型|SVG/, "vectors.in.js must guide natural-language LLM SVG generation");

  const assetsPy = fs.readFileSync(path.join(HERE, "legacy_assets.py"), "utf8");
  assert.match(assetsPy, /sciauto-studio-workspace\.js/, "local_assets.py must bundle sciauto-studio-workspace.js");
});
