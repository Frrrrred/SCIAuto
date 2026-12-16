"""Exercise the generated installation checks without Docker or external requests."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import tarfile
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from release.desktop.build_slim_runtime import _render_local_dockerfiles
from release.desktop.local_setup import ROLE_DOCKERFILE


def recipes():
    files = _render_local_dockerfiles("sciauto-1.0.0-py3-none-any.whl")
    return {role: files[path] for role, path in ROLE_DOCKERFILE.items()}


def check(role):
    marker = "RUN --network=none python3 -I -B - <<'SCIAUTO_CHECK'\n"
    return recipes()[role].split(marker, 1)[1].split("\nSCIAUTO_CHECK\n", 1)[0]


def download():
    return recipes()["typesetter"].split("RUN python3 - <<'PY'\n", 1)[1].split("\nPY\n", 1)[0]


class FreshRecipes(TestCase):
    def test_same_pinned_base_and_real_entry_point_checked_after_wheel_install(self):
        base = set()
        for role, recipe in recipes().items():
            with self.subTest(role=role):
                base.add(recipe.splitlines()[0])
                self.assertRegex(recipe.splitlines()[0], r"^ARG PYTHON_BASE=python:3\.12-slim@sha256:[a-f0-9]{64}$")
                self.assertIn("FROM ${PYTHON_BASE}", recipe)
                user = "sandbox-exec" if role in ("science", "typesetter") else "sciauto"
                after_install = recipe.split("&& rm -rf /tmp/sciauto-dist", 1)[1]
                checks = after_install.split("USER " + user + "\n", 1)[1].split("EXPOSE", 1)[0]
                self.assertIn("RUN --network=none python3 -m pip check", checks)
                self.assertIn(" --help", checks)
                self.assertIn(check(role), checks)
                compile(check(role), role, "exec")
                if user == "sandbox-exec":
                    self.assertIn("USER root\n", checks)
                    self.assertGreater(recipe.index("NO_PROXY="), recipe.rindex("pip install"))
        self.assertEqual(len(base), 1)

    def test_checked_paper_image_exposes_real_search_tool(self):
        exec(check("paper"), {})
        with patch("workbench.research_mcp_server.MCP_TOOLS", []):
            with self.assertRaisesRegex(RuntimeError, "paper_search"):
                exec(check("paper"), {})

    def test_typesetter_tools_must_run_under_the_unprivileged_worker(self):
        worker = recipes()["typesetter"].split("USER sandbox-exec\n", 1)[1].split("USER root\n", 1)[0]
        for name in ("tectonic", "lualatex", "biber"):
            self.assertIn(name + " --version", worker)

    def test_service_checks_fail_when_installed_web_assets_are_incomplete(self):
        from types import SimpleNamespace
        import sys
        from frontend.local_server import local_assets

        modules = {name: SimpleNamespace() for name in ("nibabel", "numpy", "pydicom", "typst")}
        modules["pypdf"] = SimpleNamespace(PdfReader=None)
        with patch.dict(sys.modules, modules), patch.object(local_assets, "open_shell_files", return_value={"index.html": b"ok"}):
            with self.assertRaisesRegex(RuntimeError, "workbench assets"):
                exec(check("workbench"), {})

    def test_sandbox_check_rejects_failed_r_analysis_and_empty_pdf(self):
        def fail_r(root, payload, default_role):
            if payload["kind"] == "r":
                return {"ok": False, "stderr": "R unavailable"}
            return {"ok": True}

        with patch("docker.sandbox_runner.execute_sandbox_payload", side_effect=fail_r):
            with self.assertRaisesRegex(RuntimeError, "R unavailable"):
                exec(check("science"), {})
        with patch("docker.sandbox_runner.execute_sandbox_payload", return_value={"ok": True, "pdfBase64": ""}):
            with self.assertRaisesRegex(RuntimeError, "PDF"):
                exec(check("typesetter"), {})

    def test_typst_readback_allows_font_spacing_but_checks_the_text(self):
        from types import SimpleNamespace
        import sys
        with patch("docker.sandbox_runner.execute_sandbox_payload", return_value={"ok": True, "pdfBase64": "JVBERi0="}):
            for text in ("SCIA uto ", "wrong"):
                reader = lambda stream: SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: text)])
                with patch.dict(sys.modules, {"pypdf": SimpleNamespace(PdfReader=reader)}):
                    if text == "wrong":
                        with self.assertRaisesRegex(RuntimeError, "readback"):
                            exec(check("typesetter"), {})
                    else:
                        exec(check("typesetter"), {})

    def test_download_errors_cannot_produce_healthy_typesetter_build(self):
        with patch("platform.machine", return_value="x86_64"), patch("urllib.request.urlopen", side_effect=OSError("offline")):
            with self.assertRaisesRegex(OSError, "offline"):
                exec(download(), {})
        with patch("platform.machine", return_value="arm64"), patch("urllib.request.urlopen", return_value=BytesIO(b"wrong")):
            with self.assertRaisesRegex(ValueError, "checksum"):
                exec(download(), {})
        with patch("platform.machine", return_value="unknown"), patch("urllib.request.urlopen") as fetch:
            with self.assertRaisesRegex(ValueError, "architecture"):
                exec(download(), {})
            fetch.assert_not_called()

    @staticmethod
    def _test_archive(temp, *, kind=tarfile.REGTYPE, mode=0o755):
        stream = BytesIO()
        with tarfile.open(mode="w:gz", fileobj=stream) as archive:
            member = tarfile.TarInfo("tectonic")
            member.size, member.mode, member.type = 4, mode, kind
            archive.addfile(member, BytesIO(b"test"))
        data = stream.getvalue()
        dest = Path(temp) / "tectonic"
        script = re.sub("[a-f0-9]{64}", sha256(data).hexdigest(), download())
        script = script.replace("/usr/local/bin/tectonic", dest.as_posix())
        return script, data, dest

    def test_tectonic_archive_must_contain_a_regular_executable(self):
        for invalid in (dict(mode=0o644), dict(kind=tarfile.DIRTYPE)):
            with self.subTest(invalid=invalid), TemporaryDirectory() as temp:
                script, data, dest = self._test_archive(temp, **invalid)
                with patch("platform.machine", return_value="arm64"), patch("urllib.request.urlopen", return_value=BytesIO(data)):
                    with self.assertRaisesRegex(ValueError, "executable"):
                        exec(script, {})
                self.assertFalse(dest.exists())

    def test_both_architectures_install_only_the_verified_tectonic_binary(self):
        for arch, expected in (("amd64", "x86_64"), ("aarch64", "aarch64")):
            with self.subTest(arch=arch), TemporaryDirectory() as temp:
                script, data, dest = self._test_archive(temp)
                with patch("platform.machine", return_value=arch), patch("urllib.request.urlopen", return_value=BytesIO(data)) as fetch:
                    exec(script, {})
                self.assertIn(f"-{expected}-unknown-linux-musl", fetch.call_args.args[0])
                self.assertEqual(dest.read_bytes(), b"test")
