"""Unified 7-pool background process monitor, safe-mode guard, and /doctor health diagnostics."""
from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import sqlite3
import subprocess
import sys
import time

from weakref import WeakValueDictionary
from threading import RLock

from . import runtime_paths

_libraries = WeakValueDictionary()
_mode_lock = RLock()


def bind_project_mode(path, library):
    with _mode_lock:
        _libraries[str(Path(path).resolve())] = library


def project_safe_mode(path=None):
    with _mode_lock:
        library = _libraries.get(str(Path(path).resolve())) if path else None
    return is_safe_mode(library)


def require_extensions(path):
    if project_safe_mode(path):
        raise PermissionError("安全模式已暂停可选扩展")


def is_safe_mode(library=None) -> bool:
    if library is not None and hasattr(library, "safe_mode"):
        return bool(library.safe_mode)
    return os.environ.get("SCIAUTO_SAFE_MODE", "").strip().lower() in ("1", "true", "yes", "on")


def snapshot_all_pools(library) -> dict:
    import hashlib, json
    from sciauto.contracts import get_mcp_bridge_provider
    from . import parallel_subagents as lanes, slurm_observations, turns

    mcp = get_mcp_bridge_provider()
    open_session = getattr(library, "open_project_session", None)
    parse_goal = getattr(library, "parse_goal_public", None)
    names=("turnsAndDags","subagentSwimlanes","jupyterKernels","terminals","remoteVnc","slurmJobs","mcpPools")
    pools={k:[] for k in names}
    issues={k:[] for k in names}
    projects,owned={},{}
    def problem(keys,exc):
        state="denied" if isinstance(exc,PermissionError) else "offline" if isinstance(exc,FileNotFoundError) else "error"
        for key in keys: issues[key].append(dict(state=state,reason=type(exc).__name__))
    def item(pool,key,label,status,**scope):
        pools[pool].append(dict(id=str(key),label=str(label),status=str(status),**scope))

    try: paths=library.directories()
    except Exception as exc:
        problem(names[:-1],exc)
        paths=[]
    for path in paths:
        try:
            if not callable(open_session):
                continue
            with open_session(path) as (project,lease), project.transaction() as db:
                project.authorize(db,lease,"read")
                pid=project.id
                scope=(lease.sid,lease.generation)
                projects[pid]=(project.key,*scope,lease.role)
                for r in db.execute("SELECT id,chat,model,status FROM jobs WHERE actor=? AND generation=?",scope):
                    owned[r["id"]]=(pid,str(project.path),r["chat"])
                    if r["status"] in ("queued","armed","sent","unknown"):
                        item("turnsAndDags",r["id"],r["model"] or "推理回合",r["status"],kind="turn",project=pid,chat=r["chat"],canStop=lease.role!="reader" and r["status"]!="unknown")
                if turns.exists(db,"research_goals") and callable(parse_goal):
                    for row in db.execute("SELECT chat,state FROM research_goals WHERE actor=? AND generation=?",scope):
                        goal=parse_goal(row["state"])
                        owned[goal["id"]]=(pid,str(project.path),row["chat"])
                        if goal["status"] in ("ready","running","unknown","resume"):
                            item("turnsAndDags",goal["id"],goal["objective"],goal["status"],kind="dag",project=pid,chat=row["chat"],canStop=lease.role!="reader" and goal["status"] in ("ready","running"))
                observations={}
                if turns.exists(db,"slurm_job_routes"):
                    for r in db.execute("SELECT chat,alias,version,job FROM slurm_job_routes WHERE actor=? AND generation=?",scope):
                        observations[tuple(r)]=(0,"registered")
                if turns.exists(db,"slurm_observations"):
                    for r in db.execute("SELECT chat,observed,payload FROM slurm_observations WHERE actor=? AND generation=?",scope):
                        info=json.loads(r[2])
                        if info.get("jobId"):
                            observations[(r[0],info.get("host",""),info.get("profileVersion",""),str(info["jobId"]))]=(r[1],info.get("state","unknown"))
                if turns.exists(db,"monitored_slurm_jobs"):
                    for r in db.execute("SELECT chat,host,version,job,observed,state FROM monitored_slurm_jobs WHERE actor=? AND generation=?",scope):
                        observations[tuple(r[:4])]=(r[4],r[5])
                for (chat,host,version,job),(observed,state) in observations.items():
                    if str(state).upper() in ("COMPLETED","FAILED","CANCELLED","TIMEOUT","OUT_OF_MEMORY"):continue
                    if not observed or str(state).lower() in ("unknown","registered","submitted"):
                        issues["slurmJobs"].append(dict(state="unknown",reason="作业已登记，等待调度状态"))
                    elif not 0<=time.time()-observed<=slurm_observations.DISPLAY_SECONDS:
                        issues["slurmJobs"].append(dict(state="offline",reason="调度状态待刷新"))
                    elif str(state).upper() in ("PENDING","RUNNING","CONFIGURING","COMPLETING","SUSPENDED","QUEUED"):
                        item("slurmJobs",job,host,state,project=pid,chat=chat)
                    else:
                        issues["slurmJobs"].append(dict(state="unknown",reason="调度状态待识别"))
        except Exception as exc: problem(names[:-1],exc)

    def inspect(pool):
        if pool=="subagentSwimlanes":
            with lanes._SWIMLANE_LOCK:
                for job, entries in lanes._SWIMLANES.items():
                    scope=owned.get(job)
                    if not scope or lanes._LANE_VERSIONS.get(job,(None,))[0]!=(scope[1],scope[2]):continue
                    for key,v in entries.items():
                        if v["status"] in ("running","queued","stalled"):
                            item(pool,key,v.get("role",key),v["status"],jobId=job,project=scope[0],chat=scope[2],canStop=projects[scope[0]][3]!="reader")
        elif pool=="jupyterKernels":
            with library.notebooks.lock:
                for key,slot in library.notebooks.slots.items():
                    if not isinstance(key,tuple) or len(key)!=4 or key[0] not in projects or key[1:]!=projects[key[0]][:3]:continue
                    kernel=slot.kernel
                    if kernel.process and kernel.process.poll() is None:
                        event=getattr(kernel,"executing",None)
                        item(pool,key[0],"Notebook 内核","busy" if slot.intent or event and event.is_set() else "ready",project=key[0],pid=kernel.process.pid)
        elif pool=="terminals":
            def sessions(space,pid,local):
                with space.lock:
                    for sid,sess in space.sessions.items():
                        if sess.proc and sess.proc.poll() is None:
                            item(pool,sid,"本地终端" if local else "远端终端","running",project=pid,scope="local" if local else "remote",canStop=local)
            sessions(library.terminals,"",True)
            with library.remote_terminals.lock: spaces=list(library.remote_terminals.spaces.items())
            if spaces:
                with library.profile_scope(None) as (profile,grant),profile.transaction() as db:
                    profile.authorize(db,grant,"manage")
                    copies={}
                    if turns.exists(db,"remote_copies") and turns.exists(db,"ssh_hosts"):
                        profiles={json.dumps([r["user"],r["hostName"].lower(),r["port"]],separators=(",",":")):r["version"] for r in db.execute("SELECT * FROM ssh_hosts")}
                        for pid,endpoint,intent in db.execute("SELECT source,profile,intent FROM remote_copies"):
                            version=profiles.get(endpoint,endpoint if endpoint in profiles.values() else None)
                            if version and pid in projects and projects[pid][3]=="owner":copies[(version,intent)]=pid
                for key,space in spaces:
                    if key in copies:sessions(space,copies[key],False)
        elif pool=="remoteVnc":
            with library.gui_views.lock:
                for token,(scope,stream) in library.gui_views.items.items():
                    if scope[2] in projects and projects[scope[2]][3]=="owner" and not stream.closed.is_set() and stream.proc.poll() is None:
                        item(pool,hashlib.sha256(token.encode()).hexdigest()[:16],scope[0],"running",project=scope[2])
        elif pool=="mcpPools":
            if mcp is not None and hasattr(mcp, "active_stdio_processes"):
                for name, pid_val in mcp.active_stdio_processes():
                    item(pool, name, name, "running", pid=pid_val)
    for key in names:
        try: inspect(key)
        except Exception as exc: problem((key,),exc)
    devices=getattr(library,"document_devices",None)
    if devices is not None:
        with devices.lock:
            for grant in devices.grants.values():
                p=projects.get(grant.project)
                if p and (grant.sid,grant.generation)==p[1:3] and grant.expires>time.time():
                    item("mcpPools",hashlib.sha256((grant.project+grant.chat+str(grant.device)).encode()).hexdigest()[:16],
                         "文稿设备 "+str(grant.device),"authorized",project=grant.project,chat=grant.chat)
    states={k:dict(state=issues[k][0]["state"] if issues[k] else "active" if any(r["status"]!="authorized" for r in pools[k]) else "authorized" if pools[k] else "idle",observed=sum(r["status"]!="authorized" for r in pools[k]),issues=issues[k]) for k in pools}
    complete=not any(issues.values())
    return dict(ok=complete,checkedAt=time.time(),safeMode=is_safe_mode(library),pools=pools,poolStates=states,totalActive=sum(v["observed"] for v in states.values()) if complete else None)


