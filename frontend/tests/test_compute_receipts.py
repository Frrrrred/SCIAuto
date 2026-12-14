"""Offline desktop jobs. Only the transport and scheduler are replaced."""
import sqlite3
from unittest import TestCase
from unittest.mock import patch

import local_ssh_transport
from frontend.tests import test_w11_slurm as fixtures
from workbench.project import Busy


class ComputeReceipts(TestCase):
    def setUp(self):
        self.f = fixtures.SlurmFlow()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.project = self.f.project["id"]
        self.lib = self.f.lib

    def call(self, op, **fields):
        args = dict(alias="fixture", version=self.f.version, chat=self.f.session,
                    slurmOp=op, node=self.f.scheduler.node, partition=self.f.scheduler.partition)
        return self.lib.lab_resources(self.project, "r15-slurm-action", args | fields)

    def test_history_is_local_and_never_a_live_queue_or_cancellation_proof(self):
        self.assertEqual(self.call("queue")["jobs"], [])
        self.call("submit")
        self.call("status", job="721")
        with patch.object(local_ssh_transport, "project_request", side_effect=AssertionError("network")):
            history = self.call("queue")
            self.assertEqual(history["source"], "session-history")
            self.assertFalse(history["schedulerVerified"])
            job, = history["jobs"]
            self.assertEqual((job["jobId"], job["state"]), ("721", "RUNNING"))
            self.assertGreater(job["observedAt"], 0)
            self.assertEqual(self.call("queue", chat=self.f.other)["jobs"], [])
            with self.assertRaises(Busy):
                self.call("queue", version="0"*32)
            with self.assertRaises(ValueError):
                self.call("queue", chat="f"*32)
        self.call("cancel", job="721")
        self.assertEqual(self.call("queue")["jobs"][0]["state"], "cancel-requested")
        self.assertEqual([a[0] for a in self.f.scheduler.effects], ["submit","cancel"])

    def test_unverified_receipt_is_not_a_fresh_running_job(self):
        self.call("submit")
        self.call("status", job="721")
        with patch.object(local_ssh_transport, "project_request", return_value=dict(
                state="RUNNING", schedulerVerified=False, sessionOwned=True, jobId="721")):
            self.assertFalse(self.call("status", job="721")["schedulerVerified"])
        self.assertEqual(self.call("queue")["jobs"][0]["state"], "unknown")

    def test_query_does_not_hold_writer_locks_during_transport(self):
        with self.lib.profile_scope(None) as (profile, _), self.lib.remote_source(self.project) as (project, _):
            files = [p.path / ".sciauto" / "project.sqlite3" for p in (profile, project)]
        transport = local_ssh_transport.project_request
        checked = []
        def observe(*args):
            for path in files:
                db = sqlite3.connect(path.as_uri()+"?mode=rw", uri=True, timeout=0)
                try:
                    db.execute("BEGIN IMMEDIATE")
                    db.rollback()
                    checked.append(path)
                finally:
                    db.close()
            return transport(*args)
        with patch.object(local_ssh_transport, "project_request", observe):
            self.assertTrue(self.call("preflight")["schedulerVerified"])
            self.assertEqual(self.call("status")["state"], "not-submitted")
        self.assertEqual(checked, files * 2)

    def test_a_replaced_host_invalidates_the_pending_read(self):
        def replace(*args):
            self.lib.put_ssh(self.f.version,dict(alias="fixture", hostName="other.invalid", user="other", port=22, note=""))
            return dict(state="not-submitted", schedulerVerified=False)
        with patch.object(local_ssh_transport, "project_request", replace), self.assertRaises(Busy):
            self.call("status")

    def test_mismatched_receipts_are_rejected_before_registration(self):
        self.call("submit")
        for op in ("status", "cancel"):
            with self.subTest(op=op), patch.object(local_ssh_transport,"project_request",
                    return_value=dict(jobId="722", state="RUNNING", sessionOwned=True, schedulerVerified=True)):
                with self.assertRaisesRegex(ValueError,"作业号"):
                    self.call(op,job="721")
        self.assertEqual([j["jobId"] for j in self.call("queue")["jobs"]], ["721"])

    def test_malformed_job_and_non_object_options_stop_before_transport(self):
        with patch.object(local_ssh_transport, "project_request", side_effect=AssertionError("transport")):
            for op, payload in [("status",{"job":"all"}),("status",{"job":False}),
                                ("submit",{"extra":"wrong"}), ("submit",{"extra":{"scrpit":"misspelled"}}),
                                ("preflight",{"extra":{"allowMixed":"false"}})]:
                with self.subTest(payload=payload), self.assertRaises(ValueError):
                    self.call(op, **payload)

    def test_malformed_tool_arguments_must_never_turn_into_an_empty_call(self):
        with patch("local_mcp.invoke_tool",side_effect=AssertionError("invoked")):
            with self.assertRaises(ValueError):
                self.lib.lab_resources(self.project,"r15-mcp-call",dict(name="demo", version="1"*32, tool="read", arguments=[]))

    def test_old_read_cannot_publish_after_a_later_request(self):
        original = local_ssh_transport.project_request
        def later(*args):
            with patch.object(local_ssh_transport, "project_request", original):
                self.assertTrue(self.call("preflight")["schedulerVerified"])
            return dict(state="not-submitted",schedulerVerified=False)
        with patch.object(local_ssh_transport, "project_request",later), self.assertRaises(Busy):
            self.call("status")
        self.assertTrue(self.f.agent(action="preflight",target_node="compute17",partition="science")["schedulerVerified"])

    def test_changed_submission_must_not_be_reported_as_a_successful_retry(self):
        extra = dict(script="echo first",gpus=1,cpus=2)
        receipt = self.call("submit",extra=extra)
        self.assertEqual(self.call("submit",extra=dict(extra,mem="512M"))["jobId"],receipt["jobId"])
        for changed in [dict(extra,script="echo different"),dict(extra,cpus=1),{},dict(extra,script=None)]:
            with self.subTest(changed=changed),self.assertRaises(ValueError):
                self.call("submit",extra=changed)
        self.assertEqual([x[0] for x in self.f.scheduler.effects],["submit"])

    def test_invalid_preflight_and_unowned_status_do_not_publish_job_evidence(self):
        mismatches = [dict(node="compute19",partition="science",state="IDLE",queueEmpty=True),
                      dict(node="compute17",partition="science",state="MIXED",queueEmpty=False)]
        for proof in mismatches:
            with patch.object(local_ssh_transport,"project_request",return_value=dict(
                    schedulerVerified=True,directory="work",idleCheck=proof)), self.assertRaises(ValueError):
                self.call("preflight")
        with patch.object(local_ssh_transport,"project_request",return_value=dict(
                schedulerVerified=True,state="RUNNING",jobId="722",sessionOwned=False)):
            self.assertFalse(self.call("status",job="722")["sessionOwned"])
        self.assertEqual(self.call("queue")["jobs"],[])

    def test_dispatch_uses_current_project_tool_and_exact_argument_object(self):
        with patch("local_mcp.invoke_tool", return_value={"output":"ok"}) as invoke:
            result=self.lib.lab_resources(self.project,"r15-mcp-call",dict(
                name="demo",version="a"*32,tool="summary",arguments={"rows":0}))
            self.assertEqual(invoke.call_args.args[2:5],({"name":"demo","version":"a"*32},"summary",{"rows":0}))
            self.assertEqual(result["result"],{"output":"ok"})
        with patch("local_mcp.probe",return_value={"tools":["count"]}) as probe:
            self.assertEqual(self.lib.lab_resources(self.project,"r15-mcp-tools",{"name":"demo"}),{"tools":["count"]})
            self.assertTrue(probe.call_args.kwargs["include_schemas"])
        with self.assertRaises(ValueError):
            self.lib.lab_resources(self.project,"r15-unavailable",{})

    def test_superseded_operation_stops_before_a_side_effect(self):
        import local_remote_project as remote
        original = remote.scoped_request
        def supersede(*args):
            with patch.object(remote, "scoped_request", original):
                self.call("preflight")
            return original(*args)
        with patch.object(remote, "scoped_request", supersede), self.assertRaises(Busy):
            self.call("submit")
        self.assertEqual(self.f.scheduler.effects, [])
        self.call("submit")
        with patch.object(remote, "scoped_request", supersede), self.assertRaises(Busy):
            self.call("cancel",job="721")
        self.assertEqual([a[0] for a in self.f.scheduler.effects],["submit"])

    def test_redelivery_cannot_replace_a_newer_observation(self):
        for action,fields in [("submit",{}),("cancel",{"job":"721"})]:
            self.call(action,**fields)
            status=self.call("status",job="721")
            before=self.call("queue")["jobs"]
            self.assertEqual(before[0]["state"],status["state"])
            self.call(action,**fields)
            self.assertEqual(self.call("queue")["jobs"],before)
        self.assertEqual([a[0] for a in self.f.scheduler.effects],["submit","cancel"])

    def test_a_lost_first_receipt_can_still_be_registered_on_replay(self):
        transport = local_ssh_transport.project_request
        def lose(*args):
            transport(*args)
            raise ValueError("lost")
        with patch.object(local_ssh_transport, "project_request",lose), self.assertRaisesRegex(ValueError,"lost"):
            self.call("submit")
        self.assertEqual(self.call("queue")["jobs"],[])
        self.assertEqual(self.call("submit")["jobId"],"721")
        self.assertEqual(self.call("queue")["jobs"][0]["jobId"],"721")
        self.assertEqual(len(self.f.scheduler.effects),1)
