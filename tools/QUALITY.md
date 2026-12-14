# 桌面软件的测试覆盖率和 CRAP 报告

在仓库根目录运行下列命令。默认测量 Python 和 JavaScript，也可以只取一种语言。

```sh
python -B tools/quality_report.py
python -B tools/quality_report.py --only python
python -B tools/quality_report.py --only javascript
```

每次运行都会在 `reports/quality/` 下新建一个以 UTC 时间命名的目录。也可以用 `--output` 指定一个尚不存在的目录。打开其中的 **index.html**，选择语言后输入模块名或函数名。表格按 CRAP 降序显示匹配结果中的前 100 项。完整记录保存在每种语言的 `functions.csv`，不合并重名函数。报告可以离线查看。

## 运行条件

- 使用项目测试所需的 Python 环境，确保 PATH 中已有支持 `--use-existing-coverage` 和 EDN 输出的 `crapper`。本地验证使用 Python 3.12 和 coverage.py 7.18.0。Python 测量优先读取与解释器匹配的 `artifacts/quality/py<主版本><次版本>/`，例如 `py312`，其次读取解释器自身环境。工具不会自动安装依赖。
- JavaScript 测量需要支持 `--test-coverage-include-all` 的 Node.js，本地验证使用 26.12.1。仅测 JavaScript 时无需 coverage.py。
- 在源码和测试都保持不变的工作树中运行。测试或报告生成失败时请查看相应目录的 `test.log`。只有本次所选语言均完成，才写入 `summary.json`。跳过项保留在日志中。不同机器的系统能力和可选渲染器会影响结果。

## 如何解读

- Python 运行 [固定的回归测试清单](quality_tests.txt)，并按 [覆盖率配置](quality.coveragerc) 统计 frontend、workbench、sciauto、docker、release 的生产模块，含无测试命中的文件和无初始化文件的包。测试文件和开发工具不计入分母。行覆盖率按可执行语句计算，分支单列。逐行报告 `python/html/index.html` 中 coverage.py 默认总百分比把语句和分支合并计算。子进程没有自动插桩，清单之外的测试也不计入。
- JavaScript 默认运行 `frontend/test_*.mjs`，统计前端 JS、MJS 和 CJS，排除测试和生成文件 modules.mjs、readable.mjs。V8 按物理行统计，包含空行和注释。重复加载按源文件合并命中行，未加载文件按零命中计。无法映射回文件的内存脚本可能少计。没有可靠分支数据时显示未采集。
- 函数 CRAP = 圈复杂度² × (1 − 覆盖比例)³ + 圈复杂度。crapper 优先使用函数内的 LCOV 分支命中比例，无分支数据时使用行命中比例。CSV 的 coverage 列为百分数。10 是本项目的排查参考值。拆分函数会改变分数和函数数量，应一并检查新辅助函数、覆盖情况及行为测试。两种语言的分数请分开比较。
- `lcov.info`、`crap.edn` 和 `crap.txt` 可用于复核。工具在临时目录中仅暂存当次测量的源文件和 `coverage/lcov.info`，避免其他运行的产物影响评分。Python 的 JSON 和 LCOV 文件清单、每个文件的行与分支计数以及总数必须一致。
- 每种语言的 `inputs.json` 保存采集前的 SHA-256。Python 检查配置中各源码目录下的 `.py`、测试清单和配置，JavaScript 检查 `frontend` 下的 JS、MJS 和 CJS。两者都包含测试源码和采集脚本。采集结束和生成总报告前会重新核对文件增删与内容变化。若提示文件改变，应在固定源码上重新运行。检查点之间改动后又恢复原样的内容无法通过这项核对发现。

覆盖率描述测试执行范围。它无法证明功能全部正确、性能达标或连续运行稳定。报告包含本地测试日志和源代码，分享前请审阅。
