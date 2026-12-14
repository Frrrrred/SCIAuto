"""Clean-Room MIT `AutoresearchRunner` (`workbench/autoresearch_runner.py`).

Executable engine backing `sciauto-autoresearch-ledger` (inspired by Karpathy autoresearch + Scientify):
1. Enforces explicit `baseline` lock before accepting `proposed` candidate trials.
2. Extracts quantitative objective metrics from stdout/JSON logs deterministically.
3. Snapshots tracked workspace files before a trial and **automatically reverts** scoped edits on disk
   whenever a proposed trial regresses (`status='reverted'`), while logging EVERY trial (`baseline_locked`,
   `kept`, `reverted`, `failed`) to host-protected `.sciauto/autoresearch.jsonl` and `CHANGELOG.md`!
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import math
from pathlib import Path
import re
import time

from sciauto import fs_atomic
from sciauto.json_codec import strict_loads
from workbench import agent_tools
from workbench.event_log import host_control_write_scope, record_host_file_digest


def _record_digest(dest, raw):
    record_host_file_digest(dest, hashlib.sha256(raw).hexdigest(), raw)


def _metric(value):
    if type(value) not in (int, float, str):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def extract_metric_value(stdout_text: str, metric_name: str) -> float | None:
    """Use the last report, including an invalid final result, regardless of log format."""
    name = str(metric_name or "").strip()
    if not name:
        return None
    pattern = re.compile(rf"(?<![\w.]){re.escape(name)}\s*[:=]\s*([^\s,;)\]]*)")
    for line in reversed(str(stdout_text or "").splitlines()):
        if line.lstrip().startswith("{"):
            try:
                obj = strict_loads(line)
            except ValueError:
                if name in line:
                    return None
                continue
            if isinstance(obj, dict) and name in obj:
                return _metric(obj[name]) if type(obj[name]) in (int, float) else None
        elif matches := pattern.findall(line):
            return _metric(matches[-1])
    return None


class AutoresearchRunner:
    def __init__(self, workspace_path: str | Path) -> None:
        self.root = Path(workspace_path).resolve()
        self.ctrl_dir = self.root / ".sciauto"
        self.ctrl_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.ctrl_dir / "autoresearch.jsonl"
        self.state_path = self.ctrl_dir / "autoresearch_state.json"

    def _read_state(self) -> dict:
        state = fs_atomic.read_json_state(self.state_path, lambda: {"baselines": {}, "best": {}})
        if not isinstance(state, dict) or not all(isinstance(state.get(k), dict) for k in ("baselines", "best")):
            raise ValueError("实验状态记录无效，已保留原文件")
        return state

    def _check_ledger_tail(self, state):
        # An interrupted append must not absorb the next trial or update its best score.
        if self.ledger_path.is_symlink():
            raise PermissionError("实验日志不能指向符号链接")
        try:
            stream = self.ledger_path.open("rb")
        except FileNotFoundError:
            size = 0
        else:
            with stream:
                size = stream.seek(0, 2)
                if size:
                    stream.seek(-1, 2)
                    if stream.read() != b"\n":
                        raise ValueError("实验日志末行未结束，请核查原文件后继续")
        if state.get("ledgerBytes", size) != size or (size and not state["baselines"]):
            raise ValueError("实验日志与评分记录不同步，请先核查上次实验")
        return size


    def _append_changelog(self, record: dict) -> None:
        ch_path = self.root / "CHANGELOG.md"
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        header = "# Autoresearch Scientific Trial Changelog\n\n| UTC | Trial | Role | Metric | Value | Status | Hypothesis |\n| :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n"
        existing = ch_path.read_bytes() if ch_path.is_file() else header.encode()
        if existing and not existing.endswith(b"\n"):
            existing += b"\n"
        row = (
            f"| `{now_iso}` | `{record['trialId']}` | `{record['role']}` | `{record['metricName']}` | "
            f"`{record['metricValue']}` | **{record['status']}** | {record.get('hypothesis') or '-'} |\n"
        )
        fs_atomic.atomic_write_bytes(ch_path, existing + row.encode("utf-8"))

    def snapshot_tracked_files(self, paths: list[str] | tuple[str, ...]) -> dict[str, bytes | None]:
        snap: dict[str, bytes | None] = {}
        for p in paths or ():
            target, rel = agent_tools.resolve_workspace_path(self.root, str(p))
            snap[rel] = target.read_bytes() if target.is_file() else None
        return snap

    def restore_snapshot(self, snapshot: dict[str, bytes | None]) -> list[str]:
        restored: list[str] = []
        for rel, raw in (snapshot or {}).items():
            target, norm_rel = agent_tools.resolve_workspace_path(self.root, rel)
            if raw is None:
                target.unlink(missing_ok=True)
            else:
                fs_atomic.atomic_write_bytes(target, raw)
            restored.append(norm_rel)
        return restored

    def record_trial(
        self, *, trial_id: str, role: str = "baseline", metric_name: str,
        higher_is_better: bool | None = None, stdout_text: str = "", metric_value: float | None = None,
        hypothesis: str = "", benchmark: str = "primary", tracked_paths: list[str] | tuple[str, ...] = (),
    ) -> dict:
        file_shas = {}
        for path in tracked_paths or ():
            target, rel = agent_tools.resolve_workspace_path(self.root, str(path))
            if target.is_file():
                with target.open("rb") as stream:
                    file_shas[rel] = hashlib.file_digest(stream, "sha256").hexdigest()
        return self._trial(trial_id, role, metric_name, higher_is_better, stdout_text, metric_value,
                           hypothesis, benchmark, file_shas=file_shas)

    def evaluate_and_settle_trial(
        self, *, trial_id: str, hypothesis: str, metric_name: str, higher_is_better: bool | None = None,
        stdout_text: str = "", metric_value: float | None = None,
        pre_snapshot: dict[str, bytes | None] | None = None, benchmark: str = "primary",
    ) -> dict:
        return self._trial(trial_id, "proposed", metric_name, higher_is_better, stdout_text, metric_value,
                           hypothesis, benchmark, pre_snapshot=pre_snapshot)

    def _trial(self, trial_id, role, name, higher, stdout, value, hypothesis, benchmark,
               *, file_shas=None, pre_snapshot=None):
        role = str(role).strip().lower()
        if role not in ("baseline", "proposed") or not str(trial_id).strip() or not str(name).strip():
            raise ValueError("请提供有效的实验标识、角色和指标名")
        if higher is not None and type(higher) is not bool:
            raise ValueError("指标方向必须为布尔值")
        value = _metric(value) if value is not None else extract_metric_value(stdout, name)
        if value is None and file_shas is not None:
            raise ValueError(f"未能解析有限的实验指标 {name}")
        benchmark = str(benchmark or "primary")
        with host_control_write_scope(self.state_path, self.ledger_path), fs_atomic.cross_process_lock(self.state_path):
            state = self._read_state()
            size = self._check_ledger_tail(state)
            best, baselines = state["best"], state["baselines"]
            before = None
            reverted = []
            if role == "baseline":
                higher = True if higher is None else higher
                baselines[name] = dict(trialId=trial_id, value=value, higherIsBetter=higher,
                                       fileShas=file_shas, benchmark=benchmark)
                status = "baseline_locked"
            else:
                baseline, current = baselines.get(name), best.get(name)
                if not isinstance(baseline, dict) or not isinstance(current, dict):
                    raise ValueError(f"尚未锁定指标 {name} 的基线")
                direction = baseline.get("higherIsBetter")
                before = _metric(current.get("value"))
                if type(direction) is not bool or before is None:
                    raise ValueError("实验基线记录不完整，请核对原文件")
                if (higher is not None and higher != direction) or baseline.get("benchmark", "primary") != benchmark:
                    raise ValueError("本次实验的指标方向或评测集与基线不符")
                higher = direction
                if value is not None and (value > before if higher else value < before):
                    status = "kept"
                elif pre_snapshot is not None:
                    reverted = self.restore_snapshot(pre_snapshot)
                    status = "reverted"
                else:
                    status = "regressed" if file_shas is not None else "failed"

            if status in ("baseline_locked", "kept"):
                best[name] = {"trialId": trial_id, "value": value}
            record = dict(ok=True, trialId=str(trial_id), role=role, benchmark=benchmark, metricName=name,
                          metricValue=value, higherIsBetter=higher, status=status,
                          hypothesis=str(hypothesis or ""), ts=round(time.time(), 3))
            if file_shas is not None:
                record["fileShas"] = file_shas
            else:
                record.update(bestBefore=before, revertedFiles=reverted)
            line = fs_atomic.locked_jsonl_append(self.ledger_path, record, on_written=_record_digest)
            state["ledgerBytes"] = size + len(line)
            fs_atomic.atomic_write_json(self.state_path, state, on_written=_record_digest)
            self._append_changelog(record)
            return record
