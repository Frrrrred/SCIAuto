"""Offline solo tool delivery through the real job, turn and history boundaries."""
from contextlib import nullcontext
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

from workbench import turns
from workbench.jobs import Jobs
from workbench.project import AccessDenied, Project
from workbench.tests.test_models import Catalogue, PROFILE, SOL

INFO={"type":"tool_use","id":"t1","name":"sciauto_project_info","input":{}}
CSV={"type":"tool_use","id":"t2","name":"sciauto_csv_summary","input":{"attachment":"a.csv","column":"x"}}


def answer(text):
    return "end_turn",[{"type":"text","text":text}]


class SoloContinuity(TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.project=Project.create(root/"Synthetic")
        self.addCleanup(self.project.close)
        self.lease=self.project.enter()
        self.catalogue=Catalogue(PROFILE,(11,22),(SOL,))
        self.manager=MagicMock()
        self.manager.admit.side_effect=lambda endpoint:nullcontext()
        self.jobs=Jobs(self.project,self.manager,read_instructions=lambda:"SYNTHETIC_RULE")
        self.jobs.live=turns.LiveReplies()
        self.chat=self.jobs.new_chat(self.lease,SOL)
        self.options={"mode":"solo","effort":"default"}
        with self.project.transaction(write=True) as db:
            turns.save(db,self.chat,SOL.id,self.options)
        self.enterContext(patch("workbench.jobs.process_key",return_value=self.catalogue.process))
        self.enterContext(patch("workbench.wire.published",return_value=self.catalogue.items))
        self.enterContext(patch("workbench.turn_permission.once",return_value="allowed"))
        self.enterContext(patch("workbench.telemetry.record_model_reply"))
        self.legacy_manager=self.enterContext(patch("workbench.models.Manager"))
        self.enterContext(patch("workbench.wire.streaming",side_effect=self.stream))
        self.requests=[]
        self.responses=[]
        self.sent=[]
        self.previews=[]
        self.after_reply=lambda:None

    def stream(self,owner,body,model,dispatch,receipt,publish,check,**kwargs):
        self.requests.append(deepcopy(body))
        dispatch(lambda:self.sent.append(owner))
        check()
        response=self.responses.pop(0)
        if isinstance(response,Exception):
            raise response
        receipt.http_complete=receipt.message_complete=True
        for index,block in enumerate(response[1]):
            if block["type"]=="text":
                publish(index,block["text"])
                self.previews.append(self.jobs.live.read(self.task.id))
        self.after_reply()
        return response

    def enqueue(self,prompt,**fields):
        turn={"draft":prompt,"files":[],"options":self.options,**fields}
        self.task=self.jobs.enqueue(self.lease,self.chat,self.catalogue,prompt,turn=turn)
        return self.task

    def run_turn(self,prompt,*responses,**fields):
        self.responses=list(responses)
        return self.jobs.run(self.enqueue(prompt,**fields))

    def history(self,display=False):
        with self.project.transaction() as db:
            return turns.history(db,self.chat,display=display)

    def test_followup_uses_one_guarded_route_with_current_context_and_preserves_the_conclusion(self):
        self.assertEqual(self.run_turn("old",answer("previous finding")),"done")
        current="current "+"x"*66000+" FINAL_EVIDENCE"
        digest=sha256(current.encode()).hexdigest()
        with patch("workbench.memory_policy.context",return_value="\nACTIVE_MEMORY"):
            status=self.run_turn("short",("tool_use",[INFO]),answer("confirmed"),
                                 expandedContext=current,expandedContextSha256=digest)
        self.assertEqual(status,"done")
        self.assertEqual(len(self.sent),3)
        self.assertEqual(self.manager.admit.call_count,3)
        self.legacy_manager.assert_not_called()
        first,second=self.requests[-2:]
        self.assertIn("SYNTHETIC_RULE",first["system"])
        self.assertEqual(first["system"],second["system"])
        self.assertEqual(first["messages"],second["messages"][:-2])
        self.assertEqual(second["messages"][1]["content"],"previous finding")
        self.assertEqual(second["messages"][2]["content"],current+"\nACTIVE_MEMORY")
        self.assertEqual(second["messages"][-1]["content"][0]["content"],"Synthetic")
        self.assertNotIn("tools",second)
        self.assertEqual(self.previews[-1],"confirmed")
        self.assertEqual(self.history(True)[-1]["content"],"confirmed")
        self.assertEqual(self.run_turn("what did you conclude?",answer("confirmed again")),"done")
        prompt=self.requests[-1]["messages"]
        self.assertEqual([m["role"] for m in prompt[-5:]],["user","assistant","user","assistant","user"])
        self.assertEqual(prompt[-2]["content"],"confirmed")
        self.assertNotIn("FINAL_EVIDENCE",str(prompt))
        self.assertNotIn("ACTIVE_MEMORY",str(prompt))

    def test_legacy_saved_text_after_tool_is_replayed_and_existing_prose_is_not_duplicated(self):
        blocks=[{"type":"text","text":"prose"},INFO]
        self.assertEqual(self.run_turn("once",("tool_use",blocks)),"done")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(str(self.history()).count("prose"),1)
        with self.project.transaction(write=True) as db:
            import json
            db.execute("UPDATE conversation_turns SET blocks=? WHERE job=?",(json.dumps([INFO]),self.task.id))
            db.execute("UPDATE messages SET text='saved conclusion' WHERE job=? AND role='assistant'",(self.task.id,))
        rows=self.history()
        self.assertEqual([m["role"] for m in rows],["user","assistant","user","assistant"])
        self.assertEqual(rows[-1]["content"],"saved conclusion")
        self.assertEqual(rows[-2]["content"][0]["tool_use_id"],"t1")

    def test_whitespace_before_a_tool_is_not_a_conclusion_and_final_formatting_survives(self):
        blocks=[{"type":"text","text":"  \n\t"},{"type":"text","text":"\n"},INFO]
        final="  formatted conclusion\n"
        self.assertEqual(self.run_turn("inspect",("tool_use",blocks),answer(final)),"done")
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.history(True)[-1]["content"],final)
        self.assertEqual(self.history()[-1],{"role":"assistant","content":final})

    def test_plot_preparation_does_not_commit_before_synthesis_and_runs_only_once(self):
        from workbench import csv_figure
        def before_publication():
            # Even a concurrent writer can start while the provider is replying.
            with self.project.transaction(write=True) as db:
                self.assertFalse(turns.exists(db,"vector_images") and
                                 db.execute("SELECT count(*) FROM vector_images").fetchone()[0])
        self.after_reply=before_publication
        with patch.object(csv_figure,"prepare",wraps=csv_figure.prepare) as prepared:
            status=self.run_turn("plot",("tool_use",[CSV]),answer("mean is 2"),
                files=[{"name":"a.csv","text":"x\n1\n3\n"}])
        self.assertEqual(status,"done")
        self.assertEqual(prepared.call_count,1)
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.history(True)[-1]["content"],"mean is 2")
        with self.project.transaction() as db:
            self.assertTrue(turns.exists(db,"vector_images"))
            self.assertEqual(db.execute("SELECT count(*) FROM vector_images").fetchone()[0],1)

    def test_stopped_after_first_response_never_sends_synthesis(self):
        self.after_reply=lambda:self.task.cancelled.set()
        self.assertEqual(self.run_turn("check",("tool_use",[INFO]),answer("unsafe")),"stopped")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.history(),[])

    def test_revoked_memory_is_checked_again_before_the_second_send(self):
        def context(*_):
            if self.sent:
                raise AccessDenied("memory no longer authorized")
            return "\nONE_GRANT"
        with patch("workbench.memory_policy.context",side_effect=context):
            self.assertEqual(self.run_turn("inspect",("tool_use",[INFO]),answer("unsafe")),"stopped")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.history(),[])

    def test_interrupted_synthesis_does_not_autoretry_or_commit_a_plot(self):
        status=self.run_turn("plot",("tool_use",[CSV]),OSError("stream interrupted"),
            files=[{"name":"a.csv","text":"x\n1\n3\n"}])
        self.assertEqual(status,"unknown")
        with patch("workbench.jobs.definitely_exited",return_value=True):
            self.assertTrue(self.jobs.release_exited_manager(self.task.id))
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.history(),[])
        with self.project.transaction() as db:
            self.assertFalse(turns.exists(db,"vector_images") and
                             db.execute("SELECT count(*) FROM vector_images").fetchone()[0])

    def test_new_blind_lock_on_staged_attachment_blocks_second_send(self):
        files=[{"name":"table.txt","stagedPath":"uploads/table.txt","text":"synthetic"}]
        locks=[]
        self.after_reply=lambda:locks.append("uploads/table.txt")
        with patch("workbench.hooks._list_blind_locks_readonly",return_value=locks):
            status=self.run_turn("check",("tool_use",[INFO]),answer("unsafe"),files=files)
        self.assertNotEqual(status,"done")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.history(),[])

    def test_locked_history_attachment_blocks_replay_only_in_its_own_conversation(self):
        files=[{"name":"prior.txt","stagedPath":"uploads/prior.txt","text":"OLD_CONTENT"}]
        self.assertEqual(self.run_turn("inspect OLD_CONTENT",answer("observed"),files=files),"done")
        previous=self.task.id
        with patch("workbench.hooks._list_blind_locks_readonly",return_value=["uploads/prior.txt"]):
            for text in ("continue",f"examine @turn:{previous}"):
                self.assertNotEqual(self.run_turn(text,answer("unsafe")),"done")
                self.assertEqual(len(self.sent),1)
            self.chat=self.jobs.new_chat(self.lease,SOL)
            with self.project.transaction(write=True) as db:
                turns.save(db,self.chat,SOL.id,self.options)
            self.assertEqual(self.run_turn("unrelated",answer("safe")),"done")
            self.assertEqual(len(self.sent),2)
            self.assertNotIn("OLD_CONTENT",str(self.requests[-1]))

    def test_only_explicit_user_drafts_can_request_turn_expansion(self):
        mention="@turn:"+"a"*32
        with patch("workbench.compaction.history",side_effect=lambda *a,**kw:[]) as history, \
             patch("workbench.turn_decisions.consume"):
            for fields,expected in (({"draft":mention},mention),({"draft":"read"},"read"),
                                    ({"draft":mention,"relay":True},""),
                                    ({"draft":mention,"decision":{"kind":"answer"}},"")):
                self.assertEqual(self.run_turn("attachment "+mention,answer("ok"),**fields),"done")
                self.assertEqual(history.call_args.args[3],expected)
            with patch.object(self.jobs,"_answer",return_value="ok"):
                for draft,expected in ((None,""),("active "+mention,"active "+mention)):
                    task=self.jobs.enqueue(self.lease,self.chat,self.catalogue,"embedded "+mention,user_draft=draft)
                    self.assertEqual(self.jobs.run(task),"done")
                    self.assertEqual(history.call_args.args[3],expected)

    def test_compacted_sources_recheck_locks_once_without_reopening_old_files(self):
        from workbench import compaction, jobs
        files=[{"name":f"{i}.txt","stagedPath":f"uploads/{i}.txt","text":"synthetic"} for i in range(5)]
        self.assertEqual(self.run_turn("inspect",answer("summary "+"abc "*4000),files=files),"done")
        previous=self.task.id
        with self.project.transaction(write=True) as db:
            compaction.save(db,self.lease,self.chat)
        # Rule discovery also consults the blind locks. Count only staged-file checks.
        check_staged = jobs._check_staged
        reads = []
        def check_files(*args):
            with patch("workbench.hooks._list_blind_locks_readonly",return_value=[]) as locks:
                check_staged(*args)
                reads.extend(locks.call_args_list)

        with patch.object(jobs,"_check_staged",side_effect=check_files):
            self.assertEqual(self.run_turn("continue",answer("safe")),"done")
            self.assertEqual(reads,[call(self.project.path,strict=True)])
        with patch("workbench.hooks._list_blind_locks_readonly",return_value=["UPLOADS/3.txt"]):
            self.assertNotEqual(self.run_turn(f"@turn:{previous}",answer("unsafe")),"done")
            self.assertEqual(len(self.sent),2)

    def test_mismatched_expanded_context_fails_before_first_dispatch(self):
        status=self.run_turn("short",answer("unsafe"),expandedContext="edited",expandedContextSha256="f"*64)
        self.assertNotEqual(status,"done")
        self.assertEqual(self.sent,[])

    def test_synthesis_cannot_chain_another_tool(self):
        status=self.run_turn("check",("tool_use",[INFO]),("tool_use",[CSV]))
        self.assertEqual(status,"failed")
        self.assertEqual(len(self.sent),2)
        self.assertEqual(self.history(),[])
