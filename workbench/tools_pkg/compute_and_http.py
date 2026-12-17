"""Python/R/command/notebook runners and SSRF-safe public literature HTTP client."""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPHandler, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import uuid4
import xml.etree.ElementTree as ET

from workbench import program_checkpoint, program_environment, runtime_paths
from . import execution_receipt


def _run_science_container(ctx, root, cname, timeout_sec, *, code=None, argv=None, notebook=None, progress=None, image=None):
    from workbench import research_engine

    image = image or research_engine.role_image("science_notebook")
    process = _run_staged_docker_exec(
        root, cname, image,
        argv if argv is not None else ["python3", "-I", "-B", "-"],
        ctx.guard, timeout_sec if argv is None and not notebook else max(timeout_sec, 45), ctx=ctx, stdin_bytes=code,
        scoped_target_rel=notebook,
        **({"progress": progress} if progress else {}),
    )
    return dict(process=process, image=image)


def _project_execution(root, **kwargs):
    from workbench import container_rpc

    snaps = _guard_blind_placeholders(root)
    try:
        return container_rpc.try_project_sandbox_exec(root, **kwargs)
    finally:
        _restore_blind_placeholders(snaps)


def _run_checked_script(ctx, args, language, max_length, handler):
    root, _ = resolve_workspace_path(ctx.project_path, "", allow_root=True)
    code = args["code"]
    if not isinstance(code, str) or not code.strip() or len(code) > max_length:
        raise ValueError(f"{language} 脚本内容无效")
    if language == "Python":
        from functools import partial
        handler = partial(handler, packages=execution_receipt.python_packages(code))
    return program_checkpoint.run(ctx, root, language.lower(), args, handler)


def _tool_run_python(ctx, args):
    return _run_checked_script(ctx, args, "Python", 200000, _run_python_program)


def _host_python(exe, argv, root, guard, timeout, *, packages=(), **options):
    startup = execution_receipt.PythonStartup(packages, detailed=True)
    process = _run_guarded_process([exe, *argv], root, guard, timeout, python_startup=startup, **options)
    return dict(process=process, executable=exe, python_startup=startup)


def _run_python_program(ctx, root, args, progress, *, packages=()):
    from workbench import container_rpc

    code = args["code"]
    before_svgs = _snapshot_svgs(root)
    rpc_avail = container_rpc.can_use_project_sandbox(root, is_typeset=False)
    use_docker = True if ctx.sandbox_only else args.get("use_docker")
    if use_docker is None and rpc_avail:
        use_docker = True
    shim_dir = _ensure_capability_shim_dir()
    git_blind_docker = _blind_locks_require_docker(root)
    if _host_has_real_scancel(os.environ.get("PATH", ""), shim_dir):
        if not runtime_paths.find_tool("docker") and not rpc_avail:
            raise PermissionError(
                "检测到受调度主机环境，子进程工具强制要求无网络 Docker 容器沙箱隔离。"
            )
        use_docker = True
    elif git_blind_docker:
        if not runtime_paths.find_tool("docker") and not rpc_avail:
            raise PermissionError(
                "盲法保护锁拦截：当前工程存在未揭盲保留集，子进程执行强制要求无网络 Docker 容器沙箱隔离以隔离宿主盲法保险库与控制面。"
            )
        use_docker = True
    expected = getattr(ctx, "program_launcher_stamp", None)
    if expected and use_docker is True:
        raise PermissionError("执行环境已变化，请重新确认计算沙箱。")
    if getattr(ctx, "recompute_origin", None) is not None:
        from workbench.program_runtime import guarded_copy
        if use_docker:
            raise PermissionError("重算时执行环境发生变化，请重新预览。")
        if progress is None:
            raise PermissionError("副本重算需要已确认的程序断点。")
        code = guarded_copy(code, ctx.recompute_origin, inputs=progress.inputs,
                            outputs=getattr(ctx, "recompute_outputs", None), checkpoint_id=progress.name)
    code_bytes = code.encode("utf-8")
    started = time.monotonic()
    if use_docker is True and rpc_avail:
        timeout_sec = program_environment.checked(ctx, "python", args, "project_rpc")
        rpc = _project_execution(root, kind="python", code=code, timeout_sec=timeout_sec,
                                 **(ctx.program_watch.rpc_options() if getattr(ctx, "program_watch", None) else {}))
        execution = dict(rpc=rpc)
    elif use_docker is True:
        image = program_environment.selected_image("python")
        timeout_sec = program_environment.checked(ctx, "python", args, "staged_docker", image=image)
        execution = _run_science_container(ctx, root, f"sciauto-py-{uuid4().hex[:16]}",
                                           timeout_sec, code=code_bytes, progress=progress, image=image)
    else:
        # Keep the existing audit shim active while disabling CWD and user-site imports.
        exe = runtime_paths.execution_python()
        stamp = runtime_paths.python_launcher_stamp(exe)
        if expected and expected != stamp:
            raise PermissionError("科研 Python 已变化，请重新核对脚本及执行环境。")
        timeout_sec = program_environment.checked(ctx, "python", args, "host", launcher=stamp)
        execution = _host_python(
            exe, ["-B", "-s", "-P", "-"], root, ctx.guard, timeout_sec, stdin_bytes=code_bytes, packages=packages,
            **({"on_started": ctx.program_watch.started} if getattr(ctx, "program_watch", None) else {}),
        )
    result = execution_receipt.record(ctx, "python", started, code_bytes, **execution)
    result["runtime"]["timeoutSec"] = timeout_sec
    if result["transport"] == "host":
        result["runtime"]["launcherStamp"] = stamp
    return _with_figures(result, ctx, root, before_svgs)


