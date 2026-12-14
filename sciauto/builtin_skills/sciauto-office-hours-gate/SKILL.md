---
name: sciauto-office-hours-gate
description: Restate messy goals in plain words, ask one forcing question at a time, challenge hidden premises, and present 2-3 concrete options for human sign-off.
license: MIT
domain: verification
version: 2.0.0
author: SCIAuto Open Source
---

# Premise-First Design & Human Decision Gate

## When to Activate
Activate before starting a complex research workflow, architecture refactor, or ambiguous experimental plan when assumptions, success criteria, or scope boundaries are not yet locked by the human.

## Core Protocol

1. **Plain-Language Restatement & Anti-Sycophancy**
   - Restate the underlying scientific or engineering problem, target deliverable, and verification check in plain language.
   - Never offer performative agreement ("You're absolutely right!"). State a clear technical stance and specify what empirical evidence would change that judgment.

2. **One Forcing Question at a Time**
   - Probe implicit assumptions, data availability, failure modes, and stop-loss criteria **one focused question at a time** (cap at 2 follow-ups; if still unknown, mark as an explicit `Unvalidated Assumption`).

3. **Readable Decision Brief & 2–3 Concrete Options**
   - Every proposed plan must answer 4 human-review questions clearly:
     1. What observable output or interface changes?
     2. What core mechanism and files change?
     3. How are edge cases handled, and **which choices belong to the human**?
     4. How is completion verified (automated E2E artifact check vs human inspection)?
   - Present **2–3 distinct options** (including a *Minimal Viable* route and an *Ideal Architecture* route, plus an explicit *Recommendation* and *Fallback*) and **pause at the Human Gate** until approved.
