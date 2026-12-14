"""UB-mode & Lean-Engineering code quality gate (honest AST call-referenced CRAP complexity, structural duplication, scientific numerical invariants), on-demand project memory (auto-memory OFF by default, optional read-only RufloCodex lookup), and session handoff pack."""
import ast
from datetime import datetime, timezone
from difflib import SequenceMatcher
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import stat

from . import agent_tools, builtin_harness, runtime_paths

TOOLPACK = "ub_quality_memory"

LABELS = {
    "sciauto_quality_gate": "运行 UB-mode 科研代码质量门（CRAP 复杂度/重复度/数值种子核查）",
    "sciauto_memory_store": "写入双轨受监督科研记忆或研究偏好（附溯源审阅保护）",
    "sciauto_memory_recall": "检索工程语义记忆与只读 RufloCodex 跨会话经验",
    "sciauto_handoff_pack": "生成跨会话科研状态与可复现实验交接包",
}


def _ruflo_db_path() -> Path:
    return runtime_paths.locate_ruflo_db()


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cyclomatic_complexity(fn_node):
    cc = 1
    for node in ast.walk(fn_node):
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp)):
            cc += 1
        elif isinstance(node, ast.BoolOp):
            cc += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            cc += 1 + len(node.ifs)
    return cc


def _compute_crap(cc, coverage_ratio=0.0):
    cov = max(0.0, min(1.0, float(coverage_ratio)))
    return round((cc ** 2) * ((1.0 - cov) ** 3) + cc, 2)


def _normalize_fn_skeleton(fn_node):
    tokens = []
    for node in ast.walk(fn_node):
        if isinstance(node, ast.FunctionDef):
            continue
        tokens.append(type(node).__name__)
    return " ".join(tokens)


def _scan_paths(root, target):
    paths, excluded, errors = [], [], []
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    def linked(p):
        return p.is_symlink() or bool(getattr(p.lstat(), "st_file_attributes", 0) & reparse_flag)
    if target.is_file():
        return ([target] if target.suffix == ".py" and not linked(target) else []), excluded, errors
    for directory, dirs, files in os.walk(target, onerror=lambda exc: errors.append(str(exc))):
        here = Path(directory)
        for name in sorted(dirs):
            p = here / name
            if name.startswith(".") or name in {"__pycache__", "node_modules","venv"} or linked(p) or (p/".sciauto/project.sqlite3").exists():
                dirs.remove(name)
                excluded.append(p.relative_to(root).as_posix())
        for name in sorted(files):
            p = here / name
            if p.suffix == ".py":
                if linked(p):
                    excluded.append(p.relative_to(root).as_posix())
                else:
                    paths.append(p)
    return sorted(paths), excluded, errors


def _run_checks(root, paths, *, timeout=30):
    safe_env = {k:v for k,v in os.environ.items() if not agent_tools._SCRUB_ENV_RE.search(k)}
    with tempfile.TemporaryDirectory(prefix="sciauto-ub-") as tmp:
        report, inventory = Path(tmp)/"result.json", Path(tmp)/"paths.json"
        inventory.write_text(json.dumps([str(p) for p in paths]), encoding="utf8")
        try:
            cp = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).with_name("ub_test_runner.py")),
                                 str(root), str(report), str(inventory)], cwd=root, env=safe_env,
                                capture_output=True, timeout=timeout, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"passed":False, "status":"unverified", "output":str(exc)}, {}
        output = (cp.stdout + cp.stderr).decode("utf8","replace")[-1200:]
        if not report.is_file():
            return {"passed":False, "status":"unverified", "returncode":cp.returncode, "output":output}, {}
        result = json.loads(report.read_text("utf8"))
        traces = {(f,n,name):(set(lines),set(hits)) for f,n,name,lines,hits in result.pop("lines")}
        result.update(returncode=cp.returncode, output=output)
        result["passed"] = result["passed"] and cp.returncode == 0
        result["status"] = "passed" if result["passed"] else "failed" if cp.returncode else "no_passing_tests"
        return result, traces


