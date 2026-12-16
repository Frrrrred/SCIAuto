import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const h=react().createElement;
export const imageBuildTarget="docker-build";

export function EnvironmentActivity() {
  return h("span",{className:"sciauto-env-wave","data-environment-loading":"true","aria-hidden":true},h("span"));
}

function supportsBuild(bridge,doctor) {
  // In Docker, the doctor reports the container OS. Only the desktop knows its host.
  return bridge?.platform==="win32" && bridge.supportsLocalImageBuild===true &&
    typeof bridge.configureEnvironment==="function" && (doctor.containerMode===true || doctor.platform==="win32");
}

const scope="联网获取基础镜像与依赖，在本机构建工作台、文献、科学计算和排版四个镜像。";
const optional="可选构建 Hindsight 镜像，不会自动启动服务或启用记忆。";

function HostBuildGuide() {
  // Do not interpolate a reported path, port, label or server reply into shell instructions.
  return h("details",{className:"sciauto-disclosure","data-local-build-guide":"true"},
    h("summary",null,"在宿主机从零构建镜像"),
    h("p",null,scope,"浏览器不会执行命令。"),
    h("p",null,"请等待任务结束并停止工作台，确认 Docker 已运行。进入同版安装包中含 local_setup.py 和 components.json 的目录，用 Python 3.11 或更高版本执行。自定义状态目录请追加 --state 并指定原目录。"),
    h("code",{className:"block my-2",style:{userSelect:"text"}},"python3 -IB ./local_setup.py configure --runtime . --mode local-docker --build-from-source"),
    h("p",null,optional,"如需构建，请追加 ",h("code",null,"--include-hindsight"),"。"));
}

export function LocalImageBuild({environment,writable,disabled,receipt}) {
  const {doctor,view}=environment, bridge=globalThis.sciautoDesktop;
  if (!writable || doctor.safeMode!==false) return null;
  if (!supportsBuild(bridge,doctor)) return h(HostBuildGuide);
  const {configuring,message}=receipt;
  return h("section",{className:"sciauto-env-build","aria-label":"本地镜像构建"},
    h("div",null,h("strong",null,"本地构建"),h("p",null,scope),h("p",null,optional)),
    h(Button,{type:"button",size:"sm",variant:"outline",disabled,"aria-busy":!!configuring,
      "data-configure-environment":imageBuildTarget,
      onClick:()=>{if (!disabled) void view.configure(bridge,imageBuildTarget);}},
      configuring && h(EnvironmentActivity),configuring ? "等待向导返回…" : "从零构建镜像…"),
    message && h("p",{role:"status"},message));
}
