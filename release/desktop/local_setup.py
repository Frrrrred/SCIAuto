"""Cloud-independent local environment & Docker role setup engine for SCIAuto desktop."""
from __future__ import annotations

import argparse
import base64
import csv
from contextlib import ExitStack, contextmanager
import hashlib
import io
from http.client import HTTPConnection, HTTPException
import json
import os
import re
from pathlib import Path
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
import zipfile

CANONICAL_ROLES = ("workbench", "paper", "science", "typesetter")
ROLE_IMAGE_SUFFIX = {
    "workbench": "workbench",
    "paper": "paper-mcp",
    "science": "science-runner",
    "typesetter": "typesetter",
}
ROLE_DOCKERFILE = {
    "workbench": "docker-recipe/Dockerfile.workbench",
    "paper": "docker-recipe/Dockerfile.paper",
    "science": "docker-recipe/Dockerfile.science",
    "typesetter": "docker-recipe/Dockerfile.typesetter",
}
MIRROR_PROFILES = {
    "official": {
        "label": "官方默认源 (deb.debian.org + pypi.org)",
        "APT_MIRROR": "https://deb.debian.org",
        "PYPI_MIRROR": "https://pypi.org/simple",
    },
    "tuna": {
        "label": "清华大学 TUNA 开源镜像站",
        "APT_MIRROR": "https://mirrors.tuna.tsinghua.edu.cn",
        "PYPI_MIRROR": "https://pypi.tuna.tsinghua.edu.cn/simple",
    },
    "ustc": {
        "label": "中国科学技术大学 USTC 开源镜像站",
        "APT_MIRROR": "https://mirrors.ustc.edu.cn",
        "PYPI_MIRROR": "https://pypi.mirrors.ustc.edu.cn/simple",
    },
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def resolve_mirror_args(mirror: str) -> dict[str, str]:
    key = (mirror or "official").strip().lower()
    if key not in MIRROR_PROFILES:
        raise ValueError(f"Unsupported mirror profile: {mirror!r}. Choose from {sorted(MIRROR_PROFILES)}")
    entry = MIRROR_PROFILES[key]
    return {"APT_MIRROR": entry["APT_MIRROR"], "PYPI_MIRROR": entry["PYPI_MIRROR"]}


def normalize_roles(roles: list[str] | tuple[str, ...] | str | None) -> list[str]:
    if roles is None:
        raw = CANONICAL_ROLES
    elif isinstance(roles, str):
        raw = [part.strip().lower() for part in roles.split(",") if part.strip()]
    else:
        raw = [str(part).strip().lower() for part in roles if str(part).strip()]
    unknown = [r for r in raw if r not in CANONICAL_ROLES]
    if unknown:
        raise ValueError(f"Unknown SCIAuto role(s): {unknown}. Valid roles: {list(CANONICAL_ROLES)}")
    requested = set(raw) | {"workbench"}
    return [role for role in CANONICAL_ROLES if role in requested]


def local_image_tag(role: str, version: str = "1.0.0") -> str:
    if role not in ROLE_IMAGE_SUFFIX:
        raise ValueError(f"Unknown role: {role!r}")
    return f"local/sciauto-{ROLE_IMAGE_SUFFIX[role]}:{version}"


def ensure_local_renderer_dist() -> Path | None:
    """Only an explicit, prebuilt site can override the bundled desktop UI."""
    if os.environ.get("SCIAUTO_UI_MODE", "").strip().lower() == "open":
        return None
    explicit = os.environ.get("SCIAUTO_DIST_DIR", "").strip()
    if not explicit:
        return None
    path = Path(explicit).resolve()
    return path if (path / "index.html").is_file() else None


# Keep the check self-contained so local images need only the Python standard library.
_ROLE_ENDPOINTS = {
    "science": ("SCIAUTO_SCIENCE_RPC_URL", "8765"),
    "paper": ("SCIAUTO_PAPER_MCP_URL", "8766"),
    "typesetter": ("SCIAUTO_TYPESETTER_RPC_URL", "8767"),
}
_HEALTH_PROBE = (
    "import http.client,json,sys; "
    "c=http.client.HTTPConnection('127.0.0.1',int(sys.argv[1]),timeout=3); "
    "c.request('GET','/healthz'); r=c.getresponse(); h=json.load(r); "
    "sys.exit(0 if r.status==200 and h.get('ok') is True and h.get(sys.argv[2])==sys.argv[3] else 1)"
)


def _role_service(role: str, version: str, port: str) -> dict:
    image = local_image_tag(role, version)
    paper = role == "paper"
    identity = ["service", "sciauto-research-mcp"] if paper else ["role", role]
    service = {
        "image": image,
        "healthcheck": {
            "test": ["CMD", "python3", "-I", "-c", _HEALTH_PROBE, port, *identity],
            "interval": "20s", "timeout": "5s", "start_period": "15s", "retries": 3,
        },
        "environment": {"SCIAUTO_INTERNAL_RPC_SECRET_FILE": "/run/sciauto-ipc/rpc.secret"},
        "volumes": ["sciauto_ipc:/run/sciauto-ipc:ro"],
        "depends_on": {"sciauto-ipc-init": {"condition": "service_completed_successfully"}},
        "read_only": True,
        "tmpfs": ["/tmp:rw,nosuid,nodev,size=" + ("128m" if paper else "256m")],
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "restart": "unless-stopped",
    }
    if paper:
        service.update(
            command=["python3", "-B", "-m", "workbench.research_mcp_server", "--bind", "0.0.0.0", "--http-port", port],
            networks=["sciauto_egress", "sciauto_mcp_net"],
            extra_hosts=["host.docker.internal:host-gateway"],
        )
    else:
        service.update(
            working_dir="/workspace",
            command=["python3", "-B", "/app/docker/sandbox_runner.py", "--role", role, "--port", port, "--workspace", "/workspace"],
            networks=["sciauto_sandbox"],
            cap_add=["SETUID", "SETGID", "CHOWN", "FOWNER", "DAC_OVERRIDE"],
        )
        service["environment"]["SCIAUTO_ROLE_IMAGE"] = image
        service["volumes"].insert(0, "sciauto_projects:/workspace")
        if role == "science":
            service["volumes"].append("sciauto_packages:/var/lib/sciauto-packages")
    return service


_RENDERER_MOUNT = "/opt/sciauto-dist"


def _renderer_volume(dist: Path) -> str:
    return f"{dist.resolve().as_posix()}:{_RENDERER_MOUNT}:ro"


def _generated_compose(actual):
    """Recognize a prior generated template without following paths from the file."""
    services = actual["services"]
    web = services["sciauto-web"]
    roles = ["workbench", *(role for role in _ROLE_ENDPOINTS if "sciauto-" + ROLE_IMAGE_SUFFIX[role] in services)]
    version = web["image"].split(":", 1)[1]
    port = int(web["command"][3].split(":-", 1)[1].rstrip("}"))
    reference = generate_local_compose(roles, version=version, port=port)
    # Optional mounts may already be gone on disk. Only ignore SCIAuto's own bind targets.
    for key, target in (("SCIAUTO_DIST_DIR", _RENDERER_MOUNT), ("SCIAUTO_HOST_PAIR", "/run/sciauto-host-pair")):
        if web["environment"].get(key) == target:
            del web["environment"][key]
        web["volumes"] = [v for v in web["volumes"] if not v.endswith(f":{target}:ro")]
    return actual == reference


def _compose_matches(path, expected, profile):
    if not path.is_file():
        return False
    content = path.read_bytes()
    try:
        actual = json.loads(content)
        if actual == expected:
            return True
        if profile.get("composeSHA256") == hashlib.sha256(content).hexdigest() or _generated_compose(actual):
            return False
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        pass
    raise RuntimeError(f"Compose 文件包含自定义内容或已损坏，已保留原件。请先检查并备份 {path}")


def generate_local_compose(
    selected_roles: list[str] | tuple[str, ...] | str | None,
    *,
    version: str = "1.0.0",
    port: int = 56543,
    dist_dir: Path | str | None = None,
    host_pair_dir: Path | str | None = None,
) -> dict:
    """Generate a cloud-free Compose v2 configuration wired strictly to the user-selected local roles."""
    roles = normalize_roles(selected_roles)
    if not (1024 <= int(port) <= 65535):
        raise ValueError(f"Invalid workbench port: {port}")
    port_str = str(int(port))
    wb_image = local_image_tag("workbench", version)

    depends: dict[str, dict[str, str]] = {
        "sciauto-ipc-init": {"condition": "service_completed_successfully"}
    }

    services: dict[str, dict] = {
        "sciauto-ipc-init": {
            "image": wb_image,
            "command": [
                "python3",
                "-B",
                "-c",
                (
                    "import os, pathlib, secrets; p = pathlib.Path('/run/sciauto-ipc/rpc.secret'); "
                    "p.parent.mkdir(parents=True, exist_ok=True); os.chmod(p.parent, 0o700); "
                    "p.write_text(secrets.token_hex(32) + '\\n', encoding='utf-8') "
                    "if not p.is_file() or len(p.read_text(encoding='utf-8').strip()) < 32 else None; "
                    "os.chmod(p, 0o600)"
                ),
            ],
            "volumes": ["sciauto_ipc:/run/sciauto-ipc"],
            "networks": ["sciauto_sandbox"],
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "restart": "no",
        },
        "sciauto-web": {
            "image": wb_image,
            "command": [
                "sciauto-workbench",
                "--no-browser",
                "--port",
                f"${{SCIAUTO_WEB_PORT:-{port_str}}}",
                "--library",
                "/data/projects",
            ],
            "healthcheck": {
                "test": [
                    "CMD",
                    "python3",
                    "-c",
                    f"import socket; socket.create_connection(('127.0.0.1', ${{SCIAUTO_WEB_PORT:-{port_str}}}), 3).close()",
                ],
                # Use the engine's faster startup probes before settling into
                # the same steady-state cadence as the other services.
                "start_period": "20s", "interval": "20s", "timeout": "5s", "retries": 3,
            },
            "ports": [f"127.0.0.1:${{SCIAUTO_WEB_PORT:-{port_str}}}:${{SCIAUTO_WEB_PORT:-{port_str}}}"],
            "environment": {
                "SCIAUTO_CONTAINER_MODE": "1",
                "SCIAUTO_BIND_HOST": "0.0.0.0",
                "SCIAUTO_PROJECTS_ROOT": "/data/projects",
                "SCIAUTO_GATEWAY_URL": "${SCIAUTO_GATEWAY_URL:-}",
                "SCIAUTO_INTERNAL_RPC_SECRET_FILE": "/run/sciauto-ipc/rpc.secret",
            },
            "volumes": [
                "sciauto_projects:/data/projects",
                "sciauto_vault:/home/sciauto/.sciauto_blind_vault",
                "sciauto_credentials:/home/sciauto/.config/sciauto/credentials",
                "sciauto_ipc:/run/sciauto-ipc",
            ],
            "networks": ["sciauto_egress", "sciauto_sandbox", "sciauto_mcp_net"],
            "extra_hosts": ["host.docker.internal:host-gateway"],
            "depends_on": depends,
            "security_opt": ["no-new-privileges:true"],
            "restart": "unless-stopped",
        },
    }

    if dist_dir is not None:
        resolved_dist = Path(dist_dir).resolve()
        if (resolved_dist / "index.html").is_file():
            services["sciauto-web"]["environment"]["SCIAUTO_DIST_DIR"] = _RENDERER_MOUNT
            services["sciauto-web"]["volumes"].append(_renderer_volume(resolved_dist))

    if host_pair_dir is not None:
        resolved_pair = Path(host_pair_dir).resolve()
        if (resolved_pair / "pair.json").is_file() and (resolved_pair / "host.pem").is_file():
            services["sciauto-web"]["environment"]["SCIAUTO_HOST_PAIR"] = "/run/sciauto-host-pair"
            services["sciauto-web"]["volumes"].append(f"{resolved_pair.as_posix()}:/run/sciauto-host-pair:ro")

    for role, (key, rpc_port) in _ROLE_ENDPOINTS.items():
        name = "sciauto-" + ROLE_IMAGE_SUFFIX[role]
        services["sciauto-web"]["environment"][key] = f"http://{name}:{rpc_port}" if role in roles else ""
        if role in roles:
            depends[name] = {"condition": "service_healthy"}
            services[name] = _role_service(role, version, rpc_port)

    return {
        "services": services,
        "networks": {
            "sciauto_egress": {"driver": "bridge"},
            "sciauto_mcp_net": {"driver": "bridge", "internal": True},
            "sciauto_sandbox": {"driver": "bridge", "internal": True},
        },
        "volumes": {
            "sciauto_packages": {},
            "sciauto_projects": {"name": "${SCIAUTO_PROJECTS_VOLUME:-${COMPOSE_PROJECT_NAME}_sciauto_projects}"},
            "sciauto_vault": {"name": "${SCIAUTO_VAULT_VOLUME:-${COMPOSE_PROJECT_NAME}_sciauto_vault}"},
            "sciauto_credentials": {"name": "${SCIAUTO_CREDENTIALS_VOLUME:-${COMPOSE_PROJECT_NAME}_sciauto_credentials}"},
            "sciauto_ipc": {"name": "${SCIAUTO_IPC_VOLUME:-${COMPOSE_PROJECT_NAME}_sciauto_ipc}"},
        },
    }


def default_state_dir() -> Path:
    override = os.environ.get("SCIAUTO_DESKTOP_STATE")
    if override:
        return Path(override)
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
        return base / "SCIAuto" / "state"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/SCIAuto"
    xdg = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local/state"))
    return xdg / "sciauto-desktop"


def _desktop_data_dir(*, xdg_name: str, state_dir: Path | None = None) -> Path:
    if sys.platform == "darwin" and state_dir is not None:
        return state_dir
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local")) / "SCIAuto"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/SCIAuto"
    # Preserve both historical spellings on case-sensitive filesystems.
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share")) / xdg_name


def default_venv_dir(state_dir: Path | None = None) -> Path:
    if state_dir is not None and sys.platform != "darwin":
        return state_dir.parent / "venv"
    return _desktop_data_dir(xdg_name="sciauto", state_dir=state_dir) / "venv"


def default_projects_dir(state_dir: Path | None = None) -> Path:
    return _desktop_data_dir(xdg_name="SCIAuto", state_dir=state_dir) / "projects"


def discover_python_interpreters() -> list[dict[str, str]]:
    """Locate valid local Python >= 3.11 interpreters on the user's host."""
    candidates: list[Path] = []
    env_py = os.environ.get("SCIAUTO_PYTHON")
    if env_py:
        candidates.append(Path(env_py))
    candidates.append(Path(sys.executable))
    for cmd_name in ("python3", "python"):
        found = shutil.which(cmd_name)
        if found:
            candidates.append(Path(found))
    if os.name == "nt":
        local_py = Path(os.environ.get("LOCALAPPDATA") or "") / "Programs/Python"
        if local_py.is_dir():
            for sub in sorted(local_py.glob("Python31*/python.exe"), reverse=True):
                candidates.append(sub)
        for drive_envs in (Path.home() / "miniconda3", Path.home() / "anaconda3", Path.home() / ".conda" / "envs"):
            if drive_envs.is_dir():
                for sub in sorted(drive_envs.glob("*/python.exe")):
                    candidates.append(sub)
                if (drive_envs / "python.exe").is_file():
                    candidates.append(drive_envs / "python.exe")

    seen: set[str] = set()
    valid: list[dict[str, str]] = []
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for cand in candidates:
        try:
            resolved = str(cand.resolve())
        except OSError:
            continue
        norm = resolved.lower() if os.name == "nt" else resolved
        if norm in seen or not Path(resolved).is_file():
            continue
        seen.add(norm)
        try:
            proc = subprocess.run(
                [resolved, "-Ic", "import sys; assert sys.version_info >= (3, 11); print(f'{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}')"],
                capture_output=True,
                encoding="utf-8",
                timeout=6,
                creationflags=creationflags,
            )
            if proc.returncode == 0:
                valid.append({"path": resolved, "version": proc.stdout.strip()})
        except (OSError, subprocess.SubprocessError):
            continue
    return valid


def _bundled_mac_python(runtime_dir: Path | None) -> Path | None:
    if sys.platform != "darwin" or runtime_dir is None:
        return None
    python = runtime_dir.absolute() / "python/bin/python3"
    return python if python.is_file() else None


def _desktop_python(runtime_dir: Path | None) -> Path | None:
    # On a clean Mac, probing /usr/bin/python3 can prompt to install developer tools.
    bundled = _bundled_mac_python(runtime_dir)
    if bundled:
        return bundled
    candidates = discover_python_interpreters()
    return Path(candidates[0]["path"]) if candidates else None


def _venv_python_path(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _current_interpreter(python: Path) -> bool:
    # Two venv launchers can resolve to the same binary with different prefixes.
    return bool(sys.flags.isolated and Path(sys.executable) == python.absolute())


def _python_info(python: Path) -> dict:
    """Ask the interpreter itself, including when the selected executable is a venv launcher."""
    if _current_interpreter(python) and sys.version_info >= (3, 11):
        import sysconfig
        base = getattr(sys, "_base_executable", sys.executable)
        identity = [sys.implementation.name, list(sys.version_info[:3])]
        identity.extend(os.path.normcase(os.path.realpath(p)) for p in (base, sys.base_prefix))
        return dict(identity=identity, prefix=sys.prefix, purelib=sysconfig.get_path("purelib"),
                    scripts=sysconfig.get_path("scripts"))
    code = """
import json, os, sys, sysconfig
def canonical(path):
    return os.path.normcase(os.path.realpath(path))
print(json.dumps({
    "identity": [sys.implementation.name, sys.version_info[:3],
                 canonical(getattr(sys, "_base_executable", sys.executable)), canonical(sys.base_prefix)],
    "prefix": sys.prefix, "purelib": sysconfig.get_path("purelib"), "scripts": sysconfig.get_path("scripts"),
}))
"""
    raw = subprocess.check_output([str(python), "-IBc", code], timeout=10, encoding="utf-8",
                                  stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    info = json.loads(raw)
    if info["identity"][1][:2] < [3, 11]:
        raise ValueError("请选择 Python 3.11 或更高版本的解释器。")
    return info


def _matching_venv(root: Path, identity: list) -> tuple[Path, Path] | None:
    python = _venv_python_path(root)
    if not (root / "pyvenv.cfg").is_file() or not python.is_file():
        return None
    try:
        info = _python_info(python)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if info["identity"] != identity or Path(info["prefix"]).resolve() != root or Path(identity[3]) == root:
        return None
    purelib, scripts = Path(info["purelib"]).resolve(), Path(info["scripts"]).resolve()
    if root not in purelib.parents or root not in scripts.parents:
        return None
    return purelib, scripts


def _empty_venv_target(candidates: list[Path]) -> Path:
    for root in candidates:
        if not root.exists() or (root.is_dir() and not any(root.iterdir())):
            return root
    raise ValueError(f"现有目录与所选 Python 不匹配，已保留原文件。请指定空目录。目录为 {candidates[0]}")


def _prepare_venv(chosen: Path, state_dir: Path, venv_dir: Path | None) -> tuple[Path, Path, Path]:
    identity = _python_info(chosen)["identity"]
    # Keep the original default for first installs and compatible existing profiles.
    target = venv_dir or default_venv_dir(state_dir)
    candidates = [target.resolve()]
    if venv_dir is None:
        key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:16]
        candidates.append(target.with_name(f"venv-{key}").resolve())
    for root in candidates:
        paths = _matching_venv(root, identity)
        if paths:
            return root, *paths
    root = _empty_venv_target(candidates)
    if os.name == "nt" and _current_interpreter(chosen):
        import venv
        venv.EnvBuilder(with_pip=False).create(str(root))
    else:
        subprocess.run([str(chosen), "-IB", "-m", "venv", "--without-pip", str(root)],
                       check=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    paths = _matching_venv(root, identity)
    if not paths:
        raise RuntimeError(f"新建虚拟环境与所选 Python 不匹配或无法验证，未安装组件。目录为 {root}")
    return root, *paths


DESKTOP_TOOL_INDEX = "sciauto_desktop_tools.pth"


def desktop_tool_paths(pins):
    """Only the bundled, zip-importable PDF and timezone wheels belong on sys.path."""
    if not isinstance(pins, dict):
        raise ValueError(_CONFLICT)
    paths = {}
    for name, digest in pins.items():
        if not re.fullmatch(r"(pypdf|tzdata)-[a-zA-Z0-9_.+]+-(?:py2\.)?py3-none-any\.whl", name):
            raise ValueError(_CONFLICT)
        paths["release/desktop/tools/" + name] = digest
    return paths


def desktop_tool_index(paths):
    return "".join(path + "\n" for path in sorted(paths)).encode("ascii")


def _verify_desktop_tools(contents, pins):
    paths = desktop_tool_paths(pins)
    expected = desktop_tool_index(paths) if paths else None
    if contents.get(Path(DESKTOP_TOOL_INDEX)) != expected:
        raise ValueError(_CONFLICT)
    for name, digest in paths.items():
        data = contents.get(Path(name))
        if data is None or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(_CONFLICT)


def _wheel_files(wheel_path: Path, *, desktop_tools=None) -> dict[Path, bytes]:
    # Read each member once, including its CRC, before touching the installed packages.
    contents = {}
    with zipfile.ZipFile(wheel_path) as wheel:
        for entry in wheel.infolist():
            if entry.is_dir():
                continue
            rel = _package_member(entry.filename)
            if rel in contents:
                raise ValueError(f"Unsafe or duplicate path in wheel: {entry.filename}")
            contents[rel] = wheel.read(entry)
    if not contents:
        raise ValueError("Empty runtime wheel")
    _verify_desktop_tools(contents, {} if desktop_tools is None else desktop_tools)
    return contents


def _local_entry(path: Path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"安装目录包含重定向路径，未覆盖原文件。请检查 {path}")
    return info


def _restore_file(path, data, mode, *, written=None, identity=None):
    current = _local_entry(path)
    if identity is None:
        # A retired module may have been reinstated by a subsequent installer.
        if current is not None:
            return
    elif (current is None or not os.path.samestat(current, identity)
          or not stat.S_ISREG(current.st_mode) or path.read_bytes() != written):
        return
    if data is None:
        path.unlink()
    else:
        _write_if_changed(path, data)
        path.chmod(mode)


def _remove_new_directory(folder, identity):
    current = _local_entry(folder)
    if current and os.path.samestat(current, identity) and not any(folder.iterdir()):
        folder.rmdir()


_APP_ROOTS = ("sciauto", "workbench", "frontend", "docker", "release")
_LEGACY_INDEX = ".sciauto-owned-files.json"
_CONFLICT = "虚拟环境含不属于当前安装的文件或已修改的组件。请保留原环境并选择独立空目录。"


def _validate_member_part(part):
    if (part.endswith((" ", ".")) or re.search(r'[\x00-\x1f<>:"\\|?*]', part)
            or re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", part.split(".")[0], re.I)):
        raise ValueError(_CONFLICT)


def _package_member(name):
    rel = Path(name)
    if name == DESKTOP_TOOL_INDEX:
        return rel
    if rel.anchor or len(rel.parts) < 2 or rel.as_posix() != name:
        raise ValueError(_CONFLICT)
    for part in rel.parts:
        _validate_member_part(part)
    if rel.parts[0] not in _APP_ROOTS and not re.fullmatch(r"sciauto-[\w.+-]+\.dist-info", rel.parts[0]):
        raise ValueError(_CONFLICT)
    return rel


def _receipt_digest(value):
    if not re.fullmatch(r"sha256=[\w-]{43}",value,re.ASCII):
        raise ValueError(_CONFLICT)
    return base64.urlsafe_b64decode(value[7:]+"=").hex()


def _row_hash(raw, rel, record, value, size):
    if rel == record:
        if value or size:
            raise ValueError(_CONFLICT)
        return hashlib.sha256(raw).hexdigest()
    if not size.isascii() or not size.isdecimal():
        raise ValueError(_CONFLICT)
    return _receipt_digest(value)


def _record_entries(raw, record):
    entries = {}
    try:
        rows = csv.reader(io.StringIO(raw.decode("utf8")),strict=True)
        for name, value, size in rows:
            rel = _package_member(name)
            if rel in entries:
                raise ValueError(_CONFLICT)
            entries[rel] = _row_hash(raw, rel, record, value, size)
    except csv.Error as exc:
        raise ValueError(_CONFLICT) from exc
    if record not in entries:
        raise ValueError(_CONFLICT)
    return entries


def _record_path(files):
    records = [p for p in files if len(p.parts) == 2 and p.match("sciauto-*.dist-info/RECORD")]
    if len(records) > 1:
        raise ValueError(_CONFLICT)
    return records[0] if records else None


def _wheel_hashes(files):
    hashes = {p: hashlib.sha256(data).hexdigest() for p, data in files.items()}
    record = _record_path(files)
    if record and _record_entries(files[record], record) != hashes:
        raise ValueError(_CONFLICT)
    return hashes


def _single_file(path):
    info = _local_entry(path)
    if not info or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(_CONFLICT)
    return info


def _managed_files(purelib):
    roots = [purelib / name for name in _APP_ROOTS]
    roots.extend(purelib.glob("sciauto-*.dist-info"))
    existing = {}
    index = purelib / DESKTOP_TOOL_INDEX
    if _local_entry(index):
        existing[Path(DESKTOP_TOOL_INDEX)] = _single_file(index)

    def unreadable(error):
        raise error

    for root in roots:
        info = _local_entry(root)
        if info is None:
            continue
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(_CONFLICT)
        for parent, dirs, names in os.walk(root, onerror=unreadable):
            folder = Path(parent)
            for name in dirs:
                _local_entry(folder / name)
            for name in names:
                path = folder / name
                existing[path.relative_to(purelib)] = _single_file(path)
    return existing


def _prior_entries(purelib, existing):
    record = _record_path(existing)
    if record:
        return _record_entries((purelib / record).read_bytes(), record), True
    # Standalone legacy bundles without wheel metadata have a private ownership
    # index only after a successful deployment. Never infer ownership from a folder.
    index = purelib / _LEGACY_INDEX
    if _local_entry(index):
        _single_file(index)
        entries = json.loads(index.read_bytes())
        if not isinstance(entries, dict) or any(not re.fullmatch("[0-9a-f]{64}", str(v)) for v in entries.values()):
            raise ValueError(_CONFLICT)
        return {_package_member(name): value for name, value in entries.items()}, False
    return {}, False


def _file_unchanged(path, before):
    after = _single_file(path)
    if not os.path.samestat(before,after) or (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
        raise ValueError(_CONFLICT)


def _package_plan(purelib, hashes, *, expected=None):
    _local_entry(purelib)
    existing = _managed_files(purelib)
    prior, standard = _prior_entries(purelib, existing)
    if set(prior) != set(existing) or (expected is not None and prior != expected):
        raise ValueError(_CONFLICT)
    repairs = {}
    for rel, before in existing.items():
        digest = sha256_file(purelib / rel)
        if digest != prior[rel]:
            # Old standalone bundles also support same-content repair. Preserve
            # the user's bytes before repairing. Never repair across a change.
            if standard or hashes.get(rel) != prior[rel]:
                raise ValueError(_CONFLICT)
            repairs[rel] = digest
        _file_unchanged(purelib / rel, before)
    return existing, repairs


def _preserve_local_edits(purelib, repairs, existing, undo):
    for rel, digest in repairs.items():
        backup = purelib / (".sciauto-recovered-" + digest + ".bak")
        content = (purelib / rel).read_bytes()
        _file_unchanged(purelib / rel, existing[rel])
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError(_CONFLICT)
        if _local_entry(backup):
            _single_file(backup)
            if backup.read_bytes() != content:
                raise ValueError(_CONFLICT)
        else:
            _write_if_changed(backup, content, undo=undo, expected=None)
        print(f"旧版安装修复前已保留 {rel} 的本地修改至 {backup.name}", file=sys.stderr)


def _sync_package_files(purelib: Path, files: dict[Path, bytes], undo: ExitStack) -> None:
    hashes = _wheel_hashes(files)
    existing, repairs = _package_plan(purelib, hashes)
    _preserve_local_edits(purelib, repairs, existing, undo)
    _update_package_files(purelib, files, undo, existing)
    retired = existing.keys() - files.keys()
    for rel in retired:
        path = purelib / rel
        backup = path.read_bytes()
        _file_unchanged(path,existing[rel])
        path.unlink()
        undo.callback(_restore_file, path, backup, stat.S_IMODE(existing[rel].st_mode))
    if not _record_path(files):
        owners = {p.as_posix(): digest for p, digest in hashes.items()}
        _write_if_changed(purelib / _LEGACY_INDEX, json.dumps(owners, sort_keys=True).encode(), undo=undo)
    folders = {purelib / p for rel in retired for p in rel.parents if p.parts}
    for folder in sorted(folders, key=lambda path: -len(path.parts)):
        if not any(folder.iterdir()):
            folder.rmdir()
            undo.callback(folder.mkdir, exist_ok=True)


def _write_if_changed(target: Path, content: bytes, *, undo=None, expected=...) -> None:
    info = _local_entry(target)
    if expected is None and info is not None:
        raise ValueError(_CONFLICT)
    if expected is not ... and expected is not None:
        _file_unchanged(target, expected)
    if info is None:
        with ExitStack() as partial:
            with target.open("xb") as output:
                partial.callback(target.unlink, missing_ok=True)
                output.write(content)
                identity = os.fstat(output.fileno())
            partial.pop_all()
        if undo is not None:
            undo.callback(_restore_file, target, None, None, written=content, identity=identity)
        return
    before = target.read_bytes()
    if before == content:
        return
    identity = _replace_content(target, content, expected)
    if undo is not None:
        undo.callback(_restore_file, target, before, stat.S_IMODE(info.st_mode),
                      written=content, identity=identity)


def _replace_content(target, content, expected=...):
    stream = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
    try:
        with stream:
            stream.write(content)
            identity = os.fstat(stream.fileno())
        if expected is not ...:
            _file_unchanged(target, expected)
        os.replace(stream.name, target)
        return identity
    finally:
        Path(stream.name).unlink(missing_ok=True)


def _update_package_files(purelib, files, undo, existing):
    directories = {parent for rel in files for parent in rel.parents if parent.parts}
    for parent in sorted(directories, key=lambda p: len(p.parts)):
        folder = purelib / parent
        if not _local_entry(folder):
            folder.mkdir()
            undo.callback(_remove_new_directory, folder, folder.stat())
    for rel, content in files.items():
        _write_if_changed(purelib / rel, content, undo=undo, expected=existing.get(rel))


def _install_verified_pure_wheel_into_venv(venv_py: Path, wheel_path: Path, purelib: Path, scripts_dir: Path,
                                          *, rollback=None, desktop_tools=None) -> str | None:
    """Offline install a SHA-256-verified pure-Python wheel into a verified, isolated venv."""
    files = _wheel_files(wheel_path, desktop_tools=desktop_tools)
    _check_entry_points(venv_py, scripts_dir)
    purelib.mkdir(parents=True, exist_ok=True)
    scripts_dir.mkdir(parents=True, exist_ok=True)

    # Hold only changed bytes until wrappers and the selected profile are published.
    with ExitStack() as undo:
        _sync_package_files(purelib, files, undo)
        _write_entry_points(venv_py, scripts_dir, undo)
        pending = undo.pop_all()
        if rollback is not None:
            rollback.callback(pending.close)
    record = _record_path(files)
    return hashlib.sha256(files[record]).hexdigest() if record else None


def _entry_points(venv_py, scripts_dir):
    entry_points = {
        "sciauto-workbench": ("frontend.local_server", "main"),
        "sciauto-cli": ("workbench.bound_cli", "main"),
        "sciauto-research-mcp": ("workbench.research_mcp_server", "main"),
    }
    for cmd_name, (mod_name, fn_name) in entry_points.items():
        if os.name == "nt":
            wrapper = scripts_dir / f"{cmd_name}.cmd"
            script = f'@echo off\r\n"{venv_py}" -B -c "from {mod_name} import {fn_name}; raise SystemExit({fn_name}())" %*\r\n'
        else:
            wrapper = scripts_dir / cmd_name
            script = f'#!/bin/sh\nexec "{venv_py}" -B -c "from {mod_name} import {fn_name}; raise SystemExit({fn_name}())" "$@"\n'
        yield wrapper,script.encode()


def _check_entry_points(venv_py,scripts_dir):
    _local_entry(scripts_dir)
    # Older local layouts used bin/python even with a Windows command shim.
    candidates = {venv_py, scripts_dir.parent/"bin/python",scripts_dir.parent/"Scripts/python.exe"}
    managed = {(p,data) for py in candidates for p,data in _entry_points(py,scripts_dir)}
    for wrapper, script in _entry_points(venv_py,scripts_dir):
        if _local_entry(wrapper):
            _single_file(wrapper)
            if (wrapper,wrapper.read_bytes()) not in managed:
                raise ValueError(_CONFLICT)


def _write_entry_points(venv_py, scripts_dir, undo):
    _check_entry_points(venv_py,scripts_dir)
    for wrapper, script in _entry_points(venv_py,scripts_dir):
        _write_if_changed(wrapper, script, undo=undo)
        if os.name != "nt":
            wrapper.chmod(0o755)


def _saved_mode(profile: dict):
    """Older profiles omitted mode. Only infer it from unambiguous runtime fields."""
    if "mode" in profile:
        return profile["mode"]
    python = "venvPython" in profile or "basePython" in profile
    docker = "roles" in profile or "imagesBuilt" in profile or "composeFile" in profile
    if python != docker:
        return "local-python" if python else "local-docker"
    return None


def _configured_roles(profile: dict | None, roles=None) -> list[str]:
    """Default to all on a new host. Legacy Docker profiles originally shipped three roles."""
    if roles is None and profile and _saved_mode(profile) == "local-docker":
        roles = profile.get("roles") or ("workbench", "paper", "science")
    return normalize_roles(roles)


def _runtime_profile(path: Path, expected: str) -> dict:
    profile = _profile_snapshot(path)
    if not profile or _saved_mode(profile) != expected:
        raise RuntimeError("本地运行模式已更改或尚未配置，请重新打开工作台。")
    return profile


def _profile_snapshot(path: Path) -> dict | None:
    if not path.is_file():
        return None
    profile = json.loads(path.read_bytes())
    if not isinstance(profile, dict):
        raise RuntimeError("本地配置格式无效，请检查并备份原配置。")
    return profile


def _configured_profile(prior, mode, manifest, port, projects, **runtime):
    # Keep per-mode preferences without importing fields from a different runtime.
    settings = prior.copy() if prior and _saved_mode(prior) == mode else {}
    # Keep the isolated Python namespace even across a temporary switch to Docker.
    if prior and "pythonRecoveryRoot" in prior:
        settings["pythonRecoveryRoot"] = prior["pythonRecoveryRoot"]
    settings.update(schemaVersion=1, mode=mode, version=manifest["version"],
                    applicationCommit=manifest["applicationCommit"], wheelSHA256=manifest["wheelSHA256"],
                    port=int(port), projectsDir=str(projects), configuredAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    **runtime)
    return settings


def _check_python_owner(path, prior, rollback):
    current = _profile_snapshot(path)
    # A competing Python release may already own files shared by both wheels.
    if current and _saved_mode(current) == "local-python" and current.get("wheelSHA256") != (prior or {}).get("wheelSHA256"):
        rollback.pop_all()
    _require_same_profile(current, prior)


def _require_same_profile(current, previous):
    if current != previous:
        raise RuntimeError("启动期间配置已更改，请重新打开工作台。")


def _guard_reconfiguration(state_dir: Path, mode: str, port: int) -> dict | None:
    # Recheck after waiting for a concurrent launcher. Keep its stop target intact.
    if _live_record(state_dir / "local-server.json"):
        raise RuntimeError(_STOP_BEFORE_CHANGE)
    previous = _profile_snapshot(state_dir / "setup-profile.json")
    if previous is None or _saved_mode(previous) != "local-docker":
        return previous
    saved_port = int(previous.get("port") or 56543)
    if mode != "local-docker" or saved_port != port:
        ports = {saved_port, int(os.environ.get("SCIAUTO_WEB_PORT") or saved_port)}
        if any(_is_port_reachable(value) for value in ports):
            raise RuntimeError(_STOP_BEFORE_CHANGE)
    return previous


def _require_saved_python(python: Path) -> Path:
    if not python.is_file():
        raise FileNotFoundError(
            f"已保存的 Python 解释器不存在，已保留原配置。请恢复原文件或用 --python 显式指定解释器。路径为 {python}")
    return python


def _choose_base_python(runtime_dir, explicit, saved, custom):
    if explicit is not None:
        python = Path(explicit).absolute()
        if not python.is_file():
            raise FileNotFoundError(f"Specified Python interpreter not found: {python}")
        return python
    if saved.get("basePython"):
        return _require_saved_python(_profile_base_python(runtime_dir, saved, custom)).absolute()
    python = _desktop_python(runtime_dir)
    if python is None:
        raise RuntimeError("未检测到 Python 3.11 或更高版本解释器，请先安装 Python >= 3.11 或选择本地 Docker 模式。")
    return python


def _reuse_custom_venv(profile: dict, root: Path, chosen: Path) -> tuple[Path, Path, Path]:
    # An implicit retry may reuse a verified existing environment, never create one
    # in a saved path that no longer points to the configured interpreter.
    if (root.is_absolute() and root.resolve() == root
            and _venv_python_path(root) == Path(profile.get("venvPython") or "")):
        paths = _matching_venv(root, _python_info(chosen)["identity"])
        if paths:
            return root, *paths
    raise ValueError(f"无法验证已保存的自定义虚拟环境，已保留原配置。请恢复原环境或在 local_setup.py configure 中指定新的 --venv-dir。目录为 {root}")


def _prepare_configured_python(runtime, state, prior, base, venv_dir):
    prior = prior or {}
    saved = prior if _saved_mode(prior) == "local-python" else {}
    custom = _custom_venv(saved, state)
    chosen = _choose_base_python(runtime, base, saved, custom)
    if venv_dir is not None:
        return chosen, False, _prepare_venv(chosen, state, venv_dir)
    if custom and (base is None or chosen == Path(saved.get("basePython") or "")):
        return chosen, False, _reuse_custom_venv(saved, custom, chosen)
    if "pythonRecoveryRoot" in prior:
        venv_dir = _recovery_target(state, prior["pythonRecoveryRoot"], chosen)
    return chosen, venv_dir is None, _prepare_venv(chosen, state, venv_dir)


def _prepare_replacement(state, prior, base, venv_dir):
    # Run under the selected base interpreter, never a saved launcher from the conflicting environment.
    chosen = Path(sys.executable)
    if venv_dir is not None or (base and Path(base).absolute() != chosen):
        raise RuntimeError("恢复时请选择独立的基础 Python，使用自动创建的新目录。")
    port = int(prior.get("port", 56543))
    if not 1 <= port <= 65535:
        raise RuntimeError("原配置的端口无效，已保留原配置。")
    home = _fresh_recovery_directory(state, prior, chosen)
    target = _recovery_target(state, home.name, chosen)
    target.mkdir(mode=0o700)  # Never adopt a matching or empty directory supplied by another writer.
    identity = _local_entry(target)
    layout = _prepare_venv(chosen, state, target)
    fresh = _FreshVenv(target, identity, _venv_scaffold(target))
    return port, Path(prior["projectsDir"]), fresh, layout


def provision_local_python_env(
    *,
    runtime_dir: Path,
    state_dir: Path,
    venv_dir: Path | None = None,
    base_python: Path | None = None,
    port: int = 56543,
    projects_dir: Path | None = None,
    previous_profile: dict | None = None,
    recovery_id: str | None = None,
) -> dict:
    """Create/update an offline local Python venv from the bundled runtime wheel and save setup-profile.json."""
    prior = _guard_reconfiguration(state_dir, "local-python", port)
    if previous_profile is not None:
        _require_same_profile(prior, previous_profile)
    manifest = json.loads((runtime_dir / "components.json").read_text("utf-8"))
    recovering = _guard_python_upgrade(runtime_dir, state_dir, prior, manifest, recovery_id)
    wheel_name = manifest["wheel"]
    wheel_path = runtime_dir / wheel_name
    if not wheel_path.is_file():
        raise FileNotFoundError(f"Bundled runtime wheel missing: {wheel_path}")
    actual_sha = sha256_file(wheel_path)
    if actual_sha != manifest["wheelSHA256"]:
        raise ValueError(f"Bundled wheel SHA-256 mismatch for {wheel_name}")

    fresh = None
    if recovering:
        chosen_py, managed = Path(sys.executable), False
        port, target_projects, fresh, layout = _prepare_replacement(state_dir, prior, base_python, venv_dir)
    else:
        chosen_py, managed, layout = _prepare_configured_python(runtime_dir, state_dir, prior, base_python, venv_dir)
        target_projects = (projects_dir or default_projects_dir(state_dir)).resolve()
        target_projects.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    target_venv, purelib, scripts_dir = layout
    venv_py = _venv_python_path(target_venv)
    profile = _configured_profile(
        prior, "local-python", manifest, port, target_projects, basePython=str(chosen_py),
        managedVenv=managed, venvDir=str(target_venv), venvPython=str(venv_py),
    )
    path = state_dir / "setup-profile.json"
    expected_profile = _single_file(path) if recovering else ...
    with ExitStack() as rollback:
        record_hash = _install_verified_pure_wheel_into_venv(venv_py, wheel_path, purelib, scripts_dir,
                                                            rollback=rollback, desktop_tools=manifest.get("desktopTools"))
        profile.pop("installedRecordSHA256", None)
        if isinstance(record_hash, str):
            profile["installedRecordSHA256"] = record_hash
        if recovering:
            profile["pythonRecoveryRoot"] = fresh.root.parent.name
            profile["previousVenvDir"] = prior["venvDir"]
            _guard_python_upgrade(runtime_dir, state_dir, prior, manifest, recovery_id, profile)
        data = (json.dumps(profile, ensure_ascii=False, indent=2) + "\n").encode()
        _check_python_owner(path, prior, rollback)
        _write_if_changed(path, data, expected=expected_profile)
        rollback.pop_all()
    _publish_ownership(state_dir, fresh, profile)
    _complete_reinstall(state_dir, recovering)
    return profile


def _image_labels(base_cmd, tag):
    fmt = '{{index .Config.Labels "org.opencontainers.image.revision"}}|{{index .Config.Labels "io.sciauto.role-input"}}'
    proc = subprocess.run([*base_cmd, "image", "inspect", "--format", fmt, tag],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=10)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _role_input(manifest, role):
    digest = manifest.get("roles", {}).get(role, {}).get("inputSHA256", "")
    if digest and (len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)):
        raise ValueError(f"Invalid Docker input digest for {role}")
    return digest


def _docker_client(docker_bin, docker_host):
    return [docker_bin, "--host", docker_host] if docker_host else [docker_bin]


def _docker_build_plan(base_cmd, roles, profile, manifest):
    pending = []
    legacy_drift = docker_profile_needs_rebuild(profile, manifest)
    for role in roles:
        tag = local_image_tag(role, manifest["version"])
        revision, _, observed = _image_labels(base_cmd, tag).partition("|")
        expected = _role_input(manifest, role)
        if expected:
            stale = observed != expected
        else:
            stale = legacy_drift or not revision or revision != manifest["applicationCommit"]
        if stale:
            pending.append(role)
    return pending


def _backup_tag(base_cmd, tag, candidate):
    result = subprocess.run([*base_cmd, "image", "inspect", "--format", "{{.Id}}", tag],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=10)
    if result.returncode:
        if "no such image" in result.stderr.lower() or "no such object" in result.stderr.lower():
            return None
        result.check_returncode()
    backup = candidate + "-previous"
    subprocess.run([*base_cmd, "image", "tag", result.stdout.strip(), backup], stdout=sys.stderr, check=True)
    return backup


def _commit_docker_tags(base_cmd, staged, save):
    # Keep old images reachable even when the active tag was their last reference.
    backups, changed = {}, []
    try:
        for tag, candidate in staged.items():
            backups[tag] = _backup_tag(base_cmd, tag, candidate)
            subprocess.run([*base_cmd, "image", "tag", candidate, tag], stdout=sys.stderr, check=True)
            changed.append(tag)
        save()
    except BaseException:
        errors = []
        for tag in reversed(changed):
            backup = backups[tag]
            action = ["tag", backup, tag] if backup else ["rm", tag]
            try:
                subprocess.run([*base_cmd, "image", *action], stdout=sys.stderr, check=True)
            except (OSError, subprocess.SubprocessError):
                errors.append(backups.pop(tag) or tag)
        if errors:
            raise RuntimeError("Docker 未能完整恢复原镜像，请检查以下标签：" + ", ".join(errors))
        raise
    finally:
        saved = [backup for backup in backups.values() if backup]
        if saved:
            # The running container still references the old image. Remove only
            # our temporary names, never image IDs, active tags or parent layers.
            subprocess.run([*base_cmd, "image", "rm", "--no-prune", "--force", *saved], capture_output=True)


def _checked_artifact(runtime, relative, expected):
    path = runtime / relative
    if (not expected or not path.is_file() or path.is_symlink()
            or path.resolve() != runtime.resolve() / relative or sha256_file(path) != expected):
        raise ValueError(f"安装文件缺失或校验失败，请重新取得完整安装包。{relative}")
    return path


# This is a public release of the empty memory service, separate from the four
# application images. Pins belong in the installer, never in a downloaded index.
MEMORY_TAG = "local/sciautomemory:1.1.0-r1"
MEMORY_URL = ("https://github.com/Frrrrred/SCIAuto/releases/download/sciautomemory-v1.1.0-r1/"
              "SCIAutoMemory-1.1.0-r1-linux-amd64.tar.gz")
MEMORY_SIZE = 727231036
MEMORY_SHA256 = "f4031994cc09f74d5f66f80256194eef721580d30bd403a5202ef6d1fee0ba9e"
MEMORY_IMAGE_ID = "sha256:c78a03a77e5a0697e840a99c8940948357b4c909a09b5094ef05534cf06cefa6"
# Docker Engine may identify the same exported image by its config or OCI manifest.
MEMORY_ALTERNATE_IDS = ("sha256:404327a045632e53d38ee415f08f75ba6224c26f77032f6cebee6e346ac33430",)


class _ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc.lower() not in (
                "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"):
            raise ValueError("SCIAutoMemory 下载跳转到了未授权的地址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _memory_download(output):
    if shutil.disk_usage(tempfile.gettempdir()).free < MEMORY_SIZE + (512 << 20):
        raise ValueError("临时目录空间不足，请先腾出空间再下载 SCIAutoMemory。")
    digest = hashlib.sha256()
    remaining = MEMORY_SIZE
    try:
        with build_opener(_ReleaseRedirect()).open(MEMORY_URL, timeout=90) as reply:
            while chunk := reply.read(min(1 << 20, remaining + 1)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError("SCIAutoMemory 下载大小超出预期。")
                digest.update(chunk)
                output.write(chunk)
    except (OSError, HTTPException):
        raise ValueError("SCIAutoMemory 下载失败，请检查 GitHub 连接和临时空间后重试。") from None
    if remaining or digest.hexdigest() != MEMORY_SHA256:
        raise ValueError("SCIAutoMemory 下载不完整或 SHA-256 不匹配，已取消导入。")
    output.seek(0)


def _memory_engine(args):
    if not args.docker_host:
        raise ValueError("请指定本机 Docker 引擎。")
    manifest = json.loads((args.runtime / "components.json").read_bytes())
    if manifest["platform"] != "linux/amd64":
        raise ValueError("SCIAutoMemory 下载包仅支持 Linux x64 引擎，其他架构请在本地构建。")
    _checked_artifact(Path(__file__).resolve().parent, "environment_bundle.py", manifest["environmentBundleSHA256"])
    if __package__:
        from .environment_bundle import Docker
    else:
        # The packaged interpreter uses -I and does not include the script directory.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from environment_bundle import Docker
    return Docker(args.docker_bin, args.docker_host, "linux/amd64")


def _memory_present(engine, ids):
    current = engine.inspect(MEMORY_TAG)
    if current is None:
        return False
    if current.id not in ids or current.platform != "linux/amd64":
        raise ValueError("已有同名 SCIAutoMemory 镜像与发行版不符，已停止以保留原有镜像。")
    return True


def _memory_import(engine, ids):
    # The pinned archive was saved by ID without a tag. It cannot replace a
    # running installation's tag during load. Re-check before assigning our tag.
    with tempfile.TemporaryFile() as archive:
        _memory_download(archive)
        if _memory_present(engine, ids):
            return
        engine.load(lambda writer: shutil.copyfileobj(archive, writer, 1 << 20))
    for ident in ids:
        image = engine.inspect(ident)
        if image and image.id in ids and image.platform == "linux/amd64":
            if not _memory_present(engine, ids):
                engine.tag(image.id, MEMORY_TAG)
            if _memory_present(engine, ids):
                return
    raise ValueError("SCIAutoMemory 导入后未能核实镜像身份或平台。")


def _fetch_memory(args):
    ids = (MEMORY_IMAGE_ID, *MEMORY_ALTERNATE_IDS)
    if (MEMORY_SIZE <= 0 or not re.fullmatch("[a-f0-9]{64}", MEMORY_SHA256)
            or not all(re.fullmatch("sha256:[a-f0-9]{64}", ident) for ident in ids)):
        raise ValueError("本版安装包中缺少 SCIAutoMemory 的已验证发布信息。")
    engine = _memory_engine(args)
    if not _memory_present(engine, ids):
        _memory_import(engine, ids)
    return {"ok": True, "image": MEMORY_TAG}


def _build_input(runtime, manifest, role):
    if role == "hindsight":
        tag = manifest.get("hindsightImage", "")
        if not re.fullmatch(r"local/(?:sciautomemory:1\.1\.0-source|sciauto-hindsight:[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80})", tag):
            raise ValueError("缺少本地 SCIAutoMemory 镜像标识或标识无效。")
        digest = manifest.get("hindsightRecipeSHA256")
        return tag, _checked_artifact(runtime, "docker-recipe/Dockerfile.hindsight", digest), digest
    recipe = runtime / ROLE_DOCKERFILE[role]
    recipe_sha = manifest.get("roles", {}).get(role, {}).get("dockerfileSHA256")
    if recipe_sha and sha256_file(recipe) != recipe_sha:
        raise ValueError(f"Bundled Docker recipe verification failed for {role}")
    return (local_image_tag(role, manifest["version"]), recipe,
            _role_input(manifest, role) or manifest["wheelSHA256"])


def _build_docker_roles(runtime_dir, manifest, mirror_args, base_cmd, pending, save, *, clean=False):
    # Keep active tags untouched until all builds have succeeded, including the
    # last worker. Interrupted runs can safely reuse the builder's layer cache.
    staged = {}
    # Docker buildx can route a build to another machine even with a local --host.
    build_env = os.environ.copy()
    for name in ("BUILDX_BUILDER", "BUILDKIT_HOST"):
        build_env.pop(name, None)
    try:
        inputs = {role: _build_input(runtime_dir, manifest, role) for role in pending}
        for role, (tag, recipe, digest) in inputs.items():
            candidate = f"{tag}-build-{os.urandom(8).hex()}"
            subprocess.run([
                *base_cmd, "build", "--pull=false", *(["--no-cache"] if clean else []),
                "--label", f"io.sciauto.role-input={digest}",
                "--build-arg", f"APT_MIRROR={mirror_args['APT_MIRROR']}",
                "--build-arg", f"PYPI_MIRROR={mirror_args['PYPI_MIRROR']}",
                "--build-arg", f"SOURCE_COMMIT={manifest['applicationCommit']}",
                "--build-arg", f"VERSION={manifest['version']}",
                "-f", str(recipe), "-t", candidate, str(runtime_dir),
            ], cwd=str(runtime_dir), stdout=sys.stderr, check=True, env=build_env)
            staged[tag] = candidate
            if _image_labels(base_cmd, candidate).partition("|")[2] != digest:
                raise ValueError(f"Built Docker image verification failed for {role}")
        _commit_docker_tags(base_cmd, staged, save)
    finally:
        if staged:
            subprocess.run([*base_cmd, "image", "rm", *staged.values()], capture_output=True)


def _save_docker_config(compose_path, compose, profile_path, profile, *, prior=None):
    _require_same_profile(_profile_snapshot(profile_path), prior)
    content = (json.dumps(compose, ensure_ascii=False, indent=2) + "\n").encode()
    profile["composeSHA256"] = hashlib.sha256(content).hexdigest()
    # Generating the file does not apply mounts to a running container.
    profile["pendingCompose"] = True
    with ExitStack() as undo:
        _write_if_changed(compose_path, content, undo=undo)
        _require_same_profile(_profile_snapshot(profile_path), prior)
        _guard_docker_reinstall(profile_path.parent, prior)
        _write_if_changed(profile_path, (json.dumps(profile, ensure_ascii=False, indent=2) + "\n").encode())
        undo.pop_all()


def _verified_docker_manifest(runtime_dir):
    manifest = json.loads((runtime_dir / "components.json").read_text("utf-8"))
    wheel_path = runtime_dir / manifest["wheel"]
    if not wheel_path.is_file() or sha256_file(wheel_path) != manifest["wheelSHA256"]:
        raise ValueError("Bundled wheel verification failed before local Docker build")
    return manifest


def _docker_mounts(runtime_dir, state_dir, dist_dir=None):
    dist = dist_dir if dist_dir is not None else ensure_local_renderer_dist()
    return dist, ensure_host_pair_daemon(runtime_dir=runtime_dir, state_dir=state_dir)


def _requires_pair(profile):
    return bool(profile and (profile.get("hostPairDir") or profile.get("requireHostPair") is True))


def _checked_pair(folder, required):
    if folder and all((Path(folder) / f).is_file() for f in ("pair.json", "host.pem")):
        return folder
    if required:
        raise RuntimeError("宿主配对未就绪。请检查宿主 Python、OpenSSL 和配对目录权限后重试。")
    return None


def provision_local_docker_env(
    *,
    runtime_dir: Path,
    state_dir: Path,
    roles: list[str] | tuple[str, ...] | str | None = None,
    mirror: str = "official",
    port: int = 56543,
    projects_dir: Path | None = None,
    build_now: bool = True,
    build_from_source: bool = False,
    include_hindsight: bool = False,
    docker_bin: str = "docker",
    docker_host: str | None = None,
    dist_dir: Path | None = None,
    _upgrade: tuple[dict, list[str]] | None = None,
) -> dict:
    """Generate active local Compose config and optionally build selected local Docker role images on the user's host."""
    prior = _guard_reconfiguration(state_dir, "local-docker", port)
    _guard_docker_reinstall(state_dir, prior)
    if _upgrade is not None:
        _require_same_profile(prior, _upgrade[0])
    manifest = _verified_docker_manifest(runtime_dir)
    if include_hindsight and not build_from_source:
        raise ValueError("仅在从零构建时可同时构建 SCIAutoMemory。")
    if build_from_source and (not build_now or _upgrade or roles is not None):
        raise ValueError("从零构建将立即构建全部组件，不能同时指定组件或延迟构建。")
    norm_roles = list(CANONICAL_ROLES) if build_from_source else _configured_roles(prior, roles)
    mirror_args = resolve_mirror_args(mirror)
    version = manifest["version"]
    resolved_dist, host_pair_dir = _docker_mounts(runtime_dir, state_dir, dist_dir) if build_now else (dist_dir, None)
    host_pair_dir = _checked_pair(host_pair_dir, build_from_source or _requires_pair(prior))

    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    compose_obj = generate_local_compose(
        norm_roles,
        version=version,
        port=int(port),
        dist_dir=resolved_dist,
        host_pair_dir=host_pair_dir,
    )
    compose_path = state_dir / "compose.active.json"
    profile_path = state_dir / "setup-profile.json"
    profile = _configured_profile(
        prior, "local-docker", manifest, port, (projects_dir or default_projects_dir(state_dir)).resolve(),
        roles=norm_roles, mirror=(mirror or "official").strip().lower(), composeFile=str(compose_path),
        imagesBuilt=bool(build_now), imageTags={role: local_image_tag(role, version) for role in norm_roles},
        localDistDir=str(resolved_dist or ""), hostPairDir=str(host_pair_dir or ""),
    )

    def save():
        _compose_matches(compose_path, compose_obj, prior or {})
        _save_docker_config(compose_path, compose_obj, profile_path, profile, prior=prior)

    if build_now:
        base_cmd = _docker_client(docker_bin, docker_host)
        if build_from_source:
            profile["requireHostPair"] = True
            pending = norm_roles.copy()
            if include_hindsight:
                pending.append("hindsight")
                profile["hindsightImage"] = manifest.get("hindsightImage")
            _build_docker_roles(runtime_dir, manifest, mirror_args, base_cmd, pending, save, clean=True)
        else:
            pending = _upgrade[1] if _upgrade is not None else _docker_build_plan(base_cmd, norm_roles, prior, manifest)
            _build_docker_roles(runtime_dir, manifest, mirror_args, base_cmd, pending, save)
    else:
        save()
    return profile


def docker_profile_needs_rebuild(
    profile: dict | None,
    manifest: dict,
    image_revisions: dict[str, str] | None = None,
) -> bool:
    """Pure drift check: true when local-docker profile or local OCI image revision lags behind bundled components.json."""
    if not profile or not manifest:
        return True
    if not bool(profile.get("imagesBuilt")):
        return True
    for key in ("version", "applicationCommit", "wheelSHA256"):
        if manifest.get(key) and profile.get(key) != manifest[key]:
            return True
    if image_revisions is not None:
        exp_commit = manifest.get("applicationCommit")
        for role in _configured_roles(profile):
            obs_rev = str(image_revisions.get(role) or "").strip()
            if not obs_rev or (exp_commit and obs_rev != exp_commit):
                return True
    return False


def ensure_local_docker_ready(
    *,
    runtime_dir: Path,
    state_dir: Path,
    docker_bin: str = "docker",
    docker_host: str | None = None,
) -> dict:
    """Rebuild changed or missing Docker roles and refresh the saved configuration."""
    manifest = json.loads((runtime_dir / "components.json").read_text("utf-8"))
    profile_path = state_dir / "setup-profile.json"
    profile = _runtime_profile(profile_path, "local-docker")
    if _live_record(state_dir / "local-server.json"):
        raise RuntimeError(_STOP_BEFORE_CHANGE)
    roles = _configured_roles(profile)
    base_cmd = _docker_client(docker_bin, docker_host)
    pending = _docker_build_plan(base_cmd, roles, profile, manifest)
    report = {"rebuilt": bool(pending), "rebuiltRoles": pending,
              "reusedRoles": [role for role in roles if role not in pending]}
    compose_path = state_dir / "compose.active.json"
    if pending or not compose_path.is_file() or docker_profile_needs_rebuild(profile, manifest):
        updated = provision_local_docker_env(
            runtime_dir=runtime_dir, state_dir=state_dir, roles=roles,
            docker_bin=docker_bin, docker_host=docker_host, _upgrade=(profile, pending),
            **_docker_preferences(profile),
        )
        return {**report, "profile": updated}
    mounts = _refresh_docker_mounts(runtime_dir, state_dir, profile, manifest)
    return {**report, **mounts}


def _docker_preferences(profile):
    return dict(mirror=str(profile.get("mirror") or "official"), port=int(profile.get("port") or 56543),
                projects_dir=Path(profile["projectsDir"]) if profile.get("projectsDir") else None)


def _refresh_docker_mounts(runtime_dir, state_dir, profile, manifest):
    compose_path = state_dir / "compose.active.json"
    latest_dist, latest_pair = _docker_mounts(runtime_dir, state_dir)
    latest_pair = _checked_pair(latest_pair, _requires_pair(profile))
    mounts = dict(localDistDir=str(latest_dist or ""), hostPairDir=str(latest_pair or ""))
    unchanged = all(str(profile.get(name) or "") == target for name, target in mounts.items())
    compose = generate_local_compose(
        _configured_roles(profile), version=str(manifest.get("version") or "1.0.0"),
        port=int(profile.get("port") or 56543), dist_dir=latest_dist, host_pair_dir=latest_pair,
    )
    _require_same_profile(_profile_snapshot(state_dir / "setup-profile.json"), profile)
    if _compose_matches(compose_path, compose, profile) and unchanged:
        return {"profile": profile}
    updated = {**profile, **mounts}
    _save_docker_config(compose_path, compose, state_dir / "setup-profile.json", updated, prior=profile)
    return {"composeUpdated": True, "profile": updated}


_STOP_BEFORE_CHANGE = "本机工作台仍在运行。请等待任务完成，在托盘选择「停止服务并退出」，再打开新版本或更改配置。"
_UNKNOWN_PROCESS = "无法确认服务进程身份，未结束任何进程。请先退出旧版服务，必要时重启电脑后再试。"


@contextmanager
def _process_instance(pid: int):
    """Pin the Windows PID while inspecting/stopping it. A missing process has no timestamp."""
    if os.name != "nt":
        yield _unix_start(pid)
        return
    import ctypes as ct
    from ctypes import wintypes as wt

    api = ct.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.restype = wt.HANDLE
    api.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    handle = api.OpenProcess(0x00101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    if not handle:
        if ct.get_last_error() != 87:  # ERROR_INVALID_PARAMETER: PID no longer exists
            raise RuntimeError(_UNKNOWN_PROCESS)
        yield None
        return
    handle = wt.HANDLE(handle)
    try:
        if api.WaitForSingleObject(handle, 0) == 0:
            yield None
            return
        times = [ct.c_ulonglong() for _ in range(4)]
        if not api.GetProcessTimes(handle, *(ct.byref(t) for t in times)):
            raise RuntimeError(_UNKNOWN_PROCESS)
        yield str(times[0].value)
    finally:
        api.CloseHandle(handle)


def _unix_start(pid: int) -> str | None:
    if sys.platform.startswith("linux"):
        try:
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            return None if fields[0] == "Z" else boot + ":" + fields[19]
        except FileNotFoundError:
            return None
    result = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                            text=True, env={**os.environ, "LC_ALL": "C"}, timeout=3)
    if result.returncode not in (0, 1):
        raise RuntimeError(_UNKNOWN_PROCESS)
    return result.stdout.strip() or None


def _record_process(path: Path, pid: int, **fields) -> dict:
    with _process_instance(pid) as started:
        if not started:
            raise RuntimeError("服务进程已退出，请查看工作台日志。")
        info = dict(pid=pid, started=started, **fields)
        path.write_text(json.dumps(info, indent=2) + "\n", "utf8")
        return info


def _live_record(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        info = json.loads(path.read_text("utf8"))
        pid = info["pid"]
        if type(pid) is not int or not 0 < pid <= 0x7fffffff:
            raise ValueError
    except (KeyError, ValueError, TypeError) as error:
        raise RuntimeError(_UNKNOWN_PROCESS) from error
    with _process_instance(pid) as started:
        if started is None:
            return None
        if info.get("started") != started:
            raise RuntimeError(_UNKNOWN_PROCESS)
        return info


def _local_settings(profile: dict, port: int) -> dict:
    return dict(port=port, venvPython=profile["venvPython"], projectsDir=profile["projectsDir"],
                wheelSHA256=profile["wheelSHA256"])


def _running_url(info: dict, profile: dict, url_file: Path, *, probe=True) -> str:
    port = int(os.environ.get("SCIAUTO_WEB_PORT") or profile.get("port") or 56543)
    if any(info.get(key) != value for key, value in _local_settings(profile, port).items()):
        raise RuntimeError(_STOP_BEFORE_CHANGE)
    if url_file.is_file():
        url = url_file.read_text("utf8").strip()
        parsed = urlsplit(url)
        if (parsed.netloc == f"127.0.0.1:{port}" and parsed.scheme == "http" and parsed.fragment
                and (not probe or _is_port_reachable(port))):
            return url
    raise RuntimeError("本机工作台尚未就绪。请稍后再试，或在托盘选择「重启服务」。")


def _is_port_reachable(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=1.5):
            return True
    except OSError:
        return False


def _refresh_desktop_revision(runtime_dir, profile_path, profile, manifest):
    # Desktop-only releases share the verified Python wheel. Preserve the
    # environment and the original configuration date, including custom fields.
    update = {k: manifest[k] for k in ("applicationCommit", "version")
              if manifest.get(k) and manifest[k] != profile.get(k)}
    if not update:
        return
    if profile.get("basePython"):
        _require_saved_python(Path(profile["basePython"]))
    if sha256_file(runtime_dir / manifest["wheel"]) != profile["wheelSHA256"]:
        raise ValueError("内置组件校验失败，已保留原配置。请重新运行安装包。")
    _require_same_profile(_profile_snapshot(profile_path), profile)
    updated = dict(profile, **update)
    _write_if_changed(profile_path, (json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode())
    profile.update(update)


def _custom_venv(profile: dict, state_dir: Path) -> Path | None:
    if not profile.get("venvDir"):
        return None
    saved = Path(profile["venvDir"])
    managed = profile.get("managedVenv")
    if managed is None:
        managed = saved == default_venv_dir(state_dir).resolve()
    return None if managed else saved


def _profile_matches(profile: dict, manifest: dict, python: Path) -> bool:
    return (python == Path(profile.get("basePython") or "")
            and profile.get("wheelSHA256") == manifest.get("wheelSHA256")
            and Path(profile.get("venvPython", "")).is_file())


def _profile_base_python(runtime_dir, profile, custom):
    bundled = None if custom else _bundled_mac_python(runtime_dir)
    return bundled or Path(profile.get("basePython") or "")


def _python_profile(runtime_dir: Path, state_dir: Path, running: dict | None) -> dict:
    path = state_dir / "setup-profile.json"
    if not path.is_file():
        if running:
            raise RuntimeError(_STOP_BEFORE_CHANGE)
        return provision_local_python_env(runtime_dir=runtime_dir, state_dir=state_dir)

    profile = _runtime_profile(path, "local-python")
    manifest = json.loads((runtime_dir / "components.json").read_bytes())
    custom = _custom_venv(profile, state_dir)
    python = _profile_base_python(runtime_dir, profile, custom)
    if _profile_matches(profile, manifest, python):
        _guard_python_upgrade(runtime_dir, state_dir, profile, manifest)
        _refresh_desktop_revision(runtime_dir, path, profile, manifest)
        return profile
    if running:
        raise RuntimeError(_STOP_BEFORE_CHANGE)
    return provision_local_python_env(
        runtime_dir=runtime_dir, state_dir=state_dir, previous_profile=profile,
        port=int(profile.get("port", 56543)),
        projects_dir=Path(profile["projectsDir"]) if profile.get("projectsDir") else None,
    )


@contextmanager
def _local_service_lock(state_dir: Path, *, wait_seconds=45):
    """Serialize launcher and configuration operations for one desktop state directory."""
    if os.name == "nt":
        import msvcrt
    else:
        import fcntl
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state_dir / "local-server.lock").open("a+b") as handle:
        handle.seek(0)
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("本机工作台正在启动或停止，请稍后再试。") from None
                time.sleep(0.1)
        yield  # Closing the handle releases the lock, even if this launcher crashes.


def _recovery_runtime_matches(runtime_dir: Path, profile: dict) -> bool:
    manifest = json.loads((runtime_dir / "components.json").read_bytes())
    wheel = manifest["wheel"]
    return (Path(profile["venvPython"]).is_file() and Path(profile["projectsDir"]).is_dir()
            and profile["applicationCommit"] == manifest["applicationCommit"]
            and profile["wheelSHA256"] == manifest["wheelSHA256"]
            and Path(wheel).name == wheel and wheel.endswith(".whl")
            and sha256_file(runtime_dir / wheel) == profile["wheelSHA256"])


def _recovery_record_matches(state_dir: Path, profile: dict, record: dict, port: int) -> bool:
    return (profile["mode"] == "local-python" and bool(record["started"])
            and all(record[k] == v for k, v in _local_settings(profile, port).items())
            and _live_record(state_dir / "local-server.json") is None)


def recover_local_python_workbench(runtime_dir: Path, state_dir: Path,
                                   profile_hash: str, record_hash: str) -> str:
    """Restart only the exact, previously observed service. Never provision on a heartbeat."""
    try:
        profile_bytes = (state_dir / "setup-profile.json").read_bytes()
        record_bytes = (state_dir / "local-server.json").read_bytes()
        if (hashlib.sha256(profile_bytes).hexdigest() != profile_hash or
                hashlib.sha256(record_bytes).hexdigest() != record_hash):
            raise RuntimeError(_UNKNOWN_PROCESS)
        profile, record = json.loads(profile_bytes), json.loads(record_bytes)
        if _reinstall_request(state_dir, profile):
            raise RuntimeError("已请求新建 Python 环境。请点击“重新配置环境”继续。")
        port = int(os.environ.get("SCIAUTO_WEB_PORT") or profile["port"])
        if (not _recovery_record_matches(state_dir, profile, record, port)
                or not _recovery_runtime_matches(runtime_dir, profile)
                or _is_port_reachable(port)):
            raise RuntimeError(_UNKNOWN_PROCESS)
    except (KeyError, OSError, TypeError, ValueError) as error:
        raise RuntimeError(_UNKNOWN_PROCESS) from error
    (state_dir / "browser-url").unlink(missing_ok=True)
    return _launch_local_python_workbench(state_dir, profile, port, 15, retry_record=record_bytes)


def start_local_python_workbench(runtime_dir: Path, state_dir: Path, timeout_sec: int = 35) -> str:
    """Ensure local-python venv matches current runtime wheel, start background server if needed, and return bootstrap URL."""
    url_file = state_dir / "browser-url"
    pid_file = state_dir / "local-server.json"
    running = _live_record(pid_file)
    profile = _python_profile(runtime_dir, state_dir, running)

    if running:
        return _running_url(running, profile, url_file)
    port = int(os.environ.get("SCIAUTO_WEB_PORT") or profile.get("port") or 56543)
    stop_local_python_workbench(state_dir, only_if_inactive=True)
    Path(profile["projectsDir"]).mkdir(parents=True, exist_ok=True)
    return _launch_local_python_workbench(state_dir, profile, port, timeout_sec)


def _launch_local_python_workbench(state_dir: Path, profile: dict, port: int, timeout_sec: int,
                                   *, retry_record: bytes | None = None) -> str:
    url_file = state_dir / "browser-url"
    pid_file = state_dir / "local-server.json"
    venv_py = Path(profile["venvPython"])
    projects_dir = Path(profile["projectsDir"])
    log_path = state_dir / "workbench.log"

    env = dict(os.environ)
    env["SCIAUTO_BROWSER_URL_FILE"] = str(url_file)
    if os.name == "nt":
        helper = Path(__file__).resolve().with_name("SCIAutoAskPass.exe")
        env["SCIAUTO_WINDOWS_ASKPASS"] = str(helper)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    local_dist = ensure_local_renderer_dist()
    if local_dist is None:
        env["SCIAUTO_UI_MODE"] = "open"
        env.pop("SCIAUTO_DIST_DIR", None)
    else:
        env["SCIAUTO_DIST_DIR"] = str(local_dist)

    popen_kwargs: dict = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    else:
        popen_kwargs["start_new_session"] = True

    log_handle = log_path.open("ab")
    proc = subprocess.Popen(
        [
            str(venv_py),
            "-B",
            "-m",
            "frontend.local_server",
            "--no-browser",
            "--port",
            str(port),
            "--library",
            str(projects_dir),
        ],
        stdin=subprocess.DEVNULL,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        env=env,
        **popen_kwargs,
    )
    log_handle.close()
    _record_process(pid_file, proc.pid, **_local_settings(profile, port))
    launched = pid_file.read_bytes() if retry_record else None
    try:
        return _await_local_launch(proc, url_file, log_path, port, timeout_sec)
    except RuntimeError:
        # The new process exited before readiness. Keep the original ticket valid
        # for a bounded retry, but never recreate a stopped or replaced record.
        if retry_record and pid_file.is_file() and pid_file.read_bytes() == launched:
            pid_file.write_bytes(retry_record)
        raise


def _await_local_launch(proc, url_file: Path, log_path: Path, port: int, timeout_sec: int) -> str:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"本地工作台进程意外退出 (code={proc.returncode})，请查看日志: {log_path}")
        if url_file.is_file():
            candidate = url_file.read_text("utf-8").strip()
            parsed = urlsplit(candidate)
            if parsed.scheme == "http" and parsed.hostname == "127.0.0.1" and parsed.port == port and parsed.fragment:
                return candidate
        time.sleep(0.05)
    raise TimeoutError(f"本地工作台未在预期端口 {port} 就绪，请查看日志: {log_path}")


def _host_pair_runtime(runtime_dir: Path | None) -> tuple[Path, str | None] | None:
    """Return the import path and the identity of the installed bridge, if any."""
    if runtime_dir is None:
        repo_root = Path(__file__).resolve().parents[2]
        if (repo_root / "workbench" / "host_pair.py").is_file() and (repo_root / "sciauto" / "route_policy.py").is_file():
            return repo_root, None
        return None
    # The pure-Python host bridge can import directly from a verified wheel.
    # No renderer files need to be extracted or retained between upgrades.
    try:
        manifest = json.loads((runtime_dir / "components.json").read_bytes())
        name = manifest["wheel"]
        if not isinstance(name, str) or Path(name).name != name or not name.endswith(".whl"):
            return None
        wheel = runtime_dir / name
        digest = sha256_file(wheel)
        if digest != manifest["wheelSHA256"]:
            return None
        with zipfile.ZipFile(wheel) as package:
            required = {"workbench/__init__.py", "workbench/host_pair.py",
                        "sciauto/__init__.py", "sciauto/route_policy.py"}
            if not required.issubset(package.namelist()):
                return None
        return wheel.resolve(), digest
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile):
        return None


def _load_host_pair_runtime(runtime_dir: Path | None, expected: str | None):
    """Embedded Python ignores PYTHONPATH. Recheck the parent's wheel before importing."""
    runtime = _host_pair_runtime(runtime_dir)
    if runtime is None or runtime[1] != expected:
        raise RuntimeError("Host bridge runtime changed during startup")
    sys.path.insert(0, str(runtime[0]))


def renew_host_pair_lease_and_cert(
    srv,
    pair_dir: Path,
    *,
    lease_sec: int = 7 * 24 * 3600,
    now_ts: float | None = None,
) -> dict:
    """Extend HostPair lease and hot-rotate X.509 certificate when < CERT_RENEW_BEFORE_SEC remains."""
    from workbench import host_pair

    now = float(time.time() if now_ts is None else now_ts)
    cert_exp = float(getattr(srv, "cert_expires_at", 0) or 0)
    renew_threshold = int(getattr(host_pair, "CERT_RENEW_BEFORE_SEC", 7 * 86400))
    if cert_exp <= 0 or (cert_exp - now) < renew_threshold:
        rotated = host_pair.rotate_pair_certificate(srv, pair_dir, lease_seconds=lease_sec)
        return {"rotatedCert": True, **rotated}

    new_exp = int(now) + int(lease_sec)
    srv.expires = new_exp
    pfile = Path(pair_dir) / "pair.json"
    if pfile.is_file():
        doc = json.loads(pfile.read_text("utf-8"))
        host_pair.publish_grant(srv, Path(pair_dir), doc["sha256"])
    return {"rotatedCert": False, "expires": new_exp, "certExpiresAt": int(cert_exp)}


def _matching_bridge_port(hint: object) -> int:
    match hint:
        case {"program": str(program), "port": int(port), "rule": str(rule)} if len(hint) == 3:
            if (os.path.normcase(program) == os.path.normcase(sys.executable)
                    and re.fullmatch(r"[A-Z]:\\(?:[^\\:]+\\)*python\.exe", program, re.ASCII | re.I)
                    and 1024 <= port <= 65535 and re.fullmatch(r"SCIAuto\.Loopback\.v1\.[0-9a-f]{64}", rule)):
                return port
    return 0


def _bridge_preferred_port(pair_dir: Path) -> int:
    """Reuse only the confirmed Windows bridge port. Keep this hint outside the Docker mount."""
    if sys.platform != "win32" or pair_dir.name != "host-pair":
        return 0
    from sciauto.json_codec import strict_loads

    path = pair_dir.parent / "loopback-bridge.json"
    try:
        info = _local_entry(path)
        if not info or not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
            return 0
        return _matching_bridge_port(strict_loads(path.read_bytes()))
    except (OSError, ValueError):
        return 0


def run_host_pair_daemon_loop(pair_dir: Path) -> int:
    """Foreground daemon entrypoint serving TLS HostPair for local Docker desktop stacks."""
    import threading

    from workbench import host_pair, models, provider_hub

    ep = models.ensure_agy_gateway()
    hub = provider_hub.default_hub()
    lease_sec = 7 * 24 * 3600
    with host_pair.managed_pair_server(ep, pair_dir, provider_hub=hub, lease_seconds=lease_sec,
                                      preferred_port=_bridge_preferred_port(pair_dir),
                                      native_linux=sys.platform == "linux") as srv:
        stop_ev = threading.Event()

        def _renew_loop():
            while not stop_ev.wait(1800):
                try:
                    renew_host_pair_lease_and_cert(srv, pair_dir, lease_sec=lease_sec)
                except (OSError, ValueError, RuntimeError):
                    pass

        t = threading.Thread(target=_renew_loop, name="sciauto-host-pair-renew", daemon=True)
        t.start()
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            stop_ev.set()
    return 0


def _pair_python(runtime_dir: Path | None) -> Path | None:
    # Desktop already launched this helper with the selected interpreter.
    # A second search may run unrelated environments and override that choice.
    if sys.platform == "win32" and sys.version_info >= (3, 11):
        return Path(sys.executable)
    return _desktop_python(runtime_dir)


def _pair_mount_path(state: Path) -> Path:
    # Keep a private host-only parent around the Linux workbench grant.
    folder = state / "host-pair"
    if sys.platform == "linux":
        folder /= "client"
    if folder.resolve() != folder:
        raise PermissionError("宿主配对目录包含重定向")
    return folder


def _needs_bridge_port(expected: dict, port: int) -> bool:
    if sys.platform != "win32" or type(port) is not int or not 1 <= port <= 65535:
        return False
    return isinstance(expected, dict) and (type(expected.get("port")) is not int or expected["port"] != port)


def _publish_bridge_port(path: Path, expected: dict, port: int) -> None:
    """Record only the ready bridge port. The same Python process can also host a gateway."""
    if not _needs_bridge_port(expected, port):
        return
    try:
        with _process_instance(expected["pid"]) as started:
            if not started or started != expected["started"]:
                return
            if _local_entry(path) and json.loads(path.read_bytes()) == expected:
                _replace_content(path, (json.dumps(expected | {"port": port}, indent=2) + "\n").encode())
    except (OSError, ValueError, KeyError, RuntimeError):
        # Optional diagnostics must never cause a running bridge to be restarted.
        return


def ensure_host_pair_daemon(
    *,
    runtime_dir: Path | None = None,
    state_dir: Path | None = None,
    timeout_sec: float = 30.0 if os.name == "nt" else 15.0,
) -> Path | None:
    """Ensure a loopback TLS HostPair daemon is running on the host and return the mountable pair_dir."""
    resolved_state = (state_dir or default_state_dir()).resolve()
    resolved_state.mkdir(mode=0o700, parents=True, exist_ok=True)
    pair_dir = _pair_mount_path(resolved_state)
    pid_file = resolved_state / "host-pair-daemon.json"
    pair_json = pair_dir / "pair.json"
    host_pem = pair_dir / "host.pem"

    runtime = _host_pair_runtime(runtime_dir)
    if runtime is None:
        return None
    pkg_root, digest = runtime
    live = _live_record(pid_file)
    if live and live.get("wheelSHA256") == digest and pair_json.is_file() and host_pem.is_file():
        try:
            pair_cfg = json.loads(pair_json.read_text("utf-8"))
            p_port = int(pair_cfg.get("port") or 0)
            p_exp = int(pair_cfg.get("expires") or 0)
            if p_port > 0 and p_exp > time.time() + 600 and _is_port_reachable(p_port):
                _publish_bridge_port(pid_file, live, pair_cfg["port"])
                return pair_dir
        except (OSError, ValueError, KeyError):
            pass

    py_exe = _pair_python(runtime_dir)
    if py_exe is None:
        return None
    stop_host_pair_daemon(resolved_state)
    pair_json.unlink(missing_ok=True)

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("SCIAUTO_CONTAINER_MODE", None)

    popen_kwargs: dict = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    else:
        popen_kwargs["start_new_session"] = True

    log_path = resolved_state / "host-pair.log"
    log_handle = log_path.open("ab")
    try:
        proc = subprocess.Popen(
            [str(py_exe), "-I", "-B", str(Path(__file__).resolve()), "run-host-pair-daemon", "--pair-dir", str(pair_dir),
             *(["--runtime", str(pkg_root.parent), "--wheel-sha256", digest] if digest else [])],
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            env=env,
            **popen_kwargs,
        )
    except OSError:
        log_handle.close()
        return None
    log_handle.close()
    created = _record_process(pid_file, proc.pid, pairDir=str(pair_dir), wheelSHA256=digest)

    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return None
        if pair_json.is_file() and host_pem.is_file():
            try:
                cfg = json.loads(pair_json.read_text("utf-8"))
                p_port = int(cfg.get("port") or 0)
                if p_port > 0 and _is_port_reachable(p_port):
                    _publish_bridge_port(pid_file, created, cfg["port"])
                    return pair_dir
            except (OSError, ValueError):
                pass
        time.sleep(0.2)
    stop_host_pair_daemon(resolved_state)
    return None


def _stop_recorded_process(path: Path, *, only_if_inactive=False) -> None:
    info = _live_record(path)
    if info:
        if only_if_inactive:
            raise RuntimeError(_STOP_BEFORE_CHANGE)
        pid = info["pid"]
        with _process_instance(pid) as started:
            if started != info["started"]:
                raise RuntimeError(_UNKNOWN_PROCESS)
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.kill(pid, signal.SIGTERM)
        for _ in range(20):
            if not _live_record(path):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("服务仍在运行，请稍后重试。")
    path.unlink(missing_ok=True)


def stop_host_pair_daemon(state_dir: Path | None = None) -> None:
    _stop_recorded_process((state_dir or default_state_dir()).resolve() / "host-pair-daemon.json")


def stop_local_python_workbench(state_dir: Path, *, only_if_inactive=False) -> None:
    if not only_if_inactive and state_dir.is_dir():
        # A crash may have removed the PID file but left unconsumed recovery grants.
        marker = state_dir / "program-stop"
        _local_entry(marker)
        _replace_content(marker, os.urandom(32))
    _stop_recorded_process(state_dir / "local-server.json", only_if_inactive=only_if_inactive)
    (state_dir / "browser-url").unlink(missing_ok=True)


_UPDATE_UNKNOWN = "无法确认本机工作台完全空闲，请检查服务版本及运行状态，稍后重试。"
_UPDATE_BUSY = {
    "connections":"工作台仍有窗口连接或请求，请保存草稿并关闭其他窗口后重试。",
    "terminal":"仍有本机或 SSH 终端，请先保存工作并正常关闭终端。",
    "kernel":"仍有运行中的内核，请保存结果并关闭内核后重试。",
    "tasks":"仍有任务、待确认记录或后台操作，请在工作台核对后重试。",
    "devices":"仍有远程桌面、文稿设备或工具连接，请先断开后重试。",
}


def _update_reply(client):
    response = client.getresponse()
    length = response.length
    if response.status != 200 or type(length) is not int or not 1 <= length <= 4096:
        raise RuntimeError(_UPDATE_UNKNOWN)
    body = response.read(length)
    if len(body) != length:
        raise RuntimeError(_UPDATE_UNKNOWN)
    data = json.loads(body)
    if not isinstance(data,dict):
        raise RuntimeError(_UPDATE_UNKNOWN)
    return data


def _update_exchange(info, url, stop):
    """Check the public instance digest before authenticating on that same loopback socket."""
    token = urlsplit(url).fragment
    if (not re.fullmatch(r"[A-Za-z0-9_-]{43}",token)
            or url != f"http://127.0.0.1:{info['port']}/#{token}"):
        raise RuntimeError(_UPDATE_UNKNOWN)
    port = info["port"]
    client = HTTPConnection("127.0.0.1",port,timeout=6)
    try:
        client.request("GET","/local/instance")
        connection = client.sock
        expected = hashlib.sha256(token.encode("ascii")).hexdigest()
        if _update_reply(client)!={"instance":expected} or not connection or client.sock is not connection:
            raise RuntimeError(_UPDATE_UNKNOWN)
        client.auto_open = 0
        headers = {"Authorization":"Bearer "+token,"Origin":f"http://127.0.0.1:{port}",
                   "Content-Type":"application/json","Connection":"close"}
        expiry = os.environ.get("SCIAUTO_UPDATE_EXPIRY")
        if stop and expiry is not None and time.time() >= int(expiry):
            raise RuntimeError(_UPDATE_UNKNOWN)
        client.request("POST","/local/stop-for-update",body=json.dumps(dict(pid=info["pid"],stop=stop)),headers=headers)
        return _update_reply(client)
    except (OSError,HTTPException,ValueError,RecursionError):
        raise RuntimeError(_UPDATE_UNKNOWN) from None
    finally:
        client.close()


def _request_idle(info, url, stop):
    deadline = time.monotonic()+2
    for attempt in range(6):
        reply = _update_exchange(info,url,stop)
        if reply.get("pid")!=info["pid"] or type(reply.get("pid")) is not int:
            raise RuntimeError(_UNKNOWN_PROCESS)
        if reply == dict(pid=info["pid"], idle=True, closing=stop) and reply["idle"] is True and reply["closing"] is stop:
            return
        reason = reply.get("reason")
        # Only a definite refusal is retryable. Never resend an ambiguous shutdown.
        if (reply.get("idle") is False and reply.get("closing") is False
                and reason=="connections" and attempt<5 and time.monotonic()<deadline):
            time.sleep(.3)
            continue
        raise RuntimeError(_UPDATE_BUSY.get(reason,_UPDATE_UNKNOWN) if isinstance(reason,str) else _UPDATE_UNKNOWN)


def _await_update_exit(info, record, url_file):
    for _ in range(80):
        with _process_instance(info["pid"]) as started:
            if started is None:
                break
            if started != info["started"]:
                raise RuntimeError(_UNKNOWN_PROCESS)
        time.sleep(.1)
    else:
        raise RuntimeError("尚未确认工作台已退出，本次升级已暂停。")
    if _local_entry(url_file) or _is_port_reachable(info["port"]) or json.loads(record.read_bytes())!=info:
        raise RuntimeError(_UPDATE_UNKNOWN)


def _service_for_update(state_dir, *, stop):
    record, url_file = state_dir/"local-server.json", state_dir/"browser-url"
    profile_path = state_dir/"setup-profile.json"
    for path in (record,url_file,profile_path):
        entry = _local_entry(path)
        if entry and (not stat.S_ISREG(entry.st_mode) or entry.st_nlink!=1):
            raise RuntimeError(_UPDATE_UNKNOWN)
    profile = _profile_snapshot(profile_path)
    if not profile or _saved_mode(profile)!="local-python":
        raise RuntimeError(_UPDATE_UNKNOWN)
    port = int(os.environ.get("SCIAUTO_WEB_PORT") or profile.get("port") or 56543)
    if not 1<=port<=65535:
        raise RuntimeError(_UPDATE_UNKNOWN)
    info = _live_record(record)
    if not info:
        if _local_entry(url_file) or _is_port_reachable(port):
            raise RuntimeError(_UPDATE_UNKNOWN)
        return False
    if type(info.get("port")) is not int or not all(profile.get(k) for k in ("venvPython","projectsDir","wheelSHA256")):
        raise RuntimeError(_UPDATE_UNKNOWN)
    url = _running_url(info,profile,url_file,probe=False)
    with _process_instance(info["pid"]) as started:
        if started!=info["started"] or json.loads(record.read_bytes())!=info:
            raise RuntimeError(_UNKNOWN_PROCESS)
        _request_idle(info,url,stop)
    if stop:
        _await_update_exit(info,record,url_file)
    return True


def stop_for_update(state_dir: Path, *, stop: bool):
    """Called under _local_service_lock. Never call the forced stop path, even on timeout."""
    if type(stop) is not bool:
        raise RuntimeError(_UPDATE_UNKNOWN)
    running = _service_for_update(state_dir,stop=stop)
    if stop:
        stop_local_python_workbench(state_dir,only_if_inactive=True)
    return {"idle":True,"running":running and not stop}


def _validate_apply_target(args):
    if not (args.docker_host or "").startswith("unix:///"):
        raise ValueError("SCIAuto 需要本机 Docker 引擎。")
    if not hasattr(os,"getuid") or args.apply_project != f"sciauto-desktop-{os.getuid()}":
        raise ValueError("Docker 工程与当前用户不匹配。")


def _check_installation(args, profile, port):
    runtime = args.runtime.resolve()
    manifest = json.loads((runtime / "components.json").read_bytes())
    if "installationCheckSHA256" not in manifest:  # legacy bundles
        return
    script = _checked_artifact(runtime, "installation_check.py", manifest["installationCheckSHA256"])
    command = [sys.executable, "-I", "-B", str(script), "--project", args.apply_project,
               "--port", port, "--roles", ",".join(_configured_roles(profile)),
               "--docker-bin", args.docker_bin, "--docker-host", args.docker_host]
    if _requires_pair(profile):
        command.append("--require-pair")
    subprocess.run(command, stdout=sys.stderr, check=True, timeout=380)


def _apply_docker(args, state_dir, profile):
    """Caller holds the service lock through ensure, Compose and acknowledgement."""
    port = str(os.environ.get("SCIAUTO_WEB_PORT") or profile.get("port",56543))
    if not (port.isascii() and port.isdecimal() and not port.startswith("0") and 1024 <= int(port) <= 65535):
        raise ValueError("工作台端口无效。")
    path = state_dir / "setup-profile.json"
    compose = state_dir / "compose.active.json"
    _require_same_profile(_profile_snapshot(path), profile)
    digest = sha256_file(compose)
    command = [*_docker_client(args.docker_bin,args.docker_host), "compose", "--env-file", "/dev/null",
               "-f", str(compose), "-p", args.apply_project, "up", "-d", "--no-build", "--pull", "never"]
    subprocess.run(command, env=dict(os.environ,SCIAUTO_WEB_PORT=port), stdout=sys.stderr, check=True)
    if profile.get("pendingCompose") or getattr(args, "verify_installation", False):
        _check_installation(args, profile, port)
    if _runtime_profile(path,"local-docker") != profile or sha256_file(compose) != digest:
        raise RuntimeError("启动期间配置发生变化，请重新打开工作台。")
    if "pendingCompose" in profile:
        saved = dict(profile)
        saved.pop("pendingCompose")
        _write_if_changed(path, (json.dumps(saved, ensure_ascii=False, indent=2) + "\n").encode())
    return int(port)


def _configure_runtime(args, state_dir: Path):
    """Caller owns the service lock throughout selection, build and publication."""
    common = dict(runtime_dir=args.runtime.resolve(), state_dir=state_dir)
    docker = dict(docker_bin=args.docker_bin, docker_host=args.docker_host)
    if args.cmd == "ensure-docker":
        if args.apply_project is not None:
            _validate_apply_target(args)
        result = ensure_local_docker_ready(**common, **docker)
        if args.apply_project is not None:
            return _apply_docker(args, state_dir, result["profile"])
        return result
    if args.build_from_source or args.include_hindsight:
        if args.mode != "local-docker" or not args.build_from_source:
            raise ValueError("请在 Docker 模式选择从零构建后再添加 SCIAutoMemory。")
        prior = _profile_snapshot(state_dir / "setup-profile.json") or {}
        prefs = _docker_preferences(prior)
        endpoint = args.docker_host or os.environ.get("DOCKER_HOST")
        if not endpoint:
            endpoint = "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
        if (not args.docker_host and os.environ.get("DOCKER_CONTEXT")) or (
                endpoint and not endpoint.startswith(("unix:///", "npipe:////./pipe/"))):
            raise ValueError("请通过桌面启动器选择本机 Docker 引擎。")
        docker["docker_host"] = endpoint
        return provision_local_docker_env(
            **common, **docker, roles=args.roles, build_now=not args.defer_build,
            build_from_source=True, include_hindsight=args.include_hindsight,
            projects_dir=args.projects_dir or prefs["projects_dir"],
            port=prefs["port"] if args.port is None else args.port, mirror=args.mirror or prefs["mirror"])
    common.update(port=56543 if args.port is None else args.port, projects_dir=args.projects_dir)
    if args.mode == "local-python":
        if getattr(args, "recover_environment", None) is not None:
            common["recovery_id"] = args.recover_environment
        return provision_local_python_env(**common, venv_dir=args.venv_dir, base_python=args.python)
    return provision_local_docker_env(**common, **docker, roles=args.roles, mirror=args.mirror or "official",
                                      build_now=not args.defer_build)


def _launch_profile(state_dir: Path) -> str:
    """Return just the routing fields. Use the same legacy inference as the runtime."""
    profile = json.loads((state_dir / "setup-profile.json").read_bytes())
    mode = _saved_mode(profile) if isinstance(profile, dict) else None
    if mode not in ("local-python", "local-docker"):
        raise ValueError("无法识别本地运行模式。")
    port = str(profile.get("port", 56543))
    # Keep stop available even if the user needs to repair a bad port.
    return f"{mode}:{port if port.isascii() and port.isdecimal() else 'invalid'}"


def _run_preflight(args):
    """Use the exact bytes checked here. Do not import code from a target environment."""
    try:
        root = Path(__file__).resolve().parent
        if root != args.runtime.absolute():
            raise ValueError
        _single_file(root / "components.json")
        _single_file(root / "local_setup.py")
        manifest = json.loads((root / "components.json").read_bytes())
        helper = root / "upgrade_preflight.py"
        _single_file(helper)
        source = helper.read_bytes()
        if sha256_file(root / "local_setup.py") != manifest["localSetupSHA256"]:
            raise ValueError
        if hashlib.sha256(source).hexdigest() != manifest["upgradePreflightSHA256"]:
            raise ValueError
        namespace = {"__name__": "upgrade_preflight", "__file__": str(helper)}
        exec(compile(source, str(helper), "exec"), namespace)
        return namespace["inspect_upgrade"](sys.modules[__name__], args)
    except (KeyError, OSError, ImportError, SyntaxError, ValueError, TypeError, RecursionError):
        return {"ok": False, "blocked": True, "schemaVersion": 1, "checks": {},
                "blockers": ["preflight_integrity"], "candidate": None, "current": None}


class EnvironmentConflict(RuntimeError):
    def __init__(self, issue, recovery_id):
        self.reason = {
            "reinstall": "卸载时已选择在重装后新建独立的 Python 环境。",
            "layout": "原 Python 环境目录或配置缺失，或路径无法安全确认。",
            "launcher": "原环境的 Python 解释器或启动脚本缺失、异常或无法读取。",
            "components": "原环境的应用组件缺失、有额外文件或与安装记录不符。",
            "receipt": "原环境的组件安装记录缺失或与上次配置不符。",
        }[issue]
        self.recovery_id = recovery_id
        super().__init__(self.reason + "已保留原环境。请点击“重新配置环境”打开配置向导，在新目录重建 Python 环境。"
                         "（environment_conflict）")


def _recovery_paths(state, saved):
    old = Path(saved.get("venvDir") or "")
    if not old.is_absolute() or old.drive.startswith("\\\\") or ".." in old.parts:
        raise RuntimeError("无法确认原环境路径，已保留原配置。")
    for parent in (old, Path(saved["projectsDir"])):
        if state == parent or parent in state.parents:
            raise RuntimeError("新环境存储区与原目录重叠，请检查本机配置。")
    return old


def _fresh_recovery_directory(state, saved, python):
    old = _recovery_paths(state, saved)
    if any(path.is_relative_to(old) for path in (python, python.resolve(), Path(sys.prefix))):
        raise RuntimeError("请选择原环境之外的独立基础 Python。")
    return Path(tempfile.mkdtemp(prefix="python-recovered-", dir=state))


def _recovery_target(state, name, python):
    if not isinstance(name, str) or not re.fullmatch(r"python-recovered-[a-z0-9_]{8}", name):
        raise RuntimeError("原恢复目录记录无效，请检查本机配置。")
    home = state / name
    if not _local_entry(home) or not home.is_dir() or home.resolve() != home:
        raise RuntimeError("未找到原恢复目录，已保留原配置。")
    identity = _python_info(python)["identity"]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:16]
    target = home / ("venv-" + key)
    _local_entry(target)
    return target


class _FreshVenv(NamedTuple):
    root: Path
    identity: os.stat_result
    scaffold: dict


def _ownership_bytes(state, root, directories, files):
    body = dict(schemaVersion=1, kind="sciauto-recovered-python", state=str(state.absolute()),
                root=root.parent.name, venv=root.name, createdAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                directories=sorted(directories), files=sorted(files, key=lambda item: item["path"]))
    return (json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _owned_directory(path):
    info = _local_entry(path)
    if not info or not stat.S_ISDIR(info.st_mode):
        raise ValueError(_CONFLICT)
    return info


def _owned_file(root, rel):
    path = root / rel
    info = _single_file(path)
    digest = sha256_file(path)
    _file_unchanged(path, info)
    return dict(path=rel.as_posix(), size=info.st_size, sha256=digest)


def _fish_template_digest(root):
    # Some Windows builds include the common fish script. Only accept bytes
    # rendered by this interpreter's own venv template for this exact path.
    from types import SimpleNamespace
    import venv
    template = Path(venv.__file__).parent / "scripts/common/activate.fish"
    context = SimpleNamespace(env_dir=str(root), env_name=root.name, prompt=root.name,
                              bin_name="Scripts", env_exe=str(_venv_python_path(root)),
                              script_path=str(template))
    text = template.read_bytes().decode("utf-8")
    expected = venv.EnvBuilder(with_pip=False).replace_variables(text, context).encode("utf-8")
    return hashlib.sha256(expected).hexdigest()


def _venv_scaffold(root):
    # Only the standard Windows files from the just-created --without-pip venv.
    # Do not infer ownership from arbitrary files discovered by a recursive walk.
    names = ("python.exe", "pythonw.exe", "activate", "Activate.ps1", "activate.bat", "deactivate.bat")
    possible = [Path("pyvenv.cfg"), *(Path("Scripts") / name for name in names)]
    # Unlike EnvBuilder, the 3.13+ command-line venv also requests a Git ignore file.
    if sys.version_info >= (3, 13) and not _current_interpreter(Path(sys.executable)):
        possible.append(Path(".gitignore"))
    try:
        _owned_directory(root)
        _owned_directory(root / "Scripts")
        inventory = {rel: _owned_file(root, rel)["sha256"] for rel in possible if _local_entry(root / rel)}
        fish = Path("Scripts/activate.fish")
        if _local_entry(root / fish):
            inventory[fish] = _fish_template_digest(root)
            if _owned_file(root, fish)["sha256"] != inventory[fish]:
                return {}
        return inventory
    except (ValueError, OSError, AttributeError, ImportError, TypeError):
        return {}


def _published_venv_files(fresh, profile):
    root = fresh.root
    if root != Path(profile["venvDir"]) or not os.path.samestat(_owned_directory(root), fresh.identity):
        raise ValueError(_CONFLICT)
    if list(root.parent.iterdir()) != [root]:
        raise ValueError(_CONFLICT)
    _owned_directory(root / "Lib")
    packages = Path("Lib/site-packages")
    library = root / packages
    _owned_directory(library)
    record = _record_path(Path(p.name) / "RECORD" for p in library.iterdir())
    if not record:
        raise ValueError(_CONFLICT)
    _owned_directory(library / record.parent)
    _single_file(library / record)
    raw = (library / record).read_bytes()
    if hashlib.sha256(raw).hexdigest() != profile["installedRecordSHA256"]:
        raise ValueError(_CONFLICT)
    expected = dict(fresh.scaffold)
    expected.update({packages / rel: digest for rel, digest in _record_entries(raw, record).items()})
    for path, data in _entry_points(_venv_python_path(root), root / "Scripts"):
        expected[path.relative_to(root)] = hashlib.sha256(data).hexdigest()
    return expected


def _ownership_inventory(root, expected):
    dirs = {Path("Include")} | {parent for rel in expected for parent in rel.parents if parent.parts}
    entries = set()
    for rel in (Path(), *sorted(dirs)):
        folder = root / rel
        _owned_directory(folder)
        entries.update(p.relative_to(root).as_posix() for p in folder.iterdir())
    if entries != {rel.as_posix() for rel in dirs.union(expected)}:
        raise ValueError(_CONFLICT)
    files = []
    for rel, digest in expected.items():
        row = _owned_file(root, rel)
        if row["sha256"] != digest:
            raise ValueError(_CONFLICT)
        files.append(row)
    return [rel.as_posix() for rel in dirs], files


def _ownership_location(state, root):
    if (not state.is_absolute() or state.drive.startswith("\\\\") or ".." in state.parts
            or root.parent.parent != state or not re.fullmatch(r"venv-[a-f0-9]{16}", root.name)
            or not re.fullmatch(r"python-recovered-[a-z0-9_]{8}", root.parent.name)):
        raise ValueError(_CONFLICT)
    for parent in reversed(root.parents):
        _owned_directory(parent)


def _publish_ownership(state, fresh, profile):
    """Optional uninstall metadata. Never modify or bless an older environment."""
    if not fresh or not fresh.scaffold:
        return
    try:
        _ownership_location(state, fresh.root)
        expected = _published_venv_files(fresh, profile)
        raw = _ownership_bytes(state, fresh.root, *_ownership_inventory(fresh.root, expected))
        if len(raw) > 4 * 1024**2:
            return
        index = state / "python-ownership"
        if _local_entry(index) is None:
            index.mkdir(mode=0o700)
        _owned_directory(index)
        _write_if_changed(index / (fresh.root.parent.name + ".json"), raw, expected=None)
    except (OSError, ValueError, KeyError, TypeError):
        # Missing or unverifiable receipts make the directory ineligible for removal.
        return


_RELEASE_KEYS = ("version", "applicationCommit", "wheelSHA256")


def _is_python_upgrade(prior, manifest):
    return (os.name == "nt" and prior and _saved_mode(prior) == "local-python"
            and "upgradePreflightSHA256" in manifest
            and any(prior.get(key) != manifest.get(key) for key in _RELEASE_KEYS))


_REINSTALL_FILE = "reinstall-python.json"


class _ReinstallRequest(NamedTuple):
    stamp: os.stat_result
    binding: tuple


class _RecoveryApproval(NamedTuple):
    request: _ReinstallRequest | None


def _request_fields(pairs):
    fields = dict(pairs)
    if len(pairs) != 2 or set(fields) != {"schemaVersion", "profileSHA256"}:
        raise ValueError
    version = fields["schemaVersion"]
    if type(version) is not int or version != 1:
        raise ValueError
    return fields


def _read_reinstall(path, profile):
    stamp = _single_file(path)
    if stamp.st_size > 2048:
        raise ValueError
    data = path.read_bytes()
    fields = json.loads(data.decode("utf-8"), object_pairs_hook=_request_fields)
    before = _single_file(profile)
    if not isinstance(fields, dict) or fields["profileSHA256"] != sha256_file(profile):
        raise ValueError
    _file_unchanged(profile, before)
    _file_unchanged(path, stamp)
    # Recreating an identical request or replacing the profile invalidates an open prompt.
    binding = (hashlib.sha256(data).hexdigest(), stamp.st_dev, stamp.st_ino, stamp.st_mtime_ns,
               before.st_dev, before.st_ino, before.st_mtime_ns)
    return _ReinstallRequest(stamp, binding)


def _reinstall_request(state, prior):
    path = state / _REINSTALL_FILE
    try:
        if os.name != "nt" or _local_entry(path) is None:
            return None
        if not prior or _saved_mode(prior) != "local-python":
            raise ValueError
        return _read_reinstall(path, state / "setup-profile.json")
    except (OSError, ValueError, RecursionError) as exc:
        raise RuntimeError("重装请求无效或已过期，已保留原配置。请核对后移出 reinstall-python.json 再试。") from exc


def _guard_docker_reinstall(state, prior):
    if _reinstall_request(state, prior):
        raise RuntimeError("已保留原配置。请先在本机 Python 模式中确认重建，或核对后移出 reinstall-python.json，再切换 Docker。")


def _complete_reinstall(state, approval):
    if not approval or not approval.request:
        return
    path = state / _REINSTALL_FILE
    try:
        _file_unchanged(path, approval.request.stamp)
        path.unlink()
    except (OSError, ValueError) as exc:
        raise RuntimeError("新环境已切换，重装请求未能清除。请核对后移出 reinstall-python.json 再试。") from exc


def _upgrade_issue(runtime_dir, state_dir, prior, manifest, replacement, reinstall=False):
    args = argparse.Namespace(runtime=runtime_dir, state=state_dir, current_runtime=None,
                              projects_dir=None, replacement=replacement, reinstall=reinstall)
    report = _run_preflight(args)
    space = (report["checks"].get("recoveryDisk") or {}).get("sufficient") is True
    isolated = report["blockers"] == ["environment_conflict"] and space
    if not report["ok"] and not isolated:
        reasons = ", ".join(report["blockers"])
        raise RuntimeError(f"本地升级预检未通过（{reasons}）。请保留原环境，关闭实例并核查任务、安装包和磁盘空间。")
    if reinstall and not space:
        raise RuntimeError("无法确认新环境的磁盘空间，请检查安装包和磁盘。")
    if report["candidate"] != {key: manifest.get(key) for key in _RELEASE_KEYS}:
        raise RuntimeError("预检期间安装包已更改，请重新检查。")
    _require_same_profile(_profile_snapshot(state_dir / "setup-profile.json"), prior)
    return report["checks"]["environmentIssue"] if isolated else None


def _recovery_challenge(runtime_dir, state_dir, prior, manifest, issue, request):
    _recovery_paths(state_dir, prior)
    binding = [str(state_dir), str(runtime_dir), sys.executable, prior, manifest, issue]
    if request:
        _file_unchanged(state_dir / _REINSTALL_FILE, request.stamp)
        binding.append(request.binding)
    return hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()


def _guard_python_upgrade(runtime_dir, state_dir, prior, manifest, recovery_id=None, replacement=None):
    """Bind consent to one unchanged conflict or explicit reinstall request."""
    request = _reinstall_request(state_dir, prior)
    issue = None
    if request or _is_python_upgrade(prior, manifest):
        issue = _upgrade_issue(runtime_dir, state_dir, prior, manifest, replacement, bool(request))
    if request or issue:
        token = _recovery_challenge(runtime_dir, state_dir, prior, manifest, issue, request)
        if recovery_id is None:
            raise EnvironmentConflict(issue or "reinstall", token)
        if token == recovery_id:
            return _RecoveryApproval(request)
    if recovery_id is not None:
        raise RuntimeError("升级条件已变化，已保留原配置。请重新打开向导并检查环境。")
    return None


def _preflight_cli(args):
    report = _run_preflight(args)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    return 0 if report["ok"] else 2


def _cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    preflight = sub.add_parser("preflight-upgrade", help="只读检查本机 Python 升级条件，不启动应用或执行升级")
    preflight.add_argument("--runtime", type=Path, required=True, help="运行本脚本的已解包候选目录")
    preflight.add_argument("--state", type=Path, required=True, help="当前状态目录")
    preflight.add_argument("--current-runtime", type=Path, help="旧版目录，用于额外比对当前清单及已安装应用")
    preflight.add_argument("--projects-dir", type=Path, help="显式核对既有库路径，不能覆盖已保存的选择")

    p_disc = sub.add_parser("discover-python")
    p_disc.set_defaults(func=lambda _a: print(json.dumps(discover_python_interpreters(), ensure_ascii=False)))

    p_launch = sub.add_parser("launch-profile")
    p_launch.add_argument("--state", type=Path, required=True)
    p_launch.add_argument("--docker-roles", action="store_true")

    p_cfg = sub.add_parser("configure")
    p_cfg.add_argument("--runtime", "--runtime-dir", dest="runtime", type=Path, required=True)
    p_cfg.add_argument("--state", "--state-dir", dest="state", type=Path, default=None)
    p_cfg.add_argument("--mode", choices=("local-python", "local-docker"), required=True)
    p_cfg.add_argument("--roles")
    p_cfg.add_argument("--mirror")
    p_cfg.add_argument("--port", type=int)
    p_cfg.add_argument("--build-from-source", action="store_true")
    p_cfg.add_argument("--include-memory", dest="include_hindsight", action="store_true")
    p_cfg.add_argument("--include-hindsight", action="store_true", help=argparse.SUPPRESS)
    p_cfg.add_argument("--projects-dir", type=Path, default=None)
    p_cfg.add_argument("--python", type=Path, default=None)
    p_cfg.add_argument("--venv-dir", type=Path, default=None)
    p_cfg.add_argument("--recover-environment", help=argparse.SUPPRESS)
    p_cfg.add_argument("--defer-build", action="store_true")
    p_cfg.add_argument("--docker-bin", default="docker")
    p_cfg.add_argument("--docker-host", default=None)

    p_mem = sub.add_parser("fetch-memory")
    p_mem.add_argument("--runtime", type=Path, required=True)
    p_mem.add_argument("--docker-bin", default="docker")
    p_mem.add_argument("--docker-host", required=True)

    p_start = sub.add_parser("start-python")
    p_start.add_argument("--runtime", "--runtime-dir", dest="runtime", type=Path, required=True)
    p_start.add_argument("--state", "--state-dir", dest="state", type=Path, default=None)

    p_recover = sub.add_parser("recover-python")
    p_recover.add_argument("--runtime", type=Path, required=True)
    p_recover.add_argument("--state", type=Path, required=True)
    p_recover.add_argument("--profile-hash", required=True)
    p_recover.add_argument("--record-hash", required=True)

    for command in ("stop-python","check-stop-for-update","stop-for-update"):
        p_stop = sub.add_parser(command)
        p_stop.add_argument("--state", "--state-dir", dest="state", type=Path, default=None)

    p_ens_dk = sub.add_parser("ensure-docker")
    p_ens_dk.add_argument("--runtime", "--runtime-dir", dest="runtime", type=Path, required=True)
    p_ens_dk.add_argument("--state", "--state-dir", dest="state", type=Path, default=None)
    p_ens_dk.add_argument("--docker-bin", default="docker")
    p_ens_dk.add_argument("--docker-host", default=None)
    p_ens_dk.add_argument("--verify-installation", action="store_true")
    p_ens_dk.add_argument("--apply-project", help="Apply the local POSIX deployment and report its port")

    p_ens_rd = sub.add_parser("ensure-renderer")
    p_ens_rd.add_argument("--runtime", "--runtime-dir", dest="runtime", type=Path, default=None)
    p_ens_rd.add_argument("--state", "--state-dir", dest="state", type=Path, default=None)

    p_ens_hp = sub.add_parser("ensure-host-pair")
    p_ens_hp.add_argument("--runtime", "--runtime-dir", dest="runtime", type=Path, default=None)
    p_ens_hp.add_argument("--state", "--state-dir", dest="state", type=Path, default=None)

    p_stop_hp = sub.add_parser("stop-host-pair")
    p_stop_hp.add_argument("--state", "--state-dir", dest="state", type=Path, default=None)

    p_run_hp = sub.add_parser("run-host-pair-daemon")
    p_run_hp.add_argument("--pair-dir", type=Path, required=True)
    p_run_hp.add_argument("--runtime", type=Path)
    p_run_hp.add_argument("--wheel-sha256")

    args = parser.parse_args()
    if args.cmd == "preflight-upgrade":
        return _preflight_cli(args)
    if args.cmd == "fetch-memory":
        try:
            print(json.dumps(_fetch_memory(args)))
        except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
            print(str(exc) if isinstance(exc, ValueError) else "SCIAutoMemory 导入失败，请检查安装包和本机 Docker。", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "discover-python":
        args.func(args)
        return 0
    if args.cmd == "run-host-pair-daemon":
        _load_host_pair_runtime(args.runtime, args.wheel_sha256)
        return run_host_pair_daemon_loop(args.pair_dir.absolute())
    state_dir = (args.state or default_state_dir()).resolve()
    if args.cmd == "launch-profile":
        if args.docker_roles:
            print(",".join(_configured_roles(_profile_snapshot(state_dir / "setup-profile.json"))))
        else:
            print(_launch_profile(state_dir))
        return 0
    if args.cmd == "ensure-host-pair":
        pair_p = ensure_host_pair_daemon(
            runtime_dir=args.runtime.resolve() if args.runtime else None,
            state_dir=state_dir,
        )
        print(
            json.dumps(
                {
                    "available": pair_p is not None,
                    "pairDir": str(pair_p) if pair_p is not None else "",
                },
                ensure_ascii=False,
            )
        )
        return 0
    if args.cmd == "stop-host-pair":
        stop_host_pair_daemon(state_dir)
        return 0
    if args.cmd == "ensure-renderer":
        dist_p = ensure_local_renderer_dist()
        print(
            json.dumps(
                {
                    "available": dist_p is not None,
                    "mode": "product_files" if dist_p is not None else "open_shell",
                    "distDir": str(dist_p) if dist_p is not None else "",
                    "rendererDir": "",
                },
                ensure_ascii=False,
            )
        )
        return 0
    if args.cmd in ("configure", "ensure-docker"):
        try:
            if getattr(args, "recover_environment", None) is not None and args.mode != "local-python":
                raise ValueError("仅本机 Python 模式支持环境重建。")
            with _local_service_lock(state_dir):
                res = _configure_runtime(args, state_dir)
        except EnvironmentConflict as exc:
            print(json.dumps(dict(error="environment_conflict", message=exc.reason,
                                  recoveryId=exc.recovery_id), ensure_ascii=False))
            return 23
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if args.cmd in ("check-stop-for-update","stop-for-update"):
        with _local_service_lock(state_dir,wait_seconds=0):
            print(json.dumps(stop_for_update(state_dir,stop=args.cmd=="stop-for-update")))
        return 0
    if args.cmd in ("start-python", "recover-python", "stop-python"):
        with _local_service_lock(state_dir):
            if args.cmd == "stop-python":
                stop_local_python_workbench(state_dir)
            elif args.cmd == "recover-python":
                print(recover_local_python_workbench(args.runtime.resolve(), state_dir,
                                                   args.profile_hash, args.record_hash))
            else:
                try:
                    print(start_local_python_workbench(args.runtime.resolve(), state_dir))
                except EnvironmentConflict as exc:
                    print(str(exc), file=sys.stderr)
                    return 1
        return 0
    return 1


if __name__ == "__main__":
    # Preserve typed failures for callers while the desktop process receives one readable error.
    try:
        raise SystemExit(_cli())
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from None
