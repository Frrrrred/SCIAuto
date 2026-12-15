import * as jsxRt from "./sciauto-jsx-runtime.js";
import { StudioSelect } from "./studio-primitives.js";

const React = jsxRt.n(), h = React.createElement;
export const PROXY_NAME = "CC Switch";
export const HOST_CATALOG_NAME = "宿主机授权模型";
export const PROXY_KEYWORDS = [PROXY_NAME, "CCSwitch", "CC-Switch", "本机代理"];

const messages = {
  direct: ["已识别直连配置", "直连请求由各应用自行发送，当前没有共享的代理模型目录。"],
  inactive: ["已识别配置 · 代理未启用", "当前没有可用的代理模型目录。"],
  disabled: ["已停用", "确认代理地址后保存，即可重新启用本机代理。"],
  not_found: ["未检测到", "请先开启本地代理，再检测。使用其他端口时可在连接设置中填写。"],
  unreachable: ["无法连接", "请检查本地代理是否已启动，端口是否一致。"],
  auth_required: ["需要密钥", "请检查 CC Switch 本地代理授权和访问密钥。"],
  empty: ["目录为空", "代理已响应，请检查渠道和模型配置。"],
  invalid_catalog: ["目录格式异常", "请核对代理地址和所选渠道的模型目录接口。"],
  invalid_url: ["地址无效", "请在连接设置中填写本机 HTTP 地址或端口。"],
  not_checked: ["尚未检测", "检测后可查看本地代理提供的模型。"],
  host_error: ["宿主机连接中断", "请检查宿主机配对连接后重新检测。"],
  ready: ["已读取目录", ""],
  manual: ["手动 · 未验证", "代理目录未提供可用模型。请选择已知可用的手动模型，使用时才会发起请求。"],
};

// Older snapshots only distinguished a running local listener by its port.
export function proxyReady(snap) {
  if (snap?.localProxyStatus) return snap.localProxyStatus === "ready";
  return Boolean(snap?.localProxyRunning ?? (snap?.running && snap.listenPort && snap.mode !== "standalone"));
}
export function proxySelectable(snap) {
  return snap?.localProxyStatus==="manual" || proxyReady(snap);
}
export function proxyView(data) {
  if (!data) return null;
  if (data.hostPairNotice && !data.hostPairActive) return {localProxyStatus:"host_error"};
  if (data.hostGateway) return data.hostGateway;
  if (data.hostPairActive && data.ccSwitch) return data.ccSwitch;
  return data.gateway || data.ccSwitch || null;
}

function noProxy(status) {
  return status==="direct" || status==="inactive";
}

