import * as jsxRt from "./sciauto-jsx-runtime.js";
import { StudioSelect } from "./studio-primitives.js";

const React = jsxRt.n(), h = React.createElement;
export const PROXY_NAME = "CC Switch";
export const HOST_CATALOG_NAME = "宿主机授权模型";
export const PROXY_KEYWORDS = [PROXY_NAME, "CCSwitch", "CC-Switch", "本机代理"];

const messages = {
  disabled: ["已停用", "确认代理地址后保存，即可重新启用本机代理。"],
  not_found: ["未检测到", "请先开启本地代理，再检测。使用其他端口时可在连接设置中填写。"],
  unreachable: ["无法连接", "请检查本地代理是否已启动，端口是否一致。"],
  auth_required: ["需要密钥", "请填写本地代理的访问密钥，然后保存并检测。"],
  empty: ["目录为空", "代理已响应，请检查渠道和模型配置。"],
  invalid_catalog: ["目录格式异常", "请确认端口指向本地代理，且支持 /v1/models。"],
  invalid_url: ["地址无效", "请在连接设置中填写本机 HTTP 地址或端口。"],
  not_checked: ["尚未检测", "检测后可查看本地代理提供的模型。"],
  host_error: ["宿主机连接中断", "请检查宿主机配对连接后重新检测。"],
  ready: ["已读取目录", ""],
};

// Older snapshots only distinguished a running local listener by its port.
export function proxyReady(snap) {
  if (snap?.localProxyStatus) return snap.localProxyStatus === "ready";
  return Boolean(snap?.localProxyRunning ?? (snap?.running && snap.listenPort && snap.mode !== "standalone"));
}
export function proxyView(data) {
  if (!data) return null;
  if (data.hostPairNotice && !data.hostPairActive) return {localProxyStatus:"host_error"};
  if (data.hostGateway) return data.hostGateway;
  if (data.hostPairActive && data.ccSwitch) return data.ccSwitch;
  return data.gateway || data.ccSwitch || null;
}

export function proxyProblem(snap) {
  const status=snap.localProxyStatus;
  if (!status || status==="ready") return "";
  return PROXY_NAME+" · "+(messages[status]?.[0] || "状态未知");
}

async function readGateway(request,project,live) {
  if (!request) return null;
  const data=await request("model-providers",{project,op:live?"status_live":"status",args:{}});
  if (data?.ok===false || !proxyView(data)) throw Error();
  return data;
}

async function inspectPicker({request,projectId,onReloadModels},live,current) {
  let data;
  try {
    data=await readGateway(request,projectId,live);
  } catch {
    return {problem:"无法读取连接状态，请重新检测。"};
  }
  if (!live || data?.hostPairNotice || !current()) return {data};
  try {
    if (await onReloadModels?.()===false) throw Error();
    return {data};
  } catch {
    return {problem:"模型列表未同步，请重新检测。",syncFailed:true};
  }
}

// A manual refresh supersedes the initial read. Only its current picker may reload the catalog.
export function usePickerGateway(props) {
  const {request,projectId,open,suppliedGateway}=props;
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
    if (open && !suppliedGateway) read(false);
    else set({});
    return ()=>{current.current=null;};
  },[open,request,projectId,!!suppliedGateway]);
  return {...state,refresh:()=>read(true)};
}

function ProxyEditor({snap, busy, save}) {
  const [address,setAddress] = React.useState(snap.customBaseUrl || "");
  const [key,setKey] = React.useState("");
  const changed = address.trim() !== (snap.customBaseUrl || "");
  function changeAddress(e) {
    if (address !== e.target.value) setKey("");
    setAddress(e.target.value);
  }
  return h("div",{"data-ccswitch-override-drawer":"true",className:"sciauto-ccs-override-box"},
    h("div",{className:"sciauto-provider-form-grid"},
      h("label",{className:"sciauto-provider-field"},
        h("span",null,"代理端口或地址（留空自动检测）"),
        h("input",{type:"text",autoComplete:"off","data-ccswitch-input":"baseUrl",disabled:busy,
          value:address,placeholder:"15721 或 http://127.0.0.1:15721",onInput:changeAddress,onChange:changeAddress})),
      h("label",{className:"sciauto-provider-field"},
        h("span",null,"访问密钥",snap.customKeyMasked && !changed ? "（留空沿用）" : "（可选）"),
        h("input",{type:"password",autoComplete:"off","data-ccswitch-input":"apiKey",disabled:busy,
          value:key,placeholder:"仅在本地代理要求验证时填写",onInput:e=>setKey(e.target.value),onChange:e=>setKey(e.target.value)}))),
    changed && snap.customKeyMasked && h("div",{className:"sciauto-provider-subline"},"切换端口后需重新填写密钥。"),
    h(EditorActions,{snap,busy,save,address,keyValue:key,setKey,setAddress}));
}

