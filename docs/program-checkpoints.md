# Python 和 R 程序内断点

给 `sciauto_run_python` 或 `sciauto_run_r` 指定稳定的 `checkpoint_id`，再用 `sci_run_batches` 运行长计算。每完成一批，SCIAuto 就保存计算状态和随机数状态。再次运行同一份脚本时，它会从下一批开始。未指定断点的脚本保持原来的运行方式。

## 在工作台里查看进度

下图是一个分成 12 批的 Python 示例。工作流的第一个节点还在执行，已经保存了 3 批。上方的节点完成数和下方的批次进度分别统计整个流程和当前脚本。

![工作流中已保存第 3 批，下一步仍在等待](product/batch-progress.png)

切换到「总控与自动化」后，可以继续查看该任务的进度。返回工作流无需重新提交。只有「已保存」的批次才能作为项目的恢复起点。

![总控页面中的第 4 批进度](product/batch-mission.png)

## 从哪一步继续

1. 首次运行选定名称，例如 `mc-47`。将所有影响结果的项目输入文件和被引用脚本放入 `checkpoint_inputs`，例如 `["seed.txt", "samples.csv"]`。工作流节点已声明的文件输入也会纳入校验。
2. 调用一次 `sci_run_batches(total, initial, step)`。参数依次为总批数、初始状态和单批计算函数。SCIAuto 将上批状态和从 1 开始的批号交给 `step(state, index)`，保存它返回的新状态。全部批次已经完成时，直接返回最后的状态。
3. 中断后，先确认原进程已停止并核对已写出的文件。回到原项目，使用相同的名称、语言、运行时版本、代码和输入重新运行。工具结果中的 `checkpoint.sequence` 是保存次数，`resumed` 表示启动时存在可用断点。计算百分比由脚本自身的迭代次数决定。
4. 通过工作流运行时，打开「总控与自动化 → 查看流程」核对节点。需要确认的操作由用户决定是否重新排队。每次启动都会执行批次函数外的代码，请避免在这些位置重复写文件或发出请求。

## 自动分批

以下两个独立示例都计算 100 万个随机数的均值。每个示例使用单独的断点名称。第 38 批中断时，如果第 37 批已保存，再次运行会从第 38 批继续。

```python
import random

random.seed(47)

def step(state, index):
    return state + sum(random.random() for _ in range(10000))

result = sci_run_batches(100, 0.0, step)
print(result / 1_000_000)
```

```r
set.seed(47)
step <- function(state, index) {
    state + sum(runif(10000))
}
result <- sci_run_batches(100L, 0, step)
print(result / 1000000)
```

**进度显示**反映最近一次保存的批数。暂存 Docker 在运行中仅发布核验过的计数，显示“暂存中”时，断点仍在容器工作目录内。容器停止并通过同步校验后，项目断点才会前进。进度达到总批数只说明批次计算已完成，脚本后续处理及节点最终结果仍需查看执行状态。

## 有限次自动续算

仅为**可安全重入的纯计算**启用。默认关闭。提交工作流节点时，`checkpoint_retries` 可请求 1 或 2 次重启。还需要用户在界面中明确授权该节点同样的次数。授权仅限本次运行，脚本参数、模型请求和旧断点都不会自行授予权限。

只有同时满足以下条件才会重启。

- 脚本使用 `sci_run_batches`，本次进程已新保存至少一批，且仍有未完成的批次。
- 脚本主动以退出码 75 结束，明确表示临时条件不满足，希望稍后续算。Python 可使用 `raise SystemExit(75)`，R 可使用 `quit(save="no", status=75L)`。请勿将普通异常统一转换为 75。
- 进程已结束，执行权限和输入校验仍有效，未收到错误诊断，项目文件检查未发现当前断点之外的变化。暂存容器还须完成断点同步。

重启仍从脚本开头执行，已保存的批次会自动跳过。若无法继续、没有新增进度、授权次数已用完，或出现普通计算错误、超时、取消、资源不足、权限错误，任务会停止。工具结果中的 `checkpoint.retryCount` 记录实际重启次数，`retryLimit` 记录本次获准次数，`retries` 列出每次触发续算时的退出码和批次位置。

文件检查不能识别所有外部副作用。涉及提交远端作业、调用付费服务、发送消息或追加数据库记录时，保留手动续算并先核对这些操作的结果。

## 已有循环如何显示进度

已有 `sci_load` 和 `sci_save` 的脚本可沿用原写法。若希望在新计算中显示已完成的工作量，调用 `sci_save(state, completed=37, total=100)`。两种语言都接受这两个可选参数。总数必须是固定的正整数，已完成数从 0 到总数之间单调递增或持平。省略两个参数时，只显示保存次数。自动分批和手动保存应分开使用。修改脚本或总批数时请使用新的断点名称。

### Python 手动保存示例

设 `checkpoint_id` 为 `python-mc-47`，示例没有输入文件，`checkpoint_inputs` 为 `[]`。

```python
import random

random.seed(47)
state = sci_load({"batch": 0, "sum": 0.0})
for batch in range(state["batch"], 100):
    state["sum"] += sum(random.random() for _ in range(10000))
    state["batch"] = batch + 1
    sci_save(state)
print(state["sum"] / 1_000_000)
```

保存可无损往返 JSON 的状态，例如字符串键的字典、列表和有限数值。工具同时保存 Python 全局 `random` 及已加载的 NumPy 全局 `np.random` 状态。独立的 `Generator`、优化器及模型参数需由脚本自行保存。不要在恢复后再次重置随机种子。

### R 手动保存示例

设 `checkpoint_id` 为 `r-mc-47`，`checkpoint_inputs` 为 `[]`。使用已配置的 R 计算环境。

```r
set.seed(47)
state <- sci_load(list(batch = 0L, total = 0))
while (state$batch < 100L) {
    state$total <- state$total + sum(runif(10000))
    state$batch <- state$batch + 1L
    sci_save(state)
}
print(state$total / 1000000)
```

R 保存可序列化的计算状态和 `.Random.seed`。请使用默认的 Inversion 正态随机数方法。Box-Muller 的隐藏缓存不能完整恢复。

## 保存边界

单个序列化状态包含随机状态，最多 32 MiB。文件保存在项目的 `.sciauto-progress/` 子目录里。不要手动编辑，也不要加载来源不明的项目断点。换用新名称可以独立重算，原断点仍保留。输入、代码或已校验的运行时版本变化，或者文件损坏时，先核对数据来源再决定是否重算。

如果项目根目录里有早期测试版的 `.sciauto-progress-*.bin`，首次恢复时会先校验，再复制到专用目录，原件保留。之后优先使用专用目录里的断点。

保存断点不包含外部请求、文件写入和数据库操作的事务。批次被中断时，最后一次成功保存之后的工作可能重做。请让输出按批次独立命名，并在程序中检查已完成的写入。容器运行中请保留项目数据卷，移除卷会同时移除其中的项目和断点。
