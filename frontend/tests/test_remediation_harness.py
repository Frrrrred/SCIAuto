"""W06 release gates exercised with project files and the product controller."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from workbench import builtin_harness as h


class HarnessContract(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        phases=[{"id":"p1","outputs":["data.json"],"acceptance":"样本数恰好为六",
                 "checks":[{"op":"json_equals","path":"data.json","key":"n","value":6}]},
                {"id":"p2","dependsOn":["p1"],"outputs":["review.txt"],"acceptance":"复查六个观测",
                 "checks":[{"op":"text_contains","path":"review.txt","value":"observations=6"}]}]
        self.plan=h.create_package(self.root,"demo",goal="检查独立观测并复查",phases=phases)
        self.approve()

    def approve(self):
        h.approve_package(self.root,"demo",actor="user",message="已审阅实验设计")

    def status(self,phase,action,owner="chat-A",**kw):
        return h.set_phase_status(self.root,"demo",phase,action,writer=owner,**kw)

    def publish(self,phase,file,text):
        r=self.status(phase,"executing")["tasks"][phase]["runId"]
        (self.root/file).write_text(text,encoding="utf8")
        return self.status(phase,"verified",run_id=r)

    def test_explicit_parallel_inputs_and_task_scoped_outputs(self):
        from workbench.harness_chat import suggested
        plans=suggested("均无前置。阶段1 导出 a.csv；阶段2 导出 b.csv；阶段3 依赖阶段1和阶段2，制作 deck.pptx","study")
        self.assertEqual([p["dependsOn"] for p in plans],[[],[],["p1","p2"]])
        self.assertEqual(plans[-1]["inputs"],["a.csv","b.csv"])
        self.assertEqual([p["checks"][0]["op"] for p in plans],["csv_table","csv_table","pptx_slides"])
        for tid in ("study1","study2"):
            pkg=h.create_package(self.root,tid,goal="导出 a.csv",phases=suggested("导出 a.csv",tid),namespace_collisions=True)
            self.assertFalse(pkg["approved"])
        self.assertEqual(pkg["tasks"]["p3"]["outputs"],["reports/study2/a.csv"])

    def test_prior_todo_and_missing_output(self):
        with self.assertRaises((ValueError,PermissionError)):
            h.set_phase_status(self.root,"demo","p2","verified",note="passed check")
        self.assertEqual(h.get_package(self.root,"demo")["tasks"]["p2"]["status"],"todo")
        self.publish("p1","data.json",'{"n":6}')
        run=self.status("p2","executing")["tasks"]["p2"]["runId"]
        with self.assertRaisesRegex(ValueError,"review.txt"):self.status("p2","verified",run_id=run)
        self.assertNotEqual(h.get_package(self.root,"demo")["tasks"]["p2"]["status"],"verified")

    def test_checks_read_real_bytes_and_tamper_survives_reopen(self):
        run=self.status("p1","executing")["tasks"]["p1"]["runId"]
        (self.root/"data.json").write_text('{"n":5}',encoding="utf8")
        with self.assertRaisesRegex(ValueError,"验收"):self.status("p1","verified",run_id=run)
        (self.root/"data.json").write_text('{"n":6}',encoding="utf8")
        self.status("p1","verified",run_id=run)
        self.publish("p2","review.txt","observations=6")
        (self.root/"data.json").write_text('{"n":9}',encoding="utf8")
        reopened=h.list_packages(self.root)[0]
        self.assertEqual([t["status"] for t in reopened["tasks"].values()],["stale","stale"])
        self.assertEqual(reopened["tasks"]["p1"]["receipt"]["outputs"]["data.json"],hashlib.sha256(b'{"n":6}').hexdigest())

    def test_only_one_writer_and_stale_run_refused(self):
        def take(owner):
            try:self.status("p1","executing",owner);return owner
            except PermissionError:return None
        with ThreadPoolExecutor(2) as pool:winners=list(filter(None,pool.map(take,["chat-A","chat-B"])))
        self.assertEqual(len(winners),1)
        with self.assertRaises(PermissionError):self.status("p1","verified",winners[0],run_id="old-run")

    def test_duplicate_plan_and_stale_approval(self):
        with self.assertRaises((ValueError,PermissionError)):h.create_package(self.root,"demo",goal="其他",phases=[{"id":"x"}])
        phase=h.get_package(self.root,"demo")["tasks"]["p1"]
        revised=h.self_audit_replan(self.root,"demo",blocker_reason="异常值需复核",lessons=["先核对测量单位"],revised_phases=[phase])
        self.assertFalse(revised["approved"])
        with self.assertRaises((ValueError,PermissionError)):h.approve_package(self.root,"demo",expected_revision=1,expected_digest=self.plan["reviewDigest"])
        self.assertTrue((self.root/"harness/demo/archive/rev-1/state.json").is_file())

    def test_human_observation_and_revision_bound_to_submitted_bytes(self):
        phase=dict(id="p3",outputs=["paper.txt"],acceptance="报告解释阴性对照")
        h.create_package(self.root,"review",goal="验收阴性结论",phases=[phase])
        h.approve_package(self.root,"review")
        run=h.set_phase_status(self.root,"review","p3","executing",writer="X")["tasks"]["p3"]["runId"]
        (self.root/"paper.txt").write_text("阴性对照无变化",encoding="utf8")
        with self.assertRaisesRegex(ValueError,"人工核验"):
            h.set_phase_status(self.root,"review","p3","verified",writer="X",run_id=run,note="passed")
        submitted=h.set_phase_status(self.root,"review","p3","pending_acceptance",writer="X",run_id=run)
        self.assertNotIn("writer",submitted["tasks"]["p3"])
        accepted=h.set_phase_status(self.root,"review","p3","verified",run_id=run,human_note="逐项对照原始阴性样本，方向一致")
        self.assertEqual(accepted["tasks"]["p3"]["receipt"]["checks"][0]["origin"],"user")

    def test_drift_in_pending_submission_and_unchanged_bytes(self):
        self.publish("p1","data.json",'{"n":6}')
        run=self.status("p2","executing")["tasks"]["p2"]["runId"]
        (self.root/"review.txt").write_text("observations=6",encoding="utf8")
        self.status("p2","pending_acceptance",run_id=run)
        (self.root/"data.json").write_text('{"n":6}',encoding="utf8")
        self.assertEqual(h.get_package(self.root,"demo")["tasks"]["p1"]["status"],"verified")
        (self.root/"review.txt").unlink()
        self.assertEqual(h.get_package(self.root,"demo")["tasks"]["p2"]["status"],"stale")
        with self.assertRaises(PermissionError):self.status("p2","verified",run_id=run)

    def test_contract_tamper_and_cycle(self):
        path=self.root/"harness/demo/p1.md"
        path.write_text("altered",encoding="utf8")
        with self.assertRaisesRegex(PermissionError,"契约文件已改变"):self.status("p1","executing")
        with self.assertRaisesRegex(ValueError,"环"):
            h.create_package(self.root,"cyclic",goal="不应生成",phases=[dict(id="a",dependsOn=["b"]),dict(id="b",dependsOn=["a"])])
        self.assertFalse((self.root/"harness/cyclic").exists())

    def test_recovered_rule_projection(self):
        from workbench import harness_rules as rules
        from collections import Counter
        records=[dict(id=r["id"],definition=r["text"]) for r in rules.RULES]
        self.assertEqual(Counter(r["id"][0] for r in records),dict(G=24,H=42,E=4))
        canonical=json.dumps(records,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
        self.assertEqual(hashlib.sha256(canonical).hexdigest(),"eacb1c3f87a4d21944e1ba3f0ff3043875c2d8888663efa6fc825f77e5f7852e")
        self.assertEqual({r["id"] for r in rules.RULES if r["id"].startswith("H") and not r["requiresHarness"]},
                         {"H01","H02","H03","H14","H17","H29","H31","H39"})
        for name in rules.TRIGGERS:
            prompt=rules.prompt("",name)
            self.assertEqual([r["id"] for r in rules.RULES if "["+r["id"]+"]" in prompt],
                             [r["id"] for r in rules.RULES if r["trigger"]==name and
                              (name!="intake" or not r["requiresHarness"])])

    def test_original_projection_survives_host_path_redaction(self):
        from workbench import harness_rules as rules
        # Reconstitute the previous projection here only. The distribution
        # retains a visible redaction marker instead of another user's path.
        records=[]
        for rule in rules.RULES:
            key=rule["id"]
            text=rule["text"] if key=="H16" else rule["historicalText"]
            if key=="H06":
                self.assertIn("[host-specific skill path redacted]", text)
                text=text.replace("[host-specific skill path redacted]",
                                  "C:/Users/Administrator/.agents/skills/sciautoharness/SKILL.md")
            records.append(dict(id=key,definition=text))
        canonical=json.dumps(records,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
        self.assertEqual(hashlib.sha256(canonical).hexdigest(),"52802a9ce659fdd978c72021dc9f802591dc1e3e137e1ea0f25dd7f9a14ead4c")

    def test_incomplete_revision_recovers_prior_approval(self):
        original=(self.root/"harness/demo/p1.md").read_bytes()
        phases=[dict(id="new",outputs=["new.txt"],acceptance="新标准")]
        with patch.object(h,"_save_state",side_effect=OSError("state commit interrupted")):
            with self.assertRaisesRegex(OSError,"interrupted"):
                h.self_audit_replan(self.root,"demo",blocker_reason="需改输入",lessons=["发现单位变化"],revised_phases=phases)
        recovered=h.get_package(self.root,"demo")
        self.assertTrue(recovered["approved"])
        self.assertEqual(recovered["revision"],1)
        h.check_review(self.root,recovered,1,self.plan["reviewDigest"])
        self.assertEqual((self.root/"harness/demo/p1.md").read_bytes(),original)

    def test_mixed_outputs_and_nested_json_types(self):
        p=dict(id="p",outputs=["stats.json","caption.txt"],checks=[dict(op="json_equals",path="stats.json",key="set",value=[True])])
        h.create_package(self.root,"mixed",goal="复核表与图注",phases=[p]);h.approve_package(self.root,"mixed")
        run=h.set_phase_status(self.root,"mixed","p","executing")["tasks"]["p"]["runId"]
        (self.root/"stats.json").write_text('{"set":[1]}');(self.root/"caption.txt").write_text("raw caption")
        with self.assertRaisesRegex(ValueError,"验收不符"):h.set_phase_status(self.root,"mixed","p","verified",run_id=run)
        (self.root/"stats.json").write_text('{"set":[true]}')
        with self.assertRaisesRegex(ValueError,"人工核验"):h.set_phase_status(self.root,"mixed","p","verified",run_id=run)
        h.set_phase_status(self.root,"mixed","p","pending_acceptance",run_id=run)
        result=h.set_phase_status(self.root,"mixed","p","verified",run_id=run,human_note="逐项核实图注")
        self.assertEqual([r["origin"] for r in result["tasks"]["p"]["receipt"]["checks"]],["host","user"])

    def test_stale_turn_cannot_write_or_update_new_run_stall(self):
        from workbench import harness_chat
        p=h.create_package(self.root,"bound",goal="观测",chat_id="owner",phases=[dict(id="step",outputs=["out.txt"])])
        h.approve_package(self.root,"bound")
        r=h.set_phase_status(self.root,"bound","step","executing",writer="owner")["tasks"]["step"]["runId"]
        with self.assertRaises(PermissionError):h.check_write_gate(self.root,"sciauto_write_file","out.txt",chat="owner")
        ref=harness_chat.binding.set(("bound",1,p["reviewDigest"],"owner"))
        prior=harness_chat.phase_binding.set("obsolete")
        try:
            with self.assertRaises(PermissionError):h.check_write_gate(self.root,"sciauto_write_file","out.txt",chat="owner")
            harness_chat.observe_tool(self.root,"owner","obsolete","sciauto_read_file",{"path":"missing"},'{"ok":false}')
            self.assertNotIn("stall",h.get_package(self.root,"bound")["tasks"]["step"])
            harness_chat.phase_binding.set(r)
            h.check_write_gate(self.root,"sciauto_write_file","out.txt",chat="owner")
        finally:
            harness_chat.phase_binding.reset(prior);harness_chat.binding.reset(ref)

    def test_upstream_change_while_observing_blocks_release(self):
        self.publish("p1","data.json",'{"n":6}')
        run=self.status("p2","executing")["tasks"]["p2"]["runId"]
        (self.root/"review.txt").write_text("observations=6")
        observe=h.evidence.observe
        def change(*args):
            result=observe(*args)
            (self.root/"data.json").write_text('{"n":9}')
            return result
        with patch.object(h.evidence,"observe",side_effect=change):
            with self.assertRaisesRegex(ValueError,"验收期间"):self.status("p2","verified",run_id=run)
        self.assertFalse(h.get_package(self.root,"demo")["tasks"]["p2"].get("receipt"))
