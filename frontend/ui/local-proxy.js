import * as jsxRt from "./sciauto-jsx-runtime.js";
import { StudioSelect } from "./studio-primitives.js";
import { LoopbackDiagnostics, supportsLoopback } from "./environment-build.js";
import { NATIVE_PREFIX, isNativeModel } from "./chat-state.mjs";

const React = jsxRt.n(), h = React.createElement;
export const PROXY_NAME = "CC Switch";
export const HOST_CATALOG_NAME = "宿主机授权模型";
export const PROXY_KEYWORDS = [PROXY_NAME, "CCSwitch", "CC-Switch", "本机代理"];

const bridgeMessages = {
  host_error: ["宿主机连接中断", "请检查宿主机配对连接后重新检测。"],
  pair_pending: ["配对目录未就绪", "请等待宿主机工作台启动并完成配对，再重新检测。"],
  pair_permission: ["配对权限不足", "请用安装 SCIAuto 的账户重新配置 Docker 环境，再点「检测并同步」。无需开放文件访问权限。"],
  pair_invalid: ["配对文件无效", "请在宿主机重新启动工作台，等待配对信息更新后重新检测。"],
  pair_expired: ["配对已过期", "请在宿主机重新启动工作台，更新配对后再检测。"],
  pair_untrusted: ["配对身份验证失败", "请核对宿主机和配对授权，确认无误后重新配对。"],
  host_unreachable: ["无法连接宿主机", "请确认宿主机的 SCIAuto 工作台和桥接服务正在运行，再点「检测并同步」。"],
};

const messages = {
  ...bridgeMessages,
  aggregation_required: ["需开启聚合模式", "请在 CC Switch 开启聚合模式并启动本地代理，再点「检测并同步」。"],
  inactive: ["未找到代理端口", "已检测到聚合配置。请在 CC Switch 启动本地代理，核对监听端口，再点「检测并同步」。"],
  disabled: ["已停用", "确认代理地址后保存，即可重新启用本机代理。"],
  not_found: ["未检测到", "请在 CC Switch 开启聚合模式并启动本地代理。端口可在「连接设置」中填写。"],
  unreachable: ["无法连接", "请检查聚合模式的本地代理是否已启动，端口是否一致。"],
  auth_required: ["代理授权未通过", "请核对聚合模式的本地代理访问密钥，保存后重新检测。"],
  empty: ["目录为空", "未检测到已发布的模型。请在 CC Switch 的聚合模式下配置渠道和模型，再点「检测并同步」。"],
  unsupported: ["未提供模型目录", "请检查该聚合渠道是否支持模型目录接口。"],
  invalid_catalog: ["目录格式异常", "请核对聚合模式的端口及模型目录接口，再点「检测并同步」。"],
  invalid_url: ["地址无效", "请在连接设置中填写本机 HTTP 地址或端口。"],
  not_checked: ["尚未检测", "检测后可查看 CC Switch 聚合模式发布的模型。"],
  ready: ["已读取目录", ""],
};

export function proxySaveError(code) {
  if (Object.hasOwn(bridgeMessages,code)) return bridgeMessages[code].join("。");
  if (code==="invalid_cc_profile") return "请检查代理访问密钥所属渠道。";
  return "未能保存，请检查本机 HTTP 地址、端口和密钥。";
}

// A listener alone cannot substantiate a model catalogue, including on older hosts.
export function proxyReady(snap) {
  if (!snap) return false;
  const published=Array.isArray(snap.localProxyModels) ? snap.localProxyModels.some(row=>row?.id && !row.manual)
    : snap.localProxyModelCount==null ? null : snap.localProxyModelCount>0;
  if (snap.localProxyStatus) return snap.localProxyStatus==="ready" && published!==false;
  const running=snap.localProxyRunning ?? (snap.running && snap.listenPort && snap.mode!=="standalone");
  return Boolean(running && (published ?? (snap.stackEnabled===true && snap.modelCount>0)));
}
export function proxyView(data) {
  if (!data) return null;
  if (data.hostPairNotice && !data.hostPairActive) {
    const code=data.hostPairProblem;
    const localProxyStatus=Object.hasOwn(bridgeMessages,code) ? code : "host_error";
    const localModels=data.gateway?.localProxySource==="none" ? data.gateway.models : [];
    return {localProxyStatus,localProxyModels:[],localProxyModelCount:0,localModels};
  }
  if (data.hostGateway) return data.hostGateway;
  if (data.hostPairActive && data.ccSwitch) return data.ccSwitch;
  return data.gateway || data.ccSwitch || null;
}

// Older paired hosts supplied a per-app mode instead of a list of proxy capabilities.
function legacyModes(snap) {
  return Array.isArray(snap.localProxyProfiles) && snap.localProxyProfiles.some(row=>row?.mode && !row.id);
}

function proxyStatus(snap) {
  const status=snap?.localProxyStatus;
  if (status==="ready" && !proxyReady(snap)) return "empty";
  if (status==="inactive" && snap.localProxyDetected && !legacyModes(snap)) return "inactive";
  return ["direct","inactive","manual"].includes(status) ? "aggregation_required" : status;
}

