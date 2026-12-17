"""Clean-Room MIT Scientific Integrity, AST Data-Flow Leakage Audit, and Polarity-Aware L3 Entailment Gates."""
from __future__ import annotations
import logging

import ast
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import time

from sciauto.fs_atomic import read_json_state
from sciauto.json_codec import strict_loads

SECONDARY_CITATION_RE = re.compile(
    r"\b(?:as\s+cited\s+in|quoted\s+in|cited\s+by|following\s+the\s+secondary\s+account\s+in)\b|转引自|引自[^\n。；]{1,20}转述",
    flags=re.I,
)
# Keep the unit case (mW and MW differ). Avoid reading "s" in "10 samples" as seconds.
_UNIT = r"(?:[pnumμkMGT]?(?:m|s|g|L|mol|K|Hz|Pa|eV|V|W|A|J|N)|°[CF]|%|Å|埃)"
NUMERIC_QUANTITY_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)"
    rf"(?:\s*({_UNIT}(?:/{_UNIT})?)(?![A-Za-z]))?"
)


def _quantities(text: str) -> set[tuple]:
    """Match reported magnitudes exactly, without assuming unit conversions."""
    normalized = text.replace("−", "-").replace("％", "%").replace("µ", "μ")
    quantities = set()
    for number, unit in NUMERIC_QUANTITY_RE.findall(normalized):
        try:
            number = Decimal(number)
        except InvalidOperation:  # Preserve out-of-range exponents as literal tokens.
            pass
        quantities.add((number, unit))
    return quantities


_SPLIT_FUNCS = frozenset({"train_test_split", "KFold", "StratifiedKFold", "GroupKFold", "TimeSeriesSplit", "random_split"})
_FIT_METHODS = frozenset({"fit", "fit_transform"})
_PREPROC_CLASSES = frozenset(
    {
        "StandardScaler",
        "MinMaxScaler",
        "RobustScaler",
        "MaxAbsScaler",
        "Normalizer",
        "PowerTransformer",
        "QuantileTransformer",
        "SimpleImputer",
        "KNNImputer",
        "PCA",
        "TruncatedSVD",
        "SelectKBest",
        "CountVectorizer",
        "TfidfVectorizer",
    }
)
_EN_NEG_RE = re.compile(
    r"\b(?:not|no|never|neither|nor|without|failed\s+to|did\s+not|does\s+not|do\s+not|cannot|lack(?:ed|s)?|insignificant|non-significant)\b",
    flags=re.I,
)
_ZH_NEG_RE = re.compile(r"(?:未见|未能|并未|没有|未达|不显著|无显著|未显著|无法|并未实现|未降低|未提升)")


def _call_func_name(call: ast.Call) -> tuple[str, str]:
    """Return `(receiver_name, attr_or_func_name)` for an AST Call."""
    fn = call.func
    if isinstance(fn, ast.Name):
        return "", fn.id
    if isinstance(fn, ast.Attribute):
        recv = fn.value.id if isinstance(fn.value, ast.Name) else ""
        return recv, fn.attr
    return "", ""


def _is_row_count(node: ast.AST) -> bool:
    counters = {"dropped", "excluded", "removed", "n_before", "n_after", "raw_n", "剔除", "缺失"}
    return (isinstance(node, ast.Call) and _call_func_name(node)[1] == "len"
            or isinstance(node, ast.Attribute) and node.attr == "shape"
            or isinstance(node, ast.Name) and node.id.lower() in counters)


def _stmt_mentions_row_count(stmts: list[ast.stmt]) -> bool:
    for st in stmts:
        for node in ast.walk(st):
            if not isinstance(node, ast.Call):
                continue
            receiver, func = _call_func_name(node)
            if func != "print" and receiver not in ("logger", "logging"):
                continue
            if any(_is_row_count(sub) for sub in ast.walk(node)):
                return True
    return False


def _analysis_steps(stmts):
    # A call consumes its arguments first. In particular split(transform(X))
    # fits on the entire input, even when both calls share one statement.
    pending = [(node, False) for node in reversed(stmts)]
    while pending:
        node, visited = pending.pop()
        if visited:
            yield node
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if isinstance(node, (ast.Call, ast.Assign)):
                pending.append((node, True))
            pending.extend((child, False) for child in reversed(list(ast.iter_child_nodes(node))))


