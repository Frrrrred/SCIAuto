import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4
from local_backend import Library
from workbench.plot_data import DataError


@unittest.skipUnless(os.environ.get("SCIAUTO_SAV_BOUNDARIES"), "requires registered binary SAV fixtures")
class BoundedFigures(unittest.TestCase):
    def setUp(self):
        self.library = Library(Path(self.enterContext(TemporaryDirectory())), [])
        project = self.library.create("合成标定")
        self.project = project["id"]
        self.chat = self.library.new_chat(self.project)["id"]
        self.data = (Path(os.environ["SCIAUTO_SAV_BOUNDARIES"])/"rows-257.sav").read_bytes()
        (Path(project["workdir"])/"observations.sav").write_bytes(self.data)
        self.item = self.library.members(self.project, "")["items"][0]
        self.args = (self.project, self.chat, self.item)
        self.sha = hashlib.sha256(self.data).hexdigest()

    def draw(self, method="ols", **extra):
        spec = dict(x="x", y="signal", xUnit="", yUnit="", method=method, **extra)
        return self.library.data_figure(*self.args, self.sha, uuid4().hex, spec)

    def test_complete_ranges_and_selection(self):
        info = self.library.data_fields(*self.args)
        self.assertEqual(257, info["rows"])
        self.assertEqual([[1,129],[130,257]], info["blocks"])
        with self.assertRaisesRegex(DataError, "选择.*行范围"):
            self.draw()
        with self.assertRaisesRegex(DataError, "行范围"):
            self.draw(rowBlock=3)
        self.assertEqual([], self.library.conversation(self.project,self.chat)["dataFigures"])
        figure = self.draw(rowBlock=2)
        self.assertEqual(128, figure["stats"]["n"])
        stored = self.library.conversation(self.project,self.chat)["dataFigures"][0]
        self.assertEqual([130,257], stored["recipe"]["rowRange"])
        self.assertEqual(257, stored["recipe"]["totalRows"])
        result = self.library.replay_figure(self.project,self.chat,figure["id"])
        self.assertEqual(figure["stats"],result["stats"])

    def test_two_panel_range_replay(self):
        figure = self.draw("panels", rowBlock=1)
        record = self.library.conversation(self.project,self.chat)["dataFigures"][0]
        self.assertEqual([1,129], record["recipe"]["rowRange"])
        self.assertEqual(129, record["stats"]["n"])
        view = self.library.panel_version(self.project,self.chat,figure["id"],None)
        replay = self.library.panel_replay(self.project,self.chat,figure["id"],None)
        self.assertEqual(hashlib.sha256(view["svg"].encode()).hexdigest(),replay["svgSha256"])
