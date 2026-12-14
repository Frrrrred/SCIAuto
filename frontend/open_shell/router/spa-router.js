// SPA route parser, history navigation, and workspace constants for SCIAuto Open Shell.

export const PRIMARY_WORKSPACES = [
  ["/", "对话"],
  ["/images", "图像与矢量"],
  ["/hosts", "主机与终端"],
  ["/agents", "智能体"],
  ["/skills", "技能"],
  ["/lab", "工作流"],
  ["/manuscript", "文稿"],
  ["/settings", "设置"],
];

export const RIGHT_TABS = [
  ["context", "脉络"],
  ["artifact", "画布"],
  ["latex", "论文"],
  ["figure", "图表"],
  ["notebook", "笔记"],
  ["terminal", "终端"],
  ["files", "文件"],
  ["memory", "记忆"],
];

export const PERMISSION_PRESETS = [
  ["ask", "逐步确认"],
  ["auto_edit", "自动编辑"],
  ["sandbox_auto", "容器沙箱"],
];

export const SLASH_COMMANDS = [
  ["/plan ", "方案审阅"],
  ["/goal ", "并行任务"],
  ["/btw ", "旁路快问"],
  ["/compact", "压缩上下文"],
  ["/handoff", "新窗口继续"],
  ["/doctor", "打开环境管理"],
  ["/terminal", "打开底部终端"],
  ["/permissions ", "切换执行权限"],
  ["/vibe-init", "初始化标准目录，可附课题和一份论文源码"],
  ["/rebuttal", "审稿意见回复"],
  ["/humanize", "学术表达润色"],
  ["/clear", "新建干净会话"],
  ["/rewind", "历史快照回退"],
];

export const MENTION_SCOPES = [
  ["@file:", "引用工程文件"],
  ["@folder:", "引用目录结构"],
  ["@skill:", "挂载科研技能"],
  ["@agent:", "指定协同角色"],
  ["@memory:", "检索研究记忆"],
  ["@turn:", "唤回历史轮次"],
];

export const CONTROL_SURFACES = [
  ["/mission-control", "总控与自动化"],
  ["/inbox", "待办收件箱"],
  ["/automations", "定时自动化"],
];

export function parseRoute(pathname = "/") {
  if (pathname.startsWith("/project/")) {
    const parts = pathname.split("/");
    return { surface: "/", subSection: "", projectId: parts[2] || "", chatId: parts[4] || "" };
  }
  if (pathname === "/mission-control" || pathname === "/inbox" || pathname === "/automations") {
    const subSection = pathname === "/inbox" ? "inbox" : pathname === "/automations" ? "automations" : "all";
    return { surface: "/mission-control", subSection, projectId: "", chatId: "" };
  }
  if (pathname === "/hosts/ssh") return {surface:"/hosts",subSection:"ssh",projectId:"",chatId:""};
  if (pathname.startsWith("/settings/")) {
    const subSection = pathname.slice("/settings/".length).split("/")[0] || "";
    if (["skills","agents"].includes(subSection)) return parseRoute("/"+subSection);
    return { surface: "/settings", subSection, projectId: "", chatId: "" };
  }
  if (PRIMARY_WORKSPACES.some(([p]) => p === pathname)) {
    return { surface: pathname, subSection: "", projectId: "", chatId: "" };
  }
  return { surface: "/", subSection: "", projectId: "", chatId: "" };
}

export function currentRoute() {
  const route = parseRoute(window.location.pathname);
  if (route.surface === "/") return route;
  const saved = window.history?.state?.sciautoSelection;
  if (typeof saved?.projectId !== "string" || typeof saved.chatId !== "string") return route;
  if (route.surface==="/lab" && saved.projectId && saved.chatId && typeof saved.workflowId==="string")
    route.workflowId=saved.workflowId;
  return { ...route, projectId:saved.projectId, chatId:saved.chatId };
}

// Keep the owning conversation in this history entry, never in a shared URL or global preference.
export function navigateWorkspace(url, store) {
  const {activeProject, session} = store.getSnapshot();
  const selection = activeProject && {projectId:activeProject.id, chatId:session?.id || ""};
  return navigateTo(url, false, selection ? {sciautoSelection:selection} : null);
}

export function navigateTo(url, sessionOnly = false, state = null) {
  if (typeof window === "undefined") return;
  if (window.location.pathname + window.location.search === url) return;
  window.history.pushState(state, "", url);
  window.dispatchEvent(new PopStateEvent("popstate", { state: { sessionOnly } }));
  return true;
}
