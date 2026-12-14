"""Crash and reopen a real project with a fixed, offline model response."""
from hashlib import sha256
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"frontend"),str(ROOT)]
from local_backend import Library
import local_turns
from sciauto.messages import TARGET_MODEL
from workbench.jobs import Jobs
from workbench.models import Catalogue,Endpoint,PublishedModel
from workbench.research_turn import Reply


def library(root):
    endpoint=Endpoint(str(Path(root)/"fixture.exe"),"b"*64,15721)
    lib=Library(Path(root),[],endpoint)
    lib.manager=Mock()
    lib.manager.catalogue.return_value=Catalogue(endpoint,(45,3),(PublishedModel(TARGET_MODEL,"fixture"),))
    return lib


def sql(work,query,args=()):
    with closing(sqlite3.connect((Path(work)/".sciauto/project.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        return db.execute(query,args).fetchall()


def child(mode,root,pid,chat,job):
    lib=library(root)
    if mode=="publication":
        version=lib.models(pid,chat)["version"]
        reply=Reply(final=[{"type":"text","text":"handoff"}],handoff_utilization=.9,
                    handoff_ready=True,auto_spawn_clean_window=True)
        with patch.object(Jobs,"_request",return_value=reply),patch.object(lib,"auto_relay_clean_chat",side_effect=lambda *a,**kw:os._exit(73)):
            lib.send_turn(pid,chat,version,TARGET_MODEL,"b"*32,"Continue the next stage",{"mode":"research","effort":"low"},[])
    elif mode=="new_chat":
        local_turns.auto_relay_clean_chat(lib,pid,chat,job=job,continuation_runner=lambda *a:os._exit(71))
    else:
        original=Jobs.enqueue
        def stop_after_insert(self,*a,**kw):
            task=original(self,*a,**kw)
            if mode=="sent":
                with self.project.transaction(write=True) as db:
                    db.execute("UPDATE jobs SET status='sent' WHERE id=?",(task.id,))
            os._exit(72)
        with patch.object(Jobs,"enqueue",stop_after_insert):
            local_turns.auto_relay_clean_chat(lib,pid,chat,job=job)
            threading.Event().wait(20)
    raise AssertionError("crash point not reached")


class RelayRecovery(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        lib=library(self.root)
        info=lib.create("relay-fixture")
        self.pid,self.work=info["id"],info["workdir"]
        self.chat=lib.new_chat(self.pid)["id"]
        version=lib.models(self.pid,self.chat)["version"]
        lib.choose(self.pid,self.chat,version,TARGET_MODEL)
        options={"effort":"low","mode":"research"}
        lib.set_options(self.pid,self.chat,version,TARGET_MODEL,options)
        reply=Reply(final=[{"type":"text","text":"Baseline A verified. Task B outstanding."}],
                    handoff_utilization=.86,handoff_ready=True,handoff_policy={"softWatermarkPct":60,"hardWatermarkPct":80,"observation":"estimated"})
        with patch.object(Jobs,"_request",return_value=reply):
            sent=lib.send_turn(self.pid,self.chat,version,TARGET_MODEL,"a"*32,"Record progress",options,[])
        self.assertEqual(sent["status"],"done")
        self.job,status=sql(self.work,"SELECT job,status FROM handoff_publications")[0]
        self.assertEqual(status,"published")

    def crash(self,mode):
        run=subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),"--child",mode,str(self.root),
                            self.pid,self.chat,self.job],capture_output=True,timeout=55)
        self.assertEqual(run.returncode,71 if mode=="new_chat" else 72,run.stderr.decode("utf8","replace"))
        return sql(self.work,"SELECT chat FROM clean_handoffs WHERE source=? AND job=?",(self.chat,self.job))[0][0]

    def run_restart(self,mode):
        chat=self.crash(mode)
        rows=lambda:sql(self.work,"SELECT state,job FROM relay_outbox WHERE chat=?",(chat,))
        self.assertEqual(rows(),[("pending",None)])
        jobs=lambda:sql(self.work,"SELECT j.id,j.status,s.key FROM jobs j JOIN send_intents s ON s.job=j.id WHERE j.chat=?",(chat,))
        before=jobs()
        libs=[library(self.root),library(self.root)]
        with patch.object(Jobs,"_request",return_value=("end_turn",[{"type":"text","text":"Continued"}])) as provider:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(lambda lib:lib.open(self.pid),libs))
            # Both reopen requests start independent readers. Close their SQLite handles
            # before the temporary Windows workspace is removed.
            for worker in threading.enumerate():
                if worker.name=="sciauto-relay-"+chat[:8]:
                    worker.join(timeout=15)
                    self.assertFalse(worker.is_alive(),worker.name)
            expected={"new_chat":("accepted","done"),"queued":("stopped","stopped"),"sent":("effect_unknown","unknown")}[mode]
            until=time.monotonic()+15
            while time.monotonic()<until:
                if jobs() and rows()==[(expected[0],jobs()[0][0])] and jobs()[0][1]==expected[1]: break
                time.sleep(.03)
            self.assertEqual(len(jobs()),1)
            job=jobs()[0][0]
            self.assertEqual(rows(),[(expected[0],job)])
            self.assertEqual(jobs()[0][1],expected[1])
            self.assertEqual(provider.call_count,1 if mode=="new_chat" else 0)
            if before:self.assertEqual(job,before[0][0])
        self.assertEqual(sql(self.work,"SELECT COUNT(*) FROM clean_handoffs WHERE source=?",(self.chat,)),[(1,)])
        snap=sql(self.work,"SELECT content FROM handoff_snapshots WHERE job=?",(self.job,))[0][0]
        self.assertIn("60%",snap)
        self.assertIn("80%",snap)

    def test_snapshot_hash_uses_published_text_and_keeps_windows_file_encoding(self):
        from workbench import commit_queue

        lib = library(self.root)
        path = Path(self.work) / "Process.md"
        note = "手写备注 · retain negative findings"
        path.write_bytes((note + "\r\n").encode("utf-8-sig"))
        with lib.selected(self.pid) as (project, lease, _):
            with project.transaction(write=True) as db:
                db.execute("UPDATE handoff_publications SET status='pending' WHERE job=?", (self.job,))
            commit_queue.publish_handoffs(project, lease, self.job)
        text, digest = sql(self.work, "SELECT content,sha FROM handoff_snapshots WHERE job=?", (self.job,))[0]
        self.assertTrue(text.startswith(note + "\r\n"))
        self.assertEqual(path.read_bytes(), text.encode("utf-8-sig"))
        self.assertEqual(digest, sha256(text.encode("utf-8")).hexdigest())
        clean = local_turns.handoff_clean_chat(lib, self.pid, self.chat, "d" * 32, job=self.job)
        self.assertIn(note, clean["bootstrapPrompt"])
        self.assertEqual(clean["handoffSha256"], digest)

    def test_legacy_bom_snapshot_reopens_but_modified_content_is_rejected(self):
        lib = library(self.root)
        text = sql(self.work, "SELECT content FROM handoff_snapshots WHERE job=?", (self.job,))[0][0]
        legacy = sha256(text.encode("utf-8-sig")).hexdigest()
        with lib.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("UPDATE handoff_snapshots SET sha=? WHERE job=?", (legacy, self.job))
        clean = local_turns.handoff_clean_chat(lib, self.pid, self.chat, "e" * 32, job=self.job)
        self.assertIn(text, clean["bootstrapPrompt"])
        with lib.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("UPDATE handoff_snapshots SET content=? WHERE job=?", (text + "changed", self.job))
        with self.assertRaisesRegex(ValueError, "交接快照摘要不符"):
            local_turns.handoff_clean_chat(lib, self.pid, self.chat, "f" * 32, job=self.job)
        self.assertEqual(sql(self.work, "SELECT count(*) FROM clean_handoffs WHERE job=?", (self.job,)), [(1,)])

    def test_t13_reopen_after_publication_before_window(self):
        run=subprocess.run([sys.executable,"-IB","-X","utf8",str(Path(__file__).resolve()),"--child","publication",
                            str(self.root),self.pid,self.chat,self.job],capture_output=True,timeout=90)
        self.assertEqual(run.returncode,73,run.stderr)
        job=sql(self.work,"SELECT job FROM handoff_publications WHERE status='published' AND auto_spawn=1")[0][0]
        lib=library(self.root)
        with patch.object(Jobs,"_request",return_value=("end_turn",[{"type":"text","text":"continued"}])) as provider:
            lib.open(self.pid)
            until=time.monotonic()+20
            while time.monotonic()<until:
                rows=sql(self.work,"SELECT h.chat,r.state,j.status FROM clean_handoffs h JOIN relay_outbox r ON h.chat=r.chat JOIN jobs j ON j.id=r.job WHERE h.job=?",(job,))
                if rows and rows[0][2]=="done":break
                time.sleep(.05)
            self.assertEqual([r[1:] for r in rows],[("accepted","done")])
            self.assertEqual(provider.call_count,1)

    def test_t14_cancel_and_changed_payload(self):
        import local_relay
        from workbench.project import Busy
        chat=self.crash("new_chat")
        lib=library(self.root)
        with lib.selected(self.pid) as (project,lease,_),project.transaction(write=True) as db:
            row=local_relay.status(db,lease,chat)
            original=json.loads(row["payload"])
            with self.assertRaises(Busy):
                local_relay.verify_send(db,lease,chat,(row["send_key"],row["fingerprint"]),dict(original,prompt="different"))
            self.assertEqual(local_relay.cancel(db,lease,chat)["continuationStatus"],"stopped")
        with patch.object(Jobs,"_request",side_effect=AssertionError("cancelled continuation dispatched")):
            local_relay.drain(lib,self.pid,chat)
        self.assertEqual(sql(self.work,"SELECT COUNT(*) FROM jobs WHERE chat=?",(chat,)),[(0,)])

    def test_t14_changed_generation_blocks_send(self):
        chat=self.crash("new_chat")
        lib=library(self.root)
        with lib.selected(self.pid) as (project,lease,_),project.transaction(write=True) as db:
            db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?",(lease.sid,))
        import local_relay
        with lib.selected(self.pid) as (project,fresh,_),project.transaction() as db:
            self.assertEqual(local_relay.status(db,fresh,chat)["state"],"revoked")
        local_relay.drain(lib,self.pid,chat)
        self.assertEqual(sql(self.work,"SELECT COUNT(*) FROM jobs WHERE chat=?",(chat,)),[(0,)])

    def test_t15_resume_original_graph_and_preserve_human_note(self):
        from workbench import agent_tools,dag_executor,process_handoff
        lib=library(self.root)
        root=Path(self.work)
        (root/"source.txt").write_text("v1")
        other=lib.new_chat(self.pid)["id"]
        nodes=[dict(id="observe",title="Observe",tool="sciauto_read_file",args={"path":"source.txt"}),
               dict(id="review",title="Review",after=["observe"],requiresHumanApproval=True,
                    tool="sciauto_read_file",args={"path":"source.txt"})]
        with lib.selected(self.pid) as (project,lease,_):
            def run(chat,action,**kw):
                ctx=agent_tools.ToolContext(project_path=root,chat_id=chat,lease=lease,job_id="test",guard=lambda:project.check(lease,"write"))
                return dag_executor.execute_dag_workflow(ctx,dict(action=action,workflow_id="originalWorkflow",**kw))
            out=run(self.chat,"execute",nodes=nodes)
            self.assertEqual(out["status"],"awaiting_human_gate",out)
            old=dag_executor.load_workflow_state(root,"originalWorkflow")["nodeReceipts"]["observe"]["operationId"]
            with self.assertRaises(PermissionError):
                run(other,"resume")
            content=(root/"Process.md").read_text("utf8")+"\\nManual note: H0 was refuted by calibration A.\\n"
            process_handoff.save_process_md(root,content,sync_docs_handoff=True)
            version=lib.models(self.pid,self.chat)["version"]
            reply=Reply(final=[{"type":"text","text":"Calibration A recorded. Review remains."}],handoff_utilization=.87,
                        handoff_ready=True,auto_spawn_clean_window=True,handoff_policy={"softWatermarkPct":60,"hardWatermarkPct":80,"observation":"estimated"})
            with patch.object(Jobs,"_request",return_value=reply),patch.object(lib,"auto_relay_clean_chat",side_effect=lambda pid,chat,job:local_turns.auto_relay_clean_chat(lib,pid,chat,job=job,continuation_runner=lambda *a:None)):
                lib.send_turn(self.pid,self.chat,version,TARGET_MODEL,"c"*32,"Continue the original workflow",{"effort":"low","mode":"research"},[])
            target,raw=sql(self.work,"SELECT chat,result FROM clean_handoffs WHERE source=?",(self.chat,))[0]
            boot=json.loads(raw)
            self.assertEqual(boot["relayedWorkflows"],["originalWorkflow"])
            self.assertEqual(local_turns.get_chat_bootstrap(root,target)["handoffSha256"],boot["handoffSha256"])
            snapshot=sql(self.work,"SELECT content FROM handoff_snapshots WHERE job=?",(boot["publicationJob"],))[0][0]
            self.assertEqual(snapshot,(root/"Process.md").read_text("utf8"))
            for marker in ("已完成","关键","待办","H0 was refuted","originalWorkflow","review"):
                self.assertIn(marker,snapshot)
            self.assertEqual(run(target,"resume")["done"],["observe"])
            self.assertEqual(old,dag_executor.load_workflow_state(root,"originalWorkflow")["nodeReceipts"]["observe"]["operationId"])
            (root/"source.txt").write_text("v2")
            self.assertEqual(run(target,"resume")["status"],"awaiting_human_gate")
            state=dag_executor.load_workflow_state(root,"originalWorkflow")
            self.assertNotEqual(old,state["nodeReceipts"]["observe"]["operationId"])
            self.assertEqual([r["id"] for r in dag_executor.list_active_workflows(root,target)],["originalWorkflow"])

    def test_t13(self): self.run_restart("new_chat")
    def test_t14_queued(self): self.run_restart("queued")
    def test_t14_sent(self): self.run_restart("sent")


if __name__=="__main__":
    if sys.argv[1:2]==["--child"]: child(*sys.argv[2:])
    else: unittest.main()
