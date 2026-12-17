import { PROXY_KEYWORDS } from "../../ui/local-proxy.js";
import { isVisibleProject } from "../api/workbench-loader.js";
import { taskState } from "../store/task-state.js";
export const searchShortcut = globalThis.sciautoDesktop?.platform === "darwin" ? "⌘K" : "Ctrl+K";
// Clean-room MIT Cross-Project Command Palette & Global Search Modal (Ctrl+K / Cmd+K).
// Queries `/local/navigation` across all local research projects, pinned tasks, sessions, and surfaces.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import {
  SearchLensSvg,
  CompassGuideSvg,
  ChartSvg,
  ServerNodeSvg,
  AgentKnotSvg,
  FolderSvg,
  CommentPinSvg,
  SparklesSvg,
  SwimlaneSvg,
  BookSvg,
  SlidersSvg,
  TerminalSvg,
  ShieldCheckSvg,
  TargetSvg,
} from "./sciauto-icons.js";
import { PRIMARY_WORKSPACES, CONTROL_SURFACES } from "../router/spa-router.js";
import { ModalDialog } from "../components/modal-dialog.js";

const React = react(),
  h = React.createElement;

// Router owns the names and paths. Navigation and search share the same icons and hints.
export const WORKSPACE_INFO = {
  "/": { icon: CommentPinSvg, hint: "回到当前对话或输入研究问题" },
  "/images": { icon: ChartSvg, hint: "生成图像、查看历史与矢量图" },
  "/hosts": { icon: ServerNodeSvg, hint: "管理本机、远程主机和终端" },
  "/agents": { icon: AgentKnotSvg, hint: "查看智能体与协作任务" },
  "/skills": { icon: SparklesSvg, hint: "查找、安装和管理技能" },
  "/lab": { icon: SwimlaneSvg, hint: "查看任务进度与测试集封存" },
  "/manuscript": { icon: BookSvg, hint: "检索文献、核对 DOI 与编译论文" },
  "/settings": { icon: SlidersSvg, hint: "调整使用偏好与连接配置" },
  "/mission-control": { icon: TargetSvg, hint: "查看项目进度和待办事项" },
  "/inbox": { icon: TargetSvg, hint: "处理需要确认的事项" },
  "/automations": { icon: TargetSvg, hint: "管理定时任务" },
};

const QUICK_SURFACES = [
  { action: "tour", label: "新手指南", hint: "从实验方案到文稿", icon: CompassGuideSvg },
  ...[...PRIMARY_WORKSPACES, ...CONTROL_SURFACES].map(([path, label]) => ({
    path, label, ...WORKSPACE_INFO[path],
  })),
  { path: "/settings/models", label: "模型设置", hint: "模型服务、API Key 与流量配额", keywords:PROXY_KEYWORDS, icon: SlidersSvg },
  { path: "/settings/connectors", label: "连接器", hint: "配置 MCP 服务与工具", icon: ServerNodeSvg },
  { path: "/settings/imports", label: "批量导入与导出", hint: "技能、插件和 MCP 配置", icon: SlidersSvg },
  { path: "/hosts/ssh", label: "SSH 主机", hint: "管理远程主机、跳板机、认证与终端", icon: ServerNodeSvg },
  { path: "/settings/rules", label: "规则配置", hint: "管理全局、项目和对话规则", icon: SlidersSvg },
  { path: "/settings/runtime", label: "上下文与诊断", hint: "查看运行记录和上下文设置", icon: SlidersSvg },
  { path: "/settings/environment", label: "环境管理", hint: "环境诊断与缺失组件", keywords:["/doctor","环境配置","Python","R 环境","Docker","LaTeX","Typst","沙箱"], icon: ShieldCheckSvg },
  { action: "doctor", label: "运行状态", hint: "查看后台任务与进程", icon: ShieldCheckSvg },
  { action: "files", label: "项目文件", hint: "浏览、上传或引用文件", icon: FolderSvg },
  { action: "memory", label: "研究记忆", hint: "查看记忆与假设", icon: BookSvg },
  { action: "notebook", label: "笔记本", hint: "打开 Jupyter 工作区", icon: BookSvg },
  { action: "terminal", label: "终端", hint: "Ctrl+`", icon: TerminalSvg },
  { action: "btw", label: "旁路提问", hint: "/btw", icon: SparklesSvg },
];

