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
<summary><strong>本地预览 · CC Switch 聚合模型、并行审校与 Hindsight（r6 安装包未包含）</strong></summary>

本地预览只接入 CC Switch 已生效的聚合目录。SCIAuto 自己添加的模型服务和本地 Ollama 可继续使用。

**并行分析与审校**

先选主模型，再在「会话选项 → 多智能体」指定分析模型和独立审校模型。允许并行委派后，两路分别处理任务目标，主模型综合结果。首次调用至少需要三次模型请求。若渠道变化或单路失败，请先核对任务状态，避免重复计费。

普通自主目标也可输入 `/goal 请并行核查实验设计和图件`。当开头明确要求并行且能识别出两个独立主题时，SCIAuto 按现有委派权限创建两个临时角色。每路只读目标描述，各占用一次请求，不读取工程文件或记忆。默认使用主模型的两个独立上下文，只有本次明确选择审校模型时第二路才切换渠道。关闭评审、要求串行或使用专项流程时不自动组队。

普通研究会话遇到连续工具失败、重复受阻或接近上下文交接阈值时，在剩余轮次足够的情况下可申请一次独立诊断。即使已启用自动执行，也需单独确认。诊断仅向当前模型提供问题类别和工具名称，不开放工程文件、工具或会话历史。

**按任务自动组队**

在会话输入 `/goal 请核查实验设计、统计分析、图件和可复现性`，从会话选项开启「按任务自动组队」。设置本轮人数上限（2–4），按需勾选最多 8 个额外候选模型。未勾选时各角色仅使用主模型。授权限本轮，重新发送前请再次核对渠道。

系统根据可独立核查的主题拆分工作，超过上限时合并相关主题，单项任务交由主模型处理。分工时参考科研阶段的路由偏好、型号和推理设置，缺少专项信号时按授权顺序尽量分散。选择依据不代表实测效果或最低价格。每个角色首轮最多发一次请求，另需主模型综合。子任务只看目标描述，不能据此声称已检查附件或原始数据。请勿把敏感信息粘贴在多渠道共用的任务目标中。

**按历史表现选择子智能体模型**

展开「历史表现、输出目标与单价」，勾选「按本工程历史表现优化分工」。此选项默认关闭，只对本轮生效。本轮授权的模型仍是唯一候选。任务完整结束后，可为各路意见打 1–5 分或撤回评价。重跑后显示本次意见及用量，旧页面的评价不能覆盖新答案。

选型只使用本工程当前身份和权限代次最近 64 个目标中明确开启学习的记录。只比较近 180 天内相同主题组合、相同模型与渠道版本的表现，近期记录权重每 30 天减半。每类指标至少要有 3 条有效记录且总权重足够。优先考虑人工评分和可判定的交付情况，其次考虑科研分工，同等条件下再比较费用与 Token。撤权和结果不明的断线不作为失败。交付成功仅表示收到完整回答，科研质量仍需人来判断。

单价单位是美元／百万 Token。按本轮输入、输出单价和渠道报告用量估算，不另算缓存折扣，不含其他服务费用。任一候选缺单价时该主题不比价，缺少足量实测时也不比较 Token。每路输出目标为 256–4096，部分渠道会忽略，ChatGPT Official 的 Codex 路径不接收该参数。该设置不能保证费用上限。

**协作与用量可视化**

- 「智能体」与会话中的子任务面板按分支显示执行状态、所用模型、轮次、工具和核验记录。进度条表示各状态的任务数，不能用于推算剩余时间。
- 同一会话有至少两条团队成员执行记录时，展开「本会话 · 模型表现」按模型查看各角色的最新记录。成功返回率只统计明确成功和失败的请求，不能替代科研质量评价。Token 仅汇总输入、输出均有实报的记录，已知费用单独小计。
- 「设置 → 上下文与诊断」展示主会话和子任务已记录的用量。当前进程最多保留每个会话最近 32 路子任务关联、48 轮会话记录和 256 个会话的用量。无选定会话时显示进程最近 24 轮。缓存占比仅使用同时报告输入和缓存的轮次，以缓存读取量除以已含缓存的输入量。曲线最多展示最近 12 轮，缺报或估算处断开。以上统计不作为账单。