def _scan_numerical_hazards(py_rel: str, source: str, tree: ast.AST):
    warnings = []
    seeders = {"random.seed":"random.","np.random.seed":"np.random.","numpy.random.seed":"numpy.random.","torch.manual_seed":"torch.rand"}
    def explicit_seed(node):
        values = list(node.args[:1])+[k.value for k in node.keywords if k.arg in {"a","seed","entropy"}]
        return any(not (isinstance(v,ast.Constant) and v.value is None) for v in values)
    # Record preceding seed calls within the same lexical scope, in the same statement sequence.
    parent = {child:n for n in ast.walk(tree) for child in ast.iter_child_nodes(n)}
    def block(call):
        stmt = call
        while stmt in parent and not isinstance(stmt, ast.stmt):
            stmt = parent[stmt]
        return parent.get(stmt)
    seeds = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            fn_name = ast.unparse(n.func)
            if fn_name in seeders and explicit_seed(n):
                seeds.append((block(n), n.lineno, seeders[fn_name]))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            call_txt = ast.unparse(node.func)
            constructor = call_txt in {"np.random.default_rng","numpy.random.default_rng","numpy.random.RandomState","np.random.RandomState","random.Random"}
            sample = any(call_txt.startswith(p) for p in ("random.", "np.random.", "numpy.random.", "torch.rand"))
            seeded = explicit_seed(node) if constructor else any(b is block(node) and line < node.lineno and call_txt.startswith(prefix) for b,line,prefix in seeds)
            if sample and call_txt not in seeders and not seeded:
                warnings.append(
                    {
                        "file": py_rel,
                        "line": getattr(node, "lineno", 1),
                        "kind": "unseeded_rng",
                        "detail": f"检测到未固定随机种子的随机采样调用 `{call_txt}()`（建议显式传入 seed 或使用 default_rng）。",
                    }
                )
        elif isinstance(node, ast.Compare):
            comp_txt = (ast.unparse(node) if hasattr(ast, "unparse") else "").lower()
            if re.search(r"\bnan\b", comp_txt) and ("==" in comp_txt or "!=" in comp_txt):
                warnings.append(
                    {
                        "file": py_rel,
                        "line": getattr(node, "lineno", 1),
                        "kind": "nan_equality",
                        "detail": f"直接对 NaN 使用相等性比较 `{comp_txt}` 无法可靠识别 NaN，请改用 math.isnan / np.isnan。",
                    }
                )
        elif isinstance(node, ast.ExceptHandler) and node.type is None:
            if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                warnings.append(
                    {
                        "file": py_rel,
                        "line": getattr(node, "lineno", 1),
                        "kind": "silent_bare_except",
                        "detail": "裸 `except: pass` 会静默吞没数值溢出或收敛失败异常。",
                    }
                )
    return warnings


_MUTATION_BINOPS = {
    ast.Add: ("+", "-"),
    ast.Sub: ("-", "+"),
    ast.Mult: ("*", "//"),
    ast.Div: ("/", "*"),
}
_MUTATION_CMPOPS = {
    ast.Eq: ("==", "!="),
    ast.NotEq: ("!=", "=="),
    ast.Lt: ("<", ">="),
    ast.LtE: ("<=", ">"),
    ast.Gt: (">", "<="),
    ast.GtE: (">=", "<"),
    ast.Is: ("is", "is not"),
    ast.IsNot: ("is not", "is"),
}