def stop_pool_item(library,pool,item_id,*,project="",chat="",job_id=""):
    state=snapshot_all_pools(library)
    row=next((r for r in state["pools"].get(pool,[]) if r["id"]==item_id and r.get("canStop") and
            (not r.get("project") or project==r["project"]) and (not r.get("chat") or chat==r["chat"])
            and (not r.get("jobId") or job_id==r["jobId"])),None)
    if not row:raise ValueError("目标已结束、不可停止或归属不匹配")
    if pool=="turnsAndDags":
        if row["kind"]=="turn": library.stop_turn(project,chat,item_id)
        else:
            library.stop_goal(project,chat,item_id)
    elif pool=="subagentSwimlanes":
        from .parallel_subagents import stop_subagent
        stop_subagent(job_id,target=item_id,require_active=True)
    elif pool=="terminals":library.terminals.close(item_id)
    return {"ok":True,"requested":item_id,"pool":pool}


def cleanup_mcp_stdio_pool() -> int:
    from sciauto.contracts import get_mcp_bridge_provider

    bridge = get_mcp_bridge_provider()
    if bridge is None or not hasattr(bridge, "close_pooled_connectors"):
        return 0
    return bridge.close_pooled_connectors()


_PROBE_BINARY_CACHE: dict = {}
_probe_lock = RLock()