export function aggregationRequired(snap) {
  return !snap?.catalogOnly && proxyStatus(snap)==="aggregation_required";
}

export const NATIVE_LABEL="Codex 官方 · ChatGPT";

export function nativeRows(snap) {
  const channel=snap?.nativeCodex;
  if (channel?.enabled!==true || channel.status!=="ready" || !Array.isArray(channel.models)) return [];
  const models=channel.models.filter(row=>isNativeModel(row) && !row.manual);
  return models.length===channel.count ? models : [];
}

function nativeMissing(snap,items) {
  const ids=new Set(items.map(m=>m.id));
  return nativeRows(snap).some(m=>!ids.has(m.id));
}

function visibleNative(items,snap) {
  // Restricted pairs may supply only an authorized catalog, never account details.
  const native=snap.catalogOnly && Array.isArray(snap.models) ? snap.models : nativeRows(snap);
  const allowed=new Set(native.map(row=>row.id));
  return items.filter(row=>!isNativeModel(row) || (!row.manual && allowed.has(row.id)));
}

export function sessionModels(items,snap,previous) {
  if (!Array.isArray(items)) return [];
  if (!snap) return items;
  if (Object.hasOwn(bridgeMessages,snap.localProxyStatus)) {
    const local=new Set((snap.localModels || []).map(row=>row.id));
    return items.filter(row=>!row.manual && local.has(row.id));
  }
  const visible=visibleNative(items,snap);
  if (!Array.isArray(snap.localProxyModels) || snap.catalogOnly) return visible;
  return visibleAggregate(visible,snap,previous);
}

function visibleAggregate(visible,snap,previous) {
  const published=new Set(snap.localProxyModels.filter(row=>!row.manual).map(row=>row.id));
  const prior=Array.isArray(previous?.localProxyModels) ? previous.localProxyModels : [];
  const known=new Set([...prior,...snap.localProxyModels].map(row=>row.id));
  const inactive=aggregationRequired(snap);
  return visible.filter(row=>{
    if (row.manual) return false;
    if (isNativeModel(row)) return true;
    if (!known.has(row.id) && !row.id?.startsWith("ccs-")) return true;
    return !inactive && published.has(row.id);
  });
}

export function proxyProblem(snap,modelCount=0) {
  const status=proxyStatus(snap);
  if (!status || status==="ready") return "";
  if (status==="aggregation_required" && (snap.modelCount>0 || modelCount>0)) return "";
  return PROXY_NAME+" · "+(messages[status]?.[0] || "状态未知");
}

async function readGateway(request,project,live) {
  if (!request) return null;
  const data=await request("model-providers",{project,op:live?"status_live":"status",args:{}});
  if (data?.ok===false || !proxyView(data)) throw Error();
  return data;
}

function displayText(value) {
  if (typeof value!=="string" || /[\r\n]|\bbearer\s|\bsk-[\w-]{10,}|(?:api[-_ ]?key|authorization|token|password)\s*[:=]/i.test(value)) return "";
  return value.trim();
}

function proxyIssues(snap) {
  return Array.isArray(snap.localProxyIssues) ? snap.localProxyIssues.map(displayText).filter(Boolean) : [];
}

export function emptyCatalogReason(snap) {
  if (snap?.catalogOnly || snap?.localProxyStatus!=="empty") return "";
  return proxyIssues(snap).join(" ");
}

export const OFFICIAL_LABEL="Codex 默认 · ChatGPT Official";
export const OFFICIAL_NOTE="沿用本机 Codex 的全局指令。图片需模型支持，论文附件按提取的正文发送。工具、Skills 和 MCP 遵循 SCIAuto 权限设置。";
const officialActions=new Map([
  ["cli_missing","未找到 Codex CLI。请在运行 CC Switch 的电脑上安装后重启 SCIAuto。"],
  ["cli_invalid","Codex CLI 可执行文件无效。请核对安装位置和版本。"],
  ["cli_denied","无法访问 Codex CLI。请检查当前用户的读取和执行权限。"],
  ["config_missing","未找到 Codex 的 config.toml。请初始化 Codex 并重新应用 CC Switch 的聚合设置。"],
  ["config_invalid","Codex 的 config.toml 格式或配置项异常。请检查最近的改动。"],
  ["config_denied","请检查当前用户对 Codex 的 config.toml 是否有读取权限。"],
  ["launch_failed","Codex CLI 启动失败。请在运行 CC Switch 的电脑上检查 codex --version。"],
  ["startup_timeout","Codex CLI 启动超时。请稍后重新检测，首次启动可能较慢。"],
  ["catalog_timeout","读取模型目录超时。请检查代理连接，稍后重新检测。"],
  ["cli_exited","Codex CLI 提前退出。请检查 Codex 版本和本机配置。"],
  ["protocol_error","Codex 协议响应异常。请检查 CLI 版本后重新检测。"],
  ["busy","正在检测 Codex，请稍后重试。"],
  ["proxy_unavailable","Codex 代理目录不可用。请先检查 CC Switch 的聚合渠道。"],
  ["login_required","请在运行 CC Switch 的电脑上执行 codex login，选择用 ChatGPT 登录。"],
  ["route_mismatch","请在 CC Switch 检查 Codex 聚合模式的默认路由和代理端口。"],
  ["unavailable","请检查运行 CC Switch 的电脑能否启动 Codex CLI。"],
  ["unsupported","请检查 Codex CLI 版本是否支持模型目录。"],
  ["no_models","当前账户没有返回可用模型，请检查模型权限。"],
]);

