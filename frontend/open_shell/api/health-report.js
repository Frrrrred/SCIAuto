const LAYERS = {
  process:"服务进程", listener:"端口监听", protocol:"本机通信", api:"诊断接口",
  auth:"窗口身份", ready:"核心服务", business:"业务读取", consistency:"数据与任务一致性",
};
const COMPONENTS = {
  service:"工作台服务", desktop:"桌面程序", frontend:"前端资源", wheel:"安装包",
  container:"容器", python:"Python", science:"科研环境", proxy:"代理配置",
};
const STATES = new Set(["ok", "warning", "error", "unknown"]);
const VERSION = /^(?:[0-9][a-zA-Z0-9._+-]{0,62}|[a-fA-F0-9]{12})$/;
const DESKTOP_VERSION = /^\d{1,6}(?:\.\d{1,6}){1,3}$/;
const matches = (value, pattern) => typeof value === "string" && pattern.test(value);

function desktopFields(desktop) {
  const result = {};
  if (matches(desktop?.version, DESKTOP_VERSION)) result.desktopVersion = desktop.version;
  if (matches(desktop?.build, /^[a-f\d]{7,64}$/i)) result.desktopBuild = desktop.build;
  return result;
}

export function healthInput(project) {
  const input = {project:project || null, ...desktopFields(globalThis.window?.sciautoDesktop)};
  const build = globalThis.document?.querySelector?.('meta[name="sciauto-build"]')?.content;
  if (matches(build, /^[a-f\d]{64}$/i)) input.build = build.toLowerCase();
  return input;
}

// Server descriptions are fixed templates. Never display raw paths, URLs,
// credentials or a payload supplied in place of a diagnostic description.
const UNSAFE = /[\\/@=\u0000-\u001f\u007f]|bearer|authorization|password|secret|token|cookie|[A-Za-z0-9_-]{28,}/i;
function description(text) {
  return typeof text === "string" && text.length <= 240 && !UNSAFE.test(text) ? text.trim() : "";
}

function timestamp(value) {
  if (typeof value !== "number" || !(value > 0 && value < 253402300800)) return null;
  return new Date(value * 1000).toLocaleString("zh-CN");
}

function validComponent(row) {
  if (!description(row.source)) return false;
  return row.version === null || matches(row.version, VERSION);
}

function complete(row, id) {
  if (!STATES.has(row?.status) || !description(row.detail)) return false;
  return Object.hasOwn(COMPONENTS,id) ? validComponent(row) : !!description(row.attempted);
}

function normalizedRow(rows, id, label) {
  const candidates = rows.filter(row => row?.id === id);
  const row = candidates.length === 1 ? candidates[0] : {};
  const verified = complete(row, id);
  return {
    id, label, verified, status:verified ? row.status : "unknown",
    detail:description(row.detail), attempted:description(row.attempted),
    impact:description(row.impact), action:description(row.action), source:description(row.source),
    version:verified ? row.version : null,
  };
}

function ordered(names, rows) {
  const items = Array.isArray(rows) ? rows : [];
  return Object.entries(names).map(([id, label]) => normalizedRow(items, id, label));
}

function summary(report, layers, components, checkedAt) {
  const statuses = [report.status, ...layers.map(row => row.status), ...components.map(row => row.status)];
  if (statuses.includes("error")) return "error";
  if (statuses.includes("warning")) return "warning";
  if (!checkedAt || report.status !== "ok" || !components.every(row => row.verified)) return "warning";
  return layers.every(row => row.status === "ok") ? "ok" : "warning";
}

export function healthReport(payload) {
  if (payload?.schemaVersion !== 1) return failedHealth();
  const layers = ordered(LAYERS, payload.layers);
  const components = ordered(COMPONENTS, payload.components);
  const checkedAt = timestamp(payload.checkedAt);
  const port = listenerPort(payload.port, layers);
  return {
    layers, components, checkedAt, lastSuccessAt:timestamp(payload.lastSuccessAt),
    port,
    status:summary(payload, layers, components, checkedAt),
  };
}

function listenerPort(port, layers) {
  if (Number.isInteger(port) && port > 0 && port <= 65535) return port;
  const row = layers.find(layer => layer.id === "listener");
  if (row.status === "ok") Object.assign(row, {
    status:"unknown", verified:false, detail:"缺少有效的服务监听端口。",
    impact:"无法核实当前服务监听状态。", action:"核对启动窗口显示的端口，稍后重试。",
  });
  return null;
}

function failureReason({timeout, transportFailure, status, code}) {
  if (timeout) return ["protocol","诊断连接超时。","检查本机服务是否响应，再手动重试。"];
  if (transportFailure) return ["protocol","无法连接本机工作台。","核对启动窗口、回环通信和代理例外设置，再手动重试。"];
  if (status === 403 && code === "window_session_expired") {
    return ["auth","当前窗口身份已失效。","先保留未保存的内容，再从本机 SCIAuto 启动窗口重新打开。"];
  }
  if (status === 403) return ["api","服务拒绝了本次检查。","检查当前窗口来源与访问权限。"];
  if (status === 404) return ["api","服务可能不支持此诊断接口。","核对服务版本与前端版本。"];
  return ["api","诊断未完成或响应格式不兼容。","核对服务版本并稍后重试。"];
}

export function failedHealth(error) {
  const [id, detail, action] = failureReason(error || {});
  const failure = {
    id, detail, action, status:"error", impact:"无法判断工作台或任务的当前状态。",
    attempted:"已请求一次只读检查，未重放业务操作。",
  };
  return {status:"error", layers:ordered(LAYERS,[failure]), components:ordered(COMPONENTS,[])};
}
