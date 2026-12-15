import builtins
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
import local_assets

class CacheIsolation(TestCase):
    def test_inventory_streams_every_byte_with_one_bounded_scratch_buffer(self):
        import hashlib
        from io import FileIO
        import renderer
        with TemporaryDirectory() as temp:
            root=Path(temp)
            (root/"assets").mkdir()
            blobs={"index.html":b"", "assets/first":b"x"*300000+b"1","assets/second":b"x"*300000+b"2"}
            for name,blob in blobs.items():
                (root/name).write_bytes(blob)
            buffers=[]
            class ObservedFile(FileIO):
                def readinto(self,buf):
                    buffers.append(buf)
                    return super().readinto(buf)
            with patch.object(builtins,"open",ObservedFile):
                self.assertEqual(renderer.inventory(root), {name:hashlib.sha256(b).hexdigest() for name,b in blobs.items()})
            self.assertEqual(len({id(b) for b in buffers}),1)
            self.assertLessEqual(len(buffers[0]),65536)

    def installed_shell(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        here = root / "安装 目录" / "frontend"
        source = local_assets.HERE
        shutil.copytree(source / "open_shell", here / "open_shell", ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("local_assets.py", "workbench_ui.py", "../release/SCIAutoTray.ico",
                     *("ui/" + name for name in local_assets.WORKBENCH_UI_FILES)):
            (here / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, here / name)
        self.enterContext(patch.dict(os.environ, SCIAUTO_BUILD_CACHE=str(root / "cache"), SCIAUTO_UI_MODE="open"))
        self.enterContext(patch.object(local_assets, "HERE", here))
        self.enterContext(patch.object(local_assets, "OPEN_SHELL_DIR", here / "open_shell"))
        return here / "open_shell"

    def test_in_place_upgrade_detects_changed_revision_ui_with_identical_metadata(self):
        source = self.installed_shell() / "workspaces/research-revision.js"
        asset = "assets/sciauto-open-workspaces-research-revision.js"
        original = local_assets.build()
        original_bytes = source.read_bytes()
        before, after = "确认保存修订稿".encode(), "确认保存更新稿".encode()
        self.assertIn(before, (original / asset).read_bytes())
        stamp = source.stat()
        source.write_bytes(original_bytes.replace(before, after))
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual((source.stat().st_size, source.stat().st_mtime_ns), (stamp.st_size, stamp.st_mtime_ns))
        upgraded = local_assets.build()
        self.assertNotEqual(original, upgraded)
        self.assertIn(after, (upgraded / asset).read_bytes())
        source.write_bytes(original_bytes)
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with patch.object(local_assets, "open_shell_files", side_effect=AssertionError("unexpected rollback recompile")):
            self.assertEqual(original, local_assets.build())
            (original / asset).write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError,"differs"):
                local_assets.build()

    def test_incomplete_cache_metadata_is_rebuilt_but_modified_assets_are_rejected(self):
        self.installed_shell()
        built = local_assets.build()
        stamp = built.parent / ".sciauto-open-stamp.json"
        stamp.write_bytes(b"[]")
        self.assertEqual(built,local_assets.build())
        self.assertIn(b'"expected"',stamp.read_bytes())
        (built / "index.html").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "differs"):
            local_assets.build()

    def test_generated_files_and_metadata_changes_reuse_the_verified_build(self):
        shell = self.installed_shell()
        built = local_assets.build()
        (shell / "__pycache__").mkdir()
        (shell / "__pycache__/module.pyc").write_bytes(b"generated")
        source = shell / "workspaces/research-revision.js"
        os.utime(source, (1000000000, 1000000000))
        with patch.object(local_assets, "open_shell_files", side_effect=AssertionError("unexpected recompile")):
            self.assertEqual(built, local_assets.build())

    def test_cache_export_preserves_unc_and_other_namespaces(self):
        export = local_assets.renderer.export_cache_path
        self.assertEqual(r"\\server\share\中文", export(r"\\?\UNC\server\share\中文"))
        self.assertEqual(r"D:\folder", export(r"\\?\D:\folder"))
        for path in ("/tmp/build", r"\\server\share", r"\\?\Volume{123}\assets"):
            self.assertEqual(path, export(path))

    @skipUnless(os.name == "nt", "Windows Compose host paths")
    def test_exported_cache_is_a_regular_docker_bind_path(self):
        with TemporaryDirectory() as tmp:
            env = dict(os.environ, SCIAUTO_BUILD_CACHE=tmp, SCIAUTO_DIST_DIR="", SCIAUTO_RENDERER_DIR="", SCIAUTO_UI_MODE="open")
            exported = subprocess.check_output([sys.executable, "-B", local_assets.__file__], env=env, text=True).strip()
            self.assertFalse(exported.startswith("\\\\?\\"), exported)
            self.assertTrue((Path(exported) / "index.html").is_file())
            self.assertTrue(Path(exported).is_relative_to(tmp))

    @skipUnless(os.name == "nt", "Windows MAX_PATH")
    def test_installed_shell_verifies_assets_under_a_long_profile(self):
        real_open = builtins.open

        def legacy_open(filename, *args, **kwargs):
            # Model the default path limit even on developer machines where it was lifted.
            path = str(filename)
            if len(path) >= 260 and not path.startswith("\\\\?\\"):
                raise FileNotFoundError(path)
            return real_open(filename, *args, **kwargs)

        with TemporaryDirectory() as tmp:
            cache = Path(tmp) / "SCIAuto" / ("renderer-cache-" + "x" * 23)
            env = dict(SCIAUTO_BUILD_CACHE=str(cache), SCIAUTO_DIST_DIR="", SCIAUTO_RENDERER_DIR="", SCIAUTO_UI_MODE="open")
            with patch.dict(os.environ, env), patch.object(builtins, "open", legacy_open):
                built = local_assets.build()
                self.assertEqual(built, local_assets.build())
                asset = built / "assets/sciauto-open-components-git-and-tickets-open.js"
                with open(asset, "rb") as stream:
                    self.assertTrue(stream.read(32))
                self.assertEqual(64, len(built.name))

    def test_rotates_only_owned_digests_and_never_falls_back_to_input(self):
        with TemporaryDirectory() as tmp:
            area=Path(tmp)
            one,two=area/"renderer1",area/"renderer2"
            one.mkdir();two.mkdir()
            for home in (one, two):
                (home / "module-index.json").write_text("{}", "utf-8")
            env = dict(SCIAUTO_BUILD_CACHE=str(area/"cache"), SCIAUTO_UI_MODE="", SCIAUTO_DIST_DIR="", SCIAUTO_RENDERER_DIR="")
            with patch.dict("os.environ", env), patch.object(local_assets, "_compute_source_stamp", return_value=None), \
                    patch.object(local_assets, "product_files") as product:
                product.return_value={"index.html":b"v1"}
                first=local_assets.build(one)
                self.assertFalse(first.is_relative_to(one))
                self.assertEqual(first,local_assets.build(one))
                other=local_assets.build(two)
                sentinel=first.parent/"user-data";sentinel.mkdir()
                for v in (b"v2",b"v3"):
                    product.return_value={"index.html":v}
                    latest=local_assets.build(one)
                self.assertFalse(first.exists())
                self.assertTrue(sentinel.is_dir());self.assertTrue(other.is_dir())
                self.assertEqual(b"v3",(latest/"index.html").read_bytes())
                product.return_value={"index.html":b"v4"}
                with patch.object(local_assets,"publish",side_effect=OSError("injected")),self.assertRaises(OSError):
                    local_assets.build(one)
                self.assertEqual(b"v4",(local_assets.build(one)/"index.html").read_bytes())
                self.assertEqual([one / "module-index.json"], list(one.iterdir()))
                with patch.dict("os.environ",SCIAUTO_BUILD_CACHE=str(one/"nested")),self.assertRaises(ValueError):
                    local_assets.build(one)
                self.assertEqual([one / "module-index.json"], list(one.iterdir()))
