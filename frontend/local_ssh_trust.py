"""Explicit, endpoint-scoped host trust in the current user's personal database."""
import base64
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Lock
from time import monotonic

from local_subagents import InvalidProfile
import ssh_endpoint
from workbench.project import Busy
from workbench import turns

SCHEMA = """CREATE TABLE IF NOT EXISTS ssh_host_trust(
    host TEXT NOT NULL, port INTEGER NOT NULL, key_type TEXT NOT NULL,
    public_key TEXT NOT NULL, PRIMARY KEY(host,port))"""
_TYPES = {"ed25519": ("ssh-ed25519",), "rsa": ("ssh-rsa",),
          "ecdsa": ("ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521")}
_BAD_KEY = "SSH 主机公钥无效，请联系管理员核对。"
_EXPIRED = "主机信息已更新或确认已过期，请重新测试连通。"
_files = None
_file_lock = Lock()


class UnknownHost(InvalidProfile):
    def __init__(self, kind):
        super().__init__("请先在「SSH 主机」的「认证测试」中使用可信主机公钥验证身份。")
        self.kind = kind


def endpoint(row):
    host, port = row["hostName"].lower(), row["port"]
    ssh_endpoint.check_address(host)
    if type(port) is not int or not 1 <= port <= 65535:
        raise InvalidProfile("请核对 SSH 主机地址和端口。")
    return host, port


def host_label(row):
    host, port = endpoint(row)
    return host if port == 22 else f"[{host}]:{port}"


def fingerprint(kind, key):
    if not any(kind in names for names in _TYPES.values()) or not isinstance(key, str) or len(key) > 16384:
        raise InvalidProfile(_BAD_KEY)
    try:
        raw = base64.b64decode(key, validate=True)
    except ValueError as exc:
        raise InvalidProfile(_BAD_KEY) from exc
    prefix = len(kind).to_bytes(4, "big") + kind.encode("ascii")
    if not raw.startswith(prefix) or len(raw) < len(prefix) + 36:
        raise InvalidProfile(_BAD_KEY)
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")


def parse_key(text, row, algorithm):
    lines = [line.split() for line in text.splitlines() if line.strip() and not line.startswith("#")]
    if len(lines) != 1 or len(lines[0]) != 3:
        raise InvalidProfile("无法获取唯一的 SSH 主机公钥，请检查主机和端口后重试。")
    target, kind, key = lines[0]
    if target.lower() != host_label(row) or kind not in _TYPES[algorithm]:
        raise InvalidProfile(_BAD_KEY)
    fingerprint(kind, key)
    return kind, key


def read_public_key(program, row, algorithm):
    """Only query the registered endpoint after OpenSSH explicitly reports an unknown key."""
    if row.get("proxyJump"):
        raise InvalidProfile("不能对跳板机后的地址进行直连扫描")
    host, port = endpoint(row)
    reader = program.with_name("ssh-keyscan" + program.suffix)
    try:
        reply = subprocess.run([str(reader), "-T", "5", "-t", algorithm, "-p", str(port), host],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=8,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as exc:
        raise InvalidProfile("未找到 ssh-keyscan，请检查 OpenSSH 客户端安装。") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InvalidProfile("读取主机公钥失败，请检查网络后重试。") from exc
    if reply.returncode or len(reply.stdout) > 32768:
        raise InvalidProfile("未能读取主机公钥，请检查主机地址和端口。")
    return parse_key(reply.stdout.decode("ascii", errors="replace"), row, algorithm)


def remember(pending, row, public):
    kind, key = public
    fp = fingerprint(kind, key)
    now = monotonic()
    for version, (deadline, *_) in list(pending.items()):
        if deadline <= now:
            pending.pop(version, None)
    if len(pending) >= 64:
        pending.pop(next(iter(pending)))
    pending[row["version"]] = now + 300, endpoint(row), fp, public
    return dict(alias=row["alias"], version=row["version"], confirmation=dict(
        hostName=row["hostName"], port=row["port"], algorithm=kind, fingerprint=fp))


def confirm(db, pending, row, fp):
    offer = pending.get(row["version"])
    if not offer or offer[0] <= monotonic() or offer[1] != endpoint(row) or offer[2] != fp:
        raise Busy(_EXPIRED)
    db.execute(SCHEMA)
    db.execute("""INSERT INTO ssh_host_trust(host,port,key_type,public_key) VALUES(?,?,?,?)
                  ON CONFLICT(host,port) DO NOTHING""", (*offer[1], *offer[3]))
    if stored(db, row) != offer[3]:
        raise Busy("此地址已信任其他主机公钥，请停止连接并联系管理员。")
    return dict(alias=row["alias"], version=row["version"], fingerprint=fp)


def stored(db, row):
    if turns.exists(db, "ssh_host_trust"):
        pair = db.execute("SELECT key_type,public_key FROM ssh_host_trust WHERE host=? AND port=?",
                          endpoint(row)).fetchone()
        if pair:
            return tuple(pair)


def forget_unused(db, row, *, routes):
    if turns.exists(db, "ssh_host_trust"):
        # Only direct profiles share the application's endpoint pin. Gateways use OpenSSH trust.
        direct = " AND json_extract(connectionOptions, '$.proxyJump') IS NULL" if routes else ""
        db.execute(f"""DELETE FROM ssh_host_trust WHERE host=? AND port=? AND NOT EXISTS
                      (SELECT 1 FROM ssh_hosts WHERE lower(hostName)=? AND port=?{direct})""",
                   endpoint(row) * 2)


def known_hosts(row):
    """Recreate an OpenSSH file from the pin; no caller-supplied paths or global SSH edits."""
    if "_trustedKey" not in row:
        return ["-o", "UserKnownHostsFile=~/.ssh/known_hosts"]
    kind, key = row["_trustedKey"]
    fingerprint(kind, key)
    line = f"{host_label(row)} {kind} {key}\n".encode("ascii")
    path = _ephemeral(line)
    return ["-o", f'UserKnownHostsFile="{path.as_posix()}"', "-o", "GlobalKnownHostsFile=none"]


def jump_config():
    # OpenSSH also passes -F to the gateway client. Do not inherit an interactive
    # prompt, forwarding configuration or the destination's password on that hop.
    return _ephemeral(b"Host *\n  StrictHostKeyChecking yes\n  UpdateHostKeys no\n  ForwardAgent no\n"
                      b"  BatchMode yes\n  ConnectTimeout 15\n  ConnectionAttempts 1\n")


def _ephemeral(line):
    global _files
    with _file_lock:
        if _files is None:
            _files = tempfile.TemporaryDirectory(prefix="sciauto-ssh-")
        path = Path(_files.name) / hashlib.sha256(line).hexdigest()
        if not path.exists():
            with path.open("xb") as out:
                out.write(line)
        if path.is_symlink() or path.read_bytes() != line:
            raise InvalidProfile(_BAD_KEY)
    return path
