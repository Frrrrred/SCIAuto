"""Build a lightweight, cloud-independent desktop runtime directory (wheel + local Docker recipes)."""
from __future__ import annotations

import argparse
import base64
import csv
from email.parser import BytesParser
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess as sp
import sys
import tomllib
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from frontend.workbench_ui import WORKBENCH_UI_FILES  # noqa: E402
from release.desktop.local_setup import (  # noqa: E402
    DESKTOP_TOOL_INDEX, MIRROR_PROFILES, ROLE_DOCKERFILE, desktop_tool_index, desktop_tool_paths,
    local_image_tag, sha256_file,
)
from release.desktop.runtime_payload import ROOT_HELPERS  # noqa: E402

# Only pinned, zip-importable pure Python wheels. Keep their original license files.
DESKTOP_TOOLS = {
    "pypdf-5.9.0-py3-none-any.whl": "be10a4c54202f46d9daceaa8788be07aa8cd5ea8c25c529c50dd509206382c35",
    "tzdata-2026.6-py2.py3-none-any.whl": "0a10eec6e13ef16b627fabed9a5f2ba61a62b1c67f327305f4e7e412a70b4aec",
}


def _desktop_files(directory: Path | None) -> dict[str, bytes]:
    if directory is None:
        return {}
    files = {}
    for path, digest in desktop_tool_paths(DESKTOP_TOOLS).items():
        name = Path(path).name
        data = (directory / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Desktop tool SHA-256 mismatch: {name}")
        files[path] = data
    # A path-only site file keeps existing packages first. Avoid extracting hundreds
    # of zone files and avoid any dependency on pip or the network on first launch.
    files[DESKTOP_TOOL_INDEX] = desktop_tool_index(files)
    return files


KEEP_RELEASE_FILES = {
    "release/__init__.py",
    "release/images.json",
    "release/SCIAutoTray.ico",
    "release/desktop/__init__.py",
    "release/desktop/local_setup.py",
    "release/desktop/science_bundle.py",
}

# Source-only adapters for the restored renderer. Do not filter by a broad
# local_* pattern: e.g. local_laboratory and local_editor_drafts serve live RPCs.
LEGACY_RENDERER_FILES = frozenset("""
    legacy_assets.py modules.mjs readable.mjs
    local_agent_skills.py local_alignment_view.py local_array_view.py local_connector_view.py
    local_conversation.py local_desktop_view.py local_editor.py local_git_renderer.py
    local_hosts_view.py local_memory_view.py local_mesh_view.py local_molecule_view.py
    local_panels.py local_point_view.py local_ssh_view.py local_subagent_view.py
    local_ticket_view.py local_tree_view.py local_vnc_view.py local_volume_view.py
""".split())


def _should_strip_wheel_member(posix_name: str) -> bool:
    p = PurePosixPath(posix_name)
    if "__pycache__" in p.parts:
        return True
    if ".dist-info" in posix_name:
        return False
    if p.name.startswith(("test_", "test-")) or "tests" in p.parts:
        return True
    if p.parts[:2] == ("frontend", "ui"):
        return len(p.parts) != 3 or p.name not in WORKBENCH_UI_FILES
    if p.parts[:-1] == ("frontend",) and p.name in LEGACY_RENDERER_FILES:
        return True
    if p.parts and p.parts[0] == "release" and posix_name not in KEEP_RELEASE_FILES:
        return True
    return False


def _runtime_members(archive, extra):
    for info in archive.infolist():
        if info.is_dir() or _should_strip_wheel_member(info.filename):
            continue
        if info.filename in extra:
            raise ValueError(f"Duplicate bundled tool path: {info.filename}")
        yield info.filename, info.external_attr, archive.read(info)
    for name, data in extra.items():
        yield name, 0, data


def sanitize_runtime_wheel(raw_wheel: Path, out_wheel: Path, *, extra=None) -> str:
    """Remove tests, legacy renderer inputs and build-only helpers, then rebuild RECORD."""
    out_wheel.parent.mkdir(parents=True, exist_ok=True)
    kept_records: list[list[str]] = []
    record_member: str | None = None

    with zipfile.ZipFile(raw_wheel, "r") as zin, zipfile.ZipFile(
        out_wheel, "w", compression=zipfile.ZIP_DEFLATED
    ) as zout:
        for name, attrs, data in _runtime_members(zin, extra or {}):
            if name.endswith(".dist-info/RECORD"):
                record_member = name
                continue
            zi = zipfile.ZipInfo(filename=name, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = attrs or (0o644 << 16)
            if name == "frontend/ssh-password.sh":
                # Windows-built wheels also run under OpenSSH in Linux containers.
                zi.create_system = 3
                zi.external_attr = 0o100755 << 16
                data = data.replace(b"\r\n", b"\n")
            zout.writestr(zi, data)
            # RECORD uses unpadded URL-safe base64. The outer installer manifest uses hex.
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
            kept_records.append([name, f"sha256={digest}", str(len(data))])

        if not record_member:
            raise ValueError(f"Wheel {raw_wheel} is missing .dist-info/RECORD")
        kept_records.append([record_member, "", ""])
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerows(kept_records)
        rec_bytes = buf.getvalue().encode("utf-8")
        zi_rec = zipfile.ZipInfo(filename=record_member, date_time=(2026, 1, 1, 0, 0, 0))
        zi_rec.compress_type = zipfile.ZIP_DEFLATED
        zi_rec.external_attr = 0o644 << 16
        zout.writestr(zi_rec, rec_bytes)

    with zipfile.ZipFile(out_wheel, "r") as verify_zf:
        if verify_zf.testzip() is not None:
            raise ValueError(f"Sanitized wheel failed zip integrity check: {out_wheel}")
    return sha256_file(out_wheel)


def _render_local_dockerfiles(wheel_name: str) -> dict[str, str]:
    # One multi-platform index, so all four stages resolve the same Python
    # and Debian base. An explicit PYTHON_BASE can still point to a local mirror.
    base = "ARG PYTHON_BASE=python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016\n"
    apt_rewrite = (
        'if [ -f /etc/apt/sources.list.d/debian.sources ]; then '
        'sed -i "s|http://deb.debian.org|${APT_MIRROR}|g; s|https://deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources; '
        'fi'
    )
    common_app_install = (
        f"COPY {wheel_name} install_runtime.py /tmp/sciauto-dist/\n"
        "RUN python3 -m pip install --no-index --no-deps --no-compile --no-cache-dir /tmp/sciauto-dist/*.whl "
        "&& python3 -B /tmp/sciauto-dist/install_runtime.py "
        "&& rm -rf /tmp/sciauto-dist\n"
        "COPY LICENSE THIRD_PARTY_NOTICES.md /app/\n"
        "COPY third_party/hacl/CPython-LICENSE /app/third_party/hacl/CPython-LICENSE\n"
        "ARG SOURCE_COMMIT=local\n"
        "ARG VERSION=1.0.0\n"
        'LABEL org.opencontainers.image.revision="${SOURCE_COMMIT}" '
        'org.opencontainers.image.version="${VERSION}" '
        'org.opencontainers.image.licenses="MIT"\n'
    )

    # Exercise the installed wheel, with no source checkout or network. Sandbox
    # services start privileged to switch users but their payloads run as 10001.
    def check(command, sample):
        return (
            f"RUN --network=none python3 -m pip check && {command} --help >/dev/null\n"
            "RUN --network=none python3 -I -B - <<'SCIAUTO_CHECK'\n"
            f"{sample.strip()}\nSCIAUTO_CHECK\n"
        )

    def sandbox_check(role, sample, *, tools=()):
        probe = f"""
from pathlib import Path
from tempfile import TemporaryDirectory
from docker.sandbox_runner import execute_sandbox_payload

def run(kind, **args):
    result = execute_sandbox_payload(root, dict(project_rel='sample', kind=kind, **args), default_role='{role}')
    if not result.get('ok'):
        raise RuntimeError(f"{{kind}} failed: {{result}}")
    return result

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    project = root / 'sample'
    project.mkdir()
{sample.rstrip()}
"""
        return (
            'ENV NO_PROXY="*"\n'
            "USER sandbox-exec\n"
            + check("python3 -B /app/docker/sandbox_runner.py", probe)
            + "".join(f"RUN --network=none {tool} --version\n" for tool in tools)
            + "USER root\n"
        )

    workbench_check = check("sciauto-workbench", """
import io, nibabel, numpy, pydicom, typst
from frontend.local_server import local_assets
from pypdf import PdfReader
assets = local_assets.open_shell_files()
if not assets.get('index.html') or not assets.get('assets/sciauto-open-app.js'):
    raise RuntimeError('Missing workbench assets')
if len(PdfReader(io.BytesIO(typst.compile(b'SCIAuto'))).pages) != 1:
    raise RuntimeError('Typst preview failed')
""")
    paper_check = check("python3 -B -m workbench.research_mcp_server", """
from docker.rpc_http import RpcHandler
from workbench.research_mcp_server import handle_jsonrpc_message
tools = handle_jsonrpc_message({'id': 1, 'jsonrpc': '2.0', 'method': 'tools/list'})['result']['tools']
if not any(tool['name'] == 'paper_search' for tool in tools):
    raise RuntimeError('Missing paper_search tool')
""")
    science_check = sandbox_check("science", r'''
    run("python", code="""
import numpy as np, pandas as pd, pyreadstat, sklearn, sympy
from scipy.stats import linregress
from matplotlib.figure import Figure
x = np.arange(1, 5)
y = pd.Series(2 * x + 3)
fit = linregress(x, y)
np.testing.assert_allclose([fit.intercept, fit.slope], [3, 2])
figure = Figure()
figure.subplots().plot(x, y)
figure.savefig('sample.png')
""")
    run("r", code="""
x <- 1:4; y <- 2*x + 3
stopifnot(max(abs(coef(lm(y ~ x)) - c(3, 2))) < 1e-10)
pdf('sample.pdf'); plot(x, y); dev.off()
""")
    if not (project / 'sample.png').read_bytes().startswith(b'\x89PNG\r\n\x1a\n'):
        raise RuntimeError('Python plot missing')
    if not (project / 'sample.pdf').read_bytes().rstrip().endswith(b'%%EOF'):
        raise RuntimeError('R plot missing')
''')
    typesetter_check = sandbox_check("typesetter", r'''
    import base64, io
    for name, text in [('sample.typ', 'SCIAuto'), ('sample.tex', r'\documentclass{article}\begin{document}SCIAuto\end{document}')]:
        (project / name).write_text(text, encoding='ascii')
        data = base64.b64decode(run('typeset', path=name)['pdfBase64'], validate=True)
        if not data.startswith(b'%PDF-'):
            raise RuntimeError('No PDF from ' + name)
        from pypdf import PdfReader
        pages = PdfReader(io.BytesIO(data)).pages
        if len(pages) != 1 or 'SCIAuto' not in ''.join(pages[0].extract_text().split()):
            raise RuntimeError('PDF readback failed for ' + name)
''', tools=("tectonic", "lualatex", "biber"))

    workbench_df = (
        base + "FROM ${PYTHON_BASE} AS workbench\n"
        "ARG APT_MIRROR=https://deb.debian.org\n"
        "ARG PYPI_MIRROR=https://pypi.org/simple\n"
        "ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SCIAUTO_CONTAINER_MODE=1 SCIAUTO_BIND_HOST=0.0.0.0\n"
        f"RUN {apt_rewrite} \\\n"
        "    && apt-get -o Acquire::Retries=2 update \\\n"
        "    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=2 install -y --no-install-recommends \\\n"
        "        git openssh-client ca-certificates \\\n"
        "    && rm -rf /var/lib/apt/lists/*\n"
        'RUN python3 -m pip install --no-cache-dir --only-binary=:all: -i "${PYPI_MIRROR}" \\\n'
        "    numpy==2.2.6 nibabel==5.3.2 pydicom==3.0.2 typst==0.15.2 pypdf==5.9.0\n"
        "RUN useradd -m -u 1000 -s /bin/bash sciauto && mkdir -p /app\n"
        "WORKDIR /app\n"
        + common_app_install
        + "RUN install -d -m 0755 -o sciauto -g sciauto /data/projects \\\n"
        "    && install -d -m 0700 -o sciauto -g sciauto /home/sciauto/.sciauto_blind_vault /home/sciauto/.config/sciauto/credentials /run/sciauto-ipc\n"
        "USER sciauto\n"
        + workbench_check
        + "EXPOSE 56442\n"
        'CMD ["sciauto-workbench","--no-browser","--port","56442","--library","/data/projects"]\n'
    )

    paper_df = (
        base + "FROM ${PYTHON_BASE} AS paper\n"
        "ARG APT_MIRROR=https://deb.debian.org\n"
        "ARG PYPI_MIRROR=https://pypi.org/simple\n"
        "ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1\n"
        f"RUN {apt_rewrite} \\\n"
        "    && apt-get -o Acquire::Retries=2 update \\\n"
        "    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=2 install -y --no-install-recommends ca-certificates \\\n"
        "    && rm -rf /var/lib/apt/lists/* \\\n"
        '    && python3 -m pip install --no-cache-dir --only-binary=:all: -i "${PYPI_MIRROR}" pypdf==5.9.0\n'
        "RUN useradd -m -u 1000 -s /bin/bash sciauto && mkdir -p /app /run/sciauto-ipc && chown sciauto:sciauto /run/sciauto-ipc\n"
        "WORKDIR /app\n"
        + common_app_install
        + "USER sciauto\n"
        + paper_check
        + "EXPOSE 8766\n"
        'CMD ["python3","-B","-m","workbench.research_mcp_server","--bind","0.0.0.0","--http-port","8766"]\n'
    )

    science_df = (
        base + "FROM ${PYTHON_BASE} AS science\n"
        "ARG APT_MIRROR=https://deb.debian.org\n"
        "ARG PYPI_MIRROR=https://pypi.org/simple\n"
        "ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1\n"
        f"RUN {apt_rewrite} \\\n"
        "    && apt-get -o Acquire::Retries=2 update \\\n"
        "    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=2 install -y --no-install-recommends \\\n"
        "        ca-certificates r-base-core \\\n"
        "    && rm -rf /var/lib/apt/lists/*\n"
        'RUN python3 -m pip install --no-cache-dir --only-binary=:all: -i "${PYPI_MIRROR}" \\\n'
        "    numpy==2.2.6 scipy==1.15.2 pandas==2.2.3 matplotlib==3.10.1 scikit-learn==1.6.1 sympy==1.13.3 typst==0.15.2 pypdf==5.9.0 pyreadstat==1.3.8\n"
        "RUN groupadd -g 10001 sandbox-exec \\\n"
        "    && useradd -m -u 10001 -g 10001 -s /usr/sbin/nologin sandbox-exec \\\n"
        "    && useradd -m -u 1000 -s /bin/bash sciauto \\\n"
        "    && mkdir -p /app /workspace /run/sciauto-ipc \\\n"
        "    && chown sciauto:sciauto /workspace /run/sciauto-ipc\n"
        "WORKDIR /app\n"
        + common_app_install
        + science_check
        + "WORKDIR /workspace\n"
        "EXPOSE 8765\n"
        'CMD ["python3","-B","/app/docker/sandbox_runner.py","--role","science","--port","8765","--workspace","/workspace"]\n'
    )

    typesetter_df = (
        base + "FROM ${PYTHON_BASE} AS typesetter\n"
        "ARG APT_MIRROR=https://deb.debian.org\n"
        "ARG PYPI_MIRROR=https://pypi.org/simple\n"
        "ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1\n"
        f"RUN {apt_rewrite} \\\n"
        "    && apt-get -o Acquire::Retries=2 update \\\n"
        "    && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=2 install -y --no-install-recommends \\\n"
        "        ca-certificates texlive-xetex texlive-luatex texlive-fonts-recommended fonts-wqy-microhei biber \\\n"
        "    && rm -rf /var/lib/apt/lists/*\n"
        'RUN python3 -m pip install --no-cache-dir --only-binary=:all: -i "${PYPI_MIRROR}" \\\n'
        "    typst==0.15.2 pypdf==5.9.0\n"
        "RUN python3 - <<'PY'\n"
        "import hashlib, io, platform, shutil, tarfile\n"
        "from pathlib import Path\n"
        "from urllib.request import urlopen\n"
        "machine = platform.machine().lower()\n"
        "mapping = {\n"
        "    'x86_64': ('x86_64', '8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7'),\n"
        "    'amd64': ('x86_64', '8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7'),\n"
        "    'aarch64': ('aarch64', 'b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8'),\n"
        "    'arm64': ('aarch64', 'b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8'),\n"
        "}\n"
        "if machine not in mapping:\n"
        "    raise ValueError(f'Unsupported Tectonic architecture: {machine}')\n"
        "target, expected = mapping[machine]\n"
        "url = f'https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%400.17.0/tectonic-0.17.0-{target}-unknown-linux-musl.tar.gz'\n"
        "with urlopen(url, timeout=90) as r:\n"
        "    archive = r.read(64 * 1024 * 1024)\n"
        "if hashlib.sha256(archive).hexdigest() != expected:\n"
        "    raise ValueError('Tectonic archive checksum mismatch')\n"
        "with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as pkg:\n"
        "    member = pkg.getmember('tectonic')\n"
        "    if not member.isfile() or not member.mode & 0o111:\n"
        "        raise ValueError('Missing Tectonic executable')\n"
        "    dst = Path('/usr/local/bin/tectonic')\n"
        "    with pkg.extractfile(member) as s, dst.open('xb') as d:\n"
        "        shutil.copyfileobj(s, d)\n"
        "    dst.chmod(0o755)\n"
        "PY\n"
        "RUN groupadd -g 10001 sandbox-exec \\\n"
        "    && useradd -m -u 10001 -g 10001 -s /usr/sbin/nologin sandbox-exec \\\n"
        "    && useradd -m -u 1000 -s /bin/bash sciauto \\\n"
        "    && mkdir -p /app /workspace /run/sciauto-ipc \\\n"
        "    && chown sciauto:sciauto /workspace /run/sciauto-ipc\n"
        "WORKDIR /app\n"
        + common_app_install
        + typesetter_check
        + "WORKDIR /workspace\n"
        "EXPOSE 8767\n"
        'CMD ["python3","-B","/app/docker/sandbox_runner.py","--role","typesetter","--port","8767","--workspace","/workspace"]\n'
    )

    return {
        ROLE_DOCKERFILE["workbench"]: workbench_df,
        ROLE_DOCKERFILE["paper"]: paper_df,
        ROLE_DOCKERFILE["science"]: science_df,
        ROLE_DOCKERFILE["typesetter"]: typesetter_df,
    }


def _docker_inputs(runtime: Path, manifest: dict) -> None:
    # Each recipe installs the same wheel, but the workers only execute a subset.
    # Hash its members, not ZIP timestamps, RECORD or the source revision.
    common = {path: sha256_file(runtime / path) for path in (
        "install_runtime.py", "LICENSE", "THIRD_PARTY_NOTICES.md", "third_party/hacl/CPython-LICENSE")}
    with zipfile.ZipFile(runtime / manifest["wheel"]) as wheel:
        files = {name: (wheel.getinfo(name).external_attr >> 16, hashlib.sha256(wheel.read(name)).hexdigest())
                 for name in wheel.namelist()
                 if not name.endswith(".dist-info/RECORD")
                 and (not name.startswith("release/") or name in ("release/images.json", "release/SCIAutoTray.ico"))}
    paper = {k: v for k, v in files.items() if k.startswith(("workbench/", "sciauto/"))
             or k in ("docker/__init__.py", "docker/rpc_http.py")}
    sandbox = {k: v for k, v in files.items() if k.startswith("docker/") or k == "workbench/manuscript_driver.py"}
    members = {"workbench": files, "paper": paper, "science": sandbox, "typesetter": sandbox}
    for role, spec in manifest["roles"].items():
        inputs = [role, manifest["platform"], manifest["version"], spec["dockerfileSHA256"], common, members[role]]
        spec["inputSHA256"] = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def _copy_runtime_assets(repo_root: Path, out_dir: Path) -> None:
    shutil.copyfile(HERE / "local_setup.py", out_dir / "local_setup.py")
    for _, name in ROOT_HELPERS:
        shutil.copyfile(HERE / name, out_dir / name)
    # Freeze both halves of the POSIX CLI contract before packaging on another host.
    (out_dir / "launch.sh").write_bytes((HERE / "launch.sh").read_bytes().replace(b"\r\n", b"\n"))
    shutil.copyfile(HERE / "install_runtime.py", out_dir / "install_runtime.py")
    tray_ico_src = repo_root / "release/SCIAutoTray.ico"
    if not tray_ico_src.is_file():
        raise FileNotFoundError(f"Missing required tray icon asset: {tray_ico_src}")
    shutil.copyfile(tray_ico_src, out_dir / "SCIAutoTray.ico")
    for rel in (
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "third_party/hacl/CPython-LICENSE",
        "third_party/webview2/Microsoft.Web.WebView2.Core.dll",
        "third_party/webview2/Microsoft.Web.WebView2.WinForms.dll",
        "third_party/webview2/WebView2Loader.dll",
        "third_party/webview2/LICENSE.txt",
    ):
        src_rel = repo_root / rel
        if not src_rel.is_file() and rel.startswith("third_party/webview2/"):
            continue
        dst = out_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_rel, dst)


def populate_slim_runtime_dir(
    *,
    repo_root: Path,
    raw_wheel: Path,
    out_dir: Path,
    version: str,
    application_commit: str,
    distribution_commit: str,
    platform: str,
    desktop_tools: Path | None = None,
) -> dict:
    """Create the complete cloud-free MB-scale runtime payload directory."""
    extras = _desktop_files(desktop_tools)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    expected_wheel_name = f"sciauto-{version}-py3-none-any.whl"
    if raw_wheel.name != expected_wheel_name:
        raise ValueError(f"Unexpected wheel filename {raw_wheel.name!r}, expected {expected_wheel_name!r}")

    with zipfile.ZipFile(raw_wheel) as zf:
        meta_name, = [n for n in zf.namelist() if n.endswith(".dist-info/METADATA")]
        if BytesParser().parsebytes(zf.read(meta_name))["Version"] != version:
            raise ValueError("Wheel METADATA version mismatch")

    clean_wheel = out_dir / expected_wheel_name
    wheel_sha = sanitize_runtime_wheel(raw_wheel, clean_wheel, extra=extras)
    _copy_runtime_assets(repo_root, out_dir)

    (out_dir / ".dockerignore").write_text(
        "*\n"
        f"!{expected_wheel_name}\n"
        "!install_runtime.py\n"
        "!LICENSE\n"
        "!THIRD_PARTY_NOTICES.md\n"
        "!third_party/\n"
        "!third_party/hacl/\n"
        "!third_party/hacl/CPython-LICENSE\n"
        "!docker-recipe/\n"
        "!docker-recipe/*\n",
        encoding="utf-8",
    )

    dockerfiles = _render_local_dockerfiles(expected_wheel_name)
    dockerfiles["docker-recipe/Dockerfile.hindsight"] = (HERE / "Dockerfile.hindsight").read_text(encoding="utf-8")
    dockerfile_shas: dict[str, str] = {}
    for rel_path, content in dockerfiles.items():
        df_path = out_dir / rel_path
        df_path.parent.mkdir(parents=True, exist_ok=True)
        # Preserve literal shell and Python heredocs on Windows build hosts.
        if rel_path == "docker-recipe/Dockerfile.hindsight":
            df_path.write_bytes(content.encode("utf-8"))
        else:
            df_path.write_text(content, encoding="utf-8")
        dockerfile_shas[rel_path] = sha256_file(df_path)

    manifest = {
        "schemaVersion": 2,
        "installerMode": "local-self-configuring",
        "cloudRegistryDependency": False,
        # Bump when a release requires irreversible changes to persisted Docker data.
        "dockerDataCompatibility": 1,
        "version": version,
        "applicationCommit": application_commit,
        "distributionCommit": distribution_commit,
        "platform": platform,
        "wheel": expected_wheel_name,
        "wheelSHA256": wheel_sha,
        "wheelBytes": clean_wheel.stat().st_size,
        "desktopTools": dict(DESKTOP_TOOLS) if extras else {},
        "localSetupSHA256": sha256_file(out_dir / "local_setup.py"),
        **{key: sha256_file(out_dir / name) for key, name in ROOT_HELPERS},
        "hindsightRecipeSHA256": dockerfile_shas["docker-recipe/Dockerfile.hindsight"],
        "hindsightImage": "local/sciautomemory:1.1.0-source",
        "unixLauncherSHA256": sha256_file(out_dir / "launch.sh"),
        "installRuntimeSHA256": sha256_file(out_dir / "install_runtime.py"),
        "dockerignoreSHA256": sha256_file(out_dir / ".dockerignore"),
        "trayIcon": "SCIAutoTray.ico",
        "trayIconSHA256": sha256_file(out_dir / "SCIAutoTray.ico"),
        "supportedModes": ["local-python", "local-docker"],
        "roles": {
            "workbench": {
                "required": True,
                "defaultSelected": True,
                "localTag": local_image_tag("workbench", version),
                "dockerfile": ROLE_DOCKERFILE["workbench"],
                "dockerfileSHA256": dockerfile_shas[ROLE_DOCKERFILE["workbench"]],
                "summary": "核心科研工作台与内置轻量 Typst 编译服务",
            },
            "paper": {
                "required": False,
                "defaultSelected": True,
                "localTag": local_image_tag("paper", version),
                "dockerfile": ROLE_DOCKERFILE["paper"],
                "dockerfileSHA256": dockerfile_shas[ROLE_DOCKERFILE["paper"]],
                "summary": "多源学术文献检索与引文核验隔离边车（未选时自动使用工作台本地进程）",
            },
            "science": {
                "required": False,
                "defaultSelected": True,
                "localTag": local_image_tag("science", version),
                "dockerfile": ROLE_DOCKERFILE["science"],
                "dockerfileSHA256": dockerfile_shas[ROLE_DOCKERFILE["science"]],
                "summary": "断网科学计算沙箱（Python NumPy/SciPy/Matplotlib + R）",
            },
            "typesetter": {
                "required": False,
                "defaultSelected": True,
                "localTag": local_image_tag("typesetter", version),
                "dockerfile": ROLE_DOCKERFILE["typesetter"],
                "dockerfileSHA256": dockerfile_shas[ROLE_DOCKERFILE["typesetter"]],
                "summary": "重型学术排版隔离沙箱（XeLaTeX / LuaLaTeX / Tectonic / Typst，按需本地构建）",
            },
        },
        "mirrors": {
            k: {"label": v["label"], "apt": v["APT_MIRROR"], "pypi": v["PYPI_MIRROR"]}
            for k, v in MIRROR_PROFILES.items()
        },
    }
    _docker_inputs(out_dir, manifest)
    (out_dir / "components.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--identity", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--wheel-lock", type=Path, required=True)
    parser.add_argument("--desktop-tools", type=Path, help="Directory of pinned pypdf and tzdata wheels for offline use")
    parser.add_argument("--platform", choices=("linux/amd64", "linux/arm64"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    identity = json.loads(args.identity.read_bytes())
    version = identity["productVersion"]
    commit = identity["applicationCommit"]
    lock = json.loads(args.wheel_lock.read_bytes())
    if lock["applicationCommit"] != commit or args.wheel.name != lock["wheel"] or sha256_file(args.wheel) != lock["wheelSHA256"]:
        raise ValueError("Wheel differs from the frozen application build")

    git = lambda *cmd: sp.check_output(["git", "-C", str(ROOT), *cmd])
    if git("rev-parse", commit + "^{commit}").decode().strip() != commit:
        raise ValueError("Unresolved application commit")
    if tomllib.loads(git("show", commit + ":pyproject.toml").decode())["project"]["version"] != version:
        raise ValueError("pyproject.toml version mismatch")

    populate_slim_runtime_dir(
        repo_root=ROOT,
        raw_wheel=args.wheel,
        out_dir=args.out,
        version=version,
        application_commit=commit,
        distribution_commit=identity.get("distributionCommit", ""),
        platform=args.platform,
        desktop_tools=args.desktop_tools,
    )
    print("Verified slim local-self-configuring runtime", args.platform, version, commit)


if __name__ == "__main__":
    main()
