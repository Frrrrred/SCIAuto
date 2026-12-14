import json
from pathlib import Path
import sys
import tempfile
import unittest

if sys.platform != "win32":
    raise unittest.SkipTest("requires Windows volume and process APIs")
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_medium
import projected_entry


class OpticalReceiptTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(folder)
        medium, capsule = root / "fixture.iso", root / "capsule.json"
        medium.write_bytes(b"synthetic fixture")
        capsule.write_text(json.dumps({"image":{"manifest":"synthetic"},
                                      "medium_sha256":check_medium.digest(medium.read_bytes())}), encoding="utf8")
        self.args = SimpleNamespace(capsule=capsule, medium=medium, expected=check_medium.digest(capsule.read_bytes()),
                                    out=root/"receipts", rounds=(1,2))
        self.attached = False
        self.attempts = 0

    def storage_fixture(self, operation, medium, *extra):
        self.assertEqual(self.args.medium, medium)
        if operation == "attach":
            self.assertFalse(self.attached)
            self.attached = True
            self.attempts += 1
        if operation == "detach":
            self.assertTrue(self.attached)
            self.assertEqual(("fixture-device",), extra)
            self.attached = False
        return {"Backing":str(medium),"Device":"fixture-device","Root":f"fixture-{self.attempts}","Attached":self.attached}

    def test_failed_visit_closes_the_same_mount_and_preserves_the_used_slot(self):
        observer=MagicMock(side_effect=ValueError("fixture refusal"))
        with patch.object(check_medium,"storage",self.storage_fixture):
            with self.assertRaisesRegex(ValueError,"fixture refusal"):
                check_medium.check(self.args,observer)
            with self.assertRaises(FileExistsError):
                check_medium.check(self.args,observer)
        self.assertFalse(self.attached)
        self.assertEqual(1,self.attempts)
        self.assertFalse((self.args.out/"2-attempt.json").exists())
        self.assertTrue((self.args.out/"1-failure.json").is_file())
        self.assertFalse(json.loads((self.args.out/"1-detached.json").read_bytes())["Attached"])

    def test_two_mounts_with_distinct_roots_preserve_both_original_receipts(self):
        self.args.out = self.args.out / "receipts"
        observer=MagicMock(side_effect=[{"pid":11},{"pid":12}])
        with patch.object(check_medium,"storage",self.storage_fixture):
            check_medium.check(self.args,observer)
        self.assertFalse(self.attached)
        for n in (1,2):
            info=json.loads((self.args.out/f"{n}-completed.json").read_bytes())
            self.assertEqual({"pid":10+n,"detached":True},info)

    def test_same_root_records_combined_rejection_on_resume(self):
        self.args.rounds=(1,)
        observer=MagicMock(return_value={"seen":True})
        def same_root(*args):
            return dict(self.storage_fixture(*args), Root="fixture-vol")
        with patch.object(check_medium, "storage", same_root):
            check_medium.check(self.args, observer)
            first=(self.args.out/"1-completed.json").read_bytes()
            self.args.rounds=(2,)
            with self.assertRaisesRegex(ValueError, "same volume"):
                check_medium.check(self.args, observer)
        self.assertEqual(first, (self.args.out/"1-completed.json").read_bytes())
        result=json.loads((self.args.out/"combined-verdict.json").read_bytes())
        self.assertFalse(result["accepted"])
        self.assertEqual(result["visits"], [check_medium.digest((self.args.out/f"{n}-completed.json").read_bytes()) for n in (1,2)])

    def test_detach_command_can_emit_a_formatted_storage_object(self):
        from subprocess import CompletedProcess
        result=CompletedProcess([],0,b"\r\nAttached DevicePath\r\nFalse\r\n",b"")
        with patch("check_medium.subprocess.run",return_value=result):
            self.assertIsNone(check_medium.storage("detach",self.args.medium,"fixture-device"))

    def test_file_handles_pin_exact_namespace_and_measured_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/"entry.py"
            source.write_bytes(b"# local source")
            expected = {"entry.py":check_medium.digest(source.read_bytes())}
            objects = {}
            with ExitStack() as stack:
                leaves = projected_entry.pin_leaves(stack, root, expected, objects)
                self.assertEqual(source.read_bytes(), leaves["entry.py"])
                self.assertEqual(source.stat().st_size, objects["entry.py"]["bytes"])
                with self.assertRaises(PermissionError):
                    source.write_bytes(b"changed")
            source.write_bytes(b"changed")
            with ExitStack() as stack,self.assertRaisesRegex(ValueError,"hash"):
                projected_entry.pin_leaves(stack,root,expected,{})
            (root/"extra").touch()
            with ExitStack() as stack,self.assertRaisesRegex(ValueError,"namespace"):
                projected_entry.pin_leaves(stack,root,expected,{})

    def test_writable_volume_is_refused(self):
        import ctypes as ct
        from ctypes import wintypes as w
        from subprocess import CompletedProcess
        volume=ct.create_unicode_buffer(100)
        ok=ct.windll.kernel32.GetVolumeNameForVolumeMountPointW(self.args.medium.anchor,volume,len(volume))
        self.assertTrue(ok)
        info={"Attached":True,"Backing":str(self.args.medium),"Root":volume.value,"Device":"fixture","FileSystem":"NTFS"}
        result=CompletedProcess([],0,json.dumps(info).encode("ascii"))
        with patch("projected_entry.subprocess.run",return_value=result), self.assertRaisesRegex(ValueError,"writable"):
            projected_entry.mounted_volume(self.args.medium)

    def test_verified_worker_source_is_held_for_the_backend_call(self):
        tree=self.args.out
        member=tree/"worker"/"version.py"
        member.parent.mkdir(parents=True)
        member.write_bytes(b"example")
        digest=check_medium.digest(member.read_bytes())
        image={"source":{"worker/version.py":digest}}
        capsule = json.dumps({"image":image,"medium_sha256":check_medium.digest(self.args.medium.read_bytes())}).encode("utf8")
        self.args.capsule.write_bytes(capsule.ljust(65536, b" "))
        self.args.expected=check_medium.digest(self.args.capsule.read_bytes())
        self.args.worker_install=tree/"install.json"
        self.args.worker_digest="test"
        volume={"root":str(tree),"read_only":True}
        original_finders = list(sys.meta_path)
        with patch("projected_entry.mounted_volume",return_value=volume), patch("worker_port.installation",return_value="test.exe"):
            with projected_entry.frozen_backend(self.args) as reader:
                self.assertIsInstance(sys.meta_path[0], projected_entry.FixedModules)
                self.assertEqual((member,digest),(reader.source,reader.digest))
                with self.assertRaises(PermissionError): member.write_bytes(b"replace")
            self.assertEqual(original_finders, sys.meta_path)
            member.write_bytes(b"released")

    def test_oversized_capsule_stops_before_querying_storage(self):
        raw = self.args.capsule.read_bytes().ljust(65537, b" ")
        self.args.capsule.write_bytes(raw)
        self.args.expected = check_medium.digest(raw)
        with patch("projected_entry.mounted_volume") as query, self.assertRaisesRegex(ValueError, "unrecognized"):
            with projected_entry.frozen_backend(self.args):
                self.fail("oversized capsule accepted")
        query.assert_not_called()

    def test_every_attempt_has_a_persistent_ordinal_and_cannot_be_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            check_medium.record(root, 1, "attempt", {"medium": "fixture"})
            with self.assertRaises(FileExistsError):
                check_medium.record(root, 1, "attempt", {})
            self.assertEqual({"medium": "fixture"}, json.loads((root / "1-attempt.json").read_bytes()))

    def test_second_visit_rejects_an_unrelated_first_receipt_before_attachment(self):
        self.args.out.mkdir()
        self.args.rounds=(2,)
        check_medium.record(self.args.out,1,"attempt",{"capsule":"different","medium":"different"})
        check_medium.record(self.args.out,1,"detached",{"Backing":"other.iso","Attached":False})
        observer=MagicMock(side_effect=AssertionError("wrong mount admitted"))
        with patch.object(check_medium,"storage",self.storage_fixture), self.assertRaisesRegex(ValueError,"first mount"):
            check_medium.check(self.args,observer)
        self.assertEqual(0,self.attempts)
