"""Shared revision storage and bounded snapshots of directly referenced BibTeX sources."""
import hashlib
import json
from pathlib import PurePosixPath
import re

from . import manuscript_scope

TABLE = "CREATE TABLE IF NOT EXISTS manuscript_packages(chat TEXT,kind TEXT,rev INTEGER,data TEXT NOT NULL,PRIMARY KEY(chat,kind,rev))"


def store(db, chat, kind, rev, package):
    if package is not None:
        db.execute(TABLE)
        db.execute("INSERT INTO manuscript_packages VALUES(?,?,?,?)",(chat,kind,rev,json.dumps(package,ensure_ascii=False)))


def _bibliographies(source, suffix):
    body = manuscript_scope.clean(source,suffix)
    if suffix == ".tex":
        for group in re.findall(r"\\(?:bibliography|addbibresource)\s*(?:\[[^\]]*\]\s*)?\{([^{}]*)\}",body):
            for item in group.split(","):
                name = item.strip()
                if name:
                    yield name if name.lower().endswith(".bib") else name + ".bib"
    else:
        yield from re.findall(r'#bibliography\s*\(\s*"([^"]+\.bib)"',body)


def _safe_member(name):
    return 0 < len(name) <= 240 and all(re.fullmatch(r"[\w][\w. ()-]*", part) for part in name.split("/"))


def bibliography(root, relative, source):
    from . import manuscript_io

    entry = PurePosixPath(relative)
    files, digests = {}, {}
    size = 0
    for path in _bibliographies(source,entry.suffix.lower()):
        name = path.removeprefix("./")
        if name in files or not _safe_member(name):
            continue
        for rel in dict.fromkeys(((entry.parent/name).as_posix(),name)):
            # Use package eligibility, including raw-data and blind-lock protections.
            target, rel = manuscript_io.check_path(root,rel,write=True)
            if not target.is_file():
                continue
            if len(files) >= 64 or size + target.stat().st_size > (64 << 20):
                raise ValueError("文稿参考库超过 64 份或 64 MiB")
            raw,_ = manuscript_io.snapshot(target,rel,"bibliography")
            size += len(raw)
            files[name] = raw.decode("utf-8-sig")
            digests[rel] = hashlib.sha256(raw).hexdigest()
            break
    package = None
    if files and _safe_member(relative):
        package = dict(folder="" if entry.parent==PurePosixPath(".") else str(entry.parent),entry=entry.name,files=files)
    return package, digests


def file_stamp(path):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def publication_status(root, relative, source_digest, digests, output_stamp, legacy_pdf=None):
    from . import manuscript_io

    try:
        for name,expected in {relative:source_digest,**digests}.items():
            path,_ = manuscript_io.check_path(root,name,write=True)
            raw,_ = manuscript_io.snapshot(path,name,"verify")
            if hashlib.sha256(raw).hexdigest() != expected:
                return "changed"
        output,_ = manuscript_io.check_path(root,str(PurePosixPath(relative).with_suffix(".pdf")),write=True)
        current = file_stamp(output)
        # Older typesetter images wrote the PDF themselves. An unchanged old PDF
        # matching their reply is ambiguous and must not certify a new edition.
        if legacy_pdf and current and current[2] == len(legacy_pdf):
            with output.open("rb") as stream:
                if stream.read(len(legacy_pdf)+1) == legacy_pdf:
                    return "published" if current != output_stamp else "stale"
        return "ready" if current == output_stamp else "changed"
    except (OSError,ValueError):
        return "changed"
