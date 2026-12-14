# SCIAuto 本地工作台

默认入口使用从本机 ClawsGO 1.1.5 恢复的首页、启动卡插图、侧栏、工程标题、会话滚动容器和深色主题，并将工程与会话接到 SCIAuto 的 SQLite 后端。[打开编辑工作区](SCIAuto.code-workspace) · [三步实测记录](../reports/v2/workbench-flow/README.md)

## 启动

可双击工程根目录的 [SCIAuto.cmd](../SCIAuto.cmd)，也可在本目录运行以下命令。启动器会在浏览器中打开当前用户的本机工作台，按 Ctrl+C 可以停止服务。

```powershell
npm run dev
```

已有 SCIAuto 工程可通过 `npm run dev -- --project "D:/科研/我的项目"` 加入侧栏。路径指向含 `.sciauto/project.sqlite3` 的已登记工程，可重复传入。首次使用也可以在侧栏选择“新建项目”，输入名称后创建本机工程。进入项目可新建会话，或点击已有会话读取历史。默认项目库存放在任务目录的 `work/sciauto-projects`，可用 `--library` 指定自己的库目录。

工作台使用随机本机端口和每次启动独有的窗口授权，默认浏览器是 ego。首页和工程页均可直接编辑任务。用输入框上方的控件选择工程和目录，在加号中选择附件、任务引用或命令，再选模型并发送。Windows 用户、工程授权代次和文件版本在发送时复核。完成后自动进入该工程的会话；刷新从 SQLite 读回历史。[首页编辑器实测](../reports/v2/home-editor/README.md) · [真实文本模型收发记录](../reports/v2/conversation-flow/README.md)

## 默认构建与原版对照

| 命令 | 作用 |
|---|---|
| `npm run build` | 从恢复工程组装本地工作台，输出含内容摘要的目录。 |
| `npm run dev` | 运行本地工作台和 SCIAuto 后端。 |
| `npm run dev:baseline` | 校验原包基线，在终端给出原版离线预览地址。原版首屏仍为 ClawsGO 登录页。 |
| `npm run verify` | 复核原包恢复的 3,468 个文件。 |
| `npm test` | 检查构建、原版预览、本机工程权限、会话存储、窗口授权和移除的路由。 |

默认构建移除了注册、登录、更新、充值和订阅页面及其调用。原版对照入口单独使用原始恢复目录。当前可使用原壳导航、跨工程搜索、个人任务、置顶和改名、可关闭与拖动的会话标签、九个研究案例和三份指南。实验室展示原包科研资源目录。图像模板可以检索、筛选、回填草稿；智能体对话框已有原版五个分栏。GPT 图像产出、完整模型菜单、流式消息、文件预览、智能体配置服务和受限 Worker 的网页操作分别验收。[逐页范围与状态](../reports/v2/restoration-review.md)

## 编辑位置

工作区第一项 `views/src` 是从原包恢复的可读代码。网页标题、原首页问候和启动卡文案、侧栏偏好键已经在这里修改。源文件 `assets/chat-CKT6hMyg.js` 提供原首页卡片、插图与布局，`assets/sidebar-dwq0w3K0.js` 提供原侧栏。`ui/presenters.in.js` 将相应展示函数接到本地组件，`ui/app.js` 绑定工程、会话和浏览器导航。`local_backend.py` 使用既有的 `Project`、`Lease` 和 `Jobs`。

`src/` 保留原包字节，`module-index.json` 记录模块静态引用。本机恢复出了 1,116 份 JavaScript、14 份 CSS 和一个可读 HTML 入口。厂商原始 TSX、依赖锁定文件与可再分发授权尚未取得。恢复副本和构建结果限于本机。[初次恢复记录](verification.json) · [原版实测截图](preview-login.png)

在另一份相同安装包上重建恢复目录，可按下列顺序执行。将变量设为相应本机路径。

```powershell
python -B renderer.py restore --asar $asar --workspace $project
node readable.mjs $prettierIndexMjs $project
node --experimental-vm-modules modules.mjs $project
python -B renderer.py verify --workspace $project
python -B local_server.py --workspace $project
```

本机使用 Python 标准库、Node.js 26 和已有的 Prettier 3.7.4。默认构建从本地恢复材料中选择用到的展示代码。厂商资源沿用各自原有权利声明。[厂商协议](https://clawsgo.cn/terms)

图像页的 16 张公开 WebP 另存于恢复工作区的 `offline-media/image-templates/`。在另一台机器复建时，按清单把每项的 `source` 下载到该目录，文件名为 `id.webp`，再运行本地构建。每次构建会重新核对图片的 SHA-256。其余模板可依标题和提示词检索。[缩略图来源及摘要](image-thumbnails.json)
