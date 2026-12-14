import hashlib
import sqlite3
import unittest
from types import SimpleNamespace as NS
from uuid import uuid4
from workbench import agent_exchange as mail
from workbench.tool_permissions import ToolDenied


class AgentExchangeTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("CREATE TABLE chats(id TEXT,actor TEXT); CREATE TABLE research_assignments(child TEXT,parent TEXT,name TEXT,generation INTEGER)")
        self.lease=NS(sid="owner",generation=4)
        self.roles={role:uuid4().hex for role in ("parent","source","review","third","unrelated")}
        self.tasks={k:NS(id=uuid4().hex,chat=v,lease=self.lease) for k,v in self.roles.items()}
        for v in self.roles.values():
            self.db.execute("INSERT INTO chats VALUES(?,?)",(v,"owner"))
        for k in ("source","review","third"):
            self.db.execute("INSERT INTO research_assignments VALUES(?,?,?,4)",(self.roles[k],self.roles["parent"],k))

    def call(self,role,tool,call_id,**args):
        return mail.execute(self.db,self.tasks[role],{"id":call_id,"name":tool,"input":args})

    def send(self,value,call_id="one",role="review"):
        return self.call("source",mail.SEND,call_id,to=self.roles[role],name="measurement.txt",note="review",content=value)["version"]

    def test_exact_version_before_feedback(self):
        first=self.send("lot Z; mean 14");second=self.send("lot A; mean 31","two")
        self.assertNotEqual(first,second)
        headers=mail.history(self.db,self.lease,self.roles["review"])
        self.assertEqual([first,second],[h["version"] for h in headers])
        self.assertNotIn("lot Z",str(headers))
        with self.assertRaises(ToolDenied):self.call("review",mail.FEEDBACK,"early",version=first,note="14")
        result=self.call("review",mail.OPEN,"read-1",version=first)
        self.assertEqual("lot Z; mean 14",result["content"])
        self.assertEqual(hashlib.sha256(result["content"].encode()).hexdigest(),result["sha"])
        reply=self.call("review",mail.FEEDBACK,"response",version=first,note="lot Z; mean 14")
        event=mail.history(self.db,self.lease,self.roles["source"])[-1]
        self.assertEqual((first,self.roles["review"],self.roles["source"],result["event"]),(reply["version"],event["sender"],event["recipient"],event["opened"]))
        self.assertEqual("lot Z; mean 14",event["note"])

    def test_same_reference_without_recipient_grant(self):
        version=self.send("private")
        for role in ("third","unrelated","source"):
            with self.subTest(role=role),self.assertRaisesRegex(ToolDenied,"无权读取"):
                self.call(role,mail.OPEN,"probe",version=version)
        self.assertEqual([],mail.history(self.db,self.lease,self.roles["third"]))
        with self.assertRaises((ToolDenied,ValueError)):self.call("third",mail.OPEN,"fake",version=version,sender=self.roles["review"])
        with self.assertRaises(ToolDenied):self.send("bad","other","unrelated")

    def test_generation_and_owner_are_enforced(self):
        version=self.send("private")
        for lease in (NS(sid="owner",generation=5),NS(sid="other",generation=4)):
            self.tasks["review"].lease=lease
            self.assertEqual([],mail.history(self.db,lease,self.roles["review"]))
            with self.assertRaises(ToolDenied):self.call("review",mail.OPEN,"probe",version=version)

    def test_replaying_a_call_cannot_rebind_it(self):
        version=self.send("v")
        self.assertEqual(version,self.send("v"))
        with self.assertRaises(ValueError):self.send("replacement")
        self.assertEqual(1,len(mail.history(self.db,self.lease,self.roles["source"])))

    def test_receiver_context_contains_only_envelopes_until_open(self):
        version=self.send("private measured result")
        task=self.tasks["review"]
        task.turn={"options":{"mode":"research"}}
        message={"role":"user","content":"please review"}
        body={"messages":[message],"tools":[]}
        mail.configure(self.db,task,body)
        self.assertIn(version,body["messages"][-1]["content"])
        self.assertNotIn("private measured result",body["messages"][-1]["content"])
        self.assertEqual("please review",message["content"])
        self.assertEqual(set(mail.LABELS),{tool["name"] for tool in body["tools"]})
        for role,mode in (("third","research"),("review","solo"),("unrelated","research")):
            other=self.tasks[role]
            other.turn={"options":{"mode":mode}}
            params={"messages":[message]}
            mail.configure(self.db,other,params)
            self.assertNotIn(version,params["messages"][-1]["content"])
            self.assertEqual(role=="third","tools" in params)

    def test_job_routes_quick_solo_legacy_and_research(self):
        from unittest.mock import Mock, patch
        from workbench.jobs import Jobs
        from workbench.turns import TOOL
        jobs=Mock(spec=Jobs)
        task=self.tasks["review"]
        task.model=NS(id="sample")
        task.receipt=NS()
        task.turn=None
        with patch("workbench.wire.answer",return_value="legacy"):
            self.assertEqual("legacy",Jobs._answer(jobs,task,None,{}))
        task.turn={"files":[],"options":{"mode":"quick","effort":"default"}}
        jobs._stream.return_value=("end_turn",[])
        self.assertEqual(("end_turn",[]),Jobs._answer(jobs,task,None,{}))
        task.turn["options"]["mode"]="solo"
        jobs._stream.return_value=("tool_use",[{"type":"tool_use","name":TOOL["name"],"id":"a","input":{}}])
        with patch("workbench.turn_permission.wait") as approval:
            Jobs._answer(jobs,task,None,{})
            self.assertEqual(TOOL["name"],approval.call_args.args[2]["name"])
        task.turn["options"]["mode"]="research"
        jobs._research.return_value="received"
        self.assertEqual("received",Jobs._answer(jobs,task,None,{}))

    def test_unrelated_chats_and_legacy_engine(self):
        self.assertFalse(mail.peers(self.db,self.lease,self.roles["unrelated"]))
        self.db.execute("DROP TABLE research_assignments")
        self.assertEqual([],mail.peers(self.db,self.lease,self.roles["source"]))
        self.assertEqual([],mail.history(self.db,self.lease,self.roles["source"]))
