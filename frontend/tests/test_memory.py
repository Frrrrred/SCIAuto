from contextlib import closing
from pathlib import Path
import sqlite3
from unittest.mock import patch

from tempfile import TemporaryDirectory
from unittest import TestCase

from local_backend import Library
import local_memory
from local_subagents import InvalidProfile
import local_turns
from workbench.project import Busy


class ProjectMemory(TestCase):
    def test_one_project_two_windows_and_prompt_consumption(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        library = Library(root, [])
        key = library.create("观测")["id"]
        other = library.create("独立")["id"]
        fields = dict(title="参考波段", description="测量约定", type="reference", body="波长使用 nm")
        row = library.save_memory(key, None, None, fields)
        self.assertEqual(library.memories(key)["entries"][0]["title"], fields["title"])
        self.assertEqual(library.memories(other)["entries"], [])
        for project_id in (key, other):
            with library.selected(project_id) as (project, lease, _):
                _, prompt = local_turns.context(project, lease, library.member_key, "请使用参考波段", [])
                self.assertNotIn(fields["body"],prompt)
                if project_id == key:
                    _, selected=local_turns.context(project,lease,library.member_key,"@memory:参考波段",[])
                    self.assertIn(fields["body"],selected)
        revised = library.save_memory(key, row["filename"], row["version"], fields | {"body":"波长使用 µm"})
        with self.assertRaises(Busy):
            library.drop_memory(key, row["filename"], row["version"])
        removed = library.drop_memory(key, row["filename"], revised["version"])
        self.assertEqual(removed, {"removed":True})
        self.assertEqual(library.memories(key)["entries"], [])

    def setUp(self):
        self.library = Library(Path(self.enterContext(TemporaryDirectory())), [])
        self.key = self.library.create("Memory checks")["id"]
        self.fields = dict(title="参考波段",description="测量",body="校准 🌌",type="reference")

    def test_field_contract_and_utf16_limits(self):
        invalid = [self.fields | {"extra":1}, self.fields | {"body":"中\x00文"},
                   self.fields | {"title":" "}, self.fields | {"body":"\t"},
                   self.fields | {"description":42},self.fields | {"type":"other"}]
        for field, limit in (("title",200),("description",500),("body",50000)):
            boundary = "🌌" * (limit // 2)
            with self.subTest(field=field):
                saved=self.library.save_memory(self.key,None,None,self.fields | {field:boundary})
                self.assertEqual(saved[field], boundary)
                self.assertIs(saved["hasFrontmatter"],True)
                fresh=self.library.memories(self.key)["entries"][0]
                self.assertEqual(fresh,saved)
                self.library.drop_memory(self.key,saved["filename"],saved["version"])
                invalid.append(self.fields | {field:boundary+"x"})
        for fields in invalid:
            with self.subTest(fields=list(fields)), self.assertRaises(InvalidProfile):
                self.library.save_memory(self.key,None,None,fields)
        self.assertEqual(self.library.memories(self.key)["entries"],[])

    def test_update_needs_both_identifiers(self):
        item=self.library.save_memory(self.key,None,None,self.fields)
        for name,version in ((item["filename"],None),(None,item["version"])):
            with self.subTest(name=name,version=version),self.assertRaises(InvalidProfile):
                self.library.save_memory(self.key,name,version,self.fields)
        self.assertEqual(self.library.memories(self.key)["entries"],[item])

    def test_authorization_and_change_share_the_write_lock(self):
        with self.library.selected(self.key) as (project,lease,_):
            original=project.authorize
            def check_reservation(db,actor,operation):
                original(db,actor,operation)
                with closing(sqlite3.connect(project.db,timeout=0,isolation_level=None)) as competitor:
                    with self.assertRaises(sqlite3.OperationalError) as exc:
                        competitor.execute("BEGIN IMMEDIATE")
                    self.assertEqual(exc.exception.sqlite_errorcode,sqlite3.SQLITE_BUSY)
            with patch.object(project,"authorize",check_reservation):
                item=local_memory.save(project,lease,None,None,self.fields)
                self.assertEqual(local_memory.remove(project,lease,item["filename"],item["version"]),{"removed":True})
