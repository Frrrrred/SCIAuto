"""Offline receipts and revocation checks at the actual model adapter."""
import json
import sqlite3
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_official_inputs as fixture
from workbench import compaction, interactive_controls, memory_policy
from workbench.memory_fabric import MemoryFabric
from workbench.project import AccessDenied


class ReplayPolicy(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE jobs(id TEXT PRIMARY KEY, actor TEXT, generation INTEGER);
            INSERT INTO jobs VALUES ('auto','A',1),('named','A',1),('old','A',2),('other','B',1);
            CREATE TABLE project_memory(filename TEXT, version TEXT, fields TEXT);
            INSERT INTO project_memory VALUES ('sample','v1','{}');
        """)
        self.lease = SimpleNamespace(sid="A",generation=1)
        memory_policy.change(self.db,self.lease,"sample","v1",0,True)
        self.grant = dict(filename="sample",version="v1",revision=1,projectRevision=0)
        for job in ("auto","named","old","other"):
            source = dict(self.grant,mode="explicit") if job == "named" else self.grant
            memory_policy.record(self.db,job,[source])

    def access(self):
        return memory_policy.replay_access(self.db,self.lease,"",job_ids=("auto","named","old","other"))

    def test_only_the_original_member_generation_and_automatic_grant_can_replay(self):
        self.assertEqual(self.access(),{"auto":[self.grant],"named":None,"old":None,"other":None})
        memory_policy.change(self.db,self.lease,"sample","v1",1,False)
        self.assertIsNone(self.access()["auto"])
        memory_policy.change(self.db,self.lease,"sample","v1",2,True)
        self.assertIsNone(self.access()["auto"])

    def test_project_switch_and_revision_both_invalidate_history(self):
        memory_policy.change(self.db,self.lease,"",None,0,False)
        self.assertIsNone(self.access()["auto"])
        memory_policy.change(self.db,self.lease,"",None,1,True)
        self.assertIsNone(self.access()["auto"])

    def test_content_version_drift_or_removal_invalidates_history(self):
        self.db.execute("UPDATE project_memory SET version='v2'")
        self.assertIsNone(self.access()["auto"])
        self.db.execute("DELETE FROM project_memory")
        self.assertIsNone(self.access()["auto"])

    def test_pinned_handoff_requires_every_receipt_without_appending_partial_grants(self):
        sources = []
        self.assertFalse(memory_policy.collect_replay(
            self.db,self.lease,["auto","missing"],sources,require_receipts=True))
        self.assertEqual(sources,[])
        self.assertTrue(memory_policy.collect_replay(self.db,self.lease,["auto"],sources))
        self.assertTrue(memory_policy.collect_replay(self.db,self.lease,["auto"],sources))
        self.assertEqual(sources,[dict(self.grant,mode="replay")])


class MemoryDelivery(TestCase):
    def setUp(self):
        self.fx = fixture.OfficialAttachments()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.lib, self.pid = self.fx.lib, self.fx.pid
        self.lib.manager.admit.side_effect = lambda *_: nullcontext()
        self.enterContext(patch("local_memory_search.matching", return_value=([], "")))
        self.enterContext(patch("local_hindsight.auto_rank", side_effect=AssertionError("external ranking")))
        self.fx.answer.side_effect = self.answer
        self.delivered, self.chat, self.intent = [], None, 0
        self.before_write = lambda: None
        with self.lib.selected(self.pid) as (project, _, _):
            self.root = project.path
        self.file = self.root / "fit.txt"
        self.file.write_text("synthetic\nmeasured", encoding="utf8")

    def note(self, title="检验假设", kind="working_hypothesis"):
        item = MemoryFabric(self.root).propose_memory(
            title=title, body="private-signal-735", claim_type=kind, created_by="user",
            auto_approve=True, provenance={"file_line":"fit.txt:L2"})
        return {"filename":"fabric:"+item["id"], "version":str(item["revision"]), "title":title}

    def allow(self, row, enabled=True):
        name = row["filename"]
        flag = self.lib.memory_policy(self.pid)["notes"].get(name, {})
        self.lib.set_memory_policy(self.pid, name, row["version"], flag.get("revision", 0), enabled)

    def answer(self, owner, body, model, send, *args, **kwargs):
        self.before_write()
        send(lambda: self.delivered.append(body["messages"]))
        return "end_turn", [{"type":"text", "text":self.reply}]

    def send(self, prompt, reply="neutral", expected="done"):
        self.reply = reply
        self.intent += 1
        intent = f"{self.intent:032x}"
        options = {"mode":"research", "effort":"default"}
        if not self.chat:
            result = self.lib.start_home_turn(self.pid, self.lib.draft_models()["version"], fixture.OFFICIAL,
                                              intent, prompt, None, [], options)
            self.chat = result["id"]
        else:
            version = self.lib.models(self.pid, self.chat)["version"]
            result = self.lib.send_turn(self.pid, self.chat, version, fixture.OFFICIAL, intent, prompt, options, [])
        self.assertEqual(result["status"], expected)

    def test_explicit_and_auto_have_type_version_scope_and_evidence_without_private_review_text(self):
        row = self.note()
        self.allow(row)
        for prompt, scope in [("应用检验假设", "member_version"), ("@memory:检验假设", "explicit_turn")]:
            with self.subTest(scope=scope):
                self.send(prompt)
                text = self.delivered[-1][-1]["content"]
                self.assertEqual(text.count("private-signal-735"), 1)
                self.assertIn("working_hypothesis", text)
                self.assertIn("待验证", text)
                self.assertIn("fit.txt:L2", text)
                self.assertIn(row["filename"], text)
                messages = self.lib.conversation(self.pid, self.chat)["messages"]
                source, = messages[-1]["memorySources"]
                self.assertEqual(source["claimType"], "working_hypothesis")
                self.assertEqual(source["authorizationScope"], scope)
                self.assertEqual(source["version"], row["version"])
                self.assertEqual(source["evidence"][0]["locator"], "fit.txt:L2")
                self.assertNotIn("private-signal-735", str(messages))
                self.assertNotIn("_origin", str(source))

    def test_explicit_scope_does_not_replay_previous_answer(self):
        self.note(kind="negative_result")
        preview = interactive_controls.expand_mention_tokens(self.root, "@memory:检验假设", strict=True)
        self.assertIn("fit.txt:L2", preview["blocks"][0])
        self.send("@memory:检验假设", reply="past-only-734")
        self.send("unrelated")
        self.assertNotIn("past-only-734", str(self.delivered[-1]))
        self.assertIn("负面结果", self.delivered[0][-1]["content"])

    def test_revoked_and_reenabled_memory_cannot_replay_a_compacted_turn(self):
        row = self.note()
        self.allow(row)
        self.send("unrelated "+("filler "*500), reply="retain-this-315")
        self.send("复核检验假设", reply="past-only-734 "+("long "*700))
        with self.lib.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            self.assertTrue(compaction.save(db, lease, self.chat)["turns"])
        self.allow(row, False)
        self.allow(row, True)
        self.send("new work")
        sent = str(self.delivered[-1])
        self.assertIn("retain-this-315", sent)
        self.assertNotIn("past-only-734", sent)
        original = self.lib.conversation(self.pid,self.chat)["messages"]
        self.assertIn("past-only-734", str(original))
        self.assertEqual(original[3]["memorySourceStatus"][0]["consent"], "inactive")

    def test_evidence_drift_removes_only_affected_history_and_rejects_turn_reference(self):
        row = self.note()
        self.allow(row)
        self.send("复核检验假设",reply="past-only-734")
        job = self.lib.conversation(self.pid,self.chat)["messages"][-1]["turn"]
        self.file.write_text("synthetic\nchanged", encoding="utf8")
        self.send("follow-up")
        self.assertNotIn("past-only-734", str(self.delivered[-1]))
        for value in (job, job[:12]):
            with self.assertRaises((ValueError, AccessDenied)):
                self.send("@turn:"+value)
        self.assertEqual(len(self.delivered),2)
        entry = MemoryFabric(self.root, read_only=True).get_entry(row["filename"][7:])
        self.assertEqual(entry["review_state"], "approved")

    def test_regrant_to_a_new_generation_does_not_restore_previous_turn_or_fork(self):
        row = self.note()
        self.allow(row)
        self.send("复核检验假设")
        job = self.lib.conversation(self.pid,self.chat)["messages"][-1]["turn"]
        child = self.lib.fork_chat(self.pid,self.chat,"a"*32,job)["id"]
        with self.lib.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            renewed = SimpleNamespace(sid=lease.sid,generation=lease.generation+1)
            memory_policy.change(db,renewed,row["filename"],row["version"],0,True)
            for chat in (self.chat, child):
                self.assertTrue(memory_policy.replay_access(db,lease,chat)[job])
                self.assertIsNone(memory_policy.replay_access(db,renewed,chat)[job])
                message = {"role":"assistant","turn":job}
                memory_policy.decorate(db,chat,[message],lease=renewed)
                self.assertEqual(message["memorySourceStatus"][0]["consent"],"inactive")

    def test_inherited_context_is_identified_once_and_expires_with_the_original_grant(self):
        row = self.note()
        self.allow(row)
        self.send("before",reply="retain-this-315")
        self.send("复核检验假设",reply="past-only-734")
        self.send("continue",reply="derived-01")
        self.send("more",reply="derived-02")
        self.assertIn("past-only-734", str(self.delivered[-1]))
        self.allow(row,False)
        self.send("unrelated")
        sent = str(self.delivered[-1])
        self.assertNotIn("derived-", sent)
        self.assertIn("retain-this-315", sent)
        history = self.lib.conversation(self.pid,self.chat)["messages"]
        for message in (history[5],history[7]):
            source, = message["memorySources"]
            self.assertEqual(source["mode"],"replay")
            self.assertEqual(message["memorySourceStatus"][0]["selection"],"replay")
            self.assertIn("历史",message["memorySourceStatus"][0]["label"])
        self.assertNotIn("memorySources",history[-1])

    def test_revoke_while_assembling_replay_prevents_write(self):
        row = self.note()
        self.allow(row)
        self.send("复核检验假设", reply="past-only-734")
        self.before_write = lambda: self.allow(row, False)
        self.send("follow-up", expected="stopped")
        self.assertEqual(len(self.delivered),1)

    def test_named_turn_has_one_replay_receipt_and_no_new_memory_body(self):
        self.allow(self.note())
        self.send("复核检验假设",reply="past-only-734")
        job = self.lib.conversation(self.pid,self.chat)["messages"][-1]["turn"]
        self.send("@turn:"+job[:12]+" @turn:"+job)
        self.assertNotIn("private-signal-735",str(self.delivered[-1]))
        message = self.lib.conversation(self.pid,self.chat)["messages"][-1]
        source, = message["memorySources"]
        self.assertEqual(source["mode"],"replay")

    def test_task_reference_refuses_one_turn_memory_in_another_conversation(self):
        self.note()
        self.send("@memory:检验假设",reply="past-only-734")
        task = f"@[conversation:{self.chat}|任务]"
        self.chat = None
        with self.assertRaises((PermissionError,ValueError)):
            self.send(task)
        self.assertEqual(len(self.delivered),1)

    def test_task_reference_carries_one_grant_and_rechecks_it_at_the_wire(self):
        row = self.note()
        self.allow(row)
        self.send("检验假设",reply="past-only-734")
        task = f"@[conversation:{self.chat}|任务]"
        self.chat = None
        self.send(task+"\n"+"z"*66000)
        self.assertIn("past-only-734",str(self.delivered[-1]))
        message = self.lib.conversation(self.pid,self.chat)["messages"][-1]
        source, = message["memorySources"]
        self.assertEqual(source["mode"],"replay")
        self.chat = None
        self.before_write = lambda: self.allow(row, False)
        self.send(task,expected="stopped")
        self.assertEqual(len(self.delivered),2)

    def test_joined_child_keeps_history_but_no_longer_injects_after_revocation(self):
        row = self.note()
        self.allow(row)
        self.send("parent")
        parent = self.chat
        profile = self.lib.save_subagent(self.pid,None,None,
                    dict(name="审阅",description="测量",prompt="核对",skills=[],mcpServers=[]))
        child = self.lib.delegate(self.pid,parent,"a"*32,profile["filename"],profile["version"],"检查")["id"]
        self.chat = child
        self.send("检验假设",reply="past-only-734")
        job = self.lib.conversation(self.pid,child)["messages"][-1]["turn"]
        self.lib.start_join(self.pid,parent,"b"*32,[dict(child=child,job=job)])
        self.lib.advance_join(self.pid,parent,"b"*32,0)
        self.chat = parent
        self.send("continue",reply="derived-01")
        self.assertIn("past-only-734",str(self.delivered[-1]))
        self.allow(row,False)
        self.send("next")
        self.assertNotIn("past-only-734",str(self.delivered[-1]))
        self.assertNotIn("derived-01",str(self.delivered[-1]))
        self.assertIn("past-only-734",self.lib.conversation(self.pid,parent)["join"]["summary"])

    def reserve_handoff(self):
        import local_relay
        row = self.note()
        self.allow(row)
        self.send("检验假设",reply="past-only-734")
        job = self.lib.conversation(self.pid,self.chat)["messages"][-1]["turn"]
        chat = self.lib.new_chat(self.pid)["id"]
        version = self.lib.models(self.pid,chat)["version"]
        self.lib.choose(self.pid,chat,version,fixture.OFFICIAL)
        options = dict(mode="research",effort="default")
        self.lib.set_options(self.pid,chat,version,fixture.OFFICIAL,options)
        with self.lib.selected(self.pid) as (p,lease,_),p.transaction(write=True) as db:
            record = dict(id=chat,sourceChat=self.chat,bootstrapPrompt="past-only-734",
                          handoffSha256="a"*64,relayDepth=1,publicationJob=job)
            local_relay.reserve(db,lease,record,fixture.OFFICIAL,options,{})
        return chat,row

    def test_pending_handoff_keeps_the_snapshot_but_stops_on_revocation(self):
        import local_relay
        chat,row = self.reserve_handoff()
        self.allow(row,False)
        local_relay.drain(self.lib,self.pid,chat)
        self.assertEqual(len(self.delivered),1)
        with self.lib.selected(self.pid) as (p,lease,_),p.transaction() as db:
            outbox = local_relay.status(db,lease,chat)
            self.assertEqual(outbox["state"],"stopped")
            self.assertIn("past-only-734",outbox["payload"])

    def test_legacy_handoff_without_pinned_receipts_rechecks_its_source_chat(self):
        import local_relay
        chat,row = self.reserve_handoff()
        with self.lib.selected(self.pid) as (p,lease,_),p.transaction(write=True) as db:
            payload = json.loads(local_relay.status(db,lease,chat)["payload"])
            self.assertTrue(payload.pop("memoryJobs"))
            db.execute("UPDATE relay_outbox SET payload=? WHERE chat=?",(json.dumps(payload),chat))
            db.execute("CREATE TABLE IF NOT EXISTS clean_handoffs(chat TEXT PRIMARY KEY,source TEXT,job TEXT,note TEXT,result TEXT)")
            db.execute("INSERT INTO clean_handoffs(chat,source,result) VALUES(?,?,?)",
                       (chat,self.chat,json.dumps({"relayDepth":1})))
        local_relay.drain(self.lib,self.pid,chat)
        self.assertEqual(len(self.delivered),2)
        with self.lib.selected(self.pid) as (p,lease,_),p.transaction() as db:
            outbox = local_relay.status(db,lease,chat)
            self.assertEqual(outbox["state"],"accepted")
            source, = memory_policy.replay_access(db,lease,chat)[outbox["job"]]
            self.assertEqual(source["filename"],row["filename"])
            self.assertEqual(source["mode"],"replay")

    def test_multiple_sources_are_checked_in_one_read_only_batch(self):
        selected = [self.note("假设"+str(i)) for i in range(4)]
        with self.lib.selected(self.pid) as (project, lease, _), project.transaction() as db:
            with patch.object(MemoryFabric,"refresh_provenance_validity", autospec=True) as refresh, \
                 patch.object(MemoryFabric,"list_entries",autospec=True,side_effect=MemoryFabric.list_entries) as read:
                blocks = memory_policy.context(db,lease,[dict(s,mode="explicit") for s in selected])
                self.assertEqual(blocks.count("private-signal-735"),4)
                refresh.assert_not_called()
                self.assertEqual(read.call_count,1)
                self.assertTrue(read.call_args.args[0].read_only)
                self.assertEqual(read.call_args.kwargs["ids"],{s["filename"][7:] for s in selected})


class HindsightGrant(TestCase):
    def test_guard_never_recreates_a_missing_file_evidence_ledger(self):
        import local_hindsight as hs
        fx = fixture.OfficialAttachments()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        with fx.lib.selected(fx.pid) as (project, lease, _):
            (project.path/"measure.txt").write_text("fit",encoding="utf8")
            MemoryFabric(project.path).propose_memory(title="Observation",body="measured",
                claim_type="working_hypothesis",created_by="user",auto_approve=True,
                provenance={"file_line":"measure.txt:L1"})
            ledger = project.path/".sciauto"/"provenance.sqlite3"
            ledger.rename(ledger.with_suffix(".offline"))
            with self.assertRaises(hs.DomainError):
                hs._guard(fx.lib,project,lease)
            self.assertFalse(ledger.exists())
            with self.assertRaisesRegex(ValueError,"盲锁账本"):
                fx.lib.lab_resources(fx.pid,"r12-supervision-state",{})
            self.assertFalse(ledger.exists())
            self.assertEqual(len(MemoryFabric(project.path,read_only=True).list_entries(review_state="approved")),1)

    def test_local_ranking_and_child_grant_recheck_scope_without_http(self):
        import local_hindsight as hs
        fx = fixture.OfficialAttachments()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        lib,pid = fx.lib,fx.pid
        calls,results = [],[]

        def exchange(op, bank, data, *, send_scope):
            with send_scope():
                calls.append((op,data))
                return {"port":hs.transport.port()} if op == "ready" else {"results":results}

        def option(action):
            return lib.lab_resources(pid,"r12-memory-hindsight",{"action":action})

        self.enterContext(patch.object(hs.transport,"request",side_effect=exchange))
        with lib.selected(pid) as (project, lease, _):
            (project.path/"measure.txt").write_text("fit",encoding="utf8")
            fabric = MemoryFabric(project.path)
            entries = [fabric.propose_memory(title="Regression"+str(i), body="robust regression private-"+str(i),
                       claim_type="working_hypothesis", created_by="user",auto_approve=True,
                       provenance={"file_line":"measure.txt:L1"}) for i in range(4)]
            with project.transaction(write=True) as db:
                for entry in entries[:3]:
                    settings = memory_policy.change(db,lease,"fabric:"+entry["id"],str(entry["revision"]),0,True)
            with patch.object(MemoryFabric,"list_entries",autospec=True,side_effect=MemoryFabric.list_entries) as read:
                notes = hs._granted(project,lease)
                self.assertEqual(read.call_count,1)
                self.assertEqual(read.call_args.kwargs["ids"],{e["id"] for e in entries[:3]})
                self.assertEqual(len(notes),3)
            bank = option("enable")["bank"]
            option("auto_on")
            results.extend(dict(hs._item(bank,n),content="untrusted") for n in reversed(notes))
            self.assertEqual(hs.auto_rank(lib,project,lease,"regression"),
                             [(n["filename"],n["version"]) for n in reversed(notes)])
            self.assertEqual(calls,[("ready",{}),("auto",{"query":"regression"})])
            sources = [memory_policy.claim(n,settings["notes"][n["filename"]],settings["project"]) for n in notes]

            def grant(selected):
                return lib.agent_memory_grant(project,lease,{"options":{"mode":"research"},"memorySources":selected})

            self.assertIsNone(grant(sources))
            option("share_on")
            excluded = [dict(sources[1],mode="explicit"),dict(sources[2],mode="replay")]
            self.assertIsNone(grant(excluded))
            child = grant([sources[0],*excluded])
            self.assertEqual(child.sources,(sources[0],))
            text = child("robust regression")
            self.assertIn(notes[0]["body"],text)
            self.assertIn("working_hypothesis",text)
            self.assertIn("measure.txt:L1",text)
            self.assertNotIn("untrusted",text)
            option("share_off")
            option("share_on")
            self.assertEqual(child("robust regression"),"")
            renewed = grant([sources[0]])
            with project.transaction(write=True) as db:
                memory_policy.change(db,lease,notes[0]["filename"],notes[0]["version"],1,False)
            self.assertEqual(renewed("robust regression"),"")
            self.assertEqual(len(hs._granted(project,lease)),2)
            self.assertEqual(len(calls),2)
