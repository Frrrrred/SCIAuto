# 安装和启用 SCIAutoMemory

SCIAutoMemory 是独立的本机记忆服务。工作台默认关闭记忆。首次安装按下方三种方式任选一种取得镜像，再单独启动服务。已有兼容服务的用户可直接跳到[连接工作台](#connect)，无需创建新数据库。

**升级前先核对数据卷。** 在 Docker 中确认现用容器、卷和 Bank，单独备份数据。使用空卷会看到一个空库。不要把旧库或个人凭据打进镜像，也不要让两个实例同时写入同一数据库。

## 方式一　用下载助手导入

Windows r10 安装后，确认 Docker Desktop 已切换到 Linux x64 容器引擎，且宿主 Python 可用。在下载助手或「设置 → 环境管理」的 Docker 配置向导中选择「下载 SCIAutoMemory」，核对来源并确认。也可在发行目录的 PowerShell 中单独运行以下命令。

```powershell
.\SCIAuto.exe --download-memory
```

使用带有 `local_setup.py`、`components.json` 和 `environment_bundle.py` 的新版发行目录时，在 Linux amd64 主机上也可调用同一导入程序。下例使用本机 Docker 默认套接字。

```bash
python3 -ISB ./local_setup.py fetch-memory --runtime "$PWD" --docker-host unix:///var/run/docker.sock
```

助手按内置版本和 SHA-256 校验下载包，再核实镜像 ID 和平台，目标标签为 `local/sciautomemory:1.1.0-r1`。已有匹配镜像会直接复用。如同名镜像身份不符，先检查来源及现有容器，再决定如何保留两个版本。下载和导入不重建四个科研组件，也不会自动启动记忆服务。

## 方式二　手动校验及离线导入

从 [SCIAutoMemory 1.1.0-r1 独立发布页](https://github.com/Frrrrred/SCIAuto/releases/tag/sciautomemory-v1.1.0-r1) 下载以下三个文件，放在同一个空目录。工作台安装包与记忆镜像各有自己的校验清单。

- `SCIAutoMemory-1.1.0-r1-linux-amd64.tar.gz`
- `SHA256SUMS`
- `IMAGE-ID.txt`

确认 Docker 当前连接的是本机 Linux amd64 引擎。压缩包按镜像 ID 导出，不附带标签。在下载目录中运行以下 PowerShell 脚本。它会检查两个文件的摘要，并在导入前和打标签前检查名称冲突。

```powershell
$ErrorActionPreference = 'Stop'
$file = 'SCIAutoMemory-1.1.0-r1-linux-amd64.tar.gz'
$tag = 'local/sciautomemory:1.1.0-r1'
$checks = Get-Content -LiteralPath .\SHA256SUMS
foreach ($name in @($file, 'IMAGE-ID.txt')) {
    $hash = (Get-FileHash -LiteralPath $name -Algorithm SHA256).Hash.ToLowerInvariant()
    if ("$hash  $name" -notin $checks) { throw "摘要不符 $name" }
}
$id = (Get-Content -Raw -LiteralPath .\IMAGE-ID.txt).Trim()
if ($id -cnotmatch '^sha256:[0-9a-f]{64}$') { throw '镜像 ID 格式错误' }
function Assert-MemoryTagFree {
    $existing = docker image ls --quiet $tag
    if ($LASTEXITCODE -ne 0 -or $existing) { throw '请检查 Docker 与已有镜像，停止导入。' }
}
Assert-MemoryTagFree
docker image load --input $file
if ($LASTEXITCODE -ne 0) { throw '镜像导入失败' }
$actual = docker image inspect $id --format '{{.Id}} {{.Os}}/{{.Architecture}}'
if ($LASTEXITCODE -ne 0 -or $actual -ne "$id linux/amd64") { throw '镜像身份或平台不符' }
Assert-MemoryTagFree
docker image tag $id $tag
if ($LASTEXITCODE -ne 0) { throw '未能添加镜像标签' }
```

如果当前引擎报告不同格式的 ID，请停止手工导入，使用支持该版本的下载助手核对。不要猜测镜像 ID，也不要覆盖现有标签。

## 方式三　在本机构建

从零构建四个核心镜像时，可同时勾选本地构建 SCIAutoMemory。命令行用户可以在[完整构建命令](docker-reproduction.md)后追加 `--include-memory`。旧参数 `--include-hindsight` 仍可使用。本地构建需要额外网络流量和磁盘空间，生成的镜像使用独立标签 `local/sciautomemory:1.1.0-source`。

源码用户也可在仓库根目录执行 `docker compose --profile memory build --no-cache sciautomemory`。检查数据库卷和端口后，使用 `docker compose --profile memory up -d --no-build --pull never sciautomemory` 启动。此方式沿用原 Compose 项目的卷标识。更换项目名或目录后请重新核对卷映射。

## 启动单个新实例

使用 Compose 或已有服务时请跳过此步骤。以下示例仅用于新安装。先确认本机 8888 与 9999 端口空闲、容器和数据卷名称未被使用。将新建独立数据卷，服务只绑定本机回环地址。本地构建的用户请将命令末尾的标签换成 `local/sciautomemory:1.1.0-source`。

```powershell
docker run --detach --pull=never --name sciautomemory-local --restart=no --shm-size=1g `
  --publish 127.0.0.1:8888:8888 --publish 127.0.0.1:9999:9999 `
  --env HINDSIGHT_API_LLM_MAX_CONCURRENT=1 --env HINDSIGHT_API_WORKER_ID=sciauto-local `
  --volume sciautomemory-local-data:/home/hindsight/.pg0 local/sciautomemory:1.1.0-r1
docker inspect --format '{{.State.Health.Status}}' sciautomemory-local
```

首次启动需要初始化数据库和模型。等容器状态为 `healthy`，检查 [API 就绪状态](http://127.0.0.1:8888/health/ready) 和 [本机控制台](http://127.0.0.1:9999/)。此实例可用 `docker stop sciautomemory-local` 停止，用 `docker start sciautomemory-local` 恢复。回退时先停止新服务，核对原容器和原卷，保留升级后的工作，再恢复原服务。

<a id="memory-loopback"></a>

### Windows 显示服务健康，工作台却无法连接

在包含记忆诊断的 Windows 版本中，打开下载助手或「设置 → 环境管理 → 本机连接诊断」。公开的 r10 原版尚未包含下列两个记忆检查项。

1. 查看「记忆 API」和「记忆控制台」。若只看到「未运行或未核实本机映射」，先确认 Docker 已启动，容器状态为 `healthy`，且端口仅绑定至 `127.0.0.1`。诊断会核对容器身份、映射和监听进程。
2. 「端口可达，服务未就绪」时检查服务启动或认证配置。「有监听，连接失败」时选择相应行，点「修复所选连接…」，核对程序路径和端口，再决定是否同意 Windows 管理员授权。可先修复 API，仅在需要控制台时处理第二项。
3. 规则只允许本机 IPv4 回环。程序会重新检查容器归属和服务响应。API 必须报告数据库已连接，控制台须返回可识别的页面。验证不通过时会尝试移除新增规则。遇到撤销失败提示，请核对 Windows 防火墙。检查过程不带密钥，不请求模型。
4. 停用服务或更改映射时，在「已保存的规则」中按程序路径及端口选择「撤销所选规则…」。规则绑定 Docker 后端，同一进程将来复用端口也会受影响。

API 端口依次取自宿主进程的 `SCIAUTO_MEMORY_PORT`、`SCIAUTO_HINDSIGHT_PORT` 和默认值 `8888`。控制台检查只适用同一容器的默认 `8888`、`9999` 组合。已知发行镜像与本版助手从源码构建的镜像无需手工登记。

### 登记已核实的定制记忆镜像

自行用 Compose 构建或本地迁移的镜像可能缺少助手的配方记录。请向可信构建者通过独立渠道索取该构建的 `IMAGE-ID.txt`，其中应只含完整镜像 ID。不要使用随待核实镜像一起收到的文件，也不要从待核实镜像反向生成凭证。缺少独立记录时请改用下载助手或从可信源码重新构建。

确保已用同一 Windows 用户启动过桌面版，并在同一状态目录配置下运行以下 PowerShell。按提示输入可信记录的本机文件路径。脚本只查询本机 Docker Desktop Linux 引擎，核实镜像身份、平台和来源标签后创建登记文件，已有登记会阻止写入。

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $source = Get-Item -LiteralPath (Read-Host '独立取得的 IMAGE-ID.txt 的完整路径')
    $state = $env:SCIAUTO_DESKTOP_STATE
    if ($null -eq $state) {
        $state = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'SCIAuto\state'
    }
    if ($state -notmatch '^[A-Za-z]:[\\/]') { throw '请核对桌面状态目录' }
    $target = Get-Item -LiteralPath $state
    if ($source -isnot [IO.FileInfo] -or $source.Length -gt 80 -or $target -isnot [IO.DirectoryInfo]) {
        throw '请核对可信文件和已有桌面状态目录'
    }
    foreach ($entry in @($source, $target)) {
        if ($entry.FullName -notmatch '^[A-Za-z]:\\') { throw '请使用本机路径' }
        while ($entry) {
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw '请勿使用链接' }
            $entry = if ($entry -is [IO.FileInfo]) { $entry.Directory } else { $entry.Parent }
        }
    }
    $id = [IO.File]::ReadAllText($source.FullName).Trim()
    if ($id -cnotmatch '\Asha256:[0-9a-f]{64}\z') { throw '记录格式不符' }
    $format = '{{.Id}} {{.Os}}/{{.Architecture}} {{json .Config.Labels}}'
    $row = docker.exe --host npipe:////./pipe/dockerDesktopLinuxEngine image inspect $id --format $format
    if ($LASTEXITCODE -ne 0 -or $row -isnot [string]) { throw '未找到唯一匹配的本机镜像' }
    $observed, $platform, $labelsJson = $row -split ' ', 3
    $labels = ConvertFrom-Json -InputObject $labelsJson
    if ($observed -cne $id -or $platform -cne 'linux/amd64' -or
        $labels.'org.opencontainers.image.title' -cne 'SCIAutoMemory' -or
        $labels.'org.opencontainers.image.source' -cne 'https://github.com/Frrrrred/SCIAuto') {
        throw '镜像身份、平台或来源标签不符'
    }
    $path = Join-Path $target.FullName 'sciautomemory-image.id'
    $data = [Text.Encoding]::ASCII.GetBytes($id)
    $file = [IO.File]::Open($path, 'CreateNew', 'Write', 'None')
    try { $file.Write($data, 0, $data.Length) } finally { $file.Dispose() }
    Write-Output "已登记 $path，请重新运行本机连接诊断。"
}
```

此操作不会启动服务或修改端口。连接诊断仍会检查容器健康、回环映射和监听进程。已有登记不匹配时，请先核对原服务与迁移来源，保留原登记。

<a id="connect"></a>

## 连接工作台

1. 默认 API 为 `127.0.0.1:8888`。自定义连接时，在启动工作台前设置宿主环境变量 `SCIAUTO_MEMORY_PORT`，需要认证时同时设置 `SCIAUTO_MEMORY_API_KEY`。服务端的实际监听地址和身份认证需另行配置。Docker 工作台通过宿主配对访问本机服务。
2. 旧版 `SCIAUTO_HINDSIGHT_PORT` 与 `SCIAUTO_HINDSIGHT_API_KEY` 仍受支持。新变量优先。切换到不同端口时不会沿用旧端口的密钥。显式设置空的新密钥会停用旧密钥。建议一起迁移端口与密钥。
3. 工程所有者在「研究记忆 → SCIAutoMemory」核对服务和 Bank，按需启用。控制台可管理其他 Bank，请勿对外公开端口。工作台不会把密钥传给浏览器。
4. 就绪检查只证明服务可访问。生成式模型默认关闭。需要抽取、反思或生成知识模型时，请先配置服务端模型，核对费用和数据去向。使用空白测试 Bank 和非敏感样例，分别检查写入、召回和反思结果，再处理科研数据。

## 上游组件及兼容性

SCIAutoMemory 是 SCIAuto 对开源记忆服务的独立封装。上游包名、容器内 `HINDSIGHT_API_*` 变量和数据目录保留原名。镜像不含使用者的账户、登录目录、个人模型绑定、记忆库内容或访问密钥。

- [Hindsight API 1.1.0](https://pypi.org/project/hindsight-api-slim/1.1.0/) 与 [pg0-embedded](https://pypi.org/project/pg0-embedded/0.18.1/) 提供接口和本机数据库。模型与服务参数参见[上游文档](https://hindsight.vectorize.io/1.1/developer/services)。
- [Hindsight Control Plane 1.1.0](https://www.npmjs.com/package/@vectorize-io/hindsight-control-plane/v/1.1.0) 提供原生可视化界面。
- [BGE Small](https://huggingface.co/BAAI/bge-small-en-v1.5) 与 [MiniLM](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L-6-v2) 在 CPU 上完成向量化和重排。模型主要面向英语，中文语料应单独评估检索质量。
