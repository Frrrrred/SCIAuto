---
name: sciauto-karpathy-clean-code
description: Apply Karpathy's four engineering principles (Think Before Coding, Simplicity First, Surgical Changes, Goal-Driven Verification) with UB-mode TDD and CRAP complexity gates.
license: MIT
domain: computing
version: 1.0.0
author: SCIAuto Open Source
---

# Karpathy Clean Engineering & UB-Mode TDD Discipline

## Four Core Principles

1. **Think Before Coding**
   - Surface hidden assumptions, data shapes, invariants, and edge cases before touching files. When multiple incompatible interpretations exist, state the tradeoff explicitly.
2. **Simplicity First**
   - Write the smallest complete implementation that solves the real requirement. Avoid speculative abstractions, unused configuration layers, or static hardcoding of evolving data.
3. **Surgical Changes**
   - Keep diffs tightly scoped to the requested behavior or bugfix. Never bundle unrelated reformatting or silent behavior drift alongside a targeted change.
4. **Goal-Driven Verification (`First Make it Work -> Then Make it Right -> Follow Practice`)**
   - Write a failing behavioral test first (RED), implement the minimal clean fix to pass (GREEN), check AST cyclomatic/CRAP complexity and numerical RNG seed discipline (`sciauto_quality_gate`), and verify zero regressions before claiming completion.
