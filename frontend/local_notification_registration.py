"""Current-user registration for SCIAuto's own Windows notification handler (with POSIX private_state)."""
import ctypes
import hashlib
from pathlib import Path
import os
import subprocess
import sys

if os.name == "nt":
    from ctypes import wintypes
    import winreg
else:
    wintypes = None
    winreg = None

from workbench.identity import current_sid, directory_key, file_owner, private_directory

APP = "SCIAuto.Local.Notifications"
CLSID = "{A9E54816-BE28-4D41-BABF-66E924B9328C}"
CLASS = "Software\\Classes\\CLSID\\" + CLSID
MODEL = "Software\\Classes\\AppUserModelId\\" + APP


def shortcut():
    appdata = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(appdata) / "Microsoft/Windows/Start Menu/Programs/SCIAuto 任务通知.lnk"


def private_state(root, prefix="notifications"):
    folder = root / (prefix + "-" + current_sid())
    if not folder.exists():
        try:
            private_directory(folder)
        except FileExistsError:
            pass
    directory_key(folder)
    if file_owner(folder) != current_sid():
        raise PermissionError("通知状态的系统所有者不符")
    return folder


def read_key(path):
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return {name: data for name, data, _ in (winreg.EnumValue(key, i) for i in range(winreg.QueryInfoKey(key)[1]))}
    except FileNotFoundError:
        return None


def server_command(exe):
    python = Path(sys.executable).with_name("pythonw.exe").resolve(strict=True)
    return subprocess.list2cmdline([str(exe), "--serve", str(python)])


def active(exe):
    if os.name != "nt":
        return False
    return read_key(CLASS + "\\LocalServer32") == {"": server_command(exe)}


def create_key(path, values):
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    handle = wintypes.HKEY()
    disposition = wintypes.DWORD()
    status = api.RegCreateKeyExW(wintypes.HKEY(int(winreg.HKEY_CURRENT_USER)), path, 0, None, 0,
                                winreg.KEY_WRITE, None, ctypes.byref(handle), ctypes.byref(disposition))
    if status:
        raise ctypes.WinError(status)
    try:
        if disposition.value != 1:
            raise FileExistsError(path)
        for name, (kind, data) in values.items():
            winreg.SetValueEx(handle.value, name, 0, kind, data)
    finally:
        winreg.CloseKey(handle.value)


def model_values():
    return {"DisplayName": (winreg.REG_SZ, "SCIAuto"), "CustomActivator": (winreg.REG_SZ, CLSID)}


def fingerprint(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install(root, exe):
    if os.name != "nt":
        raise OSError("POSIX 环境不支持 Windows COM 通知登记")
    link = shortcut()
    marker = private_state(root) / "shortcut.sha256"
    if any(read_key(path) is not None for path in (CLASS, MODEL)) or link.exists() or marker.exists():
        raise FileExistsError("已有同名 SCIAuto 通知登记，保留原值")
    keys = []
    try:
        for path, values in [(CLASS, {}), (CLASS + "\\LocalServer32", {"": (winreg.REG_SZ, server_command(exe))}), (MODEL, model_values())]:
            create_key(path, values)
            keys.append(path)
        from tempfile import TemporaryDirectory
        with TemporaryDirectory(dir=link.parent) as temp:
            staged = Path(temp) / link.name
            subprocess.run([exe, "--shortcut", staged], check=True)
            digest = fingerprint(staged)
            staged.rename(link)
        try:
            with marker.open("x", encoding="ascii") as receipt:
                receipt.write(digest)
        except BaseException:
            if fingerprint(link) == digest:
                link.unlink()
            raise
    except BaseException:
        for key in reversed(keys):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        raise


def uninstall(root, exe):
    if os.name != "nt":
        return
    link = shortcut()
    marker = private_state(root) / "shortcut.sha256"
    if not active(exe) or read_key(CLASS) != {} or read_key(MODEL) != {k: v[1] for k, v in model_values().items()}:
        raise PermissionError("通知登记的实际值已改变")
    if fingerprint(link) != marker.read_text("ascii"):
        raise PermissionError("通知快捷方式已改变")
    subprocess.run([exe, "--clear"], check=True)
    for key in (MODEL, CLASS + "\\LocalServer32", CLASS):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
    link.unlink()
    marker.unlink()
