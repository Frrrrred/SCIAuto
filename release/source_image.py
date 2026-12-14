"""Build and read back the single-layer SCIAuto source image using the local Docker engine."""
import argparse
import gzip
import hashlib
import io
import json
import os
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import subprocess
import tarfile


if __package__:
    from .report_privacy import redact
else:
    from report_privacy import redact
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench import member_io, rule_files, scoped_handles


ENGINE = "npipe:////./pipe/dockerDesktopLinuxEngine"
PREFIX = "sciauto/source/"
LIMIT = 8 << 20


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def members(root):
    with member_io.directory(root) as top:
        root_key = rule_files.identity(os.fstat(top))
    result = {}
    total = 0

    def read(name, parent=None):
        nonlocal total
        with member_io.open_file(root, name, root_key, expected_parent=parent) as source:
            size = os.fstat(source.fileno()).st_size
            if size > LIMIT - total:
                raise ValueError("source image input exceeds layer limit")
            data = source.read(size + 1)
            if len(data) != size:
                raise ValueError("source image input changed")
        result[name] = data
        total += size

    def collect(folder, recursive):
        with member_io.directory(root, folder.split("/"), root_key) as parent:
            before = os.fstat(parent)
            for name, flags in sorted(scoped_handles.entries(parent)):
                if name in (".", "..") or (not recursive and not name.endswith(".py")):
                    continue
                if flags & scoped_handles.REPARSE:
                    raise PermissionError("redirected source image input")
                path = folder + "/" + name
                if flags & scoped_handles.DIRECTORY:
                    if recursive:
                        collect(path, True)
                else:
                    read(path, parent)
            with member_io.directory(root, folder.split("/"), root_key) as fresh:
                if rule_files.signature(before) != rule_files.signature(os.fstat(fresh)):
                    raise PermissionError("source image directory changed")

    read("LICENSE")
    collect("sciauto", False)
    for name in ("__init__", "project", "models", "jobs", "frozen_worker", "identity", "wire"):
        read("workbench/" + name + ".py")
    for name in ("version.py", "reader.cpp", "broker.cpp", "win.hpp", "build.py"):
        read("worker/" + name)
    collect("third_party/hacl/source", True)
    read("third_party/hacl/CPython-LICENSE")
    return dict(sorted(result.items()))


def regular_members(stream, *, outer):
    result, seen = {}, set()
    for member in stream:
        path = PurePosixPath(member.name)
        name = path.as_posix()
        if (path.is_absolute() or ".." in path.parts or not path.parts or
            not all(re.fullmatch(r"[A-Za-z0-9_.-]+",part) and not part.endswith(".")
                    and not PureWindowsPath(part).is_reserved() for part in path.parts) or name.casefold() in seen):
            raise ValueError("unexpected or duplicate archive path")
        seen.add(name.casefold())
        if member.mode & 0o7000:
            raise ValueError("special archive permissions")
        if member.isdir():
            continue
        if member.type not in (tarfile.REGTYPE,tarfile.AREGTYPE) or not 0 <= member.size <= LIMIT or sum(map(len, result.values())) + member.size > 2 * LIMIT:
            raise ValueError("unsupported member type or size")
        if not outer and not name.startswith(PREFIX):
            raise ValueError("source layer has a member outside its logical root")
        with stream.extractfile(member) as source:
            result[name] = source.read()
    return result


def blob(blobs, description):
    alg, digest = description["digest"].split(":", 1)
    if alg != "sha256" or len(digest) != 64:
        raise ValueError("unexpected digest")
    data = blobs["blobs/sha256/" + digest]
    if sha(data) != digest or len(data) != description["size"]:
        raise ValueError("content descriptor mismatch")
    return data


