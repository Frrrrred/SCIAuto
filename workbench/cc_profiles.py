"""CC Switch app contracts. No vendor, account, host path or model allowlist."""
from dataclasses import dataclass
import re

GENAI_NAME = re.compile(r"models/[a-zA-Z0-9][a-zA-Z0-9_.:@-]*")


@dataclass(frozen=True)
class Directory:
    name: str
    path: str
    wire: str
    post: str
    credential: str

    def page(self, path):
        result = path.replace("/v1/models", self.path, 1)
        if self.wire == "gemini":
            return result.replace("?after_id=", "?pageToken=", 1)
        return result

    def headers(self, key, explicit):
        headers = {"anthropic-version":"2023-06-01"} if self.wire == "messages" else {}
        if key:
            name = self.credential
            if self.wire == "responses" and not explicit:
                name = "x-api-key"  # legacy local access contract
            headers[name] = "Bearer " + key if name == "Authorization" else key
        return headers

    def endpoint(self, protocol, upstream):
        if protocol == "chat" and self.wire == "responses":
            return self.post.removesuffix("/responses") + "/chat/completions"
        if protocol != self.wire:
            raise ValueError("Unknown CC Switch protocol")
        if self.wire == "gemini" and not GENAI_NAME.fullmatch(upstream):
            raise ValueError("Invalid generation model")
        return self.post.replace("{model}", upstream)


@dataclass(frozen=True)
class Profile:
    label: str
    directories: tuple[Directory, ...]
    marker: re.Pattern
    prefix: str = ""
    separator: str = ""


# Only trusted protocol adapters may introduce HTTP routes. The live catalogue
# determines vendors, models and availability. Never execute a path from it.
PROFILES = {
    "claude": Profile("Claude Code", (
        Directory("claude", "/v1/models", "messages", "/v1/messages", "x-api-key"),
    ), re.compile(r"ccs-claude-[a-z0-9_-]+--.+"), "ccs-claude-", "--"),
    "codex": Profile("Codex", (
        Directory("codex", "/v1/models", "responses", "/v1/responses", "Authorization"),
    ), re.compile(r"ccs-[a-z0-9_-]+/.+"), "ccs-", "/"),
    "claude-desktop": Profile("Claude Desktop", (
        Directory("claude-desktop", "/claude-desktop/v1/models", "messages",
                  "/claude-desktop/v1/messages", "x-api-key"),
    ), re.compile(r"claude-fable-ccs-[0-9]{6}(?:\[1m\])?")),
    "agy": Profile("Antigravity", (
        Directory("agy", "/agy/v1beta/models", "gemini",
                  "/agy/v1beta/{model}:streamGenerateContent?alt=sse", "x-goog-api-key"),
        Directory("agy-chat", "/agy/v1/models", "chat", "/agy/v1/chat/completions", "Authorization"),
    ), re.compile(r"(?:models/)?ccs-[a-z0-9_-]+--.+"), "ccs-", "--"),
}
LABELS = {key: adapter.label for key, adapter in PROFILES.items()}
DIRECTORIES = {d.name: d for adapter in PROFILES.values() for d in adapter.directories}


def active_apps(apps):
    return {name: cfg for name, cfg in apps.items()
            if name in PROFILES and cfg.get("mode") == "proxy"
            and isinstance(cfg.get("stack"), dict) and cfg["stack"].get("enabled") is True}


def route_directory(profile, protocol):
    return next(d for d in PROFILES[profile].directories if d.wire == protocol
                or (protocol == "chat" and d.wire == "responses"))


def stack_id(profile, model_id):
    """Detached catalogues may echo the same Claude list on unrelated paths."""
    if not PROFILES[profile].marker.fullmatch(model_id):
        return False
    if profile != "claude" and PROFILES["claude"].marker.fullmatch(model_id):
        return False
    if profile == "codex" and "--" in model_id.partition("/")[0]:
        return False
    return True


def published_stack(profile, routes):
    return any(stack_id(profile, route.upstream) for route in routes)


def member_revision(conn, model_id):
    """A current short name identifies one member even if other members change."""
    adapter = PROFILES.get(conn.profile)
    if not conn.stack_enabled or not conn.member_revisions or not adapter or not adapter.prefix:
        return ""
    if conn.profile == "agy":
        model_id = model_id.removeprefix("models/")
    if not model_id.startswith(adapter.prefix):
        return ""
    alias, _, tail = model_id[len(adapter.prefix):].partition(adapter.separator)
    if not alias or not tail:
        return ""
    return next((digest for name, digest in conn.member_revisions if name == alias), "")
