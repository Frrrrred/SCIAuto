"""Failures during local state updates must leave the last good version intact."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sciauto import fs_atomic
from workbench import identity, hypothesis_tree, study_records, review_comparison
from workbench import autoresearch_runner, integrity_gates, release_gate, scientific_engines_pack


class StateIntegrity(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "data.json"
        self.ctx = SimpleNamespace(project_path=self.root, guard=lambda: None)

    def test_unavailable_replace_or_flush_never_truncates_saved_bytes(self):
        before = b"original\r\n"
        for writer, failure in ((identity.atomic_write_bytes, "replace"), (fs_atomic.atomic_write_bytes, "fsync")):
            self.path.write_bytes(before)
            with self.subTest(operation=failure), patch.object(os, failure, side_effect=PermissionError("busy")):
                with self.assertRaises(OSError):
                    writer(self.path, b"new", retry_perm=True)
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_same_live_lock_survives_a_large_working_set(self):
        first = fs_atomic.get_path_rlock(self.path)
        with first, patch.object(fs_atomic, "_norm_key", side_effect=str):
            for i in range(2100):
                fs_atomic.get_path_rlock(str(i))
        self.assertIs(first, fs_atomic.get_path_rlock(self.path))

    def test_thread_contention_honours_the_same_deadline_as_process_contention(self):
        def enter():
            with fs_atomic.cross_process_lock(self.path, timeout_sec=0.2):
                return True
        with ThreadPoolExecutor(max_workers=1) as pool:
            with fs_atomic.cross_process_lock(self.path):
                other = pool.submit(enter)
                with self.assertRaises(TimeoutError):
                    other.result(timeout=2)
                self.assertTrue(other.done(), "the lock waiter is still blocked after the deadline")
            self.assertTrue(pool.submit(enter).result(timeout=2))

    def test_concurrent_json_updates_have_no_lost_increments(self):
        def increment(_):
            return fs_atomic.locked_json_update(self.path, lambda d: {"count": d.get("count",0)+1})["count"]
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sorted(pool.map(increment, range(36))), list(range(1,37)))
        self.assertEqual(json.loads(self.path.read_bytes()), {"count":36})

    def test_competing_processes_keep_every_revision(self):
        import subprocess, sys
        script = """
import sys
from sciauto.fs_atomic import locked_json_update
for n in range(8):
    locked_json_update(sys.argv[1], lambda d: {**d, sys.argv[2] + str(n): n})
