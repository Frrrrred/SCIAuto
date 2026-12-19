"""Desktop routes backed by the Windows user's registered SCIAuto projects."""
import logging
from contextlib import contextmanager
import hashlib
import importlib
import os
from pathlib import Path, PureWindowsPath
import platform
import re
import secrets
import sqlite3
import sys
import tempfile
from threading import Lock
import time
from weakref import WeakValueDictionary

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from renderer import DEFAULT_HOME
from local_desktop_api import DesktopApi
from workbench import identity as _identity
from workbench.project import Busy, Project, SkillUnavailable


def current_sid():
    return _identity.current_sid()


def _mod(name: str):
    return importlib.import_module(name)


def _ensure_turns():
    # Keep the lazy import. turns.validate separates stored choices from the
    # live catalogue check at save and dispatch, including newly listed models.
    from workbench import turns

    return turns


def __getattr__(name: str):
    if name.startswith("local_"):
        return _mod(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@contextmanager
def session(path):
    with Project.open(path) as project:
        lease = project.enter()
        try:
            yield project, lease
        finally:
            project.leave(lease)


def describe(project):
    return {
        "id": project.id,
        "title": project.path.name,
        "workdir": str(project.path),
        "ownerLabel": "当前 Windows 用户" if current_sid() == project.owner else project.owner,
        "createdAt": project.created_at,
    }


EXTENSION_RPC_SPECS = {
    "/local/automations": ("automations_rpc", "list"),
    "v9-automations": ("automations_rpc", "list"),
    "/local/mission-control": ("mission_control_rpc", "snapshot"),
    "v9-mission-control": ("mission_control_rpc", "snapshot"),
    "/local/model-providers": ("model_providers_rpc", "status"),
    "v11-model-providers": ("model_providers_rpc", "status"),
    "/local/ecosystem": ("ecosystem_rpc", "discover"),
    "v13-ecosystem": ("ecosystem_rpc", "discover"),
    "/local/release-info": ("release_info_rpc", "snapshot"),
    "v14-release-info": ("release_info_rpc", "snapshot"),
    "/local/inline-edit": ("inline_edit_rpc", None),
    "v9-inline-edit": ("inline_edit_rpc", None),
}


def normalize_extension_rpc_payload(route_or_op: str, data: dict) -> tuple[str, str | None] | None:
    spec = EXTENSION_RPC_SPECS.get(str(route_or_op or ""))
    if spec is None or not isinstance(data, dict):
        return None
    method_name, default_op = spec
    if str(route_or_op).startswith("/local/"):
        data.setdefault("project", "")
        if default_op is not None:
            data.setdefault("op", default_op)
        data.setdefault("args", {})
    return method_name, default_op


def _paired_provider_views(providers, allowed):
    if "*" in allowed:
        return providers
    views = []
    for provider in providers:
        prefix = f"hub-{provider.get('id')}--"
        models = [m for m in provider.get("models", ()) if prefix + str(m.get("slug")) in allowed]
        if models:
            info = {k: provider[k] for k in ("id", "name", "protocol", "protocolLabel") if k in provider}
            views.append({**info, "models": models, "modelCount": len(models)})
    return views


def _paired_provider_status(pair, result):
    from workbench.host_pair import paired_catalogue_view

    host = result.get("ccSwitch") or result.get("gateway")
    if not isinstance(host, dict):
        raise ValueError("宿主机未返回代理状态")
    allowed = getattr(pair, "allowed", ())
    gateway = paired_catalogue_view(host, allowed)
    status = {"hostGateway": gateway, "ccSwitch": gateway, "hostPairActive": True, "hostPairReadOnly": "*" not in allowed}
    if isinstance(result.get("nativeHosts"), list):
        status["nativeHosts"] = [paired_catalogue_view(entry, allowed) for entry in result["nativeHosts"]]
    if isinstance(result.get("customProviders"), list):
        status["hostCustomProviders"] = _paired_provider_views(result["customProviders"], allowed)
    return status


def _read_paired_provider_status(pair, live):
    try:
        result = pair.host_providers_action("status_live", {}) if live else pair.host_providers_status()
    except PermissionError:
        # Model-only pairs have no provider management endpoint. Require an
        # authenticated catalogue response before reporting a working connection.
        rows = pair.catalog()
        allowed = pair.allowed
        models = [{"id": row["id"], "label": row.get("display_name") or row["id"]}
                  for row in rows if "*" in allowed or row["id"] in allowed]
        gateway = {"catalogOnly": True, "models": models, "modelCount": len(models)}
        return {"hostGateway": gateway, "ccSwitch": gateway, "hostPairActive": True, "hostPairReadOnly": True}
    return _paired_provider_status(pair, result)


def _provider_status(hub, pair, live, problem=None):
    from workbench import cc_pair

    if pair is None and not problem:
        return hub.status(live_probe=live)
    status = hub.status(live_probe=live, include_proxy=False)
    if problem:
        return {**status, **cc_pair.unavailable(problem)}
    try:
        status.update(_read_paired_provider_status(pair, live))
        if not status.get("hostPairReadOnly", True):
            managed = [p for p in status.get("hostCustomProviders", ()) if p.get("protocol") == "deepseek_harness"]
            if managed:
                status["customProviders"] = [*status.get("customProviders", ()), *managed]
    except Exception as exc:
        status.update(cc_pair.unavailable(cc_pair.bridge_problem(exc, pair)))
    return status


def _release_setup_profile():
    import json

    state = os.environ.get("SCIAUTO_DESKTOP_STATE")
    marker = Path(os.environ.get("SCIAUTO_BROWSER_URL_FILE", ""))
    if state:
        root = Path(state)
    elif marker.name == "browser-url" and marker.is_absolute():
        root = marker.parent
    elif os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local")) / "SCIAuto/state"
    else:
        root = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local/state")) / "sciauto-desktop"
    try:
        profile = json.loads((root / "setup-profile.json").read_text("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return profile if isinstance(profile, dict) else {}


class Library(DesktopApi):
    def __init__(self, root, paths, endpoint=None, *, worker_release=None):
        turns = _ensure_turns()
        from local_document_devices import Devices
        from local_terminal import Terminals
        from workbench import event_bus
        from workbench.models import Manager

        self.root = Path(root).resolve()
        self.root.mkdir(exist_ok=True, parents=True)
        if (self.root / ".sciauto-restore-incomplete").exists():
            raise ValueError("实例快照恢复未完成，请使用完整备份恢复到新的空实例")
        self.explicit = {Path(p).resolve(strict=True) for p in paths}
        self._lane_paths = {}
        self._project_paths: dict[tuple[str, str], Path] = {}
        self._paths_lock = Lock()
        self.document_devices = Devices(self)
        self.manager = Manager()
        self.host_reader = _mod("local_host_worker").Source.at(worker_release or DEFAULT_HOME.parent / "sciauto-worker-r2")
        self.endpoint = endpoint
        self.cancel_signals = WeakValueDictionary()
        self.cancel_lock = Lock()
        self.live = turns.LiveReplies(self._publish_event)
        self.notebooks = _mod("local_notebook").Pool()
        self.terminals = Terminals()
        self.remote_terminals = _mod("local_ssh_terminal").RemotePool()
        self.ssh_challenges = {}
        self.hindsight_sessions = {}  # Volatile, owner-bound. Never restore approvals from a project.
        self.mental_operations = {}  # Re-enable can observe pending jobs, never prior grants.
        self.gui_views = _mod("local_gui").Views()
        self.uncertain = {}
        self.uncertain_lock = Lock()
        self.copies = _mod("local_copy").CopyJobs()
        self.member_key = secrets.token_bytes(32)
        self.event_bus = event_bus.EventBus()
        self.safe_mode = os.environ.get("SCIAUTO_SAFE_MODE", "").strip().lower() in ("1", "true", "yes", "on")
        self._fixed_personal_path = None

    @property
    def personal_path(self):
        if self._fixed_personal_path is not None:
            return self._fixed_personal_path
        return self.root / (".personal-" + hashlib.sha256(current_sid().encode("ascii")).hexdigest())

    @personal_path.setter
    def personal_path(self, value):
        self._fixed_personal_path = Path(value) if value is not None else None

    def _valid_project_dir(self, path):
        return isinstance(path, Path) and (path.parent == self.root or path in self.explicit) and self.registered(path)

    def _remember_project(self, pid, path, *, sid=None):
        actor = sid or current_sid()
        with self._paths_lock:
            self._project_paths[(actor, pid)] = Path(path)

    def _forget_project(self, pid=None):
        with self._paths_lock:
            if pid is None:
                self._project_paths.clear()
            else:
                for k in [k for k in self._project_paths if k[1] == pid]:
                    self._project_paths.pop(k, None)

    def _publish_event(self, topic, *, project="", chat="", payload=None, actor=None):
        try:
            self.event_bus.publish(topic, project=project, chat=chat, actor=actor or current_sid(), payload=payload)
        except Exception as _exc:
            logging.getLogger(__name__).debug("best-effort SSE event publish skipped: %s", _exc)

    def directories(self):
        return sorted({p for p in self.root.iterdir() if self.registered(p)} | self.explicit)

    @staticmethod
    def registered(path):
        return path.resolve() == path and (path / ".sciauto/project.sqlite3").is_file()

    def projects(self):
        """Authorized inventory, including archived projects for recovery and supervision."""
        result, sid = [], current_sid()
        for path in self.directories():
            try:
                with session(path) as (project, _lease):
                    self._remember_project(project.id, project.path, sid=sid)
                    result.append(describe(project))
            except (FileNotFoundError, PermissionError, sqlite3.DatabaseError):
                continue
        return result

    def visible_projects(self):
        sidebar = _mod("local_sidebar")
        personal = self.personal_path
        named = (row for row in self.projects() if sidebar.named_project(Path(row["workdir"]), personal))
        return sidebar.visible(named, "projects", sidebar.read_states(self))

    @staticmethod
    def check_name(name):
        if not isinstance(name, str) or not re.fullmatch(r"[\w\u3400-\u9fff][\w\u3400-\u9fff .()-]{0,79}", name):
            raise ValueError("请输入有效的项目名称")
        reserved = getattr(os.path, "isreserved", lambda value: PureWindowsPath(value).is_reserved())
        if name.rstrip(" .") != name or reserved(name):
            raise ValueError("项目名称无法用于 Windows 目录")

    def create(self, name):
        self.check_name(name)
        with Project.create(self.root / name) as project:
            info = describe(project)
        self._remember_project(info["id"], info["workdir"])
        return info

    def ensure_default_project(self, preferred_name="默认科研工程"):
        # Archive and reorder operations may originate in another window.
        existing = self.visible_projects()
        if existing:
            return existing[0]
        self.check_name(preferred_name)
        candidate, suffix = preferred_name, 1
        while (self.root / candidate).exists():
            suffix += 1
            candidate = f"{preferred_name}-{suffix}"
        return self.create(candidate)

    def stage_attachment(self, key, name, encoded):
        with self.selected(self._home_target_key(key)) as (project, lease, _):
            return {"project": project.id, "attachment": _mod("local_home").stage_file(project, lease, name, encoded)}

    def project_path(self, key):
        if key == "default":
            return self.ensure_default_project()["workdir"]
        sid = current_sid()
        with self._paths_lock:
            cand = self._project_paths.get((sid, key))
        if cand is not None and self._valid_project_dir(cand):
            try:
                with session(cand) as (proj, _lease):
                    if proj.id == key:
                        return str(cand)
            except (FileNotFoundError, PermissionError, sqlite3.DatabaseError):
                pass
            self._forget_project(key)
        return {p["id"]: p["workdir"] for p in self.projects()}[key]

    def _try_cached_open(self, sid, pid):
        with self._paths_lock:
            cand = self._project_paths.get((sid, pid)) if pid else None
        if not cand or not self._valid_project_dir(cand):
            return None
        try:
            project = Project.open(cand)
        except (FileNotFoundError, PermissionError, sqlite3.DatabaseError):
            self._forget_project(pid)
            return None
        try:
            if project.id != pid:
                project.close()
                self._forget_project(pid)
                return None
            project._cached_lease = project.enter()
            return project
        except (FileNotFoundError, PermissionError, sqlite3.DatabaseError):
            project.close()
            self._forget_project(pid)
            return None

    def open_selected_project(self, key):
        sid = current_sid()
        if key == "default":
            resolved_key = self.ensure_default_project()["id"]
        else:
            resolved_key = key
        hit = self._try_cached_open(sid, resolved_key)
        if hit is not None:
            return hit
        paths = {p["id"]: p["workdir"] for p in self.projects()}
        project = Project.open(paths[resolved_key])
        try:
            if project.id != resolved_key:
                raise PermissionError("项目身份已改变")
            self._remember_project(resolved_key, project.path, sid=sid)
            return project
        except BaseException:
            project.close()
            raise

    def _selected_lease(self, project):
        lease = getattr(project, "_cached_lease", None)
        if lease is None:
            lease = project.enter()
        else:
            delattr(project, "_cached_lease")
        self._remember_project(project.id, project.path, sid=lease.sid)
        return lease

    @contextmanager
    def lane_reader(self, key):
        from workbench.jobs import Jobs

        project = self.open_selected_project(key)
        try:
            if project.id != key:
                self._forget_project(key)
                raise PermissionError("项目身份已改变")
            lease = self._selected_lease(project)
            project.check(lease)
            yield project, lease, Jobs
        finally:
            project.close()

    @contextmanager
    def selected(self, key):
        from workbench.jobs import Jobs

        project = self.open_selected_project(key)
        jobs = None
        try:
            lease = self._selected_lease(project)
            jobs = Jobs(
                project,
                self.manager,
                recovery_lease=lease,
                read_instructions=lambda: self.instructions(project, lease),
                read_layers=lambda: self.instruction_defaults(project, lease, root_fallback=False),
            )
            jobs.science_connector = lambda selected, values, expected, guard: _mod("local_mcp").run_science(
                project, lease, selected, values, expected, guard, self.connector_trust(selected["name"])
            )

            def selected_mcp(selection):
                mcp = _mod("local_mcp")
                config = mcp.selected_config(project, lease, selection)
                mcp.approved(config, self.connector_trust(selection["name"]))
                return config

            jobs.selected_mcp = selected_mcp
            from workbench import process_monitor
            process_monitor.bind_project_mode(project.path,self)
            project.reopen_public_citation=lambda requester,chat,note: _mod("local_public_desk").PublicDesk((project,requester,jobs),self.member_key,chat).reopen(note)
            jobs.library = self
            jobs.endpoint = self.endpoint
            jobs.member_key = self.member_key
            jobs.notebooks = self.notebooks
            jobs.terminals = self.terminals
            jobs.live = self.live
            yield project, lease, jobs
        finally:
            if jobs and (outstanding := jobs.outstanding()):
                with self.uncertain_lock:
                    self.uncertain[outstanding[0]] = (jobs, lease)
            else:
                project.close()

    def open(self, key):
        nav, sidebar = _mod("local_navigation"), _mod("local_sidebar")
        from workbench import handoff_policy, turns
        import local_relay
        with self.selected(key) as (project, lease, _):
            states, prefs = sidebar.view_preferences(self)
            with project.transaction() as db:
                project.authorize(db, lease)
                clones = (project.id,) if sidebar.is_clone(db) else ()
                chats = sidebar.visible(nav.tasks(db, lease.sid, "", lease=lease), "tasks", states, project=project.id, clones=clones)
                pending = _mod("local_home").pending_receipts(db, lease, chats)
                policy=handoff_policy.effective(db,prefs)
                publications=local_relay.unclaimed_publications(db,lease)
                relays=[r[0] for r in db.execute("SELECT chat FROM relay_outbox WHERE actor=? AND state IN ('pending','accepted')",(lease.sid,))] if turns.exists(db,"relay_outbox") and lease.role!="reader" else []
            view = {**describe(project), "role": lease.role, "chats": chats, "pendingHome": pending,
                    "archived": sidebar.project_archived(states, project.id),
                    "personal": project.path == self.personal_path, "handoffPolicy": policy}
        for source,job in publications:
            _mod("local_turns").auto_relay_clean_chat(self,key,source,job=job)
        for chat in relays:
            local_relay.wake(self,key,chat)
        return view

    def navigation(self, query):
        sidebar = _mod("local_sidebar")
        prefs = sidebar.read_states(self)
        return sidebar.listing(self, self._navigation(query, prefs=prefs), count_visible=not query, prefs=prefs)

    def archives(self):
        return _mod("local_sidebar").listing(self, self._navigation(""), True)

    def supervision_navigation(self):
        """Report independently archived projects and sessions without hiding jobs."""
        return _mod("local_sidebar").listing(self, self._navigation(""), archived=None)

    def _navigation(self, query, *, prefs=None):
        if not isinstance(query, str) or len(query) > 256:
            raise ValueError("查询词过长")
        nav, sidebar = _mod("local_navigation"), _mod("local_sidebar")
        projects, tasks, sid = [], [], current_sid()
        unavailable = 0
        clones = set()
        for path in self.directories():
            try:
                with Project.open(path) as project, project.owner_snapshot() as (lease, db):
                    self._remember_project(project.id, project.path, sid=sid)
                    personal = project.path == self.personal_path
                    if sidebar.is_clone(db):
                        clones.add(project.id)
                    if sidebar.named_project(project.path, self.personal_path) and query.casefold() in project.path.name.casefold():
                        count = sidebar.chat_count(db, lease, prefs if query else None, clones)
                        projects.append(describe(project) | {"count": count, "role": lease.role})
                    label = "个人任务" if personal else project.path.name
                    tasks.extend(
                        row | {"project": project.id, "projectTitle": label, "personal": personal, "role": lease.role}
                        for row in nav.tasks(db, lease.sid, query, lease=lease)
                    )
            except (FileNotFoundError, PermissionError, sqlite3.DatabaseError):
                unavailable += 1
                continue
        return {
            "host": platform.node(),
            "unavailableProjects": unavailable,
            "_clones": clones,
            "projects": projects,
            "tasks": tasks,
            "hostInfo": {
                "system": platform.system() + " " + platform.release(),
                "machine": platform.machine(),
                "cpu": os.cpu_count(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
            },
        }

    def delete_task(self, key, chat):
        with self.selected(key) as (project, lease, _):
            res = _mod("local_navigation").delete_task(project, lease, chat)
        self._publish_event("turn", project=str(key or ""), chat=str(chat or ""))
        return res

    def clone_project(self, key, name, include_history=True):
        res = _mod("local_project_migration").clone_project(self, key, name, include_history=bool(include_history))
        if res.get("id") and res.get("workdir"):
            self._remember_project(res["id"], res["workdir"])
        self._publish_event("rail", project=str(res.get("id") or ""))
        return res

    def delete_project(self, key, confirm_name=None):
        if confirm_name is None:
            raise ValueError("请重新打开工程列表，确认当前完整工程名称后删除")
        res = _mod("local_project_migration").delete_project_permanently(self, key, confirm_name=str(confirm_name))
        self._forget_project(key)
        self._publish_event("rail", project=str(key or ""))
        return res

    def document_device(self, key, chat, kind, op, args):
        return self.document_devices.owner(key, chat, kind, op, args)

    def _host_edit(self, method, key, *args):
        fc = _mod("local_file_changes")
        with self.selected(key) as scope:
            return getattr(fc.Editor(scope, self.member_key, fc.HOST_SCOPE), method)(*args)

    def host_edit_source(self, key, *args):
        return self._host_edit("source", key, *args)

    def host_edit_compare(self, key, *args):
        return self._host_edit("compare", key, *args)

    def host_edit_save(self, key, *args):
        return self._host_edit("save", key, *args)

    def clean_start(self, key, chat, item, checksum):
        with self.selected(key) as selected:
            return _mod("local_data_clean").Cleaning(selected, chat).start(self.member_key, item, checksum)

    def data_dictionary(self, key, chat, item, checksum):
        with self.selected(key) as scope:
            return _mod("local_sav_dictionary").inspect(*scope, self.member_key, chat, item, checksum)

    def data_fields(self, key, chat, item):
        with self.selected(key) as scope:
            return _mod("local_data_figures").fields(*scope, self.member_key, chat, item)

    def panel_redraw(self, key, chat, image, version, target, box, note, intent):
        with self.selected(key) as scope:
            return _mod("local_panel_figures").Panel(scope, chat, image).redraw(self, version, target, box, note, intent)

    def data_figure(self, key, chat, item, checksum, intent, settings):
        if settings.get("method") in ("panels", "panel-lines"):
            with self.selected(key) as scope:
                return _mod("local_panel_figures").baseline(*scope, self.member_key, chat, item, checksum, intent, settings)
        with self.selected(key) as scope:
            return _mod("local_data_figures").generate(*scope, self.member_key, chat, item, checksum, intent, settings)

    def replay_figure(self, key, chat, image):
        with self.selected(key) as scope:
            return _mod("local_data_figures").replay(*scope, chat, image)

    def _r12_quota_payload(self):
        return _mod("local_lab_rpc").quota_payload(self)

    def automations_rpc(self, project="", op="list", args=None):
        from workbench import automations

        return automations.handle_automations(self, str(project or ""), str(op or "list"), args if isinstance(args, dict) else {})

    def mission_control_rpc(self, project="", op="snapshot", args=None):
        from workbench import mission_control

        return mission_control.handle_mission_control(self, str(project or ""), str(op or "snapshot"), args if isinstance(args, dict) else {})

    def _mission_preferences(self):
        return _mod("local_host_desktop").preferences(self)

    def _mission_details(self, db, lease, chat, model):
        """Decorate only recent cards using the caller's read snapshot, without opening Jobs."""
        turns = _ensure_turns()
        lt = _mod("local_turns")
        details = dict(options=turns.settings(db, chat, model),
                       goals=_mod("local_goal_store").rows(db, chat, lease),
                       fileChanges=_mod("local_file_changes").history(db, lease, chat))
        lt.pending(db, self.live, lease, lt.active_job(db, lease, chat), details)
        return details

    def inline_transform_answer(self, project, lease, chosen, cat, messages, system):
        return _mod("local_panel_model").inline_transform_answer(self, project, lease, chosen, cat, messages, system)

    def inline_edit_rpc(self, project="", args=None):
        from workbench import academic_closures

        return academic_closures.handle_inline_edit(self, str(project or ""), args if isinstance(args, dict) else {})

    def ecosystem_rpc(self, project="", op="discover", args=None):
        return _mod("local_ecosystem_rpc").handle_ecosystem_rpc(self, project=project, op=op, args=args)

    def release_info_rpc(self, project="", op="snapshot", args=None):
        from workbench import release_catalog

        check = op == "check-update"
        if check and (args not in (None, {}) or hasattr(self, "_trial_build")):
            raise ValueError("请从正式工作台使用内置更新检查。")
        # The isolated process binds its verified pair before serving requests.
        # An incomplete binding must never fall through to another installation.
        if hasattr(self, "_trial_build"):
            build = self._trial_build if isinstance(self._trial_build, dict) else {}
            payload = release_catalog.build_release_center_payload(runtime_meta={
                "isolatedTrial": True,
                "applicationCommit": build.get("applicationCommit"),
                "wheelSha256": build.get("wheelSHA256"),
            })
            payload["update"] = _mod("local_update").UpdateCheck().read({})
            return payload

        profile = _release_setup_profile()
        updates = vars(self).setdefault("_desktop_updates", _mod("local_update").UpdateCheck())
        update = updates.read(profile, refresh=check)
        if check:
            return {"ok": True, "update": update}

        from sciauto import route_policy
        reg_srv = route_policy.registered_server(self.endpoint) if self.endpoint is not None else None
        pair = getattr(self, "_host_pair", None) or getattr(reg_srv, "host_pair", None)
        payload = release_catalog.build_release_center_payload(runtime_meta={
            "hostPairBridged": pair is not None,
            "hasSetupProfile": bool(profile),
            "engineMode": profile.get("mode"),
            "applicationCommit": profile.get("applicationCommit"),
            "wheelSha256": profile.get("wheelSHA256"),
        })
        payload["update"] = update
        return payload

    def model_providers_rpc(self, project="", op="status", args=None):
        from sciauto import route_policy
        from sciauto.contracts import DomainError
        from workbench import cc_pair, provider_hub
        from workbench.models import resolve_host_pair

        safe_proj = str(project or "").strip()
        safe_op = str(op or "status").strip()
        safe_args = args if isinstance(args, dict) else {}

        reg_srv = route_policy.registered_server(self.endpoint) if self.endpoint is not None else None
        hub = getattr(self, "_provider_hub", None) or getattr(reg_srv, "provider_hub", None) or provider_hub.default_hub()
        pair, problem = resolve_host_pair(reg_srv, getattr(self, "_host_pair", None))

        if safe_op in ("status", "status_live"):
            live = safe_op == "status_live"
            if not safe_proj or safe_proj == "default":
                return _provider_status(hub, pair, live, problem)
            with self.lane_reader(safe_proj) as (proj, lease, _):
                status = _provider_status(hub, pair, live, problem)
                proj.check(lease, "read")
                return status

        if safe_proj and safe_proj != "default":
            with self.selected(safe_proj) as (proj, lease, _):
                proj.check(lease, "write")
        else:
            self.personal_id()
            with self.profile_scope(None) as (p_proj, p_lease):
                p_proj.check(p_lease, "write")

        from workbench import dsh_channel
        if safe_op in dsh_channel.ACTIONS and (
                str(safe_args.get("protocol", "")).strip().lower() == dsh_channel.PROTOCOL or
                dsh_channel.owns_id(safe_args.get("id"))):
            if pair is not None:
                if "*" not in getattr(pair, "allowed", ()):
                    raise DomainError("host_read_only", "当前配对不允许管理宿主机渠道。", http_status=403)
                res = pair.host_providers_action("dsh_" + safe_op, safe_args)
            elif os.getenv("SCIAUTO_CONTAINER_MODE") == "1":
                raise DomainError("dsh_host_missing", "请先连接宿主机再配置 Harness。", http_status=409)
            else:
                res = dsh_channel.manage(hub, safe_op, safe_args)
        elif safe_op == "configure_ccswitch":
            if problem:
                raise DomainError(problem, cc_pair.MESSAGES[problem], http_status=503)
            if pair is not None and "*" not in getattr(pair, "allowed", ()):
                raise DomainError("host_read_only", "当前配对仅允许使用已授权模型，请在宿主机修改连接设置。", http_status=403)
            if pair is None:
                res = hub.configure_ccswitch(safe_args)
            else:
                try:
                    res = pair.host_providers_action("configure_ccswitch", safe_args)
                except DomainError:
                    raise
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    code = cc_pair.bridge_problem(exc, pair)
                    raise DomainError(code, cc_pair.MESSAGES[code], http_status=503) from None
            if pair is not None and res.get("ok"):
                status = _paired_provider_status(pair, res)
                res = {"ok": True, "gateway": status["hostGateway"], **status}
        elif safe_op == "probe":
            res = hub.probe_provider(safe_args)
        elif safe_op == "save":
            res = hub.save_provider(safe_args)
        elif safe_op == "toggle":
            res = hub.toggle_provider(str(safe_args.get("id") or ""), bool(safe_args.get("enabled", True)))
        elif safe_op == "delete":
            res = hub.delete_provider(str(safe_args.get("id") or ""))
        else:
            raise DomainError("unsupported_op", f"不支持的模型服务操作: {safe_op}", http_status=400)
        self._publish_event("rail", project=safe_proj)
        return res

    def lab_resources(self, key, op, args):
        safe_args = args if isinstance(args, dict) else {}
        ext_spec = normalize_extension_rpc_payload(str(op or ""), safe_args)
        if ext_spec is not None:
            method_name, default_op = ext_spec
            handler = getattr(self, method_name)
            return handler(key, safe_args) if default_op is None else handler(key, safe_args.get("op", default_op), safe_args)
        if isinstance(op, str) and op.startswith("r18-"):
            return _mod("frontend.rpc.library_routes_rpc").handle_r18_resource(self, key, op, safe_args)
        if isinstance(op, str) and op.startswith("r16-"):
            return _mod("local_lab_rpc").handle_r16_resource(self, key, op, safe_args)
        if isinstance(op, str) and op.startswith("r15-"):
            return _mod("local_lab_rpc").handle_r15_resource(self, key, op, safe_args)
        if isinstance(op, str) and op.startswith(("r12-", "r14-")):
            res = _mod("local_lab_rpc").handle_r12_resource(self, key, op, safe_args)
            if op == "r12-memory-hindsight" and safe_args.get("action") in ("adopt", "archive", "restore"):
                self._publish_event("rail", project=str(key or ""))
            elif op == "r14-context-rail" and safe_args.get("action") not in ("snapshot", "subagent-transcript", None):
                self._publish_event("rail", project=str(key or ""), chat=str(safe_args.get("chat") or ""))
            elif op in ("r12-memory-proposal", "r12-hunk-apply", "r12-comment-manage", "r12-rewind-checkpoint", "r12-rewind-apply"):
                self._publish_event("supervision", project=str(key or ""), chat=str(safe_args.get("chat") or ""))
            return res
        lab = _mod("local_laboratory")
        if hasattr(lab, "operate"):
            res = lab.operate(self, key, op, args)
            if op in ("paper2agent-mount", "harness-init", "harness-approve", "harness-verify", "harness-replan", "harness-revise"):
                self._publish_event("rail", project=str(key or ""), chat=str(safe_args.get("chat") or ""))
            return res
        return {"items": []}

    def new_chat(self, key):
        with self.selected(key) as (project, lease, jobs):
            return {"project": project.id, "id": jobs.new_chat(lease)}

    def personal_id(self):
        if not self.personal_path.exists():
            with tempfile.TemporaryDirectory(dir=self.root) as stage:
                candidate = Path(stage) / "personal"
                with Project.create(candidate):
                    pass
                try:
                    candidate.rename(self.personal_path)
                except FileExistsError:
                    pass
        with session(self.personal_path) as (project, lease):
            if project.owner != lease.sid:
                raise PermissionError("个人任务目录的所有者已改变")
            self._remember_project(project.id, project.path, sid=lease.sid)
            return project.id

    def agent_memory_grant(self, project, lease, turn):
        return _mod("local_hindsight").agent_grant(self, project, lease, turn)

    def agent_file(self):
        af = _mod("local_agent_file")
        if not self.personal_path.exists():
            return af.snapshot(None)
        with session(self.personal_path) as (project, lease):
            return af.read(project, lease)

    def instructions(self, project, lease):
        return "\n\n".join(text for text in self.instruction_defaults(project, lease).values() if text)

    def instruction_defaults(self, project, lease, *, root_fallback=True):
        from workbench import instruction_layers

        values = {"host": self.agent_file()["content"]}
        if project.path != self.personal_path:
            ctrl_text = _mod("local_agent_file").consume(project, lease)["content"]
            if not ctrl_text and root_fallback:
                ctrl_text = instruction_layers.read_project_instructions(project.path, project).get("content", "")
                project.check(lease)
            values["project"] = ctrl_text
        elif not root_fallback:
            # The personal control file is already included as the host layer.
            values["project"] = ""
        return values

    def completions(self, cursor):
        serial, events = self.live.completions(current_sid(), cursor)
        result = []
        nav = _mod("local_navigation") if events else None
        for _, _, key, chat, job, status in events:
            try:
                auto_spawn = False
                with self.selected(key) as (project, lease, jobs), project.transaction() as db:
                    project.authorize(db, lease)
                    jobs._chat(db, lease, chat)
                    row = nav.chat_summary(db, lease.sid, chat)
                    event = {"project": key, "chat": chat, "job": job, "status": status, "title": row["title"]}
                    if status == "done" and _ensure_turns().exists(db, "handoff_publications"):
                        cols = {r[1] for r in db.execute("PRAGMA table_info(handoff_publications)")}
                        if "auto_spawn" in cols:
                            hp = db.execute("SELECT status, auto_spawn FROM handoff_publications WHERE job=?", (job,)).fetchone()
                            auto_spawn = bool(hp and hp[0] == "published" and hp[1])
                    if getattr(self, "native_notices", None):
                        event["native"] = True
                if auto_spawn:
                    try:
                        relayed = _mod("local_turns").auto_relay_clean_chat(self, key, chat, job=job)
                        event["relayedChat"] = relayed["id"]
                    except Exception as _exc:
                        logging.getLogger(__name__).debug("auto clean-chat relay skipped: %s", _exc)
                result.append(event)
            except (KeyError, FileNotFoundError, PermissionError, StopIteration):
                continue
        return {"cursor": serial, "events": result}

    @contextmanager
    def profile_scope(self, key):
        if key is None:
            with session(self.personal_path) as (project, lease):
                if lease.sid != project.owner:
                    raise PermissionError("个人目录的所有者已改变")
                yield project, lease
            return
        with self.selected(key) as (project, lease, _):
            if project.path.name.startswith(".personal-"):
                raise PermissionError("个人配置需从主机入口访问")
            yield project, lease

    @contextmanager
    def remote_source(self, key):
        path = Path(self.project_path(key))
        if path == self.personal_path:
            raise PermissionError("请选择独立工程")
        with session(path) as (source, lease):
            if source.id != key:
                raise PermissionError("源工程身份已改变")
            yield source, lease

    def connector_trust(self, name):
        return lambda config: any(row["name"] == name and row["config"] == config for row in self.connectors(None)["items"])

    @staticmethod
    def read_appearance(db):
        if _ensure_turns().exists(db, "appearance"):
            row = db.execute("SELECT theme, version FROM appearance WHERE id=1").fetchone()
            if row:
                return dict(row)
        return {"theme": "dark", "version": None}

    def new_personal_chat(self):
        return self.new_chat(self.personal_id())

    def draft_models(self, key=None):
        if key:
            with self.lane_reader(self._home_target_key(key)) as (project, lease, _):
                result = self._routing_catalogue(project.path)
                project.check(lease)
                return result
        return self._routing_catalogue(None)

    def observed_reviewer(self, path):
        from sciauto import route_policy
        from sciauto.catalog import PublishedModel
        from workbench.models import Catalogue, recommend_reviewer_model

        observed = route_policy.catalog_observations(self.endpoint)
        items = tuple(PublishedModel(row["id"], row["label"]) for row in observed if row["catalogState"] == "verified")
        return recommend_reviewer_model(Catalogue(self.endpoint, (), items), path)

    def _routing_catalogue(self, path, *, draft=True):
        from workbench.models import effort_capabilities, routing_recommendations

        lm = _mod("local_models")
        catalog = self.manager.catalogue(self.endpoint)
        items = lm.items(catalog)
        caps = {model.id: effort_capabilities(model.id, model) for model in catalog.items}
        if draft:
            items = [row | caps[row["id"]] for row in items]
        choices = routing_recommendations(catalog, workspace_path=path)
        return {
            "version": lm.version(catalog),
            "items": items,
            "recommended": choices["balanced"]["model"],
            "capabilities": caps,
            "recommendations": choices,
            "reviewerModel": choices["final_review"]["model"],
        }

    def host_file(self, key, item):
        with self.selected(key) as (project, lease, _):
            text, _ = _mod("local_members").read_selection(project, lease, self.member_key, item, False)
            project.check(lease)
            return {"text": text}

    @contextmanager
    def host_office_pdf(self, key, item, connected=None):
        with self.selected(key) as (project, lease, _), _mod("local_office").preview(project, lease, self.member_key, item, connected) as transfer:
            yield transfer

    def host_index(self, key, connected=None):
        with self.selected(key) as (project, lease, _):
            return _mod("local_host_files").index(project, lease, self.member_key, connected)

    @contextmanager
    def host_download(self, key, item, connected=None):
        with self.selected(key) as (project, lease, _), _mod("local_host_files").download(project, lease, self.member_key, item, connected) as transfer:
            yield transfer

    def uninstall_project_skill(self,key,slug,version):
        with self.selected(key) as (project,lease,_):
            return _mod("local_skill_updates").uninstall(project,lease,slug,version)

    def publish_skill(self, project, lease, package, ticket):
        expected = package.preview(self.member_key, lease)["ticket"]
        if not isinstance(ticket, str) or not secrets.compare_digest(ticket.encode(), expected.encode()):
            raise PermissionError("技能包或工程授权已变更")
        return _mod("local_skill_store").install(project, lease, package)

    def _home_target_key(self, key):
        return self.ensure_default_project()["id"] if (not key or key == "default") else key

    def home_status(self, key, intent, chat=None):
        lh = _mod("local_home")
        lh.validate_intent(intent)
        if not key:
            existing = self.visible_projects()
            if not existing and not self.personal_path.is_dir():
                return {}
            target = existing[0]["id"] if existing else self.personal_id()
            with self.selected(target) as (project, lease, _):
                return lh.status(project, lease, intent, chat)
        with self.selected(self._home_target_key(key)) as (project, lease, _):
            return lh.status(project, lease, intent, chat)

    def ack_home_turn(self, key, chat, intent):
        with self.selected(key) as (project, lease, _):
            return _mod("local_home").acknowledge(project, lease, chat, intent)

    def start_home_turn(self, key, version, model, intent, prompt, folder, files, options, stage="locked", reviewer=None, track_receipt=False):
        _ensure_turns().validate(model, options)
        return _mod("local_home").start(self, self._home_target_key(key), version, model, intent, prompt, folder, files, options, stage, reviewer, track_receipt)

    def start_task(self, key, version, model, intent, prompt, folder, files):
        return _mod("local_home").start(self, self._home_target_key(key), version, model, intent, prompt, folder, files)

    def history(self, key, chat):
        with self.selected(key) as (project, lease, jobs):
            return {"project": project.id, "id": chat, "messages": jobs.history(lease, chat)}

    def _inbox_summary(self, key, chat):
        _ensure_turns()
        with self.selected(key) as (project, lease, jobs):
            preferences = _mod("local_host_desktop").preferences(self)
            with project.transaction() as db:
                project.authorize(db, lease)
                summary = _mod("local_turns").inbox_summary(db, jobs, lease, chat, preferences)
            project.check(lease)
            return summary

    def turn_preview(self, key, chat):
        """Read just this grant's draft and live output without opening workspace tools."""
        with self.lane_reader(key) as (project, lease, jobs), project.transaction() as db:
            project.authorize(db, lease)
            jobs._chat(db, lease, chat)
            lt = _mod("local_turns")
            row = lt.active_job(db, lease, chat)
            state = dict(project=project.id, id=chat, active=row and row["status"], stopId=None, preview=None)
            state["taskState"] = lt.task_state.by_chat(db,lease,[chat])[chat]
            lt.pending(db, self.live, lease, row, state)
            return state

    def conversation_progress(self, key, chat, revision):
        """Read goal and approval changes without opening chat history or recovering jobs."""
        with self.lane_reader(key) as (project, lease, jobs):
            with project.transaction() as db:
                project.authorize(db, lease)
                jobs._chat(db, lease, chat)
                result = _mod("local_turns").progress(db, project.id, chat, lease, revision)
            project.check(lease)
            return result

    def conversation(self, key, chat):
        turns = _ensure_turns()
        from workbench import telemetry

        nav, lt, lm = _mod("local_navigation"), _mod("local_turns"), _mod("local_models")
        with self.selected(key) as (project, lease, jobs):
            sidebar = _mod("local_sidebar")
            states, preferences = sidebar.view_preferences(self, project=project.id, chat=chat)
            with project.transaction() as db:
                project.authorize(db, lease)
                jobs._chat(db, lease, chat)
                row = nav.chat_summary(db, lease.sid, chat)
                details = lt.view(db, jobs, lease, chat, row["model"], preferences)
                clones = (project.id,) if sidebar.is_clone(db) else ()
                details["archived"] = sidebar.project_archived(states, project.id) or sidebar.item_state(
                    states, "tasks", chat, project.id, clones)[1]
                details["reviewerPolicy"] = turns.reviewer_choice(db, chat)
                details["routingStage"] = turns.routing_stage(db, chat, row["model"])
            # Workspace readers can wait on the same guard that a database writer owns.
            details.update(lt.workspace_details(project.path, chat))
            project.check(lease)
            telem = telemetry.chat_snapshot(chat)
            if telem.get("lastThinking") and details.get("messages"):
                for msg in reversed(details["messages"]):
                    if msg.get("role") == "assistant":
                        if not telem.get("lastJob") or msg.get("turn") == telem["lastJob"]:
                            msg.setdefault("thinking", telem["lastThinking"])
                        break
            return {
                "project": key, "id": chat, "model": row["model"], "label": lm.caption(row["label"]),
                "title": row["title"], "telemetry": telem, "reviewerModel": self.observed_reviewer(project.path), **details,
            }

    def tool_events(self, key, chat, after):
        from workbench import tool_events
        from workbench.jobs import Jobs

        with session(self.project_path(key)) as (project, lease), project.transaction() as db:
            if project.id != key:
                raise PermissionError("项目身份已改变")
            project.authorize(db, lease)
            Jobs._chat(db, lease, chat)
            return tool_events.page(db, lease, chat, after)

    def models(self, key, chat):
        if key == "default":
            key = self._home_target_key(key)
        with self.lane_reader(key) as (project, lease, jobs):
            def check_chat():
                with project.transaction() as db:
                    project.authorize(db, lease)
                    jobs._chat(db, lease, chat)

            check_chat()
            result = self._routing_catalogue(project.path, draft=False)
            check_chat()
            return result

    def choose(self, key, chat, version, model):
        return self._bind_choice(key, chat, version, model, "locked", None)

    def choose_stage(self, key, chat, version, model, stage, previous):
        if not isinstance(previous, dict):
            raise ValueError("需要提供上次显示的会话选模")
        return self._bind_choice(key, chat, version, model, stage, previous)

    def _bind_choice(self, key, chat, version, model, stage, previous):
        turns, lm = _ensure_turns(), _mod("local_models")
        with self.selected(key) as (project, lease, jobs):
            project.check(lease, "write")
            catalog = self.manager.catalogue(self.endpoint)
            choice = lm.published(catalog, version, model)
            jobs.choose(lease, chat, choice, catalog, stage=stage, previous=previous)
            with project.transaction() as db:
                project.authorize(db, lease)
                options = turns.settings(db, chat, choice.id)
            return {"model": choice.id, "label": lm.caption(choice.display_name), "options": options, "routingStage": stage}

    def fork_chat(self, key, source, intent, turn=None):
        return _mod("local_turns").fork(self, key, source, intent, turn)

    def compact_chat(self, key, chat):
        with self.selected(key) as (project, lease, jobs), project.transaction(write=True) as db:
            project.authorize(db, lease, "write")
            jobs._chat(db, lease, chat)
            res = _mod("local_turns").compaction.save(db, lease, chat)
        from workbench import telemetry

        telemetry.record_context_event(str(chat or ""), "compaction", "manual compaction saved")
        self._publish_event("supervision", project=str(key or ""), chat=str(chat or ""))
        return res

    def fork_turn(self, key, source, intent, turn):
        if not isinstance(turn, str) or not re.fullmatch("[0-9a-f]{32}", turn):
            raise ValueError("请选择一轮已完成的回复")
        return self.fork_chat(key, source, intent, turn)

    def stop_turn(self, key, chat, job):
        with self.open_selected_project(key) as project:
            lease = project.enter()

            def current(db):
                project.authorize(db, lease, "write")
                return db.execute(
                    "SELECT jobs.id FROM jobs JOIN chats ON jobs.chat=chats.id "
                    "WHERE chats.id=? AND chats.actor=? AND jobs.id=? AND jobs.actor=? AND jobs.generation=? "
                    "AND jobs.status IN ('queued','armed','sent')",
                    (chat, lease.sid, job, lease.sid, lease.generation),
                ).fetchone()

            with project.transaction() as db:
                if current(db) is None:
                    raise Busy("原任务已经结束或改变")
            with self.cancel_lock:
                signal = self.cancel_signals.get((project.key, job))
                if signal is not None:
                    signal.set()
            with project.transaction(write=True) as db:
                if current(db):
                    db.execute("UPDATE jobs SET stopped=1 WHERE id=?", (job,))
                elif signal is None:
                    raise Busy("原任务已经结束或改变")
        return {"requested": True}

    def send_turn(self, *args):
        res = _mod("local_turns").send(self, *args)
        self._publish_event("turn", project=str(args[0] if args else ""), chat=str(args[1] if len(args) > 1 else ""))
        return res

    def send(self, key, chat, version, model, intent, prompt):
        from workbench.jobs import AlreadySubmitted

        lm = _mod("local_models")
        with self.selected(key) as (project, lease, jobs):
            project.check(lease, "write")
            submission = lm.submission(chat, intent, model, prompt)
            previous = jobs.submitted(lease, chat, submission)
            if previous:
                return {"status": previous}
            catalog = self.manager.catalogue(self.endpoint)
            choice = lm.published(catalog, version, model)
            try:
                inherited = []
                text = _mod("local_delegation").with_role(project, lease, jobs, chat, prompt, memory_sources=inherited)
                turn = dict(draft=prompt,files=[],memorySources=inherited) if inherited else None
                task = jobs.enqueue(lease, chat, catalog, text, submission=submission, expected=choice,
                                    user_draft=prompt, turn=turn)
            except AlreadySubmitted as previous_exc:
                return {"status": previous_exc.status}
            return {"status": jobs.run(task)}

    def wait_for_exit(self):
        if self.uncertain:
            print("有回复状态未确认。正在释放本地句柄，工程保留原任务状态。", flush=True)
        while self.uncertain:
            with self.uncertain_lock:
                for task, (jobs, lease) in list(self.uncertain.items()):
                    if jobs.release_exited_manager(task):
                        jobs.project.leave(lease)
                        jobs.project.close()
                        del self.uncertain[task]
            if self.uncertain:
                time.sleep(1)

    def open_project_session(self, path):
        return session(path)

    def parse_goal_public(self, raw_state):
        import local_goal_store

        return local_goal_store.public(local_goal_store._load(raw_state))

    def handoff_clean_chat(self, key, chat, intent, custom_note=""):
        return _mod("local_turns").handoff_clean_chat(self, key, chat, intent, custom_note=custom_note)


import local_mcp_agent_bridge as _ensure_mcp_bridge_registered  # noqa: E402,F401