def _scan_ast_mutations(py_rel, fn_node, hit_lines, src):
    from bisect import bisect_right
    import itertools
    sites=[]
    lines=src.splitlines(keepends=True)
    line_offsets=[0,*itertools.accumulate(len(ln) for ln in lines)]
    comment_re=re.compile(r"#[^\r\n]*")
    def pos(line,col):
        return line_offsets[line-1]+len(lines[line-1].encode()[:col].decode())
    pending=list(ast.iter_child_nodes(fn_node))
    while pending:
        child=pending.pop()
        if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef,ast.Lambda)):
            continue
        pending.extend(ast.iter_child_nodes(child))
        if isinstance(child,ast.BinOp) and type(child.op) in _MUTATION_BINOPS:
            ops=_MUTATION_BINOPS[type(child.op)]
            left,right=child.left,child.right
        elif isinstance(child,ast.Compare) and len(child.ops)==1 and type(child.ops[0]) in _MUTATION_CMPOPS:
            ops=_MUTATION_CMPOPS[type(child.ops[0])]
            left,right=child.left,child.comparators[0]
        else:
            continue
        start=pos(left.end_lineno,left.end_col_offset)
        end=pos(right.lineno,right.col_offset)
        segment=src[start:end]
        # Mask comments without moving offsets in a multiline expression.
        match=re.search(r"\bis\s+not\b" if ops[0]=="is not" else re.escape(ops[0]),comment_re.sub(lambda m:" "*len(m[0]),segment))
        if not match:
            continue
        offset=start+match.start()
        line=bisect_right(line_offsets,offset)
        line_start=line_offsets[line-1]
        sites.append(dict(file=py_rel,line=line,column=offset-line_start+1 if line==1 else offset-(line_start-1),function=fn_node.name,
                          start=offset,end=start+match.end(),originalOp=ops[0],mutatedOp=ops[1],
                          covered=line in hit_lines,status="not_executed"))
    return sites


def _mutation_checks(root,candidates,digests,baseline,guard):
    import shutil, time
    # Re-run the green baseline with the same isolated Python sources used for each mutant.
    for item in candidates:
        item["reason"]="static_scan" if baseline is None else "baseline_failed" if not baseline.get("passed") else "uncovered" if not item["covered"] else "budget"
    eligible=[item for item in candidates if item["reason"]=="budget"]
    if not eligible:
        return
    paths,_,errors=_scan_paths(root,root)
    if errors:
        for item in eligible:item["reason"]="snapshot_incomplete"
        return
    with tempfile.TemporaryDirectory(prefix="sciauto-mutations-") as tmp:
        snapshot=Path(tmp)/"source"
        size=0
        for path in paths:
            guard()
            raw=path.read_bytes()
            size+=len(raw)
            if size>64*1024*1024 or path in digests and hashlib.sha256(raw).hexdigest()!=digests[path]:
                for item in eligible:item["reason"]="snapshot_changed_or_too_large"
                return
            dst=snapshot/path.relative_to(root)
            dst.parent.mkdir(parents=True,exist_ok=True)
            dst.write_bytes(raw)
        limit=time.monotonic()+60
        for n,item in enumerate([None,*eligible[:12]]):
            if time.monotonic()>=limit:break
            guard()
            with tempfile.TemporaryDirectory(dir=tmp) as name:
                copy=Path(name)/"project"
                shutil.copytree(snapshot,copy)
                if item:
                    path=copy/item["file"]
                    raw=path.read_bytes()
                    src=raw.decode("utf-8-sig")
                    value=src[:item["start"]]+item["mutatedOp"]+src[item["end"]:]
                    mutated=(b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"")+value.encode()
                    path.write_bytes(mutated)
                    item.update(sourceSha256=hashlib.sha256(raw).hexdigest(),mutantSha256=hashlib.sha256(mutated).hexdigest())
                res,_=_run_checks(copy,[copy/p.relative_to(root) for p in paths],timeout=max(1,min(30,limit-time.monotonic())))
                if item is None:
                    if not res.get("passed") or res.get("executed")!=baseline.get("executed"):
                        for candidate in eligible:candidate.update(reason="isolated_baseline_failed",baseline=res)
                        return
                    continue
                item["testResult"]=res
                if res.get("executed")!=baseline.get("executed") or res.get("errors") or res.get("status")=="unverified":
                    item.update(status="inconclusive",reason="test_execution_incomplete")
                elif res.get("failed"):
                    item.update(status="killed",reason="assertion_failed")
                elif res.get("passed"):
                    item.update(status="survived",reason="tests_passed")
                else:
                    item.update(status="inconclusive",reason="no_verdict")


