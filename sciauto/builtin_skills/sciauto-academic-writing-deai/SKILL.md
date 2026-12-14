---
name: sciauto-academic-writing-deai
description: Draft and polish English/Chinese scholarly manuscripts with locked numerical/citation invariants, CoT leakage stripping, and quantitative 6-metric de-AI prose verification.
license: MIT
domain: writing
version: 1.0.0
author: SCIAuto Open Source
---

# Mechanism-Driven Academic Writing & Quantitative De-AI Gate

## Mandatory Output Contract

1. **Neutral Physical Diction & Clause-Integrated Quantities**
   - Use direct domain verbs (`increases`, `decreases`, `contrasts with`, `inverts`) rather than theatrical filler (`delves into`, `tapestry of`, `underscores the pivotal role`).
   - Weave numbers into clauses with prepositions (`enriched in kaolinite at 12.08 area%`, `porosity of 11.60%`) rather than stacked parenthetical lists.
2. **Zero CoT Residue & Locked Scientific Invariants**
   - Strip internal session artifacts (`conversation://`, `<thought>`, `Step N: TODO`, `[INTERNAL PLAN]`) via `clean-cot`.
   - Lock every numerical value, unit, p-value, DOI, and `\cite{...}` / `[Author2024]` token across polishing passes (`before_tokens == after_tokens`).
3. **Quantitative 6-Metric Hard Gate (`prose_deai_audit`)**
   - Every multi-paragraph English SCI draft must satisfy:
     - `em_dashes == 0` (no `—` or `--` parenthetical interruptions in prose);
     - `prose_var_symbols == 0` (keep `C_kao` style code symbols inside equations/headers, use plain terms in prose);
     - `ordinal_templates == 0` (no `First, ... Second, ... Third/Finally, ...` Discussion chains; link paragraphs via causal mechanisms);
     - `discussion_consistent_with <= 1`;
     - `outline_artifacts == 0` (no `3.2.1` deep subheadings or `**Bold-Colon:**` paragraph openers unless required by venue);
     - `textbook_table_notes == 0` (use concise `a, b` superscript footnotes, never `*Note:` essays or apologetic unmeasured-variable catalogs).
