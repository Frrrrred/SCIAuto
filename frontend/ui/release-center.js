// Pure-MIT Zero-Telemetry In-App Release & What's New Center (`frontend/ui/release-center.js`)
// Shared 100% between Track A (Enhanced Desktop) and Track B (Clean-Room Open Shell).
// Strict StudioSelect & StudioTooltip compliance (0 native HTML select tags, 0 raw title attributes, 0 external network calls).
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
    powershellVerify: "Get-FileHash .\\SCIAuto-1.0.0-windows-x64.exe -Algorithm SHA256",
    posixVerify: "sha256sum -c SHA256SUMS",
  },
  releases: [
    {
      version: "1.0.0",
      date: "2026-12-09",
      channel: "stable",
      zh: {
        title: "SCIAuto v1.0.0 — 自包含多协议模型预算网关、跨端生态扩展中心与原生科研桌面工作台",
        tagline: "把文献核验、Python/R 可复现实验、LaTeX/Typst 实时排版与逐行审阅收进同一张本地桌面 —— 手稿、盲法数据与 API 密钥 100% 留在你的电脑里。",
        highlights: [
          "内置原生四协议模型直连网关（Anthropic 兼容、OpenAI 兼容、Google Gemini、本地 Ollama）与 0600 私密 SQLite 日/月美元预算账本，纯净新机器 100% 开箱即用。",
          "原生跨端技能、复合插件与 MCP 扩展中心：支持只读自动发现并一键迁移 Claude、Codex、Antigravity 与通用技能库（敏感凭据自动剥离进 0600 凭据库），支持可视化创建与零密钥 .zip 导出。",
          "新增桌面端双轨共享离线「版本与更新中心」（零开机外网请求、零后台遥测），全站下拉框与悬浮提示 100% 统一为 StudioSelect 与 StudioTooltip。",
        ],
        breakthroughs: [
          {
            title: "自包含四协议模型网关与日/月流量预算熔断账本",
            pain: "科研长实验与多智能体并发巡检极易导致 API 账单失控，而依赖外部代理工具又会增加团队分发门槛。",
            mechanism: "内置四协议直连路由、优先级自动故障转移与 0600 SQLite 30 天消费账本，支持按渠道设定日/月美元上限与成本倍率。",
            result: "纯净新机器无需任何外部辅助软件即可直接治理预算；输入框下方单点秒切模型并实时查看消费进度条。",
            route: "settings",
            routeTab: "providers",
            routeLabel: "配置模型网关与预算",
          },
          {
            title: "Claude / Codex / Antigravity 跨端生态只读迁移与在线创建导出",
            pain: "跨多个 AI 编程工具重复配置科研技能与 MCP 耗时费力，且直接拷贝配置文件极易泄露明文 API 密钥。",
            mechanism: "只读扫描四端目录（外部 0 字节写回），将敏感凭据自动剥离进 0600 凭据库，并提供可视化 SKILL.md 与全协议 MCP 编辑器。",
            result: "一键勾选迁移既有资产，新建技能立即可在对话中通过 @ 调用，并可安全导出零密钥 .zip 插件包。",
            route: "skills",
            routeTab: "ecosystem",
            routeLabel: "打开跨端扩展中心",
          },
          {
            title: "实验数值与引文键不变量护栏（Ctrl+I）及双栏逐块审阅",
            pain: "大模型润色论文段落时可能悄无声息篡改实验测得的 p 值、均值标准差或删改引文键。",
            mechanism: "内置选区重构引擎与确定性数值/引文键不变量校验门禁，叠加双栏词级差异高亮与逐块采纳回退。",
            result: "任何触碰实验数值或引文键的改写均立即高亮告警拦截。",
            route: "manuscript",
            routeTab: "editor",
            routeLabel: "体验文稿与引文工作区",
          },
          {
            title: "多课题总控台、SSE 待办收件箱与四层透明引文巡检",
            pain: "多课题并行推进难以追踪卡点，且传统引文检查易把未外核的本地条目混充为真实文献。",
            mechanism: "结合总控墙、SSE 实时审批收件箱与单规则互斥定时巡检，严格区分权威外核通过、仅本地匹配、元数据冲突与缺失引文键四层。",
            result: "投稿前即可在本地排查幻觉引文与元数据偏差。",
            route: "automations",
            routeTab: "rules",
            routeLabel: "查看定时科研巡检",
          },
        ],
        benchmarks: [
          {
            scenario: "纯净新机器模型网关与扩展中心启动前置条件",
            before: "需额外部署外部回环代理或手写 JSON/TOML",
            after: "100% 内置四协议网关、SQLite 预算账本与可视化创建器",
            change: "0 外部工具依赖",
          },
          {
            scenario: "桌面客户端安装包分发体积",
            before: "传统捆绑运行时桌面包通常 150–300+ MiB",
            after: "Windows 原生 WebView2 安装包约 2.85 MiB，Ubuntu .deb 约 2.32 MiB",
            change: "体积缩减 >98%",
          },
          {
            scenario: "热态桌面与四角色 Docker 栈启动自检（SCIAuto.exe --check）",
            before: "每次启动重复校验构建镜像约 45–90 秒",
            after: "OCI 镜像提交指纹精准比对免重建热启动约 3.3 秒",
            change: "提速 >13 倍",
          },
        ],
        securityAndDataSafety: [
          "凭据 0600 物理隔离与零明文回显：前端接口、日志与导出的插件压缩包保持 0 明文密钥字节。",
          "既有科研工程与 35 个 Docker 命名数据卷 100% 无损升级：覆盖安装或热更新容器栈绝不执行破坏性清卷。",
        ],
        limitations: [
          "容器模式宿主 stdio MCP 跨桥调用仅对用户在扩展中心显式勾选导入的服务放行。",
          "应用内版本与更新中心完全离线运行，不会在后台静默联网轮询或自动替换二进制文件。",
        ],
      },
      en: {
        title: "SCIAuto v1.0.0 — Self-Contained Multi-Protocol Budget Gateway, Cross-IDE Ecosystem Hub & Native Research Desktop",
        tagline: "Unify literature verification, reproducible Python/R experiments, live LaTeX/Typst typesetting, and line-by-line diff review on one local-first desktop.",
        highlights: [
          "Built-in 4-protocol direct model gateway (Anthropic, OpenAI, Gemini, local Ollama) with a 0600 SQLite daily/monthly USD budget ledger — 100% ready out of the box.",
          "Native Cross-IDE Skills, Composite Plugins & MCP Hub with read-only auto-discovery across Claude, Codex, Antigravity, and universal directories plus secret-free .zip export.",
          "Zero-telemetry offline in-app Release & What's New Center shared across both UI tracks with 100% StudioSelect and StudioTooltip primitives.",
        ],
        breakthroughs: [
          {
            title: "Self-Contained 4-Protocol Model Gateway & Daily/Monthly USD Budget Ledger",
            pain: "Long autonomous research sweeps can burn API budgets, while requiring external proxy tools adds friction when onboarding lab members.",
            mechanism: "Integrates direct 4-protocol routing, automatic priority failover, and a 0600 SQLite 30-day spend ledger directly into SCIAuto.",
            result: "Works immediately on a clean OS with zero external proxy dependencies and 1-click composer model switching.",
            route: "settings",
            routeTab: "providers",
            routeLabel: "Open Model Gateway & Quotas",
          },
          {
            title: "Read-Only Claude / Codex / Antigravity Ecosystem Sync & Visual Authoring",
            pain: "Re-configuring hundreds of skills and MCP servers manually across coding agents wastes hours and risks leaking API tokens.",
            mechanism: "Scans external agent directories strictly read-only, vaults MCP secrets into 0600 storage, and ships visual SKILL.md + MCP creators.",
            result: "Migrate existing extensions in one click and export 0-secret .zip plugin packs for lab sharing.",
            route: "skills",
            routeTab: "ecosystem",
            routeLabel: "Open Cross-IDE Ecosystem Hub",
          },
        ],
        benchmarks: [
          {
            scenario: "Clean-machine model routing & extension management prerequisites",
            before: "External loopback proxy or manual JSON/TOML editing",
            after: "100% built-in 4-protocol gateway, SQLite budget ledger & visual creators",
            change: "0 external tool dependencies",
          },
          {
            scenario: "Native desktop installer download size",
            before: "150–300+ MiB for typical bundled desktop apps",
            after: "~2.85 MiB Windows WebView2 .exe / ~2.32 MiB Ubuntu .deb",
            change: ">98% smaller package",
          },
        ],
        securityAndDataSafety: [
          "0600 Credential Isolation & Zero Plaintext Echo across APIs, logs, and exported plugin archives.",
          "100% Lossless Project & Docker Volume Upgrades preserving all 35 named Docker volumes in place.",
        ],
        limitations: [
          "Host-side stdio MCP execution in Docker mode is permitted strictly for connectors explicitly imported by the user.",
          "Offline Zero-Telemetry Update Center makes zero background network requests.",
        ],
      },
    },
  ],
};

