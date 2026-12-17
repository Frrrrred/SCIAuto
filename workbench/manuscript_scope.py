"""Read versioned manuscript inputs and inventory the prose actually examined."""
import hashlib
import json
import re
from pathlib import PurePosixPath

from sciauto.json_codec import strict_loads
from . import manuscript_io, study_records


def parse_manifest(raw):
    manifest = strict_loads(raw)
    if not isinstance(manifest, dict):
        raise ValueError("投稿清单必须是 JSON 对象")
    for key in ("claimInventory", "figuresManifest", "contributions"):
        if key in manifest and not isinstance(manifest[key], list):
            raise ValueError(f"投稿清单中的 {key} 必须是列表")
    for key in ("manuscriptPath", "codePath", "runMetaPath"):
        if key in manifest and (not isinstance(manifest[key], str) or not manifest[key].strip()):
            raise ValueError(f"投稿清单中的 {key} 必须是非空路径")
    return manifest


def digest(value):
    return hashlib.sha256(value).hexdigest()


def identity(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


def clean(text, suffix):
    if suffix == ".tex":
        return re.sub(r"(?<!\\)%[^\n]*", "", text)
    if suffix == ".typ":
        return re.sub(r"/\*[\s\S]*?\*/|(?<!:)//[^\n]*", "", text)
    return re.sub(r"<!--[\s\S]*?-->|^\s*(\x60{3,}|~{3,})[^\n]*\n[\s\S]*?^\s*\1\s*$", "", text, flags=re.M)


MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
INCLUDES = {
    ".tex": re.compile(r"\\(?:input|include)\s*\{([^}]+)\}"),
    ".typ": re.compile(r'#include\s+"([^"]+)"'),
    ".md": re.compile(r'(?m)^\s*!INCLUDE\s+"([^"]+)"\s*$'),
}


def document(root, path, *, read=None):
    versions = {}
    sources = {}
    visits = 0
    remaining = MAX_DOCUMENT_BYTES

    def visit(name, ancestors):
        nonlocal visits, remaining
        visits += 1
        if name in ancestors or len(ancestors) >= 24 or visits > 256:
            raise ValueError("包含文件循环或超出审阅范围")
        suffix = PurePosixPath(name).suffix.lower()
        if suffix not in INCLUDES:
            raise ValueError("未识别的稿件格式：" + name)
        # A repeated include must render the bytes whose digest was registered.
        if name not in sources:
            raw = read(name) if read else manuscript_io.preview(root, name, "release-document")[2]
            if len(raw) > MAX_DOCUMENT_BYTES:
                raise ValueError("单个稿件文件超过 16 MiB")
            versions[name] = digest(raw)
            sources[name] = clean(raw.decode("utf-8-sig"), suffix)
        content = sources[name]
        pattern = INCLUDES[suffix]
        remainder = pattern.sub("", content)
        # Charge literal text once per occurrence, before any child expansions are joined.
        remaining -= len(remainder.encode("utf-8"))
        if remaining < 0:
            raise ValueError("稿件展开后超过 16 MiB")
        if (suffix == ".typ" and re.search(r"#(?:include|import)\b", remainder)
                or suffix == ".tex" and re.search(r"\\(?:input|include|subfile)\b", remainder)):
            raise ValueError("稿件含无法定位的动态包含：" + name)
        def expand(match):
            target = match[1]
            if suffix == ".tex" and not PurePosixPath(target).suffix:
                target += ".tex"
            _, relative = manuscript_io.check_path(root, str(PurePosixPath(name).parent / target), write=False)
            return visit(relative, (*ancestors, name))
        return pattern.sub(expand, content)
    _, name = manuscript_io.check_path(root, path, write=False)
    text = visit(name, ())
    return text, versions


def passages(text, claims):
    # Work on the uncovered portion of each sentence, so a registered prefix
    # cannot cover an additional observation on the same line.
    statements = []
    registered = sorted({c["text"].strip() for c in claims if isinstance(c, dict) and isinstance(c.get("text"), str) and c["text"].strip()}, key=len, reverse=True)
    for line in text.splitlines():
        line = re.sub(r"\\(?:begin|end|section|subsection|documentclass|usepackage)\{[^}]*\}", "", line).strip()
        line = re.sub(r"^(?:>\s*)+", "", line)
        if not line:
            continue
        heading = re.match(r"^(?:#{1,6}|={1,6})\s+(.+)", line)
        if heading:
            title = heading[1].strip()
            if not re.search(r"[.!?。！？]|\s.+\s.+\s",title):
                continue
            line = title
        for claim in registered:
            line = line.replace(claim, " ")
        for phrase in re.split(r"(?<=[.!?])\s+|(?<=[。！？])", line):
            phrase = phrase.strip()
            if not re.search(r"[^\W\d_]", phrase):
                continue
            if re.fullmatch(r"(?:See\s+)?(?:lemma|theorem|fig(?:ure)?|section|table|eq(?:uation)?)\s+[\w.()-]+[.:]?", phrase, re.I):
                continue
            statements.append(phrase)
    return list(dict.fromkeys(statements))


def review_scope(root, text, claims, assets, versions, *, ctx=None, manifest_sha=None):
    source_rows = []
    for claim in claims:
        if not isinstance(claim, dict) or claim.get("tier") != "verified_literature":
            continue
        ref = claim.get("evidence") or {}
        paper = ref.get("paperId") if isinstance(ref, dict) else None
        source = study_records.located_source(root, ref, paper, ctx) if paper and root else None
        source_rows.append(dict(id=claim.get("id"), claim=claim.get("text"), source=source))
    subjects = passages(text, claims)
    version = identity([versions, digest(text.encode()), manifest_sha, claims, assets, source_rows])
    return dict(version=version, entry=next(iter(versions),None), files=versions, figures=assets, sources=source_rows, unreviewed=subjects)

def supplemental_inputs(root, manifest, signature, read=None):
    fields = {}
    for field in ("codePath","runMetaPath"):
        path = manifest.get(field)
        if path:
            fields[field] = read(path) if read else manuscript_io.preview(root,path,"integrity-input")[2]
    if fields:
        digests = {k:digest(v) for k,v in fields.items()}
        # File manifests already bind paths. Direct RPC arguments have no manifest hash.
        if not signature:
            signature = {k:manifest[k] for k in (*fields, "codeLanguage") if k in manifest}
        signature = identity([signature, digests])
        fields["sourceDigests"] = digests
        if "codePath" in fields:
            fields["codeName"] = manifest["codePath"]
            fields["codeLanguage"] = manifest.get("codeLanguage", "")
    return fields, signature


def reviews(ctx, version, entry=None):
    """Only return decisions authored in this project, chat and grant generation."""
    if not ctx or not getattr(ctx, "lease", None) or not ctx.chat_id:
        return []
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    dbpath = Path(ctx.project_path) / ".sciauto/project.sqlite3"
    if not dbpath.is_file():
        return []
    ctx.guard()
    with closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manuscript_reviews'").fetchone():
            return []
        if entry:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manuscript_review_versions'").fetchone():
                return []
            rows = db.execute("""SELECT r.version,r.subject,r.decision,r.reason,r.revision,v.snapshot
                FROM manuscript_reviews r JOIN manuscript_review_versions v ON v.version=r.version
                WHERE r.actor=? AND r.generation=? AND r.chat=? AND v.entry=? AND r.version<>?
                ORDER BY r.rowid DESC LIMIT 80""", (ctx.lease.sid,ctx.lease.generation,ctx.chat_id,entry,version))
            return [dict(version=v,subject=s,decision=d,reason=r,revision=n,snapshot=json.loads(data))
                    for v,s,d,r,n,data in rows]
        rows = db.execute("SELECT subject,decision,reason,revision FROM manuscript_reviews "
                          "WHERE actor=? AND generation=? AND chat=? AND version=? ORDER BY revision",
                          (ctx.lease.sid, ctx.lease.generation, ctx.chat_id, version))
        return [dict(subject=s, decision=d, reason=r, revision=n) for s,d,r,n in rows]


def record_review(db, lease, chat, scope, subject, decision, reason, base):
    allowed = {"supports", "contradicts", "unrelated", "uncertain"}
    sources = {"claim:" + row["id"]: row for row in scope["sources"] if isinstance(row["id"],str)}
    excluded = {"passage:" + identity(text) for text in scope["unreviewed"]}
    if subject in sources:
        if decision not in allowed or not sources[subject]["source"]:
            raise ValueError("先绑定可回读的论文原文，再审阅关系")
    elif subject not in excluded or decision != "excluded":
        raise ValueError("当前正文中找不到待审项目")
    if not isinstance(reason, str) or not 0 < len(reason.strip()) <= 1200:
        raise ValueError("请填写判读或排除理由")
    db.execute("""CREATE TABLE IF NOT EXISTS manuscript_reviews(
        actor TEXT, generation INTEGER, chat TEXT, version TEXT, subject TEXT,
        revision INTEGER, decision TEXT, reason TEXT,
        PRIMARY KEY(actor,generation,chat,version,subject,revision))""")
    db.execute("""CREATE TABLE IF NOT EXISTS manuscript_review_versions(
        version TEXT PRIMARY KEY, entry TEXT NOT NULL, snapshot TEXT NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO manuscript_review_versions VALUES(?,?,?)",
               (scope["version"],scope["entry"],json.dumps({k:scope[k] for k in ("files","figures","sources","unreviewed")},ensure_ascii=False)))
    key = (lease.sid, lease.generation, chat, scope["version"], subject)
    old = db.execute("SELECT revision,decision,reason FROM manuscript_reviews WHERE actor=? AND generation=? "
                     "AND chat=? AND version=? AND subject=? ORDER BY revision DESC LIMIT 1", key).fetchone()
    revision = old[0] if old else 0
    if old and (decision,reason.strip()) == tuple(old[1:]) and base in (revision, revision-1):
        return revision
    if type(base) is not int or base != revision:
        raise ValueError("审阅已更新，请重读")
    db.execute("INSERT INTO manuscript_reviews VALUES(?,?,?,?,?,?,?,?)", (*key, revision+1, decision, reason.strip()))
    return revision+1
