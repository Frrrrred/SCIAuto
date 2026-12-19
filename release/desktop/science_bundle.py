"""Offline, explicit wheel transfers for a new project venv. No active environment edits.

Run with trusted CPython 3.11+ and pip 22.3+. Export and verification resolve
dependencies from a private local snapshot without installing anything. Import
executes the trusted wheels as the current user. A venv is not an OS sandbox.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from contextvars import ContextVar
from email.parser import BytesParser
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
import time
import zipfile


LOCK = "science-lock.json"
# R14 CPython 3.13, Windows AMD64. This pins the complete 45-wheel manifest.
# Never obtain a pin from the kit being checked, including adjacent files.
BUILTIN_MANIFESTS = frozenset({"0785196b0e457a72302eff62a2a16e19bc9dd132533ee2c4c69162b7146d1267"})
VERIFICATION_SUFFIX = ".science-trust.json"
READY = "sciauto-science-ready.json"
SCIENCE = {"numpy", "scipy", "pandas", "matplotlib"}
NOTEBOOK = {"nbformat", "jupyter-client", "ipykernel"}
INTERPRETER = "Scripts/python.exe" if os.name == "nt" else "bin/python"
MAX_BYTES = 2 * 1024 ** 3
MAX_WHEELS = 256
_DESKTOP = ContextVar("desktop", default=False)
_CANDIDATE = "science-candidate.json"
_ACTIVE = "science-selection.json"
_ERRORS = (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, subprocess.SubprocessError,
           RecursionError, OverflowError)


def _progress(message):
    if _DESKTOP.get():
        print("PROGRESS " + message, file=sys.stderr, flush=True)


def _require(valid, message):
    if not valid:
        raise ValueError(message)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("ascii")


def _profile():
    return dict(python=f"{sys.version_info.major}.{sys.version_info.minor}",
                abi=sysconfig.get_config_var("SOABI"), platform=sysconfig.get_platform(),
                implementation=sys.implementation.name)


def _local(path, *, new=False):
    path = Path(path).absolute()
    _require(len(path.drive) <= 2 and ".." not in path.parts, "请提供本地绝对路径。")
    for item in reversed(path.parents):
        _plain(item, directory=True)
    if new:
        if os.path.lexists(path):
            raise FileExistsError("请使用不存在的新目录。")
    else:
        _plain(path, directory=True)
    return path


def _plain(path, directory=False):
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    _require(valid and not reparse, "请使用本地普通目录和文件，不能使用链接。")
    return info.st_size


def _read(path):
    _require(_plain(path) <= 1 << 20, "组件清单过大。")
    return path.read_bytes()


def _key(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _metadata(path):
    with zipfile.ZipFile(path) as archive:
        entries = [p for p in archive.infolist() if p.filename.endswith(".dist-info/METADATA")]
        _require(len(entries) == 1 and entries[0].file_size <= 2 << 20, "缺少唯一的 wheel 元数据。")
        metadata = BytesParser().parsebytes(archive.read(entries[0]), headersonly=True)
    name, version = metadata["Name"], metadata["Version"]
    _require(name and version and _key(name) == _key(path.name.split("-")[0]), "包名与文件不一致。")
    _require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name)
             and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+!-]*", version), "包名或版本无效。")
    for requirement in metadata.get_all("Requires-Dist", []):
        _require("@" not in requirement and "://" not in requirement, "不接受包含 URL 的依赖声明。")
    return _key(name), version


def _copy(src, dest, limit):
    size = _plain(src)
    _require(0 < size <= limit, "组件为空或总大小超过 2 GiB。")
    digest = hashlib.sha256()
    with src.open("rb") as reader, dest.open("xb") as writer:
        while data := reader.read(1 << 20):
            _require(writer.tell() + len(data) <= size, "复制时文件发生变化。")
            digest.update(data)
            writer.write(data)
        _require(writer.tell() == size, "组件复制不完整。")
    return size, digest.hexdigest()


def _snapshot(source, folder, notebook, importing):
    rows = []
    seen = set()
    remaining = MAX_BYTES
    for path in source.iterdir():
        if importing and path.name == LOCK:
            continue
        _require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+!-]{1,239}\.whl", path.name),
                 "请使用仅包含已选 wheel 文件的目录。")
        _require(len(rows) < MAX_WHEELS, "组件文件数量超限。")
        copy = folder / path.name
        size, digest = _copy(path, copy, remaining)
        remaining -= size
        name, version = _metadata(copy)
        _require(name not in seen, f"重复组件 {name}")
        seen.add(name)
        rows.append(dict(file=path.name, name=name, version=version, sha256=digest, bytes=size))
    missing = (SCIENCE | (NOTEBOOK if notebook else set())) - seen
    _require(not missing, "缺少组件 " + ", ".join(sorted(missing)))
    return dict(schemaVersion=1, profile=_profile(), notebook=notebook,
                wheels=sorted(rows, key=lambda row: row["name"]))


def _run(folder, command, phase):
    # No caller's PIP_*, PYTHON*, package registry, shell or model credentials.
    _progress(phase)
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE")
           if k in os.environ}
    with TemporaryDirectory() as tmp:
        env.update(PIP_CONFIG_FILE=os.devnull, TEMP=tmp, TMP=tmp, TMPDIR=tmp, HOME=tmp,
                   USERPROFILE=tmp, APPDATA=tmp, LOCALAPPDATA=tmp, MPLCONFIGDIR=tmp,
                   JUPYTER_CONFIG_DIR=tmp, IPYTHONDIR=tmp)
        result = subprocess.run(command, cwd=folder, env=env, capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=300)
    _require(result.returncode == 0, f"{phase}失败，请核对运行时、包版本和完整依赖。")
    return result.stdout


def _pip(venv=None):
    flags = ["--python", str(venv / INTERPRETER)] if venv else []
    return [sys.executable, "-IB", "-m", "pip", "--isolated", "--disable-pip-version-check",
            "--no-cache-dir", "--no-input", *flags]


def _requirements(folder, lock):
    # Generated from restricted fields only. No URLs, external indexes or sdist builds.
    req = folder / "requirements.txt"
    lines = [f"{r['name']}=={r['version']} --hash=sha256:{r['sha256']}" for r in lock["wheels"]]
    req.write_text("\n".join(lines) + "\n", encoding="ascii")
    return ["install", "--no-index", "--only-binary=:all:", "--find-links=.",
            "--require-hashes", "-r", req.name]


def _resolve(folder, lock):
    args = [*_pip(), *_requirements(folder, lock), "--ignore-installed", "--dry-run"]
    _run(folder, args, "离线依赖预检")


def _install(directory, venv, lock):
    _run(directory, [sys.executable, "-IB", "-m", "venv", "--without-pip", "--copies", str(venv)], "创建独立环境")
    pip = _pip(venv)
    _run(directory, [*pip, *_requirements(directory, lock), "--no-deps", "--no-compile"], "离线安装")
    _run(directory, [*pip, "check"], "依赖检查")


_PROBE = """
import importlib.metadata, io, json, re, sys
from pathlib import Path
assert Path(sys.prefix).resolve() == Path(sys.argv[1]).resolve() and sys.prefix != sys.base_prefix
import numpy as np
import scipy.linalg
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
x = pd.Series([3, 7]).to_numpy()
assert np.allclose(scipy.linalg.solve([[1,1],[1,3]], x), [1,2])
fig = Figure()
fig.subplots().plot(x)
png = io.BytesIO()
FigureCanvasAgg(fig).print_png(png)
assert png.getvalue().startswith(b'\\x89PNG\\r\\n\\x1a\\n')
if sys.argv[2] == 'notebook':
    import nbformat, ipykernel, jupyter_client
    doc = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell('1+1')])
    copy = nbformat.reads(nbformat.writes(doc), as_version=4)
    nbformat.validate(copy)
    assert copy.cells[0].source == '1+1'
