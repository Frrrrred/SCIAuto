"""Desktop science state, using synthetic wheels and non-executable stand-ins only."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from release.desktop import runtime_payload, science_bundle as science, upgrade_preflight
from release.tests.test_science_bundle import wheel
from workbench import capability_matrix, paper2agent_factory, runtime_paths


class DesktopScience(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="科学 组件 "))).resolve()
        self.state = self.root / "state"
        self.state.mkdir()
        self.enterContext(patch.dict(os.environ, {
            "SCIAUTO_BROWSER_URL_FILE": str(self.state / "browser-url"),
            "SCIAUTO_PYTHON": "", "SCIAUTO_CONTAINER_MODE": "",
        }))
        self.enterContext(patch.object(science, "_run", side_effect=self.fake_child))
        self.installations = []
        self.probe_works = True
        self.source = self.root / "source"
        self.source.mkdir()
        for name in sorted(science.SCIENCE):
            wheel(self.source, name)
        self.kit = self.root / "kit"
        self.digest = science.export_bundle(self.source, self.kit, trusted=True)["sha256"]
        self.proof = self.root / "kit.science-trust.json"

    def fake_child(self, folder, command, phase):
        if "venv" in command:
            env = Path(command[-1])
            self.installations.append(env)
            python = env / science.INTERPRETER
            python.parent.mkdir()
            python.write_bytes(b"stand-in")
            (env / "pyvenv.cfg").write_bytes(b"isolated")
        if "-c" in command:
            names = sorted(science.SCIENCE) if self.probe_works else []
            return json.dumps(dict.fromkeys(names, "1.0")).encode()
        return b""

    def command(self, action, *, expect=True, trust=True, digest=None, automatic=False, proof=None, expected=None):
        args = ["desktop", action, "--state", str(self.state)]
        if action in ("verify", "import"):
            args += ["--bundle", str(self.kit)]
        if action in ("verify", "import", "activate", "check") and not automatic:
            args += ["--sha256", digest or self.digest]
        if proof is not None:
            args += ["--verification-file", str(proof)]
        if expected is not None:
            args += ["--expected-sha256", expected]
        if action == "import" and trust:
            args += ["--trusted-wheels"]
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                science.main(args)
                code = 0
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, 0 if expect else 1, (out.getvalue(), err.getvalue()))
        reply = json.loads(out.getvalue())
        self.assertEqual((reply["ok"], reply["action"]), (expect, action))
        self.assertNotIn(str(self.root), json.dumps(reply, ensure_ascii=False))
        self.assertNotIn(str(self.root), err.getvalue())
        self.assertNotRegex(reply["message"] + err.getvalue(), r"SHA|哈希|摘要|[a-f0-9]{64}")
        if expect and action == "import":
            self.assertIn("PROGRESS ", err.getvalue())
        return reply

    def test_custom_package_requires_independently_chosen_file_even_if_adjacent(self):
        reply = self.command("verify", automatic=True, expect=False)
        self.assertEqual(reply["errorCode"], "verification_required")
        self.assertFalse(self.installations)
        verified = self.command("verify", automatic=True, proof=self.proof)
        self.assertEqual(verified["trustSource"], "file")
        self.command("import", automatic=True, proof=self.proof, expect=False)
        self.command("import", automatic=True, expected=self.digest, expect=False)
        self.assertFalse(self.installations)
        installed = self.command("import", automatic=True, proof=self.proof, expected=verified["sha256"])
        self.assertEqual(installed["trustSource"], "file")
        self.assertEqual(installed["profile"], verified["profile"])
        self.assertRegex(installed["candidateName"], r"^科研环境 \d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        selected = self.command("activate")
        self.assertEqual(selected["activeName"], installed["candidateName"])
        self.assertEqual(self.command("reset")["activeName"], "")

    def test_built_in_trust_and_wheel_mismatch(self):
        with patch.object(science, "BUILTIN_MANIFESTS", {self.digest}):
            verified = self.command("verify", automatic=True)
            self.assertEqual(verified["trustSource"], "builtin")
            self.command("import", automatic=True, expected="f" * 64, expect=False)
            self.command("import", automatic=True, expected=self.digest, trust=False, expect=False)
            self.assertFalse(self.installations)
            installed = self.command("import", automatic=True, expected=verified["sha256"])
            self.assertEqual(installed["trustSource"], "builtin")
            self.assertEqual(installed["packages"], 4)
            next(self.kit.glob("*.whl")).write_bytes(b"corrupt")
            self.command("import", automatic=True, expected=self.digest, expect=False)
            self.assertEqual(len(self.installations), 1)

    def test_reject_self_proof_and_replacement_of_both_kit_and_proof(self):
        verified = self.command("verify", automatic=True, proof=self.proof)
        inside = self.kit / self.proof.name
        inside.write_bytes(self.proof.read_bytes())
        failure = self.command("verify", automatic=True, proof=inside, expect=False)
        self.assertIn("包外", failure["message"])
        wheel(self.source, "extra")
        self.kit = self.root / "replacement"
        other = science.export_bundle(self.source, self.kit, trusted=True)["sha256"]
        self.assertNotEqual(other, verified["sha256"])
        self.command("verify", automatic=True, proof=self.proof, expect=False)
        replacement = self.root / "replacement.science-trust.json"
        self.command("import", automatic=True, proof=replacement, expected=verified["sha256"], expect=False)
        self.assertFalse(self.installations)

    def activate(self):
        self.assertFalse(self.command("import")["selected"])
        self.assertEqual(runtime_paths.execution_python(), sys.executable)
        self.assertTrue(self.command("activate")["active"])
        return self.installations[-1] / science.INTERPRETER

    def test_desktop_control_and_real_runtime_selection_without_original_media(self):
        self.assertEqual(self.command("status")["status"], "missing")
        self.assertEqual(self.command("verify")["packages"], 4)
        self.assertFalse(self.installations)
        initial = runtime_paths.python_launcher_stamp()
        selected = self.activate()
        self.kit.rename(self.root / "offline")
        self.assertEqual(self.command("check")["status"], "active")
        self.assertEqual(paper2agent_factory.select_python_runtime(), str(selected))
        self.assertNotEqual(runtime_paths.python_launcher_stamp(), initial)
        with patch.object(capability_matrix, "_host_report", return_value={}) as probe:
            self.assertEqual(capability_matrix.python_report()["scienceSelection"], "managed")
            probe.assert_called_once_with(str(selected))
        self.assertEqual(self.command("reset")["status"], "ready")
        self.assertEqual(runtime_paths.execution_python(), sys.executable)
        self.assertEqual(runtime_paths.python_launcher_stamp(), initial)
        self.assertTrue(selected.exists())

    def test_bad_digest_untrusted_or_wrong_candidate_stops_before_launch(self):
        self.command("import", expect=False, trust=False)
        self.command("import", expect=False, digest="0" * 64)
        self.assertFalse(self.installations)
        self.command("import")
        with patch.object(science, "_run", side_effect=AssertionError("stale candidate launched")):
            self.command("activate", expect=False, digest="0" * 64)
            self.command("check", expect=False, digest="0" * 64)
        self.assertFalse(self.command("status")["active"])

    def test_failed_retry_preserves_active_and_replacement_needs_new_choice(self):
        old = self.activate()
        previous = self.digest
        wheel(self.source, "extra")
        self.kit = self.root / "update"
        self.digest = science.export_bundle(self.source, self.kit, trusted=True)["sha256"]
        self.command("import", expect=False)
        self.assertEqual(runtime_paths.execution_python(), str(old))
        self.assertFalse((self.installations[-1] / science.READY).exists())
        self.assertTrue(self.command("status")["selected"])
        with patch.object(science, "_probe", return_value=dict(linearSolve=True, png=True, notebookRoundTrip=False)):
            fresh = self.command("import")
            self.assertFalse(fresh["selected"])
            self.assertTrue(fresh["active"])
            self.assertEqual(fresh["status"], "ready")
            self.assertEqual(fresh["activeSha256"], previous)
            self.assertEqual(fresh["candidateSha256"], self.digest)
            self.command("check", digest=previous, expect=False)
            self.assertEqual(self.command("check")["activeSha256"], previous)
            self.assertEqual(runtime_paths.execution_python(), str(old))
            self.assertEqual(self.command("activate")["activeSha256"], self.digest)
        self.assertNotEqual(runtime_paths.execution_python(), str(old))
        self.assertTrue(old.exists())

    def test_broken_candidate_is_independent_of_previous_active_environment(self):
        old = self.activate()
        previous = self.digest
        wheel(self.source, "extra")
        self.kit = self.root / "new"
        self.digest = science.export_bundle(self.source, self.kit, trusted=True)["sha256"]
        with patch.object(science, "_probe", return_value={}):
            self.command("import")
        self.command("check", expect=False)
        reply = self.command("status")
        self.assertEqual(reply["status"], "broken")
        self.assertTrue(reply["active"])
        self.assertEqual((reply["activeSha256"], reply["candidateSha256"]), (previous, self.digest))
        self.assertEqual(runtime_paths.execution_python(), str(old))
        with patch.dict(os.environ, SCIAUTO_PYTHON=str(self.root / "override")):
            overridden = self.command("status")
            self.assertEqual(overridden["activeSha256"], previous)
            self.assertFalse(overridden["active"])

    def test_override_and_non_desktop_mode(self):
        self.activate()
        with patch.dict(os.environ, SCIAUTO_PYTHON=str(self.root / "explicit")):
            reply = self.command("status")
            self.assertTrue(reply["overridden"] and reply["selected"])
            self.assertFalse(reply["active"])
            self.assertEqual(reply["status"], "ready")
            self.assertEqual(runtime_paths.locate_science_python(), str(self.root / "explicit"))
        with patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="1"):
            self.assertEqual(runtime_paths.execution_python(), sys.executable)
        with patch.dict(os.environ, SCIAUTO_BROWSER_URL_FILE="", SCIAUTO_DESKTOP_STATE=""):
            self.assertEqual(runtime_paths.execution_python(), sys.executable)

    def test_modified_launcher_fails_closed_then_safe_reset(self):
        selected = self.activate()
        selected.write_bytes(b"substituted")
        with patch.object(science, "_run", side_effect=AssertionError("untrusted launcher ran")):
            status = self.command("status")
            self.assertEqual(status["status"], "broken")
            self.assertEqual(status["activeSha256"], self.digest)
            self.assertFalse(status["active"])
            self.command("check", expect=False)
            self.command("activate", expect=False)
            self.assertEqual(capability_matrix.python_report()["scienceSelection"], "invalid")
            with self.assertRaises(FileNotFoundError):
                runtime_paths.execution_python()
            self.command("reset")
            self.assertEqual(runtime_paths.execution_python(), sys.executable)

    def test_replace_invalid_active_launcher_without_reusing_it(self):
        self.activate().write_bytes(b"substituted")
        fresh = self.command("import")
        self.assertTrue(fresh["installed"])
        self.assertFalse(fresh["active"])
        self.assertEqual(fresh["sha256"], self.digest)
        self.assertTrue(self.command("activate")["selected"])
        self.assertEqual(runtime_paths.execution_python(), str(self.installations[-1] / science.INTERPRETER))

    def test_failed_probe_blocks_new_jobs_until_explicit_successful_recheck(self):
        selected = self.activate()
        self.probe_works = False
        self.command("check", expect=False)
        self.assertEqual(self.command("status")["status"], "broken")
        with self.assertRaises(FileNotFoundError):
            runtime_paths.execution_python()
        self.probe_works = True
        self.assertTrue(self.command("check")["active"])
        self.assertEqual(runtime_paths.execution_python(), str(selected))

    def test_missing_desktop_state_and_unrelated_browser_marker_preserve_previous_defaults(self):
        self.activate()
        with patch.dict(os.environ, SCIAUTO_BROWSER_URL_FILE=str(self.state / "other"), SCIAUTO_DESKTOP_STATE=""):
            self.assertEqual(runtime_paths.execution_python(), sys.executable)
        with patch.dict(os.environ, SCIAUTO_BROWSER_URL_FILE="", SCIAUTO_DESKTOP_STATE=str(self.root / "unused")):
            self.assertEqual(runtime_paths.execution_python(), sys.executable)

    def test_ocr_fast_cache_follows_switch_and_failed_check_within_same_second(self):
        from workbench import research_engine as engine

        runtime = dict(cli=["unused"], image="test", hostFallbackAllowed=True)
        with patch.object(engine, "_OCR_PROBE_CACHE", {}), patch.object(engine.time, "monotonic", return_value=2), \
                patch.object(engine, "resolve_method_runtime", return_value=runtime), \
                patch.object(engine, "_inspect_cached_container_image", return_value=None), \
                patch.object(engine.scan_driver, "_first_version_line", return_value="test"), \
                patch.object(engine, "_collect_tessdata_stamps", return_value=({}, ())), \
                patch.object(engine, "_probe_pillow_in_python", return_value="test") as probe:
            original = engine.probe_active_ocr_identity()
            self.assertEqual(engine.probe_active_ocr_identity(), original)
            self.assertEqual(probe.call_count, 1)
            selected = self.activate()
            active = engine.probe_active_ocr_identity()
            self.assertEqual(active["python"], str(selected))
            self.assertNotEqual(active["expectedRecipe"], original["expectedRecipe"])
            self.probe_works = False
            self.command("check", expect=False)
            invalid = engine.probe_active_ocr_identity()
            self.assertEqual(invalid["backend"], "invalid")
            self.assertNotIn("expectedRecipe", invalid)
            self.assertEqual(probe.call_count, 2)
            self.command("reset")
            self.assertEqual(engine.probe_active_ocr_identity(), original)

    def test_real_agent_dispatch_honors_activated_and_reset_interpreters(self):
        from workbench import agent_tools as tools, container_rpc

        project = self.root / "experiment"
        project.mkdir()
        ctx = tools.ToolContext(project, "chat", "job", call_id="test")
        with patch.object(container_rpc, "can_use_project_sandbox", return_value=False), \
                patch.object(tools, "_host_has_real_scancel", return_value=False), \
                patch.object(tools, "_ensure_capability_shim_dir", return_value=str(self.root)), \
                patch.object(tools, "_run_guarded_process", return_value=(0, "3\n", "")) as run:
            selected = self.activate()
            for name, args in [
                ("run_python", {"code": "print(3)"}),
                ("notebook_cell", {"notebook_path": "results.ipynb", "code": "print(3)"}),
                ("run_command", {"argv": ["python3", "-c", "print(3)"]}),
            ]:
                result = tools._HANDLERS["sciauto_" + name](ctx, args)
                self.assertTrue(result["ok"])
                self.assertEqual(run.call_args.args[0][0], str(selected))
            self.command("reset")
            tools._HANDLERS["sciauto_run_python"](ctx, {"code": "print(3)"})
            self.assertEqual(run.call_args.args[0][0], sys.executable)

    def test_desktop_mutations_are_serialized(self):
        with science._desktop_writer(self.state):
            self.command("import", expect=False)
            self.assertEqual(self.command("status")["status"], "missing")
        self.command("import")
        self.assertEqual(len(self.installations), 1)

    def test_manifest_checks_helper_if_present_and_supports_pre_r15(self):
        key, name = "scienceBundleSHA256", "science_bundle.py"
        self.assertIn((key, name), runtime_payload.ROOT_HELPERS)
        self.assertEqual(upgrade_preflight._ARTIFACTS[key], name)
        self.assertNotIn(name, dict(runtime_payload._declared_digests({})))
        self.assertEqual(dict(runtime_payload._declared_digests({key: "a" * 64}))[name], "a" * 64)
