"""Read the public CCSwitch catalogue through a verified local connection."""

import json
import re
import socket
from dataclasses import dataclass, field


MAX_CATALOG_BYTES = 1 << 20
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


class CatalogError(ValueError):
    pass


class ServiceResponseError(CatalogError):
    def __init__(self, status, terminal):
        super().__init__(f"local service returned HTTP {status}")
        self.status = status
        self.terminal = terminal


class ContextResponseError(ServiceResponseError):
    turn_failure = "model_context"


ROUTED_CONTEXT_MESSAGE = ("Your input exceeds the context window of this model. "
                          "Please adjust your input and try again.")


def reports_context_limit(value):
    error = value.get("error")
    if not isinstance(error, dict):
        return False
    codes = ("context_length_exceeded", "context_window_exceeded")
    if error.get("code") in codes or error.get("type") in codes:
        return True
    return error.get("type") == "invalid_request_error" and error.get("message") == ROUTED_CONTEXT_MESSAGE


def is_terminal_error(value):
    if not isinstance(value, dict) or value.get("type") not in (None, "error"):
        return False
    error = value.get("error")
    kind = error.get("type") if isinstance(error, dict) else None
    return isinstance(kind, str) and bool(kind) and kind not in ("proxy_error", "stream_error", "stream_truncated")


def service_error(status, media, body):
    if not (400 <= status < 600 and media == b"application/json"):
        return ServiceResponseError(status, False)
    try:
        value = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        return ServiceResponseError(status, False)
    terminal = is_terminal_error(value)
    if terminal and status in (400, 413, 422) and reports_context_limit(value):
        return ContextResponseError(status, True)
    return ServiceResponseError(status, terminal)


@dataclass(frozen=True)
class PublishedModel:
    id: str
    display_name: str
    window_label: str = ""
    route_sha256: str = field(default="", repr=False)
    protocol: str = ""
    # No declaration and an explicit empty list are distinct.
    effort_levels: tuple[str, ...] | None = None


def published_options(model):
    """Only compact, typed hints may cross the paired host boundary."""
    fields = {}
    if getattr(model, "protocol", ""):
        fields["sciautoProtocol"] = model.protocol
    if getattr(model, "effort_levels", None) is not None:
        fields["sciautoEffortLevels"] = list(model.effort_levels)
    return fields


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CatalogError("duplicate JSON field")
        result[key] = value
    return result


def _public_text(value, limit):
    return isinstance(value, str) and len(value) <= limit and all(c.isprintable() for c in value)


def parse_catalog(raw: bytes) -> tuple[PublishedModel, ...]:
    if len(raw) > MAX_CATALOG_BYTES:
        raise CatalogError("catalogue exceeds the supported size")
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise CatalogError("invalid UTF-8 JSON catalogue") from exc
    rows = _catalogue_rows(document)
    models = []
    seen = set()
    for row in rows:
        model = _published_model(row)
        if model.id in seen:
            raise CatalogError("duplicate model identifier")
        seen.add(model.id)
        models.append(model)
    return tuple(models)


def _catalogue_rows(document):
    if not isinstance(document, dict) or not isinstance(document.get("data"), list):
        raise CatalogError("missing model list")
    if document.get("has_more", False) is not False:
        raise CatalogError("incomplete model catalogue")
    return document["data"]


def _published_model(row):
    if not isinstance(row, dict) or row.get("type") != "model":
        raise CatalogError("invalid model row")
    key = row.get("id")
    if not _public_text(key, 512) or not key:
        raise CatalogError("invalid model identifier")
    name = row.get("display_name", key)
    if not _public_text(name, 512):
        raise CatalogError("invalid model display name")
    route = row.get("sciautoRouteSha256", "")
    if not isinstance(route, str) or (route and not re.fullmatch("[a-f0-9]{64}", route)):
        raise CatalogError("invalid provider route revision")
    protocol = row.get("sciautoProtocol", "")
    if not isinstance(protocol, str) or not re.fullmatch("[a-z_]{0,40}", protocol):
        raise CatalogError("invalid route protocol")
    levels = row.get("sciautoEffortLevels")
    if "sciautoEffortLevels" in row:
        if not isinstance(levels, list) or any(value not in EFFORT_LEVELS for value in levels):
            raise CatalogError("invalid effort levels")
        levels = tuple(value for value in EFFORT_LEVELS if value in levels)
    return PublishedModel(key, name, _window_label(row.get("description")), route, protocol, levels)


def _window_label(description):
    if not isinstance(description,str):
        return ""
    parts = description.rsplit(" · ",2)
    numeric = re.fullmatch(r"([1-9][0-9]{0,2}(?:,[0-9]{3})+|[1-9][0-9]*) tokens?",parts[-1])
    if numeric:
        return numeric[1].replace(",","")
    if len(parts) == 3 and re.fullmatch(r"[1-9][0-9]*(?:[KM])?",parts[-1]):
        return parts[-1]
    return ""


def _line(source):
    line = source.readline(8193)
    if len(line) > 8192 or not line.endswith(b"\r\n"):
        raise CatalogError("incomplete or oversized HTTP line")
    return line[:-2]


def _headers(source):
    fields = {}
    size = 0
    while True:
        line = _line(source)
        if not line:
            return fields
        size += len(line) + 2
        if size > 65536:
            raise CatalogError("HTTP headers exceed supported size")
        key, sep, value = line.partition(b":")
        if not sep or not re.fullmatch(rb"[a-zA-Z0-9!#$%&'*+.^_`|~-]+", key):
            raise CatalogError("invalid HTTP header")
        fields.setdefault(key.lower(), []).append(value.strip())


def _pieces(source, size):
    read = getattr(source, "read1", source.read)
    while size:
        part = read(min(size,8192))
        if not part:
            raise CatalogError("incomplete HTTP response")
        size -= len(part)
        yield part


