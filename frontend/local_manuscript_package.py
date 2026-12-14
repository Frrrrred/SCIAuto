"""Versioned companion files for an explicitly selected manuscript."""
import base64
import json
import re
from pathlib import PurePosixPath

from workbench.plot_data import DataError

TEXT = {"tex":(".tex", ".bib", ".cls", ".sty", ".bst"), "typ":(".typ", ".csv", ".bib")}
IMAGES = (".png", ".jpg", ".jpeg")
ASSETS = {"tex":IMAGES+(".pdf", ".svg", ".eps"), "typ":IMAGES+(".svg",)}
MAX_BYTES = 128 << 20
MAX_TEXT_ELASTIC = 16 << 20
# JSON may escape each single-byte control character as six ASCII bytes.
MAX_SAVE_ENVELOPE = 6 * (MAX_BYTES + MAX_TEXT_ELASTIC) + 65536
TABLE = "CREATE TABLE IF NOT EXISTS manuscript_packages(chat TEXT,kind TEXT,rev INTEGER,data TEXT NOT NULL,PRIMARY KEY(chat,kind,rev))"


def source_limit(kind):
    return MAX_TEXT_ELASTIC if kind in TEXT else 65536


def check_source(source, *, max_bytes=65536):
    if not isinstance(source,str) or not 1 <= len(source.encode()) <= max_bytes:
        raise DataError(f"源文最长 {max_bytes // 1024} KiB")


def path_parts(path):
    if not isinstance(path, str) or not 0 < len(path) <= 240:
        raise DataError("文稿成员路径无效")
    parts = path.split("/")
    if not all(re.fullmatch(r"[\w][\w. ()-]*", part) for part in parts):
        raise DataError("文稿成员需要有效的相对路径")
    return parts


def content_size(path, value, kind="tex", *, max_text_bytes=65536):
    if not isinstance(value, str):
        raise DataError("文稿成员内容无效")
    if path.lower().endswith(TEXT[kind]):
        size = len(value.encode("utf8"))
        if size > max_text_bytes:
            raise DataError(f"单份源文最长 {max_text_bytes // 1024} KiB")
        return size
    if not path.lower().endswith(ASSETS[kind]):
        raise DataError("此文稿支持的文件类型为 " + "、".join(TEXT[kind]+ASSETS[kind]))
    try:
        return len(base64.b64decode(value, validate=True))
    except ValueError as error:
        raise DataError("附件编码无效") from error


def member_names(entry, files, *, max_files=64):
    if not isinstance(files, dict) or len(files) > max_files:
        raise DataError(f"每份文稿最多附加 {max_files} 个文件")
    names = {name.casefold() for name in files}
    if len(names) != len(files) or names.intersection((entry.casefold(), "main.pdf")):
        raise DataError("文稿成员名称冲突")
    return names | {entry.casefold()}


def member_size(path, value, names, kind, *, max_text_bytes=65536):
    path_parts(path)
    if any(str(parent).casefold() in names for parent in PurePosixPath(path).parents):
        raise DataError("文件与目录名称冲突")
    return content_size(path, value, kind, max_text_bytes=max_text_bytes)


def normalize(package, kind="tex", *, max_text_bytes=65536, max_files=64):
    folder, entry, files = package["folder"], package["entry"], package["files"]
    if folder != "":
        path_parts(folder)
    if len(path_parts(entry)) != 1 or not entry.lower().endswith("."+kind):
        raise DataError(f"主文件需要是当前目录的 .{kind} 文件")
    names = member_names(entry, files, max_files=max_files)
    if sum(member_size(path, value, names, kind, max_text_bytes=max_text_bytes) for path, value in files.items()) > MAX_BYTES:
        raise DataError(f"文稿成员合计超过 {MAX_BYTES >> 20} MiB")
    return dict(folder=folder, entry=entry, files=files)


def unpack(kind, payload, previous):
    if isinstance(payload, str):
        return payload, previous
    if kind not in TEXT or not isinstance(payload, dict):
        raise DataError("文稿格式无效")
    package = payload.get("package")
    if not isinstance(package, dict) or set(package) != {"folder","entry","files"}:
        raise DataError("文稿成员信息不完整")
    return payload.get("source"), normalize(package, kind, max_text_bytes=source_limit(kind))


def lookup(db, chat, kind, rev):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manuscript_packages'").fetchone():
        return None
    row = db.execute("SELECT data FROM manuscript_packages WHERE chat=? AND kind=? AND rev=?", (chat,kind,rev)).fetchone()
    return json.loads(row[0]) if row else None


def store(db, chat, kind, rev, package):
    if package is not None:
        db.execute(TABLE)
        db.execute("INSERT INTO manuscript_packages VALUES(?,?,?,?)",(chat,kind,rev,json.dumps(package,ensure_ascii=False)))


def store_build(db, scope, result):
    saved = result
    if not result["ok"]:
        row = db.execute("SELECT result FROM manuscript_builds WHERE chat=? AND kind=? AND rev=?",scope).fetchone()
        earlier = json.loads(row[0]) if row else {}
        if earlier.get("ok"):
            saved = earlier | {"error":result["error"]}
    db.execute("INSERT OR REPLACE INTO manuscript_builds VALUES(?,?,?,?)",(*scope,json.dumps(saved)))