def read_image(archive, expected, engine_id):
    with tarfile.open(archive, "r:") as source:
        blobs = regular_members(source, outer=True)
    desc, = json.loads(blobs["index.json"])["manifests"]
    top_id = desc["digest"]
    body = json.loads(blob(blobs, desc))
    # A Docker Engine save can wrap its sole platform manifest in an image index.
    if "manifests" in body:
        desc, = body["manifests"]
        body = json.loads(blob(blobs, desc))
    config_desc = body["config"]
    config = json.loads(blob(blobs, config_desc))
    if (config["os"], config["architecture"]) != ("linux", "amd64"):
        raise ValueError("image platform does not match")
    if engine_id not in (top_id, desc["digest"], config_desc["digest"]):
        raise ValueError("image platform or engine configuration does not match")
    layer_desc, = body["layers"]
    layer = blob(blobs, layer_desc)
    unpacked = gzip.GzipFile(fileobj=io.BytesIO(layer)).read(LIMIT + 1) if layer[:2] == b"\x1f\x8b" else layer
    diff_id = "sha256:" + sha(unpacked)
    if len(unpacked) > LIMIT or [diff_id] != config["rootfs"]["diff_ids"]:
        raise ValueError("source layer DiffID mismatch")
    with tarfile.open(fileobj=io.BytesIO(unpacked), mode="r:") as source:
        leaves = regular_members(source, outer=False)
    actual = {name[len(PREFIX):]: data for name, data in leaves.items()}
    hashes = {name: sha(data) for name, data in actual.items()}
    if hashes != expected:
        raise ValueError("image files do not match the frozen source table")
    return actual, {"manifest": desc["digest"], "config": config_desc["digest"], "engine_id": engine_id, "layer": layer_desc["digest"],
                    "diff_id": diff_id, "source": hashes, "platform": "linux/amd64", "root": "/" + PREFIX.rstrip("/")}


def docker(*args, check=True):
    return subprocess.run(["docker", "--host", ENGINE, *args], capture_output=True, text=True, check=check)


def build(root, out):
    inputs = members(root)
    hashes = {name: sha(data) for name, data in inputs.items()}
    tag = "sciauto-p2-source:" + sha(encode(hashes))[:20]
    previous = docker("image", "inspect", tag, check=False)
    if previous.returncode == 0 or "no such" not in previous.stderr.lower():
        raise ValueError("a fresh dedicated image name and available local engine are required")
    out.mkdir(parents=True, exist_ok=False)
    context = out / "context"
    for name, data in inputs.items():
        path = context / "fixed" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (context / "Dockerfile").write_text("FROM scratch\nCOPY fixed/ /sciauto/source/\n", encoding="ascii")
    result = docker("build", "--network=none", "--pull=false", "--provenance=false", "--platform=linux/amd64",
                    "--tag", tag, str(context))
    (out / "build.log").write_text(redact(result.stderr + result.stdout), encoding="utf8")
    archive = out / "source-image.tar"
    docker("image", "save", "--output", str(archive), tag)
    verify_saved(out, hashes, tag)


def verify_saved(out, hashes, tag):
    actual = json.loads(docker("image", "inspect", tag).stdout)[0]
    archive = out / "source-image.tar"
    engine_id = actual["Id"]
    _, result = read_image(archive, hashes, engine_id)
    if [result["diff_id"]] != actual["RootFS"]["Layers"]:
        raise ValueError("engine and exported layer disagree")
    result.update(tag=tag, export_sha256=sha(archive.read_bytes()), dockerfile="FROM scratch; COPY fixed/ /sciauto/source/",
                  network="none", pull=False, engine=ENGINE)
    (out / "image.json").write_bytes(encode(result))
    print(tag, result["manifest"], len(hashes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="new task-owned directory for the export")
    parser.add_argument("--verify-export", action="store_true", help="check an existing export against the local engine")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.verify_export:
        hashes = {k:sha(v) for k,v in members(root).items()}
        verify_saved(args.out.resolve(), hashes, "sciauto-p2-source:" + sha(encode(hashes))[:20])
    else:
        build(root, args.out.resolve())
