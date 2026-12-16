"""Classify host-bridge failures without forwarding filenames, credentials or replies."""
from __future__ import annotations

import errno
from pathlib import Path
import ssl
import stat
import time


MESSAGES = {
    "pair_pending": "宿主配对目录未就绪，请在宿主机启动工作台后重新检测。",
    "pair_permission": "工作台没有读取宿主配对信息的权限，请在安装助手中重新配置 Docker 环境。",
    "pair_invalid": "宿主配对文件无效，请在宿主机重新启动工作台并检测。",
    "pair_expired": "宿主配对已过期，请在宿主机重新启动工作台并检测。",
    "pair_untrusted": "宿主配对身份未通过验证，请核对宿主机并重新配对。",
    "host_unreachable": "无法连接宿主机桥接服务，请确认宿主机工作台已启动。",
    "host_error": "无法读取宿主机代理状态，请检查配对连接后重试。",
}
MOUNT_PROBLEMS = frozenset({"pair_pending", "pair_permission", "pair_invalid"})


def read_mount(folder):
    """Return a client or a safe, retryable reason for a configured mount."""
    from .host_pair import HostPair

    try:
        if not folder.is_absolute() or folder.is_symlink():
            return None, "pair_invalid"
        for path in (folder / "pair.json", folder / "host.pem"):
            # Path.is_file() can silently treat an access failure as a missing file.
            if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
                return None, "pair_invalid"
        return HostPair(folder), None
    except FileNotFoundError:
        return None, "pair_pending"
    except PermissionError:
        return None, "pair_permission"
    except (OSError, ValueError, KeyError, TypeError):
        return None, "pair_invalid"


def _permission_problem(exc, pair):
    if exc.errno in (errno.EACCES, errno.EPERM):
        return "pair_permission"
    expires = getattr(pair, "expires", None)
    return "pair_expired" if type(expires) is int and expires <= time.time() else "pair_untrusted"


def _transport_problem(exc, pair):
    if isinstance(exc, PermissionError):
        return _permission_problem(exc, pair)
    if isinstance(exc, ssl.SSLError):
        return "pair_untrusted"
    if isinstance(exc, FileNotFoundError) and Path(exc.filename or "").name in ("pair.json", "host.pem"):
        return "pair_pending"
    return "host_unreachable"


def bridge_problem(exc, pair):
    """The bridge may lose its mount, lease or listener after initial pairing."""
    if isinstance(exc, OSError):
        return _transport_problem(exc, pair)
    folder = getattr(pair, "_folder", None)
    if isinstance(exc, (ValueError, KeyError, TypeError)) and isinstance(folder, Path):
        # Separate malformed local pairing material from an unexpected reply.
        _, problem = read_mount(folder)
        if problem:
            return problem
    return "host_error"


def unavailable(code):
    gateway = {"localProxyStatus": code, "localProxyModels": [], "localProxyModelCount": 0}
    return {
        "hostGateway": gateway, "ccSwitch": gateway, "hostPairActive": False, "hostPairReadOnly": True,
        "hostPairPending": code in MOUNT_PROBLEMS, "hostPairProblem": code, "hostPairNotice": MESSAGES[code],
    }
