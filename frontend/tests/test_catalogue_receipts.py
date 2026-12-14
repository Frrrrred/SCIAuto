from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from local_backend import Library

class CatalogueReceipts(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.project=self.lib.create("资源")
        self.scope=(self.project["id"],self.lib.new_chat(self.project["id"])["id"])

    def test_dataset_roundtrip_and_chat_isolation(self):
        expected={"dataset":"seaborn-data/iris","rows":[["setosa",50,1.462]],"sha":"demo","columns":["species","count","mean"]}
        with patch("local_research.engine",return_value=expected) as run:
            returned=self.lib.research_dataset(*self.scope)
            restored=self.lib.research_desk(*self.scope,"tex")["dataset"]
            self.assertEqual(returned,restored)
            self.assertEqual(restored["resource"],"data:seaborn-data")
            self.assertEqual(restored["rows"],expected["rows"])
            other=self.lib.new_chat(self.scope[0])["id"]
            self.assertIsNone(self.lib.research_desk(self.scope[0],other,"tex")["dataset"])
            self.assertEqual(run.call_count,1)

    def test_identity_distinguishes_source_cards(self):
        name="input.wav";(Path(self.project["workdir"])/name).write_bytes(b"test audio fixture")
        item=next(x for x in self.lib.members(self.scope[0],"")["items"] if x["name"]==name)
        with patch("local_research.engine",return_value={"engine":"test","clips":[],"model":"small"}) as run:
            first=self.lib.resource_audio(*self.scope,"data:whisper",[item])
            again=self.lib.resource_audio(*self.scope,"data:whisper",[item])
            other=self.lib.resource_audio(*self.scope,"software:faster-whisper",[item])
            self.assertEqual(first,again)
            self.assertNotEqual(first["id"],other["id"])
            self.assertEqual(other["resource"],"software:faster-whisper")
            with self.assertRaises(ValueError):self.lib.resource_audio(*self.scope,"data:seaborn-data",[item])
            self.assertEqual(run.call_count,2)
