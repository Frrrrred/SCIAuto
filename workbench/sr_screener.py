"""Clean-Room MIT Systematic Review Dual-Screener, Cohen's Kappa & PRISMA 2020 Engine (`workbench/sr_screener.py`)."""
from __future__ import annotations

import csv
import io
import re


def parse_bibliographic_records(raw_text: str) -> list[dict]:
    src = str(raw_text or "").strip()
    if not src:
        return []
    # 1. RIS / PubMed .nbib tag format (`TY  - ` / `PMID- ` / `TI  - `)
    if re.search(r"(?m)^(?:TY\s+-|PMID-\s+|TI\s+-)", src):
        records: list[dict] = []
        cur: dict[str, str] = {}
        for line in src.splitlines():
            s = line.strip()
            if s.startswith("ER  -") or (not s and cur.get("title") and "PMID-" in src):
                if cur.get("title"):
                    records.append(cur)
                cur = {}
                continue
            m = re.match(r"^([A-Z0-9]{2,4})\s*-\s*(.*)$", line)
            if m:
                tag, val = m.group(1).strip(), m.group(2).strip()
                if tag in ("TI", "T1", "BTI"):
                    cur["title"] = (cur.get("title", "") + " " + val).strip()
                elif tag in ("AB", "N2"):
                    cur["abstract"] = (cur.get("abstract", "") + " " + val).strip()
                elif tag in ("DO", "LID") and "10." in val:
                    cur["doi"] = val.split()[0]
                elif tag == "PY":
                    cur["year"] = val[:4]
        if cur.get("title"):
            records.append(cur)
        return records

    # 2. CSV fallback
    reader = csv.DictReader(io.StringIO(src))
    out = []
    for row in reader:
        low_map = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
        title = low_map.get("title") or low_map.get("ti") or ""
        if title:
            out.append(
                {
                    "title": title,
                    "abstract": low_map.get("abstract") or low_map.get("ab") or "",
                    "doi": low_map.get("doi") or "",
                    "year": low_map.get("year") or "",
                }
            )
    return out


def compute_cohens_kappa(decisions_a: list[bool], decisions_b: list[bool]) -> float:
    n = min(len(decisions_a), len(decisions_b))
    if n == 0:
        return 1.0
    agree = sum(1 for a, b in zip(decisions_a[:n], decisions_b[:n]) if a == b)
    p_o = agree / n
    a_pos = sum(1 for a in decisions_a[:n] if a) / n
    b_pos = sum(1 for b in decisions_b[:n] if b) / n
    p_e = a_pos * b_pos + (1.0 - a_pos) * (1.0 - b_pos)
    if abs(1.0 - p_e) < 1e-9:
        return 1.0 if p_o >= 0.999 else 0.0
    return round((p_o - p_e) / (1.0 - p_e), 4)