export function proxyProblem(snap,modelCount=0) {
  const status=snap.localProxyStatus;
  if (!status || status==="ready") return "";
  if (noProxy(status) && (snap.modelCount>0 || modelCount>0)) return "";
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

const keyProfiles = {
  claude:"Claude Code","claude-desktop":"Claude Desktop",codex:"Codex",gemini:"Gemini",agy:"Antigravity",grokbuild:"Grok Build",
};
const proxyRoutes = {
  "claude:messages":"Claude Code · Messages",
  "claude-desktop:messages":"Claude Desktop · Messages",
  "codex:responses":"Codex · Responses",
  "codex:chat":"Codex · Chat Completions",
  "gemini:gemini":"Gemini · GenerateContent",
  "agy:gemini":"Antigravity · GenerateContent",
  "agy:chat":"Antigravity · Chat Completions",
  "grokbuild:responses":"Grok Build · Responses",
};
const maxManualModels = 64;

function validBinding(value) {
  return typeof value==="string" && /^[0-9a-f]{64}$/.test(value);
}

function savedModels(snap) {
  return (snap.manualModels || []).map(({profile,protocol,id})=>{
    const row={profile,protocol,id};
    if (snap.manualBindings===undefined) return row;
    const token=snap.manualBindings?.[profile];
    return {...row,binding:validBinding(token)?token:null};
  });
}

function manualKey({profile,protocol,id}) {
  const name=id.trim();
  return profile+":"+(protocol==="gemini" ? "models/"+name.replace(/^models\//,"") : name);
}

function manualProblem(rows) {
  const seen = new Set();
  for (const {profile,protocol,id,binding} of rows) {
    if (binding===null) return "手动模型绑定信息不完整。请移除过期项并保存，核对新渠道后重新添加。";
    if (!proxyRoutes[profile+":"+protocol]) return "请选择支持的代理协议。";
    if (!id || /[\s\p{C}]/u.test(id) || [...id].length>384)
      return "请填写 1 至 384 个可打印字符的模型 ID，不含空格。";
    const name = protocol==="gemini" ? id.replace(/^models\//,"") : id;
    if (protocol==="gemini" && !/^[a-zA-Z0-9][a-zA-Z0-9_.:@-]{0,376}$/.test(name))
      return "请使用 Gemini 模型名，可带 models/ 前缀。";
    const key = manualKey({profile,protocol,id});
    if (seen.has(key)) return "同一代理应用下的模型 ID 不能重复。";
    seen.add(key);
  }
  return "";
}

function suggestionsFor(snap) {
  const suggestions=[];
  if (!Array.isArray(snap.suggestedModels)) return suggestions;
  for (const row of snap.suggestedModels) {
    if (typeof row?.id!=="string" || typeof row.profile!=="string" || typeof row.protocol!=="string") continue;
    const {profile,protocol,id,binding}=row;
    if (binding!==undefined && !validBinding(binding)) continue;
    if (manualProblem([row])) continue;
    suggestions.push({profile,protocol,id,binding,pending:true});
    if (suggestions.length===12) break;
  }
  return suggestions;
}

function SuggestedModels({suggestions,rows,setRows,busy}) {
  if (!suggestions.length) return null;
  const staged=new Set(rows.map(manualKey));
  return h("div",{className:"sciauto-provider-probed-box"},
    h("strong",null,"近期使用 · 待确认"),
    h("div",{className:"sciauto-provider-subline"},"来自当前路由的近期记录，可能已失效。请核对模型与协议，保存后才可选用。"),
    suggestions.map((entry,i)=>{
      const added=staged.has(manualKey(entry));
      return h("div",{key:i,className:"flex flex-wrap items-center gap-2"},
        h("span",{className:"sciauto-provider-subline"},proxyRoutes[entry.profile+":"+entry.protocol]),
        h("code",{className:"min-w-0 flex-1",style:{overflowWrap:"anywhere"}},entry.id),
        h("button",{type:"button",className:"sciauto-provider-outline-btn","data-ccswitch-suggestion":String(i),
          disabled:busy || added || rows.length>=maxManualModels,onClick:()=>setRows([...rows,entry])},
          added?"已填入":"填入"));
    }));
}

function editedModel(row,changes) {
  const next={...row,...changes};
  if (row.profile===next.profile && (row.id===next.id || manualKey(row)===manualKey(next))) return next;
  return {profile:next.profile,protocol:next.protocol,id:next.id};
}

function ManualModels({rows,setRows,busy}) {
  function update(index,changes) {
    setRows(rows.map((row,i)=>i===index ? editedModel(row,changes) : row));
  }
  return h(React.Fragment,null,
    h("div",{className:"sciauto-provider-actions"},
      h("button",{type:"button",className:"sciauto-provider-outline-btn","data-ccswitch-action":"add-model",
        disabled:busy || rows.length>=maxManualModels,
        onClick:()=>setRows([...rows,{profile:"claude",protocol:"messages",id:""}])},"手动补充代理模型")),
    h("div",{className:"sciauto-provider-subline"},
      "仅填写已知受代理支持但目录未列出的模型 ID。手动模型未验证，保存时不发对话请求。"),
    rows.map(({profile,protocol,id},i)=>h("div",{key:i,className:"sciauto-provider-actions"},
      h(StudioSelect,{"aria-label":"代理协议 "+(i+1),disabled:busy,value:profile+":"+protocol,
        onChange:e=>{
          const [profile,protocol]=e.target.value.split(":");
          update(i,{profile,protocol});
        }},Object.entries(proxyRoutes).map(([value,title])=>h("option",{key:value,value},title))),
      h("label",{className:"sciauto-provider-field",style:{flex:"1 1 12rem"}},
        h("input",{type:"text","aria-label":"代理模型 ID "+(i+1),placeholder:"模型 ID",autoComplete:"off",
          disabled:busy,value:id,onInput:e=>update(i,{id:e.target.value})})),
      h("button",{type:"button",className:"sciauto-provider-ghost-btn",disabled:busy,"aria-label":"移除代理模型 "+(i+1),
        onClick:()=>setRows(rows.filter((_,index)=>index!==i))},"移除"))));
}

function ProxyEditor({snap, busy, save, suggestions}) {
  const [address,setAddress] = React.useState(snap.customBaseUrl || "");
  const [key,setKey] = React.useState("");
  const [profile,setProfile] = React.useState("");
  function changeKey(value) {
    setKey(value);
    if (!value.trim()) setProfile("");
  }
  const [draft,setDraft] = React.useState(null);
  const rows=draft ?? savedModels(snap);
  const manualModels=rows.map(({profile,protocol,id,binding})=>({
    profile,protocol,id:id.trim(),...(binding!==undefined ? {binding} : {}),
  }));
  const problem=manualProblem(manualModels);
  const changed = address.trim() !== (snap.customBaseUrl || "");
  async function apply(reset=false) {
    if (!reset && problem) return;
    const args={enabled:true,baseUrl:address.trim(),apiKey:key.trim()};
    if (args.apiKey && profile) args.apiKeyProfile=profile;
    if (draft || rows.length) args.manualModels=manualModels;
    if (!await save(reset ? {reset:true} : args)) return;
    changeKey("");
    setDraft(null);
    if (reset) setAddress("");
  }
  function changeAddress(e) {
    if (address !== e.target.value) changeKey("");
    if (e.target.value.trim()!==(snap.customBaseUrl || "") && draft)
      setDraft(draft.filter(row=>!row.pending));
    setAddress(e.target.value);
  }
  return h("div",{"data-ccswitch-override-drawer":"true",className:"sciauto-ccs-override-box"},
    h("div",{className:"sciauto-provider-form-grid"},
      h("label",{className:"sciauto-provider-field"},
        h("span",null,"代理端口或地址（留空自动检测）"),
        h("input",{type:"text",autoComplete:"off","data-ccswitch-input":"baseUrl",disabled:busy,
          value:address,placeholder:"15721 或 http://127.0.0.1:15721",onInput:changeAddress,onChange:changeAddress})),
      h("label",{className:"sciauto-provider-field"},
        h("span",null,"本地代理访问密钥",snap.customKeyMasked && !changed ? "（留空沿用）" : "（可选）"),
        h("input",{type:"password",autoComplete:"off","data-ccswitch-input":"apiKey",disabled:busy,
          value:key,placeholder:"仅在本地代理要求验证时填写",onInput:e=>changeKey(e.target.value),onChange:e=>changeKey(e.target.value)}))),
    key.trim() && h("div",{className:"sciauto-provider-field"},
      h("span",null,"密钥所属渠道"),
      h(StudioSelect,{"aria-label":"密钥所属渠道",disabled:busy,value:profile,onChange:e=>setProfile(e.target.value)},
        h("option",{value:""},"默认 · 首个启用的渠道"),
        Object.entries(keyProfiles).map(([value,label])=>h("option",{key:value,value},label)))),
    changed && snap.customKeyMasked && h("div",{className:"sciauto-provider-subline"},"切换端口后需重新填写密钥。"),
    h("div",{className:"sciauto-provider-subline"},"手填地址时只检测该端口的渠道。不要填写上游服务商的 API 密钥。"),
    !changed && h(SuggestedModels,{suggestions,rows,setRows:setDraft,busy}),
    (!noProxy(snap.localProxyStatus) || address.trim() || rows.length>0) &&
      h(ManualModels,{rows,setRows:setDraft,busy}),
    rows.length>0 && h("div",{className:"sciauto-provider-subline"},changed
      ? "请先移除旧手动模型并保存，核对新地址和渠道后重新添加。"
      : "手动模型绑定到原代理。端口或供应商变化时，请移除过期项并保存，核对新渠道后重新添加。"),
    problem && h("div",{role:"alert",className:"sciauto-provider-subline"},problem),
    h(EditorActions,{snap,busy,apply,problem}));
}

function EditorActions({snap,busy,apply,problem}) {
  const resetLabel=snap.manualModels?.length
    ? (snap.customKeyMasked?"清除密钥和手动模型":"清除手动模型")+"并恢复自动检测"
    : snap.customKeyMasked?"清除密钥并恢复自动检测":"恢复自动检测";
  return h("div",{className:"sciauto-provider-actions"},
      (snap.customBaseUrl || snap.customKeyMasked || snap.localProxyEnabled===false || !!snap.manualModels?.length) &&
        h("button",{type:"button","data-ccswitch-action":"reset",className:"sciauto-provider-ghost-btn",
          disabled:busy,onClick:()=>apply(true)},resetLabel),
      h("button",{type:"button","data-ccswitch-action":"save",className:"sciauto-provider-primary-btn",
        disabled:busy||!!problem,onClick:()=>apply()},"保存并检测"));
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
  const status = retry ? "待同步" : live && count ? "共 "+count+" 个模型" : label;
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
  if (!isManual(snap) && (noProxy(snap.localProxyStatus) || snap.localProxyStatus==="not_found")) return null;
  const endpoint = snap.localProxyUrl || snap.customBaseUrl || (snap.listenPort ? "127.0.0.1:"+snap.listenPort : "");
  if (!endpoint) return null;
  return h("div",{className:"sciauto-provider-subline"},
    host?"宿主机":"本机",isManual(snap)?" · 自定义连接 ":" · 自动检测 ",endpoint,
    snap.customKeyMasked && h("code",{"data-ccswitch-masked-key":"true",className:"sciauto-provider-mono-tag"},
      keyProfiles[snap.apiKeyProfile] ? keyProfiles[snap.apiKeyProfile]+" · " : "",snap.customKeyMasked));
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
      status==="empty"?"代理已响应。请在 CC Switch 中配置渠道和模型。非聚合模式下若没有目录，可在「连接设置」手动补充已知模型。":
        "在 CC Switch 中选好渠道并开启本地代理，回到此页会自动检测。"));
}

function isManual(snap) {
  return snap.localProxySource==="custom" || snap.customBaseUrl || snap.customKeyMasked;
}

function channelText({label,status,count}) {
  if (status==="manual") return label+" · "+messages.manual[0]+" · "+count+" 个模型";
  const text=status==="ready" ? count+" 个模型" :
    status==="auth_required" ? "请检查代理授权" : messages[status]?.[0] || "状态未知";
  return label+" · "+text;
}

function ChannelSummary({snap,editing}) {
  const channels=Array.isArray(snap.localProxyChannels) ? snap.localProxyChannels : [];
  const manual=snap.customBaseUrl || snap.customKeyMasked;
  const details=new Set(channels.map(channelText));
  const issues=(snap.localProxyIssues || []).filter(issue=>!details.has(issue));
  return h(React.Fragment,null,
    channels.length>0 && h("div",{className:"flex flex-wrap items-center gap-2"},
      channels.map(row=>h("span",{key:row.profile,className:"sciauto-provider-chip"+(row.status==="ready"?" is-ok":"")},
        channelText(row)))),
    issues.length>0 && h("div",{className:"sciauto-provider-subline"},issues.join("，")),
    !editing && snap.localProxyStatus!=="manual" && !!snap.manualModels?.length && h("div",{className:"sciauto-provider-subline"},
      "检测仅查询目录，手动模型未验证。"),
    isManual(snap) && h("div",{className:"sciauto-provider-subline"},manual
      ? "已手动设置代理。如需恢复自动检测，请打开「连接设置」。"
      : "正在使用环境变量指定的代理，请核对地址和密钥。"));
}

function ProxyHint({data,canEdit,editing,hint,...setup}) {
  if (canEdit && setup.status==="ready")
    return h("div",{className:"sciauto-provider-subline"},setup.snap.localProxyIssues?.length
      ? "修复后点「检测并同步」。"
      : "请在 CC Switch 中启用对应渠道，核对已发布的目录，再点「检测并同步」。非聚合模式下可在「连接设置」补充未列出的模型。");
  if (canEdit && !data.hostPairActive && !data.hostGateway && !editing &&
      ["not_found","unreachable","not_checked","empty"].includes(setup.status))
    return h(ProxySetup,setup);
  return hint && h("div",{className:"sciauto-provider-subline"},hint);
}

const profileModes={direct:"直连",inactive:"未启用代理",client:"独立客户端"};
function profileText(row) {
  const count=row.mode!=="client" && row.providerCount>0 ? " · "+row.providerCount+" 个供应商" : "";
  const kinds=[];
  if (row.mode!=="client" && row.officialCount>0) kinds.push("官方 "+row.officialCount);
  if (row.mode!=="client" && row.aggregatorCount>0) kinds.push("中转 "+row.aggregatorCount);
  return row.label+" · "+profileModes[row.mode]+count+(kinds.length?"（"+kinds.join("，")+"）":row.official?" · 官方":"");
}

function DirectProfiles({snap,host,busy,openDirect}) {
  const rows=Array.isArray(snap.localProxyProfiles) ? snap.localProxyProfiles.filter(row=>
    row?.label && Object.hasOwn(profileModes,row.mode)) : [];
  if (!rows.length && !noProxy(snap.localProxyStatus)) return null;
  return h("div",{className:"space-y-1.5"},
    h("div",{className:"flex flex-wrap items-center gap-2"},
      h("span",{className:"sciauto-provider-subline"},host?"宿主机":"本机"),
      rows.map(row=>h("span",{key:row.profile,className:"sciauto-provider-chip"},profileText(row)))),
    h("div",{className:"sciauto-provider-subline"},
      "可保留直连，在 SCIAuto 单独配置服务商 API。官方登录不能替代 API 密钥。",
      rows.some(row=>row.mode!=="client") && "支持转发的供应商可在 CC Switch 选「路由」并点击「开始路由」，再检测，无需聚合。"),
    h("details",null,h("summary",{className:"sciauto-provider-subline"},"官方订阅和多个账号如何接入"),
      h("div",{className:"sciauto-provider-subline"},
        "官方订阅由原客户端或 CC Switch 授权。仅当该账号支持路由时，才能经代理使用。切换账号后请重新检测。",
        "独立客户端使用自己的配置，不向 SCIAuto 发布目录。多个 API 账号请分开添加并命名。")),
    openDirect && h("button",{type:"button","data-ccswitch-open-direct":"true",
      className:"sciauto-provider-outline-btn",disabled:busy,onClick:openDirect},"在 SCIAuto 配置直连"));
}

function ProxyConnection({data,canEdit,editing,hint,status,snap,busy,refresh,save,failed,openDirect}) {
  const suggestions=canEdit && !failed ? suggestionsFor(snap) : [];
  return h(React.Fragment,null,
    !snap.catalogOnly && !data?.hostPairReadOnly && h(ProxyAddress,{snap,host:data?.hostPairActive}),
    canEdit && h(ChannelSummary,{snap,editing}),
    h(ProxyHint,{data,canEdit,editing,hint,snap,status,busy,refresh}),
    canEdit && !failed && !editing && status!=="disabled" &&
      h(DirectProfiles,{snap,host:data.hostPairActive,busy,openDirect}),
    !editing && suggestions.length>0 && h("div",{className:"sciauto-provider-subline"},
      "在「连接设置」查看近期使用的模型，核对后可手动补充。"),
    canEdit && editing && h(ProxyEditor,{key:snap.customBaseUrl || "auto",snap,busy:busy || !!failed,save,suggestions}));
}

function proxyOptions(data,items,writable,failed,choose) {
  const snap = proxyView(data) || {};
  const [status,label,hint] = statusOf(data,snap,failed);
  const live = status==="ready";
  const selectable = live || status==="manual";
  const canEdit = writable && data && !data.hostPairReadOnly && !snap.catalogOnly && status!=="host_error";
  const catalog = snap.catalogOnly ? snap.models : snap.localProxyModels;
  const ids = new Set((catalog || []).map(m=>m.id));
  const models = selectable && writable && choose && Array.isArray(catalog)
    ? items.filter(m=>ids.has(m.id)) : null;
  return {snap,status,live,selectable,label,hint,canEdit,models,count:ids.size};
}

const protocolName={openai_compatible:"Chat Completions",openai_responses:"Responses",
  gemini:"Gemini",anthropic_compatible:"Messages"};

function AccountForm({row,busy,run}) {
  const [consent,setConsent]=React.useState(false);
  const [ids,setIds]=React.useState(row.models.join(", "));
  const [proto,setProto]=React.useState(row.protocol);
  const submit=()=>consent && run("attach",{ref:row.ref,confirmed:true,protocol:proto,
    models:[...new Set(ids.split(/[,，;\n]/).map(s=>s.trim()).filter(Boolean))]});
  return h("div",{className:"space-y-2"},
    h("div",{className:"sciauto-provider-subline break-all"},row.baseUrl," · ",protocolName[proto]),
    h("div",{className:"sciauto-provider-form-grid"},
      proto.startsWith("openai_") && h("label",{className:"sciauto-provider-field"},"接口",
        h(StudioSelect,{"aria-label":"直连接口",value:proto,disabled:busy,
          onChange:e=>{setProto(e.target.value);setConsent(false);}},
          ["openai_compatible","openai_responses"].map(p=>h("option",{key:p,value:p},protocolName[p])))),
      h("label",{className:"sciauto-provider-field"},"模型 ID，用逗号分隔",
        h("input",{"data-cc-accounts":"models",value:ids,disabled:busy,placeholder:"留空时读取该账号模型目录",
          onInput:e=>{setIds(e.target.value);setConsent(false);}}))),
    h("label",{className:"sciauto-provider-subline"},
      h("input",{type:"checkbox","data-cc-accounts":"consent",checked:consent,disabled:busy,
        onChange:e=>setConsent(e.target.checked)}),
      " 允许本机 SCIAuto 服务使用该账号的 API Key 请求上述地址。授权适用于本机工作台，服务退出时失效。"),
    h("div",{className:"sciauto-provider-actions"},
      h("button",{type:"button","data-cc-accounts":"attach",disabled:busy || !consent,
        className:"sciauto-provider-primary-btn",onClick:submit},ids.trim()?"授权并加入模型列表":"授权并读取模型列表"),
      h("span",{className:"sciauto-provider-subline"},"不复制保存密钥，不导入登录凭据。实际调用可能计费。")));
}

function ActiveAccount({row,busy,run,choose,items}) {
  const [selected,setSelected]=React.useState("");
  const slug=row.models.includes(selected)?selected:row.models[0];
  const model="hub-"+row.id+"--"+slug;
  return h("div",{className:"space-y-1.5"},
    h("div",{className:"sciauto-provider-actions"},
      h("strong",null,row.name),h("span",{className:"sciauto-provider-chip"},protocolName[row.protocol]),
      h("button",{type:"button","data-cc-revoke":row.id,className:"sciauto-provider-ghost-btn",disabled:busy,
        onClick:()=>run("revoke",{id:row.id})},"撤销授权")),
    h("div",{className:"sciauto-provider-actions"},
      h(StudioSelect,{"aria-label":"选择 "+row.name+" 的模型",value:slug,disabled:busy,
        onChange:e=>setSelected(e.target.value)},row.models.map(m=>h("option",{key:m,value:m},m))),
      h("button",{type:"button","data-cc-trial":row.id,disabled:busy,className:"sciauto-provider-outline-btn",
        onClick:()=>run("trial",{model,confirmed:true},row.name+" · "+slug)},"发送测试（可能计费）"),
      choose && h("button",{type:"button","data-cc-use":row.id,disabled:busy || !items.some(m=>m.id===model),
        className:"sciauto-provider-primary-btn",onClick:()=>choose(model)},"在对话中使用")));
}

function AccountAccess({action,active,busy,choose,items}) {
  const [options,setOptions]=React.useState(null);
  const [linked,setLinked]=React.useState(null);
  const [ref,setRef]=React.useState("");
  const [message,setMessage]=React.useState("");
  const rows=linked && linked.snapshot===active ? linked.rows : active || [];
  const selected=options?.find(r=>r.ref===ref) || options?.[0];
  async function run(op,args,label) {
    setMessage("");
    try {
      const result=await action(op,args);
      if (!result) return;
      if (result.linked) setLinked({snapshot:active,rows:result.linked});
      if (op==="list") { setOptions(result.accounts); setRef(""); }
      if (op==="trial") setMessage(label+" 已收到完整回复 · "+result.milliseconds+" ms");
      if (op==="attach") { setOptions(null); setMessage("授权成功，可发送测试或在对话中选择模型。"); }
      if (op==="revoke") setMessage("已撤销，后续请求不再使用此账号。");
    } catch (e) { setMessage(e?.message || "操作未完成，请重新核对账号和服务状态。"); }
  }
  return h("div",{className:"sciauto-provider-probed-box space-y-2"},
    h("div",{className:"sciauto-provider-actions"},
      h("strong",null,"使用 CC Switch 的 API 账号"),
      h("button",{type:"button","data-cc-accounts":"open",className:"sciauto-provider-outline-btn",disabled:busy,
        onClick:()=>options?setOptions(null):run("list",{})},options?"收起":rows.length?"添加或更新授权":"选择供应商")),
    options && (selected ? h(React.Fragment,null,
      h(StudioSelect,{"aria-label":"选择 CC Switch 供应商",disabled:busy,value:selected.ref,
        onChange:e=>setRef(e.target.value)},options.map(r=>h("option",{key:r.ref,value:r.ref},r.app+" · "+r.name+" · "+r.ref.slice(20,24)))),
      h(AccountForm,{key:selected.ref,row:selected,busy,run})):
      h("div",{className:"sciauto-provider-subline"},"未发现可引用的静态 API 账号。订阅登录请通过已授权路由使用，或单独配置 API 服务。")),
    rows.map(row=>h(ActiveAccount,{key:row.id,row,busy,run,choose,items})),
    rows.length>0 && h("div",{className:"sciauto-provider-subline"},"测试仅发送一次「Reply with OK.」，不附带工程内容。"),
    message && h("div",{role:"status",className:"sciauto-provider-subline"},message));
}

export function LocalProxyCard({data,loading,failed,busy,writable,items,refresh,save,choose,retrySync,openDirect,accountAction}) {
  const [expanded,setExpanded] = React.useState(null);
  const {snap,status,live,selectable,label,hint,canEdit,models,count} = proxyOptions(data,items,writable,failed,choose);
  const editing = expanded ?? ["auth_required","invalid_url","disabled"].includes(status);
  const locked = busy || loading;
  return h("section",{"data-ccswitch-gateway-card":"true",className:"sciauto-provider-section"},
    h(ProxyHeader,{live,label,count,canEdit,editing,toggle:()=>setExpanded(!editing),busy:locked,refresh,loading,writable,catalogOnly:snap.catalogOnly,retry:selectable && writable && retrySync}),
    h(ProxyConnection,{data,canEdit,editing,hint,status,snap,busy:locked,refresh,save,failed,openDirect}),
    canEdit && !data.hostPairActive && !data.hostPairNotice && !data.containerMode && accountAction &&
      h(AccountAccess,{busy:locked,action:accountAction,choose,items,active:data.linkedAccounts}),
    models && !retrySync && h(ProxyChoice,{models,busy:locked,choose,catalogOnly:snap.catalogOnly}));
}
