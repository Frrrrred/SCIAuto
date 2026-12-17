"""Batched, project-confined text scans for automation receipts."""
from __future__ import annotations

from fnmatch import fnmatch
from functools import lru_cache
from itertools import islice
import os
from pathlib import Path
import stat

from . import manuscript_io, member_io, memory_sources

MAX_FILE_BYTES = 16 * 1024 * 1024
PAGE_SIZE = 50


class OversizeFile(ValueError):
    pass


def matches(pattern):
    """Anchor a workspace glob at the project root, including ** on older Python versions."""
    parts = pattern.split("/")

    def match(path):
        names = path.split("/")

        @lru_cache(None)
        def visit(i, j):
            if j == len(parts):
                return i == len(names)
            if parts[j] == "**":
                return visit(i, j + 1) or (i < len(names) and visit(i + 1, j))
            return i < len(names) and fnmatch(names[i], parts[j]) and visit(i + 1, j + 1)

        return visit(0, 0)
    return match


def manuscript(path):
    name = Path(path)
    return (name.suffix.lower() in (".md", ".tex", ".typ")
            and name.name.casefold() not in ("agents.md", "process.md", "handoff.md"))


def _candidates(root, key, accept, skipped, check, recursive):
    excluded = (".sciauto", ".sciauto-control", ".git", ".hg", ".svn")
    for name, directory, _ in member_io.walk(root, root_key=key, excluded=excluded, skipped=skipped, recursive=recursive):
        check()
        if not directory and accept(name):
            yield name


def check_source(root, name):
    if any(part.startswith(".") for part in Path(name).parts):
        raise PermissionError("隐藏路径不参与自动巡检")
    if os.path.lexists(root / ".sciauto" / "provenance.sqlite3") or memory_sources.ledger_expected(root):
        memory_sources.member(root, name, {})
    manuscript_io.check_path(root, name, write=False)


def _read(root, name, key):
    check_source(root, name)
    with member_io.open_file(root, name, key) as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > MAX_FILE_BYTES:
            raise OversizeFile()
        raw = stream.read(size + 1)
        if len(raw) != size:
            raise OSError("文件在读取期间变更")
        if b"\x00" in raw:
            raise ValueError("binary input")
    return raw.decode("utf-8-sig")


def _reason(exc):
    if isinstance(exc, (memory_sources.EvidenceMissing, memory_sources.EvidenceBlinded)):
        return "无法确认工程盲锁状态或文件受盲锁保护"
    if isinstance(exc, OversizeFile):
        return "超过单文件 16 MiB 限制"
    if isinstance(exc, UnicodeError):
        return "非 UTF-8 文本"
    if isinstance(exc, PermissionError):
        return "无读取权限或文件受保护"
    if isinstance(exc, FileNotFoundError):
        return "文件已移除"
    return "读取或解析失败"


def _skipped_members(root, skipped, accept, unchecked):
    excluded = []
    for name in skipped:
        try:
            regular = stat.S_ISREG((root / name).lstat().st_mode)
        except OSError:
            regular = False
        if not regular:
            excluded.append(dict(path=name, reason="受保护或不可遍历，内部检查范围未知"))
        elif accept(name):
            unchecked.append(dict(path=name, reason="受保护、链接或读取期间已变更"))
    return excluded


def scan(root, control, accept, visit, *, batch_size=12, explicit="", recursive=True):
    key = control.root_key if control else None
    check = control.check if control else lambda: None
    skipped, unchecked, checked = [], [], []
    paths = iter([explicit]) if explicit else _candidates(root, key, accept, skipped, check, recursive)
    batches = 0
    while batch := list(islice(paths, batch_size)):
        batches += 1
        for name in batch:
            check()
            try:
                visit(name, _read(root, name, key))
                checked.append(name)
            except (OSError, ValueError) as exc:
                unchecked.append(dict(path=name, reason=_reason(exc)))
    excluded = _skipped_members(root, skipped, accept, unchecked)
    total = len(checked) + len(unchecked)
    coverage = dict(candidateCount=total, checkedCount=len(checked), uncheckedCount=len(unchecked),
                    batchSize=batch_size, batchCount=batches, unchecked=unchecked,
                    excludedDirectories=excluded, excludedDirectoryCount=len(excluded),
                    complete=not unchecked and not excluded)
    return checked, coverage


def omissions(coverage):
    return [f"- 未检查 {row['path']} · {row['reason']}"
            for group in ("unchecked", "excludedDirectories") for row in coverage[group]]


def _coverage_page(coverage, offset):
    total = 0
    for key in ("unchecked", "excludedDirectories"):
        rows = coverage.get(key)
        if isinstance(rows, list):
            total = max(total, len(rows))
            coverage[key] = rows[offset:offset + PAGE_SIZE]
    return total


def receipt_page(metrics, offset):
    """Limit the RPC projection only. The original metrics and Markdown stay complete on disk."""
    metrics.pop("owner", None)
    metrics.pop("schedule", None)
    total = max(_coverage_page(metrics.get(key) or {}, offset) for key in ("coverage", "bibCoverage"))
    if total > PAGE_SIZE:
        end = offset + PAGE_SIZE
        metrics["detailPage"] = dict(offset=offset, limit=PAGE_SIZE, total=total, nextOffset=end if end < total else None)
    for key, count in (("issues","issueCount"), ("lookupFailures","lookupFailureCount"),
                       ("noResults","noResultCount"), ("citationDetails","citationDetailCount"),
                       ("missingCitations","missingCitationCount")):
        rows = metrics.get(key)
        if isinstance(rows, list):
            metrics[count] = len(rows)
            metrics[key] = rows[:PAGE_SIZE]
    tiers = metrics.get("citationTiers")
    if isinstance(tiers, dict):
        metrics["citationTierCounts"] = {k:len(v) for k,v in tiers.items() if isinstance(v,list)}
        metrics["citationTiers"] = {k:v[:PAGE_SIZE] for k,v in tiers.items() if isinstance(v,list)}
    return metrics
