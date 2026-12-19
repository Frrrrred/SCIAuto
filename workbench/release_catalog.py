"""Single-Source Bilingual Release Catalog, 7-Section GitHub Release Renderer,
Controlled 14-File Distribution Whitelist Gate, and Zero-Telemetry Release Info Builder
(`workbench/release_catalog.py`).

Pure L1 MIT module: zero imports from `frontend`, `release`, or `tools`, and zero outbound network I/O.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
import re
from typing import Any


PRODUCT_VERSION = "1.0.0"
WINDOWS_TAG = f"v{PRODUCT_VERSION}-r20"
_WINDOWS_BASE = "https://github.com/Frrrrred/SCIAuto/releases/download/"
_WINDOWS_ASSETS = (
    (f"SCIAuto-{PRODUCT_VERSION}-windows-x64-offline.exe", "离线安装包（含 Python）", "Offline installer with Python"),
    (f"SCIAuto-{PRODUCT_VERSION}-windows-x64.exe", "轻量安装包", "Lightweight installer"),
    (f"SCIAuto-{PRODUCT_VERSION}-windows-x64-offline-quick.zip", "离线免安装包", "Offline portable ZIP"),
    (f"SCIAuto-{PRODUCT_VERSION}-windows-x64-quick.zip", "轻量免安装包", "Lightweight portable ZIP"),
    ("SHA256SUMS", "SHA256SUMS", "SHA256SUMS"),
)
RELEASE_CHANNEL = "desktop-stable"
BILINGUAL_SPLIT_MARKER = "<!-- lang:zh -->"

CONTROLLED_DISTRIBUTION_WHITELIST: tuple[str, ...] = (
    "LICENSE",
    "README.md",
    "README_EN.md",
    "CHANGELOG.md",
    "THIRD_PARTY_NOTICES.md",
    "THIRD_PARTY_SOURCES.json",
    "third_party/hacl/CPython-LICENSE",
    "docs/product/icon-128.png",
    "docs/product/architecture-dark.svg",
    "docs/product/architecture-light.svg",
    "docs/product/workbench-dark.png",
    "docs/product/workbench.png",
    "docs/product/ecosystem-and-review-dark.png",
    "docs/product/ecosystem-and-review-light.png",
)

_FORBIDDEN_SOURCE_SUFFIXES: tuple[str, ...] = (
    ".py",
    ".pyc",
    ".whl",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".cs",
    ".sh",
    ".ps1",
    ".bat",
    ".env",
    ".sqlite",
    ".db",
    ".pem",
    ".key",
)


def validate_distribution_whitelist(candidate_paths: list[str] | tuple[str, ...] | set[str]) -> list[str]:
    """Fail-closed gate ensuring remote distribution trees match the exact 14 non-source files."""
    items = [str(p or "").strip().replace("\\", "/").lstrip("/") for p in candidate_paths]
    if any(not p or ".." in p.split("/") for p in items):
        raise ValueError("Invalid empty or parent-traversal path in distribution candidate set.")
    for p in items:
        low = p.lower()
        if low.endswith(_FORBIDDEN_SOURCE_SUFFIXES) or low.startswith("."):
            raise ValueError(f"Source, script, or dotfile forbidden in distribution tree: {p}")
    if len(items) != len(set(items)):
        raise ValueError("Duplicate paths detected in distribution candidate set.")
    expected = set(CONTROLLED_DISTRIBUTION_WHITELIST)
    actual = set(items)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise ValueError(f"Distribution tree drifted from 14-file whitelist (missing={missing}, extra={extra}).")
    return sorted(actual)


_WINDOWS_UPDATE = {
    "version": PRODUCT_VERSION,
    "tag": WINDOWS_TAG,
    "memoryTag": "sciautomemory-v1.1.0-r1",
    "date": "2026-12-20",
    "channel": "stable",
    "zh": {
        "title": f"SCIAuto {WINDOWS_TAG} — Windows Docker 一键更新与数据卷保护",
        "tagline": "R19 的 Docker 用户首次升级到 R20 需要手动安装完整 EXE，并更新工作台镜像。",
        "highlights": [
            "从 R20 起，桌面端、工作台镜像和目标安装包都支持更新交接时，可点左下角「更新」检查并安装后续兼容版本。设置中的「检查更新」只查询发布信息。",
            "先保存草稿，结束任务和终端。更新时保持 Docker Desktop 运行，等待镜像准备和重启。工作台会在切换前暂停接收新任务。",
            "升级前核对原有数据卷、镜像和运行状态。发现缺卷或挂载变化会中止，避免误用空卷。新版启动验证失败时，安装程序会在确认可以安全停止后尝试回退。",
            "首次安装建议使用 Windows x64 离线 EXE。它包含 Python、PDF 文本提取和时区数据，仍需 WebView2。Docker 镜像与科研依赖另行准备。",
            "Codex 官方模型仍需本机客户端和有效登录。SCIAutoMemory 默认关闭，可用 SCIAuto.exe --download-memory 单独导入 Linux amd64 镜像。",
        ],
        "breakthroughs": [
            dict(title="从桌面端检查正式版", pain="容器内可能无法确认 Windows 安装修订。",
                 mechanism="桌面端独立核对版本，区分限流、离线和手动升级。", result="检查失败时保留原环境，按提示重试。",
                 route="settings", routeTab="about", routeLabel="查看版本信息"),
            dict(title="保留原有挂载", pain="原卷缺失时，新建空卷会让工程看似丢失。",
                 mechanism="按原卷名和身份复核挂载，使用已有外部卷启动。", result="无法确认原卷时暂停启动，保留现场供核对。",
                 route="settings", routeTab="environment", routeLabel="打开环境管理"),
        ],
        "benchmarks": [
            dict(scenario="隔离测试中缺少指定卷", before="指定一个不存在的外部卷", after="启动被拒绝，未创建该卷", change="原容器未被替换"),
            dict(scenario="隔离测试中候选服务退出", before="替换 4 个测试镜像标签", after="还原 4 个标签和 2 份配置", change="5 个合成卷的数据标记保留"),
        ],
        "securityAndDataSafety": [
            "手动安装前，从托盘停止服务并正常退出。备份工程、设置、desktop.env 和数据卷，单独保存记忆数据。镜像回退不能代替数据备份。",
            "如果无法确认恢复结果，请保留原卷、镜像和恢复记录，检查 Docker Desktop。不要重新初始化或清理数据卷。",
        ],
        "limitations": [
            "一键更新适用于当前用户默认安装和状态目录下符合条件的 Windows EXE。ZIP、MSI、自定义目录或自定义容器配置请手动升级。",
            "首次构建镜像通常需要联网。换机时请另行核对科研依赖清单、Python ABI 和可信离线包。",
        ],
    },
    "en": {
        "title": f"SCIAuto {WINDOWS_TAG} — One-click Docker updates and volume protection on Windows",
        "tagline": "R19 Docker users need a manual upgrade to R20 with the full EXE and an updated workbench image.",
        "highlights": [
            "From R20, click Update in the sidebar for later compatible releases when the desktop app, workbench image and target installer all support the handoff. Check for updates in Settings only queries release information.",
            "Save drafts and finish jobs and terminal sessions first. Keep Docker Desktop running through image preparation and restart. The workbench pauses new requests before switching versions.",
            "The installer checks existing volumes, images and running services. A missing volume or changed mount blocks startup. If startup validation fails, the installer attempts to roll back once it can safely stop the candidate.",
            "For a first install, use the Windows x64 offline EXE. It includes Python, PDF text extraction and time zone data. WebView2, Docker images and scientific packages are separate.",
            "Official Codex models require the local client and a valid sign-in. SCIAutoMemory is off by default. Use SCIAuto.exe --download-memory to import the separate Linux amd64 image.",
        ],
        "breakthroughs": [
            dict(title="Check releases from Windows", pain="The container may not know the installed Windows revision.",
                 mechanism="The desktop app checks the revision and distinguishes rate limits, offline checks and manual upgrades.",
                 result="A failed check leaves the installation in place.", route="settings", routeTab="about", routeLabel="View release information"),
            dict(title="Keep the existing mounts", pain="A new empty volume can make projects appear missing.",
                 mechanism="Verify volume names and identities and start with existing external volumes.",
                 result="Startup stops if an original volume cannot be verified.", route="settings", routeTab="environment", routeLabel="Open environments"),
        ],
        "benchmarks": [
            dict(scenario="Missing volume in an isolated test", before="Specified an absent external volume", after="Startup blocked without creating it", change="Original containers unchanged"),
            dict(scenario="Candidate service exited in an isolated test", before="Reassigned 4 test image tags", after="Restored 4 tags and 2 settings files", change="Markers retained on 5 synthetic volumes"),
        ],
        "securityAndDataSafety": [
            "Before a manual install, stop services from the tray and exit. Back up projects, settings, desktop.env, data volumes and memory data. Keep independent backups even when image rollback is available.",
            "If recovery is uncertain, keep the original volumes, images and recovery records. Check Docker Desktop before proceeding. Do not reinitialize or delete volumes.",
        ],
        "limitations": [
            "One-click updates require an eligible Windows EXE installation in the current user's default install and state directories. Upgrade ZIP, MSI, custom paths and custom container configurations manually.",
            "Initial image builds usually need network access. On a new computer, check the scientific dependency list, Python ABI and trusted offline bundle separately.",
        ],
    },
}


_WINDOWS_R19 = {
    "version": PRODUCT_VERSION,
    "tag": "v1.0.0-r19",
    "memoryTag": "sciautomemory-v1.1.0-r1",
    "date": "2026-12-19",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r19 — Windows 更新、工程交接与依赖复现",
        "tagline": "在新电脑上核对工程、偏好和科研依赖，确认后再选用新环境。",
        "highlights": [
            "初次安装推荐 Windows x64 离线 EXE，内含独立 Python、PDF 文本提取和时区数据。请先确认 WebView2 可用，科学计算包和 Docker 镜像另行准备。",
            "左下角「更新」仅在手动检查确认有新版时亮起。支持的安装可在保存草稿、结束任务和终端后检查并安装新版。设置中的「关于与更新」可单独查看记录和检查发布信息。",
            "换电脑时，可用「SCIAuto 迁移与空间」交接符合条件的文本工程与已完成问答。语言、音效和通知偏好可在设置中单独核对和导入。",
            "科研组件中心可导出候选依赖清单，将其与可信离线包比对，在独立环境复现并复核。选用候选需要另行确认。",
            "可在模型设置中直接连接已登录 ChatGPT 的本机 Codex。使用 ChatGPT Official 时请核实账号可用的模型。Crossref、arXiv、Wiby、Wikipedia 和 MCP 工具仍受网络、来源和授权限制。",
            "SCIAutoMemory 1.1.0-r1 默认关闭。可用 SCIAuto.exe --download-memory 单独导入 Linux amd64 Docker 镜像。",
        ],
        "breakthroughs": [
            dict(title="核对更新条件", pain="同为 1.0.0 的安装可能来自不同修订。",
                 mechanism="核对本机安装、正式发布和离线安装包。未发送的内容、附件或活动任务会阻止更新。",
                 result="更新后重新打开工作台，核对实际运行的构建信息。", route="settings", routeTab="about", routeLabel="查看版本信息"),
            dict(title="在新机器重建科研依赖", pain="包名和版本相同，安装文件仍可能不同。",
                 mechanism="逐项检查 Python 平台、ABI、包版本和组件文件。", result="复核新候选后选择是否切换，保留原有环境。",
                 route="settings", routeTab="environment", routeLabel="打开环境管理"),
        ],
        "benchmarks": [
            dict(scenario="侧栏更新入口", before="先进入版本面板", after="一个更新按钮", change="版本说明保留在设置页"),
            dict(scenario="Windows 下载清单", before="r13 的 4 个安装文件和 SHA256SUMS", after="r19 的 2 个 EXE、2 个 ZIP 和 SHA256SUMS", change="同名文件需按修订分别核对"),
        ],
        "securityAndDataSafety": [
            "手动升级前保存草稿、结束任务和终端，从托盘停止服务并正常退出。备份工程、设置和 desktop.env，单独保护记忆数据卷。",
            "跨用户交接包为明文。共享前检查敏感内容，独立传递回执并确认发送者身份。请保留原件。",
        ],
        "limitations": [
            "一键更新适用于当前用户默认路径和默认状态目录中的 Windows EXE 本机 Python 模式。旧客户端请先手动安装。ZIP、MSI、Docker 模式和自定义目录须按各自方式升级。",
            "复现依赖需要匹配的可信离线包。代码、数据、驱动和实验结论仍须单独核对。",
        ],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r19 — Windows updates, project transfer and dependency reproduction",
        "tagline": "Check your project, preferences and Python packages on a new computer before switching environments.",
        "highlights": [
            "For a first install, use the Windows x64 offline EXE. It includes private Python, PDF text extraction and time zone data. Check WebView2 first. Scientific packages and Docker images are separate.",
            "The Update button lights up only after a manual check confirms a newer release. Save drafts and finish jobs and terminal sessions before updating. Settings retains the release history and a separate check for release information.",
            "Use the migration utility to transfer eligible text projects and completed conversations. Review and import language, sound and notification preferences separately in Settings.",
            "Export the candidate dependency list, compare it with a trusted offline package and recreate the dependencies in a separate environment. Review the new candidate before selecting it.",
            "Connect directly to a local Codex client signed in with ChatGPT. Check model availability for ChatGPT Official. Crossref, arXiv, Wiby, Wikipedia and MCP tools depend on connectivity, source availability and permissions.",
            "SCIAutoMemory 1.1.0-r1 is off by default. Use SCIAuto.exe --download-memory to import the separate Linux amd64 Docker image.",
        ],
        "breakthroughs": [
            dict(title="Check the installed revision", pain="Different Windows revisions share the 1.0.0 product version.",
                 mechanism="Check the installed build, public release and offline installer. Unsent text, attachments and running tasks block the update.",
                 result="Reopen SCIAuto and verify the running build.", route="settings", routeTab="about", routeLabel="View release information"),
            dict(title="Recreate dependencies on a new computer", pain="The same name and version can identify different package files.",
                 mechanism="Compare Python platform, ABI, package versions and files.", result="Review the candidate before switching. The previous environment remains available.",
                 route="settings", routeTab="environment", routeLabel="Manage environments"),
        ],
        "benchmarks": [
            dict(scenario="Sidebar updates", before="Open the release panel first", after="One Update button", change="Release notes remain in Settings"),
            dict(scenario="Windows downloads", before="4 packages and SHA256SUMS in r13", after="2 EXEs, 2 ZIPs and SHA256SUMS in r19", change="Verify each file against its own revision"),
        ],
        "securityAndDataSafety": [
            "Before a manual upgrade, save drafts, finish jobs and terminal sessions, stop the tray service and exit normally. Back up projects, settings and desktop.env. Protect memory volumes separately.",
            "Cross-account transfer packages contain plaintext. Review sensitive content before sharing, send the receipt separately and verify the sender. Keep the originals.",
        ],
        "limitations": [
            "One-click updates require a per-user Windows EXE installation with default application and state paths in local Python mode. Upgrade older clients manually first. Use the corresponding manual process for ZIP, MSI, Docker mode and custom paths.",
            "Recreating dependencies requires a matching trusted offline package. Verify code, data, drivers and research conclusions separately.",
        ],
    },
}


_WINDOWS_R13 = {
    "version": PRODUCT_VERSION,
    "tag": "v1.0.0-r13",
    "memoryTag": "sciautomemory-v1.1.0-r1",
    "date": "2026-12-17",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r13 — 连接 Codex，在会话中检索论文",
        "tagline": "检查官方模型的连接条件，在对话里指定检索来源，逐项核对结果。",
        "highlights": [
            "Windows 可从独立安装、桌面应用、PATH 和 npm 包定位原生 Codex。使用 ChatGPT Official 前，在模型设置中检查程序、登录和聚合配置。",
            "选用支持工具调用的模型和单智能体逐步确认模式。试试“联网检索 machine learning，只查 Crossref 和 arXiv，每个来源一条，列出标题和标识符”。",
            "原生文献检索默认并行查询 Crossref、OpenAlex、Europe PMC 和 arXiv。展开步骤查看每个来源的命中、空结果、限流或超时。",
            "技能提供检索指引。需要外部工具时，先核对可信连接器，再从「本轮 MCP」选择并按提示批准。发送后清除选择。",
            "SCIAutoMemory 1.1.0-r1 默认关闭。Docker 的 Linux amd64 镜像可用 SCIAuto.exe --download-memory 单独导入。",
        ],
        "breakthroughs": [
            dict(title="排查官方模型连接", pain="安装了桌面应用，终端仍可能找不到原生程序。",
                 mechanism="按当前用户查找 codex.exe，支持用 SCIAUTO_CODEX_EXE 指定可信的绝对路径。",
                 result="在设置中核对失败阶段。看到模型目录后仍需实际发送消息验证。", route="settings", routeLabel="打开设置"),
            dict(title="核对检索覆盖范围", pain="某个来源不可用时，其他来源仍可能返回论文。",
                 mechanism="步骤按来源展示结果数量和异常，支持显式限定来源。",
                 result="据此判断是否需要稍后补查或另行核实全文。", route="chat", routeLabel="返回项目会话"),
        ],
        "benchmarks": [
            dict(scenario="原生文献检索", before="依次请求 4 个来源", after="默认并行请求 4 个来源", change="可指定子集，耗时取决于网络和上游服务"),
            dict(scenario="Windows 下载清单", before="r11 有 4 个文件和 SHA256SUMS", after="r13 仍有 4 个文件和 SHA256SUMS", change="请按版本核对同名文件"),
        ],
        "securityAndDataSafety": [
            "检索词会发送至所选服务。仅输入公开信息，勿提交凭据、私有路径或未发表数据。技能不能授予额外权限。",
            "保存草稿并等待任务结束，从托盘停止服务并正常退出。备份工程、设置和 desktop.env，单独保护记忆卷。回退时另存新增工作，用 r11 和升级前备份恢复。",
        ],
        "limitations": [
            "离线安装包包含 Python，官方渠道另需本机 Codex、有效登录和已启用的聚合。Docker 容器网络与宿主独立。快速响应、单轮直答和容器沙箱权限下不可使用上述科研联网工具。",
            "网页搜索默认使用 Wiby 的独立静态网站索引，可指定 Wikipedia。覆盖有限，遇到登录或验证页时停止读取。",
        ],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r13 — Connect Codex and search papers in chat",
        "tagline": "Check the official model connection, choose literature sources and review results by source.",
        "highlights": [
            "Windows locates native Codex in standalone installations, the desktop app, PATH and npm packages. Check the executable, sign-in and aggregation settings before using ChatGPT Official.",
            "Choose a tool-capable model and single-agent mode with step-by-step approval. Try “Search Crossref and arXiv for machine learning. Give one title and identifier per source.”",
            "Native literature search queries Crossref, OpenAlex, Europe PMC and arXiv concurrently by default. Expand a step to see matches, empty results, rate limits or timeouts for each source.",
            "Skills guide searches. To use an external tool, verify the trusted connector, select it for this turn in MCP and approve when prompted. Sending clears the selection.",
            "SCIAutoMemory 1.1.0-r1 is off by default. Use SCIAuto.exe --download-memory to import the separate Linux amd64 Docker image.",
        ],
        "breakthroughs": [
            dict(title="Diagnose the official connection", pain="The shell may miss the native executable even with the desktop app installed.",
                 mechanism="SCIAuto checks for codex.exe under the current account and accepts a trusted absolute path in SCIAUTO_CODEX_EXE.",
                 result="Identify the failed step in Settings. Send a message to verify actual access after checking the model list.", route="settings", routeLabel="Open settings"),
            dict(title="Check search coverage", pain="Some indexes can return papers while others are unavailable.",
                 mechanism="Limit the query to specific sources and inspect counts and errors for each.",
                 result="Decide which indexes to retry and which full texts to verify separately.", route="chat", routeLabel="Return to chat"),
        ],
        "benchmarks": [
            dict(scenario="Native literature search", before="4 sequential sources", after="4 concurrent sources by default", change="Select a subset as needed. Timing depends on the network and providers."),
            dict(scenario="Windows downloads", before="4 files and SHA256SUMS in r11", after="4 files and SHA256SUMS in r13", change="Verify each file against the chosen revision."),
        ],
        "securityAndDataSafety": [
            "Selected services receive your query. Use public terms only and exclude credentials, private paths and unpublished data. Skills cannot grant permissions.",
            "Save drafts and wait for active jobs to finish. Stop the service from the tray and exit normally. Back up projects, settings and desktop.env. Protect memory volumes separately. To roll back, save new work separately and restore r11 with the pre-upgrade backup.",
        ],
        "limitations": [
            "The offline installer includes Python. The official route requires local Codex, sign-in and active aggregation. Docker networking is separate. Quick responses, single-turn direct answers and container sandbox permissions exclude these online research tools.",
            "Web search uses Wiby for independent static sites or Wikipedia on request. Coverage is limited. Reading stops at sign-in and verification pages.",
        ],
    },
}


_WINDOWS_R11 = {
    "version": PRODUCT_VERSION,
    "tag": "v1.0.0-r11",
    "memoryTag": "sciautomemory-v1.1.0-r1",
    "date": "2026-12-17",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r11 — 追溯实验来源，在副本中重跑",
        "tagline": "在工作流中核对历史实验、查看输入变化影响的结果，再决定引用记录还是另跑一次。",
        "highlights": [
            "在当前窗口切换文稿可找回未保存草稿。总控同步任务状态，支持搜索、分页和只读健康检查。远程回执按主机和运行批次核对。",
            "从历史实验追溯输入、步骤、图件和文稿引用。相似记录只供比较，引用已有结果前会重新核对证据。",
            "对支持的本机 Python 实验，可保留原参数或修改明确的数值与布尔常量。先预览脚本和文件，再单次批准副本重跑，原成果不被替换。",
            "符合条件的数值 CSV/TSV 按块复制并核对 SHA-256。对比结果附本次 Python、Conda 元数据和 CUDA 配置摘要。",
            "SCIAutoMemory 1.1.0-r1 默认关闭。Docker 的 Linux amd64 镜像可用 SCIAuto.exe --download-memory 单独导入。导入不会启动服务或迁移记忆。",
        ],
        "breakthroughs": [
            dict(title="定位需要处理的任务", pain="近期会话不一定包含仍待处理的任务。",
                 mechanism="总控按工程分页展示任务，并提供只读健康检查。", result="核对运行状态后再决定是否干预。",
                 route="automations", routeLabel="打开总控与自动化"),
            dict(title="核对升级环境", pain="安装包同名时，文件名不能区分构建。",
                 mechanism="版本中心注明构建标识的来源，升级预检检查活动任务和运行环境。",
                 result="遇到未完成的任务或无法核实的环境时，先修复再升级。", route="settings", routeLabel="打开设置"),
        ],
        "benchmarks": [
            dict(scenario="Windows 下载清单", before="r10 有 4 个文件和 SHA256SUMS", after="r11 仍有 4 个文件和 SHA256SUMS", change="记忆镜像单独发布"),
            dict(scenario="受审数值表输入预算", before="32 MiB", after="合格副本输入合计上限 8 GiB", change="普通预览和输出仍限 32 MiB。上限不代表实测吞吐量。"),
        ],
        "securityAndDataSafety": [
            "先保存草稿，等待活动任务结束，从托盘停止服务并正常退出。备份工程、设置和 desktop.env，另行保护记忆数据卷。回退时另存新增工作，用 r10 和升级前备份恢复。",
            "已有本地记忆服务可以继续使用。切换前核对连接地址、数据卷和工程 Bank。默认 API 地址为 127.0.0.1:8888。",
        ],
        "limitations": [
            "文稿草稿只保存在当前窗口内存中。退出前请保存。冷备恢复到独立工程，原工程留存。",
            "本机 Python 没有系统级沙箱，只运行可信脚本。快照仅记录本次可核实的配置，无法证明原实验环境一致、GPU 可用或结论已独立复现。",
        ],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r11 — Trace experiments and rerun a copy",
        "tagline": "Review earlier experiments and see which results a changed input affects before citing a record or running a copy.",
        "highlights": [
            "Switch manuscripts in the same window without losing unsaved drafts. Search and page through tasks, check local health and match remote receipts to the host and run.",
            "Trace inputs, steps, figures and manuscript references from experiment history. Similar records are candidates for comparison. Citing an earlier result requires a fresh evidence check.",
            "For eligible local Python experiments, keep the parameters or edit unambiguous numeric and boolean constants. Review the script and files before approving a single run on a copy. Original results stay in place.",
            "SCIAuto streams eligible numeric CSV/TSV inputs and checks SHA-256. Comparisons include a snapshot of the selected Python, Conda metadata and CUDA settings for this run.",
            "SCIAutoMemory 1.1.0-r1 is off by default. Use SCIAuto.exe --download-memory to import the separate Linux amd64 Docker image. Importing it leaves services and stored memories untouched.",
        ],
        "breakthroughs": [
            dict(title="Find tasks that need attention", pain="Recent conversations can omit outstanding work.",
                 mechanism="Browse paginated project tasks and run read-only health checks.",
                 result="Check the current state before intervening.", route="automations", routeLabel="Open automations"),
            dict(title="Check the upgrade environment", pain="Several releases share the same installer names.",
                 mechanism="The release center identifies the source of build information. Preflight checks active tasks and the runtime.",
                 result="Resolve unfinished work or an unverified runtime before upgrading.", route="settings", routeLabel="Open settings"),
        ],
        "benchmarks": [
            dict(scenario="Windows downloads", before="4 files and SHA256SUMS in r10", after="4 files and SHA256SUMS in r11", change="Memory image distributed separately"),
            dict(scenario="Reviewed numeric table inputs", before="32 MiB", after="Up to 8 GiB total for eligible copy runs", change="Ordinary previews and outputs retain the 32 MiB limit. Throughput depends on the workload."),
        ],
        "securityAndDataSafety": [
            "Save drafts, wait for active jobs to finish, stop the service from the tray and exit normally. Back up projects, settings and desktop.env. Protect memory volumes separately. To roll back, save new work separately and restore r10 with the pre-upgrade backup.",
            "Keep an existing local memory service or verify its endpoint, volume and project bank before switching. The default API address is 127.0.0.1:8888.",
        ],
        "limitations": [
            "Manuscript drafts live in window memory. Save before closing. Cold backups restore to a separate project and leave the original in place.",
            "Local Python runs without an OS sandbox. Run only trusted scripts. A snapshot records observable settings for this run. It cannot establish the original environment, GPU availability or independent reproduction.",
        ],
    },
}


_WINDOWS_R10 = {
    "version": PRODUCT_VERSION,
    "tag": "v1.0.0-r10",
    "memoryTag": "sciautomemory-v1.1.0-r1",
    "date": "2026-12-17",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r10 — 单独安装 SCIAutoMemory",
        "tagline": "按需下载记忆镜像，四个核心科研镜像继续在本机构建。已有本机记忆服务可以继续使用。",
        "highlights": [
            "在下载助手或环境管理中选择 SCIAutoMemory，也可单独运行 SCIAuto.exe --download-memory。导入前核对文件大小与 SHA-256，导入后核对镜像 ID。",
            "Docker 环境中的工作台、文献、科研计算和排版镜像仍由本机生成。记忆镜像的下载和本地构建使用不同标签。",
            "记忆默认关闭。导入镜像不会启动服务、复制记忆或写入现有数据库。请先单独启动服务，再由工程所有者确认启用。",
            "工作台、记忆图谱和长期知识面板统一使用 SCIAutoMemory 名称。旧工程可沿用原来的 Bank 和连接配置。",
        ],
        "breakthroughs": [
            dict(title="按需获取记忆服务", pain="只想添加记忆服务时，重新构建科研环境会占用额外时间。",
                 mechanism="单独下载 Linux amd64 镜像并校验身份。", result="四个核心组件无需重建，用户自行决定何时启动记忆服务。",
                 route="settings", routeLabel="打开设置"),
            dict(title="保留原有记忆", pain="更换服务时，连接到空白卷可能让已有记录看似丢失。",
                 mechanism="先核对已有容器、数据卷和工程 Bank，再决定是否切换。",
                 result="升级工作台不需要迁移记忆库。", route="settings", routeLabel="打开设置"),
        ],
        "benchmarks": [
            dict(scenario="Windows 下载目录", before="r9 的 4 个安装文件和校验清单", after="r10 保留 4 个安装文件和校验清单", change="记忆镜像独立发布"),
            dict(scenario="完整科研环境", before="4 个核心 Docker 组件", after="仍为 4 个核心组件", change="记忆服务可选"),
        ],
        "securityAndDataSafety": [
            "默认 API 地址为 127.0.0.1:8888。使用自定义端口时，请同时核对访问密钥。需要调用外部模型时，先核对费用和数据去向。",
            "升级前备份工程、渠道设置、desktop.env 和记忆数据卷。回退时另存新增工作，用 r9 与升级前备份恢复。",
        ],
        "limitations": [
            "独立镜像适用于 Linux amd64 容器引擎。Windows 需使用 Docker Desktop 的 Linux 容器模式和可用的宿主 Python。",
            "记忆镜像不包含个人账户、数据库内容或模型密钥。健康检查通过后，还需单独验证记忆写入和召回。",
        ],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r10 — Install SCIAutoMemory separately",
        "tagline": "Download the optional memory image and build the four core research images locally. Existing local memory services can stay in use.",
        "highlights": [
            "Choose SCIAutoMemory in Setup or Environment management, or run SCIAuto.exe --download-memory on its own. Setup checks the archive size and SHA-256 before import and verifies the image ID afterward.",
            "Docker still builds the workbench, literature tools, science runner and typesetter locally. The downloaded memory image and the local build use separate tags.",
            "Memory is off by default. Importing the image does not start a service, copy memories or write to your database. Start the service separately before enabling it as the project owner.",
            "The workbench, memory graph and long-term knowledge panel now use the name SCIAutoMemory. Existing projects can keep their banks and connection settings.",
        ],
        "breakthroughs": [
            dict(title="Add memory on demand", pain="Rebuilding an entire research environment takes time when only memory is missing.",
                 mechanism="Download and verify a separate Linux amd64 image.",
                 result="Keep the four core components and choose when to start the memory service.", route="settings", routeLabel="Open settings"),
            dict(title="Keep existing memories", pain="An empty volume can make existing records appear to be missing.",
                 mechanism="Check the current container, volume and project bank before switching.",
                 result="Upgrading the workbench requires no database migration.", route="settings", routeLabel="Open settings"),
        ],
        "benchmarks": [
            dict(scenario="Windows downloads", before="4 installers or ZIPs and a checksum manifest in r9", after="4 installers or ZIPs and a checksum manifest in r10", change="Memory image published separately"),
            dict(scenario="Full research environment", before="4 core Docker components", after="4 core Docker components", change="Memory remains optional"),
        ],
        "securityAndDataSafety": [
            "The API defaults to 127.0.0.1:8888. Check the key when changing ports. Review cost and data handling before using external models.",
            "Back up projects, channel settings, desktop.env and the memory volume. Save new work separately before rolling back to r9 with your previous backup.",
        ],
        "limitations": [
            "The separate image targets Linux amd64. Windows users need Docker Desktop in Linux container mode and a host Python runtime.",
            "The image contains no personal accounts, database contents or model keys. Test memory retention and recall separately after the health check.",
        ],
    },
}


_WINDOWS_R9 = {
    "version": PRODUCT_VERSION,
    "tag": "v1.0.0-r9",
    "date": "2026-12-17",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r9 — 检查和修复 Windows 回环连接",
        "tagline": "工作台打不开或聚合模型目录为空时，在下载助手或环境管理中打开「本机连接诊断」。",
        "highlights": [
            "按实际进程和端口检查本机聚合代理、宿主配对服务、Python 工作台和 Docker 工作台映射。配对服务已退出时，可确认使用专用 Python 进行临时自检。",
            "仅为连接失败且身份可核验的服务提供修复。每次确认后只允许一个程序的一个 TCP 端口，源地址和目标地址都限定为 127.0.0.1。",
            "写入后从管理员辅助进程和桌面程序复测。验证失败时尝试自动回退，服务停止后也可在原窗口撤销已保存规则。",
            "Docker 宿主配对服务优先复用已确认端口。若端口被占用，系统会分配新端口，原规则范围保持不变。",
        ],
        "breakthroughs": [
            dict(title="定位连接中断的位置", pain="端口显示正在监听，工作台却仍然连接超时。",
                 mechanism="核对监听进程、程序路径和启动时间，再尝试连接该端口。",
                 result="用户可区分未发现监听、连接失败和连接正常，决定下一步要检查的服务。", route="settings", routeLabel="打开设置"),
            dict(title="撤销单项修复", pain="程序换了路径或端口后，旧规则可能不再需要。",
                 mechanism="在「已保存的规则」中核对所选程序、端口和地址后再撤销。",
                 result="仅移除相符的规则，并清除对应的配对端口偏好。", route="settings", routeLabel="打开设置"),
        ],
        "benchmarks": [
            dict(scenario="断网 Windows 沙盒", before="合成服务使用系统随机端口", after="识别合成代理和虚拟环境的实际监听进程", change="两项 TCP 连接均通过"),
            dict(scenario="注入连接验证失败", before="已写入测试规则", after="自动回退并核对防火墙策略", change="持久规则和生效规则均无测试残留"),
        ],
        "securityAndDataSafety": [
            "诊断不会调用模型。规则允许同机进程连接该端口，需用同一 Windows 帐户确认管理员授权。",
            "升级前备份工程、渠道设置和 desktop.env。回退前先在 r9 撤销不再需要的规则，另存新工作，再用 r8 和原备份恢复。",
        ],
        "limitations": [
            "自动修复限 Windows 上可核验的 IPv4 回环监听。组织策略或第三方软件仍可能阻止连接。",
            "TCP 连通后，请在模型设置中重新检测并同步，核对聚合应用、模型目录和账号授权。",
        ],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r9 — Diagnose and repair Windows loopback connections",
        "tagline": "If the workbench fails to open or the model catalog is empty, open Local connection diagnostics in Setup or Environment management.",
        "highlights": [
            "Check the actual processes and ports for the local aggregation proxy, the pairing bridge, the Python workbench and the Docker workbench mapping. If pairing has stopped, you can approve a temporary test with the dedicated Python runtime.",
            "For each failed connection with a verified listener, review and approve one executable and one TCP port. Both addresses are restricted to 127.0.0.1.",
            "The elevated helper and desktop app retest the connection. Failed verification triggers a rollback attempt. You can also remove a saved rule after the service stops.",
            "The Docker pairing bridge tries to reuse the approved port. If it is busy, Windows assigns another port and the existing rule stays unchanged.",
        ],
        "breakthroughs": [
            dict(title="Locate the failed connection", pain="A port can be listening while the workbench still times out.",
                 mechanism="Check the process, executable path and start time, then connect to the port.",
                 result="Each service shows whether a listener was found and whether the connection succeeded.", route="settings", routeLabel="Open settings"),
            dict(title="Undo one repair", pain="A rule may no longer be needed after a path or port changes.",
                 mechanism="Review the program, port and addresses under Saved rules before removing a rule.",
                 result="The tool removes only the matching rule and clears its corresponding bridge port preference.", route="settings", routeLabel="Open settings"),
        ],
        "benchmarks": [
            dict(scenario="Offline Windows Sandbox", before="Synthetic services on random ports", after="Identified the test proxy and the virtual environment listener", change="Both TCP checks passed"),
            dict(scenario="Injected verification failure", before="Test rule installed", after="Automatic rollback and policy check", change="No test rules left in either persistent or active policy"),
        ],
        "securityAndDataSafety": [
            "Diagnostics make no model requests. Rules permit other processes on the same computer to reach the port. Approve elevation with the same Windows account.",
            "Back up projects, channel settings and desktop.env. Before rolling back, remove unneeded rules in r9, save new work separately and restore r8 with your original backup.",
        ],
        "limitations": [
            "Automatic repair requires a verified Windows IPv4 loopback listener. Organizational policy or third-party software can still block the connection.",
            "Once TCP works, run Detect and sync in model settings to verify the aggregation app, model catalog and account access.",
        ],
    },
}


_WINDOWS_R8 = {
    "version": PRODUCT_VERSION,
    "tag": "v1.0.0-r8",
    "date": "2026-12-16",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r8 — 从零构建科研环境，诊断聚合模型配对",
        "tagline": "在新电脑上构建 Docker 镜像，用示例数据检查计算、绘图和论文排版。模型列表为空时，可在设置中查看配对状态。",
        "highlights": [
            "在安装向导或环境设置中选择从零构建，联网获取基础镜像与依赖，在本机生成工作台、文献、计算和排版四个镜像。",
            "完整安装检查用 Python 和 R 分析同一组数据，再读取 Typst 和 LaTeX 生成的 PDF，核对正文与图件。",
            "聚合模型诊断会区分配对文件读取失败、宿主服务无法连接和模型目录为空。修复后可重新检测。",
            "Paper MCP 收到停止信号后会关闭文献服务。构建镜像不会自动启用 Hindsight 记忆。",
        ],
        "breakthroughs": [
            dict(title="验证科研流程", pain="工作台首页可以打开，计算或排版仍可能失败。",
                 mechanism="用临时工程逐项检查已选组件，核对回归结果、图件和论文输出。",
                 result="检查失败时可定位到具体步骤，原有工程不参与测试。", route="settings", routeLabel="打开设置"),
            dict(title="排查模型列表为空", pain="代理端口可访问，容器却可能读不到宿主配对信息。",
                 mechanism="单独检查配对权限与宿主连接，再核对对应应用的聚合目录。",
                 result="可以先处理配对错误，再确认应用是否发布了模型。", route="settings", routeLabel="打开模型设置"),
        ],
        "benchmarks": [
            dict(scenario="六条合成观测", before="仅检查计算服务是否启动", after="Python 与 R 交叉计算", change="斜率 2，截距 3，残差平方和 6"),
            dict(scenario="含图论文样例", before="仅检查排版命令", after="读取两份单页 PDF", change="同时检查正文和内嵌图件"),
        ],
        "securityAndDataSafety": [
            "安装检查不发送模型请求。调用真实模型前，请核对服务商的数据权限和费用。",
            "升级前备份项目、渠道设置和 desktop.env，再停止服务并退出。回退时另存新工作，用 r7 和升级前的备份恢复。",
        ],
        "limitations": [
            "Windows x64 需要 WebView2。离线安装包含 Python，不含 Docker 镜像。从零构建需要可用的 Linux 容器引擎和网络连接。",
            "安装检查只覆盖所选组件。使用聚合模型还需在宿主机上配置对应的应用、账号和模型。",
        ],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r8 — Build research environments from scratch and diagnose model pairing",
        "tagline": "Build Docker images on a new computer and check analysis, figures and typesetting with sample data. If the model list is empty, check pairing in Settings.",
        "highlights": [
            "Choose a clean build in the setup wizard or environment settings. SCIAuto downloads base images and dependencies and builds four images locally for the workbench, literature tools, computation and typesetting.",
            "The full installation check analyzes the same data with Python and R, then reads the PDFs produced by Typst and LaTeX to verify text and figures.",
            "Model diagnostics distinguish unreadable pairing files, an unreachable host service and an empty aggregation catalog. Retry detection after fixing the issue.",
            "Paper MCP now handles shutdown signals. Building images leaves your Hindsight memory settings unchanged.",
        ],
        "breakthroughs": [
            dict(title="Check the research workflow", pain="The workbench can load even when analysis or typesetting fails.",
                 mechanism="Run the selected components in a temporary project and check regression results, figures and paper output.",
                 result="Find the failing step without accessing existing projects.", route="settings", routeLabel="Open settings"),
            dict(title="Diagnose an empty model list", pain="A proxy can respond while the container cannot read its pairing files.",
                 mechanism="Check pairing permissions and the host connection separately from the app's aggregation catalog.",
                 result="Resolve pairing issues before checking which models the app publishes.", route="settings", routeLabel="Open model settings"),
        ],
        "benchmarks": [
            dict(scenario="Six synthetic observations", before="Service startup check", after="Independent fits in Python and R", change="Slope 2, intercept 3, residual sum of squares 6"),
            dict(scenario="Illustrated sample paper", before="Typesetting command check", after="Read two single-page PDFs", change="Check both text and embedded figures"),
        ],
        "securityAndDataSafety": [
            "The installation check sends no model requests. Check the provider's data permissions and costs before using a live model.",
            "Back up projects, provider settings and desktop.env before stopping the service and exiting. To roll back, save new work separately and restore r7 with the pre-upgrade backup.",
        ],
        "limitations": [
            "Windows x64 requires WebView2. The offline installer includes Python but does not include Docker images. A clean build needs a Linux container engine and internet access.",
            "Checks cover the selected components. Configure the app, account and models on the host before using aggregation.",
        ],
    },
}


_WINDOWS_R7 = {
    "version": "1.0.0",
    "tag": "v1.0.0-r7",
    "date": "2026-12-16",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r7 — 聚合模型、实时对话与并行审校",
        "tagline": "升级后请启用对应应用的聚合模式，重新检测并选择模型。独立配置的直连渠道仍可使用。",
        "highlights": [
            "发送后立即显示提问，按提供方返回的顺序显示公开回复和工具进度。可为分析与审校分别选择模型，授权后并行执行。",
            "本机 Hindsight 默认关闭。可按工程查看记忆图谱，确认写入、反思或更新知识模型。服务可能调用外部模型。",
            "通过 SSH 连接工作站、云主机或云容器。已移除 Slurm 入口，旧调度任务不会自动转为远程命令。",
            "Windows 离线版含 Python，不含 Docker 镜像。首次构建容器通常需要联网。",
        ],
        "breakthroughs": [
            dict(title="核对正在使用的模型", pain="旧代理目录可能保留已停用的模型。",
                 mechanism="只发现生效的聚合目录，发送前复核路由。旧版手填模型和关联账号不再生效。",
                 result="聚合路由失效时停止发送，不会自动改用其他渠道。", route="settings", routeLabel="打开模型设置"),
            dict(title="核对变更再采用", pain="重跑分析可能覆盖已用于论文的图件。",
                 mechanism="先预览受影响的步骤，确认后在副本中重算，再比对数据与图件。",
                 result="采用候选、更新附件和保存编译预览需分别确认。", route="chat", routeLabel="返回项目会话"),
        ],
        "benchmarks": [
            dict(scenario="本机模拟代理", before="选定模型后关闭聚合", after="发送前拦截", change="上游收到 0 次模型请求"),
            dict(scenario="模拟流式响应", before="只返回首行事件", after="一次读取即交付首行", change="中断时不标记完成"),
        ],
        "securityAndDataSafety": [
            "多模型协作会产生多次请求。提交前请核对每个模型的数据权限和费用。",
            "升级前备份项目、渠道设置和 desktop.env，再停止服务并退出。回退时另存新工作，用 r6 和升级前的备份恢复。",
        ],
        "limitations": [
            "选择性重算仅覆盖明确输入输出的本机 Python 步骤和相关文件读取。R 和容器任务需回原环境复核。",
            "一次性返回的模型只能在完成时显示正文。Windows x64 需要 WebView2，安装前请核对 SHA-256。",
        ],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r7 — Model aggregation, streaming chat and parallel review",
        "tagline": "After upgrading, enable aggregation for the app, refresh the catalog and reselect the model. Independently configured direct providers remain available.",
        "highlights": [
            "See your question immediately, then follow public replies and tool progress as they arrive. Choose separate models for analysis and review and approve parallel execution.",
            "Local Hindsight is off by default. Explore the project memory graph and approve writes, reflection or mental model updates. The service may call external models.",
            "Connect to workstations, cloud hosts and containers over SSH. Slurm controls have been removed. Old jobs never become remote commands automatically.",
            "The Windows offline package includes Python. It does not include Docker images. The first container build usually needs internet access.",
        ],
        "breakthroughs": [
            dict(title="Check the active model", pain="An old proxy catalog may list disabled models.",
                 mechanism="Discover only active aggregation catalogs and recheck the route before sending. Legacy manual IDs and linked accounts are inactive.",
                 result="If aggregation becomes unavailable, the request stops without switching providers.", route="settings", routeLabel="Open model settings"),
            dict(title="Review changes before adoption", pain="Rerunning an analysis can overwrite figures used in a manuscript.",
                 mechanism="Preview affected steps, approve a rerun on a copy, then compare data and figures.",
                 result="Adoption, attachment updates and saving a compilation preview each require confirmation.", route="chat", routeLabel="Return to chat"),
        ],
        "benchmarks": [
            dict(scenario="Local mock proxy", before="Aggregation disabled after selection", after="Dispatch blocked", change="0 upstream model requests"),
            dict(scenario="Simulated event stream", before="Only the first event line available", after="First line delivered in one read", change="Interrupted turns stay incomplete"),
        ],
        "securityAndDataSafety": [
            "Parallel work makes multiple requests. Check each model's data permissions and costs before you delegate.",
            "Back up projects, provider settings and desktop.env before stopping the service and exiting. To roll back, keep new work separately and restore r6 with the pre-upgrade backup.",
        ],
        "limitations": [
            "Selective reruns cover local Python steps with declared inputs and outputs and related file reads. Review R and container tasks in their original environments.",
            "Non-streaming providers show text on completion. Windows x64 requires WebView2. Verify SHA-256 before installation.",
        ],
    },
}


_WINDOWS_R6 = {
    "version": "1.0.0",
    "tag": "v1.0.0-r6",
    "date": "2026-12-15",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r6 — 直连配置与实时对话",
        "tagline": "没有启动代理也能找到直连配置入口。提问发出后即可看到自己的消息，并逐段阅读回复。",
        "highlights": [
            "区分直连、代理和独立客户端。已配置的应用会显示接入方式，普通路由无需开启聚合。",
            "可为各账号分别配置 Messages、Chat Completions、Responses、Gemini 或 Ollama，保存前请核对地址和模型 ID。",
            "发送后立即显示提问，随后显示公开回复和工具进度。重连预览时不会重新发送提问。",
        ],
        "breakthroughs": [
            dict(title="从直连配置开始", pain="代理关闭时，用户看不到已配置的应用，也不知道下一步如何操作。",
                 mechanism="按应用显示配置状态和模型提示，提供独立的直连设置入口。",
                 result="可保留现有客户端设置，按需添加自己的 API 渠道。", route="settings", routeLabel="打开设置"),
            dict(title="在回复完成前看到进展", pain="长任务结束前看不到刚发出的提问和回复。",
                 mechanism="先显示提问，再同步已收到的公开文字和工具进度。", result="完成后合并为一问一答。",
                 route="settings", routeLabel="查看模型设置"),
        ],
        "benchmarks": [
            dict(scenario="离线模拟，直连配置", before="只提示未检测到代理", after="显示应用及接入方式", change="不显示占位端口"),
            dict(scenario="本机 HTTP，模拟上游暂停", before="完成后才显示回复", after="暂停期间已收到首段文字", change="最终仅一问一答"),
        ],
        "securityAndDataSafety": [
            "请自行核对模型提示和账号授权。不会自动导入上游密钥或登录凭据。",
            "升级前请备份项目、渠道设置和 desktop.env，停止服务并退出。回退时使用升级前备份，r5 无法识别独立 Responses 渠道。",
        ],
        "limitations": [
            "订阅账号能否转发取决于客户端和服务商。仅一次性返回结果的服务会在完成时显示正文。",
            "Windows x64 需要 WebView2。安装包未签名，请核对 SHA-256。",
        ],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r6 — Direct providers and streaming chat",
        "tagline": "Set up a direct provider with the proxy off. See your prompt immediately and read the reply as it arrives.",
        "highlights": [
            "Check which apps use a direct connection, a proxy or a separate client. Routing works without Aggregation.",
            "Set up Messages, Chat Completions, Responses, Gemini or Ollama separately for each account. Verify endpoints and model IDs before saving.",
            "See your question, public reply text and tool progress. Reconnecting the preview does not resend the question.",
        ],
        "breakthroughs": [
            dict(title="Connect directly", pain="With the proxy off, configured apps and next steps were hard to find.",
                 mechanism="Review app status and model hints, then open direct setup.",
                 result="Add an API provider and keep existing client settings.",
                 route="settings", routeLabel="Open settings"),
            dict(title="Follow a long reply", pain="The question and answer appeared only after the turn ended.",
                 mechanism="Show the question immediately and forward public text and tool progress as they arrive.",
                 result="The completed turn contains one question and one answer.",
                 route="settings", routeLabel="View model settings"),
        ],
        "benchmarks": [
            dict(scenario="Offline direct setup", before="Proxy unavailable", after="App and connection options visible", change="No placeholder port"),
            dict(scenario="Local HTTP with a paused test provider", before="Text appeared at completion", after="First text received during pause", change="One final exchange"),
        ],
        "securityAndDataSafety": [
            "Confirm model hints and account permissions. Upstream keys and sign-ins are never imported automatically.",
            "Back up projects, provider settings and desktop.env before upgrading. Stop the service and exit. Roll back with the old backup because r5 cannot read independent Responses channels.",
        ],
        "limitations": [
            "Subscription forwarding depends on the client and provider. Single-response providers display the answer on completion.",
            "Windows x64 requires WebView2. Check SHA-256 before using these unsigned builds.",
        ],
    },
}


_WINDOWS_R5 = {
    "version": "1.0.0",
    "tag": "v1.0.0-r5",
    "date": "2026-12-15",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r5 — 普通路由与多渠道模型发现",
        "tagline": "保留当前路由。即使模型目录为空，也能确认近期使用的模型或手动填入已知 ID。",
        "highlights": [
            "手填本地端口后，仍会分别检测该端口上已启用的应用。可查看各渠道的模型数量和授权状态。",
            "在本地代理的「连接设置」核对近期候选，或手动补充模型。保存时不发送对话请求。",
            "支持 Antigravity 的生成与聊天接口，以及手动配置 Grok Build 的 Responses 模型。",
        ],
        "breakthroughs": [
            dict(title="使用普通路由", pain="代理可以对话，模型目录却为空。",
                 mechanism="从当前应用和供应商的近期成功记录中查找候选，也允许填写已知模型 ID。",
                 result="核对协议并保存后可选用，无需开启聚合。", route="settings", routeLabel="打开设置"),
            dict(title="区分同一端口的多个应用", pain="手动填写端口后，部分渠道的模型消失。",
                 mechanism="按应用分别读取目录并选择调用协议。", result="可定位空目录或授权失败的渠道。",
                 route="settings", routeLabel="查看渠道设置"),
        ],
        "benchmarks": [
            dict(scenario="离线模拟，同一端口", before="手填端口后仅显示 1 个模型", after="Claude 和 Codex 各 1 个", change="两个渠道均可选"),
            dict(scenario="离线模拟，普通路由", before="Claude 目录为空", after="确认候选后收到模拟回复", change="未开启聚合"),
        ],
        "securityAndDataSafety": [
            "代理密钥按地址和应用使用。供应商或端口变更后，请重新核对失效的手动模型。",
            "升级前请备份项目和设置，停止服务并退出。仅在信任来源时沿用 desktop.env。",
        ],
        "limitations": [
            "目录取决于代理实际发布的模型。手动模型未验证，实际使用可能计费。仅直连且未开启代理时请单独添加模型服务。",
            "Windows x64 需要 WebView2。安装包未签名，请核对 SHA-256。",
        ],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r5 — Local proxy routing and model discovery",
        "tagline": "Keep your current route. Confirm a recent model or enter a known ID even when the catalog is empty.",
        "highlights": [
            "Entering a local port keeps discovery active for each enabled app on that port. Check model counts and authorization by app.",
            "Review recent candidates or add a model in the local proxy connection settings. Saving sends no chat requests.",
            "Use Antigravity generation and chat endpoints, or add Grok Build Responses models manually.",
        ],
        "breakthroughs": [
            dict(title="Use Routing mode", pain="Chat can work even when a proxy returns an empty list.",
                 mechanism="Review recent successful requests for the active app and provider or enter a known ID.",
                 result="Confirm the protocol and save to use the model without Aggregation.",
                 route="settings", routeLabel="Open settings"),
            dict(title="Keep apps separate on a shared port", pain="Entering a port could hide other apps.",
                 mechanism="Query each catalog using the corresponding app protocol.",
                 result="Identify empty catalogs and authorization errors by app.",
                 route="settings", routeLabel="Review channels"),
        ],
        "benchmarks": [
            dict(scenario="Shared port, offline simulation", before="1 model after entering the port", after="1 Claude and 1 Codex model", change="Both selectable"),
            dict(scenario="Routing, offline simulation", before="Empty Claude list", after="Simulated reply after confirmation", change="Aggregation off"),
        ],
        "securityAndDataSafety": [
            "Local credentials are scoped to the app and address. Review manual models after a provider or port change.",
            "Back up projects and settings, stop the service and exit before upgrading. Only reuse desktop.env if trusted.",
        ],
        "limitations": [
            "Discovery depends on proxy publication. Manual entries are unverified and actual use may incur charges. For Direct mode without a proxy, add a provider separately.",
            "Windows x64 requires WebView2. Verify SHA-256 before using these unsigned builds.",
        ],
    },
}


_WINDOWS_R4 = {
    "version": "1.0.0",
    "tag": "v1.0.0-r4",
    "date": "2026-12-15",
    "channel": "stable",
    "zh": {
        "title": "SCIAuto v1.0.0-r4 — 科研成果追溯与 Windows 重装",
        "tagline": "从变更的数据找到受影响的图件和稿件，核对新旧结果后再决定是否采用。",
        "highlights": [
            "按样本 ID、分组和时间点核对表格。图件、论文附件与引用链分页显示，可单独重试未完成的核对。",
            "预览受影响的步骤并确认本机脚本后再重算。可以标记人工修正，采用新结果前备份原件。",
            "再次安装时，可确认沿用卸载保留的 desktop.env。仅在信任该 Docker 配置的来源时同意。",
        ],
        "breakthroughs": [
            dict(title="跟踪数据变化", pain="源数据更新后，较早的图件容易漏查。",
                 mechanism="逐批读取图件记录并匹配稿件附件。", result="可定位受影响的图件和多重匹配。",
                 route="chat", routeLabel="返回项目会话"),
            dict(title="保护人工修正", pain="手工修改可能与脚本输出不同。",
                 mechanism="保留新旧表格和修正标记，采用时先备份。", result="可以从成果版本恢复原件。",
                 route="settings", routeLabel="打开工作台设置"),
        ],
        "benchmarks": [
            dict(scenario="合成工程图件核对", before="仅扫描前 100 张", after="核对 101 张图件", change="找到最早图件"),
            dict(scenario="合成表格备份恢复", before="人工修正为 700", after="采用 9，再恢复为 700", change="原件逐字节一致"),
        ],
        "securityAndDataSafety": [
            "本地保存核对进度默认关闭，每次保存都需确认。",
            "静默重装沿用配置需使用 --quiet --keep-desktop-env=<SHA-256>，摘要必须与现有文件一致。",
        ],
        "limitations": ["Windows x64 需要 WebView2。轻量包需要 Python 3.11 或更高版本。图件版本或字节数超过上限时会提示核对不完整。"],
    },
    "en": {
        "title": "SCIAuto v1.0.0-r4 — Research results and Windows reinstallation",
        "tagline": "Trace changed inputs to figures and manuscripts, then compare outputs before adopting them.",
        "highlights": [
            "Compare tables by sample ID, group and time point. Page through figures and attachments and retry incomplete checks.",
            "Review the affected steps and approve local scripts before rerunning. Flag manual corrections and back up originals before adoption.",
            "Reinstallation asks before reusing desktop.env. Accept only if you trust the retained Docker configuration.",
        ],
        "breakthroughs": [
            dict(title="Trace data changes", pain="Older figures can be missed after inputs change.",
                 mechanism="Scan figure records in batches and match manuscript attachments.",
                 result="Review affected figures and ambiguous matches.", route="chat", routeLabel="Return to chat"),
            dict(title="Protect manual corrections", pain="Edited files can differ from script outputs.",
                 mechanism="Keep both tables and correction flags, then back up originals on adoption.",
                 result="Restore originals from version history.", route="settings", routeLabel="Open settings"),
        ],
        "benchmarks": [
            dict(scenario="Synthetic figure check", before="First 100 only", after="101 figures checked", change="Oldest figure located"),
            dict(scenario="Synthetic table recovery", before="Edited to 700", after="Adopted 9, restored 700", change="Byte-identical original"),
        ],
        "securityAndDataSafety": [
            "Saving local progress is off by default and requires confirmation each time.",
            "Quiet reinstallation with retained settings requires --quiet --keep-desktop-env=<SHA-256> matching the existing file.",
        ],
        "limitations": ["Windows x64 requires WebView2. Lightweight packages require Python 3.11 or later. Checks report partial results when version or byte limits are reached."],
    },
}


def _windows_links(lang: str, entry: dict[str, Any]) -> str:
    tag = entry["tag"]
    if tag != WINDOWS_TAG:
        label = "历史版本源码" if lang == "zh" else "Historical source"
        source = f"[{label} · {tag}](https://github.com/Frrrrred/SCIAuto/tree/{tag})"
        memory = entry.get("memoryTag")
        return f"{source} · SCIAutoMemory {memory}" if memory else source
    links = [f"[{zh if lang == 'zh' else en}]({_WINDOWS_BASE}{tag}/{name})" for name, zh, en in _WINDOWS_ASSETS]
    if memory_tag := entry.get("memoryTag"):
        label = "单独下载 SCIAutoMemory" if lang == "zh" else "Download SCIAutoMemory separately"
        links.append(f"[{label}](https://github.com/Frrrrred/SCIAuto/releases/tag/{memory_tag})")
    return " · ".join(links)


_WINDOWS_EDITIONS = (_WINDOWS_UPDATE, _WINDOWS_R19, _WINDOWS_R13, _WINDOWS_R11, _WINDOWS_R10, _WINDOWS_R9, _WINDOWS_R8, _WINDOWS_R7, _WINDOWS_R6, _WINDOWS_R5, _WINDOWS_R4)
_WINDOWS_TAGS = {entry["tag"] for entry in _WINDOWS_EDITIONS}

_RELEASE_LEDGER: tuple[dict[str, Any], ...] = (
    {
        "version": "1.0.0",
        "date": "2026-12-09",
        "channel": "stable",
        "zh": {
            "title": "SCIAuto v1.0.0 — 自包含多协议模型预算网关、跨端生态扩展中心与原生科研桌面工作台",
            "tagline": "把文献核验、Python/R 可复现实验、LaTeX/Typst 实时排版与逐行审阅收进同一张本地桌面 —— 零外部代理工具依赖，手稿、盲法数据与 API 密钥 100% 留在你的电脑里。",
            "highlights": [
                "内置原生四协议模型直连网关（Anthropic 兼容、OpenAI 兼容、Google Gemini、本地 Ollama）与 0600 私密 SQLite 日/月美元预算账本，纯净机器 100% 开箱即用（同时静默兼容本机可选回环聚合网关）。",
                "原生跨端「技能 · 复合插件 · MCP」扩展中心：支持只读自动发现并一键导入 Claude、Codex、Antigravity 与通用库资产（外部密钥自动剥离进 0600 凭据库），支持 .zip/.tar.gz/Git 整包安装、mcpServers JSON 批量导入、可视化新建 SKILL.md 与全协议 MCP 以及零密钥 .zip 导出。",
                "Docker 容器模式通过受 256-bit Bearer 与 TLS 证书指纹钉扎保护的 HostPair 守护进程安全桥接宿主机模型与跨端生态，无需挂载宿主机私密用户主目录。",
                "新增桌面端双轨共享离线「版本与更新中心」（零开机外网请求、零后台遥测），全站下拉框与悬浮提示 100% 统一为 StudioSelect 与带 <kbd> 键帽的 StudioTooltip（0 原生 select、0 原生 title）。",
            ],
            "breakthroughs": [
                {
                    "title": "自包含四协议模型网关与日/月流量预算熔断账本",
                    "pain": "科研长实验与多智能体并发巡检极易导致 API 账单失控，而依赖第三方本地代理工具又会增加团队分发门槛与断连风险。",
                    "mechanism": "在工作台内核原生集成 Anthropic/OpenAI/Gemini/Ollama 四协议直连路由、优先级自动故障转移与 0600 权限 SQLite 30 天消费账本，支持按渠道设定日上限（limitDailyUsd）、月上限（limitMonthlyUsd）与成本倍率。",
                    "result": "纯净新机器无需安装任何外部辅助软件即可直接配额治理；输入框下方单点秒切模型并实时查看预算进度条，主对话、/btw、Ctrl+I 与定时巡检共享同一预算护栏。",
                    "route": "settings",
                    "routeTab": "providers",
                    "routeLabel": "配置模型网关与预算",
                },
                {
                    "title": "Claude / Codex / Antigravity 跨端生态只读迁移与在线创建导出",
                    "pain": "研究者在多个 AI 编程工具中积累了数百项科研技能、规则与 MCP 服务，迁移重配耗时且直接复制配置文件极易泄露明文 API 密钥。",
                    "mechanism": "只读扫描本机四端生态目录（外部目录 0 字节写回），导入时自动将敏感环境变量与请求头剥离进 0600 凭据库并改写为 ${SCIAUTO_MCP_*} 占位符；内置可视化 SKILL.md 与 stdio/http/sse MCP 创建器及零密钥打包器。",
                    "result": "一键勾选迁移既有技能与 MCP，新建技能保存后立即出现在对话 @ 引用菜单中，导出的 .zip 插件包可直接安全分享给课题组成员。",
                    "route": "skills",
                    "routeTab": "ecosystem",
                    "routeLabel": "打开跨端扩展中心",
                },
                {
                    "title": "实验数值与引文键不变量护栏（Ctrl+I）及双栏逐块审阅",
                    "pain": "用大模型润色论文段落时，最怕模型悄无声息篡改了实验测得的 p 值、均值标准差或删改了 \\cite{} 参考文献键。",
                    "mechanism": "在 LaTeX/Typst/Markdown 与代码编辑器内置 Ctrl+I 选区重构引擎与确定性不变量校验门禁，叠加 Split 双栏 / Unified 单栏词级差异高亮与逐 Hunk 勾选采纳/回退。",
                    "result": "任何触碰实验数值或增删引文键的改写均会立即触发高亮告警拦截，每一处入稿改动均可精确到行号审阅。",
                    "route": "manuscript",
                    "routeTab": "editor",
                    "routeLabel": "体验文稿与引文工作区",
                },
                {
                    "title": "多课题总控台、SSE 待办收件箱与四层透明引文巡检",
                    "pain": "多课题并行推进时难以追踪哪个实验卡在审批或上游数据变更，且传统引文检查常把未联网核实的本地条目混充为真实文献。",
                    "mechanism": "通过 Mission Control 总控墙、SSE 实时 Attention Inbox（内联审批与失效 DAG 节点一键重验）和单规则互斥的定时巡检引擎，将引文严格划分为权威外核通过（OpenAlex/Crossref）、仅本地匹配待外核、元数据冲突与缺失引文键四层。",
                    "result": "投稿前即可在本地彻底排查幻觉引文与元数据偏差，后台长任务关闭窗口收起至托盘后依然稳健运行。",
                    "route": "automations",
                    "routeTab": "rules",
                    "routeLabel": "查看定时科研巡检",
                },
            ],
            "benchmarks": [
                {
                    "scenario": "纯净新机器模型网关与扩展中心启动前置条件",
                    "before": "需额外部署外部回环代理或手动拼写各工具 JSON/TOML 配置",
                    "after": "100% 内置四协议网关、SQLite 预算账本与可视化技能/MCP 创建器",
                    "change": "0 外部工具依赖",
                },
                {
                    "scenario": "桌面客户端安装包分发体积",
                    "before": "传统捆绑 Chromium/Electron 桌面包通常 150–300+ MiB",
                    "after": "Windows 原生 WebView2 安装包约 2.85 MiB，Ubuntu .deb 约 2.32 MiB",
                    "change": "体积缩减 >98%",
                },
                {
                    "scenario": "桌面端与四角色本地 Docker 栈热态启动自检（SCIAuto.exe --check）",
                    "before": "每次启动重复校验构建镜像约 45–90 秒",
                    "after": "OCI 镜像提交指纹精准比对免重建热启动约 3.3 秒",
                    "change": "提速 >13 倍",
                },
                {
                    "scenario": "全栈自动化测试与发行包隐私/品牌纯净度门禁",
                    "before": "分散手工抽检",
                    "after": "1,800+ Python 测试 + 218+ Node ESM 测试 + 611+ 轮子成员逐字节隐私扫描",
                    "change": "0 失败 · 0 密钥/品牌泄露",
                },
            ],
            "securityAndDataSafety": [
                "凭据 0600 物理隔离与零明文回显：所有模型 API Key 与外部导入 MCP 的敏感凭据均以 0600 私密权限落盘，前端接口、日志与导出的可分发插件压缩包保持 0 明文密钥字节。",
                "回环服务纵深防御与气隙画布：内置 GET 状态变更拒绝（HTTP 405）、256-bit 会话令牌校验（HTTP 401）、DNS 重绑定 Host 白名单拦截（HTTP 403）、重定向目标重校验防 SSRF，以及生成式交互画布严格网络气隙 CSP（default-src 'none'; connect-src 'none'）。",
                "既有科研工程与 35 个 Docker 命名数据卷 100% 无损升级：覆盖安装新版桌面程序或热更新 :57043 / :56442 容器栈时，自动保留用户课题库与全部既有 Docker 命名数据卷，绝不执行破坏性清卷。",
                "发行载荷溯源与纯净度审计：Python 轮子、Windows .exe、Debian .deb 与全部公开发布文档均通过 report_privacy 逐字节凭证及闭源特征扫描。",
            ],
            "limitations": [
                "容器模式宿主 stdio MCP 显式授权边界：为保障容器隔离安全，HostPair 默认仅只读同步脱敏后的宿主跨端生态目录；宿主机侧本地 stdio MCP 工具的跨桥执行仅对用户在扩展中心显式勾选导入的服务放行。",
                "复合插件归档体积保护上限：本地上传或远端 Git 拉取的复合插件归档包强制执行 16 MiB 解压前体积上限与符号链接/路径穿越拦截。",
                "离线零遥测更新策略：应用内「版本与更新中心」完全离线运行，不会在后台静默联网轮询或自动替换二进制文件；版本升级始终由用户通过经 SHA-256 校验的安装包可控执行。",
            ],
        },
        "en": {
            "title": "SCIAuto v1.0.0 — Self-Contained Multi-Protocol Budget Gateway, Cross-IDE Ecosystem Hub & Native Research Desktop",
            "tagline": "Unify literature verification, reproducible Python/R experiments, live LaTeX/Typst typesetting, and line-by-line diff review on one local-first desktop — zero external proxy dependencies, keeping manuscripts, blinded data, and API keys 100% on your machine.",
            "highlights": [
                "Built-in 4-protocol direct model gateway (Anthropic-compatible, OpenAI-compatible, Google Gemini, local Ollama) with a 0600-permission SQLite daily/monthly USD budget ledger and priority failover — 100% ready out of the box on a clean machine (while silently compatible with optional local loopback aggregators).",
                "Native Cross-IDE Skills, Composite Plugins & MCP Hub: read-only auto-discovery and 1-click import across Claude, Codex, Antigravity, and universal .agents directories (auto-vaulting secrets to 0600 storage), .zip/.tar.gz/Git composite plugin installer, mcpServers JSON batch importer, visual SKILL.md and stdio/http/sse MCP creators, plus secret-free .zip plugin export.",
                "TLS certificate-pinned + 256-bit Bearer HostPair daemon safely bridges host models and cross-IDE extensions into sandboxed Docker stacks without mounting sensitive user home directories.",
                "New zero-telemetry offline in-app Release & What's New Center shared across both UI tracks, with 100% StudioSelect and <kbd>-enhanced StudioTooltip primitives (0 native <select>, 0 raw title attributes).",
            ],
            "breakthroughs": [
                {
                    "title": "Self-Contained 4-Protocol Model Gateway & Daily/Monthly USD Budget Ledger",
                    "pain": "Long autonomous research runs and multi-agent sweeps can unexpectedly burn through API budgets, while requiring third-party local proxy apps adds friction when distributing to lab members.",
                    "mechanism": "Integrates direct Anthropic, OpenAI, Gemini, and Ollama routing, automatic priority failover, and a 0600 SQLite 30-day spend ledger directly into SCIAuto with per-channel daily/monthly USD caps and cost multipliers.",
                    "result": "Works immediately on a clean OS with zero external proxy dependencies; switch models in 1 click below the composer while monitoring live spend bars across chat, /btw, Ctrl+I, and scheduled automations.",
                    "route": "settings",
                    "routeTab": "providers",
                    "routeLabel": "Open Model Gateway & Quotas",
                },
                {
                    "title": "Read-Only Claude / Codex / Antigravity Ecosystem Sync & Visual Authoring",
                    "pain": "Researchers accumulate hundreds of skills, rules, and MCP servers across coding agents; re-configuring them manually wastes hours and copying raw configs risks leaking plaintext API tokens.",
                    "mechanism": "Scans existing Claude, Codex, Antigravity, and universal skill directories strictly read-only (0 bytes written externally), strips MCP secret env/headers into SCIAuto's 0600 vault as ${SCIAUTO_MCP_*} placeholders, and ships visual SKILL.md + full-protocol MCP editors.",
                    "result": "Migrate existing skills and MCP connectors in one click, invoke newly created skills immediately via @ mentions in chat, and export 0-secret .zip plugin packs for lab sharing.",
                    "route": "skills",
                    "routeTab": "ecosystem",
                    "routeLabel": "Open Cross-IDE Ecosystem Hub",
                },
                {
                    "title": "Numerical & Citation-Key Invariant Ctrl+I Guard + Per-Hunk Split Diff Review",
                    "pain": "Polishing academic prose with an LLM risks silently mutating measured p-values, confidence intervals, or \\cite{} bibliography keys.",
                    "mechanism": "Combines inline Ctrl+I selection transforms with a deterministic numerical and citation-key invariant gate, paired with word-level Split/Unified diff review and per-hunk accept/revert controls.",
                    "result": "Any edit that alters experimental numbers or drops citation keys triggers an immediate visual warning before touching your manuscript.",
                    "route": "manuscript",
                    "routeTab": "editor",
                    "routeLabel": "Open Manuscript Workbench",
                },
                {
                    "title": "Mission Control, SSE Attention Inbox & Four-Tier Transparent Citation Audit",
                    "pain": "Tracking parallel research threads and catching hallucinated citations is error-prone when local BibTeX matches are conflated with externally verified metadata.",
                    "mechanism": "Pairs Mission Control cards, real-time SSE Attention Inbox approvals, and mutex-guarded scheduled automations with a 4-tier citation auditor distinguishing OpenAlex/Crossref verified, local-BibTeX-only, metadata conflict, and missing keys.",
                    "result": "Catch citation mismatches before submission while background experiments continue safely when the window minimizes to the system tray.",
                    "route": "automations",
                    "routeTab": "rules",
                    "routeLabel": "Open Research Automations",
                },
            ],
            "benchmarks": [
                {
                    "scenario": "Clean-machine model routing & extension management prerequisites",
                    "before": "Required external loopback proxy or manual JSON/TOML file editing",
                    "after": "100% built-in 4-protocol gateway, SQLite budget ledger & visual skill/MCP creators",
                    "change": "0 external tool dependencies",
                },
                {
                    "scenario": "Native desktop installer download size",
                    "before": "150–300+ MiB for typical bundled Chromium/Electron apps",
                    "after": "~2.85 MiB Windows WebView2 .exe / ~2.32 MiB Ubuntu .deb",
                    "change": ">98% smaller package",
                },
                {
                    "scenario": "Warm desktop & 4-role Docker stack self-check (SCIAuto.exe --check)",
                    "before": "45–90 s redundant image rebuild check",
                    "after": "~3.3 s via OCI image revision fingerprint matching",
                    "change": ">13x faster warm check",
                },
                {
                    "scenario": "Automated test & release privacy/brand gate coverage",
                    "before": "Ad-hoc manual verification",
                    "after": "1,800+ Python tests + 218+ Node ESM tests + byte-level wheel/asset privacy scan",
                    "change": "0 failures · 0 secret leaks",
                },
            ],
            "securityAndDataSafety": [
                "0600 Credential Isolation & Zero Plaintext Echo: All model API keys and imported MCP secrets are stored under 0600 owner-only permissions; frontend responses, logs, and exported plugin .zip archives contain 0 plaintext secret bytes.",
                "Loopback Defense-in-Depth & Air-Gapped Canvas: Enforces HTTP 405 on GET state mutations, HTTP 401 256-bit session authentication, HTTP 403 DNS-rebinding Host validation, redirect target re-verification against SSRF, and strict default-src 'none'; connect-src 'none' CSP inside Generative UI sandboxes.",
                "100% Lossless Project & Docker Volume Upgrades: Upgrading the desktop installer or recreating :57043 / :56442 container stacks preserves all existing research projects and all 35 named Docker volumes in place.",
                "Release Artifact Provenance & Privacy Gate: Every wheel member, installer binary, and whitelisted document passes report_privacy byte-stream scanning.",
            ],
            "limitations": [
                "Explicit Authorization for Container-to-Host stdio MCP Calls: In Docker mode, HostPair exposes only sanitized read-only ecosystem metadata by default; host-side stdio MCP execution is permitted strictly for connectors explicitly imported by the user.",
                "16 MiB Composite Plugin Archive Safety Cap: Uploaded or Git-fetched plugin archives enforce a 16 MiB size cap and strict symlink/path-traversal rejection.",
                "Offline Zero-Telemetry Update Center: The in-app Release Center makes zero background network requests; upgrades remain user-controlled via SHA-256-verified installers.",
            ],
        },
    },
    {
        "version": "0.9.5",
        "date": "2026-12-08",
        "channel": "milestone",
        "zh": {
            "title": "SCIAuto v0.9.5 — 十域全套加固、输入框一级模型秒切与全站 Studio 原语统一",
            "tagline": "消除全站原生粗糙下拉框与系统悬浮提示，在双轨输入框正下方实现单点秒切模型与推理强度自动协商。",
            "highlights": [
                "双轨输入框正下方统一配备 StudioModelPicker 一级选模胶囊，支持搜索过滤、内联接入新渠道及单点切换自动收敛 effort 推理强度（零 409 冲突）。",
                "全量替换双轨业务视图全部原生 HTML select 为视口自适应翻转的 StudioSelect，全局挂载带 <kbd> 快捷键胶囊的 StudioTooltip（140ms 唤醒、相邻控件 0ms 热切）。",
                "完成科学计算容器 SPSS/R 回退解析、批注篮实时同步事件及 87 项 Monaco 动态语言模式按需闭包加固。",
            ],
            "breakthroughs": [
                {
                    "title": "输入框一级单点选模与推理强度自动对齐",
                    "pain": "在长文审阅或实验调试中途切换不同能力层级的模型时，旧推理档位不兼容常触发 409 参数报错或迫使离开当前草稿去设置页修改。",
                    "mechanism": "在输入框工具栏内联挂载模型选择与渠道接入浮层，切换模型时自动协商匹配目标模型的合法 effort 档位。",
                    "result": "不丢失一个字草稿即可完成新模型接入与单点无报错秒切。",
                    "route": "chat",
                    "routeTab": "composer",
                    "routeLabel": "返回对话工作台",
                },
                {
                    "title": "全站 StudioSelect 与 StudioTooltip 视觉交互统一",
                    "pain": "不同操作系统与浏览器下的原生下拉菜单和原生 title 提示框样式割裂、不支持快捷键键帽渲染且在暗色主题下对比度失衡。",
                    "mechanism": "构建视口 Portal 自适应翻转、完整支持 WAI-ARIA 键盘导航的 StudioSelect 与全局事件委托 StudioTooltip 引擎。",
                    "result": "运行态 DOM 原生 select 节点与悬停残留 title 属性全面清零，深浅双主题体验高度一致。",
                    "route": "settings",
                    "routeTab": "general",
                    "routeLabel": "查看界面与主题设置",
                },
            ],
            "benchmarks": [
                {
                    "scenario": "双轨业务视图运行态原生 <select> 与残留裸 title 数量",
                    "before": "多处系统默认原生下拉框与朴素白色系统悬浮框",
                    "after": "100% 迁移至 StudioSelect 与含 <kbd> 键帽的 StudioTooltip",
                    "change": "0 原生 select · 0 裸 title",
                },
                {
                    "scenario": "Monaco 代码编辑器科研与工程语言高亮包完整性",
                    "before": "部分冷门科研脚本按需加载存在缺块风险",
                    "after": "87 项动态语言模式模块离线完整闭包打包",
                    "change": "100% 离线高亮可用",
                },
            ],
            "securityAndDataSafety": [
                "前端渠道卡片与探测弹窗对 API Key 实施严格掩码脱敏，网络面板与 DOM 零明文密钥回显。",
                "4xx 非阻塞请求体排空加固，防止异常大体量错误请求造成本地回环连接挂起。",
            ],
            "limitations": [
                "浏览器安全沙箱内系统剪贴板写入需在用户显式点击事件上下文中触发。",
            ],
        },
        "en": {
            "title": "SCIAuto v0.9.5 — Ten-Domain Hardening, 1-Click Composer Model Switcher & Studio UI Primitives",
            "tagline": "Replaced every native OS dropdown and raw tooltip with keyboard-accessible StudioSelect and <kbd>-aware StudioTooltip primitives, plus 1-click composer model switching.",
            "highlights": [
                "Unified 1-click StudioModelPicker directly beneath the composer on both UI tracks with inline provider onboarding and automatic effort-level reconciliation (zero HTTP 409 mismatches).",
                "100% migration from native HTML <select> and raw title attributes to portal-positioned StudioSelect menus and 140ms-wake / 0ms-warm-handoff StudioTooltip cards.",
                "Hardened offline SPSS/R scientific file fallback parsing, live review-basket sync events, and 87 on-demand Monaco language mode chunks.",
            ],
            "breakthroughs": [
                {
                    "title": "Inline Composer Model Picker with Automatic Effort Reconciliation",
                    "pain": "Switching between reasoning and non-reasoning models mid-conversation previously required leaving the draft or risked 409 effort-parameter conflicts.",
                    "mechanism": "Embeds searchable model selection and inline endpoint setup directly in the composer toolbar with automatic effort capability negotiation.",
                    "result": "Connect or switch models in a single click without losing draft text or hitting parameter errors.",
                    "route": "chat",
                    "routeTab": "composer",
                    "routeLabel": "Go to Chat Composer",
                },
                {
                    "title": "Full-App StudioSelect & <kbd> StudioTooltip Unification",
                    "pain": "Native OS <select> menus and raw browser title tooltips broke dark-theme contrast and could not render structured shortcut keycaps.",
                    "mechanism": "Ships WAI-ARIA compliant viewport-flipping StudioSelect portals and a global delegated StudioTooltip engine.",
                    "result": "Zero native <select> nodes and zero raw title attributes across all 11 workspaces in Dark and Light themes.",
                    "route": "settings",
                    "routeTab": "general",
                    "routeLabel": "Open Appearance Settings",
                },
            ],
            "benchmarks": [
                {
                    "scenario": "Native <select> elements and raw title attributes in live DOM",
                    "before": "Mixed OS-default menus and unstyled system tooltips",
                    "after": "100% unified StudioSelect & <kbd> StudioTooltip primitives",
                    "change": "0 native <select> · 0 raw title",
                },
                {
                    "scenario": "Offline Monaco syntax highlighting closure",
                    "before": "Dynamic language chunks could miss offline assets",
                    "after": "All 87 dynamic language mode modules bundled offline",
                    "change": "100% offline coverage",
                },
            ],
            "securityAndDataSafety": [
                "Strict API key masking across all provider forms with zero plaintext echo to the DOM.",
                "Bounded non-blocking request-body draining on 4xx responses to prevent loopback socket stalls.",
            ],
            "limitations": [
                "Clipboard copy helpers require an explicit user click gesture under standard WebView/browser permissions.",
            ],
        },
    },
    {
        "version": "0.9.0",
        "date": "2026-12-08",
        "channel": "milestone",
        "zh": {
            "title": "SCIAuto v0.9.0 — 总控台、SSE 待办收件箱、定时科研巡检、气隙交互画布与逐块差异审阅",
            "tagline": "融合多智能体任务总控、实时执行领航 HUD、离线多图型 Mermaid / 生成式 UI 画布与论文级衬线阅读体验。",
            "highlights": [
                "新增跨会话 Mission Control 总控墙、SSE 实时推送的 Attention Inbox 待办收件箱与单规则互斥的 Automations 定时科研自动化引擎。",
                "对话流内置 Steps (k/N) + Focus 脉冲领航 HUD、纯离线 Mermaid 矢量渲染（支持真菱形、嵌套子图与类图）、Carousel 对比轮播与严格气隙隔离的 Generative UI 多版本画布。",
                "单行紧凑对话工具栏支持学术衬线（Editorial Serif）/ 无衬线切换、四档回复风格预设以及携带 Process.md 一键净窗接力。",
            ],
            "breakthroughs": [
                {
                    "title": "气隙沙箱 Generative UI 与 v1..vN 多版本产物画布",
                    "pain": "科研参数敏感性推演需要可交互控件，但允许生成式 HTML/JS 联网会带来严重的数据外泄隐患。",
                    "mechanism": "在 iframe 沙箱强制注入 default-src 'none'; connect-src 'none' 网络气隙 CSP，并建立跨轮次版本滑块与源码差异比对。",
                    "result": "零外部 CDN 依赖、零外泄通道，在对话右侧直接拖动参数滑块验证模型规律。",
                    "route": "chat",
                    "routeTab": "canvas",
                    "routeLabel": "打开对话与交互画布",
                },
                {
                    "title": "SSE 实时待办收件箱与失效实验节点选择性重验",
                    "pain": "上游清洗脚本或数据更新后，很难精准识别哪些下游统计与图表节点已过期需要重跑。",
                    "mechanism": "在 Attention Inbox 实时追踪审批请求、待答问题与上游变更导致的 DAG 失效节点，支持一键选择性重验。",
                    "result": "无需全量重跑整条流水线，精准修复受影响的下游证据节点。",
                    "route": "mission-control",
                    "routeTab": "inbox",
                    "routeLabel": "打开总控台与收件箱",
                },
            ],
            "benchmarks": [
                {
                    "scenario": "生成式交互小组件与 Mermaid 科研图表外网依赖",
                    "before": "依赖在线 CDN 脚本渲染",
                    "after": "100% 本机纯离线矢量布局 + connect-src 'none' 气隙沙箱",
                    "change": "0 外网请求 · 100% 离线可用",
                },
                {
                    "scenario": "高并发定时巡检与多标签写入稳定性",
                    "before": "并发触发易出现重复执行或文件竞争",
                    "after": "单规则执行互斥锁 + SQLite WAL 模式",
                    "change": "0 锁库 · 0 重复触发",
                },
            ],
            "securityAndDataSafety": [
                "全面加固回环 HTTP 接口：拦截 GET 状态修改请求（405）、校验 Host 头阻断 DNS 重绑定（403）并在 HTTP 重定向时重验目标地址阻断 SSRF。",
                "回复风格预设通过后端独立系统上下文槽位注入，保持用户原始提问消息历史 100% 纯净零污染。",
            ],
            "limitations": [
                "气隙 Generative UI 画布出于安全策略主动禁止加载任何外部网络图片、字体或第三方远程 API。",
            ],
        },
        "en": {
            "title": "SCIAuto v0.9.0 — Mission Control, SSE Attention Inbox, Automations, Air-Gapped Canvas & Hunk Review",
            "tagline": "Brought multi-session Mission Control, live Steps/Focus execution HUD, offline Mermaid & air-gapped Generative UI artifacts, and editorial serif reading mode to the workbench.",
            "highlights": [
                "Added Mission Control session wall, real-time SSE Attention Inbox (inline plan approvals & selective stale-DAG re-verification), and mutex-protected scheduled Automations.",
                "Built-in live Steps (k/N) + Focus HUD, 100% offline Mermaid vector diagrams (diamonds, nested subgraphs, classDiagrams), Carousels, and v1..vN versioned Generative UI artifacts.",
                "Single-row composer toolbar with Editorial Serif / Sans toggle, 4 response-style presets injected cleanly via backend system slots, and 1-click Process.md clean-window handoff.",
            ],
            "breakthroughs": [
                {
                    "title": "Air-Gapped Generative UI & Multi-Version Artifact Canvas",
                    "pain": "Interactive parameter simulations accelerate research insight, but allowing LLM-generated HTML/JS network access risks exfiltrating local manuscript data.",
                    "mechanism": "Sandboxes every interactive widget under strict default-src 'none'; connect-src 'none' CSP with v1..vN version history and source diffing.",
                    "result": "Explore interactive simulations side-by-side with zero CDN dependencies and zero outbound network channels.",
                    "route": "chat",
                    "routeTab": "canvas",
                    "routeLabel": "Open Chat & Artifact Canvas",
                },
                {
                    "title": "Real-Time SSE Attention Inbox & Selective Stale-Node Re-Verification",
                    "pain": "When upstream data or preprocessing changes, identifying and re-running only invalidated downstream figures and tables is tedious.",
                    "mechanism": "Streams plan approvals, questions, and upstream-invalidated DAG nodes over /local/events SSE with 1-click selective re-verification.",
                    "result": "Keep multi-stage scientific evidence chains consistent without re-running unaffected stages.",
                    "route": "mission-control",
                    "routeTab": "inbox",
                    "routeLabel": "Open Mission Control",
                },
            ],
            "benchmarks": [
                {
                    "scenario": "External CDN / network calls for Mermaid & Generative UI",
                    "before": "Typical web shells fetch remote rendering scripts",
                    "after": "100% offline vector layout + connect-src 'none' air-gapped CSP",
                    "change": "0 external requests",
                },
                {
                    "scenario": "Concurrent scheduled automations & multi-tab state writes",
                    "before": "Risk of overlapping runs or SQLite lock contention",
                    "after": "Per-rule execution mutex + SQLite WAL concurrency",
                    "change": "0 lock errors",
                },
            ],
            "securityAndDataSafety": [
                "Hardened loopback endpoints with HTTP 405 GET-mutation rejection, HTTP 403 DNS-rebinding Host checks, and redirect target SSRF re-validation.",
                "Response style presets inject via dedicated backend system context slots without polluting user chat transcripts.",
            ],
            "limitations": [
                "Air-gapped Generative UI widgets intentionally block all external web URLs, remote fonts, and third-party APIs.",
            ],
        },
    },
    {
        "version": "0.8.0",
        "date": "2026-12-07",
        "channel": "milestone",
        "zh": {
            "title": "SCIAuto v0.8.0 — 原生 WebView2 桌面壳层、15 项实时状态托盘与四角色本地沙箱引擎",
            "tagline": "告别笨重浏览器捆绑包与云端镜像依赖，以 ~2.8 MiB 轻量原生桌面窗口串联论文排版、持久 Jupyter 内核与 30+ 科学数据查看器。",
            "highlights": [
                "发布独立 Windows WebView2 原生桌面窗口（Win11 沉浸式暗色标题栏、#171717 一体化环境向导、全局快捷键与 15 项实时在线探测托盘菜单）及 Debian/Ubuntu .deb 桌面包。",
                "支持「免 Docker 本机 Python 虚拟环境」与「本地四角色隔离 Docker 沙箱（workbench / paper-mcp / science-runner / typesetter，支持官方/清华 TUNA/中科大 USTC 镜像）」双运行引擎任选。",
                "左右无遮罩并排分屏集成 LaTeX/Typst 真实编译与 PDF 定位、SVG 鼠标框选局部重绘、持久 Python .ipynb 内核双向保存及 .mrc / .pdb 等 30+ 科学格式查看器。",
            ],
            "breakthroughs": [
                {
                    "title": "无遮罩实时科研分屏（论文 PDF + 图表框选重绘 + 持久 .ipynb 内核）",
                    "pain": "对话、代码笔记本与 LaTeX 编译分布在不同软件窗口，改一行绘图代码或公式需要反复导出切换查看。",
                    "mechanism": "在同一原生窗口内提供可拖拽多标签与左右无遮罩实时分屏，直连本地 Tectonic/XeLaTeX 排版与工程磁盘持久 Jupyter 内核。",
                    "result": "左侧推演讨论，右侧秒级查看编译后的 PDF 排版、复算 .ipynb 单元格或框选修订 SVG 坐标轴与图例。",
                    "route": "workflow",
                    "routeTab": "dag",
                    "routeLabel": "查看科研工作流编排",
                },
                {
                    "title": "超轻量原生桌面壳层与后台托盘驻留",
                    "pain": "重型跨平台壳层动辄数百 MB，且不小心点击右上角关闭窗口就中断了正在运行的长时间科学计算任务。",
                    "mechanism": "复用系统原生 WebView2 构建 ~2.8 MiB 独立桌面程序，屏蔽网页干扰快捷键，关闭主窗口时先平稳退出全屏再平滑收起至系统托盘。",
                    "result": "安装秒级完成，后台实验零中断，单击托盘即刻恢复工作现场。",
                    "route": "hosts",
                    "routeTab": "overview",
                    "routeLabel": "查看主机与运行环境",
                },
            ],
            "benchmarks": [
                {
                    "scenario": "内置离线排版与代码字体完整性",
                    "before": "依赖系统预装或在线拉取 Google Fonts",
                    "after": "安装包内置 Geist 与 JetBrains Mono 离线字体资源",
                    "change": "100% 离线高清排版",
                },
                {
                    "scenario": "窗口关闭时的后台长任务存活率",
                    "before": "关闭浏览器标签页易丢失运行态观察",
                    "after": "关闭平滑收起至 15 项系统托盘，随时直达各工作区",
                    "change": "后台实验 0 中断",
                },
            ],
            "securityAndDataSafety": [
                "桌面端 WebView2 用户数据目录按实例独立隔离，仅在 127.0.0.1 回环源注入桌面桥接对象，跨源导航物理阻断桥接暴露。",
                "科学计算与排版沙箱默认 drop ALL Linux capabilities 并启用 no-new-privileges 与只读根文件系统。",
            ],
            "limitations": [
                "Windows 原生桌面窗口依赖系统自带 Microsoft Edge WebView2 Runtime（Windows 10/11 默认已内置）。",
            ],
        },
        "en": {
            "title": "SCIAuto v0.8.0 — Native WebView2 Desktop Shell, 15-Action System Tray & Four-Role Local Sandboxes",
            "tagline": "Shipped a ~2.8 MiB native desktop shell uniting live LaTeX/Typst PDF compilation, persistent Jupyter notebooks, SVG region redraw, and 30+ scientific file viewers without heavy browser bundling.",
            "highlights": [
                "Native Windows WebView2 desktop window (immersive dark title bar, #171717 integrated environment wizard, desktop shortcuts, and 15-action live health-probing system tray) plus Debian/Ubuntu .deb package.",
                "Dual local execution engines: Docker-free local Python 3.11+/Conda virtual environments or 4-role isolated local Docker containers (workbench, paper-mcp, science-runner, typesetter).",
                "Unobstructed side-by-side split pane uniting live LaTeX/Typst PDF typesetting, SVG bounding-box redraw, persistent disk-backed .ipynb kernels, and 30+ scientific format inspectors (.mrc, .pdb, etc.).",
            ],
            "breakthroughs": [
                {
                    "title": "Unobstructed Side-by-Side Split Workbench (PDF + SVG Redraw + Live .ipynb)",
                    "pain": "Juggling separate chat tabs, Overleaf, Jupyter, and figure editors breaks scientific context on every iteration.",
                    "mechanism": "Integrates draggable multi-tab chat on the left with live LaTeX/Typst PDF rendering, persistent Python notebook kernels, and region-selectable SVG figure editing on the right.",
                    "result": "Verify typeset equations, re-run notebook cells, and refine figure panels side-by-side in real time.",
                    "route": "workflow",
                    "routeTab": "dag",
                    "routeLabel": "Open Workflow DAG",
                },
                {
                    "title": "Ultra-Light Native Shell with Background Tray Continuity",
                    "pain": "Closing a browser window accidentally can interrupt monitoring of long-running local experiments.",
                    "mechanism": "Uses native OS WebView2 (~2.8 MiB installer), suppresses browser clutter shortcuts, and smoothly collapses to a 15-item system tray on window close.",
                    "result": "Instant installation and uninterrupted background runs with 1-click tray restoration.",
                    "route": "hosts",
                    "routeTab": "overview",
                    "routeLabel": "Open Hosts & Terminals",
                },
            ],
            "benchmarks": [
                {
                    "scenario": "UI & code typography availability in offline labs",
                    "before": "Relied on remote font CDNs or inconsistent OS defaults",
                    "after": "Bundled offline Geist and JetBrains Mono WOFF2 fonts",
                    "change": "100% offline crisp rendering",
                },
                {
                    "scenario": "Background experiment continuity on window close",
                    "before": "Closing browser tab lost active workspace frame",
                    "after": "Collapses cleanly to 15-action live system tray",
                    "change": "0 background interruption",
                },
            ],
            "securityAndDataSafety": [
                "Isolated WebView2 user-data profile; desktop bridge objects inject exclusively on 127.0.0.1 loopback origins and block off-loopback exposure.",
                "Sandboxed compute and typesetting containers drop ALL Linux capabilities with read-only root filesystems and no-new-privileges.",
            ],
            "limitations": [
                "Windows native desktop window uses the built-in Microsoft Edge WebView2 Runtime included with Windows 10/11.",
            ],
        },
    },
)


def list_releases() -> list[dict[str, Any]]:
    """Return a deep copy of all structured bilingual release records (newest first)."""
    # The app filters by product version. Keep the original 1.0.0 entry in the changelog.
    return copy.deepcopy([_WINDOWS_UPDATE, *(r for r in _RELEASE_LEDGER if r["version"] != PRODUCT_VERSION)])


def get_release(version: str = PRODUCT_VERSION) -> dict[str, Any]:
    target = str(version or PRODUCT_VERSION).strip().lstrip("vV")
    if target in (PRODUCT_VERSION, WINDOWS_TAG[1:]):
        return copy.deepcopy(_WINDOWS_UPDATE)
    for release in _WINDOWS_EDITIONS[1:]:
        if target == release["tag"][1:]:
            return copy.deepcopy(release)
    for item in _RELEASE_LEDGER:
        if item["version"] == target:
            return copy.deepcopy(item)
    raise KeyError(f"Unknown SCIAuto release version: {version}")


_INLINE_CODE_TOKENS_RE = re.compile(
    r"(?<!`)"
    r"("
    r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^>`]*)?>"
    r"|\$\{[A-Za-z0-9_*:-]+\}"
    r"|\\[A-Za-z]+\{[^}`]*\}"
    r"|SCIAuto\.exe\s+--check"
    r"|\b(?:StudioSelect|StudioTooltip|StudioModelPicker|HostPair|SKILL\.md|Process\.md|report_privacy|mcpServers|limitDailyUsd|limitMonthlyUsd)\b"
    r"|Ctrl\+I"
    r"|(?<=\s)/btw(?=\s|[，。、,;；)）])"
    r")"
    r"(?!`)"
)


def _md_escape_inline(text: str, *, in_table: bool = False) -> str:
    """Safely format plain-text ledger strings into GFM without leaking raw HTML tags or MathJax `$`."""
    raw = str(text or "")
    if not raw:
        return ""
    # Split by existing inline code spans so we never double-wrap backticks
    parts = re.split(r"(`[^`\n]+`)", raw)
    out: list[str] = []
    for idx, seg in enumerate(parts):
        if idx % 2 == 1:
            out.append(seg)
        else:
            escaped = _INLINE_CODE_TOKENS_RE.sub(r"`\1`", seg)
            if in_table:
                escaped = escaped.replace("|", "\\|")
            out.append(escaped)
    return "".join(out)


def _format_asset_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / 1048576:.2f} MiB"
    return f"{num_bytes:,} B"


def _windows_verify_command(version: str) -> str:
    return ("& {\n"
            f"$file = Get-Item -LiteralPath '.\\SCIAuto-{version}-windows-x64.exe' -ErrorAction Stop\n"
            "$actual = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256 -ErrorAction Stop).Hash\n"
            "$checks = Get-Content -LiteralPath .\\SHA256SUMS -ErrorAction Stop\n"
            "$entries = @($checks | Where-Object { $_.EndsWith('  ' + $file.Name) })\n"
            "if ($entries.Count -ne 1 -or $entries[0] -ne ($actual + '  ' + $file.Name)) { throw 'Verification failed' }\n"
            "'Verified'\n}")


def _render_single_lang_release(
    entry: dict[str, Any],
    *,
    lang: str,
    deliverables: dict[str, dict[str, Any]] | None,
    application_commit: str,
    distribution_commit: str,
) -> str:
    ver = entry["version"]
    loc = entry[lang]
    is_zh = lang == "zh"

    lines: list[str] = [
        f"> **{_md_escape_inline(loc['title'])}**",
        ">",
        f"> {_md_escape_inline(loc['tagline'])}",
        "",
        f"## {'核心亮点' if is_zh else 'Highlights'}",
        "",
    ]
    for item in loc["highlights"]:
        lines.append(f"- {_md_escape_inline(item)}")
    lines.append("")

    lines.append(
        f"## {'关键能力演进（痛点 → 机制 → 可核对收益）' if is_zh else 'Key Capability Evolution (Bottleneck → Mechanism → Verifiable Gain)'}"
    )
    lines.append("")
    for idx, b in enumerate(loc["breakthroughs"], 1):
        lines.append(f"### {idx}. {_md_escape_inline(b['title'])}")
        if is_zh:
            lines.append(f"- **科研痛点**：{_md_escape_inline(b['pain'])}")
            lines.append(f"- **核心机制**：{_md_escape_inline(b['mechanism'])}")
            lines.append(f"- **可核对结果**：{_md_escape_inline(b['result'])}")
        else:
            lines.append(f"- **Bottleneck**: {_md_escape_inline(b['pain'])}")
            lines.append(f"- **Mechanism**: {_md_escape_inline(b['mechanism'])}")
            lines.append(f"- **Verifiable Gain**: {_md_escape_inline(b['result'])}")
        lines.append("")

    lines.append(f"## {'质量、性能与体积实测基线' if is_zh else 'Measured Quality & Performance Baseline'}")
    lines.append("")
    if is_zh:
        lines.append("| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |")
    else:
        lines.append("| Scenario | Baseline / Conventional | Measured in SCIAuto | Change |")
    lines.append("| :--- | :--- | :--- | :--- |")
    for row in loc["benchmarks"]:
        sc = _md_escape_inline(row["scenario"], in_table=True)
        bf = _md_escape_inline(row["before"], in_table=True)
        af = _md_escape_inline(row["after"], in_table=True)
        ch = _md_escape_inline(row["change"], in_table=True)
        lines.append(f"| {sc} | {bf} | {af} | **{ch}** |")
    lines.append("")

    lines.append(f"## {'安全加固、数据保护与溯源保证' if is_zh else 'Security, Data Protection & Provenance'}")
    lines.append("")
    for s in loc["securityAndDataSafety"]:
        lines.append(f"- {_md_escape_inline(s)}")
    if application_commit:
        label = "构建源码提交指纹（OCI Image Revision）" if is_zh else "Application Build Commit (OCI Image Revision)"
        lines.append(f"- **{label}**: `{application_commit}`")
    if distribution_commit:
        label = "受控白名单发布树提交指纹" if is_zh else "Controlled Whitelist Distribution Commit"
        lines.append(f"- **{label}**: `{distribution_commit}`")
    lines.append("")

    lines.append(f"## {'适用边界与已知限制' if is_zh else 'Scope & Limitations'}")
    lines.append("")
    for lim in loc["limitations"]:
        lines.append(f"- {_md_escape_inline(lim)}")
    lines.append("")

    lines.append(f"## {'下载安装、升级与 SHA-256 校验' if is_zh else 'Download, Upgrade & SHA-256 Verification'}")
    lines.append("")
    if entry.get("tag") in _WINDOWS_TAGS:
        lines.extend([_windows_links(lang, entry), ""])
    if is_zh:
        lines.append(
            "保存工作，等待任务结束，从托盘停止服务并正常退出，再备份工程和配置。请从可信发布渠道取得同版 SHA256SUMS，在下载目录执行下方命令自动校验。示例中的文件名应换成实际下载的安装包名。免安装包请解压到新目录。"
        )
    else:
        lines.append(
            "Save your work and wait for jobs to finish. Stop the service from the tray and exit normally before backing up projects and settings. Obtain SHA256SUMS from the trusted release, then run the automatic check below with the downloaded filename. Extract portable ZIPs into a new directory."
        )
    lines.append("")
    lines.append("```powershell")
    lines.append("# Windows PowerShell")
    lines.append(_windows_verify_command(ver))
    lines.append("```")
    lines.append("")
    lines.append("```bash")
    lines.append("# Linux / macOS")
    lines.append("sha256sum -c SHA256SUMS")
    lines.append("```")
    lines.append("")

    if deliverables:
        windows = [(name, zh if is_zh else en) for name, zh, en in _WINDOWS_ASSETS if name != "SHA256SUMS"]
        if ver != PRODUCT_VERSION:
            windows = [(f"SCIAuto-{ver}-windows-x64.exe", "Windows x64")]
        asset_order = (
            *windows,
            (
                f"sciauto_{ver}_amd64.deb",
                "Debian / Ubuntu x86-64 桌面软件包" if is_zh else "Debian / Ubuntu x86-64 Desktop Package",
            ),
            (
                "components.json",
                "本地自配置运行载荷、图标与四角色容器清单" if is_zh else "Self-provisioning runtime payload, icon & 4-role container manifest",
            ),
            (
                "THIRD_PARTY_SOURCES.json",
                "上游开源组件许可证与源码溯源索引" if is_zh else "Upstream open-source license & provenance index",
            ),
            (
                "SHA256SUMS",
                "发行附件逐字节 SHA-256 校验清单" if is_zh else "Release asset SHA-256 checksum manifest",
            ),
        )
        if is_zh:
            lines.append("| 发行附件 | 大小 | 平台与用途 |")
        else:
            lines.append("| Asset | Size | Platform / Purpose |")
        lines.append("| :--- | ---: | :--- |")
        checksum_lines: list[str] = []
        for fname, desc in asset_order:
            meta = deliverables.get(fname)
            if meta:
                lines.append(f"| `{fname}` | `{_format_asset_size(int(meta['bytes']))}` | {desc} |")
                checksum_lines.append(f"{meta['sha256']}  {fname}")
        lines.append("")
        if checksum_lines:
            lines.append("**SHA-256 校验清单 (`SHA256SUMS`)**：" if is_zh else "**SHA-256 Checksum Manifest (`SHA256SUMS`)**:")
            lines.append("")
            lines.append("```text")
            lines.extend(checksum_lines)
            lines.append("```")
            lines.append("")

    return "\n".join(lines).strip()


def render_github_release_markdown(
    version: str = PRODUCT_VERSION,
    *,
    deliverables: dict[str, dict[str, Any]] | None = None,
    application_commit: str = "",
    distribution_commit: str = "",
) -> str:
    """Render deterministic 7-section bilingual (`zh` primary + `<!-- lang:zh -->` + collapsible `en` mirror) GitHub Release notes."""
    entry = get_release(version)
    zh_block = _render_single_lang_release(
        entry,
        lang="zh",
        deliverables=deliverables,
        application_commit=application_commit,
        distribution_commit=distribution_commit,
    )
    en_block = _render_single_lang_release(
        entry,
        lang="en",
        deliverables=deliverables,
        application_commit=application_commit,
        distribution_commit=distribution_commit,
    )
    en_summary = f"🌐 English Release Notes — {entry['en']['title']} (Click to expand)"
    return (
        f"{zh_block}\n\n"
        f"---\n\n"
        f"{BILINGUAL_SPLIT_MARKER}\n\n"
        f"<details>\n"
        f"<summary><strong>{en_summary}</strong></summary>\n\n"
        f"{en_block}\n\n"
        f"</details>\n"
    )


def _unwrap_details_block(segment: str) -> str:
    s = segment.strip()
    if s.startswith("---"):
        s = s[3:].strip()
    s = re.sub(r"^<details>\s*<summary>[\s\S]*?</summary>\s*", "", s, count=1)
    s = re.sub(r"\s*</details>\s*$", "", s, count=1)
    if s.endswith("---"):
        s = s[:-3].strip()
    return s.strip()


def parse_bilingual_release_markdown(markdown_text: str) -> dict[str, str]:
    """Split a `<!-- lang:zh -->` GitHub Release body into `{'en': ..., 'zh': ...}`."""
    raw = str(markdown_text or "")
    if BILINGUAL_SPLIT_MARKER not in raw:
        stripped = raw.strip()
        return {"en": stripped, "zh": stripped}
    first_part, second_part = raw.split(BILINGUAL_SPLIT_MARKER, 1)
    a = _unwrap_details_block(first_part)
    b = _unwrap_details_block(second_part)
    # Detect whether Chinese is placed first (primary visual layout) or second
    if "## 核心亮点" in a or ("## Highlights" in b and "## 核心亮点" not in b):
        return {"zh": a, "en": b}
    return {"en": a, "zh": b}


def render_readme_whats_new_markdown(*, lang: str = "zh", limit: int = 3) -> str:
    """Render the rolling '最新动态 / What's New' strip for README.md and README_EN.md."""
    use_lang = "en" if str(lang).lower().startswith("en") else "zh"
    items = list_releases()[: max(1, int(limit))]
    out: list[str] = []
    for entry in items:
        loc = entry[use_lang]
        hl = _md_escape_inline(loc["highlights"][0])
        title_tail = _md_escape_inline(loc["title"].split("—", 1)[-1].strip())
        out.append(f"- **`v{entry['version']}`（{entry['date']}）** — **{title_tail}**：{hl}")
    return "\n".join(out)


