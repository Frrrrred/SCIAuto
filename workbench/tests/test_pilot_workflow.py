from tempfile import TemporaryDirectory
from pathlib import Path
import json
import unittest
from unittest.mock import patch
from workbench import agent_tools, dag_executor


class PilotWorkflow(unittest.TestCase):
    def test_preflight_and_approval(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        (root/"data.json").write_text("[1]")
        spec=dict(metric="score", unit="fraction", split="holdout", datasetPath="data.json", sample="1",
                  independentUnit="subject",uncertaintyRule="point",thresholdSource="predeclared",
                  baseline="base",direction="higher",expected=.8,tolerance=0,continueRule="at_least")
        (root/"protocol.json").write_text(json.dumps(spec))
        ctx=agent_tools.ToolContext(project_path=root,chat_id="c",job_id="j")
        nodes=[dict(id="pilot",tool="sciauto_run_python",args={"code":"print(1)"},inputs=["data.json","protocol.json"],
                    outputs=["result.json"],writeScope=["result.json"]),
               dict(id="full",tool="sciauto_read_file",args={"path":"data.json"},after=["pilot"],requiresHumanApproval=True,
                    pilotGate=dict(node="pilot",protocol="protocol.json",measurement="result.json"))]
        state=dag_executor._build_or_merge_workflow_state(root,ctx,dict(workflow_id="wf",nodes=nodes))
        dag_executor.save_workflow_state(root,state)
        with self.assertRaisesRegex(ValueError,"先导"):
            dag_executor.mutate_workflow_graph(root,"wf","approve_gate",node_id="full")

        calls=[]
        def dispatch(ctx, tool, args):
            calls.append(tool)
            if tool == "sciauto_run_python":
                (root/"result.json").write_text(json.dumps(dict(spec,value=1)))
            return json.dumps({"ok":True,"text":"done"})

        with patch.object(agent_tools,"execute_tool",dispatch):
            dag_executor.execute_dag_workflow(ctx,dict(action="resume",workflow_id="wf"))
            approved,_=dag_executor.mutate_workflow_graph(root,"wf","approve_gate",node_id="full")
            self.assertTrue(approved["approvedGates"]["full"]["pilotVersion"])
            (root/"data.json").write_text("[0]")
            result=dag_executor.execute_dag_workflow(ctx,dict(action="resume",workflow_id="wf"))
        self.assertNotIn("full",result["done"])
        self.assertNotIn("sciauto_read_file",calls)
