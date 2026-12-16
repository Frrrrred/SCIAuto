# 在新电脑上安装和复现 SCIAuto 科研环境

本文以 [Windows x64 v1.0.0-r8](https://github.com/Frrrrred/SCIAuto/releases/tag/v1.0.0-r8) 为例。r7 不提供这里的从零构建选项和环境包导入工具。Linux 和 macOS 发行包请参照各自的版本说明。

| 你的目标 | 选择 |
|---|---|
| 新电脑没有任何镜像，或只想补齐缺失的组件 | 在向导中选「完整科研环境」，保留常规构建 |
| 不复用构建缓存，重新生成全部核心镜像 | 选「从零构建全部四项镜像」，按需勾选 Hindsight |
| 多台同架构电脑使用相同镜像，或目标电脑不能联网 | 从已验收的来源电脑导出，在目标电脑选「导入环境包…」 |

## 安装前检查

- Windows x64 需要 WebView2、支持 BuildKit 的 Docker Desktop 和 Compose。首次安装 Docker Desktop 时按提示确认许可、完成 WSL 2 设置和必要的重启。启动 Docker，切换到本机 Linux 容器引擎。导入和导出均要求发行包与引擎的平台相符，不支持远程 Docker 引擎。
- 离线使用时请准备含内置 Python 的安装包，或选择已有的 Python 3.11 及以上版本。轻量版如果显示「下载并导入」，仍需联网获取宿主 Python。SCIAuto 离线安装包和 Docker 环境包是两份独立文件。
- 分别检查 Docker 数据盘、环境包存放盘和系统临时目录的剩余空间。包内每个组件对应一个 tar 文件。导入时临时目录至少需容纳最大的单个 tar，Docker 还需空间存放解压后的镜像层。若共用磁盘，请合并计算并为旧镜像和科研结果预留空间。

## 方式一　在没有镜像的电脑上联网构建

1. 新电脑打开「配置 SCIAuto 环境」，选择「Docker 容器」，核对宿主 Python。已有工作台请先保存工作并等待任务完成。Windows 桌面端可从「设置 → 环境管理 → 从零构建镜像…」打开同一个向导。浏览器中的说明不会在宿主机执行命令。
2. **常规构建**可点击「完整科研环境」，核对工作台、文献、科研计算和排版四个组件。选择构建软件源，勾选「保存后立即准备所选组件」，点击「保存并配置」。仅保存设置会把构建推迟到下次启动。重新启动时会检查并复用适配的已有镜像。
3. **从零构建**请勾选「从零构建全部四项镜像（不复用构建缓存）」，按需选择「同时构建 Hindsight 记忆镜像（不启动服务）」。点击「从零构建」或「下载并构建」，核对下载和更新范围后确认。此模式立即构建全套组件，不能与部分选择、延迟构建或离线导入一起使用。
4. 等待构建完成，启动工作台并查看下方的验收步骤。若某项下载失败，先核对出错组件和软件源的网络访问，再重新运行向导。无需清空 Docker 数据。

**网络来源**　安装包自带应用文件和构建配方。Docker 从基础镜像仓库获取固定摘要的 Python 基础层，已有相同基础层时可以复用。其他依赖来自 Debian 软件源、PyPI 等，排版组件还会下载并校验 GitHub Releases 上的 Tectonic 可执行文件。这里不会从 GitHub 容器仓库拉取预制的 SCIAuto 或 Hindsight 应用镜像。切换向导中的软件源只影响对应的 Debian 和 PyPI 下载。

**可选记忆组件**　Hindsight 会额外下载依赖，在本机生成 `local/sciauto-hindsight:1.1.0`。构建不会启动或接管已有服务，也不会导入登录凭据或个人记忆。需要使用时，参照[本机 Hindsight 部署说明](hindsight-local.md)单独配置，仅绑定回环地址。核对模型、授权及费用后，再在「研究记忆」中启用。已有服务可继续沿用。

### 在命令行从零构建

在已安装的 Windows 发行目录中打开 PowerShell，确认 Docker Desktop 和宿主 Python 3.11 或更高版本已就绪。已有工作台请先在托盘停止服务并退出。以下命令会联网构建四个镜像并更新本机配置。若还要构建 Hindsight，请在执行前将 `'--include-hindsight'` 追加到参数数组。

~~~powershell
$options = @('--configure', '--quiet', '--mode=local-docker', '--build-from-source')
$setup = Start-Process -FilePath .\SCIAuto.exe -ArgumentList $options -PassThru -WindowStyle Hidden -ErrorAction Stop
$setup.WaitForExit()
if ($setup.ExitCode -ne 0) { throw "构建失败，请在向导中检查失败组件。" }
~~~

基础镜像已按摘要固定，部分系统软件包和间接依赖仍可能随时间变化。需要精确复用镜像时，请使用下列方式。

## 方式二　在同版本、同架构的电脑间离线复用

**在来源电脑导出。** 使用已验收的四个组件镜像。导出会复制每个镜像的全部层，请仅使用可信构建的原始镜像。进入同时含有 `environment_bundle.py` 和 `components.json` 的发行目录，在 PowerShell 中执行以下命令。示例中的 `python` 应指向 Python 3.11 或更高版本。目标目录须尚不存在，其父目录须可写。

~~~powershell
python -I -S -B .\environment_bundle.py export ..\lab-environment --trusted-images
~~~

命令默认导出全部组件。若只需要工作台和计算沙箱，可追加 `--roles "workbench,science"`。将整个目录和对应的 SCIAuto 安装包交给接收者。**另用独立可信渠道传递导出回执中 sha256 字段的 64 位值。** 此值校验 environment-lock.json，仅从收到的目录重新计算摘要无法确认来源。

**在目标电脑导入。** 安装相同的发行构建，仅版本号相同仍可能不匹配。选择「Docker 容器」，勾选包内已有的组件，点击「导入环境包…」，选择 environment-lock.json，粘贴独立收到的 SHA-256，点击「校验并导入」并确认。程序只补齐缺失镜像，遇到冲突会停止，不会自动改为联网构建。

也可以在发行目录中使用命令行。将示例中的路径改成接收目录。第一条校验命令不需要运行 Docker，导入命令会写入本机 Docker 镜像库。

~~~powershell
$digest = Read-Host "请输入独立收到的清单 SHA-256"
python -I -S -B .\environment_bundle.py verify ..\lab-environment --sha256 $digest
if ($LASTEXITCODE -eq 0) {
    python -I -S -B .\environment_bundle.py import ..\lab-environment --sha256 $digest
}
~~~

命令行导入后仍需在向导中配置并启动所选服务。环境包最多包含四个核心科研镜像，Hindsight 需单独准备。它不迁移 Docker 卷、工程、宿主工具、配对文件或账户配置。外部模型和在线检索各自需要配置与网络。

## 启动验收和排错

完成 Docker 配置后的首次启动会按实际选择的组件执行检查。宿主 Python 用于运行验收脚本和宿主配对。若旧安装提示尚未验收，请先配置宿主解释器，重新启动。也可在 Windows 发行目录中单独运行以下命令。它会准备并启动工作台，缺失镜像时可能触发构建。

~~~powershell
$check = Start-Process -FilePath .\SCIAuto.exe -ArgumentList '--check' -PassThru -WindowStyle Hidden -ErrorAction Stop
$check.WaitForExit()
if ($check.ExitCode -ne 0) { throw "环境验收未通过，请打开工作台查看提示。" }
~~~

| 检查 | 通过的依据 |
|---|---|
| 工作台和工程目录 | 本机端口对应本次部署，首页可访问，独立临时目录可写，样本数据未改变，完成后清理临时目录 |
| 宿主配对 | 从零构建时要求配对信息可读，宿主桥能完成身份校验和应答 |
| 文献服务 | 可取得已注册的工具清单 |
| 科研计算 | Python 与 R 对六条合成数据分别得到斜率 2、截距 3、残差平方和 6，生成 550 × 330 像素的 PNG |
| 论文排版 | Typst 和 LaTeX 生成单页 PDF，可读回预期正文，同时安装科研计算时还要能读到内嵌图件 |

上述验收不会提交真实科研材料或调用付费模型。文献检索的外部网络、CC Switch 的模型授权和可选 Hindsight 服务需单独检查。

**模型列表为空时**，在「设置 → 模型服务 · 套餐 → CC Switch」点「检测并同步」。看到配对权限不足时，用安装 SCIAuto 的账户重新配置运行环境。若证书或配对已失效，重启工作台并重新检查。请勿复制其他主机的配对文件或放宽整个目录的权限。宿主桥可用后，再核对对应应用的聚合是否生效、实际代理端口、授权和已发布模型。目录检测可能由 CC Switch 转发给上游。发送测试消息可能产生费用。

<a id="loopback"></a>

### 本机端口在监听，但模型列表仍为空

在 Windows 上，Docker 首页可以打开，只能说明工作台的端口映射可用。宿主配对和 CC Switch 还依赖本机程序之间的回环通信。先核对 CC Switch 当前启用的聚合应用和实际监听端口。默认端口不适用于所有主机。

以下 PowerShell 片段只在本机临时监听一个随机回环端口，连接自身，结束后释放端口。它不会接触模型、配置或账户。

~~~powershell
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
$client = [Net.Sockets.TcpClient]::new()
try {
    $listener.Start()
    $connecting = $client.ConnectAsync([Net.IPAddress]::Loopback, $listener.LocalEndpoint.Port)
    if ($connecting.Wait(3000) -and $client.Connected) { '回环连接成功' }
    else { '回环连接超时' }
} finally {
    $client.Dispose()
    $listener.Stop()
}
~~~

若自测超时或连接失败，请先排查系统回环通信。仅凭这个现象无法确定是哪个网络组件导致，不建议关闭防火墙或更改凭据。若自测正常，再检查配对服务和聚合应用的模型目录。普通安装可以不启用宿主桥。从零构建和升级已配对的环境时，如果配对无法建立，先恢复配对再重试，避免覆盖原配置。

防火墙策略可以按程序区分。上面的自测只反映 PowerShell 的连接情况。请结合实际应用逐项判断。

| 现象 | 下一项检查 |
|---|---|
| CC Switch 的端口没有监听 | 核对当前应用是否已启用聚合、代理是否正在运行、监听端口是否变化。15721 只是常见示例。 |
| 端口已监听但连接超时 | 确认监听进程确实是 CC Switch。经管理员同意，可分别比较添加、移除临时回环入站规则前后的连接结果。 |
| 代理可连接，容器仍提示配对失败 | 确认运行宿主桥的实际 Python 路径和配对状态。宿主桥的动态端口与 CC Switch 代理端口不同。 |
| 配对成功但目录为空 | 核对正在使用的应用、聚合成员、上游授权与已发布模型。切换应用时重新检测，避免沿用上一个应用的目录。 |

只有在对照验证确有需要、且符合本机管理要求时，才为相应程序保留规则。对绑定 IPv4 回环的部署，源地址和目标地址都限定为 `127.0.0.1`，协议限定为 TCP。CC Switch 规则限实际可执行文件和实际监听端口。宿主桥优先使用 SCIAuto 专用解释器，按该解释器的完整路径限定动态监听。不要对所有程序、局域网或整个 Python 安装目录放行。安装程序不会自动创建这些规则。

恢复后使用 `SCIAuto.exe --check` 核对科研环境，再在模型设置中检测目录。确认供应商、数据范围和费用后，用一条无敏感内容的短消息验证调用。变更程序路径或代理端口后，重新核对已有规则。回退时仅停用或移除本次专门添加的规则，保留原有策略。

## 升级与回退

升级前保留旧安装包、对应环境包及配置备份，单独备份工程。等任务结束后，在托盘选择「停止服务并退出」。摘要不符时重新核对来源或重新传输。已有同名镜像冲突时保留原环境，在空白引擎验证新包。若需回退，请使用原安装包及匹配的旧镜像和配置，核对工程后再恢复工作，不要清空 Docker 卷。

如果安装助手提示文件已存在且未覆盖，先核对旧版的安装登记和文件来源。手工替换过的程序目录可能包含未登记文件。保留原件并比较新旧安装包与该文件的 SHA-256。只有确认是同一份程序文件时，才将冲突原件移到安装目录外备份并重试。保留有差异的文件，尤其是用户编辑过的 `desktop.env`。
