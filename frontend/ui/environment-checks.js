import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as icons from "./sciauto-icons.js";
import { desktopVenvName, macTypstCommand, typstVersion } from "./mac-typst.js";
import { createPackageShelf, SciencePackages } from "./science-packages.js";
import { EnvironmentActivity, LocalImageBuild, LoopbackDiagnostics, imageBuildTarget,
  ScienceComponentCenter, scienceTarget, scienceReceipt, scienceSelection } from "./environment-build.js";
import { PROXY_NAME } from "./local-proxy.js";

const React = react(), h = React.createElement;

const services = {
  "science-runner":{label:"离线计算沙箱",short:"计算沙箱",target:"r"},
  typesetter:{label:"排版沙箱",short:"排版沙箱",target:"tex_typst"},
  "paper-mcp":{label:"文献检索与引文审计",target:"container_sidecars"},
};

function checkObservation(check) {
  if (!check?.id || (check.components != null && !Array.isArray(check.components))) return false;
  return partsOf(check).every(part=>part?.id && typeof part.ok==="boolean");
}

function runnerConfirms(service,tool,container) {
  // Older desktop probes could report a host tool instead of the runner.
  const capable=service.capabilities?.[tool];
  return service.ok && (capable===true || (container && capable===undefined));
}

function withService(row,service,container) {
  if (!service) return row;
  if (service.id==="science-runner" && row.status==="ok") {
    const tool=row.id==="python" ? "python" : "Rscript";
    if (!runnerConfirms(service,tool,container)) {
      return {...row,service,status:"warn",sample:null,
        detail:row.label+"未通过检测，请核对计算沙箱后重新检测。"};
    }
  }
  return {...row,service};
}

function containerChecks(checks,container) {
  const reported=checks.find(row=>row.id==="container_sidecars");
  // The server lists configured services only. Absence says nothing about their health.
  if (!reported && !container) return checks;
  if (!reported) return [...checks,{
    id:"container_sidecars",label:"容器沙箱服务",status:"optional",detail:"未检测到已配置的服务",
  }];
  return checks.map(row=>{
    if (!container && !["python","r"].includes(row.id)) return row;
    const service=partsOf(reported).find(part=>services[part.id]?.short && services[part.id].target===(row.id==="python"?"r":row.id));
    return withService(row,service,container);
  });
}

async function readEnvironment(request, project, force) {
  const result = await request("lab-resources", {
    project, op: "r16-doctor", args: force ? {refresh:true} : {},
  });
  if (!Array.isArray(result?.checks) || !result.checks.length) throw Error("未收到环境检查结果");
  if (!result.checks.every(checkObservation)) throw Error("环境检测结果不完整，请重新检测。");
  return {...result,checks:containerChecks(result.checks,result.containerMode===true)};
}

async function sampleEnvironment(request, project, force) {
  try {
    return {doctor:await readEnvironment(request,project,force)};
  } catch (error) {
    return {problem:error?.message || "无法读取运行环境"};
  }
}

function watchReturn(view, refresh) {
  const target = globalThis.window;
  // A native dialog may return focus before the installer sends its receipt.
  const unwatch = view.subscribe(()=>{if (view.snapshot().action.verify==="needed") refresh();});
  if (!(target instanceof EventTarget)) return unwatch;
  const onFocus = () => {
    if (view.snapshot().recheck) return refresh();
  };
  target.addEventListener("focus",onFocus);
  return () => {unwatch(); target.removeEventListener("focus",onFocus);};
}

// A normal visit may use a cached observation. A deliberate retry must sample the same runtime again.
export function useEnvironment(request, project, active = true, savedView) {
  const view = React.useMemo(()=>savedView || createEnvironmentView(), [savedView,request,project]);
  const [status, setStatus] = React.useState({});
  const generation = React.useRef(0);
  const enabled = active && !!request;
  const refresh = React.useCallback(async (force = true) => {
    if (!enabled) return;
    const ticket = ++generation.current;
    const recheck = view.beginProbe(force);
    setStatus(previous=>({pending:true,doctor:force ? previous.doctor : null}));
    const result = await sampleEnvironment(request,project,recheck.fresh);
    if (generation.current !== ticket) return;
    const docker=view.finishProbe(project,result.doctor,recheck);
    setStatus(previous=>({doctor:previous.doctor,...result}));
    if (docker) void view.inspect(request,project,docker,globalThis.sciautoDesktop);
  }, [request, project, enabled, view]);
  React.useLayoutEffect(() => {
    if (!enabled) { setStatus({}); return; }
    refresh(false);
    const unsubscribe = watchReturn(view,refresh);
    return () => {
      ++generation.current;
      unsubscribe();
    };
  }, [refresh,view,enabled]);
  return {refresh, request, project, view, ...status};
}

const controls = {
  python: "选择 Python 解释器",
  docker: "配置 Docker",
  r: "配置计算沙箱",
  tex_typst: "配置排版沙箱",
  container_sidecars: "管理容器服务",
};
const downloads = {
  python: ["下载 Python", "https://www.python.org/downloads/"],
  r: ["下载 R", "https://cran.r-project.org/"],
  docker: ["下载 Docker Desktop", "https://www.docker.com/products/docker-desktop/"],
  xelatex: ["下载 MiKTeX", "https://miktex.org/download"],
  typst: ["获取 Python Typst", "https://pypi.org/project/typst/" + typstVersion + "/"],
};
const macDownloads = {
  ...downloads,
  r: ["下载 Mac 版 R", "https://cran.r-project.org/bin/macosx/"],
  xelatex: ["下载 MacTeX", "https://tug.org/mactex/"],
};
const outcomes = {
  saved: "设置已保存，下次打开工作台时构建容器。当前服务仍沿用原配置。",
  configured: "配置已完成。请等任务结束后，从托盘重启服务，再重新检测。",
  cancelled: "已取消，配置未更改。",
  busy: "正在处理另一项配置，请稍后重试。",
  unavailable: "当前窗口无法打开配置，请从桌面托盘进入「运行环境…」。",
  error: "未能完成配置，请查看运行日志后重试。",
};
const dependencies = {r:"R",docker:"Docker Desktop",xelatex:"XeLaTeX",typst:"Typst"};
const installOutcomes = {
  installed:"",
  restart:"请重启 Windows 后再检测。",
  cancelled:"已取消安装。",
  unavailable:"当前环境无法启动安装程序，可从官网手动获取。",
  busy:outcomes.busy,
  error:"未能完成安装，可重试或从官网手动获取。",
};

function partsOf(check) {
  return Array.isArray(check?.components) ? check.components : [];
}

function missingDownloads(check, container) {
  if (container || check.status === "ok") return [];
  if (check.id === "tex_typst") {
    return partsOf(check).filter(part => !part.ok && ["typst","xelatex"].includes(part.id)).map(part => part.id);
  }
  return ["python","docker","r"].includes(check.id) ? [check.id] : [];
}

