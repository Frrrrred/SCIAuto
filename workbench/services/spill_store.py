"""Disk-backed Tool Output `SpillStore` (`workbench/services/spill_store.py`).

Prevents oversized tool outputs (>8,000 tokens / ~28,000 chars) from polluting live
conversation context (`TokenEconomizer` / `dsh-context` inline spill discipline):
- Saves the full verbatim UTF-8 payload to `.sciauto/spills/<job_id>/<call_id>.blob`
  inside `host_control_write_scope` with SHA-256 provenance.
- Returns a compact `SpillEnvelope` JSON with head/tail line previews and an exact
  `sciauto_read_file` / `sciauto_batch_read_slices` locator.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from sciauto import fs_atomic

DEFAULT_SPILL_MAX_TOKENS = 8000
_SAFE_SEG_RE = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")
_SPILL_REL_RE = re.compile(r"^\.sciauto/spills/([A-Za-z0-9_.-]{1,96})/([A-Za-z0-9_.-]{1,96})\.blob$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")


def estimate_tokens(text: str) -> int:
    s = str(text or "")
    if not s:
        return 0
    cjk = sum(m.end() - m.start() for m in _CJK_RE.finditer(s))
    other = max(0, len(s) - cjk)
    return int(round(cjk * 0.65 + other / 3.8))


def _sanitize_segment(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(raw or "").strip()).strip("._")[:80]
    return cleaned if cleaned and _SAFE_SEG_RE.fullmatch(cleaned) else fallback


def is_spill_rel_path(rel_posix: str) -> bool:
    norm = str(rel_posix or "").replace("\\", "/").lstrip("/")
    return bool(_SPILL_REL_RE.fullmatch(norm))


def read_spill_bytes(workspace_path: str | Path, rel_posix: str) -> bytes:
    from workbench.identity import is_reparse_or_link

    norm = str(rel_posix or "").replace("\\", "/").lstrip("/")
    if not is_spill_rel_path(norm):
        raise PermissionError(f"非法的分流输出路径: {rel_posix!r}")
    root = Path(workspace_path).resolve()
    spills_dir = root / ".sciauto" / "spills"
    target = (root / norm).resolve()
    if spills_dir not in target.parents or is_reparse_or_link(target) or not target.is_file():
        raise FileNotFoundError(f"未找到分流输出对象: {norm}")
    return target.read_bytes()


def _runtime_metadata(runtime, transport):
    from workbench.tools_pkg.execution_receipt import environment_summary
    facts = environment_summary(runtime, transport)
    text_fields = ("language", "callId", "image") if transport == "staged_docker" else ("language", "callId")
    for key in text_fields:
        value = runtime.get(key)
        if isinstance(value, str) and 0 < len(value) <= 320 and value.isprintable():
            facts[key] = value
    hashes = ("inputSha256", "launcherPathSha256", "launcherStamp") if transport == "host" else ("inputSha256",)
    for key in hashes:
        value = runtime.get(key)
        if isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value):
            facts[key] = value
    elapsed = runtime.get("elapsedMs")
    timeout = runtime.get("timeoutSec")
    if type(timeout) is int and 0 < timeout < 2**53:
        facts["timeoutSec"] = timeout
    if type(elapsed) is int and 0 <= elapsed < 2**53:
        facts["elapsedMs"] = elapsed
    return facts


def _compute_metadata(data):
    """Keep the fixed-size receipt in conversation history, including stderr-only failures."""
    runtime = data.get("runtime")
    if not isinstance(runtime, dict) or data.get("transport") not in ("host", "staged_docker", "project_rpc"):
        return {}
    meta = {key: data[key] for key in ("transport", "executor", "exitCode", "effectUnknown", "effectState")
            if isinstance(data.get(key), (bool, int, str)) and len(str(data[key])) <= 40}
    meta["runtime"] = _runtime_metadata(runtime, data["transport"])
    return meta


def maybe_spill_tool_output(
    workspace_path: str | Path | None,
    *,
    job_id: str,
    call_id: str,
    tool_name: str,
    content: str,
    max_tokens: int = DEFAULT_SPILL_MAX_TOKENS,
) -> str:
    """Intercept oversized tool outputs and persist full text to `.sciauto/spills/<job>/<call>.blob`."""
    if workspace_path is None or not isinstance(content, str) or not content:
        return content
    est_tokens = estimate_tokens(content)
    if est_tokens <= max(256, int(max_tokens)):
        return content

    # Extract primary text payload if JSON wrapper `{ok, stdout/content/...}` so line numbers match readable text
    is_err = False
    primary_body = content
    extra_meta: dict = {}
    if content.lstrip().startswith("{"):
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                is_err = parsed.get("ok") is False
                for body_key in ("stdout", "content", "output", "text"):
                    if isinstance(parsed.get(body_key), str) and len(parsed[body_key]) > len(content) // 2:
                        primary_body = parsed[body_key]
                        extra_meta = {k: v for k, v in parsed.items() if k != body_key and isinstance(v, (bool, int, float, str))}
                        break
                extra_meta.update(_compute_metadata(parsed))
        except ValueError:
            pass

    root = Path(workspace_path).resolve()
    job_seg = _sanitize_segment(job_id, "job")
    call_seg = _sanitize_segment(call_id, "call")
    rel_locator = f".sciauto/spills/{job_seg}/{call_seg}.blob"
    dest = root / rel_locator
    raw_bytes = primary_body.encode("utf-8", errors="replace")
    sha = hashlib.sha256(raw_bytes).hexdigest()

    from workbench.event_log import host_control_write_scope, record_host_file_digest

    with host_control_write_scope(dest):
        fs_atomic.atomic_write_bytes(dest, raw_bytes)
        record_host_file_digest(dest, sha, raw_bytes)

    lines = primary_body.splitlines()
    total_lines = len(lines)
    head_preview = "\n".join(f"{i + 1}: {lines[i][:220]}" for i in range(min(18, total_lines)))
    tail_start = max(18, total_lines - 10)
    tail_preview = (
        "\n".join(f"{i + 1}: {lines[i][:220]}" for i in range(tail_start, total_lines))
        if total_lines > 18
        else ""
    )
    envelope = {
        "ok": not is_err,
        **extra_meta,
        "spilled": True,
        "tool": str(tool_name or ""),
        "locator": rel_locator,
        "sha256": sha,
        "bytes": len(raw_bytes),
        "lineCount": total_lines,
        "estimatedTokens": est_tokens,
        "headPreview": head_preview,
        "tailPreview": tail_preview,
        "sliceHint": (
            f"完整输出共 {total_lines} 行（约 {est_tokens} tokens），已落盘至 `{rel_locator}`。"
            f"请调用 `sciauto_read_file(path='{rel_locator}', start_line=1, end_line=200)` 或 `sciauto_batch_read_slices` 按行号精读关键区段。"
        ),
    }
    return json.dumps(envelope, ensure_ascii=False)
