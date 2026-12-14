# 在 Apple Silicon 上构建 SCIAuto

这套材料供私有构建机使用。包中包含私有源码备份和内部 wheel，仅限已经获得访问权限的构建者。用户发行附件仅选取通过验收的 DMG 及校验信息。

解开构建材料后，在 Apple Silicon Mac 上运行 `sh mac_build.sh "$HOME/sciauto-v1-build"`。目标目录必须尚未存在。脚本先核对随附文件的 SHA-256，再在本地读取 Git bundle。需要现成的 Git、Python 3.11+、PyYAML、Docker Desktop（ARM64 Linux 引擎）和系统的 hdiutil。安装依赖或使用新构建服务前，由负责人确认。四个系统运行环境的首次构建需要访问基础镜像、Debian 软件源、Python 包及固定摘要的排版运行程序；这些连接应在获准的构建窗口进行。

`dist/` 下的 DMG 由系统 hdiutil 生成和校验。设定已有的 `SCIAUTO_SIGNING_IDENTITY` 可在生成磁盘映像前为应用签名。需要向 Apple 提交公证时先确认账号和上传权限，用已批准的钥匙串配置进行公证与装订，重新验证并冻结最终字节。未签名内测包必须明确记录系统提示。

在原生干净用户环境，从 Finder 将应用拖入 Applications 并首次打开；打开试验工程、重启、从排版角色取回两页 PDF、检查四角色架构与摘要、工作台无 Docker socket、停用与重新安装后工程保留。保留系统版本、签名/公证实际状态与最终下载文件 SHA-256。全部步骤完成后才能将 macOS 从“待原生验收”改为“已支持”。
