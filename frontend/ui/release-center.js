// Pure-MIT Zero-Telemetry In-App Release & What's New Center (`frontend/ui/release-center.js`)
// Shared 100% between Track A (Enhanced Desktop) and Track B (Clean-Room Open Shell).
// Local snapshots only on mount. A user gesture is required for the release check.
import * as jsxRt from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as iconsMod from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";

const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const React = jsxRt.n(),
  h = React.createElement;

const NullSvg = () => null;
const ShieldCheckSvg = iconsMod.ShieldCheckSvg || NullSvg;
const SparklesSvg = iconsMod.SparklesSvg || ShieldCheckSvg;
const RefreshSvg = iconsMod.RefreshSvg || NullSvg;
const CloseXSvg = iconsMod.CloseXSvg || NullSvg;
const LayersSvg = iconsMod.LayersSvg || SparklesSvg;
const TerminalSvg = iconsMod.TerminalSvg || SparklesSvg;

function maybePortal(vnode, anchorEl) {
  const portalFn = jsxRt.createPortal || React?.createPortal || null;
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

const RELEASES = "https://github.com/Frrrrred/SCIAuto/releases";
const WINDOWS_TAG = "v1.0.0-r13"; // Archived offline notes only. Never an update signal.
const WINDOWS_DOWNLOADS = [
  {"name": "SCIAuto-1.0.0-windows-x64-offline.exe", "zh": "离线安装包（含 Python）", "en": "Offline installer with Python"},
  {"name": "SCIAuto-1.0.0-windows-x64.exe", "zh": "轻量安装包", "en": "Lightweight installer"},
  {"name": "SCIAuto-1.0.0-windows-x64-offline-quick.zip", "zh": "离线免安装包", "en": "Offline portable ZIP"},
  {"name": "SCIAuto-1.0.0-windows-x64-quick.zip", "zh": "轻量免安装包", "en": "Lightweight portable ZIP"},
  {"name": "SHA256SUMS", "zh": "SHA256SUMS", "en": "SHA256SUMS"},
];

const OFFLINE_FALLBACK_PAYLOAD = {
  ok: true,
  productVersion: "1.0.0",
  channel: "desktop-stable",
  controlledWhitelistCount: 14,
  runtime: {
    engineMode: "local-python",
    containerMode: false,
    hostPairBridged: false,
    applicationCommit: "",
    wheelSha256: "",
    offlineZeroTelemetry: true,
    volumesProtected: true,
    zeroExternalProxyDependency: true,
  },
  verificationCommands: {
    desktopSelfCheck: "SCIAuto.exe --check",
    powershellVerify: [
      "& {",
      "$file = Get-Item -LiteralPath '.\\SCIAuto-1.0.0-windows-x64.exe' -ErrorAction Stop",
      "$actual = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256 -ErrorAction Stop).Hash",
      "$checks = Get-Content -LiteralPath .\\SHA256SUMS -ErrorAction Stop",
      "$entries = @($checks | Where-Object { $_.EndsWith('  ' + $file.Name) })",
      "if ($entries.Count -ne 1 -or $entries[0] -ne ($actual + '  ' + $file.Name)) { throw 'Verification failed' }",
      "'Verified'",
      "}",
    ].join("\n"),
    posixVerify: "sha256sum -c SHA256SUMS",
  },
  releases: [
    {
      version: "1.0.0",
      tag: WINDOWS_TAG,
      date: "2026-12-17",
      channel: "stable",
      zh: {
        title: "SCIAuto v1.0.0-r13 — 连接 Codex，在会话中检索论文",
        tagline: "检查官方模型的连接条件，在对话里指定检索来源，逐项核对结果。",
        highlights: [
          "Windows 可从独立安装、桌面应用、PATH 和 npm 包定位原生 Codex。使用 ChatGPT Official 前，在模型设置中检查程序、登录和聚合配置。",
          "选用支持工具调用的模型和单智能体逐步确认模式。试试“联网检索 machine learning，只查 Crossref 和 arXiv，每个来源一条，列出标题和标识符”。",
          "原生文献检索默认并行查询 Crossref、OpenAlex、Europe PMC 和 arXiv。展开步骤查看每个来源的命中、空结果、限流或超时。",
          "技能提供检索指引。需要外部工具时，先核对可信连接器，再从「本轮 MCP」选择并按提示批准。发送后清除选择。",
          "SCIAutoMemory 1.1.0-r1 默认关闭。Docker 的 Linux amd64 镜像可用 SCIAuto.exe --download-memory 单独导入。",
          "离线安装包包含 Python，官方渠道另需本机 Codex、有效登录和已启用的聚合。Docker 容器网络与宿主独立。快速响应、单轮直答和容器沙箱权限下不可使用上述科研联网工具。",
          "网页搜索默认使用 Wiby 的独立静态网站索引，可指定 Wikipedia。覆盖有限，遇到登录或验证页时停止读取。",
        ],
      },
      en: {
        title: "SCIAuto v1.0.0-r13 — Connect Codex and search papers in chat",
        tagline: "Check the official model connection, choose literature sources and review results by source.",
        highlights: [
          "Windows locates native Codex in standalone installations, the desktop app, PATH and npm packages. Check the executable, sign-in and aggregation settings before using ChatGPT Official.",
          "Choose a tool-capable model and single-agent mode with step-by-step approval. Try “Search Crossref and arXiv for machine learning. Give one title and identifier per source.”",
          "Native literature search queries Crossref, OpenAlex, Europe PMC and arXiv concurrently by default. Expand a step to see matches, empty results, rate limits or timeouts for each source.",
          "Skills guide searches. To use an external tool, verify the trusted connector, select it for this turn in MCP and approve when prompted. Sending clears the selection.",
          "SCIAutoMemory 1.1.0-r1 is off by default. Use SCIAuto.exe --download-memory to import the separate Linux amd64 Docker image.",
          "The offline installer includes Python. The official route requires local Codex, sign-in and active aggregation. Docker networking is separate. Quick responses, single-turn direct answers and container sandbox permissions exclude these online research tools.",
          "Web search uses Wiby for independent static sites or Wikipedia on request. Coverage is limited. Reading stops at sign-in and verification pages.",
        ],
      },
    },
  ],
};

const UI_COPY = {
  zh: {
    heading: "版本与更新中心",
    subHeading: "版本记录保存在本机。仅在手动检查时向 GitHub 查询正式版，不自动下载或安装。",
    engineDocker: "本地 Docker 四角色沙箱",
    engineLocal: "本机 Python 原生引擎",
    hostPairActive: "HostPair TLS 配对桥已连通",
    hostPairDirect: "本机原生直连",
    zeroTelemetry: "离线零遥测 (0 Telemetry)",
    volumesSafe: "保留项目数据卷",
    zeroExtDep: "0 外部代理依赖",
    commitLabel: "构建提交",
    wheelLabel: "Wheel SHA-256",
    missingBuild: "未提供",
    trialLabel: "隔离试用",
    installRecord: "安装记录",
    filterAll: "全部里程碑版本",
    filterTip: "按里程碑版本号筛选更新记录",
    refreshLabel: "刷新运行态",
    refreshTip: "重新读取本地运行态版本与自检指纹",
    langZhTip: "切换为简体中文版本说明",
    langEnTip: "Switch release notes to English",
    highlightsTitle: "核心亮点 (Highlights)",
    breakthroughsTitle: "关键能力演进（痛点 → 机制 → 可核对收益）",
    painTag: "科研痛点",
    mechTag: "核心机制",
    resultTag: "可核对结果",
    jumpTipPrefix: "直达工作区：",
    benchTitle: "量化实测基线 (Measured Baseline)",
    colScenario: "实测场景",
    colBefore: "优化前 / 传统方案",
    colAfter: "当前实测表现",
    colChange: "关键变化",
    secTitle: "安全加固、数据保护与溯源保证",
    limTitle: "适用边界与已知限制",
    verifyTitle: "Windows x64 升级与可选校验",
    verifyDesc: "更新检查只核对发布信息，未验证下载到本机的文件。请从官方发布页获取安装包。先保存草稿，等待任务结束，从托盘停止服务并正常退出，备份工程、配置和记忆数据卷，再运行安装包。仅沿用可信的 desktop.env。",
    cmdSelfCheck: "启动并检查已配置的本地服务",
    cmdPowershell: "可选 · 自动校验轻量安装包（与同版 SHA256SUMS 放在一起，PowerShell）",
    buildDetails: "构建详情",
    cmdPosix: "Linux / macOS 校验清单核对 (POSIX)",
    copyBtn: "复制命令",
    copiedBtn: "已复制",
    copyFailed: "复制失败，请手动选择命令",
    copyTip: "复制校验命令到系统剪贴板",
    badgeTip: "检查更新、选择版本或查看更新日志",
    badgeSuffix: "更新",
    badgeLive: "有更新",
    check: "检查更新",
    browse: "在 GitHub 选择版本",
    notes: "更新日志",
    archive: "历史版本下载",
    downloads: "Windows x64 安装包与校验清单",
    updateText: {
      unchecked:"尚未检查更新。",
      checking:"正在检查 GitHub 正式版…",
      available:"可更新至",
      current:"没有更新的正式版。",
      unknown:"无法核对本机版本，请在发布页手动比对。",
      offline:"未能连接发布服务。请检查网络后重试。",
      invalid:"发布信息未通过核验。请稍后重试。",
      expired:"上次结果已过期，请重新检查。",
      trial:"隔离试用仅提供离线版本信息。",
      unsupported:"当前服务不支持在线检查，可手动查看发布页。",
    },
    modalLabel: "SCIAuto 版本与更新中心",
    closeModalLabel: "关闭版本与更新中心",
    closeModalTip: "关闭窗口 (Esc)",
  },
  en: {
    heading: "Release & What's New Center",
    subHeading: "Release notes are local. Only a manual check queries GitHub. No automatic downloads or installs.",
    engineDocker: "Local 4-Role Docker Sandbox",
    engineLocal: "Native Local Python Engine",
    hostPairActive: "HostPair TLS Bridge Connected",
    hostPairDirect: "Direct Local Loopback",
    zeroTelemetry: "Offline Zero-Telemetry",
    volumesSafe: "Project volumes retained",
    zeroExtDep: "0 External Proxy Dependencies",
    commitLabel: "Build Commit",
    wheelLabel: "Wheel SHA-256",
    missingBuild: "Unavailable",
    trialLabel: "Isolated trial",
    installRecord: "Installation record",
    filterAll: "All Milestone Releases",
    filterTip: "Filter changelog entries by release version",
    refreshLabel: "Refresh Status",
    refreshTip: "Reload local runtime build and integrity snapshot",
    langZhTip: "切换为简体中文版本说明",
    langEnTip: "Switch release notes to English",
    highlightsTitle: "Highlights",
    breakthroughsTitle: "Key Breakthroughs (Pain → Mechanism → Verifiable Result)",
    painTag: "Research Pain",
    mechTag: "Mechanism",
    resultTag: "Verifiable Result",
    jumpTipPrefix: "Jump to workspace: ",
    benchTitle: "Measured Baseline",
    colScenario: "Scenario",
    colBefore: "Before",
    colAfter: "After",
    colChange: "Change",
    secTitle: "Security, Data Protection & Provenance",
    limTitle: "Scope & Known Limitations",
    verifyTitle: "Windows x64 upgrade and optional verification",
    verifyDesc: "The check verifies release metadata only. Get the installer from the official release page. Save drafts and wait for jobs to finish. Stop the service and exit from the tray. Back up projects, settings and memory volumes before running the installer. Reuse only a trusted desktop.env.",
    cmdSelfCheck: "Start and check the configured local service",
    cmdPowershell: "Optional · Check the lightweight installer alongside its matching SHA256SUMS (PowerShell)",
    buildDetails: "Build details",
    cmdPosix: "Linux / macOS Checksum Manifest Verify (POSIX)",
    copyBtn: "Copy",
    copiedBtn: "Copied",
    copyFailed: "Copy failed. Select the command manually.",
    copyTip: "Copy verification command to clipboard",
    badgeTip: "Check for updates, choose a version or read release notes",
    badgeSuffix: "Update",
    badgeLive: "Update available",
    check: "Check for updates",
    browse: "Choose a release on GitHub",
    notes: "Release notes",
    archive: "Archived downloads",
    downloads: "Windows x64 packages and checksums",
    updateText: {
      unchecked:"No check yet.",
      checking:"Checking stable releases on GitHub…",
      available:"Update available",
      current:"No newer stable release found.",
      unknown:"Could not verify this build. Compare versions on the releases page.",
      offline:"Release service unavailable. Check the connection and retry.",
      invalid:"Could not verify release details. Please retry later.",
      expired:"Previous check expired. Check again.",
      trial:"Only local release notes are available in an isolated trial.",
      unsupported:"This service cannot check online. You can browse releases manually.",
    },
    modalLabel: "SCIAuto Release & What's New Center",
    closeModalLabel: "Close Release Center",
    closeModalTip: "Close dialog (Esc)",
  },
};

async function withDeadline(promise, ms) {
  let timer;
  try {
    return await Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(reject, ms); })]);
  } finally {
    clearTimeout(timer);
  }
}

