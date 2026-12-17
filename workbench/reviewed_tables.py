"""Recognise data sources during one human-approved Python permission check.

Only omit a body made entirely of unambiguous decimal records. Retain the
header for downstream rules and all text for grouped or exponential data.
"""
import hashlib
import os
import re

from . import experiment_io, member_io, rule_files
from .delimited_records import MAX_BYTES


_HEADER = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
# Intersect this alphabet with the permission lexer's numeric record grammar.
# No words, quoting, paths or executable expressions can be elided.
_DECIMAL_CHARS = re.compile(r"[-+0-9.,\t]+")
_MAX_LINE = 255


def _ambiguous(line, entries):
    for token in line.casefold().split("\t"):
        if token in entries or token.partition(".")[0] in entries:
            return True
    return False


def _fields(line, sep, entries):
    names = line.split(sep)
    if len(names) < 2 or len(set(names)) != len(names) or _ambiguous(line, entries):
        raise ValueError
    if not all(_HEADER.fullmatch(name) for name in names):
        raise ValueError
    return len(names)


def _line(raw):
    text = raw.decode("ascii").removesuffix("\n").removesuffix("\r")
    if len(text) > _MAX_LINE:
        raise ValueError
    return text


def _record(raw, sep, other, width, entries, pattern):
    record = _line(raw)
    if record.count(sep) != width - 1 or other in record:
        raise ValueError
    if not pattern.fullmatch(record) or _ambiguous(record, entries):
        raise ValueError
    return record


def _records(stream, suffix, entries, pattern, digest, can_retain, size):
    sep, other = ("\t", ",") if suffix == ".tsv" else (",", "\t")
    first = stream.readline(_MAX_LINE + 3)
    digest.update(first)
    header = _line(first)
    width = _fields(header, sep, entries)
    total = len(first)
    decimal = True
    next_check = experiment_io.CHECK_BYTES
    while raw := stream.readline(_MAX_LINE + 3):
        total += len(raw)
        if total > size:
            raise ValueError
        if total >= next_check:
            experiment_io.poll()
            next_check += experiment_io.CHECK_BYTES
        record = _record(raw, sep, other, width, entries, pattern)
        if not _DECIMAL_CHARS.fullmatch(record):
            if not can_retain:
                raise ValueError
            decimal = False
        digest.update(raw)
    if total == len(first):
        raise ValueError
    return total, header if decimal else None


def _review(stream, size, expected, suffix, entries, pattern, text_budget):
    digest = hashlib.sha256()
    total, header = _records(stream, suffix, entries, pattern, digest, size <= text_budget, size)
    if total != size or digest.hexdigest() != expected:
        raise ValueError
    if header is not None:
        return header + "\n", 0

    # A label can itself name a forbidden command. Keep all of this bounded
    # table, checking the second read against the same approved digest.
    stream.seek(0)
    raw = stream.read(size + 1)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError
    return raw.decode("ascii").replace("\r\n", "\n"), size


def _stamp(root, candidate):
    return rule_files.signature(root.stat()), rule_files.signature(candidate.stat())


class ReviewedTables:
    """Short lived. Never reuse across dispatches, projects or approvals."""
    def __init__(self, digests):
        self.digests = dict(digests)
        self.remaining = experiment_io.MAX_INPUT_BYTES
        self.text_budget = MAX_BYTES
        self.checked = {}

    def inspect(self, root, candidate, entry_names, pattern):
        relative = candidate.relative_to(root).as_posix()
        suffix = candidate.suffix.lower()
        if suffix not in (".csv", ".tsv") or relative not in self.digests:
            raise ValueError
        stamp = _stamp(root, candidate)
        if candidate not in self.checked:
            with member_io.open_file(root, relative) as stream:
                size = os.fstat(stream.fileno()).st_size
                if size > self.remaining:
                    raise ValueError
                names = {name.casefold() for name in entry_names(root)}
                text, retained = _review(stream, size, self.digests[relative], suffix, names,
                                         pattern, self.text_budget)
            self.remaining -= size
            self.text_budget -= retained
            self.checked[candidate] = stamp, text
        expected, text = self.checked[candidate]
        if expected != stamp or stamp != _stamp(root, candidate):
            raise ValueError
        return text
