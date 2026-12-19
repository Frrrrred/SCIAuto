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
const LayersSvg = iconsMod.LayersSvg || SparklesSvg;
const TerminalSvg = iconsMod.TerminalSvg || SparklesSvg;

const RELEASES = "https://github.com/Frrrrred/SCIAuto/releases";
const WINDOWS_TAG = "v1.0.0-r20"; // Published Windows build for offline notes. Never an update signal.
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
      date: "2026-12-20",
      channel: "stable",
      zh: {
        title: `SCIAuto ${WINDOWS_TAG} — Windows Docker 一键更新与数据卷保护`,
        tagline: "R19 的 Docker 用户首次升级到 R20 需要手动安装完整 EXE，并更新工作台镜像。",
        highlights: [
          "从 R20 起，桌面端、工作台镜像和目标安装包都支持更新交接时，可点左下角「更新」检查并安装后续兼容版本。设置中的「检查更新」只查询发布信息。",
          "先保存草稿，结束任务和终端。更新时保持 Docker Desktop 运行，等待镜像准备和重启。工作台会在切换前暂停接收新任务。",
          "原有数据卷缺失或挂载变化会阻止启动。新版验证失败时，安装程序会在确认可以安全停止后尝试回退。无法确认恢复结果时请保留原卷和恢复记录。",
          "初次安装推荐 Windows x64 离线 EXE，内含独立 Python、PDF 文本提取和时区数据。请先确认 WebView2 可用，科学计算包和 Docker 镜像另行准备。",
          "ZIP、MSI、自定义路径或自定义容器配置请手动升级。换机时，可用「SCIAuto 迁移与空间」交接工程，另行核对偏好和科研依赖清单。",
          "可在模型设置中直接连接已登录 ChatGPT 的本机 Codex。使用 ChatGPT Official 时请核实账号可用的模型。Crossref、arXiv、Wiby、Wikipedia 和 MCP 工具仍受网络、来源和授权限制。",
          "SCIAutoMemory 1.1.0-r1 默认关闭。可用 SCIAuto.exe --download-memory 单独导入 Linux amd64 Docker 镜像。",
        ],
      },
      en: {
        title: `SCIAuto ${WINDOWS_TAG} — One-click Docker updates and volume protection on Windows`,
        tagline: "R19 Docker users need a manual upgrade to R20 with the full EXE and an updated workbench image.",
        highlights: [
          "From R20, click Update in the sidebar for later compatible releases when the desktop app, workbench image and target installer all support the handoff. Check for updates in Settings only queries release information.",
          "Save drafts and finish jobs and terminal sessions first. Keep Docker Desktop running through image preparation and restart. The workbench pauses new requests before switching versions.",
          "A missing volume or changed mount blocks startup. If validation fails, the installer attempts to roll back once it can safely stop the candidate. Keep the original volumes and recovery records if recovery is uncertain.",
          "For a first install, use the Windows x64 offline EXE. It includes private Python, PDF text extraction and time zone data. Check WebView2 first. Scientific packages and Docker images are separate.",
          "Upgrade ZIP, MSI, custom paths and custom container configurations manually. When moving computers, transfer eligible projects with the migration utility and check preferences and scientific dependencies separately.",
          "Connect directly to a local Codex client signed in with ChatGPT. Check model availability for ChatGPT Official. Crossref, arXiv, Wiby, Wikipedia and MCP tools depend on connectivity, source availability and permissions.",
          "SCIAutoMemory 1.1.0-r1 is off by default. Use SCIAuto.exe --download-memory to import the separate Linux amd64 Docker image.",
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
    check: "检查更新",
    browse: "在 GitHub 选择版本",
    notes: "更新日志",
    archive: "Windows 安装包",
    downloads: "Windows x64 安装包与校验清单",
    updateText: {
      unchecked:"尚未检查更新。",
      checking:"正在检查 GitHub 正式版…",
      available:"可更新至",
      current:"没有更新的正式版。",
      limited:"GitHub 请求已限流，请稍后重试。",
      manual:"检测到新版，当前安装方式需要手动升级。",
      unknown:"无法核对本机版本，请在发布页手动比对。",
      offline:"未能连接发布服务。请检查网络后重试。",
      invalid:"发布信息未通过核验。请稍后重试。",
      expired:"上次结果已过期，请重新检查。",
      trial:"隔离试用仅提供离线版本信息。",
      unsupported:"当前服务不支持在线检查，可手动查看发布页。",
    },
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
    check: "Check for updates",
    browse: "Choose a release on GitHub",
    notes: "Release notes",
    archive: "Windows packages",
    downloads: "Windows x64 packages and checksums",
    updateText: {
      unchecked:"No check yet.",
      checking:"Checking stable releases on GitHub…",
      available:"Update available",
      current:"No newer stable release found.",
      limited:"GitHub rate limit reached. Try again later.",
      manual:"A newer release is available. This installation requires a manual upgrade.",
      unknown:"Could not verify this build. Compare versions on the releases page.",
      offline:"Release service unavailable. Check the connection and retry.",
      invalid:"Could not verify release details. Please retry later.",
      expired:"Previous check expired. Check again.",
      trial:"Only local release notes are available in an isolated trial.",
      unsupported:"This service cannot check online. You can browse releases manually.",
    },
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

function retryDeadline({retryAt,retryAfterSeconds}) {
  const now = Date.now();
  const wait = Number.isSafeInteger(retryAfterSeconds) ? retryAfterSeconds : 0;
  const until = Number.isSafeInteger(retryAt) ? retryAt * 1000 : now + wait * 1000;
  return until > now && until - now <= 3601000 ? until : undefined;
}

function limitMessage(update, lang="zh") {
  if (!update.expires) return UI_COPY[lang].updateText.limited;
  const time = new Date(update.expires).toLocaleTimeString(lang === "en" ? "en-US" : "zh-CN");
  return lang === "en" ? "GitHub rate limit reached. Try again after "+time+"." :
    "GitHub 请求已限流，请在本机时间 "+time+" 后重试。";
}

function releaseSummary(data, previousTag) {
  const currentTag = revision(data.currentTag) ? data.currentTag : "";
  if (previousTag && currentTag && previousTag !== currentTag) return {status:"invalid", currentTag:previousTag};
  if (["available","current"].includes(data.status)) return checkedRelease(data, currentTag);
  if (data.status === "limited") return {status:"limited",currentTag:currentTag || previousTag,expires:retryDeadline(data)};
  const status = ["unchecked","unknown","offline"].includes(data.status) ? data.status : "invalid";
  return {status, currentTag:currentTag || previousTag};
}

// Never infer availability from the bundled changelog, the product version, or a download URL alone.
function readUpdate(reply, previousTag) {
  if (reply?.runtime?.isolatedTrial === true) return {status:"trial"};
  if (!reply?.update) return previousTag === undefined ? {status:"unsupported"} : {status:"invalid",currentTag:previousTag};
  if (reply.ok !== true) return {status:"invalid", currentTag:previousTag};
  return releaseSummary(reply.update, previousTag);
}

async function manualCheck(request, currentTag) {
  try {
    const reply = await withDeadline(request("release-info", {project:"",op:"check-update",args:{}}), 45000);
    if (reply?.update?.status === "available" && reply.update.cached !== false)
      return {status:"invalid", currentTag};
    return readUpdate(reply, currentTag || "");
  } catch {
    return {status:"offline", currentTag};
  }
}

function desktopUpdater() {
  const host = globalThis.sciautoDesktop;
  return host?.isDesktopApp === true && host.platform === "win32" && host.supportsDesktopUpdate === true &&
    typeof host.configureEnvironment === "function" ? host : null;
}

const updateReceipts = {
  updated:["已启动","安装程序已启动，请在重新打开后核对更新结果。"],
  busy:["稍后重试","暂时无法开始更新。请保存工作，确认任务、终端和其他维护操作已结束后重试。"],
  unsaved:["请保存","请先保存草稿和其他更改，再重试更新。"],
  cancelled:["已取消","已取消本次更新。"],
  unavailable:["重试","当前安装无法一键更新，请核对安装来源和完整性。"],
  error:["重试","未能确认更新结果，请检查安装状态后重试。"],
  current:["暂无更新","没有更新的正式版。"],
  limited:["已限流",UI_COPY.zh.updateText.limited],
  manual:["手动更新",UI_COPY.zh.updateText.manual],
  offline:["重试","未能连接发布服务，请检查网络后重试。"],
  invalid:["重试","更新信息或安装包未通过核验，请稍后重试。"],
};

const progressLabels = new Map([
  ["download",["下载中","正在下载更新包。"]],
  ["prepare",["准备中","正在准备更新，请勿退出。"]],
  ["restart",["准备重启","正在准备重启，请勿退出。"]],
]);

function watchDesktopProgress(publish) {
  const source = globalThis.window, name = "sciauto-update-progress";
  if (!source?.addEventListener || !source.removeEventListener) return () => {};
  function onProgress({detail}) {
    // A page event may change the label only. Only the bridge can issue a receipt.
    const progress = progressLabels.get(detail);
    if (progress) publish({progress});
  }
  source.addEventListener(name,onProgress);
  return () => source.removeEventListener(name,onProgress);
}

async function installDesktop(host, publish) {
  if (host !== desktopUpdater()) return "unavailable";
  const unwatch = watchDesktopProgress(publish);
  try {
    // The native host independently selects, validates and applies the package.
    const result = await withDeadline(host.configureEnvironment("desktop-update"), 30 * 60 * 1000);
    if (host !== desktopUpdater()) return "unavailable";
    if (typeof result === "string" && Object.hasOwn(updateReceipts, result)) return result;
  } catch { /* Never display raw bridge errors. */ }
  finally { unwatch(); }
  return "error";
}

function releaseBusy(state) {
  return state.loading || state.installing || state.update.status === "checking";
}

function checkingBlocked(state) {
  return releaseBusy(state) || !state.payload || ["trial","unsupported"].includes(state.update.status);
}

function trustedUpdater(event) {
  if (event?.isTrusted !== true || event.nativeEvent?.isTrusted === false) return null;
  return desktopUpdater();
}

function afterDesktopCheck(status, update) {
  const {currentTag} = update;
  // A manual-upgrade receipt confirms availability only. It grants no download URL.
  if (status === "manual") return {status,currentTag,expires:Date.now()+3600000};
  if (["busy","unsaved","cancelled"].includes(status) && update.expires > Date.now()) return update;
  const next = ["offline","invalid","current","limited"].includes(status) ? status : "unchecked";
  return {status:next,currentTag};
}

async function startUpdate(host, update, present, publish) {
  if (!["checking","available"].includes(update.status)) return publish({update,receipt:{status:update.status}});
  if (!present)
    return publish({update:{status:"invalid",currentTag:update.currentTag},receipt:{status:"invalid"}});
  publish({update,installing:true});
  const status = await installDesktop(host,publish);
  publish({installing:false,progress:null,update:afterDesktopCheck(status,update),receipt:{status}});
}

// One local snapshot per host. Settings and the rail share checks, never project data.
const releaseStores = new WeakMap();
function createReleaseStore(request) {
  const listeners = new Set();
  let state = {loading:false, payload:null, update:{status:"unchecked"}, installing:false, receipt:null};
  function publish(next) {
    state = {...state, ...next};
    listeners.forEach(listener => listener());
  }
  async function refresh() {
    if (releaseBusy(state)) return;
    publish({loading:true, receipt:null});
    const payload = await callReleaseInfoRpc(request);
    publish({payload, loading:false, update:readUpdate(payload)});
  }
  async function check(host) {
    if (checkingBlocked(state)) return;
    const {currentTag} = state.update;
    const pending = {status:"checking",currentTag};
    publish({update:pending, receipt:null});
    // A Windows host can verify its own build even when a Linux container cannot identify it.
    const direct = host?.supportsHostReleaseCheck === true;
    const update = direct ? pending : await manualCheck(request, currentTag);
    if (!host) return publish({update}); // Settings checks never start the installer.
    const present = (direct || currentTag) && state.payload.ok === true && listeners.size > 0;
    return startUpdate(host, update, present, publish);
  }
  function install(event) {
    const host = trustedUpdater(event);
    if (host) return check(host);
  }
  return {
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    snapshot:() => state,
    expire(update) {
      if (update === state.update) publish({update:{status:"expired", currentTag:update.currentTag},receipt:null});
    },
    refresh, check:() => check(null), install,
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
  return {...state, refresh:store.refresh, check:store.check, install:store.install};
}

function packageLinks(tag, lang) {
  return WINDOWS_DOWNLOADS.map(({name, zh, en}) => h("a", {
    key:name, href:RELEASES+"/download/"+tag+"/"+name,
    target:"_blank", rel:"noopener noreferrer", className:"underline",
  }, lang === "en" ? en : zh));
}

function UpdateActions({release,copy,lang}) {
  const {update,check} = release;
  const {status,latestTag} = update;
  const checking = status === "checking";
  const live = status === "available";
  return h("section", {"aria-label":copy.check, className:"sciauto-release-badges-row"},
    h(Button, {type:"button", size:"sm", variant:"outline","data-release-check":"true",
      "aria-busy":checking, disabled:checkingBlocked(release),
      className:"sciauto-release-refresh-btn", onClick:check},
      h(RefreshSvg, {className:"sciauto-release-icon-sm"}), copy.check),
    h("span",{role:"status","data-update-status":"true"},
      status === "limited" ? limitMessage(update,lang) : copy.updateText[status], live && " "+latestTag),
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
            disabled: releaseBusy(release),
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

function updateHint({payload,loading,update}) {
  if (update.status === "trial") return ["更新","隔离试用不支持更新。"];
  if (!desktopUpdater() || update.status === "unsupported")
    return ["更新","此环境不支持一键更新，请使用支持更新的 Windows 桌面端。"];
  if (!payload || loading) return ["更新","正在读取本机安装信息。"];
}

function buttonState({installing,progress,update,receipt}) {
  if (progress) return progress;
  if (update.status === "checking") return ["检查中","正在检查正式版。"];
  if (installing) return ["更新中","正在核对更新条件，请勿重复操作。"];
  if (update.status === "limited") return [receipt ? "已限流" : "更新",limitMessage(update)];
  if (receipt) return updateReceipts[receipt.status] || ["重试","未能核对正式版，请稍后重试。"];
  if (update.status === "available") return ["更新","有新版。点击后将重新检查、下载并更新，请先保存工作。"];
  return ["更新","检查正式版。支持自动升级的安装会在发现新版时更新，请先保存工作。"];
}

export function SidebarUpdateButton({request,preload=false}) {
  const release = useRelease(request, preload);
  const {receipt,update,installing} = release;
  const [acknowledged,setAcknowledged] = React.useState(null);
  React.useEffect(() => {
    if (!receipt) return;
    const timer = setTimeout(() => setAcknowledged(receipt), 4000);
    return () => clearTimeout(timer);
  }, [receipt]);
  const active = Boolean(desktopUpdater()) && !checkingBlocked(release);
  const live = active && ["available","manual"].includes(update.status);
  const [label,tip] = updateHint(release) || buttonState(release);
  return h("button", {
    type:"button",
    "data-release-badge-trigger":"true",
    "data-update-available":String(live),
    "data-update-indicator":live ? "true" : undefined,
    "data-sciauto-tip":tip,
    "aria-label":"更新。" + tip,
    "aria-live":"polite",
    "aria-busy":String(installing || update.status === "checking"),
    "aria-disabled":String(!active),
    onClick:release.install,
    className:"sciauto-release-rail-pill",
  }, receipt && receipt === acknowledged ? "更新" : label);
}
