"""R22 Stage 3: real multi-turn end-to-end tests of the live research loop.

Only the model boundary is scripted (a function returning pre-planned tool calls per round). Everything else
runs production code: Library project storage, jobs, turns.configure (system prefix + tools), research_turn.run
(dispatch, capability checks, SpillStore), commit_queue.deliver -> Reply.apply (experience distillation), and
the watermark handoff path. The tests never call the modules under test to fabricate their results.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sciauto.catalog import PublishedModel  # noqa: E402
from workbench import agent_tools, commit_queue, experience_evolver, models, research_turn, toolpack_router, turns  # noqa: E402
from local_backend import Library  # noqa: E402

MODEL = PublishedModel("agy-gemini--gemini-4-hydrogen-high", "Gemini 4 Hydrogen High")


class ScriptedModel:
    """Plays a fixed sequence of model replies and records every request body it receives."""

    def __init__(self, rounds):
        self.rounds = list(rounds)
        self.requests: list[dict] = []

    def __call__(self, body):
        self.requests.append(body)
        step = self.rounds[len(self.requests) - 1]
        if isinstance(step, str):
            return "end_turn", [{"type": "text", "text": step}]
        calls = [{"type": "tool_use", "id": f"call_{len(self.requests)}_{i}", "name": n, "input": a} for i, (n, a) in enumerate(step)]
        return "tool_use", calls


def _tool_results(reply):
    out = []
    for assistant_msg, user_msg in reply.exchanges:
        names = {b["id"]: b["name"] for b in assistant_msg["content"] if b.get("type") == "tool_use"}
        for res in user_msg["content"]:
            if isinstance(res, dict) and res.get("type") == "tool_result":
                out.append((names.get(res["tool_use_id"]), res))
    return out


class R22LiveLoopE2ETests(unittest.TestCase):
    def setUp(self):
        with toolpack_router._PACK_LOCK:
            toolpack_router._SESSION_STICKY_PACKS.clear()
            toolpack_router._SESSION_PACK_TTL.clear()
            toolpack_router._SESSION_PACK_BASE_TTL.clear()
            toolpack_router._SESSION_LAST_TOUCH_TS.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.lib = Library(Path(self._tmp.name) / "lib", [])
        entry = self.lib.create("R22LiveLoop")
        self.pid = entry["id"]
        self.ws = Path(entry["workdir"])
        cat = models.Catalogue(None, (1, 1), (MODEL,))
        self.lib.manager = SimpleNamespace(catalogue=lambda _ep: cat)

    def _start_job(self, project, lease, jobs, prompt, job_id):
        chat = jobs.new_chat(lease, MODEL)
        with project.transaction(write=True) as db:
            db.execute(
                "INSERT INTO jobs(id,chat,actor,generation,model,label,status,owner_pid,owner_birth) VALUES(?,?,?,?,?,?,'sent',0,0)",
                (job_id, chat, lease.sid, lease.generation, MODEL.id, MODEL.display_name),
            )
            db.execute("CREATE TABLE IF NOT EXISTS conversation_turns(job TEXT PRIMARY KEY, draft TEXT, blocks TEXT, result TEXT, finished INTEGER)")
            db.execute("INSERT INTO conversation_turns VALUES(?, ?, '[]', '[]', 1)", (job_id, prompt))
        agent_tools._TASK_BINDINGS[job_id] = {"project_path": self.ws, "chat_id": chat, "lease": lease, "prompt": prompt}
        self.addCleanup(agent_tools._TASK_BINDINGS.pop, job_id, None)
        return chat

    def _body(self, chat, prompt, extra_opts=None):
        opts = {"effort": "default", "mode": "research", "chatId": chat, "projectId": self.pid, "workspacePath": str(self.ws)}
        body = {"model": MODEL.id, "messages": [{"role": "user", "content": prompt}], "max_tokens": 8192}
        return turns.configure(body, opts), {**opts, **(extra_opts or {})}

    def test_skill_outline_then_retry_does_not_inject_unrequested_content(self):
        from unittest.mock import patch
        from workbench import skill_router
        body_text = "## Methods\n"+"x"*15999+"\n## Results\n42"
        self.assertEqual(len(body_text),16024)
        skill = self.ws/".agents"/"skills"/"offline-demo"
        skill.mkdir(parents=True)
        (skill/"SKILL.md").write_text("---\nname: offline-demo\nversion: 2\n---\n"+body_text, encoding="utf8")
        prompt, job = "Check the result using the offline demo.", "b"*32
        with patch.object(Path,"home",return_value=self.ws/"synthetic-home"), \
                self.lib.selected(self.pid) as (project,lease,jobs):
            chat = self._start_job(project,lease,jobs,prompt,job)
            body, opts = self._body(chat,prompt)
            task = SimpleNamespace(id=job,chat=chat,lease=lease,project_path=self.ws,host_project=project,
                                   model=SimpleNamespace(id=MODEL.id,window_label="1M"),turn={"options":opts,"files":[]})
            tool = skill_router.ACTIVATE_SKILL_NAME
            model = ScriptedModel([[(tool,{"slug":"offline-demo","section":"missing"})], [], "42"])

            def send(request):
                self.assertNotIn("x"*256,json.dumps(request))
                if len(model.requests)==1:
                    observation = request["messages"][-1]["content"][0]
                    self.assertTrue(observation["is_error"])
                    self.assertLess(len(observation["content"].encode()),800)
                    outline = json.loads(observation["content"])
                    model.rounds[1] = [(tool,dict(slug="offline-demo",section=outline["sections"][1]["id"],
                                                  sourceSha256=outline["sourceSha256"]))]
                if len(model.requests)==2:
                    result = json.loads(request["messages"][-1]["content"][0]["content"])
                    self.assertEqual(result["content"],"## Results\n42")
                return model(request)

            research_turn.run(task,body,send,guard=lambda:None)
            self.assertEqual(len(model.requests),3)

    def test_01_full_research_turn_through_production_chain(self):
        prompt = "投稿前帮我做一次定稿检查，并读取实验数据"
        (self.ws / "data").mkdir()
        (self.ws / "data" / "raw_v2.csv").write_text("x,y\n1,2\n", encoding="utf-8")
        big = "\n".join(f"row {i:05d}: measurement value {i * 0.37:.4f} recorded under nominal conditions" for i in range(4000))
        skill_dir = self.ws / ".agents" / "skills" / "big-protocol"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: big-protocol\ndescription: Very long lab protocol used to exercise output spilling.\n---\n" + big,
            encoding="utf-8",
        )

        with self.lib.selected(self.pid) as (project, lease, jobs):
            job_id = "e" * 32
            chat = self._start_job(project, lease, jobs, prompt, job_id)
            body, opts = self._body(chat, prompt)

            # Scenario 1: system prefix advertises skills and toolpacks; intent mounted the release-gate engine.
            self.assertIn("sciauto_activate_skill", body["system"])
            self.assertIn("`scientific_engines`", body["system"])
            offered = [t["name"] for t in body["tools"]]
            self.assertIn("sciauto_release_gate", offered)

            script = ScriptedModel(
                [
                    [("sciauto_activate_toolpack", {"packs": ["research_planning"]})],
                    [
                        (
                            "sciauto_release_gate",
                            {
                                "manuscript_text": "## Abstract\nOur simulator proves clinical survival.\n",
                                "claim_inventory": [{"id": "c1", "tier": "simulator", "text": "survival", "inAbstract": True}],
                            },
                        )
                    ],
                    [("sciauto_read_file", {"path": "data/raw.csv"})],
                    [("sciauto_read_file", {"path": "data/raw_v2.csv"})],
                    [("sciauto_activate_skill", {"slug": "big-protocol"})],
                    "SPILL_PLACEHOLDER",
                    "定稿检查完成：摘要中存在仅由模拟器支持的主张，需要补充真实实验证据。",
                ]
            )

            def model(req_body):
                # Round 6 reads back a slice of the spilled output using the locator found in the request it receives.
                if len(script.requests) == 5:
                    last_results = req_body["messages"][-1]["content"]
                    envelope = next(json.loads(r["content"]) for r in last_results if isinstance(r, dict) and r.get("type") == "tool_result")
                    script.rounds[5] = [("sciauto_read_file", {"path": envelope["locator"], "start_line": 10, "end_line": 12})]
                return script(req_body)

            task = SimpleNamespace(
                id=job_id,
                chat=chat,
                lease=lease,
                project_path=self.ws,
                model=SimpleNamespace(id=MODEL.id, window_label="1M"),
                turn={"options": opts, "files": []},
            )
            reply = research_turn.run(task, body, model, guard=lambda: None)

            results = _tool_results(reply)
            by_name = [n for n, _ in results]
            self.assertEqual(
                ["sciauto_activate_toolpack", "sciauto_release_gate", "sciauto_read_file", "sciauto_read_file", "sciauto_activate_skill", "sciauto_read_file"],
                by_name,
            )

            # Scenario 2: the activated pack shows up in the tools sent on the next model request.
            self.assertIn("sciauto_experiment_ledger", [t["name"] for t in script.requests[1]["tools"]])

            # Scenario 2b: the release gate really executed (not rejected by capability checks) and blocked the abstract.
            gate_payload = json.loads(results[1][1]["content"])
            self.assertNotIn("没有登记执行能力", json.dumps(gate_payload, ensure_ascii=False))
            self.assertFalse(gate_payload.get("passed", True), gate_payload)

            # Scenario 3: an oversized tool output (a long project skill) was spilled to .sciauto/spills and sliced back.
            spill_payload = json.loads(results[4][1]["content"])
            self.assertTrue(spill_payload["spilled"])
            self.assertTrue(spill_payload["locator"].startswith(".sciauto/spills/"))
            self.assertTrue((self.ws / spill_payload["locator"]).is_file())
            self.assertLess(len(results[4][1]["content"]), 12000, "the model must receive a compact envelope, not the full text")
            slice_payload = json.loads(results[5][1]["content"])
            self.assertEqual(10, slice_payload["startLine"])
            self.assertIn("row 0", slice_payload["content"])

            # Scenario 4: fail-then-fix distilled into a candidate micro-skill through Reply.apply.
            with project.transaction(write=True) as db:
                commit_queue.deliver(db, job_id, prompt, reply, "R22LiveLoop")
            candidates = experience_evolver.RepoMicroSkillStore(self.ws).list_candidates()
            self.assertTrue(candidates, "a failed call followed by a fixed call must yield a candidate micro-skill")
            rendered = json.dumps(candidates, ensure_ascii=False)
            self.assertIn("raw_v2.csv", rendered)

            # Final answer reached the user.
            self.assertIn("定稿检查完成", reply.final[0]["text"])

    def test_02_hard_watermark_writes_process_md_and_requests_clean_window(self):
        from unittest.mock import patch
        self.enterContext(patch("workbench.request_scope.current_sample", return_value={"utilizationPct":86}))
        prompt = "继续分析观测数据"
        (self.ws / "obs.txt").write_text("signal=9.81\n", encoding="utf-8")
        with self.lib.selected(self.pid) as (project, lease, jobs):
            job_id = "f" * 32
            chat = self._start_job(project, lease, jobs, prompt, job_id)
            body, opts = self._body(chat, prompt, {"autoHandoff": True})
            script = ScriptedModel([[("sciauto_read_file", {"path": "obs.txt"})], "不应进入第二轮"])
            task = SimpleNamespace(
                id=job_id,
                chat=chat,
                lease=lease,
                project_path=self.ws,
                model=SimpleNamespace(id=MODEL.id, window_label="10K"),
                turn={"options": opts, "files": []},
            )
            reply = research_turn.run(task, body, script, guard=lambda: None)

            # Scenario 5: settled at the step boundary, Process.md written, clean window requested.
            self.assertEqual(1, len(script.requests))
            self.assertTrue(reply.handoff_ready)
            self.assertTrue(reply.auto_spawn_clean_window)
            process_md = (self.ws / "Process.md").read_text(encoding="utf-8")
            self.assertIn("sciauto_read_file", process_md)


if __name__ == "__main__":
    unittest.main()
