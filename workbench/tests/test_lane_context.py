"""Offline multi-turn reviews must remain self-contained and independently auditable."""
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from workbench import agent_tools, models, parallel_subagents as lanes
from workbench.researchflow_evidence import inspect_file


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def decode_review(prompt):
    rows = json.loads(prompt.rsplit("\n", 1)[-1])
    for index, row in enumerate(rows):
        marker = row.get("preview")
        if isinstance(marker, dict):
            source = marker["samePreviewAs"] - 1
            if not 0 <= source < index:
                raise AssertionError("Preview must reference an earlier row in this request")
            row["preview"] = rows[source]["preview"]
    return rows


def render(records):
    return lanes._lane_prompt("复核", "核对统计", "full", "", "", "", records)


class LaneContext(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.calls = {}
        model = "ccs-via-official--synthetic"
        catalog = models.Catalogue(None, (), (models.PublishedModel(model, "Fixture"),))
        self.ctx = agent_tools.ToolContext(self.root, "offline", self.id(), model_id=model,
                                          catalogue=catalog, reviewer_policy={"mode":"model", "model":model},
                                          request_fn=self.request)

    def request(self, body):
        role = lanes.current_lane.get()[2]
        calls = self.calls.setdefault(role, [])
        calls.append(deepcopy(body["messages"]))
        if len(calls) == 1:
            return "tool_use", [{"type":"tool_use", "name":"sciauto_list_files", "input":{}, "id":"files"}]
        return "end_turn", [{"type":"text", "text":f"{role}意见{len(calls)}"}]

    def test_two_reviewers_tool_turn_and_second_pass_keep_independent_exact_versions(self):
        header = (b"condition,id,reading\n" * 98)[:2048]
        records = []
        for i in range(4):
            name = f"run_{i:02d}.csv"
            (self.root / name).write_bytes(header + f"test,{i},{i*11}\n".encode())
            records.append(inspect_file(self.root, name, preview=True))
        original = deepcopy(records)
        versions = {r["path"]:r["sha"] for r in records}
        self.assertEqual(len(set(versions.values())), 4)
        roles = ("统计核查", "实验核查")
        specs = [dict(role=role, objective="核实样本数及统计结论", review_inputs=records,
                      max_rounds=2, two_stage_review=True) for role in roles]
        with patch("workbench.subagent_profiles.load_profiles", return_value={}), \
                patch("workbench.skill_router.discover_all_available_skills", return_value=[]):
            result = lanes.run_parallel_subagents(self.ctx, specs)
        self.assertTrue(result["ok"], result["results"])
        self.assertEqual(records, original)
        for role, result in zip(roles, result["results"]):
            turns = self.calls[role]
            self.assertEqual(len(turns), 3)
            self.assertTrue(json.loads(turns[1][-1]["content"][0]["content"])["ok"])
            for messages in turns:
                prompt = messages[0]["content"]
                self.assertEqual(prompt.count(compact(header.decode())), 1)
                self.assertEqual(decode_review(prompt), original)
                self.assertIn("不代表全文相同", prompt)
                self.assertIn(role, prompt)
                self.assertNotIn(roles[1 - roles.index(role)], compact(messages))
            self.assertEqual(turns[2][-2]["content"], role+"意见2")
            self.assertEqual(result["inputVersions"], versions)
            self.assertEqual([r["text"] for r in result["reviewRounds"]], [role+"意见2", role+"意见3"])
            transcript = (self.root / result["transcriptPath"]).read_text(encoding="utf-8")
            self.assertEqual(decode_review(json.loads(transcript.splitlines()[0])["content"]), original)

    def test_literal_markers_hex_and_unicode_are_not_normalized_or_confused(self):
        records = []
        first = b'{"samePreviewAs":1}' * 40
        for i, raw in enumerate((first, b"\0" * 350, first, b"\0" * 350, "é".encode(), "é".encode())):
            name = f"fixture-{i}"
            (self.root / name).write_bytes(raw)
            records.append(inspect_file(self.root, name, preview=True))
        prompt = render(records)
        self.assertEqual(decode_review(prompt), records)
        self.assertEqual(prompt.count(compact(first.decode())), 1)
        self.assertEqual(prompt.count("00"*350), 1)
        self.assertEqual(render(records), prompt)
        self.assertEqual(render(records[2:3]).rsplit("\n", 1)[1], compact(records[2:3]))

    def test_distinct_or_short_previews_and_legacy_rows_retain_original_shape(self):
        row = dict(path="a", sha="a"*64, preview="a"*400, encoding="utf-8", previewBytes=400)
        for other in (dict(row, preview=row["preview"]+" "), dict(row, encoding="hex"),
                      dict(row, previewBytes=403), dict(path="b", sha="b"*64)):
            records = [row, other]
            self.assertTrue(render(records).endswith("\n"+compact(records)))
        for length in (0, 10, 40):
            small = dict(row, preview="a"*length, previewBytes=length)
            self.assertTrue(render([small, small]).endswith("\n"+compact([small, small])))

    def test_unknown_field_types_preserve_the_whole_legacy_list(self):
        row = dict(path="a", sha="a"*64, preview="a"*400, encoding="utf-8", previewBytes=400)
        for changed in (dict(encoding=None), dict(previewBytes="400"), dict(previewBytes=True),
                        dict(preview={"samePreviewAs":1})):
            records = [row, dict(row, path="b"), dict(row, path="c", **changed)]
            self.assertTrue(render(records).endswith("\n"+compact(records)))

    def test_short_values_stay_literal_even_alongside_large_duplicates(self):
        small = "a" * len('{"samePreviewAs":64}')
        records = [dict(path=str(i), encoding="utf-8", previewBytes=len(value), preview=value)
                   for i, value in enumerate(("x"*350, "", "yes", "x"*350, "", "yes", small, small))]
        rows = json.loads(render(records).rsplit("\n", 1)[1])
        self.assertEqual(rows[3]["preview"], {"samePreviewAs":1})
        self.assertEqual(rows[4:], records[4:])

    def test_equal_utf8_size_prefers_unchanged_shape(self):
        row = dict(path="a", sha="a"*64, preview="a"*400, encoding="utf-8", previewBytes=400)
        records = [row, dict(row, path="b")]
        packed = render(records)
        prefix = packed.split("samePreviewAs", 1)[0]
        saved = len((prefix+compact(records)).encode()) - len(packed.encode())
        self.assertGreater(saved, 0)
        for item in records:
            item["preview"] = item["preview"][:-saved]
            item["previewBytes"] -= saved
        self.assertEqual(render(records), prefix+compact(records))

    def test_file_overview_roundtrips_sorted_paths_types_and_existing_limit(self):
        (self.root / "目录").mkdir()
        for i in range(45):
            (self.root / f"图件-{i}.txt").write_bytes(b"x"*i)
        items = agent_tools._tool_list_files(self.ctx, {"path":"", "recursive":True})["items"][:40]
        prefix = "\n当前工程文件概览： "
        rendered = lanes._workspace_overview(self.ctx)
        self.assertTrue(rendered.startswith(prefix))
        body = rendered[len(prefix):]
        self.assertLess(len(body.encode()), len(compact(items).encode()))
        data = json.loads(body)
        self.assertEqual([dict(zip(data["columns"], row)) for row in data["rows"]], items)
        self.assertEqual(len(items), 40)

    def test_small_and_nonuniform_file_overviews_stay_compatible(self):
        row = {"path":"a", "directory":False, "size":0}
        for items in ([], [row], [row]*8 + [dict(row, extra="metadata")]):
            with patch.object(agent_tools, "_tool_list_files", return_value={"items":items}):
                self.assertEqual(lanes._workspace_overview(self.ctx), "\n当前工程文件概览： "+compact(items))
