"""Provider input is inclusive of cache reads. Missing observations are not zeroes."""
import unittest
from workbench import telemetry as t


class VisualUsage(unittest.TestCase):
    def setUp(self):
        t.reset_all()
        self.addCleanup(t.reset_all)

    def test_gateway_cache_ratio_uses_observed_inclusive_inputs_only(self):
        for cache in (900, None, 1500, 0):
            t.record_gateway_round(host="fake", model="lab", input_tokens=1200,
                                   cache_read_tokens=cache, output_tokens=280)
        result = t.context_efficiency_snapshot()
        self.assertEqual([75.0, None, None, 0.0], [r["cacheHitPct"] for r in result["timeline"]])
        self.assertEqual(result["cacheHitPct"], 37.5)
        self.assertEqual(result["totalCacheReadTokens"], 900)

    def test_observations_distinguish_missing_parts_and_estimates(self):
        for usage in ({"output_tokens":0}, {"input_tokens":20, "cache_read_input_tokens":0},
                      {"input_tokens":33, "output_tokens":2, "estimated": True}):
            t.record_turn_telemetry("a", "job", usage=usage)
        a, b, c = t.context_efficiency_snapshot("a")["chatTimeline"]
        self.assertEqual((None, None, 0), (a["inputTokens"], a["cacheReadTokens"], a["outputTokens"]))
        self.assertEqual((20, 0, None), (b["inputTokens"], b["cacheReadTokens"], b["outputTokens"]))
        self.assertTrue(c["usageEstimated"])
        self.assertEqual(c["inputTokens"], 33)
        self.assertIsNone(c["cacheReadTokens"])
        self.assertIsNone(t.context_efficiency_snapshot()["cacheHitPct"])

    def test_family_rollup_distinguishes_unobserved_partial_and_reported_zero(self):
        def family():
            return t.context_efficiency_snapshot("parent")["family"]
        self.assertFalse(family()["hasUsage"])
        t.register_child_chat("parent", "child")
        t.record_turn_telemetry("child", "j", usage={"input_tokens":0, "output_tokens":0})
        self.assertTrue(family()["hasUsage"])
        self.assertEqual(family()["incompleteUsageRounds"], 0)
        t.record_turn_telemetry("parent", "j", usage={"input_tokens":5})
        self.assertEqual(family()["incompleteUsageRounds"], 1)
        self.assertEqual(family()["familyTotalTokens"], 5)

    def test_empty_estimate_does_not_count_as_observed(self):
        t.record_turn_telemetry("chat", "j", usage={"estimated":True})
        self.assertFalse(t.context_efficiency_snapshot("chat")["family"]["hasUsage"])