const hostGuidance = {
  gateway: "在模型连接中管理服务商、凭据和可用模型。",
  python: "更换 Python 解释器前，请等任务完成，在托盘选择「停止服务并退出」，再从开始菜单打开「配置 SCIAuto 环境」，选择 Python 3.11 或更高版本。",
  docker: "此处只检查 Docker 命令。启动本机引擎后，点「检查科学镜像」核对镜像是否可用，不会自动下载。",
  r: "请将 Rscript 所在目录加入 PATH，以便受控命令调用本机 R。Agent 的 R 脚本工具使用计算沙箱或 R 容器镜像。",
  container_sidecars: "这里列出已配置的服务。可在 Docker 配置中增补文献检索、离线计算或排版沙箱。",
};
const containerGuidance = {
  ...hostGuidance,
  python: "当前解释器位于工作台容器。配置计算沙箱后，将检测沙箱内的解释器。切换到本机 Python 前，请等任务结束后从托盘停止服务。",
  docker: "工作台运行在 Docker 中。请在宿主机管理引擎和容器服务。",
  r: "要在计算沙箱运行 R，请在 Docker 配置中勾选「离线计算沙箱」并构建。沙箱在线仅表示服务可连接。",
  tex_typst: "XeLaTeX 可由排版沙箱提供。在 Docker 配置中勾选「排版沙箱」并构建，Python Typst 单独检测。",
};

function compilerDescription(check) {
  if (check.status==="ok") return "两种排版工具均已就绪，可按文稿格式选择。";
  const missing=missingDownloads(check,false);
  return "按需选择排版工具。" +
    (missing.includes("xelatex") ? "XeLaTeX 需加入主机 PATH。" : "") +
    (missing.includes("typst") ? "Python Typst 需安装到工作台所用的 Python 环境。" : "");
}

function hostDescription(check) {
  if (check.id==="docker" && check.status!=="ok") return "安装 Docker 后启动本机引擎，再点击「重新检测」。";
  if (check.id==="r" && check.status==="ok") return "工作台可检测到 R。可在主机更新 R，或切换到 Docker 计算沙箱。";
  if (check.id==="tex_typst") return compilerDescription(check);
  return Object.hasOwn(hostGuidance,check.id) ? hostGuidance[check.id] : "";
}

function macDescription(check) {
  if (check.id==="python") return "当前工作台使用本机 Python。更换运行方式前，请先保存工作并等待任务结束。";
  if (check.id==="r" && check.status!=="ok")
    return "在 R 官网选择与你的 Mac 匹配的安装包。M 系列芯片请选择 Apple Silicon（arm64），安装后返回这里检测 Rscript。";
  if (check.id==="docker" && check.status!=="ok")
    return "将 Docker 拖入「应用程序」，打开 Docker Desktop 并完成首次设置，再返回这里检测。";
  const missing=missingDownloads(check,false);
  if (missing.includes("xelatex"))
    return "MacTeX 包含 XeLaTeX，安装后返回这里复检。" +
      (missing.includes("typst") ? "Python Typst 需安装到工作台所用的 Python 环境。" : "");
  return hostDescription(check);
}

const serviceStates={legacy:"需要更新",unauthorized:"认证失败",wrong_role:"角色不匹配",offline:"离线"};
const serviceHelp={
  legacy:"请在桌面端更新对应容器，再重新检测工具和版本。",
  unauthorized:"容器认证失败，请在桌面端重新配置服务后再检测。",
  wrong_role:"连接的服务与所选容器角色不匹配，请核对容器配置。",
  offline:"请在宿主机检查对应容器是否正在运行，恢复后点击「重新检测」。",
};

function serviceDescription(check) {
  const service=check.service;
  if (serviceHelp[service.state]) return serviceHelp[service.state];
  if (!service.ok) return serviceHelp.offline;
  if (service.state!=="ready") return "服务在线，尚未确认沙箱内的工具。请更新计算或排版容器并重新检测。";
  if (check.id==="python") return "工作台和计算沙箱使用独立的 Python 环境。";
  if (check.id==="r") return service.capabilities?.Rscript ? "R 脚本在离线计算沙箱运行。" : "计算沙箱未检测到 Rscript，请检查计算容器。";
  return "排版工具按实际执行环境分别检测。";
}

function describe(check, doctor) {
  if (check.id==="personal_storage") return check.guidance || "核对个人设置的格式和读写权限。";
  if (check.service) return serviceDescription(check);
  if (!doctor.containerMode) return doctor.platform==="darwin" ? macDescription(check) : hostDescription(check);
  if (check.id==="python" && globalThis.sciautoDesktop?.platform==="darwin")
    return "当前解释器位于工作台容器。请等待任务结束后再切换到本机 Python。";
  return Object.hasOwn(containerGuidance,check.id) ? containerGuidance[check.id] : "";
}

function displayDetail({id,detail}) {
  if (!["r","docker","tex_typst","xelatex"].includes(id)) return detail;
  // The aggregate may include a successful XeLaTeX probe even when Typst is missing.
  const version=/^(\S+) \(exit 0\)\s*(.*)$/.exec(detail);
  return version ? version[2] || version[1] : detail;
}

function summary(check, container) {
  if (container && check.status !== "ok") {
    if (check.id === "docker") return "由宿主机管理";
    if (check.id === "r" && check.service?.state!=="ready") return check.service ? "R 待确认" : "未配置计算沙箱";
  }
  const parts = partsOf(check);
  if (parts.length) return parts.filter(p => p.ok).length + " / " + parts.length + " 就绪";
  return displayDetail(check) || ({ok:"就绪", warn:"需检查", optional:"可选", offline:"离线"})[check.status] || "未就绪";
}

function cardLed(check,image) {
  return ({
    ok:"sciauto-led-ok", warn:"sciauto-led-warn", error:"sciauto-led-danger", offline:"sciauto-led-danger",
  })[image?.tone || check.status] || "sciauto-led-idle";
}

function cardSummary(check,progress,image,container) {
  const status=image?.startup ? "正在连接引擎…" : image?.summary;
  return h("span", {className:"sciauto-env-summary", title:progress || displayDetail(check)},
    check.service && check.service.state!=="ready" && services[check.service.id].short+(serviceStates[check.service.state] || (check.service.ok?"在线":"离线"))+" · ",
    progress || status || summary(check,container));
}

function EnvironmentCard({check, selected, container, select, image, action}) {
  const progress=action.id===check.id && installProgress(action);
  return h("button", {type:"button", className:"sciauto-env-card", "data-environment-check":check.id,
    "aria-expanded":selected, "aria-busy":!!(progress || image?.startup), onClick:()=>select(selected ? null : check.id)},
    h("span", {className:"sciauto-led " + cardLed(check,image), "aria-hidden":true}),
    h("strong", null, check.id==="docker" && !container ? "Docker 命令" : check.label),
    cardSummary(check,progress,image,container),
    icons.ChevronRightSvg && h(icons.ChevronRightSvg, {className:"size-3.5", "aria-hidden":true}));
}

function actionBusy(action) {
  return action.result==="pending" || action.verify==="needed" || action.verify==="checking";
}

function installProgress(action) {
  if (!action.tool || !actionBusy(action)) return "";
  return (action.result==="pending" ? "正在处理 " : "正在重新检测 ")+dependencies[action.tool]+"…";
}