def _with_figures(result, ctx, root, before_svgs):
    result["figures"] = [] if result.get("effectUnknown") else _collect_new_svgs(ctx, root, before_svgs)
    return result


def _tool_run_r(ctx, args):
    return _run_checked_script(ctx, args, "R", 500000, _run_r_program)


def _r_image():
    if DOCKER_R_IMAGE != runtime_paths.ROLE_DEFAULT_IMAGES["r_kernel"]:
        return DOCKER_R_IMAGE
    runtime = runtime_paths.resolve_container_runtime("r_kernel")
    image = runtime["image"]
    if runtime_paths.role_fallback_tags("r_kernel",runtime["cliSource"],runtime["imageSource"]):
        return runtime_paths.resolve_local_fallback_image("r_kernel", runtime["cli"], primary_image=image) or image
    return image


def _run_r_program(ctx, root, args, progress):
    code = args["code"]
    before_svgs = _snapshot_svgs(root)
    cname = f"sciauto-r-{uuid4().hex[:16]}"
    from workbench import container_rpc

    started = time.monotonic()
    if container_rpc.can_use_project_sandbox(root, is_typeset=False):
        timeout_sec = program_environment.checked(ctx, "r", args, "project_rpc")
        rpc = _project_execution(root, kind="r", code=code, timeout_sec=timeout_sec,
                                 **(ctx.program_watch.rpc_options() if getattr(ctx, "program_watch", None) else {}))
        execution = dict(rpc=rpc)
    else:
        r_image = program_environment.selected_image("r") if getattr(ctx, "program_execution", None) else _r_image()
        timeout_sec = program_environment.checked(ctx, "r", args, "staged_docker", image=r_image)
        argv = ["Rscript", "--no-restore-data", "--no-save"]
        options = dict(progress=progress, stdin_bytes=code.encode("utf-8")) if progress else {}
        process = _run_staged_docker_exec(
            root, cname, r_image, argv + (["-"] if progress else ["-e", code]), ctx.guard, timeout_sec,
            ctx=ctx, **options)
        execution = dict(process=process, image=r_image)
    result = execution_receipt.record(ctx, "r", started, code.encode("utf-8"), **execution)
    result["runtime"]["timeoutSec"] = timeout_sec
    return _with_figures(result, ctx, root, before_svgs)


