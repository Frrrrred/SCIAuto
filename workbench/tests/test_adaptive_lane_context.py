"""Scoped context must leave independent evidence, tool contracts and audit history intact."""
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import agent_tools, models, parallel_subagents as lanes, subagent_profiles
from workbench.researchflow_evidence import inspect_file


def call(tool, **args):
    return "tool_use", [dict(type="tool_use", name=tool, id="request-1", input=args)]


def size(body):
    return len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode())


class AdaptiveLanes(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.names = [f"sample_measurement_group_{i:02d}.txt" for i in range(42)]
        for i, name in enumerate(self.names):
            (self.root/name).write_text(f"sample {i} checked", encoding="utf-8")
        model = "ccs-via-official--synthetic"
        catalog = models.Catalogue(None, (), (models.PublishedModel(model, "Fixture"),))
        self.ctx = agent_tools.ToolContext(self.root, "synthetic", self.id(), model_id=model,
                                          catalogue=catalog, reviewer_policy={"mode":"model", "model":model},
                                          request_fn=self.request)
        self.bodies = {}
        self.next_call = {}
        self.enterContext(patch("workbench.skill_router.discover_all_available_skills", return_value=[]))
        self.enterContext(patch("workbench.subagent_profiles.load_profiles", return_value={}))
        self.file = dict(role="统计审查", objective="只核对 "+self.names[0]+" 的样本数",
                         requirements=[dict(id="target", path=self.names[0], quote="sample 0 checked")])
        self.paper = dict(role="文献审查", objective="只检索公开文献中的 DOI")
        self.general = dict(role="目录审查", objective="核对整个工程的可复现性")

    def request(self, body):
        role = lanes.current_lane.get()[2]
        self.bodies.setdefault(role, []).append(deepcopy(body))
        if role in self.next_call:
            return self.next_call.pop(role)()
        return "end_turn", [dict(type="text", text=role+" sample 0 checked")]

    def assert_contract(self, tools, original):
        self.assertEqual([s["name"] for s in tools], [s["name"] for s in original])
        self.assertEqual([s["input_schema"] for s in tools], [s["input_schema"] for s in original])
        self.assertLess(size(tools), size(original))

    def test_parallel_local_public_and_unknown_tasks_keep_independent_context(self):
        before = deepcopy(lanes.readonly_schemas())
        self.next_call["统计审查"] = lambda: call("sciauto_read_file", path=self.names[0])
        result = lanes.run_parallel_subagents(self.ctx, [self.file, self.paper, self.general])
        self.assertTrue(result["ok"])
        self.assertTrue(result["results"][0]["requirementChecks"][0]["verified"])
        local = self.bodies["统计审查"][0]
        public = self.bodies["文献审查"][0]
        general = self.bodies["目录审查"][0]
        self.assertIn(self.names[0], local["messages"][0]["content"])
        self.assertNotIn(self.names[1], local["messages"][0]["content"])
        self.assertIn("sciauto_list_files", local["messages"][0]["content"])
        self.assertNotIn(self.names[0], public["messages"][0]["content"])
        self.assertIn(self.names[1], general["messages"][0]["content"])
        self.assertEqual(general["tools"], before)
        self.assert_contract(local["tools"], before)
        self.assert_contract(public["tools"], before)
        for full, local_tool, public_tool in zip(before, local["tools"], public["tools"]):
            self.assertEqual(public_tool if "literature" in full["name"] else local_tool, full)
        self.assertEqual(before, lanes.readonly_schemas())
        for branch in result["results"]:
            first = (self.root / branch["transcriptPath"]).read_text(encoding="utf-8").splitlines()[0]
            self.assertEqual(json.loads(first), self.bodies[branch["role"]][0]["messages"][0])

    def test_public_doi_lookup_does_not_scatter_project_paths_or_expand_permissions(self):
        spec = dict(self.paper, role="Literature reviewer", objective="Look up DOI 10.0000/example",
                    data_access_level="metadata")
        lanes.run_single_subagent(self.ctx, spec)
        body = self.bodies[spec["role"]][0]
        self.assertNotIn(self.names[1], body["messages"][0]["content"])
        self.assertIn(spec["objective"], body["messages"][0]["content"])
        self.assert_contract(body["tools"], lanes.readonly_schemas(lanes.DATA_ACCESS_LEVELS["metadata"]))

    def test_failed_bibliographic_request_restores_help_without_disclosing_local_paths(self):
        role = self.paper["role"]
        self.next_call[role] = lambda: call("sciauto_literature_search", query="public")
        with patch.object(lanes, "_execute_readonly_call", return_value=(False, '{"ok":false,"error":"offline"}')):
            lanes.run_single_subagent(self.ctx, self.paper)
        before, after = self.bodies[role]
        self.assertEqual(before["messages"][0], after["messages"][0])
        self.assertEqual(after["tools"], lanes.readonly_schemas())

    def test_matching_overview_is_referenced_only_after_success_and_history_replays(self):
        role = self.general["role"]
        self.next_call[role] = lambda: call("sciauto_list_files", recursive=True)
        _, result = lanes.run_single_subagent(self.ctx, dict(self.general, two_stage_review=True))
        first, after, quality = self.bodies[role]
        self.assertIn(self.names[1], first["messages"][0]["content"])
        for request in (after, quality):
            current = request["messages"][0]["content"]
            self.assertEqual(request["messages"][0]["role"], "user")
            self.assertNotIn(self.names[1], current)
            self.assertIn("sciauto_list_files", current)
            self.assertIn(self.general["objective"], current)
            rows = json.loads(request["messages"][2]["content"][0]["content"])["items"]
            self.assertEqual([row["path"] for row in rows[:40]], self.names[:40])
            self.assertIn("40", current)
            self.assertLess(size(current), size(first["messages"][0]["content"]))
        self.assertNotIn("tools", quality)
        self.assertEqual(quality["messages"][-2]["content"], result["reviewRounds"][0]["text"])
        history = (self.root/result["transcriptPath"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(history[0]), first["messages"][0])
        self.assertEqual(json.loads(history[2]), after["messages"][2])

    def test_changed_size_in_listing_never_replaces_an_earlier_observation(self):
        def change():
            (self.root/self.names[0]).write_text("now different and longer", encoding="utf-8")
            return call("sciauto_list_files", recursive=True)
        role = self.general["role"]
        self.next_call[role] = change
        lanes.run_single_subagent(self.ctx, self.general)
        before, after = self.bodies[role]
        self.assertEqual(before["messages"][0], after["messages"][0])

    def test_incomplete_listing_cannot_replace_the_directory(self):
        role = self.general["role"]
        self.next_call[role] = lambda: call("sciauto_list_files")
        with patch.object(lanes, "_execute_readonly_call", return_value=(False, '{"ok":true}')):
            lanes.run_single_subagent(self.ctx, self.general)
        before, after = self.bodies[role]
        self.assertEqual(before["messages"][0], after["messages"][0])

    def test_absent_original_listing_and_restored_transcript_never_rewrite_the_first_message(self):
        prior = {"role":"user", "content":"保留旧会话原文"+lanes._workspace_overview(self.ctx)}
        self.assertEqual(lanes._lane_history([prior], "", "new listing"), [prior])
        self.assertEqual(lanes._lane_history([prior], "absent suffix", "new listing"), [prior])
        saved = self.root/".sciauto"/"subagents"/"legacy.jsonl"
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps(prior)+"\n", encoding="utf-8")
        role = self.general["role"]
        self.next_call[role] = lambda: call("sciauto_list_files", recursive=True)
        lanes.run_single_subagent(self.ctx, dict(self.general, resume_id="legacy", two_stage_review=True))
        for body in self.bodies[role]:
            self.assertEqual(body["messages"][0], prior)
            self.assertIn(self.names[1], body["messages"][1]["content"])

    def test_formal_inputs_ambiguous_scope_and_missing_list_permission_do_not_narrow(self):
        evidence = [inspect_file(self.root, name, preview=True) for name in self.names[:2]]
        for spec in (dict(self.paper, review_inputs=evidence),
                     dict(self.paper, objective="核对本地 PDF 与公开文献中的 DOI"),
                     dict(self.file, objective="检查整个项目，也核对 "+self.names[0]),
                     dict(self.file, objective="只检查整个目录下与 "+self.names[0]+" 对应的原始表"),
                     dict(self.file, objective="请复核 "+self.names[0]),
                     dict(self.file, max_rounds=1), dict(self.file, resume_id="legacy")):
            lanes.run_single_subagent(self.ctx, spec)
            body = self.bodies[spec["role"]][-1]
            self.assertIn(self.names[1], body["messages"][0]["content"])
            if "tools" in body:
                self.assertEqual(body["tools"], lanes.readonly_schemas())
        profile = replace(subagent_profiles.builtin_profiles()["stats-reviewer"], tools=("sciauto_read_file",))
        lanes.run_single_subagent(self.ctx, self.file, profiles={profile.name:profile})
        body = self.bodies[self.file["role"]][-1]
        self.assertIn(self.names[1], body["messages"][0]["content"])
        self.assertEqual(body["tools"], lanes.readonly_schemas(profile.tools))

    def test_tool_error_and_steer_restore_scope_within_authorized_menu(self):
        for action in ("error", "steer"):
            def change():
                if action == "steer":
                    lanes.steer_subagent(self.ctx.job_id, target=lanes.current_lane.get()[1],
                                         instruction="转为检查目录", require_active=True)
                return call("sciauto_read_file", path=self.names[0] if action == "steer" else "missing.txt")
            role = self.file["role"]
            self.next_call[role] = change
            lanes.run_single_subagent(self.ctx, self.file)
            before, after = self.bodies[role][-2:]
            self.assertNotIn(self.names[1], before["messages"][0]["content"])
            self.assertIn(self.names[1], after["messages"][0]["content"])
            self.assertEqual(after["tools"], lanes.readonly_schemas())
            if action == "steer":
                self.assertIn("转为检查目录", after["messages"][-1]["content"])
