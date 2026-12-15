"""Exercise legacy tables without a Git checkout or an installed older application."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from workbench.project import Busy


class ResearchUpgrade(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())) / "研究 项目库"
        self.lib = Library(self.home, [])

    def columns(self):
        with self.lib.profile_scope(None) as (project, _), project.transaction() as db:
            return {row[1] for row in db.execute("PRAGMA table_info(desktop_preferences)")}

    def test_updating_older_sound_preferences_does_not_enable_auto_handoff(self):
        self.lib.personal_id()
        with self.lib.profile_scope(None) as (project, _), project.transaction(write=True) as db:
            db.execute("""CREATE TABLE desktop_preferences(id INTEGER PRIMARY KEY,
                locale TEXT, sound TEXT, notifications INTEGER, version TEXT)""")
            db.execute("INSERT INTO desktop_preferences VALUES(1, 'zh-CN', 'bell', 1, 'v1')")
        self.assertIs(self.lib.preferences()["autoHandoff"], False)
        self.lib.set_preference("sound", "off", "v1")
        prefs = Library(self.home, []).preferences()
        self.assertEqual((prefs["sound"], prefs["autoHandoff"]), ("off", False))

    def test_legacy_preferences_migrate_once_and_rollback_on_stale_write(self):
        theme = self.lib.set_appearance("light", None)
        # Six-column layout from the legacy desktop compatibility fixture.
        with self.lib.profile_scope(None) as (project, _), project.transaction(write=True) as db:
            db.execute("""CREATE TABLE desktop_preferences(id INTEGER PRIMARY KEY,
                locale TEXT, sound TEXT, notifications INTEGER, version TEXT, auto_handoff INTEGER)""")
            db.execute("INSERT INTO desktop_preferences VALUES(1, 'zh-CN', 'bell', 1, 'v1', 1)")

        before = self.columns()
        with self.assertRaises(Busy):
            self.lib.set_preference("sound", "ding", "outdated")
        self.lib = Library(self.home, [])
        self.assertEqual(self.columns(), before)
        old = self.lib.preferences()
        self.assertEqual(old, dict(locale="zh-CN", sound="bell", notifications=True, version="v1",
                                   autoHandoff=True, explicitAutoHandoff=True,
                                   softWatermarkPct=75, hardWatermarkPct=82))

        saved = self.lib.set_preference("sound", "ding", "v1")
        self.assertNotEqual(saved["version"], "v1")
        self.assertEqual(saved, old | {"version": saved["version"], "sound": "ding"})
        for _ in range(2):
            self.lib = Library(self.home, [])
            self.assertEqual(self.columns() - before, {"auto_handoff_explicit", "soft_watermark", "hard_watermark"})
            self.assertEqual(self.lib.preferences(), saved)
            self.assertEqual(self.lib.set_preference("sound", "ding", saved["version"]), saved)
            self.assertEqual(self.lib.appearance(), theme)

    def test_legacy_manuscript_survives_failed_first_save_then_idempotent_retry(self):
        pid = self.lib.create("流量 校准")["id"]
        chat = self.lib.new_chat(pid)["id"]
        scope = pid, chat, "typ"
        source = '= 旧稿\n#include "supp.typ"'
        package = dict(folder="", entry="main.typ", files={"supp.typ": "样本数 3"})
        # Frozen a41bfc8 storage contract, deliberately independent of current save code.
        with self.lib.profile_scope(pid) as (project, _), project.transaction(write=True) as db:
            db.execute("""CREATE TABLE manuscripts(chat TEXT REFERENCES chats(id),kind TEXT,
                rev INTEGER,source TEXT NOT NULL,PRIMARY KEY(chat,kind,rev))""")
            db.execute("""CREATE TABLE manuscript_packages(chat TEXT,kind TEXT,
                rev INTEGER,data TEXT NOT NULL,PRIMARY KEY(chat,kind,rev))""")
            db.execute("INSERT INTO manuscripts VALUES(?, 'typ', 1, ?)", (chat, source))
            db.execute("INSERT INTO manuscript_packages VALUES(?, 'typ', 1, ?)",
                       (chat, json.dumps(package, ensure_ascii=False)))

        self.lib = Library(self.home, [])
        updated = source + "\n附加说明"
        # Fail after both source and attachment inserts, before the transaction commits.
        with patch("local_research.round_log.source_saved", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "disk full"):
                self.lib.save_draft(*scope, 1, updated)
        self.lib = Library(self.home, [])
        state = self.lib.research_desk(*scope)
        self.assertEqual((state["versions"], state["source"], state["package"]), ([1], source, package))
        for _ in range(2):
            self.assertEqual(self.lib.save_draft(*scope, 1, updated)["rev"], 2)
            self.lib = Library(self.home, [])
            self.assertEqual(self.lib.research_desk(*scope)["versions"], [2, 1])
            diff = self.lib.draft_diff(*scope, 1, 2)
            self.assertEqual((diff["original"], diff["modified"]), (source, updated))
            self.assertEqual((diff["beforePackage"], diff["afterPackage"]), (package, package))
