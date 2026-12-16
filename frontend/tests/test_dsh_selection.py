"""Selection, revalidation and scope contracts for DSH imports."""
import base64
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, Mock, patch

from sciauto.contracts import DomainError
import local_ecosystem_rpc as rpc
from workbench import ecosystem_hub


class Selections(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.home / ".dsh"
        self.project = self.home / "lab"
        self.project.mkdir()
        self.enterContext(patch.dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home),
                                     DSH_HOME=str(self.root), DSH_BUNDLED_SKILL_DIR=""))
        self.lib = MagicMock(endpoint=None, _host_pair=None, _provider_hub=None)
        self.lib.selected.return_value.__enter__.return_value = (Mock(path=self.project), "lease", None)
        self.lib.project_path.return_value = str(self.project)
        self.lib.connectors.return_value = {"items":[]}
        self.lib.inspect_host_skill.return_value = dict(replaces=False,ticket="ok")
        self.lib.inspect_skill.return_value = dict(ticket="ok")
        registry = self.enterContext(patch.object(ecosystem_hub, "PluginRegistry")).return_value
        registry.list_plugins.return_value = []
        registry.list_skill_repos.return_value = []
        self.file = self.make(self.root, "plot")
        (self.root / "cordis.patch.yml").write_text(
            "- insert:\n    - id: example\n      name: '@deepseek-ai/dsh-mcp-client'\n"
            "      config:\n        serverName: calc\n        transport: streamable-http\n"
            "        url: http://127.0.0.1:8123/mcp\n", encoding="utf8")

    @staticmethod
    def make(root, name):
        path = root / "skills" / (name+".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nname: {name}\ndescription: Example\n---\nHidden payload\n",encoding="utf8")
        return path

    def request(self, op="discover", **args):
        return rpc.handle_ecosystem_rpc(self.lib, "lab", op, args)

    def choose(self, **kwargs):
        found = self.request(includeDsh=True)
        ids = {kind:{x[field]:x["fingerprint"] for x in found[kind] if x.get("fingerprint")}
               for kind,field in (("skills","slug"),("mcpServers","name"))}
        self.assertIn("calc", ids["mcpServers"])
        self.assertIn("plot", ids["skills"])
        return dict(skillSlugs=list(ids["skills"]), mcpNames=["calc"], dshSelections=ids, **kwargs)

    def test_opt_in_only_and_no_skill_source_or_untrusted_path_in_public_catalog(self):
        self.assertEqual(self.request()["skills"], [])
        self.assertEqual(self.request(includeDsh="yes")["skills"], [])
        view = self.request(includeDsh=True)
        self.assertEqual([r["slug"] for r in view["skills"]], ["plot"])
        self.assertNotIn("localDir", view["skills"][0])
        self.assertNotIn("Hidden payload", json.dumps(view))
        self.assertNotIn(str(self.home), str(view))
        self.assertEqual(view["mcpServers"][0]["name"], "calc")
        self.lib.put_connector.assert_not_called()

    def test_changed_service_stops_entire_selection_before_installing_skill(self):
        args = self.choose()
        path = self.root / "cordis.patch.yml"
        path.write_text(path.read_text().replace("8123","8177"))
        with self.assertRaises(DomainError):
            self.request("import_discovered", **args)
        self.lib.install_skill.assert_not_called()
        self.lib.put_connector.assert_not_called()

    def test_edited_skill_or_an_existing_target_must_not_be_overwritten(self):
        args = self.choose()
        self.file.write_text(self.file.read_text()+"More\n")
        with self.assertRaises(DomainError):
            self.request("import_discovered", **args)
        args = self.choose()
        dest = self.project/".agents"/"skills"/"plot"
        dest.mkdir(parents=True)
        with self.assertRaises(DomainError):
            self.request("import_discovered", **args)
        self.lib.install_skill.assert_not_called()
        self.lib.put_connector.assert_not_called()

    def test_project_skill_never_promoted_to_host(self):
        self.make(self.project/".dsh","local-plot")
        args = self.choose(scope="host")
        self.assertIn("local-plot",args["skillSlugs"])
        with self.assertRaises(DomainError):
            self.request("import_discovered", **args)
        self.lib.install_host_skill.assert_not_called()

    def test_distinct_skill_sources_with_same_name_are_not_silently_selected(self):
        self.make(self.project/".dsh","plot")
        view = self.request(includeDsh=True)
        self.assertTrue(view["skills"][0]["conflict"])
        self.assertNotIn("fingerprint",view["skills"][0])

    def test_docker_stale_package_is_not_saved(self):
        from workbench import dsh_catalog
        host = self.lib._host_pair = Mock()
        host.host_ecosystem.return_value = {}
        host.dsh_catalog.return_value = dsh_catalog.scan(self.home)
        host.dsh_skill.return_value = {"archiveBase64":base64.b64encode(b"wrong").decode()}
        args = self.choose()
        with self.assertRaises(DomainError):
            self.request("import_discovered", **args)
        self.lib.install_skill.assert_not_called()
        self.lib.put_connector.assert_not_called()

    def test_bound_connector_cannot_be_flattened_into_generic_json_or_export(self):
        from workbench.dsh_catalog import mcp_fingerprint
        cfg = {"type":"http","url":"http://localhost:9145/mcp"}
        cfg["dshHost"] = dict(name="assay",fingerprint=mcp_fingerprint("assay",cfg))
        with self.assertRaises(DomainError):
            ecosystem_hub.normalize_and_vault_mcp_config("assay",cfg,vault_secrets=False)
        with self.assertRaises(DomainError):
            ecosystem_hub.build_export_plugin_zip_bytes(name="example",version="1",description="test",
                mcp_connectors=[dict(name="assay",config=cfg)])

    def test_write_failure_requires_inspection_instead_of_an_automatic_retry(self):
        args = self.choose()
        self.lib.put_connector.side_effect = [dict(version=1),OSError("busy")]
        with self.assertRaisesRegex(DomainError,"部分"):
            self.request("import_discovered",**args)
        self.lib.install_skill.assert_called_once()
        self.assertEqual(self.lib.put_connector.call_count,2)

    def test_host_import_from_open_project_never_writes_project_connector(self):
        args = self.choose(scope="host")
        args["skillSlugs"] = []
        args["dshSelections"]["skills"] = {}
        self.request("import_discovered", **args)
        self.assertEqual([c.args[0] for c in self.lib.put_connector.call_args_list],[None])

    def test_unusable_service_is_blocked_before_import(self):
        path = self.root / "cordis.patch.yml"
        path.write_text(path.read_text().replace("http://127.0.0.1","https://metadata.google.internal"))
        service = self.request(includeDsh=True)["mcpServers"][0]
        self.assertTrue(service.get("blocked"))
        self.assertNotIn("fingerprint",service)

    def test_existing_mcp_is_never_replaced_or_trusted_by_name_only(self):
        args = self.choose()
        self.lib.connectors.return_value = {"items":[{"name":"calc","config":{"url":"http://localhost:8844/mcp"}}]}
        with self.assertRaises(DomainError):
            self.request("import_discovered", **args)
        self.lib.install_skill.assert_not_called()
        self.lib.put_connector.assert_not_called()
