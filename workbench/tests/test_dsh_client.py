"""A synthetic SDK peer. No real dsh executable, home, network, or API key."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from workbench import dsh_client


_PEER = r"""
import json, os, sys
from pathlib import Path
mode, log, plugins, *args = sys.argv[1:]
assert args[:3] == ["--profile", "sdk-minimal", "--patch"]
assert not list(Path.cwd().iterdir())
assert not any(os.getenv(k) for k in ("NODE_OPTIONS", "HTTP_PROXY", "DSH_SESSION_LOG_ALLOW_CUSTOM_ENDPOINTS"))
home = Path(os.environ["DSH_HOME"])
assert home.parent == Path.cwd().parent
assert os.environ["DEEPSEEK_BASE_URL"] == "https://api.deepseek.com"
overlay = Path(args[3]).read_text(encoding="utf-8")
assert "fake-key" not in str(sys.argv) + overlay
with open(log, "a", encoding="utf-8") as f:
    print(json.dumps([str(home), bool(os.getenv("DEEPSEEK_API_KEY"))]), file=f)
if args[-1] == "--dump-config":
    assert "DEEPSEEK_API_KEY" not in os.environ
    print("# == synthetic sdk-minimal")
    for id, plugin in json.loads(plugins).items():
        print("- id: " + id)
        print("  name: '@deepseek-ai/" + plugin + "'")
        if id == "sdk-app-startup":
            print("  config:\n    profile: sdk-minimal")
        if id == "sdk-jsonrpc-server":
            print("  inject:\n    - sdkAppStartup\n    - loader\n  config:\n    maxTokensAsSuccess: false")
        if id == "sessions":
            print("  config:\n    root: !!js dshHomePath('sessions')\n    compression: none")
        if id == "session-title":
            print("  config:\n    fallbackMaxWords: 5\n    fallbackMaxBytes: 40\n    maxTitleBytes: 80")
        if id == "system-prompt":
            print("  config:\n    includeHarnessIdentity: false\n    includeRuntimeContext: false")
            print("    personaPrefix: SCIAuto research assistant")
        if mode == "wrong-js" and id == "session":
            print("  config:\n    prop: !!js process.cwd()")
        if mode == "wrong-inject" and id == "sdk-jsonrpc-server":
            print("  inject: !!js process.env.HOME")
        if id == "sandbox-policy":
            assert "mode: read-only" in overlay
            print("  config:\n    mode: read-only\n    workspaceRoot: !!js process.cwd()")
        if id == "llm-deepseek":
            print("  config:\n    apiKeyEnv: DEEPSEEK_API_KEY")
            print("    streamIdleTimeoutMs: 172800000\n    defaultContextWindow: 1000000")
            if mode == "route": print("    baseURL: https://example.invalid")
        if "- id: " + id + "\n  disabled: true" in overlay:
            if mode == "nested" and id == "tool-fs":
                print("  config:\n    disabled: true")
            else:
                print("  disabled: true")
        elif id in "tool-fs mcp-resources persistent-pwsh persistent-bash terminal-pwsh terminal-bash session-log-deepseek plugin-package-inventory-deepseek working-directory-context llm-retry".split():
            sys.exit(2)
    if mode == "plugin": print("- id: unknown\n  name: unsafe")
    if mode == "warning": print("fake-key", file=sys.stderr)
    sys.exit()
assert os.environ["DEEPSEEK_API_KEY"] == "fake-key"
def send(**msg):
    print(json.dumps(dict(jsonrpc="2.0", **msg)), flush=True)
def receive(method):
    msg = json.loads(input())
    assert msg["method"] == method and msg["jsonrpc"] == "2.0"
    return msg["id"], msg["params"]