def _partition_assignment(node, preprocessors):
    names = [n.id for target in node.targets for n in ast.walk(target) if isinstance(n, ast.Name)]
    if isinstance(node.value, ast.Call) and _call_func_name(node.value)[1] in _PREPROC_CLASSES:
        preprocessors.update(names)
    # Keep custom split functions and manual indexing as warning signals.
    # Placeholder names alone cannot suppress a later leakage finding.
    return (any("train" in name.lower() for name in names)
            and any("test" in name.lower() for name in names)
            and any(isinstance(part, (ast.Subscript, ast.Call)) for part in ast.walk(node.value)))


def _fits_preprocessor(call, receiver, method, preprocessors):
    if method not in _FIT_METHODS:
        return False
    if method == "fit_transform" or receiver in preprocessors:
        return True
    owner = getattr(call.func, "value", None)
    return isinstance(owner, ast.Call) and _call_func_name(owner)[1] in _PREPROC_CLASSES


def _analyze_stmt_sequence(exec_stmts: list[ast.stmt]) -> tuple[bool, bool, bool, bool]:
    has_split_seen = fitted_before_split = dropna_seen = split_call = False
    preproc_vars: set[str] = set()
    for sub in _analysis_steps(exec_stmts):
        if isinstance(sub, ast.Assign):
            if _partition_assignment(sub, preproc_vars):
                has_split_seen = True
            continue
        recv, fname = _call_func_name(sub)
        if fname in _SPLIT_FUNCS:
            has_split_seen = split_call = True
        if fname == "dropna" or (fname == "replace" and "inf" in ast.unparse(sub)):
            dropna_seen = True
        if not has_split_seen and _fits_preprocessor(sub, recv, fname, preproc_vars):
            fitted_before_split = True
    return has_split_seen, fitted_before_split, dropna_seen, split_call


def _analysis_blocks(tree: ast.Module):
    """Only a top-level synchronous main shares the module's analysis sequence."""
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    top_stmts = [s for s in tree.body if not isinstance(s, (*functions, ast.ClassDef))]
    mains = [s for s in tree.body if isinstance(s, ast.FunctionDef) and s.name == "main"]
    for node in mains:
        top_stmts.extend(node.body)
    if top_stmts:
        yield top_stmts
    for node in ast.walk(tree):
        if isinstance(node, functions) and node not in mains:
            yield node.body


def _analyze_python_ast(tree: ast.Module) -> tuple[list[dict], set[str]]:
    findings: list[dict] = []
    applicable = set()
    saw_dropna_unlogged = False
    saw_leakage = False
    for stmts in _analysis_blocks(tree):
        has_split, fitted_pre, dropna, split_call = _analyze_stmt_sequence(stmts)
        leakage = has_split and fitted_pre
        if dropna:
            applicable.add("silent_nan_or_inf_drop")
            if not _stmt_mentions_row_count(stmts):
                saw_dropna_unlogged = True
        # A variable-name heuristic may flag leakage but cannot by itself establish coverage.
        if split_call or leakage:
            applicable.add("train_test_split_leakage")
        if leakage:
            saw_leakage = True

    if saw_dropna_unlogged:
        findings.append(
            {
                "mode": "silent_nan_or_inf_drop",
                "severity": "high",
                "detail": "Detected `.dropna()` / `inf` filtering without logging before/after sample size (`N`) or exclusion counts.",
                "remediation": "Log raw N, excluded N, and explicit exclusion criteria before dropping observations.",
            }
        )

    if saw_leakage:
        findings.append(
            {
                "mode": "train_test_split_leakage",
                "severity": "critical",
                "detail": "Preprocessor `.fit()` / `.fit_transform()` executes on full dataset prior to train/test partitioning.",
                "remediation": "Partition train/validation/test first, fit transformers strictly on train, and apply `.transform()` to validation/test.",
            }
        )

    return findings, applicable


_TEST_SPLIT_RE = re.compile(r"(?<![a-z])test(?![a-z])|holdout|测试集|留出集", re.I)


