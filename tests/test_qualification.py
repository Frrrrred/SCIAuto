import importlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


def session_module():
    try:
        return importlib.import_module("sciauto_p1_session")
    except ModuleNotFoundError as exc:
        if exc.name != "sciauto_p1_session":
            raise
    return importlib.import_module("native.session")


class AdmissionTests(unittest.TestCase):
    def test_unbound_observer_cannot_select_a_live_service(self):
        session = session_module()
        request = {"mode": "live", "manager": "synthetic", "sha256": "0" * 64, "port": 1}
        with patch.object(session, "command", return_value=request), patch.object(session, "send"), \
                patch.object(session, "WindowsManager") as manager:
            with self.assertRaises(PermissionError):
                session.run()
            manager.assert_not_called()

    def test_duplicate_live_claim_stops_before_a_request(self):
        session = session_module()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            scope = {"claim": str(path / "used"), "revoke": str(path / "revoked"),
                     "manager": "fixture", "sha256": "0" * 64, "port": 1}
            answers = [{"mode": "live"}, {"grant": True}] * 2
            with patch.object(session, "command", side_effect=answers), patch.object(session, "send"), \
                    patch.object(session, "eligible_local_gateway", return_value=True), \
                    patch.object(session, "WindowsManager"), patch.object(session, "qualify_echo", return_value={}) as echo:
                session.run(scope)
                with self.assertRaises(FileExistsError):
                    session.run(scope)
                echo.assert_called_once()

    def test_unknown_is_reported_while_original_manager_is_held(self):
        session = session_module()
        from sciauto.messages import Round
        class Owner:
            held = False
            def __enter__(self):
                self.held = True
                return self
            def __exit__(self, *args):
                self.held = False
        owner = Owner()
        def truncated(service, receipts):
            receipts.append(Round(write_attempted=True))
            raise ConnectionError()
        def inspect(actual, facts):
            self.assertIs(actual, owner)
            self.assertTrue(actual.held)
            self.assertTrue(facts["unknown"])
        with tempfile.TemporaryDirectory() as tmp:
            scope = {"claim": str(Path(tmp) / "used"), "revoke": str(Path(tmp) / "revoked"),
                     "manager": "fixture", "sha256": "0" * 64, "port": 1}
            with patch.object(session, "command", side_effect=[{"mode": "live"}, {"grant": True}]), \
                    patch.object(session, "eligible_local_gateway", return_value=True), \
                    patch.object(session, "send"), patch.object(session, "WindowsManager", return_value=owner), \
                    patch.object(session, "qualify_echo", side_effect=truncated), \
                    patch.object(session, "inspect_unknown", side_effect=inspect) as reconcile:
                session.run(scope)
                reconcile.assert_called_once()
