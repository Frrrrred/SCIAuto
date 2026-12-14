from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from local_backend import Library

class SpeakerResourceTests(TestCase):
    def setUp(self):
        library=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.library=library
        project=library.create("语音")
        self.project=project["id"]
        self.chat=library.new_chat(self.project)["id"]
        (Path(project["workdir"])/"clip.wav").write_bytes(b"fixture")
        self.items=library.members(self.project,"")["items"]
        self.items=[r for r in self.items if r["name"]=="clip.wav"]
    def test_separate_cached_modes_and_preserve_turns(self):
        resource="software:faster-whisper"
        with patch("local_research.engine",side_effect=lambda method,args:{"engine":method,"clips":[]}) as engine:
            basic=self.library.resource_audio(self.project,self.chat,resource,self.items)
            marked=self.library.diarize_audio(self.project,self.chat,resource,self.items)
            again=self.library.diarize_audio(self.project,self.chat,resource,self.items)
            self.assertEqual(again,marked)
            self.assertNotEqual(basic["id"],marked["id"])
            self.assertEqual([c.args[0] for c in engine.call_args_list],["audio","diarize"])
            state=self.library.research_desk(self.project,self.chat,"tex")
            self.assertEqual([r["id"] for r in state["batches"]],[marked["id"],basic["id"]])
            with patch("local_research.DIARIZATION","new-model-image"):
                revised=self.library.diarize_audio(self.project,self.chat,resource,self.items)
                legacy=self.library.resource_audio(self.project,self.chat,resource,self.items)
            self.assertNotEqual(revised["id"],marked["id"])
            self.assertEqual(legacy,basic)
    def test_separation_requires_capable_resource(self):
        with self.assertRaises(ValueError):
            self.library.diarize_audio(self.project,self.chat,"data:whisper",self.items)