export function runQuickAction(action, store, openRightDock) {
  const quick = {tour:{tourOpen:true,cmdPaletteOpen:false},doctor:{procModalOpen:true},
    terminal:{termOpen:true},btw:{sideChatOpen:true}};
  if (Object.hasOwn(quick,action)) store.patch(quick[action]);
  else if (["files","memory","notebook"].includes(action)) openRightDock(action);
}

function projectLocation(path) {
  if (!path) return "本地项目目录";
  if (path.length <= 42) return path;
  const tail = path.match(/[\\/][^\\/]+[\\/][^\\/]+[\\/]?$/);
  return tail && tail.index > 0 ? "…" + tail[0] : path;
}

export function incompleteInventoryMessage(count) {
  if (count === undefined || count === 0) return "";
  return Number.isSafeInteger(count) && count > 0 ? count + " 个项目未能核实" : "无法核实项目覆盖范围";
}

function taskSearchRow(task) {
  return {
    key: JSON.stringify(["chat", task.project, task.id]),
    icon: task.pinned ? SparklesSvg : CommentPinSvg,
    title: task.title || "未命名对话",
    subtitle: [task.projectTitle || "本地会话", taskState(task).label].filter(Boolean).join(" · "),
    badge: task.pinned ? "置顶" : "对话", project: task.project, chat: task.id,
  };
}

function projectSearchRow(project) {
  return {
    key: "project-" + project.id, icon: FolderSvg,
    title: project.title || project.id, subtitle: projectLocation(project.workdir), location: project.workdir,
    badge: "项目", project: project.id,
  };
}

function searchableTask(task, archived) {
  // A task can match the search even when its parent title does not.
  return task?.project && task.id && !task.archived && !archived.has(task.project);
}

function addTaskRows(groups, projects, tasks) {
  const archived = new Set(projects.filter(p => p?.archived).map(p => p.id));
  for (const task of tasks) {
    if (searchableTask(task, archived)) groups[task.pinned ? "pinned" : "tasks"].push(taskSearchRow(task));
  }
}

function addLibraryRows(groups, data) {
  if (!data) return;
  const { projects = [], tasks = [] } = data;
  addTaskRows(groups, projects, tasks);
  for (const project of projects) {
    if (project?.id && isVisibleProject(project)) groups.projects.push(projectSearchRow(project));
  }
}

function buildRows(data, query) {
  const groups = { pinned: [], projects: [], tasks: [], quick: [] };
  addLibraryRows(groups, data);
  const term = query.toLowerCase();
  for (const item of QUICK_SURFACES) {
    if (term && ![item.label, item.hint, item.path, ...item.keywords || []].some(value => value?.toLowerCase().includes(term))) continue;
    const row = {
      key: item.path || item.action, icon: item.icon, title: item.label, subtitle: item.hint || item.path,
      badge: item.path ? "页面" : "操作", path: item.path, action: item.action,
    };
    if (item.label.toLowerCase() === term || item.path === term || item.keywords?.some(word=>word.toLowerCase() === term)) groups.quick.unshift(row);
    else groups.quick.push(row);
  }
  const library = [...groups.pinned, ...groups.projects, ...groups.tasks];
  groups.all = query ? [...groups.quick, ...library] : [...library, ...groups.quick];
  groups.tasks = [...groups.pinned, ...groups.tasks];
  return groups;
}

// Unmount the session on close so a new search never shows the previous results.
export function CommandPaletteModal({ open, ...props }) {
  return open ? h(PaletteSession, props) : null;
}

