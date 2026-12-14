"""Project BibTeX editions and structural citation-key indexing.

Keep the input verbatim. BibTeX resolves fields, styles and macros at compile time.
"""
import re

from workbench.plot_data import DataError
from workbench.project import Busy

TABLE = """CREATE TABLE IF NOT EXISTS project_bibtex(
    rev INTEGER PRIMARY KEY, source TEXT NOT NULL)"""
HEAD = re.compile(r'@([A-Za-z]+)\s*([({])')
KEY = re.compile(r'[^,\s{}()"#%=]+')
SPECIAL = {"comment", "string", "preamble"}


def check_size(source):
    if not isinstance(source, str) or len(source.encode("utf8")) > 65536:
        raise DataError("单份 BibTeX 最长 64 KiB")


def end_of_entry(source, start, opener):
    closing = "}" if opener == "{" else ")"
    braces = 0
    quoted = False
    for offset in range(start, len(source)):
        char = source[offset]
        if braces == 0:
            if char == '"':
                quoted = not quoted
            elif char == closing and not quoted:
                return offset
        if char == "{":
            braces += 1
        elif char == "}":
            braces -= 1
    raise DataError("BibTeX 条目缺少结束符")


def entries(source):
    check_size(source)
    pos = 0
    while head := HEAD.search(source, pos):
        start = head.end()
        end = end_of_entry(source, start, head[2])
        # The closing delimiter cannot start a header. Resume the search there.
        pos = end
        if head[1].lower() in SPECIAL:
            continue
        body = source[start:end].lstrip()
        key = KEY.match(body)
        if not key or not body[key.end():].lstrip().startswith(","):
            raise DataError("BibTeX 条目需要引用键及逗号")
        yield key[0]


def index_files(files):
    if not isinstance(files, dict) or len(files) > 64:
        raise DataError("最多索引 64 个参考库文件")
    result = {}
    for path, source in files.items():
        for key in entries(source):
            normal = key.casefold()
            if normal in result:
                raise DataError(f"重复引用键 {key}（{result[normal]['path']}，{path}）")
            result[normal] = dict(key=key, path=path)
    return list(result.values())


def latest(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='project_bibtex'").fetchone():
        return {"rev": 0, "source": ""}
    row = db.execute("SELECT rev,source FROM project_bibtex ORDER BY rev DESC LIMIT 1").fetchone()
    return dict(row)


def save(db, base, source):
    index_files({"sciauto-library.bib": source})
    previous = latest(db)
    if type(base) != int or base != previous["rev"]:
        raise Busy("工程参考库版本已改变，请重新载入后核对")
    if source == previous["source"]:
        return previous
    db.execute(TABLE)
    db.execute("INSERT INTO project_bibtex VALUES(?,?)", (base + 1, source))
    return {"rev": base + 1, "source": source}
