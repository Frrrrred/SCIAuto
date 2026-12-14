# SCIAuto 原壳本机版的使用范围

这份本机发行使用从 Windows x64 ClawsGO Science 1.1.5 安装包恢复的界面代码、样式、字体、图标、PDF 资源和图片，以及为离线模板库取回的 16 张 WebP。恢复、格式化、改名或接入本机后端的文件继续保留原有权利。用户决定将含恢复原壳的完整版本限于本机使用，暂缓公开发行。

产品根目录的 MIT LICENSE 适用于 SCIAuto 自有代码。第三方文件以各自的许可声明为准。安装版在 site/file-icons/LICENSES.txt、site/pdfjs/cmaps、site/pdfjs/iccs、site/pdfjs/standard_fonts 和 site/pdfjs/wasm 保留原包随附声明。[逐文件清单](renderer-inventory.json)记录了原件、可读副本、组装输入及模板图的下载来源。对同一生成函数产出的多个文件，清单给出该函数读取的整组输入。

在已安装 Python 和 ego 的宿主上，双击 SCIAuto.cmd 打开工作台。导出使用 `SCIAuto.cmd export-skill <codex|claude|deepseek> <工程ID> <技能目录名> <新目录>`。工程 ID 可从工作台地址的 /project/ 后读取。命令默认读取当前安装绑定的工程库，仅在指定的新目录内生成宿主文件。安装包的 release 目录包含这份使用说明。
