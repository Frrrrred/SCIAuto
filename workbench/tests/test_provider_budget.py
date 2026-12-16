"""Exercise the real gateway against synthetic replies and a local SQLite ledger."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
from contextlib import closing
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from workbench import provider_hub as gateway


def response(status=200, usage=True):
    doc = {"choices": [{"message": {"content": "mean = 15"}, "finish_reason": "stop"}]}
    if usage:
        doc["usage"] = {"prompt_tokens": 40, "completion_tokens": 5}
    stream = BytesIO(json.dumps(doc).encode())
    stream.status = status
    stream.getheader = lambda _: "application/json"
    return Mock(), stream


class Budget(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.hub = self.instance()
        self.provider = dict(id="lab", name="lab", baseUrl="http://127.0.0.1:17601",
                             protocol="openai_compatible", models=[{"slug": "lab-v1"}],
                             inputPricePerM=1, outputPricePerM=100, limitDailyUsd=0.015)
        self.body = dict(model="hub-lab--lab-v1", max_tokens=100,
                         messages=[{"role": "user", "content": "Mean of 12,18? synthetic-only"}])
        self.post = self.enterContext(patch.object(gateway, "_open_streaming_post"))
        self.post.side_effect = lambda *args: response()
        self.metrics = self.enterContext(patch.object(gateway.telemetry, "record_gateway_round"))
        self.enterContext(patch.object(gateway.telemetry, "record_dispatch"))

    def instance(self):
        return gateway.ProviderHub(credentials_dir=self.root, cc_home=self.root/"absent")

    def submit(self, hub, *providers, allow=False):
        socket = Mock()
        with patch.object(hub, "_load_store", return_value={"providers": list(providers or [self.provider])}):
            hub.stream_messages(self.body, socket, allow_failover=allow)
        return b"".join(c.args[0] for c in socket.sendall.call_args_list).decode()

    def test_concurrent_agents_reserve_across_hubs(self):
        started, resume = Event(), Event()

        def post(*_args):
            if not started.is_set():
                started.set()
                resume.wait(8)
            return response()

        self.post.side_effect = post
        other = self.instance()
        with ThreadPoolExecutor(max_workers=1) as pool:
            run = pool.submit(self.submit, self.hub)
            try:
                self.assertTrue(started.wait(4))
                denied = self.submit(other)
                self.assertIn("429 Too Many Requests", denied)
                self.assertIn("预留", denied)
                self.assertEqual(self.post.call_count, 1)
                view = other._query_native_rollups()
                self.assertGreaterEqual(view["today"]["reservedUsd"], 0.01)
                self.assertEqual(view["month"]["requests"], 0)
            finally:
                resume.set()
            self.assertIn("mean = 15", run.result())
        today = other._query_native_rollups()["today"]
        self.assertEqual(today["reservedUsd"], 0)
        self.assertAlmostEqual(today["costUsd"], 0.00054)
        self.assertIn("mean = 15", self.submit(other))

    def test_unknown_price_and_monthly_limit_block_before_dispatch(self):
        self.provider.update(inputPricePerM=None, outputPricePerM=None)
        self.assertIn("单价", self.submit(self.hub))
        self.provider.update(limitDailyUsd=None, limitMonthlyUsd=0.0001, inputPricePerM=1, outputPricePerM=100)
        self.assertIn("本月", self.submit(self.hub))
        self.post.assert_not_called()

    def test_exact_remaining_balance_is_admissible_once_then_exhausted(self):
        # Preflight uses the explicit output ceiling. This round exactly fits the daily limit.
        probe = self.hub._reserve_attempt(self.provider, "lab-v1", {"max_tokens": 100})
        reserved = self.hub._query_native_rollups()["today"]["reservedUsd"]
        with self.hub._open_usage_db(write=True) as db:
            gateway.provider_usage.failed(db, probe, refused=True)
        with self.hub._open_usage_db(write=True) as db:
            gateway.provider_usage.reserve(db, "first", "lab", "lab-v1", reserved, None, reserved)
        with self.hub._open_usage_db(write=True) as db, self.assertRaises(gateway.provider_usage.BudgetBlocked):
            gateway.provider_usage.reserve(db, "second", "lab", "other", reserved, None, 0)
        # A different provider does not draw on this allocation.
        with self.hub._open_usage_db(write=True) as db:
            gateway.provider_usage.reserve(db, "other", "backup", "lab-v1", reserved, None, reserved)
        self.assertAlmostEqual(self.hub._query_native_rollups()["today"]["reservedUsd"], reserved * 2)

    def test_unlimited_normal_turn_does_not_reaggregate_the_entire_month(self):
        self.provider.update(limitDailyUsd=None)
        with patch.object(self.hub, "_query_native_rollups", side_effect=AssertionError("avoidable full scan")):
            self.assertIn("mean = 15", self.submit(self.hub))

    def test_repeated_receipt_for_another_channel_does_not_change_either_balance(self):
        sample = dict(slug="lab-v1", input_tokens=40, output_tokens=5, request_id="e"*32)
        self.hub.record_provider_usage(provider=self.provider, **sample)
        with self.assertRaises(ValueError):
            self.instance().record_provider_usage(provider=dict(self.provider,id="beta"), **sample)
        self.assertEqual(self.hub._query_native_rollups()["today"]["requests"],1)

    def test_unknown_rate_and_missing_usage_listed_separately(self):
        self.provider.update(inputPricePerM=None, outputPricePerM=None, limitDailyUsd=None)
        self.assertIn("mean = 15", self.submit(self.hub))
        self.provider.update(inputPricePerM=1, outputPricePerM=100)
        self.post.side_effect = lambda *args: response(usage=False)
        self.assertIn("mean = 15", self.submit(self.hub))
        with patch.object(self.hub, "_load_store", return_value={"providers":[self.provider]}):
            view = self.hub.status(live_probe=False)["gateway"]
        self.assertEqual(view["today"]["requests"], 2)
        self.assertEqual(view["month"]["costUsd"], 0)
        self.assertEqual(view["today"]["unknownCostRequests"], 2)
        self.assertEqual(view["providers"][0]["monthUnknownCostRequests"], 2)
        self.assertEqual(view["topModels"][0]["todayUnknownCostRequests"], 2)

    def test_idempotent_even_after_reopen(self):
        sample = dict(provider=self.provider, slug="lab-v1", input_tokens=111, output_tokens=5, request_id="c"*32)
        self.hub.record_provider_usage(**sample)
        self.instance().record_provider_usage(**sample)
        today = self.hub._query_native_rollups()["today"]
        self.assertEqual((today["requests"], today["totalTokens"]), (1, 116))
        self.assertEqual(today["estimatedCostRequests"], 1)

    def test_dsh_without_tokens_counted_once(self):
        self.provider.update(protocol="deepseek_harness", apiKey="dummy", baseUrl="https://api.deepseek.com/v1",
                             models=[{"slug":"deepseek-v4-flash"}], limitDailyUsd=None)
        self.body["model"] = "hub-lab--deepseek-v4-flash"

        def infer(model, key, body, reply, cancelled):
            reply.append("text", "mean = 15")
            reply.finish(True)

        with patch.object(gateway.dsh_channel, "infer", side_effect=infer), \
             patch.object(gateway.dsh_channel, "available", return_value=True), \
             patch.object(gateway, "resolve_outbound_url", side_effect=lambda base: base):
            self.assertIn("mean = 15", self.submit(self.hub))
        today = self.hub._query_native_rollups()["today"]
        self.assertEqual(today["requests"], 1)
        self.assertEqual(today["unknownCostRequests"], 1)
        self.metrics.assert_called_once()
        self.post.assert_not_called()

    def test_ambiguous_turn_keeps_hold_and_never_replays(self):
        self.post.side_effect = TimeoutError("indeterminate")
        self.submit(self.hub)
        self.assertIn("429 Too Many Requests", self.submit(self.instance()))
        self.assertEqual(self.post.call_count, 1)
        today = self.hub._query_native_rollups()["today"]
        self.assertGreaterEqual(today["reservedUsd"], 0.01)
        self.assertEqual(today["unknownCostRequests"], 1)
        self.assertEqual(today["requests"], 0)

    def test_rejected_primary_releases_hold_and_charges_only_backup(self):
        other = dict(self.provider, id="backup")
        self.post.side_effect = [response(status=429), response()]
        self.assertIn("mean = 15", self.submit(self.hub, self.provider, other, allow=True))
        usage = self.hub._query_native_rollups()
        self.assertEqual(usage["today"]["requests"], 1)
        self.assertEqual(usage["today"]["reservedUsd"], 0)
        self.assertEqual(usage["byProvider"]["backup"]["todayRequests"], 1)
        with closing(sqlite3.connect(self.hub.usage_db_file)) as db:
            attempts = db.execute("SELECT DISTINCT request_id FROM gateway_attempts").fetchall()
            rows = str(list(db.iterdump()))
        self.assertEqual(len(attempts), 2)
        self.assertNotIn("synthetic-only", rows)
        self.assertNotIn("mean = 15", rows)

    def test_historical_rollups_still_readable(self):
        with closing(sqlite3.connect(self.hub.usage_db_file)) as db:
            db.execute("CREATE TABLE gateway_usage_daily_rollups (date, provider_id, model, request_count, "
                       "input_tokens, output_tokens, cache_read_tokens, total_cost_usd, PRIMARY KEY(date,provider_id,model))")
            db.execute("INSERT INTO gateway_usage_daily_rollups VALUES(date('now'),'lab','lab-v1',2,5,4,0,0.007)")
            db.commit()
        self.assertEqual(self.hub._query_native_rollups()["today"]["requests"], 2)
        self.assertIn("429 Too Many Requests", self.submit(self.hub))
        self.post.assert_not_called()
        self.assertEqual(self.hub._query_native_rollups()["today"]["requests"], 2)

    def test_invalid_cost_fields_cannot_disarm_existing_limits(self):
        form = dict(self.provider)
        self.hub.save_provider(form)
        for field, value in (("limitDailyUsd",-1), ("limitMonthlyUsd",True),
                             ("inputPricePerM",0.00001), ("outputPricePerM",float("inf")),
                             ("costMultiplier",-3)):
            with self.subTest(field=field), self.assertRaises(gateway.DomainError):
                self.hub.save_provider(dict(form, **{field:value}))
        self.assertEqual(self.hub._load_store()["providers"][0]["limitDailyUsd"], 0.015)

    def test_unknown_media_cost_is_not_estimated_from_base64_length(self):
        self.body["messages"][0]["content"] = [
            {"type":"image","source":{"type":"base64","media_type":"image/png","data":"YWJj"}}]
        self.assertIn("429 Too Many Requests", self.submit(self.hub))
        self.post.assert_not_called()

    def test_unknown_summary_is_not_called_zero(self):
        from workbench.automations import _gateway_cost_line
        self.assertIn("费用未知", _gateway_cost_line(dict(requests=2, unknownCostRequests=2, costUsd=0)))
        mixed = _gateway_cost_line(dict(requests=2, unknownCostRequests=1, estimatedCostRequests=1, costUsd=0.000002))
        for word in ("估算", "未知", "0.000002"):
            self.assertIn(word, mixed)

    def test_missing_usage_keeps_only_the_reserved_cost(self):
        self.post.side_effect = lambda *args: response(usage=False)
        self.assertIn("mean = 15", self.submit(self.hub))
        view = self.hub._query_native_rollups()["today"]
        self.assertEqual((view["requests"], view["costUsd"], view["unknownCostRequests"]), (1,0,1))
        self.assertGreater(view["reservedUsd"], 0)
        self.assertIn("429 Too Many Requests", self.submit(self.instance()))
        self.post.assert_called_once()

    def test_unrelated_provider_name_is_not_a_price_source(self):
        for slug in ("gpt-6-lab/orbit", "example-gpt-5-proxy", "o3rd-party"):
            self.assertIsNone(gateway.estimate_round_cost_usd(
                protocol="openai_compatible", slug=slug, input_tokens=500, output_tokens=500))
