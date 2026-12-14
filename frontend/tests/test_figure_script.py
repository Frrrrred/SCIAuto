"""Isolated figure execution through the real registry and project ledger."""
import base64
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from workbench import analysis_driver, python_analysis
from workbench.plot_data import DataError
from workbench.project import Busy

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAsTj2FAAAAABJRU5ErkJggg=="
CODE = "print('图')\n"
OK = dict(status="ok", kernelExited=True, images=[PNG], output={"stdout":"图\n"})


class FigureScript(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        self.project = self.lib.create("图表")
        self.key = self.project["id"]
        self.chat = self.lib.new_chat(self.key)["id"]

    def call(self, **changes):
        args = dict(action="run-figure-script", chat=self.chat, code=CODE, intent="a"*32)
        return self.lib.lab_resources(self.key, "r18-front", args | changes)

    def test_confirmed_png_bound_to_exact_code_and_intent(self):
        with patch.object(python_analysis.column_notebook, "run_kernel", return_value=OK) as engine:
            result = self.call()
            self.assertEqual(self.call(), result)
            with self.assertRaises(Busy):
                self.call(code=CODE.strip())
            engine.assert_called_once()
            request, guard = engine.call_args.args
            self.assertEqual(request["code"], CODE)
            self.assertGreater(request["figureBudget"], 0)
            self.assertEqual(engine.call_args.kwargs["driver"], python_analysis.DRIVER)
            self.assertEqual(engine.call_args.kwargs["transfer"], python_analysis.transfer)
        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "a"*32)
        self.assertEqual(result["codeSha"], sha256(CODE.encode()).hexdigest())
        self.assertEqual(result["stdout"], "图\n")
        self.assertEqual(result["figures"], [{"png": PNG, "sha256": sha256(base64.b64decode(PNG)).hexdigest()}])
        self.assertEqual(self.lib.members(self.key, "")["items"], [])

    def test_foreign_chat_empty_source_and_bad_intent_cannot_launch(self):
        other = self.lib.create("其他")
        chat = self.lib.new_chat(other["id"])["id"]
        with patch.object(python_analysis, "execute_kernel") as engine:
            for fields in ({"chat": chat}, {"chat": ""}, {"chat": []}, {"code": " "},
                           {"code": "图"*11000}, {"intent": "invalid"}):
                with self.subTest(fields=list(fields)), self.assertRaises((ValueError, DataError, LookupError, PermissionError)):
                    self.call(**fields)
            engine.assert_not_called()

    def test_invalid_receipts_or_errors_never_display_partial_figures(self):
        bad = [dict(kernelExited=False), dict(images=["corrupt"]), dict(images=[]),
               dict(status="error", error=dict(line=2, message="invalid cell"))]
        for i, overrides in enumerate(bad):
            with self.subTest(i=i), patch.object(python_analysis.column_notebook, "run_kernel", return_value=OK | overrides):
                result = self.call(intent=f"{i:032x}")
                self.assertFalse(result["ok"])
                self.assertEqual(result["figures"], [])
                self.assertTrue(result["error"])
        self.assertIn("invalid cell", result["error"])
        self.assertIn("2", result["error"])

    def test_revocation_leaves_no_pixels_and_retry_does_not_execute_twice(self):
        with patch.object(python_analysis, "execute_kernel", side_effect=PermissionError("revoked")) as engine:
            with self.assertRaises(PermissionError):
                self.call()
            receipt = self.call()
            self.assertEqual(receipt["status"], "pending")
            self.assertEqual(receipt["figures"], [])
            engine.assert_called_once()

    def test_png_capture_is_opt_in_and_bounded_across_messages(self):
        capture = analysis_driver.Capture(figure_budget=len(PNG)*2)
        plain = analysis_driver.Capture()
        for kind in ("display_data", "execute_result", "display_data"):
            msg = {"msg_type": kind, "content": {"data": {"image/png": PNG, "text/plain": "graph"}}}
            capture.take(msg)
            plain.take(msg)
        self.assertEqual(capture.images, [PNG, PNG])
        self.assertTrue(capture.truncated)
        self.assertFalse(plain.truncated)
        self.assertEqual(plain.images, [])
        self.assertEqual(plain.text(), capture.text())

    def test_unknown_status_and_truncated_capture_have_actionable_messages(self):
        for n, data in enumerate((dict(status="unknown"), dict(images=[], truncated=True))):
            with patch.object(python_analysis.column_notebook, "run_kernel", return_value=OK | data):
                result = self.call(intent=f"{n:032x}")
            self.assertFalse(result["ok"])
            self.assertFalse(result["figures"])
            self.assertIn(result["status"], ("ok", "unconfirmed"))
            self.assertTrue(result["error"])
        self.assertTrue(result["truncated"])

    def test_repeated_display_outputs_share_one_execution(self):
        with patch.object(python_analysis.column_notebook, "run_kernel", return_value=OK | {"images":[PNG, PNG]}) as engine:
            result = self.call()
            self.assertEqual([item["png"] for item in result["figures"]], [PNG, PNG])
            engine.assert_called_once()
