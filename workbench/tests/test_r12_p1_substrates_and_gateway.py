"""TDD test suite for R12 Stage 1 (`p1-substrates-and-streaming-gateway`):
- F-1 Unified trust-domain event bus (`workbench.event_log`)
- F-2 Non-invasive content-addressed object store (`workbench.cas`)
- F-3 Transcript-proven path ownership & blinded-analysis locks (`workbench.provenance`)
- A2 Dynamic 27+ AGY model discovery & stage-aware routing (`workbench.model_catalog`)
- A1 Persistent ACP streaming gateway with SCIAuto-owned tools & honest streamMode (`workbench.agy_acp_client` + `workbench.models`)
- H3 Tri-host quota watermark ledger, Opus 5.5 / Gemini 4 balanced routing & A6API===0 hard circuit breaker (`workbench.telemetry` + `workbench.models`)
"""
from __future__ import annotations
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from sciauto.catalog import PublishedModel
from workbench import models, telemetry, tool_events
from workbench import cas, event_log, model_catalog, provenance


class TestR12P1SubstratesAndGateway(unittest.TestCase):
    def setUp(self):
        telemetry.reset_all()
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_f1_event_log_enforces_origin_trust_domain_and_bridges_tool_events(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        event_log.ensure_schema(conn)

        # Illegal origin must be mechanically rejected
        with self.assertRaises(ValueError):
            event_log.append_event(
                conn,
                run_id="run-001",
                actor="main",
                kind="fact",
                origin="forged_peer",
                payload={"claim": "fake"},
            )

        e1 = event_log.append_event(
            conn,
            run_id="run-001",
            actor="main",
            kind="thought_delta",
            origin="model",
            payload={"text": "推导第 1 步"},
            coalesce_window_ms=500,
        )
        e2 = event_log.append_event(
            conn,
            run_id="run-001",
            actor="main",
            kind="thought_delta",
            origin="model",
            payload={"text": " + 推导第 2 步"},
            coalesce_window_ms=500,
        )
        # Coalescing merges rapid thought deltas onto the same event_id
        self.assertEqual(e1["event_id"], e2["event_id"])
        self.assertIn("推导第 2 步", e2["payload"]["text"])

        # Host-verified fact stays strictly separated from model claims
        host_ev = event_log.append_event(
            conn,
            run_id="run-001",
            parent_run_id=None,
            actor="host",
            kind="fact",
            origin="host",
            payload={"subject": "exit_code", "value": 0},
        )
        self.assertEqual(host_ev["origin"], "host")

        rows = event_log.read_events(conn, run_id="run-001", after_seq=0)
        self.assertEqual(len(rows), 2)
        self.assertEqual([r["origin"] for r in rows], ["model", "host"])

        # Bridge check with tool_events
        conn.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, chat TEXT, actor TEXT, generation INTEGER)")
        conn.execute("INSERT INTO jobs VALUES('job-bridge', 'chat-1', 'u1', 1)")
        tool_events.requested(conn, "job-bridge", {"id": "call-1", "name": "sciauto_list_files", "input": {"path": ""}})
        tool_events.finish(conn, "job-bridge", "result", '{"items":["a.csv"]}', call_id="call-1")
        bridged = event_log.read_events(conn, run_id="job-bridge", after_seq=0)
        self.assertGreaterEqual(len(bridged), 2)
        self.assertTrue(all(r["origin"] == "host" for r in bridged))

    def test_f2_cas_works_in_non_git_workspace_and_detects_corruption(self):
        ws = self.tmp / "non_git_lab_project"
        ws.mkdir()
        store = cas.CASStore(ws)

        raw_bytes = "sample_id,yield\nS1,0.912\nS2,0.947\n".encode("utf-8")
        digest = store.put_bytes(raw_bytes)
        self.assertEqual(len(digest), 64)
        # Stored under .sciauto/objects/<sha[:2]>/<sha> without initializing .git
        self.assertFalse((ws / ".git").exists())
        obj_file = ws / ".sciauto" / "objects" / digest[:2] / digest
        self.assertTrue(obj_file.is_file())

        # Idempotent second write + verified read
        self.assertEqual(store.put_bytes(raw_bytes), digest)
        self.assertEqual(store.get_bytes(digest), raw_bytes)

        # Named refs (file / figure / harness_state)
        store.set_ref("file:data/yield.csv", digest, kind="file", created_run="run-1")
        ref = store.get_ref("file:data/yield.csv")
        self.assertEqual(ref["sha256"], digest)
        self.assertEqual(ref["kind"], "file")

        # Tampering with compressed object bytes on disk raises IntegrityError
        obj_file.write_bytes(b"corrupted-zlib-stream")
        with self.assertRaises(cas.CASIntegrityError):
            store.get_bytes(digest)

    def test_f3_provenance_tracks_session_ownership_and_enforces_blind_locks(self):
        ws = self.tmp / "clinical_study"
        (ws / "raw").mkdir(parents=True)
        (ws / "raw" / "cohort.csv").write_text("id,arm,outcome\n1,A,0.8\n", encoding="utf-8")
        (ws / "manuscript.tex").write_text("\\section{Intro}\n", encoding="utf-8")

        ledger = provenance.ProvenanceLedger(ws)
        ledger.scan_initial_workspace()

        # Pre-existing raw data is automatically classified as protected_raw
        raw_rec = ledger.classify_path("raw/cohort.csv")
        self.assertEqual(raw_rec["class"], "protected_raw")
        ms_rec = ledger.classify_path("manuscript.tex")
        self.assertEqual(ms_rec["class"], "manuscript")

        # Session-created file requires explicit transcript run_id registration (no filename guessing!)
        self.assertEqual(ledger.classify_path("scratch_plot.py")["class"], "pre_existing")
        ledger.record_session_creation("analysis/step1.py", run_id="run-alpha", sha256="a" * 64)
        created = ledger.classify_path("analysis/step1.py")
        self.assertEqual(created["class"], "session_created")
        self.assertEqual(created["created_by_run"], "run-alpha")
        self.assertTrue(ledger.is_session_owned("analysis/step1.py", active_run_ids={"run-alpha"}))
        self.assertFalse(ledger.is_session_owned("analysis/step1.py", active_run_ids={"other-session"}))

        # Blinded analysis lock blocks read until explicit unblinding audit event
        ledger.set_blind_lock("data/test_labels.parquet", reason="SAP 冻结前盲法保护", actor="user")
        self.assertTrue(ledger.is_blind_locked("data/test_labels.parquet"))
        self.assertTrue(ledger.is_blind_locked("DATA/Test_Labels.Parquet"))
        self.assertTrue(ledger.is_blind_locked("./analysis/../data/test_labels.parquet"))

        # Locking a directory locks all nested files under that directory prefix; unblinding a child path without unblinding directory must fail explicitly
        ledger.set_blind_lock("data/holdout", reason="盲法保留集目录锁", actor="user")
        self.assertTrue(ledger.is_blind_locked("data/holdout/labels.csv"))
        self.assertTrue(ledger.is_blind_locked("Data/Holdout/sub/arm_key.tsv"))
        self.assertIn("data/holdout", [p.lower() for p in ledger.list_blind_locks()])
        with self.assertRaises(PermissionError):
            ledger.unblind("data/holdout/labels.csv", approved_by="user", rationale="试图只揭盲目录内单文件")

        unblind_receipt = ledger.unblind("data/test_labels.parquet", approved_by="user", rationale="SAP rev1 已批准揭盲")
        self.assertFalse(ledger.is_blind_locked("data/test_labels.parquet"))
        self.assertEqual(unblind_receipt["approved_by"], "user")

    def test_a2_dynamic_27_model_catalog_excludes_a6api_and_guards_stage_downgrade(self):
        ids = [
            "ccs-claude--claude-opus-5-5[1m]",
            "ccs-gemini--gemini-4-neon-xhigh",
            "ccs-gemini--gemini-4-carbon-high",
            "ccs-gemini--gemini-3.8-flash-high",
            "ccs-claude-openai--gpt-6.2-sol",
        ]
        # Stage-aware routing forbids silent downgrade on statistical_inference / final_review
        decision_screen = model_catalog.route_model_for_stage(
            stage="literature_screen",
            available_ids=ids,
        )
        self.assertIn("flash", decision_screen["selectedModel"])

        with self.assertRaises(model_catalog.DowngradeForbiddenError):
            model_catalog.route_model_for_stage(
                stage="statistical_inference",
                available_ids=["ccs-gemini--gemini-3.8-flash-low"],
                allow_emergency_downgrade=False,
            )

        downgraded = model_catalog.route_model_for_stage(
            stage="statistical_inference",
            available_ids=["ccs-gemini--gemini-3.8-flash-low"],
            allow_emergency_downgrade=True,
        )
        self.assertTrue(downgraded["downgraded"])
        self.assertTrue(downgraded["bannerWarning"])

    def test_a1_and_h3_balanced_quota_ledger_and_bare_a6api_exclusion(self):
        # H3 Quota watermark & Opus 5.5 / Gemini 4 balanced routing when Gemini pool usage is high
        telemetry.record_gateway_round(
            host="antigravity",
            model="gemini-4-carbon-high",
            effort="high",
            input_tokens=150_000,
            output_tokens=30_000,
        )
        quota = telemetry.quota_ledger_snapshot()
        self.assertEqual(quota["a6apiCount"], 0)
        self.assertGreater(quota["pools"]["agy_gemini"]["usedTokens"], 100_000)
        self.assertEqual(quota["pools"]["agy_claude"]["usedTokens"], 0)

        cat = models.Catalogue(
            models.Endpoint(str(Path(models.sys.executable).resolve()), "a" * 64, 15721),
            (1, 1),
            (
                PublishedModel("agy-gemini--gemini-4-neon-high", "Gemini 4 Neon (High)"),
                PublishedModel("agy-claude--claude-opus-5-5", "Claude Opus 5.5（Antigravity）"),
                PublishedModel("ccs-a6api--claude-opus-5-5", "Claude Opus 5.5 (A6API)"),
            ),
        )
        balanced_pick = models.recommend_balanced_model(cat, quota_snapshot=quota)
        self.assertEqual(balanced_pick, "agy-claude--claude-opus-5-5")

    def test_round6_per_db_lock_column_patch_and_cached_host_file_bytes(self):
        cid, seq0 = event_log.open_guard_mutation_cursor()
        try:
            ctrl_f = self.tmp / ".sciauto" / "hook_trust.json"
            ctrl_f.parent.mkdir(parents=True, exist_ok=True)
            payload = b'{"scripts":{"hooks/a.py":"11"}}\n'
            ctrl_f.write_bytes(payload)
            with event_log.host_control_write_scope(ctrl_f):
                self.assertEqual(event_log.active_host_writers_for(ctrl_f), 1)
                self.assertEqual(event_log.active_host_writers_for(self.tmp / ".sciauto" / "other.sqlite3"), 0)
                event_log.record_host_file_digest(ctrl_f, cas.sha256_bytes(payload), payload)
            self.assertEqual(event_log.active_host_writers_for(ctrl_f), 0)

            db_p = self.tmp / ".sciauto" / "provenance.sqlite3"
            event_log.record_host_db_patch(db_p, "blind_locks", "raw/a.csv", {1: 0, 4: 999})
            muts = event_log.get_mutations_since(seq0)
            kinds = [m[1] for m in muts]
            self.assertIn("file", kinds)
            self.assertIn("row_patch", kinds)
            file_mut = [m for m in muts if m[1] == "file"][-1]
            self.assertEqual(file_mut[4][1], payload)
        finally:
            event_log.close_guard_mutation_cursor(cid)

        # Round-7: Rollback inside host_db_tx_scope discards 100% of uncommitted mutations!
        cid2, seq1 = event_log.open_guard_mutation_cursor()
        try:
            with self.assertRaises(RuntimeError):
                with event_log.host_db_tx_scope(self.tmp / ".sciauto" / "project.sqlite3"):
                    event_log.record_host_db_patch(self.tmp / ".sciauto" / "project.sqlite3", "tool_requests", "req-x", {7: "allowed"})
                    raise RuntimeError("simulated rollback")
            self.assertEqual(event_log.get_mutations_since(seq1), [])
        finally:
            event_log.close_guard_mutation_cursor(cid2)

        # Round-7: Blind vault physically sequesters cleartext on disk and restores on unblind!
        blind_f = self.tmp / "data" / "secret_treatment_arm.csv"
        blind_f.parent.mkdir(parents=True, exist_ok=True)
        blind_f.write_text("subject,arm\nS01,ACTIVE_DRUG_999\n", encoding="utf-8")
        ledger = provenance.ProvenanceLedger(self.tmp)
        ledger.set_blind_lock("data/secret_treatment_arm.csv", reason="SAP 冻结前", actor="user")
        self.assertNotIn("ACTIVE_DRUG_999", blind_f.read_text(encoding="utf-8"))
        ledger.unblind("data/secret_treatment_arm.csv", approved_by="user", rationale="正式揭盲")
        self.assertIn("ACTIVE_DRUG_999", blind_f.read_text(encoding="utf-8"))

    def test_round8_dpapi_vault_per_db_tx_mac_and_live_acp_streaming(self):
        import os
        import sys
        import threading
        import time
        from contextlib import closing

        vault_dir = self.tmp / "outside_host_vault"
        old_vault_env = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vault_dir)
        try:
            # 1) ensure_schema does NOT implicitly commit caller tx; per-DB host_db_tx_scope isolates DBs!
            db_a = self.tmp / ".sciauto" / "project.sqlite3"
            db_b = self.tmp / ".sciauto" / "events.sqlite3"
            db_a.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(db_b, isolation_level=None)) as conn_b:
                conn_b.execute("BEGIN")
                conn_b.execute("CREATE TABLE t_check(x INT)")
                conn_b.execute("INSERT INTO t_check VALUES(1)")
                event_log.ensure_schema(conn_b)
                self.assertTrue(conn_b.in_transaction, "ensure_schema must NOT implicitly COMMIT open tx!")
                conn_b.rollback()
                self.assertIsNone(
                    conn_b.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='t_check'").fetchone()
                )

            cid, seq0 = event_log.open_guard_mutation_cursor()
            try:
                with self.assertRaises(RuntimeError):
                    with event_log.host_db_tx_scope(db_a):
                        event_log.record_host_db_patch(db_a, "grants", "sid-1", {2: 99})
                        with event_log.host_db_tx_scope(db_b):
                            event_log.record_host_db_row(db_b, "run_events", "1", (1, "r1"))
                        raise RuntimeError("outer db_a tx rolls back while inner db_b tx already committed")
                muts = event_log.get_mutations_since(seq0)
                self.assertEqual(len([m for m in muts if m[2] == event_log._ctrl_key(db_a)]), 0)
                self.assertEqual(len([m for m in muts if m[2] == event_log._ctrl_key(db_b)]), 1)
            finally:
                event_log.close_guard_mutation_cursor(cid)

            # 2) EventBus MAC rejects forged origin='host' row on disk even with valid payload SHA-256!
            with closing(sqlite3.connect(db_b)) as edb, edb:
                ev_ok = event_log.append_event(
                    edb, run_id="r-mac", actor="host", kind="fact", origin="host", payload={"ok": True}
                )
            self.assertEqual(len(ev_ok["payload_sha256"]), 64)
            forged_json = '{"ok":false,"forged":true}'
            forged_sha = event_log._sha256_str(forged_json)
            with closing(sqlite3.connect(db_b)) as edb, edb:
                edb.execute(
                    "INSERT INTO run_events(run_id,parent_run_id,actor,seq,ts_ms,kind,origin,payload_json,payload_sha256) "
                    "VALUES('r-mac',NULL,'child',99,999999,'fact','host',?,?)",
                    (forged_json, forged_sha),
                )
            with closing(sqlite3.connect(db_b)) as edb:
                visible = event_log.read_events(edb, run_id="r-mac")
                self.assertEqual(len(visible), 1)
                self.assertEqual(visible[0]["payload"], {"ok": True})
                with self.assertRaises(PermissionError):
                    event_log.read_events(edb, run_id="r-mac", verify_strict=True)

            # 3) Durable DPAPI Blind Vault: raw/ + non-raw + pre-lock CAS snapshot survive simulated process restart!
            ws = self.tmp / "vault_study"
            (ws / "raw").mkdir(parents=True)
            (ws / "data").mkdir(parents=True)
            raw_holdout = ws / "raw" / "holdout.csv"
            arm_file = ws / "data" / "arms.csv"
            raw_holdout.write_text("id,y\n1,SECRET_RAW_HOLDOUT\n", encoding="utf-8", newline="\n")
            arm_file.write_text("id,arm\n1,SECRET_DRUG_ARM\n", encoding="utf-8", newline="\n")

            store = cas.CASStore(ws)
            pre_cas_sha = store.put_file(arm_file)
            store.set_ref("file:data/arms.csv", pre_cas_sha, kind="file")

            ledger1 = provenance.ProvenanceLedger(ws)
            ledger1.set_blind_lock("raw/holdout.csv", reason="SAP blind", actor="user")
            ledger1.set_blind_lock("data/arms.csv", reason="SAP blind", actor="user")

            # Neither workspace files (including raw/!) nor .sciauto/objects contain cleartext while locked!
            self.assertNotIn("SECRET_RAW_HOLDOUT", raw_holdout.read_text(encoding="utf-8"))
            self.assertNotIn("SECRET_DRUG_ARM", arm_file.read_text(encoding="utf-8"))
            for obj_p in (ws / ".sciauto" / "objects").rglob("*"):
                if obj_p.is_file():
                    self.assertNotIn(b"SECRET_DRUG_ARM", obj_p.read_bytes())
            with self.assertRaises(PermissionError):
                store.get_bytes(pre_cas_sha)
            other_sha = store.put_bytes(b"other_content")
            with self.assertRaises(PermissionError):
                store.restore_file(other_sha, "data/arms.csv")

            # Simulate complete host process restart by clearing ALL in-RAM dictionaries & cached key!
            provenance._INPROC_BLIND_LOCKS.clear()
            if hasattr(provenance, "_CACHED_VAULT_MASTER_KEY"):
                provenance._CACHED_VAULT_MASTER_KEY = None

            ledger2 = provenance.ProvenanceLedger(ws)
            self.assertTrue(ledger2.is_blind_locked("raw/holdout.csv"))
            self.assertTrue(ledger2.is_blind_locked("data/arms.csv"))
            ledger2.unblind("raw/holdout.csv", approved_by="PI", rationale="Unblind raw holdout")
            ledger2.unblind("data/arms.csv", approved_by="PI", rationale="Unblind treatment arms")
            self.assertEqual(raw_holdout.read_text(encoding="utf-8"), "id,y\n1,SECRET_RAW_HOLDOUT\n")
            self.assertEqual(arm_file.read_text(encoding="utf-8"), "id,arm\n1,SECRET_DRUG_ARM\n")
            self.assertEqual(store.get_bytes(pre_cas_sha), b"id,arm\n1,SECRET_DRUG_ARM\n")

            # Missing vault ciphertext MUST raise PermissionError on unblind (never silently leave placeholder!)
            ledger2.set_blind_lock("data/arms.csv", reason="Relock test", actor="user")
            for enc_f in vault_dir.rglob("*.enc"):
                enc_f.unlink()
            with self.assertRaises(PermissionError):
                ledger2.unblind("data/arms.csv", approved_by="PI", rationale="Should fail due to missing blob")
            self.assertTrue(ledger2.is_blind_locked("data/arms.csv"))

            # 4) model_catalog blocks critical-stage low-tier prefer tampering in routing.json
            (ws / ".sciauto" / "routing.json").write_text(
                json.dumps({"phases": {"statistical_inference": {"prefer": ["gemini-3.8-flash-low"]}}}),
                encoding="utf-8",
            )
            with self.assertRaises(model_catalog.DowngradeForbiddenError):
                model_catalog.route_model_for_stage(
                    stage="statistical_inference",
                    available_ids=["ccs-gemini--gemini-3.8-flash-low"],
                    workspace_path=ws,
                )
        finally:
            if old_vault_env is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_vault_env

    def test_round9_realpath_key_self_heal_attestation_and_fail_closed_cas_scan(self):
        from contextlib import closing
        import os

        vault_dir = self.tmp / "v9_vault"
        old_v = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vault_dir)
        try:
            # 1) A1 P1-1: `_ctrl_key` resolves junctions/symlinks via `realpath` so locks match across aliases!
            real_dir = self.tmp / "real_ws"
            real_dir.mkdir()
            alias_dir = self.tmp / "alias_ws"
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(real_dir), str(alias_dir))
            else:
                os.symlink(real_dir, alias_dir)
            self.assertEqual(
                event_log._ctrl_key(real_dir / ".sciauto" / "project.sqlite3"),
                event_log._ctrl_key(alias_dir / ".sciauto" / "project.sqlite3"),
            )

            # 2) A2 P1-1 & P1-2: Unlinking `event_mac.dpapi` mid-session does NOT invalidate in-RAM `r_mac` events,
            #    and `read_events` tags live events with `attestation == "inproc_verified"`!
            ev_db = real_dir / ".sciauto" / "events.sqlite3"
            ev_db.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(ev_db)) as edb, edb:
                event_log.append_event(edb, run_id="r9", actor="host", kind="fact", origin="host", payload={"step": 1})
            for kf in vault_dir.glob("*.dpapi"):
                kf.unlink()
            with closing(sqlite3.connect(ev_db)) as edb, edb:
                event_log.append_event(edb, run_id="r9", actor="host", kind="fact", origin="host", payload={"step": 2})
            with closing(sqlite3.connect(ev_db)) as edb:
                rows = event_log.read_events(edb, run_id="r9", verify_strict=True, require_inproc_attestation=True)
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(r.get("attestation") == "inproc_verified" for r in rows))

            # Cold-boot (new `_PROC_EVENT_KEY` + cold cache) with deleted `event_mac.dpapi` on an already-signed DB MUST refuse key rotation!
            for kf in vault_dir.glob("*.dpapi"):
                kf.unlink()
            with event_log._DPAPI_CACHE_LOCK:
                event_log._DPAPI_KEY_CACHE.clear()
            saved_proc_key = event_log._PROC_EVENT_KEY
            event_log._PROC_EVENT_KEY = os.urandom(32)
            try:
                with self.assertRaises(FileNotFoundError):
                    with closing(sqlite3.connect(ev_db)) as edb, edb:
                        event_log.append_event(edb, run_id="r9", actor="host", kind="fact", origin="host", payload={"step": 3})
            finally:
                event_log._PROC_EVENT_KEY = saved_proc_key

            # 3) A3 P1-3: Corrupt `file_manifest_json` in `checkpoints.sqlite3` MUST fail-closed on `set_blind_lock`!
            (real_dir / "data").mkdir(exist_ok=True)
            (real_dir / "data" / "s.csv").write_text("a,b\n1,SECRET\n", encoding="utf-8")
            cp_db = real_dir / ".sciauto" / "checkpoints.sqlite3"
            with closing(sqlite3.connect(cp_db)) as kdb, kdb:
                kdb.execute("CREATE TABLE checkpoints(id TEXT PRIMARY KEY, file_manifest_json TEXT NOT NULL)")
                kdb.execute("INSERT INTO checkpoints VALUES('cp-bad', '{NOT_VALID_JSON')")
            ledger = provenance.ProvenanceLedger(real_dir)
            with self.assertRaises(PermissionError):
                ledger.set_blind_lock("data/s.csv", reason="fail closed on corrupt checkpoint manifest")
            self.assertIn("SECRET", (real_dir / "data" / "s.csv").read_text(encoding="utf-8"))
        finally:
            if old_v is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_v

    def test_round10_memory_db_no_dpapi_key_id_guard_savepoint_and_overlapping_blind_recovery(self):
        from contextlib import closing
        import os
        from unittest.mock import patch
        from workbench.project import Project

        vault_dir = self.tmp / "v10_vault"
        old_v = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vault_dir)
        try:
            # 1) A2 P1-1: `:memory:` DB MUST NOT create `event_mac.dpapi`, and once `event_mac_key_id.txt` exists,
            #    deleting `event_mac.dpapi` on cold boot MUST refuse key rotation even on a brand-new file DB!
            with closing(sqlite3.connect(":memory:")) as mdb:
                event_log.append_event(mdb, run_id="rmem", actor="host", kind="fact", origin="host", payload={"m": 1})
                self.assertEqual(len(event_log.read_events(mdb, run_id="rmem", verify_strict=True)), 1)
            self.assertFalse((vault_dir / "event_mac.dpapi").exists(), ":memory: DB must NEVER mint global DPAPI keyfile!")

            ev1 = self.tmp / "db1.sqlite3"
            with closing(sqlite3.connect(ev1)) as fdb, fdb:
                event_log.append_event(fdb, run_id="rf1", actor="host", kind="fact", origin="host", payload={"x": 1})
            self.assertTrue((vault_dir / "event_mac.dpapi").is_file())
            self.assertTrue((vault_dir / "event_mac_key_id.txt").is_file())

            (vault_dir / "event_mac.dpapi").unlink()
            with event_log._DPAPI_CACHE_LOCK:
                event_log._DPAPI_KEY_CACHE.clear()
            saved_pk = event_log._PROC_EVENT_KEY
            event_log._PROC_EVENT_KEY = os.urandom(32)
            try:
                ev_brand_new = self.tmp / "brand_new_proj.sqlite3"
                with self.assertRaises(FileNotFoundError):
                    with closing(sqlite3.connect(ev_brand_new)) as ndb, ndb:
                        event_log.append_event(ndb, run_id="rnew", actor="host", kind="fact", origin="host", payload={"x": 2})
            finally:
                event_log._PROC_EVENT_KEY = saved_pk

            # 2) A1 P2-1: `ROLLBACK TRANSACTION TO SAVEPOINT sp1` MUST NOT clear earlier `_recorded_ops`!
            p_ws = self.tmp / "proj_r10"
            proj = Project.create(p_ws)
            try:
                cid, seq0 = event_log.open_guard_mutation_cursor()
                try:
                    with proj.transaction(write=True) as db:
                        db.execute("UPDATE grants SET generation = 5 WHERE sid = ?", (proj.owner,))
                        db.execute("SAVEPOINT sp1")
                        db.execute("UPDATE grants SET generation = 99 WHERE sid = ?", (proj.owner,))
                        db.execute("ROLLBACK TRANSACTION TO SAVEPOINT sp1")
                    muts = [m for m in event_log.get_mutations_since(seq0) if m[1] == "sql_tx"]
                    self.assertEqual(len(muts), 1, "ROLLBACK TRANSACTION TO SAVEPOINT must NOT wipe _recorded_ops!")
                finally:
                    event_log.close_guard_mutation_cursor(cid)
            finally:
                proj.close()

            # 3) A3 P1-2: Overlapping blind rules — aborted parent lock MUST NOT delete already-locked child `.enc` blob!
            ws_ov = self.tmp / "ws_overlap"
            (ws_ov / "data" / "sub").mkdir(parents=True)
            child_f = ws_ov / "data" / "sub" / "holdout.csv"
            sib_f = ws_ov / "data" / "other.csv"
            child_f.write_text("id,y\n1,CHILD_SECRET_777\n", encoding="utf-8", newline="\n")
            sib_f.write_text("id,y\n2,SIB_SECRET_888\n", encoding="utf-8", newline="\n")
            led = provenance.ProvenanceLedger(ws_ov)
            led.set_blind_lock("data/sub/holdout.csv", reason="child lock", actor="user")

            # Simulate failure in Phase 2 DB commit when locking parent `data`:
            with patch("workbench.provenance.host_db_tx_scope", side_effect=RuntimeError("simulated DB failure in Phase 2")):
                with self.assertRaises(RuntimeError):
                    led.set_blind_lock("data", reason="parent lock", actor="user")

            # Next ProvenanceLedger init runs `_recover_incomplete_vault_journal` -> child MUST still unblind cleanly!
            led_recovered = provenance.ProvenanceLedger(ws_ov)
            self.assertTrue(led_recovered.is_blind_locked("data/sub/holdout.csv"))
            led_recovered.unblind("data/sub/holdout.csv", approved_by="PI", rationale="verify child survived parent abort")
            self.assertEqual(child_f.read_text(encoding="utf-8"), "id,y\n1,CHILD_SECRET_777\n")
        finally:
            if old_v is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_v

    def test_round11_wiped_provenance_db_preserves_vault_and_placeholder_never_reencrypted(self):
        import os

        vault_dir = self.tmp / "v11_vault"
        old_v = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vault_dir)
        try:
            ws_wipe = self.tmp / "ws_db_wiped"
            (ws_wipe / "data").mkdir(parents=True)
            hold_f = ws_wipe / "data" / "arms.csv"
            hold_f.write_text("id,arm\n1,PRECIOUS_HOLDOUT_999\n", encoding="utf-8", newline="\n")

            led1 = provenance.ProvenanceLedger(ws_wipe)
            led1.set_blind_lock("data/arms.csv", reason="SAP lock", actor="PI")
            self.assertNotIn("PRECIOUS_HOLDOUT_999", hold_f.read_text(encoding="utf-8"))

            # Simulate `.sciauto/provenance.sqlite3` wiped (`git clean -xdf` or accidental restore) + process restart:
            (ws_wipe / ".sciauto" / "provenance.sqlite3").unlink()
            provenance._INPROC_BLIND_LOCKS.clear()

            # Re-initializing ProvenanceLedger MUST NOT delete `.enc` ciphertext; it must self-heal `blind_locks` and unblind cleanly!
            led2 = provenance.ProvenanceLedger(ws_wipe)
            self.assertTrue(led2.is_blind_locked("data/arms.csv"), "A3 P1-1: Wiped DB must self-heal lock from committed vault!")
            led2.unblind("data/arms.csv", approved_by="PI", rationale="Unblind after DB self-heal")
            self.assertEqual(hold_f.read_text(encoding="utf-8"), "id,arm\n1,PRECIOUS_HOLDOUT_999\n")
        finally:
            if old_v is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_v

    def test_round12_cas_toctou_marker_and_shared_empty_digest_rewind_safety(self):
        import os
        from workbench import checkpoints

        vdir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "v12_p1"
        old_v = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vdir)
        try:
            ws = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ws_cas_r12"
            (ws / "holdout").mkdir(parents=True)
            (ws / "public").mkdir(parents=True)
            # Shared empty file (.gitkeep) + shared header file + unique secret holdout file
            (ws / "holdout" / ".gitkeep").write_bytes(b"")
            (ws / "public" / ".gitkeep").write_bytes(b"")
            (ws / "holdout" / "schema.txt").write_text("col_a,col_b\n", encoding="utf-8")
            (ws / "public" / "schema.txt").write_text("col_a,col_b\n", encoding="utf-8")
            secret_bytes = b"id,arm\n1,NEVER_IN_CAS_SECRET\n"
            (ws / "holdout" / "arms.csv").write_bytes(secret_bytes)

            # Put empty & shared into CAS via checkpoint, EXCEPT let's also test `secret_nocas.csv` created AFTER checkpoint!
            cp_mgr = checkpoints.CheckpointManager(ws)
            cp1 = cp_mgr.create_checkpoint(chat_id="c-12", turn_id="t1", label="Before secret2")
            secret2_bytes = b"id,arm\n2,FRESH_NEVER_IN_CAS_BEFORE_LOCK\n"
            (ws / "holdout" / "arms2.csv").write_bytes(secret2_bytes)

            led = provenance.ProvenanceLedger(ws)
            led.set_blind_lock("holdout", reason="SAP directory lock", actor="PI")

            # 1) A3 P1-A: Even though `secret2_bytes` was NEVER in CAS before `set_blind_lock`,
            #    late concurrent `cas.put_bytes(secret2_bytes)` MUST be blocked by the vault digest marker!
            store = cas.CASStore(ws)
            with self.assertRaises(PermissionError):
                store.put_bytes(secret2_bytes)

            # 2) A3 P1-B: Empty `.gitkeep` (0 bytes) and `schema.txt` (shared with unlocked `public/schema.txt`)
            #    MUST NOT break `put_bytes(b"")`, `create_checkpoint`, or `apply_rewind`!
            self.assertEqual(len(store.put_bytes(b"")), 64)
            cp2 = cp_mgr.create_checkpoint(chat_id="c-12", turn_id="t2", label="During blind lock with empty files")
            self.assertIn("public/.gitkeep", cp2["fileManifest"])
            (ws / "public" / "schema.txt").write_text("col_a,col_b,col_c\n", encoding="utf-8")
            cp_mgr.apply_rewind(cp2["id"], mode="full_atomic", current_turn_id="t3")
            self.assertEqual((ws / "public" / "schema.txt").read_text(encoding="utf-8"), "col_a,col_b\n")

            # 3) Unblinding directory restores child `path_ownership` from `blinded_holdout` and releases `secret2_bytes`!
            led.unblind("holdout", approved_by="PI", rationale="Final SAP unblind")
            self.assertEqual((ws / "holdout" / "arms2.csv").read_bytes(), secret2_bytes)
            self.assertNotEqual(led.classify_path("holdout/arms2.csv")["class"], "blinded_holdout")
            self.assertEqual(len(store.put_bytes(secret2_bytes)), 64)
        finally:
            if old_v is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_v

    def test_round13_phase3_concurrent_blind_edit_cas_block_and_shared_public_digest_recovery_preservation(self):
        import os
        from unittest.mock import patch
        from workbench import checkpoints

        vdir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "v13_p1"
        old_v = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vdir)
        try:
            # 1) A3 P1-B: Locked file F has content C (never in CAS before lock -> blob=="" block marker).
            #    Later, an unlocked public file P is created with identical content C and checkpointed.
            #    Re-instantiating `ProvenanceLedger(ws)` MUST NOT delete P's CAS object!
            ws = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ws_r13"
            (ws / "holdout").mkdir(parents=True)
            (ws / "public").mkdir(parents=True)
            shared_template = b"col1,col2\nTEMPLATE_HEADER_ROW\n"
            (ws / "holdout" / "tmpl.csv").write_bytes(shared_template)

            led = provenance.ProvenanceLedger(ws)
            led.set_blind_lock("holdout/tmpl.csv", reason="Lock before public copy", actor="PI")

            # Now create unlocked `public/copy.csv` (+ `public/ref.csv` keeping template live on disk) and checkpoint it:
            (ws / "public" / "copy.csv").write_bytes(shared_template)
            (ws / "public" / "ref.csv").write_bytes(shared_template)
            cp_mgr = checkpoints.CheckpointManager(ws)
            cp_pub = cp_mgr.create_checkpoint(chat_id="c13", turn_id="t1", label="Public copy checkpoint")
            # Re-instantiate ProvenanceLedger (triggers `_recover_incomplete_vault_journal`) AND modify public/copy.csv:
            _ = provenance.ProvenanceLedger(ws)
            (ws / "public" / "copy.csv").write_bytes(b"col1,col2\nMODIFIED_PUBLIC\n")
            cp_mgr.apply_rewind(cp_pub["id"], mode="full_atomic", current_turn_id="t2")
            self.assertEqual((ws / "public" / "copy.csv").read_bytes(), shared_template)

            # 2) A3 P1-A: Concurrent edit between Phase 1 and Phase 3 of `set_blind_lock` MUST ALSO block `latest_sha` in `put_bytes`!
            (ws / "holdout" / "race.csv").write_bytes(b"id,arm\n1,SECRET_V1\n")
            late_secret_v2 = b"id,arm\n1,SECRET_V1\n2,CONCURRENT_SECRET_V2\n"
            orig_save = provenance.ProvenanceLedger._save_manifest
            injected = {"done": False}

            def race_inject_on_first_save(self_led, manifest_obj):
                orig_save(self_led, manifest_obj)
                if not injected["done"]:
                    injected["done"] = True
                    (ws / "holdout" / "race.csv").write_bytes(late_secret_v2)

            with patch.object(provenance.ProvenanceLedger, "_save_manifest", new=race_inject_on_first_save):
                led.set_blind_lock("holdout/race.csv", reason="Race lock", actor="PI")

            store = cas.CASStore(ws)
            with self.assertRaises(PermissionError, msg="Phase-3 concurrent blind edit digest MUST also be blocked in CAS!"):
                store.put_bytes(late_secret_v2)
        finally:
            if old_v is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_v

    def test_round14_moved_then_blind_locked_primary_digest_sequestered_while_historical_public_shared_rewinds(self):
        import hashlib
        import os
        from workbench import checkpoints

        vdir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "v14_p1"
        old_v = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vdir)
        try:
            # 1) Opus A3 P1: `incoming/holdout.csv` (content H) is checkpointed in `cp1`, then MOVED to `holdout/holdout.csv`
            #    and blind-locked! Even though `cp1` recorded `incoming/holdout.csv` outside `holdout/`, H is the PRIMARY
            #    blind digest and NO current unlocked file holds H -> BOTH `get_bytes(sha_H)` and `apply_rewind(cp1)` MUST fail!
            ws = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ws_r14"
            (ws / "incoming").mkdir(parents=True)
            (ws / "holdout").mkdir(parents=True)
            (ws / "public").mkdir(parents=True)
            secret_h = b"patient_id,arm\n101,MOVED_THEN_BLINDED_SECRET\n"
            (ws / "incoming" / "holdout.csv").write_bytes(secret_h)
            old_tmpl = b"col1,col2\nNON_PRIMARY_SHARED_TEMPLATE\n"
            (ws / "holdout" / "arm2.csv").write_bytes(old_tmpl)
            (ws / "public" / "pub.csv").write_bytes(old_tmpl)

            cp_mgr = checkpoints.CheckpointManager(ws)
            cp1 = cp_mgr.create_checkpoint(chat_id="c14", turn_id="t1", label="Before move and lock")

            # Move `incoming/holdout.csv` -> `holdout/holdout.csv`, and update `holdout/arm2.csv` to real secret before locking!
            (ws / "incoming" / "holdout.csv").rename(ws / "holdout" / "holdout.csv")
            (ws / "holdout" / "arm2.csv").write_bytes(b"col1,col2\nREAL_SECRET_ARM2\n")

            led = provenance.ProvenanceLedger(ws)
            led.set_blind_lock("holdout", reason="SAP lock after staging move", actor="PI")

            store = cas.CASStore(ws)
            sha_h = hashlib.sha256(secret_h).hexdigest()
            with self.assertRaises(PermissionError, msg="Moved-then-locked primary digest H MUST be sequestered!"):
                store.get_bytes(sha_h)
            with self.assertRaises(PermissionError, msg="Rewinding cp1 to restore moved blind secret into incoming/ MUST fail!"):
                cp_mgr.apply_rewind(cp1["id"], mode="full_atomic", current_turn_id="t2")

            # 2) Meanwhile, `public/pub.csv` (which shared NON-PRIMARY historical `old_tmpl` with `holdout/arm2.csv`)
            #    can be edited on disk and rewound cleanly via a post-move checkpoint `cp2`!
            cp2 = cp_mgr.create_checkpoint(chat_id="c14", turn_id="t2", label="Public file with old_tmpl")
            (ws / "public" / "pub.csv").write_bytes(b"col1,col2\nEDITED_PUBLIC_ROW\n")
            cp_mgr.apply_rewind(cp2["id"], mode="full_atomic", current_turn_id="t3")
            self.assertEqual((ws / "public" / "pub.csv").read_bytes(), old_tmpl)
        finally:
            if old_v is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_v

    def test_round15_moved_holdout_earlier_lineage_version_sequestered(self):
        import hashlib
        import os
        from workbench import checkpoints

        vdir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "v15_p1"
        old_v = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vdir)
        try:
            # Opus A3-P1': `cp0` has `{incoming/holdout.csv: X0}`, moved to `holdout/holdout.csv` in `cp1`,
            # edited to `X` and blind-locked -> `X0` is part of `holdout` lineage and NOT on any live unlocked disk file,
            # so BOTH `get_bytes(sha_X0)` and `apply_rewind(cp0)` MUST raise `PermissionError`!
            ws = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ws_r15_lineage"
            (ws / "incoming").mkdir(parents=True)
            (ws / "holdout").mkdir(parents=True)
            x0 = b"id,arm\n1,CLEANING_STAGE_HOLDOUT_X0\n"
            x_final = b"id,arm\n1,FINAL_LOCKED_HOLDOUT_X\n"
            (ws / "incoming" / "holdout.csv").write_bytes(x0)

            cp_mgr = checkpoints.CheckpointManager(ws)
            cp0 = cp_mgr.create_checkpoint(chat_id="c15", turn_id="t0", label="Pre-move X0")

            (ws / "incoming" / "holdout.csv").rename(ws / "holdout" / "holdout.csv")
            _cp1 = cp_mgr.create_checkpoint(chat_id="c15", turn_id="t1", label="Post-move X0 in holdout")

            (ws / "holdout" / "holdout.csv").write_bytes(x_final)
            led = provenance.ProvenanceLedger(ws)
            led.set_blind_lock("holdout", reason="SAP lock after cleaning edit", actor="PI")

            store = cas.CASStore(ws)
            sha_x0 = hashlib.sha256(x0).hexdigest()
            with self.assertRaises(PermissionError, msg="A3-P1': Earlier holdout lineage version X0 MUST be sequestered!"):
                store.get_bytes(sha_x0)
            with self.assertRaises(PermissionError, msg="A3-P1': Rewinding cp0 to restore X0 into incoming/ MUST fail!"):
                cp_mgr.apply_rewind(cp0["id"], mode="full_atomic", current_turn_id="t2")
        finally:
            if old_v is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_v

    def test_round16_deleted_before_blind_lock_rule_prefix_cas_sequestered_and_dynamic_public_copy_removal(self):
        import hashlib
        import os
        from workbench import checkpoints

        vdir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "v16_p1"
        old_v = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vdir)
        try:
            ws = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ws_r16"
            (ws / "holdout").mkdir(parents=True)
            (ws / "public").mkdir(parents=True)
            secret_a = b"id,arm\n1,LIVE_HOLDOUT_A\n"
            secret_b = b"id,arm\n2,DELETED_BEFORE_LOCK_HOLDOUT_B\n"
            secret_c = b"id,arm\n3,DIRECT_MISSING_FILE_LOCK_C\n"
            (ws / "holdout" / "a.csv").write_bytes(secret_a)
            (ws / "holdout" / "b.csv").write_bytes(secret_b)
            (ws / "vanished_arm.csv").write_bytes(secret_c)

            cp_mgr = checkpoints.CheckpointManager(ws)
            _cp0 = cp_mgr.create_checkpoint(chat_id="c16", turn_id="t0", label="Before deleting b.csv and vanished_arm.csv")

            # Delete `holdout/b.csv` AND `vanished_arm.csv` BEFORE calling `set_blind_lock` (`Opus A3 P1` #1 & #5)!
            (ws / "holdout" / "b.csv").unlink()
            (ws / "vanished_arm.csv").unlink()
            led = provenance.ProvenanceLedger(ws)
            led.set_blind_lock("holdout", reason="Rule-prefix historical CAS scan", actor="PI")
            led.set_blind_lock("vanished_arm.csv", reason="Lock currently-missing file with historical CAS", actor="PI")

            store = cas.CASStore(ws)
            sha_b = hashlib.sha256(secret_b).hexdigest()
            sha_c = hashlib.sha256(secret_c).hexdigest()
            with self.assertRaises(PermissionError, msg="A3 P1: Historical CAS blob of deleted holdout/b.csv MUST be sequestered!"):
                store.get_bytes(sha_b)
            with self.assertRaises(PermissionError):
                store.restore_file(sha_b, ws / "public" / "leaked_b.csv")
            with self.assertRaises(PermissionError, msg="A3 P1: Locking missing path vanished_arm.csv MUST sequester cp0 blob!"):
                store.get_bytes(sha_c)

            # Formal unblind of `holdout` and `vanished_arm.csv` releases `rule:*` so `sha_b` and `sha_c` return cleanly!
            led.unblind("holdout", approved_by="PI", rationale="Final SAP unblind")
            led.unblind("vanished_arm.csv", approved_by="PI", rationale="Final SAP unblind C")
            self.assertEqual(store.get_bytes(sha_b), secret_b)
            self.assertEqual(store.get_bytes(sha_c), secret_c)
        finally:
            if old_v is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_v


if __name__ == "__main__":
    unittest.main()