def _tool_run_command(ctx, args):
    root, _ = resolve_workspace_path(ctx.project_path, "", allow_root=True)
    argv = args.get("argv")
    if not isinstance(argv, list) or not 1 <= len(argv) <= 256 or not all(isinstance(x, str) and x for x in argv):
        raise ValueError("命令参数列表无效")
    raw_cmd = argv[0].strip()
    if "/" in raw_cmd or "\\" in raw_cmd or ":" in raw_cmd or Path(raw_cmd).name != raw_cmd:
        raise PermissionError("禁止使用路径分隔符调用外部可执行文件")
    prog = Path(raw_cmd).stem.casefold()
    if prog not in ALLOWED_COMMANDS:
        raise PermissionError(f"命令 {raw_cmd} 不在受控科研白名单内")
    if prog == "git":
        from workbench import provenance

        if provenance.ProvenanceLedger(root).list_blind_locks():
            raise PermissionError("盲法保护锁拦截：存在未揭盲保留集期间禁止执行 git 命令")
    from workbench import container_rpc

    timeout_sec = int(args.get("timeout_sec") or 30)
    shim_dir = _ensure_capability_shim_dir()
    scheduler_isolation = _host_has_real_scancel(os.environ.get("PATH", ""), shim_dir)
    needs_git_blind_docker = _blind_locks_require_docker(root)
    is_typeset_cmd = prog in ("tectonic", "typst", "xelatex", "pdflatex", "lualatex", "latexmk", "bibtex", "biber")
    use_typeset_sidecar = is_typeset_cmd and container_rpc.can_use_project_sandbox(root, is_typeset=True)
    rpc_avail = prog != "git" and (use_typeset_sidecar or container_rpc.can_use_project_sandbox(root, is_typeset=False))

    started = time.monotonic()
    source = json.dumps(argv, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    language = {"python3": "python", "rscript": "r"}.get(prog, prog)
    if rpc_avail:
        rpc = _project_execution(root, kind="command", argv=[raw_cmd, *argv[1:]],
                                 timeout_sec=max(timeout_sec, 45), prefer_typesetter=use_typeset_sidecar)
        return execution_receipt.record(ctx, language, started, source, rpc=rpc)

    if ctx.sandbox_only or scheduler_isolation or needs_git_blind_docker:
        if not runtime_paths.find_tool("docker"):
            if ctx.sandbox_only:
                raise PermissionError("Sandbox-Auto requires the offline Docker executor")
            if scheduler_isolation:
                raise PermissionError(
                    "检测到受调度主机环境，子进程命令强制要求无网络 Docker 容器沙箱隔离。"
                )
            raise PermissionError(
                "盲法保护锁拦截：当前工程存在未揭盲保留集，子进程命令强制要求无网络 Docker 容器沙箱隔离以隔离宿主盲法保险库与控制面。"
            )
        cname = f"sciauto-cmd-{uuid4().hex[:16]}"
        command = "Rscript" if prog == "rscript" else prog
        execution = _run_science_container(ctx, root, cname, timeout_sec, argv=[command, *argv[1:]])
        return execution_receipt.record(ctx, language, started, source, **execution)

    if prog in ("python", "python3"):
        for flag in argv[1:]:
            if flag.startswith("-") and not flag.startswith("--") and any(ch in flag[1:] for ch in ("I", "E", "S")):
                raise PermissionError("禁止通过 -I/-E/-S 参数旁路 Python 运行时审计钩子")
        execution = _host_python(runtime_paths.execution_python(), argv[1:], root, ctx.guard, timeout_sec)
        return execution_receipt.record(ctx, language, started, source, **execution)
    exe = runtime_paths.find_tool(raw_cmd)
    if not exe:
        raise FileNotFoundError(f"本机环境未找到可执行命令: {raw_cmd}")
    process = _run_guarded_process([exe, *argv[1:]], root, ctx.guard, timeout_sec)
    return execution_receipt.record(ctx, language, started, source, process=process, executable=exe)


def _tool_notebook_cell(ctx, args):
    from workbench import hooks, provenance

    nb_path = str(args.get("notebook_path") or "").strip()
    if not nb_path or Path(nb_path).name.casefold() == ".ipynb" or Path(nb_path).stem in ("", "."):
        raise ValueError("请提供非空的合法 Notebook 文件路径")
    if not nb_path.casefold().endswith(".ipynb"):
        nb_path += ".ipynb"
    target, rel_posix = resolve_workspace_path(ctx.project_path, nb_path)
    root = Path(ctx.project_path).resolve()
    led_nb = provenance.ProvenanceLedger(root)
    if (
        hooks._is_raw_protected_rel(rel_posix, root)
        or hooks._is_control_plane_protected_rel(rel_posix, root)
        or hooks._is_host_exec_persistence_rel(rel_posix, root)
        or led_nb.is_blind_locked(rel_posix)
        or _is_blind_locked_nfc_nfd(rel_posix, led_nb.list_blind_locks())
        or (os.path.lexists(target) and os.lstat(target).st_nlink > 1)
    ):
        raise PermissionError(f"禁止读写受保护、盲法锁定或硬链接的 Notebook 路径: {rel_posix}")
    if target.is_file():
        nb = json.loads(target.read_text("utf-8"))
    else:
        nb = {
            "cells": [],
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
            "nbformat": 4,
            "nbformat_minor": 5,
        }
    md = (args.get("markdown") or "").strip()
    if md:
        nb["cells"].append({"cell_type": "markdown", "metadata": {}, "source": [line + "\n" for line in md.splitlines()]})
    from workbench import container_rpc

    code = args["code"]
    shim_dir = _ensure_capability_shim_dir()
    scheduler_isolation = _host_has_real_scancel(os.environ.get("PATH", ""), shim_dir)
    needs_git_blind_docker = _blind_locks_require_docker(root)
    rpc_nb_avail = container_rpc.can_use_project_sandbox(root, is_typeset=False)
    started = time.monotonic()
    if rpc_nb_avail:
        execution = dict(rpc=_project_execution(root, kind="python", code=code, timeout_sec=45))
    elif ctx.sandbox_only or scheduler_isolation or needs_git_blind_docker:
        if not runtime_paths.find_tool("docker"):
            if ctx.sandbox_only:
                raise PermissionError("Sandbox-Auto requires the offline Docker executor")
            if scheduler_isolation:
                raise PermissionError(
                    "检测到受调度主机环境，Notebook 单元执行强制要求无网络 Docker 容器沙箱隔离。"
                )
            raise PermissionError(
                "盲法保护锁拦截：当前工程存在未揭盲保留集，Notebook 单元执行强制要求无网络 Docker 容器沙箱隔离以隔离宿主盲法保险库与控制面。"
            )
        cname = f"sciauto-nb-{uuid4().hex[:16]}"
        execution = _run_science_container(
            ctx, root, cname, 45, code=code.encode("utf-8"), notebook=rel_posix,
        )
    else:
        # Use `-B -s -P -` (NEVER `-I`!) so `PYTHONPATH=<shim_dir>` PEP 578 runtime audit hook remains active!
        exe = runtime_paths.execution_python()
        execution = _host_python(
            exe, ["-B", "-s", "-P", "-"],
            root,
            ctx.guard,
            30,
            stdin_bytes=code.encode("utf-8"),
        )
    result = execution_receipt.record(ctx, "python", started, code.encode("utf-8"), **execution)
    if result.get("effectUnknown"):
        return result
    stdout, stderr = result["stdout"], result["stderr"]
    outputs = []
    if stdout:
        outputs.append({"name": "stdout", "output_type": "stream", "text": [stdout]})
    if stderr:
        outputs.append({"name": "stderr", "output_type": "stream", "text": [stderr]})
    exec_count = sum(1 for c in nb["cells"] if c.get("cell_type") == "code") + 1
    nb["cells"].append(
        {
            "cell_type": "code",
            "execution_count": exec_count,
            "metadata": {"sciauto": result["runtime"]},
            "outputs": outputs,
            "source": code.splitlines(keepends=True),
        }
    )
    # Re-verify target & ancestor reparse status AFTER child subprocess exits (`A5 P2-5`) and write atomically!
    _, _ = resolve_workspace_path(ctx.project_path, nb_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    _check_not_reparse(target.parent)
    if os.path.lexists(target):
        _check_not_reparse(target)
    serialized = json.dumps(nb, ensure_ascii=False, indent=2)
    nb_existed = target.is_file()
    before = target.read_bytes() if nb_existed else b""
    after = serialized.encode("utf-8")
    tmp_nb = target.with_name(f".sciauto-nb-{uuid4().hex[:8]}.tmp")
    try:
        tmp_nb.write_bytes(after)
        tmp_nb.replace(target)
    except BaseException:
        tmp_nb.unlink(missing_ok=True)
        raise
    _record_file_change(ctx, rel_posix, target, before, after, existed_before=nb_existed)
    ctx.notebooks[target.name] = serialized
    return {**result, "notebook": rel_posix, "cell": exec_count}


_BLOCKED_NETS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)
_FAKE_IP_NETS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("2001:2::/48"),
)


