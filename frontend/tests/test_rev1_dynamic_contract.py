"""Behavior at a change of turn, project content or editor revision."""
import sqlite3
import unittest
from types import SimpleNamespace
from workbench import tool_permissions, file_diff

class DynamicContract(unittest.TestCase):
    def test_owned_runs_are_loaded_from_current_chat_actor_and_generation(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript("""
                CREATE TABLE jobs(id,chat,actor,generation,status);
                CREATE TABLE research_goals(id,chat,actor,generation,state);
                INSERT INTO jobs VALUES ('first','c','alice',2,'done'),('elsewhere','d','alice',2,'done'),
                   ('old','c','alice',1,'done'),('foreign','c','bob',2,'done');
                INSERT INTO research_goals VALUES ('goal','c','alice',2,'{}');
            """)
            lease = SimpleNamespace(sid="alice", generation=2)
            self.assertEqual({"current","first","goal"}, tool_permissions.session_run_ids(db,"c",lease,"current"))
            db.execute("INSERT INTO jobs VALUES ('later','c','alice',2,'done')")
            self.assertIn("later", tool_permissions.session_run_ids(db,"c",lease,"current"))

    def test_compact_retains_all_negative_findings_and_labelled_measurement_units(self):
        import json
        from workbench.compaction import build_scientific_compaction_state
        observations="capacitance=4.25 pF\ndiameter=4.25 mm\nresolution=6.25 mmol"
        text="\n".join(f"阴性结果 组{i} 未见改善。" for i in range(135))
        text+="\ncapacitance=4.25 pF\ndiameter=4.25 nm\nresolution=6.25 mm"
        tool=dict(callId="measurement",value=json.dumps(dict(ok=True,exitCode=0,stdout=observations)))
        preview=build_scientific_compaction_state([dict(role="assistant",turn="real42",content=text,tools=[tool])])
        self.assertEqual(135,len(preview["state"]["pinnedNegativeFindings"]))
        self.assertEqual(["capacitance=4.25 pF"],preview["diffReport"]["kept"]["verifiedKeyNumbers"])
        matched=[item for item in preview["state"]["keyNumbers"] if item["verified"]]
        self.assertEqual("measurement",matched[0]["evidenceCallId"])

    def test_owned_file_survives_new_job_at_the_final_tool_gate(self):
        from test_r7_agent_engine import R7AgentEngineTests
        from workbench.jobs import Jobs
        from unittest.mock import patch
        from uuid import uuid4
        fx=R7AgentEngineTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        mode={"mode":"research","effort":"high"}
        fx.lib.set_options(fx.key,fx.chat,fx.ver,fx.model.id,mode)
        with patch.object(fx.lib.manager,"connect") as connection,patch("workbench.jobs.process_key",return_value=(10,20)),patch("workbench.wire.published",return_value=(fx.model,)):
            connection.return_value.__enter__.return_value.pid=10
            for tool,args,expected in (
                ("sciauto_write_file",dict(path="scope.txt",content="alpha"),"alpha"),
                ("sciauto_edit_file",dict(path="scope.txt",target="alpha",replacement="beta"),"beta"),
            ):
                call=dict(type="tool_use",id=uuid4().hex,name=tool,input=args)
                replies=[("tool_use",[call]),("end_turn",[dict(type="text",text="recorded")])]
                with patch.object(Jobs,"_stream",side_effect=replies):
                    result=fx.lib.send_turn(fx.key,fx.chat,fx.ver,fx.model.id,uuid4().hex,"记录数值",mode,[])
                self.assertEqual("done",result["status"])
                self.assertEqual(expected,(fx.workdir/"scope.txt").read_text())

    def test_edit_in_minority_eol_keeps_its_line_ending(self):
        self.assertEqual(b"alpha\r\nBETA\nomega\r\n",file_diff.encoded(b"alpha\r\nbeta\nomega\r\n","alpha\nBETA\nomega\n"))


    def test_desktop_rewind_modes_reopen_with_real_turns_and_notebook(self):
        from test_session_turns import ConversationTurns
        from unittest.mock import patch
        from pathlib import Path
        from workbench.jobs import Jobs
        from workbench import interactive_book
        from local_backend import Library
        for mode in ("chat_only","artifacts_only","full_atomic"):
            with self.subTest(mode=mode):
                fx=ConversationTurns()
                fx.setUp()
                try:
                    key,chat=fx.scope
                    with fx.lib.selected(key) as (project,lease,jobs):
                        folder=project.path
                    script=folder/"fit.txt"
                    script.write_bytes(b"trial one")
                    def book(cells=None):
                        with fx.lib.selected(key) as (active,_,_),active.transaction(write=True) as db:
                            interactive_book.setup(db)
                            if cells is not None:interactive_book.replace(db,cells)
                            return interactive_book.contents(db)[1]
                    def send(idx):
                        fx.key=str(idx)*32
                        with patch.object(Jobs,"_request",return_value=("end_turn",[{"type":"text","text":f"trial {idx}"}])):
                            self.assertEqual("done",fx.send()["status"])
                    def resource(op,**kw):
                        return fx.lib.lab_resources(key,"r12-rewind-"+op,dict(chat=chat,**kw))
                    send(1)
                    book([{"id":"x","source":"a=1"}])
                    saved=resource("checkpoint")["checkpoint"]
                    self.assertEqual(fx.lib.conversation(key,chat)["messages"][-1]["turn"],saved["turnId"])
                    if mode=="chat_only":
                        for field in ({"turnId":saved["turnId"]},{"turn":"@turn:"+saved["turnId"]}):
                            chosen=fx.lib.lab_resources(key,"r12-memory-proposal",dict(chat=chat,action="propose",title="trial",body="trial 1",claimType="verified_observation",provenance=field))["proposal"]
                            reply=fx.lib.lab_resources(key,"r12-memory-proposal",dict(chat=chat,action="approve",proposalId=chosen["id"],expectedRevision=chosen["revision"]))
                            from workbench.memory_fabric import MemoryFabric
                            approved=next(x for x in MemoryFabric(folder).list_entries(review_state="approved") if x["id"]==chosen["id"])
                            import hashlib
                            self.assertEqual(hashlib.sha256(b"trial 1").hexdigest(),approved["provenance"]["_resolved"]["@turn:"+saved["turnId"]]["sha256"])
                    script.write_bytes(b"trial two")
                    book([{"id":"x","source":"a=2"}])
                    send(2)
                    expected=resource("preview",checkpointId=saved["id"],mode=mode)
                    self.assertEqual("fit.txt" in expected["filesToRestore"],mode!="chat_only")
                    result=resource("apply",checkpointId=saved["id"],mode=mode,confirmation=expected["confirmation"])
                    history=Library(fx.root,[]).conversation(key,chat)["messages"]
                    self.assertEqual(history[-1]["content"],"trial 2" if mode=="artifacts_only" else "trial 1")
                    self.assertEqual(script.read_bytes(),b"trial two" if mode=="chat_only" else b"trial one")
                    self.assertEqual(book()[0]["source"],"a=2" if mode=="chat_only" else "a=1")
                    if result["abandonedChat"]:
                        self.assertEqual(Library(fx.root,[]).conversation(key,result["abandonedChat"])["messages"][-1]["content"],"trial 2")
                finally:
                    fx.doCleanups()

    def test_previous_source_digest_can_restore_64_mib_plus_one(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from workbench.checkpoints import CheckpointManager
        import hashlib
        with TemporaryDirectory() as tmp:
            root=Path(tmp);data=root/"observations.bin"
            with data.open("wb") as stream:
                for i in range(64):stream.write(bytes([i])*1024**2)
                stream.write(b"z")
            with data.open("rb") as stream:expected=hashlib.file_digest(stream,"sha256").hexdigest()
            m=CheckpointManager(root)
            cp=m.create_checkpoint(chat_id="c",turn_id="t")
            self.assertEqual(cp["fileManifest"]["observations.bin"],expected)
            data.write_bytes(b"replacement")
            m.apply_rewind(cp["id"],mode="artifacts_only")
            with data.open("rb") as stream:self.assertEqual(hashlib.file_digest(stream,"sha256").hexdigest(),expected)
