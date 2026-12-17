"""Bounded public search. Return untrusted leads, never visit results or relay a whole turn."""
import ipaddress
import json
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import parse_qsl, quote, urlencode, urldefrag

from sciauto.public_http import endpoint
from .mcp_providers.query_privacy import public_query, reject_credentials


_ANTIBOT_AND_LOGIN_PATTERNS = (
    ("captcha_or_antibot_gate", re.compile(r"cf-turnstile", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"g-recaptcha", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"hcaptcha", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"altcha-widget", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"verify\s+you\s+are\s+human", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"captcha-delivery", re.I)),
    ("login_wall_gate", re.compile(r"<input\b[^>]*type\s*=\s*[\"']?password\b", re.I)),
    ("login_wall_gate", re.compile(r"<title[^>]*>\s*(?:sign\s+in|log\s+in|institutional\s+login|sso\s+login)\b", re.I)),
)


def check_gate(raw):
    kind = next((key for key, pattern in _ANTIBOT_AND_LOGIN_PATTERNS if pattern.search(raw)), None)
    if not kind and "cloudflare" in raw.lower() and re.search(r"just\s+a\s+moment", raw, re.I):
        kind = "captcha_or_antibot_gate"
    if not kind:
        return None
    message = "目标网页要求人工验证或登录，已停止抓取。请在浏览器中核对访问权限。"
    return dict(ok=False, needsHumanTakeover=True, status="human_required",
                blockedReason=kind, message=message, error=message)


def has_body(page):
    return bool(page.body and not re.fullmatch(r"(?:loading|加载中)[.…]*", page.body, re.I))


_LOCAL = (".local", ".internal", ".localhost", ".lan", ".home")
_SENSITIVE = re.compile(
    r"\b(?:bearer\s+|(?:sk-|gh[pousr]_|github_pat_)[\w-]{8,}|"
    r"(?:[\w-]*(?:token|secret|password|signature|[_-]key)|apikey|key|authorization|auth|code|sig)\s*[:=])",
    re.I,
)
_PRIVATE = re.compile(r"[\\/@\x00-\x1f\x7f]|\b\w+://")


def _private_host(host):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host or host.endswith(_LOCAL) or host.replace(".", "").isdigit()
    return not ip.is_global or ip.is_multicast or ip.is_reserved


def check_url(url):
    """Filter displayed links without DNS lookups. The HTTP transport pins the address on use."""
    parsed, port = endpoint(url)
    reject_credentials(url)
    if _private_host(parsed.hostname.rstrip(".").lower()):
        raise ValueError("private host")
    for key, value in parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=64):
        if _SENSITIVE.search(key + "=" + value):
            raise ValueError("sensitive parameter")
    return parsed, port


class PageText(HTMLParser):
    """Extract text, keeping metadata out of the body and dropping inactive content."""
    ignored = {"script", "style", "noscript", "template", "svg", "iframe"}

    def __init__(self, markup):
        super().__init__()
        self._title, self._body = [], []
        self._hidden = None
        self._in_title = False
        self.feed(markup)
        self.close()
        self.title = " ".join("".join(self._title).split())
        self.body = " ".join(" ".join(self._body).split())

    def handle_starttag(self, tag, attrs):
        if self._hidden:
            return
        if tag in self.ignored:
            self._hidden = tag
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == self._hidden:
            self._hidden = None
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if not self._hidden:
            (self._title if self._in_title else self._body).append(data)


def _query(ctx, args):
    raw = args.get("query")
    if not isinstance(raw, str) or not 1 <= len(raw) <= 300:
        raise ValueError("请输入 1 至 300 字的公开检索词")
    if _PRIVATE.search(raw) or _SENSITIVE.search(raw):
        raise ValueError("请仅使用公开关键词，去除路径、网址、账号和凭据")
    folder = Path(ctx.project_path).name if ctx.project_path else ""
    gate = public_query(raw, private_terms=[folder])
    if not gate["sanitizedQuery"]:
        raise ValueError("没有可发送的公开检索词")
    return gate["sanitizedQuery"], gate["redacted"]


def _request(provider, query, limit):
    if provider == "wiby":
        return "https://wiby.me/", "https://wiby.org/json/?" + urlencode({"q": query})
    if provider == "wikipedia":
        language = "zh" if re.search(r"[\u4e00-\u9fff]", query) else "en"
        origin = f"https://{language}.wikipedia.org/"
        params = {"action":"query", "list":"search", "srsearch":query, "srlimit":limit, "format":"json"}
        return origin, origin + "w/api.php?" + urlencode(params)
    raise ValueError("请选择 wiby 或 wikipedia")


def _entry(provider, origin, row):
    if provider == "wiby":
        url, title, snippet = row["URL"], row["Title"], row.get("Snippet", "")
    else:
        title, snippet = row["title"], row.get("snippet", "")
        url = origin + "wiki/" + quote(title.replace(" ", "_"), safe="")
    if not all(isinstance(x, str) for x in (url, title, snippet)):
        raise ValueError("invalid result")
    check_url(url)
    text = PageText(title[:2048]).body
    if not text:
        raise ValueError("missing title")
    return dict(url=urldefrag(url).url, title=text[:240], snippet=PageText(snippet[:4096]).body[:450])


def _results(provider, origin, data, limit):
    payload = json.loads(data)
    rows = payload if provider == "wiby" else payload["query"]["search"]
    if not isinstance(rows, list):
        raise ValueError("invalid provider response")
    items = {}
    for row in rows[:50]:
        try:
            entry = _entry(provider, origin, row)
        except (KeyError, TypeError, AttributeError, ValueError, AssertionError):
            continue
        items.setdefault(entry["url"], entry)
        if len(items) == limit:
            break
    if rows and not items:
        raise ValueError("no usable public links")
    return list(items.values())


def search(ctx, args, fetch):
    query, redacted = _query(ctx, args)
    limit = max(1, min(10, int(args.get("max_results", 5))))
    provider = args.get("provider", "wiby")
    origin, url = _request(provider, query, limit)
    receipt = dict(source=provider, sourceUrl=origin, query=query, privacyGeneralized=redacted,
                   scope="independent_static_sites" if provider == "wiby" else "encyclopedia",
                   count=0, items=[], untrusted=True, needsHumanTakeover=False)
    ctx.guard()
    data, error = fetch(url)
    if error:
        return {**receipt, **error}
    try:
        items = _results(provider, origin, data, limit)
    except (ValueError, KeyError, TypeError, RecursionError):
        return dict(receipt, ok=False, status="invalid_response", error="搜索服务返回格式异常或没有可用的公开链接")
    return dict(receipt, ok=True, status="ok" if items else "empty", count=len(items), items=items)
