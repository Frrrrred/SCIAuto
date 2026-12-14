import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from local_backend import Library
from workbench.project import Busy


class ManuscriptPackage(unittest.TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        project = self.lib.create("稿件")
        self.scope = project["id"], self.lib.new_chat(project["id"])["id"]
        self.folder = Path(project["workdir"])
        self.package = dict(folder="book", entry="notes.tex", files={"chap/entry.tex":"one\n"})
        self.payload = dict(source="main", package=self.package)

    def save(self, base, payload):
        return self.lib.save_draft(*self.scope, "tex", base, payload)["rev"]

    def state(self):
        return self.lib.research_desk(*self.scope, "tex")

    def test_child_only_edit_creates_immutable_revision_and_conflicting_write_fails(self):
        self.assertEqual(1,self.save(0,self.payload))
        self.assertEqual(1,self.save(0,self.payload))
        self.package["files"]["chap/entry.tex"]="two\n"
        with self.assertRaises(Busy): self.save(0,self.payload)
        self.assertEqual(2,self.save(1,self.payload))
        self.assertEqual(self.package,self.state()["package"])
        with patch("local_research.engine",return_value={"ok":True,"pdf":"v1","sync":"v1"}) as run:
            self.lib.compile_draft(*self.scope,"tex",1)
        self.assertEqual("one\n",run.call_args.args[1]["package"]["files"]["chap/entry.tex"])

    def test_runtime_failure_keeps_diagnostic_and_previous_pdf(self):
        from workbench.plot_data import DataError
        self.save(0,self.payload)
        with patch("local_research.engine",return_value={"ok":True,"pdf":"good","sync":"map"}):
            self.lib.compile_draft(*self.scope,"tex",1)
        self.save(1,{"source":"edited","package":self.package})
        with patch("local_research.engine",side_effect=DataError("科研工具运行超时")):
            failed=self.lib.compile_draft(*self.scope,"tex",2)
        self.assertFalse(failed["ok"])
        self.assertLessEqual(failed["execution"]["startedMs"],failed["execution"]["finishedMs"])
        self.assertEqual(failed,self.lib.saved_build(*self.scope,"tex",2))
        self.assertEqual("科研工具运行超时",self.state()["error"]["message"])
        self.assertEqual(1,self.state()["lastPdf"])

    def test_pending_save_survives_reopen_and_coalesces_running_requests(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from local_research import Future
        self.assertIsNone(self.state()["pendingBuild"])
        self.lib.save_auto_draft(*self.scope,"tex",0,self.payload)
        self.assertEqual(1,self.state()["pendingBuild"])
        with self.assertRaisesRegex(ValueError,"尚未编译"):
            self.lib.saved_build(*self.scope,"tex",1)
        joined=Event()
        started=Event()
        def compile_once(*args):
            started.set()
            self.assertTrue(joined.wait(5))
            return {"ok":True,"pdf":"saved","sync":"map"}
        original=Future.result
        def waiting(future,*args,**kwargs):
            joined.set()
            return original(future,*args,**kwargs)
        with patch("local_research.engine",side_effect=compile_once) as engine,ThreadPoolExecutor(2) as pool:
            first=pool.submit(self.lib.compile_draft,*self.scope,"tex",1)
            self.assertTrue(started.wait(5))
            with patch.object(Future,"result",waiting):
                other=pool.submit(self.lib.resume_draft,*self.scope,"tex",1)
                self.assertTrue(joined.wait(5))
            self.assertEqual(first.result(5),other.result(5))
            self.assertEqual("saved",self.lib.resume_draft(*self.scope,"tex",1)["pdf"])
            engine.assert_called_once()
        self.assertIsNone(self.state()["pendingBuild"])
        self.save(1,self.payload|{"source":"manual only"})
        self.assertIsNone(self.state()["pendingBuild"])
        with self.assertRaisesRegex(ValueError,"没有待编译"):
            self.lib.resume_draft(*self.scope,"tex",2)

    def test_failed_repeat_keeps_success_and_latest_error(self):
        self.save(0,self.payload)
        good={"ok":True,"pdf":"original","sync":"mapping"}
        bad={"ok":False,"error":{"line":3,"file":"chap/entry.tex","message":"problem"}}
        with patch("local_research.engine",side_effect=[good,bad]):
            for result in (True,False):
                self.assertEqual(result,self.lib.compile_draft(*self.scope,"tex",1)["ok"])
        self.assertEqual((1,bad["error"]),(self.state()["lastPdf"],self.state()["error"]))
        self.assertEqual("original",self.lib.saved_build(*self.scope,"tex",1)["pdf"])

    def test_only_supported_distinct_relative_files(self):
        for path in ("../chap.tex","/chap.tex","chap//entry.tex","chap\\entry.tex","notes.tex","tool.exe",""):
            with self.subTest(path=path),self.assertRaises(ValueError):
                self.save(0,dict(source="ok",package=self.package|{"files":{path:"bad"}}))
        with self.assertRaises(ValueError):
            self.save(0,dict(source="ok",package=self.package|{"files":{"fig.png":"not encoded"}}))
        self.assertEqual(0,self.state()["rev"])

    def test_import_uses_selected_member_and_preserves_binary_bytes(self):
        import base64
        data=b"\x89PNG\r\n\x1a\n"
        (self.folder/"fig.png").write_bytes(data)
        item=next(x for x in self.lib.members(self.scope[0],"")["items"] if x["name"]=="fig.png")
        value=self.lib.import_draft(*self.scope,item,"tex-member")
        self.assertEqual(data,base64.b64decode(value["value"]))
        self.assertEqual("fig.png",value["path"])

    def test_member_limits_and_name_collisions(self):
        from local_manuscript_package import path_parts, normalize, content_size
        from unittest.mock import patch
        self.assertEqual(["x"*240],path_parts("x"*240))
        for bad in (None,"x"*241):
            with self.assertRaises(ValueError):path_parts(bad)
        self.assertEqual(65536,content_size("a.tex","a"*65536))
        with self.assertRaises(ValueError):content_size("a.tex","a"*65537)
        for change in (dict(entry="a/b.tex"),dict(entry="main.bib"),dict(folder="../bad"),
                       dict(files={"Main.PDF":"QQ=="}),dict(files={"A.tex":"x","a.tex":"x"}),
                       dict(files={"d.tex":"a","d.tex/child.tex":"b"}),dict(files={"d.tex":None}),
                       dict(files=[]),dict(files={str(i)+".tex":"" for i in range(65)})):
            with self.subTest(change=list(change)),self.assertRaises(ValueError):
                normalize(self.package|change)
        self.assertEqual(64,len(normalize(self.package|{"files":{str(i)+".tex":"" for i in range(64)}})["files"]))
        with patch("local_manuscript_package.MAX_BYTES",3):
            self.assertEqual({"a.tex":"abc"},normalize(self.package|{"files":{"a.tex":"abc"}})["files"])
            with self.assertRaises(ValueError):normalize(self.package|{"files":{"a.tex":"abcd"}})

    def test_unpacked_legacy_and_formats(self):
        from local_manuscript_package import unpack
        self.assertEqual(("raw",None),unpack("typ","raw",None))
        for kind,payload in (("typ",self.payload),("tex",None),("tex",{"source":"a"})):
            with self.assertRaises(ValueError):unpack(kind,payload,None)
        self.assertEqual(self.payload["source"],unpack("tex",self.payload,None)[0])

    def test_named_sync_requires_saved_member_and_uses_its_version(self):
        self.save(0,self.payload)
        with patch("local_research.engine",return_value=dict(ok=True,pdf="p",sync="s")):
            self.lib.compile_draft(*self.scope,"tex",1)
        with self.assertRaises(ValueError):
            self.lib.manuscript_sync(*self.scope,1,dict(file="missing.tex",line=1))
        with patch("local_research.engine",return_value={"Page":1}) as run:
            self.assertEqual({"Page":1},self.lib.manuscript_sync(*self.scope,1,dict(file="chap/entry.tex",line=1)))
            args=run.call_args.args[1]
            self.assertEqual(("chap/entry.tex",1,self.package),(args["file"],args["point"],args["package"]))

    def test_empty_main_rejected(self):
        for value in ("",None,"x"*((16 << 20)+1)):
            with self.assertRaises(ValueError):self.save(0,self.payload|{"source":value})
