import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from workbench import agent_tools,dag_executor,goal_plan


class DagAcceptance(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.root=Path(self.tmp)
        self.ctx=agent_tools.ToolContext(project_path=self.root,chat_id="chat",job_id="job")
        self.calls=[]
        self.nodes=[dict(id=k,title=k,tool="sciauto_read_file",args={"path":"data.txt"},after=deps)
                    for k,deps in (("a",[]),("b",[]),("c",["a","b"]))]
        (self.root/"data.txt").write_text("data")

    def run_dag(self,action,**args):
        return dag_executor.execute_dag_workflow(self.ctx,dict(action=action,workflow_id="study",**args))

    def test_t08_serial_and_replay(self):
        def call(ctx,tool,args):
            self.calls.append(ctx.call_id)
            return json.dumps({"ok":True,"text":"ok"})
        with patch.object(agent_tools,"execute_tool",call),patch("workbench.hooks_pkg.parallel_policy.effective_wave_workers",return_value=1):
            out=self.run_dag("execute",nodes=self.nodes)
            self.assertEqual(out["done"],["a","b","c"])
            self.assertEqual(len(set(self.calls)),3)
            self.run_dag("resume")
            self.assertEqual(len(self.calls),3)

    def test_t11_dependent_approvals(self):
        s={"tasks":{"a":{"after":[]},"b":{"after":["a"]},"c":{"after":[]}},"done":["a","b","c"],
           "approvedGates":{"b":1,"c":1},"nodeOutputs":{"b":{},"c":{}},"outputDigests":{"b":{},"c":{}}}
        goal_plan.cascade_invalidate_downstream(s,"a")
        self.assertEqual(set(s["approvedGates"]),{"c"})
        self.assertEqual(set(s["outputDigests"]),{"c"})

    def test_t08_parallel_and_same_destination(self):
        from threading import Barrier
        barrier=Barrier(2,timeout=15)
        def dispatch(ctx,tool,args):
            if len(self.calls)<2:
                self.calls.append(ctx.call_id)
                barrier.wait()
            return json.dumps({"ok":True})
        with patch.object(agent_tools,"execute_tool",dispatch),patch("workbench.hooks_pkg.parallel_policy.effective_wave_workers",return_value=2):
            out=self.run_dag("execute",nodes=self.nodes)
        self.assertEqual(set(out["done"]),{"a","b","c"})
        writes=[dict(id=k,tool="sciauto_write_file",writeScope=[k],args={"path":"same.txt"}) for k in ("a","b")]
        state={"pending":writes,"tasks":{w["id"]:{} for w in writes},"done":[]}
        self.assertEqual(len(dag_executor._select_next_wave(state,2)),1)

    def test_t09_fenced_late_and_explicit_generation(self):
        from workbench import dag_receipts as log
        dag_executor._workflows_dir(self.root)
        with log.transaction(self.root,self.ctx) as db:
            old=log.claim(db,"study","a",0,"sha",["path"],[],safe=True)
            db.execute("UPDATE dag_operations SET until=0 WHERE op=?",(old["op"],))
            fresh=log.claim(db,"study","a",0,"sha",["path"],[],safe=True)
            log.record(db,fresh,{"ok":True,"value":"fresh"},"done")
            late=log.record(db,old,{"ok":True,"value":"late"},"done")
            self.assertEqual(late["effectState"],"superseded")
            self.assertEqual(log.claim(db,"study","a",0,"sha",[],[])["result"]["value"],"fresh")
            self.assertEqual(db.execute("SELECT kind FROM dag_attempts ORDER BY seq DESC LIMIT 1").fetchone()[0],"late_receipt")
            x=log.claim(db,"study","b",0,"sha",["path"],[])
            log.record(db,x,{"ok":False,"effectState":"effect_unknown"},"unknown")
            self.assertEqual(log.claim(db,"study","b",1,"sha",["path"],[])["mode"],"wait")
            retry=log.claim(db,"study","b",1,"sha",["path"],[],supersedes=x["op"])
            self.assertEqual(retry["mode"],"dispatch")
            self.assertNotEqual(retry["op"],x["op"])

    def test_t11_revise_inputs_and_extend_without_repeating_unrelated_nodes(self):
        for name in ("one","other"):
            (self.root/name).write_text(name)
        nodes=[dict(id=k,title=k,tool="sciauto_read_file",args={"path":name},after=deps) for k,name,deps in
               (("a","one",[]),("b","one",["a"]),("c","other",[]))]
        def dispatch(ctx,tool,args):
            self.calls.append(ctx.call_id)
            return json.dumps({"ok":True,"text":(self.root/args["path"]).read_text()})
        with patch.object(agent_tools,"execute_tool",dispatch):
            self.run_dag("execute",nodes=nodes)
            before=dag_executor.load_workflow_state(self.root,"study")["nodeReceipts"]
            (self.root/"one").write_text("new")
            self.run_dag("resume")
            after=dag_executor.load_workflow_state(self.root,"study")["nodeReceipts"]
            self.assertNotEqual(before["a"]["operationId"],after["a"]["operationId"])
            self.assertNotEqual(before["b"]["operationId"],after["b"]["operationId"])
            self.assertEqual(before["c"]["operationId"],after["c"]["operationId"])
            dag_executor.mutate_workflow_graph(self.root,"study","add_node",node_spec=dict(id="d",tool="sciauto_read_file",args={"path":"other"}))
            self.assertEqual(set(self.run_dag("resume")["done"]),{"a","b","c","d"})
            self.assertEqual(len(self.calls),6)

    def test_t08_real_files_in_both_routes(self):
        for workers in (2,1):
            nodes=[dict(id=name,title=name,tool="sciauto_write_file",args=dict(path=f"{workers}-{name}.txt",content=name),
                        outputs=[f"{workers}-{name}.txt"]) for name in ("a","b")]
            nodes.append(dict(id="read",tool="sciauto_read_file",after=["a","b"],args={"path":f"{workers}-a.txt"}))
            with patch("workbench.hooks_pkg.parallel_policy.effective_wave_workers",side_effect=lambda *a,**kw:min(workers,kw["wave_size"])):
                out=dag_executor.execute_dag_workflow(self.ctx,dict(action="execute",workflow_id=f"route{workers}",nodes=nodes))
            self.assertEqual(out["status"],"complete",out)
            self.assertEqual(out["waves"][0]["parallel"],workers==2)
            state=dag_executor.load_workflow_state(self.root,"route"+str(workers))
            for name in ("a","b"):
                rel=f"{workers}-{name}.txt"
                self.assertEqual((self.root/rel).read_text(),name)
                self.assertEqual(state["nodeReceipts"][name]["outputDigests"][rel],__import__("hashlib").sha256(name.encode()).hexdigest())

    def test_t10_legacy_ready_write_is_ambiguous(self):
        nodes=[dict(id="write",tool="sciauto_write_file",args={"path":"out","content":"initial"}),
               dict(id="dependent",tool="sciauto_write_file",args={"path":"two","content":"later"},after=["write"])]
        state=dag_executor._build_or_merge_workflow_state(self.root,self.ctx,dict(workflow_id="study",nodes=nodes))
        state.pop("ledgerVersion")
        state["status"]="running"
        dag_executor.save_workflow_state(self.root,state)
        (self.root/"out").write_text("old effect")
        with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("duplicate effect")) as send:
            result=self.run_dag("resume")
        self.assertEqual(result["nodeStates"]["write"],"effect_unknown")
        self.assertEqual((self.root/"out").read_text(),"old effect")
        self.assertFalse((self.root/"two").exists())
        send.assert_not_called()

    def test_t09_t11_conflicting_writes_retry_and_explicit_rerun(self):
        nodes=[dict(id=k,tool="sciauto_write_file",args=dict(path="same.txt",content=k)) for k in ("a","b")]
        old_values=[]
        effect={}
        fail_once=[True]
        def send(ctx,tool,args):
            dest=self.root/args["path"]
            old_values.append(dest.read_text() if dest.exists() else None)
            dest.write_text(args["content"])
            effect[ctx.call_id]=dict(operationId=ctx.call_id,ok=True)
            if fail_once and fail_once.pop():
                raise TimeoutError("provider accepted; response delayed")
            return json.dumps(effect[ctx.call_id])
        queried=[]
        def lookup(ctx,op):
            queried.append(op)
            return effect[op]
        self.ctx.dag_reconcilers={"sciauto_write_file":lookup}
        with patch.object(agent_tools,"execute_tool",send):
            self.run_dag("execute",nodes=nodes)
            first=next(iter(effect))
            recovered=self.run_dag("resume")
            self.assertEqual(recovered["status"],"complete",recovered)
            self.assertEqual(queried,[first])
            self.assertEqual(old_values,[None,"a"])
            before=dag_executor.load_workflow_state(self.root,"study")["nodeReceipts"]["a"]
            self.run_dag("rerun_node",node_id="a")
            after=dag_executor.load_workflow_state(self.root,"study")["nodeReceipts"]["a"]
            self.assertNotEqual(before["operationId"],after["operationId"])
            self.assertEqual((self.root/"same.txt").read_text(),"a")