def cached_probe(cache, key, probe, *, ttl, capacity, refresh):
    """Reserve the entry before probing. Only the latest request may publish its result."""
    with _probe_lock:
        now = time.monotonic()
        hit = cache.get(key)
        if not refresh and isinstance(hit, tuple) and hit[0] > now:
            return hit[1]
        if key not in cache and len(cache) >= capacity:
            cache.pop(next(iter(cache)))
        pending = object()
        cache[key] = pending
    result = probe()  # No lock during subprocess or health checks.
    with _probe_lock:
        if cache.get(key) is pending:
            cache[key] = (now + ttl, result)
    return result


def _run_version(exe, version_arg):
    cp = subprocess.run([exe, version_arg], capture_output=True, timeout=2.5,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines = (cp.stdout or cp.stderr).decode("utf-8", "replace").strip().splitlines()
    detail = lines[0][:72] if lines else ""
    return cp.returncode == 0, f"{Path(exe).name} (exit {cp.returncode}) {detail}"


def _probe_binary(names: tuple[str, ...], version_arg: str = "--version", *, refresh, container_mode=False) -> tuple[bool, str]:
    for name in names:
        exe = shutil.which(name) if container_mode else runtime_paths.find_tool(name)
        if not exe:
            continue
        try:
            st = Path(exe).stat()
            ckey = (os.path.normcase(exe), st.st_size, st.st_mtime_ns, version_arg)
            return cached_probe(_PROBE_BINARY_CACHE, ckey, lambda: _run_version(exe, version_arg),
                                ttl=60, capacity=32, refresh=refresh)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"{Path(exe).name}: {type(exc).__name__}"
    return False, "未检测到可执行文件"


def _image_observation(result, ref):
    if result.returncode:
        failure = result.stderr.lower()
        if "no such image" in failure:
            return dict(state="missing", detail="本机缺少所选科学计算镜像。")
        if any(text in failure for text in ("access is denied", "permission denied", "access denied", "拒绝访问")):
            return dict(state="offline", cause="permission", detail="当前用户没有访问本机 Docker 引擎的权限。")
        return dict(state="offline", detail="无法读取本机 Docker 引擎，请检查服务状态和访问权限。")
    identity = result.stdout.strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", identity) or (ref.startswith("sha256:") and ref != identity):
        return dict(state="invalid", detail="返回的镜像标识无效或与配置不符，请核对科学镜像设置。")
    return dict(state="ready", detail="本机已有所选科学计算镜像。", imageId=identity)


def _docker_query(docker, env, timeout, *args):
    return subprocess.run([docker, *args], env=env, capture_output=True, stdin=subprocess.DEVNULL,
                          text=True, encoding="utf8", errors="replace", timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _windows_engine(docker, env):
    # A missing image on the Windows engine cannot be fixed by rebuilding the Linux sandbox.
    try:
        server = _docker_query(docker, env, 2, "version", "--format", "{{.Server.Os}}")
    except (OSError, subprocess.SubprocessError):
        return False
    return server.returncode == 0 and server.stdout.strip().lower() == "windows"


def science_image_status():
    """Inspect only on demand, against the same local engine used by staged tools."""
    from . import research_engine
    from .tools_pkg.docker_staging import _local_docker_env

    if diagnostic_runtime()[0]:
        return dict(state="unsupported", detail="请在宿主机检查科学计算镜像。")
    docker = runtime_paths.find_tool("docker")
    if not docker:
        return dict(state="unavailable", detail="未找到 Docker 命令，请先配置 Docker。")
    try:
        ref = research_engine.role_image("science_notebook")
    except (ValueError, research_engine.DataError):
        return dict(state="invalid", detail="科学计算镜像配置无效，请检查镜像标识或清单。")
    env = _local_docker_env(os.environ)
    try:
        result = _docker_query(docker, env, 5, "image", "inspect", "--format", "{{.Id}}", ref)
    except (OSError, subprocess.SubprocessError):
        return dict(state="offline", detail="本机 Docker 引擎未响应，请启动服务后重试。")
    observation = _image_observation(result, ref)
    if sys.platform == "win32" and observation["state"] == "missing" and _windows_engine(docker, env):
        return dict(state="windows", detail="当前引擎运行 Windows 容器，计算沙箱需要 Linux 容器。")
    return observation


def diagnostic_runtime():
    """Snapshot service configuration once for both the cache key and the corresponding check."""
    services = (
        ("science-runner", "SCIAUTO_SCIENCE_RPC_URL"),
        ("typesetter", "SCIAUTO_TYPESETTER_RPC_URL"),
        ("paper-mcp", "SCIAUTO_PAPER_MCP_URL"),
    )
    configured = tuple((name, url) for name, key in services if (url := os.environ.get(key, "").strip()))
    return os.environ.get("SCIAUTO_CONTAINER_MODE", "").strip() == "1", configured


def _sidecar_check(reports):
    parts = list(reports.values())
    return {
        "id": "container_sidecars", "label": "容器沙箱服务",
        "status": "ok" if all(p["ok"] for p in parts) else "warn",
        "detail": " · ".join(f"{p['id']}:{p['detail']}" for p in parts),
        "components": parts,
    }


def _windows_venv_name():
    """Offer a fixed local command only for the desktop's default or versioned venv."""
    local = os.environ.get("LOCALAPPDATA")
    if sys.platform != "win32" or not local:
        return None
    root = PureWindowsPath(sys.prefix)
    if not root.is_absolute() or root == PureWindowsPath(sys.base_prefix):
        return None
    if root.parent != PureWindowsPath(local, "SCIAuto") or not re.fullmatch(r"venv(?:-[a-f0-9]{16})?", root.name):
        return None
    if PureWindowsPath(sys.executable) == root / "Scripts" / "python.exe":
        return root.name


def _mac_venv_name():
    if sys.platform != "darwin":
        return None
    root = Path(sys.prefix)
    if root == Path(sys.base_prefix) or root.parent != Path.home() / "Library/Application Support/SCIAuto":
        return None
    if Path(sys.executable) == root / "bin/python" and re.fullmatch(r"venv(?:-[a-f0-9]{16})?", root.name):
        return root.name


def _compiler_check(refresh, container_mode, typesetter=None):
    from importlib.util import find_spec

    tex_ok, tex_detail = _probe_binary(("xelatex",), refresh=refresh, container_mode=container_mode)
    typst_ok = find_spec("typst") is not None
    tools = (typesetter or {}).get("capabilities", {})
    if tools.get("xelatex"):
        tex_ok, tex_detail = True, "排版沙箱 · XeLaTeX 就绪"
    elif typesetter and not tex_ok:
        tex_detail = "排版沙箱 · " + ("缺少 XeLaTeX" if typesetter["ok"] else typesetter["detail"])
    if tools.get("typst"):
        typst_ok, typst_detail, label = True, "排版沙箱就绪", "Typst"
    else:
        typst_detail, label = ("就绪" if typst_ok else "缺失"), "Python Typst"
    typst = {"id": "typst", "label": label, "ok": typst_ok, "detail": typst_detail}
    if not typst_ok and not container_mode:
        mac = sys.platform == "darwin"
        name = _mac_venv_name() if mac else _windows_venv_name()
        if name and find_spec("ensurepip") is not None:
            typst["macVenv" if mac else "windowsVenv"] = name
    return {
        "id": "tex_typst", "label": "LaTeX / Typst 编译器",
        "status": "ok" if tex_ok and typst_ok else "optional",
        "detail": f"{tex_detail} · {label} {typst_detail}",
        "components": [
            {"id": "xelatex", "label": "XeLaTeX", "ok": tex_ok, "detail": tex_detail},
            typst,
        ],
    }


def _catalog_summary(library):
    if library is None:
        return "offline", 0
    try:
        info = library._r12_quota_payload()
        admitted = sum(1 for row in info.get("catalog") or [] if row.get("status") == "admitted")
        return info.get("catalogStatus", "unknown"), admitted
    except Exception:
        return "offline", 0


def _model_status(catalog_status, count, a6_count):
    if a6_count:
        return "error"
    if catalog_status != "online":
        return catalog_status
    return "ok" if count else "unavailable"


def gateway_observations() -> int:
    from . import telemetry

    return int(telemetry.quota_ledger_snapshot().get("a6apiCount") or 0)


def _science_check(science, refresh, container_mode):
    from .capability_matrix import python_report

    python = python_report(science)
    version = python["version"] or "版本未确认"
    if science is None:
        py_detail = f"Python {version} ({python['path']})" if python["ok"] else "科研 Python 未通过检测，请检查解释器及版本（需 3.11 或更高）"
        return python, py_detail, *_probe_binary(("Rscript", "R"), refresh=refresh, container_mode=container_mode)
    py_detail = f"计算沙箱 · Python {version}" if python["ok"] else "计算沙箱 · Python 未通过检测"
    if science.get("capabilities", {}).get("Rscript"):
        version = science.get("rVersion")
        return python, py_detail, True, f"计算沙箱 · R {version} 就绪" if version else "计算沙箱 · R 就绪"
    return python, py_detail, False, "计算沙箱 · " + ("缺少 Rscript" if science["ok"] else science["detail"])


def doctor_check(library=None, *, refresh=False, runtime=None) -> dict:
    from .capability_matrix import inspect_services, science_capabilities

    a6_count = gateway_observations()
    catalog_status, admitted_count = _catalog_summary(library)

    container_mode, services = runtime if runtime is not None else diagnostic_runtime()
    if refresh and not container_mode:
        runtime_paths.invalidate_image_cache()
    reports = inspect_services(services)
    science = reports.get("science-runner")
    python, py_detail, r_ok, r_detail = _science_check(science, refresh, container_mode)
    if science is not None and not container_mode:
        py_detail += "（仅适用于已映射工程）"
        r_detail += "（仅适用于已映射工程）"
    if container_mode:
        docker_ok, docker_detail = True, "工作台已在容器内运行，Docker 引擎由宿主机管理"
    else:
        docker_ok, docker_detail = _probe_binary(("docker",), refresh=refresh, container_mode=False)

    checks = [
        {
            "id": "gateway",
            "label": "模型服务",
            "status": _model_status(catalog_status, admitted_count, a6_count),
            "detail": f"可用模型 {admitted_count} 项",
        },
        {
            "id": "python",
            "label": "Python 环境",
            "status": "ok" if python["ok"] else "error",
            "detail": py_detail,
            **({"sample":python["sample"]} if python["ok"] and python["sample"] else {}),
        },
        {
            "id": "r",
            "label": "R 环境",
            "status": "ok" if r_ok else "optional",
            "detail": r_detail,
        },
        {
            "id": "docker",
            "label": "Docker 工作台" if container_mode else "Docker 命令",
            "status": "ok" if docker_ok else "optional",
            "detail": docker_detail,
        },
        _compiler_check(refresh, container_mode, reports.get("typesetter") if container_mode else None),
    ]
    if services:
        checks.append(_sidecar_check(reports))
    return {
        "ok": python["ok"] and a6_count == 0 and admitted_count > 0 and catalog_status == "online",
        "safeMode": is_safe_mode(library),
        "scienceCapabilities": science_capabilities(python),
        "platform": sys.platform,
        "containerMode": container_mode,
        "osName": os.name,
        "a6apiCount": a6_count,
        "checks": checks,
    }