async function desktopResult(bridge,id,tool) {
  try {
    const result=tool ? await bridge.installDependency(tool) : await bridge.configureEnvironment(id);
    if (id===scienceTarget) return scienceReceipt(result);
    if (result==="restart" && bridge.platform!=="win32") return "error";
    if (typeof result==="string" && Object.hasOwn(tool ? installOutcomes : outcomes,result)) return result;
  } catch {
    // A disconnected host cannot certify the outcome. Still verify the installation.
  }
  return "error";
}

function beginProbe({action,recheck,probeSequence},force,publish) {
  const fresh = force || !!recheck || !!action.verify;
  const sequence = probeSequence+1;
  const patch = {probe:null,probeSequence:sequence};
  if (fresh) {
    patch.image = patch.recheck = null;
    patch.action = action.verify ? {...action,verify:"checking"} : action.result==="pending" ? action : {};
  }
  publish(patch);
  return {fresh,sequence};
}

function installedDocker(action,project) {
  return action.project===project && action.tool==="docker" && action.result==="installed";
}

function verifiedDocker(action,project,doctor) {
  if (!installedDocker(action,project) || doctor?.safeMode!==false || !windowsHost(doctor)) return;
  return doctor.checks.find(check=>check.id==="docker" && check.status==="ok");
}

function finishProbe({action,image,probeSequence},project,doctor,{fresh,sequence},publish) {
  if (sequence!==probeSequence) return;
  const patch = {probe:fresh && doctor ? {project,doctor,sequence} : null};
  if (image && !sameDocker(image,project,doctor)) patch.image=null;
  // Retry a failed verification on the next visit, without polling or reopening the installer.
  if (action.verify==="checking") patch.action={...action,verify:doctor ? null : "retry"};
  publish(patch);
  // Only the fresh, single-use receipt can trigger the same read-only local probe as the button.
  if (action.verify==="checking") return verifiedDocker(action,project,doctor);
}

// Only an acknowledged desktop launch or explicit resume owns a retry budget. Keep its absolute
// deadline with the project, but run timers only while environment settings are open.
const startupDelays=[5000,10000,15000,15000,15000];
const startupLimit=90000;

function nextStartup(previous) {
  const now=Date.now();
  const attempt=previous ? previous.attempt+1 : 0;
  if (attempt>=startupDelays.length) return {launch:"expired"};
  const expires=previous ? previous.expires : now+startupLimit;
  return {launch:"opened",startup:{attempt,expires,due:now+startupDelays[attempt]}};
}

function startupExpired(startup) {
  return startup && Date.now()>=startup.expires;
}

function armStartup(view,image,request,project) {
  const {attempt,expires,due}=image.startup;
  const next=()=>{
    if (view.snapshot().image!==image) return;
    if (startupExpired(image.startup)) return view.stopStartup(image,"expired");
    void view.inspect(request,project,{detail:image.version},globalThis.sciautoDesktop);
  };
  const at=image.pending ? expires : Math.min(due,expires);
  const timer=setTimeout(next,Math.max(0,at-Date.now()));
  const focus=!attempt && !image.pending && globalThis.window;
  if (focus) focus.addEventListener("focus",next);
  return ()=>{
    clearTimeout(timer);
    if (focus) focus.removeEventListener("focus",next);
  };
}

function useDockerStartup({view,request,project,doctor,pending,problem},image,writable) {
  React.useLayoutEffect(()=>{
    if (!image?.startup || pending || !doctor) return;
    if (problem || !sameDocker(image,project,doctor) || !canManageDesktopTools(doctor,writable))
      return view.stopStartup(image);
    if (startupExpired(image.startup)) return view.stopStartup(image,"expired");
    return armStartup(view,image,request,project);
  },[view,image,request,project,doctor,pending,problem,writable]);
}

async function finishInspection({project,version,sequence,startup},result,bridge) {
  const image={project,version,pending:false,sequence,...result,time:new Date().toLocaleString()};
  if (result.state==="offline") {
    image.setup=await firstRunState(bridge);
    if (startup && image.setup) Object.assign(image,nextStartup(startup));
  }
  return image;
}

function inspectionTicket(state,project,version) {
  const previous=state.image?.startup ? state.image : null;
  const sequence=state.imageSequence+1;
  const image={...previous,project,version,pending:true,sequence};
  const action=isImageSetup(state.action.id,state.action.tool) ? {} : state.action;
  return {image,imageSequence:sequence,action};
}

function isImageSetup(id,tool) {
  return !tool && (id==="docker" || id===imageBuildTarget);
}

async function inspectDocker(view,publish,request,project,check,bridge) {
  const state=view.snapshot();
  if (state.image?.pending || actionBusy(state.action)) return;
  const patch=inspectionTicket(state,project,check.detail);
  const ticket=patch.image;
  publish(patch);
  const result=await inspectScienceImage(request,project);
  if (view.snapshot().image!==ticket) return;
  if (startupExpired(ticket.startup)) return view.stopStartup(ticket,"expired");
  const image=await finishInspection(ticket,result,bridge);
  if (view.snapshot().image===ticket) publish({image});
}

async function openDesktop(view,publish,bridge,image) {
  if (image!==view.snapshot().image || !image?.setup?.desktop || image.launch==="pending" || image.startup) return;
  const ticket={...image,launch:"pending"};
  publish({image:ticket});
  const launch=await askDocker(bridge);
  if (view.snapshot().image===ticket) publish({image:{...ticket,...(launch==="opened" ? nextStartup() : {launch})}});
}

// An explicit image check can follow its project. Always re-read the runtime before showing it.
export function createEnvironmentView() {
  let state = {selected:null,action:{},probeSequence:0,probe:null,imageSequence:0};
  const listeners = new Set();
  function publish(patch) {
    state = {...state,...patch};
    listeners.forEach(notify=>notify());
  }
  return {
    packages:createPackageShelf(),
    snapshot:()=>state,
    select:selected=>publish({selected}),
    subscribe(notify) {
      listeners.add(notify);
      return ()=>listeners.delete(notify);
    },
    checkOnReturn:id=>publish({recheck:id}),
    beginProbe:force=>beginProbe(state,force,publish),
    finishProbe:(project,doctor,ticket)=>finishProbe(state,project,doctor,ticket,publish),
    inspect(request,project,check,bridge) { return inspectDocker(this,publish,request,project,check,bridge); },
    openDocker(bridge,image) { return openDesktop(this,publish,bridge,image); },
    resumeStartup(image) {
      if (image===state.image && ["expired","stopped"].includes(image?.launch) && !image.pending)
        publish({image:{...image,...nextStartup()}});
    },
    stopStartup(image,launch="stopped") {
      if (image===state.image && image?.startup)
        publish({image:{...image,startup:null,pending:false,launch}});
    },
    async configure(bridge,id,tool,project) {
      if (actionBusy(state.action)) return;
      if (tool && !Object.hasOwn(dependencies,tool)) return;
      const keep=isImageSetup(id,tool) && !state.image?.pending && !state.image?.startup;
      const action={id,tool,platform:bridge?.platform};
      publish({image:keep ? state.image : null,recheck:null,probe:null,action:{...action,result:"pending"}});
      const result=await desktopResult(bridge,id,tool);
      const reset=["saved","configured"].includes(result) ? {image:null} : {};
      const recheck=tool || (id===scienceTarget && ["saved","configured","installed","error"].includes(result));
      publish({...reset,action:{...action,project,result,verify:recheck ? "needed" : null}});
    },
  };
}

