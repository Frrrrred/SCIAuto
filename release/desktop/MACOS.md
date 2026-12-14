# 在 Apple Silicon Mac 上使用 SCIAuto

适用于 M 系列芯片。构建目标为 macOS 13 及以上，自动安装测试运行在 macOS 15 的 ARM64 机器上。Intel Mac 尚未适配。

## 安装与首次使用

1. 打开 [macOS 构建记录](https://github.com/Frrrrred/SCIAuto/actions/workflows/macos-desktop.yml?query=branch%3Amain)，选择主分支最近一次通过的任务。在 Artifacts 中下载 `SCIAuto-macOS-arm64-…` 并解压。下载需要登录 GitHub，构建产物保留 30 天。
2. 在解压目录打开终端，运行 `shasum -a 256 -c SHA256SUMS`。确认 DMG 的校验结果为 `OK`。
3. 双击 DMG，把 **SCIAuto** 拖入 **应用程序**，推出磁盘映像，再从「应用程序」打开。请勿直接从挂载的磁盘映像运行。
4. 第一次启动会在用户目录创建专用 Python 环境，随后打开工作台。应用自带 ARM64 Python，无需预装 Python、Homebrew 或 Docker。选择联网模型或外部检索时仍需要网络。

这是供测试的构建，只带本地完整性签名，未经 Apple Developer ID 签名和公证。macOS 可能阻止从互联网下载的应用启动。请确认来源和校验结果，遵循所在机构的安全要求。参见 [Apple 的应用安全说明](https://support.apple.com/zh-cn/102445)。

## 继续工作

- **查看环境**　按 ⌘, 打开「环境管理」。从 R、Docker 或排版工具卡片进入相应的下载页，安装完成后返回工作台复检。Apple Silicon 请优先选择 arm64 或 universal 安装包。
- **安装 Typst**　使用默认本机环境时，在「LaTeX / Typst 编译器」卡片中展开「在工作台环境中补充 Typst」，复制命令到「终端」执行。它只会给工作台的专用环境安装 pip 和 Typst。安装完成后回到工作台查看结果。
- **连接模型**　如已使用 CC Switch，在 CC Switch 中开启本地代理。进入「设置 → 模型服务 · 套餐」检测并同步，选择可用模型。应用不会替你下载 CC Switch 或启用付费渠道。
- **切换计算环境**　在「SCIAuto → 切换运行方式」选择本机 Python 或 Docker，按需选择论文、科学计算和排版服务。Docker 模式需要本机 Docker Desktop 及运行中的 Linux ARM64 引擎。首次构建会联网。请先保存并等待任务结束，切换时会停止当前服务。本机项目和容器数据卷分开保存。
- **保留运行中的任务**　关闭窗口后可通过菜单栏或程序坞重新打开。要完全退出，选择「停止服务并退出」。
- **升级**　先备份项目和配置，停止服务，再用新应用替换「应用程序」中的旧副本。默认本机项目位于 `~/Library/Application Support/SCIAuto/projects`。移除应用后该目录仍保留。
- **排查启动失败**　点击「查看启动记录」，或在菜单中打开本机数据目录，查看 `startup.log` 和 `workbench.log`。分享诊断时请隐去个人路径和连接信息。

## 从公开源码构建

在已提交改动的干净 Apple Silicon 检出目录中，使用 Python 3.12、Git、Xcode 命令行工具及系统的 `hdiutil` 和 `iconutil`。构建会下载 Python 构建依赖、校验锁定的桌面工具和 [Astral 独立 CPython](https://github.com/astral-sh/python-build-standalone/releases/tag/20261211)，并保留运行时许可文件。目标目录应为尚不存在的新路径。

```sh
out="$HOME/SCIAuto-build-$(git rev-parse --short HEAD)"
sh release/desktop/mac_build.sh "$out"
python3 -B -m release.tests.mac_install "$out/dist" "$(git rev-parse HEAD)"
```

脚本使用当前 Git 提交的源码快照。验收会挂载镜像、复制到隔离的 Applications 目录、卸载镜像，运行 AppKit 和 WebKit，检查项目接口与内置解释器，再创建项目和会话，换到另一份应用副本、重装并读取项目。验收结果见 `dist/macOS-test.json`。

在 GitHub Actions 中手动运行此工作流，或在推送到指定构建分支的最后一条提交信息中加入 `[mac-tools]`，可追加科研工具验收。仅在临时 Mac 上安装 R、BasicTeX 和 Python Typst，复检工作台环境，将 R 回归结果分别用 XeLaTeX 和 Typst 排版，再读回两份 PDF。产物包括 `science-test.json`、示例 PDF 及工作台截图。这三种工具需要按需另装。本机 Rscript 样例测试与智能体的隔离执行环境相互独立，智能体的 R 任务仍需计算容器。

测试不模拟 Apple 对互联网下载的隔离策略，也不验证第三方账户、在线付费模型或 Docker Desktop 的实际虚拟化环境。

## Apple Silicon preview

SCIAuto targets macOS 13 or newer on Apple Silicon. The automated install check runs on macOS 15. Intel Macs are currently unsupported.

1. Sign in to GitHub and open the [latest successful Mac build on main](https://github.com/Frrrrred/SCIAuto/actions/workflows/macos-desktop.yml?query=branch%3Amain+is%3Asuccess). Download the `SCIAuto-macOS-arm64-…` artifact and unzip it. Artifacts expire after 30 days.
2. From the extracted folder, run `shasum -a 256 -c SHA256SUMS` and check for `OK`. The preview uses an ad hoc signature and has no Apple Developer ID signature or notarization. macOS may prevent it from opening. Follow [Apple’s security guidance](https://support.apple.com/en-us/102445).
3. Open the DMG, drag SCIAuto into Applications, eject the image and launch SCIAuto from Applications. Python is included. Local setup works without Homebrew or Docker.
4. Press ⌘, to open Environment. Install optional research tools as needed and run the checks again. Closing the window keeps local tasks running. Use the app menu to stop the service and quit before replacing the app. Back up local projects in `~/Library/Application Support/SCIAuto/projects` before upgrading.
