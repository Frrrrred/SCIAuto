"""Offline projection of a resumed Official goal with dependent tool waves."""
from copy import deepcopy
import json
import unittest

import local_goal_store as store
from frontend.tests.test_compact_goal import OFFICIAL, completed_team, context_for
from workbench import goal_plan


def record(state, key, tool, args, result):
    state["tasks"][key] = dict(title=key, after=state["done"][-1:])
    state["done"].append(key)
    store.event(state, "工具", dict(id=key, call=f"call_{key}", tool=tool, args=args, result=result))


def waves(count=12):
    state = store.make("b"*32, "复核重复测量与图表", {"workflow":"agent"}, [], OFFICIAL, "Fixture")
    for index in range(count):
        record(state, f"run_{index}", "sciauto_run_python", {"code":"# pipeline\n" + "x = 1\n"*195},
               {"ok":True, "stdout":"measured=" + "1.234567 " * 200, "sha":"1"*64})
    return state


def long_goal():
    state = completed_team(2)
    state["inputs"] = [dict(path="notes.tex", sha="b"*64, key="not-for-model")]
    record(state, "read", "sciauto_read_file", {"path":"notes.tex"},
           dict(ok=True, path="notes.tex", sourceSha256="b"*64, startLine=5, endLine=17,
                contentTruncated=True, content="old-file-content-must-stay-out"))
    for i in range(18):
        record(state, f"check_{i}", "sciauto_run_python", {"code": f"print({i})"}, {"ok":True, "stdout":str(i)})
    return goal_plan.load_goal_state(store.dump(state))


