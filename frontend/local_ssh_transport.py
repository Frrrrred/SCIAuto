"""One explicitly selected, host-key-checked OpenSSH request."""
import os
import asyncio
from pathlib import Path
import re
import shutil
import subprocess
import json
import hashlib
import shlex
import sys
import local_block_channel
from local_block_channel import close_block_channels

from local_subagents import InvalidProfile
import local_ssh_trust as trust
import gui_askpass
import ssh_endpoint

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class RemoteProjectDenied(PermissionError):
    """Remote project refused this credential on a pinned SSH connection."""


def _client_binary():
    if os.name == "nt":
        from frontend import windows_ssh_client
        binary, source = windows_ssh_client.selected()
        if binary:
            return binary, source != "git"
        raise InvalidProfile(windows_ssh_client.GUIDE)
    binary = shutil.which("ssh")
    if not binary:
        raise InvalidProfile("本机没有找到 OpenSSH 客户端")
    return Path(binary), False


def client(password):
    binary, native = _client_binary()
    if not password:
        return binary, ["-o", "BatchMode=yes"], {}
    helper = str(gui_askpass.windows_helper()) if native else Path(__file__).with_name("ssh-password.sh").as_posix()
    args = ["-o", "NumberOfPasswordPrompts=1", "-o", "PreferredAuthentications=password"]
    return binary, args, {"SSH_ASKPASS": helper, "SSH_ASKPASS_REQUIRE": "force"}


def _auth_environment(extra, password):
    env = os.environ | extra
    if not password:
        return env
    env["SCIAUTO_SSH_ONCE"] = password
    return gui_askpass.once(env) if os.name == "nt" else env


def arguments(row,password):
    if not isinstance(password,str) or len(password)>1024 or any(c in password for c in "\x00\r\n"):
        raise InvalidProfile("本次 SSH 认证信息格式无效")
    ssh_endpoint.validate(row)
    if row.get("identityName") and password:
        raise InvalidProfile("已指定 SSH 密钥，请将密码留空。加密密钥可先由 SSH Agent 解锁。")
    program, auth, extra = client(password)
    if not program.is_file():
        raise InvalidProfile("本机没有找到 OpenSSH 客户端")
    cfg = str(trust.jump_config()) if row.get("proxyJump") else "none"
    args=[str(program),"-F",cfg,"-T","-o","StrictHostKeyChecking=yes","-o","UpdateHostKeys=no",
          "-o","ForwardAgent=no","-o","ClearAllForwardings=yes","-o","ConnectionAttempts=1",
          "-o","ConnectTimeout=15",*trust.known_hosts(row),*auth]
    if row.get("proxyJump"):
        if password:
            args.extend(["-o","BatchMode=no"])
        args.extend(["-J",row["proxyJump"]])
    if row.get("identityName"):
        args.extend(["-o","IdentitiesOnly=yes","-o","IdentityFile=~/.ssh/"+row["identityName"]])
    args.extend(["-p",str(row["port"]),"-l",row["user"],"--",row["hostName"]])
    return args, _auth_environment(extra, password)


def connection_error(stderr):
    detail = bytes(stderr).lower()
    if b"identification has changed" in detail or b"revoked host key" in detail:
        return InvalidProfile("SSH 主机密钥已变化或已撤销，连接已停止。请联系管理员确认主机身份。")
    unknown = re.search(rb"(?m)^no (ed25519|ecdsa|rsa) host key is known for .+ and you have requested strict checking\.", detail)
    if unknown and b"host key verification failed" in detail:
        return trust.UnknownHost(unknown[1].decode("ascii"))
    return InvalidProfile(failure(stderr))


def failure(stderr):
    detail=stderr.lower()
    for marker,reason in ((b"sciauto-no-python","SSH 已连接。远端工程操作需要 Python 3，请检查远端非交互终端的 PATH。"),
                          (b"host key","SSH 主机密钥未通过已信任记录核对"),(b"permission denied","SSH 认证遭拒"),
                          (b"refused","目标拒绝 SSH 连接"),(b"timed out","连接目标 SSH 端口超时"),
                          (b"resolve hostname","SSH 主机名解析失败"),(b"connection reset","目标重置了 SSH 连接")):
        if marker in detail:return reason
    return "SSH 请求未成功完成"


# Project replies may contain a 16 MiB artifact encoded in base64 plus JSON.
PROJECT_REPLY_LIMIT = 32 << 20
STDERR_LIMIT = 64 << 10


class BoundedReply(asyncio.SubprocessProtocol):
    def __init__(self, data, stdout_limit):
        self.data = data
        self.stdout_limit = stdout_limit
        self.stdout = bytearray()
        self.stderr = bytearray()
        self.closed = asyncio.get_running_loop().create_future()
        self.overflow = False

    def connection_made(self, transport):
        self.transport = transport
        writer = transport.get_pipe_transport(0)
        writer.write(self.data)
        writer.close()

    def pipe_data_received(self, fd, data):
        if self.overflow:
            return
        buffer, limit = (self.stdout, self.stdout_limit) if fd == 1 else (self.stderr, STDERR_LIMIT)
        if len(data) > limit - len(buffer):
            self.overflow = True
            self.stop()
        else:
            buffer.extend(data)

    def stop(self):
        self.transport.close()

    def connection_lost(self, exc):
        if exc is None:
            self.closed.set_result(None)
        else:
            self.closed.set_exception(exc)


