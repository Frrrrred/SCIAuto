// Clean-Room MIT Open-Source Research Workbench Orchestrator for SCIAuto
import { n as react, createRoot, renderToHtml } from "./sciauto-jsx-runtime.js";
import { ErrorBoundary } from "./components/error-boundary.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { LiveMemoryCard } from "./sciauto-context-rail-ext.js";
import { SideChatDrawer } from "./sciauto-side-chat.js";
import { ProcessMonitorModal } from "./sciauto-process-monitor.js";
import { TerminalDrawer } from "./sciauto-terminal-drawer.js";
import * as eventStreamMod from "./sciauto-event-stream.js";
import { useProjectDownloads } from "./components/project-downloads.js";
import { bootstrapWindowAuth, rpcRequest, makeIntent, stageAttachments, createScopedRpcClient } from "./api/rpc-client.js";
import { createWorkbenchLoader } from "./api/workbench-loader.js";
import { chooseComposerModel, createConversation, changePermissionPreset, dispatchWorkbenchPrompt, openRewind, requiresModelCatalog, readOnlyPrompt, sendModel, supportsModelEffort, saveSessionOptions } from "./api/turn-submit.js";
import { createCoalescedSseSync } from "./api/sse-sync.js";
import { createWorkbenchStore, computeContextBreakdown } from "./store/workbench-store.js";
import { createDraftStore, draftKey } from "./store/draft-store.js";
import { PRIMARY_WORKSPACES, RIGHT_TABS, parseRoute, currentRoute, navigateTo, navigateWorkspace } from "./router/spa-router.js";
import { AccessibleTabs } from "./components/tabs.js";
import { SplitResizer } from "./components/split-resizer.js";
import { DrawerBackdrop, LeftNavigationRail, TopResearchHeader, ResearchComposerDock, RightContextualDock, WorkbenchNotices } from "./components/shell-chrome.js";
import { OverviewStepsChecklist, SplitLatexPaperStudio, SplitFigureStudio, SplitNotebookStudio, SplitTerminalStudio } from "./components/split-workbench.js";
import { CommandPaletteModal, runQuickAction } from "./components/command-palette.js";
import { FIRST_TASK_SAMPLE, IllustratedStarterDeck } from "./components/visual-graphics.js";
import { TutorialGuideModal, guideActions, useTourSpotlight } from "./components/tutorial-guide.js";
import { CriticalNodeStrip } from "./gates/critical-node-strip.js";
import { ConversationWorkspace, ContextInsightPanel, ProjectFilesInspector } from "./workspaces/conversation-workspace.js";
import { LabWorkflowWorkspace } from "./workspaces/lab-workspace.js";
import { ManuscriptAndLiteratureWorkspace } from "./workspaces/manuscript-workspace.js";
import { CapabilitiesAndSettingsWorkspace, createSettingsView, HypothesisThoughtTreeCard, useTaskEnvironment } from "./workspaces/settings-workspace.js";
import { ImagesAndVectorsWorkspace } from "./workspaces/images-workspace.js";
import { HostsAndComputeWorkspace } from "./workspaces/hosts-workspace.js";
import { AgentsCollaborationWorkspace } from "./workspaces/agents-workspace.js";
import { SkillsDirectoryWorkspace } from "./workspaces/skills-workspace.js";
import { MissionAutomationsWorkspace } from "./workspaces/mission-automations-workspace.js";
import { OpenContextFourCardRail } from "../ui/live-execution-hud.js";
import { extractTurnArtifacts, ClaudeArtifactStudio } from "../ui/generative-artifacts.js";
import { mountStudioTooltipSystem } from "../ui/studio-primitives.js";

const React = react(), h = React.createElement;
const subscribeEvents = eventStreamMod.subscribeEvents || (() => () => {});
export const SURFACE_TABS = [["/", "对话"], ["/lab", "工作流"], ["/manuscript", "文稿"], ["/settings", "设置"], ["/skills", "技能"], ["/agents", "智能体"], ["/hosts", "主机"], ["/images", "图表"]];
const isVisibleProject = (p) => p && !p.personal && !String(p.title || "").startsWith(".personal-");
export { PRIMARY_WORKSPACES, rpcRequest };

