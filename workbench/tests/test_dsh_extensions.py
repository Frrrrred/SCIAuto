"""Offline DSH fixtures. No CLI, plugins or discovered servers are run."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workbench import dsh_extensions as ext


CLIENT = """- insert:
    - id: mcp-summary
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: summary
        transport: streamable-http
        url: http://127.0.0.1:8123/mcp
"""
SERVER = """- id: papers-row
  name: '@deepseek-ai/dsh-mcp-manager/server'
  config:
    serverName: papers
    transport: stdio
    command: papers-mcp
    args: ['--stdio']
"""


class Extensions(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "private-dsh"
        self.root.mkdir()
        self.profile = self.root / "profiles" / "headless"
        self.profile.mkdir(parents=True)

    def write(self, body, name="cordis.patch.yml", parent=None):
        (parent or self.root).joinpath(name).write_text(body, encoding="utf-8-sig")

    def scan(self):
        with patch("subprocess.Popen", side_effect=AssertionError("must never run plugins")):
            data = ext.discover(self.root)
        self.assertNotIn("PRIVATE", json.dumps(data))
        self.assertNotIn("private-dsh", json.dumps(data))
        return data

    def test_multilayer_profile_declares_clients_plugins_and_manager(self):
        self.write(SERVER, "cordis.yml", self.profile)
        self.write("""- id: mcp-manager
  config:
    servers:
      zotero:
        transport: stdio
        command: zotero-mcp
      private:
        transport: stdio
        command: mcp
        env:
          TOKEN: PRIVATE
      off:
        enabled: false
        transport: stdio
        command: zotero-mcp
""", parent=self.profile)
        self.write(CLIENT)
        data = self.scan()
        self.assertEqual(data["mcpServers"], {
            "summary": {"type": "http", "url": "http://127.0.0.1:8123/mcp"},
        })
        self.assertEqual(set(data["blockedServers"]), {"private", "off", "papers", "zotero"})
        self.assertTrue(data["notices"])

    def test_bundles_and_named_rows_expose_only_native_metadata(self):
        self.write(json.dumps({
            "dsh":{"profile":{"bundles":["@org/lit-bundle","@org/lit-bundle","@org/extra","../PRIVATE"]}},
            "dependencies":{"@org/lit-bundle":"1.2.0","@org/extra":"file:../PRIVATE","other":"1.1.1"}
        }), "package.json", self.profile)
        self.write("""- insert:
    - id: worker
      name: '@org/lit-plugin'
      config:
        source: !!js process.env.PRIVATE
""")
        rows = self.scan()["plugins"]
        self.assertEqual({row["name"] for row in rows}, {"@org/lit-bundle", "@org/extra", "@org/lit-plugin"})
        self.assertEqual(len(rows), 3)
        self.assertEqual(next(r for r in rows if r["name"]=="@org/lit-bundle")["version"],"1.2.0")
        for row in rows:
            self.assertTrue(row["nativeOnly"])
            self.assertEqual(row["sourceEcosystem"], "dsh")
            self.assertTrue(row["slug"].startswith("dsh-"))

    def test_repeated_profile_only_once_but_disagreement_blocks(self):
        web=self.profile.parent/"web"
        web.mkdir()
        self.write(CLIENT,parent=web)
        self.write(CLIENT,parent=self.profile)
        self.assertEqual(list(self.scan()["mcpServers"]),["summary"])
        self.write(CLIENT.replace("8123","8124"),parent=web)
        data=self.scan()
        self.assertEqual(data["mcpServers"],{})
        self.assertEqual(data["blockedServers"],["summary"])

    def test_home_disable_wins_and_no_reactivation_of_shadowed_rows(self):
        self.write(CLIENT,parent=self.profile)
        self.write("- id: mcp-summary\n  disabled: true\n")
        self.assertFalse(self.scan()["mcpServers"])

    def test_only_enabled_static_entries_from_the_manager_can_be_imported(self):
        self.write("""- id: mcp-manager
  config:
    servers:
      local:
        transport: streamable-http
        url: https://papers.example/mcp
      disabled:
        transport: streamable-http
        url: https://papers.example/mcp
        enabled: false
      invalid:
        transport: streamable-http
        url: http://127.0.0.1:0/mcp
- id: unrelated
  name: unrelated
  config:
    servers:
      fake:
        transport: streamable-http
        url: https://papers.example/mcp
