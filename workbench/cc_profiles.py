"""CC Switch app capabilities. No upstream provider configuration or login data."""
import re
import sqlite3

from sciauto import route_policy
from sciauto.contracts import DomainError

LABELS = {"claude": "Claude Code", "claude-desktop": "Claude Desktop", "codex": "Codex",
          "gemini": "Gemini", "agy": "Antigravity", "grokbuild": "Grok Build"}
# Coexisting providers are written into the indicated client, not a proxy listener.
CLIENTS = {"opencode": "OpenCode", "openclaw": "OpenClaw", "hermes": "Hermes", "pi": "Pi",
           "mcode": "MiniMax Code", "kimi": "Kimi Code", "dsh": "DeepSeek Harness",
           "omp": "Oh My Pi", "copilot": "GitHub Copilot CLI", "workbuddy": "WorkBuddy",
           "codebuddy": "CodeBuddy CLI", "zcode": "ZCode", "qoder": "Qoder CLI"}
PROTOCOLS = {"claude": ("messages",), "claude-desktop": ("messages",), "codex": ("responses", "chat"),
             "gemini": ("gemini",), "agy": ("gemini", "chat"), "grokbuild": ("responses",)}
GENAI_NAME = re.compile(r"models/[a-zA-Z0-9][a-zA-Z0-9_.:@-]*")


def configuration_summary(apps, counts, routed):
    """Only fixed labels and aggregate facts. A configured app grants no model access."""
    rows = []
    for profile, label in {**LABELS, **CLIENTS}.items():
        if profile not in apps and profile not in counts:
            continue
        count, official, accounts, aggregators = counts.get(profile, (0, False, 0, 0))
        if profile in CLIENTS:
            mode = "client"
        elif apps.get(profile, {}).get("mode") == "direct":
            mode = "direct"
        elif profile in routed:
            mode = "proxy"
        else:
            mode = "inactive"
        rows.append(dict(profile=profile, label=label, mode=mode, providerCount=count, official=official,
                         officialCount=accounts, aggregatorCount=aggregators))
    return rows


def provider_counts(db, columns):
    if "app_type" not in columns:
        return {}
    official = "category IN ('official','cn_official')" if "category" in columns else "0"
    aggregator = "category='aggregator'" if "category" in columns else "0"
    current = "is_current=1" if "is_current" in columns else "0"
    rows = db.execute(f"""SELECT app_type, COUNT(*), MAX({current} AND {official}),
                          COUNT(*) FILTER (WHERE {official}), COUNT(*) FILTER (WHERE {aggregator})
                          FROM providers GROUP BY app_type""")
    return {app: (count, bool(active), accounts, groups) for app, count, active, accounts, groups in rows}


def model_hints(db, columns):
    """Project only model names from CC Switch's optional public mapping fields."""
    if not {"app_type", "meta"} <= columns:
        return []
    try:
        rows = db.execute("""
            SELECT DISTINCT p.app_type, json_extract(m.value, '$.model') AS mid
            FROM providers AS p, json_each(
                CASE WHEN length(p.meta)<=1048576 AND json_valid(p.meta) THEN p.meta ELSE '{}' END,
                CASE p.app_type WHEN 'claude-desktop' THEN '$.claudeDesktopModelRoutes' ELSE '$.stackModels' END
            ) AS m
            WHERE p.app_type IN ('claude', 'claude-desktop', 'codex', 'agy')
              AND m.type='object' AND json_type(m.value, '$.model')='text'
            ORDER BY 1,2 LIMIT 128""")
        return [{"profile": app, "id": mid} for app, mid in rows if _public_hint(mid)][:32]
    except sqlite3.DatabaseError:
        # Older SQLite without JSON support still provides the normal gateway.
        return []


def _public_hint(mid):
    return (re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:\[\]/-]{0,160}", mid)
            and not re.search(r"(?i)(?:^|/)(?:sk-|gh[pousra]_|AIza|eyJ|xox.|hub-|ccs-via-)|[a-z0-9_]{32}", mid)
            and not route_policy.paid(mid, allow_ccswitch_managed=False))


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