def summarize_trials(workspace: Path | None) -> dict:
    """Read the ledger once for both integrity checks and holdout reuse."""
    trials, invalid, summary = {}, [], {}
    result = {"trials": [], "invalidLines": invalid, "runMeta": summary}
    if workspace is None:
        return result
    path = Path(workspace) / ".sciauto" / "autoresearch.jsonl"
    try:
        state = read_json_state(path.with_name("autoresearch_state.json"), dict)
    except ValueError:
        state = {}
        result["inconsistentState"] = True
    if path.is_symlink():
        raise PermissionError("实验日志不能指向符号链接")
    try:
        stream = path.open("rb")
    except FileNotFoundError:
        if state.get("ledgerBytes"):
            result["inconsistentState"] = True
        return result

    proposed = baseline = 0
    splits, reported = set(), set()
    fields = ("metric", "metric_name", "metricName", "split", "evalSplit", "benchmark")
    with stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = strict_loads(line)
                if not isinstance(row, dict):
                    raise ValueError
                tid = str(row.get("trial_id") or row.get("trialId") or row.get("id") or "").strip()
                labels = " ".join(str(row.get(k) or "") for k in fields).strip()
                if not tid or not labels:
                    raise ValueError
            except ValueError:
                invalid.append(number)
                continue
            if _TEST_SPLIT_RE.search(labels):
                trials[tid] = None
            if str(row.get("role") or "proposed").lower() == "baseline":
                baseline += 1
            else:
                proposed += 1
            split = row.get("benchmark") or row.get("split") or row.get("evalSplit")
            if split:
                splits.add(str(split))
                if row.get("status") == "kept" or row.get("reported"):
                    reported.add(str(split))
        if "ledgerBytes" in state and stream.tell() != state["ledgerBytes"]:
            result["inconsistentState"] = True
    if proposed and baseline:
        summary.update(proposedTrials=proposed, baselineTrials=baseline)
    if splits and reported:
        summary.update(totalBenchmarks=len(splits), reportedBenchmarks=len(reported))
    result["trials"] = list(trials)
    return result


def _supports_python(path, language):
    if str(language).strip().lower() not in ("", "py", "python", "python3"):
        return False
    return not path or (isinstance(path, str) and Path(path).suffix.lower() in (".py", ".pyw"))


def _analysis_source(code, path, language):
    if not _supports_python(path, language):
        return "", "unsupported"
    if isinstance(code, bytes):
        try:
            code = code.decode("utf-8-sig")
        except UnicodeDecodeError:
            return "", "invalid_encoding"
    if not isinstance(code, str):
        return "", "invalid"
    if not code.strip():
        return "", "empty" if path or code else "missing"
    return code, None


def _is_correction_method(node):
    if not isinstance(node, ast.keyword) or node.arg not in ("method", "correction"):
        return False
    return (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
            and node.value.value.lower() in ("bonferroni", "holm", "fdr", "fdr_bh", "fdr_by"))


def _text_rule_source(tree):
    """After AST checks, strip comments and strings that could masquerade as seed calls."""
    methods = set()
    for node in ast.walk(tree):
        if _is_correction_method(node):
            methods.add(node.value)
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)) and node not in methods:
            node.value = ""
    return ast.unparse(tree)


def _analysis_input(code, path, language):
    """Parse as Python without executing. A filename, when supplied, determines eligibility."""
    code, problem = _analysis_source(code, path, language)
    if problem:
        return "", dict(state=problem, parser="skipped"), [], set()
    try:
        tree = ast.parse(code)
        # ast.parse alone accepts invalid scopes such as a module-level return.
        compile(tree, "<analysis>", "exec", dont_inherit=True)
        if not tree.body:
            return "", dict(state="empty", parser="parsed"), [], set()
        findings, applicable = _analyze_python_ast(tree)
        code = _text_rule_source(tree)
    except SyntaxError as exc:
        return "", dict(state="syntax_error", parser="failed", line=exc.lineno), [], set()
    except (ValueError, RecursionError, OverflowError):
        return "", dict(state="invalid", parser="failed"), [], set()
    return code, dict(state="valid", parser="parsed"), findings, applicable


def _count_problem(meta, first, second):
    """Invalid supplied values take priority over missing ones. Zero reported is meaningful."""
    for key in (first, second):
        minimum = 0 if key == "reportedBenchmarks" else 1
        if key in meta and (type(meta[key]) is not int or meta[key] < minimum):
            return dict(state="invalid", field=key)
    if first not in meta or second not in meta:
        return dict(state="missing", field=first if first not in meta else second)
    return None


def _count_status(meta, ledger, first, second):
    """Validate both counts before comparing them to each other or to the ledger."""
    problem = _count_problem(meta, first, second)
    if problem:
        return problem
    if second == "reportedBenchmarks" and meta[second] > meta[first]:
        return dict(state="invalid", field=second)
    for key in (first, second):
        if key in ledger and meta[key] != ledger[key]:
            return dict(state="conflict", field=key)
    return dict(state="valid")


