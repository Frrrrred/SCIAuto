---
name: sciauto-rigor-repro
description: README-first repository reproduction, conservative patching, 7-mode analytical failure auditing, and SHA-256 provenance bundle generation.
license: MIT
domain: computing
version: 1.0.0
author: SCIAuto Open Source
---

# README-First Rigor Reproduction & 7-Mode Analytical Failure Gate

## When to Activate
Use when reproducing an external codebase or auditing a local computational experiment before trusting downstream tables, plots, or manuscript claims.

## Mandatory Discipline

1. **README-First Smallest Trusted Target**
   - Parse `README.md`, `pyproject.toml`, `requirements.txt`, and `environment.yml` first. Select the smallest documented evaluation or inference target before full training.
2. **Conservative Patch Rule**
   - Never silently modify evaluation splits, metric definitions, data filtering thresholds, or baseline hyperparameters. Record every environment adaptation explicitly in `ASSUMPTIONS_AND_GAPS.md`.
3. **7-Mode Analytical Failure Audit (`integrity_failure_audit`)**
   - Screen scripts and notebooks for:
     1. Silent `dropna()` / `inf` filtering without row-count logging;
     2. `fit_transform()` preprocessing leakage prior to train/test split;
     3. Uncorrected multiple hypothesis testing (`m >= 3` at nominal `p < 0.05`);
     4. Unpinned stochastic RNG seeds;
     5. Post-hoc operating threshold selection on `y_test`;
     6. Hyperparameter search budget asymmetry (>3x proposed vs baseline trials);
     7. Selective benchmark subset reporting.
4. **Standardized `repro_outputs/` Provenance Bundle**
   - Emit `INTAKE_TARGET.json`, `ENV_SNAPSHOT.json`, `EXECUTION_PROTOCOL.md`, `ASSUMPTIONS_AND_GAPS.md`, `REPRO_SUMMARY.md`, and `MANIFEST_SHA256.json`.
