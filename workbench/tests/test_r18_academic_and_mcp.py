"""R18 Phase 5 TDD behavioral suite:
1) Upgraded evidence-grounded 7 academic closures + quantitative 6-metric English SCI de-AI prose audit (`academic_closures`).
2) Scientific integrity gates (`integrity_gates`): 7-mode analytical failure detector, L3 claim-to-source locator entailment + secondary-citation blocker, blind pre-commitment hash verification, and 2-round / >=4-of-5 DA review convergence gate.
3) 6 merged MIT built-in skills in `sciauto/builtin_skills/` discovered cleanly via `local_installed_skills`.
4) Dual JSON-first CLI & stdio JSON-RPC 2.0 MCP server (`workbench/research_mcp_server.py`).
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from workbench import academic_closures
import local_installed_skills


class R18AcademicSkillsAndMcpTests(unittest.TestCase):
    def test_01_upgraded_academic_closures_and_quantitative_prose_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "README.md").write_text("# Demo\nRun `python train_eval.py --seed 42` on CIFAR-10.\n", encoding="utf-8")
            (ws / "requirements.txt").write_text("numpy==2.1.0\nscipy==1.14.1\n", encoding="utf-8")
            (ws / "stats_power.py").write_text("alpha = 0.05\npower = 0.88\n", encoding="utf-8")

            # 1. Rebuttal classifies reviewer critiques and extracts file:line evidence pointers
            reb = academic_closures.build_peer_review_rebuttal(
                ws,
                comments="Reviewer 1: Why is statistical power sufficient at n=32?\nReviewer 2: Compare computational ablation runtime.",
                evidence="See stats_power.py:L2 showing power=0.88 at alpha=0.05.",
            )
            self.assertTrue(reb["ok"])
            self.assertEqual("statistical_power", reb["items"][0]["category"])
            self.assertIn("stats_power.py:L2", reb["items"][0]["evidenceRefs"])
            self.assertIn("Cover Letter", reb["coverLetter"])

            # 2. Rigor repro inspects real README commands & requirements.txt dependencies
            repro = academic_closures.generate_rigor_repro_bundle(ws, target_command="python train_eval.py --seed 42", publish=False)
            self.assertTrue(repro["ok"])
            self.assertIn("numpy==2.1.0", repro["detectedDependencies"])
            self.assertTrue(any("train_eval.py" in cmd for cmd in repro["detectedReadmeCommands"]))

            # 3. Quantitative prose audit & humanizer removes em-dashes, bold-colon lead-ins, and AI filler while locking numbers/citations
            draft = (
                "**Porosity Analysis:** Furthermore, it is important to note that Zone A — which spans 15 um — "
                "delves into kaolinite at 12.08% [Smith2024]. First, permeability drops. Second, tortuosity rises. Third, flux stabilizes."
            )
            hum = academic_closures.humanize_bilingual(ws, text=draft, lang="en")
            self.assertTrue(hum["ok"])
            self.assertNotIn("—", hum["revisedText"])
            self.assertNotIn("**Porosity Analysis:**", hum["revisedText"])
            self.assertIn("12.08%", hum["revisedText"])
            self.assertIn("[Smith2024]", hum["revisedText"])
            self.assertIn("proseAudit", hum)
            self.assertEqual(0, hum["proseAudit"]["counts"]["em_dashes"])
            self.assertEqual(0, hum["proseAudit"]["counts"]["outline_artifacts"])

            # 4. Paper card computes 9-dimension Scholar Evaluation rubric
            card = academic_closures.build_paper_card(
                ws,
                title="Ptychographic Phase Retrieval",
                abstract_or_notes="We prove convergence at 2.1 Angstrom resolution with seed=42 and report failure on thick >100nm crystals (p = 0.004).",
                claims=["convergence at 2.1 Angstrom resolution", "unmentioned quantum speedup"],
                scholars=["Rodenburg", "Maiden"],
            )
            self.assertIn("scholarRubric", card)
            self.assertEqual(9, len(card["scholarRubric"]["dimensions"]))

    def test_02_integrity_gates_seven_failure_modes_l3_entailment_and_review_cap(self):
        from workbench import integrity_gates

        bad_code = """
