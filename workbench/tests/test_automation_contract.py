"""Offline checks for scheduling intent and project isolation through the desktop RPC."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "frontend"))
from local_backend import Library
from workbench import automations, mission_control


class AutomationContract(unittest.TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(tempfile.TemporaryDirectory())), [])
        project = self.lib.create("巡检")
        self.pid = project["id"]
        self.ws = Path(project["workdir"])

    def rule(self, op="create", **fields):
        return self.lib.automations_rpc(self.pid, op, fields)["automation"]

    def items(self):
        return self.lib.automations_rpc(self.pid, "list", {})["items"]

    def test_invalid_fields_never_arm_or_mutate_a_rule(self):
        original = self.rule(scheduleKind="manual")
        for values in (
            *[dict(enabled=v) for v in ("false", 0, 1, None, [])],
            *[dict(intervalMinutes=v) for v in (None, True, 0, 4, 10081, 6.5, "60")],
            *[dict(scheduleKind=v) for v in ("", "weekly", False, None)],
            dict(scheduleKind="daily", intervalMinutes=30),
            dict(params=[]), dict(params=None),
            dict(params=dict(onlineVerify="false")), dict(params=dict(onlineVerify=0)),
            dict(title=0), dict(onlineVerify=False), dict(params=dict(manuscriptPath=[])),
        ):
            for op in ("create", "update", "toggle"):
                fields = values if op == "create" else dict(values, id=original["id"])
                with self.subTest(op=op, values=values), self.assertRaises(ValueError):
                    self.rule(op, **fields)
        self.assertEqual(self.items(), [original])

    def test_paused_creation_and_reschedule_only_on_schedule_change(self):
        rule = self.rule(enabled=False, intervalMinutes=5)
        ident = rule["id"]
        self.assertFalse(rule["enabled"])
        self.assertIsNone(rule["nextRunAt"])
        self.assertTrue(self.rule("toggle", id=ident)["enabled"])
        automations.force_next_run_at_for_test(self.lib, ident, 1234)
        self.assertEqual(self.rule("update", id=ident, title="改名")["nextRunAt"], 1234)
        self.assertEqual(self.rule("toggle", id=ident, enabled=True)["nextRunAt"], 1234)
        daily = self.rule("update", id=ident, scheduleKind="daily")
        self.assertEqual(daily["intervalMinutes"], 1440)
        self.assertGreater(daily["nextRunAt"], 1234)
        self.assertIsNone(self.rule("update", id=ident, scheduleKind="manual")["nextRunAt"])
        self.assertIsNone(self.rule("toggle", id=ident, enabled=False)["nextRunAt"])

    def test_offline_setting_also_blocks_an_injected_resolver(self):
        (self.ws / "refs.bib").write_text("@article{key,\n title={Test},\n year={2026}\n}\n", encoding="utf8")
        (self.ws / "main.tex").write_text(r"\cite{key}", encoding="utf8")
        rule = self.rule(params=dict(manuscriptPath="main.tex", onlineVerify=False))
        def unexpected(_entry):
            self.fail("unexpected lookup")
        with patch.object(automations, "_default_citation_metadata_resolver", side_effect=unexpected):
            result = automations.run_automation_now(self.lib, rule["id"], citation_metadata_resolver=unexpected)
            self.assertEqual(result["run"]["metrics"]["citationTiers"]["local_bib_only"], ["key"])
            with self.assertRaises(ValueError):
                automations._execute_template(self.lib, dict(rule, params=dict(onlineVerify="false")), "legacy")

    def test_finishing_an_active_run_preserves_concurrent_schedule_edits(self):
        ident = self.rule(intervalMinutes=5)["id"]
        for changes in (dict(enabled=False), dict(enabled=True, intervalMinutes=720), dict(scheduleKind="manual")):
            def during_run(*args, **kwargs):
                self.expected = self.rule("update", id=ident, **changes)
                return "ok", "checked", {}, ""
            with self.subTest(changes=changes), patch.object(automations, "_execute_template", during_run):
                result = self.lib.automations_rpc(self.pid, "run-now", dict(id=ident))["automation"]
                self.assertEqual(result["nextRunAt"], self.expected["nextRunAt"])
                self.assertEqual(result["runCount"], self.expected["runCount"] + 1)

    def test_tick_rechecks_deadline_before_starting_each_queued_job(self):
        first, paused, later = [self.rule()["id"] for _ in range(3)]
        for deadline, ident in enumerate((first, paused, later), start=1):
            automations.force_next_run_at_for_test(self.lib, ident, deadline)
        called = []
        def pause_next(_lib, rule, *args, **kwargs):
            called.append(rule["id"])
            self.rule("toggle", id=paused, enabled=False)
            self.rule("update", id=later, intervalMinutes=120)
            return "ok", "checked", {}, ""
        with patch.object(automations, "_execute_template", pause_next):
            count = automations.tick_due_automations(self.lib)
        self.assertEqual(called, [first])
        self.assertEqual(count, 1)
        self.assertEqual(sum(r["runCount"] for r in self.items()), 1)

    def test_explicit_project_must_match_rules_receipts_and_alerts(self):
        other = self.lib.create("其他工程")["id"]
        rule = self.rule(template="custom_research_patrol", params=dict(targetGlob="missing/*.tex"))
        ident = rule["id"]
        receipt = self.lib.automations_rpc(self.pid, "run-now", dict(id=ident))
        alert = receipt["alert"]["id"]
        before = self.items()
        for op, args in (
            ("create", dict(projectId=self.pid)),
            ("toggle", dict(id=ident)),
            ("update", dict(id=ident, title="错项目")),
            ("run-now", dict(id=ident)),
            ("read-receipt", dict(runId=receipt["run"]["id"])),
            ("dismiss-alert", dict(alertId=alert)),
            ("delete", dict(id=ident)),
        ):
            with self.subTest(op=op), self.assertRaises(PermissionError):
                self.lib.automations_rpc(other, op, args)
        with self.assertRaises(PermissionError):
            mission_control.resolve_inbox_item(self.lib, other, dict(alertId=alert))
        self.assertEqual(self.items(), before)
        self.assertEqual([a["id"] for a in automations.list_unresolved_alerts(self.lib, self.pid)], [alert])
        self.assertTrue(mission_control.resolve_inbox_item(self.lib, self.pid, dict(alertId=alert))["dismissed"])
        self.assertTrue(self.lib.automations_rpc(self.pid, "delete", dict(id=ident))["deleted"])
