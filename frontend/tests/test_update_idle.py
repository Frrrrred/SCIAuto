"""Synthetic local-only shutdown decisions. No listener, scheduler or kernel is started."""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import sys
import tempfile
from threading import Lock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from frontend.tests._paths import ensure_test_paths
ensure_test_paths()
from local_backend import Library
from local_server import DesktopServer
from local_terminal import Terminals
from workbench import automations, automation_runs
from workbench.identity import current_sid


class IdleGate(TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,HOME=str(base),USERPROFILE=str(base),
                                     SCIAUTO_CONTAINER_MODE="",SCIAUTO_BROWSER_URL_FILE=str(base/"browser-url"),
                                     SCIAUTO_BLIND_VAULT_DIR=str(base/"vault")))
        self.library = Library(base/"library",[])
        project = self.library.create("合成 空闲检查")
        self.path = Path(project["workdir"])/".sciauto/project.sqlite3"
        self.server = server = DesktopServer.__new__(DesktopServer)
        server.library = self.library
        server.closing = self.library.live.closing
        server._shutting_down = server._closed = False
        server._shutdown_thread = None
        server.active_lock = Lock()
        server.active_requests = {object()}
        server.idle_connections = set()
        server.event_waiters = set()
        server.bind_host = "127.0.0.1"
        server._automation_scheduler = automations.AutomationScheduler(self.library)
        self.enterContext(patch.object(server._automation_scheduler,"is_alive",return_value=True))
        self.thread = self.enterContext(patch("local_server.Thread"))

    def attempt(self,stop=True):
        return self.server.request_update_stop(os.getpid(),stop)

    def refused(self,reason=None):
        report = self.attempt()
        self.assertIs(report["idle"],False)
        if reason:
            self.assertEqual(report["reason"],reason)
        self.assertFalse(self.server._shutting_down)
        self.assertFalse(self.server.closing.is_set())
        self.thread.assert_not_called()

    def test_idle_dry_run_then_atomic_graceful_shutdown(self):
        self.assertEqual(self.attempt(False),dict(pid=os.getpid(),idle=True,closing=False))
        self.assertFalse(self.server.closing.is_set())
        self.thread.assert_not_called()
        self.assertEqual(self.attempt(),dict(pid=os.getpid(),idle=True,closing=True))
        self.assertTrue(self.server.closing.is_set())
        self.assertTrue(self.server._shutting_down)
        self.thread.return_value.start.assert_called_once()

    def test_real_setup_and_server_http_protocol_over_in_memory_transport(self):
        import io
        import local_server
        from release.desktop import local_setup
        s = self.server
        self.library.new_personal_chat()
        s.server_port = 50987
        s.RequestHandlerClass = local_server.WorkbenchHandler
        self.library.login_startup = Mock()
        with patch.object(automations,"start_scheduler",return_value=s._automation_scheduler):
            _, url = local_server._configure_server(s,self.library)
        wire = next(iter(s.active_requests))
        handler = local_server.WorkbenchHandler.__new__(local_server.WorkbenchHandler)
        handler.server = s
        handler.inbound = handler.connection = Mock()
        handler.log_message = Mock()
        data = bytearray()
        def read(*args):
            handler.rfile = io.BytesIO(data)
            data.clear()
            handler.wfile = io.BytesIO()
            handler.handle_one_request()
            return io.BytesIO(handler.wfile.getvalue())
        transport = Mock(makefile=Mock(side_effect=read),sendall=Mock(side_effect=data.extend))
        def connect(client):
            client.sock = transport
        info = dict(pid=os.getpid(),port=s.server_port)
        with patch.object(local_setup.HTTPConnection,"connect",connect):
            self.assertIn(wire,s.active_requests)
            local_setup._request_idle(info,url,False)
            self.assertFalse(s.closing.is_set())
            local_setup._request_idle(info,url,True)
            self.assertTrue(s.closing.is_set())
            self.assertEqual(transport.makefile.call_count,4)

    def test_active_stream_or_additional_request_refuses_but_idle_keepalive_is_safe(self):
        connection = object()
        self.server.active_requests.add(connection)
        self.refused("connections")
        self.assertTrue(self.server.keepalive(connection,True))
        with patch("local_server.select.select",return_value=([connection],[],[])):
            self.refused("connections")
        with patch("local_server.select.select",return_value=([],[],[])):
            self.assertTrue(self.attempt()["closing"])
        self.assertFalse(self.server.keepalive(connection,False))

    def test_unidentified_request_or_unobserved_scheduler_must_not_shutdown(self):
        for args in ((os.getpid()+1,True),(os.getpid(),1)):
            self.assertFalse(self.server.request_update_stop(*args)["idle"])
        self.server._automation_scheduler = None
        self.refused()

    def test_nonblocking_scheduler_guard_blocks_running_tick_then_prevents_new_tick(self):
        scheduler = self.server._automation_scheduler
        with scheduler.update_lock:
            self.refused("tasks")
        self.assertTrue(self.attempt()["closing"])
        with patch.object(automations,"tick_due_automations") as tick:
            scheduler._tick()
            tick.assert_not_called()

    def test_running_automation_or_uncertain_turn_is_not_idle(self):
        with patch.dict(automation_runs._ACTIVE,{"synthetic":object()}):
            self.refused("tasks")
        self.library.uncertain["pending"] = object()
        self.refused("tasks")

    def test_windows_venv_process_can_pin_its_own_waiting_launcher_not_other_pids(self):
        pid = os.getpid()+100
        with patch.object(sys,"platform","win32"), patch.object(os,"getppid",return_value=pid):
            with patch.object(sys,"base_prefix",sys.prefix):
                self.assertFalse(self.server.request_update_stop(pid,True)["idle"])
            with patch.object(sys,"base_prefix","isolated-base"):
                self.assertFalse(self.server.request_update_stop(pid+1,True)["idle"])
                self.assertEqual(self.server.request_update_stop(pid,False),dict(pid=pid,idle=True,closing=False))
                self.assertEqual(self.server.request_update_stop(pid,True),dict(pid=pid,idle=True,closing=True))

    def test_real_authenticated_readonly_event_wait_drains_but_active_write_refuses(self):
        from rpc.library_routes_rpc import stream_events
        from threading import BoundedSemaphore
        s = self.server
        s.server_port, s.streams, s.authorization = 50987, BoundedSemaphore(1), b"Bearer test"
        handler = Mock(server=s,path="/local/events?cursor=2",headers={"Host":"127.0.0.1:50987",
                                                                      "Authorization":"Bearer test"})
        s.active_requests.add(handler.connection)
        handler.wfile.flush.side_effect = lambda:self.refused("connections")
        def wait(*args,**kwargs):
            self.assertTrue(self.attempt(False)["idle"])
            self.assertTrue(self.attempt()["closing"])
            return 2, []
        with patch.object(self.library.event_bus,"wait_since",side_effect=wait):
            stream_events(self.library,handler)
        handler.wfile.write.assert_called_once()
        self.assertTrue(s.closing.is_set())
        self.assertEqual(s.event_waiters,set())

    def test_every_terminal_including_direct_ssh_not_associated_with_a_copy(self):
        local = self.library.terminals
        local.sessions["s"] = object()
        self.refused("terminal")
        local.sessions.clear()
        remote = Terminals()
        self.library.remote_terminals.spaces[("synthetic","login:unmapped")] = remote
        remote.sessions["s"] = object()
        self.refused("terminal")
        remote.sessions.clear()
        remote.connections["socket"] = object()
        self.refused("terminal")
        remote.connections.clear()
        self.assertTrue(self.attempt(False)["idle"])

    def test_native_python_keeps_refusing_even_well_formed_persisted_tmux_tabs(self):
        import local_ssh_terminal
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            local_ssh_terminal.remember(db, "a"*32, "b"*32)
            db.commit()
        self.refused("terminal")

    def test_notebook_and_agent_kernel_even_when_no_cell_is_executing(self):
        slot = self.library.notebooks.slot(("synthetic",))
        slot.intent = "pending"
        self.refused("kernel")
        slot.intent = None
        slot.kernel.process = Mock()
        slot.kernel.process.poll.return_value = None
        self.refused("kernel")
        slot.kernel.process = None
        module = SimpleNamespace(_KERNEL_LOCK=Lock(),_KERNELS={"live":object()})
        with patch.dict(sys.modules,{"workbench.science_precision":module}):
            self.refused("kernel")
        self.assertTrue(self.attempt(False)["idle"])

    def test_in_flight_or_unreadable_database_never_counts_as_idle(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN EXCLUSIVE")
            self.refused()
            db.rollback()
            db.execute("INSERT INTO chats VALUES('c',?,NULL,NULL)",(current_sid(),))
            db.execute("INSERT INTO jobs VALUES('job','c',?,1,'synthetic','test','sent',0,1,2)",(current_sid(),))
            db.commit()
            self.refused("tasks")
            db.execute("UPDATE jobs SET status='unknown'")
            db.commit()
            self.refused("tasks")

    def test_activity_registry_or_lock_not_available_is_not_implicitly_idle(self):
        self.library.copies.active["a"] = object()
        self.refused("tasks")
        self.library.copies.active.clear()
        self.library.gui_views.items["viewer"] = object()
        self.refused("devices")
        self.library.gui_views.items.clear()
        with self.library.notebooks.lock:
            self.refused()
        with patch.object(self.library,"directories",side_effect=OSError("private detail")):
            self.refused()
            self.assertNotIn("private",str(self.attempt()))