function hasOfficialResult(status,official) {
  if (["ready","empty"].includes(status)) return true;
  // Surface live proxy failures without reviving a disabled or stale official channel.
  return official?.status==="proxy_unavailable" && ["unreachable","auth_required","invalid_catalog","unsupported"].includes(status);
}

export function codexOfficial(snap) {
  if (snap?.catalogOnly || !Array.isArray(snap?.localProxyChannels)) return null;
  const official=snap.localProxyChannels.find(row=>row?.profile==="codex")?.official;
  return hasOfficialResult(snap.localProxyStatus,official) ? official : null;
}

export function isOfficialModel(row) {
  return row?.id?.startsWith("ccs-via-official--");
}

export function officialName(row) {
  const fallback=isNativeModel(row)?displayModelId(row.id):row.id.slice("ccs-via-official--".length);
  if (row.label===row.id) return fallback;
  return row.label?.replace(/ · 本机 Codex$/,"").replace(/ · ChatGPT Official(?: · Codex)?$/,"") || fallback;
}

export function officialOptionLabel(row) {
  if (isNativeModel(row)) return officialName(row)+" · "+NATIVE_LABEL;
  return isOfficialModel(row) ? officialName(row)+" · ChatGPT Official" : "";
}

const officialStages=new Map([
  ["proxy","代理目录"],["cli","查找 CLI"],["config","读取配置"],["launch","启动 CLI"],
  ["initialize","初始化"],["provider","校验路由"],["auth","校验登录"],["catalog","读取模型目录"],
]);
const officialSources=new Map([
  ["standalone","独立安装"],["desktop","桌面应用"],["npm","npm"],["path","PATH"],["custom","手动指定"],
]);

function officialMetadata({stage,source,version,elapsedMs}) {
  // Only render known labels and bounded measurements. Never echo a host path or stderr.
  const fields=[officialStages.get(stage),officialSources.get(source)];
  if (typeof version==="string" && /^\d{1,5}(?:\.\d{1,5}){2,3}$/.test(version)) fields.push("v"+version);
  if (Number.isSafeInteger(elapsedMs) && elapsedMs>=0 && elapsedMs<=3600000) fields.push(elapsedMs+" ms");
  return fields.filter(Boolean).join(" · ");
}

function OfficialHelp({login}) {
  const [feedback,setFeedback]=React.useState("");
  const doc=login?"auth":"cli";
  const href=login?"https://developers.openai.com/codex/auth/":"https://developers.openai.com/codex/cli/";
  async function copy() {
    try { await navigator.clipboard.writeText(href); setFeedback("已复制链接"); }
    catch { setFeedback("请手动复制 "+href); }
  }
  return h("div",{className:"flex flex-wrap items-center gap-2"},
    h("a",{"data-codex-help":doc,className:"underline",style:{color:"var(--foreground)"},target:"_blank",rel:"noopener noreferrer",href},
      login?"OpenAI 官方登录指南 ↗":"OpenAI 官方 CLI 安装指南 ↗"),
    h("button",{type:"button","data-copy-codex-help":doc,className:"sciauto-provider-ghost-btn",onClick:copy,
      "aria-label":login?"复制 Codex 登录指南链接":"复制 Codex 安装指南链接"},"复制链接"),
    feedback && h("span",{role:"status",className:"sciauto-provider-subline",style:{userSelect:"text"}},feedback));
}

function officialGuide(status) {
  if (["cli_missing","cli_invalid","cli_denied","launch_failed","cli_exited","unsupported","protocol_error","unavailable"].includes(status)) return "cli";
  if (status==="login_required") return "auth";
  if (["config_missing","config_invalid","config_denied"].includes(status)) return "config";
}

function OfficialDiagnostics({official}) {
  const meta=officialMetadata(official),guide=officialGuide(official.status);
  if (!meta && !guide) return null;
  return h("details",{className:"sciauto-provider-usage","data-codex-diagnostics":"true"},
    h("summary",null,guide==="cli"?"诊断与安装指引":guide==="auth"?"诊断与登录指引":"诊断详情"),
    meta && h("div",{className:"sciauto-provider-subline"},meta),
    guide==="cli" && h("div",null,"Windows 自定义安装时，将 SCIAUTO_CODEX_EXE 设为可信 codex.exe 的绝对路径，重启 SCIAuto。"),
    guide==="config" && h("div",null,"请用同一系统账户运行 Codex 和 CC Switch。若设置了 CODEX_HOME，请核对该目录中的配置。"),
    ["cli","auth"].includes(guide) && h(OfficialHelp,{key:guide,login:guide==="auth"}));
}

