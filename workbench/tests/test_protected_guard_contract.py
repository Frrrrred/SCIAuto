"""Read synthetic requests and fixture text as data. No scripts are run."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workbench import tool_permissions as perms

PYTHON = "sciauto_run_python"
COMMAND = "sciauto_run_command"
UNKNOWN = perms._UNRESOLVED_MUT_SENTINEL
check = perms._check_subprocess_protected_mutation


class ProtectedGuardContract(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.classify = self.enterContext(patch.object(perms, "_classify_subproc_protected_path", return_value=None))
        self.ledger = self.enterContext(patch("workbench.provenance.ProvenanceLedger"))
        self.locks = self.ledger.return_value.list_blind_locks
        self.locks.return_value = []

    def decisions(self, tool, args):
        self.classify.reset_mock()
        self.assertEqual(check(tool, args, self.root), (None, ""))
        # The command lexer also classifies its own string tokens without a workspace.
        return [c.args[0] for c in self.classify.call_args_list if c.args[1] == self.root]

    def test_unrelated_requests_do_not_start_analysis(self):
        self.assertEqual(self.decisions("status", {"code":"invalid("}), [])
        self.assertEqual(self.decisions("sciauto_compile_manuscript", {"source":"main.tex"}), [])
        self.ledger.assert_not_called()

    def test_first_decision_preserves_category_order_and_message(self):
        for code in ("control_plane_immutable", "host_exec_persistence_immutable",
                     "raw_data_immutable", "blind_data_locked"):
            with self.subTest(code=code):
                self.classify.reset_mock()
                self.classify.side_effect = [None, code]
                args = dict(code="open('a','w');open('a','w');open('b','w');open('c','w')")
                result, reason = check(PYTHON, args, self.root)
                self.assertEqual(result, code)
                self.assertIn("b", reason)
                self.assertEqual([c.args[0] for c in self.classify.call_args_list], ["a", "b"])

    def test_python_scripts_and_cells_are_scanned_in_input_order(self):
        args = dict(code="open('a','w')", script="open('b','w')", source="open('c','w')",
                    cells=[dict(code=["open(", "'d','w')"], source="open('e','w')"),
                           "open('f','w')", None, {"code": ""}])
        self.assertEqual(self.decisions(PYTHON, args), list("abcdef"))
        self.assertEqual(self.decisions("sciauto_compile_manuscript", args), list("abdef"))
        self.assertEqual(self.decisions("sciauto_run_r", {"code":'write.csv(x, "data.csv")'}), ["data.csv"])

    def test_cell_language_boundaries_and_explicit_output(self):
        for header in ("%%capture", "%%time", "%%timeit", "%%python", "%%python3"):
            self.assertEqual(self.decisions(PYTHON, {"code":header+"\nopen('out','w')"}), ["out"])
        for code in ("%%file out", "%%writefile -a out", "%%writefile --append out"):
            self.assertEqual(self.decisions(PYTHON, {"code":code+"\ndata"}), ["out"])
        for code in ("%%writefile", "%%file one two", "%%file -u a", "%%unsupported",
                     "%%time $value", "%%file '", "%unknown", "bad("):
            with self.subTest(code=code):
                self.assertEqual(self.decisions(PYTHON, {"code":code}), [UNKNOWN])
        self.assertEqual(self.decisions(PYTHON, {"code":"%pwd\n%matplotlib inline\nopen('out','w')"}), ["out"])
        self.assertEqual(self.decisions(PYTHON, {"code":'%%R\nwrite.csv(x, "out.csv")'}), ["out.csv"])
        for prefix in ("!", "%%sh\n", "%%bash\n"):
            self.assertIn("out", self.decisions(PYTHON, {"code":prefix+"echo example > out"}))

    def test_abstract_writes_and_real_outputs_are_separate(self):
        with patch.object(perms, "_extract_python_mutated_paths", return_value=([UNKNOWN, "output"], [], [], [])):
            for flag in (False, None, 1, "true", True):
                expected = ["output"] if flag is True else [UNKNOWN, "output"]
                self.assertEqual(self.decisions(PYTHON, dict(code="pass", use_docker=flag)), expected)
            self.assertEqual(self.decisions("sciauto_notebook_cell", dict(code="pass", use_docker=True)),
                             [UNKNOWN, "output"])

    def test_read_decision_precedes_write_and_ledger_failure_is_not_an_empty_ledger(self):
        self.locks.return_value = ["masked.csv"]
        with patch.object(perms, "_extract_python_mutated_paths") as parse:
            for value in ("masked.csv", "/workspace/masked.csv", "/workspace", "*.csv", UNKNOWN):
                with self.subTest(value=value):
                    parse.return_value = (["output"], [], [], [value])
                    self.assertEqual(check(PYTHON, dict(code="pass"), self.root)[0], "blind_data_locked")
            self.classify.assert_not_called()
            parse.return_value = (["output"], [], [], [perms._VAULT_SAFE_GLOB_SENTINEL, "public.csv"])
            self.assertEqual(self.decisions(PYTHON, dict(code="pass")), ["output"])
            self.locks.side_effect = OSError("unavailable")
            parse.return_value = ([], [], [], [UNKNOWN])
            self.assertEqual(check(PYTHON, dict(code="pass"), self.root)[0], "blind_data_locked")

    def test_inert_command_arguments_and_nested_scripts(self):
        data = "open('out','w')"
        for argv in (["python","-c",data], ["python","-B","-W","default","-c",data],
                     ["python","-Xdev","-c"+data], ["env","LANG=C","nice","-n","1","python","-c",data],
                     ["time","-v","timeout","-k","1","2","python","-c",data],
                     ["stdbuf","-oL","command","-p","python","-c",data],
                     ["rscript","--vanilla","-e",'write.csv(x,"out")',"--args","a"],
                     ["bash","-o","verbose","-c","echo sample > out"]):
            with self.subTest(argv=argv):
                self.assertIn("out", self.decisions(COMMAND, dict(argv=argv)))
        for name in ("command","cmd","argv"):
            self.assertIn("out", self.decisions(COMMAND, {name:"echo sample > out"}))
        self.assertIn("out", self.decisions("sciauto_slurm_job", dict(command="echo sample > out")))

    def test_script_queue_tracks_context_and_breaks_cycles(self):
        folder = self.root / "notes"
        folder.mkdir()
        (folder / "__main__.py").write_text("open('out','w')", encoding="utf8")
        (folder / "one.R").write_text('source("two.R")',encoding="utf8")
        (folder / "two.R").write_text('source("one.R");write.csv(x,"counts")',encoding="utf8")
        (self.root / "demo").write_text("#!/usr/bin/python\nopen('report','w')",encoding="utf8")
        self.assertEqual(self.decisions(COMMAND, dict(argv=["python","-m","notes"])), ["out"])
        self.assertEqual(self.decisions(COMMAND, dict(argv=["python","--","notes"])), ["out"])
        self.assertEqual(self.decisions(COMMAND, dict(argv=["rscript","notes/one.R"])), ["counts"])
        self.assertEqual(self.decisions(COMMAND, dict(argv=["demo"])), ["report"])
        self.assertEqual(self.decisions(COMMAND, dict(argv=["python","--","absent.py"])), [UNKNOWN])


    def test_indeterminate_lexer_and_interpreter_inputs_are_kept(self):
        with patch.object(perms, "_expand_shell_segments", return_value=None):
            for tool in (COMMAND, "sciauto_slurm_job"):
                with self.subTest(tool=tool):
                    self.assertIn("result", self.decisions(tool, dict(command="echo demo > result")))
            self.assertIn(UNKNOWN, self.decisions(PYTHON, dict(code="!echo demo")))
            with patch.object(perms, "_shell_split_preserve_win_backslash", side_effect=ValueError):
                self.assertIn(UNKNOWN, self.decisions(COMMAND, dict(command="demo")))
        for argv in (["python","-W"], ["python","-c"], ["python","-m"], ["python","--"],
                     ["rscript","-e"], ["rscript","--unknown"], ["nice","-n"], ["timeout"],
                     ["stdbuf","-o"], ["time","--unknown"], ["timeout","--","-1"]):
            with self.subTest(argv=argv), patch.object(perms, "_unwrap_tok_segment", return_value=[argv]):
                self.assertIn(UNKNOWN, self.decisions(COMMAND, dict(argv=argv)))

    def test_workspace_read_errors_and_script_limits(self):
        script = self.root / "demo.py"
        script.write_bytes(b"pass")
        with patch.object(perms, "_MAX_INSPECTED_SCRIPTS", 0):
            self.assertEqual(self.decisions(COMMAND, dict(argv=["python","demo.py"])), [UNKNOWN])
        with patch.object(Path, "read_text", side_effect=OSError):
            self.assertEqual(self.decisions(COMMAND, dict(argv=["python","--","demo.py"])), [UNKNOWN])
        with patch.object(Path, "resolve", side_effect=OSError):
            self.assertEqual(self.decisions(PYTHON, dict(code="pass")), [UNKNOWN])
        self.assertEqual(check(PYTHON, dict(code="pass"), None), (None, ""))

    def test_shell_arguments_preserve_one_script_body_and_its_context(self):
        folder = self.root / "notes"
        folder.mkdir()
        (folder / "sample.sh").write_text("echo from-file", encoding="utf8")
        for args, body in [
            (["-o", "verbose", "-c", "echo paired", "trailing"], "echo paired"),
            (["-cprintf inline", "trailing"], "printf inline"),
            (["-cecho hello", "trailing"], "echo hello"),
            (["-lcprintf choice", "trailing"], "printf choice"),
            (["-Command", "echo separate"], "echo separate"),
            (["/c", "echo windows"], "echo windows"),
            (["--rcfile", "ignored", "-v", "sample.sh", "trailing"], "echo from-file"),
            (["--init-file"], None), (["-c"], None), ([], None),
        ]:
            with self.subTest(args=args):
                scan = perms._GuardScan()
                scan.root = self.root
                perms._guard_shell_args(scan, args, "notes")
                self.assertEqual(scan.blocks, [] if body is None else [("sh", body, "notes")])
                self.assertEqual(scan.reads, ["notes/sample.sh"] if body == "echo from-file" else [])
                self.assertEqual(scan.writes, [])

    def test_script_discovery_by_suffix_and_header(self):
        for name, source, expected in [
            ("entry.sh", "echo example > notes", "notes"),
            ("entry", "#!/usr/bin/Rscript\nwrite.csv(data,'report')", "report"),
            ("batch", "#!/bin/sh\necho example > output", "output"),
        ]:
            with self.subTest(name=name):
                (self.root / name).write_text(source, encoding="utf8")
                self.assertIn(expected, self.decisions(COMMAND, dict(argv=[name])))

    def test_collection_is_independent_of_authorization_and_other_requests(self):
        args = dict(code="open('source');open('out','w')")
        first = perms._guard_collect(PYTHON, args, self.root)
        second = perms._guard_collect(PYTHON, dict(code="pass"), self.root)
        self.assertEqual(first.reads, ["source", "out"])
        self.assertEqual(first.writes, ["out"])
        self.assertEqual((second.reads, second.writes), ([], []))
        self.ledger.assert_not_called()
        self.classify.assert_not_called()