rows = [(re.sub('[-_.]+', '-', item.name).lower(), item.version) for item in importlib.metadata.distributions()]
assert len(rows) == len(dict(rows))
print(json.dumps(dict(rows)))
"""


def _probe(folder, venv, lock):
    mode = "notebook" if lock["notebook"] else "science"
    out = _run(folder, [str(venv / INTERPRETER), "-IB", "-c", _PROBE, str(venv), mode], "计算与绘图复核")
    expected = {r["name"]: r["version"] for r in lock["wheels"]}
    _require(json.loads(out) == expected, "环境已发生变化，包清单与锁定版本不一致。")
    return dict(linearSolve=True, png=True, notebookRoundTrip=lock["notebook"])


def _result(action, digest, lock, **extra):
    return dict(action=action, sha256=digest, profile=lock["profile"], packages=len(lock["wheels"]),
                notebook=lock["notebook"], **extra)


class _VerificationRequired(ValueError):
    """No independently trusted source was supplied for a custom kit."""


def _verification_bytes(digest):
    return _encoded(dict(schemaVersion=1, kind="sciauto-science-verification", manifestSHA256=digest))


def _verification_path(directory, filename):
    path = Path(filename).absolute()
    _require(not path.is_relative_to(directory), "请选择组件包外独立提供的校验文件。")
    _require(path.suffix.lower() == ".json" and ":" not in path.name, "请选择有效的独立校验文件。")
    _local(path.parent)
    return path


def _read_verification(directory, filename):
    path = _verification_path(directory, filename)
    message = "校验文件无效，请向发布者单独获取对应文件。"
    _require(_plain(path) <= 2048, message)
    raw = path.read_bytes()
    data = json.loads(raw)
    digest = data.get("manifestSHA256") if isinstance(data, dict) else None
    _require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest), message)
    _require(raw == _verification_bytes(digest), message)
    return digest


def _trusted_manifest(directory, explicit, verification_file):
    if explicit is not None:
        _require(not verification_file and re.fullmatch("[0-9a-f]{64}", explicit), "请只选择一种校验方式。")
        return explicit, "explicit"
    source = _local(directory)
    if verification_file:
        return _read_verification(source, verification_file), "file"
    actual = _sha(_read(source / LOCK))
    if actual not in BUILTIN_MANIFESTS:
        raise _VerificationRequired("未匹配内置组件清单。自定义包请选择从可信渠道单独获取的校验文件。")
    return actual, "builtin"


def export_bundle(wheels, directory, *, notebook=False, trusted=False, verification_file=None):
    _require(trusted, "请先确认所有 wheel 来源可信且不含私人数据。")
    source, directory = _local(wheels), _local(directory, new=True)
    _require(not directory.is_relative_to(source), "输出必须位于输入目录之外。")
    proof = _verification_path(directory, verification_file or directory.with_name(directory.name + VERIFICATION_SUFFIX))
    _require(not proof.is_relative_to(source), "请在输入目录之外保存独立校验文件。")
    _local(proof, new=True)
    with TemporaryDirectory(dir=directory.parent) as tmp:
        folder = Path(tmp)
        lock = _snapshot(source, folder, notebook, False)
        _resolve(folder, lock)
        data = _encoded(lock)
        directory.mkdir()
        for row in lock["wheels"]:
            (folder / row["file"]).rename(directory / row["file"])
        (directory / LOCK).write_bytes(data)
    digest = _sha(data)
    # Send separately through a trusted channel. The file is not a signature.
    with proof.open("xb") as handle:
        handle.write(_verification_bytes(digest))
    return _result("export", digest, lock, verificationFile=proof.name)


@contextmanager
def _verified(directory, digest):
    _progress("核对系统平台和清单，逐个校验组件文件")
    source = _local(directory)
    data = _read(source / LOCK)
    _require(_sha(data) == digest, "组件包与可信清单不匹配，请重新获取对应组件包。")
    parsed = json.loads(data)
    _require(parsed["profile"] == _profile(), "请使用对应平台、Python 次版本和 ABI。")
    _require(isinstance(parsed["notebook"], bool), "组件清单无效。")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        lock = _snapshot(source, folder, parsed["notebook"], True)
        _require(_encoded(lock) == data, "组件与原始清单不符。")
        _resolve(folder, lock)
        yield folder, lock


def verify_bundle(directory, digest):
    with _verified(directory, digest) as (_, lock):
        return _result("verify", digest, lock)


def import_bundle(directory, digest, venv, *, trusted=False, retain_lock=False, trust_source=None):
    _require(trusted, "导入会执行所选组件，请先确认来源可信。")
    target = _local(venv, new=True)
    _require(not target.is_relative_to(_local(directory)), "请在组件包之外创建项目环境。")
    with _verified(directory, digest) as (folder, lock):
        # Venv launchers contain absolute paths. Create in place, never rename it
        # or switch a project here. Failed imports have no readiness receipt.
        target.mkdir()
        _install(folder, target, lock)
        probe = _probe(folder, target, lock)
        result = _result("import", digest, lock, python=INTERPRETER, checks=probe)
        if trust_source is not None:
            result["trustSource"] = trust_source
        if retain_lock:
            with (target / LOCK).open("xb") as handle:
                handle.write(_encoded(lock))
        with (target / READY).open("xb") as handle:
            handle.write(_encoded(result))
    return result


def check_bundle(directory, digest, venv):
    target = _local(venv)
    _require(json.loads(_read(target / READY))["sha256"] == digest, "未找到匹配的导入回执。")
    with _verified(directory, digest) as (folder, lock):
        probe = _probe(folder, target, lock)
        return _result("check", digest, lock, python=INTERPRETER, checks=probe)


@contextmanager
def _desktop_writer(state):
    """A kernel lock is released on process exit, including interrupted imports."""
    path = state / "science-writer.lock"
    if os.path.lexists(path):
        _plain(path)
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("另一个窗口正在管理组件，完成后请刷新重试。") from exc
        yield


def _save_pointer(state, name, entry):
    # Only replace a pointer we own. Never rename, overwrite, or delete a venv.
    path = state / name
    if os.path.lexists(path):
        _plain(path)
    with TemporaryDirectory(dir=state) as tmp:
        pending = Path(tmp) / name
        with pending.open("xb") as handle:
            handle.write(_encoded(entry))
            handle.flush()
            os.fsync(handle.fileno())
        pending.replace(path)


def _pointer(state, name):
    path = state / name
    try:
        raw = _read(path)
    except FileNotFoundError:
        return None
    record = json.loads(raw)
    if record is None and name == _ACTIVE:
        return None
    _require(re.fullmatch("env-[a-f0-9]{16}", record["id"]), "环境标识异常，请重新导入。")
    _require(re.fullmatch("[0-9a-f]{64}", record["sha256"]), "组件记录异常，请重新导入。")
    return record


def _stamp(target):
    launcher = target / INTERPRETER
    _plain(launcher.parent, directory=True)
    _require(_plain(launcher) < 32 << 20, "解释器文件异常，请重新导入。")
    return dict(launcher=_sha(launcher.read_bytes()), config=_sha(_read(target / "pyvenv.cfg")),
                receipt=_sha(_read(target / READY)))


def _bound(state, entry):
    target = _local(state / "science" / entry["id"])
    data = _read(target / LOCK)
    _require(_sha(data) == entry["sha256"] and _stamp(target) == entry["stamp"],
             "组件清单、解释器或回执已变化，请重新导入。")
    # The workbench may itself use a different Python minor version. Import
    # already checked the wheel tags against the interpreter that made this venv.
    return target, json.loads(data)


def _health_name(entry):
    return entry["id"] + ".check.json"


def _require_healthy(state, entry):
    try:
        raw = _read(state / "science" / _health_name(entry))
    except FileNotFoundError:
        return  # The original import receipt is still authoritative.
    _require(json.loads(raw) is True, "上次复核失败，请再次复核或切回原有解释器。")


def desktop_python(state):
    """Read the active pointer only. An invalid selection must never silently change runtimes."""
    try:
        try:
            current = _pointer(_local(state), _ACTIVE)
        except FileNotFoundError:
            return None
        if current is None:
            return None
        target, _ = _bound(state, current)
        _require_healthy(state, current)
        return str(target / INTERPRETER)
    except _ERRORS:
        return ""


def _desktop_item(state, name):
    entry = lock = None
    broken = False
    try:
        entry = _pointer(state, name)
        if entry:
            _, lock = _bound(state, entry)
            _require_healthy(state, entry)
    except _ERRORS:
        broken = True
    return entry or {}, lock or {}, broken


def _environment_name(entry):
    created = entry.get("createdAt")
    if isinstance(created, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", created):
        return "科研环境 " + created
    return ""  # R15 pointers have no display name.


def _desktop_status(state):
    # A failed check of candidate B does not revoke the still-running selection A.
    candidate, lock, broken = _desktop_item(state, _CANDIDATE)
    current, _, invalid = _desktop_item(state, _ACTIVE)
    overridden = bool(os.environ.get("SCIAUTO_PYTHON", "").strip())
    active = bool(current and not invalid and not overridden)
    selected = bool(candidate and candidate == current)
    status = "ready" if lock else "missing"
    if selected and active:
        status = "active"
    if broken or invalid:
        status = "broken"
    digest = candidate.get("sha256", "")
    return dict(status=status, installed=bool(lock), selected=selected, active=active, overridden=overridden,
                activeName=_environment_name(current), candidateName=_environment_name(candidate),
                candidateId=candidate.get("id", ""),
                sha256=digest, candidateSha256=digest, activeSha256=current.get("sha256", ""),
                packages=len(lock.get("wheels", ())), notebook=lock.get("notebook", False))


def _import_candidate(args, digest, source):
    _require(args.trusted_wheels, "请确认离线组件来源可信后再导入。")
    root = args.state / "science"
    root.mkdir(exist_ok=True)
    target = _local(root) / ("env-" + secrets.token_hex(8))
    result = import_bundle(args.bundle, digest, target, trusted=True, retain_lock=True, trust_source=source)
    entry = dict(id=target.name, sha256=result["sha256"], stamp=_stamp(target),
                 createdAt=time.strftime("%Y-%m-%d %H:%M:%S"))
    _bound(args.state, entry)
    _save_pointer(args.state, _CANDIDATE, entry)
    return result


def _review_candidate(args):
    # Called under _desktop_writer. Two imports of identical wheels have different IDs.
    candidate = _pointer(args.state, _CANDIDATE)
    _require(candidate and candidate["sha256"] == args.sha256, "待选组件已变化，请刷新并重新核对。")
    _require(args.expected_candidate_id is None or candidate["id"] == args.expected_candidate_id,
             "候选环境已更换，请刷新并重新选择。")
    target, lock = _bound(args.state, candidate)
    try:
        with TemporaryDirectory() as tmp:
            _run(tmp, [*_pip(target), "check"], "依赖检查")
            _probe(tmp, target, lock)
        _bound(args.state, candidate)
    except _ERRORS:
        _save_pointer(target.parent, _health_name(candidate), False)
        raise
    _require(_pointer(args.state, _CANDIDATE) == candidate, "复核期间候选环境已更换，请刷新后重试。")
    _save_pointer(target.parent, _health_name(candidate), True)
    if args.operation == "activate":
        _save_pointer(args.state, _ACTIVE, candidate)
    return lock, candidate["id"]


_DEPENDENCIES = "sciauto-science-dependencies"
_DEPENDENCY_ACTIONS = ("export-lock", "compare-lock", "reproduce")
_INVALID_LOCK = "依赖清单格式或内容无效，请从已复核的科研环境重新导出。"


def _portable(lock, digest):
    # Only portable package evidence. Never export launcher/configuration paths,
    # wheel locations, index URLs, host variables, receipts, or local identities.
    rows = [{key: row[key] for key in ("name", "version", "sha256")} for row in lock["wheels"]]
    return dict(schemaVersion=1, kind=_DEPENDENCIES, profile=lock["profile"],
                notebook=lock["notebook"], manifestSHA256=digest, packages=rows)


def _check_platform(profile):
    _require(set(profile) == {"implementation", "python", "platform", "abi"}, _INVALID_LOCK)
    _require(re.fullmatch(r"3\.[0-9]{1,2}", profile["python"]), _INVALID_LOCK)
    for key in ("implementation", "platform", "abi"):
        if key != "abi" or profile[key] is not None:
            _require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", profile[key]), _INVALID_LOCK)


def _check_packages(rows, notebook):
    _require(isinstance(rows, list) and 0 < len(rows) <= MAX_WHEELS, _INVALID_LOCK)
    names = []
    for row in rows:
        _require(set(row) == {"name", "version", "sha256"}, _INVALID_LOCK)
        _require(re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)*", row["name"]), _INVALID_LOCK)
        _require(re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._+!-]{0,239}", row["version"]), _INVALID_LOCK)
        _require(re.fullmatch("[a-f0-9]{64}", row["sha256"]), _INVALID_LOCK)
        names.append(row["name"])
    required = SCIENCE | (NOTEBOOK if notebook else set())
    _require(names == sorted(set(names)) and required.issubset(names), _INVALID_LOCK)


def _check_dependencies(doc):
    fields = {"schemaVersion", "kind", "manifestSHA256", "profile", "notebook", "packages"}
    _require(set(doc) == fields and doc["kind"] == _DEPENDENCIES, _INVALID_LOCK)
    _require(type(doc["schemaVersion"]) is int and doc["schemaVersion"] == 1, _INVALID_LOCK)
    _require(re.fullmatch("[a-f0-9]{64}", doc["manifestSHA256"]), _INVALID_LOCK)
    _require(isinstance(doc["notebook"], bool), _INVALID_LOCK)
    _check_platform(doc["profile"])
    _check_packages(doc["packages"], doc["notebook"])


def _dependency_path(args):
    path = args.lock_file.absolute()
    _require(path.suffix.lower() == ".json" and ":" not in path.name, "请选择本地 JSON 依赖清单。")
    _local(path.parent)
    return path


def _export_lock_path(args):
    path = _dependency_path(args)
    _require(not path.is_relative_to(args.state), "请选择工作台状态目录之外的文件。")
    _require(not os.path.lexists(path), "目标已存在，请选择新文件。")
    for parent in path.parents:
        _require(parent.name.rstrip(" .").casefold() != ".sciauto", "请在工程控制目录之外保存依赖清单。")
        _require(not os.path.lexists(parent / "pyvenv.cfg"), "请在 Python 环境之外保存依赖清单。")
        _require(not (os.path.lexists(parent / "manifest.json") and os.path.lexists(parent / "payload")),
                 "不能在冷备快照内写入依赖清单。")
        _require(not os.path.lexists(parent / LOCK), "请在离线组件包之外保存依赖清单。")
    return path


def _export_dependencies(args):
    _export_lock_path(args)
    with _desktop_writer(args.state):
        lock, candidate_id = _review_candidate(args)
        doc = _portable(lock, args.sha256)
        _check_dependencies(doc)
        raw = _encoded(doc)
        status = _desktop_status(args.state)
        _require(status["candidateId"] == candidate_id and status["candidateSha256"] == args.sha256,
                 "候选环境已发生变化，请刷新后重试。")
        with _export_lock_path(args).open("xb") as stream:
            stream.write(raw)
    return dict(status, lockSha256=_sha(raw), profile=doc["profile"])


def _dependency_diff(doc, actual):
    expected = {item["name"]: item for item in doc["packages"]}
    found = {item["name"]: item for item in actual["packages"]}
    shared = expected.keys() & found.keys()
    changed = {name for name in shared if expected[name]["version"] != found[name]["version"]}
    counts = dict(missing=len(expected.keys() - found.keys()), extra=len(found.keys() - expected.keys()),
                  version=len(changed), artifact=sum(expected[n] != found[n] for n in shared - changed))
    return ("match" if doc == actual else "different"), counts


def _local_match(state, name, doc):
    if name == _ACTIVE and os.environ.get("SCIAUTO_PYTHON", "").strip():
        return "overridden", None
    entry, lock, broken = _desktop_item(state, name)
    if broken or not entry:
        return ("broken" if broken else "missing"), None
    return _dependency_diff(doc, _portable(lock, entry["sha256"]))


def _compare_dependencies(args, doc, lock_digest):
    report = _desktop_status(args.state)
    report.update(lockSha256=lock_digest, profile=doc["profile"], notebook=doc["notebook"],
                  packages=len(doc["packages"]), compatible=doc["profile"] == _profile(),
                  bundleMatch="missing", bundleDiff=None, bundleSha256="", trustSource="")
    report["activeMatch"], report["activeDiff"] = _local_match(args.state, _ACTIVE, doc)
    report["candidateMatch"], report["candidateDiff"] = _local_match(args.state, _CANDIDATE, doc)
    _require(args.bundle or not args.verification_file, "请选择要核对的组件包。")
    if args.bundle:
        digest, source = _trusted_manifest(args.bundle, None, args.verification_file)
        with _verified(args.bundle, digest) as (_, lock):
            report["bundleMatch"], report["bundleDiff"] = _dependency_diff(doc, _portable(lock, digest))
        report.update(bundleSha256=digest, trustSource=source)
    report["canReproduce"] = report["compatible"] and report["bundleMatch"] == "match"
    return report


def _reproduce(args, doc, lock_digest):
    _require(args.trusted_wheels, "请确认离线组件来源可信后再复现。")
    _require(doc["profile"] == _profile(), "请在相同平台、Python 次版本和 ABI 上复现。")
    _require(args.expected_lock_sha256 == lock_digest, "依赖清单已变化，请重新比对。")
    # A reproduction document is a request, never an independent trust anchor.
    digest, source = _trusted_manifest(args.bundle, None, args.verification_file)
    _require(args.expected_sha256 == digest == doc["manifestSHA256"], "组件包与已比对的清单不一致。")
    raw = _read(_local(args.bundle) / LOCK)
    _require(_sha(raw) == digest and _portable(json.loads(raw), digest) == doc, "组件依赖不一致，请重新比对。")
    with _desktop_writer(args.state):
        # Re-snapshot and verify every wheel under the same pin, then probe before publishing the candidate.
        result = _import_candidate(args, digest, source)
        return {**_desktop_status(args.state), **result, "bundleSha256": digest, "lockSha256": lock_digest}


def _dependencies(args):
    if args.operation == "export-lock":
        return _export_dependencies(args)
    raw = _read(_dependency_path(args))
    doc = json.loads(raw)
    _check_dependencies(doc)
    _require(_encoded(doc) == raw, _INVALID_LOCK)
    if args.operation == "compare-lock":
        return _compare_dependencies(args, doc, _sha(raw))
    return _reproduce(args, doc, _sha(raw))


def _desktop_transfer(args):
    digest, source = _trusted_manifest(args.bundle, args.sha256, args.verification_file)
    if args.operation == "verify":
        result = verify_bundle(args.bundle, digest)
        return {**_desktop_status(args.state), **result, "trustSource": source}
    # The old CLI supplied its own independent pin. New dialogs bind the user's
    # confirmation to the previous verification, then check the input again.
    if source != "explicit" or args.expected_sha256 is not None:
        _require(args.expected_sha256 == digest, "所选组件或校验文件已变化，请重新校验后再导入。")
    with _desktop_writer(args.state):
        result = _import_candidate(args, digest, source)
        return {**_desktop_status(args.state), **result}


def _desktop_action(args):
    args.state = _local(args.state)
    if args.operation in _DEPENDENCY_ACTIONS:
        return _dependencies(args)
    if args.operation == "status":
        return _desktop_status(args.state)
    if args.operation in ("verify", "import"):
        return _desktop_transfer(args)
    with _desktop_writer(args.state):
        if args.operation == "reset":
            _save_pointer(args.state, _ACTIVE, None)
        else:
            _review_candidate(args)
        return _desktop_status(args.state)


def _desktop_cli(args):
    token = _DESKTOP.set(True)
    try:
        result = _desktop_action(args)
    except _ERRORS as exc:
        code = "verification_required" if isinstance(exc, _VerificationRequired) else "operation_failed"
        message = str(exc) if type(exc) in (ValueError, _VerificationRequired) else "请检查本地路径、磁盘空间与读写权限后重试。"
        print(json.dumps(dict(ok=False, action=args.operation, status="broken", message=message, errorCode=code)))
        raise SystemExit(1) from exc
    finally:
        _DESKTOP.reset(token)
    message = {
        "status": "导入后请复核并选用。现有内核不会重启。",
        "verify": "清单与依赖核验通过。",
        "import": "导入与计算复核通过。选用后对新建本地 Python 任务生效。",
        "check": "依赖、计算、绘图与包清单复核通过。",
        "activate": "已保存选择。已运行的任务与内核不变。",
        "reset": "已切回原有解释器，保留已导入环境。",
        "export-lock": "候选环境复核通过，已导出依赖清单。清单不含安装包。",
        "compare-lock": "已比对本机受管环境记录。实际运行能力请单独复核。",
        "reproduce": "已在新环境复现并通过计算复核。尚未选用，原环境保留。",
    }[args.operation]
    if result["status"] == "broken" and args.operation not in _DEPENDENCY_ACTIONS:
        message = "组件状态异常，请再次复核、重新导入或切回原有解释器。"
    print(json.dumps(dict(result, ok=True, action=args.operation, message=message)))


def _desktop_args(actions):
    desktop = actions.add_parser("desktop")
    operations = desktop.add_subparsers(dest="operation", required=True)
    _dependency_args(operations)
    for action in ("status", "verify", "import", "check", "activate", "reset"):
        sub = operations.add_parser(action)
        sub.add_argument("--state", type=Path, required=True)
        if action in ("verify", "import"):
            sub.add_argument("--bundle", type=Path, required=True)
            sub.add_argument("--verification-file", type=Path)
            sub.add_argument("--sha256", type=str.lower)
        elif action in ("check", "activate"):
            sub.add_argument("--sha256", type=str.lower, required=True)
            sub.add_argument("--expected-candidate-id")
        if action == "import":
            sub.add_argument("--expected-sha256", type=str.lower)
            sub.add_argument("--trusted-wheels", action="store_true")


def _dependency_args(operations):
    for action in _DEPENDENCY_ACTIONS:
        sub = operations.add_parser(action)
        sub.add_argument("--state", type=Path, required=True)
        sub.add_argument("--lock-file", type=Path, required=True)
        if action == "export-lock":
            sub.add_argument("--sha256", type=str.lower, required=True)
            sub.add_argument("--expected-candidate-id")
        else:
            sub.add_argument("--bundle", type=Path, required=action == "reproduce")
            sub.add_argument("--verification-file", type=Path)
        if action == "reproduce":
            sub.add_argument("--expected-sha256", type=str.lower, required=True)
            sub.add_argument("--expected-lock-sha256", type=str.lower, required=True)
            sub.add_argument("--trusted-wheels", action="store_true")


def _bundle_action(args):
    if args.action == "export":
        return export_bundle(args.wheels, args.directory, notebook=args.notebook, trusted=args.trusted_wheels,
                             verification_file=args.verification_file)
    digest, source = _trusted_manifest(args.directory, args.sha256, args.verification_file)
    if args.action == "verify":
        result = verify_bundle(args.directory, digest)
    elif args.action == "import":
        return import_bundle(args.directory, digest, args.venv, trusted=args.trusted_wheels,
                             trust_source=source if source != "explicit" else None)
    else:
        result = check_bundle(args.directory, digest, args.venv)
    return result if source == "explicit" else dict(result, trustSource=source)


def main(argv=None):
    parser = argparse.ArgumentParser(description="转移可信的本机科研 Python 组件，不包含项目、凭据或已安装环境。")
    actions = parser.add_subparsers(dest="action", required=True)
    _desktop_args(actions)
    for action in ("export", "verify", "import", "check"):
        sub = actions.add_parser(action)
        sub.add_argument("directory", type=Path)
        sub.add_argument("--verification-file", type=Path, help="包外独立校验文件。请通过可信渠道单独交付。")
        if action == "export":
            sub.add_argument("--wheels", type=Path, required=True)
            sub.add_argument("--notebook", action="store_true")
        else:
            sub.add_argument("--sha256", type=str.lower)
        if action in ("import", "check"):
            sub.add_argument("--venv", type=Path, required=True)
        if action in ("export", "import"):
            sub.add_argument("--trusted-wheels", required=True, action="store_true",
                             help="仅使用经确认可信且无私密数据的 wheel。导入时执行本机代码。")
    args = parser.parse_args(argv)
    if args.action == "desktop":
        return _desktop_cli(args)
    print(json.dumps(_bundle_action(args)))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        message = str(exc) if type(exc) in (ValueError, _VerificationRequired) else "请核对组件、独立校验文件、磁盘空间和目录权限。"
        sys.exit("科研组件操作失败，" + message)
