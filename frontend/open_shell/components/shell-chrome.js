// Clean-room Achromatic Studio Navigation Rail, Multi-Task Pill-Tab Header, Minimal 2-Row Composer & Split Workbench Dock.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { ProcessMonitorTrigger } from "./sciauto-process-monitor.js";
import { checkPendingHome, checkPendingTurn, supportsModelEffort, resolveReviewerModel } from "../api/turn-submit.js";
import { StudioModelPicker } from "../../ui/model-picker.js";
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
import { WORKSPACE_INFO, searchShortcut } from "./command-palette.js";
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

function TaskStatusGlyph({ chat, isSelected = false, className = "size-3.5 shrink-0" }) {
  if (chat?.active) {
    return h(StatusRunningRingSvg, { className: `${className} sciauto-spin-slow text-foreground`.trim() });
  }
  if (Number(chat?.turnCount) > 0 || chat?.status === "done" || chat?.unread || isSelected) {
    return h(StatusDoneCircleSvg, { className: `${className} text-muted-foreground`.trim() });
  }
  return h(StatusIdleCircleSvg, { className: `${className} text-muted-foreground`.trim() });
}

function shortModelDisplay(modelId = "", items = []) {
  const found = items.find((m) => m.id === modelId);
  let raw = String(found?.label || modelId || "Auto Model").trim();
  if (!found?.label && raw.includes("--")) raw = raw.split("--").pop() || raw;
  if (raw.length <= 18) return raw;
  return raw.slice(0, 16) + "…";
}

