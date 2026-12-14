import unittest
from unittest.mock import MagicMock, patch

import local_backend
import local_research_terminal as terminal
from workbench import joint_plan


class CommandReceipt(unittest.TestCase):
    def capture(self, code, stdout, stderr):
        argv = ["sciauto-csv", "fields"]
        with patch.object(terminal.subprocess, "Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.returncode = code
            process.communicate.return_value = (stdout, stderr)
            result = terminal.execute(argv, "example.csv", "station", lambda: None)
            launch = popen.call_args.args[0]
        self.assertEqual(argv, result["command"])
        self.assertEqual(code, result["exit"])
        self.assertEqual(launch[launch.index("--workdir") + 1], result["transcript"]["cwd"])
        return result

    def test_both_streams_survive_success_and_failure(self):
        for code in (0, 2):
            with self.subTest(code=code):
                result = self.capture(code, b'{"fields":["station"]}\n', b"diagnostic\n")
                transcript = result["transcript"]
                self.assertEqual('{"fields":["station"]}\n', transcript["stdout"])
                self.assertEqual("diagnostic\n", transcript["stderr"])
                self.assertEqual(code == 0, result["ok"])

    def test_oversized_output_preserves_process_exit_and_marks_omission(self):
        data = b"head" + b"x" * 24000 + b"tail"
        with self.assertRaises(ValueError) as error:
            self.capture(0, data, b"warning")
        result = error.exception.result
        self.assertFalse(result["ok"])
        self.assertEqual(0, result["exit"])
        self.assertTrue(result["transcript"]["stdout"].startswith("head"))
        self.assertTrue(result["transcript"]["stdout"].endswith("tail"))
        self.assertIn("省略", result["transcript"]["stdout"])
        self.assertLess(len(result["transcript"]["stdout"]), len(data))

    def test_unreadable_result_keeps_captured_streams(self):
        with self.assertRaises(ValueError) as error:
            self.capture(0, b"invalid json", b"")
        self.assertEqual("invalid json", error.exception.result["transcript"]["stdout"])

    def test_exact_8192_byte_output_is_accepted_and_kept_verbatim(self):
        body = b'{"fields":[]}'.ljust(8192)
        result = self.capture(0, body, b"")
        self.assertEqual([], result["output"]["fields"])
        self.assertEqual(body.decode(), result["transcript"]["stdout"])

    def test_model_sees_existing_observation_without_transcript(self):
        groups = list(range(16))
        for ok in (True, False):
            row = {"detail":{"tool":"terminal","result":{"ok":ok,"transcript":{"stderr":"raw"},
                   "output":{"groups":groups},"error":"detail"}}}
            observed = joint_plan.model_observation(row)["result"]
            self.assertNotIn("transcript", observed)
            self.assertIn("transcript", row["detail"]["result"])
            self.assertEqual("detail", observed["error"])
            if ok:
                self.assertEqual(groups[:10], observed["output"]["groups"])
                self.assertEqual(6, observed["omittedGroups"])
