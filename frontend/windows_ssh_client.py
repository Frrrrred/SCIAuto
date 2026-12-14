"""Local Windows SSH selection and explicit, per-user offline client setup."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import zipfile
import zlib


# Microsoft PowerShell/Win32-OpenSSH, 10.4.0.0p1-Preview, OpenSSH-Win64.zip.
SOURCE_HASH = "b67ff8becd203502190ec42ac7787c24c2cd3325ed7700485fe7a1c83d2a7957"
BUNDLE = "SCIAutoOpenSSH.zip"
HASHES = {
    "ssh.exe": "ee115a1b833261034dcb2e5b862e6571f6dcedc084c555ea0df45ae7fd42c5e0",
    "ssh-keyscan.exe": "069c4ce7ee3ab94e3db4fd8ef5ee053190b769c7c661ee1ee1bb346112fc6476",
    "libcrypto.dll": "b4cbfd202d52ec0f094bfa328414c74b05b51234df95d2eb42e5fdb47160c9b5",
    "LICENSE.txt": "568c41f330a50a7d2d2eba9d3f7807caaaf4e091705ab6652ec26a3f9d1acfdb",
    "NOTICE.txt": "2cd5f5d0064bc909dfe0f0fc8f4787882c7c379f2730d89e5faa0c2bc57c620b",
}
GUIDE = "请在「SSH 主机」中补充客户端，或在 Windows 设置的「可选功能」中添加 OpenSSH 客户端。"
_install_lock = threading.Lock()


def _bundle():
    helper = Path(os.environ.get("SCIAUTO_WINDOWS_ASKPASS", ""))
    if helper.is_absolute() and helper.name == "SCIAutoAskPass.exe":
        return helper.with_name(BUNDLE)
    return None


def _directory():
    from workbench.identity import is_reparse_or_link
    base = Path(os.environ.get("LOCALAPPDATA", ""))
    if not base.is_absolute():
        return None
    target = base / "SCIAuto" / "tools" / ("OpenSSH-" + SOURCE_HASH[:16])
    if any(is_reparse_or_link(path) for path in (target.parent.parent, target.parent, target)):
        return None
    return target


def _verified(folder):
    from workbench.identity import is_reparse_or_link
    try:
        if {file.name for file in folder.iterdir()} != HASHES.keys():
            return False
        for name, expected in HASHES.items():
            if is_reparse_or_link(folder / name):
                return False
            with (folder / name).open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                    return False
    except OSError:
        return False
    return True


def _complete(path):
    return path.is_file() and path.with_name("ssh-keyscan.exe").is_file()


def selected():
    native = Path(os.environ.get("SystemRoot", "")) / "System32/OpenSSH/ssh.exe"
    if native.is_absolute() and _complete(native):
        return native, "system"
    managed = _directory()
    if managed and _verified(managed):
        return managed / "ssh.exe", "managed"
    git = shutil.which("git.exe")
    if git:
        fallback = Path(git).parent.parent / "usr/bin/ssh.exe"
        if fallback.is_file():
            return fallback, "git"
    return None, None


def inventory():
    if os.name != "nt":
        return {}
    _, source = selected()
    if source:
        return {"client": dict(ready=True, source=source)}
    bundle = _bundle()
    return {"client": dict(ready=False, offline=bool(bundle and bundle.is_file() and _directory()))}


def _stage(bundle, stage):
    if bundle.stat().st_size > 6 << 20:
        raise ValueError("oversize archive")
    with zipfile.ZipFile(bundle) as archive:
        if sorted(archive.namelist()) != sorted(HASHES):
            raise ValueError("unexpected files")
        for name, expected in HASHES.items():
            with archive.open(name) as stream:
                data = stream.read(2 << 20)
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError("invalid component")
            (stage / name).write_bytes(data)


def _probe(folder):
    # No host, config file or network is involved. Both binaries must load the bundled DLL.
    def run(*args):
        return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=6,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    version = run(str(folder / "ssh.exe"), "-V")
    scan = run(str(folder / "ssh-keyscan.exe"), "-?")
    return (version.returncode == 0 and b"10.4p1" in version.stderr
            and b"usage: ssh-keyscan" in scan.stderr.lower())


def _deploy(bundle, target):
    from local_subagents import InvalidProfile
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp)
        try:
            _stage(bundle, stage)
        except (zipfile.BadZipFile, zlib.error, EOFError, ValueError, RuntimeError) as exc:
            raise InvalidProfile("SSH 客户端安装包校验失败，请修复 SCIAuto 安装。") from exc
        if not _probe(stage):
            raise InvalidProfile("SSH 客户端复检失败，请检查系统兼容性。")
        target.mkdir(exist_ok=True)
        for name in HASHES:
            (stage / name).replace(target / name)


def install(_library):
    from local_subagents import InvalidProfile
    with _install_lock:
        state = inventory().get("client", {})
        if state.get("ready"):
            return state
        bundle, target = _bundle(), _directory()
        if not state.get("offline") or not bundle or not target:
            raise InvalidProfile(GUIDE)
        try:
            _deploy(bundle, target)
        except (OSError, subprocess.SubprocessError) as exc:
            raise InvalidProfile("SSH 客户端补充或复检失败，请检查写入权限后重试。") from exc
        checked = inventory()["client"]
        if not checked["ready"]:
            raise InvalidProfile("SSH 客户端复检失败，请修复 SCIAuto 安装。")
        return checked
