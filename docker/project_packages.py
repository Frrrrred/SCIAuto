"""Versioned offline packages for one project. Only the science runner mounts this volume."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
from contextlib import contextmanager
from functools import lru_cache

ROOT = Path("/var/lib/sciauto-packages")
_EMPTY = "0" * 64
_MAX = 128 * 1024**2
_LOCK = threading.Lock()
_READERS = {}
_UPDATE = threading.Lock()


def _scope(project, language):
    if language not in ("python", "r"):
        raise ValueError("请选择 Python 或 R")
    identity = f"{project.resolve()}:{project.stat().st_ino}"
    return ROOT / hashlib.sha256(identity.encode()).hexdigest() / language


def _read(folder, name):
    return json.loads((folder / name).read_text(encoding="utf-8"))


def _save(folder, name, value):
    tmp = folder / (name + ".new")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, folder / name)


def _state(folder):
    if (folder / "active.json").exists():
        return _read(folder, "active.json")
    return {"revision": _EMPTY, "current": None}


def _versions(folder, revision):
    return _read(folder / revision, "packages.json") if revision else []


def _response(folder, language, state):
    return {"ok": True, "revision": state["revision"], "canRollback": "prior" in state,
            **({"dependencyOrder": "description"} if language == "r" else {}),
            "packages": _versions(folder, state["current"]), "basePackages": _base_packages(language)}


def _archive_key(name, language):
    suffix = ".whl" if language == "python" else ".tar.gz"
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{1,199}", name) or not name.endswith(suffix):
        raise ValueError("请选择与运行环境匹配的 " + suffix + " 文件")
    key = name[:-len(suffix)].split("-" if language == "python" else "_")[0]
    return _package_key(key, language)


def _package_key(name, language):
    return re.sub(r"[-_.]+", "-", name).lower() if language == "python" else name


def _begin(folder, language, files):
    if not isinstance(files, list) or not 1 <= len(files) <= 16:
        raise ValueError("每次可选择 1 至 16 个安装包")
    names, total = set(), 0
    for row in files:
        if not isinstance(row, dict) or type(row.get("size")) is not int or row["size"] <= 0:
            raise ValueError("文件长度无效")
        names.add(_archive_key(row.get("name"), language))
        total += row["size"]
    if total > _MAX or len(names) != len(files):
        raise ValueError("请移除重复包，单次导入上限为 128 MiB")
    staging = folder / "upload"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()
    ticket = secrets.token_hex(16)
    _save(staging, "upload.json", {"upload":ticket, "files":files})
    return {"ok": True, "upload": ticket}


def _ticket(staging, args):
    if (staging / "upload.json").is_file():
        data = _read(staging, "upload.json")
        if args.get("upload") == data["upload"]:
            return data["files"]
    raise ValueError("这次导入已失效，请重新选择文件")


def _append(staging, files, args):
    index, offset = args.get("index"), args.get("offset")
    if type(index) is not int or not 0 <= index < len(files) or type(offset) is not int:
        raise ValueError("文件编号或位置无效")
    entry = files[index]
    raw = args.get("encoded")
    if not isinstance(raw, str) or not 0 < len(raw) <= 512*1024:
        raise ValueError("文件分块大小无效")
    chunk = base64.b64decode(raw, validate=True)
    with (staging / entry["name"]).open("ab") as f:
        if f.tell() != offset or not chunk or offset + len(chunk) > entry["size"]:
            raise ValueError("文件分块不连续，请重新上传")
        f.write(chunk)
    return {"ok":True, "offset":offset+len(chunk)}


def _worker(language, dest=None, archives=()):
    # Never execute package hooks or import third-party packages in the privileged RPC server.
    from_path = Path(__file__).with_name("package_worker.py")
    if __package__:
        from .sandbox_runner import _resolve_sandbox_exec_identity, _scrubbed_env
    else:
        from sandbox_runner import _resolve_sandbox_exec_identity, _scrubbed_env
    identity = _resolve_sandbox_exec_identity()
    if not identity:
        raise PermissionError("需要隔离的计算容器账号")
    if dest:
        dest.mkdir()
        os.chown(dest, *identity)
    cmd = [sys.executable,"-I","-B",str(from_path),language]
    if dest:
        cmd += [str(dest), *map(str, archives)]
    result = subprocess.run(cmd, cwd="/tmp", env=_scrubbed_env(), capture_output=True,
                            user=identity[0], group=identity[1], extra_groups=[], timeout=110)
    if result.returncode:
        detail = result.stderr.decode("utf-8","replace").strip()[-780:]
        raise ValueError("离线安装或复检未通过，请检查包版本及依赖。" + detail)
    records = json.loads(result.stdout)
    if not isinstance(records,list) or not records or not all(
            isinstance(r,dict) and all(isinstance(r.get(k),str) and 0 < len(r[k]) <= 200
                                       for k in ("name","version")) for r in records):
        raise ValueError("未取得可验证的包清单")
    return records


@lru_cache(maxsize=2)
def _base_packages(language):
    return _worker(language)


def _prepare(folder, current, language, files, revision):
    archive = revision / "files"
    archive.mkdir()
    originals = (folder / current / "files").iterdir() if current else []
    sources = {_archive_key(f.name,language): f for f in originals}
    sources.update({_archive_key(f["name"], language): folder / "upload" / f["name"] for f in files})
    if sum(p.stat().st_size for p in sources.values()) > 512*1024**2:
        raise ValueError("项目扩展包总量超过 512 MiB")
    paths = []
    for src in sources.values():
        dest = archive / src.name
        os.link(src, dest)
        paths.append(dest)
    target = revision / "runtime"
    result = _worker(language, target, paths)
    installed = {_package_key(item["name"], language) for item in result}
    if installed != sources.keys() or len(installed) != len(result):
        raise ValueError("实际安装的包清单与所选安装包不符，已保留原版本。")
    # Subsequent research jobs must not be able to change an installed package.
    _freeze(target)
    return result


def _freeze(target):
    import stat
    for _, dirs, files, fd in os.fwalk(target, topdown=False, follow_symlinks=False):
        for name in files:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("安装结果中含有不支持的文件类型或硬链接")
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            file = os.open(name, flags, dir_fd=fd)
            try:
                if not os.path.samestat(info, os.fstat(file)):
                    raise ValueError("安装期间文件发生变化")
                os.fchown(file, 0, 0)
                os.fchmod(file, 0o555 if info.st_mode & 0o111 else 0o444)
            finally:
                os.close(file)
        os.fchown(fd, 0, 0)
        os.fchmod(fd, 0o555)


def _switch(folder, state, active, rollback=False):
    new = {"revision": secrets.token_hex(32), "current": active}
    if not rollback:
        new["prior"] = state["current"]
    _save(folder, "active.json", new)
    return new


def _install(folder, state, language, files):
    for row in files:
        file = folder / "upload" / row["name"]
        if not file.is_file() or file.stat().st_size != row["size"]:
            raise ValueError("文件尚未传完")
    revision = folder / secrets.token_hex(16)
    try:
        revision.mkdir()
        records = _prepare(folder, state["current"], language, files, revision)
        _save(revision, "packages.json", records)
        new = _switch(folder, state, revision.name)
    except Exception:
        shutil.rmtree(revision, ignore_errors=True)
        raise
    shutil.rmtree(folder / "upload", ignore_errors=True)
    return new


def _prune(folder, state):
    keep = {state["current"], state.get("prior")}
    for path in folder.iterdir():
        if re.fullmatch("[a-f0-9]{32}",path.name) and path.name not in keep and not _READERS.get(path):
            shutil.rmtree(path, ignore_errors=True)


def manage(project, args):
    if not isinstance(args, dict):
        raise ValueError("无效的扩展包请求")
    language, action = args.get("language"), args.get("action")
    folder = _scope(project, language)
    if action == "list":
        _base_packages(language)
        with _LOCK:
            return _response(folder, language, _state(folder))
    if not _UPDATE.acquire(blocking=False):
        raise ValueError("计算沙箱正在处理其他依赖，请稍后重试")
    try:
        state = _state(folder)
        if args.get("confirmed") is not True or args.get("revision") != state["revision"]:
            raise ValueError("请刷新项目包清单后再确认")
        folder.mkdir(parents=True, exist_ok=True)
        if action == "begin":
            return _begin(folder, language, args.get("files"))
        if action == "rollback" and "prior" in state:
            state = _switch(folder, state, state["prior"], rollback=True)
        elif action in ("chunk","install"):
            files = _ticket(folder / "upload", args)
            if action == "chunk":
                return _append(folder / "upload", files, args)
            state = _install(folder, state, language, files)
        else:
            raise ValueError("没有可回退的版本或操作不受支持")
        with _LOCK:
            _prune(folder, state)
        return _response(folder, language, state)
    finally:
        _UPDATE.release()


@contextmanager
def runtime_snapshot(project, language):
    folder = _scope(project, language)
    with _LOCK:
        state = _state(folder)
        current = state["current"]
        path = folder / current if current else None
        if path:
            _READERS[path] = _READERS.get(path, 0) + 1
    try:
        yield (path / "runtime" if path else None), state["revision"]
    finally:
        if path:
            with _LOCK:
                _READERS[path] -= 1
                if not _READERS[path]:
                    del _READERS[path]


@contextmanager
def runtime(project, language):
    with runtime_snapshot(project, language) as (path, _):
        yield path
