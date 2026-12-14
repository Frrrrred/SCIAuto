import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from workbench.project import Busy


class AgentFileTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.library = Library(self.root, [])
        self.file = self.library.personal_path / ".sciauto" / "AGENTS.md"

    def test_absent_read_and_private_file_round_trip(self):
        empty = self.library.agent_file()
        self.assertFalse(empty["exists"])
        self.assertEqual("", empty["content"])
        self.assertFalse(self.library.personal_path.exists())
        self.library.create("光谱")
        other = self.root / "光谱" / "AGENTS.md"
        other.write_text("工程指令", encoding="utf8")
        stored = self.library.save_agent_file(empty["version"], "使用中文。\n保留单位。")
        self.assertEqual(stored["content"].encode(), self.file.read_bytes())
        self.assertEqual(stored, Library(self.root, []).agent_file())
        self.assertEqual("工程指令", other.read_text("utf8"))
        self.assertTrue(stored["exists"])
        blank = self.library.save_agent_file(stored["version"], "")
        self.assertTrue(blank["exists"])
        self.assertNotEqual(empty["version"], blank["version"])

    def test_stale_save_keeps_disk_and_idempotent_retry(self):
        base = self.library.agent_file()
        saved = self.library.save_agent_file(base["version"], "一")
        self.assertEqual(saved,self.library.save_agent_file(base["version"], "一"))
        self.file.write_text("外部改动", encoding="utf8")
        with self.assertRaises(Busy):
            self.library.save_agent_file(saved["version"], "旧窗口")
        self.assertEqual("外部改动", self.file.read_text("utf8"))

    def test_two_writers_share_one_version(self):
        version = self.library.agent_file()["version"]
        def write(text):
            try:
                return Library(self.root, []).save_agent_file(version,text)["content"]
            except Busy:
                return None
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(write,["甲","乙"]))
        self.assertEqual([self.library.agent_file()["content"]],[v for v in outcomes if v])

    def test_invalid_contents_and_links_do_not_replace_file(self):
        from local_agent_file import LIMIT
        base = self.library.agent_file()["version"]
        saved = self.library.save_agent_file(base,"a"*LIMIT)
        for value in (None,"b"*(LIMIT+1),"x\x00","\ud800"):
            with self.subTest(value=type(value)),self.assertRaises(ValueError):
                self.library.save_agent_file(saved["version"],value)
        self.assertEqual(b"a"*LIMIT,self.file.read_bytes())
        os.link(self.file,self.root/"另一名字")
        with self.assertRaises(PermissionError):self.library.agent_file()
        with self.assertRaises(PermissionError):self.library.save_agent_file(saved["version"],"no")

    def test_failed_atomic_publish_preserves_prior(self):
        saved = self.library.save_agent_file(self.library.agent_file()["version"],"已保存")
        with patch("local_agent_file.store.publish",side_effect=OSError("failed")),self.assertRaises(OSError):
            self.library.save_agent_file(saved["version"],"未发布")
        self.assertEqual(saved,self.library.agent_file())
        self.assertFalse(self.file.with_suffix(".pending").exists())
        self.assertFalse(self.file.with_suffix(".previous").exists())

    def test_external_edit_after_staging_remains_on_disk(self):
        import local_agent_file as agent
        saved = self.library.save_agent_file("absent","初稿")
        write_bytes = agent.store.write_bytes
        def late_write(fd,data):
            write_bytes(fd,data)
            self.file.write_text("外部终稿",encoding="utf8")
        with patch.object(agent.store,"write_bytes",late_write),self.assertRaises(Busy):
            self.library.save_agent_file(saved["version"],"窗口草稿")
        self.assertEqual("外部终稿",self.library.agent_file()["content"])

    def test_concurrent_external_creation_at_publish_preserves_both_edits(self):
        import local_agent_file as agent
        saved = self.library.save_agent_file("absent","原稿")
        publish_new = agent.publish_new
        def late_create(*args):
            self.file.write_text("外部创建",encoding="utf8")
            publish_new(*args)
        with patch.object(agent,"publish_new",late_create),self.assertRaises(Busy):
            self.library.save_agent_file(saved["version"],"窗口草稿")
        self.assertEqual("外部创建",self.library.agent_file()["content"])
        self.assertFalse(self.file.with_suffix(".previous").exists())

    def test_termination_between_moves_recovers_prior_from_disk(self):
        import subprocess,sys
        saved = self.library.save_agent_file("absent","可恢复的原稿")
        script = ("import os,sys; from local_backend import Library; import local_agent_file as agent; "
                  "agent.publish_new=lambda *args:os._exit(23); "
                  "Library(sys.argv[1],[]).save_agent_file(sys.argv[2],'pending')")
        proc = subprocess.run([sys.executable,"-B","-c",script,str(self.root),saved["version"]],
                              cwd=_FE_PATH,timeout=15)
        self.assertEqual(23,proc.returncode)
        self.assertEqual(saved,self.library.agent_file())
        self.assertFalse(self.file.with_suffix(".previous").exists())
        self.assertFalse(self.file.with_suffix(".pending").exists())

    def test_existing_bom_and_malformed_files(self):
        import codecs
        self.library.personal_id()
        raw = codecs.BOM_UTF8+"原样保存".encode()
        self.file.write_bytes(raw)
        original = self.library.agent_file()
        self.assertEqual(original,self.library.save_agent_file(original["version"],"原样保存"))
        self.assertEqual(raw,self.file.read_bytes())
        for data in (b"bad\x00",b"\xff"):
            self.file.write_bytes(data)
            with self.assertRaises(ValueError):self.library.agent_file()
        self.file.unlink()
        self.file.mkdir()
        with self.assertRaises(ValueError):self.library.agent_file()

    def test_locked_file_requires_existing_name_and_allows_shared_readers(self):
        import local_agent_file as agent
        from local_backend import session
        self.library.personal_id()
        with session(self.library.personal_path) as (project,_),agent.control_folder(project) as parent:
            with self.assertRaises(FileNotFoundError):
                with agent.locked_member(parent,agent.NAME):pass
            self.assertFalse(self.file.exists())
            self.file.write_bytes(b"existing")
            with agent.store.open_at(parent,agent.NAME,agent.store.READ,1,agent.store.FILE,share=5):
                with agent.locked_member(parent,agent.NAME) as fd:
                    self.assertEqual("existing",agent.file_snapshot(fd,project)["content"])

    def test_changed_registered_control_directory_is_refused(self):
        import local_agent_file as agent
        from local_backend import session
        self.library.personal_id()
        with session(self.library.personal_path) as (project,_):
            with patch.object(project,"control_key","another-directory"), self.assertRaises(PermissionError):
                with agent.control_folder(project):pass

    def test_reader_waits_for_in_progress_publish(self):
        from threading import Event
        from concurrent.futures import TimeoutError
        import local_agent_file as agent
        saved = self.library.save_agent_file("absent","old")
        moved,release,started = Event(),Event(),Event()
        publish_new = agent.publish_new
        def pause(*args):
            moved.set()
            if not release.wait(5):raise RuntimeError("Timed out waiting for test reader")
            publish_new(*args)
        def read():
            started.set()
            return self.library.agent_file()
        with patch.object(agent,"publish_new",pause),ThreadPoolExecutor(2) as pool:
            writer=pool.submit(self.library.save_agent_file,saved["version"],"new")
            try:
                self.assertTrue(moved.wait(5))
                reader=pool.submit(read)
                self.assertTrue(started.wait(5))
                with self.assertRaises(TimeoutError):reader.result(timeout=.2)
            finally:release.set()
            self.assertEqual("new",writer.result()["content"])
            self.assertEqual("new",reader.result()["content"])

    def test_version_has_exact_shape(self):
        for version in [None,"","x"*64,"a"*63,"0"*65,"ABSENT","absent\n"]:
            with self.subTest(version=version),self.assertRaises(ValueError):
                self.library.save_agent_file(version,"test")
        self.assertFalse(self.library.personal_path.exists())
