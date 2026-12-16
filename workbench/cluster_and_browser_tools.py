"""Retrieve public academic pages, pausing at interactive access gates."""
import html
import ipaddress
import re
from urllib.parse import urlparse

from . import agent_tools

TOOLPACK = "browser"

LABELS = {
    "sciauto_browser_research": "读取公开学术网页并在遇验证码或登录墙时交还人工接管",
}

_ANTIBOT_AND_LOGIN_PATTERNS = (
    ("captcha_or_antibot_gate", re.compile(r"cf-turnstile", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"g-recaptcha", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"hcaptcha", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"altcha-widget", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"verify\s+you\s+are\s+human", re.I)),
    ("captcha_or_antibot_gate", re.compile(r"just\s+a\s+moment.*?cloudflare", re.I | re.S)),
    ("captcha_or_antibot_gate", re.compile(r"captcha-delivery", re.I)),
    ("login_wall_gate", re.compile(r"<input\b[^>]*type=[\"']password[\"']", re.I)),
    ("login_wall_gate", re.compile(r"<title[^>]*>\s*(?:sign\s+in|log\s+in|institutional\s+login|sso\s+login)\b", re.I)),
)


def _assert_public_academic_url(url: str):
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise PermissionError("仅允许访问公开的 http/https 学术网页地址")
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal", ".localhost")):
        raise PermissionError(f"安全门禁拦截：禁止通过公开网页读取工具探测本机或内网地址 ({host})")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise PermissionError(f"安全门禁拦截：禁止访问回环、链路本地或私有网段 IP ({host})")
    except ValueError:
        pass


def _tool_browser_research(ctx, args):
    url = str(args["url"]).strip()
    _assert_public_academic_url(url)
    raw_html = agent_tools._http_get_text(url)[: 512 * 1024]

    for gate_kind, pat in _ANTIBOT_AND_LOGIN_PATTERNS:
        if pat.search(raw_html):
            return {
                "ok": False,
                "url": url,
                "needsHumanTakeover": True,
                "blockedReason": gate_kind,
                "message": "检测到目标页面存在人机验证 (CAPTCHA/Turnstile/Altcha) 或受保护登录墙门禁。已严格遵守安全合规准则停止自动抓取，请由用户在可见浏览器窗口人工完成后继续。",
            }

    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.I | re.S)
    title = html.unescape(re.sub(r"\s+", " ", title_m.group(1)).strip()) if title_m else url
    cleaned = re.sub(r"<(script|style|noscript)\b[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
    cleaned = html.unescape(re.sub(r"<[^>]+>", " ", cleaned))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return {
        "ok": True,
        "url": url,
        "needsHumanTakeover": False,
        "title": title[:240],
        "excerpt": cleaned[:4000],
    }


_s = agent_tools._s

SCHEMAS = [
    agent_tools._obj_schema(
        "sciauto_browser_research",
        "Fetch and extract structured text from a public academic web page, halting cleanly with needsHumanTakeover=true whenever a CAPTCHA, Turnstile, Altcha, or login gate is encountered.",
        {"url": _s("Public HTTPS URL to read.")},
        required=("url",),
    ),
]

HANDLERS = {
    "sciauto_browser_research": _tool_browser_research,
}
