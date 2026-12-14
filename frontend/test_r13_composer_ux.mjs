import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { registerHooks } from "node:module";

const HERE = path.dirname(fileURLToPath(import.meta.url));

function createReactStub(stateOverrides = {}) {
  let slot = 0;
  return {
    reset() {
      slot = 0;
    },
    createContext: () => ({ Provider: "Provider" }),
    createElement(type, props, ...children) {
      const flat = children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false);
      return { type, props: props || {}, children: flat };
    },
    Fragment: "Fragment",
    useState(init) {
      const idx = slot++;
      const initial = idx in stateOverrides ? stateOverrides[idx] : typeof init === "function" ? init() : init;
      return [initial, () => {}];
    },
    useReducer(_fn, init) {
      return [init, () => {}];
    },
    useRef(v) {
      return { current: v ?? null };
    },
    useEffect() {},
    useMemo(fn) {
      return fn();
    },
    useCallback(fn) {
      return fn;
    },
  };
}

function expandVdom(node, acc = []) {
  if (!node || typeof node !== "object") return acc;
  if (Array.isArray(node)) {
    for (const item of node) expandVdom(item, acc);
    return acc;
  }
  acc.push(node);
  if (typeof node.type === "function") {
    try {
      const rendered = node.type({ ...(node.props || {}), children: node.children });
      expandVdom(rendered, acc);
    } catch {
      // External stubbed components
    }
  }
  if (Array.isArray(node.children)) {
    for (const child of node.children) expandVdom(child, acc);
  }
  return acc;
}

test("R13 P1: ChatComposer removes permanent top telemetry/reviewer bar and integrates footer guardrail & context micro-ring triggers", async () => {
  const reactStub = createReactStub();
  globalThis.r13P1React = reactStub;

  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier === "./sciauto-chat-state.js") return next("./chat-state.mjs", context);
      if (specifier === "./sciauto-context-meter.js") return next("./context-meter.js", context);
      if (specifier === "./sciauto-tool-permissions.js") return next("./tool-permissions.in.js", context);
      if (specifier === "./sciauto-icons.js") return next("./icons.js", context);
      if (specifier.includes("jsx-runtime")) {
        return {
          url: "data:text/javascript,export const n=()=>globalThis.r13P1React,t=()=>({jsx:globalThis.r13P1React.createElement,jsxs:globalThis.r13P1React.createElement});",
          shortCircuit: true,
        };
      }
      const stub =
        "export const t='ButtonStub',n='TipBody',h='Trigger',r='Content',c='Group',l='Radio',i='Markdown',EditorField='EditorField',AttachmentChips='AttachmentChips',NativeFiles='NativeFiles',AddMenu='AddMenu',HomeMenus='HomeMenus',uploadValues=()=>[],fileDrop=()=>{},useSkills=()=>[],selectedSkills=()=>[],MemberPicker='MemberPicker',SessionMenu='SessionMenu',clusterPrompt=d=>d;";
      return { url: "data:text/javascript," + encodeURIComponent(stub), shortCircuit: true };
    },
  });

  let convMod, meterMod, permsMod;
  try {
    convMod = await import("./ui/conversation.js");
    meterMod = await import("./ui/context-meter.js");
    permsMod = await import("./ui/tool-permissions.in.js");
  } finally {
    hooks.deregister();
  }

  assert.equal(typeof meterMod.ContextMicroRing, "function", "context-meter.js must export ContextMicroRing");
  assert.equal(typeof permsMod.PermissionPopoverTrigger, "function", "tool-permissions.in.js must export PermissionPopoverTrigger");

  reactStub.reset();
  const tree = convMod.ChatComposer({
    initial: {
      project: "proj-1",
      id: "chat-1",
      messages: [],
      telemetry: { rounds: 0, totalTokens: 0, inputTokens: 0, outputTokens: 0 },
      toolPermissions: { tools: { terminal: "科研终端" }, policies: {}, calls: [] },
    },
    project: { id: "proj-1", role: "owner" },
    reader: false,
    request: async () => ({}),
    draft: "",
    onDraft: () => {},
  });

  const allNodes = expandVdom(tree);
  // 1) Must NOT render the old external data-r8-telemetry-bar box above <form>
  const legacyTopBar = allNodes.find((n) => n.props?.["data-r8-telemetry-bar"] === "true");
  assert.equal(legacyTopBar, undefined, "External data-r8-telemetry-bar above composer must be removed");

  // 2) Inside <form>, bottom toolbar merges permissionControl into consolidated SessionMenu and mounts ContextMicroRing
  const formNode = allNodes.find((n) => n.type === "form");
  assert.ok(formNode, "ChatComposer must render <form>");
  const formDescendants = expandVdom(formNode);
  assert.equal(
    formDescendants.some((n) => n.props?.["data-composer-guardrail-trigger"] === "true"),
    false,
    "Outer duplicate guardrail pill must be merged into SessionMenu",
  );
  const sessionMenuNode = formDescendants.find((n) => n.type === "SessionMenu");
  assert.ok(sessionMenuNode?.props?.permissionControl, "SessionMenu must receive consolidated permissionControl descriptor");
  assert.equal(typeof sessionMenuNode.props.permissionControl.onSelectPreset, "function");
  assert.equal(typeof sessionMenuNode.props.permissionControl.onOpenDetails, "function");
  assert.equal(
    formDescendants.some((n) => n.props?.["data-context-micro-ring"] === "true"),
    true,
    "Composer footer must contain 18px ContextMicroRing trigger",
  );
});

