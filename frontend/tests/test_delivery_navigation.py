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

    def clone_chats(self):
        for _ in range(2):
            self.lib.new_chat(self.one)
        copy = self.lib.clone_project(self.one, "Alpha copy", include_history=True)["id"]
        ids = self.open_ids(self.one)
        self.assertEqual(self.open_ids(copy), ids)
        return copy, ids

    def open_ids(self, key):
        return [r["id"] for r in self.lib.open(key)["chats"]]

    def test_cloned_history_is_independent_in_navigation_archives_open_and_search(self):
        copy, (a,b) = self.clone_chats()
        self.lib.set_archived(self.one,a,True)
        self.lib = Library(self.root, [])
        self.assertEqual(self.open_ids(self.one), [b])
        self.assertEqual(self.open_ids(copy), [a,b])
        rows = self.lib.archives()["tasks"]
        self.assertEqual([(r["project"],r["id"]) for r in rows],[(self.one,a)])
        view = self.lib.navigation("")
        self.assertEqual({r["id"]:r["count"] for r in view["projects"]},{self.one:1,self.two:0,copy:2})
        title = next(r["title"] for r in view["tasks"] if r["id"]==a)
        self.assertEqual([r["project"] for r in self.lib.navigation(title)["tasks"] if r["id"]==a],[copy])
        self.lib.set_archived(copy,a,True)
        self.lib.set_archived(self.one,a,False)
        self.assertEqual(self.open_ids(copy),[b])
        self.assertEqual(self.open_ids(self.one),[a,b])

    def test_task_sort_disambiguates_both_ends_and_rejects_stale_or_ambiguous_ids(self):
        copy,(a,b) = self.clone_chats()
        with self.assertRaises((KeyError,ValueError)):
            self.lib.move_sidebar("tasks",b,a)
        with self.assertRaises(ValueError):
            self.lib.move_sidebar("tasks",b,a,123,123)
        parent_only = self.lib.new_chat(self.one)["id"]
        with self.assertRaises(KeyError):
            self.lib.move_sidebar("tasks",parent_only,a,copy,copy)
        self.lib.move_sidebar("tasks",b,a,copy,copy)
        self.lib = Library(self.root, [])
        self.assertEqual(self.open_ids(copy),[b,a])
        self.assertEqual([i for i in self.open_ids(self.one) if i!=parent_only],[a,b])
        for source,target in ((copy,None),(None,self.one),(copy,self.two),(copy,self.one),("missing",copy)):
            with self.assertRaises((KeyError,ValueError)):
                self.lib.move_sidebar("tasks",b,a,source,target)
        self.lib.set_archived(copy,None,True)
        with self.assertRaises((KeyError,ValueError)):
            self.lib.move_sidebar("tasks",a,b,copy,copy)
        self.lib.set_archived(copy,None,False)
        self.assertEqual(self.open_ids(copy),[b,a])

    def test_legacy_preference_is_preserved_until_explicit_override_in_one_project(self):
        import local_sidebar as sidebar
        copy,(a,b) = self.clone_chats()
        with sidebar.preferences(self.lib, True) as db:
            db.execute("INSERT INTO sidebar_items VALUES('tasks',?,0,1)",(b,))
        self.assertEqual(self.open_ids(self.one),[a])
        self.assertEqual(self.open_ids(copy),[a,b])
        self.assertEqual([r["project"] for r in self.lib.archives()["tasks"]],[self.one])
        self.assertEqual([r["project"] for r in self.lib.navigation("")["tasks"] if r["id"]==b],[copy])
        self.lib.move_sidebar("tasks",b,a,copy,copy)
        self.lib.set_archived(copy,b,True)
        self.lib.set_archived(self.one,b,False)
        self.assertEqual(self.open_ids(copy),[a])
        self.assertEqual(self.open_ids(self.one),[b,a])
        self.lib.set_archived(copy,b,False)
        self.assertEqual(self.open_ids(copy),[b,a])
        with sidebar.preferences(self.lib) as db:
            self.assertEqual(sidebar.states(db)[("tasks",b)],(0,True))

    def test_move_route_accepts_old_and_scoped_payloads_without_a_server(self):
        from types import SimpleNamespace
        from local_desktop_api import bind_desktop_routes
        from local_server import WorkbenchHandler
        routes = {}
        bind_desktop_routes(routes,self.lib)
        path = "/local/move-sidebar"
        move, keys = routes[path]
        old = dict(kind="projects",item=self.two,before=self.one)
        fake = SimpleNamespace(path=path,_json_object=lambda limit:dict(old))
        self.assertEqual(move(*WorkbenchHandler.arguments(fake,keys)),{"moved":self.two})
        copy,(a,b) = self.clone_chats()
        old.update(kind="tasks",item=b,before=a,project=copy,beforeProject=copy)
        self.assertEqual(move(*WorkbenchHandler.arguments(fake,keys)),{"moved":b})
        self.assertEqual(self.open_ids(copy),[b,a])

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