async function localReleaseSnapshot(request) {
  try {
    return await withDeadline(request("release-info", {project:"",op:"snapshot",args:{}}), 10000);
  } catch (error) {
    if (!/本地请求|未知|404|route/i.test(String(error?.message || ""))) throw error;
    return withDeadline(request("lab-resources", {
      project:"default",op:"v14-release-info",args:{op:"snapshot"},
    }), 10000);
  }
}

async function callReleaseInfoRpc(request) {
  if (typeof request !== "function") return OFFLINE_FALLBACK_PAYLOAD;
  try {
    const res = await localReleaseSnapshot(request);
    if (res && Array.isArray(res.releases) && res.releases.length > 0) return res;
  } catch { /* Only embedded historical notes are available. */ }
  return OFFLINE_FALLBACK_PAYLOAD;
}

function revision(tag) {
  if (typeof tag !== "string") return 0;
  const match = /^v1\.0\.0-r([1-9][0-9]{0,5})$/.exec(tag);
  return match ? Number(match[1]) : 0;
}

function verifiedDownloads(update) {
  const {assets, latestTag, releaseUrl} = update;
  return releaseUrl === RELEASES + "/tag/" + latestTag &&
    Array.isArray(assets) && assets.length === WINDOWS_DOWNLOADS.length &&
    WINDOWS_DOWNLOADS.every(({name}) => assets.includes(name));
}

