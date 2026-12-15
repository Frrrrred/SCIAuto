"""Exercise feedback through the actual desktop route and bearer check."""
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from local_backend import Library
from local_server import server_for


class TeamFeedbackRpc(TestCase):
    def test_desktop_feedback_arguments_and_access(self):
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        lib = Library(home, [])
        site = home / "site"
        site.mkdir()
        (site / "index.html").write_text("fixture")
        server, launch = server_for(site, lib)
        self.enterContext(server)
        Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(server.shutdown)
        origin, token = launch.split("/#")
        body = dict(project="p", chat="c", goal="g", role="analyst", feedback=4, revision=0)
        feedback = Mock(return_value={"id":"g"})
        self.enterContext(patch.dict("sys.modules", local_team_performance=SimpleNamespace(feedback=feedback)))

        def send(auth, data):
            headers = {"Origin":origin, "Authorization":"Bearer "+auth, "Content-Type":"application/json"}
            with closing(HTTPConnection(*server.server_address, timeout=5)) as connection:
                connection.request("POST", "/local/team-feedback", json.dumps(data), headers)
                response = connection.getresponse()
                return response.status, response.read()

        self.assertGreaterEqual(send("other", body)[0], 400)
        feedback.assert_not_called()
        status, result = send(token, body)
        self.assertEqual(status, 200, result)
        self.assertEqual(json.loads(result)["id"], "g")
        feedback.assert_called_once_with(lib, "p", "c", "g", "analyst", 4, 0)
