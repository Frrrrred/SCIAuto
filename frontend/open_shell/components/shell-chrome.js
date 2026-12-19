// Clean-room Achromatic Studio Navigation Rail, Multi-Task Pill-Tab Header, Minimal 2-Row Composer & Split Workbench Dock.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { ProcessMonitorTrigger } from "./sciauto-process-monitor.js";
import { HealthDiagnostics } from "./health-diagnostics.js";
import { TurnConnector,ConnectorNotice } from "./turn-connector.js";
import { connectorHint } from "../api/turn-connector.js";
import { catalogModel, effortForModel, recommendedModelId } from "../../ui/chat-state.mjs";
import { checkPendingHome, checkPendingTurn, resolveReviewerModel, REVIEWER_UNAVAILABLE,
  promptMode, adaptiveWarning, ADAPTIVE_LIMITS, MAX_EXTRA_MODELS } from "../api/turn-submit.js";
import { isVisibleProject } from "../api/workbench-loader.js";
import { taskState } from "../store/task-state.js";
import { makeIntent } from "../api/rpc-client.js";
import { DEFAULT_ROLE_TOKENS, MIN_ROLE_TOKENS, changeTeamOption, changeTeamPrice, teamOptionError } from "../api/team-options.js";
import { StudioModelPicker } from "../../ui/model-picker.js";
import { isOfficialModel, officialName, officialOptionLabel } from "../../ui/local-proxy.js";
import { ReleaseBadgeModalTrigger } from "../../ui/release-center.js";
import {
  PlusSvg,
  SquarePlusSvg,
  FolderPlusSvg,
  ChevronsUpDownSvg,
  StatusIdleCircleSvg,
  StatusRunningRingSvg,
  StatusDoneCircleSvg,
  CloudHostMiniSvg,
  AgentKnotSvg,
  TerminalSvg,
  StopSvg,
  CommentPinSvg,
  SwimlaneSvg,
  SlidersSvg,
  SparklesSvg,
  SunSvg,
  MoonSvg,
  CompassGuideSvg,
  PanelLeftSvg,
  PanelRightSvg,
  ArrowUpSendSvg,
  CloseXSvg,
  SearchLensSvg,
  GitForkSvg,
  ExternalSvg,
  EditPenSvg,
  FolderSvg,
  TargetSvg,
  RelayWindowSvg,
  ShieldCheckSvg,
  BrainMemorySvg,
  PeerReviewSvg,
  CheckSvg,
  UndoSvg,
  ChevronUpSvg,
  ChevronDownSvg,
  ChevronRightSvg,
  PinSvg,
  ArchiveBoxSvg,
  TrashSvg,
  CopyCloneSvg,
  RefreshSvg,
  MoreHorizontalSvg,
} from "./sciauto-icons.js";
import { WORKSPACE_INFO, incompleteInventoryMessage, searchShortcut } from "./command-palette.js";
import { PRIMARY_WORKSPACES, PERMISSION_PRESETS, SLASH_COMMANDS, MENTION_SCOPES } from "../router/spa-router.js";
import { RadialContextMeter } from "../components/visual-graphics.js";
import { PROSE_FONTS, RESPONSE_STYLES, readProseCraft, writeProseCraft, syncProseCraftDom } from "../../ui/prose-craft.js";

const React = react(),
  h = React.createElement;

function formatCompactTokens(n) {
  if (typeof n === "string" && n.trim() && !/^\d+$/.test(n.trim())) return n.trim();
  const num = Number(n);
  if (!Number.isFinite(num) || num <= 0) return "";
  if (num >= 1_000_000) return `${Number((num / 1_000_000).toFixed(num % 1_000_000 === 0 ? 0 : 1))}M`;
  if (num >= 1_000) return `${Math.round(num / 1_000)}k`;
  return String(Math.round(num));
}

function TaskStatusGlyph({ chat, state = taskState(chat), className = "size-3.5 shrink-0" }) {
  if (state.running) {
    return h(StatusRunningRingSvg, { className: `${className} sciauto-spin-slow text-foreground`.trim() });
  }
  if (state.status === "done") {
    return h(StatusDoneCircleSvg, { className: `${className} text-muted-foreground`.trim() });
  }
  return h(StatusIdleCircleSvg, { className: `${className} text-muted-foreground`.trim() });
}

function shortModelDisplay(modelId = "", items = []) {
  const found = items.find((m) => m.id === modelId);
  if (isOfficialModel(found || {id:modelId})) return officialName(found || {id:modelId});
  let raw = String(found?.label || modelId || "Auto Model").trim();
  if (!found?.label && raw.includes("--")) raw = raw.split("--").pop() || raw;
  if (raw.length <= 18) return raw;
  return raw.slice(0, 16) + "…";
}

function TaskTreeRow({
  chat,
  curPid,
  isSelected,
  selectedTask,
  menuOpen,
  writable,
  request,
  sortableProps = {},
  onSelectChat,
  onToggleMenu,
  onStartRename,
  onMutateChats,
  onForkChat,
  onReloadArchives,
  onError,
}) {
  const state = taskState(chat);
  const title = chat.title || "未命名任务";
  return h(
    "li",
    { ...sortableProps, "data-session-popover-host": chat.id, className: "sciauto-popover-anchor sciauto-task-item" },
    h(
      "div",
      { "data-active": String(isSelected), className: "sciauto-task-row-wrap" },
      h(
        "button",
        {
          type: "button",
          "data-active": String(isSelected),
          ref: isSelected ? selectedTask : undefined,
          "data-sidebar-chat": chat.id,
          "data-task-state": state.status,
          "aria-current": isSelected ? "true" : undefined,
          title,
          ...sortHint(writable),
          onClick: () => onSelectChat?.(chat.id),
          className: "sciauto-chat-row sciauto-task-hit",
        },
        h(
          "span",
          { className: "sciauto-task-line1" },
          h(TaskStatusGlyph, { state }),
          h("span", { className: "truncate sciauto-task-title" }, title),
        ),
        h(
          "span",
          { className: "sciauto-task-submeta" },
          h("span", { className: "truncate" }, state.label),
          h(
            "span",
            { className: "sciauto-task-host" },
            h(CloudHostMiniSvg, { className: "size-3 shrink-0" }),
            chat?.hostLabel || chat?.host || "本机",
          ),
        ),
      ),
      writable &&
        request &&
        h(
          "button",
          {
            type: "button",
            "aria-label": `会话操作菜单：${chat.title || "未命名对话"}`,
            "aria-expanded": menuOpen,
            "data-sciauto-tip": "任务快捷操作",
            onClick: (ev) => {
              ev?.stopPropagation?.();
              onToggleMenu(chat.id);
            },
            className: `sciauto-icon-action sciauto-task-more ${menuOpen ? "sciauto-icon-action-active" : ""}`.trim(),
          },
          h(MoreHorizontalSvg, { className: "size-3.5" }),
        ),
    ),
    menuOpen &&
      writable &&
      h(
        "div",
        {
          "data-session-actions": chat.id,
          role: "menu",
          "aria-label": "会话图标操作栏",
          className: "sciauto-popover-menu",
        },
        h(
          "button",
          {
            type: "button",
            role: "menuitem",
            "aria-label": chat.pinned ? "取消置顶" : "置顶会话",
            "data-sciauto-tip": chat.pinned ? "取消置顶" : "置顶任务",
            onClick: async () => {
              onToggleMenu("");
              try {
                await request("edit-task", {
                  project: curPid,
                  chat: chat.id,
                  title: chat.title || "未命名对话",
                  pinned: !chat.pinned,
                });
                await onMutateChats?.();
              } catch (err) {
                onError?.(err?.message || "切换置顶失败");
              }
            },
            className: `sciauto-icon-action ${chat.pinned ? "sciauto-icon-action-active" : ""}`.trim(),
          },
          h(PinSvg, { className: "size-3.5" }),
        ),
        h(
          "button",
          {
            type: "button",
            role: "menuitem",
            "aria-label": "重命名会话",
            "data-sciauto-tip": "重命名任务",
            onClick: () => {
              onToggleMenu("");
              onStartRename?.({ id: chat.id, title: chat.title || "未命名对话", pinned: Boolean(chat.pinned) });
            },
            className: "sciauto-icon-action",
          },
          h(EditPenSvg, { className: "size-3.5" }),
        ),
        onForkChat &&
          h(
            "button",
            {
              type: "button",
              role: "menuitem",
              "aria-label": "分叉会话",
              "data-sciauto-tip": "分叉新探索线程",
              onClick: async () => {
                onToggleMenu("");
                try { await onForkChat(chat.id); }
                catch (err) { onError?.(err?.message || "分叉会话失败"); }
              },
              className: "sciauto-icon-action",
            },
            h(GitForkSvg, { className: "size-3.5" }),
          ),
        h(
          "button",
          {
            type: "button",
            role: "menuitem",
            "aria-label": "归档会话",
            "data-sciauto-tip": "移入归档箱",
            onClick: async () => {
              onToggleMenu("");
              try {
                await archiveItem(request, curPid, chat.id);
                await onMutateChats?.(chat.id);
                await onReloadArchives?.();
              } catch (err) {
                onError?.(err?.message || "归档会话失败");
              }
            },
            className: "sciauto-icon-action",
          },
          h(ArchiveBoxSvg, { className: "size-3.5" }),
        ),
        h(
          "button",
          {
            type: "button",
            role: "menuitem",
            "aria-label": "删除会话",
            "data-sciauto-tip": "删除任务",
            onClick: async () => {
              onToggleMenu("");
              try {
                await request("delete-task", { project: curPid, chat: chat.id });
                await onMutateChats?.(chat.id);
              } catch (err) {
                onError?.(err?.message || "删除会话失败");
              }
            },
            className: "sciauto-icon-action sciauto-icon-action-danger",
          },
          h(TrashSvg, { className: "size-3.5" }),
        ),
      ),
  );
}

function banner(tone, text, label, onClick, extra) {
  const role = tone === "error" ? "alert" : "status";
  const color = tone === "error" ? "sciauto-banner-error" : tone === "warn" ? "sciauto-banner-warn" : "sciauto-banner-ok";
  return h("div", { role, className: color + " flex items-center justify-between gap-2 border-b px-4 py-1 text-xs" },
    h("span", null, text), extra, h(Button, {size:"sm", variant:"ghost", onClick}, label));
}

function healthAction(store, error) {
  if (!/工作台连接中断|窗口身份已失效|工作台拒绝访问|初始化工作台失败|请从本机 SCIAuto 启动窗口打开|无法核实工程清单/.test(error)) return null;
  return h(Button, {size:"sm", variant:"ghost", "data-health-action":"diagnose",
    onClick:() => store.patch({healthOpen:true})}, "工作台健康检查");
}

function StorageNotice({request,view,jumpSurface}) {
  const [warning,setWarning]=React.useState("");
  React.useEffect(()=>{
    let active=true;
    // This reads the startup result only. A previous server may not offer it.
    request("storage-preflight",{}).then(check=>{
      if (active && check?.status==="error" && typeof check.detail==="string") setWarning(check.detail);
    }).catch(()=>{});
    return ()=>{active=false;};
  },[request]);
  return warning && banner("warn",warning,"检查个人设置",()=>{
    setWarning("");
    view.select("personal_storage");
    jumpSurface("/settings/environment");
  });
}

export function WorkbenchNotices({store, request, onOpenChat, storageView, jumpSurface, draftStore, sending, loadSession, stopping}) {
  const {activeProject, session, noticeBanner, errorBanner, healthOpen} = store.getSnapshot();
  const pending = activeProject?.pendingHome;
  const item = pending?.find(p => p.id === session?.id) || pending?.[0];
  const selected = item && item.id === session?.id;
  const unresolved = session?.active === "unknown";
  return h(React.Fragment, null,
    (stopping === "requested" || stopping === "unconfirmed") && banner("warn",
      stopping === "requested" ? "已请求停止，任务尚未确认结束。" : "任务尚未确认结束，已保留草稿，请刷新后核对。", "刷新任务状态",
      () => loadSession(activeProject.id, session.id)),
    !unresolved && session?.pendingTurn && !sending && banner("warn", "上次发送的消息尚未确认，请核对原任务，避免重复发送。",
      "核对发送状态", () => checkPendingTurn(store, request, session.pendingTurn, draftStore, loadSession)),
    item && !(unresolved && selected) && banner("warn", `有 ${pending.length} 条首发回执待核对，请先查看原任务，避免重复发送。`,
      selected ? "核对首发状态" : "查看原任务",
      selected ? () => checkPendingHome(store, request, item) : () => onOpenChat(item.id)),
    storageView && h(StorageNotice,{request,view:storageView,jumpSurface}),
    noticeBanner && banner(noticeBanner.tone, noticeBanner.text, "知道了", () => store.patch({noticeBanner:null})),
    errorBanner && banner("error", errorBanner, "关闭", () => store.patch({errorBanner:""}),
      !healthOpen && healthAction(store, errorBanner)),
    healthOpen && h(HealthDiagnostics, {request, project:activeProject?.id, autoOpen:true,
      onClose:() => store.patch({healthOpen:false})}));
}

function useCompactLayout(store) {
  React.useEffect(()=>{
    const media=globalThis.window?.matchMedia?.("(max-width: 760px)");
    if (!media) return;
    const sync=()=>store.patch({compact:media.matches});
    sync();
    media.addEventListener?.("change",sync);
    return ()=>media.removeEventListener?.("change",sync);
  },[store]);
}

