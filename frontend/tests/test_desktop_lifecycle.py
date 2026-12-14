"""Repeated, isolated desktop starts use real sockets, storage and scheduler threads."""
from contextlib import contextmanager
from functools import partial
import gc
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch
import weakref

import local_server
from local_backend import Library
from workbench import automations
from frontend.tests.desktop_soak import fixture_library, rpc
from sciauto.messages import TARGET_MODEL
from workbench.jobs import Jobs


class ResourceChecks(unittest.TestCase):
    def test_process_role_memory_uses_birth_and_counts_restarts_and_unknowns(self):
        from frontend.tests.desktop_soak import role_usage
        def child(pid, birth, mib):
            return dict(pid=pid, birth=birth, private=mib*2**20)
        rows = [dict(seconds=i, children=[child(3, 10, 4), child(5, 12, 3),
                child(7, 42 if i < 5 else 99, i), child(8, 50, 2)]) for i in range(9)]
        roles = ["process 3 10 Renderer", "process 3 10 Renderer", "process 5 12 Renderer",
                 "process 7 42 Gpu", "process 7 99 Utility", "process 8 48 Browser"]
        report = role_usage(rows, roles, 1)
        self.assertEqual(report["Renderer"], dict(firstMiB=7, lastMiB=7, deltaMiB=0))
        self.assertEqual(report["Gpu"], dict(firstMiB=2.5, lastMiB=0, deltaMiB=-2.5))
        self.assertEqual(report["Utility"], dict(firstMiB=0, lastMiB=6.5, deltaMiB=6.5))
        self.assertEqual(report["Unknown"]["lastMiB"], 2)
        self.assertNotIn("Browser", report)
        self.assertEqual(role_usage(rows, roles, 2), {})
        with self.assertRaisesRegex(ValueError, "conflict"):
            role_usage(rows, [*roles, "process 3 10 Gpu"], 1)

    def test_heap_tail_reports_only_contiguous_post_warmup_samples_linked_to_both_passes(self):
        from frontend.tests.desktop_soak import WORKSPACES, heap_tail
        def reading(cycle, path="/"):
            return dict(path=path, before=500+cycle, used=200+cycle, nodes=23, listeners=7, documents=1)
        def status(n):
            return dict(cycles=n, profiles=[[reading(i,p) for p in WORKSPACES] for i in (4,n)],
                        heapTail=[dict(cycle=i, **reading(i)) for i in range(max(n-15,4), n+1)])
        for n in (5, 13, 19, 46):
            rows = heap_tail(status(n))
            self.assertEqual([r["cycle"] for r in rows], list(range(max(n-15,4),n+1)))
            self.assertEqual(rows[-1]["used"], 200+n)
        for field, value in (("cycle", 4), ("used", True), ("before",-1), ("documents", None), ("path","/hosts")):
            changed = status(21)
            changed["heapTail"][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                heap_tail(changed)
        for index in (0,-1):
            changed = status(9)
            changed["heapTail"][index]["used"] += 1
            with self.assertRaises(ValueError):
                heap_tail(changed)
        with self.assertRaises(ValueError):
            heap_tail(dict(status(50),heapTail=[]))

    @unittest.skipUnless(os.name == "nt", "Windows process counters")
    def test_observe_live_renderer_and_verify_shutdown_without_optional_packages(self):
        import subprocess
        import sys
        from frontend.tests import win_metrics
        with subprocess.Popen([sys.executable, "-I", "-B", "-c", "input()"], stdin=subprocess.PIPE) as child:
            try:
                row, identities = win_metrics.sample(os.getpid())
                for key in ("host_handles", "window_handles", "threads", "webview_mib", "webview_processes"):
                    self.assertGreater(row[key], 0, row)
                for key in ("host_private_mib", "window_private_mib", "webview_private_mib"):
                    self.assertGreater(row[key], 0)
                self.assertEqual(len(row["children"]), len(identities))
                self.assertEqual(row["webview_private_mib"], round(sum(m["private"] for m in row["children"]) / 2**20))
                self.assertEqual(row["webview_mib"], round(sum(m["rss"] for m in row["children"]) / 2**20))
                self.assertGreater(row["window_modules"], 0)
                self.assertGreaterEqual(row["ime_modules"], 0)
                self.assertIsInstance(row["text_input"], bool)
                self.assertIsInstance(row["ui_automation"], bool)
                active = {item for item in identities if item[0] == child.pid}
                self.assertEqual(len(active), 1)
                self.assertEqual(win_metrics.survivors(active, timeout=0), active)
                self.assertFalse(win_metrics.survivors({(child.pid, 0)}, timeout=0))
            finally:
                child.communicate(input=b"\n", timeout=5)
        self.assertFalse(win_metrics.survivors(active, timeout=0))

    @unittest.skipUnless(os.name == "nt", "Windows process counters")
    def test_component_counts_do_not_expose_names_or_paths(self):
        from frontend.tests.win_metrics import _components
        flags = _components(["FIRST.IME", "another.ime", "not.ime.dll", "TextInputFramework.dll",
                             "UIAUTOMATIONCORE.DLL", "private.dll"])
        self.assertEqual(flags, dict(window_modules=6, ime_modules=2, text_input=True, ui_automation=True))

    def test_a_component_change_cannot_hide_growth_within_an_earlier_period(self):
        from frontend.tests.desktop_soak import LIMITS, check_resources
        rows = [dict(dict.fromkeys(LIMITS, 10), seconds=i*10, ime_modules=i//8,
                     webview_mib=450 if 4 <= i < 8 else 200) for i in range(16)]
        with patch("sys.stdout", new_callable=io.StringIO):
            with self.assertRaisesRegex(RuntimeError, "webview_mib"):
                check_resources(rows, 0)

    def test_page_profiles_require_two_complete_passes_measuring_live_and_retained_heap(self):
        from frontend.tests.desktop_soak import WORKSPACES, page_deltas
        def point(path, used):
            return dict(path=path, before=used+10, used=used, nodes=60, listeners=4, documents=1)
        first = [point(path, 150) for path in WORKSPACES]
        last = [point(path, 180) for path in WORKSPACES]
        changes = page_deltas([first, last])
        self.assertEqual(set(changes), set(WORKSPACES))
        self.assertEqual(changes["/manuscript"]["used"], 30)
        self.assertEqual(changes["/lab"]["nodes"], 0)
        for invalid in ([first], [first, last[:-1]], [first, first[:-1]+[first[0]]],
                        [first, [dict(row, used=None) for row in last]],
                        [first, [dict(row, listeners=-1) for row in last]]):
            with self.assertRaises(ValueError):
                page_deltas(invalid)

    def test_component_changes_do_not_reset_limits_or_mask_late_growth(self):
        from frontend.tests.desktop_soak import check_resources
        rows = [dict(seconds=i * 10, host_handles=300, threads=10, host_mib=50,
                     window_handles=500 if i < 8 else 835, window_mib=95, webview_mib=500,
                     ime_modules=0 if i < 8 else 2, text_input=i >= 8, ui_automation=False)
                for i in range(24)]
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            with self.assertRaisesRegex(RuntimeError, "window_handles"):
                check_resources(rows, 0)
            self.assertIn("component change", output.getvalue())
            self.assertIn("335", output.getvalue())
            # The first sample group is already high. A later recovery and renewed leak must be detected.
            for row in rows[:8]:
                row["window_handles"] = 900
            for row in rows[-4:]:
                row["window_handles"] += 49
            with self.assertRaisesRegex(RuntimeError, "window_handles"):
                check_resources(rows, 0)

    def test_startup_gains_do_not_hide_late_growth_or_missing_samples(self):
        from frontend.tests.desktop_soak import check_resources
        rows = [dict(seconds=i * 10, host_handles=300, threads=10, host_mib=50,
                     window_handles=600 if i < 10 else 800, window_mib=95, webview_mib=500)
                for i in range(40)]
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            with self.assertRaisesRegex(RuntimeError, "window_handles"):
                check_resources(rows, 30)
            check_resources(rows, 120)
            self.assertIn("early-to-final", output.getvalue())
            with self.assertRaisesRegex(RuntimeError, "Insufficient"):
                check_resources(rows[:16], 120)
            for row in rows[-4:]:
                row["window_handles"] += 49
            with self.assertRaisesRegex(RuntimeError, "window_handles"):
                check_resources(rows, 120)


class DesktopLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, SCIAUTO_BIND_HOST="127.0.0.1"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.site = self.root / "site"
        self.site.mkdir()
        (self.site / "index.html").write_text("test")

    def test_public_methods_use_explicit_routes_and_fail_on_ambiguous_bindings(self):
        from local_desktop_api import bind_desktop_routes
        lib = Library(self.root / "projects", [])
        lib.unlisted = Mock()
        routes = {}
        bind_desktop_routes(routes, lib)
        self.assertEqual(routes["/local/edit-task"], (lib.edit_task, ("project","chat","title","pinned")))
        self.assertIs(routes["/local/skill-install"][0].__func__, Library.install_skill)
        for private in ("unlisted", "stream-events", "checked-skill", "public-supplement", "submit-gpu"):
            self.assertNotIn("/local/" + private, routes)
        for path, (method, fields) in routes.items():
            self.assertEqual(len(fields), len(set(fields)), path)
            self.assertIs(method.__self__, lib)
        with self.assertRaises(ValueError):
            bind_desktop_routes(routes, lib)

    def test_failure_in_one_device_still_releases_other_devices_and_listener_once(self):
        srv = local_server.DesktopServer(("127.0.0.1", 0), local_server.WorkbenchHandler)
        self.addCleanup(srv.socket.close)
        srv.closing = Mock()
        srv.terminals, srv.remote_terminals, srv.gui_views = Mock(), Mock(), Mock()
        srv.notebooks, srv.document_devices = Mock(), Mock()
        srv.terminals.close_all.side_effect = OSError("fixture")
        with self.assertRaisesRegex(OSError, "fixture"):
            srv.server_close()
        self.assertEqual(srv.socket.fileno(), -1)
        srv.server_close()
        for device in (srv.terminals, srv.remote_terminals, srv.gui_views, srv.notebooks):
            device.close_all.assert_called_once()
        srv.document_devices.close.assert_called_once()

    def test_startup_failure_releases_bound_listener(self):
        lib = Library(self.root / "projects", [])
        srv = local_server.desktop_socket(self.site, lib, 0)
        self.addCleanup(srv.socket.close)
        with patch.object(local_server, "desktop_socket", return_value=srv), \
                patch.object(automations, "start_scheduler", side_effect=RuntimeError("fixture")), \
                self.assertRaisesRegex(RuntimeError, "fixture"):
            local_server.server_for(self.site, lib)
        self.assertEqual(srv.socket.fileno(), -1)
        self.assertTrue(lib.live.closing.is_set())

    def test_quit_waits_for_one_shutdown_before_closing_socket(self):
        srv = local_server.DesktopServer(("127.0.0.1", 0), local_server.WorkbenchHandler)
        self.addCleanup(srv.socket.close)
        srv.closing = Event()
        started, release, finished = Event(), Event(), Event()
        def stop():
            started.set()
            release.wait(3)
            finished.set()
        with patch.object(srv, "shutdown", side_effect=stop) as shutdown:
            srv.request_quit()
            self.assertTrue(started.wait(2))
            srv.request_quit()
            closer = Thread(target=srv.server_close)
            closer.start()
            try:
                closer.join(.1)
                self.assertTrue(closer.is_alive())
                self.assertGreaterEqual(srv.socket.fileno(), 0)
            finally:
                release.set()
                closer.join(3)
            self.assertTrue(finished.is_set())
            self.assertFalse(closer.is_alive())
            self.assertEqual(srv.socket.fileno(), -1)
            shutdown.assert_called_once()

    @contextmanager
    def running(self, lib):
        srv, url = local_server.server_for(self.site, lib)
        with srv:
            self.assertIs(srv._automation_scheduler, automations.start_scheduler(lib))
            worker = Thread(target=srv.serve_forever, kwargs={"poll_interval": .01})
            worker.start()
            try:
                yield srv, url
            finally:
                srv.shutdown()
                worker.join(5)
        self.assertFalse(worker.is_alive() or srv._automation_scheduler.is_alive() or srv.active_requests)
        self.assertEqual(srv.socket.fileno(), -1)

    def restart(self, previous):
        lib = Library(self.root / "projects", [])
        with self.running(lib) as (srv, url):
            origin, token = url.split("/#")
            self.assertIsInstance(rpc(srv, url, "projects"), list)
            if previous:
                client = HTTPConnection(*srv.server_address, timeout=5)
                try:
                    client.request("POST", "/local/projects", "{}", {"Origin": origin,
                                   "Authorization": "Bearer " + previous, "Content-Type": "application/json"})
                    response = client.getresponse()
                    self.assertEqual(response.status, 403)
                    self.assertIn("error", json.loads(response.read()))
                finally:
                    client.close()
        return token, weakref.ref(lib)

    def exercise_conversations(self, projects, rounds):
        options = {"effort": "low", "mode": "solo"}
        chats = []
        with patch.object(Jobs, "_request") as provider:
            with self.running(fixture_library(self.root)) as server:
                call = partial(rpc, *server)
                for i in range(projects):
                    pid = call("create", name=f"Fixture {i}")["id"]
                    scope = dict(project=pid, chat=call("new-chat", project=pid)["id"])
                    chosen = dict(**scope, model=TARGET_MODEL, version=call("models", **scope)["version"])
                    call("choose", **chosen)
                    call("options", **chosen, options=options)
                    chats.append((scope, dict(**chosen, options=options), []))

            for turn in range(rounds + 1):
                with self.running(fixture_library(self.root)) as server:
                    call = partial(rpc, *server)
                    for i, (scope, body, history) in enumerate(chats):
                        if turn:
                            self.assertEqual(call("send-turn", **body)["status"], "done")
                            snap = call("conversation", **scope)
                            self.assertEqual([m["content"] for m in snap["messages"]], history)
                            self.assertEqual(snap["messages"][-2]["files"], body["files"])
                            self.assertEqual(snap["options"], options)
                        if turn == rounds:
                            continue
                        n = turn * projects + i + 1
                        body.update(intent=f"{n:032x}", prompt=f"Question {n}",
                                    files=[dict(name="sample.md", text=f"Fixture {n}")])
                        history.extend([body["prompt"], f"Answer {n}"])
                        provider.return_value = ("end_turn", [dict(type="text", text=history[-1])])
                        for _ in range(2):
                            self.assertEqual(call("send-turn", **body)["status"], "done")
                        self.assertEqual(provider.call_count, n)
            self.assertEqual(provider.call_count, projects * rounds)

    def test_duplicate_submission_after_restart_preserves_history_and_attachments(self):
        self.exercise_conversations(projects=2, rounds=2)

    def test_project_delegation_checks_profile_version_and_reopens_once_after_restart(self):
        from workbench.subagent_profiles import builtin_profiles

        provider = self.enterContext(patch.object(Jobs, "_request", side_effect=AssertionError("unexpected model call")))
        with self.running(fixture_library(self.root)) as server:
            call = partial(rpc, *server)
            project = call("create", name="委派测试")["id"]
            parent = call("new-chat", project=project)["id"]
            snapshot = partial(call, "lab-resources", project=project, op="r14-context-rail",
                               args={"action": "snapshot", "chat": parent})
            builtin_names = set(builtin_profiles())
            fields = dict(name="校对员", description="核对引用", prompt="检查引用。", skills=[], mcpServers=[])
            original = call("save-subagent", project=project, filename=None, version=None, fields=fields)
            agents = snapshot()["agents"]
            self.assertEqual([p["name"] for p in agents["customAgents"]["items"]], [fields["name"]])
            self.assertCountEqual([p["name"] for p in agents["builtinProfiles"]], builtin_names)
            self.assertEqual(next(p["label"] for p in agents["builtinProfiles"] if p["name"] == "stats-reviewer"),
                             "统计与实验设计")

            fields = fields | {"name": "literature-reviewer", "prompt": "核对每处引用的页码。"}
            self.assertIn(fields["name"], builtin_names)
            updated = call("save-subagent", project=project, filename=original["filename"],
                           version=original["version"], fields=fields)
            agents = snapshot()["agents"]
            self.assertCountEqual([p["name"] for p in agents["builtinProfiles"]], builtin_names - {fields["name"]})
            profile, = agents["customAgents"]["items"]
            self.assertEqual(profile["name"], fields["name"])
            self.assertEqual(profile["filename"], original["filename"])
            self.assertEqual(profile["version"], updated["version"])
            self.assertNotEqual(profile["version"], original["version"])
            request = dict(project=project, chat=parent, profile=profile["filename"], intent="a" * 32,
                           version=profile["version"], objective="核对第三章引用")
            with self.assertRaisesRegex(RuntimeError, "'delegate', 409"):
                call("delegate", **(request | {"version": original["version"]}))
            child = call("delegate", **request)
            self.assertEqual(child["project"], project)
            self.assertNotEqual(child["id"], parent)

        with self.running(fixture_library(self.root)) as server:
            call = partial(rpc, *server)
            self.assertEqual(call("delegate", **request), child)
            with self.assertRaisesRegex(RuntimeError, "'delegate', 409"):
                call("delegate", **(request | {"objective": "检查摘要"}))
            delegate, = call("conversation", project=project, chat=parent)["delegates"]
            self.assertEqual(delegate["id"], child["id"])
            self.assertCountEqual([row["id"] for row in call("open", project=project)["chats"]], [parent, child["id"]])
            opened = call("conversation", project=project, chat=child["id"])
            self.assertEqual((opened["project"], opened["id"]), (project, child["id"]))
            self.assertEqual(opened["assignment"], dict(parent=parent, name=fields["name"],
                                                        version=profile["version"], objective=request["objective"]))
            self.assertEqual(opened["messages"], [])
        provider.assert_not_called()

    def test_restarts_release_libraries_and_reject_stale_sessions(self):
        previous, refs = None, []
        for _ in range(8):
            previous, ref = self.restart(previous)
            refs.append(ref)
        gc.collect()
        self.assertEqual(sum(ref() is not None for ref in refs), 0)