def render_changelog_markdown() -> str:
    """Render the canonical bilingual-indexed CHANGELOG.md directly from the single-source release ledger."""
    lines: list[str] = [
        "# CHANGELOG · 版本更新与演进档案",
        "",
        "本档案由 SCIAuto 单一版本真源确定性生成，同步驱动 GitHub Releases 页面与桌面端内置离线「版本与更新中心（What's New）」。",
        "",
        "> 语言导航：[简体中文主页](README.md) · [English README](README_EN.md) · [许可证 (MIT)](LICENSE) · [开源组件声明](THIRD_PARTY_NOTICES.md)",
        "",
        "---",
        "",
    ]
    for entry in (*_WINDOWS_EDITIONS, *_RELEASE_LEDGER):
        ver = entry["version"]
        dt = entry["date"]
        zh = entry["zh"]
        en = entry["en"]
        lines.append(f"## [{entry.get('tag', ver)}] - {dt}")
        if entry.get("tag") in _WINDOWS_TAGS:
            lines.extend(["", _windows_links("zh", entry)])
        lines.append("")
        lines.append(f"### {_md_escape_inline(zh['title'])}")
        lines.append(f"*{_md_escape_inline(en['title'])}*")
        lines.append("")
        lines.append(f"> {_md_escape_inline(zh['tagline'])}")
        lines.append("")
        lines.append("#### 核心亮点 (Highlights)")
        lines.append("")
        for h in zh["highlights"]:
            lines.append(f"- {_md_escape_inline(h)}")
        lines.append("")
        lines.append("#### 关键能力演进（痛点 → 机制 → 可核对收益）")
        lines.append("")
        for idx, b in enumerate(zh["breakthroughs"], 1):
            lines.append(f"{idx}. **{_md_escape_inline(b['title'])}**")
            lines.append(f"   - **科研痛点**：{_md_escape_inline(b['pain'])}")
            lines.append(f"   - **核心机制**：{_md_escape_inline(b['mechanism'])}")
            lines.append(f"   - **可核对结果**：{_md_escape_inline(b['result'])}")
        lines.append("")
        lines.append("#### 实测基线 (Measured Baseline)")
        lines.append("")
        lines.append("| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for row in zh["benchmarks"]:
            sc = _md_escape_inline(row["scenario"], in_table=True)
            bf = _md_escape_inline(row["before"], in_table=True)
            af = _md_escape_inline(row["after"], in_table=True)
            ch = _md_escape_inline(row["change"], in_table=True)
            lines.append(f"| {sc} | {bf} | {af} | **{ch}** |")
        lines.append("")
        lines.append("#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)")
        lines.append("")
        for s in zh["securityAndDataSafety"]:
            lines.append(f"- {_md_escape_inline(s)}")
        lines.append("")
        lines.append("#### 适用边界与已知限制 (Scope & Limitations)")
        lines.append("")
        for lim in zh["limitations"]:
            lines.append(f"- {_md_escape_inline(lim)}")
        lines.append("")
        lines.append("---")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _build_hash(value: Any, length: int) -> str:
    """Reject placeholders and arbitrary setup fields before they reach the UI."""
    if not isinstance(value, str) or len(value) != length or value == "0" * length:
        return ""
    return value.lower() if re.fullmatch("[0-9a-fA-F]+", value) else ""


def build_release_center_payload(*, runtime_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build 100% offline zero-telemetry payload for `/local/release-info` and in-app Release Center."""
    meta = dict(runtime_meta or {})
    trial = meta.get("isolatedTrial") is True
    if trial:
        in_container, mode_label, source = False, "trial", "trial"
    else:
        in_container = bool(meta.get("containerMode")) or (
            os.environ.get("SCIAUTO_CONTAINER_MODE", "").strip() == "1" or Path("/.dockerenv").exists()
        )
        mode_label = str(meta.get("engineMode") or ("local-docker" if in_container else "local-python"))
        source = "setup-profile" if meta.get("hasSetupProfile") else "unknown"
    ver = PRODUCT_VERSION
    return {
        "ok": True,
        "productVersion": ver,
        "channel": RELEASE_CHANNEL,
        "controlledWhitelistCount": len(CONTROLLED_DISTRIBUTION_WHITELIST),
        "runtime": {
            "engineMode": mode_label,
            "containerMode": in_container,
            "hostPairBridged": bool(meta.get("hostPairBridged")),
            "isolatedTrial": trial,
            "buildSource": source,
            "applicationCommit": _build_hash(meta.get("applicationCommit"), 40),
            "wheelSha256": _build_hash(meta.get("wheelSha256"), 64),
            "offlineZeroTelemetry": True,
            "volumesProtected": True,
            "zeroExternalProxyDependency": True,
        },
        "verificationCommands": {
            "desktopSelfCheck": "SCIAuto.exe --check",
            "powershellVerify": _windows_verify_command(ver),
            "posixVerify": "sha256sum -c SHA256SUMS",
        },
        "releases": list_releases(),
    }
