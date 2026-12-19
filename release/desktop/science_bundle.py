"""Offline, explicit wheel transfers for a new project venv. No active environment edits.

Run with trusted CPython 3.11+ and pip 22.3+. Export and verification resolve
dependencies from a private local snapshot without installing anything. Import
executes the trusted wheels as the current user. A venv is not an OS sandbox.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from email.parser import BytesParser
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
import zipfile


LOCK = "science-lock.json"
READY = "sciauto-science-ready.json"
SCIENCE = {"numpy", "scipy", "pandas", "matplotlib"}
NOTEBOOK = {"nbformat", "jupyter-client", "ipykernel"}
INTERPRETER = "Scripts/python.exe" if os.name == "nt" else "bin/python"
MAX_BYTES = 2 * 1024 ** 3
MAX_WHEELS = 256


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
    _run(directory, [sys.executable, "-IB", "-m", "venv", "--without-pip", str(venv)], "创建独立环境")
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


def export_bundle(wheels, directory, *, notebook=False, trusted=False):
    _require(trusted, "请先确认所有 wheel 来源可信且不含私人数据。")
    source, directory = _local(wheels), _local(directory, new=True)
    _require(not directory.is_relative_to(source), "输出必须位于输入目录之外。")
    with TemporaryDirectory(dir=directory.parent) as tmp:
        folder = Path(tmp)
        lock = _snapshot(source, folder, notebook, False)
        _resolve(folder, lock)
        data = _encoded(lock)
        directory.mkdir()
        for row in lock["wheels"]:
            (folder / row["file"]).rename(directory / row["file"])
        (directory / LOCK).write_bytes(data)
    return _result("export", _sha(data), lock)


@contextmanager
def _verified(directory, digest):
    source = _local(directory)
    data = _read(source / LOCK)
    _require(_sha(data) == digest, "组件清单摘要不匹配。")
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


def import_bundle(directory, digest, venv, *, trusted=False):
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
        with (target / READY).open("xb") as handle:
            handle.write(_encoded(result))
    return result


def check_bundle(directory, digest, venv):
    target = _local(venv)
    _require(json.loads(_read(target / READY))["sha256"] == digest, "未找到匹配的导入回执。")
    with _verified(directory, digest) as (folder, lock):
        probe = _probe(folder, target, lock)
        return _result("check", digest, lock, python=INTERPRETER, checks=probe)


def main(argv=None):
    parser = argparse.ArgumentParser(description="转移可信的本机科研 Python 组件，不包含项目、凭据或已安装环境。")
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("export", "verify", "import", "check"):
        sub = actions.add_parser(action)
        sub.add_argument("directory", type=Path)
        if action == "export":
            sub.add_argument("--wheels", type=Path, required=True)
            sub.add_argument("--notebook", action="store_true")
        else:
            sub.add_argument("--sha256", type=str.lower, required=True)
        if action in ("import", "check"):
            sub.add_argument("--venv", type=Path, required=True)
        if action in ("export", "import"):
            sub.add_argument("--trusted-wheels", required=True, action="store_true",
                             help="仅使用经确认可信且无私密数据的 wheel。导入时执行本机代码。")
    args = parser.parse_args(argv)
    if args.action == "export":
        result = export_bundle(args.wheels, args.directory, notebook=args.notebook, trusted=args.trusted_wheels)
    elif args.action == "verify":
        result = verify_bundle(args.directory, args.sha256)
    elif args.action == "import":
        result = import_bundle(args.directory, args.sha256, args.venv, trusted=args.trusted_wheels)
    else:
        result = check_bundle(args.directory, args.sha256, args.venv)
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        message = str(exc) if type(exc) is ValueError else "请核对组件、可信摘要、磁盘空间和目录权限。"
        sys.exit("科研组件操作失败，" + message)
