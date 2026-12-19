"""File boundary for offline account handoffs. Never interpret project contents."""
import codecs
import hashlib
import os
import re
import stat

from sciauto import privacy
from . import file_handles, project_recovery_checks as checks, project_recovery_files as files
from . import rule_files, scoped_handles as fs
from .dsh_skills import _PRIVATE
from .experiment_comparison import public_path, sensitive_name
from .hooks import _is_host_exec_persistence_rel
from .identity import private_directory
from .project_recovery_checks import require

_INSTRUCTIONS = {"agents.md", "agents.override.md", "sciauto.md", "skill.md", "process.md", "handoff.md",
                 "claude.md", "gemini.md", "mcp.json", "desktop.ini", "autorun.inf"}
_PRIVATE_PATH = re.compile(r"(?i)^(auth|cookies?|login|session|id_rsa|id_dsa|id_ed25519|id_ecdsa)(\.|$)")
_BINARY = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_PRIVATE_TEXT = re.compile(r"""(?i)\bBearer\s+\S|://[^\s/?#]+@|(?:cookie|令牌|密码|密钥|口令)["']?\s*[:=]""")
_CONTROL = {checks.DATABASE,checks.MEMORY,checks.PROVENANCE,".sciauto/",".sciauto/memory/",
            ".sciauto/memory/topics/",".sciauto-progress/",".sciauto/workflows/"}


def public_text(text):
    require(isinstance(text,str) and not _BINARY.search(text), "仅支持普通 UTF-8 文本，无法核验二进制文件。")
    require(not (_PRIVATE.search(text) or sensitive_name(text) or _PRIVATE_TEXT.search(text)),
            "内容可能包含凭据，请先人工核对。")
    try:
        privacy.check_bytes(text.encode("utf8"))
    except privacy.CredentialDetected:
        raise ValueError("检测到本地认证凭据。") from None


def _allowed(relative):
    name = relative.rsplit("/",1)[-1].casefold()
    require(not (name in _INSTRUCTIONS or _is_host_exec_persistence_rel(relative)),
            "不支持转交工程指令或自动执行配置。")
    require(public_path(relative) and not _PRIVATE_PATH.match(name)
            and not name.endswith((".sqlite",".sqlite3",".db",".kdbx",".lnk",".url",".pkl",".pickle")),
            "不支持含凭据、控制数据或不安全路径的文件。")


def _text_file(fd, output):
    decoder = codecs.getincrementaldecoder("utf8")()
    digest, tail = hashlib.sha256(), ""
    while True:
        block = os.read(fd,1 << 20)
        try:
            window = tail + decoder.decode(block,final=not block)
        except UnicodeDecodeError:
            raise ValueError("仅支持可核验的 UTF-8 文本，请单独移交二进制文件。") from None
        public_text(window)
        if not block:
            return digest.hexdigest()
        tail = window[-4096:]
        digest.update(block)
        if output is not None:
            file_handles.write_bytes(output,block)


def _entry(fd, expected, dest):
    before = os.fstat(fd)
    require(not getattr(before,"st_file_attributes",0) & fs.REPARSE, "不支持重定向文件。")
    if expected is None:
        require(rule_files.is_directory(before), "交接目录类型已改变。")
        if dest:
            private_directory(dest)
        return
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,"不支持链接或特殊文件。")
    if dest:
        with file_handles.private_new(dest) as output:
            digest = _text_file(fd,output)
            os.fsync(output)
    else:
        digest = _text_file(fd,None)
    require(digest == expected and rule_files.signature(before)==rule_files.signature(os.fstat(fd)),
            "交接文件摘要不符或读取期间发生变化。")


def transfer(root, entries, target=None):
    """Read actual enumerated members only, not paths supplied by the manifest."""
    names = set()
    for key, expected in sorted(entries.items()):
        rel = key.removesuffix("/")
        _allowed(rel)
        require(rel.casefold() not in names, "存在大小写冲突的路径。")
        names.add(rel.casefold())
        *parts,name = rel.split("/")
        with rule_files.directory(root,parts) as parent, fs.child_fd(parent,name,share=3 if expected is None else 1) as fd:
            _entry(fd,expected,target/rel if target else None)


def user_files(inventory):
    entries = {k:v for k,v in inventory.items() if k not in _CONTROL}
    require(not any(k.startswith(".sciauto") for k in entries),"不支持交接复杂工作流或执行状态。")
    return entries


def payload(root):
    result = {}
    with rule_files.directory(root,["payload"]) as parent:
        files._visit(parent,"",result,None)
    return result
