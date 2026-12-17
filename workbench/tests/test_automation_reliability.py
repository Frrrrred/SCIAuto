"""Synthetic project tests. No scheduler threads or live metadata requests."""
from contextlib import closing
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "frontend"))
from local_backend import Library
from workbench import automations as auto, process_monitor


class AutomationReliability(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib = Library(self.root, [])
        project = self.lib.create("自动化测试")
        self.pid = project["id"]
        self.ws = Path(project["workdir"])
        self.opener = self.enterContext(patch.object(auto.urllib.request, "build_opener"))
        self.opener.return_value.open.side_effect = AssertionError("no network in tests")

    def rpc(self, op="list", **args):
        return self.lib.automations_rpc(self.pid, op, args)

    def create(self, template="manuscript_citation_check", **params):
        return self.rpc("create", template=template, params=params)["automation"]["id"]

    def start_online(self, ident):
        rule = next(r for r in self.rpc()["items"] if r["id"] == ident)
        return self.rpc("run-now", id=ident, expectedUpdatedAt=rule["updatedAt"], expectedOnlineVerify=True)["run"]

    def manuscripts(self, count=1):
        (self.ws / "refs.bib").write_text(
            "@article{key,title={Synthetic Test},year={2026},doi={10.0000/test}}", encoding="utf8")
        for n in range(count):
            (self.ws / f"文稿 {n:02}.tex").write_text(r"\cite{key}", encoding="utf8")

    def test_missing_consent_and_revocation_block_resolver_and_cache(self):
        self.manuscripts()
        ident = self.create(manuscriptPath="文稿 00.tex")
        resolver = Mock(return_value={"found": True, "title": "Synthetic Test", "year": 2026, "doi": "10.0000/test"})
        for consent in (None, True, False):
            if consent is not None:
                updated = self.rpc("update", id=ident, params=dict(onlineVerify=consent))["automation"]
                self.assertEqual(updated["params"]["manuscriptPath"], "文稿 00.tex")
            resolver.reset_mock()
            run = auto.run_automation_now(self.lib, ident, citation_metadata_resolver=resolver)["run"]
            self.assertEqual(resolver.call_count, int(bool(consent)))
            self.assertIs(run["metrics"]["onlineVerify"], bool(consent))
            self.assertEqual(run["metrics"]["citationDetails"][0]["lookupStatus"], "verified" if consent else "offline")
        self.opener.assert_not_called()

    def test_lookup_failure_is_distinct_from_an_empty_result(self):
        self.manuscripts()
        ident = self.create(onlineVerify=True)
        for resolver, label in [(Mock(side_effect=TimeoutError()), "failed"), (lambda _: {"notFound":True}, "no_result")]:
            run = auto.run_automation_now(self.lib, ident, citation_metadata_resolver=resolver)["run"]
            self.assertEqual(run["metrics"]["citationDetails"][0]["lookupStatus"], label)
            self.assertNotEqual(run["status"], "ok")
        lit = self.create("literature_watch", query="synthetic")
        opener = self.opener.return_value.open
        for response, expected in [(TimeoutError(), "failed"), (io.BytesIO(b"{}"), "failed"),
                                   (io.BytesIO(b'{"results":[]}'), "no_result")]:
            opener.side_effect = [response]
            run = self.start_online(lit)
            self.assertEqual(run["metrics"]["lookupStatus"], expected)
            self.assertEqual(run["status"], "error" if expected == "failed" else "ok")

    def test_scans_finish_all_batches_and_skip_blind_and_nested_projects(self):
        self.manuscripts(26)
        ident = self.create()
        run = self.rpc("run-now", id=ident)["run"]
        self.assertEqual(run["status"], "ok")
        self.assertEqual(run["metrics"]["manuscriptCount"], 26)
        self.assertTrue(run["metrics"]["coverage"]["complete"])
        nested = self.ws / "nested"
        (nested / ".sciauto").mkdir(parents=True)
        (nested / "copy.bib").write_bytes((self.ws / "refs.bib").read_bytes())
        self.rpc("update", id=ident, params={"onlineVerify":True})
        resolver = Mock()
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["refs.bib"]):
            run = auto.run_automation_now(self.lib, ident, citation_metadata_resolver=resolver)["run"]
        resolver.assert_not_called()
        self.assertEqual(run["status"], "attention")
        self.assertFalse(run["metrics"]["bibCoverage"]["complete"])

    def test_revoking_consent_mid_run_stops_further_queries(self):
        self.manuscripts()
        (self.ws/"refs.bib").write_text("@article{a,title={a},year={2026}}\n@article{b,title={b},year={2026}}",encoding="utf8")
        (self.ws/"文稿 00.tex").write_text(r"\cite{a,b}", encoding="utf8")
        ident = self.create(onlineVerify=True)
        for changes in (dict(onlineVerify=False), dict(onlineVerify=True, manuscriptPath="other.tex")):
            self.rpc("update", id=ident, params={"onlineVerify":True})
            calls = []
            def revoke(entry):
                calls.append(entry["key"])
                self.rpc("update", id=ident, params=changes)
            run = auto.run_automation_now(self.lib, ident, citation_metadata_resolver=revoke)["run"]
            self.assertEqual(calls, ["a"])
            self.assertEqual(run["status"], "cancelled")

    def test_consent_regranted_in_the_same_clock_tick_does_not_revive_a_run(self):
        self.manuscripts()
        with patch.object(auto.time, "time", return_value=int(time.time())):
            ident = self.create(onlineVerify=True)
            def revoke_and_regrant(_entry):
                self.rpc("update", id=ident, params={"onlineVerify": False})
                self.rpc("update", id=ident, params={"onlineVerify": True})
                return {"found": True, "title":"Synthetic Test", "year":2026, "doi":"10.0000/test"}
            run = auto.run_automation_now(self.lib, ident, citation_metadata_resolver=revoke_and_regrant)["run"]
        self.assertEqual(run["status"], "cancelled")
        self.assertFalse(run["artifactPath"])

    def test_literature_revision_checked_before_and_after_request(self):
        ident = self.create("literature_watch", query="first")
        def update_on_claim(_library, _rule, _run_id, status, *_args):
            if status == "running":
                self.rpc("update", id=ident, params={"query":"second"})
        fetch = Mock(return_value=[])
        with patch.object(auto, "_publish_run", update_on_claim):
            before = auto.run_automation_now(self.lib, ident, literature_fetcher=fetch)["run"]
        fetch.assert_not_called()
        self.assertEqual(before["status"], "cancelled")
        def replace(query):
            self.rpc("update", id=ident, params={"query":"third"})
            return []
        after = auto.run_automation_now(self.lib, ident, literature_fetcher=replace)["run"]
        self.assertEqual(after["status"], "cancelled")
        self.assertFalse(after["artifactPath"])

    def test_cannot_consult_registry_with_missing_blind_lock_table(self):
        self.manuscripts()
        ident = self.create(onlineVerify=True)
        ledger = self.ws / ".sciauto" / "provenance.sqlite3"
        ledger.touch(exist_ok=False)
        resolver = Mock(return_value=None)
        run = auto.run_automation_now(self.lib, ident, citation_metadata_resolver=resolver)["run"]
        resolver.assert_not_called()
        self.assertEqual(run["status"], "attention")
        self.assertEqual(ledger.stat().st_size, 0)
        for group in ("coverage", "bibCoverage"):
            self.assertFalse(run["metrics"][group]["complete"])
            self.assertIn("盲锁", run["metrics"][group]["unchecked"][0]["reason"])

    def test_final_lookup_cannot_publish_after_consent_is_revoked(self):
        self.manuscripts()
        ident = self.create(onlineVerify=True)
        def revoke(_entry):
            self.rpc("update", id=ident, params={"onlineVerify":False})
            return {"found":True,"title":"Synthetic Test","year":2026,"doi":"10.0000/test"}
        run = auto.run_automation_now(self.lib, ident, citation_metadata_resolver=revoke)["run"]
        self.assertEqual(run["status"],"cancelled")
        self.assertFalse(run["artifactPath"])
        self.assertFalse((self.ws / ".sciauto/automations/citation_metadata_cache.json").exists())

    def test_legacy_or_stale_clients_never_initiate_network_lookups(self):
        self.manuscripts()
        ident = self.create(onlineVerify=True)
        saved = self.rpc()["items"][0]["updatedAt"]
        legacy = self.rpc("run-now", id=ident)["run"]
        self.assertIs(legacy["metrics"]["onlineVerify"], False)
        self.assertIn("仅本地", legacy["summary"])
        latest = self.rpc()["items"][0]["updatedAt"]
        for params in (dict(expectedOnlineVerify=True, expectedUpdatedAt=saved),
                       dict(expectedOnlineVerify=False, expectedUpdatedAt=latest),
                       dict(expectedOnlineVerify=1, expectedUpdatedAt=latest)):
            with self.assertRaises(ValueError):
                self.rpc("run-now", id=ident, **params)
        with self.assertRaises(ValueError):
            self.rpc("update", id=ident, expectedUpdatedAt=saved, params={"onlineVerify":False})
        for action in ("toggle", "delete"):
            with self.assertRaises(ValueError):
                self.rpc(action, id=ident, expectedUpdatedAt=saved)
        self.assertEqual(len(self.rpc()["recentRuns"]), 1)
        lit = self.create("literature_watch", query="Synthetic")
        with self.assertRaises(ValueError):
            self.rpc("run-now", id=lit)
        self.opener.assert_not_called()

    def test_scheduled_permission_failure_still_backs_off_without_reading_files(self):
        ident = self.create()
        auto.force_next_run_at_for_test(self.lib, ident, 1)
        with patch.object(self.lib, "selected", side_effect=PermissionError()), patch.object(auto, "_execute_template") as execute:
            auto.tick_due_automations(self.lib)
            execute.assert_not_called()
        snap = self.rpc()
        self.assertEqual(snap["recentRuns"][0]["status"], "error")
        self.assertGreater(snap["items"][0]["nextRunAt"], time.time())

    def test_old_client_can_pause_but_not_rearm_online_rule_without_confirmed_revision(self):
        for template, params in (("literature_watch", {"query":"Synthetic"}),
                                 ("manuscript_citation_check",{"onlineVerify":True})):
            ident = self.create(template, **params)
            paused = self.rpc("toggle",id=ident,enabled=False)["automation"]
            for action in ("toggle","update"):
                with self.assertRaises(ValueError):
                    self.rpc(action,id=ident,enabled=True)
            resumed = self.rpc("toggle",id=ident,enabled=True,expectedUpdatedAt=paused["updatedAt"])
            self.assertTrue(resumed["automation"]["enabled"])

    def test_global_queries_exclude_unavailable_projects_and_read_receipt_requires_lease(self):
        ident = self.create()
        run = self.rpc("run-now",id=ident)["run"]
        with patch.object(self.lib, "projects", return_value=[]):
            for scope in ("",self.pid):
                snap = self.lib.automations_rpc(scope,"list",{})
                self.assertEqual([snap[key] for key in ("recentRuns","alerts","items")],[[],[],[]])
        with patch.object(self.lib, "selected", side_effect=PermissionError()), self.assertRaises(PermissionError):
            self.rpc("read-receipt",runId=run["id"])

    def test_receipt_is_bound_to_each_run_and_the_full_markdown(self):
        self.manuscripts()
        ident = self.create()
        with patch.object(auto.time, "time", return_value=int(time.time())):
            first, second = [self.rpc("run-now", id=ident)["run"] for _ in range(2)]
        self.assertEqual(first["startedAt"], second["startedAt"])
        self.assertNotEqual(first["artifactPath"], second["artifactPath"])
        path = self.ws / first["artifactPath"]
        raw = path.read_bytes()
        self.assertEqual(first["metrics"]["artifactSha256"], hashlib.sha256(raw).hexdigest())
        receipt = self.rpc("read-receipt", runId=first["id"])
        self.assertEqual(receipt["artifactStatus"], "verified")
        self.assertEqual(receipt["markdown"].encode("utf8"), raw)
        path.write_bytes((self.ws / second["artifactPath"]).read_bytes())
        changed = self.rpc("read-receipt", runId=first["id"])
        self.assertEqual((changed["artifactStatus"], changed["markdown"]), ("changed", ""))
        path.unlink()
        missing = self.rpc("read-receipt", runId=first["id"])
        self.assertEqual((missing["artifactStatus"], missing["markdown"]), ("missing", ""))
        self.assertEqual(self.rpc("read-receipt", runId=second["id"])["artifactStatus"], "verified")

    def test_receipt_checks_bytes_past_preview_and_refuses_hardlinks(self):
        ident = self.create("literature_watch", query="synthetic")
        run = auto.run_automation_now(self.lib, ident,
                                      literature_fetcher=lambda _: [{"title":"a" * (270 * 1024)}])["run"]
        path = self.ws / run["artifactPath"]
        preview = self.rpc("read-receipt", runId=run["id"])
        self.assertTrue(preview["markdownTruncated"])
        self.assertEqual(preview["artifactStatus"], "verified")
        link = self.ws / "alias.md"
        link.hardlink_to(path)
        blocked = self.rpc("read-receipt", runId=run["id"])
        self.assertEqual((blocked["artifactStatus"], blocked["markdown"]), ("changed", ""))
        link.unlink()
        path.write_bytes(path.read_bytes()[:-1] + b"!")
        changed = self.rpc("read-receipt", runId=run["id"])
        self.assertEqual((changed["artifactStatus"], changed["markdown"]), ("changed", ""))

    def test_legacy_receipt_is_unverified_and_only_allows_its_own_markdown(self):
        run = self.rpc("run-now", id=self.create())["run"]
        with closing(auto._connect_db(auto._db_path_for(self.lib))) as conn:
            conn.execute("UPDATE automation_runs SET metrics_json='{}' WHERE id=?", (run["id"],))
            conn.commit()
            legacy = self.rpc("read-receipt", runId=run["id"])
            self.assertEqual(legacy["artifactStatus"], "unverified")
            self.assertTrue(legacy["markdown"])
            (self.ws / "private.md").write_text("unrelated", encoding="utf8")
            conn.execute("UPDATE automation_runs SET artifact_path='private.md' WHERE id=?", (run["id"],))
            conn.commit()
            unsafe = self.rpc("read-receipt", runId=run["id"])
            self.assertEqual((unsafe["artifactStatus"], unsafe["markdown"]), ("changed", ""))
            conn.execute("UPDATE automation_runs SET artifact_path='' WHERE id=?", (run["id"],))
            conn.commit()
            self.assertEqual(self.rpc("read-receipt", runId=run["id"])["artifactStatus"], "none")

    def test_both_scans_reach_later_batches_and_report_unreadable_files(self):
        self.manuscripts(26)
        (self.ws / "文稿 24.tex").write_text(r"\cite{missing} TODO", encoding="utf8")
        (self.ws / "文稿 25.tex").write_bytes(b"\xff")
        for ident in (self.create(), self.create("custom_research_patrol", targetGlob="*.tex", forbidPattern="TODO")):
            run = self.rpc("run-now", id=ident)["run"]
            self.assertEqual(run["status"], "attention")
            metrics = run["metrics"]
            self.assertTrue(metrics.get("missingCitations") or metrics.get("issues"))
            cov = metrics["coverage"]
            self.assertEqual([cov[k] for k in ("candidateCount","checkedCount","uncheckedCount")], [26,25,1])
            self.assertFalse(cov["complete"])
            self.assertGreater(cov["batchCount"], 1)
            self.assertEqual(cov["unchecked"][0]["path"], "文稿 25.tex")
            receipt = self.rpc("read-receipt", runId=run["id"])["markdown"]
            self.assertIn("25/26", receipt)
            self.assertIn(cov["unchecked"][0]["reason"], receipt)
            self.assertNotIn("全部满足", receipt)

    def test_running_receipt_has_an_exact_scope_and_stop_is_cooperative(self):
        ident = self.create("literature_watch")
        other = self.lib.create("另一工程")["id"]
        seen = []
        def fetch(_):
            snap = self.rpc()
            run = snap["recentRuns"][0]
            seen.append(run)
            self.assertEqual((run["status"],run["finishedAt"],run["canStop"]), ("running",None,True))
            self.assertEqual(self.lib.automations_rpc(other, "list", {})["items"], [])
            self.assertEqual(self.lib.automations_rpc(other, "list", {})["recentRuns"], [])
            with self.assertRaises(PermissionError):
                self.lib.automations_rpc(other, "stop-run", {"runId":run["id"]})
            pools = process_monitor.snapshot_all_pools(self.lib)["pools"]
            self.assertTrue(any(r["id"]==run["id"] and r["project"]==self.pid for r in pools["turnsAndDags"]))
            self.assertEqual(self.rpc("stop-run", runId=run["id"])["run"]["status"], "stopping")
            return []
        done = auto.run_automation_now(self.lib, ident, literature_fetcher=fetch)["run"]
        self.assertEqual(done["status"], "cancelled", done)
        self.assertEqual(done["id"], seen[0]["id"])
        self.assertFalse(done["canStop"])
        self.assertEqual(self.rpc()["recentRuns"], [done])
        self.assertFalse(done["artifactPath"])

    def test_process_monitor_routes_running_automation_to_its_own_stop(self):
        ident = self.create("literature_watch")
        def fetch(_):
            rid = self.rpc()["recentRuns"][0]["id"]
            args = dict(action="stop", pool="turnsAndDags", itemId=rid, project=self.pid, chat="synthetic")
            response = self.lib.lab_resources(self.pid, "r16-process-monitor", args)
            self.assertEqual(response["requested"], rid)
            return []
        with patch.object(self.lib, "stop_goal") as goal, patch.object(self.lib, "stop_turn") as turn:
            run = auto.run_automation_now(self.lib, ident, literature_fetcher=fetch)["run"]
            self.assertEqual(run["status"], "cancelled", run)
            goal.assert_not_called()
            turn.assert_not_called()

    def test_large_binary_unreadable_directory_and_paged_receipt_have_exact_counts(self):
        with (self.ws / "measurements.tex").open("wb") as stream:
            stream.truncate(17 * 1024 * 1024)
        (self.ws / "good.tex").write_text("ok", encoding="utf8")
        for n in range(52):
            (self.ws / f"ref_{n}.bib").touch()
        ident = self.create()
        def blocked_tree(*args, skipped, **kwargs):
            skipped.extend(f"blocked_{n}" for n in range(53))
            skipped.extend(f"ref_{n}.bib" for n in range(52))
            yield "measurements.tex", False, 17 * 1024 * 1024
            yield "good.tex", False, 2
        with patch("workbench.member_io.walk", blocked_tree):
            run = self.rpc("run-now", id=ident)["run"]
        self.assertEqual(run["status"], "attention")
        stats = run["metrics"]
        self.assertEqual(stats["coverage"]["checkedCount"], 1)
        self.assertIn("16 MiB",stats["coverage"]["unchecked"][0]["reason"])
        self.assertEqual(len(stats["coverage"]["excludedDirectories"]), 50)
        self.assertEqual(stats["bibCoverage"]["uncheckedCount"], 52)
        self.assertEqual(stats["detailPage"]["nextOffset"], 50)
        page = self.rpc("read-receipt", runId=run["id"], offset=50)["run"]["metrics"]
        self.assertIsNone(page["detailPage"]["nextOffset"])
        self.assertEqual(len(page["bibCoverage"]["unchecked"]), 2)
        self.assertEqual(len(page["bibCoverage"]["excludedDirectories"]), 3)
        self.assertFalse(page["coverage"]["complete"])
        self.assertEqual(page["coverage"]["uncheckedCount"], 1)
        self.assertEqual(page["coverage"]["unchecked"], [])
        with self.assertRaises(ValueError):
            self.rpc("read-receipt", runId=run["id"], offset=-1)

    def test_citation_cache_refuses_unsafe_or_unbounded_inputs(self):
        cache = self.ws / ".sciauto/automations/citation_metadata_cache.json"
        cache.parent.mkdir(parents=True, exist_ok=True)
        with patch.object(auto, "_has_reparse_between", return_value=True), self.assertRaises(PermissionError):
            auto._citation_cache(self.ws, cache)
        cache.write_bytes(b'["invalid"]')
        self.assertEqual(auto._citation_cache(self.ws, cache), {})
        cache.write_bytes(b'{"key":1}')
        with patch.object(auto.automation_scan, "MAX_FILE_BYTES", 1):
            self.assertEqual(auto._citation_cache(self.ws, cache), {})
        (self.ws / "cache-alias").hardlink_to(cache)
        self.assertEqual(auto._citation_cache(self.ws, cache), {})

    def test_cache_never_supplies_results_offline_and_bad_json_is_ignored_online(self):
        self.manuscripts()
        ident = self.create(onlineVerify=True)
        cache = self.ws / ".sciauto/automations/citation_metadata_cache.json"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(b"bad")
        opener = self.opener.return_value.open
        opener.side_effect = [io.BytesIO(b'{"display_name":"Synthetic Test","publication_year":2026,"doi":"10.0000/test"}')]
        for _ in range(2):
            run = self.start_online(ident)
            self.assertEqual(run["metrics"]["citationTiers"]["external_verified"],["key"])
        self.assertEqual(opener.call_count,1)
        self.rpc("update",id=ident,params={"onlineVerify":False})
        local = self.rpc("run-now",id=ident)["run"]
        self.assertEqual(local["metrics"]["citationTiers"]["local_bib_only"],["key"])
        self.assertEqual(opener.call_count,1)

    def test_scheduled_errors_are_visible_and_cannot_starve_the_fifth_rule(self):
        ids = [self.create("custom_research_patrol") for _ in range(5)]
        for n, ident in enumerate(ids, 1):
            auto.force_next_run_at_for_test(self.lib, ident, n)
        def execute(lib, rule, *args, **kwargs):
            if rule["id"] != ids[-1]:
                raise OSError("private content must not enter a failure summary")
            return "ok","checked",{},""
        with patch.object(auto, "_execute_template", execute):
            auto.tick_due_automations(self.lib)
            auto.tick_due_automations(self.lib)
        snap = Library(self.root, []).automations_rpc(self.pid, "list", {})
        runs = {r["automationId"]:r for r in snap["recentRuns"]}
        self.assertEqual(len(runs), 5)
        self.assertEqual(runs[ids[-1]]["status"], "ok")
        self.assertEqual(runs[ids[-1]]["metrics"]["failureCount"], 0)
        self.assertNotIn("retryAt", runs[ids[-1]]["metrics"])
        self.assertEqual(len(snap["alerts"]), 4)
        for ident in ids[:-1]:
            run = runs[ident]
            self.assertEqual(run["status"], "error")
            self.assertNotIn("private content", run["summary"])
            self.assertEqual(run["metrics"]["failureCount"], 1)
            self.assertGreater(run["metrics"]["retryAt"], time.time())

    def test_crash_leaves_a_receipt_then_recovery_marks_it_interrupted(self):
        ident = self.create("literature_watch")
        with patch.object(auto, "_execute_template", side_effect=SystemExit()), self.assertRaises(SystemExit):
            auto.run_automation_now(self.lib, ident)
        reopened = Library(self.root, [])
        snap = reopened.automations_rpc(self.pid, "list", {})
        self.assertEqual(snap["recentRuns"][0]["status"], "interrupted")
        self.assertFalse(snap["recentRuns"][0]["canStop"])
        self.assertGreater(snap["items"][0]["nextRunAt"], time.time())
        self.assertEqual(reopened.automations_rpc(self.pid, "list", {})["recentRuns"], snap["recentRuns"])

    def test_scheduler_stop_cancels_active_run_before_next_rule(self):
        stop = threading.Event()
        for n in range(2):
            auto.force_next_run_at_for_test(self.lib, self.create(), n+1)
        def stop_during_run(*args, **kwargs):
            stop.set()
            return "ok", "incomplete", {}, ""
        with patch.object(auto, "_execute_template", stop_during_run):
            auto.tick_due_automations(self.lib, stop_event=stop)
        self.assertEqual([r["status"] for r in self.rpc()["recentRuns"]], ["cancelled"])

    def test_empty_query_does_not_send_the_rule_title_and_blocked_runs_back_off(self):
        ident = self.create("literature_watch")
        for attempt in (1,2):
            auto.force_next_run_at_for_test(self.lib, ident, attempt)
            auto.tick_due_automations(self.lib)
            run = self.rpc()["recentRuns"][0]
            self.assertEqual(run["status"], "error")
            self.assertEqual(run["metrics"]["lookupStatus"], "not_requested")
            self.assertEqual(run["metrics"]["failureCount"], attempt)
            self.assertAlmostEqual(run["metrics"]["retryAt"]-run["finishedAt"], attempt*60)
        self.opener.assert_not_called()

    def test_unavailable_pool_cannot_be_described_as_a_healthy_cluster(self):
        ident = self.create("cluster_experiment_watch")
        pools = dict(ok=False, pools=dict(turnsAndDags=[
            dict(project=self.pid, kind="automation"), dict(project="other", kind="turn")]))
        with patch.object(process_monitor, "snapshot_all_pools", return_value=pools):
            run = self.rpc("run-now",id=ident)["run"]
        self.assertEqual(run["status"], "attention")
        self.assertNotIn("平稳",run["summary"])
        self.assertIsNone(run["metrics"]["activeTurns"])