function configurationFeedback(action,id) {
  if (id==="docker" && action.id===imageBuildTarget) return {};
  if (action.id!==id) return {message:installProgress(action) || (actionBusy(action) ? "请先完成当前的运行环境配置。" : null)};
  if (action.tool) return {};
  return {message:outcomes[action.result],configuring:action.result==="pending"};
}

function MacRuntimePicker({id,bridge,disabled,secondary}) {
  const [unavailable,setUnavailable]=React.useState(false);
  const role={r:"科学计算",tex_typst:"LaTeX 排版",container_sidecars:"论文工具"}[id];
  const hint=role ? "可在「Docker 容器」中勾选「"+role+"」。" : "可切换本机与容器模式。";
  if (unavailable || typeof bridge.openRuntimePicker!=="function")
    return h("span",null,"在菜单栏选择「SCIAuto → 切换运行方式…」，",hint);
  function open() {
    // The native bridge checks the current user gesture. Acceptance only opens the dialog.
    try { if (bridge.openRuntimePicker(id)===true) return; } catch { /* Use the menu instead. */ }
    setUnavailable(true);
  }
  return h(React.Fragment,null,
    h(Button,{type:"button",size:"sm",variant:secondary?"outline":undefined,disabled,onClick:open,"data-configure-environment":id},"切换运行方式…"),
    role && h("span",null,hint));
}

function ConfigureAction({id, writable, view, label, secondary, doctor}) {
  const {action} = view.snapshot();
  const bridge = globalThis.sciautoDesktop;
  if (!Object.hasOwn(controls,id)) return null;
  if (!writable) return h("span", null, "只读模式下无法更改运行环境。");
  if (bridge?.platform==="darwin")
    return h(MacRuntimePicker,{id,bridge,disabled:actionBusy(action),secondary});
  if (typeof bridge?.configureEnvironment !== "function") {
    if (doctor.platform==="darwin") return null;
    return h("span", null, "在 Windows 桌面端，右键单击托盘图标，选择「运行环境…」。");
  }
  const {message,configuring}=configurationFeedback(action,id);
  return h(React.Fragment, null,
    h(Button, {type:"button", size:"sm", variant:secondary?"outline":undefined, disabled:actionBusy(action), onClick:()=>view.configure(bridge,id),
      "data-configure-environment":id}, configuring ? "等待配置…" : label),
    message && h("p", {role:"status"}, message));
}

function Measurements({check, container}) {
  const parts = partsOf(check);
  if (!parts.length) return h("code", null, displayDetail(check) || summary(check,container));
  const offline = check.id === "container_sidecars" ? "离线" : "未就绪";
  return h("ul", null, parts.map(part =>
    h("li", {key:part.id}, h("strong", null, services[part.id]?.label && services[part.id].label+" · ",part.label), serviceStates[part.state] || (part.ok ? "就绪" : offline),
      part.id === "xelatex" && part.detail && h("code", null, displayDetail(part)))));
}

function SandboxStatus({check,managed}) {
  if (!managed) return null;
  const service = check.service?.id || Object.keys(services).find(id=>services[id].short && services[id].target===check.id);
  if (!service) return null;
  const sidecar = check.service;
  const version=check.id==="r" ? sidecar?.rVersion : check.id==="python" ? sidecar?.pythonVersion : "";
  if (sidecar?.state==="ready" && (!version || check.detail?.includes(version))) return null;
  const state=serviceStates[sidecar?.state] || (sidecar?.ok ? "在线" : "离线");
  return h("p", null, services[service].label, " · ", service, " · ",
    sidecar ? "服务"+state : "未收到服务检测结果",
    sidecar?.state==="ready" && version && " · "+(check.id==="r" ? "R " : "Python ")+version);
}

function configureTarget(check) {
  if (check.id!=="container_sidecars") return check.id;
  const offline=partsOf(check).filter(part=>!part.ok);
  return offline.length===1 ? services[offline[0].id]?.target || check.id : check.id;
}

function DownloadLink({id, onClick, platform}) {
  const [label, href] = (platform==="darwin" ? macDownloads : downloads)[id];
  return h("a", {href, onClick, target:"_blank", rel:"noopener noreferrer"}, label,
    icons.ExternalSvg && h(icons.ExternalSvg,{className:"size-3"}));
}

function windowsHost(doctor) {
  return doctor.containerMode===false && doctor.platform==="win32";
}

function canManageDesktopTools(doctor,writable,platform="win32") {
  return writable && doctor.safeMode===false && doctor.containerMode===false &&
    doctor.platform===platform && globalThis.sciautoDesktop?.platform===platform;
}

function desktopTypstTarget(doctor,check,writable) {
  if (check.id!=="tex_typst" || check.status!=="optional") return;
  const part=partsOf(check).find(part=>part.id==="typst" && !part.ok);
  if (canManageDesktopTools(doctor,writable)) return desktopVenvName(part?.windowsVenv);
  if (canManageDesktopTools(doctor,writable,"darwin")) return desktopVenvName(part?.macVenv);
}

function nativeTools(doctor,check,writable,typstTarget,missing) {
  const mac=canManageDesktopTools(doctor,writable,"darwin");
  if (!mac && !canManageDesktopTools(doctor,writable)) return [];
  if (check.status!=="optional") return [];
  if (typeof globalThis.sciautoDesktop.installDependency!=="function") return [];
  return missing.filter(id=>id==="typst" ? !!typstTarget : id==="r" || id==="xelatex" || (!mac && id==="docker"));
}

function needsManualInstall(action,tool) {
  return action.tool===tool && ["unavailable","error","installed"].includes(action.result) && !action.verify;
}

function InstallAction({tool,check,environment}) {
  const {view,pending,problem,doctor}=environment;
  const {action}=view.snapshot();
  const busy=actionBusy(action);
  const label=dependencies[tool];
  const manual=needsManualInstall(action,tool) && !(doctor.platform==="darwin" && tool==="typst");
  return h(React.Fragment,null,
    h(Button,{type:"button",size:"sm","data-install-dependency":tool,disabled:busy || pending || !!problem,
      onClick:()=>view.configure(globalThis.sciautoDesktop,check.id,tool,environment.project)},
      busy && action.tool===tool ? installProgress(action) : "安装 "+label),
    manual && h(DownloadLink,{id:tool,platform:doctor.platform,onClick:()=>view.checkOnReturn(check.id)}));
}

