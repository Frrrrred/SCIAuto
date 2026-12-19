"""Behavioral TDD tests for the lightweight, cloud-independent local-self-configuring installer."""
from __future__ import annotations

import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest import mock
import zipfile

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


class _InstallerTempDir(TemporaryDirectory):
    """WebView2 can briefly keep its private profile open after the test executable exits."""

    @staticmethod
    def _empty_working_directory(root):
        # A WebView2 child may retain the probe's working directory after its
        # contents are gone. Never broaden that exception to an arbitrary tree.
        try:
            if os.name != "nt" or root.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
            return not any(root.iterdir())
        except OSError:
            return False

    def transient_target(self, locked):
        if locked == Path(self.name):
            return self._empty_working_directory(locked)
        # Windows can briefly retain the mapped image of a finished desktop probe.
        probes = {"DraftExit.exe", "HealthBridge.exe", "WorkbenchProbe.exe", "TrialPolicy.exe", "ProfileProbe.exe"}
        if locked.parent == Path(self.name) and locked.name in probes:
            return True
        if locked == Path(self.name) / "win-out" / "SCIAuto-1.0.0-windows-x64.exe":
            return True  # Windows may still hold the exact setup image after --extract-msi.
        state = Path(self.name) / "state-py"
        return any(p.parent == state and re.fullmatch(r"webview2-selftest-[0-9]+", p.name)
                   for p in (locked, *locked.parents))

    def cleanup(self):
        for _ in range(50):
            try:
                return super().cleanup()
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (32, 33, 145) or not exc.filename:
                    raise
                if not self.transient_target(Path(exc.filename)):
                    raise
                time.sleep(0.1)
        super().cleanup()  # A persistent lock must still fail the release test.


class _LayoutTempDir(_InstallerTempDir):
    """Windows can retain the native test image or its working directory briefly after exit."""

    def transient_target(self, locked):
        root = Path(self.name)
        return locked in (root, root / "TrayLayout.exe", root / "BootstrapLayout.exe", root / "Offer.exe")