def _assert_public_http_url(url) -> tuple[object, str, int]:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise PermissionError("仅允许访问公开的 http/https 学术文献地址")
    host = parsed.hostname.strip().rstrip(".").lower()
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        literal_ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        literal_ip = None
    if literal_ip is not None:
        if not literal_ip.is_global or any(literal_ip in net for net in (*_BLOCKED_NETS, *_FAKE_IP_NETS)):
            raise PermissionError("禁止直接访问非公网、回环或保留 IP 地址")
        return parsed, str(literal_ip), port
    if "." not in host or host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home")):
        raise PermissionError("禁止访问本机或内网域名")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise URLError(f"无法解析学术域名: {host}") from exc
    if not infos:
        raise PermissionError("目标域名未返回有效公网地址")
    verified_ip: str | None = None
    fake_ip: str | None = None
    for info in infos:
        ip_str = info[4][0].split("%", 1)[0]
        ip_obj = ipaddress.ip_address(ip_str)
        if any(ip_obj in net for net in _FAKE_IP_NETS):
            if fake_ip is None:
                fake_ip = ip_str
            continue
        if (
            ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_unspecified
            or any(ip_obj in net for net in _BLOCKED_NETS)
            or not ip_obj.is_global
        ):
            raise PermissionError("禁止访问回环、内网或受保护的网络地址")
        if verified_ip is None:
            verified_ip = ip_str
    chosen_ip = verified_ip or fake_ip
    if chosen_ip is None:
        raise PermissionError("目标域名未返回可用的公网 IP 地址")
    return parsed, chosen_ip, port


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _build_pinned_opener(orig_host: str, pinned_ip: str, port: int):
    import http.client
    import ssl

    from sciauto import public_http as local_public_http

    def connect_socket(scheme, timeout, source_address):
        proxy = local_public_http.configured_proxy(orig_host, scheme)
        if proxy:
            return local_public_http.proxy_socket(proxy, pinned_ip, port, timeout)
        return socket.create_connection((pinned_ip, port), timeout, source_address)

    class _PinnedHTTPConn(http.client.HTTPConnection):
        def connect(self):
            self.sock = connect_socket("http", self.timeout, self.source_address)

    class _PinnedHTTPSConn(http.client.HTTPSConnection):
        def connect(self):
            raw_sock = connect_socket("https", self.timeout, self.source_address)
            ctx_ssl = getattr(self, "_context", None) or ssl.create_default_context()
            try:
                self.sock = ctx_ssl.wrap_socket(raw_sock, server_hostname=orig_host)
            except BaseException:
                raw_sock.close()
                raise

    class _PinnedHTTP(HTTPHandler):
        def http_open(self, req):
            return self.do_open(_PinnedHTTPConn, req)

    class _PinnedHTTPS(HTTPSHandler):
        def https_open(self, req):
            return self.do_open(_PinnedHTTPSConn, req)

    return build_opener(ProxyHandler({}), _PinnedHTTP(), _PinnedHTTPS(), _NoRedirectHandler())


