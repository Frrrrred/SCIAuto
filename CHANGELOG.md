# CHANGELOG · 版本更新与演进档案

本档案由 SCIAuto 单一版本真源确定性生成，同步驱动 GitHub Releases 页面与桌面端内置离线「版本与更新中心（What's New）」。

> 语言导航：[简体中文主页](README.md) · [English README](README_EN.md) · [许可证 (MIT)](LICENSE) · [开源组件声明](THIRD_PARTY_NOTICES.md)

---

## [v1.0.0-r13] - 2026-12-17

[离线安装包（含 Python）](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r13/SCIAuto-1.0.0-windows-x64-offline.exe) · [轻量安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r13/SCIAuto-1.0.0-windows-x64.exe) · [离线免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r13/SCIAuto-1.0.0-windows-x64-offline-quick.zip) · [轻量免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r13/SCIAuto-1.0.0-windows-x64-quick.zip) · [SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r13/SHA256SUMS) · [单独下载 SCIAutoMemory](https://github.com/Frrrrred/SCIAuto/releases/tag/sciautomemory-v1.1.0-r1)

### SCIAuto v1.0.0-r13 — 连接 Codex，在会话中检索论文
*SCIAuto v1.0.0-r13 — Connect Codex and search papers in chat*

> 检查官方模型的连接条件，在对话里指定检索来源，逐项核对结果。

#### 核心亮点 (Highlights)

- Windows 可从独立安装、桌面应用、PATH 和 npm 包定位原生 Codex。使用 ChatGPT Official 前，在模型设置中检查程序、登录和聚合配置。
- 选用支持工具调用的模型和单智能体逐步确认模式。试试“联网检索 machine learning，只查 Crossref 和 arXiv，每个来源一条，列出标题和标识符”。
- 原生文献检索默认并行查询 Crossref、OpenAlex、Europe PMC 和 arXiv。展开步骤查看每个来源的命中、空结果、限流或超时。
- 技能提供检索指引。需要外部工具时，先核对可信连接器，再从「本轮 MCP」选择并按提示批准。发送后清除选择。
- SCIAutoMemory 1.1.0-r1 默认关闭。Docker 的 Linux amd64 镜像可用 SCIAuto.exe --download-memory 单独导入。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **排查官方模型连接**
   - **科研痛点**：安装了桌面应用，终端仍可能找不到原生程序。
   - **核心机制**：按当前用户查找 codex.exe，支持用 SCIAUTO_CODEX_EXE 指定可信的绝对路径。
   - **可核对结果**：在设置中核对失败阶段。看到模型目录后仍需实际发送消息验证。
2. **核对检索覆盖范围**
   - **科研痛点**：某个来源不可用时，其他来源仍可能返回论文。
   - **核心机制**：步骤按来源展示结果数量和异常，支持显式限定来源。
   - **可核对结果**：据此判断是否需要稍后补查或另行核实全文。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 原生文献检索 | 依次请求 4 个来源 | 默认并行请求 4 个来源 | **可指定子集，耗时取决于网络和上游服务** |
| Windows 下载清单 | r11 有 4 个文件和 SHA256SUMS | r13 仍有 4 个文件和 SHA256SUMS | **请按版本核对同名文件** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 检索词会发送至所选服务。仅输入公开信息，勿提交凭据、私有路径或未发表数据。技能不能授予额外权限。
- 保存草稿并等待任务结束，从托盘停止服务并正常退出。备份工程、设置和 desktop.env，单独保护记忆卷。回退时另存新增工作，用 r11 和升级前备份恢复。

#### 适用边界与已知限制 (Scope & Limitations)

- 离线安装包包含 Python，官方渠道另需本机 Codex、有效登录和已启用的聚合。Docker 容器网络与宿主独立。快速响应、单轮直答和容器沙箱权限下不可使用上述科研联网工具。
- 网页搜索默认使用 Wiby 的独立静态网站索引，可指定 Wikipedia。覆盖有限，遇到登录或验证页时停止读取。

---

## [v1.0.0-r11] - 2026-12-17

[离线安装包（含 Python）](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r11/SCIAuto-1.0.0-windows-x64-offline.exe) · [轻量安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r11/SCIAuto-1.0.0-windows-x64.exe) · [离线免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r11/SCIAuto-1.0.0-windows-x64-offline-quick.zip) · [轻量免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r11/SCIAuto-1.0.0-windows-x64-quick.zip) · [SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r11/SHA256SUMS) · [单独下载 SCIAutoMemory](https://github.com/Frrrrred/SCIAuto/releases/tag/sciautomemory-v1.1.0-r1)

### SCIAuto v1.0.0-r11 — 追溯实验来源，在副本中重跑
*SCIAuto v1.0.0-r11 — Trace experiments and rerun a copy*

> 在工作流中核对历史实验、查看输入变化影响的结果，再决定引用记录还是另跑一次。

#### 核心亮点 (Highlights)

- 在当前窗口切换文稿可找回未保存草稿。总控同步任务状态，支持搜索、分页和只读健康检查。远程回执按主机和运行批次核对。
- 从历史实验追溯输入、步骤、图件和文稿引用。相似记录只供比较，引用已有结果前会重新核对证据。
- 对支持的本机 Python 实验，可保留原参数或修改明确的数值与布尔常量。先预览脚本和文件，再单次批准副本重跑，原成果不被替换。
- 符合条件的数值 CSV/TSV 按块复制并核对 SHA-256。对比结果附本次 Python、Conda 元数据和 CUDA 配置摘要。
- SCIAutoMemory 1.1.0-r1 默认关闭。Docker 的 Linux amd64 镜像可用 SCIAuto.exe --download-memory 单独导入。导入不会启动服务或迁移记忆。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **定位需要处理的任务**
   - **科研痛点**：近期会话不一定包含仍待处理的任务。
   - **核心机制**：总控按工程分页展示任务，并提供只读健康检查。
   - **可核对结果**：核对运行状态后再决定是否干预。
2. **核对升级环境**
   - **科研痛点**：安装包同名时，文件名不能区分构建。
   - **核心机制**：版本中心注明构建标识的来源，升级预检检查活动任务和运行环境。
   - **可核对结果**：遇到未完成的任务或无法核实的环境时，先修复再升级。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| Windows 下载清单 | r10 有 4 个文件和 SHA256SUMS | r11 仍有 4 个文件和 SHA256SUMS | **记忆镜像单独发布** |
| 受审数值表输入预算 | 32 MiB | 合格副本输入合计上限 8 GiB | **普通预览和输出仍限 32 MiB。上限不代表实测吞吐量。** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 先保存草稿，等待活动任务结束，从托盘停止服务并正常退出。备份工程、设置和 desktop.env，另行保护记忆数据卷。回退时另存新增工作，用 r10 和升级前备份恢复。
- 已有本地记忆服务可以继续使用。切换前核对连接地址、数据卷和工程 Bank。默认 API 地址为 127.0.0.1:8888。

#### 适用边界与已知限制 (Scope & Limitations)

- 文稿草稿只保存在当前窗口内存中。退出前请保存。冷备恢复到独立工程，原工程留存。
- 本机 Python 没有系统级沙箱，只运行可信脚本。快照仅记录本次可核实的配置，无法证明原实验环境一致、GPU 可用或结论已独立复现。

---

## [v1.0.0-r10] - 2026-12-17

[离线安装包（含 Python）](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r10/SCIAuto-1.0.0-windows-x64-offline.exe) · [轻量安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r10/SCIAuto-1.0.0-windows-x64.exe) · [离线免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r10/SCIAuto-1.0.0-windows-x64-offline-quick.zip) · [轻量免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r10/SCIAuto-1.0.0-windows-x64-quick.zip) · [SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r10/SHA256SUMS) · [单独下载 SCIAutoMemory](https://github.com/Frrrrred/SCIAuto/releases/tag/sciautomemory-v1.1.0-r1)

### SCIAuto v1.0.0-r10 — 单独安装 SCIAutoMemory
*SCIAuto v1.0.0-r10 — Install SCIAutoMemory separately*

> 按需下载记忆镜像，四个核心科研镜像继续在本机构建。已有本机记忆服务可以继续使用。

#### 核心亮点 (Highlights)

- 在下载助手或环境管理中选择 SCIAutoMemory，也可单独运行 SCIAuto.exe --download-memory。导入前核对文件大小与 SHA-256，导入后核对镜像 ID。
- Docker 环境中的工作台、文献、科研计算和排版镜像仍由本机生成。记忆镜像的下载和本地构建使用不同标签。
- 记忆默认关闭。导入镜像不会启动服务、复制记忆或写入现有数据库。请先单独启动服务，再由工程所有者确认启用。
- 工作台、记忆图谱和长期知识面板统一使用 SCIAutoMemory 名称。旧工程可沿用原来的 Bank 和连接配置。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **按需获取记忆服务**
   - **科研痛点**：只想添加记忆服务时，重新构建科研环境会占用额外时间。
   - **核心机制**：单独下载 Linux amd64 镜像并校验身份。
   - **可核对结果**：四个核心组件无需重建，用户自行决定何时启动记忆服务。
2. **保留原有记忆**
   - **科研痛点**：更换服务时，连接到空白卷可能让已有记录看似丢失。
   - **核心机制**：先核对已有容器、数据卷和工程 Bank，再决定是否切换。
   - **可核对结果**：升级工作台不需要迁移记忆库。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| Windows 下载目录 | r9 的 4 个安装文件和校验清单 | r10 保留 4 个安装文件和校验清单 | **记忆镜像独立发布** |
| 完整科研环境 | 4 个核心 Docker 组件 | 仍为 4 个核心组件 | **记忆服务可选** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 默认 API 地址为 127.0.0.1:8888。使用自定义端口时，请同时核对访问密钥。需要调用外部模型时，先核对费用和数据去向。
- 升级前备份工程、渠道设置、desktop.env 和记忆数据卷。回退时另存新增工作，用 r9 与升级前备份恢复。

#### 适用边界与已知限制 (Scope & Limitations)

- 独立镜像适用于 Linux amd64 容器引擎。Windows 需使用 Docker Desktop 的 Linux 容器模式和可用的宿主 Python。
- 记忆镜像不包含个人账户、数据库内容或模型密钥。健康检查通过后，还需单独验证记忆写入和召回。

---

## [v1.0.0-r9] - 2026-12-17

[离线安装包（含 Python）](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r9/SCIAuto-1.0.0-windows-x64-offline.exe) · [轻量安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r9/SCIAuto-1.0.0-windows-x64.exe) · [离线免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r9/SCIAuto-1.0.0-windows-x64-offline-quick.zip) · [轻量免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r9/SCIAuto-1.0.0-windows-x64-quick.zip) · [SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r9/SHA256SUMS)

### SCIAuto v1.0.0-r9 — 检查和修复 Windows 回环连接
*SCIAuto v1.0.0-r9 — Diagnose and repair Windows loopback connections*

> 工作台打不开或聚合模型目录为空时，在下载助手或环境管理中打开「本机连接诊断」。

#### 核心亮点 (Highlights)

- 按实际进程和端口检查本机聚合代理、宿主配对服务、Python 工作台和 Docker 工作台映射。配对服务已退出时，可确认使用专用 Python 进行临时自检。
- 仅为连接失败且身份可核验的服务提供修复。每次确认后只允许一个程序的一个 TCP 端口，源地址和目标地址都限定为 127.0.0.1。
- 写入后从管理员辅助进程和桌面程序复测。验证失败时尝试自动回退，服务停止后也可在原窗口撤销已保存规则。
- Docker 宿主配对服务优先复用已确认端口。若端口被占用，系统会分配新端口，原规则范围保持不变。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **定位连接中断的位置**
   - **科研痛点**：端口显示正在监听，工作台却仍然连接超时。
   - **核心机制**：核对监听进程、程序路径和启动时间，再尝试连接该端口。
   - **可核对结果**：用户可区分未发现监听、连接失败和连接正常，决定下一步要检查的服务。
2. **撤销单项修复**
   - **科研痛点**：程序换了路径或端口后，旧规则可能不再需要。
   - **核心机制**：在「已保存的规则」中核对所选程序、端口和地址后再撤销。
   - **可核对结果**：仅移除相符的规则，并清除对应的配对端口偏好。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 断网 Windows 沙盒 | 合成服务使用系统随机端口 | 识别合成代理和虚拟环境的实际监听进程 | **两项 TCP 连接均通过** |
| 注入连接验证失败 | 已写入测试规则 | 自动回退并核对防火墙策略 | **持久规则和生效规则均无测试残留** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 诊断不会调用模型。规则允许同机进程连接该端口，需用同一 Windows 帐户确认管理员授权。
- 升级前备份工程、渠道设置和 desktop.env。回退前先在 r9 撤销不再需要的规则，另存新工作，再用 r8 和原备份恢复。

#### 适用边界与已知限制 (Scope & Limitations)

- 自动修复限 Windows 上可核验的 IPv4 回环监听。组织策略或第三方软件仍可能阻止连接。
- TCP 连通后，请在模型设置中重新检测并同步，核对聚合应用、模型目录和账号授权。

---

## [v1.0.0-r8] - 2026-12-16

[离线安装包（含 Python）](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r8/SCIAuto-1.0.0-windows-x64-offline.exe) · [轻量安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r8/SCIAuto-1.0.0-windows-x64.exe) · [离线免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r8/SCIAuto-1.0.0-windows-x64-offline-quick.zip) · [轻量免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r8/SCIAuto-1.0.0-windows-x64-quick.zip) · [SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r8/SHA256SUMS)

### SCIAuto v1.0.0-r8 — 从零构建科研环境，诊断聚合模型配对
*SCIAuto v1.0.0-r8 — Build research environments from scratch and diagnose model pairing*

> 在新电脑上构建 Docker 镜像，用示例数据检查计算、绘图和论文排版。模型列表为空时，可在设置中查看配对状态。

#### 核心亮点 (Highlights)

- 在安装向导或环境设置中选择从零构建，联网获取基础镜像与依赖，在本机生成工作台、文献、计算和排版四个镜像。
- 完整安装检查用 Python 和 R 分析同一组数据，再读取 Typst 和 LaTeX 生成的 PDF，核对正文与图件。
- 聚合模型诊断会区分配对文件读取失败、宿主服务无法连接和模型目录为空。修复后可重新检测。
- Paper MCP 收到停止信号后会关闭文献服务。构建镜像不会自动启用 Hindsight 记忆。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **验证科研流程**
   - **科研痛点**：工作台首页可以打开，计算或排版仍可能失败。
   - **核心机制**：用临时工程逐项检查已选组件，核对回归结果、图件和论文输出。
   - **可核对结果**：检查失败时可定位到具体步骤，原有工程不参与测试。
2. **排查模型列表为空**
   - **科研痛点**：代理端口可访问，容器却可能读不到宿主配对信息。
   - **核心机制**：单独检查配对权限与宿主连接，再核对对应应用的聚合目录。
   - **可核对结果**：可以先处理配对错误，再确认应用是否发布了模型。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 六条合成观测 | 仅检查计算服务是否启动 | Python 与 R 交叉计算 | **斜率 2，截距 3，残差平方和 6** |
| 含图论文样例 | 仅检查排版命令 | 读取两份单页 PDF | **同时检查正文和内嵌图件** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 安装检查不发送模型请求。调用真实模型前，请核对服务商的数据权限和费用。
- 升级前备份项目、渠道设置和 desktop.env，再停止服务并退出。回退时另存新工作，用 r7 和升级前的备份恢复。

#### 适用边界与已知限制 (Scope & Limitations)

- Windows x64 需要 WebView2。离线安装包含 Python，不含 Docker 镜像。从零构建需要可用的 Linux 容器引擎和网络连接。
- 安装检查只覆盖所选组件。使用聚合模型还需在宿主机上配置对应的应用、账号和模型。

---

## [v1.0.0-r7] - 2026-12-16

[离线安装包（含 Python）](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r7/SCIAuto-1.0.0-windows-x64-offline.exe) · [轻量安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r7/SCIAuto-1.0.0-windows-x64.exe) · [离线免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r7/SCIAuto-1.0.0-windows-x64-offline-quick.zip) · [轻量免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r7/SCIAuto-1.0.0-windows-x64-quick.zip) · [SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r7/SHA256SUMS)

### SCIAuto v1.0.0-r7 — 聚合模型、实时对话与并行审校
*SCIAuto v1.0.0-r7 — Model aggregation, streaming chat and parallel review*

> 升级后请启用对应应用的聚合模式，重新检测并选择模型。独立配置的直连渠道仍可使用。

#### 核心亮点 (Highlights)

- 发送后立即显示提问，按提供方返回的顺序显示公开回复和工具进度。可为分析与审校分别选择模型，授权后并行执行。
- 本机 Hindsight 默认关闭。可按工程查看记忆图谱，确认写入、反思或更新知识模型。服务可能调用外部模型。
- 通过 SSH 连接工作站、云主机或云容器。已移除 Slurm 入口，旧调度任务不会自动转为远程命令。
- Windows 离线版含 Python，不含 Docker 镜像。首次构建容器通常需要联网。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **核对正在使用的模型**
   - **科研痛点**：旧代理目录可能保留已停用的模型。
   - **核心机制**：只发现生效的聚合目录，发送前复核路由。旧版手填模型和关联账号不再生效。
   - **可核对结果**：聚合路由失效时停止发送，不会自动改用其他渠道。
2. **核对变更再采用**
   - **科研痛点**：重跑分析可能覆盖已用于论文的图件。
   - **核心机制**：先预览受影响的步骤，确认后在副本中重算，再比对数据与图件。
   - **可核对结果**：采用候选、更新附件和保存编译预览需分别确认。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 本机模拟代理 | 选定模型后关闭聚合 | 发送前拦截 | **上游收到 0 次模型请求** |
| 模拟流式响应 | 只返回首行事件 | 一次读取即交付首行 | **中断时不标记完成** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 多模型协作会产生多次请求。提交前请核对每个模型的数据权限和费用。
- 升级前备份项目、渠道设置和 desktop.env，再停止服务并退出。回退时另存新工作，用 r6 和升级前的备份恢复。

#### 适用边界与已知限制 (Scope & Limitations)

- 选择性重算仅覆盖明确输入输出的本机 Python 步骤和相关文件读取。R 和容器任务需回原环境复核。
- 一次性返回的模型只能在完成时显示正文。Windows x64 需要 WebView2，安装前请核对 SHA-256。

---

## [v1.0.0-r6] - 2026-12-15

[离线安装包（含 Python）](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline.exe) · [轻量安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64.exe) · [离线免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-offline-quick.zip) · [轻量免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SCIAuto-1.0.0-windows-x64-quick.zip) · [SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r6/SHA256SUMS)

### SCIAuto v1.0.0-r6 — 直连配置与实时对话
*SCIAuto v1.0.0-r6 — Direct providers and streaming chat*

> 没有启动代理也能找到直连配置入口。提问发出后即可看到自己的消息，并逐段阅读回复。

#### 核心亮点 (Highlights)

- 区分直连、代理和独立客户端。已配置的应用会显示接入方式，普通路由无需开启聚合。
- 可为各账号分别配置 Messages、Chat Completions、Responses、Gemini 或 Ollama，保存前请核对地址和模型 ID。
- 发送后立即显示提问，随后显示公开回复和工具进度。重连预览时不会重新发送提问。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **从直连配置开始**
   - **科研痛点**：代理关闭时，用户看不到已配置的应用，也不知道下一步如何操作。
   - **核心机制**：按应用显示配置状态和模型提示，提供独立的直连设置入口。
   - **可核对结果**：可保留现有客户端设置，按需添加自己的 API 渠道。
2. **在回复完成前看到进展**
   - **科研痛点**：长任务结束前看不到刚发出的提问和回复。
   - **核心机制**：先显示提问，再同步已收到的公开文字和工具进度。
   - **可核对结果**：完成后合并为一问一答。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 离线模拟，直连配置 | 只提示未检测到代理 | 显示应用及接入方式 | **不显示占位端口** |
| 本机 HTTP，模拟上游暂停 | 完成后才显示回复 | 暂停期间已收到首段文字 | **最终仅一问一答** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 请自行核对模型提示和账号授权。不会自动导入上游密钥或登录凭据。
- 升级前请备份项目、渠道设置和 desktop.env，停止服务并退出。回退时使用升级前备份，r5 无法识别独立 Responses 渠道。

#### 适用边界与已知限制 (Scope & Limitations)

- 订阅账号能否转发取决于客户端和服务商。仅一次性返回结果的服务会在完成时显示正文。
- Windows x64 需要 WebView2。安装包未签名，请核对 SHA-256。

---

## [v1.0.0-r5] - 2026-12-15

[离线安装包（含 Python）](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r5/SCIAuto-1.0.0-windows-x64-offline.exe) · [轻量安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r5/SCIAuto-1.0.0-windows-x64.exe) · [离线免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r5/SCIAuto-1.0.0-windows-x64-offline-quick.zip) · [轻量免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r5/SCIAuto-1.0.0-windows-x64-quick.zip) · [SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r5/SHA256SUMS)

### SCIAuto v1.0.0-r5 — 普通路由与多渠道模型发现
*SCIAuto v1.0.0-r5 — Local proxy routing and model discovery*

> 保留当前路由。即使模型目录为空，也能确认近期使用的模型或手动填入已知 ID。

#### 核心亮点 (Highlights)

- 手填本地端口后，仍会分别检测该端口上已启用的应用。可查看各渠道的模型数量和授权状态。
- 在本地代理的「连接设置」核对近期候选，或手动补充模型。保存时不发送对话请求。
- 支持 Antigravity 的生成与聊天接口，以及手动配置 Grok Build 的 Responses 模型。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **使用普通路由**
   - **科研痛点**：代理可以对话，模型目录却为空。
   - **核心机制**：从当前应用和供应商的近期成功记录中查找候选，也允许填写已知模型 ID。
   - **可核对结果**：核对协议并保存后可选用，无需开启聚合。
2. **区分同一端口的多个应用**
   - **科研痛点**：手动填写端口后，部分渠道的模型消失。
   - **核心机制**：按应用分别读取目录并选择调用协议。
   - **可核对结果**：可定位空目录或授权失败的渠道。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 离线模拟，同一端口 | 手填端口后仅显示 1 个模型 | Claude 和 Codex 各 1 个 | **两个渠道均可选** |
| 离线模拟，普通路由 | Claude 目录为空 | 确认候选后收到模拟回复 | **未开启聚合** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 代理密钥按地址和应用使用。供应商或端口变更后，请重新核对失效的手动模型。
- 升级前请备份项目和设置，停止服务并退出。仅在信任来源时沿用 desktop.env。

#### 适用边界与已知限制 (Scope & Limitations)

- 目录取决于代理实际发布的模型。手动模型未验证，实际使用可能计费。仅直连且未开启代理时请单独添加模型服务。
- Windows x64 需要 WebView2。安装包未签名，请核对 SHA-256。

---

## [v1.0.0-r4] - 2026-12-15

[离线安装包（含 Python）](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r4/SCIAuto-1.0.0-windows-x64-offline.exe) · [轻量安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r4/SCIAuto-1.0.0-windows-x64.exe) · [离线免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r4/SCIAuto-1.0.0-windows-x64-offline-quick.zip) · [轻量免安装包](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r4/SCIAuto-1.0.0-windows-x64-quick.zip) · [SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r4/SHA256SUMS)

### SCIAuto v1.0.0-r4 — 科研成果追溯与 Windows 重装
*SCIAuto v1.0.0-r4 — Research results and Windows reinstallation*

> 从变更的数据找到受影响的图件和稿件，核对新旧结果后再决定是否采用。

#### 核心亮点 (Highlights)

- 按样本 ID、分组和时间点核对表格。图件、论文附件与引用链分页显示，可单独重试未完成的核对。
- 预览受影响的步骤并确认本机脚本后再重算。可以标记人工修正，采用新结果前备份原件。
- 再次安装时，可确认沿用卸载保留的 desktop.env。仅在信任该 Docker 配置的来源时同意。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **跟踪数据变化**
   - **科研痛点**：源数据更新后，较早的图件容易漏查。
   - **核心机制**：逐批读取图件记录并匹配稿件附件。
   - **可核对结果**：可定位受影响的图件和多重匹配。
2. **保护人工修正**
   - **科研痛点**：手工修改可能与脚本输出不同。
   - **核心机制**：保留新旧表格和修正标记，采用时先备份。
   - **可核对结果**：可以从成果版本恢复原件。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 合成工程图件核对 | 仅扫描前 100 张 | 核对 101 张图件 | **找到最早图件** |
| 合成表格备份恢复 | 人工修正为 700 | 采用 9，再恢复为 700 | **原件逐字节一致** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 本地保存核对进度默认关闭，每次保存都需确认。
- 静默重装沿用配置需使用 --quiet --keep-desktop-env=`<SHA-256>`，摘要必须与现有文件一致。

#### 适用边界与已知限制 (Scope & Limitations)

- Windows x64 需要 WebView2。轻量包需要 Python 3.11 或更高版本。图件版本或字节数超过上限时会提示核对不完整。

---

## [1.0.0] - 2026-12-09

### SCIAuto v1.0.0 — 自包含多协议模型预算网关、跨端生态扩展中心与原生科研桌面工作台
*SCIAuto v1.0.0 — Self-Contained Multi-Protocol Budget Gateway, Cross-IDE Ecosystem Hub & Native Research Desktop*

> 把文献核验、Python/R 可复现实验、LaTeX/Typst 实时排版与逐行审阅收进同一张本地桌面 —— 零外部代理工具依赖，手稿、盲法数据与 API 密钥 100% 留在你的电脑里。

#### 核心亮点 (Highlights)

- 内置原生四协议模型直连网关（Anthropic 兼容、OpenAI 兼容、Google Gemini、本地 Ollama）与 0600 私密 SQLite 日/月美元预算账本，纯净机器 100% 开箱即用（同时静默兼容本机可选回环聚合网关）。
- 原生跨端「技能 · 复合插件 · MCP」扩展中心：支持只读自动发现并一键导入 Claude、Codex、Antigravity 与通用库资产（外部密钥自动剥离进 0600 凭据库），支持 .zip/.tar.gz/Git 整包安装、`mcpServers` JSON 批量导入、可视化新建 `SKILL.md` 与全协议 MCP 以及零密钥 .zip 导出。
- Docker 容器模式通过受 256-bit Bearer 与 TLS 证书指纹钉扎保护的 `HostPair` 守护进程安全桥接宿主机模型与跨端生态，无需挂载宿主机私密用户主目录。
- 新增桌面端双轨共享离线「版本与更新中心」（零开机外网请求、零后台遥测），全站下拉框与悬浮提示 100% 统一为 `StudioSelect` 与带 `<kbd>` 键帽的 `StudioTooltip`（0 原生 select、0 原生 title）。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **自包含四协议模型网关与日/月流量预算熔断账本**
   - **科研痛点**：科研长实验与多智能体并发巡检极易导致 API 账单失控，而依赖第三方本地代理工具又会增加团队分发门槛与断连风险。
   - **核心机制**：在工作台内核原生集成 Anthropic/OpenAI/Gemini/Ollama 四协议直连路由、优先级自动故障转移与 0600 权限 SQLite 30 天消费账本，支持按渠道设定日上限（`limitDailyUsd`）、月上限（`limitMonthlyUsd`）与成本倍率。
   - **可核对结果**：纯净新机器无需安装任何外部辅助软件即可直接配额治理；输入框下方单点秒切模型并实时查看预算进度条，主对话、/btw、`Ctrl+I` 与定时巡检共享同一预算护栏。
2. **Claude / Codex / Antigravity 跨端生态只读迁移与在线创建导出**
   - **科研痛点**：研究者在多个 AI 编程工具中积累了数百项科研技能、规则与 MCP 服务，迁移重配耗时且直接复制配置文件极易泄露明文 API 密钥。
   - **核心机制**：只读扫描本机四端生态目录（外部目录 0 字节写回），导入时自动将敏感环境变量与请求头剥离进 0600 凭据库并改写为 `${SCIAUTO_MCP_*}` 占位符；内置可视化 `SKILL.md` 与 stdio/http/sse MCP 创建器及零密钥打包器。
   - **可核对结果**：一键勾选迁移既有技能与 MCP，新建技能保存后立即出现在对话 @ 引用菜单中，导出的 .zip 插件包可直接安全分享给课题组成员。
3. **实验数值与引文键不变量护栏（`Ctrl+I`）及双栏逐块审阅**
   - **科研痛点**：用大模型润色论文段落时，最怕模型悄无声息篡改了实验测得的 p 值、均值标准差或删改了 `\cite{}` 参考文献键。
   - **核心机制**：在 LaTeX/Typst/Markdown 与代码编辑器内置 `Ctrl+I` 选区重构引擎与确定性不变量校验门禁，叠加 Split 双栏 / Unified 单栏词级差异高亮与逐 Hunk 勾选采纳/回退。
   - **可核对结果**：任何触碰实验数值或增删引文键的改写均会立即触发高亮告警拦截，每一处入稿改动均可精确到行号审阅。
4. **多课题总控台、SSE 待办收件箱与四层透明引文巡检**
   - **科研痛点**：多课题并行推进时难以追踪哪个实验卡在审批或上游数据变更，且传统引文检查常把未联网核实的本地条目混充为真实文献。
   - **核心机制**：通过 Mission Control 总控墙、SSE 实时 Attention Inbox（内联审批与失效 DAG 节点一键重验）和单规则互斥的定时巡检引擎，将引文严格划分为权威外核通过（OpenAlex/Crossref）、仅本地匹配待外核、元数据冲突与缺失引文键四层。
   - **可核对结果**：投稿前即可在本地彻底排查幻觉引文与元数据偏差，后台长任务关闭窗口收起至托盘后依然稳健运行。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 纯净新机器模型网关与扩展中心启动前置条件 | 需额外部署外部回环代理或手动拼写各工具 JSON/TOML 配置 | 100% 内置四协议网关、SQLite 预算账本与可视化技能/MCP 创建器 | **0 外部工具依赖** |
| 桌面客户端安装包分发体积 | 传统捆绑 Chromium/Electron 桌面包通常 150–300+ MiB | Windows 原生 WebView2 安装包约 2.85 MiB，Ubuntu .deb 约 2.32 MiB | **体积缩减 >98%** |
| 桌面端与四角色本地 Docker 栈热态启动自检（`SCIAuto.exe --check`） | 每次启动重复校验构建镜像约 45–90 秒 | OCI 镜像提交指纹精准比对免重建热启动约 3.3 秒 | **提速 >13 倍** |
| 全栈自动化测试与发行包隐私/品牌纯净度门禁 | 分散手工抽检 | 1,800+ Python 测试 + 218+ Node ESM 测试 + 611+ 轮子成员逐字节隐私扫描 | **0 失败 · 0 密钥/品牌泄露** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 凭据 0600 物理隔离与零明文回显：所有模型 API Key 与外部导入 MCP 的敏感凭据均以 0600 私密权限落盘，前端接口、日志与导出的可分发插件压缩包保持 0 明文密钥字节。
- 回环服务纵深防御与气隙画布：内置 GET 状态变更拒绝（HTTP 405）、256-bit 会话令牌校验（HTTP 401）、DNS 重绑定 Host 白名单拦截（HTTP 403）、重定向目标重校验防 SSRF，以及生成式交互画布严格网络气隙 CSP（default-src 'none'; connect-src 'none'）。
- 既有科研工程与 35 个 Docker 命名数据卷 100% 无损升级：覆盖安装新版桌面程序或热更新 :57043 / :56442 容器栈时，自动保留用户课题库与全部既有 Docker 命名数据卷，绝不执行破坏性清卷。
- 发行载荷溯源与纯净度审计：Python 轮子、Windows .exe、Debian .deb 与全部公开发布文档均通过 `report_privacy` 逐字节凭证及闭源特征扫描。

#### 适用边界与已知限制 (Scope & Limitations)

- 容器模式宿主 stdio MCP 显式授权边界：为保障容器隔离安全，`HostPair` 默认仅只读同步脱敏后的宿主跨端生态目录；宿主机侧本地 stdio MCP 工具的跨桥执行仅对用户在扩展中心显式勾选导入的服务放行。
- 复合插件归档体积保护上限：本地上传或远端 Git 拉取的复合插件归档包强制执行 16 MiB 解压前体积上限与符号链接/路径穿越拦截。
- 离线零遥测更新策略：应用内「版本与更新中心」完全离线运行，不会在后台静默联网轮询或自动替换二进制文件；版本升级始终由用户通过经 SHA-256 校验的安装包可控执行。

---

## [0.9.5] - 2026-12-08

### SCIAuto v0.9.5 — 十域全套加固、输入框一级模型秒切与全站 Studio 原语统一
*SCIAuto v0.9.5 — Ten-Domain Hardening, 1-Click Composer Model Switcher & Studio UI Primitives*

> 消除全站原生粗糙下拉框与系统悬浮提示，在双轨输入框正下方实现单点秒切模型与推理强度自动协商。

#### 核心亮点 (Highlights)

- 双轨输入框正下方统一配备 `StudioModelPicker` 一级选模胶囊，支持搜索过滤、内联接入新渠道及单点切换自动收敛 effort 推理强度（零 409 冲突）。
- 全量替换双轨业务视图全部原生 HTML select 为视口自适应翻转的 `StudioSelect`，全局挂载带 `<kbd>` 快捷键胶囊的 `StudioTooltip`（140ms 唤醒、相邻控件 0ms 热切）。
- 完成科学计算容器 SPSS/R 回退解析、批注篮实时同步事件及 87 项 Monaco 动态语言模式按需闭包加固。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **输入框一级单点选模与推理强度自动对齐**
   - **科研痛点**：在长文审阅或实验调试中途切换不同能力层级的模型时，旧推理档位不兼容常触发 409 参数报错或迫使离开当前草稿去设置页修改。
   - **核心机制**：在输入框工具栏内联挂载模型选择与渠道接入浮层，切换模型时自动协商匹配目标模型的合法 effort 档位。
   - **可核对结果**：不丢失一个字草稿即可完成新模型接入与单点无报错秒切。
2. **全站 `StudioSelect` 与 `StudioTooltip` 视觉交互统一**
   - **科研痛点**：不同操作系统与浏览器下的原生下拉菜单和原生 title 提示框样式割裂、不支持快捷键键帽渲染且在暗色主题下对比度失衡。
   - **核心机制**：构建视口 Portal 自适应翻转、完整支持 WAI-ARIA 键盘导航的 `StudioSelect` 与全局事件委托 `StudioTooltip` 引擎。
   - **可核对结果**：运行态 DOM 原生 select 节点与悬停残留 title 属性全面清零，深浅双主题体验高度一致。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 双轨业务视图运行态原生 `<select>` 与残留裸 title 数量 | 多处系统默认原生下拉框与朴素白色系统悬浮框 | 100% 迁移至 `StudioSelect` 与含 `<kbd>` 键帽的 `StudioTooltip` | **0 原生 select · 0 裸 title** |
| Monaco 代码编辑器科研与工程语言高亮包完整性 | 部分冷门科研脚本按需加载存在缺块风险 | 87 项动态语言模式模块离线完整闭包打包 | **100% 离线高亮可用** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 前端渠道卡片与探测弹窗对 API Key 实施严格掩码脱敏，网络面板与 DOM 零明文密钥回显。
- 4xx 非阻塞请求体排空加固，防止异常大体量错误请求造成本地回环连接挂起。

#### 适用边界与已知限制 (Scope & Limitations)

- 浏览器安全沙箱内系统剪贴板写入需在用户显式点击事件上下文中触发。

---

## [0.9.0] - 2026-12-08

### SCIAuto v0.9.0 — 总控台、SSE 待办收件箱、定时科研巡检、气隙交互画布与逐块差异审阅
*SCIAuto v0.9.0 — Mission Control, SSE Attention Inbox, Automations, Air-Gapped Canvas & Hunk Review*

> 融合多智能体任务总控、实时执行领航 HUD、离线多图型 Mermaid / 生成式 UI 画布与论文级衬线阅读体验。

#### 核心亮点 (Highlights)

- 新增跨会话 Mission Control 总控墙、SSE 实时推送的 Attention Inbox 待办收件箱与单规则互斥的 Automations 定时科研自动化引擎。
- 对话流内置 Steps (k/N) + Focus 脉冲领航 HUD、纯离线 Mermaid 矢量渲染（支持真菱形、嵌套子图与类图）、Carousel 对比轮播与严格气隙隔离的 Generative UI 多版本画布。
- 单行紧凑对话工具栏支持学术衬线（Editorial Serif）/ 无衬线切换、四档回复风格预设以及携带 `Process.md` 一键净窗接力。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **气隙沙箱 Generative UI 与 v1..vN 多版本产物画布**
   - **科研痛点**：科研参数敏感性推演需要可交互控件，但允许生成式 HTML/JS 联网会带来严重的数据外泄隐患。
   - **核心机制**：在 iframe 沙箱强制注入 default-src 'none'; connect-src 'none' 网络气隙 CSP，并建立跨轮次版本滑块与源码差异比对。
   - **可核对结果**：零外部 CDN 依赖、零外泄通道，在对话右侧直接拖动参数滑块验证模型规律。
2. **SSE 实时待办收件箱与失效实验节点选择性重验**
   - **科研痛点**：上游清洗脚本或数据更新后，很难精准识别哪些下游统计与图表节点已过期需要重跑。
   - **核心机制**：在 Attention Inbox 实时追踪审批请求、待答问题与上游变更导致的 DAG 失效节点，支持一键选择性重验。
   - **可核对结果**：无需全量重跑整条流水线，精准修复受影响的下游证据节点。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 生成式交互小组件与 Mermaid 科研图表外网依赖 | 依赖在线 CDN 脚本渲染 | 100% 本机纯离线矢量布局 + connect-src 'none' 气隙沙箱 | **0 外网请求 · 100% 离线可用** |
| 高并发定时巡检与多标签写入稳定性 | 并发触发易出现重复执行或文件竞争 | 单规则执行互斥锁 + SQLite WAL 模式 | **0 锁库 · 0 重复触发** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 全面加固回环 HTTP 接口：拦截 GET 状态修改请求（405）、校验 Host 头阻断 DNS 重绑定（403）并在 HTTP 重定向时重验目标地址阻断 SSRF。
- 回复风格预设通过后端独立系统上下文槽位注入，保持用户原始提问消息历史 100% 纯净零污染。

#### 适用边界与已知限制 (Scope & Limitations)

- 气隙 Generative UI 画布出于安全策略主动禁止加载任何外部网络图片、字体或第三方远程 API。

---

## [0.8.0] - 2026-12-07

### SCIAuto v0.8.0 — 原生 WebView2 桌面壳层、15 项实时状态托盘与四角色本地沙箱引擎
*SCIAuto v0.8.0 — Native WebView2 Desktop Shell, 15-Action System Tray & Four-Role Local Sandboxes*

> 告别笨重浏览器捆绑包与云端镜像依赖，以 ~2.8 MiB 轻量原生桌面窗口串联论文排版、持久 Jupyter 内核与 30+ 科学数据查看器。

#### 核心亮点 (Highlights)

- 发布独立 Windows WebView2 原生桌面窗口（Win11 沉浸式暗色标题栏、#171717 一体化环境向导、全局快捷键与 15 项实时在线探测托盘菜单）及 Debian/Ubuntu .deb 桌面包。
- 支持「免 Docker 本机 Python 虚拟环境」与「本地四角色隔离 Docker 沙箱（workbench / paper-mcp / science-runner / typesetter，支持官方/清华 TUNA/中科大 USTC 镜像）」双运行引擎任选。
- 左右无遮罩并排分屏集成 LaTeX/Typst 真实编译与 PDF 定位、SVG 鼠标框选局部重绘、持久 Python .ipynb 内核双向保存及 .mrc / .pdb 等 30+ 科学格式查看器。

#### 关键能力演进（痛点 → 机制 → 可核对收益）

1. **无遮罩实时科研分屏（论文 PDF + 图表框选重绘 + 持久 .ipynb 内核）**
   - **科研痛点**：对话、代码笔记本与 LaTeX 编译分布在不同软件窗口，改一行绘图代码或公式需要反复导出切换查看。
   - **核心机制**：在同一原生窗口内提供可拖拽多标签与左右无遮罩实时分屏，直连本地 Tectonic/XeLaTeX 排版与工程磁盘持久 Jupyter 内核。
   - **可核对结果**：左侧推演讨论，右侧秒级查看编译后的 PDF 排版、复算 .ipynb 单元格或框选修订 SVG 坐标轴与图例。
2. **超轻量原生桌面壳层与后台托盘驻留**
   - **科研痛点**：重型跨平台壳层动辄数百 MB，且不小心点击右上角关闭窗口就中断了正在运行的长时间科学计算任务。
   - **核心机制**：复用系统原生 WebView2 构建 ~2.8 MiB 独立桌面程序，屏蔽网页干扰快捷键，关闭主窗口时先平稳退出全屏再平滑收起至系统托盘。
   - **可核对结果**：安装秒级完成，后台实验零中断，单击托盘即刻恢复工作现场。

#### 实测基线 (Measured Baseline)

| 实测场景 | 优化前 / 传统方案 | 当前实测表现 | 关键变化 |
| :--- | :--- | :--- | :--- |
| 内置离线排版与代码字体完整性 | 依赖系统预装或在线拉取 Google Fonts | 安装包内置 Geist 与 JetBrains Mono 离线字体资源 | **100% 离线高清排版** |
| 窗口关闭时的后台长任务存活率 | 关闭浏览器标签页易丢失运行态观察 | 关闭平滑收起至 15 项系统托盘，随时直达各工作区 | **后台实验 0 中断** |

#### 安全加固、数据保护与溯源保证 (Security, Data Protection & Provenance)

- 桌面端 WebView2 用户数据目录按实例独立隔离，仅在 127.0.0.1 回环源注入桌面桥接对象，跨源导航物理阻断桥接暴露。
- 科学计算与排版沙箱默认 drop ALL Linux capabilities 并启用 no-new-privileges 与只读根文件系统。

#### 适用边界与已知限制 (Scope & Limitations)

- Windows 原生桌面窗口依赖系统自带 Microsoft Edge WebView2 Runtime（Windows 10/11 默认已内置）。

---
