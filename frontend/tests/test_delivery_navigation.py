import base64
import tempfile
import unittest
from pathlib import Path

from local_backend import Library


class DeliveryNavigation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib = Library(self.root, [])
        self.one, self.two = [self.lib.create(name)["id"] for name in ("Alpha", "Beta")]

    def visible(self, group):
        return [row["id"] for row in self.lib.navigation("")[group]]

    def test_sidebar_order_archive_and_restore_survive_restart(self):
        self.lib.move_sidebar("projects", self.two, self.one)
        self.assertEqual([self.two,self.one],self.visible("projects"))
        first, second = [self.lib.new_chat(self.one)["id"] for _ in range(2)]
        self.lib.move_sidebar("tasks",first,second)
        self.lib.set_archived(self.one,first,True)
        self.assertEqual([second],self.visible("tasks"))
        self.assertEqual([first],[r["id"] for r in self.lib.archives()["tasks"]])
        self.lib.set_archived(self.one,None,True)
        self.lib = Library(self.root, [])
        self.assertEqual([self.two],self.visible("projects"))
        self.assertFalse(self.visible("tasks"))
        self.lib.set_archived(self.one,None,False)
        self.lib.set_archived(self.one,first,False)
        self.assertEqual([first,second],[r["id"] for r in self.lib.open(self.one)["chats"]])
        self.assertEqual([self.two,self.one],self.visible("projects"))

    def test_stale_drop_target_preserves_current_sidebar(self):
        with self.assertRaises(KeyError):
            self.lib.move_sidebar("projects",self.two,"missing-target")
        self.assertEqual([self.one,self.two],self.visible("projects"))

    def test_binary_upload_uses_selected_folder_and_preserves_existing_file(self):
        nested=self.root/"Alpha"/"measurements"
        nested.mkdir()
        folder=self.lib.members(self.one,"measurements")["folder"]
        data=bytes(range(256))*2
        content=base64.b64encode(data).decode()
        result=self.lib.upload_member(self.one,folder,"sample.bin",content)
        self.assertEqual(len(data),result["size"])
        self.assertEqual(data,(nested/"sample.bin").read_bytes())
        with self.assertRaises(FileExistsError):
            self.lib.upload_member(self.one,folder,"sample.bin","AA==")
        with self.assertRaises(ValueError):
            self.lib.upload_member(self.one,folder,"../outside","AA==")
        with self.assertRaises(PermissionError):
            self.lib.upload_member(self.two,folder|{"path":""},"sample.bin","AA==")
        self.assertEqual(data,(nested/"sample.bin").read_bytes())
