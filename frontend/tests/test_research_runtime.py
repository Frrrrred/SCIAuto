from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
import os
from unittest import skipUnless
from workbench import research_turn


def use(name, args, identity="k"):
    return "tool_use",[{"type":"tool_use","name":name,"id":identity,"input":args}]


class ResearchRuntime(TestCase):
    def setUp(self):
        folder=self.enterContext(TemporaryDirectory())
        self.task=SimpleNamespace(project_path=Path(folder),chat="fixture",id="0123456789abcdef0123456789abcdef",turn={"files":[{"name":"a.csv","text":"x\n3\n5"}]})
        self.body={"messages":[{"role":"user","content":"summary"}]}
        self.args={"attachment":"a.csv","column":"x"}

    def test_revocation_after_calculation_aborts_before_network_or_artifact_commit(self):
        upstream=Mock(return_value=use("sciauto_csv_summary",self.args))
        guard=Mock(side_effect=[None,None,PermissionError("grant revoked")])
        with self.assertRaises(PermissionError):
            research_turn.run(self.task,self.body,upstream,guard)
        self.assertEqual(1,upstream.call_count)

    def test_duplicate_and_over_budget_never_dispatch_next_request(self):
        for ids,count in [(["same","same"],2),(["one","two","three","four"],4)]:
            with self.subTest(ids=ids):
                provider=Mock(side_effect=[use("sciauto_read_attachment",{"attachment":"a.csv"},k) for k in ids])
                with self.assertRaises(ValueError):
                    research_turn.run(self.task,self.body,provider,lambda:None)
                self.assertEqual(count,provider.call_count)

    def test_kernel_produces_reopenable_notebook_and_validates_input_before_launch(self):
        from workbench import column_notebook
        with self.assertRaises(ValueError):
            column_notebook.prepare(self.task.turn["files"],self.args|{"code":"user input"},lambda:None)
        book=column_notebook.document("a,b\nx,2\ny,4","b")
        self.assertEqual(4,book["nbformat"])
        self.assertEqual(2,len(book["cells"]))
        self.assertNotIn("x,2",book["cells"][0]["source"])

    @skipUnless(os.environ.get("SCIAUTO_VERIFY_COLUMN_KERNEL")=="1","requires the pinned local Docker image")
    def test_real_kernel_output_and_shutdown(self):
        import json
        from workbench import column_notebook
        result,output=column_notebook.prepare(self.task.turn["files"],self.args,lambda:None)
        book=json.loads(output)
        self.assertEqual({"rows":2,"sum":"8","mean":"4","min":"3","max":"5"},result)
        self.assertEqual([1,2],[c["execution_count"] for c in book["cells"]])
        self.assertTrue(book["metadata"]["sciauto"]["kernelExited"])
