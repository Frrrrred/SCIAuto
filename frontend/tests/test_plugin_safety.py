"""Offline archive round trips with an in-memory project and registry."""
import base64
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

import local_ecosystem_rpc as rpc
from sciauto.contracts import DomainError
from workbench import ecosystem_hub as hub


def archive(**files):
    data = BytesIO()
    with ZipFile(data, "w") as z:
        z.writestr("plugin.json", '{"name":"analysis"}')
        for name, content in files.items():
            z.writestr(name, content)
    return base64.b64encode(data.getvalue()).decode()


class PluginSafety(unittest.TestCase):
    def setUp(self):
        self.lib = MagicMock(endpoint=None, _host_pair=None, member_key=b"synthetic")
        self.lib._provider_hub.credentials_dir = Path("synthetic")
        self.lib.selected.return_value.__enter__.return_value = (MagicMock(), "lease", None)
        self.lib.subagents.return_value = {"items":[]}
        self.lib.connectors.return_value = {"items":[]}
        self.lib.project_instructions.return_value = {"content":""}
        self.lib.save_subagent.return_value = {"filename":"editor.md", "version":"v1"}
        self.state = {"plugins":[], "skillRepos":[]}
        self.enterContext(patch.object(hub.PluginRegistry, "_load", side_effect=lambda:deepcopy(self.state)))
        self.enterContext(patch.object(hub.PluginRegistry, "_save", side_effect=self.state.update))
        self.fetch = self.enterContext(patch.object(rpc, "_fetch_github_zip_base64"))
        self.bundle = archive(**{"agents/editor.md":"---\nname: editor\n---\nReview citations."})

    def rpc(self, op, project="a", **args):
        return rpc.handle_ecosystem_rpc(self.lib, project, op, args)

    def install(self, project="a", **source):
        source = source or {"archive":self.bundle}
        view = self.rpc("inspect_plugin", project, **source)["preview"]
        return self.rpc("install_plugin", project, previewToken=view["previewToken"], **source)["plugin"]

    def test_preview_binds_source_content_and_project_before_any_write(self):
        url = "https://github.com/example/demo"
        self.fetch.return_value = self.bundle, "demo.zip"
        preview = self.rpc("inspect_plugin", gitUrl=url)["preview"]
        self.assertTrue(preview.get("previewToken"))
        token = preview["previewToken"]
        for args in [{"gitUrl":url}, {"gitUrl":url+"2", "previewToken":token},
                     {"gitUrl":url, "previewToken":token, "project":"b"},
                     {"archive":self.bundle, "previewToken":token}]:
            with self.assertRaises(DomainError):
                self.rpc("install_plugin", **args)
        self.fetch.return_value = archive(**{"agents/editor.md":"Changed"}), "demo.zip"
        with self.assertRaises(DomainError):
            self.rpc("install_plugin", gitUrl=url, previewToken=token)
        self.lib.save_subagent.assert_not_called()
        self.assertEqual(self.state["plugins"], [])

    def test_installation_ids_isolate_identical_plugins_and_stale_actions(self):
        a = self.install()
        self.assertEqual(self.rpc("list_plugins", "b")["plugins"], [])
        b = self.install("b")
        self.assertNotEqual(a["installationId"], b["installationId"])
        self.assertEqual(self.rpc("list_plugins")["plugins"], [a])
        self.lib.subagents.return_value = {"items":[{"name":"editor","filename":"editor.md","version":"v1"}]}
        for op in ("toggle_plugin", "uninstall_plugin"):
            with self.assertRaises(DomainError):
                self.rpc(op, "b", slug="analysis", installationId=a["installationId"], enabled=False)
        self.lib.delete_subagent.assert_not_called()
        self.rpc("uninstall_plugin", "b", slug="analysis", installationId=b["installationId"])
        self.lib.delete_subagent.assert_called_once_with("b", "editor.md", "v1")
        self.assertEqual(self.rpc("list_plugins")["plugins"], [a])

    def test_legacy_plugins_stay_read_only(self):
        self.state["plugins"].append({"slug":"old", "scope":"project", "skillSlugs":["calc"]})
        self.assertTrue(self.rpc("list_plugins")["plugins"][0].get("needsReview"))
        for op in ("toggle_plugin","uninstall_plugin"):
            with self.assertRaises(DomainError):
                self.rpc(op, slug="old", enabled=False)
        self.assertEqual(len(self.state["plugins"]), 1)

    def test_changed_personal_connector_stops_uninstall_before_project_mutations(self):
        self.lib.put_connector.side_effect = [{"version":"host-v1"}, {"version":"project-v1"}]
        bundle = archive(**{"mcp.json":'{"mcpServers":{"demo":{"url":"https://example.org/mcp"}}}',
                            "agents/editor.md":"Review citations."})
        record = self.install(archive=bundle)
        self.lib.connectors.side_effect = lambda key: {
            "items":[{"name":"demo", "version":"project-v1" if key else "host-v2"}]}
        with self.assertRaises(DomainError):
            self.rpc("uninstall_plugin", slug="analysis", installationId=record["installationId"])
        self.lib.drop_connector.assert_not_called()
        self.lib.delete_subagent.assert_not_called()

    def test_existing_and_later_edited_resources_are_protected(self):
        self.lib.subagents.return_value = {"items":[{"name":"editor","filename":"editor.md","version":"other"}]}
        with self.assertRaises(DomainError):
            self.install()
        self.lib.save_subagent.assert_not_called()
        self.lib.subagents.return_value = {"items":[]}
        record = self.install()
        self.lib.subagents.return_value = {"items":[{"name":"editor","filename":"editor.md","version":"newer"}]}
        with self.assertRaises(DomainError):
            self.rpc("uninstall_plugin", slug="analysis", installationId=record["installationId"])
        self.lib.delete_subagent.assert_not_called()

    def test_export_rejects_empty_and_missing_selections(self):
        for choice in [{}, {"mcpNames":["missing"]}, {"subagentNames":["missing"]},
                       {"includeProjectRules":True}, {"includeProjectRules":"false"}]:
            with self.subTest(choice=choice), self.assertRaises(DomainError):
                self.rpc("export_plugin", **choice)

    def test_only_selected_mcp_is_packed(self):
        self.lib.connectors.return_value = {"items":[
            {"name":name,"config":{"type":"http","url":"https://example.org/mcp"}} for name in ["one","two"]]}
        result = self.rpc("export_plugin", mcpNames=["two"])
        with ZipFile(BytesIO(base64.b64decode(result["archiveBase64"]))) as z:
            self.assertEqual(set(z.namelist()), {"plugin.json", ".claude-plugin/plugin.json",".mcp.json","mcp_config.json"})
            self.assertNotIn(b'"one"', z.read(".mcp.json"))
            self.assertIn(b'"two"', z.read(".mcp.json"))
        self.lib.project_instructions.assert_not_called()
        self.lib.agent_file.assert_not_called()
        self.lib.subagents.assert_not_called()


