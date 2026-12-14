"""Exercise laboratory routing using disposable projects and offline evidence."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library


class LaboratoryResources(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())) / "lib", [])
        project = self.lib.create("Local fixture")
        self.key, self.root = project["id"], Path(project["workdir"])
        self.chat = self.lib.new_chat(self.key)["id"]

    def call(self, op, **args):
        return self.lib.lab_resources(self.key, "r16-" + op, args)

    def test_local_science_image_check_is_explicit_read_only_and_never_pulls(self):
        pinned = "sha256:" + "3" * 64
        with patch.dict(os.environ, SCIAUTO_IMAGE_SCIENCE_NOTEBOOK=pinned, SCIAUTO_CONTAINER_MODE="",
                        DOCKER_HOST="tcp://remote.invalid:2375", DOCKER_CONTEXT="other"), \
             patch("workbench.runtime_paths.find_tool", return_value="docker"), \
             patch("workbench.process_monitor.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, pinned + "\n", "")
            result = self.call("doctor", action="science-image")
            self.assertEqual("ready", result.get("state"))
            self.assertEqual(pinned, result["imageId"])
            self.assertEqual(1, run.call_count)
            command = run.call_args.args[0]
            self.assertEqual(["docker", "image", "inspect"], command[:3])
            self.assertIn(pinned, command)
            self.assertNotIn("DOCKER_CONTEXT", run.call_args.kwargs["env"])
            self.assertTrue(run.call_args.kwargs["env"]["DOCKER_HOST"].startswith(("npipe:", "unix:")))
            for code, out, err, expected in [
                (1, "", "No such image: something", "missing"),
                (1, "", "access denied private detail", "offline"),
                (0, "bad-id", "", "invalid"),
                (0, "sha256:" + "1" * 64, "", "invalid"),
            ]:
                run.return_value = subprocess.CompletedProcess([], code, out, err)
                result = self.call("doctor", action="science-image")
                self.assertEqual(expected, result["state"])
                self.assertNotIn("private", str(result))
                self.assertNotIn("imageId", result)
            run.side_effect = subprocess.TimeoutExpired(["docker"], 5)
            self.assertEqual("offline", self.call("doctor", action="science-image")["state"])

    def test_image_probe_guides_access_denials_and_windows_container_mode_without_changing_engine(self):
        with patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="", SCIAUTO_IMAGE_SCIENCE_NOTEBOOK="sha256:"+"4"*64), \
             patch("workbench.runtime_paths.find_tool", return_value="docker"), \
             patch("workbench.process_monitor.sys.platform", "win32"), \
             patch("workbench.process_monitor.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 1, "", "Access is denied. private detail")
            result = self.call("doctor", action="science-image")
            self.assertEqual("permission", result.get("cause"))
            self.assertNotIn("private", str(result))
            self.assertEqual(1, run.call_count)
            missing = subprocess.CompletedProcess([], 1, "", "No such image: local")
            for mode, expected in (("windows", "windows"), ("linux", "missing"), ("", "missing")):
                run.side_effect = [missing, subprocess.CompletedProcess([], 0, mode, "")]
                result = self.call("doctor", action="science-image")
                self.assertEqual(expected, result["state"])
                self.assertEqual(["docker", "version", "--format", "{{.Server.Os}}"], run.call_args.args[0])
                self.assertTrue(run.call_args.kwargs["env"]["DOCKER_HOST"].startswith(("npipe:", "unix:")))
                self.assertNotIn("imageId", result)
            run.side_effect = [missing, subprocess.TimeoutExpired(["docker"], 2)]
            self.assertEqual("missing", self.call("doctor", action="science-image")["state"])
            run.side_effect = [missing, subprocess.CompletedProcess([], 1, "windows", "error")]
            self.assertEqual("missing", self.call("doctor", action="science-image")["state"])
            with patch("workbench.process_monitor.sys.platform", "linux"):
                run.side_effect = [missing]
                self.assertEqual("missing", self.call("doctor", action="science-image")["state"])

    def test_science_image_probe_skips_container_missing_docker_and_invalid_config(self):
        with patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="1"), \
             patch("workbench.runtime_paths.find_tool", return_value=None) as which, \
             patch("workbench.process_monitor.subprocess.run") as run:
            self.assertEqual("unsupported", self.call("doctor", action="science-image").get("state"))
            os.environ["SCIAUTO_CONTAINER_MODE"] = ""
            self.assertEqual("unavailable", self.call("doctor", action="science-image")["state"])
            which.return_value = "docker"
            os.environ["SCIAUTO_IMAGE_SCIENCE_NOTEBOOK"] = "sha256:bad"
            self.assertEqual("invalid", self.call("doctor", action="science-image")["state"])
            run.assert_not_called()

    def test_invalid_handoff_never_maintains_a_document_or_changes_preferences(self):
        before = self.lib.preferences()
        for args in (dict(action="maintian"), dict(action="set-auto", enabled="false"),
                     dict(action="set-auto"), dict(action="maintain", utilization=True)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.call("handoff", chat=self.chat, **args)
        self.assertFalse((self.root / "Process.md").exists())
        self.assertEqual(self.lib.preferences(), before)

    def test_explicit_handoff_disable_is_persistent(self):
        result = self.call("handoff", action="set-auto", enabled=False)
        self.assertIs(result["autoHandoffEnabled"], False)
        self.assertEqual(result["version"], self.lib.preferences()["version"])
        self.assertFalse(self.call("handoff", chat=self.chat, action="maintain")["autoHandoffEnabled"])

    def test_malformed_write_flags_cannot_modify_a_previewed_source(self):
        path = self.root / "paper.md"
        initial = b"We provide a comprehensive overview of the results.\n"
        path.write_bytes(initial)
        args = dict(action="humanize", path=path.name)
        preview = self.call("academic", apply=False, **args)
        with self.assertRaises(ValueError):
            self.call("academic", apply="false", preview=preview["preview"], **args)
        self.assertEqual(path.read_bytes(), initial)

    def test_text_only_apply_never_reports_a_successful_file_edit(self):
        for action in ("clean-cot", "humanize"):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.call("academic", action=action, text="An example.", apply=True)
            self.assertTrue(self.call("academic", action=action, text="An example.", apply=False)["ok"])

    def test_targeted_rubric_has_only_the_requested_dimensions(self):
        result = self.call("academic", action="paper-card", title="Study", notes="The data are public.",
                           mode="targeted", dimensions=["reproducibility"], claims=["The data are public."],
                           scholars=["J. Smith"])
        rubric = result["scholarRubric"]
        self.assertEqual([d["id"] for d in rubric["dimensions"]], ["reproducibility"])
        self.assertEqual(rubric["mode"], "targeted")
        self.assertEqual(result["claims"], ["The data are public."])
        self.assertEqual(result["scholarComparison"][0]["scholar"], "J. Smith")

    def test_invalid_paper_card_cannot_be_scored_as_individual_characters(self):
        for opts in (dict(claims="single claim"), dict(scholars="A. Author"), dict(claims=[None]),
                     dict(mode="targeted", dimensions=["unknown"]), dict(assessments="incorrect")):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.call("academic", action="paper-card", title="Study", notes="Initial notes", **opts)

    def test_paper_card_respects_the_requested_protocol_and_validates_history(self):
        args = dict(action="paper-card", title="Study", notes="Methods", paperId="10.1234/paper")
        protocol = self.call("academic", **args)["scholarRubric"]["protocol"]
        self.assertEqual(self.call("academic", protocol=protocol, **args)["scholarRubric"]["protocol"], protocol)
        for bad in (dict(protocol="comparative-v1"), dict(historical="wrong"), dict(historical=[]),
                    dict(historical={"dimensions": {}}), dict(historical={"dimensions": [None]})):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.call("academic", **args, **bad)

    def test_archived_assessments_require_chat_paper_and_text_quote(self):
        args = dict(action="paper-card", title="Study", notes="Methods")
        ref = dict(noteId="note-id", quote="Methods", edition="v1", anchor="method-1")
        for chat, paper, quote in (("", "doi", "Methods"), (self.chat, "", "Methods"), (self.chat, "doi", 42)):
            assessment = {"novelty": {"source": dict(ref, quote=quote), "score": 4}}
            with self.subTest(chat=chat, paper=paper, quote=quote), self.assertRaises(ValueError):
                self.call("academic", **args, chat=chat, paperId=paper, assessments=assessment)

    def test_invalid_reproduction_reference_reports_a_request_error(self):
        for ref in ("text", ["invalid"], dict(run="other")):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                self.call("academic", action="rigor-repro", runId="selected", evidence=ref, apply=False)

    def test_malformed_clone_option_never_dispatches_a_copy(self):
        with patch.object(self.lib, "clone_project") as clone:
            with self.assertRaises(ValueError):
                self.call("project-ops", action="clone", name="other", includeHistory="false")
            clone.assert_not_called()
            self.call("project-ops", action="clone-project", title="copy", includeHistory=False)
            clone.assert_called_once_with(self.key, "copy", include_history=False)

    def test_invalid_monitor_action_does_not_return_a_snapshot(self):
        with patch("workbench.process_monitor.snapshot_all_pools", return_value={"pools": []}) as snapshot:
            with self.assertRaises(ValueError):
                self.call("process-monitor", action="stpo")
            snapshot.assert_not_called()
            self.assertEqual(self.call("process-monitor"), {"pools": []})

    def test_mentions_resolve_project_files_to_relative_paths(self):
        (self.root / "dataset.md").write_text("synthetic", encoding="utf-8")
        result = self.call("mentions", chat=self.chat, scope="file", query="dataset", limit=1)
        self.assertEqual([entry["path"] for entry in result["items"]], ["dataset.md"])

    def test_empty_graph_and_missing_side_chat_model_stay_offline(self):
        self.assertEqual(self.call("dag", chat=self.chat), {"nodes": [], "edges": []})
        result = self.call("side-chat", chat=self.chat, question="Explain")
        self.assertTrue(result["ephemeral"])
        self.assertIs(result["available"], False)
