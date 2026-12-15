"""Cross-platform runtime, interpreter, skill-root, memory-DB, Office, and container discovery with zero developer-machine path hardcoding."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]

ROLE_DEFAULT_IMAGES: dict[str, str] = {
    "science_notebook": "sha256:faf7349c41421cc06ee9d6e5122160d861c981f6e2078ed35a23e76cf67f14be",
    "spss_reader": "sha256:3fc5d343b3cde41b6446dcf791584c38174f5f19db08434c253d82338301f4ea",
    "manuscript_compiler": "sha256:36d8ecafe1f281754ab71ab9b9a7dbb00091cce3224384ff45eb77c4ebfc0d80",
    "tex_links": "sha256:31e0bf097f21dabf0117a08aae0d4201fd795fed4e8784c32dc1fc7b7cec615e",
    "ocr": "sha256:b4b455017f1f85e53709b7b254f9abad5b4acb69f18ae8b51ecea8427886093b",
    "ocr_asr": "sha256:b4b455017f1f85e53709b7b254f9abad5b4acb69f18ae8b51ecea8427886093b",
    "speech": "sha256:77241c50cc49754e09fdc0b2e8a8bd6514840873a408a75f43618603f67450f2",
    "diarization": "sha256:b326a839da43a6c04b0dce46480660cede44d986059023643a4be3ecce3e8583",
    "r_kernel": "sha256:742a8f33a5a3766adf932c2c963834a1a3ff7e73043ab577c08f008583634123",
}

ROLE_ENV_KEYS: dict[str, tuple[str, ...]] = {
    role: ("SCIAUTO_IMAGE_OCR", "SCIAUTO_IMAGE_OCR_ASR")
    if role == "ocr"
    else (f"SCIAUTO_IMAGE_{role.upper()}",)
    for role in ROLE_DEFAULT_IMAGES
}

_SHA256_REF_RE = re.compile(r"^(?:[A-Za-z0-9._/:+-]+@)?sha256:[0-9a-f]{64}$")
_TAG_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:+-]{0,254}$")

_LOCAL_ROLE_FALLBACK_TAGS: dict[str, tuple[str, ...]] = {
    "science_notebook": ("local/sciauto-science-runner:1.0.0",),
    "spss_reader": ("local/sciauto-science-runner:1.0.0",),
    "r_kernel": ("local/sciauto-science-runner:1.0.0",),
    "ocr": ("local/sciauto-science-runner:1.0.0",),
    "ocr_asr": ("local/sciauto-science-runner:1.0.0",),
    "speech": ("local/sciauto-science-runner:1.0.0",),
    "diarization": ("local/sciauto-science-runner:1.0.0",),
    "manuscript_compiler": ("local/sciauto-typesetter:1.0.0",),
    "tex_links": ("local/sciauto-typesetter:1.0.0",),
}
_LOCAL_IMAGE_ID_CACHE: dict[tuple[tuple[str, ...], str], str | None] = {}


def invalidate_image_cache() -> None:
    """A desktop recheck after Docker installation supersedes in-flight inspections."""
    global _LOCAL_IMAGE_ID_CACHE
    _LOCAL_IMAGE_ID_CACHE = {}


def _inspect_local_image_id(cli: list[str], ref: str) -> str | None:
    import subprocess

    cache_key = (tuple(cli), ref)
    cache = _LOCAL_IMAGE_ID_CACHE
    if cache_key in cache:
        return cache[cache_key]
    try:
        proc = subprocess.run(
            [*cli, "image", "inspect", "--format", "{{.Id}}", ref],
            capture_output=True,
            text=True,
            timeout=6,
        )
        img_id = proc.stdout.strip() if proc.returncode == 0 else ""
        resolved = img_id if _SHA256_REF_RE.fullmatch(img_id) else None
    except (OSError, subprocess.SubprocessError):
        resolved = None
    cache[cache_key] = resolved
    return resolved


def user_home() -> Path:
    for env_key in ("SCIAUTO_HOME", "USERPROFILE", "HOME"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return Path(val)
    return Path.home()


def _python_in_prefix(prefix: Path) -> Path | None:
    for rel in ("python.exe", "Scripts/python.exe", "bin/python3", "bin/python"):
        cand = prefix / rel
        if cand.is_file():
            return cand
    return None


def locate_science_python() -> str:
    override = os.environ.get("SCIAUTO_PYTHON", "").strip()
    if override:
        # A venv launcher may be a symlink. Resolving it selects the base environment.
        return str(Path(override).absolute())

    if "research-sci" in sys.executable.replace("\\", "/").lower() and Path(sys.executable).is_file():
        return str(Path(sys.executable).absolute())

    conda_pref = os.environ.get("CONDA_PREFIX", "").strip()
    if conda_pref and "/envs/" in (conda_pref.replace("\\", "/").lower() + "/"):
        hit = _python_in_prefix(Path(conda_pref))
        if hit:
            return str(hit.absolute())

    home = user_home()
    roots = [
        home / "miniconda3" / "envs" / "research-sci",
        home / "Miniconda3" / "envs" / "research-sci",
        home / "anaconda3" / "envs" / "research-sci",
        home / "mambaforge" / "envs" / "research-sci",
        home / ".conda" / "envs" / "research-sci",
    ]
    exe_drive = Path(sys.executable).anchor
    if exe_drive:
        roots.extend([
            Path(exe_drive) / "envs" / "research-sci",
            Path(exe_drive) / "Miniconda3" / "envs" / "research-sci",
        ])
    for r in roots:
        hit = _python_in_prefix(r)
        if hit:
            return str(hit.absolute())
    if conda_pref:
        hit = _python_in_prefix(Path(conda_pref))
        if hit:
            return str(hit.absolute())
    return sys.executable


def execution_python() -> str:
    selected = locate_science_python()
    if not selected or not Path(selected).is_file():
        raise FileNotFoundError("未找到所选科研 Python，请检查 SCIAUTO_PYTHON 或重新配置环境。")
    return selected


def python_launcher_stamp(executable=None) -> str:
    """Bind a local review to the selected venv path and the file behind it."""
    path = os.path.normcase(os.path.abspath(executable or execution_python()))
    stat = os.stat(path)
    identity = (path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def is_science_conda_ready() -> bool:
    from .capability_matrix import python_report

    report = python_report()
    return report["ok"] and all(report["modules"][name] for name in ("numpy", "scipy"))


def locate_ruflo_db() -> Path:
    override = os.environ.get("SCIAUTO_RUFLO_DB", "").strip()
    if override:
        return Path(override).resolve()
    home = user_home()
    for rel in (".claude-flow/memory.db", "RufloCodex/.claude-flow/memory.db"):
        cand = home / rel
        if cand.is_file():
            return cand.resolve()
    return home / ".claude-flow" / "memory.db"


def locate_skill_dir(skill_slug: str, workspace_path: str | Path | None = None) -> Path | None:
    slug = str(skill_slug or "").strip()
    if not slug:
        return None
    custom_root = os.environ.get("SCIAUTO_SKILLS_DIR", "").strip()
    roots: list[Path] = []
    if custom_root:
        roots.append(Path(custom_root))
    if workspace_path is not None:
        ws = Path(workspace_path)
        roots.extend([ws / ".agents" / "skills", ws / ".codex" / "skills", ws / ".claude" / "skills"])
    home = user_home()
    roots.extend([
        home / ".agents" / "skills",
        home / ".codex" / "skills",
        home / ".claude" / "skills",
        home / ".gemini" / "skills",
        home / ".gemini" / "config" / "skills",
        home / ".gemini" / "config" / "plugins" / "migrated-settings" / "skills",
    ])
    for root in roots:
        cand = root / slug
        if cand.is_dir():
            return cand.resolve()
    return None


def validate_image_ref(image: str, role: str = "") -> str:
    value = str(image or "").strip()
    label = f"角色 {role} " if role else ""
    if not value or value.startswith("-") or any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise ValueError(f"{label}容器镜像标识无效：{image!r}")
    if "sha256:" in value:
        if not _SHA256_REF_RE.fullmatch(value):
            raise ValueError(f"{label}容器镜像 SHA-256 摘要格式无效：{value}")
        return value
    if not _TAG_REF_RE.fullmatch(value) or value.endswith(":latest"):
        raise ValueError(f"{label}容器镜像引用无效或未固定版本：{value}")
    return value


def _extract_host_flag(tokens: list[str]) -> str | None:
    for idx, tok in enumerate(tokens):
        if tok in ("--host", "-H", "--url") and idx + 1 < len(tokens):
            return tokens[idx + 1]
        for prefix in ("--host=", "-H=", "--url="):
            if tok.startswith(prefix):
                return tok[len(prefix) :]
    return None


def _rscript_candidates(root: Path):
    yield root / "bin/Rscript.exe"
    yield root / "bin/x64/Rscript.exe"


def _installed_r_versions(root: Path):
    try:
        versions = [p for p in root.iterdir() if re.fullmatch(r"R-[0-9]+(?:\.[0-9]+){1,3}", p.name)]
    except OSError:
        return
    for directory in sorted(versions, key=lambda p: tuple(map(int, p.name[2:].split("."))), reverse=True):
        yield from _rscript_candidates(directory)


def _desktop_candidates(name: str, root: Path, location: str):
    if location == "APPDATA":
        if name == "xelatex":
            yield root / "TinyTeX/bin/windows/xelatex.exe"
        return
    user = location == "LOCALAPPDATA"
    programs = root / "Programs" if user else root
    if name == "rscript":
        if user:
            yield from _rscript_candidates(root / "SCIAuto/tools/R")
        yield from _installed_r_versions(programs / "R")
    elif name == "xelatex":
        if user:
            yield root / "SCIAuto/tools/TinyTeX/bin/windows/xelatex.exe"
        yield programs / "MiKTeX/miktex/bin/x64/xelatex.exe"
    elif name == "docker":
        desktop = "DockerDesktop" if user else "Docker/Docker"
        yield programs / desktop / "resources/bin/docker.exe"


def _installed_windows_tool(name: str) -> str | None:
    """Use fixed installation layouts only. Never scan a workspace or mutate PATH."""
    if sys.platform != "win32" or os.environ.get("SCIAUTO_CONTAINER_MODE", "").strip() == "1":
        return None
    key = name.casefold().removesuffix(".exe")
    if key not in {"docker", "rscript", "xelatex"}:
        return None
    for location in ("LOCALAPPDATA", "ProgramFiles", "APPDATA"):
        root = Path(os.environ.get(location, ""))
        if not root.is_absolute():
            continue
        for path in _desktop_candidates(key, root, location):
            try:
                if path.is_file() and path.resolve(strict=True) == root.resolve(strict=True) / path.relative_to(root):
                    return str(path)
            except (OSError, RuntimeError):
                continue
    return None


_MACOS_ROOT = Path("/")
_MACOS_BINS = {
    "Rscript": "Library/Frameworks/R.framework/Resources/bin",
    "R": "Library/Frameworks/R.framework/Resources/bin",
    "xelatex": "Library/TeX/texbin",
    "docker": "Applications/Docker.app/Contents/Resources/bin",
}


def _macos_tool_dirs(name: str):
    """Finder does not source the user's terminal profile. Keep package-manager symlinks intact."""
    yield _MACOS_ROOT / _MACOS_BINS[name]
    if name == "docker":
        yield Path.home() / _MACOS_BINS[name]
    elif name == "xelatex":
        yield Path.home() / "Library/TinyTeX/bin/universal-darwin"
    yield _MACOS_ROOT / "opt/homebrew/bin"
    yield _MACOS_ROOT / "usr/local/bin"


