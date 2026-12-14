"""Joint goal authorization, genuine receipts and restart behavior."""
import csv
from contextlib import contextmanager
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import local_backend
import local_goal_store as store
import local_goals as goals
import local_joint_research as joint
import local_research_terminal as terminal
from workbench import goal_plan, joint_plan, research_csv
from workbench.project import Busy

DOI="10.1371/journal.pone.0000308"
QUOTE="at least 25% more observations"
STEP={"tool":"terminal","id":"a","args":{"argv":["sciauto-csv","fields"]}}


def evidence():
    state={"id":"abc","events":[],"outputs":{},"done":[],"inputs":[{}]}
    observed=[("terminal",{"output":{"groups":[{"group":"test","rows":2,"sum":"8"}]}}),
              ("literature",{"papers":[{"doi":DOI,"title":"Test study"}]}),
              ("browser",{"doi":DOI,"url":"https://journals.plos.org/plosone/article?id="+DOI,
                           "heading":"Results","paragraphs":[{"anchor":"test-p2","text":"We observed "+QUOTE+"."}]})]
    for tool,result in observed:
        store.event(state,"工具",{"tool":tool,"result":dict(result,ok=True)})
    return state


class Boundaries(unittest.TestCase):
    def test_typed_tool_and_single_dispatch(self):
        g={"a":{"after":[]},"b":{"after":["a"]}}
        self.assertEqual([STEP],goal_plan.schedule(g,[],[STEP],True))
        for done,steps in [(["a"],[STEP]),([],[STEP,STEP]),([],[dict(STEP,id="b")]),
                           ([],[dict(STEP,args={"argv":"ls"})]),([],[dict(STEP,args={"cmd":"ls"})])]:
            with self.assertRaises(ValueError):goal_plan.schedule(g,done,steps,True)
        with self.assertRaises(ValueError):joint_plan.action("browser",{"doi":"","section":"Results"})

    def test_exact_quote_in_observed_doi_and_local_report(self):
        s=evidence()
        args={"doi":DOI,"summary":"qualified comparison","quote":QUOTE}
        report=joint.report(s,args)
        self.assertIn("8",report["content"])
        self.assertIn(DOI+"#test-p2",report["url"])
        for key,val in [("doi","10.1371/journal.pone.0009999"),("quote","different 25% observation"),("quote","short")]:
            with self.assertRaises(ValueError):joint.report(s,args|{key:val})
        s["events"][0]["detail"]["result"]["ok"]=False
        with self.assertRaises(ValueError):joint.report(s,args)

    def test_reserved_call_cannot_replay_or_commit_twice(self):
        s=evidence()
        call=joint.reserve(s,STEP)
        self.assertTrue(store.outstanding(s|{"inflight":False}))
        with self.assertRaises(ValueError):joint.commit(None,s,STEP,"another",{"ok":True})
        joint.commit(None,s,STEP,call,{"ok":False,"error":"command failed"})
        with self.assertRaises(ValueError):joint.commit(None,s,STEP,call,{"ok":True})
        self.assertFalse(store.outstanding(s|{"inflight":False}))
        self.assertEqual(["a"],s["done"])

    def test_source_recheck_and_revoke_during_execution(self):
        for change in ("revoke","replace"):
            state=evidence()
            run=MagicMock()
            call=joint.reserve(state,STEP)
            revoked=False
            @contextmanager
            def edit(owned):
                if revoked:raise PermissionError("generation changed")
                yield state
            run.edit=edit
            def work(*_):
                nonlocal revoked
                revoked=change=="revoke"
                return {"ok":True}
            with patch.object(joint,"dispatch",side_effect=work),patch.object(joint.files,"reread",side_effect=Busy("changed")):
                with self.assertRaises((Busy,PermissionError)):joint.perform(run,STEP,state,call,"before")
            self.assertFalse(state["done"])
            self.assertEqual(call,state["toolInflight"])

    def test_unknown_crashed_owner_never_reclaims_call(self):
        s=store.make("a","x",{},[],"m","M")
        s.update(status="running",owner=[1,1],toolInflight="dispatched")
        with patch.object(store,"definitely_exited",return_value=True):
            self.assertEqual("unknown",store.public(s)["status"])
            s["toolInflight"]=None
            self.assertEqual("resume",store.public(s)["status"])

    def test_project_scope_and_real_command_failures(self):
        for args,name in [(["other"],"input.csv"),(["sciauto-csv","fields"],"../input.csv")]:
            with self.assertRaises(ValueError):terminal.execute(args,name,"x",lambda:None)
        counts=research_csv.summary(csv.DictReader(StringIO("x,y\na,3\na,5\n")),"x","y")
        self.assertEqual([{"group":"a","rows":2,"sum":"8"}],counts)
        for text,field in [("x,y\na,NaN\n","y"),("x,y\na,2\n","unknown")]:
            with self.assertRaises(ValueError):research_csv.summary(csv.DictReader(StringIO(text)),"x",field)

    def test_process_deadline_and_cancel(self):
        with self.assertRaises(TimeoutError):terminal.collect(MagicMock(),lambda:None,0)
        with self.assertRaises(PermissionError):terminal.collect(MagicMock(),MagicMock(side_effect=PermissionError),3)

    def test_verified_report_rechecks_file_and_receipt(self):
        s=evidence()
        s["outputs"]={"report":{"path":"test.md"}}
        s["checked"]=True
        base={"ok":True,"doi":DOI,"quote":QUOTE,"url":"source#2","basis":joint.basis(s,DOI,QUOTE)}
        store.event(s,"工具",{"tool":"report","result":base})
        with patch.object(joint.files,"reread"),patch.object(joint.files,"artifact",side_effect=["text source#2","other"]):
            self.assertTrue(joint.verified(None,s)["passed"])
            self.assertFalse(joint.verified(None,s)["passed"])
