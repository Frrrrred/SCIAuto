from contextlib import contextmanager
import io
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import source_image as image
if sys.platform == "win32":
    from projected_entry import FixedModules, digest, frozen_backend


def tar_bytes(rows):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for name, payload in rows:
            info = tarfile.TarInfo(name)
            if payload is None:
                info.type, info.linkname = tarfile.SYMTYPE, "outside.py"
            else:
                info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload or b""))
    return stream.getvalue()


@contextmanager
def fixture(*, layer_rows=None, arch="amd64", bad_diff=False):
    data = b"print(42)"
    layer = tar_bytes(layer_rows if layer_rows is not None else [(image.PREFIX+"entry.py",data)])
    diff = image.sha(layer) if not bad_diff else "0"*64
    config = image.encode({"os":"linux","architecture":arch,"rootfs":{"diff_ids":["sha256:"+diff]}})
    def desc(data):
        return {"size":len(data),"digest":"sha256:"+image.sha(data)}
    manifest = image.encode({"config":desc(config),"layers":[desc(layer)]})
    index = image.encode({"manifests":[desc(manifest)]})
    rows = [("blobs/sha256/"+image.sha(x), x) for x in (layer,config,manifest)]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"save.tar"
        path.write_bytes(tar_bytes([("index.json",index), *rows]))
        yield path, {"entry.py":image.sha(data)}, desc(manifest)["digest"]


class SourceImageContract(unittest.TestCase):
    def test_frozen_inventory_contains_only_backend_application_modules(self):
        contents=image.members(Path(__file__).resolve().parents[2])
        expected={"__init__","project","models","jobs","frozen_worker","identity","wire"}
        self.assertEqual({f"workbench/{name}.py" for name in expected},
                         {path for path in contents if path.startswith("workbench/")})
        self.assertNotIn("SCIAuto.pyw",contents)
        self.assertIn("worker/version.py",contents)

    def test_build_rejects_linked_inputs_before_creating_output(self):
        import os
        import subprocess
        from unittest.mock import patch
        clean = image.members(Path(__file__).resolve().parents[2])
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, external = base/"source", base/"external"
            external.mkdir()
            marker = external/"marker.py"
            marker.write_bytes(b"synthetic external")
            for name, data in clean.items():
                item = root/name
                item.parent.mkdir(exist_ok=True, parents=True)
                item.write_bytes(data)
            self.assertEqual(image.members(root), clean)
            fixed = root/"LICENSE"
            fixed.unlink()
            os.link(marker, fixed)
            with self.assertRaises((PermissionError, OSError)):
                image.build(root, base/"rejected")
            self.assertFalse((base/"rejected").exists())
            fixed.unlink()
            if os.name != "nt":
                fixed.symlink_to(marker)
                with self.assertRaises((PermissionError, OSError)):
                    image.build(root, base/"rejected")
                self.assertFalse((base/"rejected").exists())
                fixed.unlink()
            fixed.write_bytes(clean["LICENSE"])
            branch = root/"third_party/hacl/source/redirect"
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "mklink", "/J", str(branch), str(external)],
                               check=True, capture_output=True)
            else:
                branch.symlink_to(external, target_is_directory=True)
            with self.assertRaises((PermissionError, OSError)):
                image.build(root, base/"rejected")
            self.assertFalse((base/"rejected").exists())
            if os.name == "nt":
                branch.rmdir()
            else:
                branch.unlink()
            leaf = root/"sciauto"/"switched.py"
            leaf.write_bytes(b"ordinary")
            entries = image.scoped_handles.entries
            def swap(fd):
                rows = list(entries(fd))
                if any(name == "switched.py" for name, _ in rows):
                    leaf.unlink()
                    os.link(marker, leaf)
                yield from rows
            with patch.object(image.scoped_handles, "entries", side_effect=swap):
                with self.assertRaises((PermissionError, OSError)):
                    image.build(root, base/"rejected")
            self.assertFalse((base/"rejected").exists())
            self.assertEqual(marker.read_bytes(), b"synthetic external")

    def test_actual_engine_id_can_describe_manifest_or_config(self):
        with fixture() as args:
            contents, report = image.read_image(*args)
            self.assertEqual(b"print(42)",contents["entry.py"])
            self.assertEqual(report,image.read_image(*args)[1])
            self.assertEqual(contents,image.read_image(*args[:2],report["config"])[0])
            with self.assertRaises(ValueError):
                image.read_image(*args[:2],"sha256:"+"1"*64)
            with self.assertRaises(ValueError):
                image.read_image(args[0],{"entry.py":"0"*64},args[2])

    def test_archive_member_and_platform_refusals(self):
        leaf = image.PREFIX+"entry.py"
        for options in ({"arch":"arm64"},{"bad_diff":True},{"layer_rows":[]},
                        {"layer_rows":[(leaf,b"x"),(leaf,b"y")]},{"layer_rows":[(leaf,None)]},
                        {"layer_rows":[("../entry.py",b"x")]},{"layer_rows":[("other/entry.py",b"x")]}):
            with self.subTest(options=options), fixture(**options) as args, self.assertRaises(ValueError):
                image.read_image(*args)

    @unittest.skipUnless(sys.platform == "win32", "requires Windows volume APIs")
    def test_bound_application_names_cannot_fall_back_to_host_files(self):
        finder = FixedModules({"workbench/__init__.py":b""},Path("X:/read-only"))
        self.assertIsNotNone(finder.find_spec("workbench"))
        with self.assertRaises(ModuleNotFoundError):
            finder.find_spec("workbench.missing")
        self.assertIsNone(finder.find_spec("json"))

    @unittest.skipUnless(sys.platform == "win32", "requires Windows volume APIs")
    def test_wrong_capsule_and_wrong_backing_stop_before_mount_query(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            capsule,medium = root/"capsule.json",root/"fixture.iso"
            medium.write_bytes(b"owned fixture")
            capsule.write_bytes(image.encode({"medium_sha256": "0"*64}))
            opts = SimpleNamespace(capsule=capsule, medium=medium, expected="1"*64)
            with patch("projected_entry.mounted_volume") as query:
                with self.assertRaisesRegex(ValueError, "unrecognized"):
                    with frozen_backend(opts):
                        self.fail("invalid source accepted")
                opts.expected = digest(capsule.read_bytes())
                with self.assertRaisesRegex(ValueError, "wrong backing"):
                    with frozen_backend(opts):
                        self.fail("invalid source accepted")
                query.assert_not_called()
