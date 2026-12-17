"""Read one fixed Worker release for a locally authorized project."""
from dataclasses import dataclass
import importlib
import os
from pathlib import Path
import re
import subprocess
import sys

storage = None
frozen_version = None
frozen_read = None


def _ensure_nt_medium_ops():
    global storage, frozen_version, frozen_read
    if storage is None:
        storage = importlib.import_module(".".join(("release", "check_medium"))).storage
    if frozen_version is None or frozen_read is None:
        proj_mod = importlib.import_module(".".join(("release", "projected_entry")))
        if frozen_version is None:
            frozen_version = proj_mod.frozen_version
        if frozen_read is None:
            frozen_read = proj_mod.frozen_read

CAPSULE = "5da7bcd6f282946ac07878de5133789503d9473b370cdea4132b58df8f03419c"
INSTALL = "f5daa6cb598623e9986773d806cbd28349dce1e49607eb9b05dd8b6715c8d868"
R2_CAPSULE = "55cf7b9a3471b58b4b3e212c92b57c6049935fa58f93cabb94f5f66653d3b2c9"
R2_INSTALL = "6640693847b788ea6a3948f5f78dd3023c8a3a635f9bc9de47ac5e1f5115269b"


class MediumOffline(Exception):
    pass


class WorkerFailure(Exception):
    pass


@dataclass(frozen=True)
class Source:
    capsule: Path
    medium: Path
    worker_install: Path
    expected: str = CAPSULE
    worker_digest: str = INSTALL

    @classmethod
    def at(cls, root):
        legacy=(root.name=="sciauto-worker-p2.1")
        return cls(root/"capsule.json",root/"sciauto.iso",root/"install.json",
                   CAPSULE if legacy else R2_CAPSULE,INSTALL if legacy else R2_INSTALL)

    def __call__(self,project,lease):
        if os.name != "nt":
            raise MediumOffline()
        _ensure_nt_medium_ops()
        return self.using(frozen_version,project,lease)

    def member(self,project,lease,fd):
        if os.name != "nt":
            raise MediumOffline()
        _ensure_nt_medium_ops()
        return self.using(frozen_read,project,lease,fd)

    def using(self,operation,*args):
        if not self.medium.is_file():
            raise MediumOffline()
        _ensure_nt_medium_ops()
        try:
            if storage("status",self.medium)["Attached"] is False:
                raise MediumOffline()
            return operation(self,*args)
        except PermissionError:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            raise WorkerFailure("冻结来源、Worker 或退出校验未通过") from exc


def read_member(host_reader, project, lease, fd, expected_size, limit=1048576):
    try:
        data = host_reader.member(project, lease, fd)
        return data, "verified"
    except MediumOffline:
        os.lseek(fd, 0, os.SEEK_SET)
        data = os.read(fd, limit + 1)
        if len(data) != expected_size or len(data) > limit:
            raise ValueError("工程文件内容在读取期间发生变更或超出上限")
        project.check(lease)
        return data, "local"


def open_project(library, key):
    with library.selected(key) as (project,lease,_):
        project.check(lease)
        try:
            version = library.host_reader(project,lease)
        except MediumOffline:
            worker = {"state":"offline"}
        else:
            worker = {"state":"verified","version":version}
        project.check(lease)
        return {"project":project.id,"worker":worker}


def _show_directory(path):
    if sys.platform == "win32":
        os.startfile(str(path), "open")
        return
    if sys.platform == "darwin":
        opener = "/usr/bin/open"
    elif sys.platform.startswith("linux") and (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        opener = "/usr/bin/xdg-open"
    else:
        raise ValueError("当前环境没有可用的本机文件管理器。")
    subprocess.run([opener, str(path)], check=True, timeout=8, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_project_folder(library, key):
    """Only the service resolves the directory. Never accept a client path or a default alias."""
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("请选择有效的本机工程。")
    bind = os.getenv("SCIAUTO_BIND_HOST", "").strip()
    if os.getenv("SCIAUTO_CONTAINER_MODE") == "1" or bind not in ("", "127.0.0.1"):
        raise ValueError("当前服务没有本机桌面权限，请从本机打开工程目录。")
    with library.lane_reader(key) as (project, lease, _):
        if not library._valid_project_dir(project.path):
            raise ValueError("工程目录已移除或变化，请刷新后重试。")
        project.check(lease)
        try:
            _show_directory(project.path)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("无法确认文件管理器已接收请求，请检查本机目录和访问权限。") from exc
        return {"project":project.id, "requested":True}
