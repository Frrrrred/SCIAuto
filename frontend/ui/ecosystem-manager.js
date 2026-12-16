// Pure-MIT Cross-IDE Ecosystem Hub (Codex / Antigravity / Claude / Universal)
// Shared 100% between Track A (Enhanced Desktop) and Track B (Clean-Room Open Shell).
// Zero external brand dependency, 100% StudioSelect & StudioTooltip (zero native select elements, zero raw title).
import * as jsxRt from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";

const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const React = jsxRt.n(),
  h = React.createElement;

const NullSvg = () => null;
const SparklesSvg = iconsMod.SparklesSvg || NullSvg;
const SearchLensSvg = iconsMod.SearchLensSvg || NullSvg;
const PackageZipSvg = iconsMod.PackageZipSvg || SparklesSvg;
const PlugMcpSvg = iconsMod.PlugMcpSvg || SparklesSvg;
const LayersSvg = iconsMod.LayersSvg || SparklesSvg;
const PlusSvg = iconsMod.PlusSvg || NullSvg;
const RefreshSvg = iconsMod.RefreshSvg || NullSvg;
const ShieldCheckSvg = iconsMod.ShieldCheckSvg || NullSvg;
const GitBranchSvg = iconsMod.GitBranchSvg || SparklesSvg;

const ECOSYSTEM_META = {
  all: { label: "全部来源", short: "ALL" },
  claude: { label: "Claude", short: "CL" },
  codex: { label: "Codex", short: "CX" },
  dsh: { label: "DeepSeek Harness (DSH)", short: "DSH" },
  antigravity: { label: "Antigravity", short: "AG" },
  agents: { label: "通用技能库", short: "UNI" },
};

const SKILL_TEMPLATE_MD = `## 适用场景与前提
- 明确该科研技能适用的实验数据类型、统计假设或写作阶段。

## 标准执行步骤
1. 核验原始输入数据的完整性、单位与样本标识；
2. 执行可复现计算或文献证据交叉核对，记录关键超参数与随机种子；
3. 输出结构化结论，并显式标注边界条件与残余不确定性。
`;

const SAMPLE_MCP_JSON = JSON.stringify(
  {
    mcpServers: {
      lab_literature: {
        type: "http",
        url: "https://example.org/mcp",
        headers: {
          Authorization: "Bearer ${SCIAUTO_MCP_LAB_LITERATURE_TOKEN}",
        },
      },
    },
  },
  null,
  2,
);

function readLocalArchiveBase64(file) {
  return new Promise((resolve, reject) => {
    if (!file) return reject(new Error("未选择归档文件"));
    if (file.size > 16 * 1024 * 1024) return reject(new Error("插件归档包超过 16 MiB 安全上限"));
    const reader = new FileReader();
    reader.onload = () => {
      const raw = String(reader.result || "");
      const idx = raw.indexOf(",");
      resolve(idx >= 0 ? raw.slice(idx + 1) : raw);
    };
    reader.onerror = () => reject(new Error("读取本地归档包失败"));
    reader.readAsDataURL(file);
  });
}

