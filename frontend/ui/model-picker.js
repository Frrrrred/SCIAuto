// Pure-MIT Studio Model Picker (with inline Gateway Traffic & Budget Summary Bar),
// Effort Reconciler, and Self-Contained Multi-Protocol Model Gateway & Budget Ledger Settings Hub.
import * as jsxRt from "./sciauto-jsx-runtime.js";
import * as iconsMod from "./sciauto-icons.js";
import {StudioSelect} from "./studio-primitives.js";
import {effortForModel,isNativeModel} from "./chat-state.mjs";
export {reconcileEffortForModel} from "./chat-state.mjs";
import {
  LocalProxyCard, PROXY_NAME, PROXY_KEYWORDS, HOST_CATALOG_NAME, compactModelId, proxyProblem, proxyReady,
  NativeCodexCard, NATIVE_LABEL, nativeRows, nativeProblem, displayModelId, canManageNative,
  proxyView, proxySaveError, usePickerGateway, aggregationRequired, sessionModels, emptyCatalogReason, missingAggregate,
  codexOfficial, OfficialStatus, OFFICIAL_LABEL, OFFICIAL_NOTE, isOfficialModel, officialName,
} from "./local-proxy.js";

const React = jsxRt.n(),
  h = React.createElement;
const portalFn = jsxRt.createPortal || React.createPortal || null;

const NullSvg = () => null;
const SparklesSvg = iconsMod.SparklesSvg || NullSvg;
const ChevronDownSvg = iconsMod.ChevronDownSvg || NullSvg;
const CheckSvg = iconsMod.CheckSvg || NullSvg;
const SearchLensSvg = iconsMod.SearchLensSvg || NullSvg;
const PlusSvg = iconsMod.PlusSvg || NullSvg;
const RefreshSvg = iconsMod.RefreshSvg || NullSvg;
const CloseXSvg = iconsMod.CloseXSvg || NullSvg;

const ServerNodeSvg = iconsMod.ServerNodeSvg || NullSvg;
const GaugeMeterSvg = iconsMod.GaugeMeterSvg || SparklesSvg;


// New direct connections choose a wire protocol. Existing host-only records stay editable.
export const PROVIDER_PROTOCOLS = [
  ["openai_compatible", "OpenAI 兼容 · Chat Completions", "https://example.org/v1"],
  ["openai_responses", "OpenAI 兼容 · Responses", "https://example.org/v1"],
  ["anthropic_compatible", "Anthropic 兼容 · Messages", "https://example.org/v1"],
  ["gemini", "Gemini · GenerateContent", "https://example.org/v1beta"],
  ["ollama", "Ollama", "http://127.0.0.1:11434"],
];
const defaultProtocol = PROVIDER_PROTOCOLS[0][0];
const protocolOptions = PROVIDER_PROTOCOLS.map(([value, label]) => ({value, label}));
const isOpenAI = protocol => protocol === "openai_compatible" || protocol === "openai_responses";

const STAGE_LABELS = {
  idea_exploration: "选题与文献探索",
  experiment_coding: "实验建模与代码实现",
  manuscript_drafting: "学术论文撰写与精修",
  final_review: "终稿交叉审校与证据核验",
};

function aggregateSource(id, item) {
  // Route labels are supplied by the aggregate. A member's model can itself
  // contain slashes, double hyphens or a name shared with another provider.
  const codex = /^ccs-via-(?:chat|responses)--(?:ccs-([^/]+)\/)?/.exec(id);
  if (codex) return {name:codex[1] || "Codex", badge:"CX"};
  const agy = /^ccs-via-agy-(?:chat|gemini)--(?:models\/)?(?:ccs-(.+?)--)?/.exec(id);
  if (agy) return {name:agy[1] || "Antigravity", badge:"AG"};
  if (id.startsWith("ccs-via-claude-desktop--")) return {name:"Claude Desktop", badge:"GW"};
  const parts = String(item.description || "").split("·").map(s=>s.trim()).filter(Boolean);
  const published = parts.length >= 3 ? parts.slice(0,-2).join(" · ") : "";
  const suffix = /（([^（）]+)）$/.exec(String(item.label || ""));
  const member = /^ccs-claude-(.+?)--/.exec(id);
  const group = String(item.group || "").replace(/^(?:本机聚合网关|聚合网关|统一模型网关)(?:\s*·\s*)?/, "").trim();
  return {name:published || suffix?.[1]?.trim() || member?.[1] || group || "", badge:"GW"};
}

export function classifyModelGroup(item = {}) {
  const rawId = String(item?.id || "");
  const id = rawId.toLowerCase();
  if (isNativeModel(item)) {
    return {key:"codex-native",label:NATIVE_LABEL,badge:"CX",channelName:"ChatGPT Official",
      note:"工具、Skills 和 MCP 遵循 SCIAuto 权限设置。发送消息可能消耗账户额度。"};
  }
  if (isOfficialModel(item)) {
    return {key:"ccs-codex-official", label:OFFICIAL_LABEL, badge:"CX", channelName:"ChatGPT Official", note:OFFICIAL_NOTE};
  }
  if (id.startsWith("hub-")) {
    const pid = id.slice(4).split("--")[0] || "custom";
    const channelName = /（([^（）]+)）$/.exec(String(item.label || ""))?.[1] || pid;
    return {key:"hub-"+pid,label:channelName,badge:"API",channelName};
  }
  if (id.startsWith("ccs-")) {
    const {name, badge} = aggregateSource(rawId, item);
    const key = (name || "stack").toLowerCase().replace(/[^a-z0-9\u4e00-\u9fa5]+/g, "-");
    return {key:"ccs-"+key, label:name ? "聚合网关 · "+name : "本机聚合网关", badge, channelName:name};
  }
  if (/^codex(?:--|-oauth--|:)/.test(id)) {
    return {key:"codex",label:"聚合渠道 · Codex",badge:"CX",channelName:"Codex"};
  }
  if (/^(?:agy-|antigravity)/.test(id)) {
    return {key:"antigravity",label:"聚合渠道 · Antigravity",badge:"AG",channelName:"Antigravity"};
  }
  if (id.startsWith("cc-") || item?.source === PROXY_NAME+" 聚合目录") {
    return {key:"local-gateway",label:"本机聚合网关",badge:"GW",channelName:""};
  }
  return {key:"connected",label:"已连接模型",badge:"AI",channelName:""};
}

function maybeBodyPortal(vnode, anchorEl) {
  if (
    typeof portalFn === "function" &&
    typeof document !== "undefined" &&
    document.body &&
    typeof document.body.contains === "function" &&
    anchorEl &&
    document.body.contains(anchorEl)
  ) {
    return portalFn(vnode, document.body);
  }
  return vnode;
}

function notifyModelsChanged() {
  if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
    try {
      window.dispatchEvent(new CustomEvent("sciauto-models-changed"));
    } catch {}
  }
}

export function formatTokenCount(win) {
  if (!win) return "";
  if (typeof win === "string") return win;
  const n = Number(win);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n >= 1000000) return `${Math.round((n / 1000000) * 10) / 10}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}k`;
  return String(n);
}

const UNKNOWN_COST = "费用未知";
export function formatUsd(val) {
  const n = Number(val);
  if (val == null || String(val).trim()==="" || typeof val === "boolean" || !Number.isFinite(n) || n < 0) return UNKNOWN_COST;
  if (n === 0) return "$0.00";
  if (n < 0.0001) return "<$0.0001";
  if (n < 0.01) return `$${n.toFixed(4)}`;
  return `$${n.toFixed(2)}`;
}

function subtotal(total, requests, unknown) {
  if (!unknown) return formatUsd(total);
  if (!(requests > unknown || total > 0)) return UNKNOWN_COST;
  const amount = formatUsd(total);
  return amount === UNKNOWN_COST ? amount : "小计 " + amount;
}

// Period totals use unprefixed keys. Provider and model rows use today*/month*.
function costView(row, period = "") {
  const read = key => row[period ? period + key[0].toUpperCase() + key.slice(1) : key];
  const unknown = Number(read("unknownCostRequests")) || 0;
  const estimated = read("estimatedCostRequests");
  const reserved = read("reservedUsd");
  const value = subtotal(read("costUsd"), read("requests"), unknown);
  const notes = [
    unknown > 0 && `${unknown} 次费用未知`,
    estimated > 0 && `${estimated} 次估算`,
    reserved > 0 && "在途预留 " + formatUsd(reserved),
  ].filter(Boolean).join(" · ");
  return {value, notes, detail:[value, notes].filter(Boolean).join(" · ")};
}

function costWithLimit(row, compact = false) {
  const view = costView(row);
  const limit = row.limitUsd > 0 ? " / " + formatUsd(row.limitUsd) : "";
  if (!compact) return [view.value + limit, view.notes].filter(Boolean).join(" · ");
  return [view.value + limit, row.unknownCostRequests > 0 && view.value !== UNKNOWN_COST && "部分未知",
    row.estimatedCostRequests > 0 && "含估算", row.reservedUsd > 0 && "有预留"].filter(Boolean).join(" · ");
}

