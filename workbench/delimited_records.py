"""Strict, bounded CSV/TSV records for streaming previews and archived comparisons."""
import csv
import hashlib
import io

MAX_BYTES = 32 << 20
MAX_RECORD_CHARS = 256 << 10


class HashedReader(io.RawIOBase):
    """Single-pass byte count and digest. The caller owns the open file handle."""

    def __init__(self, stream, size, *, limit=MAX_BYTES, progress=None):
        super().__init__()
        if not 0 <= size <= limit:
            raise ValueError(f"CSV 或 TSV 超过 {limit >> 20} MiB 流式核验上限")
        self.stream = stream
        self.remaining = size
        self.progress = progress
        self.digest = hashlib.sha256()
        self.prefix = b""

    def readable(self):
        return True

    def readinto(self, buffer):
        if not buffer:
            return 0
        block = self.stream.read(min(len(buffer), self.remaining+1, 65536))
        self.remaining -= len(block)
        if self.remaining < 0 or (self.remaining and not block):
            raise ValueError("读取期间工程文件已更改")
        if len(self.prefix) < 5:
            self.prefix = (self.prefix + block[:5])[:5]
        if b"\0" in block or self.prefix == b"%PDF-":
            raise ValueError("文件包含二进制内容，无法作为表格核验")
        self.digest.update(block)
        if self.progress:
            self.progress(len(block))
        buffer[:len(block)] = block
        return len(block)


def _header(rows):
    header = next(rows, [])
    if not header or len(header) > 1024 or len(set(header)) != len(header):
        raise ValueError("缺少表头、字段重复或表格过宽")
    if any(not field.strip() or len(field) > 256 for field in header):
        raise ValueError("字段名为空或过长")
    return header


def records(stream, separator, max_chars=MAX_RECORD_CHARS):
    """Count quoted newlines against the same record, before allocating its fields."""
    remaining = max_chars

    def lines():
        nonlocal remaining
        while line := stream.readline(remaining + 1):
            remaining -= len(line)
            if remaining < 0:
                raise ValueError("单条表格记录过长")
            yield line

    rows = csv.reader(lines(), delimiter=separator, strict=True)
    header = _header(rows)
    yield header
    remaining = max_chars
    for row in rows:
        if len(row) != len(header):
            raise ValueError(f"第 {rows.line_num} 行的列数与表头不符")
        yield row
        remaining = max_chars
