"""Paper MCP must honor Docker stop and leave embedded callers' signals alone."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from unittest import TestCase
from unittest.mock import call, patch

from workbench import research_mcp_server as mcp


def _probe(signum):
    """Run in a fresh interpreter, so a regression cannot signal the test runner."""
    def unexpected(*_):
        raise AssertionError("signal reached the caller instead of the HTTP server")

    signal.signal(signum, unexpected)
    server = mcp.build_http_server("127.0.0.1", 0)

    def ping_then_stop():
        client = HTTPConnection(*server.server_address, timeout=4)
        try:
            client.request("GET", "/healthz")
            return json.load(client.getresponse())["service"]
        finally:
            client.close()
            if os.name == "nt":
                # Windows os.kill(SIGTERM) terminates a process without a Python callback.
                signal.raise_signal(signum)
            else:
                os.kill(os.getpid(), signum)

    with ThreadPoolExecutor(max_workers=1) as pool, patch.object(mcp, "build_http_server", return_value=server):
        reply = pool.submit(ping_then_stop)
        status = mcp.serve_http(*server.server_address)
        print(reply.result(), status, server.fileno(), signal.getsignal(signum) is unexpected)


class PaperShutdownTests(TestCase):
    def test_stop_foreground_after_real_health_request(self):
        for name in ("SIGTERM", "SIGINT"):
            with self.subTest(signal=name):
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "workbench.tests.test_research_mcp_shutdown", name],
                    cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=16,
                    env=dict(os.environ, SCIAUTO_INTERNAL_RPC_SECRET="sandbox-test-only"),
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.strip(), "sciauto-research-mcp 0 -1 True")

    def test_embedded_server_keeps_callers_signal_handlers(self):
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(mcp, "build_http_server") as build:
            status = pool.submit(mcp.serve_http, "127.0.0.1", 0).result(timeout=3)
            self.assertEqual(status, 0)
            build.return_value.serve_forever.assert_called_once()
            build.return_value.server_close.assert_called_once()

    def test_listener_error_restores_custom_handler_and_leaves_native_handler_alone(self):
        with patch.object(mcp, "build_http_server") as build, patch.object(mcp, "signal") as signals:
            signals.getsignal.side_effect = [signals.SIG_IGN, None]
            build.return_value.serve_forever.side_effect = OSError("accept failed")
            with self.assertRaisesRegex(OSError, "accept failed"):
                mcp.serve_http("127.0.0.1", 0)
            self.assertEqual(signals.signal.call_args_list, [
                call(signals.SIGTERM, signals.default_int_handler),
                call(signals.SIGTERM, signals.SIG_IGN),
            ])
            build.return_value.server_close.assert_called_once()


if __name__ == "__main__":
    _probe(getattr(signal, sys.argv[1]))