def _trial_inputs(ledger, run_meta):
    if run_meta is None:
        run_meta = {}
    elif isinstance(run_meta, bytes):
        try:
            run_meta = strict_loads(run_meta)
        except ValueError:
            run_meta = None
    if not isinstance(run_meta, dict):
        return ledger, dict(state="invalid", field="runMeta"), dict(state="invalid", field="runMeta")
    meta = {**ledger, **run_meta}
    return (meta, _count_status(meta, ledger, "proposedTrials", "baselineTrials"),
            _count_status(meta, ledger, "totalBenchmarks", "reportedBenchmarks"))


def _flagged_counts(meta, ledger, status, predicate):
    """Neither an invalid override nor a conflicting valid one can clear a ledger finding."""
    if status["state"] in ("valid", "conflict") and predicate(meta):
        return meta
    return ledger if predicate(ledger) else None


def audit_seven_failure_modes(
    *,
    code_text: str | bytes = "",
    code_path: str = "",
    code_language: str = "",
    manuscript_text: str = "",
    run_meta: dict | bytes | None = None,
    workspace: Path | None = None,
) -> dict:
    """Inspect analysis code (via AST data-flow), manuscript claims, and trial ledgers across 7 analytical failure modes."""
    src, code, findings, applicable = _analysis_input(code_text, code_path, code_language)
    ms = manuscript_text if isinstance(manuscript_text, str) else ""
    ledger = summarize_trials(workspace)
    counts = ledger.pop("runMeta")
    meta, budget, benchmarks = _trial_inputs(counts, run_meta)
    if ledger["invalidLines"] or ledger.get("inconsistentState"):
        findings.append(dict(mode="trial_log_invalid", severity="critical", detail="部分实验记录无法核验",
                             lines=ledger["invalidLines"], remediation="请根据原始实验回执核查对应日志行"))

    # 3. Uncontrolled multiple hypothesis testing
    multi_claim = re.search(r"\b0*(?:[3-9]|[1-9]\d+)\s+(?:hypotheses|comparisons|endpoints|subgroups|tests)\b", ms, re.I)
    has_correction = re.search(
        r"\b(?:bonferroni|holm|benjamini|hochberg|fdr(?:_b[hy])?|q\s*[<≤=]|adjusted\s+p|多重比较校正)\b",
        src + " " + ms,
        re.I,
    )
    if multi_claim:
        applicable.add("uncontrolled_multiple_testing")
    if (multi_claim and not has_correction) or (
        "uncorrected" in ms.lower() and re.search(r"\bp\s*[<≤=]\s*0\.05\b", ms, re.I)
    ):
        findings.append(
            {
                "mode": "uncontrolled_multiple_testing",
                "severity": "high",
                "detail": "Multiple hypothesis comparisons reported at nominal p < 0.05 without family-wise or FDR correction.",
                "remediation": "Apply Benjamini-Hochberg FDR or Holm-Bonferroni correction and report both raw and adjusted p-values.",
            }
        )

    # 4. Missing RNG seed in stochastic pipelines (expanded seed coverage)
    uses_stochastic = re.search(
        r"\b(?:np\.random(?!\.seed\b)|random\.(?!seed\b)|torch\.rand|DataLoader\([^)]*shuffle\s*=\s*True|RandomForest|XGB)",
        src,
    )
    has_seed = (
        re.search(
            r"\b(?:seed|manual_seed|manual_seed_all|seed_everything|set_seed|random_state|default_rng)"
            r"\s*[=(]\s*(?!\s|None\b|False\b|True\b|['\"])\w",
            src,
        )
        or (type(meta.get("seed")) is int and meta["seed"] >= 0)
    )
    if uses_stochastic:
        applicable.add("seed_cherry_picking_or_missing_seed")
    if uses_stochastic and not has_seed:
        findings.append(
            {
                "mode": "seed_cherry_picking_or_missing_seed",
                "severity": "medium",
                "detail": "Stochastic sampling/training detected without a recorded deterministic seed or multi-seed variance.",
                "remediation": "Pin explicit random seeds (e.g. 3-5 pre-registered seeds) and report mean +/- SD / 95% CI.",
            }
        )

    # 5. Post-hoc threshold tuning on evaluation split
    threshold = re.search(r"for\s+\w+\s+in\s+.*threshold.*y_test|roc_curve\(\s*y_test", src)
    if threshold:
        applicable.add("metric_threshold_posthoc_tuning")
    if threshold and re.search(r"argmax|best_thresh", src):
        findings.append(
            {
                "mode": "metric_threshold_posthoc_tuning",
                "severity": "critical",
                "detail": "Decision threshold appears selected directly on `y_test` rather than a held-out validation split.",
                "remediation": "Select operating thresholds strictly on validation folds and freeze before evaluating test.",
            }
        )

    # 6. Baseline hyperparameter budget asymmetry
    trials = _flagged_counts(meta, counts, budget,
                             lambda row: "baselineTrials" in row and row["proposedTrials"] > 3 * row["baselineTrials"])
    if trials:
        findings.append(
            {
                "mode": "baseline_hyperparam_asymmetry",
                "severity": "high",
                "detail": f"Tuning budget asymmetry: proposed={trials['proposedTrials']} trials vs baseline={trials['baselineTrials']} trials.",
                "remediation": "Match search budget, early-stopping patience, and data augmentation across proposed and baseline models.",
            }
        )

    # 7. Selective subset reporting
    splits = _flagged_counts(meta, counts, benchmarks,
                             lambda row: "totalBenchmarks" in row and row["reportedBenchmarks"] < row["totalBenchmarks"])
    if splits:
        findings.append(
            {
                "mode": "selective_subset_reporting",
                "severity": "high",
                "detail": f"Only {splits['reportedBenchmarks']}/{splits['totalBenchmarks']} evaluated splits/benchmarks are reported.",
                "remediation": "Report full benchmark results including null or negative splits.",
            }
        )

    inputs = {"silent_nan_or_inf_drop":"analysisCode", "train_test_split_leakage":"analysisCode",
              "uncontrolled_multiple_testing":"manuscript", "seed_cherry_picking_or_missing_seed":"analysisCode",
              "metric_threshold_posthoc_tuning":"analysisCode", "baseline_hyperparam_asymmetry":"baselineBudget",
              "selective_subset_reporting":"benchmarkCoverage"}
    if code["state"] == "valid" and not any(inputs[m] == "analysisCode" for m in applicable):
        code["state"] = "no_signal"
    status = dict(analysisCode=code, manuscript=dict(state="valid" if ms.strip() else "missing"),
                  baselineBudget=budget, benchmarkCoverage=benchmarks)
    coverage = {field: row["state"] == "valid" for field, row in status.items()}
    failed = {row["mode"] for row in findings}
    checks = {}
    for mode, field in inputs.items():
        if mode in failed:
            checks[mode] = "failed"
        elif status[field]["state"] not in ("valid", "no_signal"):
            checks[mode] = "unchecked"
        elif field in ("analysisCode", "manuscript") and mode not in applicable:
            checks[mode] = "not_applicable"
        else:
            checks[mode] = "checked"
    return {
        "ok": True,
        "checks":checks,
        "trialLog": ledger,
        "assessment": "failed" if findings else ("checked" if all(coverage.values()) else "unchecked"),
        "inputCoverage": coverage,
        "inputStatus": status,
        "passed": len(findings) == 0 and all(coverage.values()),
        "findingCount": len(findings),
        "findings": findings,
    }


