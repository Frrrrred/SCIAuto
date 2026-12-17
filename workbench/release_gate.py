"""Clean-Room MIT Pre-Submission `ReleaseGateValidator` (`workbench/release_gate.py`).

Enforces 5-tier claim provenance (`sciauto-claim-release-gate` / Scientify release gate):
- `verified_experiment`, `verified_literature`, `analytical_derivation`, `bounded_assumption`, `simulator`
- Hard rule 1: `simulator`-tier claims are STRICTLY FORBIDDEN inside the Abstract (`\\begin{abstract}` / `## Abstract`).
- Hard rule 2: Every entry in `figures_manifest` must exist on disk and match its recorded SHA-256 (`mtime_ns` + `sha256` staleness check).
- Hard rule 3: Unresolved integrity violations block final prose humanization (`strict_integrity=True`) and `release` contract completion.
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import re

from workbench import integrity_gates, manuscript_scope
from sciauto.json_codec import strict_loads

ALLOWED_CLAIM_TIERS = frozenset(
    {
        "verified_experiment",
        "verified_literature",
        "analytical_derivation",
        "bounded_assumption",
        "simulator",
    }
)

_ABSTRACT_TEX_RE = re.compile(r"\\begin\{abstract\}([\s\S]*?)\\end\{abstract\}", flags=re.I)
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6}|=+)(?=[ \t]|\r?$)([^\n]*)", re.M)


def _abstracts(text):
    sections = [m[1].casefold() for m in _ABSTRACT_TEX_RE.finditer(text)]
    active = None
    for heading in _HEADING_RE.finditer(text):
        if active is not None:
            if len(heading[1]) > len(active[1]):
                continue
            sections.append(text[active.end():heading.start()].casefold())
            active = None
        title = heading[2].strip()
        if heading[1].startswith("#"):
            title = re.sub(r"(?<=[ \t])#+$", "", title).rstrip()
        if title.casefold() in ("abstract", "摘要"):
            active = heading
    if active is not None:
        sections.append(text[active.end():].casefold())
    return sections


def _clean_string(value):
    return value.strip() if isinstance(value, str) else ""


def _contribution_type(item):
    return _clean_string(item.get("type")) if isinstance(item, dict) else ""


def _verify_figure(raw, suffix):
    """Validate bounded content without resolving external references or rendering markup."""
    if suffix == ".svg":
        from xml.etree.ElementTree import fromstring
        root = fromstring(raw)
        drawables = {"circle", "ellipse", "image", "line", "path", "polygon", "polyline",
                     "rect", "text", "use", "foreignObject"}
        if root.tag.rsplit("}", 1)[-1] == "svg" and any(
                node.tag.rsplit("}", 1)[-1] in drawables for node in root.iter()):
            return
        raise ValueError("无绘图元素")
    if suffix == ".pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
        try:
            if raw.startswith(b"%PDF-") and len(PdfReader(BytesIO(raw), strict=True).pages):
                return
        except PyPdfError as exc:
            raise ValueError("无效 PDF") from exc
        raise ValueError("无 PDF 页面")
    _verify_raster(raw, suffix)


def _verify_raster(raw, suffix):
    fmt = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".tif": "TIFF", ".tiff": "TIFF"}.get(suffix)
    if not fmt:
        raise ValueError("未知的图件格式")
    from PIL import Image
    try:
        with Image.open(BytesIO(raw), formats=[fmt]) as image:
            if image.width * image.height > Image.MAX_IMAGE_PIXELS:
                raise ValueError("解码像素数超过限制")
            image.verify()
        with Image.open(BytesIO(raw), formats=[fmt]) as image:
            image.load()
    except Image.DecompressionBombError as exc:
        raise ValueError("解码像素数超过限制") from exc


def _figure_digest(figure):
    expected, mtime = figure.get("sha256"), figure.get("mtimeNs")
    if mtime is not None and not re.fullmatch(r"[0-9]{1,20}", str(mtime)):
        return None
    if isinstance(expected, str) and re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        return expected.lower()


def _check_figure_bytes(raw, suffix, name, violations):
    try:
        _verify_figure(raw, suffix)
    except ImportError:
        violations.append(dict(code="figure_verifier_unavailable", path=name, detail="当前环境缺少此图件的格式校验组件"))
    except (OSError, SyntaxError, ValueError, KeyError, IndexError, TypeError, OverflowError, RecursionError):
        violations.append(dict(code="invalid_figure", path=name, detail="图件内容损坏、不完整或格式不支持"))


def _figure_snapshot(ws, name, read):
    from . import manuscript_io
    path, rel = manuscript_io.check_path(ws, name, write=False)
    raw = read(rel) if read else manuscript_io.snapshot(path, rel, "figure-version")[0]
    if not isinstance(raw, bytes):
        raise ValueError("缺少图件内容")
    return path, raw


def _audit_figure(ws, figure, name, read, assets, violations):
    expected = _figure_digest(figure)
    if not expected:
        violations.append(dict(code="figure_evidence_missing", path=name, detail="图件摘要或时间戳无效"))
        return
    try:
        path, raw = _figure_snapshot(ws, name, read)
        assets[name] = manuscript_scope.digest(raw)
        if assets[name] != expected:
            violations.append(dict(code="figure_sha256_stale", path=name, detail="图件与登记版本不符"))
            mtime = figure.get("mtimeNs")
            if not read and mtime is not None and path.stat().st_mtime_ns != int(mtime):
                violations.append(dict(code="figure_mtime_stale", path=name, detail="图件时间戳与内容均已改变"))
            return
    except FileNotFoundError:
        violations.append(dict(code="figure_missing", path=name, detail="登记图件不存在"))
        return
    except (OSError, ValueError):
        violations.append(dict(code="figure_path_invalid", path=name, detail="无法读取已授权的图件版本"))
        return
    _check_figure_bytes(raw, path.suffix.lower(), name, violations)


def _audit_figures(ws, figures, read, violations):
    """Bind review and validation to the same authorized bytes, including staged outputs."""
    assets = {}
    for figure in figures:
        name = figure.get("path") if isinstance(figure, dict) else None
        if not ws or not isinstance(name, str) or not name.strip():
            violations.append(dict(code="figure_evidence_missing", detail="图件缺少有效的工程或路径"))
            continue
        if name in assets:
            violations.append(dict(code="duplicate_figure", path=name, detail="图件路径重复"))
            continue
        assets[name] = None
        _audit_figure(ws, figure, name, read, assets, violations)
    return assets


def _nonblank(value):
    return bool(_clean_string(value))


def _confirmed(row, decision):
    return row.get("decision") == decision and _nonblank(row.get("reason"))


def _body_review(scope, ctx):
    version = scope["version"]
    history = manuscript_scope.reviews(ctx, version)
    previous = manuscript_scope.reviews(ctx, version, scope["entry"]) if scope["entry"] else []
    decisions = {row["subject"]: row for row in history}
    passages = [dict(text=t, subject="passage:" + manuscript_scope.identity(t)) for t in scope["unreviewed"]]
    pending = [p["text"] for p in passages if not _confirmed(decisions.get(p["subject"], {}), "excluded")]
    return dict(scope, pending=pending, decisions=decisions, history=history, priorVersions=previous, passages=passages)


def _theory_exemption(frozen):
    return frozen.get("studyType") == "theory" and _nonblank(frozen.get("noFiguresReason"))


def _frozen_theory(ws, protocol, resolver):
    if not isinstance(protocol, dict) or not _nonblank(protocol.get("path")):
        return False
    if not ws or not resolver:
        return False
    from . import manuscript_io
    try:
        raw = manuscript_io.preview(ws, protocol["path"], "release-protocol")[2]
        if manuscript_scope.digest(raw) != protocol.get("sha256"):
            return False
        frozen = strict_loads(raw)
        return (isinstance(frozen, dict) and _theory_exemption(frozen) and resolver(protocol) is True)
    except (ValueError, OSError, AttributeError):
        return False


def _audit_inventory(text, claims, contributions, figures, pending, waived, violations):
    if pending:
        violations.append(dict(code="body_inventory_incomplete", detail="正文含未登记主张或待说明的排除项"))
    if not text.strip():
        violations.append(dict(code="manuscript_missing", detail="缺少待审的正文版本"))
    if not claims:
        violations.append(dict(code="claim_inventory_missing", detail="缺少逐条主张清单"))
    if not contributions:
        violations.append(dict(code="contribution_inventory_missing", detail="缺少贡献类型及范围"))
    if not figures and not waived:
        violations.append(dict(code="figure_inventory_missing", detail="缺少图件清单或适用的事前豁免依据"))


def _derivation_verified(ws, ref, files, read):
    if not isinstance(ref, dict) or not _nonblank(ref.get("locator")) or not _nonblank(ref.get("path")):
        return False
    from . import manuscript_io
    try:
        path, rel = manuscript_io.check_path(ws, ref["path"], write=False)
        # A proof inside the reviewed manuscript must belong to the same revision, even when staged.
        raw = read(rel) if read and rel in files else manuscript_io.snapshot(path, rel, "release-evidence")[0]
        digest = manuscript_scope.digest(raw)
        return digest == ref.get("sha256") and digest == files.get(rel, digest) and ref["locator"] in raw.decode("utf8")
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _experiment_error(item, resolver):
    result = resolver(item.get("evidence")) if resolver else None
    status = result.get("status") if isinstance(result, dict) else None
    if status not in ("metric_match", "metric_mismatch"):
        return status if _nonblank(status) else "缺少可回查实验回执"
    if status != item.get("evidenceStatus", "metric_match"):
        return status
    # A declared negative replication is valid, but it must agree with the measured verdict.
    if "resultMatch" in result and result["resultMatch"] is not (status == "metric_match"):
        return "实测回执的状态与判定不一致"


def _check_provenance(item, cid, tier, sources, review, ws, resolver, read):
    if tier == "verified_experiment":
        error = _experiment_error(item, resolver)
        if error:
            return dict(code="experiment_evidence_missing", claimId=cid, detail=error)
    elif tier == "verified_literature":
        row = review["decisions"].get("claim:" + cid, {})
        if not sources.get(cid) or not _confirmed(row, "supports"):
            return dict(code="literature_relation_unverified", claimId=cid,
                        detail="来源待核或研究者尚未确认支持关系：" + str(row.get("decision", "uncertain")))
    elif tier == "analytical_derivation":
        if not _derivation_verified(ws, item.get("evidence"), review["files"], read):
            return dict(code="claim_source_missing", claimId=cid, detail="需有效的来源版本和文内定位")
    elif tier not in ALLOWED_CLAIM_TIERS:
        return dict(code="invalid_claim_tier", claimId=cid,
                    detail=f"Claim `{cid}` has unrecognized provenance tier `{tier}` (must be one of {sorted(ALLOWED_CLAIM_TIERS)}).")


def _check_binding(item, cid, tier, text, abstracts, violations):
    phrase = item.get("text")
    if not _nonblank(phrase):
        violations.append(dict(code="claim_text_missing", claimId=cid, detail="主张缺少文本"))
        phrase = ""
    else:
        phrase = phrase.strip()
        if phrase not in text:
            violations.append(dict(code="claim_text_unbound", claimId=cid, detail="主张未定位到当前稿件"))
    if tier == "simulator" and (item.get("inAbstract") or phrase and any(phrase.casefold() in a for a in abstracts)):
        violations.append(dict(code="simulator_claim_in_abstract_forbidden", claimId=cid,
                               detail=f"Simulator-only claim `{cid}` is forbidden in the Abstract without real empirical validation."))


def _abstract_prose(abstracts, violations):
    if any(v["code"] == "simulator_claim_in_abstract_forbidden" for v in violations):
        return
    if any(re.search(r"\bsimulator\b", text) and re.search(r"\b(?:proves?|clinical\s+survival)\b", text)
           for text in abstracts):
        violations.append(dict(code="simulator_claim_in_abstract_forbidden", claimId="abstract_prose",
                               detail="Abstract asserts clinical/definitive proof directly from a simulator run."))


def _claim_figures(links, cid, declared, stale, violations):
    if not isinstance(links, list) or any(not isinstance(p, str) or p not in declared for p in links):
        violations.append(dict(code="claim_figure_missing", claimId=cid, detail="主张引用了清单之外的图件"))
    if isinstance(links, list) and any(isinstance(p, str) and p in stale for p in links):
        violations.append(dict(code="claim_figure_stale", claimId=cid, detail="引用图件已失效"))


def _audit_claims(ws, claims, text, review, resolver, read, violations):
    registered = {}
    abstracts = _abstracts(text)
    stale = {v["path"] for v in violations if "path" in v}
    sources = {row["id"]: row["source"] for row in review["sources"] if isinstance(row["id"], str)}
    for item in claims:
        if not isinstance(item, dict):
            violations.append(dict(code="invalid_claim", detail="主张缺少结构化记录"))
            continue
        cid = _clean_string(item.get("id"))
        if not cid or cid in registered:
            violations.append(dict(code="claim_id_invalid", claimId=cid, detail="主张标识缺失或重复"))
        else:
            registered[cid] = item
        _claim_figures(item.get("figures", []), cid, review["figures"], stale, violations)
        tier = str(item.get("tier") or "").strip().lower()
        _check_binding(item, cid, tier, text, abstracts, violations)
        problem = _check_provenance(item, cid, tier, sources, review, ws, resolver, read)
        if problem:
            violations.append(problem)
    _abstract_prose(abstracts, violations)
    return registered


_EXPERIMENTAL_CONTRIBUTIONS = ("new_method", "empirical_finding", "new_benchmark")


def _check_contribution(item, registered):
    if not isinstance(item, dict):
        return dict(code="invalid_contribution", detail="贡献条目无效")
    bound = item.get("claimIds")
    if not isinstance(bound, list) or not bound or any(not isinstance(k, str) or k not in registered for k in bound):
        return dict(code="contribution_claim_missing", detail="贡献缺少可追溯的主张标识")
    if _contribution_type(item) in _EXPERIMENTAL_CONTRIBUTIONS:
        if any(registered[k].get("tier") != "verified_experiment" for k in bound):
            return dict(code="contribution_claim_missing", detail="实证贡献须关联稿件中已有实测回执的主张")


def _audit_contributions(text, contributions, registered, violations):
    for item in contributions:
        problem = _check_contribution(item, registered)
        if problem:
            violations.append(problem)
    alignment = check_contribution_alignment(text, contributions)
    violations.extend(alignment["violations"])
    gaps = find_evidence_gaps(text)
    for gap in gaps[:12]:
        violations.append(dict(code="quantitative_claim_without_evidence", sentence=gap,
                               detail="Quantitative claim has no citation, figure, table or equation locator."))
    return alignment["rows"], gaps


def _audit_integrity(ws, text, inputs, contributions, violations):
    integrity = integrity_gates.audit_seven_failure_modes(
        manuscript_text=text, code_text=inputs.get("codePath", ""), code_path=inputs.get("codeName", ""),
        code_language=inputs.get("codeLanguage", ""), run_meta=inputs.get("runMetaPath"), workspace=ws)
    integrity["sourceDigests"] = inputs.get("sourceDigests", {})
    reuse = _test_reuse_report(integrity["trialLog"], 1)
    violation = reuse.pop("violation")
    if violation:
        violations.append(violation)
    if integrity["findings"]:
        violations.append(dict(code="integrity_findings", detail="统计或方法学检查发现待处理项"))
    required = any(_contribution_type(c) in _EXPERIMENTAL_CONTRIBUTIONS for c in contributions)
    invalid = any(row["state"] not in ("valid", "missing", "no_signal")
                  for row in integrity["inputStatus"].values())
    if invalid or (required and not all(integrity["inputCoverage"].values())):
        violations.append(dict(code="integrity_inputs_missing", detail="统计核验输入缺失、无效或无法适用，请检查代码和运行资料"))
    return integrity, reuse


def validate_manuscript_release_gate(
    workspace_path: str | Path | None,
    *,
    manuscript_text: str = "",
    claim_inventory: list[dict] | tuple[dict, ...] = (),
    figures_manifest: list[dict] | tuple[dict, ...] = (),
    contributions: list[dict] | tuple[dict, ...] = (),
    protocol=None, evidence_resolver=None, protocol_resolver=None, review_ctx=None,
    manuscript_path=None, manifest_sha=None, document_reader=None, integrity_inputs=None,
) -> dict:
    ws = Path(workspace_path).resolve() if workspace_path is not None else None
    violations: list[dict] = []
    files = {}
    if manuscript_path:
        manuscript_text, files = manuscript_scope.document(ws, manuscript_path, read=document_reader)
    assets = _audit_figures(ws, figures_manifest, document_reader, violations)
    checked = sum(digest is not None for digest in assets.values())
    scope = manuscript_scope.review_scope(ws, manuscript_text, claim_inventory, assets, files,
                                           ctx=review_ctx, manifest_sha=manifest_sha)
    review = _body_review(scope, review_ctx)
    waived = (not figures_manifest and bool(contributions)
              and all(_contribution_type(c) == "theory" for c in contributions)
              and _frozen_theory(ws, protocol, protocol_resolver))
    _audit_inventory(manuscript_text, claim_inventory, contributions, figures_manifest, review["pending"], waived, violations)
    claims = _audit_claims(ws, claim_inventory, manuscript_text, review, evidence_resolver, document_reader, violations)
    alignment, gaps = _audit_contributions(manuscript_text, contributions, claims, violations)
    integrity, reuse = _audit_integrity(ws, manuscript_text, integrity_inputs or {}, contributions, violations)
    return {
        "ok": True, "integrity": integrity, "passed": not violations,
        "readiness": classify_readiness(violations), "bodyReview": review,
        "checkedClaims": len(claim_inventory), "checkedFigures": checked,
        "coverage": {"requiredClaims": max(1, len(claim_inventory)), "checkedClaims": len(claims),
                     "requiredFigures": max(int(not waived), len(figures_manifest)), "checkedFigures": checked,
                     "figuresNotApplicable": waived},
        "contributionAlignment": alignment, "testSetReuse": reuse, "evidenceGaps": gaps, "violations": violations,
    }


# Method-contribution alignment: what evidence each contribution type needs before release.
CONTRIBUTION_REQUIREMENTS = {
    "new_method": ("ablation", r"\bablat\w*|消融"), "new_method_baseline": ("baseline comparison", r"\bbaselines?\b|基线|state[- ]of[- ]the[- ]art|\bsota\b"),
    "new_dataset": ("datasheet, license and split description", r"\blicen[cs]e\b|datasheet|\bsplits?\b|许可|划分"),
    "new_benchmark": ("contamination / leakage check", r"contaminat\w*|leak\w*|decontamin\w*|污染|泄漏"),
    "theory": ("stated assumptions and proof", r"\bassum\w*|\bproof\b|\btheorem\b|\blemma\b|假设|证明|定理"),
    "empirical_finding": ("uncertainty (CI / std / seeds)", r"confidence interval|\bci\b|\bstd\b|standard deviation|±|\bseeds?\b|置信区间|标准差"),
    "system": ("efficiency measurement", r"latency|throughput|memory|wall[- ]clock|耗时|吞吐|显存"),
    "survey": ("search protocol", r"search (?:strategy|protocol|string)|inclusion criteria|prisma|检索策略|纳入标准"),
}
CONTRIBUTION_TYPES = ("new_method", "new_dataset", "new_benchmark", "theory", "empirical_finding", "system", "survey")


def _requirements(ctype):
    yield CONTRIBUTION_REQUIREMENTS[ctype]
    if ctype == "new_method":
        yield CONTRIBUTION_REQUIREMENTS["new_method_baseline"]


def check_contribution_alignment(manuscript_text: str, contributions) -> dict:
    text = str(manuscript_text or "")
    rows, violations = [], []
    for item in contributions or ():
        if not isinstance(item, dict):
            continue
        ctype = _contribution_type(item)
        if ctype not in CONTRIBUTION_TYPES:
            violations.append({"code": "unknown_contribution_type", "type": ctype, "detail": f"Use one of {list(CONTRIBUTION_TYPES)}."})
            continue
        needed = _requirements(ctype)
        missing = [label for label, rx in needed if not re.search(rx, text, flags=re.I)]
        rows.append({"type": ctype, "claim": str(item.get("claim") or ""), "missingEvidence": missing})
        violations.extend(dict(code="contribution_evidence_missing", type=ctype,
                               detail=f"`{ctype}` contribution lacks {label} in the manuscript.") for label in missing)
    return {"rows": rows, "violations": violations}


def audit_test_set_reuse(workspace: Path | None, *, max_test_evaluations: int = 1) -> dict:
    """Count distinct Autoresearch trials whose metric was computed on a test/holdout split."""
    ledger = integrity_gates.summarize_trials(workspace)
    del ledger["runMeta"]
    return _test_reuse_report(ledger, max_test_evaluations)


def _test_reuse_report(ledger, max_test_evaluations):
    trials, invalid = ledger["trials"], ledger["invalidLines"]
    violation = None
    if len(trials) > max_test_evaluations:
        violation = {
            "code": "test_set_reuse",
            "count": len(trials),
            "detail": f"The test/holdout split was evaluated in {len(trials)} trials; reported test results are optimistically biased.",
        }
    if not violation and (invalid or ledger.get("inconsistentState")):
        violation = {"code": "trial_log_invalid", "detail": "请核查实验日志与评分记录是否完整且一致。"}
    return {**ledger, "testEvaluations": len(trials), "violation": violation}


_QUANT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|×|x\b|fold|倍|个百分点)|\bp\s*[<=≤]\s*0?\.\d+|\d+(?:\.\d+)?\s*(?:ms|s|GB|MB|dB|K|nm|Å)\b", re.I)
_EVIDENCE_MARK_RE = re.compile(
    r"\[[0-9,\s\-–]+\]|\\cite\w*\{|\\ref\{|\(?(?:Fig(?:ure)?|Tab(?:le)?|Eq|Sec(?:tion)?|Appendix|图|表|式)\.?\s*\S|et al\.|\b[A-Z][a-z]+\s*\(?(?:19|20)\d{2}\)?|doi\.org|\bDOI\b|\[[A-Z][A-Za-z]+\d{4}[a-z]?\]"
)
_SENT_RE = re.compile(r"(?<=[.!?。！？])\s+|\n+")


def find_evidence_gaps(text: str) -> list[str]:
    """Quantitative sentences that cite no source, figure, table or equation."""
    out = []
    for sent in _SENT_RE.split(str(text or "")):
        s = sent.strip()
        if len(s) < 12 or s.startswith(("#", "\\begin", "\\end")):
            continue
        if _QUANT_RE.search(s) and not _EVIDENCE_MARK_RE.search(s):
            out.append(s[:300])
    return out


_SEVERE = {"simulator_claim_in_abstract_forbidden", "figure_sha256_stale", "figure_missing", "figure_mtime_stale",
           "invalid_figure", "figure_path_invalid", "duplicate_figure", "figure_verifier_unavailable", "test_set_reuse"}
_EVIDENCE = {"literature_relation_unverified","body_inventory_incomplete","integrity_findings","integrity_inputs_missing","contribution_evidence_missing", "quantitative_claim_without_evidence", "manuscript_missing", "claim_inventory_missing", "contribution_inventory_missing", "figure_inventory_missing", "experiment_evidence_missing", "claim_source_missing", "figure_evidence_missing", "claim_figure_stale", "claim_text_missing"}


def classify_readiness(violations: list[dict]) -> str:
    """ready / ready_with_caveats / needs_evidence / needs_revision / not_ready."""
    codes = [v.get("code") for v in violations]
    severe = sum(1 for c in codes if c in _SEVERE)
    evidence = sum(1 for c in codes if c in _EVIDENCE)
    if not codes:
        return "ready"
    if severe >= 3 or "test_set_reuse" in codes or "trial_log_invalid" in codes:
        return "not_ready"
    if severe:
        return "needs_revision"
    if evidence:
        return "needs_evidence"
    return "ready_with_caveats"
