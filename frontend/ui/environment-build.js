import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const React=react(), h=React.createElement;
export const imageBuildTarget="docker-build";

export function EnvironmentActivity() {
  return h("span",{className:"sciauto-env-wave","data-environment-loading":"true","aria-hidden":true},h("span"));
}

export const scienceTarget="science-components";

const scienceMessages={
  opened:"离线包校验通过。导入与选用需分别确认。",
  compared:"已比对依赖清单。本次比对未自动选用环境。",
  exported:"已复核候选并导出依赖清单。离线组件包须另行提供。",
  installed:"已导入科研组件。请在管理窗口复核并选用所需环境。",
  configured:"科研环境复核通过。请以上方检测的实际选择为准。",
  saved:"已保存环境选择。新建的本地 Python 任务按当前设置运行，已有会话和内核保持原状。需要切换时请先保存工作，再重启对应内核。",
  cancelled:"已取消本次操作。",
  busy:"另一项桌面操作正在进行，请稍后重试。",
  unavailable:"无法打开科研组件管理，请在本机 Windows 桌面端重试。",
  error:"未能确认操作结果。请重新打开管理窗口复核科研环境，必要时切回工作台 Python。",
};

export function scienceReceipt(result) {
  return typeof result==="string" && Object.hasOwn(scienceMessages,result) ? result : "error";
}

export function scienceSelection(python) {
  if (!python) return {};
  switch (python.scienceSelection) {
    case "managed": return {source:"科研组件 Python",current:python.status==="ok"
      ? "已选用科研组件" : "科研组件未通过检测，请复核或切回工作台 Python。"};
    case "invalid": return {source:"科研环境异常",current:"环境选择异常，请复核科研组件或切回工作台 Python。"};
    case "external": return {external:true,source:"外部科研 Python",current:"外部科研 Python · SCIAUTO_PYTHON 优先生效。"};
    case "workbench": return {source:"工作台 Python",current:"工作台 Python"};
    // Older hosts identify the job interpreter but cannot report a managed selection.
    case undefined: return python.executionTarget==="external" ? {external:true,source:"外部科研 Python"} : {source:"工作台 Python"};
    default: return {};
  }
}

function selectionStatus({doctor,pending,problem}) {
  if (problem) return "未能核对当前选择，请重新检测。";
  if (pending) return "正在核对当前选择…";
  const python=doctor.checks.find(c=>c.id==="python");
  return scienceSelection(python).current || "当前选择未核验";
}

function scienceAccess(bridge,writable,doctor) {
  if (!writable) return "当前为只读模式。";
  if (doctor.safeMode!==false) return "当前无法修改科研环境。";
  if (bridge?.platform!=="win32") return "请在 Windows 桌面端管理本机科研组件。";
  if (bridge.supportsScienceComponents!==true || typeof bridge.configureEnvironment!=="function")
    return "请更新 Windows 桌面端后管理科研组件。";
}

// The native window owns the file picker, trust checks, progress and all writes.
export function ScienceComponentCenter({environment,writable,action,disabled}) {
  const {doctor,view}=environment;
  const bridge=globalThis.sciautoDesktop;
  const hint=scienceAccess(bridge,writable,doctor);
  const result=action.id===scienceTarget ? action.result : null;
  const waiting=result==="pending";
  return h("section",{className:"sciauto-env-build","aria-label":"科研组件"},
    h("div",null,h("strong",null,"科研组件"),h("span",{className:"ml-2"},selectionStatus(environment)),
      h("p",{className:"text-muted-foreground"},hint || "在桌面窗口校验并导入离线包，复核后可选用或切回。")),
    !hint && h(Button,{type:"button",variant:"outline",size:"sm",disabled,
      "aria-busy":waiting,"data-configure-environment":scienceTarget,
      onClick:()=>{if (!disabled) void view.configure(bridge,scienceTarget);}},
      waiting && h(EnvironmentActivity),waiting ? "等待桌面窗口…" : "管理科研组件…"),
    result && !waiting && h("p",{role:"status"},scienceMessages[result]));
}

export function supportsLoopback(bridge) {
  return bridge?.platform==="win32" && bridge.supportsLoopbackDiagnostics===true &&
    typeof bridge.configureEnvironment==="function";
}

const dialogMessages={
  configured:"诊断窗口已关闭。",
  cancelled:"已取消诊断。",
  busy:"另一项桌面操作正在进行，请稍后重试。",
  unavailable:"当前窗口无法打开诊断，请使用 Windows 下载助手。",
  error:"未能确认诊断结果，请重新打开诊断窗口核对。",
};

// Only the native dialog may discover listeners, request consent or verify a change.
async function openLoopback(bridge) {
  try {
    const code=await bridge.configureEnvironment("loopback");
    if (typeof code==="string" && Object.hasOwn(dialogMessages,code)) return code;
  } catch { /* A disconnected bridge cannot certify any outcome. */ }
  return "error";
}

