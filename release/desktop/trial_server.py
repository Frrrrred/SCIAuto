"""Single-use offline desktop preview. Started by SCIAuto.exe with an anonymous pipe."""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import sys
from threading import Thread
from zipfile import ZipFile

_PATHS = ("TEMP", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "SCIAUTO_HOME", "SCIAUTO_CREDENTIALS_DIR",
          "SCIAUTO_BLIND_VAULT_DIR", "SCIAUTO_SKILLS_DIR", "SCIAUTO_DESKTOP_STATE")


def profile(root):
    """Make a fresh, private profile before importing any application module."""
    workspace = root / "trial"
    workspace.mkdir()
    for key in tuple(os.environ):
        if key.upper() not in {"SYSTEMROOT","WINDIR","COMSPEC","SYSTEMDRIVE","OS","PATHEXT"}:
            del os.environ[key]
    for key in _PATHS:
        target = workspace / key.lower()
        target.mkdir()
        os.environ[key] = str(target)
    system = Path(os.environ.get("SystemRoot", "C:/Windows"))
    os.environ.update(TMP=os.environ["TEMP"], HOME=os.environ["USERPROFILE"], SCIAUTO_BIND_HOST="127.0.0.1",
                      SCIAUTO_PYTHON=sys.executable, PYTHONDONTWRITEBYTECODE="1", NO_PROXY="127.0.0.1,localhost",
                      PATH=os.pathsep.join(map(str, [Path(sys.executable).parent, system/"System32", system])))
    return workspace


def restrict(event, args):
    # The preview has no model, terminal, external discovery or local client services.
    if event in {"socket.connect","socket.getaddrinfo","subprocess.Popen","os.system","os.startfile","os.posix_spawn"}:
        raise PermissionError("Unavailable during isolated trial")
    if event == "socket.bind" and args[1][0] != "127.0.0.1":
        raise PermissionError("Trial is loopback only")


def _member(name):
    parts = name.removesuffix("/").split("/")
    reserved = getattr(os.path, "isreserved", lambda p: PureWindowsPath(p).is_reserved())
    if any(not p or p.endswith((" ", ".")) or re.search(r'[<>:"\\|?*\x00-\x1f]', p) or reserved(p) for p in parts):
        raise ValueError("Ambiguous wheel path")
    return tuple(p.casefold() for p in parts)


def local_path(path):
    if not path.is_absolute() or path.drive.startswith("\\\\") or ".." in path.parts:
        raise ValueError("Expected an absolute local path")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise ValueError("Use a local fixed disk")
    for part in (*reversed(path.parents), path):
        flags = getattr(part.lstat(), "st_file_attributes", 0)
        if part.is_symlink() or flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Redirected preview path")
    return path


def _read(path):
    info = local_path(path).lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected a single regular file")
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("Preview file changed")
        return stream.read()


def unpack(runtime, dest):
    """Verify the bytes that will actually be read, without installing into site-packages."""
    meta = json.loads(_read(runtime / "components.json"))
    name, revision = meta["wheel"], meta["applicationCommit"]
    if not re.fullmatch(r"sciauto-[a-zA-Z0-9_.+-]+\.whl", name):
        raise ValueError("Invalid wheel name")
    if not re.fullmatch("[0-9a-f]{40}", revision) or revision == "0"*40:
        raise ValueError("Missing or invalid trial build identity")
    content = _read(runtime / name)
    digest = hashlib.sha256(content).hexdigest()
    if digest != meta["wheelSHA256"]:
        raise ValueError("Trial package changed")
    with ZipFile(BytesIO(content)) as z:
        names = z.namelist()
        if not names or len({_member(n) for n in names}) != len(names):
            raise ValueError("Empty or duplicate wheel member")
        local_path(dest.parent)
        dest.mkdir()
        z.extractall(dest)
    return {"applicationCommit": revision, "wheelSHA256": digest}


def serve(server, url):
    # No command-line or file handoff of the one-use bootstrap URL.
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval":0.1}, daemon=True)
    try:
        with server:
            thread.start()
            try:
                print(url, flush=True)
                sys.stdin.buffer.read(1)  # EOF on host exit, including a crash.
            finally:
                server.shutdown()
                thread.join()
    finally:
        server.library.wait_for_exit()


def isolated_session(session):
    if not (sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.no_site):
        raise RuntimeError("Use SCIAuto.exe --trial with an isolated interpreter")
    local_path(Path(sys.executable))
    runtime = local_path(Path(__file__)).parent
    root = profile(local_path(Path(session)))
    os.chdir(root)
    sys.addaudithook(restrict)
    app = root / "app"
    identity = unpack(runtime, app)
    sys.path[:0] = [str(app/"frontend"), str(app)]
    return root, identity


def main(session):
    root, identity = isolated_session(session)
    from local_assets import open_shell_files
    from local_server import server_for
    from local_trial import create_library
    library = create_library(root, identity)
    site = root / "site"
    for key, data in open_shell_files().items():
        p = site / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    serve(*server_for(site, library, port=0, trial=True))


if __name__ == "__main__":
    main(*sys.argv[1:])