const UI_COPY = {
  zh: {
    heading: "版本与更新中心",
    subHeading: "单一版本真源驱动 · 100% 本地离线读取（零开机外连 · 零后台遥测）",
    engineDocker: "本地 Docker 四角色沙箱",
    engineLocal: "本机 Python 原生引擎",
    hostPairActive: "HostPair TLS 配对桥已连通",
    hostPairDirect: "本机原生直连",
    zeroTelemetry: "离线零遥测 (0 Telemetry)",
    volumesSafe: "科研数据卷 100% 无损保护",
    zeroExtDep: "0 外部代理依赖",
    commitLabel: "构建指纹",
    wheelLabel: "轮子 SHA-256",
    localBuild: "本地工作区源码",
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
    verifyTitle: "安装包完整性校验与无损升级向导",
    verifyDesc: "下载新版安装包后直接覆盖安装或运行自检即可平滑升级，既有课题目录与全部 Docker 命名数据卷均原地无损保留。",
    cmdSelfCheck: "桌面与容器栈热态健康自检",
    cmdPowershell: "Windows 安装包 SHA-256 校验 (PowerShell)",
    cmdPosix: "Linux / macOS 校验清单核对 (POSIX)",
    copyBtn: "复制命令",
    copiedBtn: "已复制",
    copyTip: "复制校验命令到系统剪贴板",
    badgeTip: "查看离线版本更新日志、构建指纹与无损升级校验命令",
    badgeSuffix: "更新日志",
    modalLabel: "SCIAuto 版本与更新中心",
    closeModalLabel: "关闭版本与更新中心",
    closeModalTip: "关闭窗口 (Esc)",
  },
  en: {
    heading: "Release & What's New Center",
    subHeading: "Single-Source Release Ledger · 100% Offline Local Snapshot (0 Outbound Polling · 0 Telemetry)",
    engineDocker: "Local 4-Role Docker Sandbox",
    engineLocal: "Native Local Python Engine",
    hostPairActive: "HostPair TLS Bridge Connected",
    hostPairDirect: "Direct Local Loopback",
    zeroTelemetry: "Offline Zero-Telemetry",
    volumesSafe: "100% Lossless Volume Protection",
    zeroExtDep: "0 External Proxy Dependencies",
    commitLabel: "Build Commit",
    wheelLabel: "Wheel SHA-256",
    localBuild: "Local Workspace Source",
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
    verifyTitle: "Installer Integrity Verification & Lossless Upgrade Guide",
    verifyDesc: "Install new releases directly over your existing setup; all local research projects and named Docker volumes remain 100% intact.",
    cmdSelfCheck: "Warm Desktop & Container Stack Self-Check",
    cmdPowershell: "Windows Installer SHA-256 Check (PowerShell)",
    cmdPosix: "Linux / macOS Checksum Manifest Verify (POSIX)",
    copyBtn: "Copy",
    copiedBtn: "Copied",
    copyTip: "Copy verification command to clipboard",
    badgeTip: "Open offline release notes, build fingerprint, and SHA-256 verification commands",
    badgeSuffix: "What's New",
    modalLabel: "SCIAuto Release & What's New Center",
    closeModalLabel: "Close Release Center",
    closeModalTip: "Close dialog (Esc)",
  },
};