export function OfficialStatus({official,diagnostics=false}) {
  if (!official) return null;
  const ready=official.status==="ready" && Number.isSafeInteger(official.count) && official.count>0;
  const detail=ready ? official.count+" 个模型 · "+OFFICIAL_NOTE : officialActions.get(official.status) || "请重新检测模型目录。";
  return h("div",{className:"sciauto-provider-banner",style:{overflowWrap:"anywhere"}},
    h("span",{role:"status"},h("strong",null,OFFICIAL_LABEL)," · ",detail),
    diagnostics && h(OfficialDiagnostics,{official}));
}

export function missingAggregate(snap,items) {
  if (!proxyReady(snap) || !snap.localProxyModels?.length) return false;
  const ids=new Set(items.map(row=>row.id));
  return snap.localProxyModels.some(row=>!row.manual && !ids.has(row.id));
}

async function inspectPicker({request,projectId,onReloadModels,suppliedGateway,items,onManageModels},live,current) {
  let data;
  try {
    data=await readGateway(request,projectId,live);
  } catch {
    return {problem:"无法读取连接状态，请重新检测。"};
  }
  const snap=proxyView(data) || suppliedGateway;
  if (data?.hostPairNotice || !current() || (aggregationRequired(snap) && !snap.nativeCodex?.enabled)) return {data};
  if (!live && onManageModels && items.length && !missingAggregate(snap,items) && !nativeMissing(snap,items)) return {data};
  try {
    if (await onReloadModels?.()===false) throw Error();
    return {data};
  } catch {
    return {data,problem:"模型列表未同步，请重新检测。",syncFailed:true};
  }
}

// A manual refresh supersedes the initial read. Only its current picker may reload the catalog.
export function usePickerGateway(props) {
  const {request,projectId,open}=props;
  const [state,set]=React.useState({});
  const current=React.useRef(null);
  async function read(live) {
    if (current.current?.live) return;
    const ticket=current.current={live};
    set({refreshing:live});
    const result=await inspectPicker(props,live,()=>current.current===ticket);
    if (current.current!==ticket) return;
    current.current=null;
    set(result);
  }
  React.useLayoutEffect(()=>{
    if (open) read(false);
    else set({});
    return ()=>{current.current=null;};
  },[open,request,projectId]);
  return {...state,refresh:()=>read(true)};
}

const legacyProfiles = {
  claude:"Claude Code","claude-desktop":"Claude Desktop",codex:"Codex",agy:"Antigravity",
};

function keyProfiles(snap) {
  const declared=Array.isArray(snap.localProxyProfiles) && !legacyModes(snap);
  const rows=declared ? snap.localProxyProfiles : snap.localProxyChannels;
  const profiles=new Map();
  if (Array.isArray(rows)) for (const row of rows) {
    const id=declared ? row?.id : row?.profile;
    if (!displayText(id) || !/^[\w.-]{1,64}$/.test(id) || profiles.has(id)) continue;
    profiles.set(id,displayText(row.label) || id);
  }
  return declared || profiles.size ? profiles : new Map(Object.entries(legacyProfiles));
}

function portHint(port) {
  return Number.isInteger(port) && port>0 && port<=65535
    ? port+" 或 http://127.0.0.1:"+port : "请输入本机端口或 HTTP 地址";
}

function ProxyEditor({snap, profiles, busy, save}) {
  const [address,setAddress] = React.useState(snap.customBaseUrl || "");
  const [key,setKey] = React.useState("");
  const [profile,setProfile] = React.useState("");
  function changeKey(value) {
    setKey(value);
    if (!value.trim()) setProfile("");
  }
  const changed = address.trim() !== (snap.customBaseUrl || "");
  async function apply(reset=false) {
    const args={enabled:true,baseUrl:address.trim(),apiKey:key.trim()};
    if (args.apiKey && profiles.has(profile)) args.apiKeyProfile=profile;
    if (!await save(reset ? {reset:true} : args)) return;
    changeKey("");
    if (reset) setAddress("");
  }
  function changeAddress(e) {
    if (address !== e.target.value) changeKey("");
    setAddress(e.target.value);
  }
  return h("div",{"data-ccswitch-override-drawer":"true",className:"sciauto-ccs-override-box"},
    h("div",{className:"sciauto-provider-form-grid"},
      h("label",{className:"sciauto-provider-field"},
        h("span",null,"代理端口或地址（留空自动检测）"),
        h("input",{type:"text",autoComplete:"off","data-ccswitch-input":"baseUrl",disabled:busy,
          value:address,placeholder:portHint(snap.localProxyDefaultPort),onInput:changeAddress,onChange:changeAddress})),
      h("label",{className:"sciauto-provider-field"},
        h("span",null,"本地代理访问密钥",snap.customKeyMasked && !changed ? "（留空沿用）" : "（可选）"),
        h("input",{type:"password",autoComplete:"off","data-ccswitch-input":"apiKey",disabled:busy,
          value:key,placeholder:"仅在本地代理要求验证时填写",onInput:e=>changeKey(e.target.value),onChange:e=>changeKey(e.target.value)}))),
    key.trim() && profiles.size>0 && h("div",{className:"sciauto-provider-field"},
      h("span",null,"密钥所属渠道"),
      h(StudioSelect,{"aria-label":"密钥所属渠道",disabled:busy,value:profile,onChange:e=>setProfile(e.target.value)},
        h("option",{value:""},"自动 · 首个启用的渠道"),
        Array.from(profiles,([value,label])=>h("option",{key:value,value},label)))),
    changed && snap.customKeyMasked && h("div",{className:"sciauto-provider-subline"},"切换端口后需重新填写密钥。"),
    h("div",{className:"sciauto-provider-subline"},"手填地址时只检测该端口的渠道。不要填写上游服务商的 API 密钥。"),
    h(EditorActions,{snap,busy,apply}));
}

