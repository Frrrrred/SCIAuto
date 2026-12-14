import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from workbench import cli_adapter_factory
from workbench.project import Project


class BoundCli(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.project=Project.create(Path(self.tmp)/"study")
        self.addCleanup(self.project.close)
        self.source=self.project.path/"sample.typ"
        self.source.write_text("A test",encoding="utf8")

    def test_configured_typesetter_timeout_never_falls_back(self):
        import os
        from workbench import bound_cli
        with patch.dict(os.environ, {"SCIAUTO_TYPESETTER_RPC_URL":"http://typesetter"}), \
             patch("workbench.container_rpc.try_project_sandbox_exec", side_effect=TimeoutError("role timeout")), \
             patch("workbench.research_engine.run", side_effect=AssertionError("host fallback")):
            item=bound_cli.invoke(self.project,"sample.typ","typst.compile",{})
            self.assertEqual(item["status"],"effect_unknown")

    def test_t17_old_file_is_not_a_receipt(self):
        from workbench.bound_cli import invoke
        self.source.with_suffix(".pdf").write_bytes(b"%PDF-old")
        with patch("workbench.research_engine.run",return_value={"ok":True,"sandbox":{"backend":"container","role":"manuscript_compiler"}}):
            out=invoke(self.project,"sample.typ","typst.compile",{})
        self.assertFalse(out["ok"])
        self.assertEqual(b"%PDF-old",self.source.with_suffix(".pdf").read_bytes())

    def test_t18_bind_version(self):
        from workbench.bound_cli import invoke
        with patch("workbench.research_engine.run",side_effect=AssertionError("unexpected dispatch")):
            out=invoke(self.project,"sample.typ","typst.compile",{},expected_sha="0"*64)
            self.assertEqual(out["status"],"source_changed")
            self.assertEqual(invoke(self.project,"sample.typ","unbound",{})["status"],"unbound")

    def test_t17_incomplete_producers_and_unknown(self):
        from workbench import bound_cli as cli
        import base64
        sandbox={"backend":"container","role":"manuscript_compiler","container":"producer-1"}
        malformed=base64.b64encode(b"%PDF-summary\\n%%EOF").decode()
        cases=[([{"ok":False,"error":"compile error"}],"failed"),
               ([{"ok":True,"sandbox":sandbox}],"failed"),
               ([{"ok":True,"sandbox":sandbox,"pdf":malformed},{"pages":[]}],"failed"),
               ([TimeoutError("timeout")],"effect_unknown")]
        for answers,expected in cases:
            with self.subTest(status=expected),patch("workbench.research_engine.run",side_effect=answers) as run:
                row=cli.invoke(self.project,"sample.typ","typst.compile",{})
                self.assertEqual(row["status"],expected)
                self.assertNotIn("output",row)
                self.assertTrue(all(c.kwargs.get("container_only") for c in run.call_args_list))
                lease=self.project.enter()
                try:self.assertEqual(cli.receipt(self.project,lease,row["actionId"]),row)
                finally:self.project.leave(lease)

    def test_t18_legacy_ok_without_action_is_only_a_preview(self):
        from workbench import bound_cli as cli, turns
        legacy={"ok":True,"tool":"typst.compile","args":{}}
        lease=self.project.enter()
        host=(self.project,lease,lambda:self.project.check(lease))
        try:
            with patch("workbench.research_engine.run",side_effect=AssertionError("unexpected dispatch")):
                preview=cli.bound_action(dict(legacy,action="preview",source_path="sample.typ"),host)
                self.assertEqual(preview["status"],"preview")
                self.assertNotIn("actionId",preview)
                with self.assertRaises(ValueError):
                    cli.bound_action(dict(legacy,action="artifact"),host)
                with self.project.transaction() as db:
                    self.assertFalse(turns.exists(db,"cli_receipts"))
        finally:
            self.project.leave(lease)

    def test_t18_wrapper_identity_and_original_authority(self):
        from workbench import bound_cli as cli,research_engine,research_mcp_server as mcp
        from workbench.plot_data import DataError
        from contextlib import redirect_stdout
        from io import StringIO
        import json,runpy,sys
        for rel in ("one/sample.typ","two/sample.typ"):
            path=self.project.path/rel
            path.parent.mkdir()
            path.write_bytes(self.source.read_bytes())
        bundles=[cli_adapter_factory.build_cli_adapter_bundle(self.project.path,source_path=r)
                 for r in ("one/sample.typ","two/sample.typ")]
        self.assertNotEqual(bundles[0]["wrapperPath"],bundles[1]["wrapperPath"])
        (self.project.path/"one/sample.typ").write_text("modified")
        with patch.object(sys,"argv",["wrapper","--project",str(self.project.path)]),redirect_stdout(StringIO()) as stream,self.assertRaises(SystemExit):
            runpy.run_path(str(self.project.path/bundles[0]["wrapperPath"]),run_name="__main__")
        self.assertEqual(json.loads(stream.getvalue())["status"],"source_changed")
        with patch.object(research_engine,"_inspect_cached_container_image",return_value=None),patch.object(research_engine,"_host_driver_fallback",side_effect=AssertionError):
            self.assertEqual(cli.invoke(self.project,"sample.typ","typst.compile",{})["status"],"failed")
        lease=self.project.enter()
        params={"action":"preview","source_path":"sample.typ"}
        try:
            self.assertEqual(mcp.dispatch_research_mcp_tool("bound_scientific_cli",params,host=(self.project,lease,lambda:self.project.check(lease)))["status"],"preview")
            with self.assertRaises(PermissionError):
                mcp.dispatch_research_mcp_tool("bound_scientific_cli",dict(params,action="execute",project_path=str(self.project.path)))
        finally:self.project.leave(lease)
        with self.assertRaises(PermissionError):
            cli.bound_action(dict(params,action="execute"),(self.project,lease,lambda:self.project.check(lease)))
