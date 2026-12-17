"""SCIAuto Unified JSON-First CLI & MCP Server (`sciauto-research-mcp`).

Supports three clean execution modes from one MIT codebase:
1) Standard MCP JSON-RPC 2.0 over stdio (`python -m workbench.research_mcp_server`)
2) JSON-first deterministic CLI (`python -m workbench.research_mcp_server --cli <tool> --args '{...}'`)
3) Containerized HTTP JSON-RPC + `/healthz` daemon (`python -m workbench.research_mcp_server --http-port 8766`)
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack, suppress
import hashlib
from http.server import ThreadingHTTPServer
from itertools import islice
import json
import logging
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
from threading import current_thread, main_thread
from urllib.error import HTTPError
from urllib.parse import quote, urlencode

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from workbench import academic_closures, agent_tools, citation_audit, dag_executor, integrity_gates

from workbench.mcp_providers.schemas_and_sources import (  # noqa: F401
    DEFAULT_RESULTS_PER_SOURCE,
    DEFAULT_SEARCH_SOURCES,
    MAX_RESULTS_PER_SOURCE,
    MCP_TOOLS,
    SUPPORTED_ACADEMIC_SOURCES,
    _TOOL_ALIASES,
    _call_fetcher,
    _default_fetch,
    _norm_doi,
    _norm_title_key,
    _parse_sources,
    _public_query,
)
from workbench.mcp_providers.source_harvesters import (  # noqa: F401
    _resolve_confined_mcp_dir,
    _safe_extract_arxiv_tex,
    _search_single_source,
    _title_overlap_ratio,
    _verify_pdf_bytes,
)


def package_version():
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("sciauto")
    except PackageNotFoundError:
        import tomllib
        from pathlib import Path
        return tomllib.loads((Path(__file__).resolve().parents[1]/"pyproject.toml").read_text("utf8"))["project"]["version"]


def _search_sources(sources, query, limit, year, fetcher):
    from workbench.mcp_providers.search_coverage import failed_source, observe_source

    responses = {s: ([], "unsupported", "unsupported source", None, [])
                 for s in sources if s not in SUPPORTED_ACADEMIC_SOURCES}
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(sources)))) as pool:
        futures = {pool.submit(observe_source, _search_single_source, s, query, limit, year, fetcher): s
                   for s in sources if s not in responses}
        for future in as_completed(futures):
            source = futures[future]
            try:
                responses[source] = future.result()
            except Exception as exc:
                responses[source] = failed_source(exc, [])
    return responses


def _epmc_pdf(data):
    rows = (data.get("resultList") or {}).get("result") or ()
    pmcid = next(iter(rows), {}).get("pmcid")
    if pmcid:
        return f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={pmcid}&blobtype=pdf"


def _pdf_urls(fetcher, direct, doi):
    urls = [("direct", direct)] if direct else []
    if not doi:
        return urls
    if doi.startswith("10.48550/arxiv."):
        aid = doi.removeprefix("10.48550/arxiv.")
        urls.append(("arxiv_oa", f"https://arxiv.org/pdf/{aid}.pdf"))

    def lookup(tier, endpoint, extract):
        try:
            url = extract(_call_fetcher(fetcher, endpoint))
            if url:
                urls.append((tier, str(url)))
        except Exception as exc:
            logging.getLogger(__name__).debug("%s lookup skipped: %s", tier, exc)

    encoded = quote(doi, safe="/")
    query = urlencode({"query": f'DOI:"{doi}"', "format": "json", "pageSize": 1})
    lookup("europepmc_oa", f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?{query}", _epmc_pdf)
    lookup("openalex_oa", f"https://api.openalex.org/works/https://doi.org/{encoded}",
           lambda data: (data.get("open_access") or {}).get("oa_url"))
    email = os.environ.get("UNPAYWALL_EMAIL", "").strip()
    if email:
        lookup("unpaywall_oa", f"https://api.unpaywall.org/v2/{encoded}?" + urlencode({"email": email}),
               lambda data: (data.get("best_oa_location") or {}).get("url_for_pdf"))
    return urls


def _pdf_identity(verified, verdict):
    if verified:
        return "pending" if verdict == "verified_structure" else "verified"
    if verdict.startswith("article identity unconfirmed"):
        return "pending"
    if verdict.startswith("article DOI mismatch"):
        return "conflict"


def _save_pdf(fetcher, urls, save_dir, doi, title):
    from sciauto import fs_atomic

    slug = re.sub(r"[^a-z0-9]+", "-", (title or doi).lower()).strip("-")[:48] or "paper"
    errors, candidates = [], []
    for tier, url in urls:
        try:
            data = _call_fetcher(fetcher, url, raw=True)
            ok, verdict = _verify_pdf_bytes(data, expected_doi=doi, expected_title=title)
            identity = _pdf_identity(ok, verdict)
            if identity is None:
                errors.append(f"{tier}: {verdict}")
                continue
            digest = hashlib.sha256(data).hexdigest()
            dest = save_dir / f"{slug}-{digest[:12]}.pdf"
            fs_atomic.atomic_write_bytes(dest, data)
            saved = {"savedPath": str(dest), "sha256": digest}
            if ok:
                return {"ok": True, "identity": identity, "tier": tier, "verification": verdict,
                        **saved, "sizeBytes": len(data)}
            candidates.append({"identity": identity, "tier": tier, **saved, "reason": verdict})
        except Exception as exc:
            errors.append(f"{tier}: {str(exc)[:180]}")
    return {"ok": False, "error": "; ".join(errors) or "article identity unconfirmed", "candidates": candidates}


def _bibtex(title, authors, journal, year, volume, doi):
    family = authors[0].split()[-1] if authors else "ref"
    cite_key = (re.sub(r"[^a-z0-9]+", "", family.lower()) or "ref") + (year or "nd")
    fields = {"title": title, "author": " and ".join(map(str, authors)), "journal": journal,
              "year": year, "volume": volume, "doi": doi}
    lines = [f"  {key} = {{{value}}}," for key, value in fields.items() if value]
    return "\n".join([f"@article{{{cite_key},", *lines, "}"])


def _metadata_error(audit, title, doi):
    # A sparse citation is allowed only when the authority confirms every supplied field.
    submitted = (field for field in audit["fields"].values() if field["submitted"] or field["status"] == "unresolved")
    if (audit["status"] not in {"verified", "incomplete"} or not (title or doi)
            or any(field["status"] != "match" for field in submitted)):
        return audit.get("verificationStatus") or audit["status"] or "unverified"


def _citation_result(audit, entailment):
    fields = audit["fields"]
    doi, title, year = (str(audit[k] or "") for k in ("doi", "remoteTitle", "remoteYear"))
    authors = list(fields["authors"]["authority"] or ())
    journal, volume = (str(fields[k]["authority"] or "") for k in ("journal", "volume"))
    error = _metadata_error(audit, title, doi)
    verified = error is None
    if verified and entailment is not None and entailment["status"] != "supported":
        error = entailment["status"]
    return {
        "ok": True, "verified": error is None, "metadataVerified": verified, "doi": doi,
        "metadata": {"title": title, "authors": authors, "year": year, "journal": journal},
        "bibtex": _bibtex(title, authors, journal, year, volume, doi) if verified else "",
        **({"error": error} if error else {}),
        "metadataAudit": audit, "claimEntailment": entailment,
    }


def _section_result(proc):
    try:
        output = json.loads(proc.stdout)
    except (ValueError, RecursionError):
        output = None
    if isinstance(output, dict) and (output.get("ok") is False or (output.get("ok") is True and not proc.returncode)):
        return output
    return {"ok": False, "error": proc.stderr.decode("utf-8", errors="replace")[:240] or "Section worker failed"}


def _section_input(root, rel_pdf):
    from workbench._pdf_section_worker import MAX_PDF_BYTES

    if not rel_pdf or ".." in Path(rel_pdf).parts or Path(rel_pdf).is_absolute():
        raise ValueError("pdf_path must be a safe relative path inside pdf_root")
    if not root.is_dir():
        raise ValueError(f"PDF file not found under pdf_root: {rel_pdf}")
    target, _ = agent_tools.resolve_workspace_path(root, rel_pdf)
    if not target.is_file():
        raise ValueError(f"PDF file not found under pdf_root: {rel_pdf}")
    with target.open("rb") as stream:
        data = stream.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise ValueError(f"PDF exceeds {MAX_PDF_BYTES // (1024 ** 2)} MiB safety limit")
    return data


def _dataset_files(records):
    names = (s.get("rfilename") for s in records if isinstance(s, dict))
    valid = (name for name in names if isinstance(name, str) and name.strip())
    return list(islice(valid, 20))


def _dataset_result(info, requested):
    dataset = info.get("id")
    if info.get("error") or not isinstance(dataset, str) or not dataset.strip():
        raise ValueError(info.get("error") or "Dataset response has no identifier")
    if requested != dataset and ("/" in requested or dataset.rpartition("/")[2] != requested):
        raise ValueError(f"Requested dataset {requested} does not match returned identifier {dataset}")
    return {"ok": True, "datasetId": dataset, "downloads": info.get("downloads"),
            "license": (info.get("cardData") or {}).get("license") or "unspecified", "fileSample": _dataset_files(info.get("siblings") or ())}


class _ResearchTools:
    """One request's arguments and capabilities. Only advertised methods are dispatchable."""

    def __init__(self, name, args, fetch_fn, host):
        self.args = args
        self.fetch_fn = fetch_fn
        self.host = host
        # Bound CLI actions derive authority exclusively from the host.
        path = None if name == "bound_scientific_cli" else args.get("project_path")
        self._project = Path(path).resolve() if path else None

    def fetcher(self, *args, **kwargs):
        try:
            return (self.fetch_fn or _default_fetch)(*args, **kwargs)
        except HTTPError as exc:
            # Adapters still need the status and Retry-After, but never the response stream.
            with suppress(OSError):
                exc.close()
            raise

    def _text(self, key):
        return str(self.args.get(key) or "")

    def _object(self, key):
        value = self.args.get(key)
        return value if isinstance(value, dict) else None

    def bound_scientific_cli(self):
        from workbench.bound_cli import bound_action
        return bound_action(self.args, self.host)

    def paper_search(self):
        from uuid import uuid4
        from workbench.mcp_providers.cache import GLOBAL_MCP_CACHE as cache
        from workbench.mcp_providers.extended_sources import _year_bounds
        from workbench.mcp_providers.search_coverage import search_result

        original = self._text("query").strip()
        query = _public_query(original)
        limit = max(1, min(int(self.args.get("max_results") or DEFAULT_RESULTS_PER_SOURCE), MAX_RESULTS_PER_SOURCE))
        year = self._text("year").strip()
        _year_bounds(year)
        requested = self.args.get("sources")
        sources = _parse_sources(requested)
        defaults = requested in (None, "default", "")
        workspace = self._project if self.fetch_fn is None else None
        key = cache.make_key(
            "paper_search_coverage_v4",
            {"q": query, "sources": sources, "limit": limit, "year": year, "project": str(self._project or "")},
            fetcher_tag=cache.fetcher_tag(self.fetch_fn),
        )
        if not self.args.get("bypass_cache"):
            cached = cache.get(key, workspace_path=workspace)
            if isinstance(cached, dict) and cached.get("coverage", {}).get("status") == "complete":
                return {**cached, "cached": True, "privacyGeneralized": query != original}
        started, search_id = cache.start_search(), uuid4().hex
        responses = _search_sources(sources, query, limit, year, self.fetcher)
        fallback = []
        if defaults and all(row[1] == "failed" for row in responses.values()):
            fallback = ["crossref"]
            sources.extend(fallback)
            responses.update(_search_sources(fallback, query, limit, year, self.fetcher))
        result = search_result(query, sources, limit, year, responses, search_id, started)
        result["coverage"]["fallbackSources"] = fallback
        cache.put(key, result, workspace_path=workspace)
        return {**result, "privacyGeneralized": query != original}

    def paper_citation_graph(self):
        from workbench.mcp_providers.citation_graph import citation_graph
        return citation_graph(self.args, self.fetcher)

    def paper_fetch_arxiv_tex(self):
        raw_id = self._text("arxiv_id").strip()
        clean_id = re.sub(r"^arXiv:", "", raw_id, flags=re.I)
        if not re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z\-]+/\d{7})(?:v[1-9]\d*)?", clean_id, re.I):
            raise ValueError(f"Invalid arXiv identifier: {raw_id!r}")
        try:
            base = _resolve_confined_mcp_dir(self._project, self._text("save_dir"), "ref-papers")
            save_dir = base / clean_id.replace("/", "_")
            archive = _call_fetcher(self.fetcher, f"https://arxiv.org/e-print/{clean_id}", raw=True)
            files = _safe_extract_arxiv_tex(archive, save_dir)
            preview = ""
            if files:
                first_tex = next((f for f in files if f.endswith(".tex")), files[0])
                preview = (save_dir / first_tex).read_text(encoding="utf-8", errors="replace")[:3000]
            return {"ok": bool(files), "arxivId": clean_id, "extractedDir": str(save_dir),
                    "files": files, "texPreview": preview}
        except Exception as exc:
            return {"ok": False, "arxivId": clean_id, "error": str(exc)[:240], "files": []}

    def paper_download_verified_pdf(self):
        try:
            save_dir = _resolve_confined_mcp_dir(self._project, self._text("save_dir"), "ref-papers/pdfs")
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:240]}
        save_dir.mkdir(parents=True, exist_ok=True)
        doi = _norm_doi(self._text("doi"))
        urls = _pdf_urls(self.fetcher, self._text("pdf_url").strip(), doi)
        if not urls:
            return {"ok": False, "error": "Provide pdf_url or doi to locate an open-access PDF"}
        return _save_pdf(self.fetcher, urls, save_dir, doi, self._text("expected_title").strip())

    def paper_extract_sections(self):
        try:
            root = _resolve_confined_mcp_dir(self._project, self._text("pdf_root"), "ref-papers/pdfs")
            data = _section_input(root, self._text("pdf_path").strip())
            config = {"max_pages": int(self.args.get("max_pages") or 35),
                      "max_chars": int(self.args.get("max_chars") or 64000)}
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "workbench._pdf_section_worker", json.dumps(config)],
                input=data, capture_output=True, timeout=30,
                env={**os.environ, "PYTHONPATH": str(REPO_ROOT), "PYTHONIOENCODING": "utf-8"},
            )
            return _section_result(proc)
        except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
            return {"ok": False, "error": str(exc)[:240]}

    def dataset_verify(self):
        dataset = self._text("dataset_id").strip().strip("/")
        if not dataset or ".." in dataset:
            raise ValueError("dataset_id is required")
        try:
            info = _call_fetcher(self.fetcher, f"https://huggingface.co/api/datasets/{quote(dataset, safe='/')}")
            return _dataset_result(info, dataset)
        except Exception as exc:
            return {"ok": False, "datasetId": dataset, "error": str(exc)[:220]}

    def citation_verify(self):
        entry = self._object("entry")
        if entry is None:
            doi = self._text("doi").strip()
            title = (self._text("expected_title") or self._text("title")).strip()
            if not doi and not title:
                raise ValueError("entry object or doi is required")
            entry = {k: v for k, v in (("doi", doi), ("title", title)) if v}
        audit = citation_audit.verify(entry, lambda url: _call_fetcher(self.fetcher, url))
        entailment = None
        if self.args.get("claim"):
            key = next((entry[k] for k in ("key", "id", "doi", "title") if entry.get(k)), "ref")
            entailment = integrity_gates.verify_claim_source_entailment(
                claim=self._text("claim"), citation_key=str(key),
                source_excerpt=self._text("source_excerpt"), locator=self._text("locator"),
            )
        return _citation_result(audit, entailment)

    def prose_deai_audit(self):
        text = self._text("text")
        cot = academic_closures.clean_cot_leakage(None, text=text, apply=False)
        audit = academic_closures.audit_academic_prose(text)
        preview = None
        if self.args.get("humanize", True) and text.strip():
            preview = academic_closures.humanize_bilingual(
                None, text=cot["cleanedText"], lang=self._text("lang") or "en", apply=False,
            )
        return {"ok": True, "proseAudit": audit, "cotCleaned": cot, "humanizedPreview": preview}

    def integrity_failure_audit(self):
        seven = integrity_gates.audit_seven_failure_modes(
            code_text=self._text("code_text"), manuscript_text=self._text("manuscript_text"),
            run_meta=self._object("run_meta"),
        )
        score = self.args.get("evidence_score")
        convergence = integrity_gates.evaluate_review_convergence(
            round_index=int(self.args.get("round_index") or 1),
            evidence_score=float(score) if score is not None else 4.0,
        )
        return {"ok": True, **seven, "reviewConvergence": convergence}

    def dag_workflow_validate(self):
        with tempfile.TemporaryDirectory(prefix="sciauto-mcp-dag-") as tmp:
            ctx = agent_tools.ToolContext(project_path=Path(tmp), chat_id="mcp", job_id="0" * 32, plan_mode=True)
            return dag_executor.execute_dag_workflow(ctx, {**self.args, "action": "plan_validate"})

    def paper_translate_arxiv_tex(self):
        from workbench.mcp_providers.arxiv_tex_translator import translate_arxiv_tex_source

        return translate_arxiv_tex_source(
            self._project, tex_path=self._text("tex_path"), tex_source=self._text("tex_source"),
            glossary=self._object("glossary"), compile_pdf=bool(self.args.get("compile_pdf")),
        )


