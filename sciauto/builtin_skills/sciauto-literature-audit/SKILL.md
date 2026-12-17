---
name: sciauto-literature-audit
description: Multi-source open-access literature retrieval, L1-L3 claim-to-source locator entailment verification, secondary-citation blocking, and reproducible screening decisions.
license: MIT
domain: literature
version: 1.2.0
author: SCIAuto Open Source
---

# Literature Synthesis, L3 Citation Entailment & Scholar Evaluation

## When to Activate
Use when conducting reproducible literature reviews, auditing manuscript bibliographies, checking whether cited papers genuinely support attributed quantitative claims, or comparing study inclusion criteria.

## Verification Hierarchy

1. **Multi-Source Retrieval**
   - Start with the project library. Use `paper_search` for uncovered questions. Choose sources by field and record search terms, dates, filters, identifiers and per-source attempts.
   - In SCIAuto, look up each missing tool by exact name with `sciauto_find_tools`, then use `sciauto_call_tool` with `tool_name` and `arguments` matching the returned schema. For example, request `{"tool_name":"paper_search","arguments":{"query":"machine learning","sources":["crossref","openalex","arxiv"]}}` for this public topic. Use only public search terms and respect each permission prompt. Report unavailable tools or blocked sources explicitly.
   - Inspect `coverage.status` and `coverage.attempts` before drawing conclusions. Keep failed, unsupported, truncated and unverified searches separate from confirmed zero hits. Retain papers without a DOI for identity review using other stable identifiers.
   - Follow `paper_citation_graph` in both directions for the closest papers. Record the source OpenAlex ID, direction, returned IDs, missing IDs and coverage. A partial or unknown response leaves the search open. A complete graph describes this provider and query only.
   - Read the primary text before assessing novelty or support. If the text is unavailable, record the missing evidence and keep the paper pending.
2. **L1 Metadata & Hallucination Gate**
   - Cross-check `DOI`, `title`, `authors`, `year`, `journal`, `volume`, and `pages/article-number` (`citation_verify`). Never guess missing BibTeX fields.
3. **L3 Claim-to-Source Locator Entailment & Zero Secondary Citations**
   - Every empirical or theoretical attribution must carry a verbatim `source_excerpt` and concrete `locator` (`Section`, `Page`, `Table`, `Figure`, or `Equation`).
   - Block secondary citations (`as cited in`, `转引自`); retrieve and inspect the primary source directly.
   - Flag `contradicted_numeric` immediately when manuscript numbers diverge from the primary table or text.
4. Record the screening protocol, paper identifier and both rule votes. Preserve disagreements for adjudication. For scoring a paper, use the sciauto-scholar-peer-review protocol and carry its paper identifier and excerpt version into the synthesis.

为需投稿的文献论断保留论文标识、原文版本、段落锚点及逐字摘录。把支持、反驳、无关和待判读的关系交给研究者确认。仅能定位的摘录保留为待审。
