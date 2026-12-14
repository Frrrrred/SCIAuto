import os
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from local_backend import Library
from workbench.project import Busy


class EditConflictTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib=Library(root,[]); self.key=self.lib.create("analysis")["id"]
        self.chat=self.lib.new_chat(self.key)["id"]; self.path=root/"analysis"/"notes.txt"
        self.path.write_bytes(b"\xef\xbb\xbfA\r\n12\r\n")
        self.item=next(x for x in self.lib.members(self.key,"")["items"] if x["name"]=="notes.txt")

    def test_same_bytes_size_timestamp_conflict_and_two_explicit_comparisons(self):
        from local_edit_conflict import ChangedFile
        initial=self.lib.edit_source(self.key,self.chat,self.item)
        st=self.path.stat()
        self.path.write_bytes(b"\xef\xbb\xbfA\r\n13\r\n");os.utime(self.path,ns=(st.st_atime_ns,st.st_mtime_ns))
        draft="A\n25\n"
        def save(item,sha):
            return self.lib.edit_save(self.key,self.chat,item,sha,draft,uuid4().hex)
        with self.assertRaises(ChangedFile):save(self.item,initial["sha"])
        first=self.lib.edit_compare(self.key,self.chat,self.item["path"],initial["origin"],draft)
        self.assertFalse(first["replaced"]);self.assertEqual("A\r\n13\r\n",first["text"])
        self.assertEqual((1,1),(first["diff"]["removed"],first["diff"]["added"]))
        self.path.write_bytes(b"\xef\xbb\xbfA\r\n14\r\n")
        with self.assertRaises(ChangedFile):save(first["item"],first["sha"])
        final=self.lib.edit_compare(self.key,self.chat,self.item["path"],initial["origin"],draft)
        result=save(final["item"],final["sha"])
        self.assertEqual(b"\xef\xbb\xbfA\r\n25\r\n",self.path.read_bytes())
        self.assertEqual("\ufeffA\r\n14\r\n",self.lib.edit_version(self.key,self.chat,result["id"],"before")["text"])

    def test_atomic_external_replacement_and_scoped_compare(self):
        initial=self.lib.host_edit_source(self.key,self.item);draft="keep draft\n"
        temp=self.path.with_suffix(".tmp");temp.write_bytes(b"atomic\n");temp.replace(self.path)
        with self.assertRaises(Busy):self.lib.host_edit_save(self.key,self.item,initial["sha"],draft,uuid4().hex)
        with self.assertRaises(PermissionError):self.lib.edit_compare(self.key,self.chat,self.item["path"],initial["origin"],draft)
        with self.assertRaises(PermissionError):self.lib.host_edit_compare(self.key,"other.txt",initial["origin"],draft)
        now=self.lib.host_edit_compare(self.key,self.item["path"],initial["origin"],draft)
        self.assertTrue(now["replaced"]);self.assertEqual(b"atomic\n",self.path.read_bytes())
        identity=uuid4().hex
        result=self.lib.host_edit_save(self.key,now["item"],now["sha"],draft,identity)
        self.assertEqual(result,self.lib.host_edit_save(self.key,now["item"],now["sha"],draft,identity))
        with self.lib.selected(self.key) as (project,_,_),project.transaction() as db:
            row=db.execute("SELECT before,after,status FROM host_file_changes WHERE id=?",(identity,)).fetchone()
            self.assertEqual((b"atomic\n",b"keep draft\n","done"),tuple(row))
        self.assertEqual([],self.lib.conversation(self.key,self.chat)["fileChanges"])

    def test_missing_and_binary_refuse_comparison_without_writing(self):
        origin=self.lib.host_edit_source(self.key,self.item)["origin"]
        self.path.rename(self.path.with_suffix(".bak"))
        with self.assertRaises(PermissionError):self.lib.host_edit_compare(self.key,self.item["path"],origin,"draft")
        raw=b"\0\1\2";self.path.write_bytes(raw)
        with self.assertRaises(ValueError):self.lib.host_edit_compare(self.key,self.item["path"],origin,"draft")
        self.assertEqual(raw,self.path.read_bytes())

    def test_intervening_write_after_prepare_permanently_closes_intent(self):
        from unittest.mock import patch
        from local_file_changes import Editor
        initial=self.lib.edit_source(self.key,self.chat,self.item)
        identity=uuid4().hex
        with patch.object(Editor,"apply",side_effect=RuntimeError("interrupted")), self.assertRaises(RuntimeError):
            self.lib.edit_save(self.key,self.chat,self.item,initial["sha"],"draft",identity)
        original=self.path.read_bytes()
        self.path.write_bytes(b"intervening")
        with self.assertRaises(Busy):self.lib.edit_apply(self.key,self.chat,identity)
        self.assertEqual(b"intervening",self.path.read_bytes())
        self.path.write_bytes(original)
        with self.assertRaises(Busy):self.lib.edit_apply(self.key,self.chat,identity)
        self.assertEqual(original,self.path.read_bytes())
        record=self.lib.conversation(self.key,self.chat)["fileChanges"]
        self.assertEqual([(identity,"conflict")],[(r["id"],r["status"]) for r in record])