function EditorActions({snap,busy,apply}) {
  const resetLabel=snap.customKeyMasked?"清除密钥并恢复自动检测":"恢复自动检测";
  return h("div",{className:"sciauto-provider-actions"},
      (snap.customBaseUrl || snap.customKeyMasked || snap.localProxyEnabled===false) &&
        h("button",{type:"button","data-ccswitch-action":"reset",className:"sciauto-provider-ghost-btn",
          disabled:busy,onClick:()=>apply(true)},resetLabel),
      h("button",{type:"button","data-ccswitch-action":"save",className:"sciauto-provider-primary-btn",
        disabled:busy,onClick:()=>apply()},"保存并检测"));
}

export function compactModelId(id) {
  return id.length>44 ? id.slice(0,14)+"…"+id.slice(-20) : id;
}

function proxyOption(model) {
  const id=compactModelId(model.id);
  const label=officialOptionLabel(model) || (model.label && model.label!==model.id ? model.label+" · "+id : id);
  return h("option",{key:model.id,value:model.id},label);
}

function ProxyChoice({models,busy,choose,catalogOnly,count,native=false}) {
  const [id,setId] = React.useState("");
  const [query,setQuery] = React.useState("");
  if (!models.length) return h("div",{className:"sciauto-provider-subline"},
    "当前会话没有匹配的模型。请点「检测并同步」或检查模型授权。");
  const q=models.length>1 && query.trim().toLowerCase();
  const matches=q ? models.filter(m=>[m.id,m.label].some(v=>String(v||"").toLowerCase().includes(q))) : models;
  const selected=matches.find(m=>m.id===id) || matches[0];
  const label=native?"Codex 官方模型":catalogOnly?"宿主机授权模型":"代理模型";
  return h(React.Fragment,null,
    models.length<count && h("div",{role:"status",className:"sciauto-provider-subline"},
      "当前会话仅匹配 "+models.length+" 个模型。请点「检测并同步」或检查模型授权。"),
    models.length>1 && h("label",{className:"sciauto-provider-field"},
      h("input",{type:"search","aria-label":"搜索"+label,
        placeholder:"搜索模型名称或 ID",value:query,disabled:busy,onInput:e=>setQuery(e.target.value)})),
    selected ? h("div",{className:"sciauto-proxy-choice"},
      h(StudioSelect,{"aria-label":"选择"+label,
        "data-sciauto-tip":displayModelId(selected.id),value:selected.id,disabled:busy,onChange:e=>setId(e.target.value)},
        matches.map(proxyOption)),
      h("button",{type:"button",[native?"data-native-use":"data-ccswitch-use"]:"true",disabled:busy,
        className:"sciauto-provider-primary-btn",onClick:()=>choose(selected.id)},"在对话中使用"))
      : h("div",{role:"status",className:"sciauto-provider-subline"},"没有匹配的模型，请修改搜索词。"));
}

const nativeActions=new Map([
  ["cli_missing","未找到 Codex CLI。请安装后重启 SCIAuto，再重新检测。"],
  ["launch_failed","无法启动 Codex。请在同一系统账户下运行 codex --version 检查安装。"],
  ["login_required","请运行 codex login，选择用 ChatGPT 登录，再重新检测。"],
  ["config_missing","请检查 Codex 配置目录和 CODEX_HOME，完成登录后重新检测。"],
  ["catalog_timeout","读取目录超时。请检查网络和 Codex 登录状态后重新检测。"],
  ["route_mismatch","当前 Codex 路由不指向官方服务。请核对 Codex 设置，或改用 CC Switch 聚合。"],
  ["proxy_unavailable","无法确认 Codex 官方路由，请检查 Codex 配置后重新检测。"],
  ["unavailable","无法读取官方模型目录。请检查 Codex CLI 和网络后重新检测。"],
]);

export function nativeProblem(snap) {
  const channel=snap?.nativeCodex;
  if (channel?.enabled!==true || nativeRows(snap).length) return "";
  return nativeActions.get(channel.status) || officialActions.get(channel.status) || "请重新检测 Codex 登录和模型目录。";
}

export function displayModelId(id) {
  return isNativeModel({id}) ? id.slice(NATIVE_PREFIX.length).replace(/^[a-f0-9]{16}~/,"") : id;
}

