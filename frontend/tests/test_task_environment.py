"""Only missing task runtimes should offer an environment-management shortcut."""
import subprocess
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from local_notebook import Notebook, Slot
from local_research import compile_snapshot
from workbench.plot_data import DataError


def restricted_runtime():
    return dict(binary="docker", cli=["docker"], image="pinned-test", hostFallbackAllowed=False)


class TaskEnvironment(TestCase):
    def test_compiler_failure_is_distinct_from_source_or_bibliography_errors(self):
        for message, expected in [
            ("缺少排版工具 xelatex", "tex_typst"), ("缺少排版工具 typst", "tex_typst"),
            ("缺少排版工具 biber", None), ("! missing input main.tex", None),
            ("第 12 行缺少排版工具 typst", None),
        ]:
            with self.subTest(message=message), patch("local_research.engine", side_effect=DataError(message)):
                result = compile_snapshot("typ" if message.endswith("typst") else "tex", "draft", None)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"]["message"], message)
                self.assertEqual(result["error"].get("dependency"), expected)

    @patch("workbench.research_engine.resolve_method_runtime", return_value=restricted_runtime())
    def test_compile_dependency_only_for_unavailable_docker(self, _):
        for error, expected in [
            (FileNotFoundError(), "docker"),
            (subprocess.CompletedProcess([], 1, stderr=b"Cannot connect to the Docker daemon"), "docker"),
            (subprocess.CompletedProcess([], 1, stderr=b"unexpected compiler fault"), None),
        ]:
            with patch("workbench.research_engine.subprocess.run", side_effect=[error]) as launch:
                result = compile_snapshot("tex", "draft", None)
                self.assertEqual(result["error"].get("dependency"), expected)
                self.assertEqual(launch.call_count, 1)

    @patch("workbench.interactive_kernel.resolve_notebook_runtime", return_value=restricted_runtime())
    def test_notebook_distinguishes_image_and_daemon_failures_from_other_errors(self, _):
        for detail, dependency in [
            (b"Error response from daemon: No such image: sha256:missing", "docker"),
            (b"failed to connect to the docker API at npipe", "docker"),
            (b"invalid value for --memory", None),
        ]:
            book = Notebook(Mock(), Mock(), Slot(threading.Event()))
            failure = subprocess.CompletedProcess([], 1, stdout=b"", stderr=detail)
            with self.subTest(detail=detail), patch("workbench.column_notebook.subprocess.run", return_value=failure), \
                    patch("workbench.interactive_kernel.subprocess.Popen") as launch:
                result = book.calculate("1+1")
                self.assertEqual(result["status"], "unconfirmed")
                self.assertEqual(result.get("dependency"), dependency)
                self.assertIn(detail.decode(), result["message"])
                launch.assert_not_called()

    @patch("workbench.interactive_kernel.resolve_notebook_runtime", return_value=restricted_runtime())
    def test_notebook_lost_cli_after_create_still_checks_cleanup(self, _):
        book = Notebook(Mock(), Mock(), Slot(threading.Event()))
        with patch("workbench.interactive_kernel.create_container", return_value="a"*64), \
                patch("workbench.interactive_kernel.subprocess.Popen", side_effect=FileNotFoundError()) as launch, \
                patch("workbench.interactive_kernel.remove_container") as remove:
            result = book.calculate("1+1")
        remove.assert_called_once_with("a"*64, cli=["docker"])
        launch.assert_called_once()
        self.assertEqual(result["status"], "unconfirmed")
        self.assertEqual(result.get("dependency"), "docker")

    @patch("workbench.interactive_kernel.resolve_notebook_runtime", return_value=restricted_runtime())
    def test_notebook_missing_docker_is_unconfirmed_and_does_not_retry_on_host(self, _):
        book = Notebook(Mock(), Mock(), Slot(threading.Event()))
        with patch("workbench.interactive_kernel.create_container", side_effect=FileNotFoundError()), \
                patch("workbench.interactive_kernel.subprocess.Popen") as launch:
            result = book.calculate("1+1")
        launch.assert_not_called()
        self.assertEqual(result["status"], "unconfirmed")
        self.assertEqual(result.get("dependency"), "docker")
        self.assertIn("Docker", result["message"])
        with patch.object(book.slot.kernel, "execute", side_effect=FileNotFoundError("data.csv")):
            self.assertNotIn("dependency", book.calculate("1+1"))
