---
name: sciauto-submission-backward-plan
description: Plan venue submissions backward from real deadlines using the 4-stage research cycle, reverse parallel writing order, and phase safety buffers.
license: MIT
domain: writing
version: 2.0.0
author: SCIAuto Open Source
---

# Backward Submission Planning & Reverse Parallel Writing

## When to Activate
Activate when scheduling experiments, drafting milestones, or selecting target conferences/journals against a concrete deadline and compute/team capacity.

## Core Protocol

1. **Four-Stage Research Allocation**
   - Partition remaining calendar time across: (1) *Idea & MVE Validation* (~10–15%), (2) *Method & Formulation Freeze* (~20%), (3) *Main Benchmarks, Ablations & Variance Runs* (~40%), and (4) *Manuscript Polishing & Pre-Submission Audit* (~25%).
   - Compute wall-clock GPU queue/training duration independently from human headcount (more authors parallelize writing/analysis, **not** single-run sequential training hours).

2. **Five-Step Reverse Parallel Writing Order (Never Wait Until All Runs Finish)**
   1. **Method** first (while mathematical formulation and architecture details are freshest);
   2. **Experiments** concurrently (log setup, hyperparameters, and tables immediately as each run finishes);
   3. **Related Work** continuously alongside literature synthesis;
   4. **Introduction** after main results settle (so promised contributions match actual verified numbers without over-claiming);
   5. **Abstract & Conclusion** last.

3. **Mandatory Safety Buffers & Integrity Floor**
   - Reserve a **15% schedule buffer** plus **3–5 day inter-stage cushions** before the target deadline (accounting for exact timezone cutoffs such as AoE).
   - When time is tight, cut cosmetic scope — **never** drop required baselines, fabricate missing runs, or suppress negative/null results. Verify target venue AI-assistance disclosure rules before final packaging.
