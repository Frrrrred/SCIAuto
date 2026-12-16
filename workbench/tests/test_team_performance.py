"""Offline, synthetic goal receipts. No account access or real model traffic."""
import unittest
from unittest.mock import patch

from workbench import agent_tools, cc_responses, parallel_subagents as lanes, provider_hub, team_planner, telemetry
from workbench.tests.test_team_planner import catalogue


NOW = 1_800_000_000
OBJECTIVE = "请核查统计分析和文献引用"
PRICE = {"input":2.5, "output":10}
TOPIC = "定量分析"


def samples(model, rating, count=6, *, age=0, **changes):
    row = dict(model=model, topics=[TOPIC], rating=rating, success=True, timestamp=NOW - age * 86400,
               inputTokens=250, outputTokens=100, estimated=False)
    return [dict(row, **changes) for _ in range(count)]


def choose(history, *, objective=OBJECTIVE, **kwargs):
    args = {"history":history, "learn":True, "now":NOW} | kwargs
    return team_planner.plan(objective, "lead", catalogue("lead", "peer", "unused"), ["peer"], 2, **args)


class Pricing(unittest.TestCase):
    def test_actual_usage_requires_explicit_current_pricing_and_complete_counts(self):
        from workbench.team_performance import cost_usd
        self.assertEqual(cost_usd(PRICE, 800, 150), .0035)
        self.assertEqual(cost_usd(dict(input=0, output=0), 800, 150), 0)
        self.assertGreater(cost_usd(dict(input=0, output=.000001), 1, 1), 0)
        self.assertIsNone(cost_usd(None, 800, 150))
        self.assertIsNone(cost_usd(PRICE, 800, 150, estimated=True))
        self.assertIsNone(cost_usd(PRICE, 0, 0))
        self.assertIsNone(cost_usd(PRICE, 1, 1, estimated=None))
        self.assertEqual(cost_usd(PRICE, 0, 10), .0001)
        self.assertEqual(cost_usd(PRICE, 10, 0), .000025)
        for x in (None, -1, False, 2.5, "10"):
            self.assertIsNone(cost_usd(PRICE, x, 100))
            self.assertIsNone(cost_usd(PRICE, 100, x))

    def test_reject_ambiguous_prices_and_non_integral_or_out_of_range_output_limits(self):
        from workbench.team_performance import validate_limit, validate_prices
        self.assertEqual(validate_prices({"x":PRICE}, ["x"]), {"x":PRICE})
        self.assertEqual(validate_prices({}, []), {})
        for value in (True, float("nan"), float("inf"), -1, 1_000_001, .0000001, None, "3"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_prices({"x":dict(PRICE, input=value)}, ["x"])
        for table in ({"extra":PRICE}, {"x":{"input":.2}}, {"x":dict(PRICE, unit="other")}, {"x":None}):
            with self.assertRaises(ValueError):
                validate_prices(table, ["x"])
        for value in (None, False, 512.0, 255, 4097):
            with self.assertRaises(ValueError):
                validate_limit(value)
        for value in (256, 257, 4096):
            self.assertEqual(validate_limit(value), value)


class Adaptation(unittest.TestCase):
    def test_billable_failures_are_not_free_and_partial_usage_cannot_win(self):
        from workbench.team_performance import compare
        lead = samples("lead", 4, 3, inputTokens=1, outputTokens=1)
        failure = samples("lead", None, 1, success=False, inputTokens=1500, outputTokens=100)
        peer = samples("peer", 4, 3, inputTokens=100, outputTokens=100)
        peer += samples("peer", None, 1, success=False, inputTokens=1, outputTokens=1)
        prices = {"lead":PRICE,"peer":PRICE}
        history = lead + failure + peer
        row, = compare(history, [[TOPIC]], list(prices), prices, now=NOW)
        self.assertEqual((row["lead"].count, row["lead"].successes, row["lead"].ratings), (4,3,3))
        self.assertEqual(row["lead"].delivery_rate, .75)
        self.assertAlmostEqual(row["lead"].tokens, 1606/3)
        self.assertAlmostEqual(row["lead"].cost, (1503*2.5+103*10)/3_000_000)
        self.assertEqual(choose(history, prices=prices)["members"][0]["model"], "peer")
        for invalid in ({"estimated":True}, {"outputTokens":None}, {"inputTokens":0,"outputTokens":0}):
            partial = lead + [dict(failure[0], **invalid)] + peer
            role = choose(partial, prices=prices)["members"][0]
            self.assertEqual(role["model"], "lead")
            self.assertIn("用量未知或估算 1 次", role["reason"])
            self.assertNotIn("比价", role["reason"])

    def test_cost_cannot_break_a_rounded_tie_when_only_one_model_was_rated(self):
        rated = samples("lead", 3)
        unrated = samples("peer", None, inputTokens=1, outputTokens=1)
        self.assertEqual(choose(rated + unrated)["members"][0]["model"], "lead")
        self.assertIn("未评价", choose(samples("lead", None))["members"][0]["reason"])

    def test_minimum_delivered_sample_and_weight_gate_cost_and_token_tiebreaks(self):
        from workbench.team_performance import compare
        def evidence(count, age, ids=("lead", "peer")):
            history = [r for mid in ids for r in samples(mid, None, count, age=age)]
            row, = compare(history, [[TOPIC]], ids, {mid:PRICE for mid in ids}, now=NOW)
            return row["lead"]
        for row in (evidence(4,60,("lead",)), evidence(2,0), evidence(3,60)):
            self.assertIsNone(row.tokens)
            self.assertIsNone(row.cost)
        minimum = evidence(4,60)
        self.assertEqual(minimum.tokens,350)
        self.assertAlmostEqual(minimum.cost,.001625)
        self.assertEqual(minimum.delivery_rate, 1)
        self.assertAlmostEqual(evidence(3,0).cost,.001625)

    def test_feedback_switches_roles_without_switching_the_whole_team_to_one_model(self):
        evidence = samples("lead", 1) + samples("peer", 5)
        cold = choose(evidence, learn=False)["members"]
        learned = choose(evidence, maxOutputTokens=512)["members"]
        self.assertEqual([m["model"] for m in cold], ["lead", "peer"])
        self.assertEqual([m["model"] for m in learned], ["peer", "lead"])
        self.assertEqual([m["topics"] for m in learned], [[TOPIC], ["文献证据"]])
        self.assertEqual([m["historyCount"] for m in learned], [6, 0])
        self.assertEqual([m["feedbackCount"] for m in learned], [6, 0])
        self.assertIn("反馈", learned[0]["reason"])
        self.assertIn("5.0/5", learned[0]["reason"])
        self.assertIn("已判定", learned[0]["reason"])
        self.assertEqual([m["maxOutputTokens"] for m in learned], [512, 512])
        self.assertEqual([m["historyCount"] for m in cold], [0, 0])

    def test_minimum_history_freshness_and_exact_topic_matching(self):
        for rows in (samples("peer", 5, 2), samples("peer", 5, age=200),
                     samples("peer", 5, age=-1), samples("unused", 5),
                     samples("peer", 5, topics=[TOPIC,"图件"]), samples("peer", 5, success="true")):
            self.assertEqual(choose(rows)["members"][0]["model"], "lead")
        old = samples("lead", 5, 12, age=110)
        recent = samples("lead", 1, 5) + samples("peer", 5, 5)
        self.assertEqual(choose(old + recent)["members"][0]["model"], "peer")
        self.assertEqual(choose(samples("peer", 5, 3))["members"][0]["model"], "peer")
        self.assertEqual(choose(samples("peer", 5, 4, age=60))["members"][0]["model"], "peer")
        self.assertEqual(choose(samples("peer", 5, 3, age=60))["members"][0]["model"], "lead")

    def test_disabled_learning_and_explicit_reviewer_never_iterate_history(self):
        def forbidden():
            raise AssertionError("Historical data was read without consent")
            yield
        for options in (dict(learn=False), dict(explicit_only=True)):
            rows = choose(forbidden(), objective="并行核查统计和文献", **options)["members"]
            self.assertEqual([r["model"] for r in rows], ["lead", "peer"])
            self.assertTrue(all(r["historyCount"] == 0 for r in rows))
        with self.assertRaises(ValueError):
            choose([], learn="false")

    def test_old_or_incomplete_ratings_do_not_overrule_default_routing(self):
        stale = choose(samples("lead", 5, 4, age=150))["members"][0]
        self.assertIn("权重不足", stale["reason"])
        rated = samples("lead", 1, 2) + samples("lead", None, 4)
        peer = samples("peer", 5, 2) + samples("peer", None, 4)
        self.assertEqual(choose(rated + peer)["members"][0]["model"], "lead")
        self.assertIn("未达", choose(rated + peer)["members"][0]["reason"])

    def test_merged_teams_use_only_the_exact_same_topics_and_match_regardless_of_order(self):
        text = "请检查统计、数据质量和图件"
        partial = samples("peer", 5, topics=["定量分析"])
        combined = samples("peer", 5, topics=["数据质量", "定量分析"])
        self.assertEqual(choose(partial, objective=text)["members"][0]["model"], "lead")
        best = choose(partial + combined, objective=text)["members"][0]
        self.assertEqual((best["model"], best["historyCount"]), ("peer", len(combined)))

    def test_current_prices_only_break_comparable_quality_ties(self):
        rows = samples("lead", 4) + samples("peer", 4)
        high = dict(input=10, output=40)
        self.assertEqual(choose(rows, prices={"lead":high, "peer":PRICE})["members"][0]["model"], "peer")
        self.assertEqual(choose(rows, prices={"lead":PRICE, "peer":high})["members"][0]["model"], "lead")
        self.assertEqual(choose(rows, prices={"lead":high})["members"][0]["model"], "lead")
        strong = samples("lead", 5) + samples("peer", 1)
        self.assertEqual(choose(strong, prices={"lead":high, "peer":PRICE})["members"][0]["model"], "lead")

    def test_estimates_and_failed_responses_cannot_win_by_reporting_fewer_tokens(self):
        a = samples("lead", None)
        b = samples("peer", None, inputTokens=20, outputTokens=10)
        self.assertEqual(choose(a+b)["members"][0]["model"], "peer")
        for change in ({"estimated":True}, {"estimated":None}, {"outputTokens":None}):
            self.assertEqual(choose(a+[dict(s, **change) for s in b])["members"][0]["model"], "lead")
        failed = samples("lead", None, success=False, inputTokens=1, outputTokens=1)
        self.assertEqual(choose(failed+samples("peer",None))["members"][0]["model"], "peer")


class Metering(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.ctx = agent_tools.ToolContext(None, "usage", self.id(), model_id="lead",
            request_fn=self.request, catalogue=catalogue("lead","peer"))
        self.ctx.approved_team_max_output_tokens = 389
        self.ctx.approved_team_models = {"图件核验":"lead", "文献核验":"peer"}
        self.tasks = [dict(role=k, model=v, objective="核查" + k, data_access_level="none", max_rounds=1, max_tokens=389)
                      for k,v in self.ctx.approved_team_models.items()]

    def request(self, body):
        self.sent.append(body)
        usage = lanes.current_usage.get()
        if body["model"] == "lead":
            usage.update(input_tokens=22, output_tokens=9, cache_read_input_tokens=4)
        else:
            usage["estimated"] = True
        return "end_turn", [{"type":"text","text":"synthetic result"}]

    def test_payload_limit_and_per_lane_metering(self):
        with patch.object(telemetry, "record_turn_telemetry") as record:
            lanes.run_parallel_subagents(self.ctx, self.tasks)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual([body["max_tokens"] for body in self.sent], [389,389])
        self.assertEqual(record.call_count, 2)
        by_model = {c.kwargs["model"]:c.kwargs["usage"] for c in record.call_args_list}
        self.assertEqual(by_model["lead"]["input_tokens"], 22)
        self.assertEqual(by_model["lead"]["output_tokens"], 9)
        self.assertEqual(by_model["lead"]["cache_read_input_tokens"], 4)
        self.assertFalse(by_model["lead"].get("estimated"))
        self.assertTrue(by_model["peer"]["estimated"])
        self.assertGreater(by_model["peer"]["output_tokens"], 0)
        self.assertIsNone(lanes.current_usage.get())
        self.assertEqual(cc_responses.build_payload("synthetic", self.sent[0])["max_output_tokens"], 389)
        for protocol, field in (("gemini","maxOutputTokens"), ("openai_compatible","max_tokens"),
                                ("openai_responses","max_output_tokens"), ("anthropic_compatible","max_tokens")):
            _, payload = provider_hub._inference_request("https://synthetic.invalid",protocol,"synthetic",self.sent[0])
            self.assertEqual(payload.get("generationConfig", payload)[field], 389)

    def test_mismatch_or_invalid_approved_limit_stops_the_entire_wave_before_dispatch(self):
        first, second = self.tasks
        for changed in (390, 388, 4096, True, None, 389.0):
            with self.subTest(changed=changed), self.assertRaises(PermissionError):
                lanes.run_parallel_subagents(self.ctx, [first, dict(second, max_tokens=changed)])
        self.ctx.approved_team_max_output_tokens = 9999
        with self.assertRaises(PermissionError):
            lanes.run_parallel_subagents(self.ctx, [dict(t, max_tokens=9999) for t in self.tasks])
        self.assertFalse(self.sent)

    def test_two_stage_review_receipts_are_isolated_and_counted_once(self):
        self.ctx.approved_team_models = None
        self.ctx.reviewer_policy = {"mode":"model","model":"lead"}
        def request(body):
            usage = lanes.current_usage.get()
            self.assertEqual(usage, {})
            self.sent.append(body)
            usage.update(input_tokens=20*len(self.sent), output_tokens=7)
            return "end_turn", [dict(type="text",text="review")]
        self.ctx.request_fn = request
        with patch.object(telemetry, "record_turn_telemetry") as record:
            lanes.run_single_subagent(self.ctx, dict(self.tasks[0], two_stage_review=True), profiles={})
        self.assertEqual([c.kwargs["usage"]["input_tokens"] for c in record.call_args_list], [20,40])
        self.assertIsNone(lanes.current_usage.get())

    def test_failed_call_preserves_its_meter_without_leaking_into_the_next_request(self):
        def fail(body):
            lanes.current_usage.get().update(input_tokens=77, output_tokens=3)
            raise RuntimeError("synthetic disconnect")
        self.ctx.request_fn = fail
        with patch.object(telemetry, "record_turn_telemetry") as record:
            with self.assertRaisesRegex(RuntimeError, "synthetic disconnect"):
                lanes.run_single_subagent(self.ctx, self.tasks[0], profiles={})
        self.assertEqual(record.call_count, 1)
        self.assertEqual(record.call_args.kwargs["usage"], {"input_tokens":77, "output_tokens":3})
        self.assertIsNone(lanes.current_lane.get())
        self.assertIsNone(lanes.current_usage.get())