def run_systematic_screening(
    *,
    ris_or_csv_text: str,
    inclusion_keywords: list[str] | tuple[str, ...],
    exclusion_keywords: list[str] | tuple[str, ...] = (),
    fulltext_by_doi: dict[str, str] | None = None,
    fulltext_exclusion_keywords: list[str] | tuple[str, ...] = (),
    rule_sets=None,
) -> dict:
    """3-stage funnel: title/abstract dual screening -> full-text eligibility -> included.

    Every excluded record carries the stage and the reason (the matched exclusion keyword, missing inclusion
    criteria, or missing full text). `fulltext_by_doi` supplies full texts for stage 2; records that pass stage 1
    but have no full text stay `awaiting_fulltext` instead of being silently included.
    """
    raw_records = parse_bibliographic_records(ris_or_csv_text)
    seen_keys: set[str] = set()
    deduped: list[dict] = []
    duplicates_removed = 0
    for r in raw_records:
        key = (r.get("doi") or "").lower() or re.sub(r"\W+", "", r.get("title", "").lower())
        if key and key in seen_keys:
            duplicates_removed += 1
            continue
        if key:
            seen_keys.add(key)
        deduped.append(r)

    inc_kws = [str(k).strip().casefold() for k in (inclusion_keywords or ()) if str(k).strip()]
    exc_kws = [str(k).strip().casefold() for k in (exclusion_keywords or ()) if str(k).strip()]

    # Screener A (high-sensitivity title + abstract matcher) vs Screener B (strict specificity >=2 criteria or title match)
    dec_a: list[bool] = []
    dec_b: list[bool] = []
    screened_rows: list[dict] = []
    conflicts = 0
    included = 0
    excluded_by_criteria = 0

    for idx, rec in enumerate(deduped, 1):
        hay = f"{rec.get('title', '')} {rec.get('abstract', '')}".casefold()
        title_low = rec.get("title", "").casefold()
        has_exc = any(ek in hay for ek in exc_kws)
        inc_hits = [ik for ik in inc_kws if ik in hay]

        vote_a = (len(inc_hits) >= 1) and not has_exc
        vote_b = ((len(inc_hits) >= 2) or (len(inc_hits) == 1 and inc_hits[0] in title_low)) and not has_exc
        rule_votes=[]
        if rule_sets is not None:
            if not isinstance(rule_sets,list) or len(rule_sets)!=2:
                raise ValueError("请提供两套具名筛选规则")
            def apply_rule(rule):
                inc=[str(k).casefold() for k in rule["include"]]
                exc=[str(k).casefold() for k in rule.get("exclude",[])]
                hits=[k for k in inc if k and k in hay]
                exclusions=[k for k in exc if k and k in hay]
                rule_votes.append(dict(rule=rule.get("id",str(len(rule_votes)+1)),included=hits,excluded=exclusions,
                                       reason="excluded: "+", ".join(exclusions) if exclusions else "" if hits else "no inclusion criterion matched"))
                return bool(hits) and not exclusions
            vote_a,vote_b=map(apply_rule,rule_sets)
            inc_hits=list(dict.fromkeys(k for r in rule_votes for k in r["included"]))
            has_exc=any(r["excluded"] for r in rule_votes)
        dec_a.append(vote_a)
        dec_b.append(vote_b)

        if vote_a and vote_b:
            final = "include"
            included += 1
        elif not vote_a and not vote_b:
            final = "exclude"
            excluded_by_criteria += 1
        else:
            final = "conflict_needs_adjudication"
            conflicts += 1

        exc_hit = next((ek for ek in exc_kws if ek in hay), "")
        reason = f"exclusion keyword: {exc_hit}" if exc_hit else ("no inclusion criterion matched" if not inc_hits else "")
        if rule_votes:reason=" | ".join(f"{r['rule']}: {r['reason']}" for r in rule_votes if r["reason"])
        screened_rows.append(
            {
                "index": idx,
                "title": rec.get("title", ""),
                "doi": rec.get("doi", ""),
                "publicationStatus": publication_status(rec),
                "screenerA": vote_a,
                "screenerB": vote_b,
                "matchedInclusion": inc_hits,"ruleVotes":rule_votes,
                "excludedFlag": has_exc,
                "decision": final,
                "stage": "title_abstract",
                "exclusionReason": reason if final == "exclude" else "",
            }
        )

    kappa = compute_cohens_kappa(dec_a, dec_b)

    # Stage 2: full-text eligibility for records that passed title/abstract screening.
    ft_map = {str(k).lower(): str(v) for k, v in (fulltext_by_doi or {}).items()}
    ft_exc = [str(k).strip().casefold() for k in (fulltext_exclusion_keywords or ()) if str(k).strip()]
    ft_assessed = ft_excluded = awaiting = final_included = 0
    if fulltext_by_doi is not None:
        for row in screened_rows:
            if row["decision"] != "include":
                continue
            body = ft_map.get(str(row["doi"]).lower())
            if body is None:
                row.update(decision="awaiting_fulltext", stage="fulltext")
                awaiting += 1
                continue
            ft_assessed += 1
            hit = next((k for k in ft_exc if k in body.casefold()), "")
            if hit:
                row.update(decision="exclude", stage="fulltext", exclusionReason=f"full-text exclusion: {hit}")
                ft_excluded += 1
            else:
                row.update(stage="fulltext")
                final_included += 1
    else:
        final_included = included

    reasons: dict[str, int] = {}
    for row in screened_rows:
        if row.get("exclusionReason"):
            reasons[row["exclusionReason"]] = reasons.get(row["exclusionReason"], 0) + 1
    return {
        "ok": True,
        "cohensKappa": kappa,"protocol":"screening-rules/v1","reviewerType":"keyword_rules","independentReviewers":0,
        "rules":rule_sets or [{"include":inc_kws,"exclude":exc_kws,"mode":"sensitive"},{"include":inc_kws,"exclude":exc_kws,"mode":"specific"}],
        "prisma2020": {
            "identified": len(raw_records),
            "duplicatesRemoved": duplicates_removed,
            "screened": len(deduped),
            "excluded": excluded_by_criteria,
            "conflictsForAdjudication": conflicts,
            "fullTextAssessed": ft_assessed,
            "fullTextExcluded": ft_excluded,
            "awaitingFullText": awaiting,
            "included": final_included,
        },
        "exclusionReasons": reasons,
        "preprints": sum(1 for r in screened_rows if r["publicationStatus"] == "preprint"),
        "records": screened_rows,
    }


_PREPRINT_DOI_PREFIXES = ("10.48550/", "10.1101/", "10.21203/", "10.20944/", "10.26434/", "10.31234/", "10.36227/")


def publication_status(rec: dict) -> str:
    """`preprint` for arXiv/bioRxiv/medRxiv/Research Square/Preprints.org/ChemRxiv/PsyArXiv/TechRxiv DOIs, else `peer_reviewed_or_unknown`."""
    doi = str(rec.get("doi") or "").lower()
    venue = str(rec.get("journal") or rec.get("source") or "").lower()
    if doi.startswith(_PREPRINT_DOI_PREFIXES) or any(v in venue for v in ("arxiv", "biorxiv", "medrxiv", "chemrxiv", "preprint")):
        return "preprint"
    return "peer_reviewed_or_unknown"
