"""Recognise a bounded numerical data source within one human-reviewed permission check.

Only server-side digests are trusted. Keep all text for every downstream rule.
Reject ambiguous file references instead of expanding a million command tokens.
"""
import hashlib
import io
import os
import re

from . import member_io, rule_files
from .delimited_records import MAX_BYTES


_HEADER = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def _ambiguous(line, entries):
    for token in line.casefold().split("\t"):
        if token in entries or token.partition(".")[0] in entries:
            return True
    return False


def _fields(line, sep, entries):
    names = line.split(sep)
    if len(line)>255 or len(names)<2 or len(set(names))!=len(names) or _ambiguous(line,entries):
        raise ValueError
    if not all(_HEADER.fullmatch(name) for name in names):
        raise ValueError
    return len(names)


def _numeric_text(raw, suffix, entries, pattern):
    # Never construct a Unicode StringIO buffer for a multi-megabyte ASCII table.
    lines = io.BytesIO(raw)
    sep,other = ("\t",",") if suffix==".tsv" else (",","\t")
    width = _fields(lines.readline(258).decode("ascii").removesuffix("\n").removesuffix("\r"),sep,entries)
    count = 0
    for count,line in enumerate(lines,1):
        record = line.decode("ascii").removesuffix("\n").removesuffix("\r")
        if len(record)>255 or record.count(sep)!=width-1 or other in record:
            raise ValueError
        if not pattern.fullmatch(record) or _ambiguous(record,entries):
            raise ValueError
    if not count:
        raise ValueError
    return raw.decode("ascii").replace("\r\n","\n")


class ReviewedTables:
    """Short lived. Never reuse across dispatches, projects or approvals."""
    def __init__(self, digests):
        self.digests = dict(digests)
        self.remaining = MAX_BYTES
        self.checked = {}

    def inspect(self, root, candidate, entry_names, pattern):
        relative = candidate.relative_to(root).as_posix()
        suffix = candidate.suffix.lower()
        if suffix not in (".csv",".tsv") or relative not in self.digests:
            raise ValueError
        stamp = rule_files.signature(root.stat()),rule_files.signature(candidate.stat())
        if candidate not in self.checked:
            with member_io.open_file(root,relative) as stream:
                size = os.fstat(stream.fileno()).st_size
                if size>self.remaining:
                    raise ValueError
                raw = stream.read(size+1)
            if len(raw)!=size or hashlib.sha256(raw).hexdigest()!=self.digests[relative]:
                raise ValueError
            self.remaining -= size
            names = {name.casefold() for name in entry_names(root)}
            self.checked[candidate] = stamp,_numeric_text(raw,suffix,names,pattern)
        expected,text = self.checked[candidate]
        if expected!=stamp or stamp!=(rule_files.signature(root.stat()),rule_files.signature(candidate.stat())):
            raise ValueError
        return text