"""
        workers = [self.enterContext(subprocess.Popen(
            [sys.executable, "-B", "-c", script, str(self.path), prefix],
            cwd=Path(__file__).resolve().parents[2],
        )) for prefix in ("a","b","c")]
        for worker in workers:
            self.assertEqual(worker.wait(timeout=25), 0)
        self.assertEqual(json.loads(self.path.read_bytes()), {f"{p}{n}":n for p in "abc" for n in range(8)})

    def test_corrupt_json_and_duplicate_keys_are_never_replaced(self):
        for source in (b'{"a":', b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}', b'\xff', b'[]', b'false'):
            self.path.write_bytes(source)
            with self.subTest(source=source), self.assertRaises(ValueError):
                fs_atomic.locked_json_update(self.path, lambda _: {"new":1})
            self.assertEqual(source, self.path.read_bytes())

    def test_hypothesis_cascade_visits_shared_descendants_once_in_order(self):
        class Node(dict):
            reads = 0
            def get(self, key, *default):
                if key == "premises":
                    Node.reads += 1
                return super().get(key, *default)

        tree = hypothesis_tree.HypothesisThoughtTree(self.root)
        nodes = [Node(id=str(i), state="verified", premises=[str(i-1)] if i else []) for i in range(90)]
        nodes[2].update(premises=["0", "1"], state="falsified")
        data = {"nodes": nodes}
        with patch.object(tree, "_load", return_value=data), patch.object(tree, "_save"):
            out = tree.transition_node("0", new_state="falsified")
            self.assertEqual(out["cascadedNeedsRevisit"], [str(i) for i in range(1,90)])
            self.assertEqual(nodes[2]["state"], "falsified")
            self.assertEqual(len(data["history"]), 90)
            self.assertLessEqual(Node.reads, 2 * len(nodes))
            Node.reads = 0
            self.assertEqual(tree.snapshot()["dependents"]["0"], ["1","2"])
            self.assertLessEqual(Node.reads, 2 * len(nodes))

    def test_no_implicit_reset_of_saved_scientific_records(self):
        base = self.root / ".sciauto"
        tree = hypothesis_tree.HypothesisThoughtTree(self.root)
        record = {"path":"data", "sha":"a"*64}
        review_comparison.baseline(self.ctx, [record], "r")
        review_path = next((base / "review_baselines").glob("*.json"))
        for path, update in [
            (tree.store_path, lambda: tree.add_node(title="new")),
            (review_path, lambda: review_comparison.baseline(self.ctx, [record], "r")),
            (base / "studies" / "s.json", lambda: study_records.operate(
                self.ctx, {"action":"save", "study":{"id":"s"}, "expectedRevision":0})),
        ]:
            path.parent.mkdir(parents=True,exist_ok=True)
            for raw in (b'{"incomplete":', b'null', b'{"wrong":"shape"}'):
                with self.subTest(path=path.name, raw=raw):
                    path.write_bytes(raw)
                    with self.assertRaises(ValueError):
                        update()
                    self.assertEqual(path.read_bytes(), raw)


class TrialIntegrity(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.runner = autoresearch_runner.AutoresearchRunner(self.root)

    def test_trials_use_the_locked_direction_in_both_entry_points(self):
        ctx = SimpleNamespace(project_path=self.root)
        pack = scientific_engines_pack._h_autoresearch
        pack(ctx, dict(trial_id="base", metric_name="loss", role="baseline",
                       higher_is_better=False, stdout_text="loss=0.9"))
        row = pack(ctx, dict(trial_id="candidate", metric_name="loss", stdout_text="loss=0.7"))
        self.assertEqual((row["status"], row["higherIsBetter"]), ("kept", False))
        row = self.runner.evaluate_and_settle_trial(trial_id="trial", hypothesis="fixture",
                                                    metric_name="loss", metric_value=.6)
        self.assertEqual((row["status"], row["bestBefore"]), ("kept", .7))
        with self.assertRaises(ValueError):
            self.runner.record_trial(trial_id="wrong", role="proposed", metric_name="loss",
                                     higher_is_better=True, metric_value=2)
        self.assertEqual(self.runner._read_state()["best"]["loss"]["value"], .6)

    def test_invalid_metric_never_locks_a_baseline_or_supersedes_later_output(self):
        read = autoresearch_runner.extract_metric_value
        self.assertEqual(read('{"score": 0.1}\nscore=0.5', "score"), .5)
        for text in ("score=1e999", "score=3e", "score=23oops", '{"score":true}', "score=1\nscore=nan"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.runner.record_trial(trial_id="bad", metric_name="score", stdout_text=text)
        for value in (True, float("inf"), float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.runner.record_trial(trial_id="bad", metric_name="score", metric_value=value)
        self.assertFalse(self.runner.state_path.exists())
        self.assertFalse(self.runner.ledger_path.exists())

    def test_benchmark_labels_reach_audit_and_mismatches_never_update_the_best(self):
        ctx = SimpleNamespace(project_path=self.root)
        pack = scientific_engines_pack._h_autoresearch
        base = dict(trial_id="a", metric_name="f1", stdout_text="f1=.1", benchmark="holdout")
        pack(ctx, dict(base, role="baseline"))
        self.assertEqual(release_gate.audit_test_set_reuse(self.root)["trials"], ["a"])
        with self.assertRaises(ValueError):
            pack(ctx, dict(base, trial_id="b", benchmark="validation", stdout_text="f1=.8"))
        self.assertEqual(self.runner._read_state()["best"]["f1"]["value"], .1)

    def test_trial_log_corruption_blocks_readiness_and_keeps_valid_evidence(self):
        self.runner.ledger_path.write_bytes(b'{"trialId":"t","metricName":"test_loss"}\n{"cut":\n')
        audit = integrity_gates.audit_seven_failure_modes(workspace=self.root)
        self.assertIn("trial_log_invalid", [finding["mode"] for finding in audit["findings"]])
        opens = []
        original = Path.open
        def track(path, *args, **kwargs):
            if path == self.runner.ledger_path:
                opens.append(path)
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", track):
            out = release_gate.validate_manuscript_release_gate(self.root, manuscript_text="fixture")
        self.assertEqual(len(opens), 1)
        self.assertEqual(out["testSetReuse"]["trials"], ["t"])
        self.assertEqual(out["testSetReuse"]["invalidLines"], [2])
        self.assertEqual(out["readiness"], "not_ready")
        self.assertIn("trial_log_invalid", [v["code"] for v in out["violations"]])

    def test_broken_tail_cannot_absorb_another_record_or_advance_best_score(self):
        self.runner.record_trial(trial_id="a", metric_name="f1", metric_value=.5)
        previous = self.runner.state_path.read_bytes()
        broken = self.runner.ledger_path.read_bytes() + b'{"metric'
        self.runner.ledger_path.write_bytes(broken)
        with self.assertRaises(ValueError):
            self.runner.record_trial(trial_id="b", metric_name="f1", role="proposed", metric_value=.9)
        self.assertEqual(self.runner.state_path.read_bytes(), previous)
        self.assertEqual(self.runner.ledger_path.read_bytes(), broken)

    def test_concurrent_candidates_keep_the_best_value_and_all_log_rows(self):
        self.runner.record_trial(trial_id="base", metric_name="score", metric_value=0)
        def trial(i):
            runner = autoresearch_runner.AutoresearchRunner(self.root)
            runner.record_trial(trial_id=str(i), role="proposed", metric_name="score", metric_value=i)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(trial, range(1,9)))
        self.assertEqual(self.runner._read_state()["best"]["score"]["value"], 8)
        log = self.runner.ledger_path.read_bytes().splitlines()
        self.assertEqual(len({json.loads(row)["trialId"] for row in log}), 9)
        self.assertEqual((self.root / "CHANGELOG.md").read_text("utf8").count("| `score` |"), 9)

    def test_interruption_between_ledger_and_score_blocks_stale_comparisons(self):
        self.runner.record_trial(trial_id="base", metric_name="score", metric_value=1)
        before = self.runner.state_path.read_bytes()
        with patch.object(fs_atomic, "atomic_write_json", side_effect=OSError("disk unavailable")):
            with self.assertRaises(OSError):
                self.runner.record_trial(trial_id="a", role="proposed", metric_name="score", metric_value=3)
        self.assertEqual(self.runner.state_path.read_bytes(), before)
        log = self.runner.ledger_path.read_bytes()
        with self.assertRaises(ValueError):
            self.runner.record_trial(trial_id="b", role="proposed", metric_name="score", metric_value=2)
        self.assertEqual(self.runner.ledger_path.read_bytes(), log)
        self.assertEqual(release_gate.validate_manuscript_release_gate(self.root)["readiness"], "not_ready")