function installMessage(action,check,{pending,problem,doctor}) {
  const {tool,result}=action;
  const label=dependencies[tool];
  if (result==="pending") return "请在桌面窗口确认安装 "+label+"，结束后自动检测。";
  if (pending) return "正在重新检测 "+label+"…";
  if (problem) return "未能确认 "+label+" 的状态，请重新检测。";
  if (check.service || doctor.containerMode!==false || doctor.platform!==action.platform) return "运行环境已切换，无法确认本机 "+label+" 的安装结果。";
  if (toolDetected(check,tool)) return detectedTool(tool,result);
  if (offerMacCommand(doctor,action,check)) return "仍未检测到 Typst，可重试或展开上方说明复制安装命令。";
  return installOutcomes[result] || "仍未检测到 "+label+"，请检查安装结果后重新检测。";
}

function offerMacCommand(doctor,action,check) {
  return doctor.platform==="darwin" && needsManualInstall(action,"typst") && desktopTypstTarget(doctor,check,true);
}

function toolDetected(check,tool) {
  return check.id==="tex_typst" ? partsOf(check).find(p=>p.id===tool)?.ok : check.status==="ok";
}

function detectedTool(tool,result) {
  if (result==="restart") return installOutcomes.restart;
  const receipt=result==="installed" ? "" : result==="cancelled" ? installOutcomes.cancelled : "安装程序未确认完成。";
  return receipt+(tool==="docker" ? "Docker 命令已就绪。请启动 Docker Desktop 后检查科学镜像。" : dependencies[tool]+" 已就绪。");
}

function TypstSetup({name,view,mac}) {
  const [feedback,setFeedback]=React.useState("");
  const terminal=mac ? "「终端」" : "PowerShell";
  // The command uses a fixed desktop path and a validated directory name, never the diagnostic text.
  const command=mac ? macTypstCommand(name) : '& { $py = "$env:LOCALAPPDATA\\SCIAuto\\'+name+'\\Scripts\\python.exe"; '+
    '& $py -I -m ensurepip; if ($?) { & $py -I -m pip --isolated --require-virtualenv install '+
    '--index-url https://pypi.org/simple --only-binary=:all: --no-deps typst=='+typstVersion+' } }';
  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setFeedback("已复制。请在 "+terminal+" 中粘贴并执行。");
      view.checkOnReturn("tex_typst");
    } catch {
      setFeedback("无法访问剪贴板，请手动复制上方命令。");
    }
  }
  return h("details",{className:"sciauto-disclosure"},
    h("summary",null,"在工作台环境中补充 Typst"),
    h("p",null,"在本机 "+terminal+" 中运行以下命令，将为当前工作台虚拟环境准备 pip，并从 PyPI 下载 Typst。"),
    h("code",{className:"block my-2",style:{userSelect:"text"}},command),
    h(Button,{type:"button",size:"sm",variant:"outline",onClick:copy},"复制 Typst 安装命令"),
    feedback && h("p",{role:"status"},feedback));
}

function sameDocker(image,project,doctor) {
  const cli=doctor?.checks.find(check=>check.id==="docker");
  return project===image.project && doctor?.containerMode===false && cli?.status==="ok" && cli.detail===image.version;
}

const imageStates={
  ready:{summary:"引擎可用 · 镜像就绪",tone:"ok",steps:["已连接","就绪"]},
  missing:{summary:"引擎可用 · 缺少镜像",tone:"warn",steps:["已连接","缺少镜像"],hint:"请在「配置 Docker」中检查计算沙箱和镜像设置。"},
  offline:{summary:"引擎未连接",tone:"warn",steps:["未连接","待检查"],hint:"请启动 Docker Desktop 或本机引擎，确认当前用户有访问权限后再检查。"},
  permission:{summary:"引擎访问受限",tone:"warn",steps:["访问受限","待检查"],hint:"请确认当前账户有 Docker 使用权限，重新登录后再检查。"},
  windows:{summary:"引擎使用 Windows 容器",tone:"warn",steps:["Windows 容器","需切换引擎"],hint:"请在 Docker Desktop 托盘菜单切换到 Linux 容器，待引擎启动后再检查。"},
  unavailable:{summary:"命令不可用",tone:"warn",hint:"请点击「重新检测」更新安装状态。"},
  invalid:{summary:"镜像配置需检查",tone:"warn",steps:["待核实","请核对配置"]},
  unsupported:{summary:"由宿主机管理",tone:"warn"},
};

const unconfirmed={summary:"镜像待核实",tone:"warn"};

function validImageResult(result) {
  return typeof result?.state==="string" && Object.hasOwn(imageStates,result.state) &&
    typeof result.detail==="string" && result.detail.trim();
}

function scienceImageResult(result) {
  const invalid={...unconfirmed,detail:"未收到有效的镜像检查结果，请重试。"};
  if (!validImageResult(result)) return invalid;
  const state=result.state==="offline" && result.cause==="permission" ? "permission" : result.state;
  const status=imageStates[state];
  if (state!=="ready") return {...status,state,detail:result.detail};
  if (typeof result.imageId!=="string" || !/^sha256:[a-f0-9]{64}$/i.test(result.imageId)) return invalid;
  const shortId=result.imageId.slice(7,19);
  return {...status,ready:true,shortId,detail:result.detail+" · "+shortId};
}

async function inspectScienceImage(request,project) {
  try {
    return scienceImageResult(await request("lab-resources",{project,op:"r16-doctor",args:{action:"science-image"}}));
  } catch (error) {
    return {...unconfirmed,detail:error?.message || "无法检查科学镜像，请重试。"};
  }
}

function inspectionFeedback(image,installed) {
  if (!image) return null;
  if (installed) return installedInspection(image);
  if (!image.detail) return null;
  return "上次检查 "+image.time+" · "+image.detail+" "+(image.hint || "");
}

function installedInspection(image) {
  const receipt="Docker 客户端已安装。";
  if (image.pending) return receipt+"正在检查本机引擎和科学镜像…";
  if (image.ready) return receipt+image.summary+" · "+image.shortId;
  if (image.state==="offline") return receipt+image.summary+"。请打开 Docker Desktop 完成首次设置，启动引擎后再检查。";
  if (image.state==="missing") return receipt+image.summary+"。"+image.hint;
  return receipt+image.detail+" "+(image.hint || "");
}

async function firstRunState(bridge) {
  if (bridge?.platform!=="win32" || typeof bridge.dockerFirstRun!=="function") return null;
  try {
    const status=await bridge.dockerFirstRun();
    if (typeof status?.desktop!=="boolean") return null;
    const version=typeof status.wsl==="string" && /^\d{1,4}\.\d{1,4}\.\d{1,4}(\.\d{1,4})?$/.test(status.wsl);
    return {desktop:status.desktop, wsl:version ? status.wsl : ""};
  } catch { return null; }
}

const dockerLaunch={
  pending:"请在桌面窗口确认打开 Docker Desktop。",
  cancelled:"已取消打开 Docker Desktop。",
  expired:"引擎仍未连接，已停止自动检查。请在 Docker Desktop 中完成首次设置或查看启动提示，再点击「检查科学镜像」。",
  stopped:"已停止自动检查。引擎启动后可点击「检查科学镜像」。",
  busy:outcomes.busy,
  error:"未能安全打开 Docker Desktop，请从开始菜单手动启动后再检查。",
};

