"""Compatibility facade aliasing `sciauto.privacy` in package mode with standalone `python -I` fallback."""
from __future__ import annotations

import sys

try:
    from sciauto import privacy as _sciauto_privacy

    def _budgeted_check_stream(stream, depth: int = 0, *, budget=None) -> None:
        if budget is None:
            try:
                from workbench.archive_budget import ArchiveBudget

                budget = ArchiveBudget()
            except ImportError:
                budget = _sciauto_privacy._DefaultArchiveBudget()
        _sciauto_privacy._check_archive(stream, depth, budget)

    _sciauto_privacy.check_stream = _budgeted_check_stream
    globals().update({k: v for k, v in vars(_sciauto_privacy).items() if not k.startswith("__")})
    if __name__ != "<run_path>":
        sys.modules[__name__] = _sciauto_privacy
except ModuleNotFoundError:
    import hashlib
    import re
    import secrets
    from tempfile import SpooledTemporaryFile
    import traceback
    from urllib.parse import unquote_to_bytes
    import zipfile

    _LOCAL = rb"https?://(?:127[.]0[.]0[.]1|localhost|\[::1\]):[0-9]{1,5}"
    _BOOTSTRAP_BYTES = 32
    _DEPLOYED_WIDTHS = frozenset({43})
    _issued: set[bytes] = set()

    def issue_bootstrap() -> str:
        value = secrets.token_urlsafe(_BOOTSTRAP_BYTES)
        _issued.add(hashlib.sha256(value.encode("ascii")).digest())
        return value

    _FRAGMENT = re.compile(
        rb"(?i)(" + _LOCAL + rb"/?#|" + _LOCAL + rb"/[^\s#<>\"']{1,256}#)([A-Za-z0-9_%-][A-Za-z0-9_~.%+-]*)"
    )
    _AUTH_HEADER = re.compile(
        rb"""(?i)(\b(?:proxy-)?authorization["']?[ \t]*[:=][ \t]*["']?bearer[ \t]+)([a-z0-9_~+/%.-][a-z0-9_~+/%=.:-]*)"""
    )
    _HEADER_TEMPLATE = re.compile(rb"YOUR_(?:API_)?(?:KEY|TOKEN)")
    _WORD_HEADING = re.compile(rb"[a-z][a-z]+")
    _SECTION_HEADING = re.compile(rb"[A-Za-z][a-z]*(?:[-_](?:[A-Za-z][a-z]*|[0-9]+))+")
    _PRIVATE_FIELDS = frozenset(("authorization", "proxyauthorization", "bootstraptoken", "bootstrapsecret"))

    def _private_match(pattern, match) -> bool:
        value = match[2]
        if hashlib.sha256(value).digest() in _issued:
            return True
        if pattern is _AUTH_HEADER:
            word = value.removesuffix(b".")
            return hashlib.sha256(word).digest() in _issued or not _HEADER_TEMPLATE.fullmatch(word)
        anchor = value.rstrip(b".")
        if b"%" in anchor:
            anchor = unquote_to_bytes(anchor)
        if hashlib.sha256(anchor).digest() in _issued:
            return True
        path = match[1].partition(b"://")[2].partition(b"/")[2].removesuffix(b"#")
        named_document = path.lower().endswith((b".html", b".htm", b".md"))
        section = _SECTION_HEADING.fullmatch(anchor)
        if not anchor.isascii():
            try:
                label = anchor.decode("utf8")
            except UnicodeDecodeError:
                return True
            prefix = re.match(rb"[A-Za-z0-9_-]*", anchor)[0]
            if len(prefix) in _DEPLOYED_WIDTHS or hashlib.sha256(prefix).digest() in _issued:
                return True
            if all(c.isalnum() or c in "-_" for c in label):
                return False
        if named_document and section:
            return False
        if len(anchor) in _DEPLOYED_WIDTHS or len(anchor) == (_BOOTSTRAP_BYTES * 8 + 5) // 6:
            return True
        if path and len(anchor) < 20:
            return False
        if len(anchor) > 4 and section:
            return False
        if 5 <= len(anchor) < 16 and _WORD_HEADING.fullmatch(anchor):
            return False
        return True

    def redact(text: str, *, secret: str = "") -> str:
        raw = text.encode("utf-8")
        for pattern in (_FRAGMENT, _AUTH_HEADER):
            raw = pattern.sub(lambda m: m[1] + b"[REDACTED]" if _private_match(pattern, m) else m[0], raw)
        value = raw.decode("utf-8")
        return value.replace(secret, "[REDACTED]") if secret else value

    def reraise_public(error: BaseException, *, secret: str = ""):
        chain = "".join(traceback.TracebackException.from_exception(error).format())
        if redact(chain, secret=secret) != chain:
            raise RuntimeError(redact(str(error), secret=secret)) from None
        raise

    def public_value(value, *, secret: str = ""):
        if isinstance(value, str):
            return redact(value, secret=secret)
        if isinstance(value, (tuple, list)):
            return [public_value(item, secret=secret) for item in value]
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                label = redact(key, secret=secret) if isinstance(key, str) else key
                if label in result:
                    raise ValueError("Report contains indistinguishable redacted keys")
                private = str(key).casefold().replace("_", "").replace("-", "")
                result[label] = "[REDACTED]" if private in _PRIVATE_FIELDS else public_value(item, secret=secret)
            return result
        return value

    class CredentialDetected(ValueError):
        pass

    def _check_window(data: bytes, end: int) -> None:
        def sensitive(raw: bytes, stop: int) -> bool:
            for pattern in (_FRAGMENT, _AUTH_HEADER):
                for match in pattern.finditer(raw):
                    if match.start() >= stop:
                        break
                    if _private_match(pattern, match):
                        return True
            return False

        if sensitive(data, end) or (
            b"\x00" in data and sensitive(data.replace(b"\x00", b""), end - data.count(b"\x00", 0, end))
        ):
            raise CredentialDetected("Local bootstrap credential detected in release input")

    def check_bytes(data: bytes) -> None:
        _check_window(data, len(data))

    class _StandaloneArchiveBudget:
        def __init__(self, *, max_depth: int = 3, max_entries: int = 4096, max_total_bytes: int = 256 * 1024 * 1024):
            self.max_depth = max_depth
            self.max_entries = max_entries
            self.max_total_bytes = max_total_bytes
            self.total_entries = 0
            self.total_bytes = 0

        def inspect(self, stream, depth: int) -> bool:
            if depth > self.max_depth:
                raise ValueError("Nested archive depth limit exceeded")
            head = stream.read(4)
            stream.seek(0)
            return head == b"PK\x03\x04"

        def preflight(self, infolist) -> None:
            self.total_entries += len(infolist)
            if self.total_entries > self.max_entries:
                raise ValueError("Archive member count exceeds safety budget")

        def chunks(self, member):
            while chunk := member.read(1024 * 1024):
                self.total_bytes += len(chunk)
                if self.total_bytes > self.max_total_bytes:
                    raise ValueError("Archive uncompressed bytes exceed safety budget")
                yield chunk

    def _check_archive(stream, depth: int, budget) -> None:
        nested_archive = budget.inspect(stream, depth)
        tail = b""
        while chunk := stream.read(1024 * 1024):
            window = tail + chunk
            end = max(0, len(window) - 4096)
            _check_window(window, end)
            tail = window[end:]
        check_bytes(tail)
        stream.seek(0)
        if not nested_archive:
            return
        with zipfile.ZipFile(stream) as nested:
            budget.preflight(nested.infolist())
            check_bytes(nested.comment)
            for info in nested.infolist():
                check_bytes(info.filename.encode("utf8") + b" " + info.comment)
                if info.is_dir():
                    continue
                with nested.open(info) as member, SpooledTemporaryFile(max_size=4 * 1024 * 1024) as tmp:
                    for chunk in budget.chunks(member):
                        tmp.write(chunk)
                    tmp.seek(0)
                    try:
                        _check_archive(tmp, depth + 1, budget)
                    except CredentialDetected as error:
                        raise CredentialDetected(f"{error} · {redact(info.filename)}") from None
        stream.seek(0)

    def check_stream(stream, depth: int = 0, *, budget=None) -> None:
        _check_archive(stream, depth, budget or _StandaloneArchiveBudget())