def _tool_quality_gate(ctx, args):
    rel = str(args.get("path") or ".").strip()
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, rel, allow_root=True)
    if not target.exists():
        raise ValueError(f"待检代码路径不存在: {rel_posix}")

    crap_threshold = float(args.get("crap_threshold") or 10.0)
    include_mutations = bool(args.get("include_mutations"))
    root = Path(ctx.project_path).resolve()
    py_files, excluded, errors = _scan_paths(root, target)
    digests = {}
    for p in py_files:
        try:
            digests[p] = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError as exc:
            errors.append(str(exc))
    test_result, traces = _run_checks(root, list(digests)) if args.get("run_tests") else (None, {})
    functions, high_crap, skeletons, numerical_warnings, scanned, mutation_candidates = [], [], [], [], [], []
    for py, digest in digests.items():
        ctx.guard()
        f_rel = py.relative_to(root).as_posix()
        try:
            raw = py.read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("源码在检查期间发生变化")
            src = raw.decode("utf-8-sig")
            tree = ast.parse(src, filename=str(py))
        except (OSError, SyntaxError, ValueError) as exc:
            errors.append(f"{f_rel}: {exc}")
            numerical_warnings.append({"file":f_rel,"line":1,"kind":"unscanned","detail":str(exc)})
            continue
        scanned.append(f_rel)
        numerical_warnings.extend(_scan_numerical_hazards(f_rel, src, tree))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _cyclomatic_complexity(node)
                first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
                trace = traces.get((str(py), first, node.name))
                executable, hits = trace if trace else (set(), set())
                cov = len(executable & hits)/len(executable) if executable else 0.0
                crap = _compute_crap(cc, cov)
                rec = {
                    "file": f_rel,
                    "function": node.name,
                    "line": node.lineno,
                    "cyclomatic": cc,
                    "tested":trace is not None, "sourceSha256":digest,
                    "coverageState":"measured_lines" if executable else "unknown",
                    "coverageRatio":cov if executable else None,
                    "crapBasis":"measured_lines" if executable else "zero_coverage_upper_bound",
                    "crap": crap,
                }
                functions.append(rec)
                if crap >= crap_threshold:
                    high_crap.append(rec)
                if include_mutations and not Path(f_rel).name.startswith("test_"):
                    mutation_candidates.extend(_scan_ast_mutations(f_rel, node, hits, src))
                skel = _normalize_fn_skeleton(node)
                if len(skel.split()) >= 12:
                    skeletons.append((f"{f_rel}:{node.name}", skel))

    duplicates = []
    comparisons = 0
    pairs = len(skeletons)*(len(skeletons)-1)//2
    # Group exact AST skeletons in O(N), then compare only length-compatible candidates
    exact_groups: dict[str, list[str]] = {}
    unique_skels: list[tuple[str, str, int]] = []
    for fn_label, skel_str in skeletons:
        grp = exact_groups.setdefault(skel_str, [])
        if grp:
            comparisons += 1
            duplicates.append({"left": grp[0], "right": fn_label, "similarity": 1.0})
        else:
            unique_skels.append((fn_label, skel_str, len(skel_str)))
        grp.append(fn_label)
    unique_skels.sort(key=lambda x: x[2])
    for i in range(len(unique_skels)):
        li_name, li_skel, li_len = unique_skels[i]
        for j in range(i + 1, len(unique_skels)):
            lj_name, lj_skel, lj_len = unique_skels[j]
            if lj_len * 0.82 > li_len:
                break
            comparisons += 1
            match = SequenceMatcher(None, li_skel, lj_skel)
            if match.real_quick_ratio() < 0.82 or match.quick_ratio() < 0.82:
                continue
            ratio = match.ratio()
            if ratio >= 0.82:
                duplicates.append({"left": li_name, "right": lj_name, "similarity": round(ratio, 3)})
    comparisons = max(comparisons, pairs)

    if comparisons < pairs:
        errors.append(f"结构重复度已检查 {comparisons}/{pairs} 对，剩余组合未核验")
    if include_mutations:
        _mutation_checks(root,mutation_candidates,digests,test_result,ctx.guard)
    measured = any(r["tested"] for r in functions if not Path(r["file"]).name.startswith("test_") and not r["file"].endswith("_test.py"))
    return {
        "ok": True, "targetExecutionObserved":measured,
        "duplicateComparisons":{"checked":comparisons,"eligible":pairs},
        "target": rel_posix,
        "crapThreshold": crap_threshold,
        "functionCount": len(functions), "functions":functions,
        "scan":{"eligibleFiles":len(py_files),"scannedFiles":len(scanned),"files":scanned,"excluded":excluded,"errors":errors},
        "coverageMethod":"unittest 进程的 Python 函数执行行；未观测到的函数覆盖未知",
        "staticPassed":bool(scanned) and not (errors or high_crap or duplicates or numerical_warnings),
        "highCrapFunctions": high_crap,
        "duplicateFunctions": duplicates,
        "numericalWarnings": numerical_warnings,
        "mutationCandidates": mutation_candidates[:120] if include_mutations else [],
        "mutationSummary": (
            {
                "total": len(mutation_candidates),
                "covered": sum(1 for m in mutation_candidates if m["covered"]),
                "executed":sum("testResult" in m for m in mutation_candidates),
                **{status:sum(m["status"]==status for m in mutation_candidates) for status in ("killed","survived","not_executed","inconclusive")},
            }
            if include_mutations
            else None
        ),
        "unitTests": test_result,
        "passedGate": (
            (not include_mutations or all(m["status"]=="killed" for m in mutation_candidates))
            and len(high_crap) == 0
            and len(duplicates) == 0
            and len(numerical_warnings) == 0
            and bool(scanned) and measured and not errors and bool(test_result and test_result.get("passed"))
        ),
    }


