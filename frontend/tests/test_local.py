from pathlib import Path
import tempfile
import unittest

from local_backend import Library


class LocalRouteTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = Library(self.root, [])

    def test_reopen_reads_the_same_project_and_conversation(self):
        project = self.library.create("科研工程")
        opened = self.library.open(project["id"])
        self.assertEqual([], opened["chats"])
        chat = self.library.new_chat(project["id"])
        restarted = Library(self.root, [])
        self.assertEqual(project["id"], restarted.projects()[0]["id"])
        self.assertEqual(chat["id"], restarted.open(project["id"])["chats"][0]["id"])
        self.assertEqual([], restarted.history(project["id"], chat["id"])["messages"])

    def test_unknown_project_and_foreign_chat_are_refused(self):
        a, b = self.library.create("A"), self.library.create("B")
        chat = self.library.new_chat(a["id"])
        with self.assertRaises(PermissionError):
            self.library.history(b["id"], chat["id"])
        with self.assertRaises(KeyError):
            self.library.open("../elsewhere")
        with self.assertRaises(ValueError):
            self.library.create("../elsewhere")

    def test_damaged_neighbour_does_not_hide_a_healthy_project(self):
        healthy = self.library.create("有效")
        broken = self.root / "损坏" / ".sciauto"
        broken.mkdir(parents=True)
        (broken / "project.sqlite3").write_bytes(b"damaged fixture")
        self.assertEqual([healthy], self.library.projects())
        self.assertEqual(healthy["id"], self.library.open(healthy["id"])["id"])

    def test_explicit_projects_and_reserved_windows_names(self):
        registered = self.library.create("工作")
        (self.root/"not-a-project").mkdir()
        self.assertEqual([self.root/"工作"], self.library.directories())
        self.assertEqual([registered],self.library.projects())
        alternate = Library(self.root/"more"/"libraries"/"projects",[registered["workdir"]])
        self.assertEqual([registered], alternate.projects())
        with self.assertRaises(FileNotFoundError):
            Library(self.root,[self.root/"missing"])
        for name in ("NUL","file.","file ","bad/name"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.library.create(name)