export function OpenWorkbenchApp({ initialSnapshot = null, customRequest = null }) {
  const req = customRequest || rpcRequest;
  const rpcClient = React.useMemo(() => createScopedRpcClient(req), [req]);
  const store = React.useMemo(
    () => createWorkbenchStore(initialSnapshot, typeof window !== "undefined" ? currentRoute() : null),
    [initialSnapshot],
  );
  const draftStore = React.useMemo(() => createDraftStore(), []);
  const delegationDrafts = React.useMemo(() => new Map(), [store]);
  const state = React.useSyncExternalStore(store.subscribe, store.getSnapshot);
  React.useSyncExternalStore(draftStore.subscribe, draftStore.getSnapshot);

  const [bootstrapDismissed, setBootstrapDismissed] = React.useState({});
  const [opening, setOpening] = React.useState(!initialSnapshot);
  const [mentionHits, setMentionHits] = React.useState([]);
  const [attachmentsByChat, setAttachmentsByChat] = React.useState({});
  const [selection, selectArtifact] = React.useState(null);
  const { inboxCount } = state;
  const {
    theme, themeVer, routeState, projects, activeProject, session, railSnap, attentionQueue, catalog, watermarks,
    sealedPaths, rightTab, rightWidthPx, leftCollapsed, rightCollapsed, chatFilter, chatSearch, permPreset, homeModel, effortLevel, agentMode, reviewerModel,
    sideChatOpen, sideChatSeed, sideChatContextFile, procModalOpen, procSummary, cmdPaletteOpen,
    manuscriptVerified, termOpen, termHeight, tourOpen, tourStep, tourSpotlight,
  } = state;
  const triggerSpotlight = useTourSpotlight(store, tourSpotlight, routeState.surface);

  const loader = React.useMemo(() => createWorkbenchLoader(rpcClient, store, draftStore), [rpcClient, store, draftStore]);
  const curPid = activeProject?.id || "", curCid = session?.id || "";
  const downloads=useProjectDownloads(curPid,req,null,store,activeProject?.role);
  const hideDownloads=["/manuscript","/images"].includes(routeState.surface)
    || (routeState.surface==="/hosts" && routeState.subSection!=="ssh");
  const {settingsView,fileView} = React.useMemo(() => ({settingsView:createSettingsView(),fileView:{path:""}}),[store,req,curPid]);
  const editorPid = loader.draftProjectId, editorCid = loader.draftChatId;
  const attachmentKey = draftKey(editorPid, editorCid);
  const views = React.useMemo(()=>({images:{},hosts:{},lab:{},editor:{}}), [store,req,attachmentKey,activeProject?.role]);
  const sending = state.sendingKeys.includes(attachmentKey);
  const activeArtifact = selection?.scope === attachmentKey ? selection.item : null;
  const setActiveArtifact = item => selectArtifact({scope:attachmentKey, item});
  const { files: stagedFiles = [], folder: stagedFolder = null } = attachmentsByChat[attachmentKey] || {};
  function setStagedFiles(update, folder) {
    setAttachmentsByChat((prev) => {
      const entry = prev[attachmentKey], files = update(entry?.files || []), next = { ...prev };
      if (files.length) next[attachmentKey] = { files, folder: folder === undefined ? entry?.folder : folder };
      else delete next[attachmentKey];
      return next;
    });
  }
  const draft = draftStore.getDraft(editorPid, editorCid);
  const setDraft = React.useCallback((nextVal) => draftStore.setDraft(editorPid, editorCid, nextVal), [draftStore, editorPid, editorCid]);
  const liveRef = React.useRef({ pid: curPid, cid: curCid });
  liveRef.current = { pid: curPid, cid: curCid };

  const applyThemeDom = React.useCallback((nextTheme) => {
    store.patch({ theme: nextTheme });
    if (typeof document !== "undefined") document.documentElement.classList.toggle("dark", nextTheme === "dark");
    if (typeof window !== "undefined") window.sciautoDesktop?.setThemeSource?.(nextTheme);
  }, [store]);

  const { loadSession, loadRail, loadOverview } = loader;
  const view = loader.current;
  const ownsSelection = () => loader.current === view && (!view || loader.matches(curPid, curCid));
  const canUseCatalog = () => ownsSelection() && Boolean(catalog?.version) && store.getSnapshot().catalog === catalog;
  const canSendModel = () => !store.getSnapshot().switchingModel && canUseCatalog() && Boolean(sendModel(session, catalog, homeModel));
  function navigateProject(pid, cid = "", sessionOnly = false) {
    const path = "/project/" + pid + (cid ? "/chat/" + cid : "");
    if (initialSnapshot) store.patch({ routeState: { surface: "/", subSection: "", projectId: pid, chatId: cid } });
    if (navigateTo(path, sessionOnly)) return loader.pending;
    if (!initialSnapshot) return loader.open(pid, cid, sessionOnly);
  }
  function followProject(pid, cid = "") {
    if (store.getSnapshot().routeState === routeState && ownsSelection()) return navigateProject(pid, cid);
  }
  function openWorkflow(projectId,chatId,workflowId) {
    const target={projectId,chatId,workflowId};
    if (!initialSnapshot && navigateTo("/lab",true,{sciautoSelection:target})) return;
    store.patch({routeState:{...parseRoute("/lab"),...target}});
    if (projectId!==curPid || chatId!==curCid) return loader.open(projectId,chatId,true);
  }

  React.useEffect(() => {
    if (!curPid || initialSnapshot) return;
    let active = true;
    req("lab-resources", { project: curPid, op: "r18-front", args: { action: "watermarks" } }).then((policy) => {
      if (active && store.getSnapshot().activeProject?.id === curPid) store.patch({ watermarks: policy, watermarksProject: curPid });
    }).catch(() => {});
    loadOverview(curPid);
    return () => { active = false; };
  }, [curPid, initialSnapshot, req, store, loadOverview]);

  React.useEffect(() => {
    if (initialSnapshot) return;
    let mounted = true;
    applyThemeDom("dark");
    (async () => {
      try {
        const [app, rawList] = await Promise.all([
          req("appearance", {}).catch(() => ({ theme: "dark", version: null })),
          req("projects", {}),
        ]);
        if (!mounted) return;
        applyThemeDom(app?.theme === "light" ? "light" : "dark");
        store.patch({ themeVer: app?.version ?? null });
        let list = Array.isArray(rawList) ? rawList.filter(isVisibleProject) : [];
        if (!list.length) {
          const defProj = await req("ensure-project", {});
          list = defProj ? [defProj] : [];
        }
        if (!mounted) return;
        store.patch({ projects: list });
        const cur = store.getSnapshot().routeState;
        const target = list.find(p => p.id === cur.projectId);
        const targetPid = target?.id || list[0]?.id;
        if (targetPid && !loader.current) await loader.open(targetPid, target ? cur.chatId : "");
      } catch (err) {
        if (mounted) store.patch({ errorBanner: err?.message || "初始化工作台失败" });
      } finally {
        if (mounted) setOpening(false);
      }
    })();

    const onPop = (ev) => {
      const next = currentRoute();
      store.patch({ routeState: next });
      if (next.surface !== "/" && loader.matches(next.projectId, next.chatId)) return;
      if (next.projectId) loader.open(next.projectId, next.chatId, ev?.state?.sessionOnly === true);
    };
    const onCtxUpdate = () => liveRef.current.pid && loadRail(liveRef.current.pid, liveRef.current.cid), onModelsChanged = () => loader.retryCatalog();
    const onKey = (e) => {
      if (e.isComposing || e.defaultPrevented) return;
      if (e.ctrlKey && e.key === "`") { e.preventDefault(); store.patch((s) => ({ termOpen: !s.termOpen })); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); store.patch((s) => ({ cmdPaletteOpen: !s.cmdPaletteOpen, tourOpen: false })); }
      else if ((e.ctrlKey || e.metaKey) && e.key === ",") { e.preventDefault(); desktopActRef.current?.("preferences"); }
    };
    const onDesktopShortcut = (ev) => desktopActRef.current?.(ev?.detail?.action, ev?.detail);
    const unmountTips = typeof window !== "undefined" ? mountStudioTooltipSystem() : null;
    if (typeof window !== "undefined") {
      window.addEventListener("popstate", onPop);
      window.addEventListener("sciauto-context-updated", onCtxUpdate);
      window.addEventListener("sciauto-models-changed", onModelsChanged);
      window.addEventListener("keydown", onKey);
      window.addEventListener("sciauto-desktop-shortcut", onDesktopShortcut);
    }
    return () => {
      mounted = false;
      unmountTips?.();
      loader.dispose();
      if (typeof window !== "undefined") {
        window.removeEventListener("popstate", onPop);
        window.removeEventListener("sciauto-context-updated", onCtxUpdate);
        window.removeEventListener("sciauto-models-changed", onModelsChanged);
        window.removeEventListener("keydown", onKey);
        window.removeEventListener("sciauto-desktop-shortcut", onDesktopShortcut);
      }
    };
  }, []);

  React.useEffect(() => {
    if (initialSnapshot || !curPid) return;
    const coalescer = createCoalescedSseSync(({ events, topics }) => {
      if (!loader.matches(curPid, curCid)) return;
      const handoffEv = events.find((ev) => (ev?.topic === "handoff" || ev?.topic === "session-handoff") && (!ev.chat || ev.chat === curCid));
      const nextCid = handoffEv?.payload?.targetChat || handoffEv?.payload?.nextChatId;
      if (handoffEv && nextCid) return navigateProject(curPid, nextCid);
      if (topics.size === 1 && topics.has("rail") && events.every(ev => ev.chat)) return loadRail(curPid, curCid);
      if (!curCid) return loader.open(curPid);
      return Promise.all([loadOverview(curPid), loadSession(curPid, curCid)]);
    });
    const unsub = subscribeEvents({ project: curPid, chat: curCid }, (ev) => coalescer.push(ev));
    return () => { coalescer.dispose(); unsub?.(); };
  }, [curPid, curCid]);

  React.useEffect(() => {
    if (initialSnapshot || !curPid) return;
    const m = draft.match(/(?:^|\s)@([a-zA-Z0-9_./:-]{0,32})$/);
    if (!m) { if (mentionHits.length) setMentionHits([]); return; }
    const [scopePrefix, subQuery] = m[1].includes(":") ? m[1].split(":", 2) : ["", m[1]];
    rpcClient.scopedRequest("mentions", "lab-resources", { project: curPid, op: "r16-mentions", args: { chat: curCid, scope: scopePrefix || null, query: subQuery, limit: 8 } })
      .then(({ stale, data }) => !stale && setMentionHits(Array.isArray(data?.items) ? data.items : []))
      .catch(() => setMentionHits([]));
    return () => rpcClient.abortScope("mentions");
  }, [draft, curPid, curCid]);

  async function stageFileBatch(fileList = []) {
    if (!curPid || !fileList.length || !writable) return;
    const {uploaded,failed}=await stageAttachments(req,curPid,fileList);
    if (failed.length && ownsSelection()) store.patch({errorBanner:"以下附件未确认，请核对后补传 "+failed.join("、")});
    if (uploaded.length) setStagedFiles((prev) => [...prev, ...uploaded]);
  }

  async function refreshProjectList(nextPid = curPid, nextCid = curCid) {
    const rawList = await req("projects", {});
    const list = Array.isArray(rawList) ? rawList.filter(isVisibleProject) : [];
    store.patch({ projects: list });
    const targetPid = list.some((p) => p.id === nextPid) ? nextPid : list[0]?.id || "";
    if (targetPid) await loader.open(targetPid, nextCid);
  }

  async function handleSubmitPrompt(overrideText = null, decisionPayload = null) {
    const raw = (overrideText !== null ? overrideText : draft).trim();
    if (!raw || !curPid || store.getSnapshot().switchingModel || !ownsSelection() || (!writable && !readOnlyPrompt(raw))) return;
    if (requiresModelCatalog(raw, session, decisionPayload) && !canSendModel()) return;
    await dispatchWorkbenchPrompt({
      rawText: raw, overrideText, decisionPayload, curPid, curCid, activeProject, session, catalog,
      stagedFiles, stagedFolder, homeModel, effortLevel, agentMode, reviewerModel, req, store, draftStore, setStagedFiles, loadSession, followProject, ownsSelection,
    });
  }

  const contextBreakdown = computeContextBreakdown(session);
  const { utilization } = contextBreakdown;
  const utilPct = Number.isFinite(utilization) ? Math.round(utilization * 1000) / 10 : null;
  const projectPolicy = initialSnapshot || state.watermarksProject === curPid ? watermarks : null;
  const activePolicy = projectPolicy
    ? { ...projectPolicy, relayDepth: session?.handoffPolicy?.relayDepth ?? projectPolicy.relayDepth }
    : session?.handoffPolicy || null;
  const softPct = activePolicy?.softWatermarkPct ?? null, hardPct = activePolicy?.hardWatermarkPct ?? null;
  const writable = activeProject?.role !== "reader" && ownsSelection();
  const chats = Array.isArray(activeProject?.chats) ? activeProject.chats : [];
  const filteredChats = chats.filter((c) => (chatFilter !== "attention" || c.active || c.unread) && String(c.title || "未命名会话").toLowerCase().includes(chatSearch.trim().toLowerCase()));
  const messages = Array.isArray(session?.messages) ? session.messages : [];
  const goals = Array.isArray(session?.goals) ? session.goals : [];
  const inlineWfs = Array.isArray(railSnap?.evolution?.inlineWorkflows) ? railSnap.evolution.inlineWorkflows : [];
  const pendingTools = Array.isArray(session?.toolPermissions?.pending) ? session.toolPermissions.pending : [];
  const turnDecision = session?.turnDecision || null;
  const handoffBoot = session?.handoffBootstrap && !bootstrapDismissed[curCid] ? session.handoffBootstrap : null;
  const livePreview = session?.active && session?.preview ? session.preview : null;
  const gatedWfCount = inlineWfs.reduce((acc, w) => acc + (Array.isArray(w.gatedNodes) ? w.gatedNodes.length : w.status === "awaiting_human_gate" ? 1 : 0), 0);
  const staleWfCount = inlineWfs.reduce((acc, w) => acc + (Array.isArray(w.staleNodes) ? w.staleNodes.length : 0), 0);
  const isPlanReady = session?.options?.mode === "plan" && turnDecision?.kind === "proceed" && !session.active;
  const recentToolErrors = (Array.isArray(messages.at(-1)?.tools) ? messages.at(-1).tools : []).filter((t) => String(t?.value || t?.result || "").includes('"ok": false') || t?.isError).length;
  const circuitTripped = Boolean(session?.preview?.circuitBreaker?.tripped || session?.circuitBreaker?.tripped) || recentToolErrors >= 3;
  const reviewPendingCount = (railSnap?.evolution?.microCandidates?.length || 0) + (railSnap?.memory?.hypothesisProposals?.length || 0);
  const isHomeEmpty = routeState.surface === "/" && messages.length === 0 && goals.length === 0 && !livePreview && !handoffBoot && gatedWfCount === 0 && pendingTools.length === 0 && !turnDecision && !isPlanReady && !circuitTripped;

  const desktopActRef = React.useRef(null);
  const jumpSurface = (path, subSection = "") => {
    // Focusing the visible composer must not restart a pending conversation read.
    if (state.compact) store.patch({leftCollapsed:true,rightCollapsed:true});
    if (path === "/" && routeState.surface === "/") return;
    if (path === "/settings" && !subSection && settingsView.path) path = settingsView.path;
    const route = parseRoute(path);
    store.patch((s) => ({ routeState: { ...s.routeState, workflowId:undefined, surface: route.surface, subSection: subSection || route.subSection } }));
    if (route.surface === "/" && curPid) navigateTo(`/project/${curPid}${editorCid ? "/chat/" + editorCid : ""}`);
    else navigateWorkspace(path, store);
  };
  const handleNewChat = () => writable && createConversation(store,req,curPid,followProject,ownsSelection);
  desktopActRef.current = (act) => {
    if (act === "new-task") handleNewChat();
    else if (act === "command-palette") store.patch((s) => ({ cmdPaletteOpen: !s.cmdPaletteOpen, tourOpen: false }));
    else if (act === "preferences") jumpSurface("/settings");
  };
  const lock = React.useMemo(()=>({current:false}), [view,curPid,curCid]);
  const settings = {writable,ownsSelection,curPid,curCid,session,store,lock,canUseCatalog,catalog,req,loadSession};
  const modelActions = {
    catalogItems: catalog?.items || [],
    onCatalogChanged: async () => {
      if (!ownsSelection()) return false;
      await loader.retryCatalog();
      return ownsSelection() && !!store.getSnapshot().catalog?.version;
    },
    onQuickSelectModel: async id => {
      const selected = await chooseComposerModel(settings,id);
      if (selected && store.getSnapshot().routeState === routeState) jumpSurface("/");
      return selected;
    },
  };
  const handleChangeAgentMode = nextMode => {
    const mode = nextMode==="plan"?"plan":"research";
    const keepReviewer = nextMode==="dual"||nextMode==="multi";
    return saveSessionOptions(settings,{mode},{agentMode:nextMode,reviewerModel:keepReviewer?reviewerModel:""});
  };
  const handleChangeEffort = nextEffort => {
    const model = session?.model || homeModel || catalog?.recommended;
    const effort = supportsModelEffort(catalog,model) ? nextEffort : "default";
    return saveSessionOptions(settings,{effort},{effortLevel:effort});
  };
  const jumpWithPrompt = (txt) => { jumpSurface("/"); setDraft((d) => (d ? `${d}\n${txt}` : txt)); };

  const WIDE_TABS = ["artifact", "latex", "figure", "notebook", "terminal"], isWideSplit = WIDE_TABS.includes(rightTab), effectiveRightWidthPx = isWideSplit ? Math.max(rightWidthPx, 680) : rightWidthPx;
  const isNarrowWin = () => typeof window !== "undefined" && window.innerWidth > 0 && window.innerWidth < 1000, openRightDock = (t) => store.patch({ rightCollapsed: false, rightTab: t, ...(WIDE_TABS.includes(t) && isNarrowWin() ? { leftCollapsed: true } : {}) });
  const allSessionArtifacts = React.useMemo(() => extractTurnArtifacts(messages), [messages]);
  const task = useTaskEnvironment({scope:attachmentKey, route:routeState, settingsView, jumpSurface, store, ownsSelection, openRightDock});
  const guide = guideActions({store, tourStep, jumpSurface, setDraft, triggerSpotlight, ownsSelection});

  return h(
    "div",
    { "data-open-workbench": "true", "data-left-collapsed": String(leftCollapsed), "data-right-collapsed": String(rightCollapsed), "data-wide-split": String(isWideSplit), className: "sciauto-open-shell", style: { "--right-dock-w": `${effectiveRightWidthPx}px` } },
    h(DrawerBackdrop,{store}),
    h(LeftNavigationRail, {
      theme, routeSurface: routeState.surface, routeSubSection: routeState.subSection, projects, activeProject, curPid, curCid, filteredChats, chatFilter, chatSearch, writable, request: req, inboxCount,
      onToggleTheme: async () => {
        const next = theme === "dark" ? "light" : "dark";
        applyThemeDom(next);
        const res = await req("set-appearance", { theme: next, version: themeVer }).catch((err) => { store.patch({ errorBanner: err?.message || "保存外观主题失败" }); return null; });
        if (res?.version !== undefined) store.patch({ themeVer: res.version });
      },
      onOpenCommandPalette: () => store.patch({ cmdPaletteOpen: true, tourOpen: false }),
      onSelectWorkspace: (path) => jumpSurface(path),
      onCreateProject: async (title) => { const created = await req("create", { name: title }); await refreshProjectList(created.id, ""); },
      onCloneProject: async (title) => { const cloned = await req("clone-project", { project: curPid, title }); await refreshProjectList(cloned?.id || curPid, ""); store.patch({ noticeBanner: { tone: "ok", text: `已复制项目「${title}」` } }); },
      onDeleteProject: async (confirmName) => { await req("delete-project", { project: curPid, confirmName }); await refreshProjectList("", ""); store.patch({ noticeBanner: { tone: "ok", text: `已删除项目「${confirmName}」` } }); },
      onOpenProjectFolder: (pid) => req("host-open", { project: pid }).catch((err) => store.patch({ errorBanner: err?.message || "打开目录失败" })),
      onSelectProject: (pid) => navigateProject(pid),
      onSetChatFilter: (id) => store.patch({ chatFilter: id }),
      onSetChatSearch: (val) => store.patch({ chatSearch: val }),
      onNewChat: handleNewChat,
      onSelectChat: (cid) => navigateProject(curPid, cid, true),
      onMutateChats: async (deletedCid = "") => { await loader.open(curPid, deletedCid && deletedCid === curCid ? "" : curCid); },
      onMutateProjects: () => refreshProjectList(curPid, curCid),
      onForkChat: async (cid) => { const branch = await req("fork-chat", { project: curPid, chat: cid, intent: makeIntent() }); if (branch?.id) await followProject(branch.project || curPid, branch.id); },
    }),
    h(
      "main",
      { "data-empty-stage": String(isHomeEmpty), className: "sciauto-open-center-stage" },
      h(TopResearchHeader, {
        projectTitle: activeProject?.title, sessionTitle: session?.title, chats, curCid, writable, composerMounted: routeState.surface === "/", catalog, utilPct, softPct, hardPct, leftCollapsed, rightCollapsed, sideChatOpen, procSummary,
        criticalNodeSlot: h(CriticalNodeStrip, {
          isPlanReady, turnDecision, pendingToolsCount: pendingTools.length, gatedWfCount, staleWfCount, sealedCount: sealedPaths.length, reviewPendingCount, circuitTripped, manuscriptVerified, attentionQueue,
          onSelectPlan: () => { jumpSurface("/"); if (!isPlanReady && !turnDecision && !pendingTools.length) setDraft((d) => (d.startsWith("/plan") ? d : `/plan ${d}`)); },
          onSelectLab: () => jumpSurface("/lab"),
          onSelectMemory: () => openRightDock("memory"),
          onSelectManuscript: () => jumpSurface("/manuscript"),
        }),
        onToggleLeft: () => store.patch({ leftCollapsed: !leftCollapsed }),
        onToggleRight: () => store.patch({ rightCollapsed: !rightCollapsed, ...(rightCollapsed && isWideSplit && isNarrowWin() ? { leftCollapsed: true } : {}) }),
        onSelectChat: (cid) => { jumpSurface("/"); navigateProject(curPid, cid, true); },
        onCloseAllTabs: () => { jumpSurface("/"); if (curPid) navigateProject(curPid, "", true); },
        onNewChat: handleNewChat,
        onRetryCatalog: () => loader.current === view && loader.retryCatalog(),
        onOpenContext: () => store.patch({ rightCollapsed: false, rightTab: "context" }),
        onOpenSideChat: () => store.patch({ sideChatOpen: true }),
        onToggleTerminal: () => store.patch({ termOpen: !termOpen }),
        onOpenProcessMonitor: () => store.patch({ procModalOpen: true }),
        onOpenTour: guide.open,
      }),
      h(WorkbenchNotices, {store, request:req, draftStore, sending, loadSession,
        storageView:opening || initialSnapshot ? null : settingsView.environment, jumpSurface,
        onOpenChat:cid => { jumpSurface("/"); navigateProject(curPid,cid,true); }}),
      softPct !== null && utilPct !== null && utilization >= softPct / 100 && h("div", { "data-handoff-banner": "true", className: "flex flex-wrap items-center justify-between gap-2 border-b bg-muted px-4 py-2 text-xs" },
        h("span", { className: "font-medium text-foreground" }, `上下文已用 ${utilPct}%${hardPct !== null && utilization >= hardPct / 100 ? `（已达 ${hardPct}%）` : ""} · 可使用 Process.md 将当前任务交接到新窗口。`),
        curCid && h(Button, { size: "sm", variant: "default", disabled: !writable, onClick: async () => {
          try { await followProject(curPid, await rpcClient.handoff(curPid, curCid)); }
          catch (err) { store.patch({ errorBanner: err?.message || "切换窗口失败" }); }
        } }, "携带 Process.md 新窗口继续"),
      ),
      h("div", { "data-workspace-surface": routeState.surface, "data-tour-spotlight": ["lab", "vault", "manuscript"].includes(tourSpotlight) ? "true" : undefined, className: "sciauto-stream-scroll" },
        h(ManuscriptAndLiteratureWorkspace, { downloads, environmentView:settingsView.environment, onManageEnvironment:task.open("manuscript"), key: "manuscript:"+attachmentKey, active: routeState.surface === "/manuscript", initialSubSection: routeState.subSection || "", project: activeProject, session, tourSpotlight, request: req, writable, onInsertPrompt: jumpWithPrompt, onManuscriptGatePass: (passed) => store.patch({ manuscriptVerified: Boolean(passed) }), onMutated: () => loadRail(curPid, curCid) }),
        routeState.surface === "/mission-control"
          ? h(MissionAutomationsWorkspace, {
              key: curPid, project: activeProject, projects, initialSection: routeState.subSection || "all", request: req,
              onSummaryChange: (sum) => ownsSelection() && store.patch({ inboxCount: Number(sum?.inboxCount) || 0 }),
              onOpenSession: (pid, cid) => { jumpSurface("/"); navigateProject(pid, cid, Boolean(cid)); },
              onOpenWorkflow: openWorkflow,
            })
          : routeState.surface === "/images"
          ? h(ImagesAndVectorsWorkspace, { downloads, view:views.images, key: attachmentKey, project: activeProject, session, activeArtifact, writable, request: req, onInsertPrompt: jumpWithPrompt, onOpenProjectFiles:()=>openRightDock("files") })
          : routeState.surface === "/hosts"
            ? h(HostsAndComputeWorkspace, { downloads, hostState:views.hosts, key: curPid, initialSection:routeState.subSection, project: activeProject, session, writable, request: req, onNavigateSurface: jumpSurface })
            : routeState.surface === "/agents"
              ? h(AgentsCollaborationWorkspace, { key: attachmentKey, delegationDrafts, onManageRules:()=>jumpSurface("/settings/rules"),
                  onOpenSession: (pid, cid) => followProject(pid, cid), project: activeProject, session, railSnap, writable, request: req, onInsertPrompt: jumpWithPrompt, onMutated: () => loadRail(curPid, curCid), onRefreshSession: () => curCid && loadSession(curPid, curCid) })
              : routeState.surface === "/skills"
                ? h(SkillsDirectoryWorkspace, { project: activeProject, writable, request: req, onInsertSkill: jumpWithPrompt, onManageImports:()=>jumpSurface("/settings/discover") })
                : routeState.surface === "/lab"
                  ? h(LabWorkflowWorkspace, { target:routeState, unavailable:catalog?.error, view:views.lab, key: attachmentKey, project: activeProject, session, goals, tourSpotlight, request: req, writable, onInsertPrompt: jumpWithPrompt, onVaultChanged: (paths) => store.patch({ sealedPaths: paths }), onRefreshSession: () => curCid && loadSession(curPid, curCid) })
                  : routeState.surface === "/manuscript" ? null
                    : routeState.surface === "/settings"
                      ? h(CapabilitiesAndSettingsWorkspace, { taskReturn:task.back, key: "ws-settings", settingsView, resolvingProject:opening && !curPid, modelActions, initialSection: routeState.subSection || "rules", project: activeProject, session, railSnap, watermarks: projectPolicy, request: req, writable, onInsertSkill: jumpWithPrompt, onWatermarksChanged: (wm) => { if (store.getSnapshot().activeProject?.id === curPid) store.patch({ watermarks: wm, watermarksProject: curPid }); }, onMutated: () => loadRail(curPid, curCid), onNavigateSurface: (path) => jumpSurface(path) })
                      : h(ConversationWorkspace, {
                          activeProject, session, goals, gatedWfCount, handoffBoot, pendingTools, turnDecision, isPlanReady, recentToolErrors, writable, sending, modelSubmitBlocked: !writable || !canSendModel(), hideStarterDeck: true, theme, planSteps: railSnap?.plan?.steps || [], request: req,
                          onSetDraft: setDraft, onDismissBootstrap: (cid) => setBootstrapDismissed((p) => ({ ...p, [cid]: true })), onSubmitPrompt: handleSubmitPrompt,
                          onEditResend: (_turn, nextText) => handleSubmitPrompt(nextText),
                          onRegenerateTurn: (_turn, prevPrompt) => prevPrompt && handleSubmitPrompt(prevPrompt),
                          onRewindTurn: turn => openRewind({ store, curPid, curCid }, turn),
                          onForkTurn: async (turnId) => { const branch = await req("fork-turn", { project: curPid, chat: curCid, intent: makeIntent(), turn: turnId }); if (branch?.id) await followProject(branch.project, branch.id); },
                          onAnswerTool: async (item, mode) => { await req("answer-tool", { project: curPid, chat: curCid, requestId: item.id, decision: mode, revision: item.revision || 1 }); await loadSession(curPid, curCid); },
                          onRefreshSession: () => curCid && loadSession(curPid, curCid),
                          onApprovePlan: (extraNote, decision) => isPlanReady && decision?.kind === "proceed" &&
                            handleSubmitPrompt(`批准上述研究方案${extraNote ? `（补充约束：${extraNote}）` : ""}，请按阶段顺序执行并汇报核验结果。`, decision),
                          onOpenDeliverable: (item) => { setActiveArtifact(item); openRightDock(item?.kind || "latex"); },
                          onOpenArtifact: (art) => { setActiveArtifact(allSessionArtifacts.find((a) => a.id === art?.id) || art); openRightDock("artifact"); },
                        }),
      ),
      routeState.surface === "/" && h(ResearchComposerDock, { // mentionHits -> [data-mention-popover]
        showSetup: isHomeEmpty && !!curPid && !!catalog && writable,
        submitBlocked: Boolean(state.switchingModel) || (requiresModelCatalog(draft, session) && !canSendModel()),
        switchingModel: Boolean(state.switchingModel),
        draft, stagedFiles, mentionHits, mentionPopoverSlot: null, contextBreakdown, permPreset,
        effortLevel: session?.options?.effort || effortLevel,
        agentMode: session?.options?.mode === "plan" ? "plan" : agentMode,
        reviewerModel,
        sessionModel: session?.model || homeModel || "", catalog, catalogReady: writable && canUseCatalog(), catalogItems: catalog?.items || [],
        utilPct, softPct, hardPct,
        sessionActive: Boolean(session?.active), sessionStopId: session?.stopId, sending, writable, spotlight: tourSpotlight === "composer",
        onSetDraft: setDraft, onRemoveStaged: (idx) => setStagedFiles((prev) => prev.filter((_, i) => i !== idx)),
        onStageLocalFile: async (ev) => { const files = Array.from(ev.target?.files || []); if (ev.target) ev.target.value = ""; await stageFileBatch(files); },
        onDropFiles: stageFileBatch,
        onChooseModel: model=>chooseComposerModel(settings,model), request: req, projectId: curPid, onReloadModels: modelActions.onCatalogChanged,
        onChangeAgentMode: handleChangeAgentMode,
        onChangePreset: (preset) => writable && changePermissionPreset(req, store, curPid, session, preset, ownsSelection)
          .catch(err => { if (ownsSelection()) store.patch({ errorBanner: err.message }); }),
        onChangeEffort: handleChangeEffort,
        sessionId: curCid,
        onChangeReviewer: (nextRev) => store.patch({ reviewerModel: nextRev, agentMode: nextRev && agentMode === "single" ? "dual" : agentMode }),
        onOpenSideChat: () => store.patch({ sideChatOpen: true }),
        onCompactContext: curCid ? () => handleSubmitPrompt("/compact") : null,
        onOpenContext: () => store.patch({ rightCollapsed: false, rightTab: "context" }),
        onOpenConnectors: () => jumpSurface("/settings/connectors"),
        onManageModels: () => jumpSurface("/settings/models"),
        onOpenInstructions: () => jumpSurface("/settings/rules"),
        onStopTurn: () => req("stop-turn", { project: curPid, chat: curCid, job: session.stopId }).then(() => loadSession(curPid, curCid)),
        onSubmitPrompt: () => handleSubmitPrompt(),
      }),
      isHomeEmpty && h(IllustratedStarterDeck, {
        firstTask: !curCid && !chats.length,
        sampleReady: draft === FIRST_TASK_SAMPLE && canSendModel() && writable,
        onSelectPrompt: curPid && writable && !draft && !sending && !stagedFiles.length ? guide.fillExample : undefined,
        onOpenTour: guide.open,
      }),
      h(TerminalDrawer, { open: termOpen, heightPx: termHeight, request: req, onToggle: () => store.patch({ termOpen: false }), onHeightChange: (hPx) => store.patch({ termHeight: hPx }) }),
    ),
    h(RightContextualDock, {
      rightWidthPx: effectiveRightWidthPx, rightTab, tabs: RIGHT_TABS, isWideSplit, resizerClassName: "sciauto-dock-resizer", SplitResizerComp: SplitResizer, AccessibleTabsComp: AccessibleTabs,
      onResizePx: (nextPx) => store.patch({ rightWidthPx: nextPx }), onSelectTab: (id) => openRightDock(id), onCloseDock: () => store.patch({ rightCollapsed: true }),
    },
      rightTab === "context" && h(OverviewStepsChecklist, { session, goals, livePreview, onOpenSplitTab: (tabId) => openRightDock(tabId) }),
      rightTab === "context" && h(OpenContextFourCardRail, { project: activeProject, session, railSnap, writable, request: req, onMutated: () => loadRail(curPid, curCid) }),
      rightTab === "context" && ownsSelection() && h(ContextInsightPanel, { key: attachmentKey, session, project: activeProject, watermarks: activePolicy, spotlight: tourSpotlight === "context", request: req, handoff: writable ? rpcClient.handoff : null, onHandoffCreated: nextCid => followProject(curPid, nextCid) }),
      rightTab === "artifact" && h(ClaudeArtifactStudio, { artifact: activeArtifact?.versions ? activeArtifact : null, allArtifacts: allSessionArtifacts, theme, writable, project: activeProject, request: req, onSelectArtifact: (picked) => setActiveArtifact(picked) }),
      rightTab === "latex" && h(SplitLatexPaperStudio, { downloads, hideDownloads, environmentView:settingsView.environment, onManageEnvironment:task.open("latex"), project: activeProject, session, activeArtifact, request: req, writable }),
      rightTab === "figure" && h(SplitFigureStudio, { downloads, hideDownloads, project: activeProject, session, activeArtifact, writable, request: req, onInsertPrompt: jumpWithPrompt }),
      rightTab === "notebook" && h(SplitNotebookStudio, { environmentView:settingsView.environment, onManageEnvironment:task.open("notebook"), project: activeProject, session, request: req, writable, onInsertPrompt: jumpWithPrompt }),
      rightTab === "terminal" && h(SplitTerminalStudio, { project: activeProject, request: req }),
      rightTab === "files" && h(ProjectFilesInspector, {
        key: curPid, fileView, editorView:views.editor, downloads, hideDownloads, project: activeProject, session, writable, request: req,
        onAttachMember: ({ name, ref, folder }) => { setStagedFiles((prev) => [...prev, { name, ref }], folder || null); },
        onOpenFileSideChat: (relPath) => store.patch({ sideChatContextFile: relPath, sideChatOpen: true }),
        onInsertPrompt: jumpWithPrompt,
        rewindTarget: state.rewindTarget,
        onRewindHandled: target => { if (store.getSnapshot().rewindTarget === target) store.patch({ rewindTarget:null }); },
        onRewound: () => { if (ownsSelection()) return loader.refreshAfterRewind(curPid, curCid); },
      }),
      rightTab === "memory" && h(ErrorBoundary, { fallbackTitle: "研究记忆与假设面板加载异常" },
        h(HypothesisThoughtTreeCard, { project: activeProject, request: req }),
        h(LiveMemoryCard, { memory: railSnap?.memory || {}, evolution: railSnap?.evolution || {}, project: activeProject, session, request: req, writable, onMutated: () => loadRail(curPid, curCid) }),
      ),
    ),
    h(SideChatDrawer, { open: sideChatOpen, initialQuestion: sideChatSeed, contextFile: sideChatContextFile, project: activeProject, session, request: req, onClose: () => store.patch({ sideChatOpen: false }), onClearContextFile: () => store.patch({ sideChatContextFile: "" }), onInsertToMain: (txt) => setDraft((d) => (d ? `${d}\n${txt}` : txt)) }),
    h(ProcessMonitorModal, { open: procModalOpen, project: activeProject, projects, session, request: req, writable,
      onSummaryChange: (sum) => ownsSelection() && store.patch({ procSummary: sum }),
      onOpenSession: (pid,cid) => navigateProject(pid,cid),
      onOpenSurface: path => path === "notebook" ? openRightDock(path) : jumpSurface(path),
      onClose: () => store.patch({ procModalOpen: false }) }),
    h(CommandPaletteModal, {
      open: cmdPaletteOpen, request: req, onClose: () => store.patch({ cmdPaletteOpen: false }),
      onSelectProjectChat: (pid, cid) => navigateProject(pid, cid), onSelectSurface: (path) => jumpSurface(path),
      onRunQuickAction: act => runQuickAction(act,store,openRightDock),
    }),
    h(TutorialGuideModal, {
      open: tourOpen, stepIndex: tourStep, hasDraft: Boolean(draft), onStepChange: (idx) => store.patch({ tourStep: idx }), onClose: () => store.patch({ tourOpen: false }),
      context: { hasProject: Boolean(curPid), hasChat: Boolean(curCid), writable, planReady: isPlanReady,
        gatedCount: gatedWfCount, staleCount: staleWfCount, sealedCount: sealedPaths.length, policy: activePolicy },
      onJumpAction: guide.visit,
    }),
  );
}

export function renderOpenWorkbenchSnapshot(snapshot) {
  return renderToHtml(h(OpenWorkbenchApp, { initialSnapshot: snapshot, customRequest: async () => ({}) }));
}

if (typeof window !== "undefined" && typeof document !== "undefined") {
  bootstrapWindowAuth();
  const mountNode = document.getElementById("root");
  if (mountNode) createRoot(mountNode).render(h(OpenWorkbenchApp));
}