def _cjk_ngrams(text: str) -> set[str]:
    grams: set[str] = set()
    for span in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(span) == 1:
            grams.add(span)
        else:
            for i in range(len(span) - 1):
                grams.add(span[i : i + 2])
    return grams


def _en_stems(text: str) -> set[str]:
    stop = {"the", "and", "for", "with", "that", "from", "this", "were", "was", "are", "into", "reached", "shows", "did", "not"}
    out: set[str] = set()
    for w in re.findall(r"[a-z0-9]{3,}", text.lower()):
        if w in stop:
            continue
        stem = re.sub(r"(?:ing|ed|ly|tion|s)$", "", w)
        out.add(stem if len(stem) >= 3 else w)
    return out


def _has_negation(text: str) -> bool:
    return bool(_EN_NEG_RE.search(text) or _ZH_NEG_RE.search(text))


_UP_RE = re.compile(
    r"\b(?:increas\w*|improv\w*|enhanc\w*|higher|boost\w*|outperform\w*|rais\w*|accelerat\w*|strengthen\w*)\b|提高|提升|增加|增强|改善|加快",
    re.I,
)
_DOWN_RE = re.compile(
    r"\b(?:decreas\w*|reduc\w*|lower\w*|degrad\w*|worsen\w*|declin\w*|suppress\w*|impair\w*|weaken\w*)\b|降低|减少|下降|恶化|抑制|削弱",
    re.I,
)
_GENERIC_STEMS = frozenset(
    {
        "find", "found", "show", "shown", "demonstrate", "report", "result", "study", "paper", "work", "method",
        "propos", "approach", "using", "use", "across", "our", "these", "their", "which", "also", "than", "between",
        "because", "excess", "fully", "can", "may", "has", "have", "been", "both", "all", "five", "ten", "two", "three",
    }
)
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|(?<=[。！？；])|\n+")


