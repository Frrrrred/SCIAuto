"""Validate the local skill ZIP and bind the user's preview to a project grant."""
import base64
from dataclasses import dataclass
import hashlib
import hmac
from io import BytesIO
import json
import re
import stat
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
import zlib

import local_home_skills as skills
import local_members as members

ARCHIVE_BYTES = 8 << 20
EXPANDED_BYTES = 32 << 20
MAX_FILES = 512
HTTP_LIMIT = ((ARCHIVE_BYTES + 2) // 3) * 4 + 2048


class PackageError(ValueError):
    pass


def contents(encoded):
    if not isinstance(encoded, str) or len(encoded) > ((ARCHIVE_BYTES + 2) // 3) * 4:
        raise PackageError("技能包超过 8 MiB")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError as error:
        raise PackageError("无法解析这个 zip 文件") from error
    if len(raw) > ARCHIVE_BYTES:
        raise PackageError("技能包超过 8 MiB")
    return raw


def entry_name(info):
    name = info.orig_filename
    if not info.flag_bits & 0x800:
        raw = name.encode("cp437")
        for codec in ("utf8", "gbk"):
            try:
                name = raw.decode(codec)
                break
            except UnicodeDecodeError:
                continue
    name = name.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    return name


def visible_file(info):
    name = entry_name(info)
    if name.endswith("/"):
        return None
    parts = name.split("/")
    if ".." in parts or "" in parts:
        raise PackageError("技能包包含无效路径")
    if parts[0] == "__MACOSX" or any(p.startswith(".") for p in parts):
        return None
    return name


def package_entries(archive):
    entries = archive.infolist()
    if len(entries) > MAX_FILES * 2:
        raise PackageError("技能包成员过多")
    files = {}
    for info in entries:
        name = visible_file(info)
        if name is None:
            continue
        if name in files:
            raise PackageError("包内含同名文件")
        files[name] = info
    manifests = [name for name in files if name.split("/")[-1] == "SKILL.md"]
    if not manifests:
        raise PackageError("包内没有找到 SKILL.md")
    manifest = min(manifests, key=lambda name:name.count("/"))
    prefix = manifest[:-len("SKILL.md")]
    return {name[len(prefix):]:info for name, info in files.items() if name.startswith(prefix)}


def check_member(info):
    mode = stat.S_IFMT(info.external_attr >> 16)
    if mode not in (0, stat.S_IFREG) or (info.create_system == 0 and info.external_attr & members.REPARSE):
        raise PackageError("包内含链接或特殊文件，请换成实际文件")
    if info.flag_bits & 1 or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
        raise PackageError("不支持的技能包压缩格式")


def path_keys(path, seen):
    try:
        parts = members.parts(path)
    except ValueError as error:
        raise PackageError("技能包包含无效 Windows 路径") from error
    parent = ""
    for folder in parts[:-1]:
        parent += folder + "/"
        register_name(seen,parent)
    register_name(seen,path)


def register_name(seen, path):
    key = path.removesuffix("/").casefold()
    if seen.setdefault(key,path) != path:
        raise PackageError("包内文件路径有冲突")


def read_files(archive):
    return read_entries(archive,package_entries(archive))


def read_entries(archive,entries):
    if len(entries)>MAX_FILES or sum(i.file_size for i in entries.values())>EXPANDED_BYTES:
        raise PackageError("技能包超过文件数量或解包大小上限")
    if entries["SKILL.md"].file_size>members.LIMIT:
        raise PackageError("SKILL.md 超过 64 KiB")
    seen, files = {}, {}
    for path,info in entries.items():
        check_member(info)
        path_keys(path,seen)
        files[path] = archive.read(info)
    return files


def manifest_fields(body):
    if b"\x00" in body:
        raise PackageError("SKILL.md 需要 UTF-8 文本")
    fields = skills.metadata(body.decode("utf-8-sig"))
    name = fields.get("name","").strip()
    slug = re.sub(r"-+","-",re.sub(r"[^a-z0-9-]","",re.sub(r"[\s_]+","-",name.lower()))).strip("-")
    if not skills.SLUG.fullmatch(slug) or members.invalid_name(slug) or slug in ("goal","compact"):
        raise PackageError("SKILL.md 中的 name 无法用于工程技能标识")
    if fields.get("user-invocable","true").lower() == "false":
        raise PackageError("该技能未开放给用户")
    return name,slug,fields.get("description","")


@dataclass
class Package:
    name: str
    slug: str
    description: str
    files: dict
    digest: str
    origin: dict | None = None

    def preview(self, secret, lease):
        identity = [lease.project,lease.sid,lease.generation,self.digest]
        ticket = hmac.digest(secret,json.dumps(identity).encode(),"sha256").hex()
        result={"name":self.name,"slug":self.slug,"description":self.description,"files":len(self.files),
                "totalBytes":sum(map(len,self.files.values())),"ticket":ticket}
        if self.origin is not None:result["origin"]=self.origin
        return result


def from_files(files,digest,origin=None):
    name,slug,description=manifest_fields(files["SKILL.md"])
    for path in files:
        members.parts(f"{skills.ROOT}/{slug}/{path}")
    return Package(name,slug,description,files,digest,origin)


def parse(encoded):
    raw = contents(encoded)
    try:
        with ZipFile(BytesIO(raw)) as archive:
            files = read_files(archive)
        return from_files(files,hashlib.sha256(raw).hexdigest())
    except (BadZipFile, UnicodeError, RuntimeError, EOFError, zlib.error) as error:
        raise PackageError("无法解析这个 zip 文件或 SKILL.md 文本") from error

