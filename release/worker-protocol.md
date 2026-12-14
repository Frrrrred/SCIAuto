# SCIAuto Worker 协议 v1

本协议描述本地工程授权与受限 Worker 之间的版本读取操作。v2 保留后端协议，原应用前端的接入待验收。

## 从工程会话到子进程

工程调用方在工程的 SQLite 写事务和会话锁内检查成员 SID、角色及授权代次。父进程打开冻结卷上的固定成员，使用每次请求专有的句柄和 16 字节随机请求编号启动已核验的 broker。Windows 的继承清单限定该文件和标准流。broker 用受限令牌、Low 完整性和单进程 Job 挂起创建 Worker，把只读来源、专用输出和诊断流交给子进程。

| 方向 | 记录 | 含义 |
|---|---|---|
| broker → 父进程 | `READY <id> <worker-pid> <worker-birth> <broker-pid> <broker-birth>` | 原 Worker 已挂起。两个创建时间均为十进制 Windows FILETIME。父进程核对两个进程代，并持有原 Worker 的同步句柄。 |
| 父进程 → broker | ASCII `G`，单字节 | 工程再次验权后允许一次恢复。授权前关闭输入会取消挂起的 Worker。 |
| broker → 父进程 | `RESUMED <id>` | FIPS 查询已通过，Windows 已确认第一次恢复。工程授权事务持有至父进程收到该行，撤权事务在这一交接之前或之后提交。 |
| Worker → broker → 父进程 | `SOURCE <volume-serial> <file-id> <bytes> <sha256>`，随后一行版本字符串 | Worker 从继承的文件句柄检查卷标志、UDF、光盘类型、固定成员路径、大小及编入 Native 的 SHA-256，再通过隔离 CPython 执行同一缓冲区。父进程将结果与原文件对象逐项比对。 |
| broker → 父进程 | `CLOSED <id> <worker-pid> <exit>` | broker 已等待原 Worker，读回 Job 活动数为零，确认专用结果管道 EOF 并释放其持有的句柄。正常读取返回 0，挂起取消返回 17。父进程另行等待原进程句柄，排空双流并关闭句柄。 |

接收方按 ASCII 解析状态行，接受 LF、CRLF。启动和恢复确认行上限为 256 字节。业务输出限于版本行与来源行。Worker 内存上限为 128 MiB，用户态 CPU 上限为 5 秒，broker 对已处理控制命令的子进程等待上限为 8 秒。父进程交付结果前再次验证同一会话。重授生成新的代次。

## 构建与验收边界

用 `worker/build.py --help` 查看本机 x64 CPython 3.12、MSVC 和 Windows SDK 的构建参数。后端集成通过 `projected_entry.frozen_backend` 持有经验证的只读来源，再由 `workbench.frozen_worker.read_version` 在有效的工程会话内分派操作。

v1 的完整 Worker 回执、当时的入口和离线来源封存在[历史取证包](../evidence/v1/protocol-source.zip)。新前端需要独立验证从原界面经工程授权到 Worker 的调用。旧私有 ABI 的字段和字节互通情况仍待核实。
