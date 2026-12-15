"""Offline install contract at the same boundary as project code."""
import base64
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from docker import package_worker, project_packages as pk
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

    def archive(self, name, extra=""):
        body = f"Package: {name}\nVersion: 1.0\n{extra}\n".encode()
        path = self.path / f"{name}_1.0.tar.gz"
        with tarfile.open(path, "w:gz") as bundle:
            info = tarfile.TarInfo(f"{name}/DESCRIPTION")
            info.size = len(body)
            bundle.addfile(info, io.BytesIO(body))
        return str(path)

    def test_r_archives_install_dependencies_first_without_downloading(self):
        report = self.archive("Report", "Imports: stats,\n    Core (>= 1)\nSuggests: Optional")
        core = self.archive("Core", "LinkingTo: Types")
        types = self.archive("Types", "Depends: R (>= 4.0)")
        dest = self.path / "runtime"
        with patch.object(package_worker.shutil,"which",return_value="Rscript"), \
                patch.object(package_worker,"run",return_value="Core\t1.0\nTypes\t1.0\nReport\t1.0\n") as run:
            package_worker.r_packages(dest,[report,core,types])
        steps = [c for c in run.call_args_list if "INSTALL" in c.args]
        self.assertEqual([c.args[-1] for c in steps],[types,core,report])
        self.assertEqual(steps[0].kwargs["env"]["R_LIBS"], str(dest))

    def test_wrong_or_incomplete_installed_inventory_never_replaces_the_active_set(self):
        for lang,filename,actual in [("r","Core_1.0.tar.gz","other"),("python","core_lib-1.0-py3-none-any.whl","other")]:
            with self.subTest(lang=lang):
                folder,runtime = self.pin(lang)
                (runtime.parent/"files").mkdir()
                staging=folder/"upload"
                staging.mkdir()
                (staging/filename).write_bytes(b"fixture")
                state=pk._state(folder)
                with patch.object(pk,"_worker",return_value=[{"name":actual,"version":"1.0"}]), \
                        patch.object(pk,"_freeze") as freeze, self.assertRaisesRegex(ValueError,"清单"):
                    pk._install(folder,state,lang,[{"name":filename,"size":7}])
                self.assertEqual(pk._state(folder),state)
                self.assertTrue(runtime.is_dir())
                freeze.assert_not_called()

    def test_python_wheel_names_are_compared_using_distribution_normalization(self):
        folder,runtime = self.pin("python")
        (runtime.parent/"files").mkdir()
        staging = folder/"upload"
        staging.mkdir()
        filename = "core_lib-1.0-py3-none-any.whl"
        (staging/filename).write_bytes(b"fixture")
        with patch.object(pk,"_worker",return_value=[{"name":"Core.Lib","version":"1.0"}]), patch.object(pk,"_freeze"):
            updated = pk._install(folder,pk._state(folder),"python",[{"name":filename,"size":7}])
        self.assertEqual(pk._versions(folder,updated["current"])[0]["name"],"Core.Lib")

    def test_circular_r_archives_are_rejected_before_any_install(self):
        files = [self.archive("A","Imports: B"), self.archive("B","Depends: A")]
        with patch.object(package_worker.shutil,"which",return_value="Rscript"), \
                patch.object(package_worker,"run",return_value="") as run:
            with self.assertRaisesRegex(ValueError,"依赖.*环"):
                package_worker.r_packages(self.path/"runtime",files)
            run.assert_not_called()

    def pin(self, lang):
        folder = pk._scope(self.one,lang)
        current = "b"*32
        runtime = folder/current/"runtime"
        runtime.mkdir(parents=True)
        if lang=="python":
            (runtime/"bin").mkdir()
            (runtime/"bin"/"python").touch()
        pk._save(folder,"active.json",dict(current=current,revision="a"*64))
        return folder, runtime

    def test_rpc_receipt_binds_actual_revision_even_when_settings_change_mid_run(self):
        for lang, exe in (("r","Rscript"),("python","python3")):
            folder, runtime = self.pin(lang)
            def execute(cmd, **kwargs):
                pk._save(folder,"active.json",dict(current=None,revision="d"*64))
                if lang=="python":
                    self.assertEqual(cmd[0],str(runtime/"bin"/"python"))
                else:
                    self.assertEqual(kwargs["env"]["R_LIBS"],str(runtime))
                    self.assertEqual(kwargs["env"]["R_LIBS_USER"],str(runtime))
                return SimpleNamespace(returncode=0,stdout=b"ok",stderr=b"")
            for kind in (lang,"command"):
                pk._save(folder,"active.json",dict(current="b"*32,revision="a"*64))
                with self.subTest(kind=kind,lang=lang), patch.object(runner,"_run_child_subprocess", side_effect=execute), \
                        patch.object(runner.shutil,"which",return_value=exe):
                    result=runner._execute_sandbox_inner(self.one,kind,{"code":"print(3)","argv":[exe+".exe","--version"]},30,"science")
                    self.assertTrue(result["ok"],result)
                    self.assertEqual(result["runtime"]["packageRevision"],"a"*64)
                    self.assertIs(result["runtime"]["projectPackages"],True)
                    self.assertNotIn(str(folder),json.dumps(result))

    def test_missing_active_library_does_not_silently_run_base_r(self):
        folder=pk._scope(self.one,"r")
        folder.mkdir(parents=True)
        pk._save(folder,"active.json",dict(current="b"*32,revision="a"*64))
        with patch.object(runner,"_run_child_subprocess") as run, patch.object(runner.shutil,"which",return_value="Rscript"):
            result=runner._execute_sandbox_inner(self.one,"r",{"code":"print(3)"},30,"science")
        run.assert_not_called()
        self.assertFalse(result["ok"])
        self.assertIn("项目",result["error"])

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
