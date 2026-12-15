<div align="center">

<img src="docs/product/icon-128.png" width="76" alt="SCIAuto">

# SCIAuto

**本地优先的 AI 科研工作台**

在同一个项目里查文献、用 Python 或 R 跑分析、用 LaTeX 或 Typst 写论文。

把图和生成它的数据、脚本放在一起，返修时随时可以重画。

<a href="https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r6"><img alt="Windows v1.0.0-r6" src="https://img.shields.io/badge/Windows-v1.0.0--r6-2563eb"></a>
<a href="https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r2"><img alt="Linux amd64" src="https://img.shields.io/badge/Linux-amd64-475569"></a>
<a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-0f766e"></a>

**[Windows 离线版](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline.exe)** · [Linux](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r2/sciauto_1.0.0_amd64.deb) · [Mac 预览版](release/desktop/MACOS.md) · [所有版本](https://github.com/Frrrrred/SCIAuto/releases) · [English](README_EN.md)

**Windows r6** 支持在 CC Switch 未启用代理时配置直连。发送后立即显示提问，回复文字和工具进度随到随显。重连预览不会重复提交提问。

[快速开始](#快速开始) · [工作流](#科研工作流) · [模型与扩展](#模型与扩展) · [安装指南](#安装与配置)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/product/workbench-dark.png">
  <img src="docs/product/workbench.png" width="49%" alt="文献整理项目中的会话选项，可选择先审方案，再确认执行">
</picture>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/product/ecosystem-and-review-dark.png">
  <img src="docs/product/ecosystem-and-review-light.png" width="49%" alt="方法学技能库与扩展中心，可浏览科研技能或导入已有工具">
</picture>

<sub>查看大图　<a href="docs/product/workbench.png">会话选项</a> · <a href="docs/product/ecosystem-and-review-light.png">科研技能库</a></sub>

</div>

## 快速开始

1. **打开工作台。** 运行 [Windows 离线版](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline.exe)，选择「本机 Python」，核对项目目录。使用内置 Python 时点击「一键配置」，使用已有 Python 3.11+ 时选择解释器并点击「保存并配置」。
2. **连接模型。** 在「设置 → 模型服务 · 套餐」中添加服务，或使用本机 Ollama、[CC Switch](#模型与扩展)。
3. **试跑一次分析。** 在项目对话的「会话选项」里选择「单智能体 · 直接执行」，用下面的虚构数据试一试。

> **审稿人问**　“A 组看起来更慢。如果不算最慢的那一次，两组还差多少？”

```text
两组耗时，单位为秒
A 组：8, 9, 10, 9, 14
B 组：6, 8, 7, 9, 10

用 Python 标准库画散点图，
标出两组均值，保留所有数据。
比较计入和不计入 14 秒时
两组均值的差距。
保存脚本、结果表和 SVG 图。
```

**核对结果**　A 组平均慢 **2 秒**。暂不计入 14 秒这次观测后，差距缩小到 **1 秒**。

## 科研工作流

- **查原文**　用题名或 DOI 找到论文，对照图注和方法段，列出待确认的参数。
- **审方案**　用 `/plan` 拟定分析方案，批注修改后再批准执行。
- **跑分析**　查看 Python 或 R 的运行进度。分批任务中断后，可[从已保存的断点继续](docs/program-checkpoints.md)。
- **核对变更**　在「科研成果」中核对数据、图件与稿件的关联。打开原流程，预览受影响的步骤，确认后再重算。先比较新旧结果，采用时再备份并替换工作文件。可从「成果版本」恢复原件。
- **比对样本**　按样本 ID、分组和时间点对齐新旧表格。需要跨进程恢复时，逐次确认「保存本地进度」。默认不保存恢复记录。
- **用服务器跑大任务**　通过 SSH 同步项目，按需传输有变化的数据块。在远程工作站或 Slurm 集群上提交任务，查看进度和日志，再把结果取回项目。
- **改论文**　调整脚本重新出图，预览 SVG，再用 LaTeX 或 Typst 编译论文。

## 模型与扩展

在对话中切换模型，在设置中查看用量和预算。你也可以导入科研技能，或通过 MCP 连接自己的工具。

<details>
<summary><strong>本地预览 · 直接调用 CC Switch 账号、并行审校与 Hindsight（r6 安装包未包含）</strong></summary>

**调用已有 API 账号**

1. 在本机桌面端打开「设置 → 模型服务 · 套餐 → CC Switch → 选择供应商」。逐个核对供应商、目标地址、协议和模型 ID。同名模型以不同渠道区分。
2. 只为信任的地址勾选授权。填写模型 ID 时直接加入目录，留空时会用该账号查询模型列表。授权适用于当前本机服务，可单独撤销，服务退出后失效。密钥只在授权和调用期间只读获取，SCIAuto 不复制保存。地址或密钥变化后请重新授权。
3. 选择「发送测试」会实际请求一次模型，可能计费。测试只发送 `Reply with OK.`，不含工程内容。收到完整回复后选择「在对话中使用」。实际对话会把相关上下文交给所选服务商。

仅可引用能确认地址和静态 API Key 的配置。托管登录、环境变量引用和未知配置不会自动转换。订阅账号请使用 CC Switch 支持的路由，其他渠道可独立添加。SCIAuto 不切换全局供应商。

**并行分析与审校**

先选主模型，再在「会话选项 → 多智能体」指定分析模型和独立审校模型。允许并行委派后，两路分别处理任务目标，主模型综合结果。首次调用至少需要三次模型请求。若渠道变化或单路失败，请先核对任务状态，避免重复计费。

**工程记忆与 Hindsight**

工程所有者可在「研究记忆 → Hindsight · 管理与监控」启用已运行的[本机 Hindsight 服务](https://github.com/hindsightai/hindsight)。默认关闭，仅连接 `127.0.0.1:8888`。可在启动 SCIAuto 前设置 `SCIAUTO_HINDSIGHT_PORT` 和可选的 `SCIAUTO_HINDSIGHT_API_KEY`。SCIAuto 不会自行安装或启动服务。

刷新可查看健康状态、文档、事实、待处理和失败操作。每次写入前预览并确认单条已批准的记忆，同条写入会替换服务端旧版本。召回仅展示本地仍有效且版本匹配的记忆，点选后以 `@memory` 加入草稿。盲法和安全模式会阻止发送。Hindsight 可以自行调用云端模型，启用前请核对其配置。停用或删除本地记忆不会清除 Hindsight 中的副本。

</details>

<details>
<summary><strong>连接已有的 CC Switch</strong></summary>

在「设置 → 模型服务 · 套餐 → CC Switch」点击「检测并同步」。先确认 [CC Switch](https://github.com/farion1231/cc-switch/blob/main/README_ZH.md) 中对应应用当前生效的模式。

**Windows r6 · 直连配置与实时对话**　可识别 6 类支持代理的应用和 13 类独立客户端。实际可用模型取决于转发方式、服务商和账号授权。

- **直连或独立客户端**　可保持现有模式。点击「在 SCIAuto 配置直连」，选择服务商支持的 Messages、Chat Completions、Responses、Gemini 或 Ollama，核对地址并按需填写独立的 API 密钥。各账号分开添加。配置中的模型 ID 仅供核对，可能来自其他渠道，点击填入后仍需自行确认。
- **官方订阅**　登录由原客户端或 CC Switch 管理。只有允许转发的账号才能通过路由使用。切换账号后请重新检测。客户端专用登录无法当作 API 密钥。DeepSeek Harness 等独立客户端自行管理模型。
- **实时对话**　发送后先显示提问，随后显示已收到的公开文字和工具进度。服务商仅返回完整结果时，正文在返回后显示。

**使用本地代理**　在 CC Switch 的应用页选择「路由」，点「开始路由」。只切换标签不会启用代理。回到 SCIAuto 检测并同步，选中模型后点击「在对话中使用」。

**普通路由也能用，不必开启聚合。** 各应用独立发布模型。CC Switch 里的供应商列表、调用记录和代理当前发布的目录可能不同。SCIAuto 按应用显示检测结果，只查询目录，不发测试对话。

- **已发布模型**　保留自动检测。端口变更时可在「连接设置」填写本机端口，再点「保存并检测」。同一端口上的已启用渠道仍分别检测。若需要密钥，只填写该渠道的本地代理访问密钥，勿粘贴上游 API 密钥或账户登录令牌。
- **目录为空或缺少模型**　进入「连接设置」，从「近期使用 · 待确认」填入当前路由成功用过的请求 ID，或点「手动补充代理模型」。核对应用、协议和 ID 后保存，回到列表选择「在对话中使用」。例如普通 Claude Code 路由选 Messages，Codex 按供应商选择 Responses 或 Chat Completions。以代理实际接受的 ID 为准。仅查询了目录的手动模型会标记为未验证，实际使用可能计费。
- **切换供应商或端口**　原手动项可能失效。可恢复原渠道，或移除过期项并保存，确认新渠道后重新添加。旧版密钥无法确定所属应用时需要重新指定。恢复自动检测会清除手动设置。

近期候选仅来自本机最近 30 天成功记录中与当前普通路由应用、供应商匹配的条目，最多显示 12 个。没有本地记录时可直接手填。仅使用 CC Switch 直连、未启动代理时，可在「模型服务 · 套餐」中单独添加服务。SCIAuto 不会自动安装 CC Switch、修改其配置、切换聚合模式或读取上游登录凭据。

</details>

## 安装与配置

| 下载安装包 | 适用场景 |
| --- | --- |
| **[Windows x64 离线版](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline.exe)** | 首次安装推荐，内含 Python 3.13.17。 |
| [Windows x64 轻量版](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64.exe) | 选择已有的 Python 3.11+。缺少解释器时，可点击「下载并配置」。 |
| [Windows x64 离线免安装版](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline-quick.zip) | 内含 Python。解压到空目录后运行 `SCIAuto/SCIAuto.exe`。 |
| [Windows x64 轻量免安装版](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-quick.zip) | 使用已有的 Python 3.11+ 或联网配置。解压后运行 `SCIAuto/SCIAuto.exe`。 |
| [Debian / Ubuntu amd64](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r2/sciauto_1.0.0_amd64.deb) | 需要 Python 3.11+ 和 venv。 |

**[Windows v1.0.0-r6](https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r6)** 需要 WebView2。离线版可在断网时完成本机配置，云模型和在线检索仍需联网。[校验 Windows 下载文件](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SHA256SUMS)

**连接远程服务器**　Windows 本机模式下，密码登录无需 Git。缺少 OpenSSH 时，可在主机设置中点击「离线补充并复检」。首次连接请向管理员核对主机指纹。使用分批脚本的远程任务中断后，可检查进度并[确认续算](docs/program-checkpoints.md#在远程工作站或-slurm-上续算)。

**使用 M 系列 Mac？** [下载 Apple Silicon 预览版并查看安装说明](release/desktop/MACOS.md)。DMG 自带 Python，把应用拖入「应用程序」即可安装。预览版通过 GitHub Actions 提供，尚未经过 Apple 公证，系统可能阻止打开。

**升级与回退**　备份项目和配置，在托盘菜单选择「停止服务并退出」，再运行新版安装包。免安装版请解压到新目录。需要回退时，保留新版项目副本，使用 [Windows v1.0.0-r5](https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r5) 和升级前的备份。请另存新版渠道配置。r5 无法识别独立 Responses 渠道，用旧版保存设置可能移除这些记录。

**重新安装**　卸载会保留项目和修改过的 Docker 配置 `desktop.env`。只有确认文件来源可信时才选择「是」沿用。选择「否」会停止安装，保留原文件。静默重装如需沿用，请先独立核对该文件的 SHA-256，再传入 `--quiet --keep-desktop-env=<64位十六进制摘要>`。

<details>
<summary><strong>在 Linux 上安装并启动</strong></summary>

在下载目录中运行以下命令。

```bash
sudo apt install \
  python3 python3-venv \
  ./sciauto_1.0.0_amd64.deb
sciauto --configure \
  --mode=local-python
sciauto
```

</details>

<details>
<summary><strong>按需添加 R、排版工具或 Docker</strong></summary>

在 Windows 或 Apple Silicon Mac 的本机工作台中，打开「设置 → 环境管理」。点开缺失的 R 或排版工具，选择「安装」。完成后工作台会自动复检。

要隔离计算环境，选择「安装 Docker Desktop」，按提示处理许可和 WSL 2 设置。引擎就绪后，在「配置 SCIAuto 环境」中选择「Docker 容器」。首次构建需要联网。

</details>

<details>
<summary><strong>从源码运行</strong></summary>

在仓库根目录使用 Python 3.11+ 运行 `python -m frontend.local_server`，或用 `docker compose up --build -d` 启动容器。

下图为早期架构示意。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/product/architecture-dark.svg">
  <img src="docs/product/architecture-light.svg" width="100%" alt="早期技术架构示意图，展示桌面端、模型连接与运行环境的关系">
</picture>

</details>

**数据与升级**　项目保存在本机目录或 Docker 数据卷。使用外部模型和工具时，相关内容可能发送给服务方。升级或切换运行环境前，请备份项目和配置。

---

<div align="center">

[更新日志](CHANGELOG.md) · [反馈问题](https://github.com/Frrrrred/SCIAuto/issues) · [第三方组件](THIRD_PARTY_NOTICES.md) · [MIT 许可](LICENSE)

<sub>SCIAuto · Vibe Research</sub>

</div>
