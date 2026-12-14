"""Offline scale and recovery behavior for the portable project peer."""
import hashlib
import json
import os
from pathlib import Path
from unittest import TestCase, skipUnless

import remote_blocks as blocks
from frontend.tests import test_remote_blocks as fixture
from workbench.project import Busy


class Scale(TestCase):
    def setUp(self):
        self.client = fixture.BlockSync()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()

    def test_small_cursor_resumes_without_retaining_full_inventory_in_each_update(self):
        self.client.seed()
        self.client.call()
        self.client.call()
        with self.client.lib.profile_scope(None) as (profile, _), profile.transaction() as db:
            state = json.loads(db.execute("SELECT state FROM remote_transfer").fetchone()[0])
            self.assertNotIn("files",state)
            self.assertIsInstance(state["missing"],int)
            self.assertLess(len(json.dumps(state)),512)
        self.client.finish()
        with self.client.lib.profile_scope(None) as (profile, _), profile.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM remote_upload_plan").fetchone()[0],0)

    def test_sparse_snapshot_preserves_size_and_content_with_only_one_zero_block(self):
        data = self.client.src/"sparse.raw"
        with data.open("wb") as file:
            file.seek(6*blocks.BLOCK)
            file.write(b"end")
        receipt=self.client.finish()
        out=Path(receipt["directory"])/"files/sparse.raw"
        self.assertEqual(out.stat().st_size,data.stat().st_size)
        self.assertEqual(hashlib.sha256(out.read_bytes()).digest(),hashlib.sha256(data.read_bytes()).digest())
        self.assertEqual(receipt["sentBytes"],blocks.BLOCK+3)
        if hasattr(out.stat(),"st_blocks") and data.stat().st_blocks<128:
            self.assertLess(out.stat().st_blocks,128)

    def test_download_rolls_receipts_into_pages_and_reassembles_after_restart(self):
        from local_backend import Library
        from unittest.mock import patch
        source=Path(self.client.finish()["directory"])/"files/data.bin"
        with source.open("wb") as stream:
            for i in range(5):
                stream.write(bytes([65+i])*blocks.BLOCK)
        args=dict(op="fetch-result",artifact="files/data.bin")
        with patch("local_remote_blocks.PAGE_PARTS",2):
            for _ in range(3):
                self.assertTrue(self.client.call(**args)["pending"])
            with self.client.lib.profile_scope(None) as (profile,_),profile.transaction() as db:
                state=json.loads(db.execute("SELECT state FROM remote_transfer").fetchone()[0])
                self.assertEqual(len(state["parts"]),1)
                self.assertEqual(state["pages"],1)
            self.client.lib=Library(self.client.base/"client",[])
            result=self.client.finish(**args)
        self.assertEqual((self.client.src/result["name"]).read_bytes(),source.read_bytes())
        with self.client.lib.profile_scope(None) as (profile,_),profile.transaction() as db:
            self.assertFalse(db.execute("SELECT * FROM remote_download_pages").fetchall())
        self.assertFalse(list(profile.control.glob("remote-*.part")))

    @skipUnless(os.name=="posix","cache is administered on the SSH peer")
    def test_cache_inventory_and_confirmed_cleanup_preserve_snapshot(self):
        self.client.seed()
        receipt=self.client.finish()
        data=Path(receipt["directory"])/"files/input.csv"
        expected=hashlib.sha256(data.read_bytes()).hexdigest()
        info=self.client.call("storage-info")
        self.assertEqual(info["cacheBytes"],5*blocks.BLOCK+8)
        self.assertGreaterEqual(info["snapshotBytes"],info["cacheBytes"])
        self.assertEqual(info["blocks"],6)
        folder=next(self.client.home.glob(".sciauto-blocks-*"))
        (folder/"keep").write_bytes(b"foreign")
        with self.assertRaises(ValueError):
            self.client.call("clear-cache",confirmation="no")
        self.assertEqual(self.client.call("storage-info")["blocks"],6)
        self.client.call(n=2)
        with self.assertRaisesRegex(Busy,"同步"):
            self.client.call("clear-cache",confirmation=info["confirmation"])
        self.client.finish(n=2)
        reply=self.client.call("clear-cache",confirmation=info["confirmation"])
        self.assertEqual(reply["removedBytes"],info["cacheBytes"])
        self.assertEqual(self.client.call("storage-info")["cacheBytes"],0)
        self.assertEqual((folder/"keep").read_bytes(),b"foreign")
        self.assertEqual(hashlib.sha256(data.read_bytes()).hexdigest(),expected)
        self.assertEqual(self.client.finish(n=3)["sentBytes"],info["cacheBytes"])

    @skipUnless(os.name=="posix","cache is administered on the SSH peer")
    def test_changed_cache_requires_new_confirmation(self):
        (self.client.src/"a").write_bytes(b"one")
        self.client.finish()
        info=self.client.call("storage-info")
        (self.client.src/"a").write_bytes(b"two")
        self.client.finish(n=2)
        with self.assertRaisesRegex(ValueError,"缓存"):
            self.client.call("clear-cache",confirmation=info["confirmation"])
        self.assertEqual(self.client.call("storage-info")["blocks"],2)
