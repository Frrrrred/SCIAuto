"""DSH imports are explicit, version-bound and create-only."""
from __future__ import annotations

import base64
from collections import Counter
from pathlib import Path
from sqlite3 import Error as DatabaseError
from urllib.parse import urlsplit

from sciauto.contracts import DomainError
from workbench import dsh_catalog as catalog, hooks, process_monitor


_FIELDS = {"skills":"slug", "mcpServers":"name", "plugins":"slug"}


def _project(lib, pid):
    if not pid:
        return None
    with lib.selected(pid) as (project, lease, _):
        project.check(lease, "read")
        if hooks._list_blind_locks_readonly(project.path, strict=True):
            raise PermissionError("盲法锁生效时暂停 DSH 扫描和导入")
        return Path(project.path)


def _paired(row):
    result = dict(row, viaHostPair=True)
    cfg = row.get("configPreview")
    if cfg and urlsplit(cfg.get("url","")).hostname in ("127.0.0.1","localhost"):
        from workbench import dsh_transport
        if not dsh_transport.supported(cfg):
            result["blocked"] = True
            result.pop("fingerprint",None)
    return result


def _scan(lib, pid, pair):
    project = _project(lib, pid)
    process_monitor.require_extensions(project)
    if pair is None:
        return catalog.scan(project=project)
    local = catalog.scan(project=project, project_only=True)
    try:
        remote = pair.dsh_catalog()
    except (AttributeError, OSError, ValueError, RuntimeError):
        local["dsh"] = dict(available=False, notices=["宿主未配对或不支持 DSH，仅检查当前工程。"])
        return local
    for kind in _FIELDS:
        local[kind].extend(_paired(row) for row in remote[kind])
    local["dsh"] = remote["dsh"]
    return local


def _merge(existing, additions, field):
    index = {r[field].casefold():i for i,r in enumerate(existing)}
    for row in additions:
        key = row[field].casefold()
        if key in index:
            conflict = dict(row, conflict=True)
            conflict.pop("fingerprint",None)
            existing[index[key]] = conflict
        else:
            index[key] = len(existing)
            existing.append(row)


def extend(lib, pid, pair, view):
    source = _scan(lib,pid,pair)
    for kind, field in _FIELDS.items():
        _merge(view.setdefault(kind,[]), source[kind], field)
    counts = Counter(row.get("sourceEcosystem","agents") for kind in (*_FIELDS,"rules","subagents")
                     for row in view.get(kind,[]))
    view.update(dsh=source["dsh"], countsByEcosystem=dict(counts), ecosystemsDetected=sorted(counts))


def _selected(view, chosen, requested, kind):
    if not isinstance(chosen,dict) or not isinstance(requested,list) or len(chosen)>256:
        raise catalog.changed()
    key = _FIELDS[kind]
    rows = {r[key]:r for r in view[kind] if r.get("sourceEcosystem")=="dsh"}
    if set(chosen) != set(requested).intersection(rows):
        raise catalog.changed()
    for name, digest in chosen.items():
        row = rows[name]
        if not digest or digest!=row.get("fingerprint") or row.get("blocked") or row.get("conflict"):
            raise catalog.changed()
        yield row


def _package(row, pair, project):
    name, digest = row["slug"], row["fingerprint"]
    if row.get("viaHostPair"):
        data = base64.b64decode(pair.dsh_skill(name,digest)["archiveBase64"],validate=True)
        if catalog.skill_fingerprint(row,data) != digest:
            raise catalog.changed()
        return data
    return catalog.skill_bytes(name, digest, project=project, project_only=pair is not None)


def _prepare_skill(lib, pid, scope, pair, row):
    import local_skill_package
    host = not pid or scope == "host"
    if host and row["dshScope"].startswith("project-"):
        raise catalog.changed()
    project = _project(lib,pid)
    data = _package(row,pair,project)
    encoded = base64.b64encode(data).decode("ascii")
    if local_skill_package.parse(encoded).slug != row["slug"]:
        raise catalog.changed()
    anchor = pid or lib.ensure_default_project()["id"]
    if host:
        preview = lib.inspect_host_skill(anchor, encoded)
        if preview.get("replaces"):
            raise DomainError("dsh_exists","已有同名主机技能，请先核对。",http_status=409)
        apply = lib.install_host_skill
    else:
        if (project/".agents"/"skills"/row["slug"]).exists():
            raise DomainError("dsh_exists","已有同名工程技能，请先核对。",http_status=409)
        preview = lib.inspect_skill(anchor, encoded)
        apply = lib.install_skill
    return lambda: apply(anchor, encoded, preview["ticket"])


def _connector_config(row):
    name, digest, config = row["name"], row["fingerprint"], row["configPreview"]
    if catalog.mcp_fingerprint(name,config) != digest:
        raise catalog.changed()
    if row.get("viaHostPair") and urlsplit(config["url"]).hostname in ("127.0.0.1","localhost"):
        return dict(config,dshHost=dict(name=name,fingerprint=digest))
    return config


def _prepare_mcp(lib, pid, row):
    name = row["name"]
    config = _connector_config(row)
    targets = []
    for key in ([None,pid] if pid else [None]):
        items = lib.connectors(key)["items"]
        match = next((r for r in items if r["name"].casefold()==name.casefold()),None)
        if not match:
            targets.append(key)
        elif match["name"]!=name or match["config"]!=config:
            raise DomainError("dsh_exists","同名 MCP 已登记其他配置，未覆盖。",http_status=409)
    def install():
        for key in targets:
            lib.put_connector(key,None,{"name":name,"config":config})
    return install


def install(ctx,args,scope,view):
    choices = args["dshSelections"]
    if not isinstance(choices,dict) or not choices or choices.keys()-{"skills","mcpServers"}:
        raise catalog.changed()
    extend(ctx.lib,ctx.pid,ctx.pair,view)
    skills = list(_selected(view,choices.get("skills",{}),args.get("skillSlugs",[]),"skills"))
    mcps = list(_selected(view,choices.get("mcpServers",{}),args.get("mcpNames",[]),"mcpServers"))
    target = ctx.pid if scope=="project" else None
    if target and mcps:
        with ctx.lib.selected(target) as (project,lease,_):
            project.check(lease,"manage")
    writes = [_prepare_skill(ctx.lib,ctx.pid,scope,ctx.pair,row) for row in skills]
    writes.extend(_prepare_mcp(ctx.lib,target,row) for row in mcps)
    try:
        for write in writes:
            write()
    except (OSError, ValueError, RuntimeError, DatabaseError) as exc:
        raise DomainError("dsh_partial","可能已导入部分资源，请刷新技能和连接器核对后再选择。",http_status=409) from exc
    return [x["slug"] for x in skills], [x["name"] for x in mcps]