function NativeGuide({channel}) {
  const meta=channel.enabled && officialMetadata(channel);
  return h("details",{className:"sciauto-provider-usage","data-native-guide":"true"},
    h("summary",null,"安装、登录与工具权限"),
    meta && h("div",{className:"sciauto-provider-subline"},meta),
    h("div",null,"使用运行 SCIAuto 的系统账户安装 Codex CLI，运行 codex login，选择用 ChatGPT 登录。完成后回到这里检测。"),
    h("div",null,"工具、Skills 和 MCP 遵循 SCIAuto 权限设置，不自动继承 Codex 的工具配置。"),
    h(OfficialHelp,{login:false}),h(OfficialHelp,{login:true}));
}

export function canManageNative(data,snap,writable) {
  return writable && !data?.hostPairNotice && !data?.hostPairReadOnly && !snap?.catalogOnly &&
    typeof snap?.nativeCodex?.enabled==="boolean";
}

function nativeLabel(enabled,failed,count) {
  if (failed) return "状态未知";
  if (!enabled) return "未启用";
  return count ? "已读取目录 · "+count+" 个模型" : "待检查";
}

function NativeHeader({enabled,locked,ready,label,save,refresh,retrySync}) {
  return h("div",{className:"sciauto-provider-section-head"},
      h("div",{className:"flex flex-wrap items-center gap-2"},
        h("strong",null,NATIVE_LABEL),
        h("span",{role:"status",className:"sciauto-provider-chip"+(ready?" is-ok":"")},label)),
      h("div",{className:"sciauto-provider-actions"},
        h("button",{type:"button","data-native-toggle":String(!enabled),disabled:locked,
          className:enabled?"sciauto-provider-ghost-btn":"sciauto-provider-outline-btn",
          onClick:()=>save({nativeCodex:!enabled})},enabled?"停用":"启用并检测"),
        enabled && h("button",{type:"button","data-native-refresh":"true",disabled:locked,
          className:"sciauto-provider-outline-btn",onClick:retrySync || refresh},
          retrySync?"重试同步模型列表":"检测并同步")));
}

function NativeAccess({snap,items,failed,locked,choose,retrySync}) {
  if (!snap.nativeCodex.enabled || failed) return null;
  const issue=nativeProblem(snap);
  const ids=new Set(nativeRows(snap).map(row=>row.id));
  const models=items.filter(row=>ids.has(row.id) && !row.manual);
  return h(React.Fragment,null,
    h("div",{role:"status",className:"sciauto-provider-subline"},
      issue || "尚未验证对话能力。选择模型后可手动发送简短消息验证，可能消耗额度。"),
    !issue && choose && !retrySync && h(ProxyChoice,{native:true,models,count:ids.size,busy:locked,choose}));
}

export function NativeCodexCard({data,loading,failed,busy,writable,items,refresh,save,choose,retrySync}) {
  const snap=proxyView(data);
  if (!canManageNative(data,snap,writable)) return null;
  const channel=snap.nativeCodex;
  const section={"data-native-codex":"true",className:"sciauto-provider-section"};
  if (channel.status==="host_required") return h("section",section,h("strong",null,NATIVE_LABEL),
    h("div",{className:"sciauto-provider-subline"},"请先配对宿主机，在宿主机使用 Codex 登录 ChatGPT。"));
  const locked=!!(busy || loading || failed);
  const count=nativeRows(snap).length;
  const label=nativeLabel(channel.enabled,failed,count);
  return h("section",section,
    h(NativeHeader,{enabled:channel.enabled,locked,ready:count>0 && !failed,label,save,refresh,retrySync}),
    h("div",{className:"sciauto-provider-subline"},
      "使用"+(data.hostPairActive?"宿主机":"本机")+"的 Codex 登录，无需 CC Switch。启用后检查账户和模型目录，不发送对话消息。"),
    h(NativeAccess,{snap,items,failed,locked,choose,retrySync}),
    h(NativeGuide,{channel}));
}

function statusOf(data, snap, failed) {
  if (failed) return ["unknown","状态未知",""];
  if (!data) return ["loading","正在读取…",""];
  if (snap.catalogOnly) return snap.models?.length ? ["ready","已读取目录",""] :
    ["empty","暂无授权模型","请在宿主机检查模型授权，然后重新检测。"];
  const status = proxyStatus(snap) || (proxyReady(snap)?"ready":"not_checked");
  const [label,hint] = messages[status] || messages.not_checked;
  return [status,label,hint];
}