class IsolatedProject(unittest.TestCase):
    def test_malformed_registry_cannot_be_silently_replaced(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        registry = hub.PluginRegistry(root)
        before = '{"plugins":{"legacy":{}}}'
        registry.registry_file.write_text(before, encoding="utf8")
        with self.assertRaises(DomainError):
            registry.upsert_plugin({"slug":"test", "projectId":"a", "installationId":"unique"})
        self.assertEqual(registry.registry_file.read_text(encoding="utf8"), before)

    def test_scoped_skill_and_mcp_lifecycle_keeps_sibling_project_and_local_edits(self):
        import local_backend

        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=root))
        self.enterContext(patch.object(rpc.provider_hub, "default_credentials_dir", return_value=root / "registry"))
        lib = local_backend.Library(root / "library", [])
        self.addCleanup(lib.notebooks.close_all)
        a, b = (lib.create(name)["id"] for name in ("Test A", "Test B"))

        def request(pid, op, **args):
            return rpc.handle_ecosystem_rpc(lib, pid, op, args)

        def install(pid, **extra):
            bundle = archive(**{"skills/plot/SKILL.md":"---\nname: plot\ndescription: Plot\n---\nShow error bars.", **extra})
            preview = request(pid, "inspect_plugin", archive=bundle)["preview"]
            record = request(pid, "install_plugin", archive=bundle, previewToken=preview["previewToken"])["plugin"]
            return {"slug":record["slug"], "installationId":record["installationId"]}

        first = install(a, **{"mcp.json":'{"mcpServers":{"demo":{"url":"https://example.org/mcp"}}}'})
        second = install(b)
        paths = [Path(lib.project_path(pid)) / ".agents/skills/plot/SKILL.md" for pid in (a, b)]
        self.assertTrue(all(p.is_file() for p in paths))
        self.assertEqual(len(lib.connectors(None)["items"]), 1)
        request(a, "toggle_plugin", enabled=False, **first)
        self.assertFalse(paths[0].exists())
        self.assertTrue(paths[1].exists())
        self.assertEqual(lib.connectors(None)["items"], [])
        request(a, "toggle_plugin", enabled=True, **first)
        self.assertTrue(paths[0].is_file())
        self.assertEqual(len(lib.connectors(a)["items"]), 1)
        paths[1].write_text("researcher's edits", encoding="utf8")
        with self.assertRaises(DomainError):
            request(b, "uninstall_plugin", **second)
        request(a, "uninstall_plugin", **first)
        self.assertEqual(paths[1].read_text(encoding="utf8"), "researcher's edits")
        self.assertEqual(request(a, "list_plugins")["plugins"], [])
        self.assertEqual(len(request(b, "list_plugins")["plugins"]), 1)
        self.assertEqual(lib.connectors(a)["items"], [])
        self.assertEqual(lib.connectors(None)["items"], [])
