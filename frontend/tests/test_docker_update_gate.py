"""Synthetic PID 1 and docker-exec peers. No network listener or scheduler."""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import struct
import sys
import tempfile
from threading import Lock
from unittest import TestCase
from unittest.mock import Mock, patch

from frontend.tests._paths import ensure_test_paths
ensure_test_paths()
from local_backend import Library
from local_server import DesktopServer
import local_update_idle as gate
import local_ssh_terminal
from local_terminal import Terminals
from workbench import automations


class DockerGateTest(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(folder), USERPROFILE=str(folder),
                                     SCIAUTO_CONTAINER_MODE="1", SCIAUTO_BLIND_VAULT_DIR=str(folder/"vault")))
        s = self.server = DesktopServer.__new__(DesktopServer)
        lib = s.library = Library(folder/"projects", [])
        self.path = Path(lib.create("合成空闲项目")["workdir"])/".sciauto/project.sqlite3"
        s._shutting_down = s._closed = False
        s.active_lock = Lock()
        s.active_requests, s.idle_connections, s.event_waiters = set(), set(), set()
        s.handlers = Mock()
        s.shutdown_request = Mock()
        s.bind_host = "127.0.0.1"
        s.closing = lib.live.closing
        self.scheduler = s._automation_scheduler = automations.AutomationScheduler(lib)
        self.enterContext(patch.object(self.scheduler, "is_alive", return_value=True))
        self.listener = Mock()
        self.listener.accept.side_effect = BlockingIOError
        s._docker_gate = gate.DockerGate(self.listener)
        self.addCleanup(s._docker_gate.close)
        self.clock = self.enterContext(patch.object(gate.time, "monotonic", return_value=100.0))
        self.enterContext(patch.object(gate.os, "geteuid", return_value=1234, create=True))
        self.enterContext(patch.object(gate.socket, "SO_PEERCRED", 17, create=True))
        self.parent = self.enterContext(patch.object(gate, "_docker_exec", return_value=True))
        self.thread = self.enterContext(patch("local_server.Thread"))

    def peer(self, command=b"hold-v1", pid=345, uid=1234):
        peer = Mock()
        peer.getsockopt.return_value = struct.pack("3i", pid, uid, 1)
        peer.recv.return_value = command
        self.listener.accept.side_effect = [(peer, None), BlockingIOError()]
        return peer

    def reserve(self, **kwargs):
        peer = self.peer(**kwargs)
        self.server.service_actions()
        return peer

    def test_success_serializes_new_and_reused_connections_until_automatic_expiry(self):
        s = self.server
        connection = object()
        s.active_requests.add(connection)
        self.assertTrue(s.keepalive(connection, True))
        with patch("local_server.select.select", return_value=([], [], [])):
            self.reserve().sendall.assert_called_once_with(b"held-v1")
        self.assertTrue(self.scheduler.update_lock.locked())
        self.assertFalse(s.keepalive(connection, False))
        new = Mock()
        s.process_request(new, ("127.0.0.1", 1))
        s.shutdown_request.assert_called_once_with(new)
        s.handlers.acquire.assert_not_called()
        self.clock.return_value += 44
        self.reserve().sendall.assert_called_once_with(b"busy")
        self.assertTrue(self.scheduler.update_lock.locked())
        self.clock.return_value += 1
        s.service_actions()
        self.assertFalse(self.scheduler.update_lock.locked())
        self.assertTrue(s.keepalive(connection, False))
        self.assertFalse(s.closing.is_set())
        self.thread.assert_not_called()

    def test_active_or_buffered_connection_and_busy_scheduler_block_hold(self):
        s = self.server
        connection = object()
        s.active_requests.add(connection)
        self.reserve().sendall.assert_called_once_with(b"busy")
        self.assertTrue(s.keepalive(connection, True))
        with patch("local_server.select.select", return_value=([connection], [], [])):
            self.reserve().sendall.assert_called_once_with(b"busy")
        s.active_requests.clear()
        s.idle_connections.clear()
        with self.scheduler.update_lock:
            self.reserve().sendall.assert_called_once_with(b"busy")
        self.assertFalse(self.scheduler.update_lock.locked())
        self.assertFalse(s.request_update_stop(os.getpid(), True)["idle"])

    def test_live_terminal_or_inflight_task_denies_without_leaving_scheduler_held(self):
        lib = self.server.library
        lib.terminals.sessions["test"] = object()
        self.reserve().sendall.assert_called_once_with(b"busy")
        lib.terminals.sessions.clear()
        lib.live.pending["test"] = object()
        self.reserve().sendall.assert_called_once_with(b"busy")
        self.assertFalse(self.scheduler.update_lock.locked())

    def test_detached_tabs_only_during_authorized_hold_not_live_sessions_or_connections(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            local_ssh_terminal.remember(db, "a"*32, "b"*32)
            local_ssh_terminal.remember(db, "a"*32, "c"*32)
            local_ssh_terminal.reorder(db, "a"*32, "c"*32, None)
            local_ssh_terminal.remember(db, "shell:" + "a"*32 + ":ssh-password-" + "b"*64, "c"*32)
            db.commit()
        remote = Terminals()
        self.server.library.remote_terminals.spaces[("version", "a"*32)] = remote
        for registry in (remote.connections, remote.sessions):
            registry["b"*32] = object()
            self.reserve().sendall.assert_called_once_with(b"busy")
            registry.clear()
        self.reserve().sendall.assert_called_once_with(b"held-v1")
        self.assertTrue(self.scheduler.update_lock.locked())

    def test_invalid_persistent_metadata_or_blocked_with_tool_activity_prevents_hold(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE ssh_terminal_tabs(unrecognised)")
            db.commit()
            self.reserve().sendall.assert_called_once_with(b"busy")
            db.execute("DROP TABLE ssh_terminal_tabs")
            db.execute("CREATE TABLE research_goals(state)")
            db.execute("""INSERT INTO research_goals VALUES('{"status":"blocked","inflight":false,"toolInflight":"id"}')""")
            db.commit()
            self.reserve().sendall.assert_called_once_with(b"busy")
            db.execute("""UPDATE research_goals SET state='{"status":"blocked","inflight":false}'""")
            db.commit()
        self.reserve().sendall.assert_called_once_with(b"held-v1")

    def test_embedded_and_pid_one_docker_rules_match(self):
        from release.desktop import DockerActivity as snapshot
        self.assertEqual(snapshot._DOCKER_GOAL, gate._DOCKER_GOAL)
        self.assertEqual(snapshot._TAB_COLUMNS, gate._TAB_COLUMNS)
        self.assertEqual(snapshot._UNSAFE_TABS, gate._UNSAFE_TABS)

    def test_wrong_uid_pid_parent_or_protocol_cannot_authorize_hold(self):
        for bad in (dict(uid=0), dict(pid=0), dict(pid=1), dict(command=b"hold-v1\0"), dict(command=b"held-v1")):
            with self.subTest(bad=bad):
                peer = self.reserve(**bad)
                self.assertFalse(self.scheduler.update_lock.locked())
                self.assertNotIn(b"held-v1", [c.args[0] for c in peer.sendall.call_args_list])
        self.parent.return_value = False
        self.reserve()
        self.assertFalse(self.scheduler.update_lock.locked())

    def test_peer_wait_is_nonblocking_bounded_and_disconnect_releases(self):
        peer = self.peer()
        peer.recv.side_effect = BlockingIOError
        self.server.service_actions()
        peer.setblocking.assert_called_with(False)
        peer.sendall.assert_not_called()
        self.clock.return_value += 3
        self.server.service_actions()
        peer.close.assert_called_once()
        peer = self.peer()
        peer.sendall.side_effect = BrokenPipeError
        self.server.service_actions()
        self.assertFalse(self.scheduler.update_lock.locked())

    def test_late_frame_rechecks_peer_and_still_requires_quiescence(self):
        peer = self.peer()
        peer.recv.side_effect = [BlockingIOError(), b"hold-v1"]
        self.server.service_actions()
        self.server.library.gui_views.items["live"] = object()
        self.server.service_actions()
        self.assertEqual(peer.getsockopt.call_count, 2)
        peer.sendall.assert_called_once_with(b"busy")
        self.assertFalse(self.scheduler.update_lock.locked())
        self.server.library.gui_views.items.clear()
        self.server.library.notebooks.slot(("private",)).intent = "pending"
        self.reserve().sendall.assert_called_once_with(b"busy")

    def test_late_buffered_request_and_shutdown_do_not_retire_scheduler(self):
        with patch.object(self.server, "_only_update_connection", side_effect=[True, False]):
            self.reserve().sendall.assert_called_once_with(b"busy")
        for reason in ("_closed", "_shutting_down"):
            with self.subTest(reason=reason), patch.object(self.server, reason, True):
                self.reserve().sendall.assert_called_once_with(b"busy")
        # Once closing, a socket may already be invalid. Refuse before polling it.
        connection = object()
        self.server.active_requests.add(connection)
        self.server.idle_connections.add(connection)
        with patch("local_server.select.select", return_value=([], [], [])) as select:
            self.server.closing.set()
            self.reserve().sendall.assert_called_once_with(b"busy")
            select.assert_not_called()
        self.assertFalse(self.scheduler.update_lock.locked())

    def test_shutdown_releases_scheduler_and_closes_listener(self):
        self.reserve().sendall.assert_called_once_with(b"held-v1")
        self.server._signal_closing()
        self.listener.close.assert_called_once()
        self.assertFalse(self.scheduler.update_lock.locked())
        self.assertTrue(self.server.closing.is_set())

    def test_transport_error_cannot_break_service_loop_or_closing(self):
        peer = self.peer()
        peer.getsockopt.side_effect = OSError("private error")
        peer.close.side_effect = OSError("already closed")
        self.server.service_actions()
        self.assertFalse(self.scheduler.update_lock.locked())
        peer.sendall.assert_not_called()
        self.reserve().sendall.assert_called_once_with(b"held-v1")
        self.listener.close.side_effect = OSError("closed listener")
        self.server._signal_closing()
        self.assertFalse(self.scheduler.update_lock.locked())


class TransportTest(TestCase):
    def test_bind_only_for_container_pid_one(self):
        for platform, pid, mode, expected in (("linux",1,"1",True), ("linux",1,"",False),
                                              ("linux",2,"1",False), ("win32",1,"1",False)):
            server = DesktopServer.__new__(DesktopServer)
            server.socket = Mock()
            with self.subTest(platform=platform,pid=pid,mode=mode), patch.object(sys, "platform", platform), \
                    patch.dict(os.environ, SCIAUTO_CONTAINER_MODE=mode), patch.object(os, "getpid", return_value=pid), \
                    patch("local_server.ThreadingHTTPServer.server_bind"), patch.object(gate, "docker_listener") as create:
                server.server_bind()
                self.assertEqual(create.called, expected)
                if not expected:
                    server.service_actions()
                    self.assertIsNone(server._docker_gate)

    def test_private_packet_socket_and_unavailable_listener(self):
        sock = self.enterContext(patch.object(gate.socket, "socket"))
        self.enterContext(patch.object(gate.socket, "AF_UNIX", 1, create=True))
        self.enterContext(patch.object(gate.socket, "SOCK_SEQPACKET", 5, create=True))
        create = gate.docker_listener()
        sock.assert_called_once_with(1, 5)
        sock.return_value.setblocking.assert_called_once_with(False)
        sock.return_value.bind.assert_called_once_with(b"\0sciauto.update.v1")
        sock.return_value.listen.assert_called_once_with(2)
        create.close()
        sock.return_value.bind.side_effect = PermissionError
        self.assertIsNone(gate.docker_listener())
        self.assertEqual(sock.return_value.close.call_count, 2)

    def test_docker_exec_requires_parent_outside_pid_namespace(self):
        with patch.object(Path, "read_bytes", return_value=b"Name:\tpython3\nPPid:\t0\n"):
            self.assertTrue(gate._docker_exec(25))
        for info in (b"PPid:\t1\n", b"PPid:\t105\n", b"malformed", b"PPid:\t0\nPPid:\t1\n"):
            with patch.object(Path, "read_bytes", return_value=info):
                self.assertFalse(gate._docker_exec(25))