def _tokenize_for_recall(text):
    low = str(text or "").casefold()
    words = set(re.findall(r"[a-z0-9_.-]{2,}", low))
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]+", low))
    chars = set(cjk)
    bigrams = {cjk[i : i + 2] for i in range(len(cjk) - 1)} if len(cjk) >= 2 else set()
    return words | chars | bigrams


def _memory_ledger_path(project_path):
    folder = Path(project_path).resolve() / ".sciauto"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "on_demand_memory.jsonl"


def _tool_memory_store(ctx, args):
    from . import memory_fabric
    from .event_log import host_control_write_scope, record_host_file_digest

    key = str(args["key"]).strip()[:120]
    content = str(args["content"]).strip()[:4000]
    tags = [str(t).strip()[:40] for t in (args.get("tags") or []) if str(t).strip()][:12]
    if not key or not content:
        raise ValueError("记忆条目需要非空的 key 与 content")
    if ctx.project_path is None:
        raise ValueError("当前会话未关联工程目录，无法存储受监督科研记忆")

    prov = args.get("provenance")
    if prov is None:
        if not getattr(ctx, "job_id", None):
            raise ValueError("缺少可核验出处与当前宿主轮次")
        prov = {"turn": f"@turn:{ctx.job_id}"}

    # Validate & create `proposed` entry in MemoryFabric FIRST (never swallowing validation errors!)
    prop = memory_fabric.MemoryFabric(ctx.project_path).propose_memory(
        title=key,
        body=content,
        claim_type=args.get("claim_type"),
        provenance=prov,
        origin_chat=getattr(ctx,"chat_id","") or "",
        origin_actor=getattr(getattr(ctx,"lease",None),"sid","") or "",
        created_by="agent",
        auto_approve=False,
        _from_agent_tool=True,
    )

    ledger = _memory_ledger_path(ctx.project_path)
    with host_control_write_scope(ledger):
        retained_raw_lines = []
        preserved_corrupt = 0
        if ledger.is_file():
            for ln in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
                stripped = ln.strip()
                if not stripped:
                    continue
                try:
                    item = json.loads(stripped)
                    if isinstance(item, dict) and item.get("key") != key:
                        retained_raw_lines.append(json.dumps(item, ensure_ascii=False))
                except json.JSONDecodeError:
                    retained_raw_lines.append(stripped)
                    preserved_corrupt += 1
        entry = {
            "schemaVersion": 2,
            "key": key,
            "content": content,
            "tags": tags,
            "fabricId": prop["id"],
            "claimType": prop["claim_type"],
            "provenance": prop["provenance"],
            "reviewState": "proposed",
            "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16],
            "autoMemory": False,
            "updatedAt": _utc_now(),
        }
        retained_raw_lines.append(json.dumps(entry, ensure_ascii=False))
        ledger_bytes = ("\n".join(retained_raw_lines) + "\n").encode("utf-8")
        tmp_ledger = ledger.with_suffix(".jsonl.tmp")
        tmp_ledger.write_bytes(ledger_bytes)
        os.replace(tmp_ledger, ledger)
        record_host_file_digest(ledger, hashlib.sha256(ledger_bytes).hexdigest(), ledger_bytes)

    return {
        "ok": True,
        "key": key,
        "fabricId": prop["id"],
        "reviewState": "proposed",
        "autoMemoryEnabled": automatic_consent(ctx),
        "preservedCorruptLines": preserved_corrupt,
        "entry": entry,
    }


