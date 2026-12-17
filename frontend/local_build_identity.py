"""Build evidence for this server only. Never invoke a CLI or read a private setup profile."""
import hashlib
import os
from pathlib import Path
import re
import sys

import renderer


def component(key, label, source, version, detail, status="unknown"):
    return dict(id=key, label=label, source=source, version=version, detail=detail, status=status)


def _version(value):
    return value if isinstance(value, str) and re.fullmatch(r"[0-9][\w.+-]{0,62}", value, re.ASCII) else None


def _release(value):
    # Assembly versions have a fourth revision field. Do not compare desktop and wheel build hashes.
    return value.removesuffix(".0") if value.count(".") == 3 else value


def _version_row(key, label, source, version, expected, note):
    if not _version(version):
        return component(key, label, source, None, "未取得可比的运行版本。")
    if _release(version) != _release(expected):
        return component(key, label, source, version, "与服务产品版本不同，请核对升级记录。", "warning")
    return component(key, label, source, version, note, "ok")


def installed_version(path):
    from importlib import metadata
    try:
        dist = metadata.distribution("sciauto")
        if Path(dist.locate_file("frontend/local_server.py")).samefile(path):
            return _version(dist.version)
    except (metadata.PackageNotFoundError, OSError, ValueError, TypeError):
        pass
    return None


def _proxy():
    # Do not return host names, credentials, exception text, or bypass lists.
    present = any(os.environ.get(k) or os.environ.get(k.lower()) for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"))
    raw = os.environ.get("no_proxy", os.environ.get("NO_PROXY", ""))
    exclusions = {v.strip().lower() for v in raw.split(",")}
    if not present:
        text, status = "未检测到进程代理变量，系统代理和 TUN 未检查。", "unknown"
    elif "*" in exclusions or {"127.0.0.1", "localhost"} <= exclusions:
        text, status = "已声明本机地址例外，未探测代理服务。", "ok"
    else:
        text, status = "未确认本机地址例外。请核对 NO_PROXY，原始 TCP 需另行检查。", "warning"
    return component("proxy", "代理", "服务进程环境", None, text, status)


def _science():
    from importlib.util import find_spec
    try:
        present = find_spec("numpy") is not None
    except (ValueError, ImportError, OSError):
        present = False
    text = "可定位 NumPy，未执行解码。" if present else "未定位到 NumPy。核对科研执行环境及桥接解释器。"
    return component("science", "科研依赖", "当前解释器", None, text, "unknown" if present else "warning")


def _container(version):
    if os.environ.get("SCIAUTO_CONTAINER_MODE") != "1":
        return component("container", "工作台容器", "运行模式", None, "服务未声明容器模式。")
    return _version_row("container", "工作台容器", "镜像构建声明",
                        os.environ.get("SCIAUTO_IMAGE_VERSION"), version, "仅核对版本声明，未访问 Docker。")


def _hash(path):
    try:
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        return None


class Identity:
    def __init__(self, server):
        self.path = Path(__file__).with_name("local_server.py")
        self.start_hash = _hash(self.path)
        options = getattr(server.RequestHandlerClass, "keywords", {}) or {}
        files = options.get("files") or {}
        assets = {k: v for k,v in files.items() if k != "index.html"}
        self.bundle = renderer.tree_id(assets) if "assets/sciauto-open-app.js" in assets else None
        self.wheel = installed_version(self.path)

    def _service(self, version):
        current = _hash(self.path)
        if not self.start_hash or not current:
            return component("service", "工作台服务", "服务进程", version,
                             "无法核对服务入口文件，请检查安装目录的可读性。", "warning")
        if self.start_hash != current:
            return component("service", "工作台服务", "服务进程", version,
                             "服务启动后文件已变化。请先保存草稿，核对运行任务后重启应用。", "error")
        return component("service", "工作台服务", "服务进程", version, "服务入口与启动时一致。", "ok")

    def _frontend(self, build):
        if build and not self.bundle:
            return component("frontend", "前端资源", "服务静态清单", None,
                             "当前服务缺少与页面对应的清单，无法验证版本。", "warning")
        if not build:
            return component("frontend", "前端资源", "服务静态清单", None, "页面或服务缺少资源指纹。")
        if build != self.bundle:
            return component("frontend", "前端资源", "服务静态清单", self.bundle[:12],
                             "页面和服务的资源指纹不一致。请保存草稿后重新加载。", "error")
        return component("frontend", "前端资源", "服务静态清单", self.bundle[:12], "页面与服务清单一致。", "ok")

    def report(self, build, desktop_version, desktop_build):
        from workbench.release_catalog import PRODUCT_VERSION as version
        note = "产品版本一致。"
        if desktop_build:
            note += "桌面构建 " + desktop_build[:12]
        return [
            self._service(version), self._frontend(build),
            _version_row("desktop", "桌面应用", "窗口程序集", desktop_version, version, note),
            _version_row("wheel", "安装包", "同路径发行包", self.wheel, version, "产品版本一致，未校验安装包摘要。"),
            _container(version),
            component("python", "Python", "服务进程", sys.version.split()[0], "当前工作台解释器。", "ok"),
            _science(), _proxy(),
        ]
