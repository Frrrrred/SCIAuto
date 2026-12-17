"""Offline-only project maintenance. Never use real projects, credentials or network."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

from frontend.tests._paths import ensure_test_paths
ensure_test_paths()

from local_backend import Library
from workbench import dag_executor as dag, runtime_paths
from workbench.project import Project, AccessDenied
from workbench.tests.test_experiment_snapshot import seed_workflow


def hashes(root):
    return {f.relative_to(root).as_posix():hashlib.sha256(f.read_bytes()).hexdigest()
            for f in root.rglob("*") if f.is_file()}


class OfflineRecovery(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, SCIAUTO_PYTHON=sys.executable,
                                     SCIAUTO_BLIND_VAULT_DIR=str(self.base/"vault")))
        self.lib = Library(self.base/"library", [])
        item = self.lib.create("合成 数据")
        self.project = item["id"]
        self.root = Path(item["workdir"])
        self.chat = self.lib.new_chat(self.project)["id"]
        self.db = self.root/".sciauto/project.sqlite3"
        self.snapshot, self.target = self.base/"离线 备份", self.base/"恢复 项目"
        self.enterContext(patch.object(runtime_paths, "execution_python", return_value=sys.executable))

    def cli(self, *args, success=True):
        proc = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "workbench.project_recovery", *args],
                              cwd=Path(__file__).resolve().parents[2], capture_output=True, timeout=50)
        self.assertEqual(proc.returncode, 0 if success else 2, proc.stderr.decode("utf8")[-300:])
        data = json.loads(proc.stdout)
        self.assertIs(data["ok"], success)
        return data

    def action(self, op, **values):
        return self.lib.lab_resources(self.project, "r18-front", dict(
            action="workflow-experiment-"+op,chat=self.chat,**values))

    def record(self, name):
        with self.lib.lane_reader(self.project) as (project, lease, _):
            state = seed_workflow(project, lease, workflow=name, chat=self.chat)
            dag.save_workflow_state(self.root, state)
        return self.action("record", workflowId=name, workflowRevision=dag.workflow_revision(state))["item"]

    def backup(self, success=True):
        data = self.cli("backup", self.root, self.snapshot, "--project-id", self.project, "--offline", success=success)
        return data.get("sha256")

    def restore(self, sha, success=True):
        return self.cli("restore", self.snapshot, self.target, "--sha256", sha, "--project-id", self.project,
                        "--offline", "--rebind", success=success)

    def test_separate_processes_restore_c4_ledger_with_explicit_new_identity(self):
        first = self.record("first")
        second = self.record("second")
        original = hashes(self.root)
        (self.root/"空目录").mkdir()
        sha = self.backup()
        self.assertEqual(hashlib.sha256((self.snapshot/"manifest.json").read_bytes()).hexdigest(), sha)
        backup = hashes(self.snapshot)
        self.cli("verify", self.snapshot, "--sha256", sha, "--against", self.root)
        with self.assertRaises(AccessDenied):
            Project.open(self.snapshot/"payload")
        reply = self.restore(sha)
        self.assertNotEqual(reply["projectId"], self.project)
        self.assertEqual(reply["sourceProjectId"], self.project)
        self.assertEqual(hashes(self.snapshot), backup)
        self.assertEqual(hashes(self.root), original)
        self.assertTrue((self.target/"空目录").is_dir())
        self.lib = Library(self.base, [])
        self.project = reply["projectId"]
        linked = reply["versions"]
        items = self.action("list")["items"]
        self.assertEqual([r["id"] for r in items], [linked[second["id"]], linked[first["id"]]])
        self.assertNotEqual(items[0]["id"], second["id"])
        self.assertEqual(items[0]["duplicateOf"], items[1]["id"])
        self.assertEqual(items[0]["workflowRevision"], second["workflowRevision"])
        checked = self.action("check", versionId=items[0]["id"], includeLinks=True)
        self.assertTrue(checked["current"]["reusable"])
        self.assertEqual(checked["lineage"]["versionId"], linked[second["id"]])
        self.assertEqual(checked["lineage"]["steps"][1]["parents"], [dict(node="read", after=True, files=[])])
        from sciauto.contracts import DomainError
        with self.assertRaises(DomainError) as exc:
            self.action("check", versionId=second["id"], includeLinks=True)
        self.assertEqual(exc.exception.code, "experiment_missing")
        self.assertIn("metrics.json", self.action("reuse",versionId=items[0]["id"])["reference"])
        for path, sha in original.items():
            if path != ".sciauto/project.sqlite3":
                self.assertEqual(hashes(self.target)[path], sha)
        with Project.open(self.target) as restored, restored.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM grants").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM dag_operations WHERE state!='done'").fetchone()[0], 0)
            self.assertGreater(db.execute("SELECT generation FROM grants").fetchone()[0], 1)

    def test_cold_snapshot_can_roll_back_without_overwriting_newer_work(self):
        (self.root/"out.txt").write_text("old")
        sha = self.backup()
        (self.root/"out.txt").write_text("new")
        self.cli("verify", self.snapshot, "--sha256", sha, "--against", self.root, success=False)
        self.cli("restore", self.snapshot, self.root, "--sha256", sha, "--offline", "--project-id",
                 self.project, "--rebind", success=False)
        self.restore(sha)
        self.assertEqual((self.target/"out.txt").read_text(), "old")
        self.assertEqual((self.root/"out.txt").read_text(), "new")
        self.restore(sha, success=False)
        self.assertEqual((self.target/"out.txt").read_text(), "old")
        with Project.open(self.target) as restored, restored.transaction() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='experiment_versions'").fetchone())

    def test_dirty_or_unbound_source_never_creates_an_archive(self):
        from workbench import project_recovery as api
        for sql in ("INSERT INTO grants VALUES('second','reader',1)",
                    "UPDATE project SET object_key='other'",
                    "CREATE TRIGGER flag AFTER UPDATE ON project BEGIN SELECT 1; END",
                    "CREATE TABLE unknown_capabilities(id TEXT)",
                    "INSERT INTO jobs VALUES('job','chat','actor',1,'m','label','running',0,0,0)"):
            with self.subTest(sql=sql),closing(sqlite3.connect(self.db)) as db:
                db.execute(sql)
                db.commit()
                before = hashes(self.root)
                with self.assertRaises((OSError, ValueError, sqlite3.Error)):
                    api.backup(self.root, self.snapshot, self.project, offline=True)
                self.assertFalse(self.snapshot.exists())
                self.assertEqual(before, hashes(self.root))
                if sql.startswith("UPDATE"):
                    from workbench.identity import directory_key
                    db.execute("UPDATE project SET object_key=?", (directory_key(self.root),))
                elif "TRIGGER" in sql:
                    db.execute("DROP TRIGGER flag")
                elif "CREATE TABLE" in sql:
                    db.execute("DROP TABLE unknown_capabilities")
                elif "jobs" in sql:
                    db.execute("DELETE FROM jobs")
                else:
                    db.execute("DELETE FROM grants WHERE sid='second'")
                db.commit()

    def test_active_or_preapproved_workflow_refused(self):
        from workbench import project_recovery as api
        self.record("study")
        path = self.root/".sciauto/workflows/study.json"
        state = json.loads(path.read_text(encoding="utf8"))
        for change in (dict(status="running"),dict(approvedGates={"calculate":{"approved":True}}),
                       dict(programApproval={"approved":True}),dict(pending=[{}])):
            path.write_text(json.dumps(dict(state, **change)))
            with self.subTest(change=change),self.assertRaises((OSError, ValueError)):
                api.backup(self.root, self.snapshot, self.project, offline=True)
            self.assertFalse(self.snapshot.exists())

    def test_missing_consent_wrong_identity_corrupt_data_and_sidecars(self):
        self.cli("backup", self.root, self.snapshot, "--project-id", self.project, success=False)
        self.cli("backup", self.root, self.snapshot, "--project-id", "0"*32, "--offline", success=False)
        (self.root/"input.dat").write_bytes(b"data")
        sha = self.backup()
        self.cli("restore", self.snapshot, self.target, "--project-id", self.project, "--sha256", sha,
                 "--offline", success=False)
        self.restore("0"*64, success=False)
        self.cli("restore", self.snapshot, self.target, "--project-id", "0"*32, "--sha256", sha,
                 "--offline", "--rebind", success=False)
        (self.snapshot/"payload/input.dat").write_bytes(b"loss")
        self.restore(sha, success=False)
        self.assertFalse(self.target.exists())

    def test_forbidden_files_sidecars_and_hardlinks(self):
        from workbench import project_recovery as api
        for name in (".sciauto/project.sqlite3-wal",".sciauto/pending",".env",".sciauto-progress/old.bin"):
            path = self.root/name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"test")
            with self.subTest(name=name),self.assertRaises((OSError, ValueError)):
                api.backup(self.root, self.snapshot, self.project, offline=True)
            path.unlink()
        external = self.base/"other"
        external.write_bytes(b"test")
        os.link(external, self.root/"input")
        with self.assertRaises((OSError, ValueError)):
            api.backup(self.root, self.snapshot, self.project, offline=True)
        self.assertFalse(self.snapshot.exists())

    def test_absolute_and_outside_program_paths_refused(self):
        from workbench import project_recovery as api
        for i, path in enumerate(("C:/input.csv","../external.json","/tmp/old.csv","\\\\server\\share\\metric")):
            with self.lib.lane_reader(self.project) as (project, lease, _):
                code = f"from pathlib import Path\nPath({path!r}).write_text('x')"
                state = seed_workflow(project, lease, workflow=f"old{i}", chat=self.chat, code=code)
                dag.save_workflow_state(self.root, state)
            with self.subTest(path=path),self.assertRaisesRegex(ValueError, "路径"):
                api.backup(self.root,self.snapshot,self.project,offline=True)
            (self.root/".sciauto/workflows"/f"old{i}.json").unlink()
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("DELETE FROM dag_attempts WHERE op IN (SELECT op FROM dag_operations WHERE wf=?)", (f"old{i}",))
                db.execute("DELETE FROM dag_operations WHERE wf=?", (f"old{i}",))

    def test_changed_input_remains_invalid_after_explicit_rebinding(self):
        from workbench import project_recovery as api
        from sciauto.contracts import DomainError
        row = self.record("base")
        (self.root/"data.json").write_bytes(b"new input")
        digest = api.backup(self.root,self.snapshot,self.project,offline=True)["sha256"]
        result = api.restore(self.snapshot,self.target,self.project,digest,offline=True,rebind=True)
        self.lib = Library(self.base, [])
        self.project = result["projectId"]
        fresh_id = result["versions"][row["id"]]
        self.assertEqual(self.action("check",versionId=fresh_id)["current"]["status"], "changed")
        for version in (fresh_id,row["id"]):
            with self.subTest(version=version), self.assertRaises(DomainError):
                self.action("reuse",versionId=version)

    def test_incomplete_permissions_and_unsafe_members_do_not_enter_backups(self):
        from workbench import project_recovery as api
        for name in (".git-credentials", "secrets.json", "credentials.json", ".docker", ".env.local", "user.dpapi"):
            path=self.root/name
            path.write_bytes(b"synthetic")
            with self.subTest(member=name),self.assertRaisesRegex(ValueError, "凭据"):
                api.backup(self.root,self.snapshot,self.project,offline=True)
            path.unlink()

    def test_copy_race_is_detected_before_publication(self):
        from workbench import project_recovery as api
        from workbench import project_recovery_files as files
        source = self.root/"sample.csv"
        source.write_bytes(b"initial")
        inventory = files.inventory

        def raced(root,target=None):
            result = inventory(root,target)
            if target is not None:
                source.write_bytes(b"changed")
            return result

        with patch.object(files,"inventory",side_effect=raced),self.assertRaisesRegex(ValueError, "改变"):
            api.backup(self.root,self.snapshot,self.project,offline=True)
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(source.read_bytes(), b"changed")

    def test_conflicting_target_created_during_restore_is_never_overwritten(self):
        from workbench import project_recovery as api
        from workbench import project_recovery_checks as checks
        sha = api.backup(self.root,self.snapshot,self.project,offline=True)["sha256"]
        original = checks.rebind

        def race(*args):
            self.target.mkdir()
            (self.target/"new.txt").write_bytes(b"must keep")
            return original(*args)

        with patch.object(checks,"rebind",side_effect=race),self.assertRaisesRegex(ValueError,"目标已存在"):
            api.restore(self.snapshot,self.target,self.project,sha,offline=True,rebind=True)
        self.assertEqual(hashes(self.target),{"new.txt":hashlib.sha256(b"must keep").hexdigest()})

    def test_database_writer_cannot_be_snapshotted(self):
        from workbench import project_recovery as api
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises((sqlite3.OperationalError, PermissionError)):
                api.backup(self.root,self.snapshot,self.project,offline=True)
        self.assertFalse(self.snapshot.exists())

    def test_unreadable_or_unbound_version_is_not_migrated(self):
        from workbench import project_recovery as api
        self.record("base")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE experiment_versions SET checksum='invalid'")
        with self.assertRaisesRegex(ValueError,"experiment version"):
            api.backup(self.root,self.snapshot,self.project,offline=True)
        self.assertFalse(self.snapshot.exists())

    def _draft(self):
        version = self.record("base")["id"]
        name = self.action("fork", versionId=version, intent="a"*32)["workflowId"]
        return name, self.root/".sciauto/workflows"/(name+".json")

    def _restore_draft(self, path):
        from workbench import project_recovery as api
        original = hashes(self.root)
        self.assertEqual(api.inspect(self.root, offline=True)["projectId"], self.project)
        self.assertEqual(self.cli("inspect", self.root, "--offline")["projectId"], self.project)
        digest = api.backup(self.root,self.snapshot,self.project,offline=True)["sha256"]
        result = api.restore(self.snapshot,self.target,self.project,digest,offline=True,rebind=True)
        self.assertEqual((self.target/path.relative_to(self.root)).read_bytes(), path.read_bytes())
        self.assertEqual(hashes(self.root), original)
        return Library(self.base, []), result["projectId"]

    def test_conflicting_draft_after_restore_rejected_before_dispatch(self):
        from sciauto.contracts import DomainError
        name, path = self._draft()
        lib, project = self._restore_draft(path)
        original = hashes(self.root)
        copy = hashes(self.target)
        with patch("workbench.agent_tools.execute_tool", side_effect=AssertionError("history overwrite")) as tool:
            with self.assertRaises(DomainError) as failed:
                lib.lab_resources(project,"r18-front",dict(
                    action="workflow-node", chat=self.chat, workflowId=name, nodeOp="resume_workflow"))
            tool.assert_not_called()
        self.assertEqual((failed.exception.code, failed.exception.http_status), ("experiment_protected", 409))
        self.assertEqual(hashes(self.root), original)
        self.assertEqual(hashes(self.target), copy)
        with closing(sqlite3.connect(self.target/".sciauto/project.sqlite3")) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM dag_operations WHERE wf=?", (name,)).fetchone())

    def test_draft_roundtrip_still_requires_human_approval(self):
        self.record("base")
        read = dict(id="read", tool="sciauto_read_file", title="Read", after=[],
                    args=dict(path="data.json"), requiresHumanApproval=True)
        step = dict(id="publish", tool="sciauto_write_file", title="New output", after=["read"],
                    args=dict(path="fresh.json", content="{}"), requiresHumanApproval=True)
        reply = self.lib.lab_resources(self.project, "r18-front", dict(
            action="workflow-create", chat=self.chat, intent="c"*32, nodes=[read,step], executeNow=False))
        name = reply["workflowId"]
        lib, project = self._restore_draft(self.root/".sciauto/workflows"/(name+".json"))
        with patch("workbench.agent_tools.execute_tool", side_effect=AssertionError("review bypass")) as tool:
            held = lib.lab_resources(project,"r18-front",dict(
                action="workflow-node", chat=self.chat, workflowId=name, nodeOp="resume_workflow"))
        tool.assert_not_called()
        self.assertEqual(held["topology"]["status"], "awaiting_human_gate")
        self.assertFalse((self.target/"fresh.json").exists())
        with closing(sqlite3.connect(self.target/".sciauto/project.sqlite3")) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM dag_operations WHERE wf=?", (name,)).fetchone())

    def test_tampered_ready_graph_is_not_restored(self):
        from workbench import project_recovery as api
        _, path = self._draft()
        original = path.read_text(encoding="utf8")
        for field, value in (("programApproval", {"allow":True}), ("done",["read"]), ("events",[1]),
                             ("unknown",{}), ("pending",[]), ("approval",False), ("wrong",True)):
            data = json.loads(original)
            if field=="approval":
                data["tasks"]["read"].pop("requiresHumanApproval")
            elif field=="wrong":
                data["pending"][0]["args"]["path"] = "wrong.csv"
            else:
                data[field]=value
            path.write_text(json.dumps(data))
            with self.subTest(field=field), self.assertRaises(ValueError):
                api.backup(self.root,self.snapshot,self.project,offline=True)
            self.assertFalse(self.snapshot.exists())

    def test_duplicate_and_disordered_completion_refused(self):
        from workbench import project_recovery as api
        self.record("source")
        path = self.root/".sciauto/workflows/source.json"
        state = json.loads(path.read_text(encoding="utf8"))
        for done in (["read","read","calculate"], ["calculate","read"]):
            path.write_text(json.dumps(dict(state,done=done)))
            with self.subTest(done=done), self.assertRaises(ValueError):
                api.backup(self.root,self.snapshot,self.project,offline=True)
            self.assertFalse(self.snapshot.exists())

    def test_isolated_blind_placeholder_and_ownership_refused(self):
        from workbench import project_recovery as api, provenance
        path = self.root/"holdout.csv"
        path.write_bytes(provenance.BLIND_PLACEHOLDER_BYTES)
        with self.assertRaisesRegex(ValueError, "盲"):
            api.backup(self.root,self.snapshot,self.project,offline=True)
        path.write_bytes(b"example")
        with closing(sqlite3.connect(self.root/".sciauto/provenance.sqlite3")) as db, db:
            db.executescript(provenance.SCHEMA)
            db.execute("INSERT INTO path_ownership VALUES ('holdout.csv','blinded_holdout',NULL,NULL,NULL,1)")
        with self.assertRaisesRegex(ValueError, "盲"):
            api.backup(self.root,self.snapshot,self.project,offline=True)

    def test_finished_job_and_empty_memory_scaffold_are_supported(self):
        from workbench import project_recovery as api
        (self.root/".sciauto/memory/topics").mkdir(parents=True,exist_ok=True)
        memory = self.root/".sciauto/memory_fabric.sqlite3"
        with closing(sqlite3.connect(memory)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS memory_entries(id TEXT)")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO jobs SELECT 'j',?,owner,1,'model','label','done',0,1,1 FROM project", (self.chat,))
            db.execute("INSERT INTO messages(job,role,text) VALUES('j','assistant','ok')")
        digest = api.backup(self.root,self.snapshot,self.project,offline=True)["sha256"]
        api.restore(self.snapshot,self.target,self.project,digest,offline=True,rebind=True)
        with closing(sqlite3.connect(self.target/".sciauto/project.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT text FROM messages WHERE job='j'").fetchone()[0], "ok")
        with closing(sqlite3.connect(memory)) as db, db:
            db.execute("INSERT INTO memory_entries VALUES('external')")
        with self.assertRaises(ValueError):
            api.inspect(self.root,offline=True)


    def test_explicit_api_consent_manifest_and_project_identity(self):
        from workbench import project_recovery as api
        with self.assertRaises(ValueError):
            api.inspect(self.root)
        with self.assertRaises(ValueError):
            api.backup(self.root,self.snapshot,self.project)
        data = api.backup(self.root,self.snapshot,self.project,offline=True)
        digest = data["sha256"]
        self.assertEqual(data, api.verify(self.snapshot,digest,against=self.root))
        for consent in ({},dict(offline=True),dict(rebind=True)):
            with self.subTest(consent=consent), self.assertRaises(ValueError):
                api.restore(self.snapshot,self.target,self.project,digest,**consent)
        for project,sha in ((self.project,"0"*64), ("0"*32,digest)):
            with self.subTest(project=project), self.assertRaises(ValueError):
                api.restore(self.snapshot,self.target,project,sha,offline=True,rebind=True)
        self.assertFalse(self.target.exists())
        self.assertTrue(api.restore(self.snapshot,self.target,self.project,digest,offline=True,rebind=True)["ok"])

    def test_rebinding_updates_duplicate_history_and_reports_refusals(self):
        import io
        from workbench import project_recovery as api
        first = self.record("first")
        second = self.record("second")

        def call(code,*argv):
            with patch.object(sys,"argv",["maintenance",*map(str,argv)]),patch.object(sys,"stdout",io.StringIO()) as out:
                self.assertEqual(api.main(),code)
                return json.loads(out.getvalue())
        identity = ["--project-id", self.project]
        self.assertFalse(call(2,"backup",self.root,self.snapshot,*identity)["ok"])
        source = call(0,"backup",self.root,self.snapshot,*identity,"--offline")
        result = call(0,"restore",self.snapshot,self.target,*identity,"--sha256",source["sha256"],"--offline","--rebind")
        self.lib,self.project = Library(self.base, []),result["projectId"]
        items = self.action("list")["items"]
        self.assertEqual([r["id"] for r in items],[result["versions"][v["id"]] for v in (second,first)])
        self.assertEqual(items[0]["duplicateOf"],items[1]["id"])

    def test_wal_project_is_rejected_before_a_writable_connection(self):
        from workbench import project_recovery as api
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=wal").fetchone()[0],"wal")
        original=hashes(self.root)
        connection=sqlite3.connect
        def deny_rw(target,**kwargs):
            if "mode=rw" in target:
                self.fail("opening a WAL database read/write may create sidecar files")
            return connection(target,**kwargs)
        with patch.object(sqlite3,"connect",deny_rw),self.assertRaisesRegex(ValueError,"WAL"):
            api.inspect(self.root,offline=True)
        self.assertEqual(hashes(self.root),original)

    def test_unknown_dag_operations_and_orphan_attempts_are_refused(self):
        from workbench import project_recovery as api
        self.record("base")
        for table,sql in (("dag_operations", "INSERT INTO dag_operations(op,wf,state,node) VALUES('x','base','done','outlier')"),
                          ("dag_attempts", "INSERT INTO dag_attempts(op) VALUES('x')")):
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute(sql)
            with self.subTest(table=table), self.assertRaises(ValueError):
                api.inspect(self.root,offline=True)
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("DELETE FROM "+table+" WHERE op='x'")