function ProxyHeader({live,label,count,matched,canEdit,editing,toggle,busy,refresh,loading,writable,catalogOnly,retry}) {
  const partial = matched<count;
  const status = retry ? "待同步" : partial ? "目录 "+count+" 个 · 会话匹配 "+matched+" 个" :
    live && count ? "共 "+count+" 个模型" : label;
  return h("div",{className:"sciauto-provider-section-head"},
    h("div",{className:"flex flex-wrap items-center gap-2"},
      h("strong",null,catalogOnly?HOST_CATALOG_NAME:PROXY_NAME),
      h("span",{role:"status",className:"sciauto-provider-chip"+(live && !retry && !partial?" is-ok":"")},status)),
    h("div",{className:"sciauto-provider-actions"},
      canEdit && h("button",{type:"button","data-toggle-ccswitch-override":"true","aria-expanded":editing,
        disabled:busy,onClick:toggle,className:"sciauto-provider-ghost-btn"},editing?"收起设置":"连接设置"),
      retry ? h("button",{type:"button","data-provider-retry-catalog":"true",disabled:busy,
        className:"sciauto-provider-primary-btn",onClick:retry},busy?"同步中…":"重试同步模型列表")
        : h("button",{type:"button","data-provider-refresh-live":"true",disabled:busy,onClick:refresh,
        className:live?"sciauto-provider-outline-btn":"sciauto-provider-primary-btn"},
        loading?"检测中…":writable?"检测并同步":"重新检测")));
}

function ProxyAddress({snap,host,profiles,status}) {
  if (!isManual(snap) && ["aggregation_required","inactive","not_found","not_checked"].includes(status)) return null;
  const endpoint = snap.localProxyUrl || snap.customBaseUrl || (snap.listenPort ? "127.0.0.1:"+snap.listenPort : "");
  if (!endpoint) return null;
  const label=profiles.get(snap.apiKeyProfile);
  return h("div",{className:"sciauto-provider-subline"},
    host?"宿主机":"本机",isManual(snap)?" · 自定义连接 ":" · 自动检测 ",endpoint,
    snap.customKeyMasked && h("code",{"data-ccswitch-masked-key":"true",className:"sciauto-provider-mono-tag"},
      label ? label+" · " : "",/^.{0,3}•{3,8}.{0,4}$/.test(snap.customKeyMasked)?snap.customKeyMasked:"密钥已配置"));
}

function ProxySetup({snap,status,busy,refresh,hint}) {
  React.useLayoutEffect(()=>{
    const target=globalThis.window;
    if (busy || !target?.addEventListener) return;
    const onReturn=()=>refresh({onReturn:true});
    target.addEventListener("focus",onReturn);
    return ()=>target.removeEventListener("focus",onReturn);
  },[busy,refresh]);
  const getApp=!snap.localProxyDetected && !snap.customBaseUrl && !["empty","aggregation_required"].includes(status);
  return h("div",{className:"flex flex-wrap items-center gap-2"},
    getApp && h("a",{"data-ccswitch-download":"true",className:"sciauto-provider-outline-btn",
      href:"https://github.com/farion1231/cc-switch/releases/latest",target:"_blank",rel:"noopener noreferrer"},
      "官方下载 CC Switch ↗"),
    h("span",{className:"sciauto-provider-subline"},
      ["empty","inactive","unreachable"].includes(status) ? hint :
        "在 CC Switch 开启聚合模式并启动本地代理，返回此页会自动检测。也可点「检测并同步」。"));
}

function isManual(snap) {
  return snap.localProxySource==="custom" || snap.customBaseUrl || snap.customKeyMasked;
}

function channelReady({status,count}) {
  return status==="ready" && Number.isSafeInteger(count) && count>0;
}

function channelText(row) {
  const {label,status,count}=row;
  const text=channelReady(row) ? count+" 个模型" :
    status==="auth_required" ? "请检查代理授权" :
    status==="empty" || status==="ready" ? "目录为空，未发布可用模型" : messages[status]?.[0] || "状态未知";
  return label+" · "+text;
}

function channelLabel(row,profiles) {
  return profiles.get(row.profile) || displayText(row.label) || "聚合渠道";
}

function listedChannels(snap,profiles,official) {
  if (!Array.isArray(snap.localProxyChannels)) return [];
  const inactive=aggregationRequired(snap);
  return snap.localProxyChannels.filter(row=>{
    if (!row?.profile) return false;
    if (inactive) return row.status==="aggregation_required";
    // Deduplicate the official model count, never an independent proxy error.
    if (row.profile!=="codex" || !official) return true;
    return row.count!==official.count || !["ready","empty"].includes(row.status);
  }).map(row=>({...row,label:channelLabel(row,profiles)}));
}

function ChannelSummary({snap,profiles}) {
  const official=codexOfficial(snap);
  const channels=listedChannels(snap,profiles,official);
  const manual=snap.customBaseUrl || snap.customKeyMasked;
  const details=new Set(channels.map(channelText));
  const reason=emptyCatalogReason(snap);
  const issues=proxyIssues(snap).filter(issue=>!details.has(issue));
  return h(React.Fragment,null,
    channels.length>0 && h("div",{className:"flex flex-wrap items-center gap-2"},
      channels.map(row=>h("span",{key:row.profile,className:"sciauto-provider-chip"+(channelReady(row)?" is-ok":"")},
        channelText(row)))),
    h(OfficialStatus,{official,diagnostics:true}),
    reason ? h("div",{role:"alert",className:"sciauto-provider-banner is-error"},reason)
      : issues.length>0 && h("div",{className:"sciauto-provider-subline"},issues.join("，")),
    isManual(snap) && h("div",{className:"sciauto-provider-subline"},manual
      ? "已手动设置代理。如需恢复自动检测，请打开「连接设置」。"
      : "正在使用环境变量指定的代理，请核对地址和密钥。"));
}