function TaskTreeRow({
  chat,
  curPid,
  isSelected,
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
  const statusLabel = chat?.active
    ? "运行中"
    : chat?.updatedLabel || (isSelected ? "当前任务" : "就绪");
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
          onClick: () => onSelectChat?.(chat.id),
          className: "sciauto-chat-row sciauto-task-hit",
        },
        h(
          "span",
          { className: "sciauto-task-line1" },
          h(TaskStatusGlyph, { chat, isSelected }),
          h("span", { className: "truncate sciauto-task-title" }, chat.title || "未命名任务"),
        ),
        h(
          "span",
          { className: "sciauto-task-submeta" },
          h("span", { className: "truncate" }, statusLabel),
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
                await onForkChat(chat.id);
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
                await request("archive", { project: curPid, chat: chat.id, archived: true });
                await onMutateChats?.();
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

function banner(tone, text, label, onClick) {
  const role = tone === "error" ? "alert" : "status";
  const color = tone === "error" ? "sciauto-banner-error" : tone === "warn" ? "sciauto-banner-warn" : "sciauto-banner-ok";
  return h("div", { role, className: color + " flex items-center justify-between gap-2 border-b px-4 py-1 text-xs" },
    h("span", null, text), h(Button, {size:"sm", variant:"ghost", onClick}, label));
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

export function WorkbenchNotices({store, request, onOpenChat, storageView, jumpSurface, draftStore, sending, loadSession}) {
  const {activeProject, session, noticeBanner, errorBanner} = store.getSnapshot();
  const pending = activeProject?.pendingHome;
  const item = pending?.find(p => p.id === session?.id) || pending?.[0];
  const selected = item && item.id === session?.id;
  return h(React.Fragment, null,
    session?.pendingTurn && !sending && banner("warn", "上次发送的消息尚未确认，请核对原任务，避免重复发送。",
      "核对发送状态", () => checkPendingTurn(store, request, session.pendingTurn, draftStore, loadSession)),
    item && banner("warn", `有 ${pending.length} 条首发回执待核对，请先查看原任务，避免重复发送。`,
      selected ? "核对首发状态" : "查看原任务",
      selected ? () => checkPendingHome(store, request, item) : () => onOpenChat(item.id)),
    storageView && h(StorageNotice,{request,view:storageView,jumpSurface}),
    noticeBanner && banner(noticeBanner.tone, noticeBanner.text, "知道了", () => store.patch({noticeBanner:null})),
    errorBanner && banner("error", errorBanner, "关闭", () => store.patch({errorBanner:""})));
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

export function LeftNavigationRail({
  theme,
  routeSurface,
  routeSubSection = "",
  projects = [],
  activeProject = null,
  curPid,
  curCid,
  filteredChats = [],
  chatFilter,
  chatSearch,
  writable,
  request,
  inboxCount = 0,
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
  const [railErr, setRailErr] = React.useState("");
  const [editingChat, setEditingChat] = React.useState(null);
  const [menuChatId, setMenuChatId] = React.useState("");
  const [pinnedOpen, setPinnedOpen] = React.useState(true);
  const [projectsOpen, setProjectsOpen] = React.useState(true);
  const [filterOpen, setFilterOpen] = React.useState(false);
  const [showArchives, setShowArchives] = React.useState(false);
  const [archiveBundle, setArchiveBundle] = React.useState({ projects: [], tasks: [] });
  const sidebarDragRef = React.useRef(null);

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

  async function loadArchives() {
    if (!request) return;
    try {
      const res = await request("archives", {});
      const projRows = Array.isArray(res?.projects) ? res.projects : [];
      const taskRows = Array.isArray(res?.tasks) ? res.tasks : Array.isArray(res) ? res : [];
      setArchiveBundle({ projects: projRows, tasks: taskRows });
    } catch (err) {
      setRailErr(err?.message || "读取归档箱失败");
    }
  }

  async function moveSidebarEntry(kind, item, before) {
    if (!request || !item || !before || item === before) return;
    try {
      await request("move-sidebar", { kind, item, before });
      if (kind === "projects") await onMutateProjects?.();
      else await onMutateChats?.();
    } catch (err) {
      setRailErr(err?.message || "调整排序失败");
    }
  }

  function makeSidebarSortable(kind, id, group) {
    const mime = "application/x-sciauto-sidebar";
    return {
      draggable: Boolean(writable && request),
      "data-sidebar-item": id,
      "data-sidebar-group": group,
      onDragStart: (e) => {
        const payload = JSON.stringify({ kind, id, group });
        sidebarDragRef.current = payload;
        e.dataTransfer?.setData?.(mime, payload);
        if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
      },
      onDragOver: (e) => {
        if (writable) e.preventDefault?.();
      },
      onDrop: (e) => {
        const raw = e.dataTransfer?.getData?.(mime) || e.dataTransfer?.getData?.("text/plain") || sidebarDragRef.current;
        sidebarDragRef.current = null;
        if (!raw) return;
        e.preventDefault?.();
        try {
          const src = JSON.parse(raw);
          if (src.group === group && src.kind === kind && src.id !== id) {
            moveSidebarEntry(kind, src.id, id);
          }
        } catch {
          return;
        }
      },
      onKeyDown: (e) => {
        if (!e.altKey || !["ArrowUp", "ArrowDown"].includes(e.key)) return;
        const row = e.currentTarget;
        const other = e.key === "ArrowUp" ? row?.previousElementSibling : row?.nextElementSibling;
        if (other?.dataset?.sidebarGroup !== group) return;
        e.preventDefault?.();
        const neighbor = other.dataset.sidebarItem;
        if (e.key === "ArrowUp") moveSidebarEntry(kind, id, neighbor);
        else moveSidebarEntry(kind, neighbor, id);
      },
    };
  }

  const pinnedChats = React.useMemo(() => filteredChats.filter((c) => Boolean(c.pinned)), [filteredChats]);
  const projectChats = React.useMemo(() => filteredChats.filter((c) => !c.pinned), [filteredChats]);
  const totalArchiveCount = archiveBundle.projects.length + archiveBundle.tasks.length;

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
          { role: "menu", "aria-label": "研究空间菜单", className: "sciauto-workspace-menu" },
          h("div", { className: "sciauto-menu-caption" }, "项目"),
          projects.map((p) =>
            h(
              "button",
              {
                key: p.id,
                type: "button",
                role: "menuitem",
                onClick: () => {
                  setWsMenuOpen(false);
                  if (p.id !== curPid) onSelectProject?.(p.id);
                },
                className: "sciauto-menu-row",
              },
              h(
                "span",
                { className: "flex min-w-0 items-center gap-2" },
                h(FolderSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
                h("span", { className: "truncate" }, p.title),
              ),
              p.id === curPid && h(CheckSvg, { className: "size-3.5 shrink-0 text-foreground" }),
            ),
          ),
          h("div", { className: "sciauto-menu-divider" }),
          curPid &&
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
          curPid &&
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
          curPid &&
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
                    await request("archive", { project: curPid, chat: null, archived: true });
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
          curPid &&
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
            if (!val || projBusy) return;
            setProjBusy(true);
            setRailErr("");
            try {
              if (projPanel === "new") await onCreateProject?.(val);
              else if (projPanel === "clone") await onCloneProject?.(val);
              else if (projPanel === "delete") await onDeleteProject?.(val);
              setProjInput("");
              setProjPanel("");
            } catch (err) {
              setRailErr(err?.message || "工程操作失败");
            } finally {
              setProjBusy(false);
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
        Number(inboxCount) > 0 &&
          h("span", { "data-inbox-badge": "true", className: "sciauto-inbox-badge" }, String(inboxCount)),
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
            if (!editingChat.title.trim() || !request) return;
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
              pinnedChats.map((c) =>
                h(TaskTreeRow, {
                  key: c.id,
                  chat: c,
                  curPid,
                  isSelected: curCid === c.id,
                  menuOpen: menuChatId === c.id,
                  writable,
                  request,
                  sortableProps: makeSidebarSortable("tasks", c.id, "pinned"),
                  onSelectChat: (cid) => {
                    onSelectWorkspace?.("/");
                    onSelectChat?.(cid);
                  },
                  onToggleMenu: (cid) => setMenuChatId((prev) => (prev === cid ? "" : cid)),
                  onStartRename: setEditingChat,
                  onMutateChats,
                  onForkChat,
                  onReloadArchives: showArchives ? loadArchives : undefined,
                  onError: setRailErr,
                }),
              ),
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
                "data-sciauto-tip": "按关键字筛选任务",
                "aria-expanded":filterOpen || Boolean(chatSearch),
                onClick: () => {
                  if (chatSearch) onSetChatSearch?.("");
                  setFilterOpen(!filterOpen && !chatSearch);
                  setProjectsOpen(true);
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
              placeholder: "筛选对话…",
              value: chatSearch,
              onChange: (e) => onSetChatSearch?.(e.target.value),
              onKeyDown: e => {
                if (e.key !== "Escape" || e.isComposing) return;
                e.preventDefault();
                onSetChatSearch?.("");
                setFilterOpen(false);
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
            activeProject &&
              h(
                "div",
                { ...makeSidebarSortable("projects", activeProject.id, "projects"), className: "sciauto-project-group" },
                h(
                  "div",
                  { className: "sciauto-project-folder-row" },
                  h(
                    "span",
                    { className: "flex min-w-0 items-center gap-1.5" },
                    h(FolderSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
                    h("span", { className: "truncate font-medium text-foreground" }, activeProject.title),
                  ),
                  h("span", { className: "sciauto-host-tag" }, "Local"),
                ),
                h(
                  "ul",
                  { className: "sciauto-task-list sciauto-project-subtasks" },
                  projectChats.length > 0
                    ? projectChats.map((c) =>
                        h(TaskTreeRow, {
                          key: c.id,
                          chat: c,
                          curPid,
                          isSelected: curCid === c.id,
                          menuOpen: menuChatId === c.id,
                          writable,
                          request,
                          sortableProps: makeSidebarSortable("tasks", c.id, `chats-${curPid}`),
                          onSelectChat: (cid) => {
                            onSelectWorkspace?.("/");
                            onSelectChat?.(cid);
                          },
                          onToggleMenu: (cid) => setMenuChatId((prev) => (prev === cid ? "" : cid)),
                          onStartRename: setEditingChat,
                          onMutateChats,
                          onForkChat,
                          onReloadArchives: showArchives ? loadArchives : undefined,
                          onError: setRailErr,
                        }),
                      )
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
              ),
            projects
              .filter((p) => p.id !== curPid)
              .map((p) =>
                h(
                  "button",
                  {
                    key: p.id,
                    type: "button",
                    ...makeSidebarSortable("projects", p.id, "projects"),
                    onClick: () => onSelectProject?.(p.id),
                    className: "sciauto-project-inactive-row",
                  },
                  h(FolderSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
                  h("span", { className: "truncate" }, p.title),
                ),
              ),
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
                onClick: async () => {
                  const next = !showArchives;
                  setShowArchives(next);
                  if (next) await loadArchives();
                },
                className: "sciauto-archive-trigger",
              },
              h(ArchiveBoxSvg, { className: "size-3.5" }),
              h("span", null, "归档"),
              totalArchiveCount > 0 && h("span", { className: "sciauto-badge-dot" }, String(totalArchiveCount)),
            )
          : h("span", null),
        h(ReleaseBadgeModalTrigger, {
          project: activeProject,
          request,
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
      showArchives &&
        request &&
        h(
          "ul",
          { className: "mt-1.5 max-h-36 space-y-1 overflow-y-auto" },
          totalArchiveCount > 0
            ? [
                ...archiveBundle.projects.map((proj) =>
                  h(
                    "li",
                    { key: `arch-proj-${proj.id}`, className: "flex items-center justify-between gap-1 rounded-md px-2 py-1 text-[11px] bg-muted/40" },
                    h(
                      "span",
                      { className: "flex min-w-0 items-center gap-1 truncate text-muted-foreground" },
                      h(FolderSvg, { className: "size-3 shrink-0" }),
                      h("span", { className: "truncate" }, proj.title || "已归档工程"),
                    ),
                    h(
                      "button",
                      {
                        type: "button",
                        "aria-label": `恢复归档工程 ${proj.title || ""}`,
                        "data-sciauto-tip": "恢复工程",
                        onClick: async () => {
                          try {
                            await request("archive", { project: proj.id, chat: null, archived: false });
                            await loadArchives();
                            await onMutateProjects?.();
                          } catch (err) {
                            setRailErr(err?.message || "恢复归档工程失败");
                          }
                        },
                        className: "sciauto-icon-action",
                      },
                      h(UndoSvg, { className: "size-3" }),
                    ),
                  ),
                ),
                ...archiveBundle.tasks.map((row) =>
                  h(
                    "li",
                    { key: `arch-task-${row.id}`, className: "flex items-center justify-between gap-1 rounded-md px-2 py-1 text-[11px] bg-muted/40" },
                    h("span", { className: "truncate text-muted-foreground" }, row.title || "归档任务"),
                    h(
                      "button",
                      {
                        type: "button",
                        "aria-label": `恢复归档会话 ${row.title || ""}`,
                        "data-sciauto-tip": "恢复至任务列表",
                        onClick: async () => {
                          try {
                            await request("archive", { project: row.project || curPid, chat: row.id, archived: false });
                            await loadArchives();
                            await onMutateChats?.();
                          } catch (err) {
                            setRailErr(err?.message || "恢复归档会话失败");
                          }
                        },
                        className: "sciauto-icon-action",
                      },
                      h(UndoSvg, { className: "size-3" }),
                    ),
                  ),
                ),
              ]
            : h("li", { className: "px-2 py-1 text-[11px] text-muted-foreground" }, "暂无归档"),
        ),
    ),
  );
}

function readSavedSessionTabIds() {
  try {
    const raw = globalThis.sessionStorage?.getItem("sciauto.tabs");
    if (raw === null || raw === undefined) return null;
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((id) => typeof id === "string" && id) : null;
  } catch {
    return null;
  }
}

function writeSavedSessionTabIds(ids) {
  try {
    globalThis.sessionStorage?.setItem("sciauto.tabs", JSON.stringify(ids));
  } catch {
    // ignore private mode storage limits
  }
}

export function TopResearchHeader({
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
    const saved = readSavedSessionTabIds();
    if (saved !== null) {
      return curCid && !saved.includes(curCid) ? [curCid, ...saved] : saved;
    }
    if (curCid) return [curCid];
    return Array.isArray(chats) && chats[0]?.id ? [chats[0].id] : [];
  });
  const draggedTabRef = React.useRef(null);

  React.useEffect(() => {
    if (!curCid) return;
    setTabIds((prior) => {
      if (prior.includes(curCid)) return prior;
      const next = [curCid, ...prior];
      writeSavedSessionTabIds(next);
      return next;
    });
  }, [curCid]);

  const updateTabIds = (updater) => {
    setTabIds((prior) => {
      const next = typeof updater === "function" ? updater(prior) : updater;
      writeSavedSessionTabIds(next);
      return next;
    });
  };

  const openTabs = React.useMemo(() => {
    if (!Array.isArray(chats) || chats.length === 0) return [];
    const byId = new Map(chats.map((c) => [c.id, c]));
    return tabIds.map((id) => byId.get(id)).filter(Boolean);
  }, [chats, tabIds]);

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
      const activeTask = openTabs.find((t) => t.id === curCid) || openTabs[0];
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

  const handleTabDrop = (e, targetId) => {
    e.preventDefault?.();
    const movingId = draggedTabRef.current;
    draggedTabRef.current = null;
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
                  key: c.id,
                  "data-tab": c.id,
                  "data-active": String(active),
                  draggable: true,
                  onDragStart: (e) => {
                    draggedTabRef.current = c.id;
                    e.dataTransfer?.setData?.("text/plain", c.id);
                  },
                  onDragOver: (e) => e.preventDefault?.(),
                  onDrop: (e) => handleTabDrop(e, c.id),
                  onDragEnd: () => {
                    draggedTabRef.current = null;
                  },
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
                  h(TaskStatusGlyph, { chat: c, isSelected: active, className: "size-3 shrink-0" }),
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
        h("span",{className:"text-xs text-muted-foreground"},"当前目录没有其他可用模型，将仅使用主模型"),
      rows.map(m=>h(ReviewerChoice,{key:m.id,id:m.id,title:m.label||m.id,selected,onSelect,disabled}))));
}

function modelHint(catalog,sessionModel) {
  if (catalog.error) return "模型列表读取失败，草稿已保留。";
  if (!catalog.items?.length) return "没有可用模型，请先配置连接。";
  return sessionModel ? "当前模型不可用，请在下方重新选择。" : "请在下方选择一个模型后发送。";
}

function ComposerGuidance({catalog, writable, sessionModel, onManageModels, onReloadModels}) {
  if (catalog?.retry) return null;
  if (writable === false) return h("div",{className:"sciauto-compose-guidance",role:"status"},"项目只读，无法发送消息。");
  if (!catalog) return h("div",{className:"sciauto-compose-guidance",role:"status"},"正在读取模型列表…");
  return h("div",{className:"sciauto-compose-guidance",role:"status"},
    h("span",null,modelHint(catalog,sessionModel)),
    onManageModels && h(Button,{variant:"outline",size:"sm",onClick:onManageModels},"配置模型"),
    onReloadModels && h(Button,{variant:"ghost",size:"sm",onClick:onReloadModels},"重新加载"));
}

export function ResearchComposerDock({
  draft,
  stagedFiles = [],
  mentionHits = [],
  mentionPopoverSlot = null,
  contextBreakdown = null,
  permPreset,
  effortLevel = "high",
  agentMode = "single",
  reviewerModel = "",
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
  onManageModels,
  onOpenInstructions,
  onStopTurn,
  onSubmitPrompt,
  submitBlocked,
  showSetup = false,
}) {
  const [dragOver, setDragOver] = React.useState(false);
  const [activeMenu, setActiveMenu] = React.useState(""); // "" | "session" | "context"
  const sessionMenuRef = React.useRef(null);
  React.useLayoutEffect(()=>setActiveMenu(""),[projectId,sessionId]);
  const [craft, setCraft] = React.useState(() => syncProseCraftDom(readProseCraft()));
  const [suggestIdx, setSuggestIdx] = React.useState(0);
  const [suggestDismissedFor, setSuggestDismissedFor] = React.useState(null);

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

  const slashMatches =
    draft.startsWith("/") && !draft.includes(" ")
      ? SLASH_COMMANDS.filter(([cmd]) => cmd.trim().startsWith(draft.trim()))
      : [];
  const showSlash = slashMatches.length > 0 && suggestDismissedFor !== draft;

  const atMatch = !showSlash ? String(draft || "").match(/(?:^|\s)@([a-zA-Z0-9_./:-]{0,32})$/) : null;
  const mentionQuery = atMatch ? atMatch[1] : null;
  const mentionSuggestions = React.useMemo(() => {
    if (mentionQuery === null) return [];
    const low = mentionQuery.toLowerCase();
    const scopeItems = MENTION_SCOPES.filter(([prefix]) => prefix.slice(1).startsWith(low) || !low).map(([prefix, desc]) => ({
      token: prefix,
      label: prefix,
      desc,
      keepOpen: true,
    }));
    const hitItems = (Array.isArray(mentionHits) ? mentionHits : []).map((hit) => {
      const token = hit.mentionToken ? `${hit.mentionToken} ` : `@${hit.kind}:${hit.value} `;
      const label = String(hit.label || "").startsWith("@") ? hit.label : `@${hit.kind}:${hit.label || hit.value}`;
      return { token, label, desc: hit.subtitle || hit.kind || "工程引用", keepOpen: false };
    });
    return [...hitItems, ...scopeItems].slice(0, 10);
  }, [mentionQuery, mentionHits]);
  const showMentions = mentionSuggestions.length > 0 && suggestDismissedFor !== draft;

  React.useEffect(() => {
    setSuggestIdx(0);
  }, [draft, mentionHits.length]);

  const applySlashPick = (cmd) => {
    onSetDraft?.(cmd);
    setSuggestDismissedFor(cmd.endsWith(" ") ? null : cmd);
  };

  const applyMentionPick = (item) => {
    const nextText = String(draft || "").replace(/(?:^|\s)@[a-zA-Z0-9_./:-]{0,32}$/, (m) =>
      m.startsWith(" ") ? " " + item.token : item.token,
    );
    onSetDraft?.(nextText);
    if (!item.keepOpen) setSuggestDismissedFor(nextText);
  };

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
  const activeModelId = sessionModel || catalog?.recommended || allModels[0]?.id || "";
  const activeModelObj = allModels.find((m) => m.id === activeModelId) || null;
  const modelDisplay = shortModelDisplay(activeModelId, allModels);
  const supportsEffort = supportsModelEffort(catalog||{items:allModels},activeModelId);
  const normEffort = !supportsEffort?"default":EFFORT_TIERS.some(([k]) => k === effortLevel) ? effortLevel : "high";
  const effortRow = EFFORT_TIERS.find(([k]) => k === normEffort) || EFFORT_TIERS[3];
  const effortLabel = supportsEffort ? effortRow[1] : "默认";

  reviewerModel = resolveReviewerModel(activeModelId,{items:allModels},reviewerModel,"single")||"";
  const effectiveAgentMode = reviewerModel && agentMode === "single" ? "dual" : agentMode || "single";
  const agentRow = AGENT_COLLAB_MODES.find(([k]) => k === effectiveAgentMode) || AGENT_COLLAB_MODES[0];
  const autoPairedId = resolveReviewerModel(activeModelId,{items:allModels},"",effectiveAgentMode);
  const reviewerShort = reviewerModel
    ? shortModelDisplay(reviewerModel, allModels)
    : autoPairedId
      ? shortModelDisplay(autoPairedId, allModels)
      : "";

  const permShort = ({sandbox_auto:"全自动", ask:"询问", auto_edit:"标准", custom:"自定义"})[permPreset] || "继承";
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
      switchingModel ? h("div",{className:"sciauto-compose-guidance",role:"status"},"正在切换模型…") :
        (showSetup || Boolean(draft.trim())) && !sending && (submitBlocked || writable === false) &&
        h(ComposerGuidance,{catalog,writable,sessionModel,onManageModels,onReloadModels}),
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
      mentionPopoverSlot,
      showMentions &&
        h(
          "div",
          { role: "listbox", "aria-label": "精准上下文引用补全", "data-mention-popover": "true", className: "sciauto-suggest-popover" },
          mentionSuggestions.map((item, idx) => {
            const active = idx === (suggestIdx % mentionSuggestions.length);
              return h(
                "button",
                {
                  key: `${item.token}-${idx}`,
                  type: "button",
                  role: "option",
                  "aria-selected": active,
                  "data-active": String(active),
                  "data-sciauto-tip": item.desc || undefined,
                  onClick: () => applyMentionPick(item),
                  className: "sciauto-suggest-item",
                },
                h("code", { className: "sciauto-suggest-key font-mono" }, item.label),
                item.keepOpen && item.desc && h("span", { className: "sciauto-suggest-desc truncate" }, item.desc),
              );
          }),
        ),
      showSlash &&
        h(
          "div",
          { role: "listbox", "aria-label": "斜杠命令补全", "data-slash-popover": "true", className: "sciauto-suggest-popover" },
          slashMatches.map(([cmd, desc], idx) => {
            const active = idx === (suggestIdx % slashMatches.length);
            return h(
              "button",
              {
                key: cmd,
                type: "button",
                role: "option",
                "aria-selected": active,
                "data-active": String(active),
                onClick: () => applySlashPick(cmd),
                "data-sciauto-tip": desc,
                className: "sciauto-suggest-item",
              },
              h("code", { className: "sciauto-suggest-key font-mono" }, cmd.trim()),
              h("span", { className: "sciauto-suggest-desc truncate" }, desc),
            );
          }),
        ),
      h("textarea", {
        "aria-label": "研究指令输入框",
        "aria-expanded": showSlash || showMentions,
        rows: 1,
        value: draft,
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
          const activeList = showSlash ? slashMatches : showMentions ? mentionSuggestions : null;
          if (activeList && activeList.length > 0) {
            if (e.key === "ArrowDown") {
              e.preventDefault?.();
              setSuggestIdx((i) => (i + 1) % activeList.length);
              return;
            }
            if (e.key === "ArrowUp") {
              e.preventDefault?.();
              setSuggestIdx((i) => (i - 1 + activeList.length) % activeList.length);
              return;
            }
            if (e.key === "Escape") {
              e.preventDefault?.();
              setSuggestDismissedFor(draft);
              return;
            }
            if ((e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) && !(showSlash && slashMatches.some(([c]) => c.trim() === draft.trim() && !c.endsWith(" ")))) {
              const chosen = activeList[suggestIdx % activeList.length];
              if (showSlash) {
                if (draft !== chosen[0]) {
                  e.preventDefault?.();
                  applySlashPick(chosen[0]);
                  return;
                }
              } else if (showMentions) {
                e.preventDefault?.();
                applyMentionPick(chosen);
                return;
              }
            }
          }
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault?.();
            if (!sending && !submitBlocked && writable !== false && String(draft || "").trim()) {
              onSubmitPrompt?.();
            }
          }
        },
        placeholder: sessionActive ? "模型推理中：输入补充要求并回车排队纠偏…" : "输入研究问题，/ 调用命令，@ 引用上下文…",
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
                (effectiveAgentMode === "dual" || effectiveAgentMode === "multi") &&
                  h(ReviewerChoices,{models:allModels,primary:activeModelId,selected:reviewerModel,auto:autoPairedId,
                    disabled:!writable,onSelect:onChangeReviewer}),
                h(
                  "div",
                  { className: "sciauto-composer-menu-section" },
                  supportsEffort ? "推理强度（6 档）" : "推理强度（当前模型固定默认）",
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
                        disabled: !writable || !supportsEffort,
                        "data-sciauto-tip": desc,
                        onClick: () => onChangeEffort?.(val),
                        className: "sciauto-session-opt-chip",
                      },
                      lbl,
                    ),
                  ),
                ),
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
          sessionActive &&
            sessionStopId &&
            h(
              "button",
              {
                type: "button",
                "aria-label": "停止当前回合",
                "data-sciauto-tip": "停止",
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
              "aria-label": sending ? "提交中" : sessionActive ? "发送补充" : "发送研究指令",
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
