from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import unittest
import test_p0_relay_crash as recovery
from test_p0_relay_crash import library, sql
import local_relay
import local_turns
from workbench.jobs import Jobs
from workbench.research_turn import Reply


class FirstContinuation(unittest.TestCase):
    setUp = recovery.RelayRecovery.setUp

    def test_manual_clicks_share_original_job(self):
        lib = library(self.root)
        clean = local_turns.handoff_clean_chat(lib,self.pid,self.chat,"c"*32,job=self.job)
        chat = clean["id"]
        with patch.object(Jobs, "_request", return_value=Reply(final=[{"type":"text","text":"Continued once."}])):
            with ThreadPoolExecutor(2) as pool:
                list(pool.map(lambda _: local_relay.continue_first(lib,self.pid,chat),range(2)))
            record=local_relay.continue_first(lib,self.pid,chat)
        jobs=sql(self.work,"SELECT id,status FROM jobs WHERE chat=?",(chat,))
        self.assertEqual(jobs,[(record["continuationJobId"],"done")])
        self.assertEqual(record["reason"],"done")

    def test_old_manual_send_is_reopened_even_when_status_is_unknown(self):
        lib=library(self.root)
        chat=local_turns.handoff_clean_chat(lib,self.pid,self.chat,"e"*32,job=self.job)
        import json
        chat["bootstrapPrompt"]="Continue the documented calibration."
        with lib.selected(self.pid) as (project,lease,_), project.transaction(write=True) as db:
            db.execute("UPDATE clean_handoffs SET result=? WHERE chat=?",(json.dumps(chat),chat["id"]))
        version=lib.models(self.pid,chat["id"])["version"]
        with patch.object(Jobs,"_request",return_value=Reply(final=[{"type":"text","text":"Legacy result"}])):
            lib.send_turn(self.pid,chat["id"],version,recovery.TARGET_MODEL,"d"*32,chat["bootstrapPrompt"],
                              {"effort":"low","mode":"research"},[])
        job=sql(self.work,"SELECT id FROM jobs WHERE chat=?",(chat["id"],))[0][0]
        for status,want in (("done","accepted"),("sent","accepted"),("unknown","effect_unknown")):
            with lib.selected(self.pid) as (project,lease,_), project.transaction(write=True) as db:
                db.execute("UPDATE jobs SET status=? WHERE id=?",(status,job))
            with patch.object(local_relay,"drain",side_effect=AssertionError("old send must not dispatch")):
                out=local_relay.continue_first(lib,self.pid,chat["id"])
            self.assertEqual((out["continuationJobId"],out["continuationStatus"]),(job,want))
        self.assertEqual(sql(self.work,"SELECT count(*) FROM jobs WHERE chat=?",(chat["id"],)),[(1,)])

    def test_refresh_releases_sql_snapshot_before_reading_the_plan(self):
        import sqlite3
        from contextlib import closing
        lib=library(self.root)
        def read_plan(root, chat):
            # A job must be able to commit while the UI waits for its workspace files.
            with closing(sqlite3.connect(root/".sciauto"/"project.sqlite3",timeout=.25)) as writer:
                writer.execute("UPDATE chats SET model=model WHERE id=?", (chat,))
                writer.commit()
            return None

        with patch("workbench.harness_chat.pending_plan_card",side_effect=read_plan):
            result=lib.conversation(self.pid,self.chat)
        self.assertEqual(result["id"],self.chat)