def _http_get_text(url, timeout=15):
    cur_url = str(url or "").strip()
    for _hop in range(6):
        parsed, pinned_ip, port = _assert_public_http_url(cur_url)
        orig_host = parsed.hostname.strip().rstrip(".")
        req = Request(cur_url, headers={"User-Agent": "SCIAuto/1.0 scientific agent", "Accept-Encoding": "identity"})
        opener = _build_pinned_opener(orig_host, pinned_ip, port)
        try:
            with opener.open(req, timeout=timeout) as resp:
                return resp.read(3 * 1024 * 1024).decode("utf-8", errors="replace")
        except HTTPError as http_err:
            if http_err.code in (301, 302, 303, 307, 308):
                loc = http_err.headers.get("Location") if http_err.headers else None
                http_err.close()
                if not loc:
                    raise
                cur_url = urljoin(cur_url, loc)
                continue
            raise
    raise PermissionError("学术文献请求重定向层数超出安全上限")


def _http_get_json(url, timeout=15):
    return json.loads(_http_get_text(url, timeout=timeout))


def _search_arxiv(query, limit):
    url = "https://export.arxiv.org/api/query?" + urlencode({"search_query": f"all:{query}", "start": 0, "max_results": limit})
    xml_text = _http_get_text(url)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(xml_text)
    rows = []
    for entry in root.findall("a:entry", ns):
        raw_id = (entry.findtext("a:id", "", ns) or "").strip()
        arxiv_id = raw_id.rsplit("/abs/", 1)[-1]
        published = (entry.findtext("a:published", "", ns) or "")[:4]
        rows.append(
            {
                "source": "arXiv",
                "arxivId": arxiv_id,
                "doi": "",
                "title": " ".join((entry.findtext("a:title", "", ns) or "").split()),
                "authors": [a.findtext("a:name", "", ns) for a in entry.findall("a:author", ns) if a.findtext("a:name", "", ns)],
                "year": int(published) if published.isdigit() else None,
                "abstract": " ".join((entry.findtext("a:summary", "", ns) or "").split())[:900],
                "oaUrl": raw_id,
            }
        )
    return rows


