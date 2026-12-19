import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const React=react(), h=React.createElement;
export const imageBuildTarget="docker-build";

export function EnvironmentActivity() {
  return h("span",{className:"sciauto-env-wave","data-environment-loading":"true","aria-hidden":true},h("span"));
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