function canDismissDrawer(e) {
  if (e.key!=="Escape" || e.defaultPrevented || e.isComposing) return false;
  return !globalThis.document?.querySelector?.('[aria-modal="true"],[role="menu"],[role="listbox"]');
}

export function DrawerBackdrop({store}) {
  useCompactLayout(store);
  const {compact,leftCollapsed,rightCollapsed}=store.getSnapshot();
  const visible=compact && (!leftCollapsed || !rightCollapsed);
  const close=()=>store.patch({leftCollapsed:true,rightCollapsed:true});
  React.useEffect(()=>{
    if (!visible || !globalThis.window) return;
    function escape(e) {
      if (canDismissDrawer(e)) close();
    }
    window.addEventListener("keydown",escape);
    return ()=>window.removeEventListener("keydown",escape);
  },[visible,store]);
  return visible && h("button",{type:"button",className:"sciauto-panel-shade",
    "aria-label":rightCollapsed?"收起导航":"收起右栏",onClick:close});
}

function matchesProject(chat, pid) {
  return chat?.id && !chat.archived && (!Object.hasOwn(chat, "project") || chat.project === pid);
}

function activityMatch(chat) {
  const state = taskState(chat);
  return state.running || state.needsAttention || chat.unread;
}

function sidebarGroups(chats, filter, search, curPid) {
  const pinnedChats = [], projectChats = [], query = search.trim().toLowerCase();
  for (const chat of Array.isArray(chats) ? chats : []) {
    if (!curPid || !matchesProject(chat, curPid)) continue;
    if (filter === "attention" && !activityMatch(chat)) continue;
    if (query && !String(chat.title || "未命名会话").toLowerCase().includes(query)) continue;
    (chat.pinned ? pinnedChats : projectChats).push(chat);
  }
  return { pinnedChats, projectChats };
}

async function archiveItem(request, project, chat) {
  const receipt = await request("archive", { project, chat, archived: true });
  if (receipt?.archived !== true) throw Error("归档结果未确认，请刷新归档箱核对。");
}

function sortHint(writable) {
  return writable ? { "aria-keyshortcuts": "Alt+ArrowUp Alt+ArrowDown",
    "aria-description": "拖动或按 Alt 加上、下方向键调整顺序" } : {};
}

function inboxBadgeContent(count, complete) {
  if (!Number.isSafeInteger(count) || count < 0 || typeof complete !== "boolean")
    return { text: "?", title: "待办数量尚未核实" };
  if (!complete) return { text: count ? count + "+" : "?", title: "部分项目或来源不可达，已核实 " + count + " 项待办" };
  return count ? { text: String(count), title: "待办 " + count + " 项" } : null;
}

function InboxBadge({ count, coverage }) {
  const badge = inboxBadgeContent(count, coverage?.complete);
  if (!badge) return null;
  const { title, text } = badge;
  return h("span", { "data-inbox-badge": "true", title, "aria-label": title,
    className: "sciauto-inbox-badge" }, text);
}

function focusRow(row) {
  row?.focus?.({ preventScroll: true });
  row?.scrollIntoView?.({ block: "nearest" });
}

function workspaceKey(event, close) {
  if (event.isComposing) return;
  const items = Array.from(event.currentTarget.childNodes).filter(node => node.tagName === "BUTTON");
  const index = items.indexOf(event.target);
  const last = items.length - 1;
  const next = { ArrowDown: index === last ? 0 : index + 1, ArrowUp: index > 0 ? index - 1 : last, Home: 0, End: last };
  if (event.key !== "Escape" && !Object.hasOwn(next, event.key)) return;
  event.preventDefault();
  event.stopPropagation?.();
  if (event.key === "Escape") close();
  else focusRow(items[next[event.key]]);
}

function currentProject(opened, pid) {
  return opened && opened.id === pid && !opened.archived ? opened : null;
}

function sidebarInventory(rows, opened, pid) {
  const current = currentProject(opened, pid);
  const projects = (rows ?? [current]).filter(p => p?.id && isVisibleProject(p));
  // A personal task may be opened directly without making its private directory
  // a sortable, cloneable or archivable project.
  if (current?.personal) {
    const activeProject = { ...current, title: "个人任务" };
    return { projects, activeProject, tree: [activeProject, ...projects] };
  }
  const activeProject = projects.some(p => p.id === pid) ? current : null;
  return { projects, activeProject, tree: projects };
}

function archiveRows(response) {
  if (Array.isArray(response)) return { projects: [], tasks: response };
  const { projects = [], tasks = [] } = response || {};
  if ((!response?.projects && !response?.tasks) || !Array.isArray(projects) || !Array.isArray(tasks))
    throw Error("无法核实归档列表，请重新打开归档箱。");
  return { projects, tasks, partial: incompleteInventoryMessage(response.unavailableProjects) };
}

function useSidebarArchives(request, setRailErr) {
  const [showArchives, setShowArchives] = React.useState(false);
  const [archiveBundle, setArchiveBundle] = React.useState({ projects: [], tasks: [] });
  const latest = React.useRef(null);
  React.useLayoutEffect(() => {
    setShowArchives(false);
    setArchiveBundle({ projects: [], tasks: [] });
    return () => { latest.current = null; };
  }, [request]);

  async function loadArchives() {
    if (!request) return;
    const token = latest.current = {};
    setRailErr("");
    setArchiveBundle({ projects: [], tasks: [], loading: true });
    try {
      const res = await request("archives", {});
      if (latest.current !== token) return;
      setArchiveBundle(archiveRows(res));
    } catch (err) {
      if (latest.current !== token) return;
      setArchiveBundle({ projects: [], tasks: [], failed: true });
      setRailErr(err?.message || "读取归档箱失败");
    }
  }

  function toggleArchives() {
    setShowArchives(!showArchives);
    if (!showArchives) return loadArchives();
    latest.current = null;
  }
  const totalArchiveCount = archiveBundle.projects.length + archiveBundle.tasks.length;
  return { showArchives, archiveBundle, totalArchiveCount, loadArchives, toggleArchives };
}

// The browser's drag data carries only a one-use nonce. Never trust an external
// payload to choose an item, a project, or a sort direction.
function useLocalDrag(mime, scope) {
  const current = React.useRef(null);
  React.useLayoutEffect(() => () => { current.current = null; }, [scope]);
  return (source, drop, enabled = true) => ({
    draggable: enabled,
    onDragStart(e) {
      e.stopPropagation?.();
      current.current = null;
      if (!enabled || !e.dataTransfer?.setData) return;
      const nonce = makeIntent();
      e.dataTransfer.setData(mime, nonce);
      e.dataTransfer.effectAllowed = "move";
      current.current = { nonce, source, element:e.currentTarget };
    },
    onDragOver(e) {
      if (enabled && current.current) e.preventDefault?.();
    },
    onDragEnd() { current.current = null; },
    onDrop(e) {
      e.stopPropagation?.();
      const drag = current.current;
      current.current = null;
      if (!enabled || !drag || drag.element?.isConnected === false || e.dataTransfer?.getData?.(mime) !== drag.nonce) return;
      e.preventDefault?.();
      drop(drag.source, e);
    },
  });
}

function useSidebarSorting({ writable, request, curPid, onMutateProjects, onMutateChats, setRailErr }) {
  const drag = useLocalDrag("application/x-sciauto-sidebar", request);
  async function move(source, target) {
    if (!writable || !request || !source.id || !target.id || source.id === target.id ||
        source.kind !== target.kind || source.group !== target.group) return;
    const args = { kind:source.kind, item:source.id, before:target.id };
    if (source.kind === "tasks") {
      if (!curPid || source.project !== curPid || target.project !== curPid) return;
      args.project = source.project;
      args.beforeProject = target.project;
    }
    try {
      const reply = await request("move-sidebar", args);
      if (reply?.moved !== args.item) throw Error("未确认排序结果，请刷新后检查。");
      if (source.kind === "projects") await onMutateProjects?.();
      else await onMutateChats?.();
    } catch (err) {
      setRailErr(err?.message || "调整排序失败");
    }
  }

  return function sortable(kind, id, group) {
    const entry = {kind, id, group, project:kind === "tasks" ? curPid : undefined};
    return {
      ...drag(entry, source => move(source, entry), Boolean(writable && request)),
      "data-sidebar-item": id,
      "data-sidebar-group": group,
      "data-sidebar-project": entry.project,
      onKeyDown(e) {
        if (!writable || !e.altKey || !["ArrowUp", "ArrowDown"].includes(e.key)) return;
        // A boundary keystroke on a task must not reorder the enclosing project.
        e.stopPropagation?.();
        const row = e.currentTarget;
        const up = e.key === "ArrowUp";
        const other = (up ? row?.previousElementSibling : row?.nextElementSibling)?.dataset;
        if (other?.sidebarGroup !== group) return;
        e.preventDefault?.();
        const neighbor = {kind, group, id:other.sidebarItem, project:other.sidebarProject};
        if (up) move(entry, neighbor);
        else move(neighbor, entry);
      },
    };
  };
}

