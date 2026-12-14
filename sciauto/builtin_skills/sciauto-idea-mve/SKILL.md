---
name: sciauto-idea-mve
description: Discover, stress-test, and validate falsifiable research ideas via Failure/Matrix entry points, anti-abstract-novelty rules, and Minimal Viable Experiments (MVE).
license: MIT
domain: verification
version: 2.0.0
author: SCIAuto Open Source
---

# Falsifiable Idea Discovery & Minimal Viable Experiment (MVE)

## When to Activate
Activate when exploring a research direction, stress-testing a candidate scientific idea before committing GPU/lab budget, checking nearest-neighbour prior work, or designing a Minimal Viable Experiment (MVE).

## Core Protocol

1. **Three Discovery Entry Points (Avoid Project-Style `Method A + Dataset B` Stacking)**
   - **Failure Cases**: Inspect `Limitations` sections, construct edge/stress inputs, and visualize feature/attention failure mechanisms to find *why* prior methods break.
   - **Domain & Efficiency Bottlenecks**: Target concrete deployment, memory, latency, or sample-efficiency pain points when raw accuracy is saturated.
   - **Method × Scenario Matrix & Inverse Subtraction**: Map existing papers on a 2D `Mechanism × Task` matrix to locate structural gaps, or ask *what strong assumption or complex module can be subtracted* without losing fidelity.

2. **Human-in-the-Loop Novelty Verification (Never Trust Abstract-Only Judgments)**
   - Do **not** declare an idea "already solved" from paper titles or abstracts alone. Fetch full text or arXiv `.tex` source (`paper_fetch_arxiv_tex`) for the 2–3 closest papers, inspect their exact loss/assumptions, and ask the human researcher for their intuitive synthesis angle.
   - Apply the **Three-Sentence Irreplaceable Contribution Test**: summarize the core contribution in 3 sentences that could not describe any prior paper; reject over-claimed wrappers ("paradigm shift" for minor tuning) and under-powered fixes (hyperparameter tweaks for grand motivations).

3. **Route Pre-Commitment (`Chosen / Rejected / Fallback`)**
   - Before writing experiment code, record `Chosen Route`, `Rejected Alternatives (with reasons)`, and one genuinely distinct `Fallback Route` in case initial learning/validation fails.

4. **Minimal Viable Experiment (MVE) Three Pass Criteria**
   - Isolate **one** decisive causal variable on a small targeted dataset with a simplified baseline and fixed RNG seeds.
   - Pass requires: (a) **Directional consistency** as the key parameter varies, (b) **Statistical significance** over the simplest baseline, and (c) **Mechanistic interpretability** of why it worked or failed.

工作台最小实验向导读取预先冻结的指标协议和数据文件，要求先导计算产生指定测量 JSON。审阅实际结果、基线和继续规则，达标后由研究者放行全量节点。
