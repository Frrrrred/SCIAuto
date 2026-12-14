"""Single-use localhost handoff to OpenSSH's password prompt."""
import hmac
import os
import secrets
import socket
import sys
import threading
import subprocess
import tempfile
from pathlib import Path


_build_lock = threading.Lock()
_source_build = None


def windows_helper():
    """Installed apps ship the helper. A source checkout builds it once per process."""
    from local_subagents import InvalidProfile
    global _source_build
    supplied = os.environ.get("SCIAUTO_WINDOWS_ASKPASS")
    if supplied:
        path = Path(supplied)
        if path.is_absolute() and path.name == "SCIAutoAskPass.exe" and path.is_file():
            return path
        raise InvalidProfile("SSH 登录组件缺失，请修复 SCIAuto 安装或使用公钥登录。")
    with _build_lock:
        if _source_build is None:
            _source_build = _compile_helper()
        return Path(_source_build.name) / "SCIAutoAskPass.exe"


def _compile_helper():
    directory = tempfile.TemporaryDirectory(prefix="sciauto-prompt-")
    target = Path(directory.name) / "SCIAutoAskPass.exe"
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    source = Path(__file__).with_name("ssh-password.cs")
    try:
        subprocess.run([str(csc), "/nologo", "/target:winexe", "/optimize+", "/codepage:65001",
                        "/out:" + str(target), str(source)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as error:
        from local_subagents import InvalidProfile
        directory.cleanup()
        raise InvalidProfile("无法准备 SSH 登录组件，请使用 Windows 安装包或改用公钥登录。") from error
    return directory


def serve(listener,nonce,secret):
    try:
        with listener:
            conn,_=listener.accept()
            with conn:
                conn.settimeout(3)
                with conn.makefile("rb") as stream:
                    supplied=stream.readline(80).rstrip(b"\n")
                if hmac.compare_digest(nonce,supplied):conn.sendall(secret.encode())
    except OSError:pass


def once(env):
    password=env.pop("SCIAUTO_SSH_ONCE","")
    if not password:return env
    listener=socket.socket()
    listener.bind(("127.0.0.1",0))
    listener.listen(1)
    listener.settimeout(15)
    nonce=secrets.token_hex(32)
    env.update(SCIAUTO_PROMPT_PORT=str(listener.getsockname()[1]),SCIAUTO_PROMPT_NONCE=nonce,
               SCIAUTO_PROMPT_PY=Path(sys.executable).as_posix(),SCIAUTO_PROMPT_HELPER=Path(__file__).as_posix())
    threading.Thread(target=serve,args=(listener,nonce.encode(),password),daemon=True).start()
    return env


def emit():
    with socket.create_connection(("127.0.0.1",int(os.environ["SCIAUTO_PROMPT_PORT"])),timeout=4) as sock:
        sock.sendall(os.environ["SCIAUTO_PROMPT_NONCE"].encode()+b"\n")
        with sock.makefile("rb") as stream:data=stream.read(8192)
    if not data:return 1
    sys.stdout.buffer.write(data+b"\n")
    return 0


if __name__=="__main__":sys.exit(emit())