async function askDocker(bridge) {
  try {
    const outcome=await bridge.openDockerDesktop();
    if (["opened","cancelled","busy"].includes(outcome)) return outcome;
  } catch { /* Keep the manual option if the desktop window closed. */ }
  return "error";
}

function wslAdvice(version) {
  if (!version) return {command:"wsl --version",label:"复制 WSL 检查命令",
    hint:"未确认 WSL 版本。先运行 wsl --version，若未安装，在管理员 PowerShell 中运行 wsl --install --no-distribution，按提示重启。"};
  const [major,minor,patch]=version.split(".").map(Number);
  const old=major<2 || (major===2 && (minor<1 || (minor===1 && patch<5)));
  if (old) return {command:"wsl --update",label:"复制 WSL 更新命令",
    hint:"WSL "+version+"。请运行 wsl --update 更新至 2.1.5 或更高版本，按提示重启。"};
  return {hint:"WSL "+version+"。若仍无法启动，请检查虚拟化和「虚拟机平台」是否启用。"};
}

function useWslReturn({image,environment,bridge,disabled,check},copied) {
  const {view,request,project}=environment;
  React.useLayoutEffect(()=>{
    if (disabled || copied!==image || !globalThis.window) return;
    const refresh=()=>{
      if (view.snapshot().image===image) void view.inspect(request,project,check,bridge);
    };
    window.addEventListener("focus",refresh);
    return ()=>window.removeEventListener("focus",refresh);
  },[disabled,copied,image,view,request,project,check,bridge]);
}

function WslAdvice(props) {
  const {image,disabled}=props;
  const {command,label,hint}=wslAdvice(image.setup.wsl);
  const [copied,setCopied]=React.useState(null);
  useWslReturn(props,copied);
  async function copy() {
    try { await navigator.clipboard.writeText(command); setCopied(image); }
    catch { setCopied(false); }
  }
  return h(React.Fragment,null,
    command && !image.startup && h(Button,{type:"button",size:"sm",variant:"outline",disabled,onClick:copy},label),
    h("p",{"data-wsl-status":true},hint," ",
      h("a",{"data-wsl-guide":true,href:"https://learn.microsoft.com/zh-cn/windows/wsl/install",target:"_blank",rel:"noopener noreferrer"},"WSL 安装指南")),
    copied===image && h("p",{role:"status"},"已复制。请在 PowerShell 中运行，返回工作台后自动检查一次。"),
    copied===false && h("p",{role:"status"},"请手动复制命令，在 PowerShell 中运行后再检查。"));
}

function DockerFirstRun({image,environment,bridge,disabled,check}) {
  const {view}=environment;
  const desktop=image.setup.desktop;
  const hint=desktop ? "首次启动请在 Docker Desktop 确认许可，等待引擎启动后再检查。"
    : "默认位置未找到 Docker Desktop。请从开始菜单启动已有安装，或检查 Docker 客户端来源。";
  return h(React.Fragment,null,
    ["expired","stopped"].includes(image.launch) && h(Button,{type:"button",size:"sm",disabled,
      onClick:()=>view.resumeStartup(image)},"继续自动检查"),
    image.startup ? h(Button,{type:"button",size:"sm",variant:"outline",
      onClick:()=>view.stopStartup(image)},"停止自动检查") :
    desktop && typeof bridge.openDockerDesktop==="function" && h(Button,{
      type:"button",size:"sm",disabled,"data-open-docker-desktop":true,
      onClick:()=>view.openDocker(bridge,image)},"打开 Docker Desktop"),
    h("p",{"data-docker-first-run":true,role:"status"},image.startup
      ? "请在 Docker Desktop 中确认许可。返回工作台后自动检查引擎，已检查 "+image.startup.attempt+" / "+startupDelays.length+" 次。"
      : dockerLaunch[image.launch] || hint),
    h(WslAdvice,{key:image.sequence,image,environment,bridge,disabled,check}));
}

function imageCheckDisabled(image,action,pending,problem) {
  return pending || !!problem || !!image?.pending || image?.launch==="pending" || actionBusy(action);
}

function imageFeedback(image,installed,showGuide,bridge) {
  if (image?.state==="missing" && globalThis.sciautoDesktop?.platform==="darwin") {
    return inspectionFeedback({...image,hint:"请在「Docker 容器」中勾选「科学计算」。首次构建需要联网。"},installed);
  }
  if (bridge && image?.state==="missing") {
    const hint="请先在「配置 Docker」中核对镜像。切换到容器模式前，等任务结束，从托盘选择「停止服务并退出」。在开始菜单打开「配置 SCIAuto 环境」，选择「Docker 容器」，勾选「离线计算沙箱」并点击「保存并配置」。首次构建需要联网。";
    return inspectionFeedback({...image,hint},installed);
  }
  if (!showGuide) return inspectionFeedback(image,installed);
  if (image.startup) return null;
  if (image.launch==="expired") return image.detail;
  return installed ? "Docker 客户端已安装。引擎未连接。" : image.detail;
}

function ScienceImageAction({check,environment,writable}) {
  const {request,project,view,pending,problem}=environment;
  const {action,image}=view.snapshot();
  const installed=installedDocker(action,project);
  const bridge=canManageDesktopTools(environment.doctor,writable) ? globalThis.sciautoDesktop : null;
  const showGuide=bridge && image?.setup;
  const feedback=imageFeedback(image,installed,showGuide,bridge);
  const disabled=imageCheckDisabled(image,action,pending,problem);
  return h(React.Fragment,null,
    h(Button,{type:"button",size:"sm",variant:"outline",disabled,
      onClick:()=>view.inspect(request,project,check,bridge)},image?.pending ? "检查中…" : "检查科学镜像"),
    feedback && h("p",{role:"status"},feedback),
    showGuide && h(DockerFirstRun,{image,environment,bridge,disabled,check}));
}

const pythonSetup = "在「本机 Python」中可选择已有解释器。未选择时，离线包点「一键配置」，轻量包点「下载并配置」。仅安装 SCIAuto 专用 Python，不修改 PATH。更换环境前，请等任务完成，从托盘选择「停止服务并退出」，再从开始菜单打开「配置 SCIAuto 环境」。";

function offersPythonSetup(check,container,writable) {
  const bridge = globalThis.sciautoDesktop;
  return check.id==="python" && !container && writable &&
    bridge?.platform==="win32" && typeof bridge.configureEnvironment==="function";
}

function DependencyActions({check,environment,tools,missing}) {
  const {action,recheck,image}=environment.view.snapshot();
  if (image && check.id==="docker") return null;
  return h(React.Fragment,null,
    missing.map(id => tools.includes(id)
      ? h(InstallAction,{key:id,tool:id,check,environment})
      : h(DownloadLink, {key:id, id, platform:environment.doctor.platform, onClick:()=>environment.view.checkOnReturn(check.id)})),
    action.tool && action.id===check.id && h("p",{role:"status"},installMessage(action,check,environment)),
    recheck === check.id &&
      h("p",{role:"status"},"返回工作台时会自动检测一次。若更新了 PATH，请在任务结束后重启工作台服务。"));
}