**工程记忆与 Hindsight**

工程所有者可在「研究记忆 → Hindsight · 管理与监控」启用已运行的[本机 Hindsight 服务](https://github.com/hindsightai/hindsight)。默认关闭，仅连接 `127.0.0.1:8888`。可在启动 SCIAuto 前设置 `SCIAUTO_HINDSIGHT_PORT` 和可选的 `SCIAUTO_HINDSIGHT_API_KEY`。SCIAuto 不会自行安装或启动服务。

点击「记忆 → 研究记忆 → 记忆图谱」按需读取本工程 Bank 的统计和实体共现关系，可搜索、缩放和选中节点查看关联。一次最多展示 80 个实体和 320 条关系，长标签会缩短。共现仅反映服务中保存的记录，可能包含旧版本，不能作为因果证据。使用默认 API 端口且检测到本机控制台时，可点击「打开原生控制台」在系统浏览器访问 `127.0.0.1:9999`。控制台按 Hindsight 自己的权限运行，能切换其他 Bank，SCIAuto 不向它传递密钥。

刷新可查看健康状态、文档、事实、待处理和失败操作。每次写入前预览并确认单条已批准的记忆，同条写入会替换服务端旧版本。召回仅展示本地仍有效且版本匹配的记忆，点选后以 `@memory` 加入草稿。盲法和安全模式会阻止发送。Hindsight 可以自行调用云端模型，启用前请核对其配置。停用或删除本地记忆不会清除 Hindsight 中的副本。

Docker 桌面版通过已获管理权限的宿主机配对连接本机服务。以下两项需分别开启，重启 SCIAuto 后关闭。

- **自动召回**。先允许工程和具体记忆版本自动引用。检索仅发送本轮经过凭证过滤的至多 512 个字符，附件和历史不参与。服务返回的标识只影响本地记忆的排序，每轮最多自动引用 3 条、共 8192 字节。服务不可用时退回本地检索。请勿在查询中粘贴敏感材料。
- **允许只读子智能体引用记忆**。普通研究会话中新建且具有完整读取权限的只读子任务，最多获得两条与其角色、目标匹配的本轮自动引用。点名引用、隔离副本、恢复任务及正式材料评审均排除。关闭共享后旧任务无法恢复授权。

明确表达的长期偏好可进入本地候选列表。带可核对文件来源的阴性结果需人工审核。候选不会自动写入 Hindsight。

**原生 Mental Models（本机 Hindsight 1.1.0）**

在 Hindsight 面板选择工程综述、方法与可复现性或证据与分歧。先刷新状态，再预览并确认创建或增量刷新。也可将一个主题设为自动维护，每次授权合计 1–3 次。确认时按需生成，随后由确认写入新记忆或手动推进触发。生成中的变化合并等候，下次推进时再检查。查看状态、核对来源和查看历史均不提交生成。没有定时任务，停用或服务重启即撤销后续授权，已提交的任务仍会在 Hindsight 处理。

服务会保存版本，面板最多展示最近 10 条有效历史正文。提交后失联时请先在服务端核实是否仍有在途任务，再人工解除暂停。工程内的未决操作编号仅保留到 SCIAuto 服务重启。若服务重启前有在途操作，重新授权前请先核实。Hindsight 可能使用外部模型，Bank 也可能含旧版本。若依据缺少文档标识或本地版本不匹配，生成内容只供查阅。可另行预览并确认深度反思以核对原始证据。

**深度反思与长期知识**

1. 在「研究记忆 → Hindsight · 管理与监控」中先预览并确认索引原始记忆。开启「深度反思」，输入一个具体问题，例如“哪些记录支持这项绘图规范，有哪些矛盾，下一步应核对什么？”。
2. 核对完整问题和工程 Bank 后单独确认。Reflect 可能调用外部模型并计费，服务中可能仍有旧记录。请把输出视为待核假设。来源缺失、版本不符或包含无法追溯的依据时，系统会阻止采用。
3. 对照来源，编辑并确认后新建本地知识卡，或将本次发现作为已有卡片的新版本。卡片保留问题、正文及来源版本。它不会自动写回 Hindsight，也不会自行成为下一次反思的原始证据。自动引用需要重新授权当前版本。
4. 在「长期知识」中查看历史、归档或恢复。来源变更后旧结论停止引用。先更新索引，再用原问题重新反思并比较新旧记录。恢复会新建版本，保留原有历史。服务停用后仍可在本地管理卡片。

</details>

<details>
<summary><strong>连接已有的 CC Switch（本地预览）</strong></summary>

1. 在 [CC Switch 聚合模式](https://github.com/farion1231/cc-switch/blob/v4.0.55/docs/user-manual/zh/4-proxy/4.6-aggregation.md) 中，进入对应应用，确认「聚合」标有「生效中」。配置默认供应商与要发布的模型，保持 CC Switch 运行。单击页签、保留旧名单或只开启普通路由都不会启用聚合。
2. 打开 SCIAuto「设置 → 模型服务 · 套餐 → CC Switch」，点「检测并同步」。Claude Code、Claude Desktop、Codex 和 Antigravity 各自显示目录状态。若端口不同，在「连接设置」中填入本机端口并点「保存并检测」。仅在代理要求认证时填写对应应用的本地代理访问密钥。
3. 选择模型，点「在对话中使用」。实际发送会将请求交给所选模型，可能计费。发送前会再次检查目录。变更配置后请重新检测并选择模型。

**Codex 默认使用 ChatGPT Official 时**，可以不添加其他供应商。在运行 CC Switch 的电脑上用 ChatGPT 登录 Codex，确认 Codex 聚合已生效，使用自动检测。即使普通代理目录为空，SCIAuto 也会向本机 Codex 请求可见模型。打开「Codex 默认 · ChatGPT Official」即可选择。Docker 通过配对宿主完成此操作。目录来自 Codex，实际可用性取决于账号权限和服务状态。

官方渠道使用 Codex 临时会话，沿用全局指令，发送前核对登录、模型与聚合路由。SCIAuto 不导入已有 Codex 对话。普通回复支持流式显示，结构化计划只采用最终输出。

**官方渠道的输入开销**。SCIAuto 优先为兼容的模型使用精简工具上下文。先用正常的 Codex 目录核实当前账号有权使用所选型号，再从同一路由取得模型定义，临时关闭重复的 Codex 编程工具、内置技能目录和二次组队。SCIAuto 继续提供本次获准的工具、Skills、MCP 和附件。只读权限、全局指令与原推理设置保留。此过程会增加一次短暂的本机进程预检，模型目录信息最多复用 30 秒，每个角色仍有独立会话。

已有自定义模型目录、能力不一致或精简路径不可用时，发送前沿用标准路径。登录或授权路由变化会中止请求。已开始模型调用后不会为切换模式而重发。若要排查兼容性，可在启动宿主程序时设置 `SCIAUTO_OFFICIAL_CONTEXT=standard`，去掉该变量后重新启动即可恢复自动选择。不会修改 Codex 或 CC Switch 的配置文件。

**长对话和论文附件**。在同一条官方请求里，同一角色重复的大段历史原文，以及工具名、参数和成功结果都一致的长回执，可以引用该请求中已有的原文。当前问题保留原文。此过程不跳过工具执行，不建立跨会话正文缓存。超长输入的历史记录会标明节选，需要逐字复查时请重新选择原附件。

**按页阅读 PDF**。选择 ChatGPT Official 和一份已暂存的 PDF，输入 `@pages:2,4-6 请核对方法和结果`。页码从文件第 1 页算起，可能与印刷页码不同。只提取所选页的可复制文字，附上页码和未读范围。本地仍读取完整文件核对 SHA-256。问题超出选页时，重新选择该附件并指定其他页。每轮最多选 100 页。选页越界、选中页无法提取文字或超出预算会停止发送。多智能体目标、`/goal` 和其他渠道暂不支持选页。

未指定页码时沿用原提取方式。每份附件都要单独通过读取检查。相同格式、相同 SHA-256 的论文只提取一次。两版 PDF 中逐字相同且完整提取的长页可以按文件哈希和页码引用。页内文字相同不代表插图、排版或整份文件相同。提取受页数和字符上限约束，扫描件和图表请另附图片。

**可选的跨轮续接**。宿主进程启用 `SCIAUTO_OFFICIAL_CONTINUATION=1` 时，允许短时保留只读的临时 Codex 客户端，并检查本机登录文件的标识、大小和修改时间。SCIAuto 不读取登录文件正文。每个网关最多保留两个空闲客户端，空闲 90 秒过期，单个线程最多 6 轮。仅在工程、会话、授权代次、配对、路由、模型、工具、指令及完整历史一致时，才向同一线程发送新增的文字问题。附件、临时记忆、实际工具调用、子任务或历史变化会阻止续接。不开启时每次独立创建临时线程。渠道决定缓存及计量，发送增量不保证输入 Token 等比例下降。

独立发送也可压缩历史中的规律性实验记录。相邻长行的文字格式一致时，以一份格式和逐行字段表示，保留单位、符号、前导零及行序。子智能体会根据明确的文件范围或公开文献检索任务缩小首次目录概览，用户调整任务时重新核对所需上下文。

并行任务按权限提供工具。无数据访问权的角色只收到各自的说明和任务目标。每个角色收到的上下文能独立解读。相同的文件预览可共用一份文字，各文件路径、哈希及各轮意见单独保留。官方主模型合并多轮结果时，可引用同一请求中重复的任务参数和工具回执。实际节省取决于重复内容和渠道计量，请以输入、输出及缓存回执为准。

- **图片和论文**。选择支持图片的模型后可发送 PNG、JPEG、WebP，每张最多 8 MiB，单轮合计 12 MiB。PDF 提取前 100 页中的可读文字，DOCX 和论文源码提取正文，每份最多 9.6 万字符，单轮合计 19.2 万字符。图表、扫描页和排版细节请另附图片。请在发送前自行核对敏感数据，自动遮盖仅覆盖部分已知凭据格式。
- **科研工具和多模型**。在研究模式中选择本次需要的 Skills 和 MCP。官方模型可通过动态工具请求 SCIAuto 原生工具、Skill 或选中的连接器，执行仍经过工作台权限检查。每轮处理一个工具请求，回传结果需要后续模型调用。使用支持动态工具的 Codex 版本。在多智能体目标中可分别选择分析、审校和主模型。两位成员并行处理各自的任务，主模型汇总。直接附加的文件仅交给主模型，其他成员可能收到任务说明及其中的摘录。

**新增供应商**。优先在 CC Switch 中管理账号、地域、密钥和模型映射。SCIAuto 读取已启用的聚合目录，保留原始模型 ID，按应用和接口协议发送，不需要另选品牌。同一成员的别名改绑后，旧选择会被拦截，请重新检测并选择。若应用返回未知协议或互相矛盾的协议声明，该项会被跳过并提示。全新的应用协议仍需适配。

**通用直连**。在「设置 → 模型服务 · 套餐 → 新增直连渠道」填写服务地址。默认使用 OpenAI 兼容 Chat Completions。按实际接口可切换 Responses、Anthropic Messages、Gemini GenerateContent 或 Ollama。前两种及 Messages 可以粘贴包含操作路径的完整地址。示例地址 `http://127.0.0.1:8000/v1` 和 `http://127.0.0.1:8000/v1/chat/completions` 可用于同一 Chat Completions 服务。Chat 和 Responses 的本机回环地址可留空密钥，外部服务使用对应凭据。

如果服务不提供目录，请手填模型 ID。Chat 和 Responses 的部署名与回包 ID 不同时，可填 `部署名=返回模型ID`。手填候选需通过实际对话确认。旧版直连配置和已有 Harness 记录仍可使用和管理，新建渠道不再按厂商分类。

**缺少模型时**，先查看对应应用的检测结果。附加成员失效只需在对应的聚合页重新添加。官方渠道缺失时，检查 Codex 登录、版本和默认代理地址。无法连接时，检查本机代理与端口。没有宿主配对的容器只接受带有对应聚合标识的目录。旧版手填的 CC Switch 模型和账号授权不再生效。

检测只查目录，SCIAuto 不会自动安装 CC Switch、修改其设置、导入供应商密钥或使用登录令牌。聚合请求失败时不会转发给其他供应商。现有 GitHub r6 安装包仍使用该版本的接入流程。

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
