"""Opt-in, static DSH inventory. No filenames or script bodies cross discovery."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from sciauto.contracts import DomainError
from . import dsh_extensions, dsh_runtime, dsh_skills, ecosystem_hub


def changed():
    return DomainError("dsh_changed", "DSH 来源、版本或授权已改变，请重新扫描并选择。", http_status=409)


def mcp_fingerprint(name, config):
    raw = json.dumps([name, config], sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(b"dsh-mcp\0" + raw).hexdigest()


def skill_fingerprint(row, archive):
    identity = ("dsh-skill\0" + row["dshScope"] + "\0" + row["slug"] + "\0").encode()
    return hashlib.sha256(identity + archive).hexdigest()


def _extensions(home):
    root = dsh_skills.home_root(home)
    if root is not None:
        return dsh_extensions.discover(root)
    return dict(mcpServers={}, plugins=[], notices=["DSH 主目录不可用。"], blockedServers=[])


def _connector(name, config):
    from .mcp_http import address
    row = dict(name=name, sourceEcosystem="dsh", dshScope="user-dsh")
    if config and name == ecosystem_hub.sanitize_mcp_name(name):
        try:
            _, checked, secrets = ecosystem_hub.normalize_and_vault_mcp_config(name, config, vault_secrets=False)
            if not secrets and checked == config and checked["type"] == "http":
                address(checked)
                return dict(row, transport="http", summary=checked["url"], configPreview=checked,
                            fingerprint=mcp_fingerprint(name, checked))
        except (ValueError, KeyError):
            pass
    return dict(row, blocked=True, summary="需单独配置或核对授权")


def _skill(row):
    visible = {k:row[k] for k in ("slug","name","sourceEcosystem","dshScope","version","description","cost")}
    try:
        data = dsh_skills.pack(row)
        return dict(visible, fingerprint=skill_fingerprint(row, data))
    except (ValueError, OSError):
        return dict(visible, blocked=True)


def scan(home=None, project=None, *, project_only=False):
    home = Path(home) if home is not None else Path.home()
    rows = dsh_skills.scan(home, project, project_only=project_only)
    info = dict(skills=[_skill(r) for r in rows], mcpServers=[], plugins=[])
    if project_only:
        return info
    ext = _extensions(home)
    status = dsh_runtime.status(home)
    status["notices"].extend(ext["notices"])
    servers = [_connector(k, v) for k, v in ext["mcpServers"].items()]
    servers.extend(_connector(k, None) for k in ext["blockedServers"])
    return dict(info, dsh=status, mcpServers=servers, plugins=ext["plugins"])


def skill_bytes(slug, expected, home=None, project=None, *, project_only=False):
    rows = dsh_skills.scan(Path(home) if home else Path.home(), project, project_only=project_only)
    found = [r for r in rows if r["slug"] == slug]
    if len(found) != 1:
        raise changed()
    data = dsh_skills.pack(found[0])
    if skill_fingerprint(found[0], data) != expected:
        raise changed()
    return data


def _serve_mcp(doc):
    from . import dsh_transport
    name = doc["name"]
    config = _extensions(Path.home())["mcpServers"].get(name)
    if not dsh_transport.supported(config) or mcp_fingerprint(name, config) != doc["fingerprint"]:
        raise changed()
    return dsh_transport.serve(config, doc["action"], doc.get("tool",""), doc.get("arguments"))


def host_request(doc):
    """Only full pairings may reach this handler. Never accept a path or launch command."""
    if doc["op"] == "dsh_catalog":
        return scan()
    if doc["op"] == "dsh_skill":
        data = skill_bytes(doc["slug"], doc["fingerprint"])
        return {"archiveBase64":base64.b64encode(data).decode("ascii")}
    if doc["op"] == "dsh_mcp":
        return _serve_mcp(doc)
    raise changed()