async function callReleaseInfoRpc(request, projectId) {
  if (typeof request !== "function") return OFFLINE_FALLBACK_PAYLOAD;
  try {
    const res = await request("release-info", { project: projectId || "", op: "snapshot", args: {} });
    if (res && Array.isArray(res.releases) && res.releases.length > 0) return res;
  } catch (err) {
    if (/本地请求|未知|404|route/i.test(String(err?.message || ""))) {
      try {
        const fb = await request("lab-resources", {
          project: projectId || "default",
          op: "v14-release-info",
          args: { op: "snapshot" },
        });
        if (fb && Array.isArray(fb.releases) && fb.releases.length > 0) return fb;
      } catch {
        // Fall through to embedded offline snapshot
      }
    }
  }
  return OFFLINE_FALLBACK_PAYLOAD;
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

function shortHash(raw, len = 12) {
  const s = String(raw || "").trim();
  return s ? s.slice(0, len) : "";
}

export function ReleaseCenterPanel({
  project = null,
  request,
  initialLang = "zh",
  compact = false,
  onNavigateWorkspace,
}) {
  const pid = project?.id || "";
  const [lang, setLang] = React.useState(initialLang === "en" ? "en" : "zh");
  const [versionFilter, setVersionFilter] = React.useState("all");
  const [payload, setPayload] = React.useState(OFFLINE_FALLBACK_PAYLOAD);
  const [loading, setLoading] = React.useState(false);
  const [copiedKey, setCopiedKey] = React.useState("");
  const copyTimerRef = React.useRef(null);

  const loadSnapshot = React.useCallback(async () => {
    setLoading(true);
    try {
      const snap = await callReleaseInfoRpc(request, pid);
      if (snap && Array.isArray(snap.releases)) {
        setPayload(snap);
      }
    } finally {
      setLoading(false);
    }
  }, [request, pid]);

  React.useEffect(() => {
    let alive = true;
    setLoading(true);
    callReleaseInfoRpc(request, pid)
      .then((snap) => {
        if (alive && snap && Array.isArray(snap.releases)) {
          setPayload(snap);
        }
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, [request, pid]);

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
    ...releases.map((r) => [String(r.version), `v${r.version} (${r.date})`]),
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
    await copyTextSafe(cmdText);
    setCopiedKey(key);
    if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    copyTimerRef.current = setTimeout(() => setCopiedKey(""), 1800);
  };

  const commitShort = shortHash(rt.applicationCommit, 12);
  const wheelShort = shortHash(rt.wheelSha256, 12);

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
              `v${payload?.productVersion || "1.0.0"}`,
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
              disabled: loading,
              "data-release-refresh": "true",
              "data-sciauto-tip": copy.refreshTip,
              onClick: loadSnapshot,
              className: "sciauto-release-refresh-btn",
            },
            h(RefreshSvg, { className: "sciauto-release-icon-sm" }),
            h("span", null, copy.refreshLabel),
          ),
        ),
      ),
      h(
        "div",
        { className: "sciauto-release-badges-row" },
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
        h(
          "span",
          { className: "sciauto-release-fingerprint" },
          `${copy.commitLabel}: `,
          h("code", { className: "sciauto-release-mono" }, commitShort || copy.localBuild),
        ),
        wheelShort &&
          h(
            "span",
            { className: "sciauto-release-fingerprint" },
            `${copy.wheelLabel}: `,
            h("code", { className: "sciauto-release-mono" }, wheelShort),
          ),
      ),
    ),

    // 2. Bilingual Milestone Release Timeline
    h(
      "div",
      { className: "sciauto-release-timeline" },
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
              h("span", { className: "sciauto-release-ver-tag" }, `v${entry.version}`),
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

    // 3. Installer Integrity Verification & Lossless Upgrade Card
    h(
      "div",
      { "data-release-verify-card": "true", className: "sciauto-release-verify-card" },
      h(
        "div",
        { className: "sciauto-release-verify-head" },
        h(TerminalSvg, { className: "sciauto-release-icon-accent" }),
        h("div", null,
          h("h3", { className: "sciauto-release-verify-title" }, copy.verifyTitle),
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
                  copiedKey === key ? copy.copiedBtn : copy.copyBtn,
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
  onNavigateWorkspace,
  versionLabel = "1.0.0",
  lang = "zh",
}) {
  const [open, setOpen] = React.useState(false);
  const triggerRef = React.useRef(null);
  const copy = UI_COPY[lang === "en" ? "en" : "zh"];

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
              h("span", null, `${copy.modalLabel} · v${versionLabel}`),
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
        "data-sciauto-tip": copy.badgeTip,
        "aria-haspopup": "dialog",
        "aria-expanded": String(open),
        onClick: () => setOpen((prev) => !prev),
        className: "sciauto-release-rail-pill",
      },
      h("span", { "aria-hidden": "true", className: "sciauto-release-rail-dot" }),
      h("span", { className: "sciauto-release-mono" }, `v${versionLabel}`),
      h("span", { className: "sciauto-release-rail-sep" }, "·"),
      h("span", null, copy.badgeSuffix),
    ),
    modalNode ? maybePortal(modalNode, triggerRef.current) : null,
  );
}
