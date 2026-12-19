"""Execute fixed research tools over stdin in disposable, network-isolated containers (with host scientific toolchain fallback)."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from uuid import uuid4

from . import runtime_paths, scan_driver
from .plot_data import ContainerUnavailable, DataError

COMPILER = runtime_paths.ROLE_DEFAULT_IMAGES["manuscript_compiler"]
TEX_LINKS = runtime_paths.ROLE_DEFAULT_IMAGES["tex_links"]
SPEECH = runtime_paths.ROLE_DEFAULT_IMAGES["speech"]
DIARIZATION = runtime_paths.ROLE_DEFAULT_IMAGES["diarization"]
OCR = runtime_paths.ROLE_DEFAULT_IMAGES["ocr"]
SAV_IMAGE = runtime_paths.ROLE_DEFAULT_IMAGES["spss_reader"]

_TESSDATA_HASH_CACHE: dict[tuple[str, int, int], str] = {}
_DRIVER_DIGEST_CACHE: dict[str, tuple[tuple[int, int], str]] = {}


def driver_digest(driver_name: str = "scan_driver.py") -> str:
    p = Path(__file__).with_name(driver_name)
    st = p.stat()
    stamp = (st.st_size, st.st_mtime_ns)
    hit = _DRIVER_DIGEST_CACHE.get(driver_name)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    digest = sha256(p.read_bytes()).hexdigest()
    _DRIVER_DIGEST_CACHE[driver_name] = (stamp, digest)
    return digest


def role_for(method: str, args: dict | None = None) -> str:
    payload = args or {}
    if method == "compile" and payload.get("kind") == "tex":
        return "tex_links"
    return {
        "audio": "speech",
        "diarize": "diarization",
        "ocr": "ocr",
        "blocks": "ocr",
        "sav-clean": "spss_reader",
        "sav-dictionary": "spss_reader",
    }.get(method, "manuscript_compiler")


def _module_constant_override(role: str) -> str | None:
    attr_map = {
        "manuscript_compiler": ("COMPILER", runtime_paths.ROLE_DEFAULT_IMAGES["manuscript_compiler"]),
        "tex_links": ("TEX_LINKS", runtime_paths.ROLE_DEFAULT_IMAGES["tex_links"]),
        "speech": ("SPEECH", runtime_paths.ROLE_DEFAULT_IMAGES["speech"]),
        "diarization": ("DIARIZATION", runtime_paths.ROLE_DEFAULT_IMAGES["diarization"]),
        "ocr": ("OCR", runtime_paths.ROLE_DEFAULT_IMAGES["ocr"]),
        "spss_reader": ("SAV_IMAGE", runtime_paths.ROLE_DEFAULT_IMAGES["spss_reader"]),
    }
    if role not in attr_map:
        return None
    attr_name, original = attr_map[role]
    current_val = globals().get(attr_name)
    if current_val and current_val != original:
        return str(current_val)
    return None


def resolve_method_runtime(method: str, args: dict | None = None) -> dict:
    role = role_for(method, args)
    try:
        rt = runtime_paths.resolve_container_runtime(role)
    except ValueError as exc:
        raise DataError(str(exc)) from exc
    mod_override = _module_constant_override(role)
    if mod_override and rt["imageSource"].startswith(("manifest:release/", "default:")):
        rt = dict(rt, image=mod_override, imageSource=f"module:{role}")
    return rt


def role_image(role: str) -> str:
    try:
        rt = runtime_paths.resolve_container_runtime(role)
    except ValueError as exc:
        raise DataError(str(exc)) from exc
    mod_override = _module_constant_override(role)
    if mod_override and rt["imageSource"].startswith(("manifest:release/", "default:")):
        return mod_override
    return rt["image"]


def image_for(method: str, args: dict | None = None) -> str:
    return resolve_method_runtime(method, args)["image"]


def compute_scan_recipe(scan: dict) -> str:
    rt = scan.get("runtime") if isinstance(scan.get("runtime"), dict) else {}
    backend = str(rt.get("backend") or "")
    drv = str(rt.get("driverSha256") or driver_digest("scan_driver.py"))
    canonical = {
        "backend": backend,
        "image": rt.get("imageId") or rt.get("image") if backend == "container" else None,
        "python": rt.get("python") if backend == "host" else None,
        "driverSha256": drv,
        "engine": str(scan.get("engine") or ""),
        "poppler": str(scan.get("poppler") or ""),
        "pillow": str(scan.get("pillow") or ""),
        "language": str(scan.get("language") or scan_driver.LANGUAGE),
        "languageModels": dict(sorted((scan.get("languageModels") or {}).items())),
        "psm": str(scan.get("psm") or scan_driver.PSM),
        "threshold": scan.get("threshold", scan_driver.REVIEW_BELOW),
        "rasterLimit": scan.get("rasterLimit", scan_driver.MAX_EDGE),
    }
    raw = json.dumps(canonical, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return "ocr-v2:" + sha256(raw.encode("ascii")).hexdigest()


def _inspect_cached_container_image(cli: list[str], image: str) -> str | None:
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(
            [*cli, "image", "inspect", image, "--format", "{{.Id}}"],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=cflags,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    ident = (res.stdout or "").splitlines()
    return ident[0].strip() if ident and ident[0].strip() else image


def _probe_pillow_in_python(py_exe: str) -> str:
    if Path(py_exe).exists():
        try:
            if Path(py_exe).resolve() == Path(os.sys.executable).resolve():
                import PIL

                return str(getattr(PIL, "__version__", "") or "")
        except OSError:
            pass
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [py_exe, "-I", "-B", "-c", "import PIL; print(getattr(PIL, '__version__', ''))"],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=cflags,
        )
        if proc.returncode == 0:
            return (proc.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _collect_tessdata_stamps(language: str) -> tuple[dict[str, str], tuple]:
    langs = [part.strip() for part in str(language or scan_driver.LANGUAGE).split("+") if part.strip()]
    roots = scan_driver._locate_tessdata_dirs()
    out: dict[str, str] = {}
    stamps = []
    for lang in langs:
        digest_val = "missing"
        matched_stamp = (lang, None)
        for root in roots:
            fp = root / f"{lang}.traineddata"
            try:
                st = fp.stat()
            except OSError:
                continue
            cache_key = (str(fp), st.st_size, st.st_mtime_ns)
            cached_val = _TESSDATA_HASH_CACHE.get(cache_key)
            if cached_val is None:
                with fp.open("rb") as fh:
                    cached_val = sha256(fh.read()).hexdigest()
                if len(_TESSDATA_HASH_CACHE) >= 64:
                    _TESSDATA_HASH_CACHE.clear()
                _TESSDATA_HASH_CACHE[cache_key] = cached_val
            digest_val = cached_val
            matched_stamp = (str(fp), (st.st_size, st.st_mtime_ns))
            break
        out[lang] = digest_val
        stamps.append(matched_stamp)
    return out, tuple(stamps)


def _cached_tessdata_digests(language: str) -> dict[str, str]:
    return _collect_tessdata_digests_only(language)


def _collect_tessdata_digests_only(language: str) -> dict[str, str]:
    out, _ = _collect_tessdata_stamps(language)
    return out


def _tessdata_stamps_unchanged(watched: tuple) -> bool:
    for fp_str, expected in watched:
        if expected is None:
            continue
        try:
            st = os.stat(fp_str)
            if (st.st_size, st.st_mtime_ns) != expected:
                return False
        except OSError:
            return False
    return True


_OCR_PROBE_CACHE: dict[tuple, tuple] = {}


def probe_active_ocr_identity(*, force_refresh: bool = False) -> dict:
    drv_sha = driver_digest("scan_driver.py")
    manifest_raw = os.environ.get("SCIAUTO_IMAGES_MANIFEST", "").strip()
    manifest_p = Path(manifest_raw) if manifest_raw else (runtime_paths.REPO_ROOT / "release" / "container-images.json")
    try:
        mst = manifest_p.stat()
        manifest_stamp = (str(manifest_p), mst.st_size, mst.st_mtime_ns)
    except OSError:
        manifest_stamp = (str(manifest_p), None)
    # The desktop can select or reject a venv without changing this process's environment.
    py_exe = runtime_paths.locate_science_python()
    try:
        py_st = Path(py_exe).stat() if py_exe else None
        py_stamp = (py_st.st_size, py_st.st_mtime_ns) if py_st else None
    except OSError:
        py_stamp = None
    fast_env_key = (
        py_exe,
        py_stamp,
        os.environ.get("SCIAUTO_CONTAINER_CLI", ""),
        os.environ.get("SCIAUTO_CONTAINER_RUNTIME", ""),
        os.environ.get("DOCKER_HOST", ""),
        os.environ.get("SCIAUTO_IMAGE_OCR", ""),
        os.environ.get("SCIAUTO_IMAGE_OCR_ASR", ""),
        os.environ.get("SCIAUTO_PYTHON", ""),
        os.environ.get("CONDA_PREFIX", ""),
        os.environ.get("SCIAUTO_PREFER_HOST_SCIENCE", ""),
        os.environ.get("SCIAUTO_ALLOW_HOST_FALLBACK", ""),
        os.environ.get("SCIAUTO_DISABLE_HOST_FALLBACK", ""),
        os.environ.get("TESSDATA_PREFIX", ""),
        os.environ.get("PATH", ""),
        globals().get("OCR"),
        drv_sha,
        manifest_stamp,
    )
    now = time.monotonic()
    if not force_refresh:
        fast_hit = _OCR_PROBE_CACHE.get(fast_env_key)
        if fast_hit is not None and (now - fast_hit[0]) < 30.0:
            watched = fast_hit[2] if len(fast_hit) > 2 else ()
            if _tessdata_stamps_unchanged(watched):
                return dict(fast_hit[1])

    try:
        rt = resolve_method_runtime("ocr", {})
    except DataError as exc:
        return {"backend": "invalid", "error": str(exc)}

    cache_key = (
        fast_env_key,
        tuple(rt["cli"]),
        rt["image"],
        bool(rt["hostFallbackAllowed"]),
    )
    if not force_refresh:
        hit = _OCR_PROBE_CACHE.get(cache_key)
        if hit is not None and (now - hit[0]) < 30.0:
            watched = hit[2] if len(hit) > 2 else ()
            if _tessdata_stamps_unchanged(watched):
                return dict(hit[1])

    inspected_id = _inspect_cached_container_image(rt["cli"], rt["image"])
    if inspected_id:
        res = {
            "backend": "container",
            "image": rt["image"],
            "imageId": inspected_id,
            "imageSource": rt["imageSource"],
            "cli": list(rt["cli"]),
            "endpoint": rt["endpoint"],
            "driverSha256": drv_sha,
            "language": scan_driver.LANGUAGE,
            "psm": scan_driver.PSM,
            "threshold": scan_driver.REVIEW_BELOW,
            "rasterLimit": scan_driver.MAX_EDGE,
        }
        if len(_OCR_PROBE_CACHE) >= 16:
            _OCR_PROBE_CACHE.clear()
        _OCR_PROBE_CACHE[fast_env_key] = (now, res, ())
        _OCR_PROBE_CACHE[cache_key] = (now, res, ())
        return dict(res)

    if not rt["hostFallbackAllowed"]:
        res = {
            "backend": "unavailable",
            "image": rt["image"],
            "driverSha256": drv_sha,
        }
        if len(_OCR_PROBE_CACHE) >= 16:
            _OCR_PROBE_CACHE.clear()
        _OCR_PROBE_CACHE[fast_env_key] = (now, res, ())
        _OCR_PROBE_CACHE[cache_key] = (now, res, ())
        return dict(res)

    if not py_stamp:
        return {"backend": "invalid", "error": "本机科研 Python 不可用，请复核组件或切回原有解释器。"}
    tess_ver = scan_driver._first_version_line(["tesseract", "--version"])
    poppler_ver = scan_driver._first_version_line(["pdftoppm", "-v"])
    pillow_ver = _probe_pillow_in_python(py_exe)
    lang_models, tess_stamps = _collect_tessdata_stamps(scan_driver.LANGUAGE)
    probe_scan = {
        "runtime": {
            "backend": "host",
            "python": py_exe,
            "role": "ocr",
            "driverSha256": drv_sha,
        },
        "engine": tess_ver,
        "poppler": poppler_ver,
        "pillow": pillow_ver,
        "language": scan_driver.LANGUAGE,
        "languageModels": lang_models,
        "psm": scan_driver.PSM,
        "threshold": scan_driver.REVIEW_BELOW,
        "rasterLimit": scan_driver.MAX_EDGE,
    }
    res = {
        **probe_scan["runtime"],
        "engine": tess_ver,
        "poppler": poppler_ver,
        "pillow": pillow_ver,
        "language": scan_driver.LANGUAGE,
        "languageModels": lang_models,
        "psm": scan_driver.PSM,
        "threshold": scan_driver.REVIEW_BELOW,
        "rasterLimit": scan_driver.MAX_EDGE,
        "expectedRecipe": compute_scan_recipe(probe_scan),
    }
    if len(_OCR_PROBE_CACHE) >= 16:
        _OCR_PROBE_CACHE.clear()
    _OCR_PROBE_CACHE[fast_env_key] = (now, res, tess_stamps)
    _OCR_PROBE_CACHE[cache_key] = (now, res, tess_stamps)
    return dict(res)


def _host_driver_fallback(
    method: str,
    args: dict,
    script: str,
    *,
    runner=None,
    role: str | None = None,
    fallback_reason: str = "explicit-host",
) -> dict:
    if runner is not None:
        return runner(method, args)
    eff_role = role or role_for(method, args)
    py_exe = runtime_paths.locate_science_python()
    with tempfile.TemporaryDirectory(prefix="sciauto-host-research-") as tmp:
        env = dict(
            os.environ,
            HOME=tmp,
            XDG_CACHE_HOME=str(Path(tmp) / "cache"),
            OMP_NUM_THREADS="2",
            SCIAUTO_MANUSCRIPT_WORK=str(Path(tmp) / "work"),
            openin_any="p",
            openout_any="p",
        )
        if eff_role in ("manuscript_compiler", "tex_links"):
            runtime_paths.extend_typesetter_path(env)
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                [py_exe, "-I", "-B", "-c", script],
                input=json.dumps([method, args]).encode("utf-8"),
                cwd=tmp,
                env=env,
                capture_output=True,
                timeout=120,
                creationflags=cflags,
            )
        except FileNotFoundError as exc:
            raise DataError(f"本机科研 Python 解释器不可用：{py_exe}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()[:280]
        raise DataError(f"本机科研工具链运行失败：{detail or 'exit ' + str(proc.returncode)}")
    output = json.loads(proc.stdout)
    if "failure" in output:
        raise DataError(output["failure"])
    if method == "compile":
        output["sandbox"] = {
            "backend": "host",
            "container": "host-local-fallback",
            "image": "host:" + Path(py_exe).name,
            "python": py_exe,
            "role": eff_role,
            "fallbackReason": fallback_reason,
        }
    elif method == "ocr":
        output["runtime"] = {
            "backend": "host",
            "python": py_exe,
            "role": eff_role,
            "driverSha256": driver_digest("scan_driver.py"),
            "fallbackReason": fallback_reason,
        }
        output["recipe"] = compute_scan_recipe(output)
    return output


def run_with_host_fallback(method: str, args: dict, *, runner=None) -> dict:
    driver = {
        "ocr": "scan_driver.py",
        "markup": "pdf_markup_driver.py",
        "blocks": "pdf_blocks_driver.py",
        "sav-clean": "sav_clean_driver.py",
        "sav-dictionary": "sav_dictionary_driver.py",
    }.get(method, "manuscript_driver.py")
    script_path = Path(__file__).with_name(driver)
    script = script_path.read_text("utf8") if script_path.is_file() else ""
    return _host_driver_fallback(method, args, script, runner=runner, role=role_for(method, args))


def run(method: str, args: dict, *, container_only=False) -> dict:
    rt = resolve_method_runtime(method, args)
    name = "sciauto-research-" + uuid4().hex
    image = rt["image"]
    cli = rt["cli"]
    if container_only:
        image = _inspect_cached_container_image(cli,image)
        if not image or not re.fullmatch(r"sha256:[a-f0-9]{64}",image):
            raise DataError("隔离运行器的本地镜像不可用")
    driver = {
        "ocr": "scan_driver.py",
        "markup": "pdf_markup_driver.py",
        "blocks": "pdf_blocks_driver.py",
        "sav-clean": "sav_clean_driver.py",
        "sav-dictionary": "sav_dictionary_driver.py",
    }.get(method, "manuscript_driver.py")
    script = Path(__file__).with_name(driver).read_text("utf8")
    memory = "1600m" if method in ("audio", "diarize") else "650m"
    cmd = [
        "run",
        "--rm",
        "--name",
        name,
        "-i",
        "--pull",
        "never",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit",
        "80",
        "--memory",
        memory,
        "--cpus",
        "2",
        "--user",
        "65534:65534",
        "--env",
        "HOME=/tmp",
        "--env",
        "XDG_CACHE_HOME=/tmp/cache",
        "--env",
        "openin_any=p",
        "--env",
        "openout_any=p",
        "--env",
        "OMP_NUM_THREADS=2",
        "--env",
        "OPENBLAS_NUM_THREADS=1",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=128m",
        "--entrypoint",
        "python",
        image,
        "-I",
        "-B",
        "-c",
        script,
    ]
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [*cli, *cmd],
            input=json.dumps([method, args]).encode("utf-8"),
            capture_output=True,
            timeout=120,
            creationflags=cflags,
        )
    except FileNotFoundError as exc:
        if not container_only and rt["hostFallbackAllowed"]:
            return _host_driver_fallback(
                method,
                args,
                script,
                role=rt["role"],
                fallback_reason=f"cli-not-found:{rt['binary']}",
            )
        raise ContainerUnavailable(f"本机未安装 Docker/容器 CLI（{rt['binary']}）且已禁用宿主回退") from exc
    except subprocess.TimeoutExpired as error:
        subprocess.run([*cli, "rm", "-f", name], capture_output=True, timeout=20, creationflags=cflags)
        raise DataError("科研工具运行超时") from error

    if result.returncode:
        stderr_txt = (getattr(result, "stderr", None) or b"").decode("utf-8", errors="replace").strip()
        unavailable = ContainerUnavailable.matches(stderr_txt)
        if not container_only and unavailable and rt["hostFallbackAllowed"]:
            return _host_driver_fallback(
                method,
                args,
                script,
                role=rt["role"],
                fallback_reason=stderr_txt.splitlines()[0][:180] if stderr_txt else "container-unavailable",
            )
        detail = stderr_txt.splitlines()[-1][:240] if stderr_txt else ""
        if detail:
            failure = ContainerUnavailable if unavailable else DataError
            raise failure(f"科研工具 Docker/容器运行失败（{image}）：{detail}")
        raise DataError("科研工具运行失败，请核对本机 Docker 镜像和资源")

    output = json.loads(result.stdout)
    if "failure" in output:
        raise DataError(output["failure"])
    if method == "compile":
        output["sandbox"] = {
            "backend": "container",
            "container": name,
            "image": image,
            "imageSource": rt["imageSource"],
            "role": rt["role"],
            "cli": list(cli),
            "endpoint": rt["endpoint"],
        }
    elif method == "ocr":
        inspected_id = _inspect_cached_container_image(cli, image) or image
        output["runtime"] = {
            "backend": "container",
            "container": name,
            "image": image,
            "imageId": inspected_id,
            "imageSource": rt["imageSource"],
            "role": rt["role"],
            "cli": list(cli),
            "endpoint": rt["endpoint"],
            "driverSha256": driver_digest("scan_driver.py"),
        }
        output["recipe"] = compute_scan_recipe(output)
    return output
