"""Explicit single-attempt batches for an immutable remote project copy."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time

if "_sci_unpack" not in globals():
    from workbench.program_records import _sci_unpack

_LIMIT = 32 << 20
_TOKEN = "SCIAUTO_BATCH_IDENTITY"


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _source():
    if "_standalone" in globals():
        return _standalone
    from workbench import program_records
    return Path(program_records.__file__).read_text("utf8") + "\n" + Path(__file__).read_text("utf8")


def portable():
    """Bundle the same checkpoint parser for the login node and the allocated node."""
    return ("import types,sys\nm=types.ModuleType('remote_batch')\nsys.modules[m.__name__]=m\n"
            "m._standalone=" + ascii(_source()) + "\nexec(m._standalone,m.__dict__)\n").encode("ascii")


def _language(script):
    _require(isinstance(script, str) and len(script) <= 900 and not re.search(r"[\\:\x00-\x1f]", script)
             and all(p not in ("", ".", "..") and not p.startswith(".sciauto") for p in script.split("/")),
             "无效的批次脚本路径")
    suffix = Path(script).suffix.lower()
    _require(suffix in (".r", ".py"), "请选择 Python 或 R 脚本")
    return "r" if suffix == ".r" else "python"


def _area(script):
    return ".sciauto-batch-" + _sha(script.encode())


def _validate(req):
    _require(re.fullmatch("[a-f0-9]{32}", str(req.get("batchAttempt"))) and
             isinstance(req["batchAttempt"], str), "缺少有效的批次操作编号")
    _require(not any(key in req for key in ("script", "worker", "allowMultiple")),
             "分批计算不能同时提交自定义命令或并行副本")
    return _language(req.get("batchScript"))


def attach(req):
    from workbench.program_runtime import instrument
    language = _validate(req)
    prelude = instrument(language, "", "../" + _area(req["batchScript"]) + "/state.bin", _TOKEN, _LIMIT)
    return dict(req, batchPrelude=prelude)


def _regular(path, limit):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= limit,
             "文件过大或不是独立普通文件")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as source:
        _require(os.path.samestat(info, os.fstat(source.fileno())), "输入已替换")
        raw = source.read(limit + 1)
    _require(len(raw) == info.st_size, "文件内容正在变化")
    return raw


def _folder(root, script):
    _language(script)
    area = root / _area(script)
    _require(not root.is_symlink() and not area.is_symlink(), "计算路径异常")
    return area


@contextmanager
def _lock(area):
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(area / "running.lock", flags, 0o600), "r+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield None
        else:
            yield stream.fileno()


def _record(area):
    try:
        return json.loads(_regular(area / "attempt.json", 8192))
    except FileNotFoundError:
        return None


def _attempt_summary(prior, running):
    result = dict(completed=0, total=None, available=False, running=running, finished=False,
                  attempt=prior["attempt"] if prior else None)
    if prior:
        result["mode"] = prior["mode"]
        if not running:
            for field in ("exitCode", "durationMs"):
                if field in prior:
                    result[field] = prior[field]
    return result


def _progress(area, script, running):
    prior = _record(area)
    result = _attempt_summary(prior, running)
    try:
        raw = _regular(area / "state.bin", _LIMIT + 257)
    except FileNotFoundError:
        _require(not prior or not prior.get("digest"), "已保存的断点丢失，请检查原副本")
        if prior and not running:
            result["reason"] = "上次执行未保存可用断点，请先核对脚本和已有输出。"
        return result
    _require(prior and (not prior.get("digest") or prior["digest"] == _sha(raw)), "断点内容已变化")
    _, meta = _sci_unpack(raw, prior["identity"], _LIMIT, _language(script))
    _require(meta["mode"] == "batches", "远程续算仅支持 sci_run_batches")
    return _batch_summary(meta, prior, result, running)


def _batch_summary(meta, prior, result, running):
    # A final checkpoint is saved before the user's output and cleanup code.
    # Never rerun that code or imply it succeeded without the matching exit receipt.
    final = meta["completed"] == meta["total"]
    result.update(completed=meta["completed"], total=meta["total"], available=not final and not running)
    if final and not running:
        if result.get("exitCode") == 0 and prior.get("digest"):
            result["finished"] = True
        elif result.get("exitCode"):
            result["reason"] = f"批次已保存，但脚本退出码为 {result['exitCode']}，请核对最终输出。"
        else:
            result["reason"] = "批次已保存，缺少脚本结束回执，请核对最终输出。"
    return result


def progress(path, script):
    area = _folder(path, script)
    if not area.exists():
        return _progress(area, script, False)
    with _lock(area) as fd:
        result = _progress(area, script, fd is None)
        if result["available"]:
            try:
                receipt = _record(area)
                if receipt["stamp"] != _input_stamp(path):
                    _, files = _verified_script(path, script)
                    _require(_hash_files(files) == receipt["inputs"], "同步文件已改变")
            except (ValueError, OSError, KeyError):
                result.update(available=False, reason="脚本或输入文件已变化，请先核对工程副本")
        return result


def _hash_files(files):
    return _sha(json.dumps(files, sort_keys=True).encode())


def _input_stamp(root):
    entries = []
    for path in (root / "files").rglob("*"):
        st = path.lstat()
        entries.append((path.relative_to(root).as_posix(), st.st_dev, st.st_ino, st.st_mode,
                        st.st_size, st.st_mtime_ns, st.st_ctime_ns))
    return _hash_files(sorted(entries))


def _input_hash(item):
    st = item.lstat()
    _require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "只允许使用独立普通文件")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(item, flags | getattr(os, "O_BINARY", 0)), "rb") as source:
        _require(os.path.samestat(st, os.fstat(source.fileno())), "输入已替换")
        digest = hashlib.sha256()
        for part in iter(lambda: source.read(1 << 20), b""):
            digest.update(part)
    return digest.hexdigest()


def _verified_script(root, script):
    """All files synchronized into this copy are inputs. Refuse extra files before continuation."""
    receipt = json.loads(_regular(root / "receipt.json", 32 << 20))
    files = root / "files"
    _require(files.is_dir() and not files.is_symlink() and script in receipt["files"], "脚本不属于已同步的副本")
    seen = {}
    for item in files.rglob("*"):
        _require(not item.is_symlink(), "工程副本包含链接")
        if item.is_dir():
            continue
        name = item.relative_to(files).as_posix()
        _require(name in receipt["files"], "工程副本新增文件，请检查副作用并重新同步")
        if name == script:
            code = _regular(item, 500000)
            seen[name] = _sha(code)
        else:
            seen[name] = _input_hash(item)
    _require(seen == receipt["files"], "脚本或输入文件已变化，请重新同步")
    _require(b"sci_run_batches" in code, "请在脚本中使用 sci_run_batches")
    return code.decode("utf-8-sig"), seen


def _prepare(root, req, area):
    language = _validate(req)
    script = req["batchScript"]
    mode = "slurm" if req.get("op") == "gpu-submit" else "workstation"
    stamp = _input_stamp(root)
    code, files = _verified_script(root, script)
    _require(stamp == _input_stamp(root), "检查期间输入发生变化")
    scope = [script, files, req["batchPrelude"], req.get("expected"), req.get("sessionScope"), mode]
    identity = _hash_files(scope)
    previous = _record(area)
    status = _progress(area, script, False)
    if "priorAttempt" in req:
        _require(req["priorAttempt"] == status["attempt"], "原计算或断点已变化，请刷新进度")
    if "batchIdentity" in req:
        _require(req["batchIdentity"] == identity and "priorAttempt" in req, "排队期间副本内容或断点已变化")
    if previous:
        _require(previous["identity"] == identity, "授权、脚本或运行环境已改变")
        _require(status["available"], "没有未完成且可校验的断点，请检查已有输出")
    _require(not os.path.lexists(area / req["batchAttempt"]), "该次计算已登记，请刷新进度")
    prelude = req["batchPrelude"].replace(_TOKEN, identity)
    if language == "r":
        argv = ["Rscript", "--vanilla", "-"]
        body = prelude + "\nsci_resuming <- " + str(bool(previous)).upper() + "\n" + code
    else:
        # Slurm can start Python with no exported PATH. Reuse the actual
        # interpreter even when CPython could not resolve its invocation name.
        executable = sys.executable or str(Path("/proc/self/exe").resolve(strict=True))
        argv = [executable, "-I", "-B", "-"]
        body = (prelude + "\nsci_resuming = " + str(bool(previous)) + "\n__file__ = " + repr(script)
                + "\nexec(compile(" + repr(code) + ", __file__, 'exec'))")
    record = dict(identity=identity, attempt=req["batchAttempt"], mode=mode, inputs=_hash_files(files), stamp=stamp)
    return record, argv, body.encode("utf8")


def _save(area, record):
    with tempfile.NamedTemporaryFile(dir=area, delete=False) as out:
        out.write(json.dumps(record).encode())
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, area / "attempt.json")


def _tail(stream):
    stream.seek(max(0, stream.tell() - 65536))
    return stream.read().decode("utf8", "replace")


def _execute(root, req, timeout=None):
    start = time.monotonic()
    area = _folder(root, req["batchScript"])
    area.mkdir(mode=0o700, exist_ok=True)
    with _lock(area) as fd, tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        _require(fd is not None, "原计算仍在运行")
        record, argv, body = _prepare(root, req, area)
        (area / record["attempt"]).touch(exist_ok=False)
        _save(area, record)
        options = dict(pass_fds=(fd,)) if os.name == "posix" else {}
        proc = subprocess.run(argv, input=body, cwd=root / "files", stdout=stdout, stderr=stderr,
                              timeout=timeout, **options)
        record.update(exitCode=proc.returncode, durationMs=round((time.monotonic() - start)*1000))
        if (area / "state.bin").exists():
            record["digest"] = _sha(_regular(area / "state.bin", _LIMIT + 257))
        _save(area, record)
        saved = _progress(area, req["batchScript"], False)
        _require(proc.returncode or saved["finished"], "脚本未完成 sci_run_batches，请核对脚本和进度")
        return dict(exitCode=proc.returncode, stdout=_tail(stdout), stderr=_tail(stderr),
                    durationMs=record["durationMs"], host=socket.gethostname(),
                    checkpoint=saved)


def workstation(path, req):
    language = _validate(req)
    command = ["python3" if language == "python" else "Rscript", "./" + req["batchScript"]]
    _require(req.get("command") == command and not req.get("resumeJob"), "命令与批次脚本不符")
    return dict(_execute(path, req, max(1, min(3600, int(req.get("timeoutSec", 120))))), command=command)


def slurm_script(root, req, previous):
    _validate(req)
    area = _folder(root, req["batchScript"])
    area.mkdir(mode=0o700, exist_ok=True)
    with _lock(area) as fd:
        _require(fd is not None, "原计算仍在运行")
        record = _record(area)
        _require((record["attempt"] if record else None) == previous, "原作业与断点不一致")
        approved, _, _ = _prepare(root, req, area)
    keys = ("op", "batchAttempt", "batchScript", "batchPrelude", "expected", "sessionScope")
    spec = {key: req[key] for key in keys if key in req}
    spec.update(batchIdentity=approved["identity"], priorAttempt=previous)
    return ("#!/bin/sh\nset -eu\numask 077\nexec python3 -I -B - <<'SCIAUTO_REMOTE_BATCH'\n"
            + _source() + "\nresult = _execute(Path.cwd(), " + ascii(spec) + ")\n"
            + "print(result['stdout'],end='')\nprint(result['stderr'],file=sys.stderr,end='')\n"
            + "sys.exit(result['exitCode'])\nSCIAUTO_REMOTE_BATCH\n")