def _chunk_parts(source, limit):
    while True:
        length = _line(source).partition(b";")[0]
        if not re.fullmatch(rb"[0-9A-Fa-f]{1,12}", length):
            raise CatalogError("invalid chunk length")
        size = int(length,16)
        if not size:
            if _headers(source).keys() & {b"content-length", b"transfer-encoding"}:
                raise CatalogError("framing in HTTP trailers")
            return
        if limit is not None and size>limit:
            raise CatalogError("response exceeds the supported size")
        yield from _pieces(source,size)
        if source.read(2)!=b"\r\n":
            raise CatalogError("truncated chunk")
        if limit is not None:
            limit -= size


def _close_parts(source, limit):
    read = getattr(source, "read1", source.read)
    while part := read(8192 if limit is None else min(8192,limit+1)):
        if limit is not None:
            limit -= len(part)
        if limit is not None and limit<0:
            raise CatalogError("response exceeds the supported size")
        yield part


def _declared_size(value, limit):
    if not re.fullmatch(rb"[0-9]{1,12}",value) or limit is not None and int(value)>limit:
        raise CatalogError("invalid HTTP length")
    return int(value)


def body_parts(source,headers,limit,*,require_eof=True):
    lengths,transfers=headers.get(b"content-length",[]),headers.get(b"transfer-encoding",[])
    if lengths and transfers or len(lengths)>1:
        raise CatalogError("ambiguous HTTP framing")
    if transfers:
        if [value.lower() for value in transfers]!=[b"chunked"]:
            raise CatalogError("unsupported transfer coding")
        yield from _chunk_parts(source,limit)
    elif lengths:
        yield from _pieces(source,_declared_size(lengths[0],limit))
    else:
        yield from _close_parts(source,limit)
        return
    if require_eof and source.read(1):
        raise CatalogError("bytes after the declared HTTP entity")


def _body(source, headers, limit):
    return b"".join(body_parts(source, headers, limit))


def response_head(source):
    status = _line(source)
    match = re.fullmatch(rb"HTTP/1\.[01] ([2-5][0-9]{2})(?: [^\r\n]*)?", status)
    if not match:
        raise CatalogError("invalid HTTP status")
    code = int(match.group(1))
    headers = _headers(source)
    types = headers.get(b"content-type", [])
    media = types[0].split(b";", 1)[0].strip().lower() if len(types) == 1 else None
    return code,media,headers


def _response(source,limit):
    code,media,headers=response_head(source)
    return code,media,b"".join(body_parts(source,headers,limit))


def _check_operation(method, path, accept, body):
    base_path = path.split("?", 1)[0] if isinstance(path, str) else ""
    allowed = {("GET", "/v1/models", "application/json"), ("POST", "/v1/messages", "text/event-stream")}
    if (method, base_path, accept) not in allowed or (method == "GET") != (body is None):
        raise CatalogError("unsupported local service operation")


def gateway_headers(owner):
    # External managers have no in-process gateway capability.
    headers = getattr(type(owner), "gateway_headers", None)
    return headers(owner) if headers is not None else []


def request_bytes(owner, method, path, body, *, accept, timeout, limit, on_write=None):
    """One request per TCP connection. Verify the peer before writing and read through EOF."""
    _check_operation(method, path, accept, body)
    if method == "POST":
        from .route_policy import require_local_gateway
        require_local_gateway(owner, json.loads(body)["model"])
    owner.check_listener()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        connection.connect(("127.0.0.1", owner.port))
        owner.check_peer(connection.getsockname()[1])
        head = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{owner.port}", f"Accept: {accept}",
                "anthropic-version: 2023-06-01", "Connection: close", *gateway_headers(owner)]
        if body is not None:
            head.extend(["Content-Type: application/json", f"Content-Length: {len(body)}"])
        if on_write is not None:
            on_write()
        connection.sendall(("\r\n".join(head) + "\r\n\r\n").encode("ascii") + (body or b""))
        with connection.makefile("rb") as source:
            code, media, data = _response(source, limit)
    owner.check_listener()
    if code != 200:
        raise service_error(code, media, data)
    if media != accept.encode():
        raise CatalogError("unexpected response content type")
    return data


def fetch_catalog(owner, *, timeout=15, max_pages=20):
    return paged_catalog(lambda path: request_bytes(owner, "GET", path, None, accept="application/json",
                                                     timeout=timeout, limit=MAX_CATALOG_BYTES),max_pages)


def paged_catalog(fetch,max_pages=20):
    from urllib.parse import quote
    models,seen,cursors=[],set(),set()
    path="/v1/models"
    for _ in range(max_pages):
        raw=fetch(path)
        if len(raw)>MAX_CATALOG_BYTES:
            raise CatalogError("catalogue exceeds the supported size")
        try:
            doc=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_fields)
        except (UnicodeError,ValueError,RecursionError) as exc:
            raise CatalogError("invalid catalogue") from exc
        if not isinstance(doc,dict) or not isinstance(doc.get("data"),list) or type(doc.get("has_more",False)) is not bool:
            raise CatalogError("invalid catalogue page")
        for row in doc["data"]:
            model=_published_model(row)
            if model.id in seen:
                raise CatalogError("duplicate model identifier")
            seen.add(model.id)
            models.append(model)
        if not doc.get("has_more"):
            return tuple(models)
        cursor=doc.get("last_id",doc["data"][-1]["id"] if doc["data"] else None)
        if not _public_text(cursor,512) or not cursor or cursor in cursors or not doc["data"]:
            raise CatalogError("incomplete model catalogue")
        cursors.add(cursor)
        path="/v1/models?after_id="+quote(cursor,safe="")
    raise CatalogError("incomplete model catalogue")
