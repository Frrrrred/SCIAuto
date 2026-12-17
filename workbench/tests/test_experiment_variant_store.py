"""Exercise historical variant downloads and closed-project recovery on isolated fixtures."""
import base64
from contextlib import closing
import hashlib
from io import BytesIO
import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from sciauto.contracts import DomainError
from workbench import dag_receipts, project_recovery, project_recovery_records as records
from workbench.tests import test_project_recovery as recovery


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def build(identity, n=1, *, before, changes=None, member="after/metrics.json", content=b"result"):
    result = dict(id=f"{n:032x}", createdAt="2026-12-18T05:06:07+00:00", changes=[], metrics=[], cost={},
                  outputs=[dict(path="metrics.json", beforeSha256=sha(before), afterSha256=sha(content))])
    payload = {"before/metrics.json":before, member:content, "comparison.json":json.dumps(result).encode()}
    manifest = dict(identity, id=result["id"], format="sciauto.experiment-variant.v1",
                    comparisonSha256=dag_receipts.digest(result), files={k:sha(v) for k,v in payload.items()})
    manifest.update(changes or {})
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest).encode())
        for name, data in payload.items():
            archive.writestr(name, data)
    raw = buffer.getvalue()
    return dict(result, archiveSha256=sha(raw)), raw


class VariantStore(TestCase):
    action = recovery.OfflineRecovery.action

    def setUp(self):
        from workbench import experiment_variant_store as variants
        self.store = variants
        recovery.OfflineRecovery.setUp(self)
        from release.tests.candidate_session import INPUT, program
        (self.root/"cases.json").write_bytes(INPUT)
        initial = dict(metric="accuracy", unit="%", value=75.0, split="test", datasetPath="cases.json",
                       sample="fixed", independentUnit="case", uncertaintyRule="fixed cohort", baseline="reference")
        with self.lib.lane_reader(self.project) as (project, lease, _):
            state = recovery.seed_workflow(project, lease, workflow="base", chat=self.chat, source="cases.json",
                                           code=program("metrics",3)["args"]["code"],
                                           output_bytes=json.dumps(initial).encode())
            recovery.dag.save_workflow_state(self.root, state)
        revision = recovery.dag.workflow_revision(state)
        version = self.action("record", workflowId="base", workflowRevision=revision)["item"]["id"]
        self.before = (self.root / "metrics.json").read_bytes()
        draft = self.action("fork", versionId=version, intent="a"*32)
        self.identity = dict(workflowId=draft["workflowId"], workflowRevision=draft["workflowRevision"],
                             versionId=version)
        with self.lib.lane_reader(self.project) as (_, lease, _jobs):
            self.scope = records.scope_key(lease, self.chat)

    def _append(self, db, **options):
        result, raw = build(self.identity, before=self.before, **options)
        self.store.append(db, self.scope, self.identity, result, raw)
        return result, raw

    def test_read_only_absence_and_isolation(self):
        project_recovery.inspect(self.root,offline=True)
        with project_recovery.checks.database(self.db) as db:
            self.assertEqual(self.store.recent(db,self.scope,self.identity), [])
            with self.assertRaises(DomainError):
                self.store.download(db,self.scope,self.identity,"1"*32)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='experiment_variants'").fetchone())
        with closing(sqlite3.connect(self.db)) as db, db:
            result, raw = self._append(db)
            for field, value in (("workflowId","other"),("workflowRevision","f"*64),("versionId","a"*64)):
                wrong = self.identity | {field:value}
                with self.subTest(field=field):
                    self.assertEqual(self.store.recent(db,self.scope,wrong), [])
                    with self.assertRaises(DomainError):
                        self.store.download(db,self.scope,wrong,result["id"])
            self.assertEqual(self.store.recent(db,"f"*64,self.identity), [])
            with self.assertRaises(DomainError):
                self.store.download(db,"f"*64,self.identity,result["id"])
            self.assertEqual(self.store.download(db,self.scope,self.identity,result["id"]),
                             dict(resultId=result["id"], name="variant-"+result["id"]+".zip",
                                  base64=base64.b64encode(raw).decode("ascii"), sha256=sha(raw)))

    def test_newest_five_no_overwrite_or_implicit_commit(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("BEGIN")
            entries = [self._append(db,n=n) for n in (6,2,4,3,1,5)]
            ordered = [pair[0] for pair in reversed(entries[1:])]
            self.assertEqual(self.store.recent(db,self.scope,self.identity), ordered)
            other = build(self.identity, before=self.before, n=6, content=b"another")
            with self.assertRaises((ValueError,sqlite3.IntegrityError)):
                self.store.append(db,self.scope,self.identity,*other)
            self.assertEqual(self.store.download(db,self.scope,self.identity,entries[0][0]["id"])["sha256"],
                             sha(entries[0][1]))
            db.rollback()
            self.assertEqual(self.store.recent(db,self.scope,self.identity), [])

    def test_invalid_bundles_fail_before_schema_creation(self):
        with closing(sqlite3.connect(self.db)) as db:
            valid, raw = build(self.identity, before=self.before)
            bad = [build(self.identity, before=b"different"), (valid,raw+b"tail"),(valid|dict(archiveSha256=sha(b"bad")),b"bad"),
                   (valid|dict(changes=[1]),raw)]
            for key in ("id","format","workflowId","workflowRevision","versionId","comparisonSha256","files"):
                bad.append(build(self.identity,before=self.before,changes={key:"changed"}))
            bad.append(build(self.identity,before=self.before,changes={"files":{"after/metrics.json":"0"*64}}))
            bad.append(build(self.identity,before=self.before,member="../metrics.json"))
            bad.append(build(self.identity,before=self.before,changes={"changes":[{"name":"changed"}]}))
            for index,(result,bundle) in enumerate(bad):
                with self.subTest(index=index),self.assertRaises(ValueError):
                    self.store.append(db,self.scope,self.identity,result,bundle)
            with self.assertRaises(ValueError):
                self.store.append(db,"e"*64,self.identity,valid,raw)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='experiment_variants'").fetchone())

    def test_bounded_reads_and_corruption_refuse_download_and_cold_copy(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            result, raw = self._append(db)
            db.commit()
            for name in ("MAX_BUNDLE","MAX_JSON"):
                with patch.object(self.store, name, 12), self.assertRaises(ValueError):
                    self.store.download(db,self.scope,self.identity,result["id"])
            for column,value in (("summary","{}"), ("bundle", raw[:-1]), ("checksum","unknown"),
                                 ("origin_scope","a"*64), ("origin_version","b"*64)):
                db.execute("BEGIN")
                db.execute("UPDATE experiment_variants SET "+column+"=?", (value,))
                with self.subTest(column=column), self.assertRaises(ValueError):
                    self.store.recent(db, self.scope, self.identity)
                db.rollback()
            db.execute("UPDATE experiment_variants SET bundle=?", (raw[:-1],))
        with self.assertRaises(ValueError):
            project_recovery.backup(self.root,self.snapshot,self.project,offline=True)
        self.assertFalse(self.snapshot.exists())

    def test_double_rebind_preserves_original_archive_and_rejects_old_aliases(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            original, raw = self._append(db)
        current, project = self.root, self.project
        scope, identity = self.scope, self.identity
        stable = recovery.hashes(current)
        for index in (1,2):
            archive, target = self.base/f"冷备 {index}", self.base/f"恢复 {index}"
            info = project_recovery.backup(current,archive,project,offline=True)
            answer = project_recovery.restore(archive,target,project,info["sha256"],offline=True,rebind=True)
            self.assertEqual(recovery.hashes(current), stable)
            self.assertEqual(project_recovery.verify(archive,info["sha256"],against=current), info)
            changed = dict(identity, versionId=answer["versions"][identity["versionId"]])
            self.assertNotEqual(changed, identity)
            with recovery.Project.open(target) as opened:
                lease = opened.enter()
                revised = records.scope_key(lease, self.chat)
                opened.leave(lease)
            with project_recovery.checks.database(target/".sciauto/project.sqlite3") as db:
                self.assertEqual(self.store.recent(db,revised,changed), [original])
                self.assertEqual(self.store.recent(db,scope,identity), [])
                self.assertEqual(self.store.recent(db,revised,identity), [])
                exported = self.store.download(db,revised,changed,original["id"])
                self.assertEqual(base64.b64decode(exported["base64"]),raw)
                row = db.execute("SELECT origin_scope,origin_version FROM experiment_variants").fetchone()
                self.assertEqual(tuple(row),(self.scope,self.identity["versionId"]))
            scope, identity, current, project = revised, changed, target, answer["projectId"]
            stable = recovery.hashes(target)

    def _bundle(self, *, extra=(), drop=None, corrupt=None, mismatch=None, symlink=False):
        import warnings
        from zipfile import ZipInfo
        payload = {"before/metrics.json":self.before,"after/metrics.json":b"after"}
        result = dict(id="1"*32,createdAt="2026-12-17T00:00:00Z",changes=[],metrics=[],cost={},
                      outputs=[dict(path="metrics.json",beforeSha256=sha(self.before),afterSha256=sha(b"after"))])
        if mismatch:
            result["outputs"][0][mismatch]="0"*64
        payload["comparison.json"]=json.dumps(result).encode()
        if corrupt:
            payload[corrupt]=b"{}"
        manifest = dict(self.identity,id=result["id"],format="sciauto.experiment-variant.v1",
                        createdAt=result["createdAt"],comparisonSha256=dag_receipts.digest(result),
                        files={k:sha(v) for k,v in payload.items()})
        payload["manifest.json"]=json.dumps(manifest).encode()
        data=BytesIO()
        with ZipFile(data,"w",ZIP_DEFLATED) as archive, warnings.catch_warnings():
            warnings.filterwarnings("ignore",message="Duplicate name",category=UserWarning)
            for name, body in payload.items():
                if name == drop:
                    continue
                info=ZipInfo(name)
                if symlink and name=="before/metrics.json":
                    info.external_attr = 0o120777 << 16
                archive.writestr(info, body)
            for name in extra:
                archive.writestr(name,payload.get(name,b"extra"))
        raw=data.getvalue()
        return dict(result,archiveSha256=sha(raw)),raw

    def test_invalid_member_map_comparison_and_hashes_block_download(self):
        cases=[dict(extra=[name]) for name in ("manifest.json","before/metrics.json","BEFORE/METRICS.JSON",
                                                "extra.json","../copy.json")]
        cases += [dict(drop="manifest.json"),dict(drop="before/metrics.json"),dict(symlink=True),
                  dict(corrupt="before/metrics.json"),dict(corrupt="comparison.json"),
                  dict(mismatch="beforeSha256"),dict(mismatch="afterSha256")]
        with closing(sqlite3.connect(self.db)) as db,db:
            valid=self._bundle()
            self.store.append(db,self.scope,self.identity,*valid)
            for fields in cases:
                result, raw=self._bundle(**fields)
                key=(self.scope,self.identity["workflowId"],self.identity["workflowRevision"],self.identity["versionId"])
                checksum=dag_receipts.digest(["sciauto.experiment-variant.v1",key,(key[0],key[3]),result])
                db.execute("UPDATE experiment_variants SET bundle=?,summary=?,checksum=?",
                           (raw,json.dumps(result),checksum))
                with self.subTest(change=fields),self.assertRaises(ValueError):
                    self.store.download(db,self.scope,self.identity,result["id"])

    def test_cold_preflight_rejects_dangling_or_malformed_storage(self):
        with closing(sqlite3.connect(self.db)) as db,db:
            self._append(db)
            db.execute("DELETE FROM experiment_versions")
        with self.assertRaises(ValueError):
            project_recovery.inspect(self.root,offline=True)
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("DROP TABLE experiment_variants")
            db.execute(self.store._CREATE.replace("PRIMARY KEY", ""))
        with self.assertRaises(ValueError):
            project_recovery.inspect(self.root,offline=True)


    def test_local_variant_run_restore_and_download_via_desktop_api(self):
        from workbench import agent_tools
        changes = {"calculate":{"threshold":"2"}}
        with patch.object(agent_tools, "_host_has_real_scancel", return_value=False), \
                patch("workbench.container_rpc.can_use_project_sandbox", return_value=False):
            plan = self.action("variant-preview", **self.identity, changes=changes)["plan"]
            approval = dict(reviewId=plan["reviewId"], nodes=[step["id"] for step in plan["nodes"]])
            result = self.action("variant-run", **self.identity, changes=changes, approval=approval)["result"]
        self.assertEqual(result["changes"], [dict(node="calculate", name="threshold", before="3", after="2")])
        self.assertEqual((self.root/"metrics.json").read_bytes(), self.before)
        initial = self.action("variant-result", **self.identity, resultId=result["id"])
        raw = base64.b64decode(initial["base64"], validate=True)
        self.assertEqual(sha(raw),result["archiveSha256"])
        with ZipFile(BytesIO(raw)) as archive:
            self.assertEqual(archive.read("before/metrics.json"), self.before)
            self.assertEqual(sha(archive.read("after/metrics.json")), result["outputs"][0]["afterSha256"])
            self.assertEqual(json.loads(archive.read("after/metrics.json"))["value"],100)
            self.assertEqual(json.loads(archive.read("manifest.json"))["versionId"], self.identity["versionId"])
        stable = recovery.hashes(self.root)
        backup = project_recovery.backup(self.root,self.snapshot,self.project,offline=True)
        answer = project_recovery.restore(self.snapshot,self.target,self.project,backup["sha256"],offline=True,rebind=True)
        self.lib, self.project = recovery.Library(self.base, []), answer["projectId"]
        new_id = answer["versions"][self.identity["versionId"]]
        restored = dict(self.identity, versionId=new_id)
        with self.assertRaises(DomainError):
            self.action("variant-result", **self.identity, resultId=result["id"])
        published = self.action("variant-result", **restored, resultId=result["id"])
        self.assertEqual(published, dict(initial,versionId=new_id))
        self.assertEqual(self.action("variant-preview", **restored, changes=changes)["recent"], [result])
        self.assertEqual(recovery.hashes(self.root), stable)
        self.assertEqual((self.target/"metrics.json").read_bytes(), self.before)
