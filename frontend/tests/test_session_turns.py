from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from local_backend import Library
from workbench import turns
from workbench.jobs import Jobs
from workbench.models import Catalogue, PublishedModel, ChoiceError, Endpoint
from workbench.project import Project, Busy, AccessDenied
from sciauto.messages import TARGET_MODEL


class ConversationTurns(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.lib=Library(self.root,[],Endpoint(str(self.root/"test.exe"), "b"*64, 15721))
        self.project=self.lib.create("合成观测")
        self.scope=(self.project["id"],self.lib.new_chat(self.project["id"])["id"])
        self.model=PublishedModel(TARGET_MODEL,"观测模型")
        self.lib.manager=Mock()
        self.lib.manager.catalogue.return_value=Catalogue(self.lib.endpoint,(45,3),(self.model,))
        self.ver=self.lib.models(*self.scope)["version"]
        self.lib.choose(*self.scope,self.ver,TARGET_MODEL)
        self.key="9"*32
        self.options={"effort":"low","mode":"solo"}
        self.lib.set_options(*self.scope,self.ver,TARGET_MODEL,self.options)

    def send(self, options=None, files=None):
        return self.lib.send_turn(*self.scope,self.ver,TARGET_MODEL,self.key,"任务",options or self.options,files or [])

    def test_turn_preview_arrives_while_the_model_is_still_blocked(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from local_backend import current_sid

        first, release = Event(), Event()
        def delayed(owner, body, model, send, receipt, publish, check, **kwargs):
            publish(0, "")
            publish(0, "第一段")
            first.set()
            if not release.wait(8):
                raise TimeoutError("test did not release the model")
            publish(0, "，第二段")
            return "end_turn", [{"type":"text","text":"第一段，第二段"}]

        actor = current_sid()
        project, chat = self.scope
        other = self.lib.new_chat(project)["id"]
        bus = self.lib.event_bus
        start = bus.current_seq
        with patch.object(self.lib.manager, "connect"), patch("workbench.jobs.process_key", return_value=(45,3)), \
                patch("workbench.wire.published",return_value=(self.model,)), \
                patch("workbench.wire.streaming",side_effect=delayed), ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.send)
            try:
                self.assertTrue(first.wait(8))
                cursor, events = bus.wait_since(start, actor=actor, project=project, timeout_sec=0)
                updates = [e for e in events if e["topic"] == "turn-preview"]
                self.assertGreaterEqual(len(updates), 2)  # Prompt and first nonempty delta.
                self.assertTrue(all(e["chat"] == chat and "payload" not in e for e in updates))
                self.assertFalse(bus.wait_since(start,actor="unrelated",timeout_sec=0)[1])
                with patch("local_turns.workspace_details", side_effect=AssertionError("full history fetched")):
                    state = self.lib.turn_preview(*self.scope)
                    self.assertEqual(state["preview"], {"prompt":"任务","text":"第一段"})
                    self.assertEqual((state["project"],state["id"]), self.scope)
                    self.assertTrue(state["stopId"])
                    self.assertIsNone(self.lib.turn_preview(project,other)["preview"])
                    with self.assertRaises(AccessDenied):
                        self.lib.turn_preview(project,"wrong-chat")
                self.assertFalse(result.done())
            finally:
                release.set()
            self.assertEqual(result.result(timeout=8)["status"], "done")
        self.assertTrue(any(e["topic"] == "turn-preview" for e in bus.wait_since(cursor,actor=actor,timeout_sec=0)[1]))
        self.assertIsNone(self.lib.turn_preview(*self.scope)["preview"])
        self.assertEqual([m["content"] for m in self.lib.conversation(*self.scope)["messages"]],
                         ["任务","第一段，第二段"])

    def test_live_metadata_only_publishes_public_tool_progress_and_coalesces_tokens(self):
        with self.lib.selected(self.scope[0]) as (_, lease, jobs):
            task = jobs.enqueue(lease,self.scope[1],self.lib.manager.catalogue.return_value,"expanded context",
                                turn={"draft":"公开指令","files":[],"options":self.options})
            try:
                start = self.lib.event_bus.current_seq
                turns.LiveReplies.update_meta(task.id,thinking="private",activeTool="read",focus="读取文件")
                for _ in range(200):
                    jobs.live.push(task.id,0,"字")
                preview = self.lib.turn_preview(*self.scope)["preview"]
                self.assertEqual((preview["activeTool"],preview["text"]),("read","字"*200))
                self.assertNotIn("private", str(preview))
                self.assertNotIn("expanded context", str(preview))
                self.assertTrue(1 <= self.lib.event_bus.current_seq - start <= 3)
                self.lib.stop_turn(*self.scope,task.id)
                self.assertIsNone(self.lib.turn_preview(*self.scope)["preview"])
            finally:
                jobs.abandon_unstarted(task)
            self.assertEqual(jobs.live.read(task.id),"")
            self.assertFalse(jobs.live.has_meta(task.id))

    def test_t29_live_research_edit_and_public_replay(self):
        mode={"mode":"research","effort":"low"}
        key,chat=self.scope
        root=Path(self.lib.project_path(key))
        (root/"scale.txt").write_bytes(b"scale=1\n")
        self.lib.set_options(*self.scope,self.ver,TARGET_MODEL,mode)
        self.lib.tool_policy(key,chat,"sciauto_edit_file","allow",0)
        steps=iter([("read","sciauto_read_file",{"path":"scale.txt"}),
                    ("wrong","sciauto_edit_file",{"path":"scale.txt","target":"scale=99","replacement":"scale=2"}),
                    ("fix","sciauto_edit_file",{"path":"scale.txt","target":"scale=1","replacement":"scale=2"})])
        def local_model(owner,body,*args,**kwargs):
            call=next(steps,None)
            if call is None:return "end_turn",[dict(type="text",text="Checked the calibration")]
            ident,name,params=call
            self.assertIn(name,[t["name"] for t in body["tools"]])
            return "tool_use",[dict(type="tool_use",name=name,id=ident,input=params)]
        with patch.object(self.lib.manager,"connect"),patch("workbench.jobs.process_key",return_value=(45,3)),patch(
                "workbench.wire.published",return_value=(self.model,)),patch("workbench.wire.streaming",side_effect=local_model):
            result=self.send(options=mode)
        self.assertEqual(result["status"],"done",result)
        self.assertEqual((root/"scale.txt").read_bytes(),b"scale=2\n")
        # The RPC action and operation are distinct.
        front=lambda op,**args:self.lib.lab_resources(key,"r18-front",dict(action="export-benchmark",benchmarkAction=op,chat=chat,**args))
        found=front("mine")
        self.assertEqual(len(found["episodes"]),1,found)
        record=found["episodes"][0]
        self.assertEqual(record["permission"]["policy"]["mode"],"allow")
        self.assertIn("sciauto_edit_file",[s["name"] for s in record["schemas"]])
        (root/"scale.txt").write_bytes(b"later");(root/"unrelated.txt").write_bytes(b"private")
        out=front("export",caseId="scale_v1",episode=record["episode"],wrongFiles={"scale.txt":"scale=0"},
                  verifierCode="from pathlib import Path\nassert Path('scale.txt').read_text().strip()=='scale=2'")
        self.assertEqual([v["exitCode"] for v in out["examples"].values()],[1,0,1])
        self.assertEqual(set(out["decision"]["fileVersions"]),{"scale.txt"})
        print("T29-LIVE",record["episode"],out["environment"]["imageId"],out["decision"]["permission"],out["falsePositive"],out["falseNegative"])

    def test_t22_calendar_rpc_and_tool_share_revisions(self):
        import hashlib,json
        from workbench import agent_tools
        key,chat=self.scope
        with self.lib.selected(key) as (project,lease,_):
            ctx=agent_tools.ToolContext(project_path=project.path,chat_id=chat,job_id="calendar",lease=lease)
            source_file=project.path/"meeting.txt"
            quote="Synthetic Meeting 2027-02-19 UTC"
            archive=("<html><head><link rel=\"canonical\" href=\"https://meeting.example/program\"></head><body>"+quote+"</body></html>").encode()
            source_file.write_bytes(archive)
            source=dict(path=source_file.name,sha256=hashlib.sha256(archive).hexdigest(),quote=quote,
                        checkedAt="2026-01-01T00:00:00+00:00",venue="Synthetic Meeting",timezone="UTC",url="https://meeting.example/program")
            args=dict(deadline="2027-02-10",as_of="2027-01-02T00:00:00+00:00",timezone_name="UTC",
                tasks=[dict(id="fit",hours=16,resource="author"),dict(id="review",hours=8,depends_on=["fit"],resource="author")],
                capacity=dict(author=8),feedback_days=1,buffer_days=1,
                alternatives=[dict(tier="match",venue="Synthetic Meeting",date="2027-02-19",source=source)])
            def compare():
                rpc=self.lib.lab_resources(key,"r16-academic",dict(args,action="submission-plan"))
                tool=json.loads(agent_tools.execute_tool(ctx,"sciauto_submission_planner",args))
                for field in ("criticalPath","milestones","tierPortfolio","deadlineUtc","feasible"):
                    self.assertEqual(rpc[field],tool[field])
                return rpc
            old=compare()
            self.assertIsNotNone(old["tierPortfolio"][1]["officialDeadline"])
            source["url"]="https://unrelated.example/program"
            self.assertIsNone(compare()["tierPortfolio"][1]["officialDeadline"])
            source["url"]="https://meeting.example/program"
            args["capacity"]["author"]=4;args["tasks"][0]["hours"]=64
            args["timezone_name"]="America/New_York"
            source_file.unlink()
            new=compare()
            self.assertIsNone(new["tierPortfolio"][1]["officialDeadline"])
            self.assertNotEqual(old["deadlineUtc"],new["deadlineUtc"])
            self.assertNotEqual(old["milestones"],new["milestones"])

    def test_t21_hypotheses_link_saved_messages_and_corrections(self):
        with patch.object(Jobs,"_request",return_value=("end_turn",[{"type":"text","text":"Alternative calibration"}])):
            self.send()
        scope,chat=self.scope
        def rpc(action,**kw):
            return self.lib.lab_resources(scope,"r18-front",dict(action="hypothesis-tree",treeOp=action,chat=chat,**kw))
        with self.lib.selected(scope) as (project,lease,_),project.transaction() as db:
            msgs=db.execute("SELECT m.n,m.text FROM messages m JOIN jobs j ON m.job=j.id WHERE j.chat=? ORDER BY m.n",(chat,)).fetchall()
        models=[rpc("add",title=m[1],source=dict(messageId=m[0],quote=m[1]))["node"] for m in msgs]
        self.assertEqual(len(models),2)
        child=rpc("add",title="dependent",parentId=models[1]["id"])["node"]
        rpc("transition",nodeId=models[1]["id"],newState="falsified",evidence="Calibration contradicted the prediction")
        rpc("restate",nodeId=models[0]["id"],aliasId=models[1]["id"])
        view=rpc("snapshot")
        merged=next(r for r in view["nodes"] if r["id"]==models[0]["id"])
        self.assertEqual({s["messageId"] for s in merged["sources"]},{m[0] for m in msgs})
        self.assertIn(child["id"],view["dependents"][merged["id"]])
        self.assertIn("Calibration contradicted",str(view["history"]))
        with self.assertRaises((ValueError,PermissionError)):rpc("add",title="bad",source=dict(messageId=msgs[0][0],quote="invented"))

    def test_tool_result_order_durable_options_preview_and_duplicate(self):
        call={"type":"tool_use","id":"i","name":"sciauto_project_info","input":{}}
        files=[{"name":"合成.md","text":"# 812"}]
        with patch.object(Jobs,"_request",return_value=("tool_use",[call])) as provider:
            self.assertEqual("done",self.send(files=files)["status"])
            self.assertEqual("done",self.send(files=files)["status"])
            with self.assertRaises(Busy):self.send(files=[])
            self.assertEqual(1,provider.call_count)
        fresh=Library(self.root,[]).conversation(*self.scope)
        self.assertEqual(self.options,fresh["options"])
        user,reply=fresh["messages"]
        self.assertEqual(("任务",files),(user["content"],user["files"]))
        self.assertEqual({"name":"sciauto_project_info","value":"合成观测"},reply["tool"])
        with self.lib.selected(self.scope[0]) as (project,lease,jobs),project.transaction() as db:
            history=turns.history(db,self.scope[1],display=False)
            self.assertIn("# 812",history[0]["content"])
            self.assertEqual(call,history[1]["content"][0])
            self.assertEqual("i",history[2]["content"][0]["tool_use_id"])

    def test_fork_from_middle_and_reuse_only_that_boundary(self):
        files=[{"name":"samples.txt","text":"initial"}]
        with patch.object(Jobs,"_request",return_value=("end_turn",[{"type":"text","text":"ok"}])):
            for i in range(3):
                self.key=str(i)*32
                self.send(files=files)
            original=self.lib.conversation(*self.scope)["messages"]
            bound=original[3]["turn"]
            child=self.lib.fork_chat(*self.scope,"a"*32,bound)["id"]
            self.assertEqual(child,self.lib.fork_chat(*self.scope,"a"*32,bound)["id"])
            with self.assertRaises(Busy):
                self.lib.fork_chat(*self.scope,"a"*32,original[1]["turn"])
            fork=(self.scope[0],child)
            with self.assertRaises(ValueError):
                self.lib.fork_chat(*fork,"c"*32,original[-1]["turn"])
            nested=self.lib.fork_chat(*fork,"d"*32,original[1]["turn"])["id"]
            self.assertEqual(original[:2],self.lib.conversation(self.scope[0],nested)["messages"])
            self.assertEqual(original[:4],Library(self.root,[]).conversation(*fork)["messages"])
            self.lib.send_turn(*fork,self.ver,TARGET_MODEL,"f"*32,"child only",self.options,[])
            self.assertEqual(original,self.lib.conversation(*self.scope)["messages"])
        self.assertEqual("child only",self.lib.conversation(*fork)["messages"][-2]["content"])

    def test_task_reference_includes_authorized_tool_result(self):
        import local_home
        call={"type":"tool_use","id":"i","name":"sciauto_project_info","input":{}}
        with patch.object(Jobs,"_request",return_value=("tool_use",[call])):
            self.send()
        with self.lib.selected(self.scope[0]) as (project,lease,_):
            summary=local_home.task_reference(project,lease,self.scope[1])
        self.assertIn("sciauto_project_info",summary)
        self.assertIn("合成观测",summary)

    def test_selected_csv_produces_one_project_figure_and_a_durable_tool_result(self):
        import json
        import hashlib
        from xml.etree import ElementTree
        import local_home
        files=[{"name":"counts.csv","text":"sample,count\r\na,2\r\nb,3\r\nc,7\r\n"}]
        tool="sciauto_csv_summary"
        arguments={"attachment":"counts.csv","column":"count"}
        call={"type":"tool_use","id":"csv-1","name":tool,"input":arguments}
        with patch.object(Jobs,"_request",return_value=("tool_use",[call])) as provider:
            self.assertEqual("done",self.send(files=files)["status"])
            self.assertEqual("done",self.send(files=files)["status"])
            self.assertEqual(1,provider.call_count)
        fresh=Library(self.root,[])
        result=fresh.conversation(*self.scope)["messages"][1]["tool"]
        self.assertEqual(tool,result["name"])
        facts=json.loads(result["value"])
        self.assertEqual(("3","12","4","2","7"),tuple(str(facts[k]) for k in ("rows","sum","mean","min","max")))
        self.assertEqual(hashlib.sha256(files[0]["text"].encode()).hexdigest(),facts["inputSha256"])
        with fresh.selected(self.scope[0]) as (project,lease,_):
            import local_vectors
            self.assertEqual([facts["figure"]],[r["id"] for r in local_vectors.listing(project,lease)["items"]])
            svg=ElementTree.fromstring(local_vectors.read(project,lease,facts["figure"])["svg"])
            points=svg.findall("{http://www.w3.org/2000/svg}circle")
            self.assertEqual(3,len(points))
            self.assertTrue(float(points[0].get("cy"))>float(points[1].get("cy"))>float(points[2].get("cy")))
            self.assertIn(tool,local_home.task_reference(project,lease,self.scope[1]))
            with project.transaction() as db:
                history=turns.history(db,self.scope[1],display=False)
                self.assertEqual(call,history[-2]["content"][0])
                self.assertEqual(facts,json.loads(history[-1]["content"][0]["content"]))

    def test_csv_is_advertised_only_for_selected_csv_in_solo(self):
        files=[{"name":"a.CSV","text":"x\n2"}]
        names=lambda options,items:[t["name"] for t in turns.configure({},options,items).get("tools",[])]
        self.assertIn("sciauto_csv_summary",names(self.options,files))
        self.assertEqual([],names(self.options|{"mode":"quick"},files))
        self.assertEqual([turns.TOOL["name"]],names(self.options,[{"name":"a.txt","text":"x\n2"}]))

    def test_research_turn_consumes_each_result_and_commits_only_after_final(self):
        import json
        from workbench import research_turn
        file={"name":"a.csv","text":"x\n2\n8"}
        mode=self.options|{"mode":"research"}
        self.lib.set_options(*self.scope,self.ver,TARGET_MODEL,mode)
        def provider(body):
            last=body["messages"][-1]["content"]
            if isinstance(last,str):
                return "tool_use",[{"type":"tool_use","name":"sciauto_read_attachment","id":"read","input":{"attachment":"a.csv"}}]
            if last[0]["tool_use_id"]=="read":
                self.assertEqual(file["text"],last[0]["content"])
                return "tool_use",[{"type":"tool_use","name":"sciauto_csv_summary","id":"summarize","input":{"attachment":"a.csv","column":"x"}}]
            self.assertEqual("5",json.loads(last[0]["content"])["mean"])
            return "end_turn",[{"type":"text","text":"均值为 5"}]
        def run_request(task,_):
            body=turns.configure({"messages":[{"role":"user","content":task.prompt}]},mode,[file])
            return research_turn.run(task,body,provider,lambda:None)
        with patch.object(Jobs,"_request",autospec=True,side_effect=lambda jobs,task,stack:run_request(task,stack)):
            self.assertEqual("done",self.send(options=mode,files=[file])["status"])
        fresh=Library(self.root,[])
        result=fresh.conversation(*self.scope)["messages"][1]
        self.assertEqual("均值为 5",result["content"])
        self.assertEqual(["sciauto_read_attachment","sciauto_csv_summary"],[t["name"] for t in result["tools"]])
        with fresh.selected(self.scope[0]) as (project,lease,_),project.transaction() as db:
            history=turns.history(db,self.scope[1],display=False)
            self.assertEqual(["user","assistant","user","assistant","user","assistant"],[r["role"] for r in history])
            self.assertEqual(1,db.execute("SELECT count(*) FROM vector_images").fetchone()[0])
            import local_home
            self.assertIn("sciauto_csv_summary",local_home.task_reference(project,lease,self.scope[1]))

    def test_csv_rounding_order_unicode_and_valid_chart_sizes(self):
        from workbench import csv_figure
        import xml.etree.ElementTree as ET
        header="a<&"
        for rows, expected in ((["-0.25","+.5","1.00"],"0.416666666667"),(["2"],"2"),(["-3"]*256,"-3")):
            values=csv_figure.read_column("\ufeff"+header+"\r\n"+"\r\n".join(rows),header)
            self.assertEqual(expected,csv_figure.statistics(values)["mean"])
            import local_vectors
            root=ET.fromstring(local_vectors.valid_svg(csv_figure.plot(values,header)))
            self.assertEqual(header,root[0].text)
            self.assertEqual(len(rows),len(root.findall("{http://www.w3.org/2000/svg}circle")))
        for name,body in (("a\x01","2"),("x",""),("x","2\n"*257),("x","-1e8")):
            with self.assertRaises(ValueError):
                csv_figure.read_column(name+"\n"+body,name)

    def test_csv_rejects_ambiguous_files_invalid_columns_and_rows_atomically(self):
        import local_vectors
        call={"type":"tool_use","id":"t","name":"sciauto_csv_summary","input":{"attachment":"a.csv","column":"x"}}
        for i,(texts,args) in enumerate([
                ([],{}),(["x\n2","x\n3"],{}),(["x\n2"],{"attachment":"../a.csv"}),
                (["x\n2"],{"column":"other"}),(["x,x\n2,3"],{}),(["x,y\n2"],{}),
                (["x\nNaN"],{}),(["x\nInfinity"],{}),(["x\n1e999999"],{}),(["x\n1\n\n3"],{}),
                (["x\n2"],{"path":"C:/"}),(["x\n\"bad"],{})]):
            with self.subTest(i=i):
                self.key=f"{i:032x}"
                bad=call|{"input":call["input"]|args}
                with patch.object(Jobs,"_request",return_value=("tool_use",[bad])):
                    self.assertEqual("failed",self.send(files=[{"name":"a.csv","text":t} for t in texts])["status"])
        self.assertEqual([],self.lib.conversation(*self.scope)["messages"])
        with self.lib.selected(self.scope[0]) as (project,lease,_):
            self.assertEqual([],local_vectors.listing(project,lease)["items"])

    def test_stop_is_bound_to_the_displayed_active_job(self):
        with self.lib.selected(self.scope[0]) as (project,lease,jobs):
            cat=self.lib.manager.catalogue.return_value
            turn={"draft":"原始草稿","files":[],"options":self.options}
            task=jobs.enqueue(lease,self.scope[1],cat,"送给模型的上下文",turn=turn)
            try:
                jobs.live.push(task.id,0,"未完成的回复")
                current=self.lib.conversation(*self.scope)
                self.assertEqual({"prompt":"原始草稿","text":"未完成的回复"},current["preview"])
                self.assertEqual(task.id,current["stopId"])
                with self.assertRaises(Busy):self.lib.stop_turn(*self.scope,"old")
                self.assertEqual({"requested":True},self.lib.stop_turn(*self.scope,task.id))
                self.assertIsNone(self.lib.conversation(*self.scope)["stopId"])
                self.assertEqual("stopped",jobs.run(task))
            finally:
                if jobs.outstanding():
                    jobs.stop(lease,task.id)
                    jobs.run(task)

    def test_forks_freeze_completed_turns_and_share_no_live_job(self):
        text=[{"type":"text","text":"合成回复"}]
        with patch.object(Jobs,"_request",return_value=("end_turn",text)) as provider:
            self.send(files=[{"name":"单位.txt","text":"nm"}])
            branch=self.lib.fork_chat(*self.scope,"a"*32)
            self.assertEqual(branch,self.lib.fork_chat(*self.scope,"a"*32))
            fork=(self.scope[0],branch["id"])
            leaf=self.lib.fork_chat(*fork,"b"*32)
            self.assertEqual(1,provider.call_count)
            self.key="4"*32
            self.send()
        original=self.lib.conversation(*self.scope)["messages"]
        child=self.lib.conversation(*fork)["messages"]
        self.assertEqual(original[:2],child)
        self.assertEqual(4,len(original))
        self.assertEqual(child,self.lib.conversation(self.scope[0],leaf["id"])["messages"])
        self.assertEqual(2,len(self.lib.history(*fork)["messages"]))
        self.assertNotEqual(self.scope[1],branch["id"])
        self.assertIsNone(self.lib.conversation(*fork)["active"])

    def test_manual_delegates_keep_independent_roles_intents_and_history(self):
        project,parent=self.scope
        children=[]
        for i,role in enumerate(("单位审查","计数审查")):
            fields=dict(name=role,description="审查输入",prompt=role+"只核对观测记录",skills=[],mcpServers=[])
            profile=self.lib.save_subagent(project,None,None,fields)
            args=project,parent,str(i)*32,profile["filename"],profile["version"],role+"任务"
            child=self.lib.delegate(*args)["id"]
            self.assertEqual(child,self.lib.delegate(*args)["id"])
            self.assertEqual([],self.lib.conversation(project,child)["messages"])
            with patch.object(Jobs,"_request",return_value=("end_turn",[{"type":"text","text":role+"结果"}])) as sent:
                self.lib.send_turn(project,child,self.ver,TARGET_MODEL,"e"*32,role+"任务",self.options,[])
                job=sent.call_args.args[0]
                self.assertIn(fields["prompt"],job.prompt)
            children.append(child)
        self.assertEqual(2,len(set(children)))
        self.assertEqual(set(children),{row["id"] for row in self.lib.conversation(*self.scope)["delegates"]})
        child=self.lib.conversation(project,children[0])
        self.assertEqual(parent,child["assignment"]["parent"])
        self.assertEqual("单位审查结果",child["messages"][-1]["content"])
        self.assertEqual([],self.lib.conversation(*self.scope)["messages"])

    def test_join_reopens_at_the_saved_child_and_never_mixes_later_results(self):
        key,parent=self.scope
        for i,role in enumerate(("数据核对","结果审阅")):
            fields=dict(name=role,description="审阅",prompt="报告结果",skills=[],mcpServers=[])
            profile=self.lib.save_subagent(key,None,None,fields)
            child=self.lib.delegate(key,parent,str(i)*32,profile["filename"],profile["version"],role)["id"]
            with patch.object(Jobs,"_request",return_value=("end_turn",[{"type":"text","text":role+"已完成"}])):
                self.lib.send_turn(key,child,self.ver,TARGET_MODEL,"a"*32,role,self.options,[])
        children=self.lib.conversation(key,parent)["delegates"]
        target=[{"child":r["id"],"job":r["job"]} for r in children]
        intent="e"*32
        with self.assertRaises((Busy,ValueError)):self.lib.start_join(key,parent,intent,target[:1])
        started=self.lib.start_join(key,parent,intent,target)
        self.assertEqual((0,2,"pending"),(started["completed"],started["total"],started["status"]))
        self.assertEqual(1,self.lib.advance_join(key,parent,intent,0)["completed"])
        self.assertEqual(1,self.lib.advance_join(key,parent,intent,0)["completed"])
        fresh=Library(self.root,[])
        self.assertEqual(1,fresh.conversation(key,parent)["join"]["completed"])
        with patch.object(Jobs,"_request",return_value=("end_turn",[{"type":"text","text":"后来产生的结果"}])):
            self.lib.send_turn(key,child,self.ver,TARGET_MODEL,"b"*32,"更新",self.options,[])
        done=fresh.advance_join(key,parent,intent,1)
        self.assertEqual("done",done["status"])
        self.assertEqual(done,fresh.advance_join(key,parent,intent,1))
        self.assertEqual(done,fresh.start_join(key,parent,intent,target))
        self.assertIn("数据核对已完成",done["summary"]);self.assertIn("结果审阅已完成",done["summary"])
        self.assertNotIn("后来产生的结果",done["summary"])
        stranger=self.lib.new_chat(key)["id"]
        with self.assertRaises((KeyError,AccessDenied)):fresh.advance_join(key,stranger,intent,0)

    def test_dead_owner_finished_reply_recovers_once_without_provider(self):
        """A fully received research reply can be committed once by the next owner process."""
        from workbench.research_turn import Reply
        with self.lib.selected(self.scope[0]) as (project,lease,jobs):
            task=jobs.enqueue(lease,self.scope[1],self.lib.manager.catalogue.return_value,"输入",
                turn={"draft":"输入","files":[],"options":self.options})
            try:
                jobs.save_completed(task,Reply(final=[{"type":"text","text":"已计算的终稿"}]))
                with patch("workbench.jobs.definitely_exited",return_value=False):
                    Jobs(project,self.lib.manager,recovery_lease=lease)
                self.assertEqual([],jobs.history(lease,self.scope[1]))
                with patch("workbench.jobs.definitely_exited",return_value=True),patch.object(Jobs,"_request") as upstream:
                    for _ in range(2):Jobs(project,self.lib.manager,recovery_lease=lease)
                    upstream.assert_not_called()
                self.assertEqual("done",jobs.status(task.id,lease))
                self.assertEqual(["输入","已计算的终稿"],[m["content"] for m in jobs.history(lease,self.scope[1])])
            finally:
                jobs._originals.clear();project.release(task.id)

    def test_delivered_research_status_survives_handoff_failure_and_retry(self):
        from workbench import commit_queue, process_handoff
        from workbench.research_turn import Reply
        opts = {**self.options, "mode": "research"}
        self.lib.set_options(*self.scope,self.ver,TARGET_MODEL,opts)
        with self.lib.selected(self.scope[0]) as (project,lease,jobs):
            t = jobs.enqueue(lease,self.scope[1],self.lib.manager.catalogue.return_value,"输入",
                             turn={"draft":"输入","files":[],"options":opts})
            answer = Reply(final=[{"type":"text","text":"已交付"}],handoff_utilization=.85)
            with patch.object(Jobs, "_request", return_value=answer), patch.object(
                    process_handoff, "auto_maintain_process_md", side_effect=RuntimeError("synthetic handoff failure")):
                self.assertEqual("done", jobs.run(t))
            with project.transaction(write=True) as db:
                self.assertTrue(db.execute("SELECT status FROM handoff_publications WHERE job=?", (t.id,)).fetchone()[0].startswith("error:"))
                db.execute("UPDATE jobs SET status='failed' WHERE id=?", (t.id,))
            Jobs(project,self.lib.manager,recovery_lease=lease)
            self.assertEqual("done", jobs.status(t.id,lease))
            for _ in range(2):
                commit_queue.retry_handoff(project,lease,self.scope[1],t.id)
            self.assertEqual(["输入","已交付"], [m["content"] for m in jobs.history(lease,self.scope[1])])
            with project.transaction() as db:
                self.assertEqual(1, db.execute("SELECT count(*) FROM handoff_snapshots WHERE job=?", (t.id,)).fetchone()[0])

    def test_join_uses_completed_tool_output_when_child_has_no_assistant_text(self):
        key,parent=self.scope
        fields=dict(name="工程核查",description="核对工程名",prompt="读工程名",skills=[],mcpServers=[])
        profile=self.lib.save_subagent(key,None,None,fields)
        child=self.lib.delegate(key,parent,"a"*32,profile["filename"],profile["version"],"核查")["id"]
        call={"type":"tool_use","id":"info","name":"sciauto_project_info","input":{}}
        with patch.object(Jobs,"_request",return_value=("tool_use",[call])):
            self.lib.send_turn(key,child,self.ver,TARGET_MODEL,"b"*32,"核对",self.options,[])
        record=self.lib.conversation(key,parent)["delegates"][0]
        target=[{"child":child,"job":record["job"]}]
        self.lib.start_join(key,parent,"c"*32,target)
        self.assertIn(self.project["title"],self.lib.advance_join(key,parent,"c"*32,0)["summary"])

    def test_supplements_can_be_withdrawn_only_before_the_next_request_is_bound(self):
        mode=self.options|{"mode":"research"}
        self.lib.set_options(*self.scope,self.ver,TARGET_MODEL,mode)
        with self.lib.selected(self.scope[0]) as (project,lease,jobs):
            task=jobs.enqueue(lease,self.scope[1],self.lib.manager.catalogue.return_value,"test",
                turn={"draft":"test","files":[],"options":mode})
            try:
                a=(*self.scope,task.id,"1"*32)
                b=(*self.scope,task.id,"2"*32)
                self.lib.add_supplement(*a,"显示单位")
                self.lib.add_supplement(*a,"显示单位")
                with self.assertRaises(Busy):self.lib.add_supplement(*a,"重复意图换内容")
                with self.assertRaises(ValueError):self.lib.add_supplement(*b,"")
                with self.assertRaises(Busy):self.lib.add_supplement(*self.scope,"unknown","9"*32,"跨任务")
                self.lib.add_supplement(*b,"仅中文")
                self.lib.withdraw_supplement(*b)
                self.lib.withdraw_supplement(*b)
                self.assertEqual(["显示单位"],jobs.next_supplements(task))
                self.assertEqual([],jobs.next_supplements(task))
                with self.assertRaises(Busy):self.lib.withdraw_supplement(*a)
                self.assertEqual(["bound","withdrawn"],[n["state"] for n in self.lib.conversation(*self.scope)["supplements"]])
            finally:
                jobs.stop(lease,task.id);jobs.run(task)

    def test_unknown_tool_and_bad_arguments_never_publish(self):
        for i,(name,inputs) in enumerate([("external",{}),("sciauto_project_info",{"path":"C:/"})]):
            self.key=str(i)*32
            with patch.object(Jobs,"_request",return_value=("tool_use",[{"type":"tool_use","name":name,"id":"x","input":inputs}])):
                self.assertEqual({"status":"failed"},self.send())
        self.assertEqual([],self.lib.history(*self.scope)["messages"])

    def test_only_finished_text_is_stored_and_both_dates_are_milliseconds(self):
        text=[{"type":"text","text":"合成回复"}]
        with patch.object(Jobs,"_request",return_value=("max_tokens",text)):
            self.assertEqual("done",self.send()["status"])
        partial=self.lib.conversation(*self.scope)["messages"][-1]["content"]
        self.assertIn("合成回复",partial)
        self.assertIn("正文未完",partial)
        self.key="5"*32
        with patch("workbench.turns.time.time",return_value=1934000000.125),patch.object(Jobs,"_request",return_value=("end_turn",text)):
            self.assertEqual("done",self.send()["status"])
        first,second=self.lib.conversation(*self.scope)["messages"][-2:]
        self.assertEqual([1934000000125]*2,[first["createdAt"],second["createdAt"]])
        self.assertEqual("合成回复",second["content"])

    def test_options_stale_and_unsupported_model_do_not_reach_transport(self):
        with patch.object(Jobs,"_request") as provider:
            for options in ({"mode":"delegate","effort":"low"},{"mode":"solo","effort":"free"},{}):
                with self.assertRaises(ChoiceError):self.lib.set_options(*self.scope,self.ver,TARGET_MODEL,options)
            with self.assertRaises(ChoiceError):self.send({"effort":"high","mode":"solo"})
            with self.assertRaises(ChoiceError):turns.validate("another",self.options)
            provider.assert_not_called()

    def test_read_only_and_revoked_grants_cannot_publish_or_start(self):
        with Project.open(self.project["workdir"]) as project:
            owner=project.enter()
            sid="S-1-5-21-1234-555-789-1001"
            grant_fixture(project, owner,sid,"editor")
            lease=lease_fixture(project, sid)
            jobs=Jobs(project,self.lib.manager)
            cat=self.lib.manager.catalogue.return_value
            chat=jobs.new_chat(lease,self.model)
            task=jobs.enqueue(lease,chat,cat,"Synthetic")
            expire_fixture(project, owner,sid)
            with self.assertRaises(AccessDenied):
                jobs._publish(task,"未授权")
            jobs._fail(task,AccessDenied())
            project.release(task.id)
            grant_fixture(project, owner,sid,"reader")
            reader=lease_fixture(project, sid)
            with self.assertRaises(AccessDenied):jobs.enqueue(reader,chat,cat,"Denied")
            with self.assertRaises(AccessDenied):jobs.submitted(reader,chat,("a","b"))

    def test_research_stop_or_revocation_after_computation_rolls_back_all_artifacts(self):
        from workbench import research_turn
        mode=self.options|{"mode":"research"}
        for case in ("stop","revoke"):
            with self.subTest(case=case),Project.open(self.project["workdir"]) as project:
                owner=project.enter()
                sid="S-1-5-21-1234-555-789-1001"
                grant_fixture(project, owner,sid,"editor")
                lease=lease_fixture(project, sid)
                jobs=Jobs(project,self.lib.manager)
                cat=self.lib.manager.catalogue.return_value
                chat=jobs.new_chat(lease,self.model)
                with project.transaction(write=True) as db:turns.save(db,chat,self.model.id,mode)
                task=jobs.enqueue(lease,chat,cat,"test",turn={"draft":"test","options":mode,
                    "files":[{"name":"a.csv","text":"x\n2\n5"}]})
                results=[("tool_use",[{"type":"tool_use","name":"sciauto_csv_summary","id":"sum",
                             "input":{"attachment":"a.csv","column":"x"}}]),("end_turn",[{"type":"text","text":"ok"}])]
                def prepare(*_):
                    staged=research_turn.run(task,{"messages":[]},lambda body:results.pop(0),lambda:None)
                    self.assertEqual(1,len(staged.figures))
                    if case=="stop":jobs.stop(lease,task.id)
                    else:expire_fixture(project, owner,sid)
                    return staged
                with patch.object(jobs,"_request",side_effect=prepare):
                    self.assertEqual("stopped",jobs.run(task))
                with project.transaction() as db:
                    self.assertFalse(turns.exists(db,"vector_images"))
                    self.assertEqual(0,db.execute("SELECT count(*) FROM messages WHERE job=?",(task.id,)).fetchone()[0])

    def test_traffic_contains_selected_effort_and_offered_tools_only(self):
        for e in turns.EFFORT:
            body=turns.configure({},turns.validate(TARGET_MODEL,{"mode":"quick","effort":e}))
            self.assertEqual({"thinking":{"type":"adaptive"},"output_config":{"effort":e}},body)
        self.assertEqual([turns.TOOL],turns.configure({},self.options)["tools"])
        self.assertEqual({},turns.configure({},turns.defaults("other")))

    def test_revoked_stream_and_close_hide_or_discard_partial_buffer(self):
        live=turns.LiveReplies()
        live.push("a",0,"前");live.push("a",0,"后");live.push("b",1,"隔离")
        self.assertEqual("前后",live.read("a"))
        live.discard("a")
        self.assertEqual("",live.read("a"))
        self.assertEqual("隔离",live.read("b"))
        live.closing.set()
        with self.assertRaises(AccessDenied):live.check()