function proxyHintText({status,snap},hint,official) {
  if (!official && status==="ready")
    return snap.localProxyIssues?.length
      ? "请检查聚合模式中提示异常的渠道，再点「检测并同步」。"
      : "只显示 CC Switch 聚合模式发布的模型。缺少模型时请启用对应渠道，再点「检测并同步」。";
  if (emptyCatalogReason(snap) || (official && official.status!=="ready" && ["empty","ready"].includes(status)))
    return "处理后点「检测并同步」重新读取目录。";
  return hint;
}

function ProxyHint({data,canEdit,editing,hint,...setup}) {
  const official=codexOfficial(setup.snap);
  if (canEdit) hint=proxyHintText(setup,hint,official);
  if (canEdit && !official && !data.hostPairActive && !data.hostGateway && !editing &&
      ["not_found","unreachable","not_checked","empty","aggregation_required","inactive"].includes(setup.status))
    return h(ProxySetup,{...setup,hint});
  return hint && h("div",{className:"sciauto-provider-subline"},hint);
}

function ProxyConnection({data,canEdit,editing,hint,status,snap,busy,refresh,save,failed}) {
  const profiles=keyProfiles(snap);
  // Focus can return before or after the host receipt. Wait for a deliberate recheck.
  const [manualCheck,setManualCheck]=React.useState(false);
  React.useEffect(()=>{if (busy) setManualCheck(false);},[busy]);
  const diagnostics=canEdit && (editing || ["not_found","unreachable","inactive","empty","not_checked"].includes(status));
  return h(React.Fragment,null,
    !snap.catalogOnly && !data?.hostPairReadOnly && h(ProxyAddress,{snap,host:data?.hostPairActive,profiles,status}),
    canEdit && h(ChannelSummary,{snap,profiles}),
    h(ProxyHint,{data,canEdit,editing:editing || manualCheck,hint,snap,status,busy,refresh}),
    diagnostics && h(LoopbackDiagnostics,{compact:true,disabled:busy || !!failed,onOpen:()=>setManualCheck(true)}),
    status==="host_unreachable" && supportsLoopback(globalThis.sciautoDesktop) &&
      h("p",{className:"sciauto-provider-subline"},"可在宿主机「环境管理」中打开「本机连接诊断」。"),
    canEdit && editing && h(ProxyEditor,{key:JSON.stringify([snap.customBaseUrl,...profiles.keys()]),profiles,snap,busy:busy || !!failed,save}));
}

function proxyOptions(data,items,writable,failed,choose) {
  const snap = proxyView(data) || {};
  const [status,label,hint] = statusOf(data,snap,failed);
  const live = status==="ready";
  const canEdit = writable && data && !data.hostPairReadOnly && !snap.catalogOnly && !Object.hasOwn(bridgeMessages,status);
  const catalog = snap.catalogOnly ? snap.models : snap.localProxyModels?.filter(row=>!row.manual);
  const ids = new Set((catalog || []).map(m=>m.id));
  const models = live && writable && choose && Array.isArray(catalog)
    ? items.filter(m=>ids.has(m.id)) : null;
  return {snap,status,live,label,hint,canEdit,models,count:ids.size};
}

export function LocalProxyCard({data,loading,failed,busy,writable,items,refresh,save,choose,retrySync,initialSync}) {
  const [expanded,setExpanded] = React.useState(null);
  const {snap,status,live,label,hint,canEdit,models,count} = proxyOptions(data,items,writable,failed,choose);
  const editing = expanded ?? ["auth_required","invalid_url","disabled"].includes(status);
  const locked = busy || loading;
  // Only the first editable local or paired snapshot can initiate a sync. A session may intentionally
  // authorize fewer models than the proxy, so never poll it until the sets match.
  const inspected=React.useRef(false);
  React.useEffect(()=>{
    if (!data || inspected.current || locked) return;
    inspected.current=true;
    const official=codexOfficial(snap);
    const missingDefault=official?.status==="ready" && official.count>models?.filter(isOfficialModel).length;
    if (canEdit && !data.hostPairNotice && (nativeMissing(snap,items) || (count && (models?.length===0 || missingDefault))))
      initialSync?.();
  },[data,locked,canEdit,count,models,snap,items,initialSync]);
  return h("section",{"data-ccswitch-gateway-card":"true",className:"sciauto-provider-section"},
    h(ProxyHeader,{live,label,count,matched:models?.length,canEdit,editing,toggle:()=>setExpanded(!editing),busy:locked,refresh,loading,writable,catalogOnly:snap.catalogOnly,retry:live && writable && retrySync}),
    h(ProxyConnection,{data,canEdit,editing,hint,status,snap,busy:locked,refresh,save,failed}),
    models && !retrySync && h(ProxyChoice,{models,count,busy:locked,choose,catalogOnly:snap.catalogOnly}));
}