function releaseAge(update) {
  const checked = update.lastSuccessAt;
  if (!Number.isSafeInteger(checked) || checked !== update.checkedAt) return -1;
  return Date.now() / 1000 - checked;
}

function checkedRelease(update, currentTag) {
  const latest = revision(update.latestTag);
  const age = releaseAge(update);
  if (!latest || !currentTag || age < 0) return {status:"invalid", currentTag};
  if (age >= 3600) return {status:"expired", currentTag};
  const newer = latest > revision(currentTag);
  if (newer !== (update.status === "available")) return {status:"invalid", currentTag};
  if (newer && !verifiedDownloads(update)) return {status:"invalid", currentTag};
  return {status:update.status, currentTag, latestTag:update.latestTag, expires:(update.checkedAt + 3600) * 1000};
}

function releaseSummary(data, previousTag) {
  const currentTag = revision(data.currentTag) ? data.currentTag : "";
  if (previousTag && currentTag && previousTag !== currentTag) return {status:"invalid", currentTag:previousTag};
  if (["available","current"].includes(data.status)) return checkedRelease(data, currentTag);
  const status = ["unchecked","unknown","offline"].includes(data.status) ? data.status : "invalid";
  return {status, currentTag:currentTag || previousTag};
}

// Never infer availability from the bundled changelog, the product version, or a download URL alone.
function readUpdate(reply, previousTag) {
  if (reply?.runtime?.isolatedTrial === true) return {status:"trial"};
  if (!reply?.update && previousTag === undefined) return {status:"unsupported"};
  if (reply?.ok !== true || !reply.update) return {status:"invalid", currentTag:previousTag};
  return releaseSummary(reply.update, previousTag);
}

