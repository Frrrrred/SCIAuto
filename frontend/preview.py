"""Serve a renderer build on loopback for offline visual comparison."""

import argparse
from collections import OrderedDict
from functools import partial
import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
from pathlib import Path, PurePosixPath
import re
from threading import Lock
from urllib.parse import unquote, urlsplit

import renderer

_ASSET_TYPES = dict((
    (".js", "text/javascript"),
    (".mjs", "text/javascript"),
    (".html", "text/html"),
    (".css", "text/css"),
    (".json", "application/json"),
    (".svg", "image/svg+xml"),
    (".ico", "image/x-icon"),
    (".webp", "image/webp"),
    (".png", "image/png"),
    (".mrc", "application/octet-stream"),
    (".map", "application/octet-stream"),
    (".drawio", "application/xml"),
    (".wasm", "application/wasm"),
    (".woff2", "font/woff2"),
    (".woff", "font/woff"),
    (".ttf", "font/ttf"),
    (".otf", "font/otf"),
))


def asset_mime(name):
    """Keep the Windows registry scan off the workbench's first page load."""
    known = _ASSET_TYPES.get(PurePosixPath(name).suffix.lower())
    return known or mimetypes.guess_type(name)[0] or "application/octet-stream"


POLICY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "font-src 'self' data:; worker-src 'self' blob:; connect-src 'self'; "
    "frame-src 'none'; object-src 'none'; form-action 'none'; base-uri 'self'"
)

_IMMUTABLE_ASSET_RE = re.compile(r"(?:^|/)assets/(?!sciauto-)[^/]+-[A-Za-z0-9_-]{8}\.(?:js|mjs|css|woff2?|ttf|otf|wasm)$")
_COMPRESSIBLE_MIMES = frozenset(
    {
        "application/javascript",
        "text/javascript",
        "application/json",
        "application/xml",
        "image/svg+xml",
        "application/wasm",
    }
)
_CACHE_MAX_BYTES = 32 * 1024 * 1024
_CACHE_ITEM_MAX_BYTES = 4 * 1024 * 1024
_ASSET_MEM_CACHE = OrderedDict()
_cache_size = 0
_ASSET_CACHE_LOCK = Lock()
_LOAD_LOCKS = tuple(Lock() for _ in range(16))


def lookup(url, accept, files):
    name = unquote(urlsplit(url).path).lstrip("/")
    if ".." in name.split("/") or "\\" in name or ":" in name:
        return None
    if name in files:
        return name
    if not name or ("text/html" in accept and not PurePosixPath(name).suffix):
        return "index.html"
    return None


def _is_compressible(mime: str) -> bool:
    return mime.startswith("text/") or mime in _COMPRESSIBLE_MIMES


def _accepts_gzip(accept_encoding: str) -> bool:
    if not accept_encoding or "gzip" not in accept_encoding.lower():
        return False
    for part in accept_encoding.split(","):
        tokens = [t.strip() for t in part.split(";")]
        if tokens and tokens[0].lower() in ("gzip", "x-gzip"):
            for param in tokens[1:]:
                if param.lower().startswith("q="):
                    try:
                        return float(param[2:]) > 0.0
                    except ValueError:
                        return True
            return True
    return False


def _etag_matches(if_none_match: str, etag: str) -> bool:
    if not if_none_match:
        return False
    for raw_tok in if_none_match.split(","):
        tok = raw_tok.strip()
        if tok == "*":
            return True
        if tok.startswith("W/"):
            tok = tok[2:].strip()
        if tok == etag:
            return True
    return False


def _load_asset_entry(target: Path, digest: str, gzip_requested: bool) -> tuple[bytes, bool]:
    """Serve only bytes matching the startup inventory, even after a disk replacement."""
    global _cache_size
    key = (digest, gzip_requested)
    # Serialize identical misses, keeping disk reads and compression outside the LRU lock.
    with _LOAD_LOCKS[int(digest[0], 16)]:
        with _ASSET_CACHE_LOCK:
            if key in _ASSET_MEM_CACHE:
                _ASSET_MEM_CACHE.move_to_end(key)
                return _ASSET_MEM_CACHE[key]
            raw = _ASSET_MEM_CACHE.get((digest, False), (None, False))[0]
        if raw is None:
            raw = target.read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("工作台资源已改变")
        packed = gzip.compress(raw, compresslevel=6, mtime=0) if gzip_requested and len(raw) >= 512 else None
        result = (packed, True) if packed and len(packed) < len(raw) else (raw, False)
        size = len(result[0])
        if size <= min(_CACHE_ITEM_MAX_BYTES, _CACHE_MAX_BYTES):
            with _ASSET_CACHE_LOCK:
                while _cache_size + size > _CACHE_MAX_BYTES or len(_ASSET_MEM_CACHE) >= 1024:
                    _, (evicted, _) = _ASSET_MEM_CACHE.popitem(last=False)
                    _cache_size -= len(evicted)
                _ASSET_MEM_CACHE[key] = result
                _cache_size += size
        return result


class LocalRenderer(BaseHTTPRequestHandler):
    policy = POLICY

    def __init__(self, *args, root, files):
        self.root, self.files = root, files
        super().__init__(*args)

    def do_GET(self):
        headers = getattr(self, "headers", None) or {}
        get_hdr = headers.get if hasattr(headers, "get") else (lambda _k, default="": default)
        name = lookup(self.path, get_hdr("Accept", ""), self.files)
        if name is None or name not in self.files:
            self.send_error(404)
            return
        digest = self.files[name]
        etag = f'"{digest}"'
        mime = asset_mime(name)
        compressible = _is_compressible(mime)
        cache_ctl = "public, max-age=31536000, immutable" if _IMMUTABLE_ASSET_RE.search(name) else "no-cache"
        matched = _etag_matches(get_hdr("If-None-Match", ""), etag)
        if not matched:
            try:
                want_gzip = compressible and _accepts_gzip(get_hdr("Accept-Encoding", ""))
                payload, is_gzipped = _load_asset_entry(self.root / name, digest, want_gzip)
            except (OSError, ValueError):
                self.send_error(404)
                return
        self.send_response(304 if matched else 200)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_ctl)
        self.send_header("Content-Security-Policy", self.policy)
        self.send_header("X-Content-Type-Options", "nosniff")
        if compressible:
            self.send_header("Vary", "Accept-Encoding")
        if not matched:
            self.send_header("Content-Type", mime)
            if is_gzipped:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(payload)))
        try:
            self.end_headers()
            if not matched:
                self.wfile.write(payload)
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def log_message(self, *args):
        pass


def handler(root):
    return partial(LocalRenderer, root=root, files=renderer.inventory(root))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=renderer.DEFAULT_HOME)
    parser.add_argument("--port", type=int, default=4173)
    parser.add_argument("--reference", action="store_true")
    args = parser.parse_args()
    if args.reference:
        renderer.verify(args.workspace)
    site = args.workspace / "src" if args.reference else renderer.build(args.workspace)
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler(site)) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
