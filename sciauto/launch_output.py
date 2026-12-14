"""Keep local browser credentials off routine console and release output."""
from contextlib import contextmanager
from pathlib import Path
import os
import signal
import stat
import struct
import tempfile
from urllib.parse import urldefrag


def announce(url, private_handle=None):
    if private_handle is not None:
        if os.name == "nt":
            import msvcrt
            fd = msvcrt.open_osfhandle(private_handle, os.O_WRONLY | os.O_BINARY)
        else:
            fd = private_handle
        with os.fdopen(fd, "wb") as stream:
            if not stat.S_ISFIFO(os.fstat(fd).st_mode):
                raise ValueError("Bootstrap output requires an inherited pipe")
            data = url.encode("utf-8")
            stream.write(struct.pack("!I", len(data)) + data)
    print(urldefrag(url).url, flush=True)


@contextmanager
def container_bootstrap(url):
    """Expose the loopback browser link to the container user until shutdown."""
    directory = Path.home() / ".sciauto-runtime"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("容器用户的私有引导目录不可用")

    def stop_server(signum, frame):
        # Docker stop signals the entrypoint, which runs the server on its main thread.
        raise SystemExit(0)

    target = directory / "browser-url"
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
        temporary = Path(stream.name)
        identity = os.fstat(stream.fileno()).st_ino
        stream.write((url + "\n").encode("utf-8"))
    previous = signal.signal(signal.SIGTERM, stop_server)
    try:
        temporary.replace(target)
        print("本机浏览器引导文件 " + str(target), flush=True)
        yield
    finally:
        try:
            if target.exists() and target.stat().st_ino == identity:
                target.unlink()
            temporary.unlink(missing_ok=True)
        finally:
            signal.signal(signal.SIGTERM, previous)


@contextmanager
def local_state_bootstrap(url, target_file):
    """Write the loopback bootstrap URL to a user-private local state file until shutdown."""
    target = Path(target_file)
    directory = target.parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    def stop_server(signum, frame):
        raise SystemExit(0)

    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write((str(url).strip() + "\n").encode("utf-8"))
    if os.name != "nt":
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
    previous = signal.signal(signal.SIGTERM, stop_server) if hasattr(signal, "SIGTERM") else None
    try:
        temporary.replace(target)
        yield target
    finally:
        try:
            target.unlink(missing_ok=True)
            temporary.unlink(missing_ok=True)
        finally:
            if previous is not None:
                signal.signal(signal.SIGTERM, previous)
