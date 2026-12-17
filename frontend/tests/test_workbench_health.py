"""Exercise the real authenticated loopback boundary, without a model or a desktop profile."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from frontend.tests import test_local_http
import local_assets
import renderer


def tree(path):
    return {p.relative_to(path): sha256(p.read_bytes()).digest() for p in path.rglob("*") if p.is_file()}


class WorkbenchHealth(unittest.TestCase):
    setUp = test_local_http.DesktopHTTPTests.setUp
    request = test_local_http.DesktopHTTPTests.request

    def read(self, **data):
        status, report = self.request("POST", "/local/health", data)
        self.assertEqual(status, 200, report)
        self.assertEqual(report["schemaVersion"], 1)
        self.assertEqual([x["id"] for x in report["layers"]],
                         "process listener protocol api auth ready business consistency".split())
        self.assertEqual(report["port"], self.server.server_port)
        return report

    def test_authenticated_read_without_project_has_no_side_effects(self):
        self.assertEqual(self.request("POST", "/local/health", {}, Authorization="")[0], 403)
        self.assertEqual(self.request("POST", "/local/health", {}, Origin="http://other.invalid")[0], 403)
        for data in ({"url":"http://localhost"}, {"project":"../x"}, {"build":"private-value"}):
            self.assertEqual(self.request("POST", "/local/health", data)[0], 400)
        lib = self.server.library
        before = tree(lib.root)
        with patch.dict(os.environ, {"HTTPS_PROXY":"http://secret-name:secret-pass@private.invalid:1234",
                                     "NO_PROXY":"other.invalid"}), patch.object(lib, "selected", side_effect=AssertionError):
            report = self.read(project=None)
        self.assertEqual(tree(lib.root), before)
        self.assertIsNone(report["lastSuccessAt"])
        self.assertEqual(report["layers"][-1]["status"], "unknown")
        self.assertNotEqual(report["status"], "ok")
        self.assertNotRegex(json.dumps(report), "secret-|private.invalid|other.invalid|Authorization|Bearer")
        self.assertEqual(self.component(report,"proxy")["status"], "warning")

    def component(self, report, key):
        return next(c for c in report["components"] if c["id"]==key)

    def test_wheel_metadata_must_belong_to_running_service(self):
        from local_build_identity import installed_version
        from importlib import metadata
        path = self.server.library.root.parent / "site/index.html"
        dist = SimpleNamespace(version="3.12.1", locate_file=lambda _: path)
        with patch.object(metadata, "distribution", return_value=dist):
            self.assertEqual(installed_version(path), dist.version)
            self.assertIsNone(installed_version(Path(__file__)))
            dist.version = "credentials/private"
            self.assertIsNone(installed_version(path))
        with patch.object(metadata, "distribution", side_effect=metadata.PackageNotFoundError):
            self.assertIsNone(installed_version(path))

    def test_identity_rejections_do_not_open_the_database(self):
        project = self.server.library.create("身份核验")["id"]
        with patch("local_health_project.sqlite3.connect", side_effect=AssertionError):
            for name, value in (("file_owner", "wrong"), ("is_reparse_or_link", True)):
                with self.subTest(check=name), patch("local_health_project."+name, return_value=value):
                    result = self.read(project=project)
                    self.assertEqual(result["layers"][-2]["status"], "error")
                    self.assertIsNone(result["lastSuccessAt"])

    def test_scope_is_read_only_and_last_known_success_is_not_a_current_result(self):
        lib = self.server.library
        p = lib.create("只读 检查")
        dbfile = Path(p["workdir"])/".sciauto/project.sqlite3"
        before = tree(lib.root)
        with patch.object(lib, "selected", side_effect=AssertionError), patch.object(lib, "projects", side_effect=AssertionError):
            success = self.read(project=p["id"])
        self.assertEqual([x["status"] for x in success["layers"]], ["ok"] * 8)
        self.assertEqual(success["lastSuccessAt"], success["checkedAt"])
        self.assertEqual(tree(lib.root), before)
        db = sqlite3.connect(dbfile)
        try:
            db.execute("BEGIN EXCLUSIVE")
            start = time.monotonic()
            locked = self.read(project=p["id"])
            self.assertLess(time.monotonic() - start, 3)
            self.assertEqual(locked["layers"][-2]["status"], "error")
            self.assertIn("占用", locked["layers"][-2]["detail"])
            self.assertEqual(locked["lastSuccessAt"], success["lastSuccessAt"])
            db.rollback()
            db.execute("DELETE FROM grants")
            db.commit()
            denied = self.read(project=p["id"])
            self.assertNotEqual(denied["status"], "ok")
            self.assertIsNone(denied["lastSuccessAt"])
            self.assertEqual(denied["layers"][-1]["status"], "unknown")
        finally:
            db.close()

    def test_unresolved_job_and_broken_reference_are_distinct(self):
        lib = self.server.library
        p = lib.create("核验")
        db = sqlite3.connect(Path(p["workdir"])/".sciauto/project.sqlite3")
        self.addCleanup(db.close)
        db.execute("INSERT INTO chats SELECT 'chat',sid,NULL,'synthetic' FROM grants")
        db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) "
                   "SELECT 'run','chat',sid,generation,'test','private-row','unknown' FROM grants")
        db.commit()
        report = self.read(project=p["id"])
        self.assertEqual(report["layers"][-1]["status"],"warning")
        self.assertNotIn("private-row", json.dumps(report))
        self.assertIsNone(report["lastSuccessAt"])
        db.execute("DELETE FROM chats")
        db.commit()
        self.assertEqual(self.read(project=p["id"])["layers"][-1]["status"],"error")

    def test_web_build_and_desktop_compatibility(self):
        report = self.read(build="a"*64, desktopVersion="99.1.0", desktopBuild="3"*64)
        self.assertEqual(self.component(report,"desktop")["status"],"warning")
        self.assertNotEqual(self.component(report,"frontend")["status"],"ok")
        self.assertNotEqual(report["status"],"ok")
        files = local_assets.open_shell_files()
        page = files.pop("index.html").decode()
        self.assertNotIn("localStorage.clear()",page)
        self.assertNotIn("err.message",page)
        tag = re.search(r'name="sciauto-build" content="([0-9a-f]{64})"',page)
        self.assertIsNotNone(tag)
        self.assertEqual(tag[1], renderer.tree_id({k:renderer.sha(v) for k,v in files.items()}))

    def test_known_startup_failure_and_changed_service_must_not_pass(self):
        lib = self.server.library
        project = lib.create("就绪检查")["id"]
        with patch.object(lib, "storage_preflight", {"status": "error", "detail": "private-dir"}):
            failed = self.read(project=project)
            self.assertEqual(failed["layers"][5]["status"], "error")
            self.assertIsNone(failed["lastSuccessAt"])
            self.assertNotIn("private-dir", json.dumps(failed))
        with patch.object(lib, "storage_preflight", None):
            self.assertEqual(self.read(project=project)["layers"][5]["status"], "unknown")
        with patch("local_build_identity._hash", return_value="changed"):
            stale = self.read(project=project)
            self.assertEqual(self.component(stale, "service")["status"], "error")
            self.assertEqual(stale["status"], "error")
            self.assertIsNone(stale["lastSuccessAt"])
        with patch("local_build_identity._hash", return_value=None):
            unreadable = self.read(project=project)
            self.assertNotEqual(unreadable["status"], "ok")
            self.assertIsNone(unreadable["lastSuccessAt"])

    def test_unconfirmed_result_check_does_not_read_approval_bodies(self):
        project = self.server.library.create("缺回执")
        db = sqlite3.connect(Path(project["workdir"])/".sciauto/project.sqlite3")
        self.addCleanup(db.close)
        db.execute("INSERT INTO chats SELECT 'chat',sid,NULL,'fixture' FROM grants")
        db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) "
                   "SELECT 'run','chat',sid,generation,'test','fixture','done' FROM grants")
        db.commit()
        with patch("workbench.mission_pending.pending_requests", side_effect=AssertionError), \
             patch("workbench.mission_pending.pending_decisions", side_effect=AssertionError):
            check = self.read(project=project["id"])
        self.assertEqual(check["layers"][-1]["status"], "warning")

    def test_real_page_manifest_is_bound_to_the_listening_server(self):
        from local_server import server_for
        from local_backend import Library
        files = local_assets.open_shell_files()
        tag = re.search(rb'name="sciauto-build" content="([a-f0-9]{64})"', files["index.html"])[1].decode()
        site = self.server.library.root.parent / "bundled"
        for key, data in files.items():
            path = site / key
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        other, _ = server_for(site, Library(site.parent / "other", []))
        with other:
            health = other.routes["/local/health"][0]
            self.assertNotEqual(other.server_port, self.server.server_port)
            self.assertEqual(self.component(health(build=tag), "frontend")["status"], "ok")
            self.assertEqual(self.component(health(build="f"*64), "frontend")["status"], "error")
            self.assertNotEqual(self.component(self.read(build=tag), "frontend")["status"], "ok")
            with patch.dict(os.environ, {"SCIAUTO_CONTAINER_MODE":"1", "SCIAUTO_IMAGE_VERSION":"99.2.0"}):
                self.assertEqual(self.component(health(), "container")["status"], "warning")
            with patch.dict(os.environ, {"SCIAUTO_CONTAINER_MODE":"1", "SCIAUTO_IMAGE_VERSION":"invalid-secret"}):
                self.assertIsNone(self.component(health(), "container")["version"])

    def test_only_a_known_cached_project_can_be_read(self):
        lib = self.server.library
        p = lib.create("Original")
        other = lib.create("Other")
        self.assertIsNotNone(self.read(project=p["id"])["lastSuccessAt"])
        with lib._paths_lock:
            key = next(k for k in lib._project_paths if k[1]==p["id"])
            lib._project_paths[key] = Path(other["workdir"])
        db = sqlite3.connect(Path(other["workdir"])/".sciauto/project.sqlite3")
        self.addCleanup(db.close)
        db.execute("BEGIN EXCLUSIVE")
        locked = self.read(project=p["id"])
        self.assertIsNone(locked["lastSuccessAt"])
        db.rollback()
        self.assertEqual(self.read(project=p["id"])["layers"][-2]["status"],"error")
        self.assertIsNone(self.read(project=other["id"],build="0"*64)["lastSuccessAt"])