export function formatResetCountdown(isoStr, nowMs = Date.now()) {
  if (!isoStr || typeof isoStr !== "string") return "";
  const target = Date.parse(isoStr);
  if (!Number.isFinite(target)) return "";
  const diffSec = Math.round((target - nowMs) / 1000);
  if (diffSec <= 0) return "即将重置";
  const days = Math.floor(diffSec / 86400);
  const hours = Math.floor((diffSec % 86400) / 3600);
  const mins = Math.max(1, Math.floor((diffSec % 3600) / 60));
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${mins}m`;
  return `${mins}m`;
}

export function quotaToneClass(pct, state = "") {
  const n = Number(pct);
  const st = String(state || "").toLowerCase();
  if (st === "exceeded" || st === "limit" || (Number.isFinite(n) && n >= 95)) return "is-danger";
  if (st === "warn" || (Number.isFinite(n) && n >= 80)) return "is-warn";
  return "is-ok";
}

function shortenQuotaLabel(raw = "") {
  return String(raw || "")
    .replace(/^Antigravity\s*·\s*/i, "")
    .replace(/Claude\/第三方/g, "Claude")
    .replace(/\s*\(5h\)/i, " 5h")
    .replace(/\s*\(周配额\)/i, " 周")
    .replace(/\s*·\s*5h 窗口/i, " 5h")
    .replace(/\s*·\s*周配额/i, " 周")
    .trim();
}

function matchProviderMeta(modelItem, gwProviders = []) {
  if (!Array.isArray(gwProviders) || !gwProviders.length) return null;
  const rawId = String(modelItem?.id || "");
  if (rawId.startsWith("hub-")) {
    const pid = rawId.slice(4).split("--")[0] || "";
    const directHit = gwProviders.find((p) => String(p?.id || "") === pid);
    if (directHit) return directHit;
  }
  const grp = classifyModelGroup(modelItem);
  const target = String(grp.channelName || "").toLowerCase();
  if (!target) return null;
  return (
    gwProviders.find((p) => {
      const pname = String(p?.name || "").toLowerCase();
      return pname && (pname === target || pname.includes(target) || target.includes(pname));
    }) || null
  );
}

export function GatewayComposerSummaryBar({ gateway, ccSwitch, hostPairActive = false, modelCount = 0, filterProxy, filtered }) {
  const snap = gateway || ccSwitch;
  if (!snap || typeof snap !== "object") return null;
  const isLocalProxy = proxyReady(snap);
  const nativeOnly = !isLocalProxy && nativeRows(snap).length>0;
  const hasModels = isLocalProxy || nativeOnly || Number(snap.modelCount || modelCount || 0) > 0 ||
    (!snap.localProxyStatus && Array.isArray(snap.providers) && snap.providers.length > 0);
  const port = snap.listenPort || 15721;
  const today = snap.today || {};
  const month = snap.month || {};
  const summary = compact => [
    snap.today && "今日 " + costWithLimit(today, compact),
    snap.month && "本月 " + costWithLimit(month, compact),
  ].filter(Boolean).join(" · ");
  const tiers = Array.isArray(snap.quotaTiers) ? snap.quotaTiers : [];

  const optionalProxy = snap.nativeCodex && snap.localProxyStatus==="not_found";
  const problem = !nativeOnly && !optionalProxy && proxyProblem(snap,modelCount);
  const statusText = snap.catalogOnly ? HOST_CATALOG_NAME : nativeOnly ? NATIVE_LABEL+" · 已读取目录" : problem || (isLocalProxy && snap.localProxyStatus
    ? PROXY_NAME+(hostPairActive?" · 宿主机":"")
    : isLocalProxy
    ? hostPairActive
      ? `宿主桥 · 本机聚合网关 :${port}`
      : `本机聚合网关 · :${port} 在线`
    : hasModels
      ? "内置多渠道网关 · 在线"
      : "内置多渠道网关 · 待添加渠道");

  const activeLimitPct =
    today.utilizationPct != null
      ? Number(today.utilizationPct)
      : month.utilizationPct != null
        ? Number(month.utilizationPct)
        : null;

  const topTiers = [...tiers]
    .filter((t) => t && Number.isFinite(Number(t.utilizationPct)))
    .sort((a, b) => Number(b.utilizationPct || 0) - Number(a.utilizationPct || 0))
    .slice(0, 3);

  return h(
    "div",
    {
      "data-gateway-summary-bar": "true",
      "data-ccswitch-summary-bar": "true",
      "data-ccswitch-online": String(isLocalProxy),
      className: "sciauto-ccs-summary-bar",
    },
    h(
      "div",
      { className: "sciauto-ccs-summary-top" },
      h(
        "span",
        { className: "sciauto-ccs-status-pill" },
        h("span", { className: `sciauto-led ${problem ? "sciauto-led-warn" : hasModels ? "sciauto-led-ok" : "sciauto-led-idle"}` }),
        (!isLocalProxy || !filterProxy) && h("strong", null, statusText),
        isLocalProxy && filterProxy &&
          h("button",{type:"button","data-filter-proxy":"true","aria-pressed":filtered,
            onClick:filterProxy,className:"sciauto-proxy-filter"},filtered?"显示全部模型":"只看 "+PROXY_NAME),
        isLocalProxy && snap.stackEnabled && h("span", { className: "sciauto-ccs-mini-tag" }, "聚合模式"),
      ),
      (snap.today || snap.month) &&
        h(
          "span",
          {
            "data-ccswitch-spend-pill": "true",
            "data-sciauto-tip": (snap.today ? `今日 ${Number(today.requests || 0)} 次请求 · ${formatTokenCount(today.totalTokens) || "0"} tok · ` : "") + summary(false),
            className: "sciauto-ccs-spend-pill tabular-nums",
            style: {whiteSpace:"normal"},
          },
          summary(true),
        ),
    ),
    activeLimitPct !== null &&
      h(
        "div",
        {
          "data-ccswitch-budget-meter": "true",
          className: `sciauto-ccs-meter-row ${quotaToneClass(activeLimitPct)}`,
        },
        h(
          "span",
          { className: "sciauto-ccs-meter-label" },
          today.utilizationPct != null ? "日预算" : "月预算",
        ),
        h(
          "div",
          {
            className: "sciauto-ccs-meter-track",
            role: "progressbar",
            "aria-valuemin": 0,
            "aria-valuemax": 100,
            "aria-valuenow": Math.min(100, Math.round(activeLimitPct)),
          },
          h("div", { className: "sciauto-ccs-meter-fill", style: { width: `${Math.min(100, Math.max(2, activeLimitPct))}%` } }),
        ),
        h("code", { className: "sciauto-ccs-meter-val tabular-nums" }, `${activeLimitPct.toFixed(0)}%`),
      ),
    topTiers.length > 0 &&
      h(
        "div",
        { "data-ccswitch-quota-tiers-strip": "true", className: "sciauto-ccs-tiers-strip" },
        topTiers.map((tier) => {
          const pct = Math.min(100, Math.max(0, Number(tier.utilizationPct || 0)));
          const tone = quotaToneClass(pct, tier.state);
          const countdown = formatResetCountdown(tier.resetsAt);
          return h(
            "div",
            {
              key: tier.name || tier.label,
              "data-ccswitch-quota-mini": tier.name || tier.label,
              "data-quota-tone": tone,
              "data-sciauto-tip": `${tier.label}：已用 ${pct.toFixed(1)}%（剩余 ${(100 - pct).toFixed(1)}%）${countdown ? ` · ${countdown}后重置` : ""}`,
              className: `sciauto-ccs-tier-chip ${tone}`,
            },
            h(
              "div",
              { className: "sciauto-ccs-tier-chip-head" },
              h("span", { className: "truncate" }, shortenQuotaLabel(tier.label || tier.name)),
              h(
                "code",
                { className: "tabular-nums" },
                `${pct.toFixed(0)}%${countdown ? ` · ${countdown}` : ""}`,
              ),
            ),
            h(
              "div",
              { className: "sciauto-ccs-meter-track is-micro" },
              h("div", { className: "sciauto-ccs-meter-fill", style: { width: `${Math.max(2, pct)}%` } }),
            ),
          );
        }),
      ),
  );
}

export const CCSwitchComposerSummaryBar = GatewayComposerSummaryBar;

const providerBase = value => (value || "").trim().replace(/\/+$/, "");
// Match the gateway's model-ID boundary before it can omit a malformed manual entry.
const openAIId = /^(?:[A-Za-z0-9]|@(?=[A-Za-z0-9]))[A-Za-z0-9._:\[\]/@+-]{0,160}$/;
const standardId = /^[A-Za-z0-9][A-Za-z0-9._:\[\]/-]{0,160}$/;
const validModelId = (id, pattern) => pattern.test(id) && id.split("/").every(s=>s && s!=="." && s!=="..");

function keyLabel(reuseKey, protocol, baseUrl) {
  if (reuseKey) return "API Key（留空沿用该渠道的已保存密钥）";
  if (isOpenAI(protocol) && /^https?:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(?:\/|$)/i.test(baseUrl.trim()))
    return "API Key（本机服务无鉴权时可留空）";
  return "API Key（请输入当前服务的密钥）";
}

function manualModel(entry, protocol) {
  const parts = entry.split("=").map(s=>s.trim());
  const [slug,responseModel] = parts;
  if (!validModelId(slug, isOpenAI(protocol) ? openAIId : standardId)) return null;
  if (parts.length===1) return {slug,label:slug};
  if (parts.length!==2 || !isOpenAI(protocol) || !validModelId(responseModel,openAIId)) return null;
  return {slug,label:slug + " → " + responseModel,responseModel};
}

function manualModels(value, protocol) {
  const models = new Map();
  for (const entry of value.split(/[,;\n]+/).map(s=>s.trim()).filter(Boolean)) {
    const model = manualModel(entry,protocol);
    if (!model) return null;
    const previous = models.get(model.slug);
    if (previous && previous.responseModel !== model.responseModel) return null;
    models.set(model.slug,model);
  }
  return [...models.values()];
}

// Reject malformed entries before saving. A blank field is an explicit reset.
function usdInput(raw, fallback = null, allowZero = false) {
  const value = raw?.trim() ?? "";
  if (!value) return fallback;
  if (!/^(?:\d+\.?\d{0,4}|\.\d{1,4})$/.test(value)) return NaN;
  const n = Number(value);
  return Number.isFinite(n) && (allowZero || n > 0) ? n : NaN;
}

function budgetFields(daily, monthly, multiplier) {
  const limitDailyUsd = usdInput(daily);
  const limitMonthlyUsd = usdInput(monthly);
  const costMultiplier = usdInput(multiplier, 1, true);
  if (Number.isNaN(limitDailyUsd) || Number.isNaN(limitMonthlyUsd))
    return {error:"日、月预算须为正数，最多四位小数。留空可取消对应上限。"};
  if (Number.isNaN(costMultiplier))
    return {error:"计费倍率须为零或正数，最多四位小数。"};
  return {limitDailyUsd,limitMonthlyUsd,costMultiplier};
}

function providerPrices(draft) {
  // Omit untouched fields so a legacy provider or older host does not lose its rates.
  if (!draft.edited) return {};
  const inputPricePerM = usdInput(draft.inputPricePerM);
  const outputPricePerM = usdInput(draft.outputPricePerM);
  if (inputPricePerM === null && outputPricePerM === null) return {inputPricePerM,outputPricePerM};
  return inputPricePerM && outputPricePerM ? {inputPricePerM,outputPricePerM} : null;
}

function PriceEditor({draft, setDraft, disabled}) {
  function field(key, label) {
    const change = e => {
      const value = e.target.value;
      setDraft(previous=>({...previous, [key]:value, edited:true}));
    };
    return h("label", {className:"sciauto-provider-field"},
      h("span", null, label+"（USD / 百万 Token）"),
      h("input", {type:"text", inputMode:"decimal", className:"font-mono tabular-nums",
        "data-provider-input":key, value:draft[key] ?? "", disabled, onInput:change, onChange:change}));
  }
  return h("details", {className:"sciauto-disclosure"},
    h("summary", {className:"cursor-pointer font-medium"}, "高级计价（可选）"),
    h("div", {className:"sciauto-provider-form-grid"},
      field("inputPricePerM","输入单价"), field("outputPricePerM","输出单价")),
    h("p", {className:"sciauto-provider-subline"}, "单价适用于此渠道的全部模型。清空两项可移除自定义单价。"));
}

export function GatewayAndQuotaSettingsPanel(props) {
  return h(ProviderSettings,{...props,key:props.projectId || ""});
}

function ProviderSettings({
  request,
  projectId = "",
  writable = true,
  onCatalogChanged,
  onQuickSelectModel,
  catalogItems,
}) {
  const [statusData, setStatusData] = React.useState(null);
  const [quotaData, setQuotaData] = React.useState(null);
  const [loading, setLoading] = React.useState(false);
  const [busyKey, setBusyKey] = React.useState("");
  const [banner, setBanner] = React.useState(null);

  const [showUsage,setShowUsage] = React.useState(false);

  const [showChannelForm, setShowChannelForm] = React.useState(null);
  const [loadError, setLoadError] = React.useState("");
  const [syncNeeded,setSyncNeeded] = React.useState(false);
  const [removeId, setRemoveId] = React.useState("");
  const statusVersion = React.useRef(0);
  const returnProbe = React.useRef(null);
  const channelEditor = React.useRef(null);
  const [protocol, setProtocol] = React.useState(defaultProtocol);
  const harness = protocol === "deepseek_harness";
  const currentProtocol = PROVIDER_PROTOCOLS.find(([k])=>k===protocol);
  const [editId, setEditId] = React.useState("");
  const [name, setName] = React.useState("");
  const [baseUrl, setBaseUrl] = React.useState("");
  const [apiKey, setApiKey] = React.useState("");
  const [manualSlug, setManualSlug] = React.useState("");
  const [limitDailyUsd, setLimitDailyUsd] = React.useState("");
  const [limitMonthlyUsd, setLimitMonthlyUsd] = React.useState("");
  const [costMultiplier, setCostMultiplier] = React.useState("1.0");
  const budget = budgetFields(limitDailyUsd,limitMonthlyUsd,costMultiplier);
  const [priceDraft, setPriceDraft] = React.useState({});
  const prices = providerPrices(priceDraft);
  const [priority, setPriority] = React.useState("100");
  const [inFailoverQueue, setInFailoverQueue] = React.useState(true);
  const [probedModels, setProbedModels] = React.useState([]);
  const [selectedSlugs, setSelectedSlugs] = React.useState({});
  const probeVersion = React.useRef(0);
  // The provider and gateway forms share one writer, including before the next render.
  const operation = React.useRef("");
  const writing = !!busyKey && busyKey !== "probe";
  const editorLocked = !writable || writing;
  function beginOperation(key,keepBanner=false) {
    if ((!writable && key !== "refresh") || typeof request !== "function" || operation.current) return false;
    // Focus can precede the click that brought the window forward. The click wins.
    if (returnProbe.current) {
      returnProbe.current=null;
      ++statusVersion.current;
    }
    operation.current = key;
    setBusyKey(key);
    if (!keepBanner) setBanner(null);
    return true;
  }
  function finishOperation() {
    operation.current = "";
    setBusyKey("");
  }

  const loadStatus = React.useCallback(
    async (live = false, background = false) => {
      if (typeof request !== "function") return;
      const version = ++statusVersion.current;
      if (!background) {
        returnProbe.current=null;
        setLoading(true);
      }
      try {
        const provRes = await request("model-providers", {
          project: projectId || "", op: live ? "status_live" : "status", args: {},
        });
        if (version!==statusVersion.current) return;
        if (provRes?.ok===false || !Array.isArray(provRes?.customProviders)) throw Error("渠道列表不完整");
        setLoadError("");
        setStatusData(provRes);
        return provRes;
      } catch (err) {
        if (version===statusVersion.current) setLoadError(err?.message || "模型服务状态暂不可用");
      } finally {
        if (!background && version===statusVersion.current) setLoading(false);
      }
    },
    [request, projectId],
  );

  React.useLayoutEffect(() => {
    loadStatus(false);
    return ()=>{ returnProbe.current=null; ++statusVersion.current; };
  }, [loadStatus]);

  const cancelProbe = () => {
    probeVersion.current++;
    if (operation.current === "probe") finishOperation();
    setBanner(null);
  };

  const invalidateProbe = () => {
    cancelProbe();
    setProbedModels([]);
    setSelectedSlugs({});
  };

  const changeBase = (event) => {
    if (harness) return;
    const next = event.target.value;
    if (providerBase(next) !== providerBase(baseUrl)) {
      invalidateProbe();
      setApiKey("");
    }
    setBaseUrl(next);
  };

  const changeKey = (event) => {
    if (event.target.value !== apiKey) invalidateProbe();
    setApiKey(event.target.value);
  };

  const selectProtocol = (nextProto) => {
    if (nextProto === protocol || harness || editorLocked || !protocolOptions.some(p=>p.value===nextProto)) return;
    invalidateProbe();
    setApiKey("");
    setManualSlug("");
    setProtocol(nextProto);
  };

  function clearChannel() {
    invalidateProbe();
    setEditId("");
    setApiKey("");
    setName("");
    setProtocol(defaultProtocol);
    setBaseUrl("");
    setManualSlug("");
    setLimitDailyUsd("");
    setLimitMonthlyUsd("");
    setCostMultiplier("1.0");
    setPriceDraft({});
    setPriority("100");
    setInFailoverQueue(true);
    setShowChannelForm(false);
  }

  function editProvider(prov) {
    if (editId===prov.id && channelEditor.current) {
      channelEditor.current.focus?.();
      return;
    }
    setRemoveId("");
    invalidateProbe();
    setManualSlug("");
    setEditId(prov.id);
    setShowChannelForm(true);
    setProtocol(prov.protocol || defaultProtocol);
    setName(prov.name || "");
    setBaseUrl(prov.baseUrl || "");
    setApiKey("");
    setLimitDailyUsd(prov.limitDailyUsd != null ? String(prov.limitDailyUsd) : "");
    setLimitMonthlyUsd(prov.limitMonthlyUsd != null ? String(prov.limitMonthlyUsd) : "");
    setCostMultiplier(prov.costMultiplier != null ? String(prov.costMultiplier) : "1.0");
    setPriceDraft({inputPricePerM:String(prov.inputPricePerM ?? ""), outputPricePerM:String(prov.outputPricePerM ?? "")});
    setPriority(prov.priority != null ? String(prov.priority) : "100");
    setInFailoverQueue(prov.inFailoverQueue !== false);
    const list = Array.isArray(prov.models) ? prov.models : [];
    setProbedModels(list);
    const sel = {};
    list.forEach((m) => {
      sel[m.slug] = true;
    });
    setSelectedSlugs(sel);
  }

  React.useEffect(() => {
    if (!showUsage || !statusData) return;
    let active = true;
    request("lab-resources", {project:projectId || "default",op:"r12-quota-ledger",args:{}})
      .then(data=>{if (active) setQuotaData(data);})
      .catch(()=>{if (active) setQuotaData(null);});
    return ()=>{active=false;};
  }, [showUsage,statusData,request,projectId]);

  function syncCatalog() {
    return onCatalogChanged ? onCatalogChanged() : notifyModelsChanged();
  }

  async function syncProxy(probe) {
    try {
      if (await syncCatalog()===false) throw Error();
      if (probe && probe!==returnProbe.current) return;
      setSyncNeeded(false);
    } catch {
      if (probe && probe!==returnProbe.current) return;
      setSyncNeeded(true);
      throw Error();
    }
  }

  async function retrySync() {
    if (!beginOperation("sync")) return;
    try { await syncProxy(); }
    catch { setBanner({tone:"error",text:"模型列表未同步，请重试。"}); }
    finally { finishOperation(); }
  }

  async function refreshProxy({onReturn=false}={}) {
    let probe;
    if (onReturn) {
      if (operation.current || returnProbe.current) return;
      probe=returnProbe.current={};
    } else if (!beginOperation("refresh")) return;
    try {
      const data = await loadStatus(true,onReturn);
      if (probe && probe!==returnProbe.current) return;
      const snap=proxyView(data);
      if ((aggregationRequired(snap) && !snap.nativeCodex?.enabled) || (onReturn && !proxyReady(snap))) return;
      if (data && writable && !data.hostPairNotice) await syncProxy(probe);
    } catch {
      setBanner({tone:"error",text:"当前会话的模型列表未同步。"});
    } finally {
      if (!probe) finishOperation();
      else if (probe===returnProbe.current) returnProbe.current=null;
    }
  }

  async function saveProxy(args) {
    if (!beginOperation("ccs-save")) return false;
    const version=statusVersion.current;
    const native=Object.hasOwn(args,"nativeCodex");
    let saved=false;
    try {
      const result = await request("model-providers",{project:projectId || "",op:"configure_ccswitch",args});
      if (version!==statusVersion.current) return false;
      if (result?.ok!==true) throw Object.assign(Error(),{code:result?.code});
      let snap = proxyView(result);
      if (native && snap?.nativeCodex?.enabled!==args.nativeCodex) {
        setBanner({tone:"error",text:"未确认 Codex 官方接入设置，请重新读取状态。"});
        return false;
      }
      saved=true;
      if (native || snap?.localProxyStatus) {
        const field = statusData?.hostPairActive ? "hostGateway" : "gateway";
        setStatusData(prev=>({...prev,[field]:snap,ccSwitch:snap}));
      } else {
        const data=await loadStatus(true);
        if (!data || data.hostPairNotice) return true;
        snap=proxyView(data);
      }
      if (native || !aggregationRequired(snap)) await syncProxy();
      if (!native && proxyReady(snap)) setBanner({tone:"ok",proxySaved:true,text:args.reset?"已恢复自动检测。":"已保存连接设置。"});
    } catch (error) {
      setBanner({tone:"error",text:saved?"连接设置已保存，当前会话的模型列表未同步。":
        native?"未能保存 Codex 官方接入设置，请检查连接和配置权限。":proxySaveError(error?.code)});
    } finally { finishOperation(); }
    return saved;
  }

  async function useModel(id) {
    if (!beginOperation("choose")) return;
    try {
      if (await onQuickSelectModel(id)===false) throw Error();
    } catch {
      setBanner({tone:"error",text:"未确认切换，请检查模型目录或会话权限后重试。"});
    } finally { finishOperation(); }
  }

  const manual = manualModels(manualSlug, protocol);
  const formProblem = manual ? "" : isOpenAI(protocol)
    ? "请核对模型 ID 或「部署名=返回模型 ID」，每个部署名只能对应一个模型。"
    : "请填写有效的模型 ID，多个 ID 用逗号分隔。";

  const changeManual = e => {
    if (manualSlug === e.target.value) return;
    cancelProbe();
    // Probes merge typed IDs into the remote list. Keep other directory choices intact.
    if (manual?.length && probedModels.length) {
      const previous = new Set(manual.map(m=>m.slug));
      setProbedModels(list=>list.filter(m=>!previous.has(m.slug)));
    }
    setManualSlug(e.target.value);
  };

  const buildCandidateModels = (forProbe = false) => {
    const bySlug = new Map();
    for (const m of probedModels) {
      if ((!forProbe || (editId && m.responseModel)) && selectedSlugs[m.slug] !== false) bySlug.set(m.slug, m);
    }
    for (const m of manual || []) {
      if ((forProbe || selectedSlugs[m.slug] !== false) && (!bySlug.has(m.slug) || m.responseModel)) bySlug.set(m.slug, m);
    }
    return Array.from(bySlug.values());
  };

  const handleProbe = async () => {
    if (formProblem || !beginOperation("probe")) return;
    const version = ++probeVersion.current;
    try {
      const requested = buildCandidateModels(true);
      const res = await request("model-providers", {
        project: projectId || "",
        op: "probe",
        args: {
          ...(editId ? { id: editId } : {}),
          name: name.trim(),
          protocol,
          baseUrl: baseUrl.trim(),
          apiKey: apiKey.trim(),
          ...(requested.length ? { models: requested } : {}),
        },
      });
      if (version !== probeVersion.current) return;
      const list = res?.models;
      if (res?.ok===false || !Array.isArray(list) || !list.length || list.some(m=>!m?.slug))
        throw Error("未获取可用模型。请检查接口地址和密钥，或手动填写模型标识。");
      setProbedModels(list);
      const sel = {};
      const explicit = new Set(requested.map(m=>m.slug));
      list.forEach((m, idx) => {
        sel[m.slug] = explicit.size ? explicit.has(m.slug) : idx < 24;
      });
      setSelectedSlugs(sel);
      setBanner({
        tone: "ok",
        text: res.manualOnly ? "仅列出手动指定的模型，尚未验证密钥和模型可用性。"
          : `共 ${list.length} 个候选模型，尚未发送对话验证。请勾选需要保存的模型。`,
      });
    } catch (err) {
      if (version === probeVersion.current) setBanner({ tone: "error", text: err?.message || "探测直连模型渠道失败" });
    } finally {
      if (version === probeVersion.current) finishOperation();
    }
  };

  async function syncSavedChannel(savedProv) {
    try {
      if (await syncCatalog()===false) throw Error();
      const firstSlug = savedProv.models?.[0]?.slug;
      setBanner({
        tone: "ok",
        text: `已保存并启用渠道「${savedProv.name || "模型服务"}」。`,
        quickModelId:firstSlug ? `hub-${savedProv.id}--${firstSlug}` : "",
      });
    } catch {
      setBanner({tone:"error",text:"直连渠道已保存，模型列表未同步。",retryProvider:savedProv});
    }
  }

  async function retrySavedChannel(savedProv) {
    if (!beginOperation("sync",true)) return;
    try { await syncSavedChannel(savedProv); }
    finally { finishOperation(); }
  }

  const handleSaveProvider = async () => {
    if (formProblem || !prices || budget.error || !beginOperation("save")) return;
    try {
      const modelsPayload = buildCandidateModels();
      if (probedModels.length && !modelsPayload.length) throw Error("请至少勾选一个模型。");
      const parsedPrio = priority.trim() ? Number(priority) : 100;
      const res = await request("model-providers", {
        project: projectId || "",
        op: "save",
        args: {
          ...(editId ? { id: editId } : {}),
          name: name.trim() || currentProtocol?.[1] || "模型直连渠道",
          protocol,
          baseUrl: baseUrl.trim(),
          apiKey: apiKey.trim(),
          enabled: true,
          ...budget,
          ...prices,
          priority: Number.isFinite(parsedPrio) ? Math.round(parsedPrio) : 100,
          inFailoverQueue: !harness && Boolean(inFailoverQueue),
          models: modelsPayload,
        },
      });
      if (res?.ok!==true || !res.provider?.id || (editId && res.provider.id!==editId))
        throw Error("无法确认保存结果，已保留表单。请刷新渠道列表核对。");
      clearChannel();
      await loadStatus(false);
      await syncSavedChannel(res.provider);
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "保存模型直连渠道失败" });
    } finally {
      finishOperation();
    }
  };

  const handleToggleProvider = async (provId, nextEnabled) => {
    if (!beginOperation(`toggle:${provId}`)) return;
    try {
      await request("model-providers", {
        project: projectId || "",
        op: "toggle",
        args: { id: provId, enabled: nextEnabled },
      });
      await loadStatus(false);
      await syncCatalog();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "更新渠道启用状态失败" });
    } finally {
      finishOperation();
    }
  };

  const handleDeleteProvider = async (provId) => {
    if (!beginOperation(`delete:${provId}`)) return;
    try {
      const result = await request("model-providers", {
        project: projectId || "",
        op: "delete",
        args: { id: provId },
      });
      if (result?.ok!==true || result.deleted!==provId) throw Error("无法确认移除结果，请刷新渠道列表核对。");
      setStatusData(prev=>prev && {...prev,customProviders:prev.customProviders.filter(row=>row.id!==provId)});
      setRemoveId("");
      if (editId===provId) clearChannel();
      await loadStatus(false);
      await syncCatalog();
      setBanner({ tone: "ok", text: "已移除该模型渠道配置。" });
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "删除模型渠道失败" });
    } finally {
      finishOperation();
    }
  };

  const gwSnap = proxyView(statusData) || proxyView(quotaData) || {};
  const proxyRunning = proxyReady(gwSnap);
  const hasUsage = Boolean(gwSnap.today || gwSnap.month || gwSnap.quotaTiers?.length || gwSnap.providers?.length);
  const gwToday = gwSnap.today || {};
  const gwMonth = gwSnap.month || {};
  const gwProviders = Array.isArray(gwSnap.providers) ? gwSnap.providers : [];
  const gwTiers = Array.isArray(gwSnap.quotaTiers) ? gwSnap.quotaTiers : [];
  const gwByModel = Array.isArray(gwSnap.topModels)
    ? gwSnap.topModels
    : Array.isArray(gwSnap.byModel)
      ? gwSnap.byModel
      : [];
  const codexProt = gwSnap.codexQuotaProtection || null;
  const customProviders = Array.isArray(statusData?.customProviders) ? statusData.customProviders : [];
  const saved = customProviders.find(p => p.id === editId);
  const reuseKey = saved?.hasApiKey && saved.protocol === protocol && providerBase(saved.baseUrl) === providerBase(baseUrl);
  const stagePolicies = quotaData?.stagePolicies && typeof quotaData.stagePolicies === "object" ? quotaData.stagePolicies : null;
  const channelFormOpen = showChannelForm ?? (!catalogItems && !proxyRunning && customProviders.length===0 && !!statusData);
  React.useLayoutEffect(()=>{
    if (channelFormOpen && showChannelForm) channelEditor.current?.focus?.();
  },[channelFormOpen,showChannelForm,editId]);

  return h(
    "div",
    {
      "data-model-provider-panel": "true",
      "data-model-provider-manager": "true",
      "data-ccswitch-unified-settings": "true",
      className: "sciauto-provider-manager",
    },
    banner && (!banner.proxySaved || (proxyRunning && !missingAggregate(gwSnap,catalogItems || []))) &&
      h(
        "div",
        {
          role: banner.tone === "error" ? "alert" : "status",
          "data-provider-banner": banner.tone,
          className: `sciauto-provider-banner ${banner.tone === "error" ? "is-error" : "is-ok"}`,
        },
        h("span", null, banner.text),
        banner.retryProvider && writable && h("button",{
          type:"button","data-direct-retry-catalog":"true",disabled:!!busyKey,
          onClick:()=>retrySavedChannel(banner.retryProvider),className:"sciauto-provider-inline-cta",
        },"重试同步模型列表"),
        banner.quickModelId &&
          onQuickSelectModel && (!catalogItems || catalogItems.some(m=>m.id===banner.quickModelId)) &&
          h(
            "button",
            {
              type: "button",
              "data-quick-switch-saved-model": banner.quickModelId,
              disabled: !!busyKey,
              onClick: () => useModel(banner.quickModelId),
              className: "sciauto-provider-inline-cta",
            },
            "立即切换到此模型",
          ),
      ),

    loadError && h("div",{role:"alert",className:"sciauto-provider-banner is-error"},
      h("span",null,statusData?"显示上次读取的渠道。":"无法读取模型渠道。",loadError),
      h("button",{type:"button",className:"sciauto-provider-outline-btn",disabled:loading,
        onClick:()=>loadStatus(false)},"重新读取")),

    h(NativeCodexCard,{data:statusData,loading,failed:loadError,busy:!!busyKey,writable,
      retrySync:syncNeeded && retrySync,
      items:catalogItems || [],refresh:refreshProxy,save:saveProxy,choose:onQuickSelectModel && useModel}),
    h(LocalProxyCard,{data:statusData,loading,failed:loadError,busy:!!busyKey,writable,
      retrySync:syncNeeded && retrySync,initialSync:onCatalogChanged && retrySync,
      items:catalogItems || [],refresh:refreshProxy,save:saveProxy,choose:onQuickSelectModel && useModel}),

    h("details",{className:"sciauto-provider-usage",onToggle:e=>setShowUsage(e.currentTarget.open)},
      h("summary",null,statusData?.hostPairReadOnly?"选模策略":statusData?.hostPairActive?"宿主机用量与配额":"用量与配额"),
      !hasUsage && h("div",{className:"sciauto-provider-subline"},
        statusData?.hostPairReadOnly?"此配对仅允许使用授权模型。用量与配额请在宿主机查看。":"暂无用量记录。"),

    /* Block 2: Multi-Channel Budget Limits & Quota Matrix */
    hasUsage &&
      h(
        "section",
        { "data-ccswitch-quota-matrix": "true", className: "sciauto-provider-section" },
        h(
          "div",
          { className: "sciauto-provider-section-head" },
          h(
            "div",
            { className: "flex items-center gap-2" },
            h(GaugeMeterSvg, { className: "size-3.5 text-muted-foreground" }),
            h("strong", null, "费用与预算"),
          ),
          codexProt?.enabled &&
            h(
              "span",
              {
                "data-codex-quota-protection": "true",
                className: "sciauto-provider-chip",
              },
              `Codex 配额保护：5h ${codexProt.fiveHourThreshold ?? 95}% · 周 ${codexProt.weeklyThreshold ?? 98}%`,
            ),
        ),
        h(
          "div",
          { className: "sciauto-ccs-kpi-grid" },
          gwSnap.today && h(
            "div",
            { "data-ccswitch-kpi": "today", className: "sciauto-ccs-kpi-card" },
            h("span", { className: "sciauto-ccs-kpi-title" }, "今日流量与花费"),
            h(
              "strong",
              { className: "sciauto-ccs-kpi-value tabular-nums" },
              costWithLimit(gwToday),
            ),
            h(
              "span",
              { className: "sciauto-provider-subline tabular-nums" },
              `${Number(gwToday.requests || 0).toLocaleString()} 次 · ${formatTokenCount(gwToday.totalTokens) || "0"} tok（缓存 ${formatTokenCount(gwToday.cacheReadTokens) || "0"}）`,
            ),
          ),
          gwSnap.month && h(
            "div",
            { "data-ccswitch-kpi": "month", className: "sciauto-ccs-kpi-card" },
            h("span", { className: "sciauto-ccs-kpi-title" }, "本月累计花费"),
            h(
              "strong",
              { className: "sciauto-ccs-kpi-value tabular-nums" },
              costWithLimit(gwMonth),
            ),
            h(
              "span",
              { className: "sciauto-provider-subline tabular-nums" },
              `${Number(gwMonth.requests || 0).toLocaleString()} 次 · ${formatTokenCount(gwMonth.totalTokens) || "0"} tok`,
            ),
          ),
          h(
            "div",
            { "data-ccswitch-kpi": "safety", className: "sciauto-ccs-kpi-card" },
            h("span", { className: "sciauto-ccs-kpi-title" }, "模型访问与路由"),
            h(
              "strong",
              { className: "sciauto-ccs-kpi-value tabular-nums" },
              `拦截未授权外部中转 ${Number(quotaData?.a6apiBlockedCount || 0)} 次`,
            ),
            h(
              "span",
              { className: "sciauto-provider-subline" },
              quotaData?.balancedRecommendedModel
                ? `均衡推荐：${quotaData.balancedRecommendedModel}`
                : "聚合模型按所选渠道发送，失败时请核对渠道并重新选择。",
            ),
          ),
        ),

        gwTiers.length > 0 &&
          h(
            "div",
            { "data-ccswitch-tier-matrix": "true", className: "sciauto-ccs-tier-grid" },
            gwTiers.map((tier) => {
              const pct = Math.min(100, Math.max(0, Number(tier.utilizationPct || 0)));
              const rem = Math.max(0, Number(tier.remainingPct ?? 100 - pct));
              const tone = quotaToneClass(pct, tier.state);
              const countdown = formatResetCountdown(tier.resetsAt);
              return h(
                "div",
                {
                  key: tier.name || tier.label,
                  "data-quota-tier-card": tier.name || tier.label,
                  "data-quota-tone": tone,
                  className: `sciauto-ccs-tier-card ${tone}`,
                },
                h(
                  "div",
                  { className: "sciauto-ccs-tier-card-head" },
                  h("strong", { className: "truncate" }, tier.label || tier.name),
                  h(
                    "code",
                    { className: "tabular-nums" },
                    `已用 ${pct.toFixed(1)}% · 余 ${rem.toFixed(1)}%`,
                  ),
                ),
                h(
                  "div",
                  {
                    className: "sciauto-ccs-meter-track",
                    role: "progressbar",
                    "aria-label": tier.label || tier.name,
                    "aria-valuemin": 0,
                    "aria-valuemax": 100,
                    "aria-valuenow": Math.round(pct),
                  },
                  h("div", { className: "sciauto-ccs-meter-fill", style: { width: `${Math.max(2, pct)}%` } }),
                ),
                countdown &&
                  h(
                    "div",
                    { className: "sciauto-provider-subline" },
                    pct >= 100 ? `窗口已满 · ${countdown}后重置` : `${countdown}后重置窗口`,
                  ),
              );
            }),
          ),

        gwProviders.length > 0 &&
          h(
            "div",
            { "data-ccswitch-providers-table": "true", className: "sciauto-ccs-prov-list" },
            gwProviders
              .filter((p) => p.isCurrent || p.inActiveStack || p.inFailoverQueue || p.todayRequests > 0 || p.monthRequests > 0 ||
                p.todayReservedUsd > 0 || p.monthReservedUsd > 0)
              .slice(0, 12)
              .map((p) => {
                const utilPct =
                  p.dailyUtilizationPct != null
                    ? Number(p.dailyUtilizationPct)
                    : p.monthlyUtilizationPct != null
                      ? Number(p.monthlyUtilizationPct)
                      : null;
                const tone = quotaToneClass(utilPct, p.budgetState);
                return h(
                  "div",
                  {
                    key: `${p.appType}-${p.id}`,
                    "data-ccswitch-provider-row": p.id,
                    className: `sciauto-provider-saved-row ${tone}`,
                  },
                  h(
                    "div",
                    { className: "min-w-0 flex-1 space-y-1" },
                    h(
                      "div",
                      { className: "flex flex-wrap items-center gap-1.5" },
                      h(
                        "span",
                        {
                          className: `sciauto-led ${p.isCurrent || p.inActiveStack ? "sciauto-led-ok" : p.inFailoverQueue ? "sciauto-led-warn" : "sciauto-led-idle"}`,
                        },
                      ),
                      h("strong", { className: "truncate" }, p.name || p.id),
                      h("code", { className: "sciauto-provider-mono-tag" }, p.appType || "direct"),
                      Number.isFinite(Number(p.costMultiplier)) &&
                        h("code", { className: "sciauto-provider-mono-tag" }, `${Number(p.costMultiplier).toFixed(1)}×`),
                      (p.isCurrent || p.inActiveStack) &&
                        h("span", { className: "sciauto-provider-chip is-ok" }, "主用栈"),
                      !p.isCurrent && p.inFailoverQueue && h("span", { className: "sciauto-provider-chip" }, "容灾队列"),
                    ),
                    h(
                      "div",
                      { className: "sciauto-provider-subline tabular-nums" },
                      `今日 ${costView(p,"today").detail}${p.limitDailyUsd ? ` / 日限 ${formatUsd(p.limitDailyUsd)}` : ""} (${Number(p.todayRequests || 0)} 次) · 本月 ${costView(p,"month").detail}${p.limitMonthlyUsd ? ` / 月限 ${formatUsd(p.limitMonthlyUsd)}` : ""}`,
                    ),
                  ),
                  utilPct !== null &&
                    h(
                      "div",
                      { className: `sciauto-ccs-inline-meter ${tone}` },
                      h(
                        "div",
                        { className: "sciauto-ccs-meter-track" },
                        h("div", { className: "sciauto-ccs-meter-fill", style: { width: `${Math.min(100, Math.max(2, utilPct))}%` } }),
                      ),
                      h("code", { className: "tabular-nums" }, `${utilPct.toFixed(0)}%`),
                    ),
                );
              }),
          ),
      ),

    /* Block 3: Per-Model 30-Day Ledger & Stage Routing Policies */
    (gwByModel.length > 0 || stagePolicies) &&
      h(
        "section",
        { "data-ccswitch-model-ledger": "true", className: "sciauto-provider-section" },
        h(
          "div",
          { className: "sciauto-provider-section-head" },
          h("strong", null, "近 30 天分模型消费明细与科研阶段选模策略"),
        ),
        gwByModel.length > 0 &&
          h(
            "div",
            { className: "sciauto-ccs-model-table" },
            gwByModel.slice(0, 10).map((row) =>
              h(
                "div",
                { key: JSON.stringify([row.appType,row.providerId,row.model]), "data-ccswitch-model-usage": row.model,
                  className: "sciauto-ccs-model-usage-row", style:{flexWrap:"wrap"} },
                h(
                  "div",
                  { className: "min-w-0 flex-1 truncate" },
                  h("code", { className: "font-mono font-semibold text-foreground" }, row.model),
                  row.providerName &&
                    h("span", { className: "ml-1.5 text-muted-foreground" }, `· ${row.providerName}`),
                ),
                h(
                  "code",
                  { className: "font-mono text-[11px] text-muted-foreground tabular-nums", style:{whiteSpace:"normal"} },
                  `今日 ${costView(row,"today").detail} (${formatTokenCount(row.todayTokens) || "0"}) · 本月 ${costView(row,"month").detail} (${formatTokenCount(row.monthTokens) || "0"})`,
                ),
              ),
            ),
          ),
        stagePolicies &&
          h(
            "details",
            { "data-stage-routing-policies": "true", className: "sciauto-disclosure" },
            h("summary", { className: "cursor-pointer font-medium" }, "查看科研四阶段自动选模优先级"),
            h(
              "div",
              { className: "mt-2 space-y-1.5" },
              Object.entries(stagePolicies).map(([stageKey, pol]) =>
                h(
                  "div",
                  { key: stageKey, className: "sciauto-ccs-model-usage-row" },
                  h("span", { className: "font-medium" }, STAGE_LABELS[stageKey] || stageKey),
                  h(
                    "code",
                    { className: "truncate font-mono text-[11px] text-muted-foreground" },
                    `${(pol.prefer || []).slice(0, 3).join(" / ")}${pol.allowDowngrade === false ? "（严禁降级）" : ""}`,
                  ),
                ),
              ),
            ),
          ),
      ),

    ),

    /* Direct model channels */
    h(
      "section",
      { "data-ccswitch-fallback-section": "true", className: "sciauto-provider-section" },
      h(
        "div",
        { className: "sciauto-provider-section-head" },
        h(
          "div",
          { className: "flex flex-wrap items-center gap-2" },
          h(ServerNodeSvg, { className: "size-3.5 text-muted-foreground" }),
          h("strong", null, `直连渠道 (${statusData ? customProviders.length : "—"})`),
          h("span", { className: "sciauto-provider-subline" }, "内置多渠道网关 · 云端 API 或本机 Ollama"),
        ),
        writable &&
          h(
            "button",
            {
              type: "button",
              "data-toggle-fallback-drawer": "true",
              onClick: () => {
                if (editId) clearChannel();
                else setShowChannelForm(!channelFormOpen);
              },
              disabled:writing,
              "aria-expanded":channelFormOpen,
              className: "sciauto-provider-outline-btn",
            },
            channelFormOpen ? (editId?"取消编辑":"收起渠道表单") : "新增直连渠道",
          ),
      ),

      customProviders.length > 0 &&
        h(
          "div",
          { className: "sciauto-provider-saved-list" },
          customProviders.map((prov) =>
            h(
              "div",
              { key: prov.id, "data-saved-provider": prov.id, className: "sciauto-provider-saved-row",style:{flexWrap:"wrap"} },
              h(
                "button",
                { type:"button",disabled:editorLocked,
                  "aria-label":"编辑模型渠道 "+(prov.name || prov.id),"aria-expanded":editId===prov.id,
                  onClick:()=>editProvider(prov),className:"min-w-0 flex-1 space-y-1 text-left",style:{flexBasis:"13rem"} },
                h(
                  "span",
                  { className: "flex flex-wrap items-center gap-1.5" },
                  h("span", { className: `sciauto-led ${prov.enabled ? "sciauto-led-ok" : "sciauto-led-idle"}` }),
                  h("strong", { className: "truncate" }, prov.name || prov.id),
                  h("code", { className: "sciauto-provider-mono-tag" }, prov.protocolLabel || prov.protocol),
                  prov.limitDailyUsd != null &&
                    h("code", { className: "sciauto-provider-mono-tag tabular-nums" }, `日限 ${formatUsd(prov.limitDailyUsd)}`),
                  prov.limitMonthlyUsd != null &&
                    h("code", { className: "sciauto-provider-mono-tag tabular-nums" }, `月限 ${formatUsd(prov.limitMonthlyUsd)}`),
                  prov.inFailoverQueue && h("span", { className: "sciauto-provider-chip" }, `优先级 ${prov.priority ?? 100}`),
                  (prov.apiKeyMasked || prov.maskedKey) &&
                    h(
                      "code",
                      { "data-masked-api-key": "true", className: "sciauto-provider-mono-tag" },
                      prov.apiKeyMasked || prov.maskedKey,
                    ),
                ),
                h(
                  "span",
                  { className: "sciauto-provider-subline block truncate" },
                  `${prov.baseUrl} · ${(prov.models || []).length} 个模型`,
                ),
              ),
              h(
                "div",
                { className: "flex flex-wrap items-center gap-1.5" },
                removeId===prov.id ? h(React.Fragment,null,
                  h("button",{type:"button",className:"sciauto-provider-ghost-btn",disabled:!!busyKey,
                    onClick:()=>setRemoveId("")},"取消移除"),
                  h("button",{type:"button",className:"sciauto-provider-danger-btn",disabled:!writable || !!busyKey,
                    onClick:()=>handleDeleteProvider(prov.id)},"确认移除"))
                : h(React.Fragment,null,
                h(
                  "button",
                  {
                    type: "button",
                    "data-toggle-provider": prov.id,
                    disabled: !writable || !!busyKey,
                    onClick: () => handleToggleProvider(prov.id, !prov.enabled),
                    className: "sciauto-provider-outline-btn",
                  },
                  prov.enabled ? "停用" : "启用",
                ),
                h(
                  "button",
                  {
                    type: "button",
                    "data-edit-provider": prov.id,
                    disabled: editorLocked,
                    onClick: () => editProvider(prov),
                    className: "sciauto-provider-ghost-btn",
                  },
                  "编辑",
                ),
                h(
                  "button",
                  {
                    type: "button",
                    "data-delete-provider": prov.id,
                    disabled: !writable || !!busyKey,
                    onClick: () => setRemoveId(prov.id),
                    className: "sciauto-provider-danger-btn",
                  },
                  "移除",
                )),
              ),
            ),
          ),
        ),

      channelFormOpen &&
        h(
          "div",
          { "data-fallback-provider-form": "true", className: "space-y-2.5 pt-1" },
          harness && h("div", {className:"sciauto-provider-subline"},
            "已有 DeepSeek Harness 渠道由宿主机运行和保存专用密钥，不参与自动故障转移。"),
          h(
            "div",
            { className: "sciauto-provider-form-grid" },
            h(
              "label",
              { className: "sciauto-provider-field" },
              h("span", null, "渠道名称"),
              h("input", {
                type: "text",
                "data-provider-input": "name",ref:channelEditor,
                disabled: editorLocked,
                value: name,
                placeholder: "便于辨认的名称（可选）",
                onInput: (e) => setName(e.target.value),
                onChange: (e) => setName(e.target.value),
              }),
            ),
            !harness && h("div", {className:"sciauto-provider-field"},
              h("span", null, "接口协议"),
              h(StudioSelect, {
                "aria-label":"接口协议", "data-provider-input":"protocol",
                value:protocol, options:protocolOptions, disabled:editorLocked,
                onChange:e=>selectProtocol(e.target.value),
              }),
            ),
            h(
              "label",
              { className: "sciauto-provider-field" },
              h("span", null, "服务地址（Base URL）"),
              h("input", {
                type: "url",
                "data-provider-input": "baseUrl",
                disabled: editorLocked || harness,
                value: baseUrl,
                placeholder: currentProtocol?.[2],
                onInput: changeBase,
                onChange: changeBase,
                className: "font-mono",
              }),
            ),
            protocol !== "ollama" &&
              h(
                "label",
                { className: "sciauto-provider-field" },
                h("span", null, keyLabel(reuseKey, protocol, baseUrl)),
                h("input", {
                  type: "password",
                  autoComplete: "off",
                  "data-provider-input": "apiKey",
                  disabled: editorLocked,
                  value: apiKey,
                  placeholder: "当前服务的 API Key",
                  onInput: changeKey,
                  onChange: changeKey,
                  className: "font-mono",
                }),
              ),
            h(
              "label",
              { className: "sciauto-provider-field" },
              h("span", null, isOpenAI(protocol) ? "模型 ID 或部署名（可选，逗号分隔）" : "模型 ID（可选，逗号分隔）"),
              h("input", {
                type: "text",
                "data-provider-input": "manualModels",
                disabled: editorLocked,
                value: manualSlug,
                placeholder: "留空可从服务目录选择",
                onInput: changeManual,
                onChange: changeManual,
                className: "font-mono",
              }),
              isOpenAI(protocol) && h("span", {className:"sciauto-provider-subline"},
                "服务返回的模型 ID 不同时，填写「部署名=返回模型 ID」。"),
              formProblem && h("span", {role:"status", className:"sciauto-provider-subline"}, formProblem),
            ),
            h(
              "label",
              { className: "sciauto-provider-field" },
              h("span", null, "日预算上限 USD（可选）"),
              h("input", {
                type: "text",
                inputMode: "decimal",
                "data-provider-input": "limitDailyUsd",
                disabled: editorLocked,
                value: limitDailyUsd,
                placeholder: "如 15.00（留空不限）",
                onInput: (e) => setLimitDailyUsd(e.target.value),
                onChange: (e) => setLimitDailyUsd(e.target.value),
                className: "font-mono tabular-nums",
              }),
            ),
            h(
              "label",
              { className: "sciauto-provider-field" },
              h("span", null, "月预算上限 USD（可选）"),
              h("input", {
                type: "text",
                inputMode: "decimal",
                "data-provider-input": "limitMonthlyUsd",
                disabled: editorLocked,
                value: limitMonthlyUsd,
                placeholder: "如 200.00（留空不限）",
                onInput: (e) => setLimitMonthlyUsd(e.target.value),
                onChange: (e) => setLimitMonthlyUsd(e.target.value),
                className: "font-mono tabular-nums",
              }),
            ),
            h(
              "label",
              { className: "sciauto-provider-field" },
              h("span", null, harness ? "计费倍率" : "计费倍率 / 容灾优先级（越小越优先）"),
              h(
                "div",
                { className: "flex items-center gap-2" },
                h("input", {
                  type: "text",
                  inputMode: "decimal",
                  "aria-label": "渠道计费倍率",
                  "data-provider-input": "costMultiplier",
                  disabled: editorLocked,
                  value: costMultiplier,
                  placeholder: "1.0",
                  onInput: (e) => setCostMultiplier(e.target.value),
                  onChange: (e) => setCostMultiplier(e.target.value),
                  className: "min-w-0 flex-1 font-mono tabular-nums",
                }),
                !harness && h("input", {
                  type: "number",
                  step: "1",
                  "aria-label": "故障转移优先级",
                  "data-provider-input": "priority",
                  disabled: editorLocked,
                  value: priority,
                  placeholder: "100",
                  onInput: (e) => setPriority(e.target.value),
                  onChange: (e) => setPriority(e.target.value),
                  className: "min-w-0 flex-1 font-mono tabular-nums",
                }),
              ),
            ),
            !harness && h(
              "label",
              { className: "sciauto-provider-field justify-end" },
              h(
                "span",
                { className: "inline-flex items-center gap-2 pt-3 cursor-pointer" },
                h("input", {
                  type: "checkbox",
                  "data-provider-input": "inFailoverQueue",
                  disabled: editorLocked,
                  checked: inFailoverQueue,
                  onChange: (e) => setInFailoverQueue(Boolean(e.target.checked)),
                }),
                h("span", null, "加入自动故障转移与超预算接管队列"),
              ),
            ),
          ),
          budget.error && h("p", {role:"alert", className:"sciauto-provider-subline"}, budget.error),
          h(PriceEditor, {draft:priceDraft, setDraft:setPriceDraft, disabled:editorLocked}),
          !prices && h("p", {role:"alert", className:"sciauto-provider-subline"},
            "输入和输出单价须同时填写正数，最多四位小数。也可同时留空。"),
          h("p", {className:"sciauto-provider-subline"},
            "启用本地预算后，价格未知、费用无法估算或扣除在途预留后余额不足时，会暂停此渠道的请求。实际费用以服务商账单为准。"),
          probedModels.length > 0 &&
            h(
              "div",
              { "data-probed-models-list": "true", className: "sciauto-provider-probed-box" },
              h(
                "div",
                { className: "sciauto-provider-probed-head" },
                h("span", null, `候选模型 (${probedModels.length})`),
                h(
                  "button",
                  {
                    type: "button",
                    disabled: editorLocked,
                    onClick: () => {
                      const allChecked = probedModels.every((m) => selectedSlugs[m.slug] !== false);
                      const next = {};
                      probedModels.forEach((m) => {
                        next[m.slug] = !allChecked;
                      });
                      setSelectedSlugs(next);
                    },
                    className: "sciauto-provider-ghost-btn",
                  },
                  "全选 / 反选",
                ),
              ),
              h(
                "div",
                { className: "sciauto-provider-probed-grid" },
                probedModels.map((m) => {
                  const checked = selectedSlugs[m.slug] !== false;
                  const winText = formatTokenCount(m.contextWindow);
                  return h(
                    "label",
                    { key: m.slug, className: "sciauto-provider-model-check" },
                    h("input", {
                      type: "checkbox",
                      "data-provider-model": m.slug,
                      checked,
                      disabled: editorLocked,
                      onChange: (e) => setSelectedSlugs((prev) => ({ ...prev, [m.slug]: Boolean(e.target.checked) })),
                    }),
                    h("span", { className: "truncate" }, m.label || m.slug),
                    winText && h("code", { className: "sciauto-provider-mono-tag" }, winText),
                  );
                }),
              ),
            ),
          h(
            "div",
            { className: "sciauto-provider-actions" },
            h(
              "button",
              {
                type: "button",
                "data-provider-action": "probe",
                disabled: !writable || !protocol || !baseUrl.trim() || !!formProblem || !!busyKey,
                onClick: handleProbe,
                className: "sciauto-provider-outline-btn",
              },
              busyKey === "probe" ? "正在探测…" : "探测可用模型",
            ),
            h(
              "button",
              {
                type: "button",
                "data-provider-action": "save",
                disabled: !writable || !protocol || !baseUrl.trim() || !!formProblem || !prices || !!budget.error || !!busyKey ||
                  (probedModels.length>0 && !buildCandidateModels().length),
                onClick: handleSaveProvider,
                className: "sciauto-provider-primary-btn",
              },
              busyKey === "save" ? "正在保存…" : "保存并启用",
            ),
          ),
        ),
    ),
  );
}

export const CCSwitchAndModelSettingsPanel = GatewayAndQuotaSettingsPanel;
export const ModelProviderManagerPanel = GatewayAndQuotaSettingsPanel;

export function ModelProviderConnectModal({
  open,
  anchorEl,
  request,
  projectId = "",
  writable = true,
  onClose,
  catalogItems,
  onCatalogChanged,
  onQuickSelectModel,
}) {
  React.useEffect(() => {
    if (!open || typeof document === "undefined") return;
    const onKey = (ev) => {
      if (ev.key === "Escape") {
        ev.stopPropagation?.();
        onClose?.();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const modalNode = h(
    "div",
    {
      role: "dialog",
      "aria-modal": "true",
      "aria-label": "模型网关与流量配额管理",
      "data-model-provider-modal": "true",
      onClick: (ev) => {
        if (ev.target === ev.currentTarget) onClose?.();
      },
      className: "sciauto-provider-modal-backdrop",
    },
    h(
      "div",
      { className: "sciauto-provider-modal-card" },
      h(
        "div",
        { className: "sciauto-provider-modal-header" },
        h(
          "div",
          { className: "space-y-0.5" },
          h("h2", { className: "sciauto-provider-modal-title" }, "模型网关、流量预算与渠道管理"),
          h(
            "p",
            { className: "sciauto-provider-modal-sub" },
            "使用聚合网关中的模型，或填写接口地址直连云端和本机服务。",
          ),
        ),
        h(
          "button",
          {
            type: "button",
            "aria-label": "关闭模型网关管理窗口",
            "data-close-provider-modal": "true",
            "data-sciauto-tip": "关闭窗口 (Esc)",
            onClick: onClose,
            className: "sciauto-provider-close-btn",
          },
          h(CloseXSvg, { className: "size-3.5" }) || "×",
        ),
      ),
      h(
        "div",
        { className: "sciauto-provider-modal-body" },
        h(GatewayAndQuotaSettingsPanel, {
          request,
          projectId,
          writable,
          catalogItems,
          onCatalogChanged,
          onQuickSelectModel: onQuickSelectModel && (async modelId => {
            const selected=await onQuickSelectModel(modelId);
            if (selected!==false) onClose?.();
            return selected;
          }),
        }),
      ),
    ),
  );

  return maybeBodyPortal(modalNode, anchorEl);
}

function modelName(m) {
  if (isOfficialModel(m)) return officialName(m);
  return String(m.label || m.id).replace(/（[^（）]+）$/, "").trim() || m.id;
}

function duplicateNames(items) {
  const seen=new Set(), repeated=new Set();
  for (const model of items) {
    const name=modelName(model);
    if (seen.has(name)) repeated.add(name);
    seen.add(name);
  }
  return repeated;
}

export function StudioModelPicker({
  items = [],
  capabilities = null,
  recommendations = null,
  gateway: gatewayProp = null,
  ccSwitch: ccSwitchProp = null,
  activeModelId = "",
  activeLabel = "",
  routingStage = "locked",
  writable = true,
  disabled = false,
  projectId = "",
  request,
  onChooseModel,
  onChooseStage,
  onReloadModels,
  onManageModels,
  onOpenExternalChange,
}) {
  const [open, setOpen] = React.useState(false);
  const [connectOpen, setConnectOpen] = React.useState(false);
  const [search, setSearch] = React.useState("");
  const [proxyOnly, setProxyOnly] = React.useState(false);
  const [panelStyle, setPanelStyle] = React.useState(null);
  const suppliedGateway = gatewayProp || ccSwitchProp;
  const {data:liveProviderSnap,refreshing,problem,syncFailed,refresh}=usePickerGateway({request,projectId,open,suppliedGateway,onReloadModels,onManageModels,items:Array.isArray(items)?items:[]});
  const anchorRef = React.useRef(null);
  const triggerRef = React.useRef(null);
  const popoverRef = React.useRef(null);
  const searchRef = React.useRef(null);

  const snapshot=proxyView(liveProviderSnap) || suppliedGateway;
  const available = sessionModels(items,snapshot,suppliedGateway);
  const safeItems = problem || (open && request && !snapshot) ? available.filter(m=>!isNativeModel(m)) : available;
  const activeItem = safeItems.find((m) => m.id === activeModelId) || null;
  const modelLabel=isNativeModel({id:activeModelId})
    ? officialName(activeItem || {id:activeModelId}) : activeItem?.label || activeLabel;
  const displayLabel = activeModelId
    ? modelLabel || displayModelId(activeModelId)
    : safeItems.length ? "选择模型" : "连接模型";
  const activeGroup = activeItem ? classifyModelGroup(activeItem) : null;
  const activeDetail = activeModelId && activeModelId!==displayLabel ? displayLabel+" · "+displayModelId(activeModelId) : displayLabel;

  const updatePosition = React.useCallback(() => {
    const trig = triggerRef.current;
    if (!trig || typeof trig.getBoundingClientRect !== "function" || typeof window === "undefined") {
      setPanelStyle(null);
      return;
    }
    const rect = trig.getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) {
      setPanelStyle(null);
      return;
    }
    const vw = Number(window.innerWidth) || 1440;
    const vh = Number(window.innerHeight) || 900;
    const desiredW = Math.min(372, vw - 16);
    const left = Math.max(8, Math.min(rect.left, vw - desiredW - 8));
    const spaceAbove = rect.top - 12;
    const spaceBelow = vh - rect.bottom - 12;
    const openUp = spaceAbove >= 280 || spaceAbove >= spaceBelow;
    if (openUp) {
      setPanelStyle({
        position: "fixed",
        left: `${Math.round(left)}px`,
        bottom: `${Math.round(vh - rect.top + 6)}px`,
        width: `${Math.round(desiredW)}px`,
        maxHeight: `${Math.max(240, Math.min(470, Math.floor(spaceAbove)))}px`,
        zIndex: 9985,
      });
    } else {
      setPanelStyle({
        position: "fixed",
        left: `${Math.round(left)}px`,
        top: `${Math.round(rect.bottom + 6)}px`,
        width: `${Math.round(desiredW)}px`,
        maxHeight: `${Math.max(240, Math.min(470, Math.floor(spaceBelow)))}px`,
        zIndex: 9985,
      });
    }
  }, []);

  React.useEffect(() => {
    if (!open) return;
    updatePosition();
    const timer = setTimeout(() => searchRef.current?.focus?.(), 10);
    if (typeof document === "undefined") return () => clearTimeout(timer);
    const onDown = (ev) => {
      if (connectOpen) return;
      const t = ev.target;
      if (anchorRef.current?.contains?.(t) || popoverRef.current?.contains?.(t)) return;
      setOpen(false);
    };
    const onKey = (ev) => {
      if (connectOpen) return;
      if (ev.key === "Escape") setOpen(false);
    };
    const onReflow = () => updatePosition();
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    if (typeof window !== "undefined") {
      window.addEventListener("resize", onReflow);
      window.addEventListener("scroll", onReflow, true);
    }
    return () => {
      clearTimeout(timer);
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
      if (typeof window !== "undefined") {
        window.removeEventListener("resize", onReflow);
        window.removeEventListener("scroll", onReflow, true);
      }
    };
  }, [open, connectOpen, updatePosition]);

  const toggleOpen = () => {
    if (disabled) return;
    const next = !open;
    setOpen(next);
    onOpenExternalChange?.(next);
    if (next) {
      setSearch("");
      setProxyOnly(false);
    }
  };

  const emptyReason=!refreshing && writable && !liveProviderSnap?.hostPairReadOnly && emptyCatalogReason(snapshot);
  const effectiveGateway = !problem && !refreshing && snapshot;
  const official=writable && !liveProviderSnap?.hostPairReadOnly && codexOfficial(effectiveGateway);
  const native=canManageNative(liveProviderSnap,effectiveGateway,writable);
  const nativeIssue=native && nativeProblem(effectiveGateway);
  const selectableProxy = proxyReady(effectiveGateway);
  const disconnected = problem || nativeIssue || (effectiveGateway && !selectableProxy &&
    !nativeRows(effectiveGateway).length && proxyProblem(effectiveGateway,safeItems.length));
  const choicesLocked = Boolean(disabled || !writable || refreshing || syncFailed);
  React.useEffect(()=>{
    if (disconnected) {
      setProxyOnly(false);
      setSearch(value=>value===PROXY_NAME ? "" : value);
    }
  },[disconnected]);
  const proxyIds = new Set(selectableProxy ? effectiveGateway.localProxyModels?.map(row=>row.id) : []);
  const gwProviders = Array.isArray(effectiveGateway?.providers) ? effectiveGateway.providers : [];

  const q = search.trim().toLowerCase();
  const proxyKeyword = PROXY_KEYWORDS.some(s=>s.toLowerCase()===q);
  const visibleItems = open ? safeItems : [];
  const canFilter = visibleItems.some(m=>proxyIds.has(m.id));
  const scoped = (canFilter && proxyOnly) || proxyKeyword;
  const repeated = duplicateNames(visibleItems);
  const filtered = visibleItems.filter((m) => {
    if (scoped && !proxyIds.has(m.id)) return false;
    if (!q || proxyKeyword) return true;
    const grp = classifyModelGroup(m);
    return [m.id, m.label, m.description, grp.label].some((v) => String(v || "").toLowerCase().includes(q));
  });

  const grouped = [];
  const groupIndex = new Map();
  for (const m of filtered) {
    const grp = classifyModelGroup(m);
    if (!groupIndex.has(grp.key)) {
      const bucket = { ...grp, rows: [] };
      groupIndex.set(grp.key, bucket);
      grouped.push(bucket);
    }
    groupIndex.get(grp.key).rows.push(m);
  }

  const balancedTarget = safeItems.find(item => !isNativeModel(item) && item.id === recommendations?.balanced?.model);
  const popoverNode =
    open &&
    h(
      "div",
      {
        ref: popoverRef,
        role: "menu",
        "aria-label": "选择模型",
        "data-composer-popover": "model",
        "data-studio-model-popover": "true",
        style: panelStyle || undefined,
        className: `sciauto-studio-model-popover ${panelStyle ? "is-portaled" : ""}`.trim(),
      },
      official && !safeItems.some(item=>isOfficialModel(item) && !isNativeModel(item)) && h(OfficialStatus,{official}),
      nativeIssue && h("div",{role:"status",className:"sciauto-provider-banner"},NATIVE_LABEL+" · "+nativeIssue),
      emptyReason && h("div",{role:"alert",className:"sciauto-provider-banner is-error"},emptyReason),
      problem && h("div",{role:"alert",className:"sciauto-provider-banner is-error"},problem),
      refreshing && h("div",{role:"status",className:"sciauto-ccs-summary-bar"},"检测中…"),
      effectiveGateway &&
        h(GatewayComposerSummaryBar, {
          gateway: effectiveGateway,
          hostPairActive: Boolean(liveProviderSnap?.hostPairActive),
          filtered: scoped,
          filterProxy: canFilter && (()=>{
            if (proxyKeyword) setSearch("");
            setProxyOnly(!scoped);
          }),
          modelCount: safeItems.length,
        }),

      h(
        "div",
        { className: "sciauto-studio-model-head" },
        h(
          "div",
          { className: "sciauto-studio-model-search" },
          h(SearchLensSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
          h("input", {
            ref: searchRef,
            type: "search",
            "aria-label": "搜索模型",
            "data-model-picker-search": "true",
            value: search,
            placeholder: scoped ? `搜索 ${PROXY_NAME} 模型名称或 ID…` : "搜索已接入渠道、模型名称或 ID…",
            onInput: (e) => setSearch(e.target.value),
            onChange: (e) => setSearch(e.target.value),
          }),
        ),
        onChooseStage &&
          safeItems.length > 0 &&
          h(
            "div",
            { role: "group", "aria-label": "选模策略", className: "sciauto-studio-stage-toggle" },
            h(
              "button",
              {
                type: "button",
                "data-stage-choice": "locked",
                "data-active": String(!!activeItem && (routingStage || "locked") === "locked"),
                disabled: !activeItem,
                title: "锁定所选型号，直连渠道不可用时停止发送",
                onClick: () => activeItem && onChooseStage("locked"),
                className: "sciauto-studio-stage-btn",
              },
              "锁定型号",
            ),
            h(
              "button",
              {
                type: "button",
                "data-stage-choice": "balanced",
                "data-active": String(routingStage === "balanced"),
                disabled: !balancedTarget,
                title: "按阶段推荐模型，额度不足时允许使用可用的备用渠道",
                onClick: () => {
                  if (!balancedTarget) return;
                  onChooseStage("balanced");
                  setOpen(false);
                },
              },
              "阶段均衡",
            ),
          ),
      ),

      h(
        "div",
        { className: "sciauto-studio-model-list" },
        grouped.length > 0
          ? grouped.map((grp) =>
              h(
                "div",
                { key: grp.key, "data-model-group": grp.key, className: "sciauto-studio-model-group" },
                h(
                  "div",
                  { className: "sciauto-studio-model-group-title" },
                  h("span", { className: "sciauto-studio-vendor-badge" }, grp.badge),
                  h("span", null, grp.label,grp.note && h("small",{className:"block sciauto-provider-subline"},grp.note)),
                ),
                grp.rows.map((m) => {
                  const isSelected = m.id === activeModelId;
                  const cap = capabilities?.[m.id];
                  const supportsEff = effortForModel({...m, ...cap}).levels.length > 0;
                  const winBadge = formatTokenCount(m.window || m.contextWindow);
                  const provMeta = matchProviderMeta(m, gwProviders);
                  const multText =
                    provMeta && Number.isFinite(Number(provMeta.costMultiplier))
                      ? `${Number(provMeta.costMultiplier).toFixed(1)}×`
                      : "";
                  const cleanName = modelName(m);
                  const showId = repeated.has(cleanName) && cleanName !== m.id;
                  return h(
                    "button",
                    {
                      key: m.id,
                      type: "button",
                      role: "menuitemradio",
                      "aria-checked": isSelected,
                      "data-active": String(isSelected),
                      "data-model-choice": m.id,
                      "data-model-option": m.id,
                      "data-sciauto-tip": displayModelId(m.id),
                      disabled: choicesLocked,
                      onClick: async () => {
                        if (!choicesLocked && await onChooseModel?.(m.id)!==false) setOpen(false);
                      },
                      className: "sciauto-studio-model-row",
                    },
                    h(
                      "div",
                      { className: "sciauto-studio-model-row-main" },
                      h("span", { className: "sciauto-studio-model-name truncate" },
                        cleanName===m.id ? compactModelId(m.id) : cleanName,
                        showId && h("small",{className:"block truncate sciauto-provider-subline"},compactModelId(displayModelId(m.id)))),
                    ),
                    h(
                      "div",
                      { className: "sciauto-studio-model-row-badges" },
                      provMeta?.inFailoverQueue && !provMeta?.isCurrent && h("span", { className: "sciauto-studio-cap-tag" }, "容灾"),
                      multText && h("code", { className: "sciauto-studio-win-tag tabular-nums" }, multText),
                      supportsEff && h("span", { className: "sciauto-studio-cap-tag" }, "推理"),
                      winBadge && h("code", { className: "sciauto-studio-win-tag" }, winBadge),
                      isSelected && h(CheckSvg, { className: "size-3.5 shrink-0" }),
                    ),
                  );
                }),
              ),
            )
          : h(
              "div",
              { "data-model-picker-empty": "true", className: "sciauto-studio-model-empty" },
              safeItems.length ? "没有匹配的模型名称或渠道。"
                : native ? "点击下方「管理模型」接入 Codex 官方、聚合网关、云端 API 或本机 Ollama。"
                : official ? "当前会话暂无可用模型，点「重新检测」同步目录。"
                : "还没有可用模型。点击下方「管理模型」检查模型目录或添加直连渠道。",
            ),
      ),

      h(
        "div",
        { className: "sciauto-studio-model-footer" },
        h(
          "button",
          {
            type: "button",
            "data-open-model-connect": "true",
            onClick: () => {
              setOpen(false);
              if (onManageModels) onManageModels();
              else setConnectOpen(true);
            },
            className: "sciauto-studio-model-connect-btn",
          },
          h(PlusSvg, { className: "size-3.5 shrink-0" }),
          h("span", null, effectiveGateway?.catalogOnly ? "管理宿主机授权模型"
            : native ? "接入 Codex · 管理模型" : "接入 " + PROXY_NAME + " · 管理模型"),
        ),
        h(
          "button",
          {
            type: "button",
            "aria-label": "重新检测并同步模型目录",
            "data-refresh-model-catalog": "true",
            "data-sciauto-tip": "重新检测连接并同步模型目录",
            disabled:!!refreshing,
            onClick:refresh,
            className: disconnected ? "sciauto-provider-outline-btn" : "sciauto-studio-model-refresh-btn",
          },
          disconnected ? "重新检测" : h(RefreshSvg, { className: "size-3.5 shrink-0" }),
        ),
      ),
    );

  const isEmpty = safeItems.length === 0 && !activeModelId;

  return h(
    "div",
    { ref: anchorRef, "data-studio-model-picker": "true", className: "sciauto-popover-anchor shrink-0" },
    h(
      "button",
      {
        ref: triggerRef,
        type: "button",
        "data-composer-model-trigger": "true",
        "data-studio-model-trigger": "true",
        "data-empty-catalog": String(isEmpty),
        "aria-label": "切换模型",
        "aria-expanded": open,
        disabled,
        "data-sciauto-tip": isEmpty ? `连接 ${PROXY_NAME} 聚合目录或添加通用直连渠道`
          : activeItem ? `当前模型：${activeDetail}` : "请选择可用模型后发送",
        onClick: toggleOpen,
        className: `sciauto-model-pill-trigger sciauto-studio-model-trigger shrink-0 ${isEmpty ? "is-empty" : ""}`.trim(),
      },
      activeGroup
        ? h("span", { className: "sciauto-studio-vendor-dot" }, activeGroup.badge)
        : h(SparklesSvg, { className: "size-3.5 shrink-0" }),
      h("span", { className: "truncate" }, displayLabel),
      h(ChevronDownSvg, { className: "size-3 shrink-0 opacity-60" }),
    ),
    popoverNode ? maybeBodyPortal(popoverNode, anchorRef.current) : null,
    connectOpen &&
      h(ModelProviderConnectModal, {
        open: connectOpen,
        anchorEl: anchorRef.current,
        request,
        projectId,
        writable,
        onClose: () => setConnectOpen(false),
        catalogItems: safeItems,
        onCatalogChanged: onReloadModels,
        onQuickSelectModel: onChooseModel,
      }),
  );
}
