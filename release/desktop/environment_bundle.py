"""Transfer trusted SCIAuto base images, never containers, volumes or desktop profiles."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import uuid

if __package__:
    from . import local_setup as setup
else:
    # The embedded interpreter runs with -I -S, independently of the working directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import local_setup as setup

LOCK = "environment-lock.json"
LIMIT = 4 << 20
LABEL = "io.sciauto.role-input"
HEX = re.compile(r"[0-9a-f]{64}")
PROOF_KIND = "sciauto-environment-verification"
PROOF_LIMIT = 2048


def _require(condition, message="科研环境包内容与清单不一致。"):
    if not condition:
        raise ValueError(message)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _metadata(file):
    data = file.read(LIMIT + 1)
    _require(len(data) <= LIMIT)
    return data


def _release(runtime):
    with (runtime / "components.json").open("rb") as stream:
        data = _metadata(stream)
    manifest = json.loads(data)
    version = manifest["version"]
    _require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", version))
    _require(manifest["platform"] in ("linux/amd64","linux/arm64"))
    _require(manifest["wheel"] == f"sciauto-{version}-py3-none-any.whl")
    _require(setup.sha256_file(runtime / manifest["wheel"]) == manifest["wheelSHA256"], "安装包校验失败。")
    return manifest, dict(version=version, platform=manifest["platform"], componentsSHA256=_sha(data),
                          applicationCommit=manifest["applicationCommit"], wheelSHA256=manifest["wheelSHA256"])


@dataclass(frozen=True)
class Image:
    id: str
    platform: str
    role_input: str


def _role(manifest, role):
    tag = setup.local_image_tag(role, manifest["version"])
    digest = setup._role_input(manifest, role)
    _require(digest and manifest["roles"][role]["localTag"] == tag, "安装包缺少有效的镜像身份。")
    return tag, digest


def _image_ok(image, manifest, role):
    _, digest = _role(manifest, role)
    _require(image and image.platform == manifest["platform"] and image.role_input == digest
             and re.fullmatch("sha256:" + HEX.pattern, image.id), f"{role} 镜像缺失、过期或平台不匹配。")


def _local_endpoint(host):
    if os.name == "nt":
        return re.fullmatch(r"npipe:////\./pipe/[A-Za-z0-9_.-]+", host, re.I)
    return re.fullmatch(r"unix:///[^/\x00\r\n][^\x00\r\n]*", host)


class Docker:
    """Pin every Docker call to one local endpoint. Never echo registry or image secrets."""
    def __init__(self, binary, host, platform):
        self.cmd = [binary]
        self.env = os.environ.copy()
        context = self.env.pop("DOCKER_CONTEXT", "")
        default = self.env.pop("DOCKER_HOST", "")
        if not host:
            selector = ["--", context] if context else []
            host = (default if not context else "") or self._call(
                "context", "inspect", "--format", "{{.Endpoints.docker.Host}}", *selector)
        _require(_local_endpoint(host), "仅支持本机 Docker 引擎，已拒绝远程连接。")
        self.cmd += ["--host", host]
        current = self._call("info", "--format", "{{.OSType}}/{{.Architecture}}")
        current = {"linux/x86_64":"linux/amd64", "linux/aarch64":"linux/arm64"}.get(current, current)
        _require(current == platform, f"请切换到 {platform} 的本机 Docker 引擎。")

    def _call(self, *args, missing=False, output=None):
        result = subprocess.run([*self.cmd, *args], env=self.env, stdout=output or subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=None if output else 30)
        if result.returncode:
            if missing and re.search(rb"no such (image|object)", result.stderr, re.I):
                return None
            raise ValueError(f"Docker {args[0]} 操作失败，请检查本机引擎、权限及可用空间。")
        return (result.stdout or b"").decode().strip()

    def inspect(self, tag):
        fmt = '{{.Id}}|{{.Os}}/{{.Architecture}}|{{index .Config.Labels "io.sciauto.role-input"}}'
        result = self._call("image", "inspect", "--format", fmt, tag, missing=True)
        return Image(*result.split("|")) if result is not None else None

    def save(self, image_id, output):
        self._call("image", "save", image_id, output=output)

    def load(self, writer):
        with subprocess.Popen([*self.cmd,"image","load","--quiet"], env=self.env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
            with child.stdin:
                writer(child.stdin)
            _require(child.wait() == 0, "镜像导入失败，请检查 Docker 版本及磁盘空间。")

    def tag(self, source, tag):
        self._call("image","tag",source,tag)

    def untag(self, tag):
        self._call("image","rm","--no-prune",tag)


def _entry(tar, name):
    item = tar.getmember(name)
    _require(item.isreg() and not item.sparse and item.size >= 0)
    return item


def _json_bytes(tar, name):
    item = _entry(tar, name)
    _require(item.size <= LIMIT)
    return tar.extractfile(item).read()


def _blob(digest):
    _require(re.fullmatch("sha256:" + HEX.pattern, digest))
    return "blobs/sha256/" + digest[7:]


def _oci(tar, config_id, layers):
    # Containerd can return a manifest or an index digest as Docker's image ID.
    # Follow just the installed platform, excluding attestations and foreign annotations.
    index = json.loads(_json_bytes(tar,"index.json"))
    ids = []
    for _ in range(3):
        choices = [row for row in index["manifests"] if row.get("platform",{}).get("os") != "unknown"]
        desc, = choices
        ids.append(desc["digest"])
        data = _json_bytes(tar, _blob(desc["digest"]))
        _require(len(data) == desc["size"] and "sha256:" + _sha(data) == desc["digest"])
        index = json.loads(data)
        if "config" in index:
            _require(index["config"]["digest"] == config_id)
            _require([_blob(part["digest"]) for part in index["layers"]] == layers)
            return ids, {key:desc[key] for key in ("digest","mediaType","size")}
    raise ValueError("无法核实 OCI 镜像身份。")


def _inspect_archive(tar, expected):
    names = tar.getnames()
    _require(len(names) == len(set(names)), "镜像包有重名文件。")
    record, = json.loads(_json_bytes(tar,"manifest.json"))
    config = _json_bytes(tar, record["Config"])
    cfg = json.loads(config)
    config_id = "sha256:" + _sha(config)
    _require(f"{cfg['os']}/{cfg['architecture']}" == expected.platform)
    _require(cfg["config"]["Labels"][LABEL] == expected.role_input)
    for item in cfg["config"].get("Env") or []:
        key = item.partition("=")[0].upper()
        _require(not re.search("TOKEN|PASSWORD|SECRET|API_KEY|PRIVATE_KEY|ACCESS_KEY", key),
                 "检测到镜像内的敏感环境变量，拒绝传输。请重新构建无凭据的基础镜像。")
    layers = record["Layers"]
    _require(layers and len(layers) == len(cfg["rootfs"]["diff_ids"]))
    for path in layers:
        _entry(tar, path)
    ids, desc = _oci(tar, config_id, layers) if "index.json" in names else ([], None)
    _require(expected.id in [config_id, *ids])
    return config_id, ids, desc, layers, config


def _put(tar, name, data):
    entry = tarfile.TarInfo(name)
    entry.size = len(data)
    tar.addfile(entry, io.BytesIO(data))


def _load_stream(source, plan, temporary, output):
    """Never pass a supplied tar to docker load. Only reproduce required image bytes."""
    config_id, _, desc, layers, config = plan
    config_path = _blob(config_id)
    with tarfile.open(fileobj=output, mode="w|", bufsize=1<<20) as tar:
        _put(tar, config_path, config)
        paths = []
        for i, path in enumerate(layers):
            # OCI paths have been compared with the verified descriptors. Rewrite legacy paths.
            safe = path if desc else f"{i:064x}/layer.tar"
            paths.append(safe)
            if safe not in paths[:-1]:
                original = _entry(source, path)
                entry = tarfile.TarInfo(safe)
                entry.size = original.size
                tar.addfile(entry,source.extractfile(original))
        if desc:
            name = _blob(desc["digest"])
            _put(tar, name, _json_bytes(source, name))
            _put(tar, "oci-layout", b'{"imageLayoutVersion":"1.0.0"}')
            ann = {"io.containerd.image.name":"docker.io/"+temporary,
                   "org.opencontainers.image.ref.name":temporary.rsplit(":",1)[1]}
            _put(tar, "index.json", json.dumps({"schemaVersion":2,"manifests":[dict(desc,annotations=ann)]}).encode())
        _put(tar, "manifest.json", json.dumps([dict(Config=config_path, Layers=paths, RepoTags=[temporary])]).encode())


def _selected(roles):
    return setup.normalize_roles(roles if roles is not None else setup.CANONICAL_ROLES)


def _export_one(stage, manifest, role, engine):
    tag, digest = _role(manifest, role)
    image = engine.inspect(tag)
    _image_ok(image, manifest, role)
    path = stage / (role + ".tar")
    with path.open("xb") as handle:
        engine.save(image.id, handle)
    with tarfile.open(path, mode="r:") as tar:
        config, ids, *_ = _inspect_archive(tar, image)
    return dict(imageID=image.id, configID=config, descriptors=ids, inputSHA256=digest,
                bytes=path.stat().st_size, sha256=setup.sha256_file(path))


def _result(action, digest, roles):
    return dict(action=action, sha256=digest, roles=roles)


def _proof_bytes(digest):
    record = dict(kind=PROOF_KIND, manifestSHA256=digest, schemaVersion=1)
    return (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("ascii")


def _external_file(directory, path):
    # Check both the selected location and the physical path. A link inside
    # the package cannot be used to nominate its own trust record.
    folder = Path(os.path.abspath(directory))
    file = Path(os.path.abspath(path))
    _require(not file.is_relative_to(folder) and not file.resolve().is_relative_to(folder.resolve()),
             "请选择通过独立可信渠道取得、位于环境包目录外的校验文件。")
    return file


def _regular_proof(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= PROOF_LIMIT
            and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def verification_digest(directory, path):
    file = _external_file(directory, path)
    info = file.lstat()
    _require(_regular_proof(info), "校验文件必须是独立的小型普通文件，不支持链接。")
    with file.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        _require(os.path.samestat(info, opened) and _regular_proof(opened), "校验文件已改变，请重新选择。")
        data = stream.read(PROOF_LIMIT + 1)
    try:
        record = json.loads(data.decode("ascii"))
    except (ValueError, RecursionError):
        raise ValueError("校验文件格式无效，请向导出者索取原文件。") from None
    digest = record.get("manifestSHA256") if isinstance(record, dict) else None
    # Require the exact export format, rejecting duplicate fields and files
    # for another product or trust purpose.
    _require(isinstance(digest, str) and HEX.fullmatch(digest) and data == _proof_bytes(digest),
             "请选择导出者独立提供的原始环境校验文件。")
    return digest


def _publish(stage, directory, proof, digest):
    # Never replace a separately delivered proof. If publishing the directory
    # fails, remove only our own newly created file, never an existing path.
    owned = None
    try:
        with proof.open("xb") as stream:
            owned = os.fstat(stream.fileno())
            stream.write(_proof_bytes(digest))
            stream.flush()
            os.fsync(stream.fileno())
        if os.path.lexists(directory):
            raise FileExistsError(directory)
        stage.rename(directory)
    except BaseException:
        if owned is not None and os.path.lexists(proof) and os.path.samestat(owned, proof.lstat()):
            proof.unlink()
        raise


def export_bundle(runtime, directory, engine, roles=None, *, verification_file=None):
    manifest, release = _release(runtime)
    selected = _selected(roles)
    if os.path.lexists(directory):
        raise FileExistsError(directory)
    proof = _external_file(directory, verification_file or directory.with_name(directory.name + ".environment-trust.json"))
    if not proof.parent.is_dir():
        raise FileNotFoundError(proof.parent)
    if os.path.lexists(proof):
        raise FileExistsError(proof)
    with tempfile.TemporaryDirectory(prefix=".sciauto-", dir=directory.parent) as tmp:
        stage = Path(tmp)/"payload"
        stage.mkdir()
        images = {r:_export_one(stage,manifest,r,engine) for r in selected}
        data = json.dumps(dict(schemaVersion=1, release=release, images=images), indent=2).encode()
        (stage/LOCK).write_bytes(data)
        digest = _sha(data)
        _publish(stage, directory, proof, digest)
    return dict(_result("export", digest, selected), verificationFile=proof.name)


def _verify(runtime, directory, digest, roles):
    _require(HEX.fullmatch(digest), "请输入来自可信渠道的 64 位 SHA-256。")
    with (directory/LOCK).open("rb") as handle:
        data = _metadata(handle)
    _require(_sha(data) == digest, "环境包清单摘要不匹配。")
    lock = json.loads(data)
    manifest, release = _release(runtime)
    _require(lock["schemaVersion"] == 1 and lock["release"] == release, "请使用与环境包完全匹配的发行版本。")
    images = lock["images"]
    _require(set(images) == set(_selected(list(images))))
    selected = _selected(roles if roles is not None else list(images))
    _require(set(selected) <= images.keys(), "环境包缺少选中组件，请修改选择或使用完整包。")
    for role in selected:
        row = images[role]
        image = Image(row["imageID"], manifest["platform"], row["inputSHA256"])
        _image_ok(image, manifest, role)
        path = directory / (role + ".tar")
        _require(path.is_file() and not path.is_symlink() and path.stat().st_size == row["bytes"])
        _require(setup.sha256_file(path) == row["sha256"], f"{role} 镜像文件校验失败。")
        with tarfile.open(path, mode="r:") as tar:
            config, ids, *_ = _inspect_archive(tar, image)
        _require((config,ids) == (row["configID"],row["descriptors"]))
    return manifest, {role:images[role] for role in selected}


def verify_bundle(runtime, directory, digest, roles=None):
    _, images = _verify(runtime, directory, digest, roles)
    return _result("verify", digest, list(images))


@contextmanager
def _snapshot(path, row):
    # Bind the hash to precisely the bytes read during import, even on a writable USB drive.
    with tempfile.TemporaryFile() as sealed:
        digest = hashlib.sha256()
        with path.open("rb") as raw:
            while block := raw.read(1<<20):
                digest.update(block)
                sealed.write(block)
        _require(sealed.tell() == row["bytes"] and digest.hexdigest() == row["sha256"], "导入期间镜像已改变。")
        sealed.seek(0)
        with tarfile.open(fileobj=sealed, mode="r:") as tar:
            yield tar


def _matches(observed, manifest, role, row):
    if observed is None:
        return False
    _image_ok(observed, manifest, role)
    _require(observed.id in [row["imageID"], row["configID"], *row["descriptors"]],
             f"{role} 已有不同镜像。为保护现有环境，未替换该镜像。")
    return True


def _drop_owned(engine, tag, observed):
    if observed and engine.inspect(tag) == observed:
        engine.untag(tag)


def _stage(engine, directory, manifest, role, row, cleanup):
    temporary = _role(manifest,role)[0].rsplit(":",1)[0] + ":transfer-" + uuid.uuid4().hex
    _require(engine.inspect(temporary) is None)
    expected = Image(row["imageID"], manifest["platform"], row["inputSHA256"])
    with _snapshot(directory/(role+".tar"), row) as tar:
        plan = _inspect_archive(tar, expected)
        engine.load(lambda output: _load_stream(tar,plan,temporary,output))
    observed = engine.inspect(temporary)
    cleanup.callback(_drop_owned, engine, temporary, observed)
    _require(_matches(observed, manifest, role, row))
    return temporary, observed


def import_bundle(runtime, directory, engine, digest, roles=None):
    manifest, images = _verify(runtime,directory,digest,roles)
    tags = {role:_role(manifest,role)[0] for role in images}
    pending = [r for r in tags if not _matches(engine.inspect(tags[r]),manifest,r,images[r])]
    with ExitStack() as cleanup:
        staged = {r:_stage(engine,directory,manifest,r,images[r],cleanup) for r in pending}
        for temporary, observed in staged.values():
            _require(engine.inspect(temporary) == observed, "暂存镜像在导入期间已改变。")
        for role, tag in tags.items():
            if not _matches(engine.inspect(tag), manifest, role, images[role]):
                _require(role in staged, "原有镜像在导入期间已改变，请重新核对。")
                engine.tag(staged[role][1].id, tag)
                _require(_matches(engine.inspect(tag), manifest, role, images[role]))
    return _result("import", digest, list(images))


def _trusted_digest(parser, args):
    if args.action == "export":
        if not args.trusted_images:
            parser.error("请先确认所有镜像层均来自可信基础构建且不含私密数据，再使用 --trusted-images。")
        if args.sha256 is not None:
            parser.error("导出时请用 --verification-file 指定校验文件保存位置。")
        return None
    digest = (verification_digest(args.directory, args.verification_file)
              if args.verification_file is not None else (args.sha256 or "").lower())
    if not HEX.fullmatch(digest):
        parser.error("请通过 --verification-file 指定独立取得的环境校验文件，或使用旧版 --sha256。")
    # Fail before contacting the engine. Import rechecks the same digest
    # against the bytes it actually parses before staging images.
    with (args.directory / LOCK).open("rb") as stream:
        _require(_sha(_metadata(stream)) == digest, "环境包清单与独立校验信息不匹配。")
    return digest


def main(argv=None):
    parser = argparse.ArgumentParser(description="传输同一 SCIAuto 发行版的可信基础镜像，不迁移卷、账户或工程。")
    parser.add_argument("action",choices=("export","verify","import"))
    parser.add_argument("directory", type=Path, help="环境包目录，导出时须为新目录。")
    parser.add_argument("--runtime", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--roles", help="逗号分隔的组件名，自动包含 workbench，默认全部。")
    trust = parser.add_mutually_exclusive_group()
    trust.add_argument("--verification-file", type=Path, help="包外独立校验文件。导入和验证时须通过可信渠道单独取得。")
    trust.add_argument("--sha256", help="兼容旧流程，使用导出者独立提供的 environment-lock.json SHA-256。")
    parser.add_argument("--trusted-images",action="store_true",
                        help="确认仅导出可信、无凭据和个人数据的基础镜像。镜像自身所有层都会被复制。")
    parser.add_argument("--docker-bin", default="docker")
    parser.add_argument("--docker-host")
    args = parser.parse_args(argv)
    digest = _trusted_digest(parser, args)
    if args.action == "verify":
        result = verify_bundle(args.runtime,args.directory,digest,args.roles)
    else:
        manifest,_ = _release(args.runtime)
        engine = Docker(args.docker_bin,args.docker_host,manifest["platform"])
        if args.action == "export":
            result = export_bundle(args.runtime, args.directory, engine, args.roles,
                                   verification_file=args.verification_file)
        else:
            result = import_bundle(args.runtime,args.directory,engine,digest,args.roles)
    if args.action != "export" and args.verification_file is not None:
        result["trustSource"] = "file"
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,AttributeError,tarfile.TarError,subprocess.SubprocessError) as exc:
        text = str(exc) if type(exc) is ValueError else "请检查环境包、引擎状态、目录权限及临时磁盘空间。"
        sys.exit("SCIAuto 环境包操作失败，" + text)