function EditorActions({snap,busy,save,address,keyValue,setKey,setAddress}) {
  return h("div",{className:"sciauto-provider-actions"},
      (snap.customBaseUrl || snap.customKeyMasked || snap.localProxyEnabled===false) &&
        h("button",{type:"button","data-ccswitch-action":"reset",className:"sciauto-provider-ghost-btn",
          disabled:busy,onClick:async()=>{
            if (await save({reset:true})) {setKey("");setAddress("");}
          }},snap.customKeyMasked?"清除密钥并恢复自动检测":"恢复自动检测"),
      h("button",{type:"button","data-ccswitch-action":"save",className:"sciauto-provider-primary-btn",disabled:busy,
        onClick:async()=>{if (await save({enabled:true,baseUrl:address.trim(),apiKey:keyValue.trim()})) setKey("");}},
        "保存并检测"));
}

export function compactModelId(id) {
  return id.length>44 ? id.slice(0,14)+"…"+id.slice(-20) : id;
}

function proxyOption(model) {
  const id=compactModelId(model.id);
  const label=model.label && model.label!==model.id ? model.label+" · "+id : id;
  return h("option",{key:model.id,value:model.id},label);
}

function ProxyChoice({models,busy,choose,catalogOnly}) {
  const [id,setId] = React.useState("");
  const [query,setQuery] = React.useState("");
  if (!models.length) return h("div",{className:"sciauto-provider-subline"},
    "当前会话没有匹配的模型，请同步目录或检查模型授权。");
  const q=models.length>1 && query.trim().toLowerCase();
  const matches=q ? models.filter(m=>[m.id,m.label].some(v=>String(v||"").toLowerCase().includes(q))) : models;
  const selected=matches.find(m=>m.id===id) || matches[0];
  return h(React.Fragment,null,
    models.length>1 && h("label",{className:"sciauto-provider-field"},
      h("input",{type:"search","aria-label":catalogOnly?"搜索宿主机授权模型":"搜索代理模型",
        placeholder:"搜索模型名称或 ID",value:query,disabled:busy,onInput:e=>setQuery(e.target.value)})),
    selected ? h("div",{className:"sciauto-proxy-choice"},
      h(StudioSelect,{"aria-label":catalogOnly?"选择宿主机授权模型":"选择代理模型",
        "data-sciauto-tip":selected.id,value:selected.id,disabled:busy,onChange:e=>setId(e.target.value)},
        matches.map(proxyOption)),
      h("button",{type:"button","data-ccswitch-use":"true",disabled:busy,
        className:"sciauto-provider-primary-btn",onClick:()=>choose(selected.id)},"在对话中使用"))
      : h("div",{role:"status",className:"sciauto-provider-subline"},"没有匹配的模型，请修改搜索词。"));
}

function statusOf(data, snap, failed) {
  if (failed) return ["unknown","状态未知",""];
  if (!data) return ["loading","正在读取…",""];
  if (snap.catalogOnly) return snap.models?.length ? ["ready","已读取目录",""] :
    ["empty","暂无授权模型","请在宿主机检查模型授权，然后重新检测。"];
  const status = snap.localProxyStatus || (proxyReady(snap)?"ready":"not_checked");
  const [label,hint] = messages[status] || messages.not_checked;
  return [status,label,hint];
}

function ProxyHeader({live,label,count,canEdit,editing,toggle,busy,refresh,loading,writable,catalogOnly,retry}) {
  const status = retry ? "待同步" : live && count ? "已读取 "+count+" 个模型" : label;
  return h("div",{className:"sciauto-provider-section-head"},
    h("div",{className:"flex flex-wrap items-center gap-2"},
      h("strong",null,catalogOnly?HOST_CATALOG_NAME:PROXY_NAME),
      h("span",{role:"status",className:"sciauto-provider-chip"+(live && !retry?" is-ok":"")},status)),
    h("div",{className:"sciauto-provider-actions"},
      canEdit && h("button",{type:"button","data-toggle-ccswitch-override":"true","aria-expanded":editing,
        disabled:busy,onClick:toggle,className:"sciauto-provider-ghost-btn"},editing?"收起设置":"连接设置"),
      retry ? h("button",{type:"button","data-provider-retry-catalog":"true",disabled:busy,
        className:"sciauto-provider-primary-btn",onClick:retry},busy?"同步中…":"重试同步模型列表")
        : h("button",{type:"button","data-provider-refresh-live":"true",disabled:busy,onClick:refresh,
        className:live?"sciauto-provider-outline-btn":"sciauto-provider-primary-btn"},
        loading?"检测中…":writable?"检测并同步":"重新检测")));
}

