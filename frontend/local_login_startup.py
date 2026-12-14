"""Read and change SCIAuto's current-user Windows login entry (with POSIX unavailable fallback)."""
from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import sys

if os.name == "nt":
    import winreg
else:
    winreg = None

from local_login_instance import DesktopInstance, mutex
from workbench.identity import current_sid

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVAL = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
NAME = "SCIAuto"
REG_SZ_CODE = winreg.REG_SZ if winreg is not None else 1
REG_BINARY_CODE = winreg.REG_BINARY if winreg is not None else 3


def registry_value(path):
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, NAME)
    except FileNotFoundError:
        return None


class WindowsRun:
    def registered(self):
        return registry_value(RUN)

    def approved(self):
        return registry_value(APPROVAL)

    def set(self, value):
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
            if value is None:
                winreg.DeleteValue(key, NAME)
            else:
                winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, value)


class PosixRun:
    def registered(self):
        return None

    def approved(self):
        return None

    def set(self, value):
        raise ValueError("POSIX/容器环境不支持 Windows 登录启动项登记")


def python_windowless():
    if os.name != "nt":
        return Path(sys.executable)
    return Path(sys.executable).with_name("pythonw.exe")


def registration_command(root):
    launcher = root / "tools/local_edition.py"
    return subprocess.list2cmdline([str(python_windowless()), "-I", "-B", str(launcher),
                                    "--installed", "launch", "--login-startup"])


def windows_allows(value):
    if value is None:
        return True
    data, kind = value
    return kind == REG_BINARY_CODE and len(data) >= 4 and int.from_bytes(data[:4], "little") in (2, 6)


def status(enabled=False, registered=False, reason="available"):
    return {"enabled": enabled, "registered": registered, "status": reason}


class Startup:
    def __init__(self, root=None, registry=None):
        self.root = root.resolve() if root else None
        self.registry = registry or (WindowsRun() if os.name == "nt" else PosixRun())

    def read(self):
        if self.root is None or (os.name != "nt" and isinstance(self.registry, PosixRun)):
            return status(reason="unavailable")
        command = registration_command(self.root)
        value = self.registry.registered()
        if value is not None and value != (command, REG_SZ_CODE):
            return status(reason="conflict")
        ready = (self.root / "tools/local_edition.py").is_file() and python_windowless().is_file()
        if not ready or len(command.encode("utf-16-le")) > 520:
            return status(registered=value is not None, reason="unavailable")
        if not windows_allows(self.registry.approved()):
            return status(registered=value is not None, reason="requires-approval")
        return status(value is not None, value is not None)

    def change(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("需要明确的启停选择")
        with mutex("Global\\SCIAuto.LoginSettings." + current_sid(), 3000) as owner:
            if not owner:
                raise TimeoutError("启动设置正在更新")
            return self._change(enabled)

    def _change(self, enabled):
        state = self.read()
        if state["status"] == "conflict":
            raise PermissionError("已有同名启动登记，请检查所属安装")
        if enabled and state["status"] == "requires-approval":
            raise PermissionError("请在 Windows 启动应用设置中允许 SCIAuto")
        if enabled and state["status"] == "unavailable":
            raise ValueError("当前安装无法登记登录启动")
        if enabled != state["registered"]:
            self.registry.set(registration_command(self.root) if enabled else None)
        return self.read()


def routes(startup):
    return {"/local/login-startup": (startup.read, ()),
            "/local/set-login-startup": (startup.change, ("enabled",))}


def install_integration(args, bound_library):
    if args.project or (args.library and args.library.resolve() != bound_library.resolve()):
        return Startup(), nullcontext(None)
    isolated = (args.port is not None or args.managed or args.model_fixture_port
                or (args.no_browser and not getattr(args, "login_startup", False)))
    return Startup(args.root), nullcontext(None) if isolated else DesktopInstance(args.root)
