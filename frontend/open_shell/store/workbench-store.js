// Clean-room external domain store, layout persistence & context pressure calculator for SCIAuto Open Workbench.

import { matchesConnector } from "../api/turn-connector.js";
const LAYOUT_STORAGE_KEY = "sciauto.open.layout.v1";
const LAYOUT_KEYS = ["leftCollapsed", "rightCollapsed", "rightWidthPx", "termHeight"];

function readSavedLayout() {
  try {
    const storage = typeof window !== "undefined" ? window.localStorage : null;
    if (!storage || typeof storage.getItem !== "function") return {};
    const raw = storage.getItem(LAYOUT_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return {};
    const out = {};
    if (typeof parsed.leftCollapsed === "boolean") out.leftCollapsed = parsed.leftCollapsed;
    if (typeof parsed.rightCollapsed === "boolean") out.rightCollapsed = parsed.rightCollapsed;
    if (Number.isFinite(parsed.rightWidthPx)) out.rightWidthPx = Math.max(280, Math.min(860, Math.round(parsed.rightWidthPx)));
    if (Number.isFinite(parsed.termHeight)) out.termHeight = Math.max(160, Math.min(540, Math.round(parsed.termHeight)));
    return out;
  } catch {
    return {};
  }
}

function writeSavedLayout(state) {
  try {
    const storage = typeof window !== "undefined" ? window.localStorage : null;
    if (!storage || typeof storage.setItem !== "function") return;
    const payload = {
      leftCollapsed: Boolean(state.leftCollapsed),
      rightCollapsed: Boolean(state.rightCollapsed),
      rightWidthPx: Number(state.rightWidthPx) || 336,
      termHeight: Number(state.termHeight) || 240,
    };
    storage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify(payload));
  } catch {
    // Ignore storage quota or sandbox errors
  }
}

export function computeContextBreakdown(session) {
  const cp = session?.contextPressure || session?.telemetry?.contextPressure || {};
  const sample = session?.contextSample || {};
  const breakdown = cp.breakdown || cp.segments || session?.contextBreakdown || null;
  const totalTokens = cp.totalTokens ?? sample.totalEstimatedTokens ?? sample.totalTokens ?? null;
  const capacity = cp.windowTokens ?? sample.modelWindow ?? sample.windowTokens;
  const windowTokens = capacity > 0 ? capacity : null;
  const utilization = cp.utilization ?? (Number.isFinite(sample.utilizationPct) ? sample.utilizationPct / 100 : null);
  const segments =
    breakdown ||
    sample.breakdown ||
    Object.fromEntries(Object.entries(sample.segments || {}).map(([name, part]) => [name, part.tokens]));
  return { utilization, totalTokens, windowTokens, segments };
}

// Overlay drawers never replace the user's saved desktop split.
function drawerPatch(state, patch) {
  if (patch.compact === state.compact) return patch;
  if (patch.compact === false) {
    return {...patch, ...state.desktopPanels, desktopPanels:null};
  }
  if (patch.compact === true) {
    const {leftCollapsed,rightCollapsed}=state;
    return {...patch,desktopPanels:{leftCollapsed,rightCollapsed},leftCollapsed:true,rightCollapsed:true};
  }
  if (!state.compact) return patch;
  if (patch.cmdPaletteOpen || patch.routeState) return {...patch,leftCollapsed:true,rightCollapsed:true};
  if (patch.rightCollapsed === false) return {...patch,leftCollapsed:true};
  if (patch.leftCollapsed === false) return {...patch,rightCollapsed:true};
  return patch;
}

export function createWorkbenchStore(initialSnapshot = null, initialRoute = null) {
  const persisted = initialSnapshot ? {} : readSavedLayout();
  // Embedded snapshots may carry only the active project. An explicitly empty
  // inventory, in contrast, is authoritative after an archive or removal.
  const project = initialSnapshot?.activeProject;
  const embedded = project?.id && !project.archived && !project.personal ? [project] : [];
  let state = {
    theme: "dark",
    themeVer: null,
    routeState: initialRoute || {
      surface: "/",
      subSection: "",
      projectId: initialSnapshot?.activeProject?.id || "",
      chatId: initialSnapshot?.session?.id || "",
    },
    projects: initialSnapshot?.projects ?? embedded,
    activeProject: initialSnapshot?.activeProject || null,
    session: initialSnapshot?.session || null,
    railSnap: initialSnapshot?.rail || null,
    attentionQueue: initialSnapshot?.attentionQueue || { totalCount: 0, items: [] },
    catalog: initialSnapshot?.catalog || { version: "", items: [] },
    watermarks: initialSnapshot?.watermarks || null,
    sealedPaths: initialSnapshot?.sealedPaths || [],
    rightTab: "context",
    compact:false,
    rightWidthPx: persisted.rightWidthPx ?? 336,
    leftCollapsed: persisted.leftCollapsed ?? false,
    rightCollapsed: persisted.rightCollapsed ?? true,
    chatFilter: "all",
    chatSearch: "",
    permPreset: initialSnapshot?.session?.toolPermissions?.preset || "inherit",
    inboxCount: null,
    inboxCoverage: null,
    homeModel: initialSnapshot?.session?.model || "",
    effortSelection: null,
    agentMode: initialSnapshot?.session?.options?.mode === "plan" ? "plan" : "single",
    reviewerSelection: null,
    connectorSelection: null,
    teamSelection: null,
    sendingKeys: [],
    stagingBatches: [],
    errorBanner: "",
    noticeBanner: null,
    sideChatOpen: false,
    sideChatSeed: "",
    sideChatContextFile: "",
    procModalOpen: false,
    procSummary: { totalActive: 0, safeMode: false },
    cmdPaletteOpen: false,
    manuscriptVerified: false,
    termOpen: false,
    termHeight: persisted.termHeight ?? 240,
    tourOpen: false,
    tourStep: 0,
    tourSpotlight: "",
  };
  const listeners = new Set();

  return {
    getSnapshot() {
      return state;
    },
    patch(partialOrUpdater) {
      const input = typeof partialOrUpdater === "function" ? partialOrUpdater(state) : partialOrUpdater;
      if (!input || typeof input !== "object") return;
      let nextPatch = drawerPatch(state,input);
      const route=nextPatch.routeState, team=state.teamSelection;
      const connector=state.connectorSelection;
      if (connector && (!matchesConnector({...state,...nextPatch},connector) ||
          (route && (route.surface!=="/" || route.projectId!==connector.project || (route.chatId||"")!==connector.chat))))
        nextPatch={...nextPatch,connectorSelection:null};
      if (route && team?.mode==="adaptive" && (route.projectId!==team.project || (route.chatId||"")!==team.chat))
        nextPatch={...nextPatch,teamSelection:null};
      let changed = false;
      let layoutTouched = false;
      for (const [k, v] of Object.entries(nextPatch)) {
        if (!Object.is(state[k], v)) {
          changed = true;
          if (LAYOUT_KEYS.includes(k)) layoutTouched = true;
        }
      }
      if (!changed) return;
      state = { ...state, ...nextPatch };
      if (!initialSnapshot && layoutTouched && !state.compact && !("compact" in input)) writeSavedLayout(state);
      for (const fn of listeners) fn();
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
