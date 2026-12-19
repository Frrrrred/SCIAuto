"""Stand-alone Docker gate against synthetic procfs and SQLite fixtures."""
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from release.desktop import DockerActivity as gate
from release.desktop import upgrade_preflight


def write(path, *queries):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        for statement in queries:
            db.execute(statement)
        db.commit()


def snapshot(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes())
            for p in root.rglob("*") if p.is_file()}


class DockerActivityTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.library = root / "projects"
        self.proc = root / "proc"
        self.process(1, "sciauto-workben")
        self.process(713, "python3")
        self.library.mkdir()
        self.db = self.library / "私人 #2/.sciauto/project.sqlite3"
        self.schedule = self.library / ".sciauto-control/automations.sqlite3"

    def process(self, pid, name):
        path = self.proc / str(pid)
        path.mkdir(parents=True, exist_ok=True)
        (path / "comm").write_bytes(name.encode() + b"\n")

    def check(self, expected, pid=713):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = gate.main(self.library, self.proc, pid)
        self.assertEqual((result, out.getvalue(), err.getvalue()),
                         (expected, ("idle\n", "busy\n", "unknown\n")[expected], ""))

    def project(self, *extra):
        write(self.db, "CREATE TABLE jobs(status TEXT)", "INSERT INTO jobs VALUES('done'),('failed'),('stopped')", *extra)

    def schedule_db(self):
        write(self.schedule, "PRAGMA journal_mode=WAL", "CREATE TABLE automations(enabled, schedule_kind)",
              "CREATE TABLE automation_runs(status)", "INSERT INTO automations VALUES(1,'manual'),(0,'daily')",
              "INSERT INTO automation_runs VALUES('ok')")

    def test_idle_empty_and_finished_without_writes(self):
        self.check(0)
        self.project("CREATE TABLE research_goals(state)", """INSERT INTO research_goals VALUES('{"status":"complete"}')""",
                     "CREATE TABLE dag_operations(state)", "INSERT INTO dag_operations VALUES('done'),('failed')")
        self.schedule_db()
        (self.db.parent.parent / "private.txt").write_text("not read")
        before = snapshot(self.library)
        with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connect:
            self.check(0)
        self.assertEqual(snapshot(self.library), before)
        self.assertEqual({call.args[0] for call in connect.call_args_list},
                         {p.as_uri()+"?mode=ro&immutable=1" for p in (self.db, self.schedule)})
        for call in connect.call_args_list:
            self.assertEqual(call.kwargs, {"uri": True, "timeout": 0})

    def test_stdin_standalone_without_application_imports(self):
        script = Path(gate.__file__).read_text(encoding="utf8")
        script = script.replace('Path("/data/projects")', f"Path({str(self.library)!r})")
        script = script.replace('Path("/proc")', f"Path({str(self.proc)!r})").replace('os.getpid()', '713')
        result = subprocess.run([sys.executable, "-IB", "-"], input=script.encode(), capture_output=True,
                                cwd=self.proc.parent, timeout=10)
        self.assertEqual((result.returncode, result.stdout.splitlines(), result.stderr), (0, [b"idle"], b""))

    def test_preflight_and_service_tables_in_another_project(self):
        self.project()
        second = self.library / "another" / ".sciauto/project.sqlite3"
        states = {
            "jobs": ("status", ("running", "queued", "armed", "sent", "stopping", "unknown", None, "new")),
            "dag_operations": ("state", ("accepted", "dispatched", "unknown")),
            "workflow_versions": ("status", ("pending",)),
            "image_jobs": ("state", ("pending", "unknown")),
            "research_joins": ("status", ("pending",)),
            "finished_research": ("unused", ("any",)),
            "research_goals": ("state", tuple('{"status":"%s"}' % s for s in ("ready", "resume", "running", "unknown"))),
            "notebook_events": ("ended", (None,)),
            "turn_pending": ("unused", ("any",)),
            "replay_tasks": ("state", ("queued", "running", "paused", "finishing")),
        }
        self.assertFalse(upgrade_preflight._PROJECT_QUERIES.keys() - states.keys())
        write(second, *(f"CREATE TABLE {table}({column})" for table, (column, _) in states.items()))
        for table, (_, values) in states.items():
            for value in values:
                with self.subTest(table=table, value=value), closing(sqlite3.connect(second)) as db:
                    db.execute(f"INSERT INTO {table} VALUES(?)", (value,))
                    db.commit()
                    self.check(1)
                    db.execute(f"DELETE FROM {table}")
                    db.commit()
        self.check(0)

    def test_blocked_only_after_no_steps_are_in_flight(self):
        self.project("CREATE TABLE research_goals(state)")
        quiet = dict(status="blocked", inflight=False, owner=[1, 123], toolInflight=None,
                     inflightNodes={}, subInflight=[], nodeStates={"task": "failed"})
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO research_goals VALUES(?)", (json.dumps(quiet),))
            db.commit()
            self.check(0)
            uncertain = ({"status":"blocked"}, {"inflight":0}, {"inflight":True},
                         {"toolInflight":"tool"}, {"toolInflight":["id"]}, {"subInflight":["child"]},
                         {"inflightNodes":{"id":{}}}, {"inflightNodes":"{}"}, {"pendingExport":{}},
                         {"preparedFile":{}}, {"nodeStates":{"x":"running"}}, {"nodeStates":{"x":"effect_unknown"}})
            for change in uncertain:
                with self.subTest(change=change):
                    state = change if "status" in change else dict(quiet, **change)
                    db.execute("UPDATE research_goals SET state=?", (json.dumps(state),))
                    db.commit()
                    self.check(1)

    def test_persistent_tmux_metadata_is_not_an_ssh_process(self):
        self.project("CREATE TABLE ssh_terminal_tabs(copy TEXT NOT NULL,id TEXT NOT NULL,"
                     "number INTEGER NOT NULL,position INTEGER NOT NULL,PRIMARY KEY(copy,id))")
        with closing(sqlite3.connect(self.db)) as db:
            for n in range(1, 6):
                db.execute("INSERT INTO ssh_terminal_tabs VALUES(?,?,?,?)", ("a"*32, str(n)*32, n, n-1))
                db.commit()
                self.check(0 if n <= 4 else 1)
        write(self.db, "DELETE FROM ssh_terminal_tabs WHERE number>2")
        self.process(721, "ssh")
        self.check(1)

    def test_invalid_tab_values_or_schema_block_even_without_process(self):
        self.project("CREATE TABLE ssh_terminal_tabs(copy TEXT NOT NULL,id TEXT NOT NULL,"
                     "number INTEGER NOT NULL,position INTEGER NOT NULL,PRIMARY KEY(copy,id))")
        with closing(sqlite3.connect(self.db)) as db:
            legacy = "shell:" + "a"*32 + ":ssh-password-" + "b"*64
            db.execute("INSERT INTO ssh_terminal_tabs VALUES(?,?,?,?)", (legacy, "c"*32, 1, 1))
            db.commit()
            self.check(0)
            db.execute("DELETE FROM ssh_terminal_tabs")
            for row in (("bad", "b"*32, 1, 0), ("a"*32, "g"*32, 1, 0), ("a"*32, "b"*32, 0, 0),
                        (legacy[:-1]+"z", "b"*32, 1, 0), (legacy+"a", "b"*32, 1, 0),
                        (legacy.replace("password","unknowns"), "b"*32, 1, 0),
                        (legacy.replace("a"*32, "x"*32), "b"*32, 1, 0),
                        ("a"*32, "b"*32, 1, -1), ("a"*32, "b"*32, 1, "none")):
                with self.subTest(row=row):
                    db.execute("INSERT OR REPLACE INTO ssh_terminal_tabs VALUES(?,?,?,?)", row)
                    db.commit()
                    self.check(1)
                    db.execute("DELETE FROM ssh_terminal_tabs")
        write(self.db, "DROP TABLE ssh_terminal_tabs", "CREATE TABLE ssh_terminal_tabs(unused)")
        self.check(2)

    def test_automation(self):
        self.schedule_db()
        self.assertEqual(set(upgrade_preflight._SCHEDULE_QUERIES), {"automations", "automation_runs"})
        for status in ("running", "stopping", "queued", "unknown"):
            with self.subTest(status=status):
                write(self.schedule, f"UPDATE automation_runs SET status='{status}'")
                self.check(1)
        write(self.schedule, "UPDATE automation_runs SET status='ok'", "UPDATE automations SET enabled=1")
        self.check(1)

    def test_open_wal_and_sidecars_do_not_create_or_update_files(self):
        self.schedule_db()
        with closing(sqlite3.connect(self.schedule)) as writer:
            writer.execute("INSERT INTO automation_runs VALUES('running')")
            writer.commit()
            self.assertTrue(Path(str(self.schedule)+"-wal").is_file())
            before = snapshot(self.library)
            self.check(2)
            self.assertEqual(before, snapshot(self.library))
        self.check(1)
        self.schedule.unlink()
        self.project()
        for suffix in ("-shm", "-wal", "-journal"):
            with self.subTest(suffix=suffix):
                side = Path(str(self.db)+suffix)
                side.touch()
                self.check(2)
                side.unlink()

    def test_missing_schedule_with_sidecars_and_invalid_control_block(self):
        self.schedule.parent.mkdir()
        self.check(0)
        Path(str(self.schedule)+"-wal").touch()
        self.check(2)

    def test_catalog_rejects_non_directories_and_invalid_state(self):
        self.db.parent.parent.mkdir()
        self.db.parent.touch()
        self.check(2)
        self.db.parent.unlink()
        self.project("CREATE TABLE research_goals(state)", "INSERT INTO research_goals VALUES('not JSON')")
        self.check(2)
        write(self.db, "DROP TABLE research_goals")
        self.schedule.parent.touch()
        self.check(2)

    def test_missing_roots_and_time_budget(self):
        with patch.object(gate.time, "monotonic", side_effect=[0, 8]):
            self.check(2)
        self.library.rmdir()
        self.check(2)
        self.project()
        with patch.object(gate.time, "monotonic", side_effect=[0] + [1000]*16):
            self.check(2)
        with patch.object(gate.time, "monotonic", return_value=8), self.assertRaises(TimeoutError):
            gate._catalog(self.library, 8)

    def test_sqlite_stops_at_deadline_and_rejects_shadow_table_names(self):
        self.project("CREATE INDEX turn_pending ON jobs(status)")
        with closing(sqlite3.connect(self.db)) as db, self.assertRaises(ValueError):
            gate._tables(db, gate._PROJECT)
        write(self.db, "DROP INDEX turn_pending")
        deadlines = []

        class Connection(sqlite3.Connection):
            def set_progress_handler(self, callback, steps):
                deadlines.append(callback)
                return super().set_progress_handler(callback, steps)

        connect = sqlite3.connect
        with patch.object(gate.time, "monotonic", return_value=0), patch.object(
                sqlite3, "connect", side_effect=lambda *a, **kw: connect(*a, factory=Connection, **kw)):
            self.check(0)
        with patch.object(gate.time, "monotonic", return_value=8):
            self.assertTrue(deadlines[0]())

    def test_wrong_file_types_and_windows_junctions_rejected_before_sqlite(self):
        self.db.mkdir(parents=True)
        with patch.object(sqlite3, "connect") as connect:
            self.check(2)
            connect.assert_not_called()
        marker = self.library / "ordinary-file"
        marker.touch()
        with self.assertRaises(ValueError):
            gate._catalog(marker, float("inf"))
        info = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path, "lstat", return_value=info), self.assertRaises(ValueError):
            gate._entry(self.db)

    def test_project_disappears_or_is_redirected_during_scan(self):
        self.project()
        original = Path.lstat
        folder = self.db.parent.parent
        for replacement in (None, os.stat_result((stat.S_IFLNK,)*10)):
            def changed(path):
                if path != folder:
                    return original(path)
                if replacement is None:
                    raise FileNotFoundError
                return replacement

            with patch.object(Path, "lstat", changed):
                self.check(2)

    def test_extra_process_or_missing_pid_fails_closed(self):
        self.check(2, 1)
        self.check(2, 999)
        self.process(1, "unknown")
        self.check(2)
        self.process(1, "sciauto-workben")
        for name in ("ssh", "sh", "ipykernel", "private-worker"):
            self.process(756, name)
            self.check(1)

    def test_incomplete_restore_malformed_and_linked_database(self):
        marker = self.library / ".sciauto-restore-incomplete"
        marker.touch()
        self.check(2)
        marker.unlink()
        self.db.parent.mkdir(parents=True)
        self.check(2)
        self.db.write_bytes(b"private config and credentials")
        self.check(2)
        self.db.unlink()
        write(self.db, "CREATE TABLE unrecognised(x)")
        self.check(2)
        write(self.db, "CREATE TABLE jobs(status TEXT)", "CREATE VIEW turn_pending AS SELECT 1 WHERE 0")
        self.check(2)
        write(self.db, "DROP VIEW turn_pending")
        os.link(self.db, self.library / "other")
        self.check(2)

    def test_error_and_late_changes_do_not_disclose_details(self):
        self.project()
        with patch.object(sqlite3, "connect", side_effect=PermissionError("private path")):
            self.check(2)
        connect = sqlite3.connect
        journal = Path(str(self.db)+"-journal")
        for change, result in ((journal.touch, 2), ((self.library/"late").touch, 2),
                               (lambda: self.process(777, "ssh"), 1)):
            def late(*args, **kwargs):
                change()
                return connect(*args, **kwargs)
            with patch.object(sqlite3, "connect", side_effect=late):
                self.check(result)
            journal.unlink(missing_ok=True)