test("R13 P1: ContextMicroRing stays quiet when idle (<65%), shows % badge under high pressure (>=70%), and SessionMenu wires reviewer pairing submenu", async () => {
  const sessionMenuSrc = fs.readFileSync(path.join(HERE, "ui/session-menu.in.js"), "utf8");
  assert.match(sessionMenuSrc, /评审配对/, "SessionMenu must integrate independent reviewer pairing submenu");

  const themeCss = fs.readFileSync(path.join(HERE, "ui/sciauto-theme.css"), "utf8");
  assert.match(themeCss, /data-composer-relocated/, "sciauto-theme.css must hide relocated legacy permission details above composer");
  assert.match(themeCss, /\.sciauto-popover-panel\s*\{[\s\S]*?width:\s*min\(/, "sciauto-theme.css must set explicit width on .sciauto-popover-panel to prevent min-content collapse");

  const reactStub = createReactStub();
  globalThis.r13P1React2 = reactStub;
  const hooks = registerHooks({
    resolve(specifier, context, next) {
      if (!context.parentURL?.includes("/ui/")) return next(specifier, context);
      if (specifier === "./sciauto-chat-state.js") return next("./chat-state.mjs", context);
      if (specifier === "./sciauto-icons.js") return next("./icons.js", context);
      if (specifier.includes("jsx-runtime")) {
        return {
          url: "data:text/javascript,export const n=()=>globalThis.r13P1React2,t=()=>({jsx:globalThis.r13P1React2.createElement,jsxs:globalThis.r13P1React2.createElement});",
          shortCircuit: true,
        };
      }
      return { url: "data:text/javascript,export const t='ButtonStub';", shortCircuit: true };
    },
  });

  let meterMod, permsMod;
  try {
    meterMod = await import("./ui/context-meter.js?case2");
    permsMod = await import("./ui/tool-permissions.in.js?case2");
  } finally {
    hooks.deregister();
  }

  // Idle ring (<65%): no text % badge
  reactStub.reset();
  const quietRing = expandVdom(
    meterMod.ContextMicroRing({
      project: "p1",
      chatId: "c1",
      messages: [],
      telemetry: { rounds: 0, totalTokens: 0 },
      telemetrySummary: "本进程尚未观测到会话 Token 用量",
      windowLabel: "200k",
    }),
  );
  assert.equal(quietRing.some((n) => n.type === "span" && String(n.children?.[0] || "").endsWith("%")), false);

  // High pressure ring (>=70%): displays % badge
  reactStub.reset();
  const hotRing = expandVdom(
    meterMod.ContextMicroRing({
      project: "p1",
      chatId: "c1",
      messages: [{content:"x".repeat(576000)}],
      telemetry: { rounds: 1, inputReportedRounds: 1, inputTokens: 160000, totalTokens: 165000 },
      telemetrySummary: "本进程已报告 Token 合计 165000",
      windowLabel: "200k",
    }),
  );
  assert.equal(
    hotRing.some((n) => n.type === "span" && String(n.children?.[0] || "") === "80%"),
    true,
    "High utilization (>=65%) must show numeric percentage next to micro-ring",
  );

  // Inline-only ToolPermissions returns null when idle
  reactStub.reset();
  const idleInline = permsMod.ToolPermissions({
    session: { project: "p1", id: "c1", toolPermissions: { tools: { terminal: "科研终端" }, policies: {}, calls: [] } },
    writable: true,
    inlineOnly: true,
  });
  assert.equal(idleInline, null, "inlineOnly ToolPermissions must render nothing when no pending or active grant exists");
});
