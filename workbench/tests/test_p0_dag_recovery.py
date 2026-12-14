import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from contextlib import ExitStack,closing

from workbench import agent_tools,dag_executor as dag,dag_receipts as receipts

NODES=[dict(id="produce",title="Produce",tool="sciauto_write_file",args={"path":"out.txt","content":"sample"},after=[]),
       dict(id="read",title="Read",tool="sciauto_read_file",args={"path":"out.txt"},after=["produce"])]


def child(root,mode,queryable):
    root=Path(root)
    provider=root/"provider.sqlite"
    with closing(sqlite3.connect(provider)) as conn,conn:
        conn.execute("CREATE TABLE IF NOT EXISTS sends(op TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS answers(op TEXT PRIMARY KEY, body TEXT)")
    ctx=agent_tools.ToolContext(project_path=root,chat_id="same",job_id="job")
    def lookup(ctx,op):
        with closing(sqlite3.connect(provider)) as conn:
            row=conn.execute("SELECT body FROM answers WHERE op=?",(op,)).fetchone()
        return dict(json.loads(row[0]),operationId=op) if row else None
    if queryable:
        ctx.dag_reconcilers={"sciauto_write_file":lookup}
    real_save=dag.save_workflow_state
    def save(project,state):
        if mode=="project" and "produce" in state["done"]:os._exit(74)
        return real_save(project,state)
    def dispatch(ctx,tool,args):
        if tool=="sciauto_read_file":return json.dumps({"ok":True,"text":(root/"out.txt").read_text()})
        if mode=="intent":os._exit(72)
        (root/"out.txt").write_text("sample")
        result={"ok":True,"jobId":"external-"+ctx.call_id}
        with closing(sqlite3.connect(provider)) as conn,conn:
            conn.execute("INSERT INTO sends VALUES(?)",(ctx.call_id,))
            conn.execute("INSERT INTO answers VALUES(?,?)",(ctx.call_id,json.dumps(result)))
        if mode=="accepted":os._exit(73)
        if mode=="hold":time.sleep(.4)
        return json.dumps(result)
    with ExitStack() as stack:
        stack.enter_context(patch.object(dag,"save_workflow_state",save))
        stack.enter_context(patch.object(agent_tools,"execute_tool",dispatch))
        if mode=="before":stack.enter_context(patch.object(receipts,"claim",lambda *a,**kw:os._exit(71)))
        args=dict(action="resume" if mode=="resume" else "execute",workflow_id="study",nodes=NODES)
        result=dag.execute_dag_workflow(ctx,args)
        print(json.dumps(result))


class Recovery(unittest.TestCase):
    @staticmethod
    def argv(root,mode,queryable):
        return [sys.executable,"-B","-m","workbench.tests.test_p0_dag_recovery",str(root),mode,str(int(queryable))]

    def trial(self,mode,queryable,count,state):
        with tempfile.TemporaryDirectory() as td:
            p=subprocess.run(self.argv(td,mode,queryable),capture_output=True,timeout=90)
            self.assertEqual(p.returncode,{"before":71,"intent":72,"accepted":73,"project":74}[mode],p.stderr)
            p=subprocess.run(self.argv(td,"resume",queryable),capture_output=True,timeout=90)
            self.assertEqual(p.returncode,0,p.stderr)
            out=json.loads(p.stdout)
            self.assertEqual(out["status"],state,out)
            with closing(sqlite3.connect(Path(td)/"provider.sqlite")) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM sends").fetchone()[0],count)
            if state=="blocked":self.assertEqual(out["nodeStates"]["produce"],"effect_unknown")
            else:self.assertEqual(out["done"],["produce","read"])

    def test_t10(self):
        for mode,lookup,count,state in [("before",False,1,"complete"),("intent",False,0,"blocked"),
                                       ("accepted",True,1,"complete"),("accepted",False,1,"blocked"),
                                       ("project",False,1,"complete")]:
            with self.subTest(mode=mode,lookup=lookup):self.trial(mode,lookup,count,state)

    def test_t09_concurrent(self):
        with tempfile.TemporaryDirectory() as td:
            p=subprocess.Popen(self.argv(td,"hold",True),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            until=time.monotonic()+12
            while not (Path(td)/"out.txt").exists() and time.monotonic()<until:time.sleep(.01)
            next_run=subprocess.run(self.argv(td,"resume",True),capture_output=True,timeout=90)
            stdout,stderr=p.communicate(timeout=90)
            self.assertEqual(p.returncode,0,stderr)
            self.assertEqual(next_run.returncode,0,next_run.stderr)
            self.assertEqual(json.loads(stdout)["status"],"complete")
            self.assertEqual(json.loads(next_run.stdout)["status"],"complete")
            with closing(sqlite3.connect(Path(td)/"provider.sqlite")) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM sends").fetchone()[0],1)

if __name__=="__main__":
    child(sys.argv[1],sys.argv[2],bool(int(sys.argv[3])))
