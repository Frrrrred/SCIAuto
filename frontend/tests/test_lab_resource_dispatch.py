"""Isolated contracts for lab dispatch. Stores, jobs and file access stay in memory."""
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import local_lab_rpc as rpc


class LabResourceDispatch(unittest.TestCase):
    def setUp(self):
        self.lib, self.project, self.jobs = MagicMock(), MagicMock(), Mock()
        self.lib._home_target_key.return_value = "resolved"
        self.lease = SimpleNamespace(sid="actor", generation=4)
        self.workspace = self.project.path
        self.selected = (self.project, self.lease, self.jobs)
        for scope in (self.lib.selected, self.lib.lane_reader):
            scope.return_value.__enter__.return_value = self.selected
        self.db = self.project.transaction.return_value.__enter__.return_value
        self.comments = self.fake("workbench.checkpoints.ReviewCommentStore")
        self.checkpoints = self.fake("workbench.checkpoints.CheckpointManager")
        self.fabric = self.fake("workbench.memory_fabric.MemoryFabric")
        self.listing = self.fake("local_lab_rpc._fabric_proposal_listing", ({"proposed": [1], "stale": []}, []))
        self.quota = self.fake("local_lab_rpc.quota_payload", {"ok": True})

    def fake(self, target, result=None):
        mock = self.enterContext(patch(target))
        if result is not None:
            mock.return_value = result
        return mock

    def dispatch(self, op, **args):
        return rpc.handle_r12_resource(self.lib, "given", op, args)

    def test_quota_and_rail_bypass_selection_unknown_does_not(self):
        self.assertEqual(self.dispatch("r12-quota-ledger"), {"ok": True})
        self.lib._home_target_key.assert_not_called()
        snapshot = self.fake("local_lab_rpc.build_rail_snapshot_fast")
        update = self.fake("workbench.session_plan.handle_context_rail_op")
        self.dispatch("r14-context-rail", action=" ", chat=" a ")
        snapshot.assert_called_once_with(self.lib, "resolved", "a", {"action": " ", "chat": " a "})
        self.dispatch("r14-context-rail", action="edit")
        update.assert_called_once_with(self.lib, "resolved", {"action": "edit"})
        self.lib.selected.assert_not_called()
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.dispatch("unknown")
        self.lib.selected.assert_called_once_with("resolved")
        self.lib.selected.return_value.__exit__.assert_called_once()

    def test_write_denied_before_file_or_memory_changes(self):
        editor = self.fake("local_file_changes.Editor")
        self.project.check.side_effect = PermissionError()
        for operation, args in [("r12-hunk-apply", {"event": "event"}),
                                ("r12-memory-proposal", {"action": "propose"}),
                                ("r12-memory-proposal", {"action": "approve", "proposalId": "p"})]:
            with self.subTest(operation=operation), self.assertRaises(PermissionError):
                self.dispatch(operation, **args)
            self.project.check.assert_called_once_with(self.lease, "write")
            self.project.check.reset_mock()
        self.fabric.assert_not_called()
        self.checkpoints.assert_not_called()
        editor.assert_not_called()

    def test_memory_proposal_provenance_and_revision(self):
        store = self.fabric.return_value
        store.propose_memory.return_value = {"review_state": "proposed"}
        original = {"codeLine": 12}
        data = self.dispatch("r12-memory-proposal", action="propose", provenance=original, chat="chat")
        self.assertEqual(data["proposal"]["status"], "pending")
        self.assertEqual(original, {"codeLine": 12})
        self.assertEqual(store.propose_memory.call_args.kwargs["provenance"], {"file_line": 12})
        self.assertEqual(store.propose_memory.call_args.kwargs["origin_actor"], "actor")
        store.decide_proposal.return_value = {"review_state": "edited"}
        self.assertEqual(self.dispatch("r12-memory-proposal", action="edit", proposalId="p",
                                      expectedRevision=2, revalidateStale=1)["status"], "edited")
        decision = store.decide_proposal.call_args.kwargs
        self.assertEqual((decision["expected_revision"], decision["reviewer"], decision["revalidate_stale"]),
                         (2, "actor", False))
        self.assertEqual(self.dispatch("r12-memory-proposal"), {"proposed": [1], "stale": []})

    def test_comments_chat_and_permissions(self):
        for params in ({}, {"chat": "chat", "action": "unknown"}):
            with self.assertRaises(ValueError):
                self.dispatch("r12-comment-manage", **params)
        self.project.transaction.assert_not_called()
        store = self.comments.return_value
        for action in ("list", "add", "resolve", "reopen", "bundle"):
            self.dispatch("r12-comment-manage", chat="chat", action=action, commentId="id")
            self.project.transaction.assert_called_with(write=action != "list")
            self.project.authorize.assert_called_with(self.db, self.lease, "read" if action == "list" else "write")
            self.jobs._chat.assert_called_with(self.db, self.lease, "chat")
        self.assertEqual(store.add_comment.call_args.kwargs["anchor"], {"binding": "user-supplied"})
        self.assertEqual([c.kwargs["status"] for c in store.set_status.call_args_list], ["resolved", "open"])
        self.project.authorize.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            self.dispatch("r12-comment-manage", action="add", chat="chat")
        store.add_comment.assert_called_once()

    def test_rewind_uses_project_slot_and_explicit_apply_only(self):
        create, listing, rewind = Mock(), Mock(), Mock()
        module = SimpleNamespace(create=create, listing=listing, rewind=rewind)
        self.enterContext(patch.dict("sys.modules", {"local_rewind": module}))
        with self.assertRaises(ValueError):
            self.dispatch("r12-rewind-list")
        self.dispatch("r12-rewind-list", chat="chat")
        listing.assert_called_once_with(*self.selected, "chat", summary_only=False)
        self.dispatch("r12-rewind-checkpoint", chat="chat", label="manual")
        create.assert_called_once_with(*self.selected, "chat", "manual")
        for op, apply in (("preview", False), ("apply", True)):
            self.dispatch("r12-rewind-" + op, chat="chat", checkpointId="one", confirmation="ticket")
            rewind.assert_called_with(*self.selected, "chat", "one", "full_atomic", apply=apply,
                                      secret=self.lib.member_key, confirmation="ticket", reason="",
                                      slot=self.lib.notebooks.slot.return_value)
            self.lib.notebooks.slot.assert_called_with("resolved")

    def test_rewind_projects_new_checkpoint_and_dispatches_summary_reads(self):
        cp = dict(id="cp", chatId="chat", turnId="turn", label="trial", fileCount=1, createdAt="today",
                  fileManifest={"draft":"sha"}, notebooks={"state":"private"}, harnessState={"scope":"private"})
        fork = dict(id="fork", createdAt="today", fileCount=1, abandonedChat="old", mode="chat_only",
                    targetCheckpointId="cp", reason="undo", figures={"figure":"version"}, turns=["t1","t2"])
        module = SimpleNamespace(create=Mock(return_value=dict(checkpoint=cp)),
                                 listing=Mock(return_value=dict(checkpoints=[cp], forks=[fork])))
        self.enterContext(patch.dict("sys.modules", {"local_rewind":module}))
        args = dict(chat="chat", summaryOnly=True)
        posted = self.dispatch("r12-rewind-checkpoint", **args)["checkpoint"]
        self.dispatch("r12-rewind-list", **args)
        module.listing.assert_called_once_with(*self.selected, "chat", summary_only=True)
        self.assertEqual(posted, {k:cp[k] for k in ("id","chatId","turnId","label","fileCount","createdAt")})
        full = self.dispatch("r12-rewind-list", chat="chat")
        module.listing.assert_called_with(*self.selected, "chat", summary_only=False)
        self.assertEqual(full["checkpoints"][0]["fileManifest"], {"draft":"sha"})
        self.assertEqual(full["forks"][0]["turns"], ["t1","t2"])

    def test_rewind_invalid_options_must_not_trigger_a_write(self):
        module = SimpleNamespace(create=Mock(), rewind=Mock())
        self.enterContext(patch.dict("sys.modules", {"local_rewind":module}))
        for opts in [dict(chat=True), dict(chat=" "), dict(chat="c",summaryOnly="false")]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.dispatch("r12-rewind-checkpoint", **opts)
        for opts in [dict(checkpointId=False), dict(checkpointId="cp",mode=False),
                     dict(checkpointId="cp",mode=""), dict(checkpointId="cp",mode=None)]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.dispatch("r12-rewind-apply",chat="c",**opts)
        module.create.assert_not_called()
        module.rewind.assert_not_called()

    def test_lane_access_revision_cache_and_control(self):
        self.fake("local_tool_permissions.permissions.session_run_ids", {"owned", ""})
        self.fake("workbench.parallel_subagents.lane_revision", "r")
        self.fake("workbench.subagent_profiles.load_profiles", {})
        rows = [{"childId": "a", "status": "completed"}, {"childId": "b", "status": "queued"}]
        lanes = {"jobId": "owned", "lanes": rows}
        snapshot = self.fake("workbench.parallel_subagents.get_swimlane_snapshot", lanes)
        latest = self.fake("workbench.parallel_subagents.latest_lane_snapshot", lanes)
        matrix = self.fake("workbench.parallel_subagents.build_consensus_matrix", {"ok": 1})
        stop = self.fake("workbench.parallel_subagents.stop_subagent")
        steer = self.fake("workbench.parallel_subagents.steer_subagent")
        op = "r12-subagent-control"
        data = self.dispatch(op, chat="chat")
        latest.assert_called_once_with(self.workspace, {"owned"})
        matrix.assert_called_once_with([rows[0]])
        self.lib.lane_reader.assert_called_once_with("resolved")
        self.project.authorize.assert_called_with(self.db, self.lease, "read")
        cached = self.dispatch(op, chat="chat", afterRevision=data["revision"])
        self.assertEqual(cached, {"unchanged": True, "revision": data["revision"]})
        latest.assert_called_once()
        self.assertEqual(self.dispatch(op, action="matrix", chat="chat"), {"ok": 1})
        self.lib.selected.assert_not_called()
        with self.assertRaises(ValueError):
            self.dispatch(op, chat="chat", jobId="foreign", action="stop", target="b")
        snapshot.assert_not_called()
        with self.assertRaises(ValueError):
            self.dispatch(op, chat="chat", jobId="owned", action="stop", target="a")
        stop.assert_not_called()
        self.dispatch(op, chat="chat", jobId="owned", action="stop", target="b")
        self.project.authorize.assert_called_with(self.db, self.lease, "write")
        self.lib.selected.assert_called_with("resolved")
        stop.assert_called_once_with("owned", target="b", require_active=True)
        self.dispatch(op, chat="chat", jobId="owned", action="steer", target="b", instruction="check")
        steer.assert_called_once_with("owned", target="b", instruction="check", require_active=True)

    def test_lane_revision_is_scoped_to_the_requested_job_and_chat(self):
        self.fake("local_tool_permissions.permissions.session_run_ids", {"a", "b"})
        self.fake("workbench.parallel_subagents.lane_revision", "r")
        self.fake("workbench.subagent_profiles.load_profiles", {})
        snapshot = self.fake("workbench.parallel_subagents.get_swimlane_snapshot")
        snapshot.side_effect = lambda job, ws: {"jobId": job, "lanes": []}
        op = "r12-subagent-control"
        version = self.dispatch(op, chat="first", jobId="a")["revision"]
        for job, chat in (("b", "first"), ("a", "second")):
            with self.subTest(job=job, chat=chat):
                data = self.dispatch(op, chat=chat, jobId=job, afterRevision=version)
                self.assertEqual(data["swimlanes"]["jobId"], job)
                self.assertNotEqual(data["revision"], version)
        with self.assertRaisesRegex(ValueError, "不属于"):
            self.dispatch(op, chat="first", jobId="foreign", afterRevision=version)
        self.assertEqual(snapshot.call_count, 3)
        self.assertTrue(self.dispatch(op, chat="first", jobId="a", afterRevision=version)["unchanged"])
        self.assertEqual(snapshot.call_count, 3)

    def test_rules_and_context_are_scoped_by_actor_and_generation(self):
        self.fake("workbench.instruction_layers.inspect_rules", {"resolved": True})
        self.fake("workbench.turns.exists", True)
        self.db.execute.return_value.fetchone.return_value = ('["one"]',)
        self.assertEqual(self.dispatch("r12-rules-inspect", chat="chat")["sentHits"], ["one"])
        self.assertEqual(self.db.execute.call_args.args[1], ("chat", "actor", 4))
        self.project.check.assert_called_with(self.lease)
        estimate = self.fake("workbench.toolpack_router.compute_context_anatomy", {})
        self.fake("workbench.turns.history", ["db"])
        self.fake("local_host_skills.catalog", {"items": []})
        compact = self.fake("workbench.compaction.build_scientific_compaction_state")
        msg = {"role": "user", "content": "input"}
        data = self.dispatch("r12-context-anatomy", messages=[dict(msg, private=True), "ignore"])
        compact.assert_called_with([msg], max_kept_images=4)
        self.assertEqual(data["anatomy"]["source"], "client-estimate")
        self.db.execute.return_value.fetchone.side_effect = [('{"job":"first","model":"m"}',), ("latest",), (1,)]
        result = self.dispatch("r12-context-anatomy", chat="chat", model="m", imageCount="invalid")
        estimate.assert_called_once()
        self.lib.instructions.assert_called_once()
        self.assertTrue(result["anatomy"]["stale"])
        compact.assert_called_with(["db"], max_kept_images=4)

    def test_supervision_requires_read_before_accessing_stores(self):
        self.fake("workbench.provenance.ProvenanceLedger")
        self.comments.return_value.list_comments.return_value = ["open"]
        self.project.authorize.side_effect = PermissionError()
        with self.assertRaises(PermissionError):
            self.dispatch("r12-supervision-state", chat="c")
        self.comments.assert_not_called()
        self.checkpoints.assert_not_called()
        self.project.authorize.side_effect = None
        data = self.dispatch("r12-supervision-state", chat="c")
        self.project.authorize.assert_called_with(self.db, self.lease, "read")
        self.assertEqual((data["openCommentsCount"], data["pendingMemoryProposals"]), (1, 1))
        self.checkpoints.return_value.list_checkpoints.assert_called_once_with("c")

    def test_diff_receipts_and_stale_write_guards(self):
        editor = self.fake("local_file_changes.Editor")
        ed = editor.return_value
        row = {"path": "note.md", "oldsha": "old", "newsha": "new", "status": "pending", "filekey": "file"}
        ed.required.return_value = row
        db = ed.transaction.return_value.__enter__.return_value
        db.execute.return_value.fetchone.return_value = ('["yes"]',)
        self.fake("local_file_changes.snapshot").side_effect = lambda _, key: key.encode()
        self.fake("local_review_anchors.source_row", (None, b"proposal", None))
        self.fake("local_review_anchors.turns.exists", True)
        page = self.fake("workbench.file_diff.review_page", {"hunks": [{"id": "yes"}, {"id": "no"}], "count": 2})
        self.fake("workbench.file_diff.semantic_diff", {"ok": 1})
        info = self.dispatch("r12-hunk-diff", event="event", page=0, chat="c")
        editor.assert_called_with(self.selected, self.lib.member_key, "c")
        page.assert_called_once_with(b"before", b"proposal", 0, 0, 0)
        self.assertEqual([row["accepted"] for row in info["hunks"]], [True, False])
        writable = self.fake("local_file_changes.writable")
        write = self.fake("local_file_changes.write_checked")
        done = self.fake("local_file_changes.completed")
        self.fake("workbench.file_diff.apply_review_ranges", ["yes"])
        apply = self.fake("workbench.file_diff.apply_hunks", b"merged")
        self.checkpoints.return_value.create_checkpoint.return_value = {"id": "cp"}
        args = dict(event="event", baseSha="old", proposedSha="new", excludedRanges=[])
        for changed in ({"baseSha": "wrong"}, {"proposedSha": "wrong"}):
            with self.assertRaises(ValueError):
                self.dispatch("r12-hunk-apply", **{**args, **changed})
        self.checkpoints.return_value.create_checkpoint.assert_not_called()
        writable.assert_not_called()
        writable.return_value.__enter__.return_value = ("fd", b"before")
        pending = self.dispatch("r12-hunk-apply", **args)
        self.assertEqual((pending["status"], pending["remainingHunks"]), ("pending", 2))
        done.assert_not_called()
        apply.assert_called_with(b"before", b"after", ["yes"])
        write.assert_called_once_with("fd", b"before", b"merged")
        writable.return_value.__enter__.return_value = ("fd", b"merged")
        complete = self.dispatch("r12-hunk-apply", finishReview=True, **args)
        self.assertEqual(complete, {"event": "event", "status": "done", "checkpointId": "cp", "remainingHunks": 0})
        done.assert_called_once_with(db, "event", ed.table)
        write.assert_called_once()
        ed.transaction.assert_called_with(write=True)