function EnvironmentActions({check,environment,container,onManageModels,writable,nativePython,tools,missing}) {
  const id=check.service?.id==="science-runner" && !container ? "r" :
    globalThis.sciautoDesktop?.platform==="darwin" ? check.id : configureTarget(check);
  return h("div", {className:"sciauto-env-actions"},
    check.id === "gateway" && onManageModels &&
      h(Button, {type:"button", size:"sm", onClick:onManageModels}, "管理模型连接"),
    h(DependencyActions,{check,environment,tools,missing}),
    !container && check.id === "docker" && check.status==="ok" && h(ScienceImageAction,{check,environment,writable}),
    h(ConfigureAction, {id, writable, doctor:environment.doctor, view:environment.view, secondary:!!tools.length, label:nativePython ? "配置本机 Python" : controls[id]}));
}

function toolHint(check,tools,platform) {
  if (check.id==="r") return "安装 R 后自动检测 Rscript。也可以切换到 Docker 计算沙箱。";
  if (check.id==="docker") return "安装后自动检查本机 Docker 命令、引擎和科学镜像，不启动引擎或下载镜像。";
  const tex=platform==="darwin" ? "BasicTeX" : "TinyTeX";
  return (tools.includes("xelatex") ? "XeLaTeX 使用 "+tex+"。" : "") +
    (tools.includes("typst") ? "Typst 安装到工作台专用 Python 环境。" : "") + "安装后自动检测。";
}

function guidance(check,doctor,view,nativePython,tools) {
  if (check.id==="docker" && view.snapshot().image) return null;
  return h("p", null, nativePython ? pythonSetup : tools.length ? toolHint(check,tools,doctor.platform) : describe(check,doctor));
}

function DockerSteps({check,image}) {
  const [engine,science]=image?.steps || ["待检查","待检查"];
  const progress=image?.startup ? "正在连接…" : image?.pending ? "检查中…" : engine;
  return h("ul",{"data-docker-steps":"true","aria-label":"Docker 配置进度"},
    h("li",null,h("strong",null,"客户端"),summary(check,false)),
    h("li",null,h("strong",null,"引擎"),progress),
    h("li",null,h("strong",null,"科学镜像"),science));
}

function TypstFallback({name,platform,view,tools}) {
  const mac=platform==="darwin";
  if (tools.includes("typst") && !(mac && needsManualInstall(view.snapshot().action,"typst"))) return null;
  return h(TypstSetup,{key:platform+name,name,view,mac});
}

function supportsProjectPackages(doctor,check) {
  if (check.id!=="python" && check.id!=="r") return false;
  if (doctor.scienceScope!=null) return doctor.scienceScope==="project";
  return doctor.containerMode===true;
}

function verifiedSample(check) {
  return check.id==="python" && check.status==="ok" && check.sample?.mean===4 && check.sample?.stdev===2;
}

function VerifiedSample({check}) {
  if (!verifiedSample(check)) return null;
  return h("p",null,"示例数据 2、4、6 计算通过，均值 4，样本标准差 2。仅检查基础解释器，不读取项目数据。");
}

function WorkbenchGuidance({doctor,check}) {
  if (check.id==="container_sidecars") return h("p",null,
    "服务检测只核对计算、排版和文献工具。Notebook 镜像、模型账户和外网站点需单独验证。");
  if (check.id!=="python" || !doctor.workbenchTools) return null;
  const {pdfText,timeZones}=doctor.workbenchTools;
  const repair=doctor.containerMode ? "请更新工作台镜像并重新检测。" : "请用包含所需组件的安装包修复工作台后重新检测。";
  return h(React.Fragment,null,
    h("p",null,"PDF 正文与时区在工作台中检测。更改项目包不会修改工作台的 pypdf 和时区数据。"),
    (pdfText!=="verified" || timeZones!=="verified") && h("p",null,repair),
    scienceSelection(check).external && h("p",null,"当前科研任务使用上方的外部解释器。请在该环境中核对科研包。"));
}

function EnvironmentDetails({check, environment, onManageModels, writable}) {
  const {doctor} = environment;
  const container = doctor.containerMode === true;
  const managed = container || !!check.service;
  const nativePython = offersPythonSetup(check,managed,writable);
  const typstTarget = desktopTypstTarget(doctor,check,writable);
  const missing=nativePython ? [] : missingDownloads(check,managed);
  const tools=nativeTools(doctor,check,writable,typstTarget,missing);
  const panel = React.useRef(null);
  React.useEffect(() => { panel.current?.scrollIntoView?.({block:"nearest"}); }, [check.id]);
  return h("section", {className:"sciauto-env-detail", ref:panel, "data-environment-detail":"true",
    "aria-label":check.label + "管理"},
    h("strong", null, check.label),
    check.id==="docker" && !container ? h(DockerSteps,{check,image:environment.view.snapshot().image}) : h(Measurements,{check,container}),
    h(VerifiedSample,{check}),
    h(WorkbenchGuidance,{doctor,check}),
    h(SandboxStatus, {check,managed}),
    guidance(check,doctor,environment.view,nativePython,tools),
    supportsProjectPackages(doctor,check) && h(SciencePackages,{language:check.id,environment,writable}),
    typstTarget && h(TypstFallback,{name:typstTarget,platform:doctor.platform,view:environment.view,tools}),
    h(EnvironmentActions,{check,environment,container,onManageModels,writable,nativePython,tools,missing}),
    check.id==="docker" && h(DockerBuild,{environment,writable}));
}

function DockerBuild({environment,writable}) {
  const {action,image}=environment.view.snapshot();
  return h(LocalImageBuild,{environment,writable,
    disabled:!!image?.startup || imageCheckDisabled(image,action,environment.pending,environment.problem),
    receipt:action.id===imageBuildTarget ? configurationFeedback(action,imageBuildTarget) : {}});
}

function EnvironmentHeader({doctor, pending, refresh, taskReturn}) {
  const scope = doctor?.containerMode ? "工作台容器与配套服务" : "工作台运行环境";
  return h("header",{className:"flex flex-wrap items-center justify-between gap-2"},
    h("strong",{className:"font-medium text-foreground"}, doctor ? scope : "运行环境"),
    h("div",{className:"flex flex-wrap items-center gap-2"},
      taskReturn && h(Button,{type:"button",size:"sm",variant:"outline",
        "data-return-environment-task":"true",onClick:taskReturn.onClick},taskReturn.label),
      h(Button, {type:"button", size:"sm", variant:"outline", disabled:pending,
        className:"gap-1",onClick:()=>refresh()},
        pending ? h(EnvironmentActivity) : icons.RefreshSvg && h(icons.RefreshSvg,{className:"size-3.5","aria-hidden":true}),
        pending ? "检测中…" : "重新检测")));
}

const moduleNames={numpy:"NumPy",scipy:"SciPy",pandas:"pandas",matplotlib:"Matplotlib",pyreadstat:"pyreadstat"};
const scopeNames={project:"项目计算沙箱",service:"仅服务检测",unmapped:"仅工作台环境"};

