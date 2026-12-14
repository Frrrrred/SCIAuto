import json
import os
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import renderer


class RendererProjectTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = root / "cache"
        self.enterContext(patch.dict(os.environ, SCIAUTO_BUILD_CACHE=str(self.cache)))
        self.home = root / "renderer"
        self.home.mkdir()
        self.source = self.home / "src"
        self.source.mkdir()
        (self.source / "entry.js").write_bytes(b"export default 1;")
        (self.source / "index.html").write_text('<script type="module" src="/entry.js"></script>')

    def test_edits_create_a_new_build_and_the_original_stays_reproducible(self):
        first = renderer.build(self.home)
        self.assertTrue(Path(renderer.export_cache_path(first)).is_relative_to(self.cache.resolve()))
        self.assertEqual(first, renderer.build(self.home))
        (self.source / "entry.js").write_bytes(b"export default 2;")
        second = renderer.build(self.home)
        self.assertNotEqual(first, second)
        self.assertEqual(b"export default 1;", (first / "entry.js").read_bytes())
        self.assertEqual(b"export default 2;", (second / "entry.js").read_bytes())

    def test_missing_entry_asset_is_rejected(self):
        (self.source / "entry.js").unlink()
        with self.assertRaisesRegex(ValueError, "entry.js"):
            renderer.build(self.home)

    def test_stale_cached_build_is_detected(self):
        dest = renderer.build(self.home)
        (dest / "entry.js").write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "changed"):
            renderer.build(self.home)

    def test_wrong_archive_stops_without_creating_a_project(self):
        path = self.home / "invalid.asar"
        path.write_bytes(b"unrelated package")
        dest = self.home / "result"
        with self.assertRaisesRegex(ValueError, "1.1.5"):
            renderer.restore(path, dest)
        self.assertFalse(dest.exists())

    def test_entry_stylesheet_and_module_paths_are_distinct_from_unrelated_html_links(self):
        (self.source / "index.html").write_text('<a href="/another-page">next</a><link rel="stylesheet" href="/app.css">')
        with self.assertRaisesRegex(ValueError, "app.css"):
            renderer.check_entry(self.source, renderer.inventory(self.source))
        (self.source / "app.css").touch()
        self.assertEqual(1, renderer.check_entry(self.source, renderer.inventory(self.source)))

    def test_tree_identity_ignores_directory_enumeration_order(self):
        self.assertEqual(renderer.tree_id({"b": "1", "a": "2"}), renderer.tree_id({"a": "2", "b": "1"}))

    def test_archive_member_names_are_single_components(self):
        for unsafe in ("..", "a/b", "letter:stream"):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                list(renderer.walk_members({unsafe: {"size": 0}}, Path()))

    def test_archive_restoration_rechecks_bytes_and_keeps_an_existing_workspace(self):
        data = b"<html></html>"
        member = {"offset": "2", "size": len(data), "integrity": {"hash": renderer.sha(data)}}
        sheet = {"offset": "0", "size": 2, "integrity": {"hash": renderer.sha(b"{}")}}
        assets = {"files": {"app.css": sheet, "copy.css": sheet}}
        obj = {"files": {"dist-app": {"files": {"index.html": member, "assets": assets}}}}
        header = json.dumps(obj).encode()
        wire = struct.pack("<4I", 4, len(header) + 8, len(header) + 4, len(header)) + header
        archive, dest = self.home / "app.asar", self.home / "new/deep/result"
        archive.write_bytes(wire + b"{}" + data)
        with patch.object(renderer, "ASAR_SHA256", renderer.sha(archive.read_bytes())):
            renderer.restore(archive, dest)
            renderer.restore(archive, dest.parent / "another")
            self.assertEqual(data, (dest / "src/index.html").read_bytes())
            expected = renderer.tree_id(renderer.inventory(dest / "src"))
            with patch.object(renderer, "BASELINE_TREE", expected):
                self.assertIn(expected, renderer.verify(dest))
                (dest / "src/index.html").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "differs"):
                    renderer.verify(dest)
            with self.assertRaises(FileExistsError):
                renderer.restore(archive, dest)
        archive.write_bytes(wire + b"{}" + b"?" * len(data))
        with patch.object(renderer, "ASAR_SHA256", renderer.sha(archive.read_bytes())):
            with self.assertRaisesRegex(ValueError, "digest"):
                renderer.restore(archive, self.home / "invalid")
        self.assertFalse((self.home / "invalid").exists())

    def test_verify_rejects_a_receipt_for_another_archive_or_member_list(self):
        entries = renderer.inventory(self.source)
        expected = renderer.tree_id(entries)
        cases = [("other", entries, expected), (renderer.ASAR_SHA256, {}, expected),
                 (renderer.ASAR_SHA256, entries, "wrong-tree")]
        for asar, members, trusted_tree in cases:
            (self.home / "baseline.json").write_text(json.dumps({"asar": asar, "files": members, "tree": expected}))
            with patch.object(renderer, "BASELINE_TREE", trusted_tree), self.assertRaisesRegex(ValueError, "differs"):
                renderer.verify(self.home)

    def test_build_command_prints_the_selected_build_directory(self):
        output = StringIO()
        with patch.object(sys, "argv", ["renderer", "build", "--workspace", str(self.home)]), redirect_stdout(output):
            renderer.main()
        self.assertEqual(b"export default 1;", (Path(output.getvalue().strip()) / "entry.js").read_bytes())

    def test_reference_tree_hash_changes_when_a_file_is_renamed(self):
        before = renderer.tree_id(renderer.inventory(self.source))
        (self.source / "entry.js").rename(self.source / "other.js")
        self.assertNotEqual(before, renderer.tree_id(renderer.inventory(self.source)))

    def test_readable_module_only_replaces_the_original_after_an_edit(self):
        original = renderer.build(self.home)
        view = self.home / "views" / "src"
        view.mkdir(parents=True)
        entry = view / "entry.js"
        entry.write_bytes(b"export default 1;\n")
        (view.parent / "baseline.json").write_text(json.dumps({"files": renderer.inventory(view)}))
        self.assertEqual(original, renderer.build(self.home))
        entry.write_bytes(b"export default 3;\n")
        self.assertEqual(entry.read_bytes(), (renderer.build(self.home) / "entry.js").read_bytes())
        nested = view / "new" / "components" / "demo.js"
        nested.parent.mkdir(parents=True)
        nested.write_bytes(b"export default null;")
        self.assertEqual(nested.read_bytes(), (renderer.build(self.home) / "new/components/demo.js").read_bytes())
