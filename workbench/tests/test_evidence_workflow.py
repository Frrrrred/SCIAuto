import json
import os
import hashlib
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from workbench import agent_tools, edit_decisions, research_planning_pack, parallel_subagents as lanes


class EvidenceWorkflow(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_t26_main_and_conditional_delegation(self):
        from sciauto.catalog import PublishedModel
        _tool_read_file=agent_tools._tool_read_file
        for name in ("one","two"):
            (self.root/(name+".txt")).write_text("observed "+name,encoding="utf8")
        requests=[]
        def model(body):
            requests.append(len(json.dumps(body).encode()))
            prompt=str(body["messages"])
            which="one" if "one.txt" in prompt.split("read exact")[-1].split()[0] else "two"
            path=which+".txt"
            if body["messages"][-1]["role"]=="user" and isinstance(body["messages"][-1]["content"],list):
                blocks=body["messages"][-1]["content"]
                if any(b.get("type")=="tool_result" for b in blocks):
                    response=" ".join(str(b.get("content","")) for b in blocks)
                    return "end_turn",[dict(type="text",text=response)]
            return "tool_use",[dict(type="tool_use",name="sciauto_read_file",id=uuid4().hex,input={"path":path})]
        ctx=agent_tools.ToolContext(project_path=self.root,chat_id="check",job_id=uuid4().hex,
            catalogue=SimpleNamespace(items=(PublishedModel("agy-gemini--gemini-4-carbon-high","Test model"),)),request_fn=model)
        specs=[dict(role="reader-"+s,objective="read exact "+s+".txt",requirements=[dict(id=s,path=s+".txt",quote="observed "+s)],admissionReason="parallel_speedup") for s in ("one","two")]
        ctx.from_model_turn=True
        begin=time.perf_counter()
        primary={s:_tool_read_file(ctx,{"path":s+".txt"})["content"] for s in ("one","two")}
        main_ms=(time.perf_counter()-begin)*1000
        self.assertIsNone(lanes.evaluate_host_multiagent_gate(ctx,specs,is_parallel_call=True))
        begin=time.perf_counter()
        routed=lanes.run_parallel_subagents(ctx,specs,max_workers=2)
        lane_ms=(time.perf_counter()-begin)*1000
        checks=[("observed "+key) in row["summary"] for key,row in zip(primary,routed["results"])]
        print("T26",json.dumps(dict(mainMs=main_ms,delegatedMs=lane_ms,childCount=len(routed["results"]),
            modelRequestBytes=sum(requests),modelRequests=len(requests),mainFileReads=2,required=list(primary),checked=checks)))
        self.assertEqual(checks,[True,True],[r["summary"] for r in routed["results"]])
        self.assertTrue(all(row["requirementChecks"][0]["verified"] for row in routed["results"]))
        incomplete=dict(specs[0],admissionReason="spec_verification",requirements=[*specs[0]["requirements"],dict(id="unread",path="two.txt",quote="observed two")])
        _,review=lanes.run_single_subagent(ctx,incomplete)
        self.assertEqual([x["verified"] for x in review["requirementChecks"]],[True,False])
        self.assertEqual(review["remainingChecks"],["unread"])
        ctx.context_utilization=.25
        for reason,props,fold in [("clean_context_window",{},True),("spec_verification",{"requirements":["units","split"]},False),
                                  ("deadlock_pivot",{},True)]:
            spec=dict(role="reader",objective="review",admissionReason=reason,**props)
            self.assertEqual(lanes.evaluate_host_multiagent_gate(ctx,[spec]) is not None,fold)
        ctx.stall_count=2;ctx.context_utilization=.91
        for reason in ("clean_context_window","deadlock_pivot"):
            self.assertIsNone(lanes.evaluate_host_multiagent_gate(ctx,[dict(role="reader",objective="review",admissionReason=reason)]))
        folded=lanes.evaluate_host_multiagent_gate(ctx,[specs[0],dict(specs[1],dependsOn=["one"])])
        self.assertEqual(folded["remainingChecks"],list(primary))
        for label,reason,stalls,pressure,admit in (
                ("same dependency","parallel_speedup",0,.2,False),("stalled","deadlock_pivot",2,.3,True),
                ("progressing","deadlock_pivot",0,.3,False),("pressure high","clean_context_window",0,.91,True),
                ("pressure low","clean_context_window",0,.2,False),("specification","spec_verification",0,.3,True)):
            ctx.stall_count=stalls;ctx.context_utilization=pressure
            spec=dict(specs[0],admissionReason=reason)
            if reason=="spec_verification":spec["requirements"]=incomplete["requirements"]
            required=[r["id"] for r in spec["requirements"]]
            begin=time.perf_counter()
            baseline={s:_tool_read_file(ctx,{"path":s+".txt"})["content"] for s in ("one","two") if s in required or s=="two" and "unread" in required}
            main_elapsed=(time.perf_counter()-begin)*1000
            count=len(requests);begin=time.perf_counter()
            rec,decision=lanes.run_single_subagent(ctx,spec)
            self.assertEqual(rec is not None,admit)
            missed=[r["id"] for r in decision.get("requirementChecks",[]) if not r["verified"]] if rec else required
            main_checks={}
            for item in spec["requirements"]:
                if item["id"] in missed:
                    content=_tool_read_file(ctx,{"path":item["path"]})["content"]
                    main_checks[item["id"]]=item["quote"] in content
            self.assertTrue(all(main_checks.values()))
            self.assertTrue(all("observed" in content for content in baseline.values()))
            print("T26-CASE",json.dumps(dict(case=label,reason=decision.get("foldReason",reason),dispatched=bool(rec),
                mainMs=main_elapsed,routeMs=(time.perf_counter()-begin)*1000,modelCalls=len(requests)-count,
                requestBytes=sum(requests[count:]),missedByChild=missed,checkedByMain=main_checks,finalCoverage=len(required))))

    def test_t27_separate_rounds_cumulative_diff_and_labelled_local_commits(self):
        from sciauto.catalog import PublishedModel
        from workbench import review_comparison
        ctx=agent_tools.ToolContext(project_path=self.root,chat_id="chat",job_id=uuid4().hex,
            catalogue=SimpleNamespace(items=(PublishedModel("agy-gemini--gemini-4-carbon-high","Test model"),)))
        for quality in ("","quality evidence"):
            answers=iter(["spec evidence",quality])
            ctx.request_fn=lambda body:("end_turn",[dict(type="text",text=next(answers))])
            _,row=lanes.run_single_subagent(ctx,dict(role="reviewer",objective="review",admissionReason="spec_verification",two_stage_review=True))
            self.assertEqual(row["twoStageReview"],bool(quality))
            self.assertEqual([r["text"] for r in row["reviewRounds"]],["spec evidence",quality])
        def git(*args):
            return subprocess.check_output(["git","-C",str(self.root),*args],text=True,env=os.environ.copy()).strip()
        git("init","-q")
        cases=[]
        for source,bad in (("units=unknown",True),("units=seconds",False),("units=seconds\n",False)):
            (self.root/"units.txt").write_text(source,encoding="utf8")
            git("add","units.txt")
            git("-c","user.name=local-fixture","-c","user.email=local@example.invalid","-c","commit.gpgsign=false","commit","-qm","calibration")
            sha=git("rev-parse","HEAD")
            cases.append(dict(commit=sha,path="units.txt",expectedHit=bad))
            review=review_comparison.baseline(ctx,[dict(path="units.txt",sha=hashlib.sha256(source.encode()).hexdigest())],"units-review")
        self.assertEqual(review["cumulativeChanges"],["units.txt"])
        self.assertEqual(review["firstDispatch"]["units.txt"],hashlib.sha256(b"units=unknown").hexdigest())
        outcome=review_comparison.evaluate_check(self.root,"units=unknown",cases)
        self.assertTrue(outcome["qualified"])
        print("T27",json.dumps(outcome))

    def test_t28_checkpoint_restart_and_early_counterevidence(self):
        from workbench import memory_dreamer, memory_fabric, memory_sources
        fab=memory_fabric.MemoryFabric(self.root)
        for path,label,kind in (("a.md","Early counterexample","negative_result"),("b.md","Later support","verified_observation")):
            (self.root/path).write_text(label+"\nother material",encoding="utf8")
            fab.propose_memory(title=label,body=label,claim_type=kind,provenance={"file_line":path+":L1"},created_by="user",auto_approve=True)
        approved=fab.list_entries(review_state="approved")
        member=memory_sources.member
        def interrupted(root,name,cache):
            if name=="b.md":raise InterruptedError()
            return member(root,name,cache)
        with patch.object(memory_sources,"member",side_effect=interrupted),self.assertRaises(InterruptedError):
            memory_dreamer.document_checkpoints(fab,approved)
        from contextlib import closing
        with closing(sqlite3.connect(fab.db_path)) as db:
            self.assertEqual(db.execute("SELECT path FROM dream_documents").fetchall(),[("a.md",)])
        docs=memory_dreamer.run_post_turn_dream_consolidation(self.root)["documents"]
        self.assertEqual([d["path"] for d in docs],["a.md","b.md"])
        self.assertEqual(docs[0]["claims"][0]["excerpt"],"Early counterexample")
        (self.root/"a.md").write_text("corrected",encoding="utf8")
        self.assertEqual([d["path"] for d in memory_dreamer.run_post_turn_dream_consolidation(self.root)["documents"]],["b.md"])

    def test_t28_production_ttl_and_historical_experience(self):
        from workbench import toolpack_router as router,experience_evolver,memory_policy
        from workbench.jobs import Jobs
        from local_backend import Library
        from types import SimpleNamespace
        lib=Library(self.root,[]);key=lib.create("memory")["id"];chat=lib.new_chat(key)["id"]
        with lib.selected(key) as (project,lease,_):
            store=experience_evolver.RepoMicroSkillStore(project.path)
            store.admit_skill(skill_id="calibration",title="Scale",slot="calibration",trigger_keywords=["scale"],rule="Inspect the scale",
                              evidence_ref="notes.txt:L1",verification_passed=True,high_stakes=True)
            injection=[]
            store.render_prompt_block("scale",injection=injection)
            job=uuid4().hex
            with project.transaction(write=True) as db:
                db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,?,?,?,'done')",
                           (job,chat,lease.sid,lease.generation,"local","fixture"))
                db.execute("CREATE TABLE turn_experience_sources(job TEXT PRIMARY KEY,sources TEXT)")
                db.execute("INSERT INTO turn_experience_sources VALUES(?,?)",(job,json.dumps(injection)))
                msg=dict(role="assistant",turn=job)
                memory_policy.decorate(db,chat,[msg])
                self.assertEqual(msg["experienceSources"][0]["status"],"current")
            store.record_contradiction("calibration",reason="Control contradicts scale rule")
            with project.transaction() as db:memory_policy.decorate(db,chat,[msg])
            self.assertEqual(msg["experienceSources"][0]["status"],"invalidated")
            self.assertEqual(msg["experienceSources"][0]["ruleSha"],injection[0]["ruleSha"])
            (project.path/"signal.txt").write_text("evidence",encoding="utf8")
            opts=dict(chatId=chat,projectId=key,workspacePath=str(project.path))
            router.activate_session_packs(chat,["paper2agent"],ttl_turns=1,project_id=key,workspace_path=project.path)
            def workload():
                offered=router.offered_tools(options=opts)
                names={s["name"] for s in offered}
                self.assertTrue({"sciauto_find_tools","sciauto_read_file"}<=names)
                ctx=agent_tools.ToolContext(project_path=project.path,chat_id=chat,job_id="quality")
                result=json.loads(agent_tools.execute_tool(ctx,"sciauto_read_file",{"path":"signal.txt"}))
                return dict(quality=result["content"],schemaBytes=len(json.dumps(offered).encode()),tools=len(names))
            before=workload()
            with patch("time.time",return_value=time.time()+router.CACHE_QUIET_SECONDS+1):
                window=router.advance_session_pack_window(chat,used_tools=["sciauto_read_file"],respect_cache_window=True,
                                                        project_id=key,workspace_path=project.path)
                after=workload()
            self.assertIn("paper2agent",window["evictedPacks"])
            self.assertEqual(before["quality"],after["quality"])
            self.assertLess(after["schemaBytes"],before["schemaBytes"])
            print("T28",json.dumps(dict(before=before,after=after,evicted=window["evictedPacks"])))

    def test_t29_unconfirmed_edit_cannot_export(self):
        from local_backend import Library
        fs=agent_tools
        lib=Library(self.root,[])
        key=lib.create("bench")["id"]
        chat=lib.new_chat(key)["id"]
        with lib.selected(key) as (proj,lease,jobs):
            path=proj.path/"scale.txt"
            path.write_bytes(b"scale=1\n")
            task=SimpleNamespace(id=uuid4().hex,user_draft="Correct the scale",prompt="Correct the scale",lease=lease,chat=chat)
            ctx=agent_tools.ToolContext(project_path=proj.path,chat_id=chat,job_id=task.id,lease=lease,guard=lambda:proj.check(lease))
            ctx.host_project=proj
            read=fs._tool_read_file(ctx,{"path":path.name})
            messages=[dict(role="assistant",content=[dict(type="tool_use",name="sciauto_read_file",id="r",input={"path":path.name})]),
                      dict(role="user",content=[dict(type="tool_result",tool_use_id="r",content=json.dumps(read))])]
            schema=next(s for s in agent_tools.SCHEMAS if s["name"]=="sciauto_edit_file")
            for call,search in (("failed","scale=99"),("fixed","scale=1")):
                args=dict(path=path.name,target=search,replacement="scale=2")
                body=dict(messages=messages,tools=[schema])
                with proj.transaction(write=True) as db:
                    edit_decisions.record_request(db,task,"local-replay",body,[dict(type="tool_use",name=schema["name"],input=args,id=call)])
                ctx.call_id=call
                if call=="failed":
                    with self.assertRaisesRegex(ValueError,"匹配"):fs._tool_edit_file(ctx,args)
                else:fs._tool_edit_file(ctx,args)
            self.assertEqual(research_planning_pack._h_trajectory(ctx,{"action":"mine"})["episodes"],[])

    def test_t29_configured_science_role_requires_scoped_transport(self):
        import os,tempfile
        from unittest.mock import patch
        from workbench import benchmark_runtime
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{"SCIAUTO_SCIENCE_RPC_URL":"http://science"}), \
             patch("workbench.container_rpc.try_project_sandbox_exec", return_value=None), \
             patch.object(benchmark_runtime,"environment",side_effect=AssertionError("unexpected host Docker")):
            with self.assertRaisesRegex(ValueError,"科研角色"):
                benchmark_runtime.export(tmp,"sample","Add",{"a":"0"},{"a":"1"},"assert True")

    def test_t30_prose_recovery_mode_and_events(self):
        from workbench import cot_leakage,tool_events,process_monitor,toolpack_router
        from workbench import hooks as lifecycle_runner
        from local_backend import Library
        src="As we discussed earlier, then test A unless the control fails. 根据上次讨论，先复测，再取负值。"
        cleaned=cot_leakage.clean_session_leakage(src)
        self.assertIn("unless the control fails",cleaned["cleanedText"])
        self.assertIn("先复测，再取负值",cleaned["cleanedText"])
        lib=Library(self.root,[]);key=lib.create("recovery")["id"];chat=lib.new_chat(key)["id"]
        with lib.selected(key) as (proj,lease,_):
            lib.safe_mode=True
            ctx=agent_tools.ToolContext(project_path=proj.path,chat_id=chat,job_id="test")
            offered=toolpack_router.offered_tools(options={"toolpacks":"all","workspacePath":str(proj.path)})
            self.assertIn("sciauto_read_file",[r["name"] for r in offered])
            self.assertNotIn("sciauto_trajectory_bench",[r["name"] for r in offered])
            with self.assertRaises(PermissionError):agent_tools.execute_tool(ctx,"sciauto_trajectory_bench",{})
            self.assertEqual(lifecycle_runner.run_lifecycle_hooks(proj.path,event="PostToolUse")["reason"],"safe_mode")
            lib.safe_mode=False
            self.assertIn("sciauto_trajectory_bench",[r["name"] for r in toolpack_router.offered_tools(options={"toolpacks":"all","workspacePath":str(proj.path)})])
            job=uuid4().hex
            with proj.transaction(write=True) as db:
                db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,?,?,?,'complete')",(job,chat,lease.sid,lease.generation,"local","fixture"))
                for call in ("ok","failed","deferred"):
                    tool_events.requested(db,job,dict(id=call,name="example",input={}))
                tool_events.finish(db,job,"result",json.dumps({"artifactPath":"report.txt"}),"ok")
                tool_events.finish(db,job,"error","failure","failed")
                tool_events.finish(db,job,"unknown","interrupted")
                rows=tool_events.page(db,lease,chat,0)
            terminal=[r for r in rows if r["kind"]!="request"]
            self.assertEqual([r["callId"] for r in terminal],["ok","failed","deferred"])
            self.assertEqual(terminal[0]["artifacts"],["report.txt"])
            self.assertTrue(all(type(r["elapsedMs"]) is int for r in terminal))
