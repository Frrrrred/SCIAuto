---
name: sciauto-claim-release-gate
description: Enforce pre-submission manuscript integrity via claim-to-evidence inventories, figure ordering manifests, provenance ledgers, and mtime freshness gates.
license: MIT
domain: writing
version: 2.0.0
author: SCIAuto Open Source
---

# Manuscript Claim Inventory & Release Gate

## When to Activate
Activate before drafting Results/Abstract/Conclusion sections or before approving a manuscript package for submission/export.

## Core Protocol

1. **Claim-to-Evidence Inventory (`paper/claim_inventory.md`)**
   - Map every quantitative or comparative claim to its exact `source_files` (script + output table/JSON), `baseline`, `evidence_type` (`simulator` | `local_pilot` | `full_benchmark`), and `allowed_in_sections`.
   - **Hard Blocker**: Never allow `simulator` or synthetic toy-data results to be phrased as full empirical runtime conclusions in the Abstract or Conclusion.

2. **Figure & Citation Provenance (`paper/figures_manifest.md`)**
   - Link each figure/table to the exact script and data hash that produced it, declare `supports_claim_ids`, and verify each figure is introduced before or alongside its claim.
   - Verify zero orphan citations and check L3 claim-source polarity/numeric alignment (`citation_verify`).

3. **Freshness-Bound Release Gate**
   - Record SHA-256 digests and modification timestamps of all manuscript `.tex`/`.md` files, bibliography files, and referenced figures at audit time. Any subsequent edit automatically marks the release gate `stale` until re-verified.

投稿时读取稿件入口与审查清单。核对正文中尚未归类的语句、逐主张的来源关系、判读理由和受检文件版本。材料换版后重新核验，保留历史判断和原始摘录。
