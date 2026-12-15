"""CC Switch aggregation is per application. Saved membership survives leaving the mode."""
import re

LABELS = {"claude": "Claude Code", "claude-desktop": "Claude Desktop", "codex": "Codex", "agy": "Antigravity"}
GENAI_NAME = re.compile(r"models/[a-zA-Z0-9][a-zA-Z0-9_.:@-]*")


def active_apps(apps):
    return {name: cfg for name, cfg in apps.items()
            if name in LABELS and cfg.get("mode") == "proxy"
            and isinstance(cfg.get("stack"), dict) and cfg["stack"].get("enabled") is True}


# Without live-state (e.g. a container), an ordinary model list is insufficient.
# Match only CC Switch's reserved Stack IDs on the corresponding protocol.
_STACK_IDS = {
    "claude": re.compile(r"ccs-claude-[a-z0-9_-]+--.+"),
    "claude-desktop": re.compile(r"claude-fable-ccs-[0-9]{6}(?:\[1m\])?"),
    "codex": re.compile(r"ccs-[a-z0-9_-]+/.+"),
    "agy": re.compile(r"(?:models/)?ccs-[a-z0-9_-]+--.+"),
}


def published_stack(profile, routes):
    return any(_STACK_IDS[profile].fullmatch(route.upstream) for route in routes)


_MEMBER_NAMES = {"codex": ("ccs-", "/"), "claude": ("ccs-claude-", "--"), "agy": ("ccs-", "--")}


def member_revision(conn, model_id):
    """A current short name identifies one member even if other members change."""
    if not conn.stack_enabled or not conn.member_revisions or conn.profile not in _MEMBER_NAMES:
        return ""
    prefix, separator = _MEMBER_NAMES[conn.profile]
    if conn.profile == "agy":
        model_id = model_id.removeprefix("models/")
    if not model_id.startswith(prefix):
        return ""
    alias, _, tail = model_id[len(prefix):].partition(separator)
    if not alias or not tail:
        return ""
    return next((digest for name, digest in conn.member_revisions if name == alias), "")
