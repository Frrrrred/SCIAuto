import shutil
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

import local_edition


class InstallPreview(TestCase):
    def test_export_uses_selected_version_and_bound_library(self):
        package=self.area/"tool-source"
        package.mkdir()
        tool=self.source/"tools/host_skill.py"
        tool.parent.mkdir()
        tool.write_text("def export(library,project_id,slug,client,destination):\n    return {'client':client,'project':project_id}\n")
        revision=local_edition.stage(self.root,self.source,self.site,package)
        self.assertEqual(tool.read_bytes(),(self.root/"versions"/revision/"product/tools/host_skill.py").read_bytes())
        local_edition.activate(self.root,revision)
        backend=MagicMock()
        argv=["edition","--root",str(self.root),"export-skill","codex","project","spectra",str(self.area/"export")]
        with patch.dict(sys.modules,{"local_backend":backend}),patch.object(sys,"path",sys.path.copy()),patch.object(sys,"argv",argv),redirect_stdout(StringIO()) as output:
            local_edition.main()
        backend.Library.assert_called_once_with(package,[])
        self.assertIn('"client": "codex"',output.getvalue())
    def setUp(self):
        self.area = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.area / "source"
        for package in ("frontend", "workbench", "sciauto", "release"):
            (self.source / package).mkdir(parents=True)
        (self.source / "frontend/local_server.py").write_text("# test")
        site = self.area / "site"
        site.mkdir()
        (site / "index.html").write_text("first")
        self.site = site.rename(self.area / local_edition.digest(local_edition.inventory(site)))
        self.root = self.area / "installation"

    def test_changing_site_while_staging_does_not_publish_an_edition(self):
        copy_tree = shutil.copytree
        def change_after_copy(source, target, *args, **kwargs):
            result = copy_tree(source, target, *args, **kwargs)
            if Path(source) == self.site:
                (target / "index.html").write_text("second")
            return result
        with patch.object(shutil, "copytree", side_effect=change_after_copy), self.assertRaises(ValueError):
            local_edition.stage(self.root, self.source, self.site)
        self.assertEqual([], list((self.root / "versions").iterdir()))

    def test_missing_optional_decoder_with_shallow_checkout(self):
        shallow=Path(self.area.anchor)/"synthetic-source"
        with patch.object(Path,"resolve",return_value=shallow), patch.object(local_edition.os.path,"lexists",return_value=False):
            local_edition.copy_image_decoder(self.source,self.area/"product")
        self.assertFalse((self.area/"product").exists())

    def test_linked_backend_input_does_not_publish(self):
        other=self.area/"fixture.txt"
        other.write_text("ordinary fixture")
        (self.source/"workbench/linked.py").symlink_to(other)
        with self.assertRaisesRegex(ValueError,"链接"):
            local_edition.stage(self.root,self.source,self.site)
        self.assertFalse((self.root/"selection.json").exists())
        self.assertEqual([],list((self.root/"versions").iterdir()))

    def test_refuses_an_inventory_that_points_to_different_assets(self):
        (self.source/"release/renderer-inventory.json").write_text('{"renderer":"wrong","outputs":{}}')
        with self.assertRaisesRegex(ValueError,"来源清单"):
            local_edition.stage(self.root,self.source,self.site)
        self.assertEqual([],list((self.root/"versions").iterdir()))

    def test_normal_launcher_and_controller_ship_with_the_selected_edition(self):
        revision = local_edition.stage(self.root, self.source, self.site)
        local_edition.activate(self.root, revision)
        self.assertTrue((self.root / "SCIAuto.cmd").is_file())
        self.assertEqual(Path(local_edition.__file__).read_bytes(), (self.root / "tools/local_edition.py").read_bytes())

    def test_command_launch_uses_selected_site_preserves_library_and_opens_ego(self):
        def command(*args):
            with patch.object(sys,"argv",["edition","--root",str(self.root),*map(str,args)]),redirect_stdout(StringIO()) as printed:
                local_edition.main()
            return printed.getvalue().strip()
        revision=command("stage",self.source,self.site)
        self.assertEqual(revision,command("select",revision))
        backend,desktop=MagicMock(),MagicMock()
        server=MagicMock()
        desktop.server_for.return_value=(server,"http://127.0.0.1:54321")
        modules={"local_backend":backend,"local_server":desktop}
        with patch.dict(sys.modules,modules),patch.object(sys,"path",sys.path.copy()):
            command("launch","--project",self.area/"existing")
        backend.Library.assert_called_once_with(self.root/"projects",[self.area/"existing"],worker_release=self.root/"worker")
        desktop.server_for.assert_called_once_with(self.root/"versions"/revision/"product/site",backend.Library.return_value,None)
        desktop.open_ego.assert_called_once_with("http://127.0.0.1:54321")
        backend.Library.return_value.wait_for_exit.assert_called_once()

    def test_upgrading_from_source_binds_existing_data_without_relocation(self):
        workspace=self.area/"work"
        builds=workspace/"sciauto-renderer-1.1.5/local-builds"
        builds.mkdir(parents=True)
        site=self.site.rename(builds/self.site.name)
        revision=local_edition.stage(self.root,self.source,site)
        local_edition.activate(self.root,revision)
        self.assertEqual((workspace/"sciauto-projects",workspace/"sciauto-worker-r2"),
                         local_edition.bound_paths(self.root))
        self.assertFalse((self.root/"projects").exists())

    def test_posix_locking_fallback_and_fast_inventory(self):
        fake_fcntl = MagicMock()
        fake_fcntl.LOCK_EX = 2
        fake_fcntl.LOCK_UN = 8
        with patch.object(local_edition.os, "name", "posix"), patch.object(local_edition, "fcntl", fake_fcntl, create=True):
            with local_edition.locked(self.root):
                self.assertTrue((self.root / "selection.lock").is_file())
        self.assertEqual(fake_fcntl.flock.call_count, 2)


def load_tests(loader, standard_tests, pattern):
    # Reset CPython TestLoader's sticky implicit _top_level_dir (bpo-33492) when chained across sibling folders.
    if getattr(loader, "_top_level_dir", None) == str(Path(__file__).resolve().parent):
        loader._top_level_dir = None
    return standard_tests
