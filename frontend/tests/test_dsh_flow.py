"""DSH discovery, selective import and research execution with isolated local peers."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_official_tools_flow as official
from workbench import host_pair


SLUG = "dsh-assay"
SERVER = "summary"
TOOL = "mcp__summary__sum"
MARKER = "Check the sample total against three times the unrounded mean."
SKILL = f"---\nname: {SLUG}\ndescription: Verify synthesis counts\n---\n{MARKER}\n"


class ImportedResearchTools(TestCase):
    def setUp(self):
        self.openssl = host_pair._locate_openssl()
        home = Path(self.enterContext(TemporaryDirectory()))
        self.dsh = home / ".dsh"
        self.enterContext(patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home), PATH=str(home),
                                     APPDATA=str(home), LOCALAPPDATA=str(home), DSH_HOME=str(self.dsh),
                                     DSH_BUNDLED_SKILL_DIR=""))
        self.flow = official.OfficialResearchTools()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        # Only the DSH import may make the synthetic instrument available to this project.
        original = self.flow.ref["researchConnector"]
        self.flow.lib.drop_connector(self.flow.pid, original["version"], original["name"])
        self.assertFalse(self.flow.lib.connectors(self.flow.pid)["items"])
        self.enterContext(patch.object(official, "INSTRUMENT", TOOL))
        self.skill_file = self.dsh / "skills" / SLUG / "SKILL.md"
        self.skill_file.parent.mkdir(parents=True)
        self.skill_file.write_text(SKILL, encoding="utf-8")
        (self.dsh / "cordis.patch.yml").write_text(
            "- insert:\n"
            "    - id: mcp-summary\n"
            "      name: '@deepseek-ai/dsh-mcp-client'\n"
            "      config:\n"
            "        transport: streamable-http\n"
            f"        serverName: {SERVER}\n"
            f"        url: http://127.0.0.1:{self.flow.peer.server_port}/mcp\n", encoding="utf-8")

    def request(self, action, **args):
        return self.flow.lib.ecosystem_rpc(self.flow.pid, action, args)

    def pair_with_test_host(self):
        if not self.openssl:
            self.skipTest("The HostPair TLS fixture requires a locally installed OpenSSL")
        directory = self.dsh.parent / "pair"
        self.enterContext(patch.object(host_pair, "HOST", "127.0.0.1"))
        self.enterContext(patch.dict(os.environ, SCIAUTO_HOST_PAIR=str(directory)))
        srv = self.enterContext(host_pair.managed_pair_server(self.flow.endpoint, directory,
                                                              openssl=self.openssl))
        thread = Thread(target=srv.serve_forever, args=(.03,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(srv.shutdown)
        self.flow.lib._host_pair = host_pair.HostPair(directory)

    def discover_and_import(self):
        initial = self.request("discover")
        self.assertNotIn(SLUG, [s["slug"] for s in initial["skills"]])
        self.assertNotIn(SERVER, [m["name"] for m in initial["mcpServers"]])
        found = self.request("discover", includeDsh=True)
        skills = {s["slug"]: s for s in found["skills"] if s["sourceEcosystem"] == "dsh"}
        servers = {s["name"]: s for s in found["mcpServers"] if s["sourceEcosystem"] == "dsh"}
        self.assertIn(SLUG, skills)
        self.assertIn(SERVER, servers)
        self.assertNotIn(MARKER, json.dumps(found))
        selected = {"skills": {SLUG: skills[SLUG]["fingerprint"]},
                    "mcpServers": {SERVER: servers[SERVER]["fingerprint"]}}
        reply = self.request("import_discovered", scope="project", skillSlugs=[SLUG],
                             mcpNames=[SERVER], dshSelections=selected)
        self.assertEqual(reply["imported"]["skills"], [SLUG])
        self.assertEqual(reply["imported"]["mcpServers"], [SERVER])
        self.assertEqual(self.skill_file.read_text(encoding="utf-8"), SKILL)
        self.assertFalse(self.flow.peer.methods, "Discovery and import must not probe the server")
        items = self.flow.lib.connectors(self.flow.pid)["items"]
        row, = [entry for entry in items if entry["name"] == SERVER]
        return {"researchConnector": {"name": SERVER, "version": row["version"]}}

    def run_measurement(self):
        ref = self.discover_and_import()
        flow = self.flow
        version = ref["researchConnector"]["version"]
        self.assertEqual(flow.lib.probe_connector(flow.pid, SERVER, version)["tools"], ["sum"])
        self.assertFalse(flow.peer.calls)
        flow.steps = [(official.SKILL, {"slug": SLUG}),
                      (official.STATS, {"attachment": "counts.csv", "column": "count"}),
                      (TOOL, {"values": [2, 4, 9]})]
        data = {"name": "counts.csv", "text": "sample,count\na,2\nb,4\nc,9\n"}
        result, pending = flow.submit([data, ref], "allow")
        self.assertEqual(result["status"], "done", result)
        self.assertIn((TOOL, 0), pending)
        self.assertEqual(flow.peer.calls, [{"name": "sum", "arguments": {"values": [2, 4, 9]}}])
        tools = flow.lib.conversation(*flow.scope)["messages"][-1]["tools"]
        self.assertEqual([t["name"] for t in tools], [official.SKILL, official.STATS, TOOL])
        self.assertEqual(json.loads(tools[1]["value"])["mean"], "5")
        rounds = flow.rounds()
        self.assertNotIn(MARKER, rounds[0]["text"])
        self.assertIn(MARKER, rounds[1]["text"])
        self.assertIn("instrument-sum=15", rounds[-1]["text"])
        self.assertFalse(flow.proxy.sent)

    def test_imported_skill_and_approved_instrument_measure_the_same_samples(self):
        self.run_measurement()

    def test_paired_desktop_import_and_measurement_reach_the_host_over_tls(self):
        from workbench import dsh_catalog
        self.pair_with_test_host()
        with patch.object(dsh_catalog, "host_request", wraps=dsh_catalog.host_request) as received:
            self.run_measurement()
        operations = [(r.args[0]["op"], r.args[0].get("action")) for r in received.call_args_list]
        self.assertIn(("dsh_catalog", None), operations)
        self.assertIn(("dsh_skill", None), operations)
        self.assertIn(("dsh_mcp", "list"), operations)
        self.assertEqual(operations.count(("dsh_mcp", "call")), 1)

    def test_tls_lost_receipt_is_unconfirmed_and_never_replayed(self):
        import local_mcp
        from workbench import dsh_transport
        from workbench.tool_events import UnconfirmedToolResult
        self.pair_with_test_host()
        ref = self.discover_and_import()["researchConnector"]
        real = dsh_transport.serve
        def lose(config, action, *args):
            result = real(config, action, *args)
            if action == "call":
                raise OSError("lost receipt")
            return result
        lib = self.flow.lib
        with lib.selected(self.flow.pid) as (project,lease,_), patch.object(dsh_transport,"serve",lose):
            with self.assertRaises(UnconfirmedToolResult):
                local_mcp.invoke_tool(project,lease,ref,"sum",{"values":[2,4,9]},trust=lib.connector_trust(SERVER))
        self.assertEqual(len(self.flow.peer.calls),1)

    def test_import_is_not_permission_to_run_a_tool(self):
        ref = self.discover_and_import()
        self.flow.steps = [(TOOL, {"values": [2, 4, 9]})]
        result, pending = self.flow.submit([ref], "deny")
        self.assertNotEqual(result["status"], "done")
        self.assertEqual(pending, [(TOOL, 0)])
        self.assertIn("tools/list", self.flow.peer.methods)
        self.assertFalse(self.flow.peer.calls)
