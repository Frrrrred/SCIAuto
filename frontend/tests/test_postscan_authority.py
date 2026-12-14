"""Offline acceptance for project access, proxy routing and read-only Git views."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from frontend import local_public_http
from workbench import agent_tools, parallel_subagents
import local_git_view


class Authority(TestCase):
    def test_nested_workspace_requires_independent_root(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in (root, root / "separate"):
                (folder / ".sciauto").mkdir(parents=True)
                (folder / "notes.txt").write_text("sample", encoding="utf-8")
            def read(folder, relative):
                ctx = agent_tools.ToolContext(folder, "chat", "job")
                ctx._dag_read_locks = []
                return agent_tools._tool_read_file(ctx, {"path":relative})["content"]
            self.assertIn("sample", read(root, "notes.txt"))
            with self.assertRaises(PermissionError):
                read(root, "separate/notes.txt")
            self.assertIn("sample", read(root / "separate", "notes.txt"))
            with parallel_subagents._stage_isolated_sandbox_copy(root) as tmp_copy:
                copy = Path(tmp_copy) / "ws"
                self.assertTrue((copy / "notes.txt").is_file())
                self.assertFalse((copy / "separate" / "notes.txt").exists())

    def test_proxy_config_is_explicit_and_never_attached_to_origin(self):
        from urllib.request import ProxyHandler
        with mock.patch.dict(os.environ, {"http_proxy":"http://proxy.invalid:8080"}):
            opener = agent_tools._build_pinned_opener("source.example", "192.0.2.1", 80)
        self.assertFalse(any(isinstance(h, ProxyHandler) and h.proxies for h in opener.handlers))
        with mock.patch.object(local_public_http.http.client, "HTTPConnection") as cls:
            tunnel = cls.return_value
            tunnel.sock = object()
            sock = local_public_http.proxy_socket("http://user:example@proxy.invalid:80", "192.0.2.1", 443, 15)
            self.assertIsNotNone(sock)
            self.assertIn("Proxy-Authorization", tunnel.set_tunnel.call_args.kwargs["headers"])

    def test_agent_redirect_uses_new_tunnel_without_origin_credentials(self):
        import io
        from unittest.mock import Mock, patch
        from workbench import agent_tools
        def response(status, headers):
            sock = Mock()
            sock.makefile.return_value = io.BytesIO(
                ("HTTP/1.1 " + status + "\r\n" + headers).encode("ascii"))
            return sock
        first = response("302 Found", "Location: http://second.example/data\r\nContent-Length: 0\r\n\r\n")
        second = response("200 OK", "Content-Length: 2\r\n\r\nok")
        with (patch.object(agent_tools, "_assert_public_http_url", side_effect=lambda url:
                    (agent_tools.urlsplit(url), "192.0.2.5", 80)),
              patch.object(local_public_http, "configured_proxy", return_value="http://proxy.invalid"),
              patch.object(local_public_http, "proxy_socket", side_effect=[first,second]) as tunnel):
            self.assertEqual(agent_tools._http_get_text("http://first.example/start"), "ok")
        self.assertEqual(tunnel.call_count, 2)
        for sock, host in [(first, b"first.example"), (second, b"second.example")]:
            wire = b"".join(call.args[0] for call in sock.sendall.call_args_list).lower()
            self.assertIn(host, wire)
            self.assertNotIn(b"proxy-authorization", wire)

    def test_git_disables_each_accepted_filter_for_every_call(self):
        import subprocess
        with mock.patch.object(local_git_view.subprocess, "run", return_value=subprocess.CompletedProcess([],0,b"",b"")) as call:
            local_git_view.command_bytes(Path.cwd(),"status")
        argv = call.call_args.args[0]
        for driver in ("lfs","nbstripout"):
            for key in ("clean=", "smudge=", "process=", "required=false"):
                self.assertIn("filter." + driver + "." + key, argv)
        self.assertFalse(local_git_view._is_safe_filter_key("filter.nbstripout.extra.clean"))
