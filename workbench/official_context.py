"""Trim Codex's coding tools for a SCIAuto turn without changing the user's Codex setup.

The regular authenticated app-server remains the sole source of eligibility. The
second process is optional. It gets one live model definition and no extra rights.
Only catalog metadata can be reused, never user text, thread state or answers.
"""
from pathlib import Path
import json
import os
import subprocess
import tempfile
import threading
import time

from . import codex_stdio


_FLAGS = (
    "agents.enabled=false", "features.multi_agent_v2=false", "features.goals=false",
    "features.sleep_tool=false", "features.view_image=false", "skills.include_instructions=false",
    "features.code_mode=false", "features.code_mode_only=false", "tools.update_plan.enabled=false",
    "tools.experimental_request_user_input.enabled=false", "include_collaboration_mode_instructions=false",
)
_CACHE = {}
_LOCK = threading.Lock()


def _export(command, env, cwd):
    # Use the same provider, configuration and executable as the verified session.
    # A bundled/offline template can differ from the account's actual reasoning defaults.
    result = subprocess.run([command[0], "debug", "models", *command[3:]], env=env, cwd=cwd,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=4, check=True, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if len(result.stdout) > 16 << 20:
        return []
    data = json.loads(result.stdout)
    return data.get("models", []) if isinstance(data, dict) else []


def _definitions(key, command, env, cwd):
    if not _LOCK.acquire(timeout=1.5):
        return []
    try:
        saved = _CACHE.get(key)
        if saved and time.monotonic() < saved[0]:
            return saved[1]
        try:
            rows = _export(command, env, cwd)
        except (OSError, ValueError, subprocess.SubprocessError):
            rows = []
        if not isinstance(rows, list):
            return []
        _CACHE.clear()
        _CACHE[key] = (time.monotonic()+30, rows)
        return rows
    finally:
        _LOCK.release()


def _project(rows, slug):
    matches = [m for m in rows if isinstance(m,dict) and m.get("slug")==slug]
    if len(matches) != 1:
        return None
    row = matches[0]
    if row.get("visibility") != "list" or row.get("tool_mode") != "code_mode_only":
        return None
    # Suppress only Codex-native tool surfaces. SCIAuto's approved dynamic tools
    # are supplied unchanged at thread/start, including their parameter schemas.
    return dict(row, tool_mode="direct", shell_type="disabled", apply_patch_tool_type=None,
                experimental_supported_tools=[])


def _prepare(stack, command, env, key, slug):
    if not key or command[1:3] != ["app-server","--stdio"]:
        return None
    if os.environ.get("SCIAUTO_OFFICIAL_CONTEXT","auto") != "auto":
        return None
    folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="sciauto-capabilities-",ignore_cleanup_errors=True))
    item = _project(_definitions(key, command, env, folder), slug)
    if not item:
        return None
    path = Path(folder)/"model.json"
    path.write_text(json.dumps({"models":[item]}, allow_nan=False), encoding="utf-8")
    flags = (*_FLAGS, "model_catalog_json="+json.dumps(path.as_posix()))
    return command + [arg for flag in flags for arg in ("-c",flag)]


def _same_model(original, current):
    # In a one-model view isDefault may change. Even unknown new fields must agree.
    def capabilities(row):
        return {k:v for k,v in row.items() if k!="isDefault"}
    return current and capabilities(original) == capabilities(current)


def choose(stack, standard, runtime, original, read_model, url, deadline, cancelled):
    """Any compatibility fallback happens before thread creation and dispatch."""
    command, env, key = runtime
    now = time.monotonic()
    probe = min(deadline-10, now+9)
    if probe-now < 6 or cancelled():
        return standard
    try:
        args = _prepare(stack, command, env, key, original["model"])
        if args and not cancelled() and time.monotonic() < probe:
            candidate = stack.enter_context(codex_stdio.session(args, env, url, probe, cancelled))
            if _same_model(original, read_model(candidate,probe)):
                return candidate
    except codex_stdio.Unavailable as exc:
        if exc.status in ("route_mismatch", "login_required"):
            raise
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError):
        pass
    return standard
