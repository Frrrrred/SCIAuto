"""Behavior of the independently checked project goal artifacts."""
import unittest

from workbench import goal_artifacts as artifacts


class GoalArtifacts(unittest.TestCase):
    source = "class,signal\nred,7\nblue,10\nred,3\n"
    draft = "group,count,sum,mean\nred,2,10,5\n"

    def test_missing_group_is_reported_until_both_artifacts_match_actual_source(self):
        spec = {"group": "class", "value": "signal"}
        failed = artifacts.verify(self.source, spec, self.draft, "")
        self.assertFalse(failed["passed"])
        self.assertIn("blue", str(failed["issues"]))
        table = artifacts.table(self.source, spec)
        chart = artifacts.chart(table)
        self.assertTrue(artifacts.verify(self.source, spec, table, chart)["passed"])
        self.assertFalse(artifacts.verify(self.source.replace("blue,10", "blue,4"), spec, table, chart)["passed"])
        self.assertFalse(artifacts.verify(self.source, spec, table, chart.replace(">blue<", ">other<"))["passed"])

    def test_overlapping_roles_and_nonfinite_data_are_rejected(self):
        for source, spec in [(self.source, {"group":"signal","value":"signal"}),
                             (self.source.replace("red,7","red,NaN"), {"group":"class","value":"signal"})]:
            with self.assertRaises(ValueError):
                artifacts.table(source, spec)
