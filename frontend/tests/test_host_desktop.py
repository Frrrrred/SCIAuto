from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import os
import json

from local_backend import Library
from workbench.project import Busy


class HostDesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.target = Library(self.home / "target", [])
        self.source = Library(self.home / "source", [])

    def test_transfer_preserves_source_and_rejects_stale_target(self):
        self.source.save_agent_file("absent", "来源资料 🌍")
        snapshot = self.source.export_host()
        before = self.target.save_agent_file("absent", "原目标")
        with self.assertRaises(Busy):
            self.target.import_host("absent", snapshot)
        after = self.target.import_host(before["version"], snapshot)
        self.assertEqual(after["content"], self.source.agent_file()["content"])
        self.assertEqual(after, self.target.import_host(before["version"], snapshot))
        with self.assertRaises(ValueError):
            self.source.import_host(snapshot["version"], snapshot)
        with self.assertRaises(ValueError):
            self.target.import_host(after["version"], snapshot | {"content":"错误内容"})

    def test_preferences_survive_reopen_and_keep_theme_independent(self):
        self.assertIsNone(self.target.preferences()["version"])
        saved = self.target.set_preference("locale","fr",None)
        again = Library(self.target.root, [])
        self.assertEqual(saved,again.preferences())
        with self.assertRaises(Busy):
            again.set_preference("sound","bell",None)
        with self.assertRaises(ValueError):
            again.set_preference("notifications",1,saved["version"])
        self.assertEqual("dark",again.appearance()["theme"])

    def test_sources_require_an_existing_accessible_profile_and_pin_both_versions(self):
        settings={"A":str(self.source.root),"self":str(self.target.root),"missing":str(self.home/"offline"),"bad":0}
        with patch.dict(os.environ,SCIAUTO_HOST_LIBRARIES=json.dumps(settings)):
            self.assertEqual([],self.target.host_sources())
            source=self.source.save_agent_file("absent","first")
            entry,=self.target.host_sources()
            self.source.save_agent_file(source["version"],"second")
            with self.assertRaises(Busy):self.target.copy_host(entry["id"],entry["version"],"absent")
            with self.assertRaises(FileNotFoundError):self.target.copy_host("missing","none","absent")
            entry,=self.target.host_sources()
            result=self.target.copy_host(entry["id"],entry["version"],"absent")
            self.assertEqual("second",result["content"])
            self.assertEqual(["A"],[row["host"] for row in self.target.host_sources()])
            self.assertFalse((self.home/"offline").exists())
        with patch.dict(os.environ,SCIAUTO_HOST_LIBRARIES="[]"),self.assertRaises(ValueError):
            self.target.host_sources()

    def test_notification_setting_accepts_both_boolean_states(self):
        first=self.target.set_preference("notifications",True,None)
        self.assertIs(self.target.preferences()["notifications"],True)
        self.target.set_preference("notifications",False,first["version"])
        self.assertIs(self.target.preferences()["notifications"],False)

    def test_portable_format_validates_types_names_and_limits_before_writing(self):
        self.source.save_agent_file("absent","original")
        profile=self.source.export_host()
        for bad in (None,[],profile|{"extra":1},profile|{"host":3},profile|{"format":"other"},
                    profile|{"id":"x"*129},profile|{"host":""},profile|{"host":"h"*257}):
            with self.subTest(profile=type(bad)),self.assertRaises(ValueError):
                self.target.import_host("absent",bad)
        self.assertFalse(self.target.agent_file()["exists"])
        result=self.target.import_host("absent",profile|{"host":"h"*256,"id":"x"*128})
        self.assertEqual("original",result["content"])

    def test_simultaneous_preference_edits_have_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        first=self.target.set_preference("sound","off",None)
        start=Barrier(2)
        def change(sound):
            start.wait(timeout=5)
            try:return self.target.set_preference("sound",sound,first["version"])["sound"]
            except Busy:return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(change,("chime","harp")))
        winners=[value for value in results if value]
        self.assertEqual([self.target.preferences()["sound"]],winners)

    def test_settled_feed_is_scoped_and_cursor_does_not_replay(self):
        project=self.target.create("scope")["id"]
        chat=self.target.new_chat(project)["id"]
        from workbench.identity import current_sid
        task=SimpleNamespace(lease=SimpleNamespace(sid=current_sid()),chat=chat,id="job")
        journal=self.target.live
        journal.complete(project,task,"stopped")
        self.assertEqual({"cursor":0,"events":[]},self.target.completions(None))
        journal.complete(project,task,"done")
        serial,items=journal.completions("other",0)
        self.assertEqual([],items)
        actual=self.target.completions(0)
        self.assertEqual([("job",chat,"done")],[(e["job"],e["chat"],e["status"]) for e in actual["events"]])
        self.assertEqual([],self.target.completions(serial)["events"])
        journal.complete("missing",task,"failed")
        self.assertEqual([],self.target.completions(serial)["events"])
        with self.assertRaises(ValueError):self.target.completions(-1)

    def test_real_native_terminal_echo_resize_exit(self):
        terminal = self.target.terminals
        self.addCleanup(terminal.close_all)
        opened = terminal.open(85,24)
        sid = opened["session"]
        import time
        def until(find):
            end = time.monotonic()+12
            while time.monotonic()<end:
                state = terminal.read(sid,0)
                if find(state): return state
                time.sleep(.1)
            self.fail("terminal response missing")
        until(lambda s: ">" in s["text"])
        terminal.resize(sid,100,30)
        terminal.write(sid,1,"echo SCI%COMSPEC:~-7%OK\r")
        state = until(lambda s: "SCIcmd.exeOK" in s["text"])
        self.assertIn("SCIcmd.exeOK",state["text"])
        terminal.close(sid)
        with self.assertRaises(KeyError):
            terminal.read(sid,0)

