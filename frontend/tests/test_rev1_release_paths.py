"""Contract regression tests through Library and the same file/DB boundaries as desktop."""
from codecs import BOM_UTF8
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from local_backend import Library
from workbench import memory_policy, request_scope, turns
from workbench.cas import CASStore
from workbench.project import AccessDenied


class ReleasePaths(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.lib=Library(self.home,[])
        project=self.lib.create("synthetic")
        self.root=Path(project["workdir"])
        self.key=project["id"]
        self.chat=self.lib.new_chat(self.key)["id"]

    def lab(self,op,**fields):
        return self.lib.lab_resources(self.key,op,dict(chat=self.chat,**fields))

    def test_multi_file_exception_restores_first_and_second_bytes_and_hides_fork(self):
        a,b=self.root/"one.py",self.root/"two.py"
        a.write_bytes(b"initial-a");b.write_bytes(b"initial-b")
        cp=self.lab("r12-rewind-checkpoint")["checkpoint"]["id"]
        a.write_bytes(b"updated-a");b.write_bytes(b"updated-b")
        original=CASStore.restore_file
        count=[]
        def locked(store,sha,rel):
            count.append(rel)
            if len(count)==2:raise OSError("temporary local file unavailable")
            return original(store,sha,rel)
        with patch.object(CASStore,"restore_file",locked),self.assertRaises(OSError):
            self.rewind(cp,"full_atomic")
        self.lib=Library(self.home,[])
        self.assertEqual([b"updated-a",b"updated-b"],[a.read_bytes(),b.read_bytes()])
        self.assertEqual([],self.lab("r12-rewind-list")["forks"])
        self.rewind(cp,"full_atomic")
        self.assertEqual([b"initial-a",b"initial-b"],[a.read_bytes(),b.read_bytes()])

    def test_memory_source_drift_and_consent_for_real_file(self):
        import local_memory_auto
        p=self.root/"fit.txt";p.write_text("control\n42.25\n")
        def propose(title,prov):
            return self.lab("r12-memory-proposal",action="propose",title=title,body="gain 42.25",claimType="negative_result",provenance=prov)["proposal"]
        def decide(item):
            return self.lab("r12-memory-proposal",action="approve",proposalId=item["id"],expectedRevision=item["revision"])
        for bad in ({"file_line":"fit.txt:L3"},{"turn":"@turn:unobserved"},{"doi":"10.1234/unrecorded"}):
            with self.assertRaises(ValueError):decide(propose("absent",bad))
        item=propose("calibration",{"file_line":"fit.txt:L2"})
        decide(item)
        with self.lib.selected(self.key) as (project,lease,_):
            from workbench.memory_fabric import MemoryFabric
            fabric=MemoryFabric(self.root)
            self.assertEqual([],fabric.search("unrelated"))
            row=next(r for r in self.lib.memories(self.key)["entries"] if r["sourceKind"]=="fabric")
            with patch("local_memory_search.matching",side_effect=lambda text,rows:(rows,"")):
                self.assertEqual([],local_memory_auto.select(project,lease,"gain",8192))
                self.lib.set_memory_policy(self.key,row["filename"],row["version"],0,True)
                source=local_memory_auto.select(project,lease,"gain",8192)
                with project.transaction() as db:self.assertIn("42.25",memory_policy.context(db,lease,source))
                p.write_text("control\n51\n")
                other=propose("frequency",{"file_line":"fit.txt:L1"})
                decide(other)
                with project.transaction() as db,self.assertRaises(AccessDenied):memory_policy.context(db,lease,source)
                self.assertNotIn("calibration",(self.root/".sciauto/memory/MEMORY.md").read_text(encoding="utf8"))

    def rewind(self, cp, mode):
        preview = self.lab("r12-rewind-preview", checkpointId=cp, mode=mode)
        return self.lab("r12-rewind-apply", checkpointId=cp, mode=mode, confirmation=preview["confirmation"])

    def stage(self,name,before,text):
        (self.root/name).write_bytes(before)
        item=next(i for i in self.lib.members(self.key,"")["items"] if i["name"]==name)
        sha=self.lib.edit_source(self.key,self.chat,item)["sha"]
        return self.lib.edit_stage(self.key,self.chat,item,sha,text,uuid4().hex)["id"]

    def test_review_editor_size_boundaries(self):
        for size in (65535,65536,65537,16*1024**2):
            with self.subTest(size=size):
                raw=b"x"*(size-1)+b"a"
                event=self.stage("size.txt",raw,("x"*(size-1))+"b")
                page=self.lab("r12-hunk-diff",event=event,page=0)
                self.assertEqual(1,page["count"]);self.assertLess(len(json.dumps(page)),6000)
                self.assertEqual([0,0,1000],page["next"])
                self.assertEqual(raw,(self.root/"size.txt").read_bytes())
                self.lab("r12-hunk-apply",event=event,baseSha=page["baseSha"],proposedSha=page["proposedSha"],excludedRanges=[],finishReview=True)
                self.assertEqual(raw[:-1]+b"b",(self.root/"size.txt").read_bytes())
        with self.assertRaises(ValueError):self.stage("over.txt",b"original","a"*(16*1024**2+1))
        self.assertEqual(b"original",(self.root/"over.txt").read_bytes())

    def test_mixed_endings_select_nonadjacent_and_reopen_original(self):
        raw=BOM_UTF8+b"".join(f"row {i:02d}".encode()+(b"\n" if i%3==1 else b"\r\n") for i in range(50))
        expected=raw.replace(b"row 01",b"new 01").replace(b"row 44",b"new 44")
        proposed=expected.replace(b"row 23",b"new 23")
        event=self.stage("mixed.txt",raw,proposed.decode("utf-8-sig").replace("\r\n","\n"))
        pages=[self.lab("r12-hunk-diff",event=event,page=i) for i in range(3)]
        self.assertEqual([0,1,2],[p["page"] for p in pages])
        result=self.lab("r12-hunk-apply",event=event,baseSha=pages[0]["baseSha"],proposedSha=pages[0]["proposedSha"],
                        excludedRanges=[[1,1]],finishReview=True)
        self.assertEqual("done",result["status"])
        self.lib=Library(self.home,[])
        self.assertEqual(expected,(self.root/"mixed.txt").read_bytes())
        proposal=self.lib.edit_version(self.key,self.chat,event,"proposal")
        self.assertEqual(hashlib.sha256(proposed).hexdigest(),proposal["sha"])
        reopened=[self.lab("r12-hunk-diff",event=event,page=i)["hunks"][0]["accepted"] for i in range(3)]
        self.assertEqual([True,False,True],reopened)
        for side,data,quote in (("proposal",proposed,"new 23"),("final",expected,"row 23")):
            anchor=dict(event=event,line=24,side=side,sourceSha=hashlib.sha256(data).hexdigest())
            note=self.lab("r12-comment-manage",action="add",targetPath="mixed.txt",modality="code_hunk",anchor=anchor,body="check")["comment"]
            self.assertEqual((side,quote),(note["anchor"]["side"],note["quote"]))

    def test_wide_table_review_uses_absolute_coordinates(self):
        cells=[str(i) for i in range(130)]
        payload="".join(",".join(cells+[f"value{row}"])+chr(10) for row in range(25))
        event=self.stage("wide.csv",b"",payload)
        page=self.lab("r12-hunk-diff",event=event,surface=True,start=24,column=128)
        self.assertEqual(["128","129","value24"],page["rows"][0])
        anchor=dict(event=event,row=24,column=130,sourceSha=page["sourceSha"])
        comment=self.lab("r12-comment-manage",action="add",targetPath="wide.csv",modality="table_cell",anchor=anchor,body="wide")["comment"]
        self.assertEqual("value24",comment["quote"])

    def test_reopen_retries_settled_cleanup_without_reapplying(self):
        from workbench.checkpoints import CheckpointManager
        from workbench import rewind_journal
        from contextlib import closing
        file=self.root/"trial.txt"
        file.write_bytes(b"before")
        cp=self.lab("r12-rewind-checkpoint")["checkpoint"]["id"]
        file.write_bytes(b"later")
        with patch.object(rewind_journal.shutil,"rmtree",side_effect=PermissionError("temporarily in use")):
            result=self.rewind(cp,"full_atomic")
            self.assertIn(result["forkId"],result["cleanupPending"])
            self.assertEqual(b"before",file.read_bytes())
            manager=CheckpointManager(self.root)
            with closing(manager._connect()) as db:self.assertEqual(1,db.execute("SELECT settled FROM rewind_pending").fetchone()[0])
            file.write_bytes(b"after-commit")
            self.lib=Library(self.home,[])
            self.assertEqual(1,len(self.lab("r12-rewind-list")["forks"]))
        self.assertEqual(1,len(self.lab("r12-rewind-list")["forks"]))
        self.assertEqual(b"after-commit",file.read_bytes())
        with closing(manager._connect()) as db:self.assertEqual(0,db.execute("SELECT count(*) FROM rewind_pending").fetchone()[0])

    def test_bound_multimodal_objects(self):
        for name,body,modality,anchor in (
            ("table.csv",'a,a\n"multi\nline",0.1234567890123456789\n',"table_cell",dict(row=1,column=1)),
            ("graph.svg",'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-5 20 30 40"><circle r="2"/></svg>',
             "svg_bbox",dict(bbox=[-4,21,3,38])),
            ("analysis.ipynb",json.dumps({"cells":[{"id":"cell-with-code","source":["y = 91\n"]}]}),"notebook_cell",dict(index=0)),
        ):
            event=self.stage(name,b"",body)
            surface=self.lab("r12-hunk-diff",event=event,surface=True,start=0)
            bound=dict(anchor,event=event,sourceSha=surface["sourceSha"])
            comment=self.lab("r12-comment-manage",action="add",targetPath=name,modality=modality,anchor=bound,body="check measurement")["comment"]
            self.assertEqual("proposal",comment["anchor"]["side"])
            with self.assertRaises(ValueError):
                self.lab("r12-comment-manage",action="add",targetPath=name,modality=modality,anchor=dict(bound,sourceSha="0"*64),body="stale")
            if modality=="table_cell":self.assertEqual("0.1234567890123456789",comment["quote"])
        bundled=self.lab("r12-comment-manage",action="bundle")
        self.assertEqual(3,len(bundled["instructions"]))

    def test_context_sample_matches_dispatched_contents(self):
        from types import SimpleNamespace
        chat=self.chat
        with self.lib.selected(self.key) as (project,lease,_):
            with request_scope.scope(project,lease,chat,"observed",SimpleNamespace(window_label="272000"),
                                     files=[{"name":"fig.png","text":"pixel hash excerpt"}]):
                body={"model":"local-fixture","messages":[{"role":"user","content":"read\n【附件 fig.png】\npixel hash excerpt"}]}
                request_scope.sampled(body)
                with project.transaction() as db:
                    stats=json.loads(db.execute("SELECT stats FROM context_samples WHERE chat=?",(chat,)).fetchone()[0])
                self.assertEqual((272000,1,0),(stats["modelWindow"],stats["imageReferences"],stats["imagesSent"]))
                self.assertGreater(stats["segments"]["attachments"]["tokens"],0)
                body["messages"]=[{"role":"user","content":[{"type":"image","source":{"type":"base64","data":"AA=="}}]}]
                request_scope.sampled(body)
                with project.transaction() as db:
                    stats=json.loads(db.execute("SELECT stats FROM context_samples WHERE chat=?",(chat,)).fetchone()[0])
                self.assertEqual((1,2,0),(stats["imagesSent"],stats["requestNumber"],stats["attachedTextBytes"]))

    def test_project_reopen_recovers_interrupted_disk_restore(self):
        import subprocess,sys
        a=self.root/"one.dat";b=self.root/"two.dat"
        a.write_bytes(b"one-then");b.write_bytes(b"two-then")
        cp=self.lab("r12-rewind-checkpoint")["checkpoint"]["id"]
        a.write_bytes(b"one-now");b.write_bytes(b"two-now")
        code="""import os,sys
from pathlib import Path
from frontend.tests import ensure_test_paths
ensure_test_paths()
from local_backend import Library
from workbench.cas import CASStore
original=CASStore.restore_file
visits=[]
def abrupt(self,sha,rel):
    visits.append(rel)
    if len(visits)==2:os._exit(77)
    return original(self,sha,rel)
CASStore.restore_file=abrupt
lib=Library(Path(sys.argv[1]),[])
fields=dict(chat=sys.argv[3],checkpointId=sys.argv[4],mode='full_atomic')
token=lib.lab_resources(sys.argv[2],'r12-rewind-preview',fields)['confirmation']
lib.lab_resources(sys.argv[2],'r12-rewind-apply',dict(fields,confirmation=token))
"""
        child=subprocess.run([sys.executable,"-B","-c",code,str(self.home),self.key,self.chat,cp],
                             cwd=Path(__file__).resolve().parents[2],capture_output=True,timeout=45)
        self.assertEqual(77,child.returncode,child.stderr)
        self.lib=Library(self.home,[])
        self.assertEqual([],self.lab("r12-rewind-list")["forks"])
        self.assertEqual((b"one-now",b"two-now"),(a.read_bytes(),b.read_bytes()))

    def test_same_approval_harness_can_rewind_completed_stage_history(self):
        from workbench import builtin_harness as harness
        phase=dict(id="p1",outputs=["count.json"],acceptance="fixture count equals six",
                   checks=[dict(op="json_equals",path="count.json",key="n",value=6)])
        harness.create_package(self.root,"counts",goal="fixture",phases=[phase],chat_id=self.chat)
        approved=harness.approve_package(self.root,"counts",actor="user",message="test user has reviewed the synthetic plan")
        cp=self.lab("r12-rewind-checkpoint")["checkpoint"]["id"]
        harness.set_phase_status(self.root,"counts","p1","executing",writer="synthetic")
        (self.root/"count.json").write_text('{"n":6}')
        live=harness.get_package(self.root,"counts")
        run=live["tasks"]["p1"]["runId"]
        harness.set_phase_status(self.root,"counts","p1","pending_acceptance",writer="synthetic",run_id=run)
        just_before=harness.get_package(self.root,"counts")
        self.assertEqual("pending_acceptance",just_before["tasks"]["p1"]["status"])
        preview=self.lab("r12-rewind-preview",checkpointId=cp,mode="full_atomic")
        self.assertEqual(["counts"],preview["harnessPackages"])
        self.rewind(cp,"full_atomic")
        current=harness.get_package(self.root,"counts")
        self.assertEqual("todo",current["tasks"]["p1"]["status"])
        self.assertEqual(approved["approval"],current["approval"])
        self.assertEqual(just_before["events"],current["events"][:len(just_before["events"])])
        self.assertEqual(run,current["events"][-1]["previousTasks"]["p1"]["runId"])