def _direction(text: str) -> int:
    up, down = bool(_UP_RE.search(text)), bool(_DOWN_RE.search(text))
    sign = 1 if up and not down else -1 if down and not up else 0
    return -sign if sign and _has_negation(text) else sign


def _topic_terms(text: str) -> set[str]:
    terms = set()
    for stem in _en_stems(text):
        if stem.isdigit() or stem in _GENERIC_STEMS or _UP_RE.fullmatch(stem) or _DOWN_RE.fullmatch(stem):
            continue
        terms.add(stem)
    terms |= {g for g in _cjk_ngrams(text) if not (_UP_RE.search(g) or _DOWN_RE.search(g))}
    return terms


def split_sentences(text: str, *, min_length: int = 12) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT_RE.split(str(text or "")) if len(s.strip()) >= min_length]


class _Statement:
    def __init__(self, text: str):
        self.text = text
        self.terms = _topic_terms(text)
        self.direction = _direction(text)
        self.negated = _has_negation(text)
        self.quantities = _quantities(text)

    def relation(self, evidence: _Statement) -> str | None:
        if self.direction != evidence.direction:
            return "contradicts" if self.direction and evidence.direction else None
        if not self.direction and self.negated != evidence.negated:
            return "contradicts"
        return "supports" if self.quantities <= evidence.quantities else None

    def best_match(self, sentences, min_shared_terms, min_overlap):
        best, best_rank = None, None
        for sent in sentences:
            shared = self.terms & sent.terms
            if len(shared) < min_shared_terms:
                continue
            overlap = len(shared) / max(1, min(len(self.terms), len(sent.terms)))
            if overlap < min_overlap or not (verdict := self.relation(sent)):
                continue
            rank = (verdict == "contradicts", overlap)
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best = dict(sentence=sent.text, sharedTerms=sorted(shared), overlap=round(overlap, 3), verdict=verdict)
        return best


def assess_claims(claims: list[tuple[str, str | None]], *, sources: list[dict],
                  min_shared_terms: int = 3, min_overlap: float = 0.4) -> list[dict]:
    """Parse each paper once per batch, retaining only its strongest witness per external claim."""
    if not claims:
        return []
    pending = [(_Statement(text), origin, dict(supporting=[], contradicting=[])) for text, origin in claims]
    for src in sources:
        key = str(src.get("key", ""))
        sentences = [_Statement(s) for s in split_sentences(src.get("text", ""))]
        for claim, origin, result in pending:
            if key == origin:
                continue
            best = claim.best_match(sentences, min_shared_terms, min_overlap)
            if best:
                group = "contradicting" if best["verdict"] == "contradicts" else "supporting"
                result[group].append(dict(key=key, **best))
    return [_claim_result(origin, **result) for _, origin, result in pending]


def _claim_result(origin, supporting, contradicting):
    status = "unsupported" if origin is None else "single_source"
    if contradicting:
        status = "contradicted"
    elif supporting:
        status = "corroborated"
    return dict(status=status, supporting=supporting, contradicting=contradicting)


def assess_independent_corroboration(claim: str, *, origin_key: str | None, sources: list[dict],
                                    min_shared_terms: int = 3, min_overlap: float = 0.4) -> dict:
    return assess_claims([(claim, origin_key)], sources=sources or [],
                         min_shared_terms=min_shared_terms, min_overlap=min_overlap)[0]