const scopes = [["all","全部"], ["pinned","置顶"], ["projects","项目"], ["tasks","对话"], ["quick","快捷入口"]];

function SearchScopes({active, groups, change}) {
  function move(event, index) {
    const last = scopes.length - 1;
    const next = {ArrowLeft:index ? index - 1 : last, ArrowRight:index === last ? 0 : index + 1, Home:0, End:last}[event.key];
    if (!Number.isInteger(next)) return;
    event.preventDefault();
    change(scopes[next][0]);
    (event.currentTarget || event.target).parentNode.childNodes[next]?.focus?.();
  }
  return h("div", {role:"tablist", "aria-label":"搜索范围", className:"sciauto-search-scopes"},
    scopes.map(([id, label], i) => h("button", {
      key:id, type:"button", className:"sciauto-search-scope", role:"tab",
      tabIndex:active === id ? 0 : -1, "aria-selected":active === id,
      onKeyDown:e => move(e, i), onClick:() => change(id, true),
    }, label, id !== "quick" && h("span", null, groups[id].length))),
  );
}

function SearchOption({row, index, selected, activate, select}) {
  return h("li", {role:"option", id:"sciauto-search-result-" + index, "aria-selected":selected, title:row.title,
    className:"sciauto-search-option", onClick:() => activate(row), onMouseEnter:() => select(index)},
    h(row.icon || CommentPinSvg, {className:"size-4 shrink-0 text-muted-foreground"}),
    h("span", {className:"sciauto-search-name"},
      h("strong", {className:"truncate"}, row.title),
      row.subtitle && h("span", { className: "truncate", title: row.location || row.subtitle }, row.subtitle)),
    h("span", {className:"sciauto-search-kind"}, row.badge),
  );
}