function ModuleChecks({modules}) {
  const found=[],missing=[],unknown=[];
  for(const [id,name] of Object.entries(moduleNames)) {
    const value=modules?.[id];
    (value===true?found:value===false?missing:unknown).push(name);
  }
  return h("div",{className:"flex flex-wrap gap-x-4 gap-y-1 text-muted-foreground"},
    h("span",null,"常用科研包"),
    found.length>0 && h("span",null,"已检测到 "+found.join("、")),
    missing.length>0 && h("span",null,"未安装 "+missing.join("、")),
    unknown.length>0 && h("span",null,"未核验 "+unknown.join("、")));
}

function samplePassed(python,sample,scope) {
  return sample==="verified" && verifiedSample(python) &&
    (!["project","service"].includes(scope) || runnerConfirms(python.service || {},"python",false));
}

function sampleStatus(python,sample,scope) {
  if (python?.status!=="ok" || sample==="failed") return "Python 未通过检测";
  return samplePassed(python,sample,scope) ? "基础样例通过" : "基础样例未核验";
}

function projectRDetected(doctor) {
  const r=doctor.checks.find(c=>c.id==="r");
  return doctor.scienceCapabilities.projectR===true && r?.status==="ok" &&
    runnerConfirms(r.service || {},"Rscript",false);
}

function ProjectR({doctor}) {
  if (doctor.scienceScope!=="project") return null;
  return h("span",null,projectRDetected(doctor)?"项目 Rscript 已检测到":"项目 Rscript 待核验");
}

function desktopProbe(value) {
  if (value==="verified") return "通过";
  if (value==="missing") return "缺失";
  return value==="failed" ? "失败" : "未核验";
}

function checkedService(parts,id) {
  return parts.find(s=>s.id===id && s.ok===true && s.state==="ready");
}

function projectScience(doctor,python) {
  const runner=python?.service;
  const data=doctor.scienceCapabilities;
  return runner?.state==="ready" && runner.ok===true && projectRDetected(doctor) &&
    samplePassed(python,data.sample,doctor.scienceScope) &&
    ["numpy","scipy","pandas","matplotlib"].every(name=>data.modules?.[name]===true);
}

function typesetterDetected(parts) {
  const typeset=checkedService(parts,"typesetter")?.capabilities;
  return typeset?.xelatex===true && typeset?.typst===true;
}

function paperToolsDetected(parts) {
  const count=checkedService(parts,"paper-mcp")?.toolCount;
  return Number.isInteger(count) && count>0;
}

function dockerSummary(doctor,python,services) {
  if (!doctor.containerMode) return "未启用";
  if (doctor.scienceScope!=="project") return "未核对项目";
  const parts=partsOf(services), pending=[];
  if (!projectScience(doctor,python)) pending.push("计算");
  if (!typesetterDetected(parts)) pending.push("排版");
  if (!paperToolsDetected(parts)) pending.push("文献");
  return pending.length ? "待核验 · "+pending.join("、") : "服务检测通过";
}

function WorkbenchSummary({doctor,python,select}) {
  const tools=doctor.workbenchTools;
  if (!tools) return null;
  const services=doctor.checks.find(c=>c.id==="container_sidecars");
  const target=doctor.containerMode && services ? services : doctor.checks.find(c=>c.id==="docker");
  const jump=(row,label)=>row && h(Button,{type:"button",variant:"outline",size:"sm",
    onClick:()=>select(row.id)},label);
  return h("div",{className:"flex flex-wrap items-center gap-x-3 gap-y-1"},
    h("strong",null,"工作台"),
    h("span",null,"PDF 正文"+desktopProbe(tools.pdfText)),
    h("span",null,"时区"+desktopProbe(tools.timeZones)),
    h("span",null,"完整 Docker · "+dockerSummary(doctor,python,services)),
    h("div",{className:"ml-auto flex flex-wrap gap-1"},jump(python,"核对 Python"),jump(target,"核对 Docker")));
}

function ScienceCapabilities({doctor,select}) {
  const data=doctor?.scienceCapabilities;
  if (!data) return null;
  const scope=doctor.scienceScope;
  const python=doctor.checks.find(c=>c.id==="python");
  const status=sampleStatus(python,data.sample,scope);
  const source=scienceSelection(python).source || "Python 来源未核验";
  return h("section",{"aria-label":"科研能力",className:"space-y-1 rounded-lg border p-2 break-words"},
    h(WorkbenchSummary,{doctor,python,select}),
    h("div",{className:"flex flex-wrap items-center gap-x-3 gap-y-1"},
      h("strong",null,scopeNames[scope] || source),
      h("span",null,status), h(ProjectR,{doctor})),
    python?.status==="ok" && data.sample!=="failed" && h(ModuleChecks,{modules:data.modules}),
    doctor.safeMode===true && h("p",{role:"status"},"安全模式下部分任务受限。"));
}

function ScienceScopeNotice({doctor}) {
  if (doctor?.scienceScope==="unmapped") return h("p",{role:"status"},
    "当前项目未接入计算沙箱。请核对项目目录映射和服务授权后重新检测。下方显示工作台所在环境的工具。");
  if (doctor?.scienceScope==="service") return h("p",{role:"status"},
    "当前仅检查沙箱服务。选择项目后再核对执行环境和项目包。");
  return null;
}

export function EnvironmentChecks({environment, writable, onManageModels, taskReturn}) {
  const {doctor, pending, problem, view} = environment;
  const {selected,image,action} = React.useSyncExternalStore(view.subscribe,view.snapshot);
  useDockerStartup(environment,image,writable);
  const checks = doctor ? doctor.checks : [];
  const current = checks.find(check=>check.id === selected);
  return h("section", {"aria-label":"环境管理",className:"sciauto-environment space-y-3 text-xs"},
    h(EnvironmentHeader,{...environment,taskReturn}),
    h(ScienceScopeNotice,{doctor}),
    !problem && !pending && h(ScienceCapabilities,{doctor,select:view.select}),
    doctor && windowsHost(doctor) && h(ScienceComponentCenter,{environment,writable,action,
      disabled:pending || !!problem || actionBusy(action)}),
    problem && h("div", {role:"alert", className:"sciauto-env-alert"},
      doctor && "保留上次检测结果。", problem),
    !doctor && pending && h("span", {role:"status"}, "正在检测运行环境…"),
    checks.length > 0 && h("div", {"data-doctor-matrix":"true", className:"sciauto-env-matrix"},
      checks.map(check=>h(EnvironmentCard, {key:check.id, check, action, select:view.select,image:check.id==="docker" && image,
        selected:current === check, container:doctor.containerMode === true}))),
    current && h(EnvironmentDetails, {key:current.id, check:current, environment, writable, onManageModels}),
    writable && doctor?.safeMode===false && (doctor.containerMode===true || windowsHost(doctor)) &&
      h(LoopbackDiagnostics,{proxyName:PROXY_NAME,disabled:pending || !!problem || actionBusy(action)}));
}