""")
        data=self.scan()
        self.assertEqual(data["mcpServers"],{"local":{"type":"http","url":"https://papers.example/mcp"}})
        self.assertEqual(data["blockedServers"],["disabled","invalid"])

    def test_file_at_the_limit_parses_but_growth_during_read_is_rejected(self):
        patch_file=self.root/"cordis.patch.yml"
        padding=b"#"*(ext._MAX_BYTES-len(CLIENT.encode()))
        patch_file.write_bytes(padding+b"\n"+CLIENT.encode()[:-1])
        self.assertIn("summary",self.scan()["mcpServers"])
        before=patch_file.stat()
        patch_file.write_bytes(patch_file.read_bytes()+b" ")
        original=Path.lstat
        with patch.object(Path,"lstat",lambda p:before if p==patch_file else original(p)):
            self.assertFalse(self.scan()["mcpServers"])

    def test_sensitive_or_incompatible_configuration_does_not_enter_import_set(self):
        for change in ("http://127.0.0.1:8123/mcp?key=PRIVATE", "https://PRIVATE@papers.test/mcp",
                       "https://api.example/PRIVATE", "https://example/mcp#PRIVATE", "https://example:99000/mcp",
                       "http://example/mcp", "!!js process.env.PRIVATE", "https://example/mcp\n        headers:\n          Authorization: PRIVATE",
                       "https://example/mcp\n        oauth:\n          credentialKey: PRIVATE"):
            self.write(CLIENT.replace("http://127.0.0.1:8123/mcp",change))
            with self.subTest(change=change):
                data=self.scan()
                self.assertFalse(data["mcpServers"])
                self.assertIn("summary",data["blockedServers"])
        for line in ("args: [--token, PRIVATE]", "args: [PRIVATE]", "env: {TOKEN: PRIVATE}",
                     "cwd: /PRIVATE", "args: ['-c', 'PRIVATE']", "expandTemplates: true"):
            self.write(SERVER.replace("args: ['--stdio']",line))
            self.assertEqual(self.scan()["blockedServers"],["papers"])
        self.write(SERVER.replace("papers-mcp","/PRIVATE/tool"))
        self.assertEqual(self.scan()["blockedServers"],["papers"])

    def test_custom_skill_locations_only_from_static_skill_rows(self):
        self.write("""- id: skill-filesystem
  name: '@deepseek-ai/dsh-skill-filesystem'
  config:
    customSkillDirs:
      - skills-two
      - 'other skills'
      - 'PRIVATE/\u0024{UNTRUSTED}'
- id: unrelated
  name: '@org/unrelated'
  config:
    customSkillDirs: [PRIVATE]
""")
        self.scan()
        self.assertEqual(ext.custom_skill_dirs(self.root),("skills-two","other skills"))

    def test_ambiguous_or_malformed_rows_never_execute_and_later_scans_refresh(self):
        for doc in (CLIENT.replace("url:", "url: https://test/mcp\n        url:"),
                    "x: &x [*x]\n", CLIENT + "a" * (256*1024), " " * 200 + CLIENT, "["*1100,
                    "- insert:\n    - id: PRIVATE\n      config: !!js process.env.PRIVATE"):
            self.write(doc)
            self.assertFalse(self.scan()["mcpServers"])
        self.write(CLIENT)
        self.assertIn("summary",self.scan()["mcpServers"])

    def test_skip_links_and_missing_sources(self):
        self.assertFalse(ext.discover(self.root/"absent")["mcpServers"])
        self.write(CLIENT)
        file=self.root/"cordis.patch.yml"
        orig=ext.is_reparse_or_link
        for target in (file,self.root):
            with patch.object(ext,"is_reparse_or_link",lambda p:p==target or orig(p)):
                self.assertFalse(self.scan()["mcpServers"])

    def test_mixed_literal_and_opaque_settings_preserve_native_metadata_and_static_rows(self):
        self.write("""- id: web
  name: '@foo/dsh-research'
  config:
    instructions: |
      PRIVATE
      - id: invalid
        name: '@example/not-a-plugin'
    variable: !!js >
      process.env.PRIVATE
""" + CLIENT)
        self.write(json.dumps({"dependencies": {
            "@deepseek-ai/dsh-mcp-client": "0.3.0", "dsh-citations": "1.2.0",
            "default-library": "0.3.0"
        }}), "package.json", self.profile)
        data = self.scan()
        self.assertEqual([*data["mcpServers"]], ["summary"])
        self.assertEqual({p["name"] for p in data["plugins"]},
                         {"@foo/dsh-research", "@deepseek-ai/dsh-mcp-client", "dsh-citations"})

    def test_never_treat_multiple_links_as_dsh_settings(self):
        self.write(CLIENT, "borrowed")
        try:
            os.link(self.root / "borrowed", self.root / "cordis.patch.yml")
        except OSError:
            self.skipTest("filesystem has no hard links")
        self.assertFalse(self.scan()["mcpServers"])

    def test_untrusted_syntax_or_remote_home_cannot_escape(self):
        with patch.object(ext, "is_reparse_or_link", return_value=False), \
                patch.object(ext, "_profiles", side_effect=AssertionError("invalid home")):
            for home in (self.root/"..", Path("//not-a-host/work/data"), Path("relative")):
                self.assertFalse(ext.discover(home)["mcpServers"])
        self.write(CLIENT.replace("        serverName: summary", "        serverName: summary\n        headers: !!js process.env.PRIVATE"))
        self.assertFalse(self.scan()["mcpServers"])
        self.write(CLIENT.replace("serverName: summary","serverName: summary\n        command: ignored"))
        self.assertFalse(self.scan()["mcpServers"])
