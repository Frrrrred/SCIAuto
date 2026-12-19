# 本机工程冷备与恢复

适用于能运行 `python -m workbench.project_recovery` 的 SCIAuto 环境。仅支持当前账户独自拥有、已停机的本地工程。请先保存草稿，关闭应用和全部相关任务。快照包含明文数据，请使用只有你能访问的存储。

## 首次冷备

准备两个已有目录，用来分别保存快照和回执。回执应保存在由你独立控制的位置，最好与备份介质分开。程序会拒绝同目录混放、工程内部、快照内部和已有回执文件。不得使用网络共享、重定向路径或链接。

在 PowerShell 中，将示例路径替换为自己的本机路径。先检查源工程和编号，确认选对工程。

```powershell
$source = 'D:\Research\Study'
$snapshot = 'D:\Snapshots\Study-01'
$receipt = 'C:\TrustedReceipts\Study-01.json'
$info = python -m workbench.project_recovery inspect $source --offline | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $info.ok) { throw '请检查源工程和停机状态' }
$info.projectId
```

快照目录和回执文件均须使用新名称。备份后立即验证一次，`--against` 会额外检查当时的原工程与快照是否一致。

```powershell
python -m workbench.project_recovery backup $source $snapshot --project-id $info.projectId --offline --receipt $receipt
if ($LASTEXITCODE -ne 0) { throw '备份未完成，不要使用本次回执' }
python -m workbench.project_recovery verify $snapshot --receipt $receipt --against $source
if ($LASTEXITCODE -ne 0) { throw '请保留原工程并核查错误' }
```

回执记录格式版本、原工程编号和清单摘要，不包含工程文件内容。快照与回执分别发布，中断可能留下孤立回执。仅保留对应成功备份并已验证的回执作为恢复依据。失败后保留原件，检查错误并选用新的目标名称重试。

## 恢复到独立的新目录

关闭应用和相关任务。重新打开 PowerShell 时，请先设置上文的 `$snapshot` 和 `$receipt`。仅使用备份时独立保存的可信回执。即使原工程已更新或不可用，也可以单独核验快照。核对工程编号和目标位置后执行恢复。

```powershell
$target = 'D:\Research\Study-restored'
$checked = python -m workbench.project_recovery verify $snapshot --receipt $receipt | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $checked.ok) { throw '快照核验失败，请检查所选快照及回执' }
$checked.projectId
python -m workbench.project_recovery restore $snapshot $target --project-id $checked.projectId --offline --rebind --receipt $receipt
```

`--rebind` 明确同意为新工程分配新身份和授权代次。恢复期间会复核清单与文件，已有工程和快照均不覆盖。恢复完成后请检查返回的新工程编号和版本映射。

## 信任边界和旧备份

回执没有数字签名。若快照和回执一起被替换，单靠本地比对无法证明来源。请勿使用随未知备份附带的文件，也不要从待验证快照临时生成校验依据。回执丢失时，只有另存的可信原始摘要可以替代。

旧流程继续支持不指定 `--receipt` 的 `backup`。验证和恢复时可继续传入原先独立保存的 `--sha256`，与 `--receipt` 二选一。新旧流程使用相同的快照格式。
