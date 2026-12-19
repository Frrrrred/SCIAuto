"""Library-delegated SSE, image gallery, SSH, connector, subagent, skill, memory, and collaboration RPC routes (`frontend/rpc/library_routes_rpc.py`)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time

def stream_events(lib, handler):
    import hmac

    port = handler.server.server_port
    bind_host = getattr(handler.server, "bind_host", "127.0.0.1")
    allowed_hosts = {f"127.0.0.1:{port}"}
    if bind_host != "127.0.0.1" or os.environ.get("SCIAUTO_CONTAINER_MODE") == "1":
        allowed_hosts.update({f"localhost:{port}", f"{bind_host}:{port}"})
    req_host = handler.headers.get("Host") or ""
    origin = handler.headers.get("Origin")
    auth_ok = hmac.compare_digest(handler.headers.get("Authorization", "").encode(), handler.server.authorization)
    if req_host not in allowed_hosts or (origin and origin != "http://" + req_host) or not auth_ok:
        handler.reply(403, {"error": "请从本机 SCIAuto 启动窗口打开"})
        return
    if not handler.server.streams.acquire(blocking=False):
        handler.reply(503, {"error": "实时订阅已满"})
        return
    try:
        return _event_stream(lib, handler)
    finally:
        handler.server.streams.release()


def _event_stream(lib, handler):
    from urllib.parse import parse_qs, urlsplit
    from workbench import event_bus, identity
    handler.close_connection = True
    handler.connection.settimeout(4)
    query = parse_qs(urlsplit(handler.path).query)
    raw_cursor = (query.get("cursor") or [handler.headers.get("Last-Event-ID") or "0"])[0]
    try:
        cursor = max(0, int(raw_cursor))
    except ValueError:
        cursor = 0
    project_filter = str((query.get("project") or [""])[0] or "").strip()
    once = str((query.get("once") or [""])[0]).lower() in ("1", "true", "yes")
    try:
        wait_sec = min(15.0, max(0.02, float((query.get("timeout") or ["0.05" if once else "12.0"])[0])))
    except ValueError:
        wait_sec = 0.05 if once else 12.0
    actor = identity.current_sid()
    handler.send_response(200)
    handler.send_header("X-SCIAuto-Generation", lib.event_bus.generation)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Connection", "close")
    handler.end_headers()
    try:
        handler.wfile.write(f": connected {lib.event_bus.current_seq}\n\n".encode("utf-8"))
        handler.wfile.flush()
        previous = (query.get("generation") or [""])[0]
        if previous and previous != lib.event_bus.generation:
            cursor = lib.event_bus.current_seq
            handler.wfile.write(event_bus.format_sse_frame({"seq": cursor, "topic": "resync", "generation": lib.event_bus.generation}))
            handler.wfile.flush()
            if once:
                return
        while not handler.server.closing.is_set():
            with handler.server.waiting_for_events(handler.connection):
                seq, events = lib.event_bus.wait_since(cursor, timeout_sec=wait_sec, actor=actor, project=project_filter, closing=handler.server.closing)
            if handler.server.closing.is_set():
                break
            if events:
                for ev in events:
                    cursor = int(ev.get("seq") or 0)
                    handler.wfile.write(event_bus.format_sse_frame(ev))
                handler.wfile.flush()
            else:
                handler.wfile.write(event_bus.format_sse_keepalive(seq))
                handler.wfile.flush()
            if once:
                break
    except (ConnectionError, TimeoutError, OSError):
        pass
    finally:
        handler.close_connection = True


def _image_lib_kw(lib, fn):
    import inspect

    try:
        return {"library": lib} if "library" in inspect.signature(fn).parameters else {}
    except (TypeError, ValueError):
        return {}


def _with_gallery(lib, key, fn):
    import local_images as li

    with lib.selected(key) as (project, lease, _):
        return fn(li, project, lease, li.Gallery(project, lease))


def image_gallery(lib, key):
    return _with_gallery(lib, key, lambda li, _p, lease, g: {"role": lease.role, "model": li.MODEL, "items": g.list(), **(li.provider_status(lib) if hasattr(li, "provider_status") else {})})


def generate_image(lib, key, intent, prompt):
    return _with_gallery(lib, key, lambda li, _p, _l, g: li.generate(g, lib.manager, lib.endpoint, intent, prompt, **_image_lib_kw(lib, li.generate)))


def image_data(lib, key, intent):
    return _with_gallery(lib, key, lambda _li, _p, _l, g: g.read(intent))


def generate_image_edit(lib, key, intent, prompt, references):
    import local_image_references as ref_mod

    def _run(li, _p, _l, gallery):
        with gallery.access(write=True):
            pass
        return li.generate(gallery, lib.manager, lib.endpoint, intent, prompt, ref_mod.decode(references), **_image_lib_kw(lib, li.generate))

    return _with_gallery(lib, key, _run)


def generate_image_batch(lib, key, intent, prompt, count, references, ratio="1:1"):
    import local_image_references as ref_mod

    def _run(li, _p, _l, gallery):
        with gallery.access(write=True):
            pass
        li.geometry.wire_size(ratio)
        li.batches.quantity(count)
        refs = [] if references == [] else ref_mod.decode(references)
        return li.generate(gallery, lib.manager, lib.endpoint, intent, prompt, refs, count, ratio, **_image_lib_kw(lib, li.generate))

    return _with_gallery(lib, key, _run)


def image_references(lib, key, intent):
    import local_image_references as ref_mod

    def _run(_li, _p, lease, g):
        with g.access() as db:
            return ref_mod.metadata(db, lease.sid, intent)

    return _with_gallery(lib, key, _run)


def image_reference_data(lib, key, intent, position):
    import local_image_references as ref_mod

    def _run(_li, _p, lease, g):
        with g.access() as db:
            return ref_mod.content(db, lease.sid, intent, position)

    return _with_gallery(lib, key, _run)


def image_attempts(lib, key, intent):
    return _with_gallery(lib, key, lambda _li, _p, _l, g: g.history(intent))


def retry_image(lib, key, intent, attempt):
    return _with_gallery(lib, key, lambda li, _p, _l, g: li.retry(g, lib.manager, lib.endpoint, intent, attempt, **_image_lib_kw(lib, li.retry)))


def cancel_image_attempt(lib, key, intent, attempt):
    return _with_gallery(lib, key, lambda _li, _p, _l, g: g.cancel(intent, attempt))


def cancel_image(lib, key, intent):
    return _with_gallery(lib, key, lambda _li, _p, _l, g: g.cancel(intent))


def new_vector(lib, key, intent, prompt):
    import inspect
    import local_vectors as lv

    with lib.selected(key) as (project, lease, _):
        extra = {"manager": lib.manager, "endpoint": lib.endpoint} if "manager" in inspect.signature(lv.create).parameters else {}
        return lv.create(project, lease, intent, prompt, **extra)


def ssh_hosts(lib):
    import local_ssh
    from frontend.windows_ssh_client import inventory

    if not lib.personal_path.exists():
        return {"items": []} | inventory()
    with lib.profile_scope(None) as (project, lease):
        hosts = local_ssh.listing(project, lease)
    return hosts | inventory()


def _with_ssh_inv(lib, version, fn):
    import local_ssh

    with lib.remote_terminals.lock, lib.profile_scope(None) as (project, lease):
        result = fn(local_ssh, project, lease)
        lib.remote_terminals.invalidate(version)
        lib.gui_views.invalidate(version)
        return result


def put_ssh(lib, version, fields):
    import local_ssh
    from workbench.project import Busy

    fields = local_ssh.valid(fields)
    if not lib.personal_path.exists():
        if version is not None:
            raise Busy("服务器已移除")
        lib.personal_id()
    return _with_ssh_inv(lib, version, lambda ls, p, l: ls.save(p, l, version, fields))


def ssh_identity(lib, alias, version, password=""):
    import local_ssh

    with lib.profile_scope(None) as (project, lease):
        return local_ssh.identity(project, lease, alias, version, password, lib)


def ssh_confirm_host(lib, alias, version, fingerprint):
    import local_ssh
    import local_ssh_trust

    with lib.remote_terminals.lock, lib.profile_scope(None) as (project, lease):
        with project.transaction(write=True) as db:
            project.authorize(db, lease, "manage")
            row = local_ssh.selected(db, alias, version)
            result = local_ssh_trust.confirm(db, lib.ssh_challenges, row, fingerprint)
        lib.ssh_challenges.pop(version, None)
        return result


def ssh_export(lib, alias, version):
    import local_ssh

    with lib.profile_scope(None) as (project, lease):
        return local_ssh.export(project, lease, alias, version)


def drop_ssh(lib, alias, version):
    return _with_ssh_inv(lib, version, lambda ls, p, l: ls.remove(p, l, alias, version))


def connectors(lib, key):
    import local_connectors

    if key is None and not lib.personal_path.exists():
        return {"items": [], "canWrite": True}
    with lib.profile_scope(key) as (project, lease):
        return local_connectors.listing(project, lease) | {"canProbe": lease.role == "owner"}


def preview_connector(lib, key, entry):
    import local_connectors
    import local_mcp

    name, _ = local_connectors.entry(entry, key is not None)
    with lib.profile_scope(key) as (project, lease):
        return local_mcp.with_session(lambda: (project.check(lease, "manage"), entry["config"])[1], lib.connector_trust(name), local_mcp.directory)


def probe_connector(lib, key, name, version):
    import local_mcp

    with lib.profile_scope(key) as (project, lease):
        return local_mcp.probe(project, lease, name, version, lib.connector_trust(name))


def connector_column(lib, key, name, version, item, column):
    from decimal import localcontext
    import local_mcp
    import local_members
    from workbench import csv_figure
    from workbench.tool_events import UnconfirmedToolResult

    with lib.profile_scope(key) as (project, lease):
        project.check(lease, "manage")
        if not str(item.get("path", "")).lower().endswith(".csv"):
            raise local_mcp.wire.McpFailure("请选择工程 CSV 文件")
        body, _ = local_members.read_selection(project, lease, lib.member_key, item, False)
        try:
            numbers = csv_figure.read_column(body, column)
            with localcontext() as ctx:
                ctx.prec = 64
                values, expected = [csv_figure.decimal_text(n) for n in numbers], csv_figure.statistics(numbers)
        except ValueError as error:
            raise local_mcp.wire.McpFailure(str(error)) from error
        try:
            return local_mcp.run_science(project, lease, {"name": name, "version": version}, values, expected, lambda: project.check(lease, "manage"), lib.connector_trust(name))
        except UnconfirmedToolResult as error:
            raise local_mcp.wire.McpFailure(str(error)) from error


def put_connector(lib, key, version, entry):
    import local_connectors
    import local_subagents
    from workbench.project import Busy

    name, encoded = local_connectors.entry(entry, key is not None)
    if version is not None:
        local_subagents.token(version)
    if key is None and not lib.personal_path.exists():
        if version is not None:
            raise Busy("此连接器已移除，请刷新列表")
        lib.personal_id()
    with lib.profile_scope(key) as (project, lease):
        return local_connectors.store(project, lease, version, name, encoded)


def cleanup_connectors(lib,key):
    import local_connectors
    with lib.profile_scope(key) as (project,lease):
        local_connectors.compact(project,lease)
    return {"cleanupPending":False}


def drop_connector(lib, key, version, name):
    import local_connectors
    import local_subagents
    from workbench.project import Busy

    local_subagents.token(version)
    local_subagents.server_name({"name": name})
    if key is None and not lib.personal_path.exists():
        raise Busy("此连接器已移除，请刷新列表")
    with lib.profile_scope(key) as (project, lease):
        return local_connectors.remove(project, lease, version, name)


def subagents(lib, key):
    import local_home_skills
    import local_subagents

    if key is None and not lib.personal_path.exists():
        return {"items": [], "canWrite": True, "skills": []}
    with lib.profile_scope(key) as (project, lease):
        return local_subagents.listing(project, lease) | {"skills": local_home_skills.catalog(project, lease, lib.member_key)}


def save_subagent(lib, key, filename, version, fields):
    import local_subagents

    prepared = local_subagents.validated(fields)
    if key is None and not lib.personal_path.exists():
        local_subagents.require_new(filename, version)
        lib.personal_id()
    if key is not None:
        local_subagents.project_references(fields["mcpServers"])
    with lib.profile_scope(key) as (project, lease):
        res = local_subagents.store(project, lease, filename, version, prepared)
    lib._publish_event("subagents", project=str(key or ""))
    return res


def delete_subagent(lib, key, filename, version):
    import local_subagents

    if key is None and not lib.personal_path.exists():
        local_subagents.missing(filename, version)
    with lib.profile_scope(key) as (project, lease):
        res = local_subagents.remove(project, lease, filename, version)
    lib._publish_event("subagents", project=str(key or ""))
    return res


def _with_skill_write(lib, key, load_fn, finish_fn):
    with lib.selected(key) as (project, lease, _):
        project.check(lease, "write")
        loaded = load_fn()
        return finish_fn(project, lease, loaded)


def github_list(lib, key, url):
    import local_github_skills as gh

    return _with_skill_write(lib, key, lambda: gh.list_skills(url), lambda p, l, res: (p.check(l, "write"), res)[1])


def github_preview(lib, key, url, directory):
    import local_github_skills as gh

    import local_skill_updates as updates
    return _with_skill_write(lib,key,lambda:gh.read_selection(url,directory),lambda p,l,pkg:updates.inspection(p,l,pkg,lib.member_key)[0])


def github_install(lib, key, url, directory, ticket):
    import local_github_skills as gh

    import local_skill_updates as updates
    return _with_skill_write(lib,key,lambda:gh.read_selection(url,directory),lambda p,l,pkg:updates.update(p,l,pkg,lib.member_key,ticket))


def inspect_skill(lib, key, archive):
    import local_skill_package as sp

    return _with_skill_write(lib, key, lambda: sp.parse(archive), lambda p, l, pkg: (p.check(l, "write"), pkg.preview(lib.member_key, l))[1])


def install_skill(lib, key, archive, ticket):
    import local_skill_package as sp

    return _with_skill_write(lib, key, lambda: sp.parse(archive), lambda p, l, pkg: lib.publish_skill(p, l, pkg, ticket))


def chat_instructions(lib, key, chat):
    from workbench import instruction_layers

    with lib.selected(key) as (project, lease, jobs), project.transaction() as db:
        project.authorize(db, lease, "read")
        jobs._chat(db, lease, chat)
        return instruction_layers.snapshot(lease, chat, instruction_layers.current(db, lease, chat)) | {"canWrite": lease.role != "reader"}


def save_chat_instructions(lib, key, chat, version, content):
    import local_agent_file
    from workbench import instruction_layers

    local_agent_file.encoded(version, content)
    with lib.selected(key) as (project, lease, jobs), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        jobs._chat(db, lease, chat)
        res = instruction_layers.save(db, lease, chat, version, content) | {"canWrite": True}
    lib._publish_event("rail", project=str(key or ""), chat=str(chat or ""))
    return res


def memory_policy_view(lib, key):
    from workbench import memory_policy

    with lib.profile_scope(key) as (project, lease), project.transaction() as db:
        project.authorize(db, lease)
        return memory_policy.state(db, lease)


def set_memory_policy(lib, key, filename, version, revision, enabled):
    from workbench import memory_policy

    with lib.profile_scope(key) as (project, lease), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        res = memory_policy.change(db, lease, filename, version, revision, enabled)
    lib._publish_event("rail", project=str(key or ""))
    return res


def memories(lib, key):
    import local_memory

    with lib.profile_scope(key) as (project, lease):
        return local_memory.listing(project, lease)


def search_memories(lib, key, query, category="all"):
    import local_memory_search

    with lib.profile_scope(key) as (project, lease):
        return local_memory_search.search(project, lease, query, category)


def _mut_memory(lib, key, fn):
    import local_memory

    with lib.profile_scope(key) as (project, lease):
        res = fn(local_memory, project, lease)
    lib._publish_event("rail", project=str(key or ""))
    return res


def save_memory(lib, key, filename, version, fields):
    return _mut_memory(lib, key, lambda lm, p, l: lm.save(p, l, filename, version, fields))


def drop_memory(lib, key, filename, version):
    return _mut_memory(lib, key, lambda lm, p, l: lm.remove(p, l, filename, version))


def project_instructions(lib, key):
    import local_agent_file

    with lib.selected(key) as (project, lease, _):
        if project.path == lib.personal_path:
            return local_agent_file.snapshot(None) | {"canWrite": False, "path": None}
        return local_agent_file.consume(project, lease) | {
            "canWrite": lease.role == "owner", "path": local_agent_file.PROJECT_PATH,
        }


def save_project_instructions(lib, key, version, content):
    import local_agent_file
    data = local_agent_file.encoded(version, content)
    with lib.selected(key) as (project, lease, _):
        if project.path == lib.personal_path:
            raise PermissionError("个人空间没有独立的项目指令，请在全局规则中编辑")
        # The version only authorizes replacing this member. Root files have independent owners.
        res = local_agent_file.write(project, lease, version, data) | {
            "canWrite": True, "path": local_agent_file.PROJECT_PATH,
        }
    lib._publish_event("rail", project=str(key or ""))
    return res


def save_agent_file(lib, version, content):
    import local_agent_file
    from local_backend import session

    data = local_agent_file.encoded(version, content)
    lib.personal_id()
    with session(lib.personal_path) as (project, lease):
        res = local_agent_file.write(project, lease, version, data)
    lib._publish_event("rail")
    return res


def appearance(lib):
    if not lib.personal_path.exists():
        return {"theme": "dark", "version": None}
    with lib.profile_scope(None) as (project, lease), project.transaction() as db:
        project.authorize(db, lease)
        return lib.read_appearance(db)


def set_appearance(lib, theme, version):
    from workbench.project import Busy

    if theme not in ("light", "dark", "system"):
        raise ValueError("未知的外观设置")
    lib.personal_id()
    with lib.profile_scope(None) as (project, lease), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        if lib.read_appearance(db)["version"] != version:
            raise Busy("设置已在另一个窗口更新，请重新选择")
        fresh = secrets.token_hex(16)
        db.execute("CREATE TABLE IF NOT EXISTS appearance(id INTEGER PRIMARY KEY CHECK(id=1),theme TEXT NOT NULL,version TEXT NOT NULL)")
        db.execute("""INSERT INTO appearance(id,theme,version) VALUES(1,?,?)
                      ON CONFLICT(id) DO UPDATE SET theme=excluded.theme,version=excluded.version""", (theme, fresh))
        return {"theme": theme, "version": fresh}


def lab_catalog(lib, key):
    import local_host_skills

    with lib.selected(key) as (project, lease, _):
        return local_host_skills.catalog(lib, project, lease)


def checked_skill(lib, project, lease, slug, stamp):
    import local_host_skills
    import local_installed_skills
    from workbench.project import SkillUnavailable

    try:
        row, body = local_host_skills.resolved(lib, project, lease, slug)
        if row["stamp"] == stamp:
            project.check(lease)
            return row, body
    except SkillUnavailable:
        pass
    project.check(lease)
    row, body = local_installed_skills.lookup(lib, lease, slug, preview_stamp=stamp)
    project.check(lease)
    return row, body


def lab_detail(lib, key, slug, stamp):
    import local_host_skills
    import local_lab_skills

    with lib.selected(key) as (project, lease, _):
        row, body = checked_skill(lib, project, lease, slug, stamp)
        if row["scope"] == "host":
            return local_host_skills.detail(lib, project, lease, row, body)
        return local_lab_skills.detail(project, lease, lib.member_key, slug, stamp)


def lab_file(lib, key, slug, stamp, item):
    import local_host_skills
    import local_lab_skills

    with lib.selected(key) as (project, lease, _):
        row, _ = checked_skill(lib, project, lease, slug, stamp)
        if row["scope"] == "host":
            return local_host_skills.file(lib, row, item)
        return local_lab_skills.file_preview(project, lease, lib.member_key, slug, stamp, item)


def draft_skills(lib, key):
    import local_host_skills as hs

    if not key:
        return {"items": hs.host_only_catalog(lib)} if hasattr(hs, "host_only_catalog") else {"items": []}
    with lib.selected(key) as (project, lease, _):
        return {"items": hs.catalog(lib, project, lease)["items"]}


def worker_member(lib, key, item):
    import base64
    import local_host_worker as worker
    import local_members as members

    with lib.selected(key) as (project, lease, _), members.checked_member(project, lease, lib.member_key, item) as (fd, directory, stat):
        project.check(lease)
        if directory or stat.st_size > 1048576:
            raise ValueError("请选择 1 MiB 以内的普通文件")
        data, mode = worker.read_member(lib.host_reader, project, lease, fd, stat.st_size)
        project.check(lease)
        return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "base64": base64.b64encode(data).decode("ascii"), "workerState": mode}


def start_join(lib, key, chat, intent, targets):
    import local_home
    import local_join

    local_home.validate_intent(intent)
    with lib.selected(key) as scope:
        return local_join.start(*scope, chat, intent, targets)


def add_supplement(lib, key, chat, job, intent, text):
    import local_turns as lt

    return lt.change_note(lib, key, chat, job, intent, lt.supplements.add, text)


def withdraw_supplement(lib, key, chat, job, intent):
    import local_turns as lt

    return lt.change_note(lib, key, chat, job, intent, lt.supplements.withdraw)


def advance_join(lib, key, chat, intent, offset, cancel=False):
    import local_join

    if type(cancel) is not bool:
        raise ValueError("取消操作无效")
    with lib.selected(key) as scope:
        return local_join.advance(*scope, chat, intent, offset, cancel)


def research_notebook(lib, key, chat, job, name):
    from workbench import turns

    with lib.selected(key) as (project, lease, jobs), project.transaction() as db:
        project.authorize(db, lease)
        jobs._chat(db, lease, chat)
        if turns.exists(db, "research_notebooks"):
            source = turns.history_jobs(db)
            item = db.execute(
                f"SELECT n.content FROM research_notebooks n JOIN {source} j ON j.id=n.job WHERE j.chat=? AND n.job=? AND n.name=?",
                (chat, job, name),
            ).fetchone()
            if item:
                return {"name": name, "content": item[0]}
        raise KeyError("会话中没有该 Notebook")


def _parse_skill_frontmatter(raw_md: str) -> tuple[str, str]:
    from workbench import skill_router

    meta = skill_router._parse_frontmatter(str(raw_md or ""))
    return str(meta.get("name") or ""), str(meta.get("description") or "")


def handle_r18_resource(lib, key, _op, args) -> dict:
    """Thin backward-compatible facade delegating `op="r18-front"` to `frontend.rpc.registry.R18_RPC_REGISTRY`."""
    from frontend.rpc.registry import R18_RPC_REGISTRY

    return R18_RPC_REGISTRY.dispatch(lib, key, args if isinstance(args, dict) else {})

