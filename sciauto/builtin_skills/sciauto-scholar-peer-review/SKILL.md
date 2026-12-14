---
name: sciauto-scholar-peer-review
description: Conduct evidence-grounded peer review with atomic formula-to-code checks, 9-dimension evaluation, citation verification, and 3-round diff convergence.
license: MIT
domain: verification
version: 2.0.0
author: SCIAuto Open Source
---

# Evidence-Grounded Scholar Evaluation & Convergent Review

## When to Activate
Activate when auditing a manuscript draft, verifying that research code matches paper equations, evaluating paper cards, or preparing point-by-point peer-review rebuttals.

## Core Protocol

1. **Atomic Formula & Implementation Alignment**
   - Extract atomic mathematical expressions, loss terms, normalization steps, and evaluation metrics from the manuscript/notes and cross-check exact file/line locations in workspace code. Flag simplified placeholders, `# MOCK DATA`, or physically implausible runtimes.

2. **Structured Severity & Nine-Dimension Assessment**
   - Classify concrete defects into `FATAL` (invalidates core claim: data leakage, contradicted citation, fabricated baseline), `MAJOR` (missing ablation, unseeded single run, method-contribution mismatch), and `MINOR` (clarity/formatting).
   - Use the dimensions returned by sciauto_scholar_evaluate under scholar-9/v1. Bind each rating to the paper ID, source version and a unique excerpt. Record a reason for N/A. Preserve the original scholar-5/v1 record and compare identical dimension identifiers only. Keep heuristic cues distinct from evidence-backed ratings.

3. **Three-Round Convergence & Diff-Only Re-Review**
   - Cap autonomous author-reviewer refinement loops at **3 rounds**. Round 1 audits the full artifact; Rounds 2–3 audit **only incremental diffs** and previously unresolved blockers (never nitpicking unchanged prose endlessly).
   - Verify every reviewer-suggested reference via `citation_verify` / `paper_search` before inserting it into a manuscript or rebuttal.

核对主张与原文是否对应，并标出当前稿件版本、未检查的统计资料和引用范围。投稿判断使用研究者针对该版本保存的理由。
