# Windows 候选版的安装与迁移

本页适用于 r14 开发分支的 Windows x64 构建。公开下载链接仍指向 r13。两个版本可能使用同名文件，请先比对可信渠道的 `SHA256SUMS`，安装后用 `components.json` 的 `applicationCommit` 和 `distributionCommit` 确认来源。开发包的更新中心保留公开版本信息。

## 第一次使用

| 目标 | 选择 | 验证与边界 |
| --- | --- | --- |
| 先用基础工作台 | 运行 `SCIAuto-1.0.0-windows-x64-offline.exe`，向导保留本机 Python，点「一键配置」 | 专用 Python 3.13.17、PDF 文本读取和时区数据随包提供。桌面界面依赖 Windows WebView2 运行时。扫描件可能没有文字层。 |
| 使用已有解释器 | 在向导中刷新并选择兼容的 Python 3.11+，或静默配置时显式传入 `--python=<完整路径>` | 轻量包不带 Python。图形向导提供专用版下载，静默模式不会替用户下载。 |
| 运行隔离的计算或排版服务 | 有可用的 Docker 引擎后再选择本机 Docker，按角色准备镜像 | 部分服务依赖网络或预先导入的镜像。能找到 Docker 命令不代表引擎和服务已就绪。 |

基础工作台可在没有 Codex、CC Switch、Conda 和 Docker 的情况下配置。联网检索、账号推理、GPU、OCR、远程作业与大部分科研库有各自的前提。打开「环境管理」分项复查。模型目录只说明发现了可选模型，真实发送仍取决于网络、授权和额度。

下面的 PowerShell 命令仅适用于全新用户。请在已核对安装包摘要的目录执行。`--check` 会启动本机服务，完成自检后可用 `--stop` 关闭。已有用户请先保存工作和处理终端，在工作台退出后升级。保留原有项目路径、端口与显式环境，避免删除状态目录来排障。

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

## 用自己的账号接入模型

1. 在运行宿主桥或工作台的 Windows 用户下安装 [Codex CLI](https://developers.openai.com/codex/cli/)，按[官方登录说明](https://developers.openai.com/codex/auth/)执行 `codex login` 并选择 ChatGPT 登录。无需导出令牌、复制其他用户目录或将登录文件放入项目。
2. 在模型设置的「Codex 官方 · ChatGPT」中点「启用并检测」。通过本机 [app-server](https://developers.openai.com/codex/app-server/) 检查登录和目录。这个步骤不发送会话消息。使用容器时先检查宿主桥配对。
3. 主动选定返回的模型后再发送。更换账号或修改路由后重新检测并选择。自定义代理提供商和部分覆盖官方地址的配置会被拒绝。可以继续使用原聚合网关，无需为切换入口重写个人 CLI 配置。

旧环境如果依赖自动查找名为 `research-sci` 的环境，请改用明确的解释器路径。启动工作台前检查当前进程的 `SCIAUTO_PYTHON`。它会影响使用该变量的本地科研工具，也可能在没有保存配置时提供初始选择。已有本机 Python 配置优先使用保存的解释器，显式 `--python` 才更换该选择。不要把一次任务的环境变量设为全机默认。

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

只需基础组时省略 `--notebook`。保存输出中的完整 `sha256`，经独立可信渠道交给接收者。复制整个 kit 目录，在目标机按上段重新确定本机的 `$python`、`$tool`，然后逐步执行。任一步失败应先排查，不要继续导入。工具不访问包索引。

```powershell
$digest = Read-Host '输入来源方提供的 science-lock.json SHA-256'
& $python -IB -X utf8 $tool verify C:\Lab\kit --sha256 $digest
if ($LASTEXITCODE -ne 0) { throw 'verify failed' }
& $python -IB -X utf8 $tool import C:\Lab\kit --sha256 $digest --venv C:\Lab\project-env --trusted-wheels
if ($LASTEXITCODE -ne 0) { throw 'import failed' }
& $python -IB -X utf8 $tool check C:\Lab\kit --sha256 $digest --venv C:\Lab\project-env
```

成功导入后，目标目录中有 `sciauto-science-ready.json`。以 `C:\Lab\project-env\Scripts\python.exe` 运行项目脚本。校验覆盖包版本清单、小型线性求解、PNG 输出及所选的 Notebook 文档往返。没有执行 Notebook 内核，也不能据此认定用户实验已经复现。失败可能留下没有成功回执的目录，先保留现场排查，重试请另选新目录。

## English

Use the Windows x64 offline candidate for a fresh local Python setup. Verify the distribution checksums and both commit IDs in `components.json`. Public r13 downloads do not include these changes. The desktop requires WebView2. The offline candidate includes private CPython, PDF text extraction and time zone data. Network access, model accounts, GPU runtimes, Docker and scientific libraries have separate prerequisites.

To use Codex directly, install the CLI and run `codex login` with ChatGPT under the host user. Enable the dedicated Codex option in model settings, check the catalog and select a model explicitly. No account files need to be transferred. Existing gateway settings can stay in place.

The PowerShell examples above use a clean user account and trusted local wheels. Export a complete wheel set, convey the lock digest independently, then verify, import into a new environment and check on a matching system. Use CPython 3.11+ with pip 22.3+ and the same Python minor version and ABI on both machines. Import executes code with your user permissions. The optional Notebook check validates document serialization without starting a kernel. The project environment is never activated automatically.