def _excerpt_proof(workspace: Path | str | None, source_path: str, excerpt: str) -> dict:
    from . import agent_tools

    if workspace is None:
        return dict(onDiskVerified=False, status="unverified_missing_excerpt",
                    reason="A workspace is required to verify the declared source file.")
    source, _ = agent_tools.resolve_workspace_path(Path(workspace).resolve(), source_path)
    if not source.is_file():
        return dict(onDiskVerified=False, status="contradicted_ungrounded_excerpt",
                    reason=f"Declared source artifact `{source_path}` does not exist in workspace.")
    raw = source.read_bytes()
    proof = {"sourceSha256": hashlib.sha256(raw).hexdigest()}
    pdf = source.suffix.lower() == ".pdf" or raw.startswith(b"%PDF-")
    if pdf:
        pages = (row["text"] for row in agent_tools._read_pdf_file(raw).get("excerpts", []))
    else:
        pages = [raw.decode("utf-8", errors="replace")]
    # Preserve case and adjacency. A PDF preview does not establish absence from the full text.
    quote = " ".join(excerpt.split())
    left = r"(?<![\dA-Za-z.+−-])" if quote[0].isdigit() else ""
    right = r"(?![\dA-Za-z％%]|\.\d)" if quote[-1].isdigit() else ""
    phrase = re.compile(left + re.escape(quote) + right)
    if any(phrase.search(" ".join(page.split())) for page in pages):
        return dict(proof, onDiskVerified=True)
    return dict(proof, onDiskVerified=False,
                status="unverified_missing_excerpt" if pdf else "contradicted_ungrounded_excerpt",
                reason=f"Verbatim excerpt not found in the available text of `{source_path}`.")


def _numeric_witness(claim: str, excerpt: str) -> tuple[str, dict]:
    """Keep values and topical support together, even in multi-sentence excerpts."""
    quantities = _quantities(claim)
    if not quantities:
        return excerpt, {}
    sentences = split_sentences(excerpt, min_length=1)
    matching = (s for s in sentences if quantities <= _quantities(s))
    terms = _topic_terms(claim)
    witness = max(matching, key=lambda s: len(terms & _topic_terms(s)), default="")
    if witness:
        return witness, {}
    evidence = _quantities(excerpt)
    missing = sorted(f"{n}{u}" for n, u in quantities - evidence)
    if not missing:
        return "", dict(status="weak_or_unsupported", reason="No single source sentence contains all reported quantities.")
    return "", dict(status="contradicted_numeric" if evidence else "weak_or_unsupported",
                    reason="Quantities absent from source excerpt: " + ", ".join(missing))


def _semantic_verdict(request_fn, claim, excerpt, locator):
    prompt = ('Judge strictly whether SOURCE entails CLAIM. Reply JSON '
              '{"verdict":"supported|contradicted|unsupported","reason":"..."}.\n'
              f'SOURCE ({locator}): {excerpt}\nCLAIM: {claim}')
    try:
        _, blocks = request_fn({"max_tokens": 180, "messages": [{"role": "user", "content": prompt}]})
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            parsed = json.loads(match[0])
            statuses = {"supported": "supported", "contradicted": "contradicted_polarity", "unsupported": "weak_or_unsupported"}
            status = statuses.get(str(parsed.get("verdict")).lower())
            if status:
                return dict(status=status, reason=str(parsed.get("reason") or ""))
    except Exception as error:
        logging.getLogger(__name__).debug("Semantic judge unavailable, using lexical evidence: %s", error)
    return None


def _claim_verdict(claim, excerpt, locator, request_fn):
    claim_terms = _en_stems(claim) | _cjk_ngrams(claim)
    evidence_terms = _en_stems(excerpt) | _cjk_ngrams(excerpt)
    ratio = round(len(claim_terms & evidence_terms) / max(1, len(claim_terms)), 3)
    opposite = _has_negation(claim) != _has_negation(excerpt) or _direction(claim) * _direction(excerpt) < 0
    if ratio >= 0.30 and opposite:
        return dict(status="contradicted_polarity", lexicalOverlapRatio=ratio,
                    reason="Claim reverses the direction or negation of the source excerpt.")
    if callable(request_fn):
        decision = _semantic_verdict(request_fn, claim, excerpt, locator)
        if decision:
            return dict(decision, lexicalOverlapRatio=ratio)
    status = "supported" if ratio >= 0.30 or claim in excerpt else "weak_or_unsupported"
    return dict(status=status, lexicalOverlapRatio=ratio)


