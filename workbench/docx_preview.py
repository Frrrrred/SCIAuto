"""Budgeted WordprocessingML text preview shared by desktop and agent tools."""
import io
import posixpath
import re
import struct
import zipfile
import zlib
from xml.parsers import expat


MAX_ENTRIES = 4096
MAX_DIRECTORY = 8 * 1024 * 1024
MAX_DECLARED = 128 * 1024 * 1024
MAX_XML = 8 * 1024 * 1024
BLOCK = 16384
MAIN = "word/document.xml"
NAMESPACES = {"http://schemas.openxmlformats.org/wordprocessingml/2006/main",
              "http://purl.oclc.org/ooxml/wordprocessingml/main"}


class PreviewError(ValueError):
    pass


def _directory(raw, stream):
    end = zipfile._EndRecData(stream)
    if not end or end[1] or end[2] or end[3] != end[4]:
        raise PreviewError("Word 归档目录无效")
    count, size, offset = end[4:7]
    if not 0 < count <= MAX_ENTRIES or size > MAX_DIRECTORY or offset + size > len(raw):
        raise PreviewError("Word 归档目录超限或损坏")
    # Count actual records before ZipFile constructs one object per entry.
    stop = offset + size
    if end[0] != zipfile.stringEndArchive or stop != end[zipfile._ECD_LOCATION]:
        raise PreviewError("Word 归档目录位置或格式不支持")
    for _ in range(count):
        if offset + 46 > stop or raw[offset:offset+4] != zipfile.stringCentralDir:
            raise PreviewError("Word 归档目录损坏")
        name, extra, comment = struct.unpack_from("<HHH", raw, offset + 28)
        offset += 46 + name + extra + comment
    if offset != stop:
        raise PreviewError("Word 归档目录条目不一致")
    return count


def _blocks(raw, offset, info):
    if info.file_size > MAX_XML or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise PreviewError("Word 正文超限或压缩格式不支持")
    decoder = zlib.decompressobj(-15) if info.compress_type == zipfile.ZIP_DEFLATED else None
    stop = offset + info.compress_size
    if stop > len(raw):
        raise PreviewError("Word 正文不完整")
    total = crc = 0
    pending = b""
    while offset < stop or pending:
        budget = min(BLOCK, MAX_XML - total + 1)
        if not pending:
            n = min(BLOCK if decoder else budget, stop-offset)
            pending = raw[offset:offset+n]
            offset += n
        block = decoder.decompress(pending, budget) if decoder else pending
        pending = decoder.unconsumed_tail if decoder else b""
        total += len(block)
        if total > MAX_XML or total > info.file_size:
            raise PreviewError("Word 正文实际展开量超限")
        if decoder and decoder.unused_data:
            raise PreviewError("Word 正文压缩长度不一致")
        crc = zlib.crc32(block, crc)
        yield block
    if total != info.file_size or crc != info.CRC or (decoder and not decoder.eof):
        raise PreviewError("Word 正文长度或校验不一致")


def _preview(raw, limit):
    stream = io.BytesIO(raw)
    expected_count = _directory(raw, stream)
    with zipfile.ZipFile(stream) as archive:
        entries = archive.infolist()
        if len(entries) != expected_count:
            raise PreviewError("Word 归档目录条目不一致")
        if sum(item.file_size for item in entries) > MAX_DECLARED:
            raise PreviewError("Word 归档声明展开量超限")
        matches = [i for i in entries if posixpath.normpath(i.filename.replace("\\", "/")).lstrip("/").casefold() == MAIN]
        if len(matches) != 1 or matches[0].orig_filename != MAIN or matches[0].flag_bits & 1:
            raise PreviewError("Word 正文缺失、重复或不可读")
        info = matches[0]
        # Validate the local filename and overlap using ZipFile before reading
        # the compressed stream independently of the advertised output size.
        with archive.open(info):
            offset = stream.tell()
        pieces = []
        length = depth = 0
        inside = gap = truncated = False
        parser = expat.ParserCreate(namespace_separator="}")

        def start(name, attrs):
            nonlocal depth, inside
            ns, _, tag = name.rpartition("}")
            if depth == 0 and (ns not in NAMESPACES or tag != "document"):
                raise PreviewError("Word 正文根元素无效")
            depth += 1
            if ns in NAMESPACES and tag == "t":
                inside = True

        def end(name):
            nonlocal depth, inside, gap
            depth -= 1
            ns, _, tag = name.rpartition("}")
            if ns in NAMESPACES and tag == "t":
                inside, gap = False, True

        def chars(value):
            nonlocal length, gap, truncated
            if not inside or truncated:
                return
            for token in re.findall(r"\s+|\S+", value):
                if token.isspace():
                    gap = True
                    continue
                text = (" " if gap and length else "") + token
                gap = False
                room = limit - length
                if room:
                    pieces.append(text[:room])
                    length += min(len(text), room)
                if len(text) > room:
                    truncated = True
                    return

        def refuse(*unused):
            raise PreviewError("Word 正文不支持 DTD 或外部实体")
        parser.StartElementHandler, parser.EndElementHandler = start, end
        parser.CharacterDataHandler, parser.StartDoctypeDeclHandler = chars, refuse
        for block in _blocks(raw, offset, info):
            parser.Parse(block, False)
        parser.Parse(b"", True)
    return {"previewStatus": "truncated" if truncated else ("complete" if length else "empty"),
            "text": "".join(pieces), "truncated": truncated}


def preview(raw, limit):
    try:
        return _preview(raw, limit)
    except (PreviewError, expat.ExpatError, zipfile.BadZipFile, zlib.error, OSError, EOFError,
            NotImplementedError, UnicodeError, LookupError, struct.error, RuntimeError) as exc:
        message = str(exc) if isinstance(exc, PreviewError) else "Word 正文或归档损坏"
        return {"previewStatus": "refused", "text": "", "truncated": False, "error": message}