def _installed_desktop_tool(name: str) -> str | None:
    if sys.platform != "darwin":
        return _installed_windows_tool(name)
    if name not in _MACOS_BINS or os.environ.get("SCIAUTO_CONTAINER_MODE", "").strip() == "1":
        return None
    for directory in _macos_tool_dirs(name):
        path = directory / name
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def find_tool(name: str) -> str | None:
    """A newly installed desktop tool may be absent from the running process's PATH."""
    return shutil.which(name) or _installed_desktop_tool(name)


def docker_command() -> str:
    if sys.platform in {"win32", "darwin"} and not shutil.which("docker"):
        return _installed_desktop_tool("docker") or "docker"
    return "docker"


def extend_typesetter_path(env: dict[str, str]) -> None:
    if sys.platform in {"win32", "darwin"} and not shutil.which("xelatex"):
        tex = _installed_desktop_tool("xelatex")
        if tex and str(Path(tex).parent) not in env.get("PATH", "").split(os.pathsep):
            env["PATH"] = os.pathsep.join(filter(None, (env.get("PATH"), str(Path(tex).parent))))


def resolve_container_cli(
    *,
    env: dict[str, str] | None = None,
    os_name: str | None = None,
    which_fn=None,
    pipe_exists_fn=None,
) -> dict:
    eff_env = os.environ if env is None else env
    eff_os = os.name if os_name is None else os_name
    which = shutil.which if which_fn is None else which_fn
    pipe_exists = os.path.exists if pipe_exists_fn is None else pipe_exists_fn

    docker_host = (eff_env.get("SCIAUTO_DOCKER_HOST") or eff_env.get("DOCKER_HOST") or "").strip()
    override = (eff_env.get("SCIAUTO_CONTAINER_CLI") or "").strip()
    if override:
        try:
            direct_exists = Path(override).exists()
        except OSError:
            direct_exists = False
        if direct_exists or which(override):
            tokens = [override]
        else:
            tokens = shlex.split(override, posix=(eff_os != "nt"))
            if eff_os == "nt":
                tokens = [t.strip('"') for t in tokens if t.strip('"')]
            if not tokens:
                tokens = [override]
        explicit_ep = _extract_host_flag(tokens)
        if explicit_ep:
            return {"cli": tokens, "binary": tokens[0], "endpoint": explicit_ep, "source": "env:SCIAUTO_CONTAINER_CLI"}
        if docker_host:
            flag = "--url" if Path(tokens[0]).stem.lower().startswith("podman") else "--host"
            return {
                "cli": [*tokens, flag, docker_host],
                "binary": tokens[0],
                "endpoint": docker_host,
                "source": "env:SCIAUTO_CONTAINER_CLI+DOCKER_HOST",
            }
        return {"cli": tokens, "binary": tokens[0], "endpoint": None, "source": "env:SCIAUTO_CONTAINER_CLI"}

    desktop = (eff_env.get("SCIAUTO_CONTAINER_MODE") or "").strip() != "1"
    if which_fn is None and desktop and (eff_os == "nt" or sys.platform == "darwin"):
        which = find_tool
    for bin_name in ("docker", "podman"):
        found = which(bin_name)
        if not found:
            continue
        if docker_host:
            flag = "--url" if bin_name == "podman" else "--host"
            return {
                "cli": [found, flag, docker_host],
                "binary": found,
                "endpoint": docker_host,
                "source": "env:DOCKER_HOST",
            }
        if bin_name == "docker" and eff_os == "nt":
            win_pipe = r"\\.\pipe\dockerDesktopLinuxEngine"
            if pipe_exists(win_pipe):
                ep = "npipe:////./pipe/dockerDesktopLinuxEngine"
                return {"cli": [found, "--host", ep], "binary": found, "endpoint": ep, "source": "default:windows-npipe"}
            return {
                "cli": [found],
                "binary": found,
                "endpoint": "npipe:////./pipe/docker_engine",
                "source": "default:windows-context",
            }
        if eff_os != "nt":
            if bin_name == "docker":
                xdg = (eff_env.get("XDG_RUNTIME_DIR") or "").strip()
                if xdg and pipe_exists(f"{xdg}/docker.sock") and not pipe_exists("/var/run/docker.sock"):
                    ep = f"unix://{xdg}/docker.sock"
                    return {
                        "cli": [found, "--host", ep],
                        "binary": found,
                        "endpoint": ep,
                        "source": "default:posix-rootless-sock",
                    }
                return {"cli": [found], "binary": found, "endpoint": "unix:///var/run/docker.sock", "source": "default:posix-sock"}
            return {"cli": [found], "binary": found, "endpoint": "unix:///run/podman/podman.sock", "source": "default:posix-podman"}
        return {"cli": [found], "binary": found, "endpoint": None, "source": "default:path"}
    return {"cli": ["docker"], "binary": "docker", "endpoint": None, "source": "missing"}


