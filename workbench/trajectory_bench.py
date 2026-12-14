"""Scoped historical edit cases with offline reference and negative-control execution."""
from __future__ import annotations

from pathlib import Path



def build_verified_trajectory_case(
    workspace_path: str | Path,
    *,
    case_id: str,
    prompt: str,
    initial_files: dict[str, str],
    oracle_files: dict[str, str],
    verifier_code: str,
    base_image=None, wrong_files=None, decision=None,
) -> dict:
    from . import benchmark_runtime
    if base_image is not None and base_image!=benchmark_runtime.research_engine.role_image("science_notebook"):
        raise ValueError("评测使用工程配置的本地科学计算镜像")
    return benchmark_runtime.export(workspace_path,case_id,prompt,initial_files,oracle_files,verifier_code,wrong_files,decision)


def _step_failed(step: dict) -> bool:
    import json

    res = step.get("result")
    if isinstance(res, str):
        try:
            res = json.loads(res)
        except ValueError:
            return bool(step.get("is_error"))
    return bool(step.get("is_error")) or (isinstance(res, dict) and (res.get("ok") is False or res.get("exitCode") not in (None, 0)))


def mine_failure_episodes(workspace_path, *, limit=20, ctx=None):
    """Never infer permission or visible input from workspace membership alone."""
    from . import edit_decisions
    if ctx is None or Path(ctx.project_path).resolve()!=Path(workspace_path).resolve():return []
    return [row["decision"] for row in edit_decisions.episodes(ctx)][:limit]


def slice_episode_files(workspace_path, episode, *, ctx=None):
    from . import edit_decisions
    if ctx is not None and Path(ctx.project_path).resolve()==Path(workspace_path).resolve():
        for row in edit_decisions.episodes(ctx):
            if row["episode"]==episode.get("episode"):
                return dict(row,ok=True)
    return {"ok":False,"reason":"历史记录缺少当前授权可回读的决策时点快照"}
