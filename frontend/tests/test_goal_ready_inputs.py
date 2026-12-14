"""The same goal can accept existing work or correct it through the normal tools."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import local_goal_files as files
import local_goal_model as model
import local_goal_store as store
import local_goals as goals
import local_members
from local_backend import Library
from workbench import goal_artifacts
from workbench.project import Busy


class ReadyGoal(unittest.TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        self.key = self.lib.create("Goal inputs")["id"]
        self.scope = self.enterContext(self.lib.selected(self.key))
        self.project, self.lease, jobs = self.scope
        self.choice = SimpleNamespace(id="local", display_name="local")
        self.chat = jobs.new_chat(self.lease, self.choice)
        self.identity = "3"*32
        self.source = "zone,value\nA,2\nB,6\nA,4\n"
        self.table = "group,count,sum,mean\nA,2,6,3\nB,1,6,6\n"
        self.chart = goal_artifacts.chart(self.table)
        for name, value in (("input.csv", self.source), ("results.csv", self.table), ("panel.svg", self.chart)):
            (self.project.path/name).write_bytes(value.encode())
        self.starting = {p.name:p.stat().st_mtime_ns for p in self.project.path.glob("*.*") if p.is_file()}

    def selected(self, names):
        rows = local_members.listing(self.project, self.lease, self.lib.member_key, "")["items"]
        by_name = {r["name"]:r for r in rows}
        return [local_members.select_file(self.project, self.lease, self.lib.member_key, by_name[n]) for n in names]

    def start(self, *names):
        refs = self.selected(names)
        with patch.object(self.lib.manager, "catalogue"), patch("local_models.published", return_value=self.choice):
            goals.create(self.lib, self.scope, self.chat, self.identity, "check table and chart", refs, "local", "v")
        run = store.Run(self.project, self.lease, self.chat, self.identity)
        self.assertTrue(run.claim())
        return run

    def check(self, run):
        with run.edit(owned=True) as s:
            s["tasks"] = {k:{"title":k,"after":[]} for k in ("read","audit")}
            for key,tool in (("read","inspect"),("audit","verify")):
                goals.legacy_step(self.project, s, {"id":key,"tool":tool})
            return s["events"][-1]["detail"]["result"]

    def test_ready_inputs_finish_with_original_artifacts_and_no_new_write(self):
        run = self.start("panel.svg","results.csv","input.csv")
        self.assertTrue(self.check(run)["passed"])
        with run.edit(owned=True) as s:
            model.finish(run, s, {"evidence":["audit"], "summary":"verified"})
            self.assertEqual("complete", s["status"])
            self.assertEqual({"table":"results.csv","chart":"panel.svg"},{k:v["path"] for k,v in s["outputs"].items()})
        for name, before in self.starting.items():
            self.assertEqual(before, (self.project.path/name).stat().st_mtime_ns)
        self.assertEqual([],list(self.project.path.glob("goal-*")))

    def test_refuse_changed_input_before_final_evidence_is_published(self):
        run = self.start("panel.svg","input.csv","results.csv")
        self.assertTrue(self.check(run)["passed"])
        (self.project.path/"panel.svg").write_bytes(b"changed")
        with run.edit(owned=True) as s:
            with self.assertRaises(Busy):
                model.finish(run, s, {"evidence":["audit"], "summary":"premature"})
            self.assertEqual({},s["outputs"])

    def test_wrong_figure_is_reported_even_with_correct_table(self):
        (self.project.path/"panel.svg").write_bytes(self.chart.replace(">A<",">X<").encode())
        run=self.start("results.csv","panel.svg","input.csv")
        check=self.check(run)
        self.assertFalse(check["passed"])
        self.assertEqual(1,len(check["issues"]))

    def test_selected_figure_without_summary_does_not_become_the_table(self):
        run = self.start("panel.svg","input.csv")
        with run.edit() as s:
            self.assertEqual("",files.artifact(self.project,s,"table"))
            self.assertEqual(self.chart,files.artifact(self.project,s,"chart"))

    def test_missing_source_or_duplicate_inputs_are_rejected(self):
        for names in [[],["results.csv"],["panel.svg"],["input.csv","input.csv"],["results.csv","input.csv","results.csv"],["panel.svg","input.csv","panel.svg"],["input.csv"]*4]:
            with self.subTest(names=names),self.assertRaises(ValueError):
                files.selections(self.project,self.lease,self.lib.member_key,self.selected(names))

    def test_existing_two_file_checkpoints_still_read_the_original_table(self):
        run=self.start("input.csv","results.csv")
        with run.edit() as s:
            for ref in s["inputs"]:ref.pop("kind",None)
            self.assertEqual(self.table,files.artifact(self.project,s,"table"))
            self.assertEqual("",files.artifact(self.project,s,"chart"))

    def test_one_source_without_drafts_can_start_with_an_empty_result(self):
        run = self.start("input.csv")
        self.assertFalse(self.check(run)["passed"])

    def test_attachment_list_is_bounded_before_resolving_any_file(self):
        for raw in (None, "signal.csv", [None]*4):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "请选择分组数据"):
                files.selections(self.project, self.lease, self.lib.member_key, raw)