def _quote_sql_ident(ident: str):
    return '"' + str(ident).replace('"', '""') + '"'


def _query_ruflo_readonly(query_tokens, limit=5):
    db_path = _ruflo_db_path()
    if not db_path.is_file():
        return []
    hits = []
    search_terms = sorted((t for t in query_tokens if len(str(t)) >= 2), key=len, reverse=True)[:8]
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=3)
    try:
        conn.execute("PRAGMA query_only = ON")
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        for tbl in tables[:12]:
            q_tbl = _quote_sql_ident(tbl)
            try:
                cols = [r[1] for r in conn.execute(f"PRAGMA table_info({q_tbl})").fetchall()]
                if "key" in cols and ("value" in cols or "content" in cols):
                    val_col = _quote_sql_ident("value" if "value" in cols else "content")
                    if search_terms:
                        clauses = []
                        params = []
                        for term in search_terms:
                            pat = f"%{term}%"
                            clauses.append(f'(LOWER("key") LIKE ? OR LOWER({val_col}) LIKE ?)')
                            params.extend([pat, pat])
                        sql = f'SELECT "key", {val_col} FROM {q_tbl} WHERE ' + " OR ".join(clauses) + " LIMIT 500"
                        rows = conn.execute(sql, params).fetchall()
                    else:
                        rows = conn.execute(f'SELECT "key", {val_col} FROM {q_tbl} LIMIT 200').fetchall()
                    for k, v in rows:
                        hay = f"{k} {v}"
                        toks = _tokenize_for_recall(hay)
                        overlap = len(query_tokens & toks)
                        if overlap > 0:
                            hits.append(
                                {
                                    "source": "ruflo-readonly",
                                    "key": str(k)[:120],
                                    "content": str(v)[:500],
                                    "score": round(overlap / max(len(query_tokens), 1), 4),
                                }
                            )
            except sqlite3.Error:
                continue
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    hits.sort(key=lambda x: x["score"], reverse=True)
    return hits[:limit]


