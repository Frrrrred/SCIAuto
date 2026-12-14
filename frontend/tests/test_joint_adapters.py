from contextlib import contextmanager, nullcontext
import json
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

import local_backend
import local_goal_store as store
import local_goals as goals
import local_joint_research as joint
import local_research_publisher as publisher
import local_research_terminal as terminal
from workbench import joint_plan
from workbench.project import Busy
from test_joint_boundaries import DOI, QUOTE, STEP, evidence


class Adapters(unittest.TestCase):
    def test_attachment_is_one_checked_csv(self):
        project=MagicMock()
        for items in ([],{},[{},{}]):
            with self.assertRaises(ValueError):joint.selections(project,None,None,items)
        for path,data,good in [("dir/x.csv","topic,n",True),("x.md","abc",False),("x.csv","x"*131073,False)]:
            with patch.object(joint.files,"binding",return_value=({"path":path},data)):
                if good:
                    refs,spec=joint.selections(project,None,None,[{}])
                    self.assertEqual("x.csv",spec["filename"])
                    self.assertEqual(path,refs[0]["path"])
                else:
                    with self.assertRaises(ValueError):joint.selections(project,None,None,[{}])

    def test_mismatched_input_before_dispatch_has_no_outstanding_call(self):
        s=evidence()|{"spec":{"workflow":"joint"},"pending":[STEP],"inflight":False}
        run=MagicMock()
        run.project.path=Path(self.enterContext(TemporaryDirectory()))
        run.transaction.side_effect=lambda **kw:nullcontext((MagicMock(),s))
        with patch("local_tool_permissions.admit",return_value=("run",{})),patch.object(joint.files,"reread",side_effect=Busy("changed")),patch.object(joint,"perform") as external:
            with self.assertRaises(Busy):goals.next_step(run)
        external.assert_not_called()
        self.assertFalse(store.outstanding(s))

    def test_reopen_uses_actor_scoped_state_and_verified_file(self):
        s=evidence()|{"outputs":{"report":{"path":"x.md"}}}
        store.event(s,"工具",{"tool":"report","result":{"ok":True,"url":"source#p","quote":QUOTE}})
        lib=MagicMock()
        project=MagicMock()
        lib.selected.side_effect=lambda key:nullcontext((project,1,MagicMock()))
        with patch.object(store,"rows",return_value=[s]),patch.object(joint.files,"artifact",return_value="abc"):
            with self.assertRaises(ValueError):goals.open_report(lib,"p","c","mismatch")
            self.assertEqual(QUOTE,goals.open_report(lib,"p","c",s["id"])["quote"])
        project.authorize.assert_called()

    def test_report_is_invalidated_by_new_measurement(self):
        s=evidence()
        args={"doi":DOI,"quote":QUOTE,"summary":"two different measurements"}
        step={"id":"r","tool":"report","args":args}
        with patch.object(joint.files,"publish",return_value={"path":"r.md","sha":"hash"}):
            joint.commit(None,s,step,joint.reserve(s,step),joint.report(s,args))
        self.assertTrue(s["checked"])
        joint.commit(None,s,STEP,joint.reserve(s,STEP),{"ok":True,"output":{"groups":[{"sum":99}]}})
        self.assertFalse(s["checked"])
        with patch.object(joint.files,"reread"),patch.object(joint.files,"artifact",return_value=s["events"][-3]["detail"]["result"]["url"]):
            self.assertFalse(joint.verified(None,s)["passed"])

    def test_typed_dispatch_and_publisher_receipts(self):
        state=evidence()|{"spec":{"filename":"x.csv"}}
        for tool,args,fn in [("terminal",STEP["args"],terminal.execute),
                             ("literature",{"query":"data sharing"},publisher.search),
                             ("browser",{"doi":DOI,"section":"Results"},publisher.browse)]:
            import sys
            with patch.object(sys.modules[fn.__module__],fn.__name__,return_value={"observed":tool}):
                self.assertEqual({"observed":tool},joint.dispatch(state,{"tool":tool,"args":args},"data",lambda:None))
        receipts=[dict(service="Crossref",status=200,raw="hidden")]
        papers=[dict(doi=DOI,title="Study",year=2007)]
        with patch.object(publisher.local_bibliography,"search",return_value=(receipts,papers)):
            result=publisher.search("topic",lambda:None)
            self.assertEqual(papers,result["papers"])
            self.assertNotIn("raw",result["services"][0])

    def test_catalogue_checks_current_grant_before_each_provider(self):
        bibliography=publisher.local_bibliography
        check=MagicMock(side_effect=[None,PermissionError("revoked")])
        with patch.object(bibliography,"lookup",return_value=({"status":200},[])) as lookup:
            with self.assertRaises(PermissionError):bibliography.search("topic","plos",before=check)
            self.assertEqual(1,lookup.call_count)
            receipts,rows=bibliography.search("topic","plos",{"status":429})
            self.assertEqual(2,len(receipts))
            self.assertEqual([],rows)
            self.assertIn("deferredUrl",receipts[1])
            self.assertEqual(2,len(bibliography.search("topic","all")[0]))

    def test_terminal_receipts_from_real_process_adapter(self):
        run=MagicMock()
        proc=run.return_value.__enter__.return_value
        argv=["sciauto-csv","fields"]
        with patch.object(terminal.subprocess,"Popen",run):
            proc.returncode=0
            proc.communicate.return_value=(b'{"fields":["topic"]}',b'')
            self.assertEqual(["topic"],terminal.execute(argv,"x.csv","topic",lambda:None)["output"]["fields"])
            proc.returncode=1
            self.assertFalse(terminal.execute(argv,"x.csv","topic",lambda:None)["ok"])
            proc.returncode=0
            proc.communicate.return_value=(b"x"*8193,b"")
            with self.assertRaises(ValueError):terminal.execute(argv,"x.csv","topic",lambda:None)

    def test_browser_receipt_missing_program_and_publication_failure(self):
        def actual(_program,_code,folder,guard):
            guard()
            (folder/"observation.json").write_text(json.dumps({"paragraphs":[{"text":QUOTE}]}))
            return 0,b""
        with patch.object(publisher.shutil,"which",return_value=None):
            with self.assertRaises(ValueError):publisher.browse(DOI,"Results",lambda:None)
        with patch.object(publisher.shutil,"which",return_value="ego-browser.exe"):
            with patch.object(publisher,"observed_process",side_effect=actual):
                self.assertTrue(publisher.browse(DOI,"Results",lambda:None)["ok"])
            with patch.object(publisher,"observed_process",return_value=(1,b"navigation failed")):
                with self.assertRaises(ValueError):publisher.browse(DOI,"Results",lambda:None)

    def test_publication_process_waits_for_receipt_and_stops_on_revocation(self):
        from tempfile import TemporaryDirectory
        from subprocess import TimeoutExpired
        with TemporaryDirectory() as folder,patch.object(publisher.subprocess,"Popen") as open_process:
            child=open_process.return_value.__enter__.return_value
            child.returncode=0
            child.communicate.side_effect=[TimeoutExpired("ego",.25),(None,b"")]
            self.assertEqual((0,b""),publisher.observed_process("ego","test",Path(folder),lambda:None))
            child.communicate.side_effect=None
            with self.assertRaises(PermissionError):
                publisher.observed_process("ego","test",Path(folder),MagicMock(side_effect=PermissionError))
            self.assertTrue((Path(folder)/"cancel").is_file())

    def test_model_completion_can_retire_alternate_unexecuted_research_plan(self):
        import local_goal_model as model
        s=evidence()|{"spec":{"workflow":"joint"},"checked":True,"done":["measured","searched","read","wrote"],
                     "tasks":{k:{} for k in ("measured","searched","read","wrote","old_measure")},"status":"running"}
        s["tasks"]["draft"]={}
        s["done"].append("draft")
        store.event(s,"工具",{"id":"draft","tool":"report","result":{"ok":True}})
        store.event(s,"工具",{"id":"wrote","tool":"report","result":{"ok":True}})
        end={"complete":True,"summary":"grounded result","evidence":["wrote"]}
        with self.assertRaises(ValueError):model.finish(MagicMock(),s,end|{"evidence":["read"]})
        with self.assertRaises(ValueError):model.finish(MagicMock(),s,end|{"evidence":["draft"]})
        with patch.object(joint,"verified",return_value={"passed":False}):
            with self.assertRaises(ValueError):model.finish(MagicMock(),s,end)
        with patch.object(joint,"verified",return_value={"passed":True}):
            model.finish(MagicMock(),s,end)
        self.assertEqual("complete",s["status"])
        self.assertEqual(["old_measure"],s["events"][-1]["detail"]["unexecuted"])
        self.assertNotIn("old_measure",s["done"])
        s["spec"]={}
        with self.assertRaises(ValueError):model.finish(MagicMock(),s,end)

    def test_next_turn_uses_pending_ids_and_checks_existing_report(self):
        s={"events":[],"tasks":{},"done":[]}
        self.assertIn("Initial",joint_plan.turn_instruction(s))
        s["tasks"]={"a":{"after":[]},"b":{"after":["a"]}}
        s["done"]=["a"]
        self.assertTrue(joint_plan.turn_instruction(s).endswith("b"))
        s["checked"]=True
        store.event(s,"工具",{"id":"saved","tool":"report","result":{"ok":True}})
        self.assertIn("including saved",joint_plan.turn_instruction(s))

    def test_reduced_cap_is_durable_before_another_model_request(self):
        import local_goal_model as model
        s={"spec":{"maxRequests":8},"requests":8,"events":[]}
        run=MagicMock()
        run.edit.side_effect=lambda **kw:nullcontext(s)
        self.assertIsNone(model.reserve(run))
        self.assertEqual("budget",s["status"])
        self.assertEqual(8,s["requests"])

    def test_repeated_large_observations_are_bounded(self):
        s=evidence()|{"spec":{},"objective":"study","tasks":{}}
        rows=[dict(group="x"*55,rows=2,sum="3") for _ in range(64)]
        for _ in range(7):store.event(s,"工具",{"tool":"terminal","result":{"ok":True,"output":{"groups":rows}}})
        compact=joint_plan.context(s)
        self.assertLess(len(json.dumps(compact)),6000)
        last=compact["events"][-1]["detail"]["result"]
        self.assertEqual(54,last["omittedGroups"])
