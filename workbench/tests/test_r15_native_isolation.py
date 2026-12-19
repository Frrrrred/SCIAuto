"""Native Codex isolation checks with synthetic configuration and a local RPC double."""
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from workbench import cc_native, cc_official, codex_stdio, official_tools


class NativeIsolation(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(self.home)}, clear=True))
        binary = self.home / "codex.exe"
        binary.write_bytes(b"fixture")
        self.enterContext(patch.object(cc_native.codex_locator, "locate", return_value=(str(binary), "custom")))

    def test_native_starts_without_host_skill_catalog_or_memories(self):
        config = self.home / "config.toml"
        original = ('developer_instructions="synthetic marker"\n[skills]\ninclude_instructions=true\n'
                    '[memories]\nuse_memories=true\ngenerate_memories=true\n[mcp_servers.lab]\nenabled=true\n')
        config.write_text(original, encoding="utf8")
        command, env, _ = cc_native._settings()
        self.assertEqual(env["CODEX_HOME"], str(self.home))
        self.assertEqual(config.read_text(encoding="utf8"), original)
        self.assertNotIn("synthetic marker", " ".join(command))
        self.assertFalse(any("model_catalog_json" in flag for flag in command))
        for flag in ("skills.include_instructions=false", "skills.bundled.enabled=false",
                     "memories.use_memories=false", "memories.generate_memories=false",
                     'developer_instructions=""', "mcp_servers.lab.enabled=false",
                     "features.skip_host_skill_discovery=true", "include_collaboration_mode_instructions=false"):
            self.assertIn(flag, command)

    def test_only_global_file_can_accompany_sciauto_dynamic_tools(self):
        client = Mock(cwd=str(self.home / "empty"))
        body = {"system": "Use the selected project.", "tools": [
            {"name": "sciauto_activate_skill", "input_schema": {"type": "object"}}]}
        tools = official_tools.Offered(body)
        for source in ("AGENTS.md", "AGENTS.override.md", "project/AGENTS.md", "skills/other/SKILL.md"):
            client.call.return_value = {
                "instructionSources": [str(self.home / source)], "model": "fixture", "modelProvider": "openai",
                "thread": {"ephemeral": True, "id": "t"}, "approvalPolicy": "never", "sandbox": {"type": "readOnly"}}
            if "/" in source:
                with self.assertRaisesRegex(codex_stdio.Unavailable, "route_mismatch"):
                    cc_official._start(client, "fixture", body, time.monotonic()+3, tools)
            else:
                self.assertEqual(cc_official._start(client, "fixture", body, time.monotonic()+3, tools), "t")
            method, args, _ = client.call.call_args.args
            self.assertEqual(method, "thread/start")
            self.assertEqual(args["baseInstructions"], body["system"])
            self.assertEqual(args["developerInstructions"], tools.guidance())
            self.assertEqual(args["dynamicTools"][0]["name"], "sci_sciauto_activate_skill")
            self.assertEqual(args["selectedCapabilityRoots"], [])