class Multiwave(unittest.TestCase):
    def test_resolve_every_reference_after_tail_eviction_and_frontier_insertion(self):
        state = waves(22)
        state["tasks"]["write"] = dict(title="report", after=["run_1", "run_21"])
        original = deepcopy(state)
        _, user, ctx = context_for(state)
        before = goal_plan._agent_context(state)
        self.assertEqual(len(ctx["events"]), 17)
        self.assertEqual(user.count("# pipeline"), 1)
        self.assertEqual(user.count("measured="), 2)  # two preview lengths
        for i, row in enumerate(ctx["events"]):
            detail = row["detail"]
            for obj, key in [(detail, "args"), (detail["result"], "preview")]:
                if isinstance(obj[key], dict) and "$ref" in obj[key]:
                    target = obj[key]["$ref"].split("/")
                    self.assertEqual(target[:2], ["#", "events"])
                    self.assertLess(int(target[2]), i)
                    value = ctx["events"][int(target[2])]
                    for part in target[3:]:
                        value = value[part]
                    obj[key] = value
        self.assertEqual(ctx["events"], before["events"])
        self.assertEqual(state, original)

    def test_equal_previews_with_different_sources_never_alias(self):
        state = waves(5)
        records = [e["detail"] for e in state["events"]]
        records[1]["result"]["stdout"] += "different unseen tail"
        records[2]["tool"] = "sciauto_run_r"
        records[3]["result"]["error"] = "failed"
        state["nodeStates"] = {"run_4":"stale"}
        _, _, ctx = context_for(state)
        for i in range(1, 5):
            self.assertIsInstance(ctx["events"][i]["detail"]["result"]["preview"], str)
        for i in (2, 3, 4):
            self.assertIn("code", ctx["events"][i]["detail"]["args"])
        state["model"] = "hub-other--model"
        self.assertEqual(context_for(state)[2]["events"], goal_plan._agent_context(state)["events"])

    def test_elastic_budget_rebuilds_references_after_argument_clipping(self):
        state = waves(3)
        for row in state["events"]:
            row["detail"]["args"]["code"] += " "*33000
        state["events"][1]["detail"]["args"]["code"] += "print(2)"
        state["events"][0]["detail"]["result"] = {"ok":True, "stdout":"o"*250}
        state["events"][2]["detail"]["result"] = {"ok":True, "stdout":"o"*250}
        before = deepcopy(state)
        body, _, ctx = context_for(state)
        tasks = [r["detail"] for r in ctx["events"]]
        self.assertLessEqual(len(json.dumps(body, ensure_ascii=False).encode()), 65536)
        self.assertIn("preview", tasks[0]["args"])
        self.assertEqual(tasks[0]["args"], tasks[1]["args"])
        self.assertEqual(tasks[2]["args"], {"$ref":"#/events/0/detail/args"})
        self.assertEqual(tasks[2]["result"]["stdout"], {"$ref":"#/events/0/detail/result/stdout"})
        self.assertEqual(state, before)

    def test_archived_read_binds_only_selected_version_without_old_body(self):
        state = long_goal()
        _, user, ctx = context_for(state)
        self.assertNotIn("old-file-content", user)
        self.assertNotIn("not-for-model", user)
        self.assertEqual(ctx["teamOpinions"], state["teamOpinions"])
        self.assertEqual(len(ctx["events"]), 16)
        self.assertEqual(ctx["files"][0]["readReceipts"], [
            {"id":"read", "startLine":5, "endLine":17, "contentTruncated":True}])

    def test_team_reference_is_never_cut_inside_the_json_preview(self):
        state = completed_team(2)
        detail = state["events"][0]["detail"]
        original = detail["result"]
        for padding in range(0, 80, 3):
            detail["result"] = {"tag":"x"*padding, **original}
            _, _, ctx = context_for(state)
            preview = ctx["events"][0]["detail"]["result"]["preview"]
            self.assertEqual(preview.count('"$ref"'), preview.count('/summary"}'), preview[-90:])
            self.assertEqual(ctx["teamOpinions"], state["teamOpinions"])

    def test_failed_repeated_stale_or_other_version_reads_do_not_count(self):
        original = long_goal()
        for mode in ("failed", "stale", "superseded", "different-source", "different-path", "removed", "not-done",
                     "requested-other", "invalid-digest", "missing-digest", "legacy", "skipped", "no-args",
                     "error-only", "missing-ok", "missing-path"):
            with self.subTest(mode=mode):
                state = deepcopy(original)
                read = state["events"][1]["detail"]
                if mode == "failed":
                    read["result"].update(ok=False, error="bad")
                elif mode == "stale":
                    state["nodeStates"] = {"read":"stale"}
                elif mode == "superseded":
                    store.event(state, "工具", dict(read, result={"ok":False}))
                elif mode == "different-source":
                    state["inputs"][0]["sha"] = "a"*64
                elif mode == "different-path":
                    state["inputs"][0]["path"] = "other.tex"
                elif mode == "not-done":
                    state["done"].remove("read")
                elif mode == "requested-other":
                    read["args"]["path"] = "other.tex"
                elif mode == "invalid-digest":
                    state["inputs"][0]["sha"] = read["result"]["sourceSha256"] = ""
                elif mode == "missing-digest":
                    read["result"].pop("sourceSha256")
                elif mode == "missing-path":
                    read["args"].pop("path")
                    read["result"].pop("path")
                elif mode == "missing-ok":
                    read["result"].pop("ok")
                elif mode == "error-only":
                    read["result"]["error"] = "failed"
                elif mode == "no-args":
                    read.pop("args")
                elif mode == "legacy":
                    read["result"] = None
                elif mode == "skipped":
                    state["skippedNodes"] = ["read"]
                else:
                    state["tasks"].pop("read")
                self.assertNotIn("readReceipts", context_for(state)[2]["files"][0])

    def test_optional_receipt_never_displaces_current_observations(self):
        state = long_goal()
        state["events"][1]["detail"]["result"]["sourceSha256"] = "c"*64
        body = context_for(state)[0]
        size = len(json.dumps(body, ensure_ascii=False).encode())
        state["events"][-1]["detail"]["args"]["code"] += " "* (65536-size-10)
        baseline = context_for(state)[2]["events"]
        state["events"][1]["detail"]["result"]["sourceSha256"] = "b"*64
        body, _, projected = context_for(state)
        self.assertEqual(projected["events"], baseline)
        self.assertLessEqual(len(json.dumps(body, ensure_ascii=False).encode()), 65536)
