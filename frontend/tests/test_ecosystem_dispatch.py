"""Offline contracts for the desktop ecosystem RPC, including authorization order."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch

import local_ecosystem_rpc as rpc
from sciauto.contracts import DomainError
from workbench import ecosystem_hub as hub


class EcosystemDispatch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = MagicMock(endpoint=None, _host_pair=None, _provider_hub=SimpleNamespace(credentials_dir=self.root))
        self.project, self.profile = Mock(), Mock()
        self.lib.selected.return_value.__enter__.return_value = (self.project, "lease", None)
        self.lib.profile_scope.return_value.__enter__.return_value = (self.profile, "personal")
        self.registry_factory = self.mock(hub, "PluginRegistry")
        self.registry = self.registry_factory.return_value
        self.discovery = self.mock(hub, "discover_host_ecosystem", return_value={"skills": []})
        self.fetch = self.mock(rpc, "_fetch_github_zip_base64")
        self.skill = self.mock(rpc, "_upsert_skill_zip", return_value={"slug": "calc"})
        self.mcp = self.mock(rpc, "_upsert_mcp_connector", return_value={
            "name": "demo", "transport": "stdio", "version": 2, "config": {"type": "stdio"},
        })
        self.lib.subagents.return_value = {"items": []}
        self.lib.project_instructions.return_value = self.lib.agent_file.return_value = {}
        self.agent = self.mock(rpc, "_upsert_subagent_profile", wraps=rpc._upsert_subagent_profile)
        self.rule = self.mock(rpc, "_append_rule_snippet", wraps=rpc._append_rule_snippet)

    def mock(self, module, name, **kwargs):
        return self.enterContext(patch.object(module, name, **kwargs))

    def invoke(self, op, project="p", **args):
        return rpc.handle_ecosystem_rpc(self.lib, project, op, args)

    def error(self, code, op, status=400, **kwargs):
        with self.assertRaises(DomainError) as raised:
            self.invoke(op, **kwargs)
        self.assertEqual((raised.exception.code, raised.exception.http_status), (code, status))

    def test_all_project_permissions_checked_before_handlers(self):
        permissions = {
            "read": "discover list_plugins list_skill_repos inspect_plugin export_plugin",
            "write": "import_discovered import_mcp_json create_skill create_mcp install_plugin toggle_plugin "
                     "uninstall_plugin add_skill_repo remove_skill_repo proxy_host_mcp unsupported",
        }
        self.project.check.side_effect = PermissionError("denied")
        for mode, ops in permissions.items():
            for op in ops.split():
                with self.subTest(op=op), self.assertRaises(PermissionError):
                    self.invoke(op, previewOnly=True, gitUrl="mock")
                self.project.check.assert_called_once_with("lease", mode)
                self.project.check.reset_mock()
        self.assertEqual(self.registry.method_calls, [])
        self.discovery.assert_not_called()
        self.fetch.assert_not_called()
        self.lib._publish_event.assert_not_called()

    def test_host_authorization_and_unknown_operation(self):
        self.registry.list_plugins.return_value = ["example"]
        result = rpc.handle_ecosystem_rpc(self.lib, " ", "", {"op": " list_plugins "})
        self.assertEqual(result, {"ok": True, "plugins": ["example"]})
        self.assertEqual(rpc.handle_ecosystem_rpc(self.lib, "", "", {})["skills"], [])
        self.lib.personal_id.assert_not_called()
        self.lib.selected.assert_not_called()
        self.profile.check.side_effect = PermissionError("blocked")
        with self.assertRaises(PermissionError):
            self.invoke("add_skill_repo", project="")
        self.registry.add_skill_repo.assert_not_called()
        self.lib.personal_id.assert_called_once_with()
        self.lib.profile_scope.assert_called_once_with(None)
        self.profile.check.assert_called_once_with("personal", "write")
        self.profile.check.side_effect = None
        for name in ("__init__", "_publish", "authorize", "ADD_SKILL_REPO"):
            self.error("unsupported_ecosystem_op", name, project="")
        self.assertEqual(self.profile.check.call_args_list, [call("personal", "write")] * 5)

    def test_default_project_registered_hub_and_operation_precedence(self):
        self.lib.ensure_default_project.return_value = {"id": "default-id"}
        self.lib._provider_hub, self.lib.endpoint = None, "local"
        server = SimpleNamespace(provider_hub=SimpleNamespace(credentials_dir=self.root), host_pair=None)
        lookup = self.mock(rpc.route_policy, "registered_server", return_value=server)
        result = rpc.handle_ecosystem_rpc(self.lib, " default ", args={"op": "add_skill_repo"})
        self.assertFalse(result["hostPairBridged"])
        self.lib.selected.assert_called_once_with("default-id")
        self.project.check.assert_called_once_with("lease", "read")
        lookup.assert_called_once_with("local")
        self.registry_factory.assert_called_once_with(self.root)
        self.registry.add_skill_repo.assert_not_called()
        server.provider_hub = None
        default = self.mock(rpc.provider_hub, "default_credentials_dir", return_value=self.root)
        rpc.handle_ecosystem_rpc(self.lib, args=["ignored"])
        default.assert_called_once_with()

    def test_discovery_merges_once_per_key_with_local_precedence(self):
        fields = {"skills": "slug", "plugins": "slug", "mcpServers": "name", "rules": "id", "subagents": "name"}
        local = {key: [{field: "here"}] for key, field in fields.items()}
        remote = {key: [None, {}, {field: "here"}, {field: "away", "sourceEcosystem": "ide"}, {field: "away"}]
                  for key, field in fields.items()}
        self.discovery.return_value = local
        pair = self.lib._host_pair = Mock()
        pair.host_ecosystem.return_value = remote
        result = self.invoke("discover")
        for key in fields:
            self.assertEqual(result[key], [local[key][0], {**remote[key][3], "viaHostPair": True}])
            self.assertNotIn("viaHostPair", remote[key][3])
        self.assertTrue(result["hostPairBridged"])
        self.assertEqual(result["countsByEcosystem"], {"agents": 5, "ide": 5})
        self.assertEqual(result["ecosystemsDetected"], ["agents", "ide"])
        self.assertEqual(result["installedPlugins"], self.registry.list_plugins.return_value)
        self.assertEqual(result["skillRepos"], self.registry.list_skill_repos.return_value)
        pair.host_ecosystem.side_effect = [[], OSError("x" * 222)]
        self.assertFalse(self.invoke("discover")["hostPairBridged"])
        self.assertEqual(self.invoke("discover")["hostPairNotice"], "x" * 200)

    def test_selective_import_local_and_bridged(self):
        self.mock(hub, "_discover_internal", return_value={
            "skills": [{"slug": "local", "localDir": self.root}],
            "mcpServers": [{"name": "local", "_rawConfig": {"type": "stdio"}}],
            "subagents": [{"name": "Editor", "description": "edit", "_prompt": "prompt"}],
            "rules": [{"id": "one", "_content": "rule"}],
        })
        self.mock(hub, "pack_directory_skill_zip_bytes", return_value=b"zip")
        pair = self.lib._host_pair = Mock()
        pair.host_ecosystem.return_value = {"mcpServers": [
            {"name": "local", "configPreview": {}}, {"name": "bridge", "configPreview": {"type": "http"}},
            {"name": "bridge", "configPreview": {}}, {"name": "bad", "configPreview": "invalid"},
        ]}
        pair.fetch_host_skill_archive.side_effect = [{"archiveBase64": "YQ=="}, {}]
        result = self.invoke("import_discovered", scope="host", skillSlugs=["LOCAL", "away", "missing"],
                             mcpNames=["local", "bridge", "bad", "missing"], subagentNames=["Editor", "unknown"],
                             ruleIds=["unknown", "one"])
        self.assertEqual(result["imported"], {
            "skills": ["local", "away"], "mcpServers": ["local", "bridge"], "subagents": ["Editor"], "rules": ["one"],
        })
        self.assertEqual(self.skill.call_args_list, [call(self.lib, "p", data, scope="host") for data in (b"zip", b"a")])
        self.assertEqual(self.mcp.call_args_list, [
            call(self.lib, "p", "local", {"type": "stdio"}, credentials_dir=self.root),
            call(self.lib, "p", "bridge", {"type": "http"}, credentials_dir=self.root),
        ])
        self.agent.assert_called_once_with(self.lib, "p", name="Editor", description="edit", prompt="prompt")
        self.rule.assert_called_once_with(self.lib, "p", "one", "rule", scope="host")
        self.lib._publish_event.assert_called_once_with("rail", project="p")
        pair.host_ecosystem.side_effect = OSError()
        self.assertEqual(self.invoke("import_discovered", mcpNames=["bridge"])["imported"]["mcpServers"], [])

    def test_import_updates_the_existing_agent_without_dropping_mcp_references(self):
        self.mock(hub, "_discover_internal", return_value={
            "skills": [], "mcpServers": [], "rules": [],
            "subagents": [{"name": "Editor", "description": "Edit", "_prompt": "Check citation sources"}],
        })
        self.lib.subagents.return_value = {"items": [
            {"name": "EDITOR", "filename": "earlier.md", "version": 7, "mcpServers": ["existing"]},
        ]}
        self.invoke("import_discovered", subagentNames=["Editor"])
        self.lib.save_subagent.assert_called_once_with("p", "earlier.md", 7, {
            "name": "Editor", "description": "Edit", "prompt": "Check citation sources",
            "skills": [], "mcpServers": ["existing"],
        })

    def test_import_rule_deduplicates_and_enforces_byte_limit_before_save(self):
        self.mock(hub, "_discover_internal", return_value={
            "skills": [], "mcpServers": [], "subagents": [],
            "rules": [{"id": "one", "_content": "spec"}, {"id": "empty", "_content": " "}],
        })
        for scope, read, write in (("project", self.lib.project_instructions, self.lib.save_project_instructions),
                                   ("host", self.lib.agent_file, self.lib.save_agent_file)):
            with self.subTest(scope=scope):
                read.return_value = {"version": 3, "content": "intro"}
                self.invoke("import_discovered", scope=scope, ruleIds=["one", "empty"])
                merged = write.call_args.args[-1]
                self.assertTrue(merged.startswith("intro\n\n<!-- sciauto-imported-rule:one -->\nspec"))
                self.assertEqual(write.call_args.args[:-1], ("p", 3) if scope == "project" else (3,))
                read.return_value = {"version": 4, "content": merged}
                self.invoke("import_discovered", scope=scope, ruleIds=["one"])
                write.assert_called_once()
                write.reset_mock()
                room = 48 * 1024 - len(merged.removeprefix("intro").encode("utf8"))
                read.return_value = {"version": 4, "content": "a" * room}
                self.invoke("import_discovered", scope=scope, ruleIds=["one"])
                self.assertEqual(len(write.call_args.args[-1].encode("utf8")), 48 * 1024)
                read.return_value = {"version": 4, "content": "汉" * (16 * 1024)}
                self.lib._publish_event.reset_mock()
                self.error("rules_too_large", "import_discovered", scope=scope, ruleIds=["one"])
                write.assert_called_once()
                self.lib._publish_event.assert_not_called()

    def test_mcp_preview_without_vaulting_and_commit(self):
        cfg = {"type": "stdio"}
        self.mock(hub, "parse_mcp_servers_json", return_value={"demo": cfg})
        normalize = self.mock(hub, "normalize_and_vault_mcp_config", return_value=("demo", cfg, ["secret"]))
        result = self.invoke("import_mcp_json", previewOnly=True)
        self.assertEqual(result["preview"], [{"name": "demo", "transport": "stdio", "configPreview": cfg, "hasSecrets": True}])
        normalize.assert_called_once_with("demo", cfg, vault_secrets=False)
        self.mcp.assert_not_called()
        self.lib._publish_event.assert_not_called()
        saved = self.invoke("import_mcp_json")
        self.assertEqual(saved["connectors"], [{"name": "demo", "transport": "stdio", "version": 2}])
        self.assertEqual(saved["imported"], ["demo"])
        self.lib._publish_event.assert_called_once_with("rail", project="p")

    def test_create_skill_and_mcp_aliases_probe_and_errors(self):
        self.error("missing_skill_name", "create_skill", name=" ")
        self.error("missing_mcp_name", "create_mcp")
        build = self.mock(hub, "build_skill_zip_bytes", return_value=b"skill")
        self.assertEqual(self.invoke("create_skill", slug="calc"), {"ok": True, "slug": "calc"})
        self.assertEqual(build.call_args.kwargs["name"], "calc")
        self.skill.assert_called_once_with(self.lib, "p", b"skill", scope="project")
        self.assertIsNone(self.invoke("create_mcp", name="test", command=" noop ", env={"K": "v"})["probe"])
        self.mcp.assert_called_once_with(self.lib, "p", "test",
                                        {"type": "stdio", "command": "noop", "args": [], "env": {"K": "v"}},
                                        credentials_dir=self.root)
        self.lib.probe_connector.assert_not_called()
        self.lib.probe_connector.side_effect = TimeoutError("x" * 300)
        res = self.invoke("create_mcp", name="test", transport=" HTTP ", url=" opaque ", headers={}, probe=True)
        self.assertEqual(self.mcp.call_args.args[3], {"type": "http", "url": "opaque", "headers": {}})
        self.lib.probe_connector.assert_called_once_with("p", "demo", 2)
        self.assertEqual(res["probe"], {"error": "x" * 240})
        self.invoke("create_mcp", name="test", type="SSE", transport="stdio", headers="invalid")
        self.assertEqual(self.mcp.call_args.args[3], {"type": "sse", "url": ""})
        self.mcp.side_effect = OSError("save failed")
        self.lib._publish_event.reset_mock()
        with self.assertRaises(OSError):
            self.invoke("create_mcp", name="test", probe=True)
        self.lib._publish_event.assert_not_called()

    def test_inspect_and_install_plugin_keep_private_payloads_internal(self):
        self.error("missing_archive", "inspect_plugin")
        meta = dict(slug="pack", name="Pack", version="1", description="desc", sha256="digest")
        parsed = dict(meta, skills=[dict(slug="calc", name="Calc", _zipBytes=b"a")],
                      subagents=[dict(name="Editor", description="", _prompt="prompt")],
                      rules=[dict(path="policy.md", _content="rule")],
                      mcpServers=[dict(name="demo", _rawConfig={"type": "stdio"})], _extra="private")
        parse = self.mock(hub, "parse_composite_plugin_archive", return_value=parsed)
        self.fetch.return_value = ("encoded", "pack.zip")
        self.registry.get_plugin.return_value = None
        preview = self.invoke("inspect_plugin", gitUrl="mock")["preview"]
        parse.assert_called_once_with("encoded", file_name="pack.zip")
        self.assertEqual(preview, dict(meta, alreadyInstalled=False, skills=[{"slug": "calc", "name": "Calc"}],
                                       rules=[{"path": "policy.md"}], mcpServers=[{"name": "demo"}],
                                       subagents=[{"name": "Editor", "description": ""}]))
        self.skill.assert_not_called()
        self.registry.upsert_plugin.assert_not_called()
        self.invoke("install_plugin", archive="provided", gitUrl="ignored", project="")
        self.fetch.assert_called_once_with("mock")
        parse.assert_called_with("provided", file_name="plugin.zip")
        self.rule.assert_called_once_with(self.lib, None, "pack:policy.md", "rule", scope="host")
        rec = self.registry.upsert_plugin.call_args.args[0]
        self.assertEqual(rec["scope"], "host")
        self.assertEqual(rec["_storedSkills"][0]["zipBase64"], "YQ==")
        self.assertEqual(rec["_storedMcps"], [{"name": "demo", "config": {"type": "stdio"}}])
        self.assertEqual(rec["_storedSubagents"], [{"name": "Editor", "prompt": "prompt", "description": ""}])
        self.lib._publish_event.assert_called_once_with("rail", project="")

    def test_toggle_and_uninstall_scope_and_missing_plugin(self):
        remove = self.mock(rpc, "_remove_skill_slug")
        remove_mcp = self.mock(rpc, "_remove_mcp_connector")
        remove_agent = self.mock(rpc, "_remove_subagent_profile")
        self.registry.get_plugin.return_value = None
        for op in ("toggle_plugin", "uninstall_plugin"):
            self.error("plugin_not_found", op, 404, slug="Missing")
        record = dict(skillSlugs=["calc"], mcpNames=["demo"], subagentNames=["Editor"],
                      _storedSkills=[{}, {"zipBase64": "YQ=="}], _storedMcps=[{"name": "demo", "config": {}}, {}],
                      _storedSubagents=[{}, {"name": "Editor"}])
        self.registry.get_plugin.return_value = {"_storedSkills": None, "_storedMcps": None}
        self.invoke("toggle_plugin", slug="older")
        self.registry.get_plugin.return_value = record
        self.invoke("toggle_plugin", slug="Pack", enabled=False)
        remove.assert_called_once_with(self.lib, "p", "calc", scope="project")
        remove_mcp.assert_called_once_with(self.lib, "p", "demo")
        remove_agent.assert_called_once_with(self.lib, "p", "Editor")
        self.assertFalse(record["enabled"])
        self.invoke("toggle_plugin", slug="pack")
        self.assertTrue(record["enabled"])
        self.skill.assert_called_once_with(self.lib, "p", b"a", scope="project")
        self.mcp.assert_called_once_with(self.lib, "p", "demo", {}, credentials_dir=self.root)
        self.agent.assert_called_once_with(self.lib, "p", name="Editor", description="", prompt="")
        self.assertEqual(self.invoke("uninstall_plugin", slug="Pack"), {"ok": True, "removed": "pack"})
        self.registry.remove_plugin.assert_called_once_with("pack")
        remove.assert_called_with(self.lib, "p", "calc", scope="both")
        record["scope"] = "host"
        self.invoke("uninstall_plugin", slug="Pack")
        remove.assert_called_with(self.lib, "p", "calc", scope="host")

    def test_export_filters_and_rules_precedence(self):
        import local_host_skills

        self.mock(local_host_skills, "resolved", side_effect=[LookupError(), ({"description": "d"}, "body")])
        build = self.mock(hub, "build_export_plugin_zip_bytes", return_value=("pack", b"a"))
        self.lib.connectors.return_value = {"items": [{"name": "yes"}, {"name": "no"}]}
        self.lib.subagents.return_value = {"items": [{"name": "Editor"}, {"name": "Reviewer"}]}
        self.lib.project_instructions.return_value = {"content": "project"}
        self.lib.agent_file.return_value = {"content": "host"}
        result = self.invoke("export_plugin", skillSlugs=["zz", "aa"], mcpNames=["yes"], subagentNames=["editor"],
                             includeProjectRules=True, includeHostRules=True)
        self.assertEqual(result, {"ok": True, "slug": "pack", "fileName": "pack.zip", "sizeBytes": 1, "archiveBase64": "YQ=="})
        params = build.call_args.kwargs
        self.assertEqual(params["rules_markdown"], "project")
        self.assertEqual(params["skills"], [{"slug": "zz", "description": "d", "body": "body"}])
        self.assertEqual(params["mcp_connectors"], [{"name": "yes"}])
        self.assertEqual(params["subagents"], [{"name": "Editor"}])
        self.invoke("export_plugin", project="", includeHostRules=True)
        self.assertEqual(build.call_args.kwargs["rules_markdown"], "host")

    def test_repo_subscription_operations(self):
        self.registry.list_skill_repos.return_value = ["entry"]
        self.registry.add_skill_repo.return_value = "entry"
        self.registry.remove_skill_repo.return_value = True
        added = self.invoke("add_skill_repo", url="repo", label="label")
        self.registry.add_skill_repo.assert_called_once_with("repo", label="label")
        self.assertEqual(added, {"ok": True, "repos": ["entry"], "repo": "entry"})
        self.assertEqual(self.invoke("list_skill_repos"), {"ok": True, "repos": ["entry"]})
        self.registry.list_skill_repos.return_value = []
        self.assertEqual(self.invoke("remove_skill_repo", url="repo"), {"ok": True, "repos": [], "removed": True})
        self.registry.remove_skill_repo.assert_called_once_with("repo")

    def test_only_explicitly_trusted_host_connectors_are_proxied(self):
        self.error("host_pair_unavailable", "proxy_host_mcp")
        self.lib._host_pair = object()
        self.error("host_pair_unavailable", "proxy_host_mcp")
        pair = self.lib._host_pair = Mock()
        self.lib.connectors.return_value = {"items": [{"name": "my_tool"}]}
        self.error("untrusted_host_mcp", "proxy_host_mcp", 403, server="other")
        self.lib.connectors.assert_called_once_with(None)
        pair.call_host_mcp.assert_not_called()
        self.invoke("proxy_host_mcp", server="my tool", arguments=[])
        pair.call_host_mcp.assert_called_once_with("my_tool", action="list_tools", tool_name="", arguments=None)
        response = self.invoke("proxy_host_mcp", server="my_tool", action="call_tool", tool="lookup", arguments={"x": 1})
        self.assertIs(response, pair.call_host_mcp.return_value)
        pair.call_host_mcp.assert_called_with("my_tool", action="call_tool", tool_name="lookup", arguments={"x": 1})