# Bind trusted schema names once. Never resolve client-supplied attributes on a request.
_TOOL_HANDLERS = {tool["name"]: getattr(_ResearchTools, tool["name"]) for tool in MCP_TOOLS}


def dispatch_research_mcp_tool(name: str, arguments: dict | None = None, *, fetch_fn=None, host=None) -> dict:
    key = str(name or "").strip()
    canonical = _TOOL_ALIASES.get(key, key)
    tools = _ResearchTools(canonical, arguments if isinstance(arguments, dict) else {}, fetch_fn, host)
    handler = _TOOL_HANDLERS.get(canonical)
    if handler is None:
        raise ValueError(f"Unknown MCP tool: {name!r}")
    return handler(tools)


def _tool_reply(params, fetch_fn):
    name = str(params.get("name") or "")
    try:
        payload = dispatch_research_mcp_tool(name, params.get("arguments"), fetch_fn=fetch_fn)
        text = json.dumps(payload, ensure_ascii=False)
        result = {"structuredContent": payload, "isError": not bool(payload.get("ok", True))}
    except Exception as exc:
        text = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)
        result = {"isError": True}
    return {"content": [{"type": "text", "text": text}], **result}


def handle_jsonrpc_message(msg: dict, *, fetch_fn=None) -> dict | None:
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    method = msg.get("method")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    response = {"jsonrpc": "2.0", "id": msg.get("id")}
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        supported = ("2024-11-05", "2025-03-26", "2025-06-18")
        requested = params.get("protocolVersion")
        result = {
            "protocolVersion": requested if requested in supported else supported[-1],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "sciauto-research-mcp", "version": package_version(), "license": "MIT"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": MCP_TOOLS}
    elif method == "tools/call":
        result = _tool_reply(params, fetch_fn)
    else:
        return {**response, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {**response, "result": result}


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError, AttributeError):
                pass


def serve_stdio() -> int:
    _ensure_utf8_stdio()
    init_ppid = os.getppid() if hasattr(os, "getppid") else 0
    for raw_line in sys.stdin:
        if os.name == "posix" and init_ppid > 1 and os.getppid() == 1:
            break
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            resp = handle_jsonrpc_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


def build_http_server(host: str, port: int) -> ThreadingHTTPServer:
    from docker.rpc_http import RpcHandler
    from workbench.container_rpc import resolve_shared_secret

    shared_secret = resolve_shared_secret()
    if not shared_secret and (os.environ.get("SCIAUTO_INTERNAL_RPC_SECRET_FILE") or
                              host not in ("127.0.0.1", "::1", "localhost")):
        raise ValueError("Paper MCP requires a shared secret for a configured file or non-loopback bind")

    class McpHttpHandler(RpcHandler):
        secret = shared_secret
        limits = {"/mcp": 2 * 1024 * 1024}

        def health(self):
            return {
                "ok": True,
                "service": "sciauto-research-mcp",
                "tools": len(MCP_TOOLS),
                "sources": len(SUPPORTED_ACADEMIC_SOURCES),
            }

        def dispatch(self, payload):
            response = handle_jsonrpc_message(payload)
            self._send_json(202 if response is None else 200, response)

    return ThreadingHTTPServer((host, port), McpHttpHandler)


def serve_http(host: str, port: int) -> int:
    with ExitStack() as cleanup:
        srv = build_http_server(host, port)
        cleanup.callback(srv.server_close)
        # Linux PID 1 needs an explicit SIGTERM handler. Unwind the listener on
        # its own thread: calling shutdown() there would wait for itself.
        if current_thread() is main_thread():
            for signum in (signal.SIGTERM, signal.SIGINT):
                previous = signal.getsignal(signum)
                if previous is not None:  # Leave non-Python handlers untouched.
                    cleanup.callback(signal.signal, signum, previous)
                    signal.signal(signum, signal.default_int_handler)
        with suppress(KeyboardInterrupt):
            srv.serve_forever()
    return 0


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=str, help="Invoke one tool directly in JSON-first CLI mode")
    parser.add_argument("--args", type=str, default="{}", help="JSON object arguments for --cli")
    parser.add_argument("--http-port", type=int, help="Run containerized HTTP JSON-RPC + /healthz server on port")
    parser.add_argument("--bind", type=str, default="0.0.0.0", help="Bind address for --http-port mode")
    parsed = parser.parse_args(argv)

    if parsed.cli:
        try:
            args = json.loads(parsed.args)
            if not isinstance(args, dict):
                raise ValueError("--args requires a JSON object")
            payload = dispatch_research_mcp_tool(parsed.cli, args)
        except Exception as exc:
            payload = {"ok": False, "error": str(exc)}
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0 if payload.get("ok", True) else 1

    if parsed.http_port:
        return serve_http(parsed.bind, parsed.http_port)

    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
