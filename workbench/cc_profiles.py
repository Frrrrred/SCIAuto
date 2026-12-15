"""CC Switch app capabilities. No upstream provider configuration or login data."""
import re

from sciauto import route_policy
from sciauto.contracts import DomainError

LABELS = {"claude": "Claude Code", "claude-desktop": "Claude Desktop", "codex": "Codex",
          "gemini": "Gemini", "agy": "Antigravity", "grokbuild": "Grok Build"}
PROTOCOLS = {"claude": ("messages",), "claude-desktop": ("messages",), "codex": ("responses", "chat"),
             "gemini": ("gemini",), "agy": ("gemini", "chat"), "grokbuild": ("responses",)}
GENAI_NAME = re.compile(r"models/[a-zA-Z0-9][a-zA-Z0-9_.:@-]*")


def _invalid():
    return DomainError("invalid_cc_model", "请核对手动模型的渠道、协议和 ID，同一渠道的 ID 不可重复。", http_status=400)


def _manual_entry(item):
    if not isinstance(item, dict):
        raise _invalid()
    profile, wire, name = (item.get(k) for k in ("profile", "protocol", "id"))
    if not isinstance(profile, str) or wire not in PROTOCOLS.get(profile, ()):
        raise _invalid()
    if not isinstance(name, str):
        raise _invalid()
    name = name.strip()
    if wire == "gemini":
        name = "models/" + name.removeprefix("models/")
        if not GENAI_NAME.fullmatch(name):
            raise _invalid()
    if not 1 <= len(name) <= 384 or not name.isprintable() or " " in name:
        raise _invalid()
    if route_policy.paid(name, allow_ccswitch_managed=False) or name.startswith(("hub-", "ccs-via-")):
        raise _invalid()
    return {"profile": profile, "protocol": wire, "id": name}


def manual_entries(items, secret=""):
    if not isinstance(items, list) or len(items) > 64:
        raise _invalid()
    entries = [_manual_entry(row) for row in items]
    if len({(r["profile"], r["id"]) for r in entries}) != len(entries):
        raise _invalid()
    if secret and any(secret in r["id"] for r in entries):
        raise _invalid()
    return entries