import pandas as pd
from sklearn.preprocessing import StandardScaler
df = pd.read_csv('raw.csv').dropna()
X_scaled = StandardScaler().fit_transform(df[['x1', 'x2']])
X_train, X_test = X_scaled[:80], X_scaled[80:]
"""
        audit = integrity_gates.audit_seven_failure_modes(code_text=bad_code, manuscript_text="Tested 12 hypotheses with p < 0.05 uncorrected.")
        mode_ids = {f["mode"] for f in audit["findings"]}
        self.assertIn("silent_nan_or_inf_drop", mode_ids)
        self.assertIn("train_test_split_leakage", mode_ids)
        self.assertIn("uncontrolled_multiple_testing", mode_ids)

        # L3 claim-to-source entailment & secondary-citation blocker
        sec_check = integrity_gates.verify_claim_source_entailment(
            claim=" Kaolinite swells by 14.2% as cited in Jones 2021.",
            citation_key="Brown1998",
            source_excerpt="Kaolinite basal spacing expands.",
            locator="",
        )
        self.assertEqual("secondary_citation_blocked", sec_check["status"])

        num_mismatch = integrity_gates.verify_claim_source_entailment(
            claim="Accuracy reached 96.4% on ImageNet.",
            citation_key="Chen2024",
            source_excerpt="Top-1 accuracy reached 84.1% on ImageNet (Table 2).",
            locator="Table 2, p. 5",
        )
        self.assertEqual("contradicted_numeric", num_mismatch["status"])

        entailed = integrity_gates.verify_claim_source_entailment(
            claim="Top-1 accuracy reached 84.1% on ImageNet.",
            citation_key="Chen2024",
            source_excerpt="Top-1 accuracy reached 84.1% on ImageNet (Table 2).",
            locator="Table 2, p. 5",
        )
        self.assertEqual("supported", entailed["status"])

        # Review convergence gate: 2-round cap & >= 4/5 empirical evidence threshold for concession
        conv_r3 = integrity_gates.evaluate_review_convergence(round_index=3, evidence_score=3, max_score=5)
        self.assertTrue(conv_r3["escalateToHuman"])
        self.assertFalse(conv_r3["concessionAllowed"])
        conv_strong = integrity_gates.evaluate_review_convergence(round_index=1, evidence_score=4, max_score=5)
        self.assertTrue(conv_strong["concessionAllowed"])

    def test_03_six_merged_mit_builtin_skills_discoverable(self):
        builtin_root = ROOT / "sciauto" / "builtin_skills"
        self.assertTrue(builtin_root.is_dir())
        discovered = local_installed_skills.discover([builtin_root])
        slugs = {item["slug"] for item in discovered}
        expected = {
            "sciauto-idea-mve",
            "sciauto-literature-audit",
            "sciauto-rigor-repro",
            "sciauto-dag-orchestration",
            "sciauto-karpathy-clean-code",
            "sciauto-academic-writing-deai",
        }
        self.assertTrue(expected.issubset(slugs), f"Missing builtin skills: {expected - slugs}")
        for item in discovered:
            if item["slug"] in expected:
                self.assertEqual("MIT", item["license"])

    def test_04_research_mcp_server_stdio_jsonrpc_and_json_cli(self):
        mcp_script = ROOT / "workbench" / "research_mcp_server.py"
        self.assertTrue(mcp_script.is_file())

        # 1. JSON-first CLI mode
        cli_proc = subprocess.run(
            [
                sys.executable,
                str(mcp_script),
                "--cli",
                "prose_deai_audit",
                "--args",
                json.dumps({"text": "Zone A — delving into 12.4% porosity — shows stable flux."}),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(0, cli_proc.returncode, cli_proc.stderr)
        cli_out = json.loads(cli_proc.stdout)
        self.assertTrue(cli_out["ok"])
        self.assertGreaterEqual(cli_out["proseAudit"]["counts"]["em_dashes"], 1)

        # 2. Standard MCP JSON-RPC 2.0 over stdio (`initialize` -> `tools/list` -> `tools/call`)
        rpc_lines = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "integrity_failure_audit",
                            "arguments": {"code_text": "df = df.dropna()\n"},
                        },
                    }
                ),
            ]
        ) + "\n"
        mcp_proc = subprocess.run(
            [sys.executable, str(mcp_script)],
            input=rpc_lines,
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(0, mcp_proc.returncode, mcp_proc.stderr)
        responses = [json.loads(line) for line in mcp_proc.stdout.splitlines() if line.strip()]
        self.assertEqual(3, len(responses))
        tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
        self.assertTrue({"paper_search", "citation_verify", "prose_deai_audit", "integrity_failure_audit", "dag_workflow_validate"}.issubset(tool_names))
        call_res = json.loads(responses[2]["result"]["content"][0]["text"])
        self.assertTrue(any(f["mode"] == "silent_nan_or_inf_drop" for f in call_res["findings"]))


if __name__ == "__main__":
    unittest.main()