def automatic_consent(ctx):
    from . import memory_policy
    db=getattr(ctx,"bound_db",None)
    lease=getattr(ctx,"lease",None)
    if db is None or lease is None:return False
    settings=memory_policy.state(db,lease)
    return settings["project"]["enabled"] and any(
        note["enabled"] and (item:=memory_policy.current(db,key)) and item["version"]==note["version"]
        for key,note in settings["notes"].items())


def _tool_memory_recall(ctx, args):
    from . import memory_fabric
    from .event_log import get_host_control_lock

    query = str(args["query"]).strip()
    limit = max(1, min(int(args.get("limit") or 6), 20))
    q_tokens = _tokenize_for_recall(query)
    matches = []
    unreviewed_proposals = []

    fab = memory_fabric.MemoryFabric(ctx.project_path) if ctx.project_path is not None else None
    by_id: dict[str, dict] = {}
    by_title: dict[str, dict] = {}
    if fab is not None:
        # Single refresh_provenance_validity() pass marks drifted approved/proposed entries `stale`!
        for hit in fab.search(query, only_approved=True, limit=limit):
            matches.append(
                {
                    "source": hit["source"],
                    "id": hit["id"], "revision":hit["revision"],
                    "key": hit["title"],
                    "content": hit["body"],
                    "claimType": hit["claim_type"],
                    "provenance": hit["provenance"],
                    "reviewState": "approved",
                    "trusted": True,
                    "score": hit["score"],
                }
            )
        for row in fab.list_entries(auto_refresh=False):
            by_id[str(row["id"])] = row
            by_title.setdefault(str(row["title"]), row)

    if args.get("include_ruflo", True):
        for rhit in _query_ruflo_readonly(q_tokens, limit=limit):
            matches.append({**rhit, "reviewState": "external_readonly", "trusted": False})

    # Inspect `on_demand_memory.jsonl` ONLY to surface `proposed` items in a separate `unreviewedProposals` group,
    # NEVER mixing unreviewed items into `matches`, and strictly dropping `rejected` or `stale` items!
    if ctx.project_path is not None:
        ledger = _memory_ledger_path(ctx.project_path)
        with get_host_control_lock(ledger):
            raw_lines = ledger.read_text(encoding="utf-8", errors="replace").splitlines() if ledger.is_file() else []
        for ln in raw_lines:
            if not ln.strip():
                continue
            try:
                item = json.loads(ln)
            except Exception:
                continue
            if not isinstance(item, dict):
                continue
            fid = str(item.get("fabricId") or "")
            linked = by_id.get(fid) if fid else by_title.get(str(item.get("key") or ""))
            if linked is None or linked.get("review_state") != "proposed":
                # Approved items are already in `matches`; `rejected` and `stale` items are strictly excluded!
                continue
            hay = f"{item.get('key', '')} {' '.join(item.get('tags') or [])} {item.get('content', '')}"
            toks = _tokenize_for_recall(hay)
            overlap = len(q_tokens & toks)
            if overlap > 0 or query.casefold() in hay.casefold():
                score = round((overlap + (2 if query.casefold() in hay.casefold() else 0)) / max(len(q_tokens), 1), 4)
                unreviewed_proposals.append(
                    {
                        "source": "project-on-demand-unreviewed",
                        "key": item.get("key", ""),
                        "content": item.get("content", ""),
                        "tags": item.get("tags") or [],
                        "fabricId": linked["id"],
                        "provenance": linked["provenance"],
                        "reviewState": "unreviewed",
                        "trusted": False,
                        "score": score,
                    }
                )

    matches.sort(key=lambda x: x.get("score", 0), reverse=True)
    unreviewed_proposals.sort(key=lambda x: x.get("score", 0), reverse=True)
    return {
        "ok": True,
        "query": query,
        "autoMemoryEnabled": automatic_consent(ctx),
        "matches": matches[:limit],
        "unreviewedProposals": unreviewed_proposals[:limit],
    }


