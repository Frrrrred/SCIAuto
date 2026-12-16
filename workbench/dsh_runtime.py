"""Static DeepSeek Harness CLI visibility. Discovery never executes a CLI."""
import json
import os
from pathlib import Path
import re
import stat

from . import dsh_client

_NPM_BIN = ("node_modules", "@deepseek-ai", "dsh", "lib", "bin.js")
_MAX_MANIFEST = 65536
_VERSION = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9}){2}(?:-(?:alpha|beta|rc|next|dev|canary)\.?[0-9]{1,9})?")


def _manifest(path: Path):
    from .ecosystem_hub import _chain_safe_dir, is_reparse_point

    if not _chain_safe_dir(path.parent) or is_reparse_point(path):
        return None
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > _MAX_MANIFEST:
        return None
    with path.open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            return None
        data = stream.read(_MAX_MANIFEST + 1)
    return json.loads(data.decode("utf-8")) if len(data) <= _MAX_MANIFEST else None


def _version(entry: str):
    binary = Path(entry)
    if binary.parts[-len(_NPM_BIN):] != _NPM_BIN:
        return None
    try:
        record = _manifest(binary.parents[1] / "package.json")
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or record.get("name") != "@deepseek-ai/dsh":
        return None
    bins = record.get("bin")
    if not isinstance(bins, dict) or bins.get("dsh") not in ("lib/bin.js", "./lib/bin.js"):
        return None
    value = record.get("version")
    if isinstance(value, str) and _VERSION.fullmatch(value):
        return value
    return None


def _missing():
    if dsh_client.executable() or dsh_client._find("/".join(_NPM_BIN)):
        return "已发现 DSH 脚本，当前适配器未找到兼容的 Node 启动入口。"
    if any(dsh_client._find(name) for name in ("dsh.cmd", "dsh.ps1", "dsh.bat")):
        return "仅发现 DSH 包装脚本。SCIAuto 不通过包装脚本启动 DSH。"
    return "未找到兼容的 DSH 启动入口，仍可发现独立的技能和 MCP 配置。"


def _inspect():
    # The launcher searches PATH in order. Do not probe UNC shares or report a
    # later local candidate that the real launcher might not select.
    if any(folder.replace("\\", "/").startswith("//") for folder in os.get_exec_path()):
        return {"available": False, "notices": ["PATH 包含网络路径，已跳过 DSH 启动入口检查。"]}
    try:
        # Share the launcher's exact resolution rules without launching a process.
        entry = dsh_client._command()[-1]
    except ValueError:
        return {"available": False, "notices": [_missing()]}
    result = {"available": True, "notices": ["已找到 DSH 启动入口，未验证运行状态。"]}
    version = _version(entry)
    if version:
        result["version"] = version
    return result


def status(home: Path) -> dict:
    """An alternate discovery root must never consult the live host's PATH."""
    try:
        if home != Path.home():
            return {"available": False, "notices": []}
        return _inspect()
    except (OSError, ValueError, RuntimeError):
        return {"available": False, "notices": ["无法检查 DSH 启动入口。"]}
