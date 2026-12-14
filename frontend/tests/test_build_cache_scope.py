import builtins
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
import local_assets

class CacheIsolation(TestCase):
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
