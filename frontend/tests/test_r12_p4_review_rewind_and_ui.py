"""TDD suite for R12 Stage 4 (p4-hunk-review-rewind-and-supervision-ui):
- C1: 16 MiB byte-preserving diff, deterministic hunks, partial hunk acceptance, SVG & CSV semantic diff
- C2: Cross-modal anchored review comments & one-click rework prompt bundler
- C3: CAS-backed five-in-one checkpoints, 3-mode /rewind with dry-run impact & anti-p-hacking fork preservation
- Backend RPC dispatch (`r12-*` via `Library.lab_resources`) & `local_assets` + `renderer.verify` integrity
"""
from __future__ import annotations
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402

from codecs import BOM_UTF8
from pathlib import Path
import sys
import tempfile
import unittest

FRONTEND_DIR = _FE_PATH
REPO_ROOT = FRONTEND_DIR.parent
for _p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import renderer
import local_assets
from local_backend import Library
from workbench import file_diff


class TestR12P4ReviewRewindAndUI(unittest.TestCase):
    def test_c1_16mib_limit_bom_eol_hunks_partial_apply_and_semantic_diff(self):
        # 1. > 64 KiB manuscript with UTF-8 BOM and CRLF endings preserved
        header_lines = [f"% Section line {i}: reproducible 4D-STEM phase retrieval\r\n" for i in range(1600)]
        old_body = "".join(header_lines) + "\\alpha = 0.10\r\n\\beta = 0.20\r\n" + ("% footer\r\n" * 400)
        old_bytes = BOM_UTF8 + old_body.encode("utf-8")
        self.assertGreater(len(old_bytes), 70_000)

        new_body = (
            "".join(header_lines[:10])
            + "% Added calibration note\n"
            + "".join(header_lines[10:])
            + "\\alpha = 0.15\n\\beta = 0.20\n"
            + ("% footer\n" * 399)
            + "% Updated final line\n"
        )
        encoded_after = file_diff.encoded(old_bytes, new_body, max_bytes=file_diff.MAX_EDIT_BYTES)
        self.assertTrue(encoded_after.startswith(BOM_UTF8))
        self.assertIn(b"\r\n", encoded_after)
        with self.assertRaises(ValueError):
            file_diff.encoded(b"", "x" * 65537)

        # 2. Deterministic hunk segmentation & partial hunk application
        hunk_list = file_diff.hunks(old_bytes, encoded_after, context_lines=2)
        self.assertGreaterEqual(len(hunk_list), 3)
        first_id = hunk_list[0]["id"]
        second_id = hunk_list[1]["id"]
        third_id = hunk_list[2]["id"]
        self.assertTrue(first_id.startswith("hunk-"))

        # Accept ONLY the middle hunk (alpha = 0.15), reject hunk 0 and hunk 2
        partial_bytes = file_diff.apply_hunks(old_bytes, encoded_after, [second_id])
        self.assertTrue(partial_bytes.startswith(BOM_UTF8))
        partial_text = partial_bytes.decode("utf-8-sig")
        self.assertNotIn("% Added calibration note", partial_text)
        self.assertIn("\\alpha = 0.15\r\n", partial_text)
        self.assertNotIn("% Updated final line", partial_text)

        # Accepting all hunks equals encoded_after byte-for-byte
        all_bytes = file_diff.apply_hunks(old_bytes, encoded_after, [h["id"] for h in hunk_list])
        self.assertEqual(all_bytes, encoded_after)

        # 3. SVG semantic diff
        svg_before = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">'
            b'<rect x="0" y="0" width="400" height="300"/>'
            b'<text x="20" y="30">Control (n=12)</text>'
            b"</svg>"
        )
        svg_after = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 320">'
            b'<rect x="0" y="0" width="480" height="320"/>'
            b'<circle cx="100" cy="100" r="8"/>'
            b'<text x="20" y="30">Control (n=24)</text>'
            b'<text x="20" y="60">p = 0.0031</text>'
            b"</svg>"
        )
        svg_sem = file_diff.semantic_diff("figures/fig1.svg", svg_before, svg_after)
        self.assertEqual(svg_sem["kind"], "svg")
        self.assertEqual(svg_sem["viewBoxBefore"], "0 0 400 300")
        self.assertEqual(svg_sem["viewBoxAfter"], "0 0 480 320")
        self.assertIn("p = 0.0031", svg_sem["addedLabels"])
        self.assertIn("Control (n=12)", svg_sem["removedLabels"])

        # 4. CSV semantic diff
        csv_before = b"sample,dose,response\ns1,1.0,10.0\ns2,2.0,20.0\n"
        csv_after = b"sample,dose,response,batch\ns1,1.0,12.0,A\ns2,2.0,22.0,A\ns3,3.0,32.0,B\n"
        csv_sem = file_diff.semantic_diff("data/processed/assay.csv", csv_before, csv_after)
        self.assertEqual(csv_sem["kind"], "tabular")
        self.assertEqual(csv_sem["rowsBefore"], 2)
        self.assertEqual(csv_sem["rowsAfter"], 3)
        self.assertIn("batch", csv_sem["addedColumns"])
        self.assertIn("response", csv_sem["numericDeltas"])

    def test_c2_and_c3_checkpoints_three_mode_rewind_fork_trail_and_comments(self):
        from workbench.checkpoints import CheckpointManager, ReviewCommentStore

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "manuscript").mkdir()
            (ws / "figures").mkdir()
            tex_file = ws / "manuscript" / "main.tex"
            svg_file = ws / "figures" / "panel_a.svg"
            tex_file.write_text("Version 1 text\n", encoding="utf-8")
            svg_file.write_text("<svg><text>v1</text></svg>", encoding="utf-8")

            mgr = CheckpointManager(ws)
            cp1 = mgr.create_checkpoint(
                chat_id="chat-alpha",
                turn_id="turn-001",
                label="Baseline before outlier filtering",
                notebooks={"analysis.ipynb": {"cells": [{"source": "df.head()"}]}},
                figures={"panel_a.svg": {"version": 1}},
                harness_state={"phase": "p3", "verified": True},
                memory_rev="mem-rev-1",
                external_effects=[{"kind": "slurm_job", "id": "job-88412", "reversible": False}],
            )
            self.assertTrue(cp1["id"].startswith("cp-"))

            # Mutate workspace in exploratory branch (Turn 2)
            tex_file.write_text("Version 2 aggressive p-hacked claim\n", encoding="utf-8")
            extra_file = ws / "manuscript" / "scratch_table.tex"
            extra_file.write_text("Temporary table\n", encoding="utf-8")

            # Dry-run preview must warn about irreversible external effects and file restoration
            preview = mgr.preview_rewind(cp1["id"], mode="full_atomic")
            self.assertEqual(preview["mode"], "full_atomic")
            self.assertIn("manuscript/main.tex", preview["filesToRestore"])
            self.assertIn("manuscript/scratch_table.tex", preview["filesToRemove"])
            self.assertEqual(len(preview["irreversibleExternalEffects"]), 1)

            # Mode 1: chat_only rewind leaves files untouched!
            r_chat = mgr.apply_rewind(cp1["id"], mode="chat_only", current_turn_id="turn-002", reason="Re-prompt only")
            self.assertEqual(r_chat["rewoundTurnId"], "turn-001")
            self.assertEqual(tex_file.read_text(encoding="utf-8"), "Version 2 aggressive p-hacked claim\n")
            self.assertTrue(extra_file.exists())

            # Mode 2: artifacts_only rewind restores files & removes post-checkpoint scratch_table, while preserving fork trail!
            r_art = mgr.apply_rewind(
                cp1["id"],
                mode="artifacts_only",
                current_turn_id="turn-002",
                reason="Discard aggressive filtering artifacts, keep discussion",
            )
            self.assertEqual(tex_file.read_text(encoding="utf-8"), "Version 1 text\n")
            self.assertFalse(extra_file.exists())
            self.assertIsNone(r_art["rewoundTurnId"])

            # Anti-p-hacking: abandoned branch must be preserved in fork_history!
            forks = mgr.list_forks("chat-alpha")
            self.assertGreaterEqual(len(forks), 1)
            self.assertTrue(any("Discard aggressive filtering" in f["reason"] for f in forks))

            # Mode 3: full_atomic rewind restores chat + files + notebooks + figures + harness pointer
            tex_file.write_text("Version 3 drift\n", encoding="utf-8")
            r_full = mgr.apply_rewind(cp1["id"], mode="full_atomic", current_turn_id="turn-003", reason="Full atomic reset")
            self.assertEqual(r_full["rewoundTurnId"], "turn-001")
            self.assertEqual(tex_file.read_text(encoding="utf-8"), "Version 1 text\n")
            self.assertEqual(r_full["harnessState"]["phase"], "p3")

            # C2: Cross-modal ReviewCommentStore
            store = ReviewCommentStore(ws)
            c1 = store.add_comment(
                chat_id="chat-alpha",
                target_path="manuscript/main.tex",
                modality="manuscript_tex",
                anchor={"texLabel": "sec:results", "line": 42},
                quote="p < 0.05 without multiple-testing correction",
                body="Apply Benjamini-Hochberg FDR adjustment here.",
                severity="blocker",
            )
            c2 = store.add_comment(
                chat_id="chat-alpha",
                target_path="figures/panel_a.svg",
                modality="svg_bbox",
                anchor={"bbox": [0.12, 0.25, 0.48, 0.60]},
                quote="Legend overlaps error bar",
                body="Move legend to upper-left empty quadrant and set font >= 7pt.",
                severity="major",
            )
            open_list = store.list_comments("chat-alpha", status="open")
            self.assertEqual(len(open_list), 2)

            bundle = store.bundle_rework_prompt("chat-alpha")
            self.assertIn("Benjamini-Hochberg FDR", bundle["prompt"])
            self.assertIn("figures/panel_a.svg", bundle["prompt"])
            self.assertEqual(bundle["count"], 2)

            resolved = store.resolve_comment(c1["id"], resolution_note="Applied BH-FDR in rev 2")
            self.assertEqual(resolved["status"], "resolved")
            remaining = store.list_comments("chat-alpha", status="bundled")
            self.assertEqual([r["id"] for r in remaining], [c2["id"]])

            # Round-8 (A2 P1-3): Rewind MUST NEVER overwrite or delete blind-locked holdout files!
            import os
            from workbench.provenance import ProvenanceLedger

            vault_tmp = ws.parent / f"vault_{ws.name}"
            old_v = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
            os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vault_tmp)
            try:
                (ws / "data").mkdir(exist_ok=True)
                blind_csv = ws / "data" / "holdout_arms.csv"
                blind_csv.write_text("id,arm\n1,SECRET_TREATMENT_Z\n", encoding="utf-8")
                cp_pre_blind = mgr.create_checkpoint(chat_id="chat-alpha", turn_id="turn-004", label="Pre-SAP")
                ledger = ProvenanceLedger(ws)
                ledger.set_blind_lock("data/holdout_arms.csv", reason="SAP freeze", actor="PI")
                tex_file.write_text("Version 5 post-blind edit\n", encoding="utf-8")

                prev_blind = mgr.preview_rewind(cp_pre_blind["id"], mode="full_atomic")
                self.assertNotIn("data/holdout_arms.csv", prev_blind["filesToRestore"])
                self.assertIn("data/holdout_arms.csv", prev_blind["skippedBlindLockedFiles"])

                mgr.apply_rewind(cp_pre_blind["id"], mode="full_atomic", current_turn_id="turn-005")
                self.assertNotIn("SECRET_TREATMENT_Z", blind_csv.read_text(encoding="utf-8"))
                ledger.unblind("data/holdout_arms.csv", approved_by="PI", rationale="Final unblind")
                self.assertIn("SECRET_TREATMENT_Z", blind_csv.read_text(encoding="utf-8"))
            finally:
                if old_v is None:
                    os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
                else:
                    os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_v
                import shutil
                shutil.rmtree(vault_tmp, ignore_errors=True)

    def test_backend_r12_rpc_routes_and_local_assets_integrity(self):
        # Verify immutable renderer baseline stays 100% untouched
        renderer.verify(renderer.DEFAULT_HOME)

        # Verify local_assets bundles R12 UI modules cleanly with zero broken relative imports
        files = local_assets.product_files(renderer.DEFAULT_HOME)
        file_keys = set(files.keys())
        self.assertIn("assets/sciauto-review-comments.js", file_keys)
        self.assertIn("assets/sciauto-context-meter.js", file_keys)

        # Verify Library.lab_resources dispatches all R12 ops end-to-end
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "root", [])
            proj = lib.create("R12SupervisionLab")
            pid = proj["id"]
            pdir = Path(proj["workdir"])
            (pdir / "SCIAuto.md").write_text("# Root Lab Contract\nAlways report exact N and CI.\n", encoding="utf-8")
            (pdir / "CLAUDE.md").write_text("# Legacy Claude Notes\nPrefer concise tables.\n", encoding="utf-8")

            quota = lib.lab_resources(pid, "r12-quota-ledger", {})
            self.assertEqual(quota["a6apiCount"], 0)
            self.assertIsInstance(quota["catalog"], list)
            self.assertFalse(any(row.get("catalogState") == "preset" for row in quota["catalog"]))

            rules = lib.lab_resources(pid, "r12-rules-inspect", {"targetPaths": ["figures/f1.py"], "prompt": "plot"})
            self.assertTrue(any(h["path"] == "SCIAuto.md" for h in rules["hits"]))
            self.assertEqual(len(rules["externalCandidates"]), 1)

            prop = lib.lab_resources(
                pid,
                "r12-memory-proposal",
                {
                    "action": "propose",
                    "title": "Negative result: unregularized Adam diverges at lr=1e-2",
                    "claimType": "negative_result",
                    "body": "Diverged at epoch 4 across 3 seeds.",
                    "provenance": {"codeLine": "SCIAuto.md:2"},
                },
            )
            self.assertEqual(prop["proposal"]["status"], "pending")
            approved = lib.lab_resources(
                pid,
                "r12-memory-proposal",
                {"action": "approve", "proposalId": prop["proposal"]["id"]},
            )
            self.assertEqual(approved["status"], "approved")

            anat = lib.lab_resources(
                pid,
                "r12-context-anatomy",
                {
                    "systemText": "System instructions",
                    "messages": [{"id": "turn-01", "role": "user", "content": "Check raw dataset"}],
                },
            )
            self.assertIn("anatomy", anat)
            self.assertIn("compactPreview", anat)

            sup = lib.lab_resources(pid, "r12-supervision-state", {"chat": lib.new_chat(pid)["id"]})
            self.assertIn("checkpointsCount", sup)
            self.assertIn("openCommentsCount", sup)
            self.assertEqual(sup["quota"]["a6apiCount"], 0)

    def test_round10_pass_b_case_rename_scoped_skip_dirs_reparse_and_csv_nan_null_safety(self):
        import json
        import os
        from workbench import checkpoints, file_diff
        from workbench.event_log import is_reparse_or_link

        # 1) Pass B P1-4: NaN/Inf in CSV MUST serialize cleanly under `allow_nan=False`, and NUL bytes MUST degrade to `parseError`!
        s_nan = file_diff.semantic_diff(
            "train_metrics.csv",
            b"step,loss,acc\n1,nan,0.80\n2,0.50,0.85\n",
            b"step,loss,acc\n1,inf,0.90\n2,0.25,0.92\n",
        )
        encoded = json.dumps(s_nan, allow_nan=False)
        self.assertIn("numericDeltas", encoded)

        s_nul = file_diff.semantic_diff("excel_utf16.csv", b"col1,col2\x00\n1,2\n", b"col1,col2\n1,3\n")
        self.assertEqual(s_nul["kind"], "tabular")
        self.assertIn("parseError", s_nul)

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws_p4_r10"
            (ws / "src").mkdir(parents=True)
            (ws / "notes").mkdir(parents=True)
            fig_up = ws / "Fig1.svg"
            fig_up.write_text("<svg viewBox='0 0 10 10'></svg>\n", encoding="utf-8")
            (ws / "src" / "a.py").write_text("X = 1\n", encoding="utf-8")
            (ws / "src" / "keep.py").write_text("KEEP = True\n", encoding="utf-8")
            (ws / "notes" / "clean.txt").write_text("SAME_BYTES\n", encoding="utf-8")

            mgr = checkpoints.CheckpointManager(ws)

            # 2) Pass B P1-1: Case-only rename (`Fig1.svg` -> `fig1.svg`) MUST NOT delete target file on rewind!
            cp_case = mgr.create_checkpoint(chat_id="c-r10", turn_id="t1", label="Case check")
            tmp_ren = ws / "_fig_tmp.svg"
            fig_up.rename(tmp_ren)
            (ws / "fig1.svg").unlink(missing_ok=True)
            tmp_ren.rename(ws / "fig1.svg")
            mgr.apply_rewind(cp_case["id"], mode="full_atomic", current_turn_id="t2")
            self.assertTrue((ws / "Fig1.svg").is_file(), "Pass B P1-1: Fig1.svg must survive rewind after case-only rename!")
            ws_names = {e.name for e in os.scandir(ws)}
            self.assertIn("Fig1.svg", ws_names)

            # 3) Pass B P1-2: Scoped `files=...` checkpoint MUST reject `.sciauto` AND preserve unrelated files (`src/keep.py`)!
            cp_scoped = mgr.create_checkpoint(
                chat_id="c-r10",
                turn_id="t3",
                label="Scoped check",
                files=["src/a.py", ".sciauto/checkpoints.sqlite3"],
            )
            self.assertNotIn(".sciauto/checkpoints.sqlite3", cp_scoped["fileManifest"])
            (ws / "src" / "a.py").write_text("X = 999\n", encoding="utf-8")
            mgr.apply_rewind(cp_scoped["id"], mode="full_atomic", current_turn_id="t4")
            self.assertEqual((ws / "src" / "a.py").read_text(encoding="utf-8"), "X = 1\n")
            self.assertTrue((ws / "src" / "keep.py").is_file(), "Pass B P1-2: Scoped rewind must NOT delete unrelated src/keep.py!")

            # 4) Pass B P1-3: Reparse/junction in workspace with identical target bytes MUST NOT survive rewind!
            outside_dir = Path(tmp) / "outside_target"
            outside_dir.mkdir(parents=True)
            (outside_dir / "clean.txt").write_text("SAME_BYTES\n", encoding="utf-8")
            cp_reparse = mgr.create_checkpoint(chat_id="c-r10", turn_id="t5", label="Reparse check")
            import shutil

            shutil.rmtree(ws / "notes")
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(outside_dir), str(ws / "notes"))
            else:
                os.symlink(outside_dir, ws / "notes")
            prev_rep = mgr.preview_rewind(cp_reparse["id"], mode="full_atomic")
            self.assertIn("notes/clean.txt", prev_rep["filesToRestore"])
            mgr.apply_rewind(cp_reparse["id"], mode="full_atomic", current_turn_id="t6")
            self.assertFalse(is_reparse_or_link(ws / "notes"), "Pass B P1-3: Junction must be replaced by real directory!")
            self.assertEqual((ws / "notes" / "clean.txt").read_text(encoding="utf-8"), "SAME_BYTES\n")

    def test_round11_pass_b_type_swap_blind_raw_scoped_preflight_and_rebundle(self):
        import os
        import shutil
        from workbench import checkpoints
        from workbench.provenance import ProvenanceLedger

        vault_dir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "v11_p4"
        old_vault = os.environ.get("SCIAUTO_BLIND_VAULT_DIR")
        os.environ["SCIAUTO_BLIND_VAULT_DIR"] = str(vault_dir)
        try:
            ws = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ws_p4_r11"
            ws.mkdir(parents=True)
            # Case A: `"eval"` was a plain file in cp1, later replaced by dir `"eval/"` holding blind-locked `"eval/holdout.csv"`!
            (ws / "eval").write_text("old_eval_summary\n", encoding="utf-8")
            mgr = checkpoints.CheckpointManager(ws)
            cp_eval_file = mgr.create_checkpoint(chat_id="c-r11", turn_id="t1", label="Eval as file")

            (ws / "eval").unlink()
            (ws / "eval").mkdir()
            (ws / "eval" / "holdout.csv").write_text("id,arm\n1,BLIND_SECRET\n", encoding="utf-8")
            ledger = ProvenanceLedger(ws)
            ledger.set_blind_lock("eval/holdout.csv", reason="SAP holdout", actor="PI")

            with self.assertRaises(PermissionError):
                mgr.preview_rewind(cp_eval_file["id"], mode="full_atomic")
            with self.assertRaises(PermissionError):
                mgr.apply_rewind(cp_eval_file["id"], mode="full_atomic", current_turn_id="t2")
            self.assertTrue((ws / "eval" / "holdout.csv").is_file(), "Blind-locked eval/holdout.csv MUST NOT be destroyed!")
            ledger.unblind("eval/holdout.csv", approved_by="PI", rationale="Verify intact")
            self.assertIn("BLIND_SECRET", (ws / "eval" / "holdout.csv").read_text(encoding="utf-8"))

            # Case B: `"data"` was a plain file in cp2, later replaced by `"data/raw/cohort.csv"`!
            shutil.rmtree(ws / "eval")
            (ws / "data").write_text("legacy_data_note\n", encoding="utf-8")
            cp_data_file = mgr.create_checkpoint(chat_id="c-r11", turn_id="t3", label="Data as file")
            (ws / "data").unlink()
            (ws / "data" / "raw").mkdir(parents=True)
            (ws / "data" / "raw" / "cohort.csv").write_text("id,y\n1,42\n", encoding="utf-8")
            with self.assertRaises(PermissionError):
                mgr.apply_rewind(cp_data_file["id"], mode="full_atomic", current_turn_id="t4")
            self.assertEqual((ws / "data" / "raw" / "cohort.csv").read_text(encoding="utf-8"), "id,y\n1,42\n")

            # Case C: Scoped checkpoint (`files=["foo"]`) MUST NOT delete real directory `foo/unrelated.py`!
            (ws / "foo").write_text("scoped_file\n", encoding="utf-8")
            cp_scoped_swap = mgr.create_checkpoint(chat_id="c-r11", turn_id="t5", files=["foo"])
            (ws / "foo").unlink()
            (ws / "foo").mkdir()
            (ws / "foo" / "unrelated.py").write_text("UNRELATED = 1\n", encoding="utf-8")
            with self.assertRaises(PermissionError):
                mgr.apply_rewind(cp_scoped_swap["id"], mode="full_atomic", current_turn_id="t6")
            self.assertTrue((ws / "foo" / "unrelated.py").is_file())

            # Case D: Cross-chat expected_chat_id guard & ReviewCommentStore re-bundling (`include_bundled=True`)
            with self.assertRaises(PermissionError):
                mgr.preview_rewind(cp_scoped_swap["id"], mode="full_atomic", expected_chat_id="other-chat")
            cstore = checkpoints.ReviewCommentStore(ws)
            cstore.add_comment(chat_id="c-r11", target_path="a.py", body="Fix edge case")
            b1 = cstore.bundle_rework_prompt("c-r11")
            self.assertEqual(b1["count"], 1)
            self.assertEqual(cstore.bundle_rework_prompt("c-r11")["count"], 0)
            b2 = cstore.bundle_rework_prompt("c-r11", include_bundled=True)
            self.assertEqual(b2["count"], 1)
        finally:
            if old_vault is None:
                os.environ.pop("SCIAUTO_BLIND_VAULT_DIR", None)
            else:
                os.environ["SCIAUTO_BLIND_VAULT_DIR"] = old_vault


if __name__ == "__main__":
    unittest.main()
