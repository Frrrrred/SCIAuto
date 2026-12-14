import hashlib
import importlib
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_qualification import session_module


def controller(name):
    return importlib.import_module("native." + name)


class ControllerBoundary(unittest.TestCase):
    def test_offline_runner_names_every_executed_case(self):
        session = session_module()
        build = controller("build")
        with patch.object(session, "send") as send:
            session.offline()
        report = send.call_args.args[0]
        self.assertTrue(report["ok"])
        self.assertEqual(build.offline_test_ids(), report["executed"])
        self.assertEqual(len(report["executed"]), report["cases"])

    def test_session_failure_marks_only_unconfirmed_writes_unknown(self):
        from sciauto.messages import Round
        session = session_module()
        for flags, unknown in (((False, False, False), False), ((True, True, True), False),
                               ((True, True, False), True), ((True, False, False), True)):
            def fail(service, receipts):
                receipts.append(Round(*flags))
                raise ValueError("fixture")
            with patch.object(session, "send") as send, patch.object(session, "qualify_echo", side_effect=fail), \
                    patch.object(session, "inspect_unknown") as inspect:
                session.run_echo(Mock(), Mock())
            report = send.call_args.args[0]
            self.assertIs(False, report["ok"])
            self.assertIs(unknown, report["unknown"])
            self.assertIs(unknown, inspect.called)

    def test_source_fingerprint_uses_the_approved_controller_bytes(self):
        from contextlib import ExitStack
        from native import launch
        with ExitStack() as stack:
            digest, code = launch.pin_sources(stack)
            self.assertEqual(64, len(digest))
            self.assertEqual(set(launch.CONTROLLERS), set(code))
            with patch.dict("sys.modules"):
                coordinator = launch.load_controllers(code)
                self.assertEqual("qualify", coordinator.__name__)
    def test_withdrawal_and_used_claim_follow_the_original_grant_directory(self):
        qualify = controller("qualify")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            grant = {"purpose": "SCIAuto P1 two-message echo", "manager": "synthetic", "sha256": "0" * 64, "port": 1,
                     "source_sha256": "a" * 64, "grant_id": "p1-new", "grant_root": str(root)}
            duplicate = root / "renamed.json"
            duplicate.write_text(json.dumps(grant))
            digest = hashlib.sha256(duplicate.read_bytes()).hexdigest()
            (root / "p1-new.claimed").touch()
            with self.assertRaises(PermissionError):
                qualify.load_grant(duplicate, digest, grant["source_sha256"])

    def test_grant_is_bound_to_original_document_and_process(self):
        qualify = controller("qualify")
        grant = {"purpose": "SCIAuto P1 two-message echo", "manager": "synthetic", "sha256": "0" * 64, "port": 1}
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "fixture.json"
            grant.update(grant_id="fixture", source_sha256="a" * 64, grant_root=str(file.parent.resolve()))
            file.write_text(json.dumps(grant), encoding="utf-8")
            digest = hashlib.sha256(file.read_bytes()).hexdigest()
            with self.assertRaises(ValueError):
                qualify.load_grant(file, "0" * 64, grant["source_sha256"])
            with patch.object(qualify, "birth_time", return_value=123):
                scope = qualify.load_grant(file, digest, grant["source_sha256"])
            self.assertEqual((os.getpid(), 123, digest), (scope["pid"], scope["birth"], scope["grant_sha256"]))
            self.assertEqual("synthetic", scope["scope"]["manager"])
            for suffix in ("claimed", "revoked"):
                marker = file.with_suffix("." + suffix)
                marker.touch()
                with self.assertRaises(PermissionError):
                    qualify.load_grant(file, digest, grant["source_sha256"])
                marker.unlink()

    @unittest.skipUnless(os.name == "nt","requires native Windows process ownership")
    def test_external_listener_refusal_preserves_grant_for_registered_process(self):
        import socket
        import subprocess
        import sys
        from types import SimpleNamespace
        from sciauto.route_policy import register_gateway, unregister_gateway
        session=session_module()
        code=("import socket,sys; s=socket.socket(); s.bind(('127.0.0.1',0)); s.listen(); "
              "print(s.getsockname()[1],flush=True); sys.stdin.readline(); s.close()")
        with tempfile.TemporaryDirectory() as folder:
            marker=Path(folder)/"claimed"
            with open(sys.executable,"rb") as exe:
                sha=hashlib.file_digest(exe,"sha256").hexdigest()
            with subprocess.Popen([sys.executable,"-I","-c",code],stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,text=True) as child:
                try:
                    port=int(child.stdout.readline())
                    scope={"manager":sys.executable,"port":port,"sha256":sha,"claim":str(marker),"revoke":str(marker.with_suffix(".revoked"))}
                    with patch.object(session,"command",side_effect=[{"mode":"live"},{"grant":True}]) as control, \
                            patch.object(session,"send") as handshake, patch.object(session,"run_echo") as send:
                        with self.assertRaisesRegex(PermissionError,"route policy"):
                            session.run(scope)
                        control.assert_called_once_with()
                        handshake.assert_not_called()
                        send.assert_not_called()
                    self.assertFalse(marker.exists())
                finally:
                    child.stdin.close()
                    child.wait(timeout=5)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",port))
                sock.listen()
                gateway=SimpleNamespace(server_address=sock.getsockname())
                register_gateway(gateway)
                try:
                    with patch.object(session,"command",side_effect=[{"mode":"live"},{"grant":True}]), patch.object(session,"send"), patch.object(session,"run_echo") as send:
                        session.run(scope)
                        send.assert_called_once()
                    self.assertEqual(int(marker.read_text()),os.getpid())
                finally:
                    unregister_gateway(gateway)

    def test_withdrawal_before_claim_never_dispatches(self):
        session = session_module()
        with tempfile.TemporaryDirectory() as folder:
            revoke = Path(folder) / "withdrawn"
            claim = Path(folder) / "used"
            scope = {"manager": "synthetic", "port": 1, "sha256": "0" * 64, "claim": str(claim), "revoke": str(revoke)}
            for withdrawn in (False, True):
                if withdrawn:
                    revoke.touch()
                with patch.object(session, "command", side_effect=[{"mode": "live"}, {"grant": withdrawn}]), \
                        patch.object(session, "eligible_local_gateway", return_value=True), \
                        patch.object(session, "send"), patch.object(session, "WindowsManager"), \
                        patch.object(session, "qualify_echo") as echo, self.assertRaises(PermissionError):
                    session.run(scope)
                echo.assert_not_called()
                self.assertFalse(claim.exists())

    def test_observer_requires_two_closed_rounds_and_the_echo(self):
        observe = controller("observe")
        summary = {"messages_sent": 2, "tool_calls": 1, "round_tool_counts": [1, 0], "answer_matched": True}
        closed = {"write_attempted": True, "http_complete": True, "message_complete": True}
        frame = {"event": "challenge", "ok": True, "result": summary, "rounds": [closed, closed]}
        self.assertEqual(frame, observe.public_challenge(frame))
        for edit in ({"result": {**summary, "answer_matched": False}}, {"rounds": [closed]},
                     {"rounds": [closed, {**closed, "http_complete": False}]}):
            with self.assertRaises(ValueError):
                observe.public_challenge({**frame, **edit})

    def test_unknown_inspection_uses_original_manager_and_only_public_status(self):
        session = session_module()
        manager = Mock(pid=12, handle=34)
        calls = [{"noise": True}, {"inspect": True}, StopIteration]
        with patch.object(session, "command", side_effect=calls), patch.object(session, "send") as send:
            with self.assertRaises(StopIteration):
                session.inspect_unknown(manager, {"rounds": []})
            send.assert_called_once_with({"event": "unknown-status", "pid": os.getpid(), "manager_pid": 12,
                                          "manager_handle_held": True, "rounds": []})
        observe = controller("observe")
        process = Mock(pid=os.getpid())
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as journal:
            dialogue = observe.Conversation({"result": {"unknown": True}}, process, 0, journal, Path("unused"))
            with patch("sys.stdout", new_callable=StringIO):
                dialogue.inspect({**send.call_args.args[0], "body": "private fixture"})
            journal.seek(0)
            self.assertEqual(send.call_args.args[0], json.load(journal))
