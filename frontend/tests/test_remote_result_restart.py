"""Result changes never replace earlier local work or another download."""
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch
from tempfile import TemporaryDirectory
import json
import os

import remote_blocks
import remote_project_runtime as peer
from frontend.tests import test_remote_blocks as fixture
from workbench.project import Busy


class ResultRestart(TestCase):
    def setUp(self):
        self.session = fixture.BlockSync()
        self.addCleanup(self.session.doCleanups)
        self.session.setUp()
        self.root = Path(self.session.finish()["directory"])
        self.control = self.session.lib.personal_path / ".sciauto"
        self.source = self.root / "files/result.bin"
        self.source.write_bytes(b"x" * remote_blocks.BLOCK + b"tail")
        self.target = dict(op="fetch-result", artifact="files/result.bin")

    def begin(self):
        self.assertTrue(self.session.call(**self.target)["pending"])
        part, = self.control.glob("remote-*.part")
        return part

    def test_truncated_remote_resets_only_this_transfer_and_preserves_existing_result(self):
        original = self.session.src / "result.bin"
        original.write_bytes(b"prior result")
        part = self.begin()
        unrelated = self.control / "remote-another.part"
        unrelated.write_bytes(b"keep")
        self.source.write_bytes(b"new")
        with self.assertRaisesRegex(Busy, "再次"):
            self.session.call(**self.target)
        self.assertFalse(part.exists())
        self.assertEqual(unrelated.read_bytes(), b"keep")
        fresh = self.session.finish(**self.target)
        self.assertEqual((self.session.src / fresh["name"]).read_bytes(), b"new")
        self.assertEqual(original.read_bytes(), b"prior result")

    def test_replaced_partial_file_is_not_removed(self):
        part = self.begin()
        other = self.control / "other"
        other.write_bytes(b"unrelated bytes")
        other.replace(part)
        with self.assertRaisesRegex(Busy, "再次"):
            self.session.call(**self.target)
        self.assertEqual(part.read_bytes(), b"unrelated bytes")
        self.assertFalse((self.session.src / "result.bin").exists())
        fresh = self.session.finish(**self.target)
        self.assertEqual((self.session.src / fresh["name"]).read_bytes(), self.source.read_bytes())

    def test_missing_partial_file_restarts_from_zero(self):
        self.begin().unlink()
        with self.assertRaisesRegex(Busy, "再次"):
            self.session.call(**self.target)
        self.assertEqual(self.session.call(**self.target)["doneBytes"], remote_blocks.BLOCK)

    def test_wrong_credential_cannot_discard_good_progress(self):
        part = self.begin()
        exchange = self.session.dispatch
        def tamper(row, password, request):
            return dict(exchange(row, password, request), credentialTag="bad", changed=True)
        with patch.object(fixture.transport, "project_request", tamper), self.assertRaises(ValueError):
            self.session.call(**self.target)
        self.assertTrue(part.exists())
        self.assertFalse(self.session.call(**self.target)["pending"])

    def test_older_partial_can_finish_but_is_not_deleted_without_proof(self):
        part = self.begin()
        legacy = self.control / "remote-previous.part"
        part.rename(legacy)
        with self.session.lib.profile_scope(None) as (profile, _), profile.transaction(write=True) as db:
            state = json.loads(db.execute("SELECT state FROM remote_transfer").fetchone()[0])
            state.pop("proofs")
            state["parts"] = [legacy.name]
            db.execute("UPDATE remote_transfer SET state=?", (json.dumps(state),))
        result = self.session.call(**self.target)
        self.assertFalse(result["pending"])
        self.assertEqual((self.session.src / result["name"]).read_bytes(), self.source.read_bytes())
        self.assertTrue(legacy.is_file())

    def test_remote_removed_mid_transfer_stops_and_retries_a_new_file(self):
        part = self.begin()
        self.source.unlink()
        with self.assertRaisesRegex(Busy, "再次"):
            self.session.call(**self.target)
        self.assertFalse(part.exists())
        self.source.write_bytes(b"replacement")
        result = self.session.call(**self.target)
        self.assertEqual((self.session.src / result["name"]).read_bytes(), b"replacement")


@skipUnless(os.name == "posix", "descriptor-relative reads require POSIX")
class ResultDescriptor(TestCase):
    def test_pinned_directory_survives_replacement_before_open(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "project"
            files = root / "files"
            files.mkdir(parents=True)
            (files / "a").write_bytes(b"ok")
            other = base / "other"
            other.mkdir()
            (other / "a").write_bytes(b"wrong")
            original = os.open
            def substitute(path, *args, **kwargs):
                if path == "a":
                    files.rename(root / "old")
                    files.symlink_to(other, target_is_directory=True)
                return original(path, *args, **kwargs)
            request = dict(artifact="files/a", offset=0)
            with patch.object(os, "open", substitute):
                result = remote_blocks.download(root, request, peer.member)
            self.assertTrue(files.is_symlink())
            self.assertEqual(result["blockHash"], remote_blocks.sha(b"ok"))
            with self.assertRaises((OSError, ValueError)):
                remote_blocks.download(root, request, peer.member)
            files.unlink()
            files.mkdir()
            (files / "a").symlink_to(other / "a")
            with self.assertRaises((OSError, ValueError)):
                remote_blocks.download(root, request, peer.member)