async function manualCheck(request, currentTag) {
  try {
    const reply = await withDeadline(request("release-info", {project:"",op:"check-update",args:{}}), 45000);
    return readUpdate(reply, currentTag || "");
  } catch {
    return {status:"offline", currentTag};
  }
}

// One local snapshot per host. Settings and the rail share checks, never project data.
const releaseStores = new WeakMap();
function createReleaseStore(request) {
  const listeners = new Set();
  let state = {loading:false, payload:null, update:{status:"unchecked"}};
  function publish(next) {
    state = {...state, ...next};
    listeners.forEach(listener => listener());
  }
  async function refresh() {
    if (state.loading || state.update.status === "checking") return;
    publish({loading:true});
    const payload = await callReleaseInfoRpc(request);
    publish({payload, loading:false, update:readUpdate(payload)});
  }
  async function check() {
    if (state.loading || !state.payload || ["checking","trial","unsupported"].includes(state.update.status)) return;
    const {currentTag} = state.update;
    publish({update:{status:"checking", currentTag}});
    publish({update:await manualCheck(request, currentTag)});
  }
  return {
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    snapshot:() => state,
    expire(update) {
      if (update === state.update) publish({update:{status:"expired", currentTag:update.currentTag}});
    },
    refresh, check,
  };
}

function storeFor(request) {
  if (typeof request !== "function") return createReleaseStore(null);
  if (!releaseStores.has(request)) releaseStores.set(request, createReleaseStore(request));
  return releaseStores.get(request);
}

export function preloadReleaseInfo(request) {
  return storeFor(request).refresh();
}

function useRelease(request, readSnapshot = true) {
  const store = React.useMemo(() => storeFor(request), [request]);
  const state = React.useSyncExternalStore(store.subscribe, store.snapshot);
  const {update} = state;
  React.useEffect(() => {
    if (readSnapshot && !store.snapshot().payload) void store.refresh();
  }, [store, readSnapshot]);
  React.useEffect(() => {
    if (!update.expires) return;
    const timer = setTimeout(() => store.expire(update), Math.max(0, update.expires - Date.now()));
    return () => clearTimeout(timer);
  }, [store, update]);
  return {...state, refresh:store.refresh, check:store.check};
}

function packageLinks(tag, lang) {
  return WINDOWS_DOWNLOADS.map(({name, zh, en}) => h("a", {
    key:name, href:RELEASES+"/download/"+tag+"/"+name,
    target:"_blank", rel:"noopener noreferrer", className:"underline",
  }, lang === "en" ? en : zh));
}

function UpdateActions({release,copy,lang}) {
  const {update,loading,check} = release;
  const {status,latestTag} = update;
  const checking = status === "checking";
  const live = status === "available";
  return h("section", {"aria-label":copy.check, className:"sciauto-release-badges-row"},
    h(Button, {type:"button", size:"sm", variant:"outline","data-release-check":"true",
      "aria-busy":checking, disabled:loading || checking || !release.payload || ["trial","unsupported"].includes(status),
      className:"sciauto-release-refresh-btn", onClick:check},
      h(RefreshSvg, {className:"sciauto-release-icon-sm"}), copy.check),
    h("span",{role:"status","data-update-status":"true"},copy.updateText[status], live && " "+latestTag),
    status !== "trial" && h("a",{href:RELEASES, target:"_blank",rel:"noopener noreferrer",className:"underline"},copy.browse),
    live && h("div",{className:"space-y-1","data-release-downloads":latestTag},
      h("strong",null,copy.downloads),
      h("div",{className:"flex flex-wrap gap-2"},packageLinks(latestTag,lang)),
      h("p",{className:"sciauto-release-subheading"},copy.verifyDesc)));
}

