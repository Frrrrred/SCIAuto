"""Portable execution defaults under a synthetic profile and inherited shell."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workbench import harness_rules, paper2agent_factory, runtime_paths


class PortableInterpreter(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.app = self.launcher(root / "SCIAuto 专用")
        self.home = root / "用户"
        self.enterContext(patch.object(sys, "executable", str(self.app)))
        self.enterContext(patch.dict(os.environ, {
            "SCIAUTO_HOME": str(self.home), "CONDA_PREFIX": "", "SCIAUTO_PYTHON": "",
        }))

    @staticmethod
    def launcher(folder):
        path = folder / ("python.exe" if os.name == "nt" else "bin/python")
        path.parent.mkdir(parents=True)
        path.touch()
        return path

    def assert_selection(self, expected):
        self.assertEqual(runtime_paths.locate_science_python(), str(expected))
        self.assertEqual(runtime_paths.execution_python(), str(expected))
        self.assertEqual(paper2agent_factory.select_python_runtime(), str(expected))

    def test_inherited_conda_does_not_override_the_running_app(self):
        for root in (self.home / "anaconda3", self.home / "envs" / "nested"):
            with self.subTest(root=root):
                self.launcher(root)
                os.environ["CONDA_PREFIX"] = str(root)
                self.assert_selection(self.app)

    def test_previous_named_environment_is_not_selected_implicitly(self):
        self.launcher(self.home / "miniconda3" / "envs" / "research-sci")
        self.assert_selection(self.app)

    def test_explicit_interpreter_precedes_shell_and_keeps_venv_spelling(self):
        other = self.home / "envs" / "active"
        self.launcher(other)
        chosen = self.launcher(self.home / "selected project" / ".venv")
        os.environ.update(SCIAUTO_PYTHON=f"  {chosen}  ", CONDA_PREFIX=str(other))
        with patch.object(Path, "resolve", side_effect=AssertionError("lost venv identity")):
            self.assert_selection(chosen)

    def test_bad_explicit_interpreter_never_falls_back(self):
        os.environ["SCIAUTO_PYTHON"] = str(self.home / "missing")
        for locate in (runtime_paths.execution_python, paper2agent_factory.select_python_runtime):
            with self.subTest(locate=locate), self.assertRaisesRegex(FileNotFoundError, "SCIAUTO_PYTHON"):
                locate()


class PortableGuidance(unittest.TestCase):
    def test_personal_paths_and_plugin_names_are_not_runtime_instructions(self):
        for stage in harness_rules.TRIGGERS:
            text = harness_rules.prompt("research review, browser handoff", stage)
            for personal in ("C:/Users/", "sciautoharness/SKILL.md", "ego-browser", "context-hygiene.md"):
                with self.subTest(stage=stage, personal=personal):
                    self.assertNotIn(personal, text)

    def test_unbound_chat_does_not_require_harness_or_assume_a_personal_controller(self):
        text = harness_rules.prompt("review a research dataset and delegate a web page check")
        for marker in ("[H05]", "[H06]", "[H12]", "[H13]", "[H16]", "[H24]", "[H37]"):
            self.assertNotIn(marker, text)
        for marker in ("[G01]", "[G05]", "[G10]", "[H01]", "[H29]", "[H31]", "[E04]"):
            self.assertIn(marker, text)

    def test_bound_chat_retains_harness_lifecycle_and_review(self):
        text = harness_rules.prompt("verify results and delegate", "execution")
        for marker in ("[G03]", "[H13]", "[H16]", "[H24]", "[H25]", "[H31]", "[H35]"):
            self.assertIn(marker, text)
        self.assertIn("final-human approval", text)
        self.assertIn("active run identity", text)
