"""A temporary local peer and isolated profiles, with no real transport."""
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_remote_blocks as fixture
import local_remote_blocks as blocks
import local_ssh
from local_backend import Library
from workbench.project import Busy


class UploadIdentity(TestCase):
    def setUp(self):
        self.c = fixture.BlockSync()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        self.fields = dict(alias="lab", hostName="fixture.invalid", user="research", port=22, note="")
        (self.c.src / "source.txt").write_bytes(b"kept")

    def edit(self, **change):
        self.fields.update(change)
        self.c.version = self.c.lib.put_ssh(self.c.version, self.fields)["version"]

    def history(self):
        return self.c.call("copy-history")["items"]

    def plan_rows(self, intent):
        with self.c.lib.profile_scope(None) as (profile, _), profile.transaction() as db:
            return db.execute("SELECT count(*) FROM remote_upload_plan WHERE intent=?", (intent,)).fetchone()[0]

    def test_note_refresh_preserves_upload_after_restart_but_rejects_stale_edits(self):
        first = self.c.call()
        old = self.c.version
        self.edit(note="maintenance")
        self.assertNotEqual(old, self.c.version)
        with self.assertRaises(Busy):
            self.c.lib.put_ssh(old, self.fields | {"note": "conflict"})
        self.edit(note="new note")
        self.c.lib = Library(self.c.base / "client", [])
        final = self.c.finish()
        self.assertEqual(final["remoteId"], first["remoteId"])
        self.assertEqual(final["sentBytes"], 4)
        self.assertEqual(self.c.sent, ["block-plan", "block-put", "block-finish"])

    def test_credentials_changed_twice_cannot_resurrect_private_upload_or_clear_other_items(self):
        prior = self.c.finish(n=2)
        first = self.c.call()
        intent = first["remoteId"]
        self.edit(identityName="new-key")
        self.fields.pop("identityName")
        self.edit()
        invalid, finished = self.history()
        self.assertTrue(invalid["invalidated"])
        self.assertFalse(invalid["pending"])
        self.assertEqual(finished["remoteId"], prior["remoteId"])
        self.assertFalse(finished.get("invalidated"))
        self.assertEqual(self.plan_rows(intent), 0)
        self.c.sent.clear()
        for op in ("migrate", "list-artifacts"):
            with self.assertRaisesRegex(Busy, "已终止"):
                self.c.call(op)
        with self.assertRaisesRegex(Busy, "已终止"):
            self.c.lib.ssh_project("lab", self.c.version, self.c.project["id"], "migrate",
                                   "", {"snapshot": f"{1:032x}"})
        self.assertFalse(self.c.sent)
        self.assertNotEqual(self.c.finish(n=3)["remoteId"], intent)

    def test_deleting_and_recreating_the_same_alias_retires_only_its_upload(self):
        first = self.c.call()
        self.assertGreater(self.plan_rows(first["remoteId"]), 0)
        self.c.lib.drop_ssh("lab", self.c.version)
        self.c.version = self.c.lib.put_ssh(None, self.fields)["version"]
        self.assertTrue(self.history()[0]["invalidated"])
        self.assertEqual(self.plan_rows(first["remoteId"]), 0)
        with self.assertRaisesRegex(Busy, "已终止"):
            self.c.call()
        self.assertEqual(self.c.sent, ["block-plan"])

    def test_snapshot_cannot_be_replayed_on_another_host_even_without_an_expected_id(self):
        first = self.c.call()
        self.edit(hostName="other.invalid")
        for target in ({"expectedRemoteId":first["remoteId"]}, {}):
            with self.assertRaises((Busy, FileNotFoundError)):
                self.c.call(**target)
        self.assertFalse(self.history())
        self.assertEqual(self.c.sent, ["block-plan"])
        self.edit(hostName="fixture.invalid")
        self.assertTrue(self.history()[0]["invalidated"])

    def test_expected_id_is_checked_before_any_bytes_are_sent(self):
        first = self.c.call()
        with self.assertRaises(Busy):
            self.c.call(expectedRemoteId="f"*32)
        self.assertEqual(self.c.sent, ["block-plan"])
        self.assertTrue(self.c.call(expectedRemoteId=first["remoteId"])["pending"])

    def test_in_flight_note_edit_allows_ack_but_not_a_change_to_execution_identity(self):
        self.c.call()
        def edit_at_ack(row, password, request):
            reply = self.c.dispatch(row, password, request)
            self.edit(note="a")
            return reply
        with patch.object(fixture.transport, "project_request", edit_at_ack):
            self.assertEqual(self.c.call()["doneBytes"], 4)
        self.c.finish()
        (self.c.src / "source.txt").write_bytes(b"more")
        self.c.call(n=2)
        def replace_at_ack(row, password, request):
            reply = self.c.dispatch(row, password, request)
            self.edit(identityName="changed")
            return reply
        with patch.object(fixture.transport, "project_request", replace_at_ack), self.assertRaises(Busy):
            self.c.call(n=2)
        self.assertTrue(self.history()[0]["invalidated"])

    def test_host_scope_mismatch_never_destroys_another_alias_upload(self):
        self.c.call()
        other = self.c.lib.put_ssh(None, self.fields | {"alias": "second"})
        with self.assertRaises(Busy):
            self.c.lib.ssh_project("second", other["version"], self.c.project["id"], "migrate",
                                   "", {"snapshot": f"{1:032x}", "chunked": True})
        self.assertTrue(self.history()[0]["pending"])
        with self.assertRaises(Busy):
            self.c.lib.ssh_project("second", other["version"], self.c.project["id"], "migrate",
                                   "", {"snapshot": f"{1:032x}"})
        self.assertEqual(self.c.sent, ["block-plan"])
        self.assertEqual(self.c.finish()["sentBytes"], 4)

    def test_first_request_lost_or_changed_before_ack_never_becomes_a_finished_copy(self):
        with patch.object(fixture.transport, "project_request", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            self.c.call()
        self.assertTrue(self.history()[0]["pending"])
        self.edit(note="recovered")
        self.assertEqual(self.c.finish()["sentBytes"], 4)
        def changed(row, password, request):
            reply = self.c.dispatch(row, password, request)
            self.edit(identityName="new-key")
            return reply
        with patch.object(fixture.transport, "project_request", changed), self.assertRaises(Busy):
            self.c.call(n=2)
        self.assertTrue(self.history()[0]["invalidated"])
        with self.assertRaisesRegex(Busy, "已终止"):
            self.c.call(n=2)

    def legacy_upload(self):
        intent = self.c.call()["remoteId"]
        with self.c.lib.profile_scope(None) as (profile, _), profile.transaction(write=True) as db:
            state = blocks.load(db, intent, "")
            state.pop("hostEpoch")
            state.pop("hostIdentity")
            db.execute("UPDATE remote_transfer SET state=? WHERE intent=? AND item=''",
                       (json.dumps(state), intent))
        return intent

    def test_legacy_upload_matches_exact_scope_without_sacrificing_another_owner(self):
        self.legacy_upload()
        other = self.c.lib.put_ssh(None, self.fields | {"alias":"other"})
        with self.assertRaises(Busy):
            self.c.lib.ssh_project("other", other["version"], self.c.project["id"], "migrate",
                                   "", {"snapshot":f"{1:032x}", "chunked": True})
        self.assertTrue(self.history()[0]["pending"])
        self.edit(note="refresh")
        self.assertEqual(self.c.finish()["sentBytes"], 4)

    def test_retired_legacy_scope_can_end_without_creating_a_new_remote_plan(self):
        intent = self.legacy_upload()
        self.edit(identityName="fresh")
        with self.assertRaisesRegex(Busy, "已终止"):
            self.c.call(expectedRemoteId=intent)
        self.assertEqual(self.c.sent, ["block-plan"])
        self.assertTrue(self.history()[0]["invalidated"])
        self.assertEqual(self.plan_rows(intent), 0)

    def test_updated_host_key_cannot_reuse_a_generation(self):
        self.c.call()
        with patch.object(local_ssh.trust, "stored", return_value=("test", "changed")), self.assertRaisesRegex(Busy, "已终止"):
            self.c.call()
        self.assertEqual(self.c.sent, ["block-plan"])
        self.assertTrue(self.history()[0]["invalidated"])

    def test_failed_profile_update_cannot_retire_an_upload(self):
        self.c.call()
        with patch.object(local_ssh.trust,"forget_unused",side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.c.lib.put_ssh(self.c.version, self.fields | {"proxyJump":"relay"})
        self.assertTrue(self.history()[0]["pending"])
        self.assertEqual(self.c.finish()["sentBytes"], 4)

    def test_replay_after_publication_does_not_create_a_pending_or_aborted_copy(self):
        receipt = self.c.finish()
        self.c.sent.clear()
        with self.assertRaises(Busy):
            self.c.call(expectedRemoteId=receipt["remoteId"])
        self.edit(identityName="new-key")
        self.assertFalse(self.c.sent)
        self.assertEqual(self.history(), [dict(snapshot=f"{1:032x}",remoteId=receipt["remoteId"],pending=False)])

    def test_wrong_alias_does_not_discard_a_partial_download(self):
        target = dict(op="fetch-result",artifact="files/output.bin")
        remote = Path(self.c.finish()["directory"])
        (remote/"files/output.bin").write_bytes(b"x"*(4 << 20)+b"tail")
        self.assertTrue(self.c.call(**target)["pending"])
        self.edit(note="new note")
        other = self.c.lib.put_ssh(None, self.fields | {"alias": "second"})
        with self.assertRaises(Busy):
            self.c.lib.ssh_project("second", other["version"], self.c.project["id"], "fetch-result",
                                   "", {"snapshot": f"{1:032x}", "artifact":target["artifact"]})
        self.assertEqual(self.history()[0]["downloads"], ["files/output.bin"])
        receipt = self.c.call(**target)
        self.assertFalse(receipt["pending"])
        self.assertEqual((self.c.src / receipt["name"]).read_bytes(), (remote / "files/output.bin").read_bytes())

    def test_completed_while_waiting_for_first_step_is_not_replanned(self):
        step = blocks.Transfer.step
        def after_completion(transfer):
            with patch.object(blocks.Transfer, "step", step):
                self.c.finish()
            return step(transfer)
        with patch.object(blocks.Transfer, "step", after_completion), self.assertRaisesRegex(Busy, "核对"):
            self.c.call()
        self.assertEqual(self.c.sent, ["block-plan", "block-put", "block-finish"])
        self.assertFalse(self.history()[0]["pending"])

    def test_terminal_receipt_after_reservation_overrides_matching_old_progress(self):
        self.c.call()
        step = blocks.Transfer.step
        def after_termination(transfer):
            with self.c.lib.profile_scope(None) as (profile, _), profile.transaction(write=True) as db:
                state = blocks.load(db, transfer.intent, "")
                state["terminal"] = "invalidated"
                db.execute("UPDATE remote_transfer SET state=? WHERE intent=? AND item=''",
                           (json.dumps(state), transfer.intent))
            return step(transfer)
        with patch.object(blocks.Transfer, "step", after_termination), self.assertRaisesRegex(Busy, "已终止"):
            self.c.call()
        self.assertEqual(self.c.sent, ["block-plan"])
        self.assertTrue(self.history()[0]["invalidated"])

    def test_retired_download_discards_only_its_owned_partial_without_contacting_replacement(self):
        remote = Path(self.c.finish()["directory"])
        (remote/"files/output.bin").write_bytes(b"x" * (4 << 20) + b"tail")
        target = dict(op="fetch-result", artifact="files/output.bin")
        self.assertTrue(self.c.call(**target)["pending"])
        control = self.c.lib.personal_path / ".sciauto"
        part, = control.glob("remote-*.part")
        unrelated = control / "remote-other.part"
        unrelated.write_bytes(b"unrelated")
        self.edit(identityName="new-identity")
        self.c.sent.clear()
        with self.assertRaisesRegex(Busy, "重新取回"):
            self.c.call(**target)
        self.assertFalse(self.c.sent)
        self.assertFalse(part.exists())
        self.assertEqual(unrelated.read_bytes(), b"unrelated")
        self.assertNotIn("downloads", self.history()[0])