async def _bounded_exchange(argv, env, data, timeout, stdout_limit):
    reply = BoundedReply(data, stdout_limit)
    loop = asyncio.get_running_loop()
    transport, _ = await loop.subprocess_exec(lambda: reply, *argv, env=env, creationflags=_NO_WINDOW)
    try:
        await asyncio.wait_for(asyncio.shield(reply.closed), timeout)
        if reply.overflow:
            raise InvalidProfile("SSH 响应超过字节上限，写入结果待核对")
        if transport.get_returncode():
            raise connection_error(reply.stderr)
        return bytes(reply.stdout)
    except TimeoutError as error:
        raise InvalidProfile("SSH 请求超时，写入结果待核对") from error
    finally:
        if not reply.closed.done():
            reply.stop()
            await reply.closed
        transport.close()


def exchange(row,password,command,data,timeout, *, stdout_limit=PROJECT_REPLY_LIMIT):
    argv,env=arguments(row,password)
    return asyncio.run(_bounded_exchange([*argv,command], env, data, timeout, stdout_limit))


def hostname(row,password=""):
    return exchange(row,password,"hostname 2>/dev/null || uname -n",b"",16,stdout_limit=4096)


def portable_module(name):
    target = Path(__file__).with_name(name + ".py")
    content = target.read_bytes()
    return ("import sys,types\nm=types.ModuleType("+repr(name)+");sys.modules[m.__name__]=m\nexec("
            +repr(content)+",m.__dict__)\n").encode("ascii")


def python_command(loader):
    # Resolve the interpreter before the first byte is read. Never retry a remote operation.
    return ("if command -v python3 >/dev/null 2>&1; then py=python3; "
            "elif command -v python >/dev/null 2>&1; then py=python; "
            "else echo SCIAUTO-NO-PYTHON >&2; exit 127; fi; "
            'exec "$py" -I -B -c ' + shlex.quote(loader))


def project_request(row,password,request):
    request=dict(request)
    if request["op"].removeprefix("reader-").startswith("gpu-"):
        raise InvalidProfile("旧调度操作已停用，未发起 SSH 请求")
    scope=request.pop("_streamScope",None)
    program=Path(__file__).with_name("remote_project_runtime.py").read_bytes()
    if request["op"].startswith("block-") or request["op"] in ("storage-info","clear-cache"):
        program=portable_module("remote_blocks")+program
    if request["op"] in ("run","run-command"):
        program=portable_module("workstation_policy")+program
    if request["op"] == "run-command":
        program=portable_module("remote_verification")+program
    if request.get("batchScript") or request["op"]=="batch-progress":
        import remote_batch
        program=remote_batch.portable()+program
        if request["op"]=="run-command":
            request=remote_batch.attach(request)
    loader="import sys; r=sys.stdin.buffer; exec(compile(r.read(int(r.readline())), '<SCIAuto>', 'exec'))"
    timeout=600 if request["op"] in ("block-plan","block-finish","block-get","storage-info","clear-cache") or request.get("batchScript") else 45
    if request["op"]=="run-command":
        timeout=max(45,min(3600,int(request.get("timeoutSec") or 120))+30)
    command=python_command(loader)
    if scope and row.get("_trustedKey") and request["op"] in ("block-plan","block-put","block-finish","block-get"):
        return local_block_channel.transfer(sys.modules[__name__],row,password,scope,request,program,command,timeout)
    frame=str(len(program)).encode("ascii")+b"\n"+program+json.dumps(request).encode("ascii")
    raw=exchange(row,password,command,frame,timeout)
    return project_reply(request,raw)


def project_error(request,reply):
    if reply.get("kind")=="TimeoutExpired":
        return "计算超时，进程已停止。请检查已有文件，长任务建议使用支持断点的分批脚本。"
    if request.get("op")=="run-command" and reply.get("kind")=="FileNotFoundError":
        return "未找到远程运行环境或工程文件，请检查服务器上的解释器和所选副本。"
    if reply.get("detail"):return "远端工程："+str(reply["detail"])
    return "远程工程操作未完成（"+str(reply.get("kind","unknown"))+"）"


def project_reply(request,raw):
    try:
        reply=json.loads(raw)
    except ValueError as error:
        raise InvalidProfile("远端未返回 SCIAuto 工程回执") from error
    if reply.get("error")=="access-denied":
        if reply.get("intent")!=request["intent"] or type(reply.get("generation")) is not int:
            raise InvalidProfile("远端拒绝回执无效")
        if reply.get("credentialTag")!=hashlib.sha256(request["credential"].encode()).hexdigest()[:16]:
            raise InvalidProfile("远端拒绝回执的凭证标记不一致")
        raise RemoteProjectDenied("远端 SCIAuto 拒绝工程访问 · "+reply["credentialTag"]+" · 代次 "+str(reply["generation"]))
    if "ok" not in reply:
        raise InvalidProfile(project_error(request,reply))
    if reply["ok"].get("intent")!=request["intent"]:
        raise InvalidProfile("远端工程身份不一致")
    result = reply["ok"]
    if request.get("op") == "run-command":
        codes = [result[k] for k in ("exitCode", "returncode") if k in result]
        result["exitCode"] = codes[0] if codes and all(type(c) is int and c == codes[0] for c in codes) else None
    return result
