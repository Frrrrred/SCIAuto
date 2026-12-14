"""Offline install contract at the same boundary as project code."""
import base64
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from docker import project_packages as pk
from docker import sandbox_runner as runner
from local_lab_r16 import handle_r16_resource
from release.desktop.local_setup import generate_local_compose


class ProjectPackages(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.one = self.path / "project"
        self.one.mkdir()
        self.enterContext(patch.object(pk, "ROOT", self.path / "packages"))

    def call(self, action="list", **args):
        return pk.manage(self.one, dict(action=action, language="python", **args))

    def test_only_science_gets_package_volume(self):
        spec = generate_local_compose(["science", "paper", "typesetter"])
        self.assertIn("sciauto_packages", spec["volumes"])
        for key, service in spec["services"].items():
            self.assertEqual("sciauto_packages:/var/lib/sciauto-packages" in service["volumes"],
                             key == "sciauto-science-runner")

    def test_cannot_change_without_confirmation_and_project(self):
        lib = SimpleNamespace(safe_mode=False)
        with self.assertRaises((PermissionError, ValueError)):
            handle_r16_resource(lib, "", "r16-science-packages", {"action": "install"})
        with self.assertRaisesRegex(PermissionError, "确认"):
            handle_r16_resource(lib, "abc", "r16-science-packages", {"action": "rollback"})
        lib.safe_mode = True
        with self.assertRaisesRegex(PermissionError, "安全模式"):
            handle_r16_resource(lib, "abc", "r16-science-packages", {"action":"begin","confirmed":True})

    def test_only_science_accepts_package_changes(self):
        result = runner.execute_sandbox_payload(
            self.path, {"kind":"project_packages","project_rel":"project","document":{}}, "typesetter")
        self.assertFalse(result["ok"])
        self.assertIn("计算", result["error"])

    def test_upload_is_scoped_ordered_and_size_limited(self):
        args = dict(confirmed=True, revision="0"*64)
        for name, size in [("../evil.whl", 4), ("abc.tar.gz", 5), ("x.whl", 129*1024**2)]:
            with self.assertRaises(ValueError):
                self.call("begin", files=[dict(name=name,size=size)], **args)
        result = self.call("begin", files=[dict(name="x-1-py3-none-any.whl",size=4)], **args)
        chunk = dict(upload=result["upload"], index=0, encoded=base64.b64encode(b"test").decode(), **args)
        with self.assertRaises(ValueError):
            self.call("install",upload=result["upload"],**args)
        with self.assertRaises(ValueError):
            self.call("chunk", offset=1, **chunk)
        self.assertEqual(self.call("chunk", offset=0, **chunk)["offset"],4)
        with self.assertRaises(ValueError):
            self.call("chunk", offset=0, **chunk)
        self.one = self.path/"other"
        self.one.mkdir()
        with self.assertRaises(ValueError):
            self.call("chunk",offset=0,**chunk)

    def test_failed_install_stale_revision_and_rollback(self):
        with patch.object(pk,"_base_packages",return_value=[]), patch.object(pk,"_prepare") as prep:
            old = self.call()
            self.assertFalse(old["canRollback"])
            req=dict(confirmed=True,revision=old["revision"])
            ticket = self.call("begin",files=[dict(name="x-1-py3-none-any.whl",size=1)],**req)["upload"]
            self.call("chunk", upload=ticket, index=0, offset=0, encoded="YQ==", **req)
            prep.side_effect=ValueError("dependency")
            with self.assertRaises(ValueError):
                self.call("install",upload=ticket,**req)
            self.assertEqual(old,self.call())
            prep.side_effect=None
            prep.return_value=[{"name":"x","version":"1"}]
            result=self.call("install",upload=ticket,**req)
            self.assertTrue(result["canRollback"])
            self.assertNotEqual(result["revision"],old["revision"])
            with self.assertRaisesRegex(ValueError,"刷新"):
                self.call("rollback", **req)
            self.assertEqual(self.call("rollback",confirmed=True,revision=result["revision"])["packages"],[])
            self.assertFalse(self.call()["canRollback"])

    def test_active_job_pins_its_packages_across_rollback(self):
        with patch.object(pk, "_base_packages", return_value=[]), patch.object(pk, "_prepare", return_value=[]):
            req = dict(confirmed=True, revision=self.call()["revision"])
            ticket = self.call("begin",files=[dict(name="example-1-py3-none-any.whl",size=1)],**req)["upload"]
            self.call("chunk",upload=ticket,index=0,offset=0,encoded="YQ==",**req)
            current = self.call("install",upload=ticket,**req)
            with pk.runtime(self.one,"python") as runtime:
                self.call("rollback",confirmed=True,revision=current["revision"])
                self.assertTrue(runtime.parent.is_dir())
                with pk.runtime(self.one,"python") as fresh:
                    self.assertIsNone(fresh)
            folder = pk._scope(self.one,"python")
            pk._prune(folder,pk._state(folder))
            self.assertFalse(runtime.parent.exists())

    def test_lost_write_access_rejected_before_sending_package(self):
        from contextlib import nullcontext
        from unittest.mock import Mock
        project = Mock(path=self.one)
        project.check.side_effect = PermissionError("read only")
        lib = SimpleNamespace(safe_mode=False, selected=lambda _:nullcontext((project, "lease", None)))
        with patch("workbench.container_rpc.try_project_sandbox_exec") as call:
            with self.assertRaisesRegex(PermissionError, "read only"):
                handle_r16_resource(lib, "key", "r16-science-packages", {"action":"install","confirmed":True})
            project.check.assert_called_once_with("lease","write")
            call.assert_not_called()