i, init = receive("initialize")
assert Path(init["cwd"]).resolve() == Path.cwd().resolve()
assert init["model"] == "deepseek-v4-pro" and init["provider"] == "deepseek-official"
send(id=i, result={})
i, prompt = receive("session/prompt")
assert prompt["contentBlocks"] == [{"type": "text", "text": "/help 科研"}]
sid = prompt["sessionId"]
def event(kind, **data):
    send(method="session.event", params=dict(sessionId=sid, event=dict(type=kind,data=data)))
event("agent/inbox/spliced", inserted=[{"id": "other" if mode == "other" else "q"}])
send(id=i,result=dict(messageId="q"))
if mode == "approval": send(id=55, method="approval/request",params={})
if mode == "error": send(id=i, error=dict(message="fake-key"))
if mode == "tool": event("tool/start", name="read")
if mode == "blocked":
    import time
    time.sleep(5)
if mode == "late": event("turn/end", reason={"kind":"completed"})
value = "fake-key" if mode == "leak" else "完成"
event("assistant/message",message={"content":[{"type":"thinking","text":"private"},{"type":"text","text":value}]})
event("turn/end",reason={"kind":"failed" if mode == "fail" else "completed"})
if mode != "no-idle": send(method="session.status", params=dict(sessionId=sid,status="idle"))
"""


class HarnessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.trace = Path(tmp.name) / "trace"
        self.reply = Mock()

    def run_peer(self, mode, cancelled=lambda: False):
        cmd = [sys.executable, "-I", "-u", "-X", "utf8", "-c", _PEER, mode, str(self.trace),
               json.dumps(dsh_client._PLUGINS)]
        with patch.object(dsh_client, "_command", return_value=cmd), patch.dict(os.environ, {
            "HTTP_PROXY": "http://example.invalid", "NODE_OPTIONS": "--bad",
            "DEEPSEEK_BASE_URL": "http://example.invalid", "DSH_SESSION_LOG_ALLOW_CUSTOM_ENDPOINTS": "yes",
            "DEEPSEEK_API_KEY": "other",
        }):
            dsh_client.stream("deepseek-v4-pro", "fake-key", "/help 科研", self.reply, cancelled)

    def test_prompt_is_literal_and_only_final_text_is_forwarded(self):
        self.run_peer("ok")
        self.reply.append.assert_called_once_with("text", "完成")
        self.reply.finish.assert_called_once_with(True)
        (home, inspected), (second, sent) = map(json.loads, self.trace.read_text().splitlines())
        self.assertEqual((home, False, True), (second, inspected, sent))
        self.assertFalse(Path(home).exists())

    def test_unverified_profile_never_receives_key(self):
        for mode in ("nested", "plugin", "warning", "route", "wrong-js", "wrong-inject"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "配置"):
                self.run_peer(mode)
        self.assertEqual([False] * 6, [json.loads(l)[1] for l in self.trace.read_text().splitlines()])
        self.assertFalse(self.reply.mock_calls)

    def test_fail_closed_no_raw_error_or_partial_answer(self):
        for mode in ("approval", "tool", "other", "error", "fail", "no-idle", "late", "leak"):
            with self.subTest(mode=mode):
                with self.assertRaisesRegex(ValueError, "未完成") as error:
                    self.run_peer(mode)
                self.assertNotIn("fake-key", str(error.exception))
        self.assertFalse(self.reply.mock_calls)

    def test_cancel_before_start(self):
        with self.assertRaises(ConnectionAbortedError):
            self.run_peer("ok", lambda: True)
        self.assertFalse(self.trace.exists())

    def test_cancel_while_waiting(self):
        def cancelled():
            return self.trace.is_file() and len(self.trace.read_text().splitlines()) > 1

        with self.assertRaises(ConnectionAbortedError):
            self.run_peer("blocked", cancelled)
        self.assertFalse(self.reply.mock_calls)
        self.assertFalse(Path(json.loads(self.trace.read_text().splitlines()[0])[0]).exists())

    def test_model_identifier_cannot_add_cli_flags(self):
        for slug in ("deepseek-x --foo", "../other", "unknown"):
            with self.subTest(slug=slug), self.assertRaisesRegex(ValueError, "模型"):
                dsh_client.stream(slug, "fake-key", "hi", self.reply, lambda: False)

    def test_profile_failure_cases(self):
        name = "  name: '@deepseek-ai/dsh-llm-deepseek-api-key'"
        llm = [name, "  config:", "    apiKeyEnv: DEEPSEEK_API_KEY", "    streamIdleTimeoutMs: 172800000",
               "    defaultContextWindow: 1000000"]
        self.assertTrue(dsh_client._plugin_ok("llm-deepseek", llm))
        for lines in ([name], [name, name], llm[1:], llm[:-1], [*llm, name], [*llm, "    name: x"],
                      [*llm[:-1], "    baseURL: https://example.invalid"]):
            self.assertFalse(dsh_client._plugin_ok("llm-deepseek", lines))
        tool = ["  name: '@deepseek-ai/dsh-tool-fs'", "  disabled: true"]
        self.assertTrue(dsh_client._plugin_ok("tool-fs", tool))
        self.assertTrue(dsh_client._plugin_ok("tool-fs", [*tool, "  config:", "    read: false"]))
        for field in ("    read: !!js true", "  disabled: false", "  disabled: true", "  group: true"):
            self.assertFalse(dsh_client._plugin_ok("tool-fs", [*tool, "  config:", field]))
        for dump in ("- id: tool-fs", "- id: tool-fs\n- id: tool-fs", "  name: injected", "warning"):
            self.assertFalse(dsh_client._profile_ok(dump))

    def test_complete_profile_required(self):
        clean = "- id: tool-fs\n  name: '@deepseek-ai/dsh-tool-fs'\n  disabled: true\n"
        with patch.object(dsh_client, "_PLUGINS", {"tool-fs": "dsh-tool-fs"}):
            self.assertTrue(dsh_client._profile_ok("# == fixture\n\n" + clean))
            for dump in (clean + clean, clean + "- id: unknown", "", clean + "warning", clean.replace("true", "false")):
                self.assertFalse(dsh_client._profile_ok(dump))

    def test_expected_sdk_injections_only(self):
        sdk = ["  name: '@deepseek-ai/dsh-sdk-jsonrpc-server'", "  config:", "    maxTokensAsSuccess: false"]
        self.assertTrue(dsh_client._plugin_ok("sdk-jsonrpc-server", [*sdk, "  inject: [sdkAppStartup, loader]"]))
        self.assertTrue(dsh_client._plugin_ok("sdk-jsonrpc-server", [*sdk, "  inject:", "    - sdkAppStartup", "    - loader"]))
        self.assertFalse(dsh_client._plugin_ok("sdk-jsonrpc-server", [*sdk, "  inject: [sdkAppStartup, other]"]))

    def test_lookup_ignores_relative_directories_and_cmd_wrappers(self):
        folder = self.trace.parent
        with patch.dict(os.environ, PATH=os.pathsep.join([".", str(folder)])):
            (folder / "dsh.cmd").touch()
            self.assertIsNone(dsh_client.executable())
            cli = folder / ("dsh.exe" if os.name == "nt" else "dsh")
            cli.touch(mode=0o700)
            self.assertEqual(dsh_client._command(), [str(cli.resolve())])

    def test_npm_entry_uses_node_without_shell(self):
        with patch.object(dsh_client, "executable", return_value="path/bin.js"), \
                patch.object(dsh_client, "_find", return_value="path/node.exe"):
            self.assertEqual(dsh_client._command(), ["path/node.exe", "path/bin.js"])

    def test_missing_executable_does_not_start_installation(self):
        with patch.object(dsh_client, "executable", return_value=None), self.assertRaisesRegex(ValueError, "dsh"):
            dsh_client.stream("deepseek-v4-pro", "fake-key", "hi", self.reply, lambda: False)