def _tool_literature_search(ctx, args):
    query = (args.get("query") or "").strip()
    if not query or len(query) > 300:
        raise ValueError("请输入有效的文献检索词")
    # Office-hours privacy gate: private paths, hashes and unpublished precise numbers never leave the machine
    # in an external query. (Project names are not stripped: they often are the public research topic.)
    from workbench.memory_dreamer import sanitize_external_search_query

    gate = sanitize_external_search_query(query)
    if not gate["sanitizedQuery"]:
        raise ValueError("检索词只包含本地私有信息（路径、哈希或未发表的精确数值），请改用公开的主题词")
    original_query, query = query, gate["sanitizedQuery"]
    limit = max(1, min(int(args.get("max_results") or 6), 15))
    papers = []
    errors = []
    ctx.guard()
    try:
        cr = _http_get_json("https://api.crossref.org/works?" + urlencode({"query.bibliographic": query, "rows": limit}))
        for item in cr.get("message", {}).get("items", [])[:limit]:
            years = (item.get("published") or {}).get("date-parts") or [[]]
            papers.append(
                {
                    "source": "Crossref",
                    "doi": (item.get("DOI") or "").lower(),
                    "title": next(iter(item.get("title") or []), ""),
                    "authors": [" ".join(filter(None, (a.get("given"), a.get("family")))) for a in item.get("author", [])[:6]],
                    "year": next(iter(years[0]), None),
                }
            )
    except Exception as exc:
        errors.append(f"Crossref: {type(exc).__name__}")
    ctx.guard()
    try:
        oa = _http_get_json(
            "https://api.openalex.org/works?"
            + urlencode({"search": query, "per_page": limit, "select": "id,doi,display_name,authorships,publication_year,best_oa_location"})
        )
        for item in oa.get("results", [])[:limit]:
            papers.append(
                {
                    "source": "OpenAlex",
                    "doi": re.sub(r"^https?://(?:dx\.)?doi\.org/", "", str(item.get("doi") or ""), flags=re.I).lower(),
                    "title": item.get("display_name") or "",
                    "authors": [a["author"]["display_name"] for a in item.get("authorships", [])[:6] if a.get("author")],
                    "year": item.get("publication_year"),
                    "oaUrl": (item.get("best_oa_location") or {}).get("pdf_url") or (item.get("best_oa_location") or {}).get("landing_page_url"),
                }
            )
    except Exception as exc:
        errors.append(f"OpenAlex: {type(exc).__name__}")
    ctx.guard()
    try:
        epmc = _http_get_json(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
            + urlencode({"query": query, "format": "json", "resultType": "core", "pageSize": limit})
        )
        for item in epmc.get("resultList", {}).get("result", [])[:limit]:
            papers.append(
                {
                    "source": "EuropePMC",
                    "doi": (item.get("doi") or "").lower(),
                    "pmcid": item.get("pmcid") or "",
                    "title": item.get("title") or "",
                    "authors": [x.strip() for x in (item.get("authorString") or "").split(",") if x.strip()][:6],
                    "year": int(item["pubYear"]) if str(item.get("pubYear", "")).isdigit() else None,
                    "abstract": (item.get("abstractText") or "")[:900],
                }
            )
    except Exception as exc:
        errors.append(f"EuropePMC: {type(exc).__name__}")
    ctx.guard()
    try:
        papers.extend(_search_arxiv(query, limit))
    except Exception as exc:
        errors.append(f"arXiv: {type(exc).__name__}")
    return {"ok": bool(papers), "query": query, "count": len(papers), "papers": papers, "warnings": errors,
            "privacyGeneralized": gate["redacted"], **({"originalQueryLength": len(original_query)} if gate["redacted"] else {})}