def locate_container_cli() -> list[str]:
    return list(resolve_container_cli()["cli"])


def _read_manifest_dict(manifest_path: Path, *, strict: bool) -> dict[str, str]:
    if not manifest_path.is_file():
        if strict:
            raise ValueError(f"指定的容器镜像清单不存在：{manifest_path}")
        return {}
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        if strict:
            raise ValueError(f"容器镜像清单 JSON 解析失败：{manifest_path}") from exc
        return {}
    images_obj = raw.get("images") if isinstance(raw, dict) else None
    if not isinstance(images_obj, dict):
        if strict:
            raise ValueError(f"容器镜像清单缺少 images 映射：{manifest_path}")
        return {}
    return {str(k): str(v) for k, v in images_obj.items()}


def resolve_role_image(role: str, *, env: dict[str, str] | None = None) -> dict:
    key = str(role or "").strip().lower()
    if key not in ROLE_DEFAULT_IMAGES:
        raise ValueError(f"未知的科研容器角色：{role!r}")
    eff_env = os.environ if env is None else env

    for env_key in ROLE_ENV_KEYS[key]:
        env_val = (eff_env.get(env_key) or "").strip()
        if env_val:
            return {
                "role": key,
                "image": validate_image_ref(env_val, key),
                "source": f"env:{env_key}",
            }

    manifest_override = (eff_env.get("SCIAUTO_IMAGES_MANIFEST") or "").strip()
    if manifest_override:
        manifest_path = Path(manifest_override)
        images = _read_manifest_dict(manifest_path, strict=True)
        cand = images.get(key)
        if cand is None and key == "ocr":
            cand = images.get("ocr_asr")
        if cand is None or not str(cand).strip():
            raise ValueError(f"自定义镜像清单未配置角色 {key}：{manifest_path}")
        return {
            "role": key,
            "image": validate_image_ref(cand, key),
            "source": f"manifest:{manifest_path}",
        }

    default_manifest = REPO_ROOT / "release" / "images.json"
    images = _read_manifest_dict(default_manifest, strict=False)
    cand = images.get(key)
    if cand is None and key == "ocr":
        cand = images.get("ocr_asr")
    if cand and str(cand).strip():
        return {
            "role": key,
            "image": validate_image_ref(cand, key),
            "source": "manifest:release/images.json",
        }
    return {
        "role": key,
        "image": ROLE_DEFAULT_IMAGES[key],
        "source": "default:builtin",
    }


