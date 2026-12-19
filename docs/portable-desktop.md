# Windows 安装与迁移

本页适用于 [Windows x64 v1.0.0-r20](https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r20)。首次安装推荐[离线 EXE](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SCIAuto-1.0.0-windows-x64-offline.exe)，请先核对[同版 SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SHA256SUMS)。

## 选择更新方式

- **只查询版本**　在「设置 → 关于与更新」点击「检查更新」。这里也可以查看历史版本。没有后台联网轮询。
- **从 R19 的 Docker 模式升级**　先[手动安装 R20 并更新工作台镜像](docker-reproduction.md#升级与回退)。离线 EXE 不含 Docker 镜像。后续一键更新需要桌面程序、工作台镜像和目标安装包都支持更新交接。本机 Python 模式从 R19 起支持一键更新。
- **检查并安装**　当前用户的 Windows EXE 使用默认安装目录和状态目录时，先保存草稿、结束任务和终端、暂停定时运行，再点击左下角「更新」。使用 Docker 时请保持 Docker Desktop 和工作台运行。发现同系列更高修订时，桌面端核对正式发布和离线 EXE，在确认空闲后启动安装器。遇到占用或无法核实时，按提示处理后再试。工作台重新打开后请核对版本、组件状态及原工程。
- **手动升级**　便携版、MSI、自定义目录或自定义容器配置请按原安装方式升级。先备份数据并停止服务、正常退出。便携版解压到新目录，保留旧目录以便回退。

## 核对旧安装与修复

开始菜单「SCIAuto 迁移与空间」的空间预览会列出当前账户下已知安装与状态目录中的历史包、旧配置和可能仍被引用的环境。扫描有时间和数量上限，未识别、无法读取或未列出的内容均保留。该清单只供核对，不会把推测的残留加入卸载清单。请先检查当前选用的环境和正在进行的任务。

1. 保存工作，退出桌面和托盘服务。重新打开最初安装时使用的同一份当前用户 EXE。版本号相同的不同构建不能互相修复。MSI 交由 Windows Installer 管理。
2. 选择「检查并修复」或「修复安装」，查看缺失、改动和受保护的文件。取消不会写入。确认只补回缺失的受管应用文件和可安全恢复的快捷方式。同名冲突、未知文件、项目及配置均保留。缺少 `desktop.env` 时需从可信原件恢复。
3. 复看修复结果。仍有差异时核实来源、文件占用和安装登记，保存需要的原件后再复查。无人值守可用同一份安装包执行 `--quiet --repair`，失败时请回到图形预览。应用文件校验完成后，仍需启动工作台并单独核验运行环境。

## 换电脑或 Windows 用户

1. 先在目标电脑安装并配置离线 EXE。源端保存工作、结束任务并退出服务。打开「SCIAuto 迁移与空间 → 跨用户交接 → 导出交接包」。选择工程、未使用的包目录和包外独立回执文件。交接包为明文。逐项核对隐私和授权范围，自动特征检查可能遗漏敏感信息。
2. 交接仅支持符合检查条件的单所有者工程、普通 UTF-8 文本及受支持的已完成问答，保留标题、置顶和已读位置。清单和问答总计上限 16 MiB。二进制数据、自动执行配置、项目指令、未完成作业和不支持的复杂记录会阻止交接。保留原件，单独安排大型数据与私有资料的授权交付。不要手工删除数据库表。
3. 将包和回执通过独立可信渠道送到目标端，分别放入本地普通目录。回执能核对内容一致性，发送者身份需另行确认。若导出中断，先核对两个位置，重试使用新路径。
4. 在目标端停止工作台，选择「核验交接包」。确认来源后选择「接收工程」，指定尚不存在的目录。接收端创建新的工程标识、当前用户授权和历史问答，保留来源工程编号。原账户、执行权限、连接凭据、工作台配置及原数据库不会随包恢复。打开新工程复核文件和问答后再决定如何保管原件。同账户完整冷备仍使用「本机备份」。

## 在目标电脑复现科研依赖

在「设置 → 环境管理 → 科研组件」中，源端复核受管候选并「导出候选清单」。另行交付匹配的离线组件包和必要的独立校验文件。目标端选择组件包，点击「比对依赖清单」，查看 Python、平台、包版本和文件差异。清单不能替代对离线包来源的确认。确认来源可信、环境兼容且内容匹配后，选择「隔离复现」。新候选复核通过后再决定是否「选用候选」，可「切回原环境」。

比对中的本机信息来自受管记录。外部解释器覆盖、设备和驱动、数据、随机性、训练过程与实验结论须单独验证。该流程不复制整个虚拟环境，也不自动运行工程中的代码。

## 在卸载前迁移

1. 在工作台「设置 → 环境管理 → 偏好迁移」选择要带走的已保存语言、音效或通知设置。导入时核对差异后确认。账户、连接、密钥、自动授权和系统通知权限不会随偏好文件转移。
2. 只需带走对话文字时，用「会话档案」导出已加载的问答。JSON 可能包含隐私内容，请妥善保存。打开档案会显示只读文本，不会写入对话、调用工具或恢复附件。最多 5000 条、4 MiB。
3. 保存工作，结束任务、终端和工作台服务，退出共享同一状态目录的安装版和便携版。打开开始菜单「SCIAuto 迁移与空间」。也可在卸载助手首页进入。空间预览和工程迁移都可单独完成，无需卸载。
4. 使用当前用户的离线 EXE 和配套专用 Python。选择「检查工程」，指定包含 `.sciauto` 的工程目录。仅支持通过停机检查的单所有者工程。基础会话的标题、置顶、已读位置可保留。共享工程、未完成作业、盲法数据、非空记忆和未支持的复杂会话表可能阻止备份。遇到拒绝请保留原件，不要删表或强行迁移。
5. 在「备份工程」指定尚不存在的快照目录，并在另一个位置保存独立回执。**快照没有加密，可能含有敏感文件和对话。** 不要将报告或另一个快照写入已有快照。妥善保管回执，不能依靠校验判断未知来源是否可信。
6. 在「验证快照」选择快照和可信回执。通过后在「恢复工程」选择新的目标目录。恢复会创建新工程身份并重新绑定授权。打开新工程核对结果后，再决定如何处理原件。不会覆盖已有目录或修改原工程。文件所有者和账户须通过本机核验。

## 可以清理哪些历史文件

「自定义卸载」中的深度清理默认不勾选。R18 只为新建、通过验证的独立重建环境记录完整文件清单。当前环境、缺少回执、内容改变、仍有活动记录、外部目录或无法确认归属的环境都保留。其他工具未登记的使用关系可能无法发现，选择前请确认没有脚本或任务依赖旧环境。删除后不能再切回。

组件安装残留仅限安装工具暂存目录内已经过七天、与内置组件清单匹配的文件。下载目录、旧回滚包、共享解释器、Docker 标签及数据卷不会按名称删除。核验以当前用户拥有并保护的本机状态为前提。清理后可保存不含路径和正文的文本报告，统计的是文件逻辑大小。需要清除个人工作台共享的生图凭据时，在图像工作区单独确认，可能影响多个项目。

## 卸载与重装

先保存草稿，核对任务和终端，停止本机服务并退出托盘，包括共用状态目录的便携版。打开 Windows「设置 → 应用 → 已安装的应用 → SCIAuto → 卸载」。以下向导适用于当前用户的 EXE 安装版。旧 MSI 由 Windows Installer 管理，独立便携版没有此卸载入口。

| 目的 | 操作 | 保留与影响 |
| --- | --- | --- |
| 暂时移除程序 | 保持默认「仅卸载应用」 | 移除匹配安装清单的应用文件、登记和对应快捷方式。项目、会话、设置、凭据、旧环境、Docker 镜像与卷保留。同名但已修改的文件会保留，重装前请检查这些路径。 |
| 下次改用新环境 | 选「为重新安装做准备」 | 在默认状态目录登记一次重建请求。重装 R17 或更新版本后打开「重新配置环境」，选择本机 Python 并确认。只有通过预检且新环境完成校验后才切换。保留原环境、工程库和端口，额外依赖需另行配置。 |
| 同时收回临时空间 | 选「自定义卸载」 | 可分别勾选重建、网页临时缓存和桌面启动日志。仅识别部分 WebView2 格式和纯启动日志，保留站点存储、混合日志和未知文件。清理需额外确认，删除后不能恢复。 |

核对预览中的位置与范围，确认前可返回或取消。容量按可识别文件大小估算。运行中的维护程序会移到临时目录，留待系统清理。遇到占用或安装记录不一致时先处理提示，避免直接删除目录。自定义状态目录不提供附加清理或重建。

同一配置下的新版便携程序也能识别重建请求。取消配置会保留请求，旧版本无法处理它。若决定继续用旧环境或改用 Docker，在配置向导底部点「撤销重建」并确认。它只会把这份请求改名留存，原配置和环境不变。原环境已有的冲突仍需单独处理。

若手工改过配置导致请求失效，向导不提供撤销按钮。请先退出工作台，核对后将 `%LOCALAPPDATA%\SCIAuto\state\reinstall-python.json` 单独移出该目录，再重新配置。保留原有 `setup-profile.json`。

## 第一次使用

| 目标 | 选择 | 验证与边界 |
| --- | --- | --- |
| 先用基础工作台 | 运行 `SCIAuto-1.0.0-windows-x64-offline.exe`，向导保留本机 Python，点「一键配置」 | 专用 Python 3.13.17、PDF 文本读取和时区数据随包提供。桌面界面依赖 Windows WebView2 运行时。扫描件可能没有文字层。 |
| 使用已有解释器 | 在向导中刷新并选择兼容的 Python 3.11+，或静默配置时显式传入 `--python=<完整路径>` | 轻量包不带 Python。图形向导提供专用版下载，静默模式不会替用户下载。 |
| 运行隔离的计算或排版服务 | 有可用的 Docker 引擎后再选择本机 Docker，按角色准备镜像 | 部分服务依赖网络或预先导入的镜像。能找到 Docker 命令不代表引擎和服务已就绪。 |

基础工作台可在没有 Codex、CC Switch、Conda 和 Docker 的情况下配置。联网检索、账号推理、GPU、OCR、远程作业与大部分科研库有各自的前提。打开「环境管理」分项复查。模型目录只说明发现了可选模型，真实发送仍取决于网络、授权和额度。

下面的 PowerShell 命令仅适用于全新用户。请在可信安装包所在目录执行。`--check` 会启动本机服务，完成自检后可用 `--stop` 关闭。已有用户请先保存工作和处理终端，在工作台退出后升级。保留原有项目路径、端口与显式环境，避免删除状态目录来排障。

```powershell
$setup = '.\SCIAuto-1.0.0-windows-x64-offline.exe'
$app = Join-Path $env:LOCALAPPDATA 'Programs\SCIAuto\SCIAuto.exe'
function Invoke-SCIAutoSetup([string]$File, [string[]]$Options) {
  $process = Start-Process -FilePath $File -ArgumentList $Options -WindowStyle Hidden -PassThru
  if (!$process.WaitForExit(120000)) { throw "SCIAuto $($Options[0]) timed out" }
  if ($process.ExitCode -ne 0) { throw "SCIAuto $($Options[0]) failed ($($process.ExitCode))" }
}
Invoke-SCIAutoSetup $setup @('--quiet')
Invoke-SCIAutoSetup $app @('--configure','--quiet','--mode=local-python')
Invoke-SCIAutoSetup $app @('--check')
Invoke-SCIAutoSetup $app @('--stop')
```

## 从旧环境冲突恢复

同一 Windows 用户下，卸载程序后保留的本机配置仍可能被新安装包识别。旧版若提示 `environment_conflict`，先保留原项目、状态目录和虚拟环境。安装包含此修复的版本后，打开「重新配置环境」或运行 `SCIAuto.exe --configure`，选择独立的基础 Python 或随附的专用版。

当旧环境是唯一阻碍时，向导会提示异常发生在哪一类文件。取消会保留原配置。确认后，程序在本机状态目录创建独立环境，再检查组件、任务及原配置。全部通过才会切换，保留原项目目录、端口配置和旧环境。旧环境里的额外依赖不会复制进新环境。静默安装不会代替用户同意。若还有运行实例、任务状态不明、空间不足或安装文件异常，先解决相应问题再试。

## 用自己的账号接入模型

1. 在运行宿主桥或工作台的 Windows 用户下安装 [Codex CLI](https://developers.openai.com/codex/cli/)，按[官方登录说明](https://developers.openai.com/codex/auth/)执行 `codex login` 并选择 ChatGPT 登录。无需导出令牌、复制其他用户目录或将登录文件放入项目。
2. 在模型设置的「Codex 官方 · ChatGPT」中点「启用并检测」。通过本机 [app-server](https://developers.openai.com/codex/app-server/) 检查登录和目录。这个步骤不发送会话消息。使用容器时先检查宿主桥配对。
3. 主动选定返回的模型后再发送。更换账号或修改路由后重新检测并选择。自定义代理提供商和部分覆盖官方地址的配置会被拒绝。可以继续使用原聚合网关，无需为切换入口重写个人 CLI 配置。

旧环境如果依赖自动查找名为 `research-sci` 的环境，请改用明确的解释器路径。启动工作台前检查当前进程的 `SCIAUTO_PYTHON`。它会影响使用该变量的本地科研工具，也可能在没有保存配置时提供初始选择。已有本机 Python 配置优先使用保存的解释器，显式 `--python` 才更换该选择。不要把一次任务的环境变量设为全机默认。

研究模式下可要求模型加载项目技能，使用网页与学术检索。仅在需要时为本轮选择受信的 MCP 连接器，核对工具审批参数。登录成功不表示每个网站都可达。核查论文时可输入完整裸 DOI，分别查看各来源。两站命中相同 DOI 只代表一篇论文。摘要不能作为已阅读全文的证据。

## 管理本机科研组件

打开「设置 → 环境管理 → 科研组件 → 管理科研组件…」。此入口供具备写权限的 Windows 本机 Python 工作台使用。仅导入来源可信且与基础解释器兼容的离线包。

1. 选择含 `science-lock.json` 的本地普通目录。匹配内置可信清单的标准包可直接校验。自定义包需另选来源方通过独立可信渠道交付的校验文件。程序不会自动信任组件目录旁的文件。
2. 选择「导入新环境…」并确认。应用在独立目录安装。导入新候选不会更换当前解释器。
3. 点「复核候选」，查看组件和运行检查结果，再选「选用候选…」。如需恢复，选择「切回原环境…」。两项操作均保留已导入目录。已有内核需先保存工作再自行重启。
4. 若选用没有生效，检查环境管理中当前解释器与 `SCIAUTO_PYTHON`。显式路径优先。选中的环境校验失败时请复核、重新导入或切回。

## 准备可选科研组件

随本机 Python 版分发的命令行工具可转移一套可信的 wheel。它不会打包当前项目、登录信息或已安装的虚拟环境，也不会自动切换工作台。导入会运行本地代码，虚拟环境无法隔离不可信程序。来源机和目标机须使用相同系统平台、架构、CPython 次版本与 ABI，并有可用的 pip 22.3+。建议使用专门的、可信的解释器。工作台 venv 本身可能没有 pip。

在来源机准备一个仅包含可信 wheel 的本地普通目录，每个包一个版本，包含全部间接依赖。基础组为 NumPy、SciPy、pandas、Matplotlib。Notebook 组再加 nbformat、jupyter_client 和 ipykernel。目录中不要放锁文件、符号链接、源码包或含 URL 的依赖。最多 256 个 wheel，合计 2 GiB。下例路径均可替换。先确认父目录存在，输出和目标 venv 必须是新目录。

```powershell
$profileFile = Join-Path $env:LOCALAPPDATA 'SCIAuto\state\setup-profile.json'
$setup = Get-Content -LiteralPath $profileFile -Encoding UTF8 -Raw | ConvertFrom-Json
$python = $setup.basePython
$tool = Join-Path $setup.venvDir 'Lib\site-packages\release\desktop\science_bundle.py'
& $python -IB -X utf8 -m pip --version
& $python -IB -X utf8 $tool export C:\Lab\kit --wheels C:\Lab\wheels --notebook --trusted-wheels
```

只需基础组时省略 `--notebook`。导出时会在组件包外生成 `kit.science-trust.json`。请通过独立可信渠道将该文件交给接收者。复制整个 kit 目录，在目标机按上段重新确定本机的 `$python`、`$tool`，然后逐步执行。任一步失败应先排查，不要继续导入。工具不访问包索引。

```powershell
$proof = 'C:\Trusted\kit.science-trust.json'
& $python -IB -X utf8 $tool verify C:\Lab\kit --verification-file $proof
if ($LASTEXITCODE -ne 0) { throw 'verify failed' }
& $python -IB -X utf8 $tool import C:\Lab\kit --verification-file $proof --venv C:\Lab\project-env --trusted-wheels
if ($LASTEXITCODE -ne 0) { throw 'import failed' }
& $python -IB -X utf8 $tool check C:\Lab\kit --verification-file $proof --venv C:\Lab\project-env
```

成功导入后，目标目录中有 `sciauto-science-ready.json`。以 `C:\Lab\project-env\Scripts\python.exe` 运行项目脚本。校验覆盖包版本清单、小型线性求解、PNG 输出及所选的 Notebook 文档往返。没有执行 Notebook 内核，也不能据此认定用户实验已经复现。失败可能留下没有成功回执的目录，先保留现场排查，重试请另选新目录。

## Windows 如何检查正式版

在支持宿主机检查的 Windows 版本中，手动点击侧栏「更新」时，桌面会优先调用标准安装目录下签名经核验的 GitHub CLI。它使用当前用户已有的 GitHub 登录，仅请求 `Frrrrred/SCIAuto` 的最新正式发布信息。SCIAuto 不索取令牌，也不向容器传递 GitHub 登录信息。没有可用 CLI 时，桌面会尝试公开接口。限流时请稍后手动重试，无需反复点击。安装前仍会重新获取并校验正式发布及安装包。

开发者可单独编译 `ReleaseCheck.cs` 进行只读检查。运行 `--cli-only` 可验证宿主机登录查询，这种检查不使用公开接口回退。正式发布不附带这个检查工具。

## 发布前复核

正式 Windows 发布使用 `release/desktop_gate.py`。需要可信 main 提交、同一轮 Windows 和 Linux 验收通过的 GitHub 制品、与该制品相同的本地四件套和 SHA256SUMS。重新构建同一提交可能产生不同安装器。若一端失败，请重跑全部作业。

使用专用验收用户和自己的官方登录。获得联网和模型调用许可后才运行下列只验收命令。它会执行真实多轮会话，消耗模型额度并访问公开站点。CLI 仍会遵循该账号的全局 AGENTS 指令。不要携带私人项目和额外凭据。

```powershell
python -IB -X utf8 release/desktop_gate.py --commit $commit --artifact-id $artifactId --packages $packages --run-live
```

外网故障或索引限流时保留原有版本，按站点要求等待。草稿创建和正式发布分别需要显式参数、预先核对标签并单独获得授权。仓库管理员仍需在托管平台管理直接发布权限。

## English

For a fresh local Python setup, download the [Windows x64 v1.0.0-r20 offline EXE](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SCIAuto-1.0.0-windows-x64-offline.exe) and check the [matching SHA256SUMS](https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/SHA256SUMS). The desktop requires WebView2. The offline installer includes private CPython, PDF text extraction and time zone data. Network access, model accounts, GPU runtimes, Docker and scientific libraries have separate prerequisites.

If you use R19 in Docker mode, install R20 manually with the offline EXE and update the workbench image. Back up projects, configuration and volumes and exit via the tray before manual installation. For later releases, the desktop app, workbench image and target installer must all support Docker updates. Only per-user EXE installations with default paths and a managed container configuration qualify. To check without installing, use **Check for updates** in Settings. To install, save drafts, finish jobs, close terminals, pause scheduled runs and select **Update** in the sidebar. Keep Docker Desktop running and verify your original projects after restart.

To use Codex directly, install the CLI and run `codex login` with ChatGPT under the host user. Enable the dedicated Codex option in model settings, check the catalog and select a model explicitly. No account files need to be transferred. Existing gateway settings can stay in place.

The PowerShell examples above use a clean user account and trusted local wheels. Export a complete wheel set, convey the verification file independently, then verify, import into a new environment and check on a matching system. Use CPython 3.11+ with pip 22.3+ and the same Python minor version and ABI on both machines. Import executes code with your user permissions. The optional Notebook check validates document serialization without starting a kernel. The project environment is never activated automatically.
