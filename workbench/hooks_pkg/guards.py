"""ECC GateGuard (`ReadBeforeWriteGuard`), `QualityConfigTamperGuard`, and Karpathy `DiffSurgicalAnalyzer`."""
from __future__ import annotations

from collections import OrderedDict
import ast
import os
from pathlib import Path
from threading import RLock

PROTECTED_QUALITY_CONFIGS = frozenset(
    {
        "pyproject.toml",
        "pytest.ini",
        "setup.cfg",
        "tox.ini",
        "ruff.toml",
        ".ruff.toml",
        ".flake8",
        ".pylintrc",
        "mypy.ini",
        ".eslintrc",
        ".eslintrc.js",
        ".eslintrc.json",
        "eslint.config.js",
        "eslint.config.mjs",
        "lint_sciauto_arch.py",
    }
)

_EXEMPT_WRITE_BASENAMES = frozenset({"process.md", "handoff.md", "memory.md", "changelog.md"})

_READ_LOCK = RLock()
_SESSION_READ_PATHS: OrderedDict[tuple[str, str], set[str]] = OrderedDict()


def _scope_key(workspace_path: str | Path | None, chat_id: str | None) -> tuple[str, str] | None:
    if workspace_path is None:
        return None
    ws_norm = os.path.normcase(str(Path(workspace_path).resolve()))
    cid = str(chat_id or "default").strip() or "default"
    return (ws_norm, cid)


def _norm_rel(rel_posix: str) -> str:
    return str(rel_posix or "").replace("\\", "/").strip("/")


def record_workspace_read(workspace_path: str | Path | None, chat_id: str | None, rel_posix: str) -> None:
    key = _scope_key(workspace_path, chat_id)
    rel = _norm_rel(rel_posix)
    if key is None or not rel:
        return
    with _READ_LOCK:
        bucket = _SESSION_READ_PATHS.get(key)
        if bucket is None:
            bucket = set()
            _SESSION_READ_PATHS[key] = bucket
            while len(_SESSION_READ_PATHS) > 512:
                _SESSION_READ_PATHS.popitem(last=False)
        else:
            _SESSION_READ_PATHS.move_to_end(key)
        bucket.add(rel.casefold() if os.name == "nt" else rel)


def has_workspace_read(workspace_path: str | Path | None, chat_id: str | None, rel_posix: str) -> bool:
    key = _scope_key(workspace_path, chat_id)
    rel = _norm_rel(rel_posix)
    if key is None or not rel:
        return True
    target = rel.casefold() if os.name == "nt" else rel
    with _READ_LOCK:
        bucket = _SESSION_READ_PATHS.get(key)
        return bool(bucket and target in bucket)


def check_quality_config_tamper(
    workspace_path: str | Path | None,
    rel_posix: str,
    *,
    from_model_turn: bool = False,
    has_approved_ticket: bool = False,
    named_targets: tuple[str, ...] = (),
) -> dict | None:
    """Prevent autonomous coding/autoresearch turns from weakening linter/test configurations without consent."""
    if not from_model_turn or has_approved_ticket or workspace_path is None:
        return None
    clean_rel = _norm_rel(rel_posix)
    base = Path(clean_rel).name.lower()
    if base not in PROTECTED_QUALITY_CONFIGS:
        return None
    if any(_norm_rel(nt).lower() in (clean_rel.lower(), base) for nt in (named_targets or ())):
        return None
    return {
        "ok": False,
        "blockedByHook": "quality_config_protected",
        "error": (
            f"确定性工程门禁拦截（quality_config_protected）：禁止智能体在未获人工点名授权时修改质量/测试门禁配置 `{clean_rel}`，"
            "严禁通过放宽测试或校验规则来掩盖缺陷。"
        ),
    }


def check_read_before_write(
    workspace_path: str | Path | None,
    chat_id: str | None,
    rel_posix: str,
    *,
    enforce: bool = False,
    has_approved_ticket: bool = False,
    overwrite_unread: bool = False,
) -> dict | None:
    """ECC GateGuard fact-forcing: block blind `sciauto_write_file` overwrite on existing non-empty unread files."""
    if not enforce or has_approved_ticket or overwrite_unread or workspace_path is None:
        return None
    clean_rel = _norm_rel(rel_posix)
    if not clean_rel or Path(clean_rel).name.lower() in _EXEMPT_WRITE_BASENAMES:
        return None
    target = Path(workspace_path).resolve() / clean_rel
    try:
        if not target.is_file() or target.stat().st_size == 0:
            return None
    except OSError:
        return None
    if has_workspace_read(workspace_path, chat_id, clean_rel):
        return None
    return {
        "ok": False,
        "blockedByHook": "read_before_write_required",
        "error": (
            f"确定性先读后写门禁拦截（read_before_write_required）：文件 `{clean_rel}` 已存在且非空，"
            "当前会话尚未读取其内容。请先调用 `sciauto_read_file` 或 `sciauto_batch_read_slices` 核实现有逻辑后再修改，或使用 `sciauto_edit_file` 外科手术式替换。"
        ),
    }


def _imported_bindings_and_used_names(code: str) -> tuple[set[str], set[str]] | None:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    imported: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name != "__future__":
                    imported.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue
            for alias in node.names:
                if alias.name != "*":
                    imported.add(alias.asname or alias.name)
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            used.add(node.id)
    # Check `__all__` exports so facade modules aren't false-flagged
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "__all__":
                    for elt in ast.walk(node.value):
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            used.add(elt.value)
    return imported, used


def analyze_python_surgical_diff(rel_posix: str, before_text: str, after_text: str) -> list[dict]:
    """Karpathy Surgical-Changes AST analyzer: detect newly added unused imports introduced by the patch."""
    if not str(rel_posix or "").lower().endswith(".py") or Path(rel_posix).name == "__init__.py":
        return []
    after_parsed = _imported_bindings_and_used_names(after_text)
    if after_parsed is None:
        return []
    after_imp, after_used = after_parsed
    before_parsed = _imported_bindings_and_used_names(before_text) if before_text.strip() else (set(), set())
    before_imp = before_parsed[0] if before_parsed else set()

    newly_unused = sorted((after_imp - after_used) - before_imp)
    if not newly_unused:
        return []
    return [
        {
            "guard": "surgical_unused_imports",
            "severity": "warning",
            "path": rel_posix,
            "unusedImports": newly_unused,
            "message": f"外科手术式改动提示：`{rel_posix}` 新增了未使用的导入符号 `{', '.join(newly_unused[:6])}`，建议顺手清理保持极简。",
        }
    ]