export function LeftNavigationRail({
  theme,
  routeSurface,
  routeSubSection = "",
  projects: inventory,
  activeProject: opened = null,
  curPid: requestedPid,
  curCid,
  filteredChats,
  chatFilter,
  chatSearch = "",
  writable,
  request: bridge,
  inboxCount = null,
  inboxCoverage = null,
  onToggleTheme,
  onOpenCommandPalette,
  onSelectWorkspace,
  onCreateProject,
  onCloneProject,
  onDeleteProject,
  onOpenProjectFolder,
  onSelectProject,
  onSetChatFilter,
  onSetChatSearch,
  onNewChat,
  onSelectChat,
  onMutateChats,
  onMutateProjects,
  onForkChat,
}) {
  const [wsMenuOpen, setWsMenuOpen] = React.useState(false);
  const [projPanel, setProjPanel] = React.useState(""); // "" | "new" | "clone" | "delete"
  const [projInput, setProjInput] = React.useState("");
  const [projBusy, setProjBusy] = React.useState(false);
  const [railErr, reportError] = React.useState("");
  const [editingChat, setEditingChat] = React.useState(null);
  const [menuChatId, setMenuChatId] = React.useState("");
  const [pinnedOpen, setPinnedOpen] = React.useState(true);
  const [projectsOpen, setProjectsOpen] = React.useState(true);
  const [filterOpen, setFilterOpen] = React.useState(false);
  const { projects, activeProject, tree } = React.useMemo(() => sidebarInventory(inventory, opened, requestedPid),
    [inventory, opened, requestedPid]);
  const curPid = activeProject?.id || "";
  const namedProject = curPid && !activeProject.personal;
  const switcher = React.useRef(null), currentMenuRow = React.useRef(null);
  const filterToggle = React.useRef(null), filterInput = React.useRef(null);
  const activeFolder = React.useRef(null), selectedTask = React.useRef(null);

  React.useLayoutEffect(() => {
    if (wsMenuOpen) focusRow(currentMenuRow.current);
  }, [wsMenuOpen]);
  React.useLayoutEffect(() => {
    if (filterOpen) filterInput.current?.focus?.();
  }, [filterOpen]);
  React.useLayoutEffect(() => {
    setProjectsOpen(true);
    setPinnedOpen(true);
  }, [curPid, curCid]);
  React.useLayoutEffect(() => {
    if (projectsOpen || pinnedOpen)
      (selectedTask.current || activeFolder.current)?.scrollIntoView?.({ block: "nearest" });
  }, [curPid, curCid, projectsOpen, pinnedOpen]);

  React.useEffect(() => {
    if ((!menuChatId && !wsMenuOpen) || typeof window === "undefined") return;
    const onKey = (ev) => {
      if (ev.key === "Escape") {
        setMenuChatId("");
        setWsMenuOpen(false);
      }
    };
    const onDown = (ev) => {
      const target = ev.target;
      if (menuChatId && target?.closest && !target.closest("[data-session-popover-host]")) {
        setMenuChatId("");
      }
      if (wsMenuOpen && target?.closest && !target.closest("[data-workspace-switcher-host]")) {
        setWsMenuOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onDown);
    };
  }, [menuChatId, wsMenuOpen]);

  const scope = React.useMemo(() => ({ live: true }), [bridge, curPid, curCid, writable]);
  React.useLayoutEffect(() => {
    scope.live = true;
    setEditingChat(null);
    setMenuChatId("");
    setWsMenuOpen(false);
    setProjPanel("");
    setProjInput("");
    setProjBusy(false);
    reportError("");
    return () => { scope.live = false; };
  }, [scope]);

  const setRailErr = message => { if (scope.live) reportError(message); };
  const request = React.useMemo(() => bridge && (async (action, args) => {
    if (!scope.live) throw Error("当前选择已变化。");
    const reply = await bridge(action, args);
    if (!scope.live) throw Error("当前选择已变化。");
    if (reply?.ok === false) throw Error(reply.message || "操作未完成，请核对。");
    return reply;
  }), [bridge, scope]);
  const { showArchives, archiveBundle, totalArchiveCount, loadArchives, toggleArchives } = useSidebarArchives(request, setRailErr);
  const makeSidebarSortable = useSidebarSorting({ writable, request, curPid, onMutateProjects, onMutateChats, setRailErr });
  const { pinnedChats, projectChats } = React.useMemo(() =>
    sidebarGroups(filteredChats ?? activeProject?.chats, chatFilter, chatSearch, curPid),
    [filteredChats, activeProject?.chats, chatFilter, chatSearch, curPid]);

  const taskRow = (chat, group) => h(TaskTreeRow, {
    key: JSON.stringify([curPid,chat.id]), chat, curPid, isSelected: curCid === chat.id, selectedTask, menuOpen: menuChatId === chat.id,
    writable, request, sortableProps: makeSidebarSortable("tasks", chat.id, group),
    onSelectChat, onStartRename: setEditingChat, onMutateChats, onForkChat,
    onToggleMenu: cid => setMenuChatId(prev => prev === cid ? "" : cid),
    onReloadArchives: showArchives ? loadArchives : undefined, onError: setRailErr,
  });

  return h(
    "aside",
    { "aria-label": "科研工程与工作空间导航", className: "sciauto-open-left-rail text-xs" },
    h(
      "div",
      { "data-workspace-switcher-host": "true", className: "sciauto-popover-anchor" },
      h(
        "button",
        {
          type: "button",
          "aria-label": "切换研究空间与工程",
          ref: switcher, "data-sciauto-tip": activeProject?.title,
          "aria-haspopup": "menu",
          "aria-expanded": wsMenuOpen,
          onClick: () => setWsMenuOpen((v) => !v),
          className: "sciauto-workspace-switcher",
        },
        h(
          "span",
          { className: "flex min-w-0 items-center gap-2" },
          h(AgentKnotSvg, { className: "size-4 shrink-0 text-foreground" }),
          h("strong", { className: "truncate text-[13.5px] font-semibold text-foreground" }, activeProject?.title || "SCIAuto"),
          h("span", { className: "sciauto-host-tag" }, "Local"),
        ),
        h(ChevronsUpDownSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
      ),
      wsMenuOpen &&
        h(
          "div",
          { role: "menu", "aria-label": "研究空间菜单", className: "sciauto-workspace-menu",
            style: { maxHeight: "calc(100dvh - 5rem)", overflowY: "auto" },
            onKeyDown: event => workspaceKey(event, () => { setWsMenuOpen(false); switcher.current?.focus?.(); }) },
          h("div", { className: "sciauto-menu-caption" }, "项目"),
          projects.map((p) =>
            h(
              "button",
              {
                key: p.id,
                type: "button",
                role: "menuitem",
                ref: p.id === curPid ? currentMenuRow : undefined,
                "data-switch-project": p.id,
                "aria-current": p.id === curPid ? "true" : undefined,
                title: p.title || p.id,
                onClick: () => {
                  setWsMenuOpen(false);
                  if (p.id !== curPid) onSelectProject?.(p.id);
                  else focusRow(selectedTask.current || activeFolder.current);
                },
                className: "sciauto-menu-row",
              },
              h(
                "span",
                { className: "flex min-w-0 items-center gap-2" },
                h(FolderSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
                h("span", { className: "truncate" }, p.title || p.id),
              ),
              p.id === curPid && h(CheckSvg, { className: "size-3.5 shrink-0 text-foreground" }),
            ),
          ),
          h("div", { className: "sciauto-menu-divider" }),
          namedProject &&
            onOpenProjectFolder &&
            h(
              "button",
              {
                type: "button",
                role: "menuitem",
                onClick: () => {
                  setWsMenuOpen(false);
                  onOpenProjectFolder(curPid);
                },
                className: "sciauto-menu-row",
              },
              h("span", { className: "flex items-center gap-2" }, h(ExternalSvg, { className: "size-3.5" }), "打开目录"),
            ),
          writable &&
            h(
              "button",
              {
                type: "button",
                role: "menuitem",
                onClick: () => {
                  setWsMenuOpen(false);
                  setRailErr("");
                  setProjInput("");
                  setProjPanel("new");
                },
                className: "sciauto-menu-row",
              },
              h("span", { className: "flex items-center gap-2" }, h(FolderPlusSvg, { className: "size-3.5" }), "新建项目"),
            ),
          namedProject &&
            writable &&
            onCloneProject &&
            h(
              "button",
              {
                type: "button",
                role: "menuitem",
                onClick: () => {
                  setWsMenuOpen(false);
                  setRailErr("");
                  setProjInput(`${activeProject?.title || "课题"} (副本)`);
                  setProjPanel("clone");
                },
                className: "sciauto-menu-row",
              },
              h("span", { className: "flex items-center gap-2" }, h(CopyCloneSvg, { className: "size-3.5" }), "复制项目"),
            ),
          namedProject &&
            writable &&
            request &&
            projects.length > 1 &&
            h(
              "button",
              {
                type: "button",
                role: "menuitem",
                onClick: async () => {
                  setWsMenuOpen(false);
                  try {
                    await archiveItem(request, curPid, null);
                    await onMutateProjects?.();
                    if (showArchives) await loadArchives();
                  } catch (err) {
                    setRailErr(err?.message || "归档项目失败");
                  }
                },
                className: "sciauto-menu-row",
              },
              h("span", { className: "flex items-center gap-2" }, h(ArchiveBoxSvg, { className: "size-3.5" }), "归档项目"),
            ),
          namedProject &&
            writable &&
            projects.length > 1 &&
            onDeleteProject &&
            h(
              "button",
              {
                type: "button",
                role: "menuitem",
                onClick: () => {
                  setWsMenuOpen(false);
                  setRailErr("");
                  setProjInput("");
                  setProjPanel("delete");
                },
                className: "sciauto-menu-row text-destructive",
              },
              h("span", { className: "flex items-center gap-2" }, h(TrashSvg, { className: "size-3.5" }), "删除项目"),
            ),
        ),
    ),
    projPanel !== "" &&
      h(
        "form",
        {
          onSubmit: async (e) => {
            e?.preventDefault?.();
            const val = projInput.trim();
            if (!scope.live || !writable || !val || projBusy) return;
            setProjBusy(true);
            setRailErr("");
            try {
              if (projPanel === "new") await onCreateProject?.(val);
              else if (projPanel === "clone") await onCloneProject?.(val);
              else if (projPanel === "delete") await onDeleteProject?.(val);
              if (!scope.live) return;
              setProjInput("");
              setProjPanel("");
            } catch (err) {
              setRailErr(err?.message || "工程操作失败");
            } finally {
              if (scope.live) setProjBusy(false);
            }
          },
          className: "sciauto-inline-form",
        },
        projPanel === "delete" &&
          h("span", { className: "block text-[11px] text-destructive" }, `输入「${activeProject?.title || ""}」确认移除`),
        h(
          "div",
          { className: "flex items-center gap-1" },
          h("input", {
            "aria-label": projPanel === "new" ? "新工程名称" : projPanel === "clone" ? "克隆工程名称" : "确认删除工程名称",
            required: true,
            placeholder: projPanel === "delete" ? activeProject?.title || "输入工程名确认" : "输入项目名称…",
            value: projInput,
            onChange: (e) => setProjInput(e.target.value),
            className: "min-w-0 flex-1 text-xs",
          }),
          h(
            "button",
            {
              type: "submit",
              disabled: projBusy,
              "aria-label": projPanel === "new" ? "确认创建课题" : projPanel === "clone" ? "确认克隆课题" : "确认删除课题",
              className: `sciauto-icon-action ${projPanel === "delete" ? "sciauto-icon-action-danger" : ""}`.trim(),
            },
            projPanel === "delete" ? h(TrashSvg, { className: "size-3.5" }) : h(CheckSvg, { className: "size-3.5" }),
          ),
          h(
            "button",
            {
              type: "button",
              "aria-label": "关闭工程表单",
              onClick: () => setProjPanel(""),
              className: "sciauto-icon-action",
            },
            h(CloseXSvg, { className: "size-3.5" }),
          ),
        ),
      ),
    h(
      "nav",
      { "aria-label": "八大科研工作空间", className: "sciauto-nav-list" },
      writable &&
        h(
          "button",
          {
            type: "button",
            "aria-label": "新建研究会话",
            onClick: onNewChat,
            className: "sciauto-nav-item sciauto-nav-new-task",
          },
          h(SquarePlusSvg, { className: "size-4 shrink-0" }),
          h("span", { className: "truncate" }, "新建对话"),
        ),
      h(
        "button",
        {
          type: "button",
          "data-sidebar-mission-control": "true",
          "data-workspace-nav": "/mission-control",
          "aria-current": routeSurface === "/mission-control" ? "page" : false,
          onClick: () => onSelectWorkspace?.("/mission-control"),
          className: "sciauto-nav-item justify-between",
        },
        h(
          "span",
          { className: "flex min-w-0 items-center gap-2.5" },
          h(TargetSvg, { className: "size-4 shrink-0" }),
          h("span", { className: "truncate" }, "总控与自动化"),
        ),
        h(InboxBadge, { count: inboxCount, coverage: inboxCoverage }),
      ),
      PRIMARY_WORKSPACES.map(([path, label]) => {
        const IconComp = WORKSPACE_INFO[path]?.icon || CommentPinSvg;
        const active = routeSurface === path;
        return h(
          "button",
          {
            key: path,
            type: "button",
            "data-workspace-nav": path,
            "data-sciauto-tip": WORKSPACE_INFO[path]?.hint,
            "aria-current": active ? "page" : false,
            onClick: () => onSelectWorkspace?.(path),
            className: "sciauto-nav-item",
          },
          h(IconComp, { className: "size-4 shrink-0" }),
          h("span", { className: "truncate" }, label),
        );
      }),
      onOpenCommandPalette &&
        h(
          "button",
          {
            type: "button",
            "data-ctrlk-trigger": "true",
            "aria-label": "跨课题快速跳转 (" + searchShortcut + ")",
            onClick: onOpenCommandPalette,
            className: "sciauto-nav-item justify-between",
          },
          h(
            "span",
            { className: "flex min-w-0 items-center gap-2.5" },
            h(SearchLensSvg, { className: "size-4 shrink-0" }),
            h("span", { className: "truncate" }, "搜索"),
          ),
          h("span", { className: "sciauto-kbd" }, searchShortcut),
        ),
    ),
    railErr && h("p", { role: "alert", className: "sciauto-banner-error rounded-lg px-2 py-1 text-[11px]" }, railErr),
    editingChat &&
      h(
        "form",
        {
          onSubmit: async (e) => {
            e?.preventDefault?.();
            if (!scope.live || !writable || !editingChat.title.trim() || !request) return;
            try {
              await request("edit-task", {
                project: curPid,
                chat: editingChat.id,
                title: editingChat.title.trim(),
                pinned: Boolean(editingChat.pinned),
              });
              setEditingChat(null);
              await onMutateChats?.();
            } catch (err) {
              setRailErr(err?.message || "重命名会话失败");
            }
          },
          className: "sciauto-inline-form flex items-center gap-1",
        },
        h("input", {
          "aria-label": "编辑会话标题",
          required: true,
          value: editingChat.title,
          onChange: (e) => setEditingChat({ ...editingChat, title: e.target.value }),
          className: "min-w-0 flex-1 text-xs",
        }),
        h(
          "button",
          { type: "submit", "aria-label": "保存会话标题", "data-sciauto-tip": "保存", className: "sciauto-icon-action" },
          h(CheckSvg, { className: "size-3.5" }),
        ),
        h(
          "button",
          { type: "button", "aria-label": "取消编辑", "data-sciauto-tip": "取消", onClick: () => setEditingChat(null), className: "sciauto-icon-action" },
          h(CloseXSvg, { className: "size-3.5" }),
        ),
      ),
    h(
      "div",
      { className: "sciauto-rail-tree-scroll" },
      pinnedChats.length > 0 &&
        h(
          "section",
          { className: "sciauto-tree-section" },
          h(
            "button",
            {
              type: "button",
              "aria-expanded": pinnedOpen,
              onClick: () => setPinnedOpen((v) => !v),
              className: "sciauto-tree-group-btn",
            },
            h("span", null, "置顶"),
            pinnedOpen ? h(ChevronDownSvg, { className: "size-3" }) : h(ChevronRightSvg, { className: "size-3" }),
          ),
          pinnedOpen &&
            h(
              "ul",
              { className: "sciauto-task-list" },
              pinnedChats.map(chat => taskRow(chat, "pinned")),
            ),
        ),
      h(
        "section",
        { className: "sciauto-tree-section" },
        h(
          "div",
          { className: "flex items-center justify-between" },
          h(
            "button",
            {
              type: "button",
              "aria-expanded": projectsOpen,
              onClick: () => setProjectsOpen((v) => !v),
              className: "sciauto-tree-group-btn flex-1",
            },
            h("span", null, "项目"),
            projectsOpen ? h(ChevronDownSvg, { className: "size-3" }) : h(ChevronRightSvg, { className: "size-3" }),
          ),
          h(
            "div",
            { className: "flex items-center gap-0.5" },
            h(
              "button",
              {
                type: "button",
                "aria-label": chatFilter === "attention" ? "显示全部任务" : "仅看运行或待办任务",
                "data-sciauto-tip": chatFilter === "attention" ? "当前仅看活跃任务（点击显示全部）" : "筛选活跃任务",
                onClick: () => onSetChatFilter?.(chatFilter === "attention" ? "all" : "attention"),
                className: `sciauto-icon-action size-6 ${chatFilter === "attention" ? "sciauto-icon-action-active" : ""}`.trim(),
              },
              h(StatusRunningRingSvg, { className: "size-3" }),
            ),
            h(
              "button",
              {
                type: "button",
                "aria-label": "筛选当前项目任务",
                ref: filterToggle,
                "data-sciauto-tip": "按关键字筛选任务",
                "aria-expanded":filterOpen || Boolean(chatSearch),
                onClick: () => {
                  if (chatSearch) onSetChatSearch?.("");
                  setFilterOpen(!filterOpen && !chatSearch);
                  setProjectsOpen(true);
                  setPinnedOpen(true);
                },
                className: `sciauto-icon-action size-6 ${filterOpen || chatSearch ? "sciauto-icon-action-active" : ""}`.trim(),
              },
              h(SearchLensSvg, { className: "size-3" }),
            ),
          ),
        ),
        (filterOpen || Boolean(chatSearch)) &&
          h(
            "div",
            { className: "sciauto-search-box my-1" },
            h(SearchLensSvg, { className: "size-3" }),
            h("input", {
              "aria-label": "搜索研究会话",
              ref: filterInput,
              placeholder: "筛选对话…",
              value: chatSearch,
              onChange: (e) => onSetChatSearch?.(e.target.value),
              onKeyDown: e => {
                if (e.isComposing || e.keyCode === 229) return;
                if (e.key === "Enter") {
                  const first = pinnedChats[0] || projectChats[0];
                  if (first) { e.preventDefault(); onSelectChat?.(first.id); }
                  return;
                }
                if (e.key !== "Escape") return;
                e.preventDefault();
                e.stopPropagation?.();
                onSetChatSearch?.("");
                setFilterOpen(false);
                filterToggle.current?.focus?.();
              },
            }),
          ),
        projectsOpen &&
          h(
            "div",
            { className: "space-y-1" },
            writable &&
              h(
                "button",
                {
                  type: "button",
                  "aria-label": "新建科研工程",
                  onClick: () => {
                    setRailErr("");
                    setProjInput("");
                    setProjPanel((p) => (p === "new" ? "" : "new"));
                  },
                  className: "sciauto-new-project-row",
                },
                h(FolderPlusSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
                h("span", { className: "truncate text-xs font-medium text-foreground" }, "新建项目"),
              ),
            tree.map(p => p.id === curPid ?
              h(
                "div",
                { key: p.id, ...(namedProject && makeSidebarSortable("projects", p.id, "projects")), className: "sciauto-project-group" },
                h(
                  "div",
                  { className: "sciauto-project-folder-row", ref: activeFolder, tabIndex: 0,
                    title: activeProject.title || p.title || p.id, role: "group", "aria-current": "true",
                    ...sortHint(writable && namedProject) },
                  h(
                    "span",
                    { className: "flex min-w-0 items-center gap-1.5" },
                    h(FolderSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
                    h("span", { className: "truncate font-medium text-foreground" }, activeProject.title || p.title || p.id),
                  ),
                  h("span", { className: "sciauto-host-tag" }, "Local"),
                ),
                h(
                  "ul",
                  { className: "sciauto-task-list sciauto-project-subtasks" },
                  projectChats.length > 0
                    ? projectChats.map(chat => taskRow(chat, `chats-${curPid}`))
                    : pinnedChats.length === 0
                      ? h("li", { className: "px-2 py-1.5 text-[11px] text-muted-foreground" },
                          chatSearch.trim() || chatFilter === "attention"
                            ? h(React.Fragment,null,"没有符合条件的对话",
                              h(Button,{size:"sm",variant:"ghost",onClick:()=>{
                                onSetChatSearch?.(""); onSetChatFilter?.("all"); setFilterOpen(false);
                              }},"清除筛选"))
                            : "暂无对话")
                      : null,
                ),
              ) :
                h(
                  "button",
                  {
                    key: p.id,
                    type: "button",
                    title: p.title || p.id,
                    ...sortHint(writable),
                    ...makeSidebarSortable("projects", p.id, "projects"),
                    onClick: () => onSelectProject?.(p.id),
                    className: "sciauto-project-inactive-row",
                  },
                  h(FolderSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
                  h("span", { className: "truncate" }, p.title || p.id),
                )),
          ),
      ),
    ),
    h(
      "div",
      { className: "sciauto-rail-footer" },
      h(
        "div",
        { className: "flex items-center justify-between gap-1" },
        request
          ? h(
              "button",
              {
                type: "button",
                "aria-label": "已归档会话箱",
                "aria-expanded": showArchives,
                onClick: toggleArchives,
                className: "sciauto-archive-trigger",
              },
              h(ArchiveBoxSvg, { className: "size-3.5" }),
              h("span", null, "归档"),
              totalArchiveCount > 0 && h("span", { className: "sciauto-badge-dot" },
                String(totalArchiveCount) + (archiveBundle.partial ? "+" : "")),
            )
          : h("span", null),
        h(ReleaseBadgeModalTrigger, {
          project: activeProject,
          request: bridge,
          onNavigateWorkspace: (route, routeTab) => {
            if (route === "settings") {
              onSelectWorkspace?.(routeTab === "providers" ? "/settings/models" : "/settings");
            } else if (route === "skills") {
              onSelectWorkspace?.("/skills");
            } else if (route === "manuscript") {
              onSelectWorkspace?.("/manuscript");
            } else if (route === "automations") {
              onSelectWorkspace?.("/automations");
            } else {
              onSelectWorkspace?.("/");
            }
          },
        }),
        h(
          "button",
          {
            type: "button",
            "aria-label": "切换明暗外观",
            "data-sciauto-tip": theme === "dark" ? "切换至浅色纸面外观" : "切换至深色工作室外观",
            onClick: onToggleTheme,
            className: "sciauto-icon-action",
          },
          theme === "dark" ? h(SunSvg, { className: "size-3.5" }) : h(MoonSvg, { className: "size-3.5" }),
        ),
      ),
      showArchives && request && h(ArchiveList, {
        archiveBundle, request, loadArchives, onMutateProjects, onMutateChats, setRailErr, curPid, projects,
      }),
    ),
  );
}

function ArchiveList({ archiveBundle, request, loadArchives, onMutateProjects, onMutateChats, setRailErr, curPid, projects }) {
  if (archiveBundle.loading) return h("div", { role:"status", className:"px-2 py-1 text-[11px] text-muted-foreground" }, "正在读取归档…");
  if (archiveBundle.failed) return null;
  const names = new Map(projects.map(p => [p.id, p.title]));
  const valid = id => typeof id === "string" && id.trim() === id && id.length > 0;

  function entry(row, isTask, index) {
    const project = isTask ? row?.project : row?.id;
    const chat = isTask ? row?.id : null;
    const known = valid(project) && (!isTask || valid(chat));
    const label = row?.title || (isTask ? "归档任务" : "已归档工程");
    const owner = known ? row.projectTitle || names.get(project) || (row.personal ? "个人任务" : project) : "工程未确认";
    const title = isTask ? label + " · " + owner : label;
    async function restore() {
      if (!known) return;
      try {
        const reply = await request("archive", { project, chat, archived:false });
        if (reply?.archived !== false) throw Error("恢复结果未确认，请刷新归档箱。");
        await loadArchives();
        if (onMutateProjects) await onMutateProjects(project, chat);
        else if (project === curPid) await onMutateChats?.();
      } catch (err) {
        setRailErr(err?.message || "恢复归档失败");
      }
    }
    return h("li", { key:JSON.stringify([project, chat, known ? null : index]),
      className:"flex items-center justify-between gap-1 rounded-md px-2 py-1 text-[11px] bg-muted/40" },
      h("span", { className:"min-w-0 text-muted-foreground", title },
        h("span", { className:"flex items-center gap-1" },
          !isTask && h(FolderSvg, { className:"size-3 shrink-0" }),
          h("span", { className:"truncate" }, label)),
        isTask && h("span", { className:"block truncate" }, owner)),
      known && h("button", { type:"button", className:"sciauto-icon-action",
        "aria-label":(isTask ? "恢复归档会话 " : "恢复归档工程 ") + title,
        "data-sciauto-tip":isTask ? "恢复至任务列表" : "恢复工程", onClick:restore },
        h(UndoSvg, { className:"size-3" })));
  }

  const items = [...archiveBundle.projects.map((p,i) => entry(p,false,i)),
    ...archiveBundle.tasks.map((row,i) => entry(row,true,i))];
  if (archiveBundle.partial) items.unshift(h("li", { key:"incomplete", role:"status",
    className:"flex items-center justify-between px-2 py-1 text-[11px] text-muted-foreground" },
    archiveBundle.partial, h(Button, {size:"sm", variant:"ghost", "aria-label":"重新读取归档", onClick:loadArchives}, "重试")));
  return h("ul", { className:"mt-1.5 max-h-36 space-y-1 overflow-y-auto" },
    items.length ? items : h("li", { className:"px-2 py-1 text-[11px] text-muted-foreground" }, "暂无归档"));
}

function readSavedSessionTabIds(project) {
  try {
    if (!project) return null;
    const raw = globalThis.sessionStorage?.getItem("sciauto.tabs." + project);
    if (raw === null || raw === undefined) return null;
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((id) => typeof id === "string" && id) : null;
  } catch {
    return null;
  }
}

function writeSavedSessionTabIds(project, ids) {
  try {
    if (project) globalThis.sessionStorage?.setItem("sciauto.tabs." + project, JSON.stringify(ids));
  } catch {
    // ignore private mode storage limits
  }
}

export function TopResearchHeader({
  curPid,
  projectTitle,
  sessionTitle,
  chats = [],
  curCid = "",
  writable = true,
  composerMounted = true,
  catalog,
  onRetryCatalog,
  utilPct,
  softPct,
  hardPct,
  leftCollapsed,
  rightCollapsed,
  sideChatOpen,
  procSummary,
  criticalNodeSlot = null,
  onToggleLeft,
  onToggleRight,
  onSelectChat,
  onCloseAllTabs,
  onNewChat,
  onOpenContext,
  onOpenSideChat,
  onToggleTerminal,
  onOpenProcessMonitor,
  onOpenTour,
}) {
  const retryTip =
    catalog?.retry === "session" ? "重新读取会话" : catalog?.retry === "project" ? "重新打开工程" : "重试连接模型目录";

  const [tabIds, setTabIds] = React.useState(() => {
    const saved = readSavedSessionTabIds(curPid);
    if (saved !== null) {
      return curCid && !saved.includes(curCid) ? [curCid, ...saved] : saved;
    }
    if (curCid) return [curCid];
    return Array.isArray(chats) && chats[0]?.id ? [chats[0].id] : [];
  });
  const tabDrag = useLocalDrag("application/x-sciauto-tab", curPid);

  React.useEffect(() => {
    if (!curCid) return;
    setTabIds((prior) => {
      if (prior.includes(curCid)) return prior;
      const next = [curCid, ...prior];
      writeSavedSessionTabIds(curPid,next);
      return next;
    });
  }, [curCid,curPid]);

  const updateTabIds = (updater) => {
    setTabIds((prior) => {
      const next = typeof updater === "function" ? updater(prior) : updater;
      writeSavedSessionTabIds(curPid,next);
      return next;
    });
  };

  const openTabs = React.useMemo(() => {
    if (!Array.isArray(chats) || chats.length === 0) return [];
    const byId = new Map(chats.filter(c => matchesProject(c, curPid)).map((c) => [c.id, c]));
    return tabIds.map((id) => byId.get(id)).filter(Boolean);
  }, [chats, tabIds, curPid]);

  const handleCloseTab = (task) => {
    const idx = openTabs.findIndex((t) => t.id === task.id);
    const neighbor = openTabs[idx + 1] || openTabs[idx - 1] || null;
    updateTabIds((prior) => prior.filter((id) => id !== task.id));
    if (task.id === curCid) {
      if (neighbor) onSelectChat?.(neighbor.id);
      else onCloseAllTabs?.();
    }
  };

  const tabActionRef = React.useRef(null);
  tabActionRef.current = (detail = {}) => {
    const act = detail.action;
    if (!openTabs.length) return;
    if (act === "close-tab") {
      const activeTask = openTabs.find((t) => t.id === curCid);
      if (activeTask) handleCloseTab(activeTask);
    } else if (act === "select-tab-index") {
      const idx = Number(detail.index);
      if (!Number.isFinite(idx) || idx < 0) return;
      const target = idx >= 8 ? openTabs[openTabs.length - 1] : openTabs[idx];
      if (target) onSelectChat?.(target.id);
    } else if (act === "cycle-tab") {
      const curIdx = Math.max(0, openTabs.findIndex((t) => t.id === curCid));
      const delta = Number(detail.delta) < 0 ? -1 : 1;
      const next = openTabs[(curIdx + delta + openTabs.length) % openTabs.length];
      if (next) onSelectChat?.(next.id);
    }
  };

  React.useEffect(() => {
    if (typeof window === "undefined") return;
    const onShortcut = (ev) => tabActionRef.current?.(ev?.detail || {});
    window.addEventListener("sciauto-desktop-shortcut", onShortcut);
    return () => window.removeEventListener("sciauto-desktop-shortcut", onShortcut);
  }, []);

  const handleTabDrop = (e, movingId, targetId) => {
    if (!movingId || movingId === targetId) return;
    const rect = e.currentTarget?.getBoundingClientRect?.() || { left: 0, width: 0 };
    const insertAfter = Number(e.clientX) > rect.left + rect.width / 2;
    updateTabIds((prior) => {
      const filtered = prior.filter((id) => id !== movingId);
      const targetIdx = filtered.indexOf(targetId);
      if (targetIdx < 0) return prior;
      filtered.splice(targetIdx + (insertAfter ? 1 : 0), 0, movingId);
      return filtered;
    });
  };

  const handleTabKeyDown = (e) => {
    if (!openTabs.length) return;
    const tabHolder = e.target?.closest?.("[data-tab]");
    const curTabId = tabHolder?.dataset?.tab;
    const focusedIdx = openTabs.findIndex((t) => t.id === curTabId);
    if (focusedIdx < 0) return;
    if (e.key === "Delete") {
      e.preventDefault?.();
      handleCloseTab(openTabs[focusedIdx]);
      return;
    }
    const len = openTabs.length;
    const stepMap = {
      Home: 0,
      End: len - 1,
      ArrowLeft: (focusedIdx - 1 + len) % len,
      ArrowRight: (focusedIdx + 1) % len,
    };
    if (!Object.hasOwn(stepMap, e.key)) return;
    e.preventDefault?.();
    const nextTab = openTabs[stepMap[e.key]];
    e.currentTarget?.querySelector?.(`[data-tab="${nextTab.id}"] button`)?.focus?.();
    onSelectChat?.(nextTab.id);
  };

  return h(
    "header",
    { className: "sciauto-top-strip text-xs" },
    h(
      "div",
      { className: "sciauto-top-left" },
      h(
        Button,
        {
          size: "icon-sm",
          variant: "ghost",
          "aria-label": leftCollapsed ? "展开左栏" : "折叠左栏",
          "aria-expanded": !leftCollapsed,
          "data-sciauto-tip": leftCollapsed ? "展开左侧导航栏" : "收起左侧导航栏",
          onClick: onToggleLeft,
        },
        h(PanelLeftSvg, { className: "size-3.5" }),
      ),
      h(
        "nav",
        { "aria-label": "打开的会话", onKeyDown: handleTabKeyDown, className: "sciauto-pill-tabbar no-scrollbar" },
        openTabs.length > 0
          ? openTabs.map((c) => {
              const active = c.id === curCid;
              return h(
                "div",
                {
                  key: JSON.stringify([curPid,c.id]),
                  "data-tab": c.id,
                  "data-active": String(active),
                  ...tabDrag(c.id, (source,e) => handleTabDrop(e, source, c.id)),
                  className: "sciauto-session-tab",
                },
                h(
                  "button",
                  {
                    type: "button",
                    "data-task-pill": c.id,
                    "data-active": String(active),
                    "aria-current": active ? "page" : undefined,
                    onClick: () => onSelectChat?.(c.id),
                    "data-sciauto-tip": c.title || "未命名任务",
                    className: "sciauto-task-pill",
                  },
                  h(TaskStatusGlyph, { chat: c, className: "size-3 shrink-0" }),
                  h("span", { className: "truncate" }, c.title || "未命名任务"),
                ),
                h(
                  "button",
                  {
                    type: "button",
                    "data-close-tab": c.id,
                    "aria-label": `关闭标签 ${c.title || "未命名任务"}`,
                    "data-sciauto-tip": "关闭此标签页",
                    onClick: (ev) => {
                      ev?.stopPropagation?.();
                      handleCloseTab(c);
                    },
                    className: "sciauto-session-tab-close",
                  },
                  h(CloseXSvg, { className: "size-3" }),
                ),
              );
            })
          : h(
              "span",
              { "data-active": "true", className: "sciauto-task-pill" },
              h(StatusIdleCircleSvg, { className: "size-3 shrink-0 text-muted-foreground" }),
              h("span", { className: "truncate" }, sessionTitle || projectTitle || "新对话"),
            ),
        writable &&
          onNewChat &&
          h(
            "button",
            {
              type: "button",
              "aria-label": "新建任务标签",
              "data-sciauto-tip": "新建并行任务标签",
              onClick: onNewChat,
              className: "sciauto-pill-tab-plus",
            },
            h(PlusSvg, { className: "size-3.5" }),
          ),
      ),
    ),
    h(
      "div",
      { className: "sciauto-top-right" },
      criticalNodeSlot,
      catalog?.error &&
        h(
          "button",
          {
            type: "button",
            "aria-label": retryTip,
            "data-sciauto-tip": `${retryTip} (${catalog.error})`,
            onClick: onRetryCatalog,
            className: "sciauto-icon-action text-amber-500",
          },
          h(RefreshSvg, { className: "size-3.5" }),
        ),
      !composerMounted &&
        h(
          "button",
          {
            type: "button",
            "data-context-meter-pill": "true",
            "aria-label": "上下文水位与交接单检视",
            onClick: onOpenContext,
            "data-sciauto-tip": `上下文水位 ${utilPct === null ? "待采样" : utilPct + "%"}`,
            className: "sciauto-composer-ctx-btn",
          },
          h(RadialContextMeter, { pct: utilPct, softPct, hardPct, size: 15, strokeWidth: 2 }),
        ),
      !composerMounted &&
        !sideChatOpen &&
        h(
          "button",
          {
            type: "button",
            "data-floating-btw": "true",
            "aria-label": "打开侧边快问 (/btw)",
            "data-sciauto-tip": "旁路快问 (/btw)",
            onClick: onOpenSideChat,
            className: "sciauto-floating-btw",
          },
          h(SparklesSvg, { className: "size-3.5" }),
        ),
      h(
        Button,
        {
          size: "icon-sm",
          variant: "ghost",
          "data-tour-trigger": "true",
          "aria-label": "打开交互教程指南",
          "data-sciauto-tip": "新手指南 · 继续上次浏览",
          onClick: () => onOpenTour?.(),
        },
        h(CompassGuideSvg, { className: "size-3.5" }),
      ),
      h(
        Button,
        {
          size: "icon-sm",
          variant: "ghost",
          "aria-label": "切换底部终端",
          "data-sciauto-tip": "交互式科研终端 (Ctrl+`)",
          onClick: onToggleTerminal,
        },
        h(TerminalSvg, { className: "size-3.5" }),
      ),
      h(ProcessMonitorTrigger, {
        totalActive: procSummary?.totalActive,
        safeMode: Boolean(procSummary?.safeMode),
        onClick: onOpenProcessMonitor,
      }),
      h(
        Button,
        {
          size: "icon-sm",
          variant: rightCollapsed ? "ghost" : "secondary",
          "aria-label": rightCollapsed ? "展开右栏" : "折叠右栏",
          "aria-expanded": !rightCollapsed,
          "data-sciauto-tip": rightCollapsed ? "展开右侧分栏工作台" : "收起右侧分栏工作台",
          onClick: onToggleRight,
        },
        h(PanelRightSvg, { className: "size-3.5" }),
      ),
    ),
  );
}

export const EFFORT_TIERS = [
  ["default", "默认", "按模型默认策略"],
  ["low", "低", "快速响应"],
  ["medium", "中", "均衡思考"],
  ["high", "高", "深度推理"],
  ["xhigh", "极高", "多步严密推演"],
  ["max", "极限", "长链极限求证"],
];

const AGENT_COLLAB_MODES = [
  ["single", "单智能体", "直接执行", SparklesSvg],
  ["plan", "先审方案", "确认后执行", TargetSvg],
  ["dual", "双智能体", "主副模型互审", PeerReviewSvg],
  ["multi", "多智能体", "并行子任务协同", SwimlaneSvg],
];

const CTX_SEGMENT_LABELS = [
  ["system_and_rules", "system", "系统与规则"],
  ["instructions", "instructions", "工程指令"],
  ["memory", "memory", "研究记忆"],
  ["tool_io", "tools", "工具输出"],
  ["conversation", "history", "对话历史"],
  ["attachments", "attachments", "附件文本"],
  ["figures_vision", "images", "图像输入"],
];

function ReviewerChoice({id,title,selected,disabled,onSelect}){
  const checked=selected===id;
  return h("button",{type:"button",role:"menuitemradio","data-session-opt-reviewer":id,
    "aria-checked":checked,"data-active":String(checked),disabled,
    onClick:()=>onSelect?.(id),className:"sciauto-composer-menu-row"},
    h("span",{className:"truncate"},title),checked&&h(CheckSvg,{className:"size-3.5 shrink-0"}));
}

function ReviewerChoices({models,primary,selected,auto,onSelect,disabled}){
  const rows=models.filter(item=>item.id&&item.id!==primary);
  const title=auto?`自动异构配对 (${shortModelDisplay(auto,models)})`:"自动配对审校副模型";
  return h(React.Fragment,null,
    h("div",{className:"sciauto-composer-menu-section"},"独立审校副模型配对"),
    h("div",{className:"sciauto-session-opt-reviewer-list"},
      rows.length?h(ReviewerChoice,{id:"",title,selected,onSelect,disabled}):
        selected===null?h(ReviewerChoice,{id:"",title:"清除失效选择，仅使用主模型",selected,onSelect,disabled}):
        h("span",{className:"text-xs text-muted-foreground"},"当前目录没有其他可用模型，将仅使用主模型"),
      rows.map(m=>h(ReviewerChoice,{key:m.id,id:m.id,title:officialOptionLabel(m)||m.label||m.id,selected,onSelect,disabled}))));
}

function teamModelLabel(m) {
  return officialOptionLabel(m) || (m.label && m.label!==m.id ? m.label+" · "+m.id : m.id);
}

function teamPicker(title, value, choices, disabled, change) {
  return h("label",{className:"sciauto-composer-menu-row"},
    h("span",{className:"shrink-0"},title),
    h("select",{"aria-label":title,value,disabled,onChange:e=>change(e.target.value),
      className:"min-w-0 flex-1 truncate bg-transparent text-xs"},
      h("option",{value:""},title==="分析模型"?"使用默认规则":"请选择独立审校模型"),
      choices.map(m=>h("option",{key:m.id,value:m.id},teamModelLabel(m)))));
}

const REVIEW_DISABLED = "此会话审校已关闭，不自动分派子任务";

function AdaptiveChoice({label,checked,disabled,onClick,model}) {
  return h("button",{type:"button",role:"checkbox","aria-label":label,"aria-checked":String(checked),
    "data-active":String(checked),"data-adaptive-model":model,disabled,onClick,title:label,className:"sciauto-composer-menu-row"},
    h("span",{className:"truncate"},label),checked && h(CheckSvg,{className:"size-3.5 shrink-0"}));
}

function TeamRateRow({model,team,disabled,onChange}) {
  const price=team.prices?.find(p=>p.model===model.id);
  const label=teamModelLabel(model);
  function field(side,title) {
    return h("input",{type:"text",inputMode:"decimal",autoComplete:"off",disabled,
      ["data-team-"+side+"-price"]:model.id,"aria-label":label+" "+title+"单价",placeholder:title,value:price?.[side]??"",
      className:"min-w-0 flex-1 rounded border bg-transparent px-2 py-1 text-xs",
      onChange:e=>onChange(changeTeamPrice(team,model.id,side,e.target.value))});
  }
  return h("div",{className:"space-y-1 px-2 text-xs"},h("div",{className:"break-words"},label),
    h("div",{className:"flex gap-2"},field("input","输入"),field("output","输出")));
}

function TeamAdvanced({team,models,disabled,onChange}) {
  const warning=teamOptionError(team);
  const rows=[team.primary,...team.models].map(id=>models.find(m=>m.id===id)).filter(Boolean);
  return h("details",{"data-team-advanced":"true",className:"space-y-2 text-xs"},
    h("summary",{className:"cursor-pointer px-2 py-1"},"历史表现、输出目标与单价",warning && " · 待修正"),
    h(AdaptiveChoice,{label:"按本工程历史表现优化分工",checked:team.learn===true,disabled,
      onClick:()=>onChange(changeTeamOption(team,{learn:!team.learn}))}),
    h("p",{className:"px-2 text-muted-foreground"},
      "仅本轮启用。从本工程最近 64 次任务中，参考近 180 天同主题、同模型渠道的成功率、用量和人工评价。至少 3 条有效记录才影响分工。可评价本轮意见，供后续启用此功能时参考。"),
    h("label",{className:"sciauto-composer-menu-row"},"每路输出目标（Token）",
      h("input",{"aria-label":"每路输出目标（Token）",type:"text",inputMode:"numeric",autoComplete:"off",disabled,
        className:"w-20 rounded border bg-transparent px-2 py-1 text-xs",value:team.maxOutputTokens??DEFAULT_ROLE_TOKENS,
        onChange:e=>onChange(changeTeamOption(team,{maxOutputTokens:e.target.value}))})),
    h("p",{className:"px-2 text-muted-foreground"},
      MIN_ROLE_TOKENS+" 至 "+DEFAULT_ROLE_TOKENS+"。部分渠道可能忽略输出目标，Codex 不接收此参数。此设置无法限制计费。"),
    h("p",{className:"px-2 text-muted-foreground"},
      "本轮单价（美元／百万 Token）。按渠道回报的输入、输出用量估算，不单独折算缓存费用。留空时成本未知，免费请填 0。"),
    rows.map(model=>h(TeamRateRow,{key:model.id,model,team,disabled,onChange})),
    warning && h("p",{role:"alert",className:"px-2"},warning));
}

function AdaptiveOptions({models,primary,team,disabled,onChange,warning}) {
  if (warning) return h("p",{className:"px-2 text-xs",role:"alert"},warning,"请先取消组队再重新开启。");
  const {maxAgents,models:extra}=team;
  const candidates=models.filter(m=>m.id && m.id!==primary);
  const update=model=>onChange(changeTeamOption(team,{models:extra.includes(model)?extra.filter(id=>id!==model):[...extra,model]}));
  return h(React.Fragment,null,
    h("label",{className:"sciauto-composer-menu-row"},"本轮最多角色数",
      h("select",{"aria-label":"本轮最多角色数",disabled,value:maxAgents,
        className:"bg-transparent text-xs",onChange:e=>onChange(changeTeamOption(team,{maxAgents:Number(e.target.value)}))},
        ADAPTIVE_LIMITS.map(n=>h("option",{key:n,value:n},n)))),
    h("div",{className:"px-2 text-xs text-muted-foreground","data-team-policy":"adaptive"},
      "仅本轮授权。主模型始终可用，简单任务由它单独处理。子任务只接收目标文字和分工要求，不能读取工程文件或附件。",
      "按当前权限执行，首轮最多额外发起 "+maxAgents+" 次模型请求，再由主模型汇总。"),
    candidates.length>0 && h("div",{className:"sciauto-composer-menu-section"},"允许的其他模型（可选 "+extra.length+"/"+MAX_EXTRA_MODELS+"）"),
    candidates.length>0 && h("div",{className:"sciauto-session-opt-reviewer-list"},
      candidates.map(m=>h(AdaptiveChoice,{key:m.id,model:m.id,label:teamModelLabel(m),checked:extra.includes(m.id),
        disabled:disabled || (extra.length>=MAX_EXTRA_MODELS && !extra.includes(m.id)),onClick:()=>update(m.id)}))),
    h(TeamAdvanced,{team,models,disabled,onChange}));
}

function TeamSettings({team,warning,onSelectAdaptive,adaptiveOnly,...props}) {
  const adaptive=team?.mode==="adaptive";
  return h(React.Fragment,null,
    h("div",{className:"sciauto-composer-menu-section"},"并行分派"),
    onSelectAdaptive && h(AdaptiveChoice,{label:"按任务自动组队",checked:adaptive,disabled:props.disabled,
      onClick:()=>onSelectAdaptive(adaptive?null:{maxAgents:ADAPTIVE_LIMITS[0],models:[]})}),
    adaptive ? h(AdaptiveOptions,{...props,team,warning,onChange:onSelectAdaptive})
      : !adaptiveOnly && h(TeamChoices,{...props,selected:team?.analyst||""}));
}

function TeamChoices({models, primary, selected, reviewer, disabled, reviewDisabled, onSelect}) {
  const inactive=reviewDisabled && !selected;
  return h(React.Fragment,null,
    teamPicker("分析模型",selected,models,disabled,id=>onSelect?.(id,id && reviewer!==id ? reviewer : "")),
    teamPicker("审校模型",reviewer,models.filter(m=>m.id!==primary && m.id!==selected),disabled,
      id=>onSelect?.(selected || (id ? primary : ""),id)),
    h("div",{className:"px-2 text-xs text-muted-foreground","data-team-policy":inactive?"off":selected?"selected":"auto"},
      inactive ? REVIEW_DISABLED+"。可手动指定团队。" : selected ? "指定团队后，两路分别处理本次目标，主模型综合。"
        : "通用目标明确要求并行核查两项独立内容时，可由同一主模型在两个上下文中分别处理。可另选审校模型。目标限制请求次数或费用时不自动分派。",
      !inactive && "首轮子任务只接收目标文字，不能读取工程文件，按当前权限执行，可能额外发起 2 次模型请求。"));
}

function adaptivePreview(team, models) {
  const warning=teamOptionError(team);
  if (warning) return warning;
  const routes=team.models.map(id=>shortModelDisplay(id,models));
  return "本轮自动组队 · "+(routes.length?"主模型及 "+routes.join("、"):"仅主模型")
    +" · 首轮最多额外发起 "+team.maxAgents+" 次请求"
    +" · 每路输出目标 "+(team.maxOutputTokens??DEFAULT_ROLE_TOKENS)+" Token"
    +(team.learn?" · 参考本工程历史表现":"");
}

function goalPreview(team, models, reviewer, reviewDisabled, warning) {
  if (warning) return warning;
  if (team?.mode==="adaptive") return adaptivePreview(team,models);
  if (reviewDisabled && !team && !reviewer) return REVIEW_DISABLED;
  const route = team ? "并行分析 "+shortModelDisplay(team.analyst,models)+" · 审校 "+(reviewer||"待选择")
    : reviewer ? "按需分派 · 审校 "+reviewer : "按需分派 · 同一主模型分开处理";
  return route+" · 首轮可能额外发起 2 次请求";
}

function modelHint(catalog,sessionModel) {
  if (catalog.error) return "模型列表读取失败，草稿已保留。";
  if (!catalog.items?.length) return "没有可用模型，请先配置连接。";
  return sessionModel ? "当前模型不可用，请在下方重新选择。" : "请在下方选择一个模型后发送。";
}

function officialAttachmentPreview(files) {
  const parts=[];
  if (files.some(file=>/\.(png|jpe?g|webp)$/i.test(file.name))) parts.push("图片");
  if (files.some(file=>/\.(pdf|docx)$/i.test(file.name))) parts.push("提取的论文正文");
  if (files.some(file=>/\.(tex|typ|md)$/i.test(file.name))) parts.push("论文源码");
  if (files.some(file=>/\.bib$/i.test(file.name))) parts.push("参考文献文本");
  return parts.length ? "文件名、"+parts.join("、")+"将发送给所选模型" : "";
}

function officialPageHint(model, files, mode, draft) {
  if (!isOfficialModel(model) || mode === "multi" || /^\s*\/goal\s*$/i.test(draft)) return null;
  const pdfs = files.filter(file=>/\.pdf$/i.test(file.name));
  if (pdfs.length !== 1) return null;
  const ref = pdfs[0].ref;
  if (!ref?.stagedReceipt || !ref.stagedPath) return null;
  return h("div",{className:"sciauto-compose-guidance", role:"note"},
    h("span",null,"按 PDF 实际页码选读，可加 ",h("code",null,"@pages:2,4-6"),"，与正文用空格隔开。省略时按默认规则读取。"));
}

function ComposerGuidance({catalog, writable, sessionModel, onManageModels, onReloadModels}) {
  if (catalog?.trialRestricted) return h("div",{className:"sciauto-compose-guidance",role:"status"},
    "隔离试用不连接模型。可浏览示例工作流和新建临时项目，退出试用后不保留。");
  if (catalog?.retry) return null;
  if (writable === false) return h("div",{className:"sciauto-compose-guidance",role:"status"},"项目只读，无法发送消息。");
  if (!catalog) return h("div",{className:"sciauto-compose-guidance",role:"status"},"正在读取模型列表…");
  return h("div",{className:"sciauto-compose-guidance",role:"status"},
    h("span",null,modelHint(catalog,sessionModel)),
    onManageModels && h(Button,{variant:"outline",size:"sm",onClick:onManageModels},"配置模型"),
    onReloadModels && h(Button,{variant:"ghost",size:"sm",onClick:onReloadModels},"重新加载"));
}

// Keep this draft-only approximation in step with workbench.skill_sources._est_tokens.
function draftTokenEstimate(text) {
  let count = 0;
  for (const ch of text) count += ch >= "一" && ch <= "\u9fff" ? 0.65 : 1 / 3.8;
  return Math.max(1, Math.round(count));
}

function useMentionHits(selection, suffix, provided) {
  const { client, project, chat } = selection;
  const [reply, publish] = React.useState(null);
  // Compare request identity so even reopening the same chat invalidates earlier results.
  const search = React.useMemo(() => {
    if (!client || !project || suffix === null) return null;
    const [scope, query] = suffix.includes(":") ? suffix.split(":", 2) : ["", suffix];
    return { project, op: "r16-mentions", args: { chat, scope: scope || null, query, limit: 8 } };
  }, [selection, suffix]);

  React.useEffect(() => {
    if (!search) { publish(null); return; }
    let live = true;
    client.scopedRequest("mentions", "lab-resources", search).then(({ stale, data }) => {
      if (live && !stale) publish({ search, items: data?.items });
    }).catch(() => { if (live) publish(null); });
    return () => { live = false; client.abortScope("mentions"); };
  }, [client, search]);
  if (!client) return provided;
  return reply?.search === search ? reply.items : [];
}

function mentionChoices(suffix, hits) {
  const low = suffix.toLowerCase();
  const scopes = MENTION_SCOPES.filter(([prefix]) => prefix.slice(1).startsWith(low)).map(([token, desc]) => ({
    token, label: token, desc, keepOpen: true,
  }));
  const items = (Array.isArray(hits) ? hits : []).map(hit => {
    const value = hit.kind === "file" || hit.kind === "folder"
      ? encodeURIComponent(hit.value).replaceAll(")", "%29") : hit.value;
    const token = hit.kind === "memory" && hit.value && hit.version
      ? "@memory:"+encodeURIComponent(hit.value)+"#"+encodeURIComponent(hit.version)+" "
      : (hit.mentionToken || "@"+hit.kind+":"+value) + " ";
    const label = String(hit.label || "").startsWith("@") ? hit.label : "@"+hit.kind+":"+(hit.label || hit.value);
    return { token, label, desc: hit.subtitle || hit.kind || "工程引用" };
  });
  return [...items, ...scopes].slice(0, 10);
}

function completionChoices(draft, suffix, hits) {
  if (suffix !== null) return mentionChoices(suffix, hits);
  if (!draft.startsWith("/") || draft.includes(" ")) return [];
  return SLASH_COMMANDS.filter(([cmd]) => cmd.trim().startsWith(draft.trim())).map(([token, desc]) => ({
    token, label: token.trim(), desc, keepOpen: token.endsWith(" "),
  }));
}

function ComposerChoices({ slash, items, active, pick }) {
  const popup = slash ? { "aria-label": "斜杠命令补全", "data-slash-popover": "true" }
    : { "aria-label": "精准上下文引用补全", "data-mention-popover": "true" };
  return h("div", { ...popup, role: "listbox", className: "sciauto-suggest-popover" },
    items.map((item, i) => h("button", {
      key: item.token+"-"+i, type: "button", role: "option", "aria-selected": active === i,
      "data-active": String(active === i), "data-sciauto-tip": item.desc,
      onClick: () => pick(item), className: "sciauto-suggest-item",
    }, h("code", { className: "sciauto-suggest-key font-mono" }, item.label),
    (slash || item.keepOpen) && h("span", { className: "sciauto-suggest-desc truncate" }, item.desc))));
}

function useComposerChoices({ draft, onSetDraft, projectId, sessionId, writable, mentionOwner, mentionClient, mentionHits }) {
  const [index, select] = React.useState(0), [dismissed, dismiss] = React.useState(null);
  const selection = React.useMemo(() => ({ client: mentionClient, project: projectId, chat: sessionId }),
    [mentionClient, mentionOwner, projectId, sessionId, writable]);
  const suffix = draft.match(/(?:^|\s)@([^\s@#]{0,256})$/u)?.[1] ?? null;
  const hits = useMentionHits(selection, suffix, mentionHits);
  const items = completionChoices(draft, suffix, hits);
  React.useEffect(() => select(0), [selection, draft, items.length]);
  const slash = suffix === null;
  const expanded = items.length > 0 && !(dismissed?.selection === selection && dismissed.draft === draft);
  const active = items.length ? index % items.length : 0;

  function pick(item) {
    const next = slash ? item.token : draft.slice(0, -suffix.length - 1) + item.token;
    onSetDraft?.(next);
    dismiss(item.keepOpen ? null : { selection, draft: next });
  }

  function handle(event) {
    if (!expanded) return false;
    const { key } = event;
    if (key === "ArrowDown" || key === "ArrowUp") {
      const delta = key === "ArrowDown" ? 1 : -1;
      select(i => (i + delta + items.length) % items.length);
    } else if (key === "Escape") {
      dismiss({ selection, draft });
    } else if (key === "Tab" || (key === "Enter" && !event.shiftKey)) {
      if (slash && items.some(item => item.token === draft)) return false;
      pick(items[active]);
    } else return false;
    event.preventDefault?.();
    return true;
  }
  return { expanded, handle, menu: expanded && h(ComposerChoices, { slash, items, active, pick }) };
}

export function ResearchComposerDock({
  draft,
  stagedFiles = [],
  mentionHits = [],
  mentionOwner,
  mentionClient,
  mentionPopoverSlot = null,
  contextBreakdown = null,
  permPreset,
  effortLevel,
  agentMode = "single",
  reviewDisabled = false,
  reviewerModel = "",
  reviewerSelection = null,
  teamSelection = null,
  onSelectTeam,
  onSelectAdaptive,
  sessionId = "",
  sessionModel = "",
  catalog = null,
  catalogReady = false,
  switchingModel = false,
  catalogItems = [],
  utilPct = null,
  softPct = 75,
  hardPct = 82,
  sessionActive,
  sessionStopId,
  stopping,
  sending,
  writable,
  spotlight = false,
  request,
  projectId = "",
  onReloadModels,
  onSetDraft,
  onRemoveStaged,
  onStageLocalFile,
  onDropFiles,
  onChooseModel,
  onChangeAgentMode,
  onChangePreset,
  onChangeEffort,
  onChangeReviewer,
  onOpenSideChat,
  onCompactContext,
  onOpenContext,
  onOpenConnectors,
  connectorSelection,
  connectorBlock,
  toolBlock,
  onSelectConnector,
  onManageModels,
  onOpenInstructions,
  onStopTurn,
  onSubmitPrompt,
  submitBlocked,
  preparingFiles,
  showSetup = false,
}) {
  const [dragOver, setDragOver] = React.useState(false);
  const [activeMenu, setActiveMenu] = React.useState(""); // "" | "session" | "context"
  const sessionMenuRef = React.useRef(null);
  React.useLayoutEffect(()=>setActiveMenu(""),[projectId,sessionId]);
  const [craft, setCraft] = React.useState(() => syncProseCraftDom(readProseCraft()));
  const choices = useComposerChoices({ draft, onSetDraft, projectId, sessionId, writable, mentionOwner, mentionClient, mentionHits });

  React.useLayoutEffect(() => {
    const menu = sessionMenuRef.current;
    if (activeMenu !== "session" || !menu?.getBoundingClientRect) return;
    const stage = menu.closest(".sciauto-open-center-stage");
    const fitMenu = () => {
      const top = Math.max(0, stage?.getBoundingClientRect().top ?? 0);
      const available = Math.floor(menu.getBoundingClientRect().bottom - top - 8);
      menu.style.setProperty("--sciauto-session-menu-room", Math.max(0, available) + "px");
    };
    fitMenu();
    window.addEventListener("resize", fitMenu);
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(fitMenu) : null;
    const stream = stage?.querySelector(".sciauto-stream-scroll");
    if (stream) observer?.observe(stream);
    return () => {
      window.removeEventListener("resize", fitMenu);
      observer?.disconnect();
    };
  }, [activeMenu]);

  React.useEffect(() => {
    syncProseCraftDom(craft);
    if (typeof window === "undefined" || typeof window.addEventListener !== "function") return;
    const onSync = () => setCraft(syncProseCraftDom(readProseCraft()));
    window.addEventListener("sciauto-prose-craft-changed", onSync);
    return () => window.removeEventListener?.("sciauto-prose-craft-changed", onSync);
  }, []);


  React.useEffect(() => {
    if (!activeMenu || typeof window === "undefined") return;
    const onKey = (ev) => {
      if (ev.key === "Escape") setActiveMenu("");
    };
    const onDown = (ev) => {
      const target = ev.target;
      if (target?.closest && !target.closest("[data-composer-popover-host]")) {
        setActiveMenu("");
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onDown);
    };
  }, [activeMenu]);

  const allModels = catalog?.items?.length > 0 ? catalog.items : catalogItems;
  const activeModelId = sessionModel || recommendedModelId(catalog) || "";
  const activeModelObj = allModels.find((m) => m.id === activeModelId) || null;
  const modelDisplay = shortModelDisplay(activeModelId, allModels);
  const effortInfo = catalogModel(catalog,activeModelId) || activeModelObj;
  const {levels, value:normEffort, reason:effortReason} = effortForModel(effortInfo,effortLevel);
  const supportsEffort = levels.length > 0;
  const effortRow = EFFORT_TIERS.find(([k]) => k === normEffort) || EFFORT_TIERS[3];
  const effortLabel = supportsEffort ? effortRow[1] : "默认";

  const requestedReviewer = reviewerModel;
  reviewerModel = resolveReviewerModel(activeModelId,{items:allModels,version:catalog?.version},requestedReviewer,"single",reviewerSelection)||"";
  const staleReviewer = requestedReviewer && !reviewerModel;
  const effectiveAgentMode = reviewerModel && agentMode === "single" ? "dual" : agentMode || "single";
  const agentRow = AGENT_COLLAB_MODES.find(([k]) => k === effectiveAgentMode) || AGENT_COLLAB_MODES[0];
  const autoPairedId = resolveReviewerModel(activeModelId,{items:allModels},"",effectiveAgentMode);
  const reviewerShort = staleReviewer ? "请重新选择" : reviewerModel
    ? shortModelDisplay(reviewerModel, allModels)
    : autoPairedId
      ? shortModelDisplay(autoPairedId, allModels)
      : "";

  const permShort = PERMISSION_PRESETS.find(([id]) => id === permPreset)?.[1] ||
    (permPreset === "custom" ? "自定义" : "继承");
  const draftTokens = React.useMemo(() => draftTokenEstimate(draft || ""), [draft]);
  const {mode:submitMode} = promptMode({agentMode:effectiveAgentMode},draft?.trim()||"");
  const adaptive=teamSelection?.mode==="adaptive";
  const teamWarning = adaptive && adaptiveWarning(teamSelection,projectId,sessionId,catalog,activeModelId);
  const teamSettings = effectiveAgentMode==="multi" ? onSelectTeam : (submitMode==="multi" || adaptive) && onSelectAdaptive;
  const extraCalls = ["multi", "dual"].includes(submitMode);
  const nearLimit = Number.isFinite(utilPct) && utilPct >= (softPct ?? 75);
  const preview = [];
  const hint=connectorHint(draft,submitMode,{blocked:connectorBlock,selected:connectorSelection,toolBlock});
  if (hint) preview.push(hint);
  if (draft?.trim() && !sending && !switchingModel && !submitBlocked && writable &&
      (draftTokens >= 1000 || extraCalls || adaptive || staleReviewer || stagedFiles.length || nearLimit ||
       ["auto_edit", "sandbox_auto", "custom"].includes(permPreset) || /@(skill|mcp)\b/i.test(draft))) {
    preview.push("草稿约 " + draftTokens + " Token（未计入历史、附件和工具）", "权限 " + permShort);
    const attachmentNote = isOfficialModel(activeModelObj) && officialAttachmentPreview(stagedFiles);
    if (attachmentNote) preview.push(attachmentNote);
    if (adaptive && submitMode!=="multi") preview.push("请恢复 /goal 或取消本轮自动组队");
    else if (staleReviewer) preview.push(REVIEWER_UNAVAILABLE);
    else if (submitMode==="multi") {
      preview.push(goalPreview(teamSelection, allModels, reviewerModel && reviewerShort, reviewDisabled,teamWarning));
    } else if (extraCalls) preview.push(agentRow[1] + "可能产生额外调用");
    if (nearLimit) preview.push("上下文已用 " + Math.round(utilPct) + "%");
  }
  const activeStyleRow = RESPONSE_STYLES.find(([id]) => id === craft.style) || null;
  const toggleMenu = (key) => setActiveMenu((cur) => (cur === key ? "" : key));

  const segs = contextBreakdown?.segments || {};
  const totalTok = contextBreakdown?.totalTokens;
  const winTok = contextBreakdown?.windowTokens;
  const dynamicWindowLabel =
    formatCompactTokens(activeModelObj?.window) ||
    formatCompactTokens(activeModelObj?.contextWindow || winTok) ||
    "按所选模型动态分配";
  const showPctText = utilPct !== null && utilPct >= 65;

  const sessionBadges = [];
  if (effectiveAgentMode !== "single") sessionBadges.push(agentRow[1]);
  if (supportsEffort && normEffort !== "default" && normEffort !== "high") sessionBadges.push(`推理:${effortLabel}`);
  if (activeStyleRow) sessionBadges.push(activeStyleRow[1]);
  const sessionTriggerText = sessionBadges.length > 0 ? `会话选项 · ${sessionBadges.slice(0, 2).join(" · ")}` : "会话选项";
  const sessionTriggerTip = `模式：${agentRow[1]}${reviewerShort ? `（审校：${reviewerShort}）` : ""} · 推理：${effortLabel} · 权限：${permShort} · 上下文：${dynamicWindowLabel}`;

  return h(
    "footer",
    { className: "sciauto-composer-dock" },
    h(
      "div",
      {
        "data-tour-anchor": "composer",
        "data-tour-spotlight": spotlight ? "true" : undefined,
        "data-drag-over": dragOver ? "true" : undefined,
        onDragOver: (e) => {
          e.preventDefault?.();
          if (!dragOver) setDragOver(true);
        },
        onDragLeave: () => setDragOver(false),
        onDrop: (e) => {
          e.preventDefault?.();
          setDragOver(false);
          const dropped = Array.from(e.dataTransfer?.files || []);
          if (dropped.length) onDropFiles?.(dropped);
        },
        className: "sciauto-composer-box sciauto-composer",
      },
      preparingFiles ? h("div",{className:"sciauto-compose-guidance",role:"status"},"正在准备附件…") :
      switchingModel ? h("div",{className:"sciauto-compose-guidance",role:"status"},"正在切换模型…") :
        (showSetup || Boolean(draft.trim())) && !sending && !stopping && (submitBlocked || writable === false) &&
        h(ComposerGuidance,{catalog,writable,sessionModel,onManageModels,onReloadModels}),
      preview.length > 0 && h("div", {className:"sciauto-compose-guidance flex-wrap", "data-execution-preflight":"true"}, preview.join(" · ")),
      connectorSelection && h(ConnectorNotice,{selected:connectorSelection,onSelect:onSelectConnector,mode:submitMode}),
      stagedFiles.length > 0 &&
        h(
          "div",
          { className: "flex flex-wrap gap-1.5" },
          stagedFiles.map((f, idx) =>
            h(
              "span",
              { key: `${f.name || "file"}-${idx}`, className: "sciauto-chip font-mono" },
              f.name,
              h(
                "button",
                {
                  type: "button",
                  "aria-label": `移除附件 ${f.name}`,
                  onClick: () => onRemoveStaged?.(idx),
                  className: "sciauto-icon-action size-4",
                },
                h(CloseXSvg, { className: "size-2.5" }),
              ),
            ),
          ),
        ),
      writable && !preparingFiles && !switchingModel && !sending && officialPageHint(activeModelObj, stagedFiles, submitMode, draft),
      mentionPopoverSlot,
      choices.menu,
      h("textarea", {
        "aria-label": "研究指令输入框",
        "aria-expanded": choices.expanded,
        rows: 1,
        value: draft,
        onPaste: (event) => {
          if (!writable || !onDropFiles) return;
          // Let the browser insert any accompanying text normally.
          const images = Array.from(event.clipboardData?.files || [])
            .filter(file=>["image/png","image/jpeg","image/webp"].includes(file.type));
          if (images.length) onDropFiles(images);
        },
        onChange: (e) => {
          const val = e.target?.value ?? "";
          if (e.target?.style && Number.isFinite(e.target.scrollHeight)) {
            e.target.style.height = "auto";
            const capped = Math.min(e.target.scrollHeight, 168);
            e.target.style.height = `${capped}px`;
            e.target.style.overflowY = e.target.scrollHeight > 168 ? "auto" : "hidden";
          }
          onSetDraft?.(val);
        },
        onKeyDown: (e) => {
          const composing = Boolean(e.isComposing || e.nativeEvent?.isComposing || e.keyCode === 229);
          if (composing) return;
          if (choices.handle(e)) return;
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault?.();
            if (!sending && !submitBlocked && writable !== false && String(draft || "").trim()) {
              onSubmitPrompt?.();
            }
          }
        },
        placeholder: stopping === "unknown" ? "请先核对上次请求，可继续编辑草稿…" :
          stopping === "unconfirmed" ? "等待状态确认，可继续编辑草稿…" :
          stopping ? "等待任务停止，可继续编辑草稿…" : sending ? "正在处理，可先写下一条指令…" : sessionActive ? "输入补充要求，回车发送…" : "输入研究问题，/ 调用命令，@ 引用上下文…",
        className: "sciauto-composer-textarea",
      }),
      h(
        "div",
        { "data-composer-popover-host": "true", className: "sciauto-composer-toolbar" },
        h(
          "div",
          { className: "sciauto-composer-left" },
          h(
            "label",
            {
              "aria-label": "添加本地附件",
              "data-sciauto-tip": "添加附件",
              className: "sciauto-plus-attach",
            },
            h(PlusSvg, { className: "size-4" }),
            h("input", { type: "file", multiple: true, hidden: true, onChange: onStageLocalFile }),
          ),
          /* 1. 一级模型选择与流量配额框 (Studio Model Picker & Gateway Hub) */
          h(StudioModelPicker, {
            items: allModels,
            capabilities: catalog?.capabilities,
            recommendations: catalog?.recommendations,
            activeModelId,
            activeLabel: activeModelId ? modelDisplay : "",
            writable,
            disabled: switchingModel || (!writable && !catalogReady && Boolean(sessionModel)),
            projectId,
            request,
            onChooseModel: (mId) => {
              setActiveMenu("");
              return onChooseModel?.(mId);
            },
            onManageModels,
            onReloadModels,
            onOpenExternalChange: (isOpen) => {
              if (isOpen) setActiveMenu("");
            },
          }),
          /* 2. 统一会话选项 (Consolidated Session Options: Mode + Reviewer + 6-Tier Effort + Permission + Aa Prose + Dynamic Context) */
          h(
            "div",
            { className: "sciauto-popover-anchor shrink-0" },
            h(
              "button",
              {
                type: "button",
                "data-composer-session-options-trigger": "true",
                "aria-label": "会话选项",
                "aria-expanded": activeMenu === "session",
                onClick: () => toggleMenu("session"),
                "data-sciauto-tip": sessionTriggerTip,
                className: "sciauto-model-pill-trigger",
              },
              h(SlidersSvg, { className: "size-3.5 shrink-0" }),
              h("span", { className: "truncate" }, sessionTriggerText),
              h(ChevronDownSvg, { className: "size-3 shrink-0 opacity-60" }),
            ),
            activeMenu === "session" &&
              h(
                "div",
                {
                  role: "dialog",
                  "aria-label": "会话选项",
                  "data-composer-popover": "session-options",
                  ref: sessionMenuRef,
                  className: "sciauto-model-popover sciauto-session-options-popover",
                },
                h(
                  "div",
                  { className: "sciauto-session-opt-head" },
                  h("strong", { className: "text-xs text-foreground" }, "会话选项"),
                  h(
                    "span",
                    { className: "font-mono text-[11px] text-muted-foreground tabular-nums" },
                    `上下文上限 ${dynamicWindowLabel}${Number(totalTok) > 0 ? ` · 已用 ${Number(totalTok).toLocaleString()} tok` : ""}`,
                  ),
                ),
                h("div", { className: "sciauto-composer-menu-section" }, "执行与多智能体协同模式"),
                h(
                  "div",
                  { className: "sciauto-session-opt-grid-2" },
                  AGENT_COLLAB_MODES.map(([modeKey, lbl, desc, ModeIcon]) =>
                    h(
                      "button",
                      {
                        key: modeKey,
                        type: "button",
                        "data-session-opt-agent": modeKey,
                        disabled: !writable,
                        "data-active": String(effectiveAgentMode === modeKey),
                        "aria-pressed": effectiveAgentMode === modeKey,
                        onClick: () => onChangeAgentMode?.(modeKey),
                        className: "sciauto-session-opt-pill",
                      },
                      h(ModeIcon, { className: "size-3.5 shrink-0 text-muted-foreground" }),
                      h(
                        "span",
                        { className: "min-w-0 flex-1 text-left" },
                        h("span", { className: "block truncate font-medium" }, lbl),
                        h("span", { className: "block truncate text-[10px] text-muted-foreground" }, desc),
                      ),
                      effectiveAgentMode === modeKey && h(CheckSvg, { className: "size-3 shrink-0" }),
                    ),
                  ),
                ),
                teamSettings &&
                  h(TeamSettings,{models:allModels,primary:activeModelId,reviewDisabled,team:teamSelection,warning:teamWarning,onSelectAdaptive,
                    adaptiveOnly:effectiveAgentMode!=="multi",reviewer:teamSelection?reviewerModel:"",
                    disabled:!writable||!catalogReady,onSelect:onSelectTeam}),
                !adaptive && (effectiveAgentMode === "dual" || (effectiveAgentMode === "multi" && !onSelectTeam)) &&
                  h(ReviewerChoices,{models:allModels,primary:activeModelId,selected:staleReviewer?null:reviewerModel,auto:autoPairedId,
                    disabled:!writable,onSelect:onChangeReviewer}),
                h(
                  "div",
                  { className: "sciauto-composer-menu-section" },
                  supportsEffort ? `推理强度（${levels.length+1} 档）` : "推理强度（当前模型固定默认）",
                ),
                h(
                  "div",
                  { className: "sciauto-session-opt-grid-6" },
                  EFFORT_TIERS.map(([val, lbl, desc]) =>
                    h(
                      "button",
                      {
                        key: val,
                        type: "button",
                        "data-session-opt-effort": val,
                        "data-active": String(normEffort === val),
                        "aria-pressed": normEffort === val,
                        disabled: !writable || !supportsEffort || (val !== "default" && !levels.includes(val)),
                        "data-sciauto-tip": val === "default" || levels.includes(val) ? desc : effortReason || "当前模型不支持此档位",
                        onClick: () => onChangeEffort?.(val),
                        className: "sciauto-session-opt-chip",
                      },
                      lbl,
                    ),
                  ),
                ),
                effortReason && h("p",{className:"text-xs text-muted-foreground"},effortReason),
                h("div", { className: "sciauto-composer-menu-section" }, "工具执行权限"),
                h(
                  "div",
                  { className: "sciauto-session-opt-grid-3" },
                  PERMISSION_PRESETS.map(([val, lbl]) =>
                    h(
                      "button",
                      {
                        key: val,
                        type: "button",
                        "data-session-opt-perm": val,
                        disabled: !writable,
                        "data-active": String(permPreset === val),
                        "aria-pressed": permPreset === val,
                        onClick: () => onChangePreset?.(val),
                        className: "sciauto-session-opt-chip",
                      },
                      lbl,
                    ),
                  ),
                ),
                onSelectConnector && h(TurnConnector,{key:projectId,projectId,request,disabled:!writable||sending||switchingModel,
                  mode:submitMode,blocked:connectorBlock,selected:connectorSelection,onSelect:onSelectConnector}),
                h("div", { className: "sciauto-composer-menu-section" }, "阅读排版与回复表达风格 (Aa)"),
                h(
                  "div",
                  { className: "sciauto-session-opt-grid-2" },
                  PROSE_FONTS.map(([id, title, subtitle]) =>
                    h(
                      "button",
                      {
                        key: id,
                        type: "button",
                        "data-prose-font-choice": id,
                        "data-active": String(craft.font === id),
                        "aria-pressed": craft.font === id,
                        disabled: !writable,
                        onClick: () => setCraft(writeProseCraft({ font: id })),
                        className: "sciauto-session-opt-pill",
                      },
                      h(
                        "span",
                        { className: id === "serif" ? "sciauto-prose-font-sample-serif text-xs font-semibold" : "sciauto-prose-font-sample text-xs font-semibold" },
                        "Aa",
                      ),
                      h(
                        "span",
                        { className: "min-w-0 flex-1 text-left" },
                        h("span", { className: "block truncate font-medium" }, title),
                        h("span", { className: "block truncate text-[10px] text-muted-foreground" }, subtitle),
                      ),
                    ),
                  ),
                ),
                h(
                  "div",
                  { className: "sciauto-session-opt-grid-2 pt-1" },
                  RESPONSE_STYLES.map(([id, title, desc]) => {
                    const active = craft.style === id;
                    return h(
                      "button",
                      {
                        key: id,
                        type: "button",
                        "data-response-style-choice": id,
                        "data-active": String(active),
                        "aria-pressed": active,
                        disabled: !writable,
                        "data-sciauto-tip": desc,
                        onClick: () => setCraft(writeProseCraft({ style: active ? "" : id })),
                        className: "sciauto-session-opt-chip",
                      },
                      title,
                    );
                  }),
                ),
                (onOpenConnectors || onOpenInstructions || onCompactContext) &&
                  h(
                    "div",
                    { className: "sciauto-session-opt-footer" },
                    onOpenConnectors &&
                      h(
                        "button",
                        {
                          type: "button",
                          onClick: () => {
                            setActiveMenu("");
                            onOpenConnectors();
                          },
                          className: "sciauto-session-opt-link",
                        },
                        "科研连接器 / MCP",
                      ),
                    onOpenInstructions &&
                      h(
                        "button",
                        {
                          type: "button",
                          onClick: () => {
                            setActiveMenu("");
                            onOpenInstructions();
                          },
                          className: "sciauto-session-opt-link",
                        },
                        "工程指令 (AGENTS.md)",
                      ),
                    onCompactContext &&
                      h(
                        "button",
                        {
                          type: "button",
                          "data-session-opt-compact": "true",
                          onClick: () => {
                            setActiveMenu("");
                            onCompactContext();
                          },
                          className: "sciauto-session-opt-link",
                        },
                        "压缩上下文 (/compact)",
                      ),
                  ),
              ),
          ),
        ),
        h(
          "div",
          { className: "sciauto-composer-right" },
          h(
            "div",
            { className: "sciauto-popover-anchor shrink-0" },
            h(
              "button",
              {
                type: "button",
                "data-context-meter-pill": "true",
                "data-context-micro-ring": "true",
                "aria-label": "上下文用量与七维构成",
                "aria-expanded": activeMenu === "context",
                onClick: () => {
                  toggleMenu("context");
                  onOpenContext?.();
                },
                "data-sciauto-tip": utilPct === null ? "上下文待统计" : `上下文已用 ${utilPct}%` + (softPct == null ? "" : `（软水位 ${softPct}% / 硬水位 ${hardPct}%）`),
                className: "sciauto-composer-ctx-btn",
              },
              h(RadialContextMeter, { pct: utilPct, softPct, hardPct, size: 18, strokeWidth: 2.1 }),
              showPctText && h("span", { className: "font-mono text-[11px] tabular-nums" }, `${utilPct}%`),
            ),
            activeMenu === "context" &&
              h(
                "div",
                {
                  role: "dialog",
                  "aria-label": "上下文窗口与七维占用浮层",
                  "data-context-micro-popover": "true",
                  className: "sciauto-ctx-popover-right",
                },
                h(
                  "div",
                  { className: "flex items-center justify-between gap-2 pb-1.5" },
                  h("strong", { className: "text-xs text-foreground" }, "上下文七维占用"),
                  h(
                    "span",
                    { className: "font-mono text-[11px] text-muted-foreground tabular-nums" },
                    totalTok !== null && winTok !== null
                      ? `${Number(totalTok).toLocaleString()} / ${Number(winTok).toLocaleString()}`
                      : utilPct !== null
                        ? `${utilPct}%`
                        : "尚未发送请求",
                  ),
                ),
                h(
                  "div",
                  { className: "sciauto-ctx-seg-grid" },
                  CTX_SEGMENT_LABELS.map(([k1, k2, lbl]) => {
                    const val = Number(segs[k1] ?? segs[k2] ?? 0);
                    return h(
                      "div",
                      { key: k1, className: "sciauto-ctx-seg-cell" },
                      h("span", { className: "truncate text-muted-foreground" }, lbl),
                      h("code", { className: "font-mono tabular-nums text-foreground" }, val.toLocaleString()),
                    );
                  }),
                ),
                h(
                  "div",
                  { className: "flex items-center justify-between gap-1.5 pt-1" },
                  h("span", { className: "font-mono text-[10px] text-muted-foreground" }, `上限 ${dynamicWindowLabel}` + (softPct == null ? "" : ` · 整理 ${softPct}% · 交接 ${hardPct}%`)),
                  onCompactContext &&
                    h(
                      Button,
                      {
                        size: "sm",
                        variant: "secondary",
                        onClick: () => {
                          setActiveMenu("");
                          onCompactContext();
                        },
                        className: "rounded-full",
                      },
                      "压缩上下文 (/compact)",
                    ),
                ),
              ),
          ),
          h(
            "button",
            {
              type: "button",
              "data-composer-sidechat-trigger": "true",
              "aria-label": "打开旁路快问 (/btw)",
              "data-sciauto-tip": "打开旁路快问抽屉 (/btw)",
              onClick: () => onOpenSideChat?.(),
              className: "sciauto-model-pill-trigger",
            },
            "/btw",
          ),
          sessionActive && writable !== false &&
            sessionStopId &&
            h(
              "button",
              {
                type: "button",
                "aria-label": stopping === "pending" ? "正在请求停止" : stopping ? "等待任务停止" : "停止当前回合",
                "data-sciauto-tip": stopping ? "正在等待任务结束" : "停止",
                disabled: Boolean(stopping),
                onClick: onStopTurn,
                className: "sciauto-stop-circle",
              },
              h(StopSvg, { className: "size-3.5" }),
            ),
          h(
            "button",
            {
              type: "button",
              "data-composer-send": "true",
              "aria-label": stopping === "unknown" ? "待核对上次请求" : sending ? "提交中" : sessionActive ? "发送补充" : "发送研究指令",
              "data-sciauto-tip": "发送 (Enter，换行 Shift+Enter)",
              disabled: sending || !draft.trim() || !writable || submitBlocked,
              onClick: () => onSubmitPrompt?.(),
              className: "sciauto-send-circle",
            },
            h(ArrowUpSendSvg, { className: "size-4" }),
          ),
        ),
      ),
    ),
  );
}

export function RightContextualDock({
  rightWidthPx,
  rightTab,
  tabs,
  isWideSplit = false,
  resizerClassName = "sciauto-dock-resizer",
  SplitResizerComp,
  AccessibleTabsComp,
  onResizePx,
  onSelectTab,
  onCloseDock,
  children,
}) {
  return h(
    "aside",
    {
      "aria-label": "进度交接、分栏工作台与研究记忆侧栏",
      "data-wide-split": String(Boolean(isWideSplit)),
      className: "sciauto-open-right-dock text-xs",
    },
    h(SplitResizerComp, { label: "拖拽调整右侧工作台宽度", valuePx: rightWidthPx, onChangePx: onResizePx, className: resizerClassName }),
    h(
      "div",
      { className: "sciauto-right-dock-header" },
      h(AccessibleTabsComp, { label: "右栏检视页签", items: tabs, activeId: rightTab, onSelect: onSelectTab, className: "flex flex-wrap gap-1" }),
      onCloseDock &&
        h(
          Button,
          {
            size: "icon-sm",
            variant: "ghost",
            "aria-label": "收起右侧检视栏",
            "data-sciauto-tip": "收起右侧分栏工作台",
            onClick: onCloseDock,
            className: "sciauto-right-close-mobile shrink-0",
          },
          h(CloseXSvg, { className: "size-3.5" }),
        ),
    ),
    h("div", { className: "sciauto-right-dock-body" }, children),
  );
}
