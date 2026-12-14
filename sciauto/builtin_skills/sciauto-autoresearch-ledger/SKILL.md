---
name: sciauto-autoresearch-ledger
description: Run hypothesis-driven iterative experiments logging all kept, reverted, and failed runs with cross-seed variance and algorithm-pivot circuit breakers.
license: MIT
domain: computing
version: 2.0.0
author: SCIAuto Open Source
---

# Hypothesis-Driven Autoresearch Ledger & Pivot Gate

## When to Activate
Activate when running iterative model, algorithm, or hyperparameter experiments so every trial remains reproducible, comparable against a locked baseline, and immune to cherry-picking.

## Core Protocol

1. **Pre-Run Contract & Locked Baseline**
   - Before modifying method code, verify dataset splits (`dataset_verify` or local checksums), run the unmodified baseline, and lock the evaluation metric, editable file scope, and trial budget.

2. **Complete Trial Ledger (`.sciauto/autoresearch.jsonl`)**
   - Record **every** trial (`kept`, `reverted`, and `failed`) with commit/file hash, hypothesis tested, seed list, metric mean ± dispersion, runtime, and artifact path.
   - Final summaries **must** report the full ledger (including negative/null trials and cross-seed variance), never cherry-picking the single best seed.

3. **Dual-Verdict Failure Triage (`NEEDS_REVISION` vs `NEEDS_ALGORITHM_REVIEW`)**
   - Distinguish **implementation bugs** (`NEEDS_REVISION`: shape mismatch, wrong sign, unnormalized tensor -> fix locally) from **hypothesis/algorithm failure** (`NEEDS_ALGORITHM_REVIEW`: equations are implemented faithfully and numerical checks pass, yet validation loss/metric fails to beat baseline across 2–3 clean trials -> stop hyperparameter grinding and surface the pre-committed `Fallback Route` to the human).