def role_fallback_tags(role: str, cli_source: str, image_source: str) -> tuple[str, ...]:
    if cli_source.startswith("default:") and image_source.startswith(("manifest:release/", "default:")):
        return _LOCAL_ROLE_FALLBACK_TAGS.get(role, ())
    return ()


def resolve_local_fallback_image(
    role: str,
    cli: list[str] | None = None,
    *,
    primary_image: str | None = None,
) -> str | None:
    key = str(role or "").strip().lower()
    eff_cli = list(cli or locate_container_cli())
    if primary_image and _inspect_local_image_id(eff_cli, primary_image) is not None:
        return primary_image
    for fb_tag in _LOCAL_ROLE_FALLBACK_TAGS.get(key, ()):
        fb_id = _inspect_local_image_id(eff_cli, fb_tag)
        if fb_id:
            return fb_id
    return None


def resolve_container_runtime(
    role: str,
    *,
    env: dict[str, str] | None = None,
    os_name: str | None = None,
) -> dict:
    eff_env = os.environ if env is None else env
    cli_info = resolve_container_cli(env=eff_env, os_name=os_name)
    role_info = resolve_role_image(role, env=eff_env)
    return {
        "role": role_info["role"],
        "image": role_info["image"],
        "imageSource": role_info["source"],
        "cli": cli_info["cli"],
        "binary": cli_info["binary"],
        "endpoint": cli_info["endpoint"],
        "cliSource": cli_info["source"],
        "hostFallbackAllowed": (eff_env.get("SCIAUTO_DISABLE_HOST_FALLBACK") or "").strip() != "1",
    }


def load_image_manifest(*, env: dict[str, str] | None = None) -> dict[str, str]:
    eff_env = os.environ if env is None else env
    manifest_override = (eff_env.get("SCIAUTO_IMAGES_MANIFEST") or "").strip()
    if manifest_override:
        raw_map = _read_manifest_dict(Path(manifest_override), strict=True)
        resolved: dict[str, str] = {}
        for role_name, val in raw_map.items():
            if str(val).strip():
                resolved[role_name] = validate_image_ref(val, role_name)
        for role_name, env_keys in ROLE_ENV_KEYS.items():
            for env_key in env_keys:
                env_val = (eff_env.get(env_key) or "").strip()
                if env_val:
                    resolved[role_name] = validate_image_ref(env_val, role_name)
                    break
        return resolved

    resolved = {}
    for role_name in ROLE_DEFAULT_IMAGES:
        resolved[role_name] = resolve_role_image(role_name, env=eff_env)["image"]
    return resolved
