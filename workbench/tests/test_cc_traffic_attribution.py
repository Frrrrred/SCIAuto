"""Snapshot a synthetic CC Switch ledger with overlapping accounts and missing prices."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from workbench import cc_switch_client as cc


class TrafficAttribution(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.home / "cc-switch.db"
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.db.executescript("""
            CREATE TABLE providers(id, app_type, name, is_current, in_failover_queue,
                cost_multiplier, limit_daily_usd, limit_monthly_usd, provider_type);
            INSERT INTO providers VALUES ('lab','codex','A',1,0,1,10,100,'sample'),
                                         ('lab','claude','B',1,0,1,10,100,'sample'),
                                         ('other','codex','C',1,0,1,10,100,'sample');
            CREATE TABLE usage_daily_rollups(date, app_type, provider_id, model, request_model,
                request_count, input_tokens, output_tokens, cache_read_tokens, total_cost_usd);
            CREATE TABLE proxy_request_logs(created_at, app_type, provider_id, model,
                status_code, input_tokens, output_tokens, cache_read_tokens, total_cost_usd);
        """)
        self.enterContext(patch.object(cc, "detect_cc_switch_binary", return_value=None))
        clock = self.enterContext(patch.object(cc, "datetime", wraps=datetime))
        clock.now.return_value = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)

    def snapshot(self):
        self.db.commit()
        before = self.path.read_bytes()
        actual = cc.traffic_snapshot(self.home, None)
        self.assertEqual(self.path.read_bytes(), before)
        return actual

    def test_equal_ids_and_model_slugs_do_not_cross_app_or_provider(self):
        self.db.executescript("""
            INSERT INTO usage_daily_rollups VALUES
                ('2026-12-16','codex','lab','actual','alias',2,10,6,4,'1.5'),
                ('2026-12-16','codex','other','actual','alias',3,20,7,5,'2.5');
            INSERT INTO proxy_request_logs VALUES
                ('2026-12-16','codex','lab','actual',200,10,6,4,'1.5'),
                ('2026-12-16','claude','lab','actual',200,30,8,6,'3.5'),
                ('2026-12-15','codex','lab','actual',200,40,9,7,'4.5');
        """)
        snap = self.snapshot()
        self.assertEqual({(p["appType"], p["id"]): (p["todayRequests"], p["todayTokens"],
                          p["todayCostUsd"], p["monthRequests"], p["monthCostUsd"]) for p in snap["providers"]},
                         {("codex","lab"): (2,16,1.5,3,6), ("codex","other"): (3,27,2.5,3,2.5),
                          ("claude","lab"): (1,38,3.5,1,3.5)})
        self.assertEqual({(r["appType"],r["providerName"],r["model"]): r["monthTokens"]
                          for r in snap["topModels"]},
                         {("codex","A","alias"): 16, ("codex","C","alias"): 27,
                          ("claude","B","actual"): 38, ("codex","A","actual"): 49})
        self.assertEqual(snap["today"]["requests"], 6)
        self.assertEqual(snap["today"]["cacheReadTokens"], 15)
        self.assertEqual(snap["month"]["totalTokens"], 130)

    def test_unknown_amount_counts_requests_while_a_reported_zero_is_free(self):
        self.db.executescript("""
            INSERT INTO usage_daily_rollups VALUES
                ('2026-12-16','codex','lab','a','alias',4,10,5,1,NULL),
                ('2026-12-16','codex','lab','free','free',2,20,5,1,'0.0'),
                ('2026-12-15','codex','lab','a','alias',2,30,5,1,'invalid');
            INSERT INTO proxy_request_logs VALUES
                ('2026-12-16','claude','lab','x',200,10,6,4,NULL),
                ('2026-12-16','claude','lab','x',200,10,6,4,0),
                ('2026-12-16','claude','lab','x',200,10,6,4,'1.25'),
                ('2026-12-15','claude','lab','x',502,0,0,0,'-1');
        """)
        snap = self.snapshot()
        for period, unknown in (("today", 5), ("month", 8)):
            self.assertEqual(snap[period]["unknownCostRequests"], unknown)
            self.assertEqual(snap[period]["costUsd"], 1.25)
        def unknowns(rows, key):
            return {r[key]: (r["todayUnknownCostRequests"], r["monthUnknownCostRequests"])
                    for r in rows}
        self.assertEqual(unknowns(snap["providers"], "name"), {"A":(4,6), "B":(1,2), "C":(0,0)})
        self.assertEqual(unknowns(snap["topModels"], "model"), {"alias":(4,6), "free":(0,0), "x":(1,2)})

    def test_two_aliases_of_the_same_upstream_when_both_tables_identify_them(self):
        self.db.executescript("""
            ALTER TABLE proxy_request_logs ADD COLUMN request_model;
            INSERT INTO usage_daily_rollups VALUES
                ('2026-12-16','codex','lab','actual','first',1,12,4,3,0.1);
            INSERT INTO proxy_request_logs VALUES
                ('2026-12-16','codex','lab','actual',200,12,4,3,0.1,'first'),
                ('2026-12-16','codex','lab','actual',200,23,5,2,0.2,'second');
        """)
        snap = self.snapshot()
        self.assertEqual({r["model"]:r["todayTokens"] for r in snap["topModels"]},
                         {"first":16,"second":28})
        self.assertEqual(snap["today"]["costUsd"], 0.3)

    def test_legacy_columns_and_no_prices_still_count_usage(self):
        self.db.executescript("""
            ALTER TABLE usage_daily_rollups DROP COLUMN request_model;
            ALTER TABLE usage_daily_rollups DROP COLUMN cache_read_tokens;
            ALTER TABLE usage_daily_rollups DROP COLUMN total_cost_usd;
            ALTER TABLE proxy_request_logs DROP COLUMN cache_read_tokens;
            ALTER TABLE proxy_request_logs DROP COLUMN total_cost_usd;
            INSERT INTO usage_daily_rollups VALUES ('2026-12-16','codex','lab','m',2,100,25);
            INSERT INTO proxy_request_logs VALUES
                ('2026-12-16','codex','lab','m',200,90,20),
                ('2026-12-16','codex','lab','n',200,40,10);
        """)
        totals = self.snapshot()["today"]
        self.assertEqual(totals["requests"], 3)
        self.assertEqual(totals["totalTokens"], 175)
        self.assertEqual(totals["unknownCostRequests"], 3)
        self.assertEqual(totals["cacheReadTokens"], 0)

    def test_minimal_provider_table_cannot_suppress_valid_traffic_or_expose_config(self):
        self.db.executescript("""
            DROP TABLE providers;
            CREATE TABLE providers (app_type, id, name, settings_config);
            INSERT INTO providers VALUES ('codex','lab','Public name','secret-config');
            INSERT INTO proxy_request_logs VALUES
                ('2026-12-16','codex','lab','known',200,5,2,1,'0.15'),
                ('2026-12-16','other','lab','unlisted',200,3,7,0,NULL);
        """)
        snap = self.snapshot()
        self.assertEqual(snap["today"]["requests"], 2)
        self.assertEqual(snap["providers"][0]["todayRequests"], 1)
        self.assertEqual({row["providerName"] for row in snap["topModels"]}, {"Public name", "lab"})
        self.assertNotIn("secret-config", str(snap))

    def test_utc_day_and_month_boundaries_with_epoch_and_iso_logs(self):
        seconds = int(datetime(2026, 12, 16, 0, tzinfo=timezone.utc).timestamp())
        for stamp in (seconds, seconds * 1000, "2026-12-01", "2026-11-30", "2026-12-17"):
            self.db.execute("INSERT INTO proxy_request_logs VALUES (?,'codex','lab','m',200,1,3,0,0)", (stamp,))
        snap = self.snapshot()
        self.assertEqual((snap["today"]["requests"], snap["month"]["requests"]), (2, 3))
        self.assertEqual(snap["month"]["unknownCostRequests"], 0)

    def test_microamounts_do_not_round_to_free(self):
        self.db.execute("UPDATE providers SET limit_daily_usd=0.0001 WHERE app_type='claude'")
        self.db.execute("INSERT INTO proxy_request_logs VALUES ('2026-12-16','claude','lab','m',200,1,3,0,0.000002)")
        snap = self.snapshot()
        self.assertAlmostEqual(snap["today"]["costUsd"], 0.000002, places=9)
        self.assertAlmostEqual(snap["today"]["limitUsd"], 20.0001)
        self.assertAlmostEqual(snap["topModels"][0]["todayCostUsd"], 0.000002, places=9)