function ProxyAddress({snap,host}) {
  const endpoint = snap.localProxyUrl || snap.customBaseUrl || (snap.listenPort ? "127.0.0.1:"+snap.listenPort : "");
  if (!endpoint) return null;
  return h("div",{className:"sciauto-provider-subline"},
    host?"宿主机":"本机",isManual(snap)?" · 自定义连接 ":" · 自动检测 ",endpoint,
    snap.customKeyMasked && h("code",{"data-ccswitch-masked-key":"true",className:"sciauto-provider-mono-tag"},snap.customKeyMasked));
}

function ProxySetup({snap,status,busy,refresh}) {
  React.useLayoutEffect(()=>{
    const target=globalThis.window;
    if (busy || !target?.addEventListener) return;
    const onReturn=()=>refresh({onReturn:true});
    target.addEventListener("focus",onReturn);
    return ()=>target.removeEventListener("focus",onReturn);
  },[busy,refresh]);
  const getApp=!snap.localProxyDetected && !snap.customBaseUrl && status!=="empty";
  return h("div",{className:"flex flex-wrap items-center gap-2"},
    getApp && h("a",{"data-ccswitch-download":"true",className:"sciauto-provider-outline-btn",
      href:"https://github.com/farion1231/cc-switch/releases/latest",target:"_blank",rel:"noopener noreferrer"},
      "官方下载 CC Switch ↗"),
    h("span",{className:"sciauto-provider-subline"},
      status==="empty"?"代理已响应。请在 CC Switch 中配置渠道和模型，返回后自动检测。":
        "在 CC Switch 中选好渠道并开启本地代理，回到此页会自动检测。"));
}

function isManual(snap) {
  return snap.localProxySource==="custom" || snap.customBaseUrl || snap.customKeyMasked;
}

function catalogHint(snap) {
  if (snap.customBaseUrl || snap.customKeyMasked)
    return "仅同步手动指定的代理入口。要使用其他入口，请在「连接设置」中恢复自动检测。";
  if (isManual(snap)) return "仅同步环境变量指定的代理入口。请检查代理地址和密钥的环境变量设置。";
  if (Array.isArray(snap.localProxyIssues) && snap.localProxyIssues.length)
    return snap.localProxyIssues.join("，")+"。修复后点「检测并同步」。";
  return "模型来自 CC Switch 当前发布的目录。缺少模型时，请在 CC Switch 中启用对应渠道，再点「检测并同步」。";
}

function ProxyHint({data,canEdit,editing,hint,...setup}) {
  if (canEdit && setup.status==="ready")
    return h("div",{className:"sciauto-provider-subline"},catalogHint(setup.snap));
  if (canEdit && !data.hostPairActive && !data.hostGateway && !editing &&
      ["not_found","unreachable","not_checked","empty"].includes(setup.status))
    return h(ProxySetup,setup);
  return hint && h("div",{className:"sciauto-provider-subline"},hint);
}

function ProxyConnection({data,canEdit,editing,hint,status,snap,busy,refresh,save,failed}) {
  return h(React.Fragment,null,
    h(ProxyAddress,{snap,host:data?.hostPairActive}),
    h(ProxyHint,{data,canEdit,editing,hint,snap,status,busy,refresh}),
    canEdit && editing && h(ProxyEditor,{key:snap.customBaseUrl || "auto",snap,busy:busy || !!failed,save}));
}

function proxyOptions(data,items,writable,failed,choose) {
  const snap = proxyView(data) || {};
  const [status,label,hint] = statusOf(data,snap,failed);
  const live = status==="ready";
  const canEdit = writable && data && !data.hostPairReadOnly && !snap.catalogOnly && status!=="host_error";
  const catalog = snap.catalogOnly ? snap.models : snap.localProxyModels;
  const ids = new Set((catalog || []).map(m=>m.id));
  const models = live && writable && choose && Array.isArray(catalog)
    ? items.filter(m=>ids.has(m.id)) : null;
  return {snap,status,live,label,hint,canEdit,models,count:ids.size};
}

export function LocalProxyCard({data,loading,failed,busy,writable,items,refresh,save,choose,retrySync}) {
  const [expanded,setExpanded] = React.useState(null);
  const {snap,status,live,label,hint,canEdit,models,count} = proxyOptions(data,items,writable,failed,choose);
  const editing = expanded ?? ["auth_required","invalid_url","disabled"].includes(status);
  const locked = busy || loading;
  return h("section",{"data-ccswitch-gateway-card":"true",className:"sciauto-provider-section"},
    h(ProxyHeader,{live,label,count,canEdit,editing,toggle:()=>setExpanded(!editing),busy:locked,refresh,loading,writable,catalogOnly:snap.catalogOnly,retry:live && writable && retrySync}),
    h(ProxyConnection,{data,canEdit,editing,hint,status,snap,busy:locked,refresh,save,failed}),
    models && !retrySync && h(ProxyChoice,{models,busy:locked,choose,catalogOnly:snap.catalogOnly}));
}
