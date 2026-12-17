"""Skills, Research MCP, Memory Evolution & Scientific Integrity RPC Router (`frontend/rpc/evolution_rpc.py`)."""
from __future__ import annotations
import logging

from sciauto.contracts import DomainError
from workbench import (
    academic_closures,
    agent_tools,
    experience_evolver,
    integrity_gates,
    memory_fabric,
    research_mcp_server,
    skill_router,
    toolpack_router,
)


def _handle_builtin_skills(_lib, _key, args: dict) -> dict:
    include_body = bool(args.get("includeBody", False))
    items = []
    for sk in skill_router.discover_builtin_skills():
        raw = sk.get("raw", "")
        items.append(
            {
                "slug": sk["slug"],
                "name": sk["name"],
                "description": sk["description"],
                "license": sk["license"],
                "domain": sk["domain"],
                "estimatedTokens": max(60, len(raw) // 4),
                **({"body": raw} if include_body else {}),
            }
        )
    return {"ok": True, "items": items}


def _handle_runtime_catalogue(lib,key,args):
    import local_mcp_agent_bridge as bridge
    with lib.selected(lib._home_target_key(key)) as (project,lease,_):
        project.check(lease,"manage")
        return {"items":bridge.lifecycle_rows()}


def _handle_mcp_research(lib, key, args: dict) -> dict:
    tool_name = str(args.get("tool") or "academic_search").strip()
    tool_args = dict(args.get("toolArgs") or {}) if isinstance(args.get("toolArgs"), dict) else {}
    if tool_name=="bound_scientific_cli" and tool_args.get("action","schemas")!="schemas":
        with lib.selected(lib._home_target_key(key)) as (project,lease,_jobs):
            access="write" if tool_args.get("action")=="execute" else "read"
            return research_mcp_server.dispatch_research_mcp_tool(tool_name,tool_args,
                host=(project,lease,lambda:project.check(lease,access)))
    if key and key != "default" and "project_path" not in tool_args:
        try:
            target_key = lib._home_target_key(key)
            with lib.selected(target_key) as (project, lease, _jobs):
                project.check(lease, "read")
                tool_args["project_path"] = str(project.path)
        except Exception as _exc:
            logging.getLogger(__name__).debug("optional project_path resolution for MCP bridge skipped: %s", _exc)
    return research_mcp_server.dispatch_research_mcp_tool(tool_name, tool_args)


def _handle_promote_micro_skill(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "write")
        chat_id = str(args.get("chat") or "").strip()
        ms_store = experience_evolver.RepoMicroSkillStore(project.path)
        res_ms = ms_store.promote_candidate(str(args.get("skillId") or ""), edited_rule=args.get("rule"))
        lib._publish_event("rail", project=target_key, chat=chat_id)
        return res_ms


def _handle_dismiss_micro_skill(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "write")
        chat_id = str(args.get("chat") or "").strip()
        ms_store = experience_evolver.RepoMicroSkillStore(project.path)
        res_dm = ms_store.dismiss_candidate(str(args.get("skillId") or ""))
        lib._publish_event("rail", project=target_key, chat=chat_id)
        return {"ok": True, "dismissed": bool(res_dm)} if isinstance(res_dm, bool) else res_dm


def _handle_review_hypothesis_proposal(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "write")
        chat_id = str(args.get("chat") or "").strip()
        fab = memory_fabric.MemoryFabric(project.path)
        prop_id = str(args.get("proposalId") or "").strip()
        decision = str(args.get("decision") or "").strip().lower()
        if decision not in {"approve", "reject"}:
            raise ValueError("请明确选择确认或驳回假设提案")
        review = fab.reject_hypothesis_proposal if decision == "reject" else fab.approve_hypothesis_proposal
        res_hp = review(prop_id, reviewer="user", check_write=lambda: project.check(lease, "write"))
        lib._publish_event("rail", project=target_key, chat=chat_id)
        return {"ok": True, "result": res_hp, "proposals": fab.list_hypothesis_proposals()}


def _handle_evolution_state(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        ws = project.path
        chat_id = str(args.get("chat") or "").strip()
        ms_snap = experience_evolver.RepoMicroSkillStore(ws).snapshot()
        pack_state = toolpack_router.get_session_pack_state(chat_id, project_id=project.id, workspace_path=ws) if chat_id else {"ttlByPack": {}}
        ttl_map = pack_state.get("ttlByPack") or {}
        core_tools = toolpack_router.offered_tools(prompt="")
        fab = memory_fabric.MemoryFabric(ws)
        return {
            "ok": True,
            "microSkills": ms_snap,
            "hypothesisProposals": fab.list_hypothesis_proposals(),
            "toolpacks": {
                "coreToolCount": len(core_tools),
                "coreBudgetMax": 20,
                "mounted": [{"id": pid, "ttlTurns": ttl} for pid, ttl in sorted(ttl_map.items())],
                "available": [p["id"] for p in toolpack_router.OPTIONAL_PACKS],
            },
            "recallCounts": fab.recall_counts_snapshot(),
        }


def _handle_evolve_hypothesis(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "write")
        chat_id = str(args.get("chat") or "").strip()
        fab = memory_fabric.MemoryFabric(project.path)
        entry = fab.evolve_hypothesis(
            str(args.get("memoryId") or "").strip(),
            outcome=str(args.get("outcome") or "").strip(),
            expected_revision=args.get("expectedRevision"),
            evidence_note=args.get("evidenceNote"),
            check_write=lambda: project.check(lease, "write"),
            provenance=args.get("provenance") if isinstance(args.get("provenance"), dict) else None,
            reviewer="user",
        )
        lib._publish_event("rail", project=target_key, chat=chat_id)
        return {"ok": True, "entry": entry}


def _handle_audit_doc_rot(lib, key, _args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        return memory_fabric.MemoryFabric(project.path).audit_doc_rot()


def _handle_export_benchmark(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "write")
        from workbench import agent_tools,research_planning_pack
        ctx=agent_tools.ToolContext(project_path=project.path,job_id="",chat_id=args.get("chat",""),lease=lease,
                                    guard=lambda:project.check(lease,"write"))
        ctx.host_project=project
        res = research_planning_pack._h_trajectory(ctx, dict(action=args.get("benchmarkAction","export"),episode=args.get("episode"),
            case_id=args.get("caseId"),prompt=args.get("prompt"),initial_files=args.get("initialFiles"),oracle_files=args.get("oracleFiles"),
            wrong_files=args.get("wrongFiles"),verifier_code=args.get("verifierCode")))
        lib._publish_event("files", project=target_key)
        return res


def _handle_prose_audit(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        ws = project.path
        raw_text = str(args.get("text") or "")
        rel_path = str(args.get("path") or "").strip()
        if not raw_text and rel_path:
            target_f, _ = agent_tools.resolve_workspace_path(ws, rel_path)
            if target_f.is_file():
                raw_text = target_f.read_text(encoding="utf-8", errors="replace")
        res_p = academic_closures.audit_academic_prose(raw_text)
        return {"ok": True, **res_p, "totalViolations": sum(int(v) for v in (res_p.get("counts") or {}).values())}


def _handle_integrity_audit(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        ws = project.path
        mode = str(args.get("mode") or "failure-modes").strip()
        project.check(lease, "write" if mode == "blind-commit" else "read")
        if mode == "failure-modes":
            from workbench import manuscript_io
            text = (manuscript_io.preview(ws, args["path"], "integrity-audit")[2].decode("utf-8-sig")
                    if args.get("path") else args.get("manuscriptText", ""))
            return integrity_gates.audit_seven_failure_modes(
                code_text=args.get("codeText", ""),
                code_path=args.get("codePath", ""),
                code_language=args.get("codeLanguage", ""),
                manuscript_text=text,
                run_meta=args.get("runMeta"),
                workspace=ws,
            )
        if mode == "claim-entailment":
            return integrity_gates.verify_claim_source_entailment(
                claim=str(args.get("claim") or ""),
                citation_key=str(args.get("citationKey") or ""),
                source_excerpt=str(args.get("sourceExcerpt") or ""),
                locator=str(args.get("locator") or ""),
                workspace=ws,
                source_path=str(args.get("sourcePath") or ""),
            )
        if mode == "review-convergence":
            return integrity_gates.evaluate_review_convergence(
                round_index=int(args.get("roundIndex") or 1),
                evidence_score=float(args.get("evidenceScore") or 0.0),
                max_score=float(args.get("maxScore") or 5.0),
            )
        if mode in ("blind-commit", "blind-verify"):
            if ("payload" in args) == ("prediction" in args):
                raise ValueError("请提供一份明确的盲法预测内容")
            payload = args.get("payload", {"prediction": args.get("prediction")})
            identifier = args.get("commitmentId")
            if mode == "blind-commit":
                return integrity_gates.commit_blind_prediction(ws, commitment_id=identifier, prediction_payload=payload)
            return integrity_gates.verify_blind_prediction(ws, commitment_id=identifier, revealed_payload=payload)
        raise DomainError("unknown_integrity_mode", f"未知的诚信核验模式: {mode}", http_status=400)


def _handle_context_timeline(lib, key, args: dict) -> dict:
    from workbench import telemetry

    chat = str(args.get("chat") or "").strip()
    if not chat:
        return telemetry.context_efficiency_snapshot()
    with lib.selected(lib._home_target_key(key)) as (project, lease, jobs):
        with project.transaction() as db:
            project.authorize(db, lease)
            jobs._chat(db, lease, chat)
            data = telemetry.context_efficiency_snapshot(chat)
    return {name: data[name] for name in ("ok", "chatTimeline", "events", "family", "activeChat")}


def _handle_hypothesis_tree(lib, key, args: dict) -> dict:
    from workbench import hypothesis_tree

    target_key = lib._home_target_key(key)
    sub_op = str(args.get("treeOp") or "snapshot").strip().lower()
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read" if sub_op == "snapshot" else "write")
        tree = hypothesis_tree.HypothesisThoughtTree(project.path)
        if sub_op == "add":
            node = tree.add_node(
                title=str(args.get("title") or ""),
                parent_id=args.get("parentId"),source=hypothesis_tree.message_source(project,lease,args.get("chat"),args.get("source")),premises=args.get("premises",[]),
                rationale=str(args.get("rationale") or ""),
            )
            return {"ok": True, "node": node, **tree.snapshot()}
        if sub_op=="restate":
            return tree.restate(args["nodeId"],args["aliasId"])
        if sub_op == "transition":
            res = tree.transition_node(
                str(args.get("nodeId") or ""),
                new_state=str(args.get("newState") or "investigating"),
                evidence=str(args.get("evidence") or ""),
            )
            return {**res, **tree.snapshot()}
        return tree.snapshot()


def _handle_release_gate(lib, key, args: dict) -> dict:
    from workbench import release_gate

    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        from workbench import manuscript_io, manuscript_scope, metric_evidence, agent_tools
        manifest = args
        manifest_sha = None
        if args.get("manifestPath"):
            raw=manuscript_io.preview(project.path,args["manifestPath"],"release-manifest")[2]
            manifest=manuscript_scope.parse_manifest(raw)
            manifest_sha=manuscript_scope.digest(raw)
        path=manifest.get("manuscriptPath") or args.get("path")
        if args.get("path") and path!=args["path"]:
            raise ValueError("所选稿件与发布清单不符")
        manuscript = (manuscript_io.preview(project.path,path,"release-gate")[2].decode("utf-8-sig")
                      if path else args.get("manuscriptText", ""))
        if not isinstance(manuscript, str):
            manuscript = ""
        ctx=agent_tools.ToolContext(project_path=project.path, job_id="", project_id=project.id, chat_id=str(args.get("chat") or ""), lease=lease,
                                    guard=lambda: project.check(lease,"read"))
        ctx.host_project = project
        integrity_inputs, manifest_sha = manuscript_scope.supplemental_inputs(project.path,manifest,manifest_sha)
        result = release_gate.validate_manuscript_release_gate(
            project.path, manuscript_text=manuscript, manuscript_path=path, review_ctx=ctx, manifest_sha=manifest_sha, integrity_inputs=integrity_inputs, claim_inventory=manifest.get("claimInventory") or (),
            figures_manifest=manifest.get("figuresManifest") or (), contributions=manifest.get("contributions") or (),
            protocol=manifest.get("protocol"), protocol_resolver=lambda ref:metric_evidence.frozen_protocol(ctx,ref), evidence_resolver=lambda ref: metric_evidence.assessment(ctx,ref,"reproduction"),
        )
        if path:
            text, versions = manuscript_scope.document(project.path, path)
            if versions != result["bodyReview"]["files"]:
                raise ValueError("校验期间稿件改变，请重读")
            prose=academic_closures.audit_academic_prose(text)
            result["prose"]=dict(prose,totalViolations=sum(prose.get("counts",{}).values()))
        if args.get("action") == "review-release-source":
            from workbench.manuscript_scope import record_review
            if not path or not ctx.chat_id or args.get("version") != result["bodyReview"]["version"]:
                raise ValueError("稿件或证据已换版，请重新核验")
            with project.transaction(write=True) as db:
                project.authorize(db, lease, "write")
                _jobs._chat(db, lease, ctx.chat_id)
                rev = record_review(db, lease, ctx.chat_id, result["bodyReview"], args.get("subject"),
                                    args.get("decision"), args.get("reason"), args.get("base"))
            return dict(ok=True, revision=rev)
        return result


def _poppler_page_count(path, rendered_count, flags):
    """A successful partial render alone cannot establish the document length."""
    import re
    import subprocess

    try:
        info = subprocess.run(["pdfinfo", str(path)], capture_output=True, check=True,
                              timeout=5, creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return None
    counts = re.findall(rb"^Pages:[ \t]*([0-9]{1,10})[ \t]*\r?$", info.stdout, re.MULTILINE)
    if len(counts) == 1 and int(counts[0]) >= rendered_count:
        return int(counts[0])
    return None


def _handle_render_pdf_pages(_lib, _key, args: dict) -> dict:
    import base64
    import io
    from pathlib import Path
    import subprocess
    import tempfile

    raw_b64 = str(args.get("pdfBase64") or "").strip()
    if not raw_b64:
        return {"ok": False, "pageCount": 0, "pages": []}
    try:
        pdf_bytes = base64.b64decode(raw_b64)
    except Exception:
        return {"ok": False, "pageCount": 0, "pages": []}
    if not pdf_bytes.startswith(b"%PDF-"):
        return {"ok": False, "pageCount": 0, "pages": []}

    max_pages = max(1, min(12, int(args.get("maxPages") or 8)))
    dpi = max(96, min(220, int(args.get("dpi") or 150)))
    first = args.get("firstPage", 1)
    if type(first) is not int or not 1 <= first <= 1000000:
        return {"ok": False, "pageCount": 0, "pages": []}
    start, stop = first - 1, first - 1 + max_pages

    try:
        import pypdfium2 as pdfium  # type: ignore

        doc = pdfium.PdfDocument(pdf_bytes)
        try:
            total = len(doc)
            pages = []
            for idx in range(start, min(total, stop)):
                page = doc[idx]
                pil_img = page.render(scale=dpi / 72.0).to_pil()
                buf = io.BytesIO()
                pil_img.save(buf, format="PNG")
                pages.append(base64.b64encode(buf.getvalue()).decode("ascii"))
            if pages:
                return {"ok": True, "pageCount": total, "pages": pages}
        finally:
            doc.close()
    except (ImportError, OSError, RuntimeError, ValueError):
        pass  # silent-ok: pypdfium2 unavailable or failed, fall back to pymupdf/pdftoppm

    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            total = len(doc)
            pages = [
                base64.b64encode(doc[idx].get_pixmap(dpi=dpi).tobytes("png")).decode("ascii")
                for idx in range(start, min(total, stop))
            ]
            if pages:
                return {"ok": True, "pageCount": total, "pages": pages}
        finally:
            doc.close()
    except (ImportError, OSError, RuntimeError, ValueError):
        pass  # silent-ok: pymupdf unavailable or failed, fall back to pdftoppm

    try:
        with tempfile.TemporaryDirectory(prefix="sciauto-pdf-png-") as tmp:
            tmp_p = Path(tmp)
            in_pdf = tmp_p / "in.pdf"
            in_pdf.write_bytes(pdf_bytes)
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                ["pdftoppm", "-png", "-r", str(dpi), "-f", str(first), "-l", str(stop),
                 str(in_pdf), str(tmp_p / "page")],
                capture_output=True,
                timeout=30,
                creationflags=cflags,
                check=True,
            )
            pngs = sorted(tmp_p.glob("page-*.png"), key=lambda path: int(path.stem.removeprefix("page-")))
            pages = [base64.b64encode(p.read_bytes()).decode("ascii") for p in pngs[:max_pages]]
            if pages:
                total = _poppler_page_count(in_pdf, start + len(pages), cflags)
                return {"ok": True, "pageCount": total, "pages": pages}
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # silent-ok: pdftoppm unavailable or failed, return empty rasterization

    return {"ok": False, "pageCount": 0, "pages": []}


def _handle_study(lib,key,args):
    from workbench import agent_tools, study_records
    params=args.get("params") or {}
    with lib.selected(lib._home_target_key(key)) as (project,lease,_):
        access="write" if params.get("action")=="save" else "read"
        project.check(lease,access)
        ctx=agent_tools.ToolContext(project_path=project.path,chat_id=str(args.get("chat") or ""),job_id="",lease=lease,guard=lambda:project.check(lease,access))
        ctx.host_project=project
        return study_records.operate(ctx,params)


def _handle_automations_action(lib, key, args: dict) -> dict:
    from workbench import automations

    return automations.handle_automations(lib, str(key or ""), str(args.get("subOp") or args.get("op") or "list"), args)


def _handle_mission_control_action(lib, key, args: dict) -> dict:
    from workbench import mission_control

    return mission_control.handle_mission_control(lib, str(key or ""), str(args.get("subOp") or args.get("op") or "snapshot"), args)


def _handle_inline_edit_action(lib, key, args: dict) -> dict:
    from workbench import academic_closures

    return academic_closures.handle_inline_edit(lib, str(key or ""), args)


def register_actions(reg) -> None:
    from .registry import RpcActionSpec
    from .figure_script import run_figure_script

    reg.register(RpcActionSpec("run-figure-script", run_figure_script, access_mode="write", domain="evolution"))
    reg.register(RpcActionSpec("runtime-catalogue",_handle_runtime_catalogue,domain="evolution",access_mode="read"))
    reg.register(RpcActionSpec("study-record",_handle_study,access_mode="read",domain="evolution"))
    reg.register(RpcActionSpec("builtin-skills", _handle_builtin_skills, requires_project=False, access_mode="none", domain="evolution"))
    reg.register(RpcActionSpec("mcp-research", _handle_mcp_research, requires_project=False, access_mode="read", domain="evolution"))
    reg.register(RpcActionSpec("promote-micro-skill", _handle_promote_micro_skill, access_mode="write", domain="evolution"))
    reg.register(RpcActionSpec("dismiss-micro-skill", _handle_dismiss_micro_skill, access_mode="write", domain="evolution"))
    reg.register(RpcActionSpec("review-hypothesis-proposal", _handle_review_hypothesis_proposal, access_mode="write", domain="evolution"))
    reg.register(RpcActionSpec("evolution-state", _handle_evolution_state, access_mode="read", domain="evolution"))
    reg.register(RpcActionSpec("evolve-hypothesis", _handle_evolve_hypothesis, access_mode="write", domain="evolution"))
    reg.register(RpcActionSpec("audit-doc-rot", _handle_audit_doc_rot, access_mode="read", domain="evolution"))
    reg.register(RpcActionSpec("export-benchmark", _handle_export_benchmark, access_mode="write", domain="evolution"))
    reg.register(RpcActionSpec("prose-audit", _handle_prose_audit, access_mode="read", domain="evolution"))
    reg.register(RpcActionSpec("integrity-audit", _handle_integrity_audit, access_mode="read", domain="evolution"))
    reg.register(RpcActionSpec("context-timeline", _handle_context_timeline, requires_project=False, access_mode="read", domain="evolution"))
    reg.register(RpcActionSpec("hypothesis-tree", _handle_hypothesis_tree, access_mode="write", domain="evolution"))
    reg.register(RpcActionSpec("review-release-source", _handle_release_gate, access_mode="write", domain="evolution"))
    reg.register(RpcActionSpec("release-gate", _handle_release_gate, access_mode="read", domain="evolution"))
    reg.register(RpcActionSpec("render-pdf-pages", _handle_render_pdf_pages, requires_project=False, access_mode="none", domain="evolution"))
    reg.register(RpcActionSpec("automations", _handle_automations_action, requires_project=False, access_mode="none", domain="evolution"))
    reg.register(RpcActionSpec("mission-control", _handle_mission_control_action, requires_project=False, access_mode="none", domain="evolution"))
    reg.register(RpcActionSpec("inline-edit", _handle_inline_edit_action, requires_project=False, access_mode="none", domain="evolution"))
