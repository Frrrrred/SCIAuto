"""Commit patch access through the local API and a real isolated repository."""
import subprocess
import unittest
from unittest.mock import patch

from frontend.tests import test_git_snapshots as snapshots
import local_git_files as files


class ControlBatches(unittest.TestCase):
    def test_multibyte_budget_and_malformed_control_results(self):
        paths = [str(n) + "测"*100 for n in range(60)]
        batches = list(files._batches(paths))
        self.assertEqual(set().union(*batches), set(paths))
        self.assertGreater(len(batches), 1)
        self.assertTrue(all(sum(len(p.encode())+1 for p in b)<=8000 for b in batches))
        with self.assertRaises(ValueError):
            list(files._batches(["测"*3000]))
        with patch.object(files, "command_bytes", return_value=b"040000 tree abc\tother/.sciauto\0"):
            with self.assertRaises(ValueError):
                files._hidden_controls(None, [None,"new"], ["p/.sciauto"])
        self.assertEqual(list(files._batches([])), [])

    def test_bounded_batches_filter_both_revisions_and_shared_ancestors(self):
        names = [f"data/{i:04}/doc" for i in range(2000)] + ["private/shared/doc", "other"]
        excluded = {"old":"data/1000/.sciauto", "new":"private/.sciauto"}
        def tree(root, name, zero, revision, dash, *selectors):
            self.assertLessEqual(len(selectors), 128)
            self.assertLessEqual(sum(len(s.encode()) + 1 for s in selectors), 8000)
            control = excluded[revision]
            return (f"040000 tree abc\t{control}\0".encode() if ":(literal)" + control in selectors else b"")
        with patch.object(files, "visible", return_value=True), patch.object(files, "command_bytes", side_effect=tree) as call:
            paths = files._visible_paths(None, "old", "new", "\0".join(names))
        self.assertEqual(paths, [n for n in names if n not in ("data/1000/doc", "private/shared/doc")])
        self.assertLessEqual(call.call_count, 32)


class PatchReads(unittest.TestCase):
    setUp = snapshots.SessionSnapshots.setUp
    git = snapshots.SessionSnapshots.git
    write = snapshots.SessionSnapshots.write

    def commit(self):
        self.git("commit", "-m", "changes")
        return self.git("rev-parse", "HEAD")

    def read(self, revision, path=""):
        return self.lib.git_commit_version(self.project, self.chat, revision, path)

    def test_selected_nested_file_has_bounded_reads_independent_of_siblings(self):
        (self.folder / "results").mkdir()
        for i in range(3):
            self.write(f"results/{i}.txt", "first")
        self.git("add", "results")
        self.commit()
        for i in range(3):
            self.write(f"results/{i}.txt", "changed")
        self.git("add", "results")
        rev = self.commit()
        with patch.object(subprocess, "run", wraps=subprocess.run) as run:
            result = self.read(rev, "results/1.txt")
        self.assertEqual(result["before"]["text"], "first")
        self.assertEqual(result["after"]["text"], "changed")
        self.assertLessEqual(run.call_count, 7)
        with patch.object(subprocess, "run", wraps=subprocess.run) as run:
            self.assertEqual(self.read(rev)["paths"], [f"results/{i}.txt" for i in range(3)])
        self.assertLessEqual(run.call_count, 6)
        with self.assertRaises(ValueError):
            self.read(rev, "results")

    def test_mode_change_reads_one_blob_and_excludes_unchanged_files(self):
        self.git("update-index", "--chmod=+x", "counts")
        rev = self.commit()
        with patch.object(files, "content", wraps=files.content) as extract:
            result = self.read(rev, "counts")
        self.assertEqual(result["before"], result["after"])
        self.assertEqual(result["before"]["text"], "one\ntwo\n")
        self.assertEqual(extract.call_count, 1)
        with self.assertRaises(ValueError):
            self.read(rev, "notes")

    def test_tree_to_file_rename_empty_and_binary_keep_identity(self):
        (self.folder / "entry").mkdir()
        self.write("entry/item", "inner")
        self.git("add", "entry")
        self.commit()
        self.git("mv", "entry/item", "renamed")
        (self.folder / "entry").rmdir()
        self.write("entry", "")
        (self.folder / "raw").write_bytes(b"a\x00b")
        self.git("add", "entry", "raw")
        rev = self.commit()
        self.assertCountEqual(self.read(rev)["paths"], ["entry", "entry/item", "renamed", "raw"])
        entry = self.read(rev, "entry")
        self.assertEqual(entry["before"]["kind"], "special")
        self.assertEqual(entry["after"]["text"], "")
        self.assertEqual(self.read(rev, "entry/item")["after"], files.ABSENT)
        self.assertEqual(self.read(rev, "renamed")["after"]["text"], "inner")
        self.assertEqual(self.read(rev, "raw")["after"]["kind"], "binary")

    def test_special_and_oversized_entries_never_materialize(self):
        base = self.git("rev-parse", "HEAD")
        blob = self.git("rev-parse", "HEAD:counts")
        self.git("update-index", "--add", "--cacheinfo", "120000", blob, "pointer")
        self.git("update-index", "--add", "--cacheinfo", "160000", base, "module")
        rev = self.commit()
        with patch.object(subprocess, "run", wraps=subprocess.run) as run:
            for name, oid in [("pointer", blob), ("module", base)]:
                self.assertEqual(self.read(rev, name)["after"], {"kind":"special", "oid":oid})
            self.assertEqual(files.tree_file(self.folder, rev, "counts", limit=7),
                             {"kind":"large", "size":8, "oid":blob})
        self.assertFalse(any("cat-file" in c.args[0] for c in run.call_args_list))

    def test_private_child_is_filtered_before_reading_either_version(self):
        (self.folder / "child").mkdir()
        self.write("child/doc", "before")
        self.git("add", "child")
        self.commit()
        self.write("child/.sciauto", "private")
        self.write("child/doc", "after")
        self.git("add", "-f", "child")
        rev = self.commit()
        (self.folder / "child/.sciauto").unlink()
        with patch.object(files, "content", wraps=files.content) as extract:
            with self.assertRaises(ValueError):
                self.read(rev, "child/doc")
        extract.assert_not_called()
        self.assertEqual(self.read(rev)["paths"], [])

    def test_new_project_boundary_during_read_prevents_further_access(self):
        (self.folder / "nested").mkdir()
        for value in ("before", "after"):
            self.write("nested/doc", value)
            self.git("add", "nested/doc")
            rev = self.commit()
        command = files.command_bytes
        reads = []
        def crossing(root, *args):
            data = command(root, *args)
            if args[0] == "cat-file":
                reads.append(data)
                self.write("nested/.sciauto", "private")
            return data
        with patch.object(files, "command_bytes", crossing):
            with self.assertRaises(ValueError):
                self.read(rev, "nested/doc")
        self.assertEqual(reads, [b"before"])
