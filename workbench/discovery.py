"""Discover the locally installed CC Switch or configured POSIX/container loopback gateway."""
import hashlib
import os
from pathlib import Path
from urllib.parse import urlsplit

if os.name == "nt":
    import winreg
else:
    winreg = None

from sciauto.windows_manager import ManagerIdentityError, WindowsTCP
from .models import Endpoint


UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"


def env_endpoint() -> Endpoint | None:
    raw_port = os.environ.get("SCIAUTO_GATEWAY_PORT", "").strip()
    raw_url = os.environ.get("SCIAUTO_GATEWAY_URL", "").strip()
    if not raw_port and raw_url:
        parsed = urlsplit(raw_url)
        if parsed.port:
            raw_port = str(parsed.port)
    if not raw_port:
        return None
    port = int(raw_port)
    if not 1 <= port <= 65535:
        raise ManagerIdentityError("SCIAUTO_GATEWAY_PORT 端口范围无效")
    exe_raw = os.environ.get("SCIAUTO_GATEWAY_EXE", "").strip()
    if exe_raw and Path(exe_raw).is_file():
        image = Path(exe_raw).resolve(strict=True)
        with image.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        return Endpoint(str(image), digest, port)
    token = os.environ.get("SCIAUTO_GATEWAY_TOKEN", "container-gateway")
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return Endpoint(exe_raw or "/usr/local/bin/sciauto-gateway", digest, port)


def registered_image(parent, key):
    try:
        with winreg.OpenKey(parent, key) as entry:
            name = winreg.QueryValueEx(entry, "DisplayName")[0]
            if name != "CC Switch" or winreg.QueryValueEx(entry, "Publisher")[0] != "ccswitch":
                return None
            location = Path(winreg.QueryValueEx(entry, "InstallLocation")[0])
            if location.is_absolute():
                return (location / "cc-switch.exe").resolve(strict=True)
    except (FileNotFoundError, PermissionError, NotADirectoryError):
        return None
    return None


def view_images(view):
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, UNINSTALL, 0, winreg.KEY_READ | view)
    except FileNotFoundError:
        return
    with root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            yield registered_image(root, winreg.EnumKey(root, index))


def registered_images():
    if os.name != "nt":
        return set()
    paths = set(view_images(winreg.KEY_WOW64_64KEY)) | set(view_images(winreg.KEY_WOW64_32KEY))
    paths.discard(None)
    return paths


def installed_endpoint():
    explicit = env_endpoint()
    if explicit is not None:
        return explicit
    if os.name != "nt":
        raise ManagerIdentityError("未配置 POSIX/容器模型网关 SCIAUTO_GATEWAY_URL 或 SCIAUTO_GATEWAY_PORT")
    known = registered_images()
    if not known:
        raise ManagerIdentityError("未找到 CC Switch 的系统安装登记")
    matches = [(path, port) for path, port in WindowsTCP().loopback_images() if path in known]
    if len(matches) != 1:
        raise ManagerIdentityError("CC Switch 需要启用一个可识别的本机 IPv4 回环代理端口")
    image, port = matches[0]
    with image.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return Endpoint(str(image), digest, port)
