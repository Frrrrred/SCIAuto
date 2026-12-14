import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from local_backend import Library
from workbench.project import Busy
from workbench.plot_data import DataError


class ProjectNotebookTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        self.project = self.lib.create("Notebook")
        self.key = self.project["id"]

    def command(self, op, **args):
        return self.lib.notebook(self.key, op, args)

    def test_edit_snapshot_and_stale_revision(self):
        initial = self.command("open")
        self.assertEqual(initial["cells"], [])
        one = self.command("add", revision=0, code="x = 8")
        cid = one["cells"][0]["id"]
        with self.assertRaises(Busy):
            self.command("edit", revision=0, cell=cid, code="x = 0")
        two = self.command("edit", revision=1, cell=cid, code="x = 11")
        self.assertEqual(two["cells"][0]["source"], "x = 11")
        saved = self.command("save", revision=2)
        import json
        file = Path(self.project["workdir"], saved["file"])
        self.assertEqual(json.loads(file.read_bytes())["cells"], two["cells"])
        self.assertEqual(self.command("save", revision=2)["file"], saved["file"])
        with self.assertRaises(DataError):
            self.command("add", revision=2, code="x" * 32769)

    def test_revision_type_and_code_byte_boundary(self):
        with self.assertRaises(Busy):
            self.command("add",revision=False,code="0")
        with self.assertRaises(DataError):
            self.command("add",revision=0,code=42)
        code="甲"*10922+"12"
        self.assertEqual(len(code.encode()),32768)
        self.assertEqual(self.command("add",revision=0,code=code)["cells"][0]["source"],code)
        with self.assertRaises(DataError):
            self.command("add",revision=1,code=code+"x")

    def test_edited_output_is_invalidated(self):
        from workbench.interactive_book import edited
        before = {"id":"abc", "source":"3", "execution_count":7, "outputs":[{"output_type":"stream","text":"3"}]}
        result = edited(before,"4")
        self.assertEqual((result["source"],result["outputs"],result["execution_count"]),("4",[],None))
        self.assertEqual(before["source"],"3")