class LocalSetupInstallerTest(unittest.TestCase):
    def _make_synthetic_wheel(self, out_dir: Path, version: str = "1.0.0") -> Path:
        wheel_path = out_dir / f"sciauto-{version}-py3-none-any.whl"
        files = {
            "sciauto/__init__.py": b'__version__ = "1.0.0"\n',
            "sciauto/test_internal.py": b"raise AssertionError('should be stripped')\n",
            "workbench/__init__.py": b"",
            "workbench/research_mcp_server.py": b"print('mcp')\n",
            "workbench/tests/test_engine.py": b"raise AssertionError('should be stripped')\n",
            "frontend/__init__.py": b"",
            "frontend/local_server.py": b"def main():\n    return 0\n",
            "frontend/open_shell/open-workbench.js": b"export const ok = true;\n",
            "docker/sandbox_runner.py": b"print('sandbox')\n",
            "release/images.json": b"{}\n",
            "release/SCIAutoTray.ico": b"\x00\x00\x01\x00",
            "release/desktop/windows_package.py": b"# build-only script\n",
            "release/desktop/science_bundle.py": (_REPO / "release/desktop/science_bundle.py").read_bytes(),
            f"sciauto-{version}.dist-info/METADATA": (
                f"Metadata-Version: 2.1\nName: sciauto\nVersion: {version}\n"
            ).encode("utf-8"),
            f"sciauto-{version}.dist-info/WHEEL": (
                b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
            ),
            f"sciauto-{version}.dist-info/licenses/third_party/hacl/CPython-LICENSE": b"PSF LICENSE\n",
        }
        record_rows = []
        with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel, data in files.items():
                zf.writestr(rel, data)
                digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
                record_rows.append([rel, f"sha256={digest}", str(len(data))])
            record_name = f"sciauto-{version}.dist-info/RECORD"
            record_rows.append([record_name, "", ""])
            buf = "".join(",".join(r) + "\n" for r in record_rows).encode("utf-8")
            zf.writestr(record_name, buf)
        return wheel_path

    def _synthetic_tools(self, root):
        from release.desktop import build_slim_runtime as build

        pins = {}
        for tool in build.DESKTOP_TOOLS:
            module = tool.split("-")[0]
            wheel = root / tool
            with zipfile.ZipFile(wheel, "w") as z:
                z.writestr(module + "/__init__.py", "source = 'offline'")
            pins[wheel.name] = hashlib.sha256(wheel.read_bytes()).hexdigest()
        self.enterContext(mock.patch.object(build, "DESKTOP_TOOLS", pins))
        return pins

    def test_windows_packaging_blocks_missing_unpinned_and_fictitious_tools(self):
        from types import SimpleNamespace
        from release.desktop import build_slim_runtime as build, windows_package

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = root / "runtime"
            manifest = build.populate_slim_runtime_dir(
                repo_root=_REPO, raw_wheel=self._make_synthetic_wheel(root), out_dir=rt,
                version="1.0.0", application_commit="a"*40, distribution_commit="b"*40, platform="linux/amd64")
            pins = build.DESKTOP_TOOLS
            self.assertEqual({name.split("-")[0] for name in pins}, {"pypdf", "tzdata"})
            for declaration in (None, {}, dict([next(iter(pins.items()))]), dict.fromkeys(pins, "a"*64), pins):
                with self.subTest(declaration=declaration), mock.patch.object(windows_package, "_build_snapshot") as stage:
                    manifest["desktopTools"] = declaration
                    (rt / "components.json").write_text(json.dumps(manifest), "utf8")
                    with self.assertRaisesRegex(ValueError, "desktop tools"):
                        windows_package.build(SimpleNamespace(runtime=rt))
                    stage.assert_not_called()

    def test_new_windows_build_requires_the_same_science_helper_in_both_locations(self):
        from types import SimpleNamespace
        from release.desktop import build_slim_runtime, windows_package

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = root / "runtime"
            self._synthetic_tools(root)
            manifest = build_slim_runtime.populate_slim_runtime_dir(
                repo_root=_REPO, raw_wheel=self._make_synthetic_wheel(root), out_dir=rt, desktop_tools=root,
                version="1.0.0", application_commit="a"*40, distribution_commit="b"*40, platform="linux/amd64")
            for failure in ("missing-key", "different-helper"):
                with self.subTest(failure=failure), mock.patch.object(windows_package, "_build_snapshot") as stage:
                    modified = dict(manifest)
                    if failure == "missing-key":
                        del modified["scienceBundleSHA256"]
                    else:
                        helper = rt / "science_bundle.py"
                        helper.write_bytes(b"# another build\n")
                        modified["scienceBundleSHA256"] = hashlib.sha256(helper.read_bytes()).hexdigest()
                    (rt / "components.json").write_text(json.dumps(modified), "utf-8")
                    with self.assertRaisesRegex(ValueError, "science_bundle.py"):
                        windows_package.build(SimpleNamespace(runtime=rt))
                    stage.assert_not_called()

    def test_desktop_tools_are_verified_before_build_and_load_without_pip(self):
        from release.desktop import build_slim_runtime as build, local_setup

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_synthetic_wheel(root)
            runtime = root / "runtime"
            args = dict(repo_root=_REPO, raw_wheel=source, out_dir=runtime, version="1.0.0",
                        application_commit="a"*40, distribution_commit="b"*40,
                        platform="linux/amd64", desktop_tools=root)
            pins = self._synthetic_tools(root)
            manifest = build.populate_slim_runtime_dir(**args)
            self.assertEqual(manifest["desktopTools"], pins)
            (root / next(iter(pins))).write_bytes(b"invalid")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                build.populate_slim_runtime_dir(**args)
            projects = root / "projects"
            projects.mkdir()
            profile = local_setup.provision_local_python_env(
                runtime_dir=runtime, state_dir=root / "cfg", base_python=Path(sys.executable), projects_dir=projects)
            check = "import pypdf, tzdata; print(pypdf.source, tzdata.source)"
            self.assertEqual(subprocess.check_output(
                [profile["venvPython"], "-IB", "-c", check], text=True).strip(), "offline offline")
            again = local_setup.provision_local_python_env(
                runtime_dir=runtime, state_dir=root / "cfg", base_python=Path(sys.executable), projects_dir=projects)
            self.assertEqual(again["installedRecordSHA256"], profile["installedRecordSHA256"])
            from release.desktop import upgrade_preflight
            upgrade_preflight._runtime(local_setup, runtime)
            index, = Path(profile["venvDir"]).rglob("sciauto_desktop_tools.pth")
            original = index.read_bytes()
            index.write_bytes(b"# locally edited\n")
            with self.assertRaises(ValueError):
                local_setup.provision_local_python_env(
                    runtime_dir=runtime, state_dir=root / "cfg", base_python=Path(sys.executable))
            self.assertEqual(index.read_bytes(), b"# locally edited\n")
            index.write_bytes(original)
            plain = root / "plain"
            build.populate_slim_runtime_dir(**{**args, "desktop_tools": None, "out_dir": plain})
            def switch(folder):
                result = subprocess.run([
                    sys.executable, "-ISB", folder / "local_setup.py", "configure", "--runtime", folder,
                    "--state", root / "cfg", "--mode", "local-python", "--python", sys.executable,
                    "--projects-dir", projects], capture_output=True, timeout=60)
                return result

            removed = switch(plain)
            self.assertEqual(removed.returncode, 0, removed.stderr)
            self.assertFalse(index.exists())
            index.write_bytes(b"# unrelated\n")
            self.assertNotEqual(switch(runtime).returncode, 0)
            self.assertEqual(index.read_bytes(), b"# unrelated\n")
            index.unlink()
            restored = switch(runtime)
            self.assertEqual(restored.returncode, 0, restored.stderr)
            self.assertEqual(index.read_bytes(), original)

    def test_desktop_tools_reject_unverified_startup_paths(self):
        from release.desktop import local_setup as setup
        name = "pypdf-fixture-py3-none-any.whl"
        member = "release/desktop/tools/" + name
        expected = (member + "\n").encode("ascii")
        pins = {name: hashlib.sha256(b"verified").hexdigest()}
        index = "sciauto_desktop_tools.pth"
        with TemporaryDirectory() as tmp:
            wheel = Path(tmp) / "sample.whl"
            for entry, data, payload, tools in [
                (index, b"import sys\n", b"verified", pins),
                (index, b"../other.whl\n", b"verified", pins),
                (index, expected, b"changed", pins),
                (index, expected, b"verified", {}),
                ("other.pth", expected, b"verified", pins),
                (index, expected + expected, b"verified", pins),
                (index, expected, b"verified", {"../other.whl": pins[name]}),
                (None, None, b"verified", pins),
            ]:
                with self.subTest(entry=entry, data=data, tools=tools):
                    with zipfile.ZipFile(wheel, "w") as out:
                        out.writestr(member, payload)
                        if entry:
                            out.writestr(entry, data)
                    with self.assertRaises(ValueError):
                        setup._wheel_files(wheel, desktop_tools=tools)

    def test_sanitize_runtime_wheel_strips_tests_and_dev_files(self):
        from release.desktop.build_slim_runtime import sanitize_runtime_wheel

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "raw").mkdir()
            raw_whl = self._make_synthetic_wheel(root / "raw")
            clean_whl = root / "clean" / raw_whl.name
            clean_whl.parent.mkdir()
            sha = sanitize_runtime_wheel(raw_whl, clean_whl)
            self.assertEqual(sha, hashlib.sha256(clean_whl.read_bytes()).hexdigest())
            with zipfile.ZipFile(clean_whl) as zf:
                self.assertIsNone(zf.testzip())
                names = set(zf.namelist())
                self.assertIn("frontend/open_shell/open-workbench.js", names)
                self.assertIn("workbench/research_mcp_server.py", names)
                self.assertIn("docker/sandbox_runner.py", names)
                self.assertIn("release/SCIAutoTray.ico", names)
                self.assertNotIn("sciauto/test_internal.py", names)
                self.assertNotIn("workbench/tests/test_engine.py", names)
                self.assertNotIn("release/desktop/windows_package.py", names)
                rec_rows = list(
                    csv.reader(zf.read("sciauto-1.0.0.dist-info/RECORD").decode("utf-8").splitlines())
                )
                recorded = {row[0] for row in rec_rows if row}
                self.assertEqual(recorded, names)
                self.assertEqual(len(rec_rows), len(names))
                for name, checksum, size in rec_rows:
                    if name.endswith(".dist-info/RECORD"):
                        self.assertEqual((checksum, size), ("", ""))
                        continue
                    data = zf.read(name)
                    self.assertEqual(size, str(len(data)))
                    self.assertRegex(checksum, r"^sha256=[A-Za-z0-9_-]{43}$")
                    self.assertEqual(base64.urlsafe_b64decode(checksum.removeprefix("sha256=") + "="),
                                     hashlib.sha256(data).digest(), name)

    def test_build_slim_runtime_produces_cloud_free_bundle_without_oci_tars(self):
        from release.desktop.build_slim_runtime import populate_slim_runtime_dir

        repo = Path(__file__).resolve().parents[2]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            raw_dir.mkdir()
            raw_whl = self._make_synthetic_wheel(raw_dir)
            out_dir = root / "slim-runtime"
            manifest = populate_slim_runtime_dir(
                repo_root=repo,
                raw_wheel=raw_whl,
                out_dir=out_dir,
                version="1.0.0",
                application_commit="1ae1530a3533c25d563f7d1f69dbef6bfd61fbb4",
                distribution_commit="d62450557fa7fce31c354dc415042ad8c15b9a29",
                platform="linux/amd64",
            )
            self.assertEqual(manifest["installerMode"], "local-self-configuring")
            published = json.loads((out_dir / "components.json").read_bytes())
            self.assertEqual(published["hindsightImage"], "local/sciautomemory:1.1.0-source")
            wheel_data = (out_dir / published["wheel"]).read_bytes()
            self.assertEqual(published["wheelSHA256"], hashlib.sha256(wheel_data).hexdigest())
            self.assertEqual(published["wheelBytes"], len(wheel_data))
            self.assertEqual(published["applicationCommit"], "1ae1530a3533c25d563f7d1f69dbef6bfd61fbb4")
            self.assertEqual(published["distributionCommit"], "d62450557fa7fce31c354dc415042ad8c15b9a29")
            from release.desktop import local_setup, runtime_payload
            self.assertEqual(local_setup.normalize_roles(None), list(local_setup.CANONICAL_ROLES))
            self.assertEqual(local_setup.normalize_roles("paper"), ["workbench", "paper"])
            self.assertTrue(all(spec["defaultSelected"] for spec in published["roles"].values()))
            helper = out_dir / "environment_bundle.py"
            self.assertEqual(published["environmentBundleSHA256"], hashlib.sha256(helper.read_bytes()).hexdigest())
            for windows in (True, False):
                snapshot = runtime_payload.slim_payload(out_dir, published, windows=windows)
                self.assertEqual(snapshot["environment_bundle.py"], helper.read_bytes())
                for key, name in (("upgradePreflightSHA256", "upgrade_preflight.py"),
                                  ("trialServerSHA256", "trial_server.py")):
                    with self.subTest(windows=windows, helper=name):
                        self.assertIn(name, snapshot.keys())
                        self.assertEqual(snapshot[name], (repo/"release/desktop"/name).read_bytes())
                        self.assertEqual(published[key], hashlib.sha256(snapshot[name]).hexdigest())
            original = helper.read_bytes()
            helper.write_bytes(original + b"# drift\n")
            with self.assertRaisesRegex(ValueError, "environment_bundle"):
                runtime_payload.slim_payload(out_dir, published, windows=True)
            helper.write_bytes(original)
            self.assertFalse(manifest["cloudRegistryDependency"])
            self.assertEqual(manifest["trayIcon"], "SCIAutoTray.ico")
            self.assertEqual(len(manifest["trayIconSHA256"]), 64)
            self.assertEqual(list(out_dir.rglob("*.oci.tar")), [])
            self.assertNotIn(b"\r", (out_dir / "docker-recipe/Dockerfile.hindsight").read_bytes())
            for req in (
                "components.json",
                "SCIAutoTray.ico",
                "local_setup.py",
                "install_runtime.py",
                ".dockerignore",
                "LICENSE",
                "THIRD_PARTY_NOTICES.md",
                "third_party/hacl/CPython-LICENSE",
                "docker-recipe/Dockerfile.workbench",
                "docker-recipe/Dockerfile.paper",
                "docker-recipe/Dockerfile.science",
                "docker-recipe/Dockerfile.typesetter",
                "docker-recipe/Dockerfile.hindsight",
                "installation_check.py",
            ):
                self.assertTrue((out_dir / req).is_file(), f"Missing {req}")
            for file_path in out_dir.rglob("*"):
                if file_path.is_file() and file_path.suffix in {".json", ".py", ".md", ".workbench", ".paper", ".science", ".typesetter", ""}:
                    text = file_path.read_bytes().decode("utf-8", errors="ignore").lower()
                    if file_path.name not in {"THIRD_PARTY_NOTICES.md"}:
                        self.assertNotIn("ghcr.io/frrrrred/sciauto", text, f"Cloud registry reference leaked in {file_path}")

    def test_dynamic_compose_generation_for_role_subsets_and_mirrors(self):
        from release.desktop.local_setup import generate_local_compose, resolve_mirror_args

        minimal = generate_local_compose(selected_roles=["workbench"], version="1.0.0", port=56550)
        self.assertEqual(set(minimal["services"].keys()), {"sciauto-ipc-init", "sciauto-web"})
        web_min = minimal["services"]["sciauto-web"]
        self.assertEqual(set(web_min["depends_on"].keys()), {"sciauto-ipc-init"})
        self.assertEqual(web_min["environment"]["SCIAUTO_PAPER_MCP_URL"], "")
        self.assertEqual(web_min["environment"]["SCIAUTO_SCIENCE_RPC_URL"], "")
        self.assertEqual(web_min["environment"]["SCIAUTO_TYPESETTER_RPC_URL"], "")
        self.assertEqual(web_min["image"], "local/sciauto-workbench:1.0.0")
        self.assertNotIn("ghcr.io", json.dumps(minimal))

        subset = generate_local_compose(
            selected_roles=["workbench", "paper", "typesetter"], version="1.0.0", port=56551
        )
        self.assertEqual(
            set(subset["services"].keys()),
            {"sciauto-ipc-init", "sciauto-web", "sciauto-paper-mcp", "sciauto-typesetter"},
        )
        web_sub = subset["services"]["sciauto-web"]
        self.assertEqual(web_sub["environment"]["SCIAUTO_PAPER_MCP_URL"], "http://sciauto-paper-mcp:8766")
        self.assertEqual(web_sub["environment"]["SCIAUTO_SCIENCE_RPC_URL"], "")
        self.assertEqual(web_sub["environment"]["SCIAUTO_TYPESETTER_RPC_URL"], "http://sciauto-typesetter:8767")

        tuna = resolve_mirror_args("tuna")
        self.assertIn("tsinghua", tuna["APT_MIRROR"])
        self.assertIn("tsinghua", tuna["PYPI_MIRROR"])
        with self.assertRaises(ValueError):
            resolve_mirror_args("unknown-mirror")

    def test_docker_incremental_inputs_and_upgrade(self):
        from release.desktop import build_slim_runtime as build, local_setup as setup

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "runtime"
            state = root / "state"
            wheel = self._make_synthetic_wheel(root)

            def bundle(revision, new_file):
                with zipfile.ZipFile(wheel, "a") as packed:
                    packed.writestr(new_file, revision)
                return build.populate_slim_runtime_dir(
                    repo_root=_REPO, raw_wheel=wheel, out_dir=runtime, version="1.0.0",
                    application_commit=revision, distribution_commit=revision, platform="linux/amd64")

            images, builds = {}, []
            fail = None

            def docker(cmd, **kwargs):
                self.assertEqual(cmd[:3], ["docker", "--host", "test"])
                if cmd[3:5] == ["image", "inspect"]:
                    value = images.get(cmd[-1], "")
                    if cmd[-2] == "{{.Id}}" and value:
                        value = "sha256:" + value
                    return subprocess.CompletedProcess(cmd, int(cmd[-1] not in images), value, "No such image")
                if cmd[3:5] == ["image", "tag"]:
                    if fail == "switch" and cmd[-1] == profile["imageTags"]["science"]:
                        raise subprocess.CalledProcessError(1, cmd)
                    source = cmd[-2]
                    images[cmd[-1]] = source[7:] if source.startswith("sha256:") else images[source]
                    return subprocess.CompletedProcess(cmd, 0)
                if cmd[3:5] == ["image", "rm"]:
                    for name in (arg for arg in cmd[5:] if not arg.startswith("--")):
                        self.assertIn("-build-", name)
                        self.assertEqual(name.endswith("-previous"), "--force" in cmd)
                        images.pop(name)
                    return subprocess.CompletedProcess(cmd, 0)
                self.assertEqual(cmd[3], "build")
                role = Path(cmd[cmd.index("-f") + 1]).suffix[1:]
                builds.append(role)
                if role == fail:
                    raise subprocess.CalledProcessError(1, cmd)
                label = cmd[cmd.index("--label") + 1]
                self.assertEqual(label, "io.sciauto.role-input=" + manifest["roles"][role]["inputSHA256"])
                images[cmd[cmd.index("-t") + 1]] = manifest["applicationCommit"] + "|" + label.split("=")[1]
                return subprocess.CompletedProcess(cmd, 0)

            args = dict(runtime_dir=runtime, state_dir=state, docker_host="test")
            manifest = bundle("one", "workbench/manuscript_driver.py")
            with mock.patch.object(setup, "ensure_host_pair_daemon", return_value=None), \
                    mock.patch.object(setup, "ensure_local_renderer_dist", return_value=None), \
                    mock.patch.object(setup, "_is_port_reachable", return_value=False), \
                    mock.patch.object(setup.subprocess, "run", side_effect=docker):
                profile = setup.provision_local_docker_env(**args, roles=setup.CANONICAL_ROLES)
                self.assertEqual(builds, list(setup.CANONICAL_ROLES))
                self.assertEqual(set(images), set(profile["imageTags"].values()))
                builds.clear()
                compose = state / "compose.active.json"
                original = compose.read_bytes()
                manifest = bundle("two", "frontend/open_shell/style.css")
                update = setup.ensure_local_docker_ready(**args)
                self.assertEqual(builds, ["workbench"])
                self.assertEqual(update["rebuiltRoles"], builds)
                self.assertEqual(update["reusedRoles"], ["paper", "science", "typesetter"])
                self.assertFalse(setup.ensure_local_docker_ready(**args)["rebuilt"])
                builds.clear()
                del images[profile["imageTags"]["paper"]]
                self.assertEqual(setup.ensure_local_docker_ready(**args)["rebuiltRoles"], ["paper"])
                self.assertEqual(builds, ["paper"])
                builds.clear()
                newer = dict(update["profile"], version="1.1.0")
                (state / "setup-profile.json").write_text(json.dumps(newer))
                compose.write_text(original.decode().replace(":1.0.0", ":1.1.0"))
                cached = setup.ensure_local_docker_ready(**args)
                self.assertEqual(cached["profile"]["version"], "1.0.0")
                self.assertEqual(compose.read_bytes(), original)
                self.assertEqual(builds, [])
                manifest = bundle("three", "docker/benchmark_case.py")
                fail = "typesetter"
                before = (state / "setup-profile.json").read_bytes()
                active = {tag: images[tag] for tag in profile["imageTags"].values()}
                with self.assertRaises(subprocess.CalledProcessError):
                    setup.provision_local_docker_env(**args, roles=setup.CANONICAL_ROLES, port=56655)
                self.assertEqual((state / "setup-profile.json").read_bytes(), before)
                self.assertEqual(compose.read_bytes(), original)
                self.assertEqual({tag: images[tag] for tag in active}, active)
                self.assertIn("science", builds)
                self.assertNotIn("paper", builds)
                self.assertEqual(images, active)

                fail = "switch"
                with self.assertRaises(subprocess.CalledProcessError):
                    setup.provision_local_docker_env(**args, roles=setup.CANONICAL_ROLES, port=56655)
                self.assertEqual(images, active)
                fail = None
                replace = os.replace
                def disk_full(src, dst):
                    if dst == state / "setup-profile.json":
                        raise OSError("disk full")
                    replace(src, dst)
                with mock.patch.object(setup.os, "replace", side_effect=disk_full), self.assertRaisesRegex(OSError,"disk full"):
                    setup.provision_local_docker_env(**args, roles=setup.CANONICAL_ROLES, port=56655)
                self.assertEqual(images, active)
                self.assertEqual(compose.read_bytes(), original)
                self.assertEqual((state / "setup-profile.json").read_bytes(), before)

                # Old manifests have no per-role digests. A matching version
                # alone is insufficient, as it was reused for several builds.
                manifest.pop("roles")
                manifest["applicationCommit"] = "two"
                legacy = dict(manifest, imagesBuilt=True)
                def plan():
                    return setup._docker_build_plan(["docker", "--host", "test"], ["workbench"], legacy, manifest)
                web = profile["imageTags"]["workbench"]
                images[web] = "two|"
                self.assertEqual(plan(), [])
                legacy["wheelSHA256"] = "old-wheel"
                self.assertEqual(plan(), ["workbench"])
                legacy.update(manifest)
                images[web] = "one|"
                self.assertEqual(plan(), ["workbench"])
                images[web] = ""
                legacy["applicationCommit"] = manifest["applicationCommit"] = ""
                self.assertEqual(plan(), ["workbench"])

    def test_local_docker_same_version_upgrade_detects_commit_wheel_and_label_drift(self):
        from release.desktop.build_slim_runtime import populate_slim_runtime_dir
        from release.desktop.local_setup import docker_profile_needs_rebuild, provision_local_docker_env

        repo = Path(__file__).resolve().parents[2]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            raw_dir.mkdir()
            raw_whl = self._make_synthetic_wheel(raw_dir)
            runtime_dir = root / "runtime"
            old_commit = "fa9a2fee7438f7c81cca6b3ab6714e4e1d9176b7"
            new_commit = "fd0276ac5dad87da0613e0b77efde7440c185c40"
            manifest_v4 = populate_slim_runtime_dir(
                repo_root=repo,
                raw_wheel=raw_whl,
                out_dir=runtime_dir,
                version="1.0.0",
                application_commit=old_commit,
                distribution_commit="99ac0ced99bdc5e7087baadf9178e77da56fd908",
                platform="linux/amd64",
            )
            state_dir = root / "state"
            profile = provision_local_docker_env(
                runtime_dir=runtime_dir,
                state_dir=state_dir,
                roles=["workbench", "paper"],
                mirror="official",
                port=57043,
                build_now=False,
            )
            self.assertEqual(profile["applicationCommit"], old_commit)
            self.assertEqual(profile["wheelSHA256"], manifest_v4["wheelSHA256"])

            # 1) Deferred build -> must rebuild
            self.assertTrue(
                docker_profile_needs_rebuild(
                    profile,
                    manifest_v4,
                    {"workbench": old_commit, "paper": old_commit},
                )
            )

            # 2) Mark imagesBuilt=True with matching commit, wheelSHA256, and OCI revision labels -> no rebuild
            built_profile = {**profile, "imagesBuilt": True}
            self.assertFalse(
                docker_profile_needs_rebuild(
                    built_profile,
                    manifest_v4,
                    {"workbench": old_commit, "paper": old_commit},
                )
            )

            # 3) Same version 1.0.0 upgraded to new applicationCommit -> must rebuild
            manifest_v5 = {**manifest_v4, "applicationCommit": new_commit}
            self.assertTrue(
                docker_profile_needs_rebuild(
                    built_profile,
                    manifest_v5,
                    {"workbench": old_commit, "paper": old_commit},
                )
            )

            # 4) Same version 1.0.0 upgraded with new wheelSHA256 -> must rebuild
            manifest_new_wheel = {**manifest_v4, "wheelSHA256": "a" * 64}
            self.assertTrue(
                docker_profile_needs_rebuild(
                    built_profile,
                    manifest_new_wheel,
                    {"workbench": old_commit, "paper": old_commit},
                )
            )

            # 5) Profile claims up-to-date, but one local Docker image still has stale OCI revision label -> must rebuild
            self.assertTrue(
                docker_profile_needs_rebuild(
                    {**built_profile, "applicationCommit": new_commit},
                    manifest_v5,
                    {"workbench": new_commit, "paper": old_commit},
                )
            )

    def test_local_python_offline_provisioning_and_profile_persistence(self):
        from release.desktop.build_slim_runtime import populate_slim_runtime_dir
        from release.desktop.local_setup import provision_local_python_env

        repo = Path(__file__).resolve().parents[2]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            raw_dir.mkdir()
            raw_whl = self._make_synthetic_wheel(raw_dir)
            runtime_dir = root / "runtime"
            populate_slim_runtime_dir(
                repo_root=repo,
                raw_wheel=raw_whl,
                out_dir=runtime_dir,
                version="1.0.0",
                application_commit="1ae1530a3533c25d563f7d1f69dbef6bfd61fbb4",
                distribution_commit="d62450557fa7fce31c354dc415042ad8c15b9a29",
                platform="linux/amd64",
            )
            state_dir = root / "state"
            venv_dir = root / "venv"
            projects_dir = root / "projects"
            profile = provision_local_python_env(
                runtime_dir=runtime_dir,
                state_dir=state_dir,
                venv_dir=venv_dir,
                base_python=Path(sys.executable),
                port=56612,
                projects_dir=projects_dir,
            )
            self.assertEqual(profile["mode"], "local-python")
            self.assertEqual(profile["port"], 56612)
            self.assertTrue((state_dir / "setup-profile.json").is_file())
            venv_py = Path(profile["venvPython"])
            self.assertTrue(venv_py.is_file())
            out = subprocess.check_output(
                [
                    str(venv_py),
                    "-Ic",
                    "import importlib.metadata as md, sciauto, frontend.local_server; print(md.version('sciauto'))",
                ],
                encoding="utf-8",
            ).strip()
            self.assertEqual(out, "1.0.0")

    def test_launch_output_local_state_bootstrap_lifecycle(self):
        from sciauto.launch_output import local_state_bootstrap

        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "state" / "browser-url"
            url = "http://127.0.0.1:56543/#tok_abc123"
            with local_state_bootstrap(url, target):
                self.assertTrue(target.is_file())
                self.assertEqual(target.read_text("utf-8").strip(), url)
            self.assertFalse(target.exists())

    def test_runtime_assets_require_the_icon_and_notices_but_allow_partial_webview_inputs(self):
        from release.desktop.build_slim_runtime import _copy_runtime_assets
        with TemporaryDirectory() as tmp:
            repo = Path(tmp)
            out = repo / "out"
            out.mkdir()
            with self.assertRaisesRegex(FileNotFoundError, "SCIAutoTray.ico"):
                _copy_runtime_assets(repo, out)
            for name in ("release/SCIAutoTray.ico", "LICENSE", "third_party/hacl/CPython-LICENSE",
                         "third_party/webview2/LICENSE.txt"):
                source = repo / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(name.encode())
            with self.assertRaisesRegex(FileNotFoundError, "THIRD_PARTY_NOTICES"):
                _copy_runtime_assets(repo, out)
            (repo / "THIRD_PARTY_NOTICES.md").write_bytes(b"notices")
            _copy_runtime_assets(repo, out)
            self.assertEqual((out / "third_party/webview2/LICENSE.txt").read_bytes(),
                             b"third_party/webview2/LICENSE.txt")
            self.assertFalse((out / "third_party/webview2/WebView2Loader.dll").exists())

    def test_trial_entry_compiles_only_with_the_desktop(self):
        from release.desktop import windows_package
        trial = str(_REPO/"release/desktop/Trial.cs")
        self.assertEqual(windows_package.desktop_dependencies().count(trial), 1)
        self.assertNotIn(trial, windows_package.bootstrap_dependencies())

    def test_preflight_and_trial_digest_required_when_declared_and_legacy_omits_unlisted_files(self):
        from release.desktop import build_slim_runtime, runtime_payload
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = root / "runtime"
            manifest = build_slim_runtime.populate_slim_runtime_dir(
                repo_root=_REPO, raw_wheel=self._make_synthetic_wheel(root), out_dir=rt,
                version="1.0.0", application_commit="a"*40, distribution_commit="b"*40, platform="linux/amd64")
            helpers = {"upgradePreflightSHA256":"upgrade_preflight.py", "trialServerSHA256":"trial_server.py"}
            for key,name in helpers.items():
                with self.subTest(name=name):
                    self.assertIn(key,manifest.keys())
                    bad = dict(manifest, **{key:None})
                    (rt/"components.json").write_text(json.dumps(bad),"utf8")
                    with self.assertRaisesRegex(ValueError, name):
                        runtime_payload.slim_payload(rt, bad, windows=True)
                    (rt/"components.json").write_text(json.dumps(manifest),"utf8")
                    data = (rt/name).read_bytes()
                    (rt/name).unlink()
                    with self.assertRaisesRegex(FileNotFoundError, name):
                        runtime_payload.slim_payload(rt, manifest, windows=True)
                    (rt/name).write_bytes(data)
            legacy = {k:v for k,v in manifest.items() if k not in helpers}
            (rt/"components.json").write_text(json.dumps(legacy),"utf8")
            for windows in (True,False):
                payload = runtime_payload.slim_payload(rt, legacy, windows=windows)
                self.assertIn("local_setup.py", payload)
                self.assertTrue(set(helpers.values()).isdisjoint(payload))

    def test_slim_packagers_reject_mixed_components_before_staging(self):
        from types import SimpleNamespace
        from release.desktop import build_slim_runtime, package_unix, windows_package

        with TemporaryDirectory(prefix="科研 打包 ") as tmp:
            root = Path(tmp)
            rt = root / "runtime"
            manifest = build_slim_runtime.populate_slim_runtime_dir(
                repo_root=_REPO, raw_wheel=self._make_synthetic_wheel(root), out_dir=rt,
                version="1.0.0", application_commit="a"*40, distribution_commit="b"*40, platform="linux/amd64")
            args = SimpleNamespace(runtime=rt, work=root/"build", out=root/"output")
            target = root/"staged"
            def reject(name):
                with self.assertRaisesRegex(ValueError, re.escape(name)):
                    package_unix.stage(rt, target, "amd64")
                self.assertFalse(target.exists())
                with self.assertRaisesRegex(ValueError, re.escape(name)):
                    windows_package.build(args)
                self.assertFalse(args.work.exists() or args.out.exists())

            for name in (manifest["wheel"], "install_runtime.py", "local_setup.py",
                         "upgrade_preflight.py", "trial_server.py",
                         ".dockerignore", manifest["roles"]["science"]["dockerfile"]):
                with self.subTest(name=name):
                    original = (rt/name).read_bytes()
                    (rt/name).write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                    reject(name)
                    (rt/name).write_bytes(original)
            icon = (rt/"SCIAutoTray.ico").read_bytes()
            (rt/"SCIAutoTray.ico").write_bytes(b"old")
            with self.assertRaisesRegex(ValueError, "SCIAutoTray.ico"):
                windows_package.build(args)
            self.assertFalse(args.work.exists() or args.out.exists())
            (rt/"SCIAutoTray.ico").write_bytes(icon)
            legacy = {k:v for k,v in manifest.items() if k not in ("schemaVersion", "localSetupSHA256")}
            (rt/"components.json").write_text(json.dumps(legacy), "utf8")
            reject("local_setup.py")
            (rt/"components.json").write_text(json.dumps(dict(manifest, schemaVersion=99)), "utf8")
            reject("schemaVersion")
            roles = manifest["roles"]
            roles["paper"]["dockerfile"] = roles["science"]["dockerfile"]
            (rt/"components.json").write_text(json.dumps(manifest), "utf8")
            reject("paper")

    def test_packaging_keeps_only_declared_recipes_and_pins_the_validated_bytes(self):
        from types import SimpleNamespace
        from release.desktop import build_slim_runtime, windows_package, package_unix
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = root / "runtime"
            self._synthetic_tools(root)
            manifest = build_slim_runtime.populate_slim_runtime_dir(
                repo_root=_REPO, raw_wheel=self._make_synthetic_wheel(root), out_dir=rt, desktop_tools=root,
                version="1.0.0", application_commit="a"*40, distribution_commit="b"*40, platform="linux/amd64")
            (rt/"docker-recipe/Dockerfile.retired").write_bytes(b"obsolete")
            package_unix.stage(rt,root/"unix","amd64")
            def inspect(args, stage, raw):
                (rt/"install_runtime.py").write_bytes(b"changed after preflight")
                self.assertEqual(raw, manifest)
                for dest in (stage, root/"unix"):
                    self.assertFalse((dest/"docker-recipe/Dockerfile.retired").exists())
                    self.assertEqual(hashlib.sha256((dest/"install_runtime.py").read_bytes()).hexdigest(),
                                     raw["installRuntimeSHA256"])
                    self.assertEqual((dest/raw["wheel"]).read_bytes(), (rt/raw["wheel"]).read_bytes())
            with mock.patch.object(windows_package, "_build_snapshot", side_effect=inspect) as compile_stage:
                windows_package.build(SimpleNamespace(runtime=rt))
                compile_stage.assert_called_once()

    def test_unix_stage_pins_setup_and_launcher_to_the_same_snapshot(self):
        from release.desktop import package_unix
        from release.desktop.build_slim_runtime import populate_slim_runtime_dir
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = root / "runtime"
            manifest = populate_slim_runtime_dir(
                repo_root=_REPO, raw_wheel=self._make_synthetic_wheel(root), out_dir=rt,
                version="1.0.0", application_commit="a"*40, distribution_commit="b"*40, platform="linux/amd64")
            source = root / "other-source"
            source.mkdir()
            (source / "local_setup.py").write_bytes(b"wrong version")
            (source / "launch.sh").write_bytes(b"wrong version")
            with mock.patch.object(package_unix, "HERE", source):
                package_unix.stage(rt,root/"dest","amd64")
            shell = (root/"dest"/"launch.sh").read_bytes()
            self.assertIn(b"--apply-project",shell)
            self.assertNotIn(b"\\r",shell)
            self.assertEqual(hashlib.sha256(shell).hexdigest(),manifest["unixLauncherSHA256"])
            for file in ("local_setup.py","launch.sh"):
                original = (rt / file).read_bytes()
                (rt / file).write_bytes(b"stale content")
                target = root / ("bad-" + file)
                with self.subTest(file=file),self.assertRaisesRegex(ValueError,file):
                    package_unix.stage(rt,target,"amd64")
                self.assertFalse(target.exists())
                (rt / file).write_bytes(original)
            # Unpaired older bundles only work with their matching setup source.
            manifest.pop("unixLauncherSHA256")
            (rt/"components.json").write_text(json.dumps(manifest),encoding="utf8")
            package_unix.stage(rt,root/"old","amd64")
            with mock.patch.object(package_unix,"HERE",source), self.assertRaisesRegex(ValueError,"local_setup.py"):
                package_unix.stage(rt,root/"incompatible","amd64")

    def test_unix_stage_slim_runtime_and_debian_copyright(self):
        from release.desktop import package_unix
        from release.desktop.build_slim_runtime import populate_slim_runtime_dir

        repo = Path(__file__).resolve().parents[2]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            raw_dir.mkdir()
            raw_whl = self._make_synthetic_wheel(raw_dir)
            rt = root / "slim-rt"
            populate_slim_runtime_dir(
                repo_root=repo,
                raw_wheel=raw_whl,
                out_dir=rt,
                version="1.0.0",
                application_commit="1ae1530a3533c25d563f7d1f69dbef6bfd61fbb4",
                distribution_commit="d62450557fa7fce31c354dc415042ad8c15b9a29",
                platform="linux/amd64",
            )
            staged = root / "staged"
            ver = package_unix.stage(rt, staged, "amd64")
            self.assertEqual(ver, "1.0.0")
            self.assertEqual(list(staged.rglob("*.oci.tar")), [])
            for req in (
                "sciauto-1.0.0-py3-none-any.whl",
                "local_setup.py",
                "install_runtime.py",
                ".dockerignore",
                "components.json",
                "launch.sh",
                "third_party/hacl/CPython-LICENSE",
                "docker-recipe/Dockerfile.workbench",
                "docker-recipe/Dockerfile.paper",
                "docker-recipe/Dockerfile.science",
                "docker-recipe/Dockerfile.typesetter",
                "docker-recipe/Dockerfile.hindsight",
                "installation_check.py",
            ):
                self.assertTrue((staged / req).is_file(), f"Missing staged file {req}")
            copyright_txt = package_unix.debian_copyright(rt)
            self.assertIn("/opt/sciauto/THIRD_PARTY_NOTICES.md", copyright_txt)
            self.assertIn("/opt/sciauto/third_party/hacl/CPython-LICENSE", copyright_txt)
            self.assertNotIn("*.oci.tar", copyright_txt)

    @unittest.skipUnless(sys.platform == "win32", "Windows WebView2 sharing violations")
    def test_installer_cleanup_only_retries_transient_webview_locks(self):
        from unittest.mock import patch

        with TemporaryDirectory() as tmp:
            files = _InstallerTempDir()
            self.addCleanup(files.cleanup)
            path = Path(files.name) / "win-out" / "SCIAuto-1.0.0-windows-x64.exe"
            self.assertTrue(files.transient_target(path))
            self.assertFalse(files.transient_target(Path(tmp) / "win-out" / path.name))
            self.assertFalse(files.transient_target(path.with_name("other.exe")))

        for folder, transient in (("webview2-selftest-123", True), ("webview2-selftest-123", False), ("projects", False)):
            with self.subTest(folder=folder, transient=transient):
                tmp = _InstallerTempDir()
                self.addCleanup(tmp.cleanup)
                locked = Path(tmp.name) / "state-py" / folder / "EBWebView" / "Network" / "pending.tmp"
                locked.parent.mkdir(parents=True)
                with locked.open("w") as handle, patch("time.sleep") as wait:
                    if transient:
                        wait.side_effect = lambda _: handle.close()
                        tmp.cleanup()
                        wait.assert_called()
                        self.assertFalse(Path(tmp.name).exists())
                    else:
                        with self.assertRaises(PermissionError):
                            tmp.cleanup()
                        self.assertEqual(wait.called, folder != "projects")

    @unittest.skipUnless(sys.platform == "win32", "Windows working directory locks")
    def test_probe_cleanup_retries_only_its_empty_root_and_reports_a_persistent_lock(self):
        tmp = _InstallerTempDir()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        child = root / "nested"
        child.mkdir()
        self.assertFalse(tmp.transient_target(root))
        self.assertFalse(tmp.transient_target(child))
        self.assertFalse(tmp.transient_target(root.parent))
        # Process creation may return before the child opens its working directory.
        hold = "import os,sys; print(os.getcwd(), flush=True); sys.stdin.read()"
        with subprocess.Popen([sys.executable, "-I", "-B", "-S", "-X", "utf8", "-c", hold],
                              cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              creationflags=subprocess.CREATE_NO_WINDOW) as owner:
            self.assertEqual(Path(owner.stdout.readline().decode("utf8").rstrip()), root)
            with mock.patch("time.sleep") as wait:
                with self.assertRaises(PermissionError):
                    tmp.cleanup()
                self.assertEqual(50, wait.call_count)
            self.assertFalse(child.exists())
            attrs = mock.Mock(st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            with mock.patch.object(Path, "lstat", return_value=attrs):
                self.assertFalse(tmp.transient_target(root))
            with mock.patch.object(Path, "iterdir", side_effect=PermissionError):
                self.assertFalse(tmp.transient_target(root))
            with mock.patch("time.sleep", side_effect=lambda _: owner.communicate(timeout=15)) as wait:
                tmp.cleanup()
                wait.assert_called()
        self.assertFalse(root.exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows probe image locks")
    def test_probe_cleanup_retries_only_its_own_executable_and_never_ignores_a_lock(self):
        for name, transient in (("DraftExit.exe", True), ("HealthBridge.exe", True),
                                ("TrialPolicy.exe", True), ("ProfileProbe.exe", True),
                                ("other/TrialPolicy.exe", False), ("other/ProfileProbe.exe", False),
                                ("WorkbenchProbe.exe", True), ("other.exe", False),
                                ("other/DraftExit.exe", False)):
            with self.subTest(name=name):
                tmp = _InstallerTempDir()
                self.addCleanup(tmp.cleanup)
                path = Path(tmp.name) / name
                path.parent.mkdir(exist_ok=True)
                with path.open("w"), mock.patch("time.sleep") as wait:
                    with self.assertRaises(PermissionError):
                        tmp.cleanup()
                    self.assertEqual(wait.called, transient)
                if transient:
                    with path.open("w") as handle, mock.patch("time.sleep", side_effect=lambda _: handle.close()):
                        tmp.cleanup()
                    self.assertFalse(Path(tmp.name).exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows Forms layout test")
    def test_windows_native_layouts(self):
        """Render the real controls with isolated state and no installer or backend."""
        from release.desktop.windows_package import bootstrap_dependencies, desktop_dependencies
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        icon = _REPO / "release/SCIAutoTray.ico"
        with _LayoutTempDir() as tmp:
            root = Path(tmp)
            shutil.copy2(icon, root)
            refs = []
            for dll in (_REPO / "third_party/webview2").glob("Microsoft.*.dll"):
                refs.append("/reference:" + str(shutil.copy2(dll, root)))
            for name, main in (("Bootstrap", "BootstrapLayout"), ("Desktop", "TrayLayout")):
                with self.subTest(main=main):
                    exe = root / (main + ".exe")
                    subprocess.run([
                        str(csc), "/nologo", "/platform:x64", "/codepage:65001", "/main:" + main,
                        "/reference:System.Core.dll", "/reference:System.Drawing.dll",
                        "/reference:System.Windows.Forms.dll", "/reference:System.Web.Extensions.dll",
                        *(refs if name == "Desktop" else []), "/win32icon:" + str(icon), "/out:" + str(exe),
                        *(desktop_dependencies() if name == "Desktop" else [
                            *bootstrap_dependencies(), str(_REPO / "release/tests/UserRegistrationTests.cs"),
                        ]),
                        str(_REPO / "release/desktop" / (name + ".cs")),
                        str(_REPO / "release/tests" / (main + ".cs")),
                    ], check=True, timeout=30)
                    # Native controls use absolute output paths. Do not leave their helpers holding
                    # a Windows working-directory handle on the short-lived capture folder.
                    env = None
                    if main == "TrayLayout":
                        env = dict(os.environ, SCIAUTO_TEST_PYTHON=sys.executable,
                                   SCIAUTO_TEST_TRAY_SERVER=str(Path(__file__).with_name("tray_probe_server.py").resolve()))
                    check = subprocess.run([str(exe), tmp], cwd=root.parent, env=env, capture_output=True, timeout=30)
                    self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            for image in ("ready", "compact", "installing", "configure", "error", "tray", "tray-offline",
                          "workspaces", "python", "docker", "tray-docker"):
                self.assertTrue((root / (image + ".png")).read_bytes().startswith(b"\x89PNG"), image)

    @unittest.skipUnless(sys.platform == "win32", "Windows installer compilation test")
    def test_windows_package_builds_slim_exe_and_desktop_cli_setup_works(self):
        from release.desktop import windows_package
        from release.desktop.build_slim_runtime import populate_slim_runtime_dir

        repo = Path(__file__).resolve().parents[2]
        with _InstallerTempDir() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw"
            raw_dir.mkdir()
            raw_whl = self._make_synthetic_wheel(raw_dir)
            rt = root / "slim-rt"
            self._synthetic_tools(root)
            populate_slim_runtime_dir(
                repo_root=repo,
                raw_wheel=raw_whl,
                out_dir=rt,
                desktop_tools=root,
                version="1.0.0",
                application_commit="1ae1530a3533c25d563f7d1f69dbef6bfd61fbb4",
                distribution_commit="d62450557fa7fce31c354dc415042ad8c15b9a29",
                platform="linux/amd64",
            )
            work_dir = root / "win-work"
            out_dir = root / "win-out"
            windows_package.main(["--runtime", str(rt), "--work", str(work_dir), "--out", str(out_dir)])
            exe = out_dir / "SCIAuto-1.0.0-windows-x64.exe"
            with zipfile.ZipFile(out_dir / "SCIAuto-1.0.0-windows-x64-quick.zip") as quick:
                for relative in ("SCIAuto.exe", "SCIAutoAskPass.exe", "WebView2Loader.dll", "SCIAutoTray.ico", "components.json",
                                 "local_setup.py", "environment_bundle.py", "install_runtime.py", "third_party/webview2/LICENSE.txt"):
                    self.assertIn("SCIAuto/" + relative, quick.namelist())
                self.assertEqual(quick.read("SCIAuto/SCIAuto.exe"), (work_dir / "SCIAuto.exe").read_bytes())
                self.assertFalse(any(p.endswith(".msi") or p.endswith("Bootstrap.exe") for p in quick.namelist()))
                self.assertEqual(quick.read("SCIAuto/components.json"), (rt / "components.json").read_bytes())
                for name in ("upgrade_preflight.py", "trial_server.py"):
                    self.assertEqual(quick.read("SCIAuto/"+name), (rt/name).read_bytes())
                expected = {p.removeprefix("SCIAuto/"): hashlib.sha256(quick.read(p)).hexdigest()
                            for p in quick.namelist()}
                index = (work_dir / "installed.sha256").read_text(encoding="utf8").splitlines()
                self.assertEqual({row[66:]: row[:64] for row in index}, expected)
            self.assertTrue(exe.is_file())
            self.assertLess(exe.stat().st_size, 5 * 1024 * 1024)

            # Test the extraction-only API against every file in the portable ZIP.
            self.assertTrue((work_dir / "portable.index").is_file())
            portable = root / "portable test"
            launch = [str(exe), "--extract-quick", str(portable) + os.sep]
            subprocess.run(launch, check=True, timeout=25)
            actual = {p.relative_to(portable).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in portable.rglob("*") if p.is_file()}
            self.assertEqual(actual, expected)
            marker = portable / "SCIAuto.exe"
            marker.write_bytes(b"existing")
            self.assertNotEqual(subprocess.run(launch, timeout=25).returncode, 0)
            self.assertEqual(marker.read_bytes(), b"existing")

            msi_extracted = root / "extracted.msi"
            subprocess.run([str(exe), "--extract-msi", str(msi_extracted)], check=True)
            self.assertTrue(msi_extracted.is_file())
            self.assertEqual(msi_extracted.read_bytes(), (work_dir / "SCIAuto.msi").read_bytes())

            import gc
            import msilib

            db = msilib.OpenDatabase(str(msi_extracted), msilib.MSIDBOPEN_READONLY)
            view_files = None
            view_sc = None
            rec = None
            try:
                app_version = db.OpenView("SELECT `Version` FROM `File` WHERE `File`='SCIAuto.exe'")
                app_version.Execute(None)
                self.assertEqual(app_version.Fetch().GetString(1), "1.0.0.0")
                app_version.Close()
                del app_version  # msilib views retain the MSI handle until released.
                view_files = db.OpenView("SELECT FileName FROM File")
                view_files.Execute(None)
                msi_files = set()
                while True:
                    rec = view_files.Fetch()
                    if not rec:
                        break
                    raw_name = rec.GetString(1)
                    msi_files.add(raw_name.split("|", 1)[-1])
                view_files.Close()
                for wv_dll in (
                    "Microsoft.Web.WebView2.Core.dll",
                    "Microsoft.Web.WebView2.WinForms.dll",
                    "WebView2Loader.dll",
                ):
                    self.assertIn(wv_dll, msi_files)
                    self.assertTrue((work_dir / wv_dll).is_file(), f"Missing {wv_dll} in work_dir")

                self.assertIn("environment_bundle.py", msi_files)
                self.assertIn("installation_check.py", msi_files)
                self.assertIn("upgrade_preflight.py", msi_files)
                self.assertIn("trial_server.py", msi_files)
                self.assertIn("Dockerfile.hindsight", msi_files)
                view_sc = db.OpenView("SELECT Shortcut, Directory_ FROM Shortcut")
                view_sc.Execute(None)
                shortcut_dirs = {}
                while True:
                    rec = view_sc.Fetch()
                    if not rec:
                        break
                    shortcut_dirs[rec.GetString(1)] = rec.GetString(2)
                view_sc.Close()
                self.assertEqual(shortcut_dirs.get("OpenApp"), "MenuDir")
                self.assertEqual(shortcut_dirs.get("DesktopApp"), "DesktopFolder")
            finally:
                if view_files is not None:
                    try:
                        view_files.Close()
                    except Exception:
                        pass
                if view_sc is not None:
                    try:
                        view_sc.Close()
                    except Exception:
                        pass
                db.Close()
                del rec, view_files, view_sc, db
                gc.collect()

            desktop_exe = work_dir / "SCIAuto.exe"
            self.assertTrue(desktop_exe.is_file())
            bootstrap_ver_cs = (work_dir / "Bootstrap.version.cs").read_text("utf-8")
            self.assertIn('[assembly: AssemblyDescription("{', bootstrap_ver_cs)

            # Copy compiled SCIAuto.exe and WebView2 runtime assemblies into runtime dir to test installed layout directly
            installed_dir = root / "installed-app"
            shutil.copytree(rt, installed_dir)
            shutil.copyfile(desktop_exe, installed_dir / "SCIAuto.exe")
            for wv_dll in (
                "Microsoft.Web.WebView2.Core.dll",
                "Microsoft.Web.WebView2.WinForms.dll",
                "WebView2Loader.dll",
            ):
                shutil.copyfile(work_dir / wv_dll, installed_dir / wv_dll)

            # 1) Configure local-docker (deferred build) purely via C# SCIAuto.exe without needing Docker daemon
            state_docker = root / "state-docker"
            env_docker = dict(os.environ, SCIAUTO_DESKTOP_STATE=str(state_docker))
            subprocess.run(
                [
                    str(installed_dir / "SCIAuto.exe"),
                    "--configure",
                    "--quiet",
                    "--mode=local-docker",
                    "--roles=workbench,paper",
                    "--mirror=tuna",
                    "--port=56631",
                    "--defer-build",
                ],
                env=env_docker,
                check=True,
            )
            prof_docker = json.loads((state_docker / "setup-profile.json").read_text("utf-8"))
            rt_manifest = json.loads((installed_dir / "components.json").read_text("utf-8"))
            self.assertEqual(prof_docker["mode"], "local-docker")
            self.assertEqual(prof_docker["roles"], ["workbench", "paper"])
            self.assertEqual(prof_docker["mirror"], "tuna")
            self.assertEqual(prof_docker["wheelSHA256"], rt_manifest["wheelSHA256"])
            tray_docker = json.loads(
                subprocess.check_output(
                    [str(installed_dir / "SCIAuto.exe"), "--tray-self-test"],
                    env=env_docker,
                    encoding="utf-8",
                    timeout=10,
                ).strip()
            )
            self.assertTrue(tray_docker["profileNeedsDockerRebuild"])
            compose_active = json.loads((state_docker / "compose.active.json").read_text("utf-8"))
            self.assertEqual(
                set(compose_active["services"].keys()),
                {"sciauto-ipc-init", "sciauto-web", "sciauto-paper-mcp"},
            )
            self.assertNotIn("ghcr.io", json.dumps(compose_active))
            from release.desktop.local_setup import generate_local_compose
            self.assertEqual(compose_active, generate_local_compose(
                prof_docker["roles"], version=rt_manifest["version"], port=56631))

            # 2) Configure local-python via SCIAuto.exe
            state_py = root / "state-py"
            env_py = dict(os.environ, SCIAUTO_DESKTOP_STATE=str(state_py))
            subprocess.run(
                [
                    str(installed_dir / "SCIAuto.exe"),
                    "--configure",
                    "--quiet",
                    "--mode=local-python",
                    f"--python={sys.executable}",
                    "--port=56632",
                    f"--library={root / 'proj-py'}",
                ],
                env=env_py,
                check=True,
            )
            prof_py = json.loads((state_py / "setup-profile.json").read_text("utf-8"))
            self.assertEqual(prof_py["mode"], "local-python")
            self.assertTrue(Path(prof_py["venvPython"]).is_file())

            # 3) Verify non-blocking Windows System Tray self-test & --stop lifecycle
            tray_proc = subprocess.run(
                [str(installed_dir / "SCIAuto.exe"), "--tray-self-test"],
                env=env_py,
                capture_output=True,
                encoding="utf-8",
                timeout=10,
                check=True,
            )
            tray_report = json.loads(tray_proc.stdout.strip())
            self.assertTrue(tray_report["ok"])
            self.assertTrue(tray_report["iconFilePresent"])
            self.assertGreater(tray_report["iconWidth"], 0)
            self.assertGreater(tray_report["iconHeight"], 0)
            self.assertLessEqual(tray_report["tooltipLength"], 63)
            self.assertIn("Python :56632", tray_report["tooltip"])
            self.assertTrue(tray_report.get("liveHealthProbed"))
            self.assertIn(tray_report["serviceStatus"], ("运行中", "未启动"))
            self.assertEqual(tray_report["menuTopCount"], 9)
            self.assertEqual(tray_report["workspaceMenuCount"], 7)
            self.assertEqual(tray_report["menuActionCount"], 15)
            self.assertCountEqual(tray_report["workspaceRoutes"], [
                "/", "/mission-control", "/images", "/hosts", "/agents", "/skills", "/lab", "/manuscript", "/settings",
            ])
            self.assertCountEqual(tray_report["menuLabels"], [
                "打开工作台", "总控与自动化", "图像与矢量", "主机与终端", "智能体", "技能", "工作流", "文稿",
                "设置", "项目目录", "运行日志", "运行环境…", "重启服务", "退出桌面端", "停止服务并退出",
            ])
            self.assertEqual(tray_report.get("wizardTheme"), "dark-studio-#171717")
            self.assertEqual(tray_report.get("wizardCardBackColor"), "#212121")
            self.assertEqual(tray_report["routedLabUrl"], "http://127.0.0.1:56543/lab#tok_selftest")
            self.assertTrue(bool(tray_report.get("desktopName")))
            self.assertTrue(tray_report.get("desktopScopedIsolation"))

            # 4) Verify standalone native WebView2 desktop window self-test (no external browser)
            win_proc = subprocess.run(
                [str(installed_dir / "SCIAuto.exe"), "--window-self-test"],
                env=env_py,
                capture_output=True,
                encoding="utf-8",
                timeout=25,
                check=False,
            )
            self.assertEqual(win_proc.returncode, 0, win_proc.stdout + win_proc.stderr)
            win_report = json.loads(win_proc.stdout.strip())
            self.assertTrue(win_report["ok"], win_report)
            self.assertTrue(win_report["nativeWindow"])
            self.assertFalse(win_report["opensExternalBrowserByDefault"])
            self.assertTrue(win_report["immersiveDarkTitleBar"])
            self.assertTrue(win_report["iconLoaded"])
            self.assertTrue(win_report["coreWebView2Initialized"])
            self.assertTrue(win_report["wizardDispatchSTA"])
            self.assertTrue(bool(win_report["webview2RuntimeVersion"]))
            self.assertTrue(bool(win_report.get("desktopName")))
            self.assertTrue(win_report.get("webViewUserDataIsolated"))
            self.assertGreaterEqual(win_report["windowWidth"], 960)
            self.assertGreaterEqual(win_report["windowHeight"], 640)
            self.assertFalse(win_report["defaultContextMenusEnabled"])
            self.assertFalse(win_report["browserAcceleratorKeysEnabled"])
            self.assertFalse(win_report["devToolsEnabled"])
            self.assertTrue(win_report["desktopBridgeInjectedOnLoopback"])
            self.assertTrue(win_report["desktopBridgeBlockedOffLoopback"])
            self.assertTrue(win_report["fullscreenExitBeforeTrayHideVerified"])

            # 5) Verify --devtools opt-in enables developer tools without enabling default browser giveaways by default
            win_dev_proc = subprocess.run(
                [str(installed_dir / "SCIAuto.exe"), "--window-self-test", "--devtools"],
                env=env_py,
                capture_output=True,
                encoding="utf-8",
                timeout=25,
                check=False,
            )
            self.assertEqual(win_dev_proc.returncode, 0, win_dev_proc.stdout + win_dev_proc.stderr)
            win_dev_report = json.loads(win_dev_proc.stdout.strip())
            self.assertTrue(win_dev_report["ok"], win_dev_report)
            self.assertTrue(win_dev_report["devToolsEnabled"])
            self.assertFalse(win_dev_report["defaultContextMenusEnabled"])

            subprocess.run(
                [str(installed_dir / "SCIAuto.exe"), "--stop"],
                env=env_py,
                timeout=10,
                check=True,
            )

    def test_generate_local_compose_mounts_local_dist_dir_readonly_when_present(self):
        from release.desktop.local_setup import generate_local_compose

        with TemporaryDirectory() as tmp:
            dist_dir = Path(tmp) / "local-dist"
            dist_dir.mkdir()
            (dist_dir / "index.html").write_text("<!doctype html><title>SCIAuto</title>", encoding="utf-8")

            composed = generate_local_compose(["workbench", "paper"], version="1.0.0", port=57043, dist_dir=dist_dir)
            web_svc = composed["services"]["sciauto-web"]
            self.assertEqual(web_svc["environment"]["SCIAUTO_DIST_DIR"], "/opt/sciauto-dist")
            self.assertIn(f"{dist_dir.resolve().as_posix()}:/opt/sciauto-dist:ro", web_svc["volumes"])

            clean_open = generate_local_compose(["workbench"], version="1.0.0", port=57043, dist_dir=None)
            self.assertNotIn("SCIAUTO_DIST_DIR", clean_open["services"]["sciauto-web"]["environment"])


if __name__ == "__main__":
    unittest.main()
