"""Explicit host Codex login. Never read an auth file or proxy a ChatGPT token."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import time
from typing import Callable

from sciauto.catalog import published_options
from . import cc_routes, cc_switch_client as cc, codex_locator, codex_stdio
from .codex_stdio import Unavailable


PREFIX = "ccs-via-official--~native~"

# Use the existing login and allowed global AGENTS file, but do not mix a
# host skill catalogue or memory into the selected SCIAuto project. These
# per-process overrides also apply when no optional context adapter runs.
_CONTEXT_FLAGS = (
    "skills.include_instructions=false", "skills.bundled.enabled=false",
    "memories.use_memories=false", "memories.generate_memories=false",
    'developer_instructions=""', "include_collaboration_mode_instructions=false",
)


@dataclass(frozen=True, repr=False)
class Binding:
    active: Callable[[], bool]
    identity: tuple
    account: str


def _enabled(hub):
    read = getattr(hub, "cc_switch_override", None)
    override = read() if callable(read) else None
    return isinstance(override, dict) and override.get("nativeCodex") is True


def _settings():
    from . import cc_official as official

    if os.getenv("SCIAUTO_CONTAINER_MODE") == "1":
        raise Unavailable("host_required")
    codex_stdio.checkpoint("cli")
    binary, source = codex_locator.locate()
    if os.name != "nt":
        # npm installs a symlink in PATH. Pin and execute its real target,
        # then resolve again before sending in case an update replaced it.
        try:
            binary = str(Path(binary).resolve(strict=True))
        except (OSError, RuntimeError):
            raise Unavailable("cli_invalid") from None
    codex_stdio.checkpoint("config", source=source)
    try:
        path, stamp, cfg = official._configuration()
    except Unavailable as exc:
        if exc.status != "config_missing":
            raise
        path, stamp, cfg = official._codex_home()/"config.toml", None, {}
    providers = cfg.get("model_providers", {})
    if not isinstance(providers, dict):
        raise Unavailable("config_invalid")
    if (cfg.get("model_provider", "openai") != "openai" or "openai" in providers or
            cfg.get("forced_login_method", "chatgpt") != "chatgpt" or
            any(k in cfg for k in ("profile", "openai_base_url", "chatgpt_base_url", "model_catalog_json")) or
            any(os.getenv(k) for k in ("OPENAI_BASE_URL", "CODEX_OPENAI_BASE_URL", "CHATGPT_BASE_URL"))):
        raise Unavailable("route_mismatch")
    env = {k: v for k, v in os.environ.items() if k.upper() in official._ENV}
    env["CODEX_HOME"] = str(path.parent)
    # Native mode always uses the built-in transport and provider. Borrow
    # the same isolation flags as the existing CC Switch official adapter.
    flags = official._command(cfg, binary)[3:]
    flags.extend(arg for flag in _CONTEXT_FLAGS for arg in ("-c", flag))
    command = [binary, "app-server", "--listen", "stdio://", *flags, "-c", 'model_provider="openai"']
    identity = (binary, source, official._file_identity(Path(binary)), str(path), stamp)
    return command, env, identity


def runtime(conn):
    if not conn.active():
        raise Unavailable("route_mismatch")
    settings = _settings()
    if settings[2] != conn.identity:
        raise Unavailable("route_mismatch")
    return settings


def _account(client, deadline):
    codex_stdio.checkpoint("auth")
    status = client.call("account/read", {"refreshToken": False}, deadline)
    account = status.get("account")
    if (status.get("requiresOpenaiAuth") is not True or not isinstance(account, dict) or
            account.get("type") != "chatgpt" or not isinstance(account.get("email"), str) or
            not account["email"].strip()):
        raise Unavailable("login_required")
    # Display fields returned by the official API remain local and ephemeral.
    from .cc_official import _codex_home
    identity = json.dumps([str(_codex_home()), account], sort_keys=True)
    return sha256(identity.encode()).hexdigest()


def check_account(client, conn, deadline):
    if _account(client, deadline) != conn.account:
        raise Unavailable("route_mismatch")


def _route(conn, model):
    row = cc._catalogue_row(model, "本机 Codex · ChatGPT", "")
    stamp = json.dumps([PREFIX, conn.identity, conn.account, model.id])
    # Historical sessions persist the model ID, not just its live revision.
    # Do not let an account switch silently rebind an old conversation.
    mid = PREFIX + conn.account[:16] + "~" + model.id
    row.update(published_options(model), id=mid, display_name=model.id+" · 本机 Codex",
               sciautoProtocol="official", sciautoRouteSha256=sha256(stamp.encode()).hexdigest())
    return cc_routes.Route(conn, "official", model.id, row)


def _directory(hub):
    from . import cc_official

    deadline = time.monotonic() + 17
    command, env, identity = _settings()
    codex_stdio.checkpoint("launch")
    with codex_stdio.session(command, env, None, deadline) as client:
        conn = Binding(lambda: _enabled(hub), identity, _account(client, deadline))
        codex_stdio.checkpoint("catalog")
        choices = cc_official._models(client, deadline)
    runtime(conn)
    codex_stdio.checkpoint("catalog")
    return {route.row["id"]: route for route in (_route(conn, model) for model in choices)}


def discover(hub):
    """Metadata only. No inference, no CC Switch lookup, no automatic fallback."""
    snapshot = {"enabled": _enabled(hub), "status": "disabled", "count": 0, "models": []}
    routes = {}
    if os.getenv("SCIAUTO_CONTAINER_MODE") == "1":
        snapshot.update(enabled=False, status="host_required")
        return snapshot, routes
    if not snapshot["enabled"]:
        return snapshot, routes
    with codex_stdio.probe(snapshot):
        try:
            routes = _directory(hub)
            models = [{"id": mid, "label": r.row["display_name"], "description": r.row["description"]}
                      for mid, r in routes.items()]
            snapshot.update(status="ready" if models else "no_models", count=len(models), models=models)
        except Unavailable as exc:
            snapshot["status"] = exc.status
        except TimeoutError:
            snapshot["status"] = "catalog_timeout" if snapshot.get("stage") == "catalog" else "startup_timeout"
        except PermissionError:
            snapshot["status"] = "cli_denied"
        except OSError:
            snapshot["status"] = "launch_failed" if snapshot.get("stage") == "launch" else "cli_exited"
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            snapshot["status"] = "protocol_error"
    return snapshot, routes