function triggerBase64ZipDownload(fileName, base64Data) {
  if (typeof document === "undefined" || typeof atob !== "function" || typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
    return false;
  }
  try {
    const bin = atob(base64Data);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
    const blob = new Blob([bytes], { type: "application/zip" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fileName || "sciauto-plugin.zip";
    document.body?.appendChild?.(a);
    if (typeof a.click !== "function") {
      a.remove?.();
      URL.revokeObjectURL(url);
      return false;
    }
    a.click();
    a.remove?.();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    return true;
  } catch {
    return false;
  }
}

async function callEcosystemRpc(request, projectId, op, args = {}) {
  try {
    return await request("ecosystem", { project: projectId || "", op, args });
  } catch (err) {
    // A lost write receipt is not permission to repeat a pinned import.
    if (args.dshSelections || op.endsWith("_plugin") || !/本地请求|未知|404|route/i.test(String(err?.message))) throw err;
    return request("lab-resources", {
      project: projectId || "default",
      op: "v13-ecosystem",
      args: { op, ...args },
    });
  }
}

function parseEnvOrHeadersLines(rawText, isHttp) {
  const out = {};
  const lines = String(rawText || "")
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean);
  for (const line of lines) {
    const sep = line.includes("=") && (!isHttp || !line.includes(":")) ? "=" : line.includes(":") ? ":" : "=";
    const idx = line.indexOf(sep);
    if (idx > 0) {
      const k = line.slice(0, idx).trim();
      const v = line.slice(idx + 1).trim();
      if (k && v) out[k] = v;
    } else if (isHttp && line) {
      out.Authorization = line.toLowerCase().startsWith("bearer ") ? line : `Bearer ${line}`;
    }
  }
  return out;
}

function dshRuntime(info) {
  if (info?.available) return "已发现 DSH 程序" + (info.version ? " " + info.version : "");
  return info?.available === false ? "未找到 DSH 程序，仍可扫描资源" : "尚未确认 DSH 程序";
}

function DshScan({info,active,busy,onScan}) {
  const notices = active && Array.isArray(info?.notices) ? info.notices.filter(n=>typeof n==="string") : [];
  return h("div", {className:"space-y-1 text-xs text-muted-foreground"},
    h("div", {className:"flex flex-wrap items-center gap-2"},
      h("button", {type:"button", className:"sciauto-provider-outline-btn",
        "data-eco-action":active?"stop-dsh":"scan-dsh",disabled:busy,
        onClick:()=>onScan(!active)},active?"停止扫描 DSH":"扫描 DSH"),
      h("span",null,dshRuntime(info)),
      h("span",null,active?"本页刷新将包含 DSH。原生插件只读，工具尚未验证。":"按需读取技能和扩展配置，不启动程序。")),
    notices.map((notice,i)=>h("p",{key:i},notice)));
}

const dshScopes = new Map([
  ["project-dsh","仅限当前工程"],["project-agents","工程共享 · 仅限当前工程"],
  ["user-dsh","用户目录"],["user-agents","用户共享"],["custom","自定义目录"],["bundled","内置"],
]);

function restriction(item, projectScope) {
  if (item.conflict) return "同名冲突";
  if (item.nativeOnly) return "原生扩展 · 只读";
  if (item.blocked) return "需配置";
  if (item.sourceEcosystem !== "dsh") return "";
  if (!projectScope && ["project-dsh","project-agents"].includes(item.dshScope)) return "请切换至工程导入";
  return typeof item.fingerprint === "string" && item.fingerprint.trim() ? "" : "未确认版本，请刷新";
}

function selectionArgs(skills, mcps) {
  const entries = (rows,key) => rows.filter(r=>r.sourceEcosystem==="dsh").map(r=>[r[key],r.fingerprint]);
  const chosenSkills=entries(skills,"slug"), chosenMcps=entries(mcps,"name");
  if (!chosenSkills.length && !chosenMcps.length) return {};
  return {dshSelections:{skills:Object.fromEntries(chosenSkills),mcpServers:Object.fromEntries(chosenMcps)}};
}

function missingDshReceipt(imported, selection) {
  return Object.entries(selection || {}).some(([type, rows]) =>
    Object.keys(rows).some(id=>!Array.isArray(imported[type]) || !imported[type].includes(id)));
}

function publicDshEndpoint(raw) {
  const parts=/^(https?):\/\/([a-zA-Z0-9.-]{1,253})(?::([1-9]\d{0,4}))?\/mcp\/?$/.exec(raw);
  if (!parts || Number(parts[3])>65535) return false;
  if (parts[1]==="http") return ["localhost","127.0.0.1"].includes(parts[2]);
  return parts[2].split(".").every(label=>/^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$/.test(label));
}

function mcpSummary(item) {
  if (item.sourceEcosystem!=="dsh") return item.summary;
  if (item.blocked || item.hasSecrets || item.nativeOnly || !item.fingerprint) return "";
  return publicDshEndpoint(item.summary) ? item.summary : "";
}

function resourceInfo(item,kind) {
  const name=item.name || item.slug;
  if (kind==="mcp") return {name:"MCP · " + name,detail:mcpSummary(item)};
  if (kind==="plugin") return {name:"插件 · " + name,detail:item.description};
  const {onTriggerTokens,activeTokens}=item.cost || {};
  return {name,detail:item.description,tok:onTriggerTokens ?? activeTokens};
}

function ResourceBadges({item,kind,tok}) {
  if (kind==="mcp") return [
    item.transport && h("code",{key:"type",className:"sciauto-provider-mono-tag"},item.transport),
    item.sourceEcosystem!=="dsh" && item.hasSecrets && h("span",{key:"vault",className:"sciauto-provider-chip"},"密钥自动入库"),
  ];
  if (kind==="plugin") return item.version && h("code",{className:"sciauto-provider-mono-tag"},item.version);
  return tok!=null && h("code",{"data-sciauto-tip":"激活该技能注入上下文的预估 Token 开销",
    className:"sciauto-provider-mono-tag tabular-nums"},tok+" tok");
}

function DiscoveryCheck({item,kind,disabled,checked,onToggle}) {
  const id=kind==="skill" ? item.slug : item.name;
  return h("input",{
    type:"checkbox", ["data-eco-check-"+kind]:id, disabled, checked,
    onChange:e=>{
      if (disabled) return;
      const selected=e.target.checked ? item : null;
      onToggle(prev=>({...prev,[id]:selected}));
    },
  });
}

function discoveryStatus(item,reason) {
  if (item.sourceEcosystem!=="dsh") return reason;
  return [dshScopes.get(item.dshScope),reason || "可导入"].filter(Boolean).join(" · ");
}

function DiscoveryRow({item,kind,disabled,selected,reason,onToggle}) {
  const plugin=kind==="plugin";
  const {sourceEcosystem:eco="agents"}=item;
  const {name,detail,tok}=resourceInfo(item,kind);
  const status=discoveryStatus(item,reason);
  const checked=Boolean(selected);
  return h(plugin?"article":"label", {
    className:"sciauto-eco-card", "data-checked":String(checked), "data-eco-kind":kind,
  },
    !plugin && h(DiscoveryCheck,{item,kind,checked,onToggle,disabled:disabled || Boolean(reason)}),
    h("div",{className:"min-w-0 flex-1 space-y-1"},
      h("div",{className:"flex flex-wrap items-center gap-1.5"},
        h("span",{"data-eco":eco,className:"sciauto-eco-badge"},eco==="dsh"?"DSH":ECOSYSTEM_META[eco]?.label || eco),
        h("strong",{className:"truncate text-foreground"},name),
        h(ResourceBadges,{item,kind,tok})),
      status && h("p",{className:"text-xs text-muted-foreground"},status),
      detail && h("p",{className:"line-clamp-2 text-[11px] text-muted-foreground"},detail)));
}

export function EcosystemHubPanel(props) {
  // A new project must never inherit the previous scan permission or selected rows.
  return h(ProjectEcosystemHub, {...props,key:props.project?.id || ""});
}

function ProjectEcosystemHub({
  project = null,
  request,
  writable = true,
  initialZone = "discover",
  connectors,
  compact = false,
  onMutated,
}) {
  const pid = project?.id || "";
  const [zone, setZone] = React.useState(initialZone || "discover");
  React.useEffect(() => setZone(initialZone || "discover"), [initialZone]);
  const [snap, setSnap] = React.useState(null);
  const [localSkills, setLocalSkills] = React.useState([]);
  const [ownConnectors, setOwnConnectors] = React.useState([]);
  const sharedInventory = Array.isArray(connectors);
  const localConnectors = sharedInventory ? connectors : ownConnectors;
  const [loading, setLoading] = React.useState(false);
  const [busyKey, setBusyKey] = React.useState("");
  const [banner, setBanner] = React.useState(null);

  // Zone 1: Discovery & selective sync state
  const [ecoFilter, setEcoFilter] = React.useState("all");
  const [kindFilter, setKindFilter] = React.useState("all");
  const [search, setSearch] = React.useState("");
  const [importScope, setImportScope] = React.useState(pid ? "project" : "host");
  const [pickedSkills, setPickedSkills] = React.useState({});
  const [pickedMcps, setPickedMcps] = React.useState({});
  const [pickedAgents, setPickedAgents] = React.useState({});
  const [pickedRules, setPickedRules] = React.useState({});

  // Zone 2: Composite plugin archive / Git & mcpServers JSON batch state
  const [pluginGitUrl, setPluginGitUrl] = React.useState("");
  const [pluginArchiveB64, setPluginArchiveB64] = React.useState("");
  const [pluginFileName, setPluginFileName] = React.useState("");
  const [pluginPreview, setPluginPreview] = React.useState(null);
  const [mcpJsonText, setMcpJsonText] = React.useState("");
  const [mcpJsonPreview, setMcpJsonPreview] = React.useState(null);
  const [repoSubUrl, setRepoSubUrl] = React.useState("");

  // Zone 3: Native creation & clean export state
  const [skillScope, setSkillScope] = React.useState(pid ? "project" : "host");
  const [skillDomain, setSkillDomain] = React.useState("computing");
  const [skillName, setSkillName] = React.useState("");
  const [skillSlug, setSkillSlug] = React.useState("");
  const [skillDesc, setSkillDesc] = React.useState("");
  const [skillBody, setSkillBody] = React.useState("");

  const [mcpTransport, setMcpTransport] = React.useState("stdio");
  const [mcpName, setMcpName] = React.useState("");
  const [mcpEndpoint, setMcpEndpoint] = React.useState("");
  const [mcpSecretLines, setMcpSecretLines] = React.useState("");
  const [mcpProbeOnSave, setMcpProbeOnSave] = React.useState(true);

  const [exportName, setExportName] = React.useState("sciauto-research-pack");
  const [exportDesc, setExportDesc] = React.useState("");
  const [exportSkills, setExportSkills] = React.useState({});
  const [exportMcps, setExportMcps] = React.useState({});
  const [exportIncludeRules, setExportIncludeRules] = React.useState(false);
  const chosenSkills = Object.keys(exportSkills).filter(slug => exportSkills[slug] === true);
  const chosenMcps = Object.keys(exportMcps).filter(name => exportMcps[name] === true);
  const exportCount = chosenSkills.length + chosenMcps.length + Number(exportIncludeRules);

  const includeDsh=React.useRef(false);
  const scanOwner=React.useRef(null);
  function clearSelection() {
    setPickedSkills({});
    setPickedMcps({});
    setPickedAgents({});
    setPickedRules({});
  }
  const reloadAll = React.useCallback(async () => {
    if (!scanOwner.current || typeof request !== "function") return;
    const owner=Symbol("scan");
    scanOwner.current=owner;
    clearSelection();
    setExportSkills({});
    setExportMcps({});
    setExportIncludeRules(false);
    setLoading(true);
    try {
      const [ecoRes, catRes, connRes] = await Promise.all([
        callEcosystemRpc(request, pid, "discover", includeDsh.current ? {includeDsh:true} : {}),
        pid ? request("lab-catalog", { project: pid }).catch(() => ({ items: [] })) : Promise.resolve({ items: [] }),
        sharedInventory ? null : request("connectors", { project: pid || null }).catch(() => ({ items: [] })),
      ]);
      if (scanOwner.current!==owner) return;
      setSnap(ecoRes || {});
      setLocalSkills(Array.isArray(catRes?.items) ? catRes.items : []);
      if (!sharedInventory) setOwnConnectors(Array.isArray(connRes?.items) ? connRes.items : []);
    } catch (err) {
      if (scanOwner.current!==owner) return;
      setSnap(null);
      setBanner({ tone: "error", text: err?.message || "读取扩展中心目录失败" });
    } finally {
      if (scanOwner.current===owner) setLoading(false);
    }
  }, [request, pid, sharedInventory]);

  React.useEffect(() => {
    scanOwner.current=Symbol("mounted");
    reloadAll();
    return ()=>{scanOwner.current=null;};
  }, [reloadAll]);

  const discoveredSkills = Array.isArray(snap?.skills) ? snap.skills : [];
  const discoveredMcps = Array.isArray(snap?.mcpServers) ? snap.mcpServers : [];
  const discoveredPlugins = Array.isArray(snap?.plugins) ? snap.plugins : [];
  const discoveredAgents = Array.isArray(snap?.subagents) ? snap.subagents : [];
  const discoveredRules = Array.isArray(snap?.rules) ? snap.rules : [];
  const installedPlugins = Array.isArray(snap?.installedPlugins) ? snap.installedPlugins : [];
  const skillRepos = Array.isArray(snap?.skillRepos) ? snap.skillRepos : [];

  const q = search.trim().toLowerCase();
  const matchFilter = (item, extraFields = []) => {
    if (ecoFilter !== "all" && String(item.sourceEcosystem || "agents") !== ecoFilter) return false;
    if (!q) return true;
    return [...extraFields,ECOSYSTEM_META[item.sourceEcosystem]?.label].some((v) => String(v || "").toLowerCase().includes(q));
  };

  const visSkills = kindFilter === "all" || kindFilter === "skills"
    ? discoveredSkills.filter((s) => matchFilter(s, [s.slug, s.name, s.description]))
    : [];
  const visMcps = kindFilter === "all" || kindFilter === "mcp"
    ? discoveredMcps.filter((m) => matchFilter(m, [m.name, m.transport, mcpSummary(m)]))
    : [];
  const visPlugins = kindFilter === "all" || kindFilter === "plugins"
    ? discoveredPlugins.filter((p) => matchFilter(p, [p.slug,p.name,p.description]))
    : [];
  const visAgents = kindFilter === "all" || kindFilter === "rules"
    ? discoveredAgents.filter((a) => matchFilter(a, [a.name, a.description]))
    : [];
  const visRules = kindFilter === "all" || kindFilter === "rules"
    ? discoveredRules.filter((r) => matchFilter(r, [r.id, r.title, r.preview]))
    : [];

  const canSelect = writable && !loading && !busyKey;
  const reason = row => restriction(row, pid && importScope==="project");
  const selectedSkills=discoveredSkills.filter(s=>pickedSkills[s.slug]===s && !reason(s));
  const selectedMcps=discoveredMcps.filter(m=>pickedMcps[m.name]===m && !reason(m));
  const visibleSkills=visSkills.slice(0,60);
  const selectableSkills=visibleSkills.filter(s=>!reason(s));
  const selectableMcps=visMcps.filter(m=>!reason(m));
  const selectedCount = selectedSkills.length + selectedMcps.length +
    Object.values(pickedAgents).filter(Boolean).length +
    Object.values(pickedRules).filter(Boolean).length;

  async function handleImportSelected() {
    if (!canSelect || !selectedCount) return;
    setBusyKey("import-discovered");
    setBanner(null);
    try {
      const pins=selectionArgs(selectedSkills,selectedMcps);
      const res = await callEcosystemRpc(request, pid, "import_discovered", {
        scope: importScope,
        skillSlugs: selectedSkills.map(s=>s.slug),
        mcpNames: selectedMcps.map(m=>m.name),
        ...pins,
        subagentNames: Object.keys(pickedAgents).filter((k) => pickedAgents[k]),
        ruleIds: Object.keys(pickedRules).filter((k) => pickedRules[k]),
      });
      clearSelection();
      const imp = res?.imported || {};
      const summary = [
        imp.skills?.length ? `${imp.skills.length} 项技能` : "",
        imp.mcpServers?.length ? `${imp.mcpServers.length} 项 MCP` : "",
        imp.subagents?.length ? `${imp.subagents.length} 个子智能体` : "",
        imp.rules?.length ? `${imp.rules.length} 条规则` : "",
      ]
        .filter(Boolean)
        .join("、");
      const next = imp.mcpServers?.length ? "请在「MCP 连接器」中授权并探测工具。" : "";
      setBanner(!summary || res?.ok===false || missingDshReceipt(imp,pins.dshSelections)
        ? {tone:"error",text:"未确认全部导入结果，请核对已导入的扩展。"}
        : {tone:"ok",text:"已导入 " + summary + "。" + next});
      await reloadAll();
      onMutated?.();
    } catch (err) {
      if (selectedSkills.concat(selectedMcps).some(x=>x.sourceEcosystem==="dsh")) {
        clearSelection();
        await reloadAll();
      }
      setBanner({ tone: "error", text: err?.message || "导入所选扩展失败" });
    } finally {
      setBusyKey("");
    }
  }

  async function handlePickPluginFile(ev) {
    const file = ev.target?.files?.[0];
    if (ev.target) ev.target.value = "";
    if (!file || busyKey) return;
    setBusyKey("inspect-plugin");
    setBanner(null);
    setPluginPreview(null);
    setPluginGitUrl("");
    setPluginArchiveB64("");
    setPluginFileName("");
    try {
      const b64 = await readLocalArchiveBase64(file);
      setPluginArchiveB64(b64);
      setPluginFileName(file.name);
      const res = await callEcosystemRpc(request, pid, "inspect_plugin", { archive: b64, fileName: file.name });
      setPluginPreview(res?.preview || null);
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "解析复合插件归档包失败" });
    } finally {
      setBusyKey("");
    }
  }

  function changePluginUrl(e) {
    setPluginGitUrl(e.target.value);
    setPluginArchiveB64("");
    setPluginFileName("");
    setPluginPreview(null);
  }

  async function handleInspectGitPlugin() {
    if (!pluginGitUrl.trim() || busyKey) return;
    setBusyKey("inspect-plugin");
    setBanner(null);
    setPluginPreview(null);
    try {
      setPluginArchiveB64("");
      setPluginFileName("");
      const res = await callEcosystemRpc(request, pid, "inspect_plugin", { gitUrl: pluginGitUrl.trim() });
      setPluginPreview(res?.preview || null);
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "读取远端插件仓库失败" });
    } finally {
      setBusyKey("");
    }
  }

  async function handleInstallPlugin() {
    if (!writable || !pluginPreview?.previewToken || pluginPreview.alreadyInstalled || busyKey) return;
    setBusyKey("install-plugin");
    setBanner(null);
    try {
      const res = await callEcosystemRpc(request, pid, "install_plugin", {
        scope: pid ? "project" : "host",
        previewToken: pluginPreview.previewToken,
        ...(pluginArchiveB64 ? { archive: pluginArchiveB64, fileName: pluginFileName } : { gitUrl: pluginGitUrl.trim() }),
      });
      if (!res?.ok || !res.plugin?.installationId) throw new Error("未收到安装回执，请先刷新核对插件状态。");
      setPluginPreview(null);
      setPluginArchiveB64("");
      setPluginFileName("");
      setPluginGitUrl("");
      setBanner({ tone: "ok", text: `已整包安装插件「${res?.plugin?.name || "复合插件"}」。` });
      await reloadAll();
      onMutated?.();
    } catch (err) {
      setPluginPreview(null);
      setBanner({ tone: "error", text: err?.message || "安装复合插件失败" });
    } finally {
      setBusyKey("");
    }
  }

  async function handleTogglePlugin({slug, installationId}, enabled) {
    if (!writable || !installationId || busyKey) return;
    setBusyKey(`toggle-pl:${slug}`);
    setBanner(null);
    try {
      const result = await callEcosystemRpc(request, pid, "toggle_plugin", { slug, installationId, enabled });
      if (result?.plugin?.installationId !== installationId || result.plugin.enabled !== enabled)
        throw new Error("未确认插件启用状态，请刷新后核对。");
      await reloadAll();
      onMutated?.();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "更新插件状态失败" });
    } finally {
      setBusyKey("");
    }
  }

  async function handleUninstallPlugin({slug, installationId}) {
    if (!writable || !installationId || busyKey) return;
    setBusyKey(`rm-pl:${slug}`);
    setBanner(null);
    try {
      const result = await callEcosystemRpc(request, pid, "uninstall_plugin", { slug, installationId });
      if (!result?.ok || result.removed !== slug) throw new Error("未收到卸载回执，请刷新核对插件状态。");
      setBanner({ tone: "ok", text: `已卸载复合插件 ${slug}。` });
      await reloadAll();
      onMutated?.();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "卸载复合插件失败" });
    } finally {
      setBusyKey("");
    }
  }

  async function handleImportMcpJson(previewOnly = false) {
    if (!mcpJsonText.trim() || busyKey) return;
    setBusyKey(previewOnly ? "preview-mcp-json" : "import-mcp-json");
    setBanner(null);
    try {
      const res = await callEcosystemRpc(request, pid, "import_mcp_json", {
        jsonText: mcpJsonText,
        previewOnly,
      });
      if (previewOnly) {
        setMcpJsonPreview(Array.isArray(res?.preview) ? res.preview : []);
      } else {
        setMcpJsonPreview(null);
        setMcpJsonText("");
        const names = Array.isArray(res?.imported) ? res.imported.join(", ") : "";
        setBanner({ tone: "ok", text: `已批量导入 MCP 服务：${names}（敏感字段已自动存入 0600 凭据库）。` });
        await reloadAll();
        onMutated?.();
      }
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "解析或导入 mcpServers JSON 失败" });
    } finally {
      setBusyKey("");
    }
  }

  async function handleAddSkillRepo() {
    if (!writable || !repoSubUrl.trim() || busyKey) return;
    setBusyKey("add-repo");
    setBanner(null);
    try {
      await callEcosystemRpc(request, pid, "add_skill_repo", { url: repoSubUrl.trim() });
      setRepoSubUrl("");
      await reloadAll();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "登记技能源仓失败" });
    } finally {
      setBusyKey("");
    }
  }

  async function handleCreateSkill() {
    if (!writable || !skillName.trim() || busyKey) return;
    setBusyKey("create-skill");
    setBanner(null);
    try {
      const res = await callEcosystemRpc(request, pid, "create_skill", {
        scope: skillScope,
        domain: skillDomain,
        name: skillName.trim(),
        slug: skillSlug.trim(),
        description: skillDesc.trim() || `${skillName.trim()} 科研方法学技能`,
        body: skillBody.trim() || `# ${skillName.trim()}\n\n${SKILL_TEMPLATE_MD}`,
      });
      setSkillName("");
      setSkillSlug("");
      setSkillDesc("");
      setSkillBody("");
      setBanner({
        tone: "ok",
        text: `已保存自定义技能「${res?.slug || "skill"}」（作用域：${res?.scope === "host" ? "本机全局" : "当前工程"}）。`,
      });
      await reloadAll();
      onMutated?.();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "创建自定义技能失败" });
    } finally {
      setBusyKey("");
    }
  }

  async function handleCreateMcp() {
    if (!writable || !mcpName.trim() || !mcpEndpoint.trim() || busyKey) return;
    setBusyKey("create-mcp");
    setBanner(null);
    try {
      const isRemote = mcpTransport !== "stdio";
      const kv = parseEnvOrHeadersLines(mcpSecretLines, isRemote);
      const payload = {
        name: mcpName.trim(),
        type: mcpTransport,
        probe: mcpProbeOnSave,
      };
      if (isRemote) {
        payload.url = mcpEndpoint.trim();
        if (Object.keys(kv).length) payload.headers = kv;
      } else {
        const parts = mcpEndpoint.trim().split(/\s+/);
        payload.command = parts[0];
        payload.args = parts.slice(1);
        if (Object.keys(kv).length) payload.env = kv;
      }
      const res = await callEcosystemRpc(request, pid, "create_mcp", payload);
      setMcpName("");
      setMcpEndpoint("");
      setMcpSecretLines("");
      const toolCount = Array.isArray(res?.probe?.tools) ? res.probe.tools.length : null;
      setBanner({
        tone: "ok",
        text: `已创建 ${res?.connector?.transport || mcpTransport} MCP 连接器「${res?.connector?.name || ""}」${toolCount != null ? `（在线探测到 ${toolCount} 个工具）` : ""}。`,
      });
      await reloadAll();
      onMutated?.();
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "创建 MCP 连接器失败" });
    } finally {
      setBusyKey("");
    }
  }

  async function handleExportPlugin() {
    if (busyKey || !exportCount) return;
    setBusyKey("export-plugin");
    setBanner(null);
    try {
      const res = await callEcosystemRpc(request, pid, "export_plugin", {
        name: exportName.trim() || "sciauto-research-pack",
        description: exportDesc.trim(),
        skillSlugs: chosenSkills,
        mcpNames: chosenMcps,
        includeProjectRules: exportIncludeRules,
      });
      if (!res?.ok || !res.archiveBase64) throw new Error("未收到有效插件包，请重试。");
      if (!triggerBase64ZipDownload(res.fileName, res.archiveBase64)) throw new Error("已打包，浏览器未能启动下载。");
      setBanner({
        tone: "ok",
        text: `已请求浏览器下载 ${res.fileName || "plugin.zip"}（${Number(res.sizeBytes || 0)} B），请核对下载结果。`,
      });
    } catch (err) {
      setBanner({ tone: "error", text: err?.message || "导出插件压缩包失败" });
    } finally {
      setBusyKey("");
    }
  }

  const totalDiscovered =
    discoveredSkills.length + discoveredMcps.length + discoveredPlugins.length + discoveredAgents.length + discoveredRules.length;

  return h(
    "section",
    {
      "data-ecosystem-hub": "true",
      "data-skill-archive-installer": "true",
      "data-eco-active-zone": zone,
      className: `sciauto-eco-hub ${compact ? "is-compact" : ""}`.trim(),
    },
    h(
      "div",
      { className: "sciauto-eco-header" },
      (!sharedInventory || snap?.hostPairBridged) && h(
        "div",
        { className: "flex flex-wrap items-center gap-2" },
        !sharedInventory && h("span", { className: "sciauto-icon-badge" }, h(LayersSvg, { className: "size-3.5" })),
        !sharedInventory && h("strong", { className: "text-sm text-foreground" }, "技能、插件与 MCP"),
        snap?.hostPairBridged &&
          h(
            "span",
            {
              "data-sciauto-tip": "通过 TLS 指纹钉扎 HostPair 安全桥接宿主机只读生态",
              className: "sciauto-chip font-mono",
            },
            "宿主桥已连接",
          ),
      ),
      h(
        "div",
        { className: "flex flex-wrap items-center gap-1.5" },
        h(
          "div",
          { role: "tablist", "aria-label": "扩展中心功能分区", className: "sciauto-segmented" },
          [
            ["discover", `本机发现 (${totalDiscovered})`],
            ["manual", "手动导入"],
            ["create", "新建与导出"],
          ].map(([zid, zlabel]) =>
            h(
              "button",
              {
                key: zid,
                type: "button",
                role: "tab",
                "aria-selected": zone === zid,
                "data-eco-zone": zid,
                "data-active": String(zone === zid),
                onClick: () => setZone(zid),
                className: "sciauto-segmented-btn",
              },
              zlabel,
            ),
          ),
        ),
        h(
          "button",
          {
            type: "button",
            "aria-label": "重新扫描本机扩展目录",
            "data-eco-action": "refresh",
            "data-sciauto-tip": "重新扫描本机技能、插件和 MCP 连接器",
            disabled: loading || Boolean(busyKey),
            onClick: () => { reloadAll(); if (sharedInventory) onMutated?.(); },
            className: "sciauto-provider-outline-btn",
          },
          h(RefreshSvg, { className: "size-3" }),
          loading ? "扫描中…" : "刷新",
        ),
      ),
    ),

    banner &&
      h(
        "p",
        {
          role: banner.tone === "error" ? "alert" : "status",
          "data-eco-banner": banner.tone,
          className: `rounded-lg px-3 py-1.5 text-xs ${banner.tone === "error" ? "sciauto-banner-error" : "sciauto-banner-ok"}`,
        },
        banner.text,
      ),

    /* =====================================================================
     * ZONE 1: Multi-IDE Read-Only Auto-Discovery & 1-Click Sync
     * =================================================================== */
    zone === "discover" &&
      h(
        "div",
        { "data-eco-panel": "discover", className: "space-y-2.5" },
        h(
          "div",
          { className: "flex flex-wrap items-center justify-between gap-2" },
          h(
            "div",
            { className: "sciauto-segmented" },
            Object.entries(ECOSYSTEM_META).map(([ekey, emeta]) => {
              const cnt = ekey === "all" ? totalDiscovered : Number(snap?.countsByEcosystem?.[ekey] || 0);
              return h(
                "button",
                {
                  key: ekey,
                  type: "button",
                  "data-eco-source-filter": ekey,
                  "data-active": String(ecoFilter === ekey),
                  onClick: () => setEcoFilter(ekey),
                  className: "sciauto-segmented-btn",
                },
                `${emeta.label} (${cnt})`,
              );
            }),
          ),
          h(
            "div",
            { className: "flex flex-wrap items-center gap-1.5" },
            h(
              StudioSelect,
              {
                "aria-label": "筛选扩展资产类型",
                value: kindFilter,
                onChange: (e) => setKindFilter(e.target.value),
                className: "rounded-lg border bg-background px-2 py-1 text-xs",
              },
              h("option", { value: "all" }, "全部资产类型"),
              h("option", { value: "skills" }, `技能 (${discoveredSkills.length})`),
              h("option", { value: "mcp" }, `MCP 服务 (${discoveredMcps.length})`),
              h("option", { value: "plugins" }, `插件 (${discoveredPlugins.length})`),
              h("option", { value: "rules" }, `规则与子智能体 (${discoveredRules.length + discoveredAgents.length})`),
            ),
            h(
              StudioSelect,
              {
                "aria-label": "同步导入目标位置",
                value: importScope,
                onChange: (e) => {clearSelection();setImportScope(e.target.value);},
                className: "rounded-lg border bg-background px-2 py-1 text-xs",
              },
              pid && h("option", { value: "project" }, "导入到当前科研工程"),
              h("option", { value: "host" }, "导入到本机全局库"),
            ),
          ),
        ),

        h(DshScan,{ info:snap?.dsh, active:includeDsh.current,
          busy:loading || Boolean(busyKey),
          onScan:enabled=>{
            includeDsh.current=enabled;
            setSnap(null);
            setBanner(null);
            if (!enabled && ecoFilter==="dsh") setEcoFilter("all");
            reloadAll();
          }}),
        selectedMcps.some(m=>m.sourceEcosystem==="dsh") && h("p",{
          role:"status",className:"text-xs text-foreground","data-dsh-import-scope":importScope,
        },importScope==="project" && pid
          ? "DSH MCP 将导入当前工程，同时登记本机同名连接器用于信任校验，不会自动运行。"
          : "DSH MCP 仅登记本机连接器，不会自动运行。"),
        h(
          "div",
          { className: "flex flex-wrap items-center gap-2" },
          h(
            "div",
            { className: "sciauto-search-box min-w-0 flex-1" },
            h(SearchLensSvg, { className: "size-3.5" }),
            h("input", {
              "aria-label": "搜索发现的本机技能与 MCP",
              "data-eco-input": "discover-search",
              value: search,
              onInput: (e) => setSearch(e.target.value),
              onChange: (e) => setSearch(e.target.value),
              placeholder: "按名称、描述或来源筛选…",
            }),
          ),
          h(
            "button",
            {
              type: "button",
              "data-eco-action": "select-visible",
              disabled: !canSelect || !(selectableSkills.length + selectableMcps.length),
              onClick: () => {
                if (!canSelect) return;
                setPickedSkills({...pickedSkills,...Object.fromEntries(selectableSkills.map(s=>[s.slug,s]))});
                setPickedMcps({...pickedMcps,...Object.fromEntries(selectableMcps.map(m=>[m.name,m]))});
              },
              className: "sciauto-provider-ghost-btn",
            },
            "勾选可见技能与 MCP",
          ),
          h(
            Button,
            {
              size: "sm",
              variant: "default",
              "data-eco-action": "import-selected",
              disabled: !canSelect || !selectedCount,
              onClick: handleImportSelected,
              className: "rounded-full",
            },
            busyKey === "import-discovered" ? "正在同步…" : `一键同步导入 (${selectedCount})`,
          ),
        ),

        visSkills.length>visibleSkills.length && h("p",{className:"text-xs text-muted-foreground"},
          "当前仅显示前 60 项技能，请按来源或名称缩小范围。"),
        loading ? h("p",{role:"status",className:"text-xs text-muted-foreground"},"正在读取本机扩展目录…") :
        totalDiscovered === 0
          ? h(
              "div",
              { "data-eco-empty": "true", className: "sciauto-eco-panel-box items-start" },
              h("strong", null, "当前扫描范围未发现扩展"),
              h(
                "p",
                { className: "text-muted-foreground" },
                "可导入插件包或 JSON 配置，也可以直接新建技能和 MCP 连接器。",
              ),
              h(
                "div",
                { className: "flex flex-wrap gap-2 pt-1" },
                h(
                  "button",
                  { type: "button", onClick: () => setZone("manual"), className: "sciauto-provider-outline-btn" },
                  "手动导入",
                ),
                h(
                  "button",
                  { type: "button", onClick: () => setZone("create"), className: "sciauto-provider-primary-btn" },
                  "新建技能或 MCP",
                ),
              ),
            )
          : h(
              "div",
              { className: "sciauto-eco-grid" },
              !visibleSkills.length && !visMcps.length && !visPlugins.length && !visAgents.length && !visRules.length &&
                h("p",{className:"text-xs text-muted-foreground"},ecoFilter==="dsh" && !includeDsh.current
                  ?"点击「扫描 DSH」读取扩展。":"未找到符合当前筛选条件的扩展。"),
              ...visibleSkills.map((item,i)=>h(DiscoveryRow,{
                key:"sk:"+item.slug+":"+i, kind:"skill", item, reason:reason(item), disabled:!canSelect,
                selected:pickedSkills[item.slug]===item, onToggle:setPickedSkills,
              })),
              ...visMcps.map((item,i)=>h(DiscoveryRow,{
                key:"mcp:"+item.name+":"+i, kind:"mcp", item, reason:reason(item), disabled:!canSelect,
                selected:pickedMcps[item.name]===item, onToggle:setPickedMcps,
              })),
              ...visPlugins.map((item,i)=>h(DiscoveryRow,{
                key:"plugin:"+item.slug+":"+i,kind:"plugin",item,reason:restriction({...item,nativeOnly:true}),
              })),
              ...visAgents.map((ag) => {
                const checked = Boolean(pickedAgents[ag.name]);
                const eco = String(ag.sourceEcosystem || "claude");
                return h(
                  "label",
                  {
                    key: `ag:${ag.name}`,
                    "data-checked": String(checked),
                    className: "sciauto-eco-card",
                  },
                  h("input", {
                    type: "checkbox",
                    "data-eco-check-agent": ag.name,
                    disabled: !writable,
                    checked,
                    onChange: (e) => setPickedAgents((prev) => ({ ...prev, [ag.name]: Boolean(e.target.checked) })),
                  }),
                  h(
                    "div",
                    { className: "min-w-0 flex-1 space-y-1" },
                    h(
                      "div",
                      { className: "flex flex-wrap items-center gap-1.5" },
                      h("span", { "data-eco": eco, className: "sciauto-eco-badge" }, ECOSYSTEM_META[eco]?.label || eco),
                      h("strong", { className: "truncate text-foreground" }, `子智能体 · ${ag.name}`),
                    ),
                    ag.description && h("p", { className: "line-clamp-2 text-[11px] text-muted-foreground" }, ag.description),
                  ),
                );
              }),
              ...visRules.map((rl) => {
                const checked = Boolean(pickedRules[rl.id]);
                const eco = String(rl.sourceEcosystem || "codex");
                return h(
                  "label",
                  {
                    key: `rl:${rl.id}`,
                    "data-checked": String(checked),
                    className: "sciauto-eco-card",
                  },
                  h("input", {
                    type: "checkbox",
                    "data-eco-check-rule": rl.id,
                    disabled: !writable,
                    checked,
                    onChange: (e) => setPickedRules((prev) => ({ ...prev, [rl.id]: Boolean(e.target.checked) })),
                  }),
                  h(
                    "div",
                    { className: "min-w-0 flex-1 space-y-1" },
                    h(
                      "div",
                      { className: "flex flex-wrap items-center gap-1.5" },
                      h("span", { "data-eco": eco, className: "sciauto-eco-badge" }, ECOSYSTEM_META[eco]?.label || eco),
                      h("strong", { className: "truncate text-foreground" }, rl.title),
                    ),
                    rl.preview && h("p", { className: "line-clamp-2 font-mono text-[11px] text-muted-foreground" }, rl.preview),
                  ),
                );
              }),
            ),
      ),

    /* =====================================================================
     * ZONE 2: Composite Plugin Archive (.zip/.tar.gz/Git) & mcpServers JSON
     * =================================================================== */
    zone === "manual" &&
      h(
        "div",
        { "data-eco-panel": "manual", className: "sciauto-eco-two-col" },
        h(
          "div",
          { className: "sciauto-eco-panel-box" },
          h(
            "div",
            { className: "flex items-center justify-between gap-2" },
            h(
              "span",
              { className: "inline-flex items-center gap-1.5 font-semibold text-foreground" },
              h(PackageZipSvg, { className: "size-3.5" }),
              "插件包管理",
            ),
          ),
          h(
            "p",
            { className: "text-[11px] text-muted-foreground" },
            "兼容 Claude、Codex、Antigravity 与 SCIAuto 标准插件压缩包 (.zip / .tar.gz) 或公开 GitHub 插件仓库。",
          ),
          h(
            "div",
            { className: "flex flex-wrap items-center gap-2" },
            h(
              "label",
              { className: "sciauto-provider-outline-btn cursor-pointer" },
              pluginFileName || "选择插件包 (.zip / .tar.gz)",
              h("input", {
                type: "file",
                accept: ".zip,.tar.gz,.tgz",
                hidden: true,
                disabled: !writable || Boolean(busyKey),
                onChange: handlePickPluginFile,
              }),
            ),
            h("input", {
              type: "url",
              "aria-label": "GitHub 复合插件仓库地址",
              "data-eco-input": "plugin-git-url",
              value: pluginGitUrl,
              disabled: !writable || Boolean(busyKey),
              placeholder: "或粘贴 https://github.com/owner/plugin-repo",
              onInput: changePluginUrl,
              onChange: changePluginUrl,
              className: "min-w-0 flex-1 rounded-lg border bg-background px-2.5 py-1 font-mono text-xs",
            }),
            pluginGitUrl.trim() &&
              h(
                "button",
                {
                  type: "button",
                  "data-eco-action": "inspect-git-plugin",
                  disabled: !writable || Boolean(busyKey),
                  onClick: handleInspectGitPlugin,
                  className: "sciauto-provider-outline-btn",
                },
                "预检仓库",
              ),
          ),
          pluginPreview &&
            h(
              "div",
              { "data-plugin-preview-card": "true", className: "space-y-1.5 rounded-lg border p-2.5 text-xs" },
              h(
                "div",
                { className: "flex flex-wrap items-center justify-between gap-2" },
                h("strong", null, `${pluginPreview.name} (v${pluginPreview.version})`),
                h(
                  Button,
                  {
                    size: "sm",
                    variant: "default",
                    "data-eco-action": "confirm-install-plugin",
                    disabled: !writable || Boolean(busyKey) || !pluginPreview.previewToken || Boolean(pluginPreview.alreadyInstalled),
                    onClick: handleInstallPlugin,
                    className: "rounded-full",
                  },
                  pluginPreview.alreadyInstalled ? "该插件已安装" : busyKey === "install-plugin" ? "安装中…" : "确认整包安装",
                ),
              ),
              h(
                "div",
                { className: "flex flex-wrap gap-1.5" },
                h("span", { className: "sciauto-chip" }, `技能 ${pluginPreview.skills?.length || 0}`),
                h("span", { className: "sciauto-chip" }, `MCP ${pluginPreview.mcpServers?.length || 0}`),
                h("span", { className: "sciauto-chip" }, `规则 ${pluginPreview.rules?.length || 0}`),
                h("span", { className: "sciauto-chip" }, `子智能体 ${pluginPreview.subagents?.length || 0}`),
              ),
              h("p", {className:"break-all text-muted-foreground"}, `SHA-256 ${pluginPreview.sha256 || "未知"}`),
              pluginPreview.mcpServers?.length > 0 && h("p", null, pid ? "MCP 同时写入个人信任列表和当前工程。" : "MCP 将写入个人信任列表。"),
              pluginPreview.rules?.length > 0 && h("p", null, "规则将追加到指令文件。停用或卸载后保留，请手动核对。"),
            ),

          installedPlugins.length > 0 &&
            h(
              "div",
              { className: "space-y-1.5 pt-1" },
              h("span", { className: "text-[11px] font-medium text-muted-foreground" }, `已安装复合插件 (${installedPlugins.length})`),
              installedPlugins.map((pl) =>
                h(
                  "div",
                  { key: pl.installationId || pl.slug, "data-installed-plugin": pl.slug, className: "sciauto-provider-saved-row" },
                  h(
                    "div",
                    { className: "min-w-0 flex-1" },
                    h(
                      "div",
                      { className: "flex flex-wrap items-center gap-1.5" },
                      h("span", { className: `sciauto-led ${pl.enabled ? "sciauto-led-ok" : "sciauto-led-idle"}` }),
                      h("strong", { className: "truncate" }, pl.name || pl.slug),
                      h("code", { className: "sciauto-provider-mono-tag" }, `v${pl.version || "1.0"}`),
                      h("span", { className: "sciauto-provider-subline" }, !pl.installationId || pl.needsReview
                        ? "旧记录缺少归属信息，仅供核对"
                        : `技能 ${(pl.skillSlugs || []).length} · MCP ${(pl.mcpNames || []).length}${pl.ruleCount ? " · 停用或卸载后保留规则" : ""}`),
                    ),
                  ),
                  h(
                    "div",
                    { className: "flex items-center gap-1.5" },
                    h(
                      "button",
                      {
                        type: "button",
                        "data-eco-toggle-plugin": pl.slug,
                        disabled: !writable || Boolean(busyKey) || !pl.installationId || Boolean(pl.needsReview),
                        onClick: () => handleTogglePlugin(pl, !pl.enabled),
                        className: "sciauto-provider-outline-btn",
                      },
                      pl.enabled ? "停用" : "启用",
                    ),
                    h(
                      "button",
                      {
                        type: "button",
                        "data-eco-uninstall-plugin": pl.slug,
                        disabled: !writable || Boolean(busyKey) || !pl.installationId || Boolean(pl.needsReview),
                        onClick: () => handleUninstallPlugin(pl),
                        className: "sciauto-provider-danger-btn",
                      },
                      "卸载",
                    ),
                  ),
                ),
              ),
            ),

          h(
            "div",
            { className: "space-y-1.5 border-t pt-2" },
            h(
              "span",
              { className: "inline-flex items-center gap-1 text-[11px] font-medium text-muted-foreground" },
              h(GitBranchSvg, { className: "size-3" }),
              `订阅 Git 技能仓库 (${skillRepos.length})`,
            ),
            h(
              "div",
              { className: "flex gap-1.5" },
              h("input", {
                type: "url",
                "aria-label": "订阅公开 GitHub 技能仓库",
                "data-eco-input": "skill-repo-url",
                value: repoSubUrl,
                disabled: !writable,
                placeholder: "https://github.com/owner/skills-repo",
                onInput: (e) => setRepoSubUrl(e.target.value),
                onChange: (e) => setRepoSubUrl(e.target.value),
                className: "min-w-0 flex-1 rounded-lg border bg-background px-2 py-1 font-mono text-xs",
              }),
              h(
                "button",
                {
                  type: "button",
                  "data-eco-action": "add-skill-repo",
                  disabled: !writable || !repoSubUrl.trim() || Boolean(busyKey),
                  onClick: handleAddSkillRepo,
                  className: "sciauto-provider-outline-btn",
                },
                "添加源仓",
              ),
            ),
          ),
        ),

        /* Right Box: Standard mcpServers JSON Paste Batch Importer */
        h(
          "div",
          { className: "sciauto-eco-panel-box" },
          h(
            "div",
            { className: "flex flex-wrap items-center justify-between gap-2" },
            h(
              "span",
              { className: "inline-flex items-center gap-1.5 font-semibold text-foreground" },
              h(PlugMcpSvg, { className: "size-3.5" }),
              "导入 MCP 配置",
            ),
            h(
              "button",
              {
                type: "button",
                onClick: () => setMcpJsonText(SAMPLE_MCP_JSON),
                className: "sciauto-provider-ghost-btn",
              },
              "填入示例模板",
            ),
          ),
          h(
            "p",
            { className: "text-[11px] text-muted-foreground" },
            "直接粘贴 Claude / Codex / Antigravity 标准 mcpServers JSON（支持 stdio、http、sse）；内嵌 API Key 将自动剥离至 0600 凭据库。",
          ),
          h("textarea", {
            "aria-label": "粘贴 mcpServers JSON 配置",
            "data-eco-input": "mcp-json",
            rows: 7,
            disabled: !writable,
            value: mcpJsonText,
            onInput: (e) => setMcpJsonText(e.target.value),
            onChange: (e) => setMcpJsonText(e.target.value),
            placeholder: '{"mcpServers": {"my_server": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory"]}}}',
            className: "w-full rounded-lg border bg-background p-2 font-mono text-xs",
          }),
          mcpJsonPreview &&
            h(
              "div",
              { className: "flex flex-wrap gap-1.5" },
              mcpJsonPreview.map((p) =>
                h(
                  "span",
                  { key: p.name, className: "sciauto-chip font-mono" },
                  `${p.name} (${p.transport}${p.hasSecrets ? " · 含密钥将入库" : ""})`,
                ),
              ),
            ),
          h(
            "div",
            { className: "flex justify-end gap-2" },
            h(
              "button",
              {
                type: "button",
                "data-eco-action": "preview-mcp-json",
                disabled: !mcpJsonText.trim() || Boolean(busyKey),
                onClick: () => handleImportMcpJson(true),
                className: "sciauto-provider-outline-btn",
              },
              "预检条目",
            ),
            h(
              Button,
              {
                size: "sm",
                variant: "default",
                "data-eco-action": "import-mcp-json",
                disabled: !writable || !mcpJsonText.trim() || busyKey === "import-mcp-json",
                onClick: () => handleImportMcpJson(false),
                className: "rounded-full",
              },
              busyKey === "import-mcp-json" ? "导入中…" : "批量导入 MCP",
            ),
          ),
        ),
      ),

    /* =====================================================================
     * ZONE 3: First-Class Visual Skill & Full-Protocol MCP Creation + Export
     * =================================================================== */
    zone === "create" &&
      h(
        "div",
        { "data-eco-panel": "create", className: "space-y-3" },
        h(
          "div",
          { className: "sciauto-eco-two-col" },
          /* Card A: Native Visual SKILL.md Creator */
          h(
            "div",
            { className: "sciauto-eco-panel-box" },
            h(
              "div",
              { className: "flex flex-wrap items-center justify-between gap-2" },
              h(
                "span",
                { className: "inline-flex items-center gap-1.5 font-semibold text-foreground" },
                h(SparklesSvg, { className: "size-3.5" }),
                "在线新建 / 编辑自定义科研技能 (SKILL.md)",
              ),
              h(
                "button",
                {
                  type: "button",
                  onClick: () => setSkillBody((prev) => prev || SKILL_TEMPLATE_MD),
                  className: "sciauto-provider-ghost-btn",
                },
                "填入科研技能模板",
              ),
            ),
            h(
              "div",
              { className: "sciauto-provider-form-grid" },
              h(
                "label",
                { className: "sciauto-provider-field" },
                h("span", null, "技能名称"),
                h("input", {
                  type: "text",
                  "data-eco-input": "skill-name",
                  disabled: !writable,
                  value: skillName,
                  placeholder: "如：冷冻电镜剂量校准规程",
                  onInput: (e) => setSkillName(e.target.value),
                  onChange: (e) => setSkillName(e.target.value),
                }),
              ),
              h(
                "label",
                { className: "sciauto-provider-field" },
                h("span", null, "英文标识 slug（可选，自动生成）"),
                h("input", {
                  type: "text",
                  "data-eco-input": "skill-slug",
                  disabled: !writable,
                  value: skillSlug,
                  placeholder: "cryo-dose-calibration",
                  onInput: (e) => setSkillSlug(e.target.value),
                  onChange: (e) => setSkillSlug(e.target.value),
                  className: "font-mono",
                }),
              ),
              h(
                "label",
                { className: "sciauto-provider-field" },
                h("span", null, "保存范围"),
                h(
                  StudioSelect,
                  {
                    "aria-label": "自定义技能保存范围",
                    value: skillScope,
                    onChange: (e) => setSkillScope(e.target.value),
                    className: "rounded-lg border bg-background px-2 py-1 text-xs",
                  },
                  pid && h("option", { value: "project" }, "当前科研工程 (.agents/skills)"),
                  h("option", { value: "host" }, "本机全局技能库"),
                ),
              ),
              h(
                "label",
                { className: "sciauto-provider-field" },
                h("span", null, "方法学领域"),
                h(
                  StudioSelect,
                  {
                    "aria-label": "自定义技能领域",
                    value: skillDomain,
                    onChange: (e) => setSkillDomain(e.target.value),
                    className: "rounded-lg border bg-background px-2 py-1 text-xs",
                  },
                  h("option", { value: "computing" }, "科学计算与代码复现"),
                  h("option", { value: "literature" }, "文献检索与引文核查"),
                  h("option", { value: "statistics" }, "实验设计与统计推断"),
                  h("option", { value: "writing" }, "学术写作与同行评审"),
                  h("option", { value: "figure" }, "科学绘图与可视化"),
                ),
              ),
            ),
            h("input", {
              type: "text",
              "aria-label": "技能触发说明",
              "data-eco-input": "skill-description",
              disabled: !writable,
              value: skillDesc,
              placeholder: "一句话说明何时触发该技能及输入输出边界…",
              onInput: (e) => setSkillDesc(e.target.value),
              onChange: (e) => setSkillDesc(e.target.value),
              className: "w-full rounded-lg border bg-background px-2.5 py-1 text-xs",
            }),
            h("textarea", {
              "aria-label": "自定义技能 Markdown 正文",
              "data-eco-input": "skill-body",
              rows: 5,
              disabled: !writable,
              value: skillBody,
              placeholder: "# 技能标题\n编写步骤化科研核查规程与约束条件…",
              onInput: (e) => setSkillBody(e.target.value),
              onChange: (e) => setSkillBody(e.target.value),
              className: "w-full rounded-lg border bg-background p-2 font-mono text-xs",
            }),
            h(
              "div",
              { className: "flex justify-end" },
              h(
                Button,
                {
                  size: "sm",
                  variant: "default",
                  "data-eco-action": "create-skill",
                  disabled: !writable || !skillName.trim() || busyKey === "create-skill",
                  onClick: handleCreateSkill,
                  className: "rounded-full",
                },
                busyKey === "create-skill" ? "保存中…" : "保存自定义技能",
              ),
            ),
          ),

          /* Card B: Full-Protocol MCP Connector Creator (`stdio` / `http` / `sse`) */
          h(
            "div",
            { className: "sciauto-eco-panel-box" },
            h(
              "span",
              { className: "inline-flex items-center gap-1.5 font-semibold text-foreground" },
              h(PlugMcpSvg, { className: "size-3.5" }),
              "在线新增全协议 MCP 连接器 (stdio / http / sse)",
            ),
            h(
              "div",
              { className: "sciauto-provider-form-grid" },
              h(
                "label",
                { className: "sciauto-provider-field" },
                h("span", null, "MCP 服务标识"),
                h("input", {
                  type: "text",
                  "data-eco-input": "mcp-name",
                  disabled: !writable,
                  value: mcpName,
                  placeholder: "如：lab_pubmed_mcp",
                  onInput: (e) => setMcpName(e.target.value),
                  onChange: (e) => setMcpName(e.target.value),
                  className: "font-mono",
                }),
              ),
              h(
                "label",
                { className: "sciauto-provider-field" },
                h("span", null, "传输协议"),
                h(
                  StudioSelect,
                  {
                    "aria-label": "MCP 传输协议",
                    value: mcpTransport,
                    onChange: (e) => setMcpTransport(e.target.value),
                    className: "rounded-lg border bg-background px-2 py-1 text-xs",
                  },
                  h("option", { value: "stdio" }, "stdio（本机命令行子进程）"),
                  h("option", { value: "http" }, "http（Streamable HTTP /mcp）"),
                  h("option", { value: "sse" }, "sse（Server-Sent Events 远端流）"),
                ),
              ),
            ),
            h(
              "label",
              { className: "sciauto-provider-field" },
              h("span", null, mcpTransport === "stdio" ? "启动命令与参数（空格分隔）" : "远端服务 URL"),
              h("input", {
                type: "text",
                "data-eco-input": "mcp-endpoint",
                disabled: !writable,
                value: mcpEndpoint,
                placeholder:
                  mcpTransport === "stdio"
                    ? "python -m my_lab_mcp_server"
                    : mcpTransport === "http"
                      ? "https://api.example.org/mcp"
                      : "https://api.example.org/sse",
                onInput: (e) => setMcpEndpoint(e.target.value),
                onChange: (e) => setMcpEndpoint(e.target.value),
                className: "font-mono",
              }),
            ),
            h(
              "label",
              { className: "sciauto-provider-field" },
              h(
                "span",
                null,
                mcpTransport === "stdio"
                  ? "环境变量（可选，每行 KEY=VALUE，密钥自动转入 0600 凭据库）"
                  : "认证请求头（可选，如 Authorization: Bearer YOUR_TOKEN，自动脱敏入库）",
              ),
              h("textarea", {
                rows: 3,
                "data-eco-input": "mcp-secrets",
                disabled: !writable,
                value: mcpSecretLines,
                placeholder: mcpTransport === "stdio" ? "NCBI_API_KEY=YOUR_API_KEY" : "Authorization: Bearer YOUR_TOKEN",
                onInput: (e) => setMcpSecretLines(e.target.value),
                onChange: (e) => setMcpSecretLines(e.target.value),
                className: "w-full rounded-lg border bg-background p-2 font-mono text-xs",
              }),
            ),
            h(
              "div",
              { className: "flex flex-wrap items-center justify-between gap-2 pt-1" },
              h(
                "label",
                { className: "inline-flex items-center gap-1.5 text-xs text-muted-foreground cursor-pointer" },
                h("input", {
                  type: "checkbox",
                  checked: mcpProbeOnSave,
                  onChange: (e) => setMcpProbeOnSave(Boolean(e.target.checked)),
                }),
                "保存后立即探测 tools/list",
              ),
              h(
                Button,
                {
                  size: "sm",
                  variant: "default",
                  "data-eco-action": "create-mcp",
                  disabled: !writable || !mcpName.trim() || !mcpEndpoint.trim() || busyKey === "create-mcp",
                  onClick: handleCreateMcp,
                  className: "rounded-full",
                },
                busyKey === "create-mcp" ? "创建中…" : "创建 MCP 连接器",
              ),
            ),
          ),
        ),

        /* Card C: Clean Secret-Free Distributable Plugin `.zip` Exporter */
        h(
          "div",
          { className: "sciauto-eco-panel-box" },
          h(
            "div",
            { className: "flex flex-wrap items-center justify-between gap-2" },
            h(
              "span",
              { className: "inline-flex items-center gap-1.5 font-semibold text-foreground" },
              h(ShieldCheckSvg, { className: "size-3.5" }),
              `导出插件包 · 已选 ${exportCount} 项`,
            ),
            h(
              Button,
              {
                size: "sm",
                variant: "secondary",
                "data-eco-action": "export-plugin",
                disabled: Boolean(busyKey) || !exportCount,
                onClick: handleExportPlugin,
                className: "rounded-full",
              },
              busyKey === "export-plugin" ? "正在打包…" : "导出所选项 (.zip)",
            ),
          ),
          h(
            "div",
            { className: "sciauto-provider-form-grid" },
            h("input", {
              type: "text",
              "aria-label": "导出插件包名称",
              "data-eco-input": "export-name",
              value: exportName,
              onInput: (e) => setExportName(e.target.value),
              onChange: (e) => setExportName(e.target.value),
              placeholder: "sciauto-research-pack",
              className: "rounded-lg border bg-background px-2.5 py-1 font-mono text-xs",
            }),
            h("input", {
              type: "text",
              "aria-label": "导出插件包简介",
              "data-eco-input": "export-desc",
              value: exportDesc,
              onInput: (e) => setExportDesc(e.target.value),
              onChange: (e) => setExportDesc(e.target.value),
              placeholder: "课题组可共享的技能与 MCP 模板合集",
              className: "rounded-lg border bg-background px-2.5 py-1 text-xs",
            }),
          ),
          h("p", {className:"text-xs text-muted-foreground"}, "仅打包勾选项。技能只包含 SKILL.md，分享前请检查正文和指令中的敏感信息。"),
          (pid || localSkills.length > 0 || localConnectors.length > 0) &&
            h(
              "div",
              { className: "flex max-h-48 flex-wrap items-center gap-2 overflow-y-auto pt-0.5 text-xs" },
              localSkills.map((sk) =>
                h(
                  "label",
                  { key: "skill:"+sk.slug, className: "inline-flex items-center gap-1 sciauto-chip cursor-pointer" },
                  h("input", {
                    type: "checkbox",
                    "data-eco-export-skill": sk.slug,
                    checked: exportSkills[sk.slug] === true,
                    onChange: (e) => setExportSkills((prev) => ({ ...prev, [sk.slug]: Boolean(e.target.checked) })),
                  }),
                  sk.label || sk.name || sk.slug,
                ),
              ),
              localConnectors.map((cn) =>
                h(
                  "label",
                  { key: "mcp:"+cn.name, className: "inline-flex items-center gap-1 sciauto-chip cursor-pointer font-mono" },
                  h("input", {
                    type: "checkbox",
                    "data-eco-export-mcp": cn.name,
                    checked: exportMcps[cn.name] === true,
                    onChange: (e) => setExportMcps((prev) => ({ ...prev, [cn.name]: Boolean(e.target.checked) })),
                  }),
                  `MCP:${cn.name}`,
                ),
              ),
              pid && h(
                "label",
                { className: "inline-flex items-center gap-1 text-muted-foreground cursor-pointer" },
                h("input", {
                  type: "checkbox",
                  "data-eco-export-rules": "project",
                  checked: exportIncludeRules,
                  onChange: (e) => setExportIncludeRules(Boolean(e.target.checked)),
                }),
                "附带课题规则 (AGENTS.md)",
              ),
            ),
        ),
      ),
  );
}