def _extract_xml_paragraphs(xml_text, needle=""):
    if "<!ENTITY" in xml_text.upper():
        raise ValueError("不支持含外部实体定义的 XML")
    root = ET.fromstring(xml_text)
    paragraphs = []
    for sec in root.iter():
        if sec.tag.endswith("p"):
            txt = " ".join("".join(sec.itertext()).split())
            if len(txt) >= 30 and (not needle or needle.casefold() in txt.casefold()):
                paragraphs.append(txt[:900])
    return paragraphs[:20]


def _tool_literature_read(ctx, args):
    ident = (args.get("identifier") or "").strip()
    needle = (args.get("query") or "").strip()
    if not ident:
        raise ValueError("请提供文献标识符（DOI / PMCID / arXiv ID / OA URL / 工程 PDF 路径）")
    ctx.guard()
    if ctx.project_path and ident.lower().endswith(".pdf") and not ident.startswith(("http://", "https://")):
        return _tool_read_file(ctx, {"path": ident})
    if re.fullmatch(r"PMC\d+", ident, flags=re.I):
        pmcid = ident.upper()
        xml_text = _http_get_text(f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML")
        excerpts = _extract_xml_paragraphs(xml_text, needle)
        return {"ok": bool(excerpts), "identifier": pmcid, "source": "EuropePMC-XML", "excerpts": excerpts}
    if ident.lower().startswith("arxiv:") or re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", ident):
        aid = ident.split(":", 1)[-1]
        xml_text = _http_get_text("https://export.arxiv.org/api/query?" + urlencode({"id_list": aid}))
        excerpts = _extract_xml_paragraphs(xml_text, needle)
        if not excerpts:
            ns = {"a": "http://www.w3.org/2005/Atom"}
            summary = ET.fromstring(xml_text).findtext(".//a:summary", "", ns)
            if summary:
                excerpts = [" ".join(summary.split())]
        return {"ok": bool(excerpts), "identifier": f"arXiv:{aid}", "source": "arXiv", "excerpts": excerpts}
    if ident.startswith(("http://", "https://")):
        html_or_xml = _http_get_text(ident)
        if html_or_xml.lstrip().startswith("<") and "<article" in html_or_xml[:2000]:
            excerpts = _extract_xml_paragraphs(html_or_xml, needle)
        else:
            stripped = re.sub(r"(?is)<(script|style)\b.*?>.*?</\1>", " ", html_or_xml)
            plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", stripped)).strip()
            chunks = [plain[i : i + 700] for i in range(0, min(len(plain), 14000), 700) if plain[i : i + 700]]
            excerpts = [c for c in chunks if not needle or needle.casefold() in c.casefold()][:15]
        return {"ok": bool(excerpts), "identifier": ident, "source": "OpenAccess-Web", "excerpts": excerpts}
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", ident, flags=re.I).strip()
    epmc = _http_get_json(
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
        + urlencode({"query": f'DOI:"{doi}"', "format": "json", "resultType": "core", "pageSize": 1})
    )
    hit = next(iter(epmc.get("resultList", {}).get("result", [])), None)
    if hit and hit.get("pmcid"):
        try:
            xml_text = _http_get_text(f"https://www.ebi.ac.uk/europepmc/webservices/rest/{hit['pmcid']}/fullTextXML")
            excerpts = _extract_xml_paragraphs(xml_text, needle)
            if excerpts:
                return {"ok": True, "identifier": doi, "pmcid": hit["pmcid"], "source": "EuropePMC-XML", "excerpts": excerpts}
        except (OSError, URLError, ValueError, ET.ParseError):
            pass
    if hit and hit.get("abstractText"):
        return {"ok": True, "identifier": doi, "source": "EuropePMC-Abstract", "excerpts": [hit["abstractText"][:2500]]}
    oa = _http_get_json("https://api.openalex.org/works/https://doi.org/" + quote(doi, safe="/"))
    inv = oa.get("abstract_inverted_index") or {}
    words = sorted((pos, word) for word, positions in inv.items() for pos in positions)
    abstract = " ".join(w for _, w in words)
    return {"ok": bool(abstract), "identifier": doi, "title": oa.get("display_name", ""), "source": "OpenAlex", "excerpts": [abstract] if abstract else []}

