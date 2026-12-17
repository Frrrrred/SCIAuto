"""The visible inventory is an actor preference, never a grant or a job selector."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from local_desktop_api import bind_desktop_routes


def ids(items):
    return [item["id"] for item in items]


class InventoryTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root, [])
        self.first, self.last = [self.lib.create(name)["id"] for name in ("Alpha", "Beta")]

    def check_visible(self, lib, expected):
        self.assertEqual(ids(lib.visible_projects()), expected)
        self.assertEqual(ids(lib.navigation("")["projects"]), expected)
        self.assertEqual(lib.ensure_default_project()["id"], expected[0])
        with lib.selected("default") as (project, _, _):
            self.assertEqual(project.id, expected[0])

    def test_reorder_archive_and_restart_keep_background_project_addressable(self):
        chat = self.lib.new_chat(self.last)["id"]
        self.assertEqual(self.lib.ensure_default_project()["id"], self.first)
        self.lib.move_sidebar("projects", self.last, self.first)
        self.check_visible(self.lib, [self.last, self.first])
        second = Library(self.root, [])
        self.check_visible(second, [self.last, self.first])
        self.lib.set_archived(self.last, None, True)
        for lib in (self.lib, second, Library(self.root, [])):
            self.check_visible(lib, [self.first])
            self.assertTrue(lib.open(self.last)["archived"])
            self.assertNotIn(chat, ids(lib.navigation("")["tasks"]))
            self.assertIn(chat, ids(lib._navigation("")["tasks"]))
            self.assertIn(self.last, ids(lib.projects()))
        self.lib.set_archived(self.last, None, False)
        self.check_visible(second, [self.last, self.first])

    def test_all_archived_default_name_is_not_reselected(self):
        for project in (self.last, self.first):
            self.lib.set_archived(project, None, True)
        created = self.lib.ensure_default_project("Alpha")
        self.assertEqual(created["title"], "Alpha-2")
        self.check_visible(self.lib, [created["id"]])
        self.assertEqual(set(ids(self.lib.archives()["projects"])), {self.first, self.last})

    def test_search_matches_non_matching_project_and_restores_archived_chat_count(self):
        personal = self.lib.new_personal_chat()
        chats = [self.lib.new_chat(self.first)["id"] for _ in range(2)]
        for cid in chats:
            self.lib.edit_task(self.first, cid, "唯一标题", False)
        self.lib.move_sidebar("tasks", *chats, self.first, self.first)
        self.lib.set_archived(self.first, chats[0], True)
        listing = self.lib.navigation("唯一标题")
        self.assertEqual(ids(listing["tasks"]), [chats[1]])
        self.assertEqual(listing["projects"], [])
        self.assertEqual(self.lib.navigation("Alpha")["projects"][0]["count"], 1)
        self.assertNotIn(personal["project"], ids(self.lib.visible_projects()))
        self.assertIn(personal["id"], ids(self.lib.navigation("")["tasks"]))
        self.lib.set_archived(self.first, chats[0], False)
        self.assertEqual(ids(self.lib.open(self.first)["chats"]), chats)

    def test_unavailable_projects_count_without_leaking_names(self):
        damaged = self.root / "private damaged" / ".sciauto"
        damaged.mkdir(parents=True)
        (damaged / "project.sqlite3").write_bytes(b"not sqlite")
        result = self.lib.navigation("")
        self.assertEqual(result["unavailableProjects"], 1)
        self.assertNotIn("private damaged", str(result))
        self.check_visible(self.lib, [self.first, self.last])

    def test_supervision_retains_reordered_archived_jobs_and_marks_sources_individually(self):
        live = self.lib.new_chat(self.last)["id"]
        hidden = self.lib.new_chat(self.first)["id"]
        personal = self.lib.new_personal_chat()
        self.lib.move_sidebar("projects", self.last, self.first)
        self.lib.set_archived(self.first, hidden, True)
        self.lib.set_archived(self.last, None, True)
        lib = Library(self.root, [])
        nav = lib.supervision_navigation()
        self.assertEqual(ids(nav["projects"]), [self.last, self.first])
        self.assertEqual([row["archived"] for row in nav["projects"]], [True, False])
        self.assertEqual({row["id"]: row["archived"] for row in nav["tasks"]},
                         {live:False, hidden:True, personal["id"]:False})
        self.assertNotIn("_clones", nav)
        self.assertTrue(lib.conversation(self.last, live)["archived"])
        self.assertTrue(lib.conversation(self.first, hidden)["archived"])
        lib.set_archived(self.last, None, False)
        lib.set_archived(self.first, hidden, False)
        self.assertFalse(lib.conversation(self.last, live)["archived"])
        self.assertEqual(ids(lib.navigation("")["tasks"]), [live, hidden, personal["id"]])

    def test_http_projects_exposes_visible_order_only_without_starting_services(self):
        from local_server import _configure_server
        self.lib.move_sidebar("projects", self.last, self.first)
        self.lib.new_personal_chat()
        with patch("local_health.Health"), patch("workbench.automations.start_scheduler"), patch("local_storage_check.preflight", return_value={}):
            server, _ = _configure_server(SimpleNamespace(server_port=0,request_quit=lambda:None), self.lib)
        projects, keys = server.routes["/local/projects"]
        self.assertEqual(keys, ())
        self.assertEqual(ids(projects()), [self.last, self.first])
        self.lib.set_archived(self.last, None, True)
        self.assertEqual(ids(projects()), [self.first])


class ProjectFolderTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(root, [])
        self.project = self.lib.create("实验 1")
        self.pid = self.project["id"]
        self.env = self.enterContext(patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="0", SCIAUTO_BIND_HOST="127.0.0.1"))
        self.launch = self.enterContext(patch("local_host_worker._show_directory", create=True))

    def test_project_only_route_uses_authorized_path_and_retains_worker_probe(self):
        routes = {}
        bind_desktop_routes(routes, self.lib)
        run, keys = routes["/local/open-project-folder"]
        self.assertEqual(keys, ("project",))
        with patch.object(self.lib, "host_reader", return_value="test") as worker:
            self.assertEqual(run(self.pid), {"project":self.pid, "requested":True})
            worker.assert_not_called()
            self.launch.assert_called_once_with(Path(self.project["workdir"]))
            self.assertEqual(self.lib.open_host_project(self.pid)["worker"]["state"], "verified")
            self.launch.assert_called_once()

    def test_unbound_container_invalid_or_ambiguous_ids_never_launch(self):
        for key in ("", "default", "f"*32, "../wrong", {"id":self.pid}):
            with self.subTest(key=key), self.assertRaises((ValueError, KeyError)):
                self.lib.open_project_folder(key)
        for flag in ({"SCIAUTO_CONTAINER_MODE":"1"}, {"SCIAUTO_BIND_HOST":"0.0.0.0"}):
            with patch.dict(os.environ, **flag), self.assertRaisesRegex(ValueError, "本机"):
                self.lib.open_project_folder(self.pid)
        self.launch.assert_not_called()

    def test_os_error_is_actionable_and_redacted(self):
        self.launch.side_effect = OSError("secret path")
        with self.assertRaisesRegex(ValueError, "文件管理器") as caught:
            self.lib.open_project_folder(self.pid)
        self.assertNotIn("secret path", str(caught.exception))


class DesktopLauncherTests(TestCase):
    def test_platform_openers_receive_only_one_bound_directory_without_shell(self):
        from local_host_worker import _show_directory
        path = Path("实验 1")
        with patch("sys.platform","win32"), patch.object(os,"startfile",create=True) as launch:
            _show_directory(path)
            launch.assert_called_once_with(str(path),"open")
        for platform, executable in [("linux","/usr/bin/xdg-open"),("darwin","/usr/bin/open")]:
            with patch("sys.platform",platform), patch.dict(os.environ,DISPLAY="test"), patch("subprocess.run") as run:
                _show_directory(path)
                self.assertEqual(run.call_args.args[0], [executable,str(path)])
                self.assertTrue(run.call_args.kwargs["check"])
                self.assertFalse(run.call_args.kwargs.get("shell"))
        with patch("sys.platform","linux"), patch.dict(os.environ,DISPLAY="",WAYLAND_DISPLAY=""), patch("subprocess.run") as run:
            with self.assertRaisesRegex(ValueError,"文件管理器"):
                _show_directory(path)
            run.assert_not_called()