def verify_claim_source_entailment(
    *,
    claim: str,
    citation_key: str,
    source_excerpt: str = "",
    locator: str = "",
    request_fn=None,
    workspace: Path | str | None = None,
    source_path: str = "",
) -> dict:
    """L3 Claim-to-Source Verification:
    1) Blocks secondary citations ('as cited in', '转引自') until primary work is inspected.
    2) Requires a concrete locator and source excerpt.
    3) Checks negation/polarity inversion, numeric quantities, CJK bigram + English stem overlap, and optional LLM NLI.
    """
    clean_claim, clean_excerpt, clean_loc, cite, path = (
        str(field or "").strip() for field in (claim, source_excerpt, locator, citation_key, source_path)
    )

    result = dict(ok=True, citationKey=cite, locator=clean_loc)
    if not clean_claim:
        return dict(result, status="weak_or_unsupported", reason="Provide a claim to verify.")
    if SECONDARY_CITATION_RE.search(clean_claim):
        return dict(result, status="secondary_citation_blocked",
                    reason="Secondary citation detected. Locate and verify the original primary publication directly.")
    if not clean_excerpt or not clean_loc:
        return dict(result, status="unverified_missing_excerpt",
                    reason="Both a verbatim excerpt and a specific page, section, table or equation are required.")
    if path:
        result.update(_excerpt_proof(workspace, path, clean_excerpt))
        if not result["onDiskVerified"]:
            return result

    witness, issue = _numeric_witness(clean_claim, clean_excerpt)
    return dict(result, **(issue or _claim_verdict(clean_claim, witness, clean_loc, request_fn)))


def evaluate_review_convergence(*, round_index: int, evidence_score: float, max_score: float = 5.0) -> dict:
    """Enforce 3-round convergence cap & >= 4/5 empirical counter-evidence threshold."""
    r_idx = max(1, int(round_index))
    norm_ratio = float(evidence_score) / max(1.0, float(max_score))
    concession_allowed = norm_ratio >= 0.80
    escalate = r_idx > 2
    return {
        "ok": True,
        "roundIndex": r_idx,
        "maxAutonomousRounds": 2,
        "evidenceRatio": round(norm_ratio, 4),
        "concessionAllowed": concession_allowed,
        "escalateToHuman": escalate,
        "directive": (
            "已达审稿收敛轮次上限，升级交由人类研究者做最终学术裁决。"
            if escalate
            else (
                "反方实证证据强度 >= 4/5，允许修正原假设或收缩主张边界。"
                if concession_allowed
                else "反方意见尚缺 >= 4/5 实证支撑，禁止防御性自我降级，应补充精确实验数据正面回应。"
            )
        ),
    }


def _blind_path(workspace, identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[\w-][\w.-]{0,95}", identifier) or identifier.endswith("."):
        raise ValueError("请提供有效的盲法承诺编号")
    root = Path(workspace).resolve()
    path = root / ".sciauto" / "blind_commitments" / (identifier + ".json")
    from pathlib import PureWindowsPath
    if PureWindowsPath(path.name).is_reserved() or path.resolve() != path:
        raise ValueError("此承诺编号或记录位置不可用")
    return path


def _blind_digest(payload):
    if not isinstance(payload, dict) or not payload:
        raise ValueError("盲法预测内容不能为空")
    if "prediction" in payload:
        prediction = payload["prediction"]
        if prediction is None or isinstance(prediction, str) and not prediction.strip():
            raise ValueError("请填写预测内容")
    canonical = json.dumps(payload, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf8")).hexdigest()


def _blind_record(path, identifier):
    saved = read_json_state(path, lambda: None)
    if saved is None:
        return None
    if (not isinstance(saved, dict) or saved.get("commitmentId") != identifier or
            type(saved.get("committedAt")) not in (int, float) or
            not re.fullmatch("[a-f0-9]{64}", str(saved.get("payloadSha256", "")))):
        raise ValueError("盲法预承诺记录与编号不符或已损坏，原记录已保留")
    return saved


def commit_blind_prediction(workspace: Path, *, commitment_id: str, prediction_payload: dict) -> dict:
    from sciauto import fs_atomic

    target = _blind_path(workspace, commitment_id)
    digest = _blind_digest(prediction_payload)
    with fs_atomic.cross_process_lock(target):
        record = _blind_record(target, commitment_id)
        if record is None:
            record = dict(commitmentId=commitment_id, payloadSha256=digest, committedAt=round(time.time(), 3))
            fs_atomic.atomic_write_json(target, record)
        elif record["payloadSha256"] != digest:
            raise ValueError("该编号已有不同的盲法预承诺，请使用新编号")
    return {**record, "ok": True}


def verify_blind_prediction(workspace: Path, *, commitment_id: str, revealed_payload: dict) -> dict:
    saved = _blind_record(_blind_path(workspace, commitment_id), commitment_id)
    if saved is None:
        raise FileNotFoundError(f"未找到盲法预承诺记录: {commitment_id}")
    actual = _blind_digest(revealed_payload)
    expected = saved["payloadSha256"]
    return dict(ok=True, commitmentId=commitment_id, verified=actual == expected,
                expectedSha256=expected, actualSha256=actual)
