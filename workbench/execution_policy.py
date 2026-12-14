"""Host-owned admission and revocation for execution across local application processes."""
from contextlib import contextmanager
import os
import re
import subprocess
from uuid import uuid4

from .event_log import ensure_private_host_dir, get_workspace_guard_lock
from .identity import current_process, definitely_exited


def control_directory(root):
    from .provenance import workspace_vault_dir
    return ensure_private_host_dir(workspace_vault_dir(root) / "execution")


def directory(root):
    from .provenance import ProvenanceLedger
    control = control_directory(root)
    if os.name == "posix":
        abandoned = []
        for marker in control.glob("pending-*"):
            match = re.fullmatch(r"pending-[0-9a-f]{32}-([1-9][0-9]{0,9})-([1-9][0-9]{0,19})", marker.name)
            if match and definitely_exited(*map(int, match.groups())):
                abandoned.append(marker)
        if abandoned:
            with get_workspace_guard_lock(root):
                if any(marker.exists() for marker in abandoned):
                    ProvenanceLedger(root)
                    if (control / "retiring").exists():
                        retire(control)
                    for marker in abandoned:
                        marker.unlink(missing_ok=True)
    return control


def generation(control):
    # scandir propagates access errors. Failure to observe the gate denies execution.
    with os.scandir(control) as entries:
        if any(e.name.startswith(("pending-", "unconfirmed-")) or e.name == "retiring" for e in entries):
            raise PermissionError("工程盲法策略切换中，已阻断执行")
    try:
        value = (control / "generation").read_bytes()
    except FileNotFoundError:
        return b""
    if not re.fullmatch(rb"[0-9a-f]{32}", value):
        raise PermissionError("工程盲法执行策略版本无效")
    return value


def live_guard(control, expected, guard):
    def check():
        if generation(control) != expected:
            raise PermissionError("工程盲法策略已改变，已中止本次执行")
        guard()
    return check


def registration(control, identity):
    if not re.fullmatch(r"[0-9a-f]{64}", identity):
        raise ValueError("无效的 Notebook 容器身份")
    return control / ("kernel-" + identity)


def staged_registration(control, name, prefix="stage-"):
    if not re.fullmatch(r"sciauto-(?:py|nb|cmd|r)-[0-9a-f]{16}", name):
        raise ValueError("无效的短时执行器身份")
    return control / (prefix + name)


def retire(control):
    """Called under the workspace mutex. Leave failed entries and close admission for retry."""
    from .agent_tools import _assert_docker_container_gone, _kill_docker_container
    from .interactive_kernel import remove_container
    from .provenance import _atomic_fsync_write
    dirty = control / "retiring"
    _atomic_fsync_write(dirty, uuid4().hex.encode("ascii"))
    failures = []
    for entry in control.iterdir():
        kind, _, identity = entry.name.partition("-")
        try:
            if kind == "kernel":
                marker = registration(control, identity)
                remove_container(identity)
            elif kind in ("stage", "unconfirmed"):
                marker = staged_registration(control, identity, kind + "-")
                _kill_docker_container(identity)
                _assert_docker_container_gone(identity)
            else:
                continue
            marker.unlink(missing_ok=True)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
            failures.append(str(error))
    if failures:
        raise PermissionError("未确认全部工程执行器已退出 · " + " / ".join(failures))
    os.replace(dirty, control / "generation")


@contextmanager
def transition(root, validate=None):
    if validate is not None:
        validate()
    control = directory(root)
    nonce = uuid4().hex
    if os.name == "posix":
        pid, birth = current_process()
        nonce = f"{nonce}-{pid}-{birth}"
    pending = control / ("pending-" + nonce)
    # The Windows kernel removes this live intent on process death, including while
    # the writer is waiting for an in-flight cell to relinquish the workspace mutex.
    temporary = getattr(os, "O_TEMPORARY", 0)
    fd = os.open(pending, os.O_CREAT | os.O_EXCL | os.O_RDWR | temporary, 0o600)
    try:
        with get_workspace_guard_lock(root):
            validated = validate() if validate is not None else None
            retire(control)
            yield validated
    finally:
        os.close(fd)
        if not temporary:
            pending.unlink(missing_ok=True)