export function LoopbackDiagnostics({disabled,compact,onOpen,proxyName="聚合网关"}) {
  const [result,setResult]=React.useState("");
  const active=React.useRef(false);
  const bridge=globalThis.sciautoDesktop;
  if (!supportsLoopback(bridge)) return null;
  const pending=result==="pending";
  async function open() {
    if (active.current || disabled) return;
    active.current=true;
    setResult("pending");
    onOpen?.();
    setResult(await openLoopback(bridge));
    active.current=false;
  }
  return h("div",{className:compact?"flex flex-wrap items-center gap-2":"sciauto-env-build"},
    !compact && h("div",null,h("strong",null,"本机连接与防火墙"),
      h("p",null,"检查工作台、",proxyName," 和 SCIAutoMemory 的 API 与控制台。防火墙更改须逐项确认，验证失败自动回退。已保存的规则可按端口撤销。")),
    h(Button,{type:"button",size:"sm",variant:"outline",disabled:disabled || pending,
      "aria-busy":pending,"data-configure-environment":"loopback",onClick:open},
      pending && h(EnvironmentActivity),pending ? "等待诊断窗口…" : "本机连接诊断…"),
    dialogMessages[result] && h("p",{role:"status",className:"text-xs text-muted-foreground"},
      dialogMessages[result],compact && result==="configured" && "请点「检测并同步」核对模型目录。"));
}

function supportsBuild(bridge,doctor) {
  // In Docker, the doctor reports the container OS. Only the desktop knows its host.
  return bridge?.platform==="win32" && bridge.supportsLocalImageBuild===true &&
    typeof bridge.configureEnvironment==="function" && (doctor.containerMode===true || doctor.platform==="win32");
}

const scope="联网获取基础镜像与依赖，在本机构建工作台、文献、科学计算和排版四个镜像。";
const optional="SCIAutoMemory 镜像可单独获取。导入后不会自动启动服务或启用记忆。";

function MemoryImageGuide({platform}) {
  if (platform==="darwin") return h("p",null,"在 Mac 上请本地构建 SCIAutoMemory 镜像。");
  if (platform==="win32") return h("p",null,"Windows x64 可在安装目录单独运行 ",
    h("code",null,".\\SCIAuto.exe --download-memory"),"。");
  return h("p",null,"Linux amd64 可单独运行 ",
    h("code",{className:"block my-2 break-all",style:{userSelect:"text"}},"python3 -B local_setup.py fetch-memory --runtime . --docker-host unix:///var/run/docker.sock"),
    "。ARM 请本地构建。");
}

function HostBuildGuide({platform}) {
  // Do not interpolate a reported path, port, label or server reply into shell instructions.
  return h("details",{className:"sciauto-disclosure","data-local-build-guide":"true"},
    h("summary",null,"在宿主机从零构建镜像"),
    h("p",null,scope,"浏览器不会执行命令。"),
    h("p",null,"请等待任务结束并停止工作台，确认 Docker 已运行。进入同版安装包中含 local_setup.py 和 components.json 的目录，用 Python 3.11 或更高版本执行。自定义状态目录请追加 --state 并指定原目录。"),
    h("code",{className:"block my-2",style:{userSelect:"text"}},"python3 -IB ./local_setup.py configure --runtime . --mode local-docker --build-from-source"),
    h("p",null,optional),
    h(MemoryImageGuide,{platform}),
    h("p",null,"如需在本机构建记忆镜像，请在第一条构建命令后追加 ",h("code",null,"--include-memory"),"。"));
}

export function LocalImageBuild({environment,writable,disabled,receipt}) {
  const {doctor,view}=environment, bridge=globalThis.sciautoDesktop;
  if (!writable || doctor.safeMode!==false) return null;
  if (!supportsBuild(bridge,doctor)) return h(HostBuildGuide,{platform:bridge?.platform || (!doctor.containerMode && doctor.platform)});
  const {configuring,message}=receipt;
  return h("section",{className:"sciauto-env-build","aria-label":"本地镜像构建"},
    h("div",null,h("strong",null,"本地构建"),h("p",null,scope),h("p",null,optional,"请在向导中选择「下载 SCIAutoMemory…」。")),
    h(Button,{type:"button",size:"sm",variant:"outline",disabled,"aria-busy":!!configuring,
      "data-configure-environment":imageBuildTarget,
      onClick:()=>{if (!disabled) void view.configure(bridge,imageBuildTarget);}},
      configuring && h(EnvironmentActivity),configuring ? "等待向导返回…" : "从零构建镜像…"),
    message && h("p",{role:"status"},message));
}
