"""Exercise the real peer with a temporary local home and no network."""
import hashlib
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
import local_ssh_transport as transport
import remote_project_runtime as peer
from local_backend import Library
from workbench.project import Busy


class BlockSync(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.base / "peer"
        self.home.mkdir()
        self.lib = Library(self.base / "client", [])
        self.project = self.lib.create("study")
        self.src = Path(self.project["workdir"])
        self.version = self.lib.put_ssh(None,dict(alias="lab",hostName="fixture.invalid",
                                      user="research",port=22,note=""))["version"]
        self.sent = []
        self.enterContext(patch.object(transport,"project_request",self.dispatch))

    def dispatch(self,row,pwd,args):
        self.sent.append(args["op"])
        return peer.dispatch(self.home,args)

    def call(self,op="migrate",n=1,**target):
        if op=="migrate":target["chunked"]=True
        if op!="copy-history":target["snapshot"]=f"{n:032x}"
        return self.lib.ssh_project("lab",self.version,self.project["id"],op,"",target)

    def finish(self,**args):
        for i in range(30):
            receipt=self.call(**args)
            if not receipt.get("pending"):return receipt
        self.fail("transfer did not finish")

    def seed(self):
        data=self.src/"input.csv"
        with data.open("wb") as f:
            for n in range(5):
                f.write(bytes([65+n])*(4<<20))
        (self.src/"mean.R").write_text("print(1)")
        return data

    def test_large_resume_across_client_restart_and_single_block_delta(self):
        data=self.seed()
        first=self.call()
        self.assertTrue(first["pending"])
        self.assertGreater(first["totalBytes"],16<<20)
        step=self.call()
        self.assertLess(step["doneBytes"],step["totalBytes"])
        self.assertGreater(step["doneBytes"],0)
        self.lib=Library(self.base/"client",[])
        self.assertTrue(self.call("copy-history")["items"][0]["pending"])
        final=self.finish()
        self.assertEqual(final["sentBytes"],data.stat().st_size+8)
        self.assertEqual(final["files"]["input.csv"],hashlib.sha256(data.read_bytes()).hexdigest())
        old=Path(final["directory"])/"files/input.csv"
        unchanged=self.finish(n=2)
        self.assertEqual(unchanged["sentBytes"],0)
        with data.open("r+b") as f:
            f.seek(5<<20)
            f.write(b"BCH")
        updated=self.finish(n=3)
        self.assertEqual(updated["sentBytes"],4<<20)
        self.assertNotEqual(old.read_bytes(),data.read_bytes())
        self.assertEqual((Path(updated["directory"])/"files/input.csv").read_bytes(),data.read_bytes())

    def test_damaged_cache_between_ack_and_publish_is_repaired(self):
        (self.src/"a").write_bytes(b"123")
        self.call()
        self.assertEqual(self.call()["doneBytes"],3)
        next(self.home.glob(".sciauto-blocks-*/*")).write_bytes(b"bad")
        repair=self.call()
        self.assertTrue(repair["pending"])
        self.assertEqual(repair["doneBytes"],0)
        receipt=self.finish()
        self.assertEqual((Path(receipt["directory"])/"files/a").read_bytes(),b"123")
        self.assertEqual(receipt["sentBytes"],6)

    def test_changed_profile_cannot_consume_previous_upload(self):
        (self.src/"a").write_bytes(b"123")
        self.call()
        self.version=self.lib.put_ssh(self.version,dict(alias="lab",hostName="fixture.invalid",
                                    user="research",port=22,note="",identityName="new-key"))["version"]
        with self.assertRaisesRegex(Busy,"主机配置"):
            self.call()
        self.assertNotIn("block-put",self.sent)
        self.assertEqual(self.finish(n=2)["sentBytes"],3)

    def test_source_changes_or_corrupt_chunks_cannot_publish(self):
        data=self.seed()
        self.call()
        self.call()
        data.write_bytes(b"replaced")
        with self.assertRaises((Busy,ValueError)):
            self.finish()
        self.assertFalse(list(self.home.glob("sciauto-r3-*")))
        def corrupt(row,pwd,args):
            if args["op"]=="block-put":
                args["blocks"][next(iter(args["blocks"]))]="QQ=="
            return self.dispatch(row,pwd,args)
        with patch.object(transport,"project_request",corrupt),self.assertRaises(ValueError):
            self.finish(n=2)
        self.assertFalse(list(self.home.glob("sciauto-r3-*")))

    def test_large_result_resume_and_no_overwrite(self):
        data=self.seed()
        result=self.finish()
        remote=Path(result["directory"])/"files/result.bin"
        remote.write_bytes(data.read_bytes())
        existing=self.src/"result.bin"
        existing.write_bytes(b"keep")
        target=dict(op="fetch-result",artifact="files/result.bin")
        first=self.call(**target)
        self.assertTrue(first["pending"])
        self.lib=Library(self.base/"client",[])
        self.assertEqual(self.call("copy-history")["items"][0]["downloads"],["files/result.bin"])
        saved=self.finish(**target)
        self.assertFalse(self.call("copy-history")["items"][0].get("downloads"))
        self.assertEqual(existing.read_bytes(),b"keep")
        self.assertEqual((self.src/saved["name"]).read_bytes(),remote.read_bytes())
        self.assertEqual(saved["sha256"],hashlib.sha256(remote.read_bytes()).hexdigest())
        with self.assertRaises(ValueError):
            self.call("fetch-result",artifact="../access.sqlite3")
