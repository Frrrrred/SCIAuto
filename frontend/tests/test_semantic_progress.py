"""An in-flight comparison can be stopped without returning partial scientific results."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import local_semantic_compare as compare
import local_semantic_tasks as tasks
from frontend.tests import test_workflow_publication as fixture
from sciauto.contracts import DomainError


class SemanticProgress(TestCase):
    def setUp(self):
        c = self.case = fixture.Publication()
        self.addCleanup(c.doCleanups)
        c.setUp()
        result, self.original = c.check_series(4096)
        self.scope = dict(resultId=result["id"], path="means.csv", requestId="a"*32)
        self.addCleanup(self.expire)

    def expire(self):
        with tasks._LOCK, patch.object(tasks,"monotonic",return_value=float("inf")):
            tasks._expire()

    def control(self, **args):
        return self.case.call("semantic-control", **(self.scope | args))["progress"]

    def compare(self):
        return self.case.call("semantic", **self.scope, keys=self.original["keys"], temporaryIndex=True)

    def test_reading_research_results_never_recovers_unrelated_chat_jobs(self):
        from workbench.jobs import Jobs
        from workbench.project import Project
        c = self.case
        with c.lib.selected(c.pid) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("""INSERT INTO jobs(id,chat,actor,generation,status,model,label,owner_pid)
                          VALUES(?,?,?,?,'queued','fixture','fixture',0)""",
                       ("other-task", c.chat, lease.sid, lease.generation))
        with patch.object(Project,"open",wraps=Project.open) as opening, \
             patch.object(Jobs,"_recover",autospec=True,side_effect=Jobs._recover) as recover:
            self.assertTrue(c.rpc("workflows-list")["ok"])
            self.assertIsNone(self.control())
            self.assertEqual(self.headers()["status"], "fields")
            self.assertEqual(self.compare()["table"]["matchedRows"],4096)
            self.assertEqual(c.call("result",resultId=self.scope["resultId"])["result"]["id"],self.scope["resultId"])
            self.assertEqual(c.call("versions")["versions"],[])
            self.assertIn("impact", c.rpc("workflow-topology",workflowRevision=c.revision,
                                         verifyFiles=True,includeImpact=True,resultsOnly=True))
            rows = c.rpc("workflow-results-batch",flows=[dict(workflowId="series",workflowRevision=c.revision)])
            self.assertEqual(len(rows["results"]),1)
            with c.lib.lane_reader(c.pid) as (project, _, _), project.transaction() as db:
                job = db.execute("SELECT status,stopped FROM jobs WHERE id='other-task'").fetchone()
            self.assertEqual(tuple(job),("queued",0))
            recover.assert_not_called()
            self.assertEqual(opening.call_count,9)
        # Explicit job opening still performs its original recovery.
        with c.lib.selected(c.pid) as (project, _, _), project.transaction() as db:
            job = db.execute("SELECT status,stopped FROM jobs WHERE id='other-task'").fetchone()
            self.assertEqual(tuple(job),("stopped",1))

    def headers(self, **extra):
        return self.case.call("semantic", resultId=self.scope["resultId"], path="means.csv", keys=None, **extra)["table"]

    def persist(self, point, **extra):
        params = dict(resultId=self.scope["resultId"],path="means.csv",intent="save",
                      checkpointId=point["id"],confirmed=True,expectedId=None)
        return self.case.call("semantic-checkpoint", **(params | extra))

    def restart(self, point, **extra):
        args = dict(self.scope,requestId="f"*32,restartId=point["id"],keys=point["keys"],temporaryIndex=True)
        return self.case.call("semantic", **(args|extra))["table"]

    def test_history_clone_keeps_results_but_never_copies_local_pair_positions(self):
        from workbench import turns
        c=self.case
        point=self.pause()
        token=self.persist(point)["savedId"]
        clone=c.lib.clone_project(c.pid,"历史副本",include_history=True)
        from pathlib import Path
        cloned_path=Path(clone["workdir"])/".sciauto"/"workflows"
        self.assertEqual([f.name for f in cloned_path.iterdir()],["series.json"])
        self.assertEqual((cloned_path/"series.json").read_bytes(),c.original)
        with c.lib.lane_reader(clone["id"]) as (project,_,_),project.transaction() as db:
            self.assertEqual(db.execute("SELECT id FROM workflow_comparisons").fetchone()[0],
                             self.scope["resultId"])
            if turns.exists(db,"semantic_recovery"):
                self.assertEqual(db.execute("SELECT count(*) FROM semantic_recovery").fetchone()[0],0)
        with patch.object(c,"pid",clone["id"]):
            self.assertNotIn("slotId",self.headers())
            self.assertEqual(self.compare()["table"],dict(self.original,indexMode="temporary"))
        self.assertEqual(self.headers()["recovery"]["id"],token)
        self.assertEqual(self.resume(point),dict(self.original,indexMode="temporary"))

    def test_clone_requires_same_registered_identity(self):
        c = self.case
        other = c.lib.create("另一工程")
        with patch.object(c.lib, "projects", return_value=[dict(other, id=c.pid)]):
            with self.assertRaisesRegex(PermissionError, "源工程身份"):
                c.lib.clone_project(c.pid, "过期选择")
        self.assertFalse((c.lib.root / "过期选择").exists())

    def test_clone_checks_unresolved_ledger_even_if_json_is_complete(self):
        from workbench import dag_receipts
        from workbench.project import Busy
        c = self.case
        for state in ("unknown", "dispatched", "accepted"):
            with c.lib.selected(c.pid) as (project, _, _), project.transaction(write=True) as db:
                db.execute(dag_receipts.TABLES[0])
                db.execute("INSERT OR REPLACE INTO dag_operations(op,wf,node,state) VALUES(?,?,?,?)",
                           ("pending", "series", "means", state))
            with self.assertRaisesRegex(Busy, "待核对"):
                c.lib.clone_project(c.pid, "执行未结", include_history=state != "accepted")
            self.assertFalse((c.lib.root / "执行未结").exists())

    def test_clone_rejects_unsettled_or_changed_workflows_without_publishing(self):
        from workbench import dag_executor as dag
        from workbench.project import Busy
        import local_project_migration as migration
        c=self.case
        target=c.lib.root/"中断副本"
        def rejected():
            with self.assertRaises(Busy):
                c.lib.clone_project(c.pid,target.name)
            self.assertFalse(target.exists())
        state=dag.load_workflow_state(c.root,"series",include_relay=False)
        real=migration.copy_records
        def edit(*args):
            real(*args)
            dag.save_workflow_state(c.root,dict(state,objective="changed"))
        with patch.object(migration,"copy_records",edit):
            rejected()
        for change in (dict(status="running"),dict(done=[]),dict(actor="someone-else"),
                       dict(nodeStates={"means":"conflict"})):
            dag.save_workflow_state(c.root,state|change)
            rejected()
        dag.save_workflow_state(c.root,state)
        c.checkpoint.with_suffix(".partial").write_bytes(b"unfinished")
        rejected()

    def test_reauthorized_project_releases_inaccessible_pause_but_leaves_disk_record_for_review(self):
        c=self.case
        point=self.pause()
        token=self.persist(point)["savedId"]
        with c.lib.lane_reader(c.pid) as (project,_,_),project.transaction(write=True) as db:
            db.execute("UPDATE grants SET generation=generation+1")
        c.lib=fixture.Library(c.home/"projects",[])
        headers=self.headers()
        self.assertEqual(headers["slotId"],token)
        self.assertNotIn("recovery",headers)
        self.assertNotIn("checkpoint",headers)
        self.assertFalse(tasks._PAUSED)
        replacement=self.pause()
        self.assertNotEqual(replacement["id"],point["id"])

    def test_recovery_record_corrupted_during_comparison_cannot_publish_results(self):
        point=self.pause()
        self.persist(point)
        self.expire()
        saved=self.headers()["recovery"]
        c=self.case
        match=compare._match
        def edit(db,raw,pos,index):
            if pos==2049:
                with c.lib.lane_reader(c.pid) as (p,_,_),p.transaction(write=True) as store:
                    store.execute("UPDATE semantic_recovery SET positions=zeroblob(8192)")
            return match(db,raw,pos,index)
        with patch.object(compare,"_match",edit), self.assertRaises(DomainError):
            self.restart(saved)
        self.assertNotIn("recovery",self.headers())

    def test_durable_checkpoint_requires_confirmation_and_separate_restore(self):
        point = self.pause()
        for wrong in (dict(confirmed=False),dict(confirmed=1),dict(checkpointId="a"*32)):
            with self.assertRaises(DomainError):
                self.persist(point, **wrong)
        self.assertNotIn("recovery",self.headers())
        record = self.persist(point)["savedId"]
        with self.assertRaises(DomainError):
            self.persist(point)
        self.expire()
        c=self.case
        c.lib=fixture.Library(c.home/"projects",[])
        shown=self.headers()
        self.assertNotIn("checkpoint",shown)
        saved=shown["recovery"]
        self.assertEqual((saved["id"],saved["rows"],saved["keys"]),(record,2048,point["keys"]))
        for wrong in (dict(restartId="a"*32),dict(temporaryIndex=False),dict(keys=dict(id="id")),
                      dict(resumeId=point["id"]),dict(discardId=point["id"]),dict(requestId=None)):
            with self.assertRaises(DomainError):
                self.restart(saved,**wrong)
        with patch.object(compare,"_match",wraps=compare._match) as match:
            self.assertEqual(self.restart(saved),dict(self.original,indexMode="temporary"))
            self.assertEqual([item.args[2] for item in match.call_args_list],list(range(2049,4097)))
        self.assertEqual(c.checkpoint.read_bytes(),c.original)
        with self.assertRaises(DomainError):
            self.persist(point,intent="forget",expectedId="a"*32)
        self.persist(point,intent="forget",expectedId=record,checkpointId=None)
        self.assertNotIn("recovery",self.headers())
        with self.assertRaises(DomainError):
            self.restart(saved)

    def test_confirmed_project_cleanup_survives_version_change_and_bad_token(self):
        from workbench import dag_executor as dag
        c=self.case
        point=self.pause()
        original=self.persist(point)["savedId"]
        self.expire()
        def list_id():
            return c.rpc("workflows-list",includeSemanticSlot=True).get("semanticSlotId")
        def clear(expected,confirm=True):
            return c.rpc("workflow-forget-semantic-checkpoint",confirmed=confirm,expectedId=expected)
        self.assertNotIn("semanticSlotId",c.rpc("workflows-list"))
        self.assertEqual(list_id(),original)
        with c.lib.lane_reader(c.pid) as (p,_,_),p.transaction(write=True) as db:
            db.execute("UPDATE semantic_recovery SET token='bad'")
        invalid=self.headers()
        self.assertNotIn("recovery",invalid)
        token=invalid["slotId"]
        self.assertRegex(token,"^[a-f0-9]{32}$")
        self.assertNotEqual(token,original)
        state=dag.load_workflow_state(c.root,"series",include_relay=False)
        state["tasks"]["means"]["label"]="different revision"
        dag.save_workflow_state(c.root,state)
        self.assertEqual(token,list_id())
        for wrong in [(token,1),(token,False),(original,True)]:
            with self.assertRaises(DomainError):
                clear(*wrong)
        with patch.object(c.lib,"safe_mode",True):
            self.assertIsNone(list_id())
            with self.assertRaises((DomainError,PermissionError)):
                clear(token)
        self.assertEqual(clear(token)["forgottenId"],token)
        self.assertIsNone(list_id())
        with self.assertRaises(DomainError):
            clear(token)

    def test_confirmed_save_survives_exiting_worker_and_matches_clean_run(self):
        from tools.check_semantic_restart import exercise
        receipt = exercise(self.case,self.scope["resultId"],self.original,1024)
        self.assertEqual(receipt["savedRows"],2048)
        self.assertEqual(receipt["firstLookup"],2049)
        self.assertEqual(receipt["lookups"],2048)
        self.assertEqual(receipt["matched"],4096)
        stages = receipt["stageMs"]
        self.assertEqual(set(stages), {"archiveAndHeaders","restoreMap","indexing","replay",
                                       "matching","finishing","confirm"})
        self.assertGreater(min(stages.values()),0)
        self.assertAlmostEqual(sum(stages.values()),receipt["seconds"]*1000,delta=0.51)

    def test_stale_expired_or_corrupted_progress_is_never_silently_replayed(self):
        from local_semantic_recovery import _now, LIFETIME_MS
        point=self.pause()
        record=self.persist(point)["savedId"]
        self.expire()
        saved=self.headers()["recovery"]
        self.assertEqual(record,saved["id"])
        for when in (_now()+LIFETIME_MS+1,_now()-60000):
            with patch("local_semantic_recovery._now",return_value=when):
                self.assertNotIn("recovery",self.headers())
                with self.assertRaises(DomainError):
                    self.restart(saved)
        c=self.case
        with c.lib.lane_reader(c.pid) as (project,_,_), project.transaction(write=True) as db:
            row=db.execute("SELECT * FROM semantic_recovery").fetchone()
            self.assertEqual(len(row["positions"]),8192)
            self.assertFalse(any("means.csv" in str(item) or "response" in str(item) for item in row))
            db.execute("UPDATE semantic_recovery SET positions=zeroblob(8192)")
        self.assertNotIn("recovery",self.headers())
        with self.assertRaises(DomainError):
            self.restart(saved)
        self.assertEqual(self.compare()["table"],dict(self.original,indexMode="temporary"))

    def test_save_cannot_bypass_safe_mode_or_snapshot_mismatch(self):
        point=self.pause()
        with patch.object(self.case.lib,"safe_mode",True):
            self.assertFalse(self.headers().get("canSaveCheckpoint"))
            with self.assertRaises((DomainError,PermissionError)):
                self.persist(point)
        with self.assertRaises(DomainError):
            self.persist(point,confirmed=None)
        self.assertNotIn("slotId",self.headers())
        with self.assertRaises(DomainError):
            self.persist(point,keys=point["keys"])
        record=self.persist(point)["savedId"]
        new=self.persist(point,expectedId=record)["savedId"]
        self.assertNotEqual(record,new)
        self.assertEqual(self.headers()["recovery"]["id"],new)
        self.expire()
        with self.assertRaises(DomainError):
            self.restart(dict(point,id=record))
        with self.assertRaises(DomainError):
            self.persist(point,expectedId=new)

    def test_recovery_is_bound_to_grant_and_may_not_win_a_concurrent_forget(self):
        point=self.pause()
        saved=self.persist(point)["savedId"]
        self.expire()
        c=self.case
        def edit(sql):
            with c.lib.lane_reader(c.pid) as (project,lease,_), project.transaction(write=True) as db:
                db.execute(sql)
        scan=compare.Scan.run
        def forget(cursor,progress):
            result=scan(cursor,progress)
            edit("DELETE FROM semantic_recovery")
            return result
        with patch.object(compare.Scan,"run",forget), self.assertRaises(DomainError):
            self.restart(dict(point,id=saved))
        self.assertNotIn("slotId",self.headers())
        point=self.pause()
        saved=self.persist(point)["savedId"]
        self.expire()
        edit("UPDATE grants SET generation=generation+1")
        c.lib=fixture.Library(c.home/"projects",[])
        self.assertNotIn("recovery",self.headers())
        with self.assertRaises(DomainError):
            self.restart(dict(point,id=saved))

    def pause(self, temporary=True, stage="matching", **extra):
        ready, release = Event(), Event()
        call = compare._match if stage=="matching" else compare._batches
        def gate():
            ready.set()
            self.assertTrue(release.wait(20))
        def match(db, raw, pos, index):
            if pos==1025:
                gate()
            return call(db,raw,pos,index)
        def batches(rows):
            for i,batch in enumerate(call(rows)):
                if i==1:
                    gate()
                yield batch
        method, impl = ("_match",match) if stage=="matching" else ("_batches",batches)
        with patch.object(compare,method,impl), ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(self.case.call,"semantic", **self.scope, keys=self.original["keys"],
                              temporaryIndex=temporary, **extra)
            try:
                self.assertTrue(ready.wait(20))
                live = self.control()
                self.assertTrue(live["canPause"])
                with self.assertRaises(DomainError):
                    self.control(pauseId="x"*32)
                with self.assertRaises(DomainError):
                    self.control(pauseId=live["cancelId"],cancelId=live["cancelId"])
                self.assertTrue(self.control(pauseId=live["cancelId"])["pausing"])
            finally:
                release.set()
            table = job.result(20)["table"]
        self.assertEqual(table["status"], "paused")
        self.assertNotIn("matchedRows",table)
        self.assertNotIn("changes",table)
        point = table["checkpoint"]
        self.assertEqual((point["stage"],point["rows"]),(stage,2048))
        self.assertIsNone(self.control())
        return point

    def resume(self, point, **extra):
        args = dict(self.scope, requestId="b"*32, resumeId=point["id"], keys=point["keys"],
                    temporaryIndex=point["temporaryIndex"])
        return self.case.call("semantic", **(args | extra))["table"]

    def test_reopen_and_resume_across_threads_never_replays_a_matched_record(self):
        point = self.pause()
        c = self.case
        c.lib = fixture.Library(c.home/"projects",[])
        self.assertEqual(self.headers()["checkpoint"],point)
        for wrong in (dict(temporaryIndex=False),dict(keys={"id":"id"}),dict(resumeId="0"*32),
                      dict(discardId=point["id"]),dict(requestId=self.scope["requestId"])):
            with self.assertRaises(DomainError):
                self.resume(point, **wrong)
        match = compare._match
        positions = []
        def trace(db,raw,pos,index):
            positions.append(pos)
            return match(db,raw,pos,index)
        with patch.object(compare,"_match",trace), patch.object(compare,"_index",side_effect=AssertionError("reindexed")), \
             patch("local_workflow_recompute._table_bytes",side_effect=AssertionError("duplicate extraction")):
            self.assertEqual(self.resume(point),dict(self.original,indexMode="temporary"))
        self.assertEqual(positions,list(range(2049,4097)))
        self.assertNotIn("checkpoint",self.headers())
        with self.assertRaises(DomainError):
            self.resume(point)
        self.assertEqual(c.checkpoint.read_bytes(),c.original)

    def test_legacy_empty_optional_columns_do_not_make_checkpoint_inaccessible(self):
        self.original = {"keys":{"id":"id","group":"","time":""}}
        # Real series IDs repeat. Simulate the same optional-role API using a unique fixture.
        data = b"id,x\n"+b"".join(f"{i},1\n".encode() for i in range(4096))
        with patch("local_workflow_recompute._table_bytes",return_value=data):
            point = self.pause(False,"indexing")
            self.assertEqual(point["keys"],{"id":"id"})
            self.assertEqual(self.resume(point,keys=self.original["keys"])["matchedRows"],4096)

    def test_resume_indexing_then_pause_matching_discard_once(self):
        first = self.pause(False,"indexing")
        self.scope["requestId"] = "e"*32
        second = self.pause(False,resumeId=first["id"])
        self.assertNotEqual(first["id"],second["id"])
        with self.assertRaises(DomainError):
            self.headers(discardId=first["id"])
        self.assertNotIn("checkpoint",self.headers(discardId=second["id"]))
        with self.assertRaises(DomainError):
            self.resume(second)
        self.assertEqual(self.compare()["table"]["matchedRows"],4096)

    def test_expired_checkpoint_never_silently_restarts(self):
        point = self.pause(False,"indexing")
        with patch("local_semantic_tasks.monotonic",return_value=float("inf")):
            with self.assertRaises(DomainError):
                self.resume(point)
        self.assertNotIn("checkpoint",self.headers())

    def test_verified_paused_headers_and_discard_avoid_both_table_extractions(self):
        point = self.pause()
        with patch("local_workflow_recompute._table_bytes",side_effect=AssertionError("duplicate extraction")):
            shown = self.headers()
            self.assertEqual(shown["checkpoint"],point)
            self.assertEqual(shown["beforeSha256"],self.original["beforeSha256"])
            self.assertNotIn("matchedRows",shown)
            shown["columns"].clear()
            self.assertTrue(self.headers()["columns"])
            self.assertNotIn("checkpoint",self.headers(discardId=point["id"]))

    def test_new_workflow_version_frees_unreachable_checkpoint(self):
        from workbench import dag_executor as dag
        self.pause()
        c = self.case
        state = dag.load_workflow_state(c.root, "series", include_relay=False)
        state["tasks"]["means"]["label"] = "new revision"
        dag.save_workflow_state(c.root, state)
        try:
            with self.assertRaisesRegex(DomainError,"流程版本"):
                self.headers()
            self.assertFalse(tasks._PAUSED)
        finally:
            with patch.object(tasks,"monotonic",return_value=float("inf")):
                self.control()

    def test_corrupt_bundle_blocks_resume_before_accessing_suspended_rows(self):
        point = self.pause()
        c = self.case
        with c.lib.selected(c.pid) as (project, _, _), project.transaction(write=True) as db:
            db.execute("UPDATE workflow_comparisons SET bundle=? WHERE id=?",(b"corrupt",self.scope["resultId"]))
        with patch.object(compare.Scan,"run",side_effect=AssertionError("read paused rows")):
            with self.assertRaisesRegex(DomainError,"损坏"):
                self.resume(point)
        with patch("local_semantic_tasks.monotonic",return_value=float("inf")):
            self.assertIsNone(self.control())

    def test_running_comparison_releases_indexed_archive_before_first_match(self):
        import zipfile
        opening,match = zipfile.ZipFile.open,compare._match
        readers=[]
        def track(archive,name,*args,**kw):
            reader=opening(archive,name,*args,**kw)
            if getattr(name,"filename",name)=="before/means.csv":
                readers.append(reader)
            return reader
        def first(db,raw,pos,index):
            if pos==1:
                self.assertTrue(readers and all(stream.closed for stream in readers))
            return match(db,raw,pos,index)
        with patch.object(zipfile.ZipFile,"open",track), patch.object(compare,"_match",first):
            self.assertEqual(self.compare()["table"],dict(self.original,indexMode="temporary"))

    def test_table_entries_are_bounded_during_headers_scan_and_restart(self):
        import zipfile
        read = zipfile.ZipExtFile.read
        seen = set()
        def bounded(stream, n=-1):
            if stream.name.endswith("/means.csv"):
                self.assertTrue(0 < n <= 256*1024, "unbounded table extraction")
                seen.add(stream.name)
            return read(stream, n)
        with patch.object(zipfile.ZipExtFile, "read", bounded):
            self.assertEqual(self.headers()["status"], "fields")
            self.persist(self.pause())
            self.expire()
            result = self.restart(self.headers()["recovery"])
        self.assertEqual(seen, {"before/means.csv", "after/means.csv"})
        self.assertEqual(result, dict(self.original, indexMode="temporary"))

    def test_blob_replacement_with_unchanged_digest_during_scan_blocks_return(self):
        inspect = compare.inspect
        def change(*args, **kwargs):
            table = inspect(*args, **kwargs)
            case = self.case
            with case.lib.lane_reader(case.pid) as (project, _, _), project.transaction(write=True) as db:
                db.execute("UPDATE workflow_comparisons SET bundle=zeroblob(length(bundle)) WHERE id=?",
                           (self.scope["resultId"],))
            return table
        with patch.object(compare,"inspect",change), self.assertRaisesRegex(DomainError, "归档"):
            self.compare()

    def test_new_workflow_revision_cannot_receive_an_old_comparison(self):
        from workbench import dag_executor as dag
        inspect = compare.inspect
        def change(*args, **kwargs):
            table = inspect(*args, **kwargs)
            case = self.case
            state = dag.load_workflow_state(case.root, "series", include_relay=False)
            state["tasks"]["means"]["label"] = "changed while comparing"
            dag.save_workflow_state(case.root, state)
            return table
        with patch.object(compare, "inspect", change), self.assertRaisesRegex(DomainError, "流程版本"):
            self.compare()

    def test_replaced_archive_during_scan_is_not_reported_as_current(self):
        inspect = compare.inspect
        def change(*args, **kwargs):
            table = inspect(*args, **kwargs)
            case = self.case
            with case.lib.selected(case.pid) as (project, _, _), project.transaction(write=True) as db:
                db.execute("UPDATE workflow_comparisons SET sha='bad' WHERE id=?", (self.scope["resultId"],))
            return table
        with patch.object(compare, "inspect", change), self.assertRaisesRegex(DomainError, "归档"):
            self.compare()

    def test_cancel_and_repeat_with_stale_control_and_closed_temporary_database(self):
        c = self.case
        fields = c.call("semantic", resultId=self.scope["resultId"], path="means.csv", keys=None)["table"]
        self.assertTrue(fields["canTrack"])
        with ThreadPoolExecutor(max_workers=1) as pool:
            old = self.paused(pool)
            self.assertIsNone(self.control())
            self.paused(pool, old)
        result = self.compare()["table"]
        self.assertEqual(result, dict(self.original, indexMode="temporary"))
        self.assertEqual(c.checkpoint.read_bytes(), c.original)

    def test_only_running_request_remains_cancellable_after_a_workflow_edit(self):
        from workbench import dag_executor as dag
        def edit():
            state = dag.load_workflow_state(self.case.root, "series", include_relay=False)
            state["tasks"]["means"]["label"] = "newer"
            dag.save_workflow_state(self.case.root, state)
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.paused(pool, edit=edit)
        with self.assertRaisesRegex(DomainError, "流程版本"):
            self.compare()

    def paused(self, pool, old=None, edit=None):
        ready, resume = Event(), Event()
        match = compare._match
        connections = []
        def hold(db, raw, pos, private):
            if pos == 1025:
                connections.append(db)
                ready.set()
                self.assertTrue(resume.wait(20))
            if pos > 2048 and not old:
                self.fail("cancelled comparison continued to the next batch")
            return match(db, raw, pos, private)
        with patch.object(compare, "_match", hold):
            task = pool.submit(self.compare)
            try:
                self.assertTrue(ready.wait(20))
                if edit:
                    edit()
                live = self.control()
                self.assertEqual((live["stage"], live["rows"]), ("matching", 1024))
                self.assertRegex(live["cancelId"], "^[a-f0-9]{32}$")
                self.assertIsNone(self.control(path="wrong.csv"))
                self.assertIsNone(self.control(resultId="1"*32))
                self.assertIsNone(self.control(requestId="b"*32))
                with self.assertRaises(DomainError):
                    self.case.lib.lab_resources(self.case.pid, "r18-front", dict(self.scope,
                        action="workflow-recompute-semantic-control", chat="wrong", workflowId="series",
                        workflowRevision=self.case.revision))
                if old:
                    self.assertNotEqual(old, live["cancelId"])
                    with self.assertRaises(DomainError):
                        self.control(cancelId=old)
                    self.assertFalse(self.control()["stopping"])
                else:
                    self.assertTrue(self.control(cancelId=live["cancelId"])["stopping"])
            finally:
                resume.set()
            if old:
                self.assertEqual(task.result(20)["table"]["matchedRows"], 4096)
            else:
                with self.assertRaisesRegex(DomainError, "已取消"):
                    task.result(20)
            with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
                pool.submit(connections[0].execute, "SELECT 1").result(5)
            return live["cancelId"]


class TaskOwnership(TestCase):
    def setUp(self):
        self.project = SimpleNamespace(id="p",path="root",key="dir",db_key="db")
        self.lease = SimpleNamespace(sid="owner",generation=5,role="owner")
        self.scope = ("chat","workflow","version")
        self.args = dict(requestId="a"*32,path="result.csv",resultId="r",keys={"id":"id"})
        self.raw = b"id,x\n1,one\n2,two\n"
        self.addCleanup(self.expire)

    def expire(self):
        with patch.object(tasks,"monotonic",return_value=float("inf")):
            tasks.control(self.project,self.lease,self.scope,self.args)

    def run_task(self, args, digest="archive", pause=False, project=None, lease=None, scope=None):
        owner = (project or self.project,lease or self.lease,scope or self.scope)
        with tasks.request(*owner,args) as task:
            def signal(stage, n):
                result = tasks._Task.advance(task,stage,n)
                if stage=="indexing" and not n and pause:
                    live = tasks.control(*owner,args)
                    tasks.control(*owner,dict(args,pauseId=live["cancelId"]))
                return result
            with patch.object(task,"advance",signal):
                out = task.inspect(self.raw,self.raw,digest,args)
            tasks.complete(task,out,args)
            return out

    def test_resume_is_bound_to_project_lease_result_scope_and_verified_archive(self):
        saved = self.run_task(self.args,pause=True)["checkpoint"]
        resume = dict(self.args,requestId="c"*32,resumeId=saved["id"])
        for wrong in (dict(requestId=self.args["requestId"]),dict(temporaryIndex=True),
                      dict(resumeId="wrong"),dict(keys={"id":"x"})):
            with self.assertRaises(DomainError):
                self.run_task(resume|wrong)
        for wrong in [dict(digest="other"),dict(scope=("chat","workflow","new")),
                      dict(project=SimpleNamespace(**(vars(self.project)|{"db_key":"other"}))),
                      dict(lease=SimpleNamespace(**(vars(self.lease)|{"generation":6}))),
                      dict(lease=SimpleNamespace(**(vars(self.lease)|{"sid":"other"})))]:
            with self.assertRaises(DomainError):
                self.run_task(resume, **wrong)
        for field in ("resultId","path"):
            with self.assertRaises(DomainError):
                self.run_task(resume|{field:"other"})
        saved["keys"]["id"]="spoof"
        self.assertEqual(self.run_task(resume)["matchedRows"],2)

    def test_progress_and_control_require_the_original_active_owner(self):
        scope = self.project,self.lease,self.scope
        with tasks.request(*scope,self.args) as task:
            self.assertIsNone(tasks.control(*scope,dict(self.args,path="other.csv")))
            self.assertIsNone(tasks.control(*scope,dict(self.args,requestId="c"*32)))
            live = tasks.control(*scope,self.args)
            self.assertFalse(live["canPause"])
            pause = dict(self.args,pauseId=live["cancelId"])
            with self.assertRaises(DomainError):
                tasks.control(*scope,pause)
            task.advance("indexing",1024)
            self.assertTrue(tasks.control(*scope,self.args)["canPause"])
            self.assertTrue(tasks.control(*scope,pause)["pausing"])
            with self.assertRaises(DomainError):
                tasks.control(*scope,dict(self.args,cancelId=live["cancelId"]))

    def test_deadline_is_exclusive_and_completed_paused_requests_cannot_be_controlled(self):
        with patch.object(tasks,"monotonic",return_value=10):
            point = self.run_task(self.args,pause=True)["checkpoint"]
        with patch.object(tasks,"monotonic",return_value=909.9):
            self.assertIsNone(tasks.control(self.project,self.lease,self.scope,self.args))
            header = self.run_task(dict(self.args,keys=None))
            self.assertEqual(header["checkpoint"],point)
            self.assertIn(header["checkpointRemainingMs"],(99,100,101))
        with patch.object(tasks,"monotonic",return_value=910):
            self.assertNotIn("checkpoint",self.run_task(dict(self.args,keys=None)))
            with self.assertRaises(DomainError):
                self.run_task(dict(self.args,requestId="b"*32,resumeId=point["id"]))


    def test_other_table_can_run_while_pause_slot_is_occupied_but_cannot_overwrite_it(self):
        point = self.run_task(self.args,pause=True)["checkpoint"]
        scope = self.project,self.lease,self.scope
        other = dict(self.args,requestId="b"*32,path="other.csv")
        with tasks.request(*scope,other) as task:
            task.advance("matching",1024)
            live = tasks.control(*scope,other)
            self.assertFalse(live["canPause"])
            self.assertEqual(live["pauseUnavailable"],"occupied")
            with self.assertRaises(DomainError):
                tasks.control(*scope,dict(other,pauseId=live["cancelId"]))
        self.assertEqual(self.run_task(other)["matchedRows"],2)
        self.assertEqual(self.run_task(dict(self.args,keys=None))["checkpoint"],point)


class EngineProgress(TestCase):
    def test_index_progress_and_cancellation_do_not_expose_partial_counts(self):
        class Stop(Exception):
            pass
        seen = []
        def halt(stage, rows):
            seen.append((stage, rows))
            if rows:
                raise Stop
        data = b"id,y\n"+b"".join(f"{i},1\n".encode() for i in range(2000))
        for temp in (True, False):
            with self.assertRaises(Stop):
                compare.inspect(data, data, "x.csv", {"id":"id"}, temporary=temp, progress=halt)
            self.assertEqual(seen[-1], ("indexing", 1024))