function PaletteSession({ request, onClose, onSelectProjectChat, onSelectSurface, onRunQuickAction }) {
  const [query, setQuery] = React.useState("");
  const [scopeTab, setScopeTab] = React.useState("all");
  const [result, setResult] = React.useState(null);
  const [cursorIdx, setCursorIdx] = React.useState(0);
  const input = React.useRef(null), list = React.useRef(null);
  const term = query.trim();
  const current = result?.query === term && result.request === request ? result : null;
  const loading = request && !current && scopeTab !== "quick";
  const error = scopeTab !== "quick" && current?.error;
  const partial = scopeTab !== "quick" && incompleteInventoryMessage(current?.unavailableProjects);
  const groups = React.useMemo(() => buildRows(current, term), [current, term]);
  const flatRows = groups[scopeTab];
  const boundedCursor = flatRows.length ? Math.min(cursorIdx, flatRows.length - 1) : 0;
  const selected = flatRows[boundedCursor];

  React.useEffect(() => { input.current?.focus?.(); }, []);
  React.useEffect(() => {
    list.current?.childNodes[boundedCursor]?.scrollIntoView?.({block:"nearest"});
  }, [boundedCursor, selected]);
  React.useEffect(() => {
    if (!request || current || scopeTab === "quick") return;
    let alive = true;
    const timer = setTimeout(async () => {
      try {
        const data = await request("navigation", {query:term});
        if (!Array.isArray(data?.projects) || !Array.isArray(data?.tasks)) throw Error("无法读取项目和对话");
        if (alive) setResult({query:term, request, projects:data.projects, tasks:data.tasks,
          unavailableProjects:data.unavailableProjects});
      } catch (err) {
        if (alive) setResult({query:term, request, error:err?.message || "检索失败"});
      }
    }, term ? 140 : 0);
    return () => { alive = false; clearTimeout(timer); };
  }, [term, request, current, scopeTab === "quick"]);

  function activate(row) {
    onClose?.();
    if (row.path) onSelectSurface?.(row.path);
    else if (row.action) onRunQuickAction?.(row.action);
    else onSelectProjectChat?.(row.project, row.chat || "");
  }

  function search(value) {
    setCursorIdx(0);
    setResult(null);
    setQuery(value);
  }

  const searchBox = h("div", { className: "sciauto-palette-query" },
    h(SearchLensSvg, { className: "size-4 shrink-0 text-muted-foreground" }),
    h("input", {
      "aria-label": "全局搜索课题、会话与工作台动作",
      ref: input,
      role: "combobox",
      "aria-autocomplete": "list",
      "aria-expanded": Boolean(selected),
      "aria-controls": selected ? "sciauto-search-list" : undefined,
      "aria-activedescendant": selected ? "sciauto-search-result-" + boundedCursor : undefined,
      maxLength: 240,
      value: query,
      placeholder: "搜索项目、对话或功能…",
      onChange: (e) => search(e.target.value),
      onKeyDown: (e) => {
        if (e.isComposing || e.keyCode === 229) return;
        if (e.key === "ArrowDown" && flatRows.length) {
          e.preventDefault();
          setCursorIdx((boundedCursor + 1) % flatRows.length);
        } else if (e.key === "ArrowUp" && flatRows.length) {
          e.preventDefault();
          setCursorIdx((boundedCursor - 1 + flatRows.length) % flatRows.length);
        } else if (e.key === "Enter" && flatRows[boundedCursor]) {
          e.preventDefault();
          activate(selected);
        }
      },
      className: "min-w-0 flex-1 text-foreground",
    }),
    query &&
      h(
        Button,
        { size: "sm", variant: "ghost", onClick: () => { search(""); input.current?.focus?.(); }, className: "h-6 rounded-full px-2 text-[11px]" },
        "清空",
      ),
  );
  return h(ModalDialog, {
      open:true, title:"搜索", maxWidth:"40rem", dataAttr:"data-command-palette", onClose,
      headerContent:searchBox,
      footer:h("footer", {className:"sciauto-search-keys"},
        h("kbd", null, "↑ ↓"), "选择", h("kbd", null, "Enter"), "打开", h("kbd", null, "Esc"), "关闭"),
    },
    h("div", {className:"sciauto-search-results"},
      h(SearchScopes, {active:scopeTab, groups, change:(id, focusInput) => {
        setScopeTab(id);
        setCursorIdx(0);
        if (focusInput) input.current?.focus?.();
      }}),
      error && h("div", { role: "alert", className: "sciauto-banner-error rounded-lg px-2.5 py-1.5" },
        error, h(Button, { size:"sm", variant:"ghost", onClick: () => setResult(null) }, "重试")),
      loading && h("p", { role: "status", className: "text-[11px] text-muted-foreground" }, "正在搜索项目和对话…"),
      partial && h("div", { role:"status", className:"text-[11px] text-muted-foreground" }, partial,
        h(Button, {size:"sm", variant:"ghost", "aria-label":"重新搜索项目和对话", onClick:()=>setResult(null)}, "重试")),
      flatRows.length > 0
        ? h(
            "ul",
            {ref:list, id:"sciauto-search-list", role:"listbox", "aria-label":"搜索结果", className:"sciauto-search-list"},
            flatRows.map((row, index) => h(SearchOption, {
              key:row.key, row, index, selected:index === boundedCursor, activate, select:setCursorIdx,
            })),
          )
        : !loading && !error && !partial &&
          h(
            "div",
            { className: "sciauto-empty-graphic" },
            h(SearchLensSvg, { className: "size-5 text-muted-foreground" }),
            h("span", { className: "text-xs text-muted-foreground" }, term ? "无匹配结果" : "当前范围暂无结果"),
            scopeTab !== "all" && h(Button, { size:"sm", variant:"ghost", onClick:()=>{setScopeTab("all"); setCursorIdx(0); input.current?.focus?.();} }, "搜索全部范围"),
          ),
    ),
  );
}