def _tool_handoff_pack(ctx, args):
    from sciauto.privacy import redact

    summary = str(args["summary"]).strip()
    next_steps = [str(s).strip() for s in (args.get("next_steps") or []) if str(s).strip()]
    out_rel = str(args.get("output_path") or "reports/session_handoff.md").strip()
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, out_rel)
    target.parent.mkdir(parents=True, exist_ok=True)

    packages = builtin_harness.list_packages(ctx.project_path)
    pkg_lines = [
        f"- `{p.get('taskId')}` (rev {p.get('revision', 1)}) · phase=`{p.get('phase')}` · approved=`{p.get('approved')}`"
        for p in packages
    ] or ["- 当前无活跃分层 Harness 包。"]

    mem_count = 0
    ledger = _memory_ledger_path(ctx.project_path)
    if ledger.is_file():
        mem_count = sum(1 for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip())

    md = (
        f"# SCIAuto 跨会话科研交接单（Session Handoff）\n\n"
        f"- **生成时间**：`{_utc_now()}`\n"
        f"- **关联会话**：`{ctx.chat_id or 'standalone'}`\n"
        f"- **按需记忆条目数**：`{mem_count}`（后台自动记忆：已关闭）\n\n"
        f"## 1. 当前进展与核心结论摘要\n\n"
        f"{summary}\n\n"
        f"## 2. 工程 Harness 阶段状态\n\n"
        + "\n".join(pkg_lines)
        + "\n\n## 3. 下一步待办与验证接续点\n\n"
        + ("\n".join(f"- [ ] {step}" for step in next_steps) if next_steps else "- [ ] 读取本交接单与 HARNESS.md 后继续推进下一阶段验证。")
        + "\n"
    )
    before = target.read_bytes() if target.is_file() else b""
    after = redact(md).encode("utf-8")
    target.write_bytes(after)
    agent_tools._record_file_change(ctx, rel_posix, target, before, after)
    return {"ok": True, "handoffPath": rel_posix, "harnessCount": len(packages), "memoryCount": mem_count}


_obj_schema, _s, _i, _n, _b, _arr = agent_tools._obj_schema, agent_tools._s, agent_tools._i, agent_tools._n, agent_tools._b, agent_tools._arr

SCHEMAS = [
    _obj_schema("sciauto_quality_gate",
                "Run UB-mode & Lean-Engineering code quality gate on Python research scripts: AST cyclomatic complexity & CRAP >= 10 detection, structural duplication check, and scientific numerical hazard scan (unseeded RNG, NaN equality).",
                {"path": _s("Workspace-relative file or directory path."), "crap_threshold": _n(), "run_tests": _b(), "include_mutations": _b()},
                omit_empty_req=True),
    _obj_schema("sciauto_memory_store",
                "Submit a provenance-backed experimental finding, calibration constant, or project convention as a supervised project memory proposal (`proposed` until human approval; background auto-memory remains OFF).",
                {"key": _s(), "content": _s(), "tags": _arr(_s()), "claim_type": _s(), "provenance": {"type": "object"}},
                required=("key", "content")),
    _obj_schema("sciauto_memory_recall",
                "Recall relevant project memories on-demand and optionally cross-query local RufloCodex memory in strict read-only mode.",
                {"query": _s(), "limit": _i(), "include_ruflo": _b()}, required=("query",)),
    _obj_schema("sciauto_handoff_pack",
                "Generate a concise, source-grounded cross-session research handoff Markdown file.",
                {"summary": _s(), "next_steps": _arr(_s()), "output_path": _s()}, required=("summary",)),
]

HANDLERS = {
    "sciauto_quality_gate": _tool_quality_gate,
    "sciauto_memory_store": _tool_memory_store,
    "sciauto_memory_recall": _tool_memory_recall,
    "sciauto_handoff_pack": _tool_handoff_pack,
}