async function copyTextSafe(text) {
  const val = String(text || "");
  if (!val) return false;
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(val);
      return true;
    }
  } catch {
    // Fallback below
  }
  try {
    if (typeof document !== "undefined" && document.body && typeof document.createElement === "function") {
      const ta = document.createElement("textarea");
      ta.value = val;
      ta.setAttribute("readonly", "true");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select?.();
      const ok = typeof document.execCommand === "function" ? document.execCommand("copy") : false;
      ta.parentNode?.removeChild(ta);
      return Boolean(ok);
    }
  } catch {
    return false;
  }
  return false;
}

function buildFingerprint(field, label, value, missing) {
  // Older servers can return unvalidated profile fields and placeholder digests.
  const size = field === "applicationCommit" ? 40 : 64;
  const valid = typeof value === "string" && value.length === size &&
    /^[a-f0-9]+$/i.test(value) && !/^0+$/.test(value);
  return h(
    "span", { className: "sciauto-release-fingerprint" },
    label,
    h("code", { className: "sciauto-release-mono", "data-release-fingerprint": field }, valid ? value : missing),
  );
}

export function ReleaseCenterPanel({
  project = null,
  request,
  initialLang = "zh",
  compact = false,
  onNavigateWorkspace,
}) {
  const [lang, setLang] = React.useState(initialLang === "en" ? "en" : "zh");
  const [versionFilter, setVersionFilter] = React.useState("all");
  const release = useRelease(request);
  const payload = release.payload || OFFLINE_FALLBACK_PAYLOAD;
  const [clipboard, setClipboard] = React.useState(null);
  const copyTimerRef = React.useRef(null);

  React.useEffect(() => () => clearTimeout(copyTimerRef.current), []);

  const copy = UI_COPY[lang] || UI_COPY.zh;
  const rt = payload?.runtime || {};
  const releases = Array.isArray(payload?.releases) && payload.releases.length > 0
    ? payload.releases
    : OFFLINE_FALLBACK_PAYLOAD.releases;
  const visibleReleases = versionFilter === "all"
    ? releases
    : releases.filter((r) => String(r.version) === String(versionFilter));
  const cmds = payload?.verificationCommands || OFFLINE_FALLBACK_PAYLOAD.verificationCommands;

  const versionOptions = [
    ["all", copy.filterAll],
    ...releases.map((r) => [String(r.version), `${r.tag || `v${r.version}`} (${r.date})`]),
  ];

  const handleJump = (route, routeTab) => {
    if (typeof onNavigateWorkspace === "function") {
      onNavigateWorkspace(route, routeTab || "");
      return;
    }
    if (typeof window !== "undefined" && typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
      window.dispatchEvent(new CustomEvent("sciauto-release-navigate", { detail: { route, routeTab: routeTab || "" } }));
    }
  };

  const handleCopy = async (key, cmdText) => {
    const ok = await copyTextSafe(cmdText);
    setClipboard({key,ok});
    if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    copyTimerRef.current = setTimeout(() => setClipboard(null), 2400);
  };

  return h(
    "section",
    {
      "data-release-center": "true",
      "data-release-lang": lang,
      "aria-label": copy.heading,
      className: compact ? "sciauto-release-hub sciauto-release-compact" : "sciauto-release-hub",
    },
    // 1. Header Identity & Runtime Integrity Card
    h(
      "div",
      { "data-release-integrity-card": "true", className: "sciauto-release-hero" },
      h(
        "div",
        { className: "sciauto-release-hero-top" },
        h(
          "div",
          { className: "sciauto-release-title-group" },
          h(
            "div",
            { className: "sciauto-release-title-row" },
            h(ShieldCheckSvg, { className: "sciauto-release-icon-accent" }),
            h("h2", { className: "sciauto-release-heading" }, copy.heading),
            h(
              "span",
              { "data-release-version-pill": "true", className: "sciauto-release-ver-chip" },
              release.update.currentTag || `v${payload?.productVersion || "1.0.0"}`,
            ),
          ),
          h("p", { className: "sciauto-release-subheading" }, copy.subHeading),
        ),
        h(
          "div",
          { className: "sciauto-release-controls" },
          h(
            "div",
            { role: "group", "aria-label": "Release language selector", className: "sciauto-segmented" },
            h(
              "button",
              {
                type: "button",
                "data-release-lang-btn": "zh",
                "data-active": String(lang === "zh"),
                "data-sciauto-tip": copy.langZhTip,
                onClick: () => setLang("zh"),
                className: "sciauto-segmented-btn",
              },
              "简体中文",
            ),
            h(
              "button",
              {
                type: "button",
                "data-release-lang-btn": "en",
                "data-active": String(lang === "en"),
                "data-sciauto-tip": copy.langEnTip,
                onClick: () => setLang("en"),
                className: "sciauto-segmented-btn",
              },
              "English",
            ),
          ),
          h(StudioSelect, {
            "aria-label": copy.filterTip,
            "data-release-version-filter": "true",
            "data-sciauto-tip": copy.filterTip,
            value: versionFilter,
            options: versionOptions,
            onChange: (ev) => setVersionFilter(String(ev?.target?.value || "all")),
            className: "sciauto-release-filter-trigger",
          }),
          h(
            Button,
            {
              type: "button",
              size: "sm",
              variant: "outline",
            disabled: release.loading || release.update.status === "checking",
              "data-release-refresh": "true",
              "data-sciauto-tip": copy.refreshTip,
            onClick: release.refresh,
              className: "sciauto-release-refresh-btn",
            },
            h(RefreshSvg, { className: "sciauto-release-icon-sm" }),
            h("span", null, copy.refreshLabel),
          ),
        ),
      ),
      h(UpdateActions, {release,copy,lang}),
      h(
        "div",
        { className: "sciauto-release-badges-row" },
        rt.isolatedTrial === true && h(
          "span",
          { "data-release-trial": "true", className: "sciauto-release-status-pill", "data-tone": "primary" },
          copy.trialLabel,
        ),
        h(
          "span",
          { className: "sciauto-release-status-pill", "data-tone": "primary" },
          rt.containerMode ? copy.engineDocker : copy.engineLocal,
        ),
        h(
          "span",
          { className: "sciauto-release-status-pill", "data-tone": rt.hostPairBridged ? "ok" : "neutral" },
          rt.hostPairBridged ? copy.hostPairActive : copy.hostPairDirect,
        ),
        h(
          "span",
          { className: "sciauto-release-status-pill", "data-tone": "ok" },
          copy.zeroTelemetry,
        ),
        h(
          "span",
          { className: "sciauto-release-status-pill", "data-tone": "ok" },
          copy.volumesSafe,
        ),
        h(
          "span",
          { className: "sciauto-release-status-pill", "data-tone": "neutral" },
          copy.zeroExtDep,
        ),
        rt.isolatedTrial !== true && rt.buildSource === "setup-profile" && h(
          "span", { className: "sciauto-release-status-pill", "data-tone": "neutral" }, copy.installRecord,
        ),
        h("details", { "data-release-build-details":"true", className:"sciauto-release-build-details" },
          h("summary", null, copy.buildDetails),
          h("div", {className:"sciauto-release-badges-row"},
            buildFingerprint("applicationCommit", copy.commitLabel, rt.applicationCommit, copy.missingBuild),
            buildFingerprint("wheelSha256", copy.wheelLabel, rt.wheelSha256, copy.missingBuild))),
      ),
    ),

    // 2. Bilingual Milestone Release Timeline
    h(
      "div",
      { className: "sciauto-release-timeline" },
      h("h3",{className:"sciauto-release-heading"},copy.notes),
      visibleReleases.map((entry) => {
        const loc = entry[lang] || entry.zh || entry.en || {};
        const highlights = Array.isArray(loc.highlights) ? loc.highlights : [];
        const breakthroughs = Array.isArray(loc.breakthroughs) ? loc.breakthroughs : [];
        const benchmarks = Array.isArray(loc.benchmarks) ? loc.benchmarks : [];
        const safetyItems = Array.isArray(loc.securityAndDataSafety) ? loc.securityAndDataSafety : [];
        const limitItems = Array.isArray(loc.limitations) ? loc.limitations : [];

        return h(
          "article",
          {
            key: entry.version,
            "data-release-card": entry.version,
            className: "sciauto-release-card",
          },
          h(
            "header",
            { className: "sciauto-release-card-head" },
            h(
              "div",
              { className: "sciauto-release-card-meta" },
              h("span", { className: "sciauto-release-ver-tag" }, entry.tag || `v${entry.version}`),
              h("time", { dateTime: entry.date, className: "sciauto-release-date" }, entry.date),
              entry.channel && h("span", { className: "sciauto-release-channel-tag" }, entry.channel),
            ),
            h("h3", { className: "sciauto-release-card-title" }, loc.title || `SCIAuto v${entry.version}`),
            loc.tagline && h("p", { className: "sciauto-release-card-tagline" }, loc.tagline),
          ),

          highlights.length > 0 &&
            h(
              "div",
              { className: "sciauto-release-section" },
              h("h4", { className: "sciauto-release-sec-title" }, copy.highlightsTitle),
              h(
                "ul",
                { className: "sciauto-release-bullet-list" },
                highlights.map((item, idx) => h("li", { key: idx, className: "sciauto-release-bullet-item" }, item)),
              ),
            ),

          breakthroughs.length > 0 &&
            h(
              "div",
              { className: "sciauto-release-section" },
              h("h4", { className: "sciauto-release-sec-title" }, copy.breakthroughsTitle),
              h(
                "div",
                { className: "sciauto-release-bt-grid" },
                breakthroughs.map((bt, idx) =>
                  h(
                    "div",
                    { key: idx, className: "sciauto-release-bt-card" },
                    h(
                      "div",
                      { className: "sciauto-release-bt-top" },
                      h("strong", { className: "sciauto-release-bt-name" }, bt.title),
                      bt.route &&
                        bt.routeLabel &&
                        h(
                          "button",
                          {
                            type: "button",
                            "data-release-jump-route": bt.route,
                            "data-release-jump-tab": bt.routeTab || "",
                            "data-sciauto-tip": `${copy.jumpTipPrefix}${bt.routeLabel}`,
                            onClick: () => handleJump(bt.route, bt.routeTab),
                            className: "sciauto-release-jump-btn",
                          },
                          h("span", null, bt.routeLabel),
                          h("span", { "aria-hidden": "true" }, "→"),
                        ),
                    ),
                    h(
                      "dl",
                      { className: "sciauto-release-bt-triad" },
                      bt.pain &&
                        h(
                          "div",
                          { className: "sciauto-release-bt-row" },
                          h("dt", { className: "sciauto-release-bt-dt", "data-step": "pain" }, copy.painTag),
                          h("dd", { className: "sciauto-release-bt-dd" }, bt.pain),
                        ),
                      bt.mechanism &&
                        h(
                          "div",
                          { className: "sciauto-release-bt-row" },
                          h("dt", { className: "sciauto-release-bt-dt", "data-step": "mech" }, copy.mechTag),
                          h("dd", { className: "sciauto-release-bt-dd" }, bt.mechanism),
                        ),
                      bt.result &&
                        h(
                          "div",
                          { className: "sciauto-release-bt-row" },
                          h("dt", { className: "sciauto-release-bt-dt", "data-step": "result" }, copy.resultTag),
                          h("dd", { className: "sciauto-release-bt-dd" }, bt.result),
                        ),
                    ),
                  ),
                ),
              ),
            ),

          benchmarks.length > 0 &&
            h(
              "div",
              { className: "sciauto-release-section" },
              h("h4", { className: "sciauto-release-sec-title" }, copy.benchTitle),
              h(
                "div",
                { className: "sciauto-release-table-wrap" },
                h(
                  "table",
                  { "data-release-benchmark-table": "true", className: "sciauto-release-table" },
                  h(
                    "thead",
                    null,
                    h(
                      "tr",
                      null,
                      h("th", null, copy.colScenario),
                      h("th", null, copy.colBefore),
                      h("th", null, copy.colAfter),
                      h("th", null, copy.colChange),
                    ),
                  ),
                  h(
                    "tbody",
                    null,
                    benchmarks.map((row, idx) =>
                      h(
                        "tr",
                        { key: idx },
                        h("td", { className: "sciauto-release-td-strong" }, row.scenario),
                        h("td", { className: "sciauto-release-td-muted" }, row.before),
                        h("td", null, row.after),
                        h(
                          "td",
                          null,
                          h("span", { className: "sciauto-release-delta-chip" }, row.change),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),

          (safetyItems.length > 0 || limitItems.length > 0) &&
            h(
              "div",
              { className: "sciauto-release-gov-grid" },
              safetyItems.length > 0 &&
                h(
                  "div",
                  { className: "sciauto-release-gov-box" },
                  h(
                    "h4",
                    { className: "sciauto-release-sec-title" },
                    h(ShieldCheckSvg, { className: "sciauto-release-icon-sm" }),
                    h("span", null, copy.secTitle),
                  ),
                  h(
                    "ul",
                    { className: "sciauto-release-bullet-list" },
                    safetyItems.map((s, idx) => h("li", { key: idx, className: "sciauto-release-bullet-item" }, s)),
                  ),
                ),
              limitItems.length > 0 &&
                h(
                  "div",
                  { className: "sciauto-release-gov-box" },
                  h(
                    "h4",
                    { className: "sciauto-release-sec-title" },
                    h(LayersSvg, { className: "sciauto-release-icon-sm" }),
                    h("span", null, copy.limTitle),
                  ),
                  h(
                    "ul",
                    { className: "sciauto-release-bullet-list" },
                    limitItems.map((lim, idx) => h("li", { key: idx, className: "sciauto-release-bullet-item" }, lim)),
                  ),
                ),
            ),
        );
      }),
    ),

    // All links are pinned locally. No network request until the user opens one.
    h(
      "div",
      { "data-release-verify-card": "true", className: "sciauto-release-verify-card" },
      h(
        "div",
        { className: "sciauto-release-verify-head" },
        h(TerminalSvg, { className: "sciauto-release-icon-accent" }),
        h("div", null,
          h("h3", { className: "sciauto-release-verify-title" }, copy.verifyTitle),
          h("div", { className: "flex flex-wrap gap-2" },
            release.update.status === "unsupported" && payload !== OFFLINE_FALLBACK_PAYLOAD && h("details",{className:"sciauto-disclosure"},
              h("summary",null,copy.archive+" · "+WINDOWS_TAG),
              h("div",{className:"flex flex-wrap gap-2"},packageLinks(WINDOWS_TAG,lang))),
            h("a", {
              href:"https://github.com/Frrrrred/SCIAuto/releases/tag/sciautomemory-v1.1.0-r1",
              target:"_blank", rel:"noopener noreferrer", className:"underline",
            }, "SCIAutoMemory 1.1.0-r1 · Linux amd64")),
          h("p", { className: "sciauto-release-subheading" }, copy.verifyDesc),
        ),
      ),
      h(
        "div",
        { className: "sciauto-release-cmd-list" },
        [
          ["desktopSelfCheck", copy.cmdSelfCheck, cmds.desktopSelfCheck],
          ["powershellVerify", copy.cmdPowershell, cmds.powershellVerify],
          ["posixVerify", copy.cmdPosix, cmds.posixVerify],
        ].map(([key, label, cmdStr]) =>
          cmdStr
            ? h(
                "div",
                { key, className: "sciauto-release-cmd-row" },
                h(
                  "div",
                  { className: "sciauto-release-cmd-info" },
                  h("span", { className: "sciauto-release-cmd-label" }, label),
                  h("code", { className: "sciauto-release-cmd-code" }, cmdStr),
                ),
                h(
                  Button,
                  {
                    type: "button",
                    size: "sm",
                    variant: "outline",
                    "data-release-copy-cmd": key,
                    "data-sciauto-tip": copy.copyTip,
                    onClick: () => handleCopy(key, cmdStr),
                    className: "sciauto-release-copy-btn",
                  },
                  clipboard?.key === key ? (clipboard.ok ? copy.copiedBtn : copy.copyFailed) : copy.copyBtn,
                ),
              )
            : null,
        ),
      ),
    ),
  );
}

export function ReleaseBadgeModalTrigger({
  project = null,
  request,
  preload = false,
  onNavigateWorkspace,
  versionLabel = "1.0.0",
  lang = "zh",
}) {
  const [open, setOpen] = React.useState(false);
  const triggerRef = React.useRef(null);
  const copy = UI_COPY[lang === "en" ? "en" : "zh"];
  const {update} = useRelease(request, preload);
  const live = update.status === "available";
  const tip = live ? copy.updateText.available+" "+update.latestTag : copy.badgeTip;

  React.useEffect(() => {
    if (!open || typeof window === "undefined" || typeof window.addEventListener !== "function") return undefined;
    const onKey = (ev) => {
      if (ev.key === "Escape") {
        ev.preventDefault?.();
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const modalNode = open
    ? h(
        "div",
        {
          role: "dialog",
          "aria-modal": "true",
          "aria-label": copy.modalLabel,
          "data-release-modal": "true",
          onClick: (ev) => {
            if (ev.target === ev.currentTarget) setOpen(false);
          },
          className: "sciauto-release-modal-backdrop",
        },
        h(
          "div",
          { className: "sciauto-release-modal-sheet" },
          h(
            "div",
            { className: "sciauto-release-modal-bar" },
            h(
              "span",
              { className: "sciauto-release-modal-title" },
              h(ShieldCheckSvg, { className: "sciauto-release-icon-accent" }),
              h("span", null, copy.modalLabel+" · "+(update.currentTag || "v"+versionLabel)),
            ),
            h(
              "button",
              {
                type: "button",
                "aria-label": copy.closeModalLabel,
                "data-release-modal-close": "true",
                "data-sciauto-tip": copy.closeModalTip,
                onClick: () => setOpen(false),
                className: "sciauto-release-modal-close",
              },
              h(CloseXSvg, { className: "sciauto-release-icon-sm" }),
            ),
          ),
          h(
            "div",
            { className: "sciauto-release-modal-body" },
            h(ReleaseCenterPanel, {
              project,
              request,
              initialLang: lang,
              compact: true,
              onNavigateWorkspace: (route, routeTab) => {
                setOpen(false);
                onNavigateWorkspace?.(route, routeTab);
              },
            }),
          ),
        ),
      )
    : null;

  return h(
    React.Fragment,
    null,
    h(
      "button",
      {
        ref: triggerRef,
        type: "button",
        "data-release-badge-trigger": "true",
        "data-sciauto-tip": tip,
        "data-update-available": String(live),
        "aria-haspopup": "dialog",
        "aria-expanded": String(open),
        onClick: () => setOpen((prev) => !prev),
        className: "sciauto-release-rail-pill",
      },
      live && h("span", { "aria-hidden":"true", "data-update-indicator":"true", className:"sciauto-release-rail-dot" }),
      h("span", { className: "sciauto-release-mono" }, `v${versionLabel}`),
      h("span", { className: "sciauto-release-rail-sep" }, "·"),
      h("span", null, live ? copy.badgeLive : copy.badgeSuffix),
    ),
    modalNode ? maybePortal(modalNode, triggerRef.current) : null,
  );
}
