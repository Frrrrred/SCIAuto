"""Lazy-loaded multiplexed laboratory & ecosystem RPC handlers (R12 / R14 / R15 / R16)."""
from __future__ import annotations
import logging

import json

from local_lab_r16 import handle_r16_resource

_PREVIEW_ROUTE = {"tab": "changes", "subview": "preview"}
_STUDIO_ROUTE_BY_CAT = {
    **dict.fromkeys(("volume", "molecule", "point-cloud", "mesh", "array", "alignment", "tree", "office"), _PREVIEW_ROUTE),
    "table": {"tab": "notebook", "subview": "cells"},
}

_BASE_TOOL_UI_DESCRIPTORS = {
    "sciauto_activate_toolpack": {"label": "按需挂载专业工具包", "studioTab": "context", "category": "meta"},
    "sciauto_plan_update": {"label": "更新当前会话研究计划", "studioTab": "context", "category": "rail"},
    "sciauto_memory_store": {"label": "写入双轨受监督科研记忆", "studioTab": "context", "category": "rail"},
    "sciauto_memory_recall": {"label": "检索工程语义记忆与 Ruflo 经验", "studioTab": "context", "category": "rail"},
    "sciauto_compile_manuscript": {"label": "编译学术文稿 (PDF)", "studioTab": "manuscript", "category": "manuscript"},
    "sciauto_run_python": {"label": "执行 Python 科研分析", "studioTab": "notebook", "subview": "cells", "category": "compute"},
    "sciauto_run_r": {"label": "执行 R 统计计算", "studioTab": "notebook", "subview": "cells", "category": "compute"},
    "sciauto_notebook_cell": {"label": "运行 Notebook 单元", "studioTab": "notebook", "subview": "cells", "category": "compute"},
    "sciauto_persistent_notebook_cell": {"label": "运行持久 Jupyter 内核单元与 Widget", "studioTab": "notebook", "subview": "cells", "category": "compute"},
    "sciauto_csv_summary": {"label": "CSV 列统计与点图", "studioTab": "figures", "category": "figure"},
    "sciauto_panel_redraw": {"label": "双面板/框选批注代码重绘", "studioTab": "figures", "category": "figure"},
    "sciauto_publication_figure_kit": {"label": "数模/Nature 图表模板与审计", "studioTab": "figures", "category": "figure"},
    "sciauto_write_file": {"label": "写入工程文件", "studioTab": "changes", "subview": "diff", "category": "files"},
    "sciauto_edit_file": {"label": "编辑工程文件", "studioTab": "changes", "subview": "diff", "category": "files"},
    "sciauto_harness_manage": {"label": "管理 SCIAutoHarness 分层契约", "studioTab": "harness", "category": "harness"},
    "sciauto_paper2agent": {"label": "Paper2Agent 论文与代码转工具工坊", "studioTab": "harness", "category": "workshop"},
}


def quota_payload(lib) -> dict:
    from sciauto import route_policy
    from sciauto.windows_manager import ManagerIdentityError
    from workbench import cc_switch_client, model_catalog, provider_hub, telemetry
    from workbench.models import ChoiceError, recommend_balanced_model

    catalogue = None
    reg_srv = route_policy.registered_server(lib.endpoint) if route_policy.is_registered_endpoint(lib.endpoint) else None
    if reg_srv is not None:
        try:
            catalogue = lib.manager.catalogue(lib.endpoint)
        except (OSError, ValueError, ChoiceError, ManagerIdentityError):
            catalogue = None

    admitted = {item.id: item for item in catalogue.items} if catalogue else {}
    catalog_rows: dict[str, dict] = {}
    if catalogue is not None:
        for row in route_policy.catalog_observations(lib.endpoint):
            if not route_policy.paid(row["id"], row["label"]) and not (row["catalogState"] == "verified" and row["id"] not in admitted):
                catalog_rows[row["id"]] = dict(row)
    for mid, item in admitted.items():
        if not route_policy.paid(mid, item.display_name):
            row = catalog_rows.get(mid, {})
            catalog_rows[mid] = {
                **row,
                "id": mid,
                "label": item.display_name,
                "status": "admitted",
                "catalogState": "verified",
                "group": row.get("group", "统一模型网关"),
                "source": row.get("source", "本机统一模型网关已核验路由"),
            }

    pair = getattr(lib, "_host_pair", None) or getattr(reg_srv, "host_pair", None)
    hub = getattr(lib, "_provider_hub", None) or getattr(reg_srv, "provider_hub", None) or provider_hub.default_hub()
    cc_snap: dict = {}
    if pair is not None and hasattr(pair, "cc_switch_status"):
        from workbench.host_pair import paired_catalogue_view

        try:
            cc_res = pair.cc_switch_status(live_probe=False)
            if isinstance(cc_res, dict):
                cc_snap = paired_catalogue_view(cc_res.get("ccSwitch", cc_res), getattr(pair, "allowed", ()))
        except Exception:
            cc_snap = {}
    if pair is None:
        try:
            cc_snap = hub.cc_switch_status(live_probe=False) if hub is not None else cc_switch_client.read_traffic_and_quota_snapshot()
        except Exception:
            cc_snap = {}

    quota = telemetry.quota_ledger_snapshot(cc_snapshot=cc_snap)

    return {
        **quota,
        "gateway": cc_snap,
        "ccSwitch": cc_snap,
        "catalogStatus": "online" if catalogue is not None else "offline",
        "balancedRecommendedModel": recommend_balanced_model(catalogue, quota_snapshot=quota) if admitted else None,
        "catalog": list(catalog_rows.values()),
        "stagePolicies": {
            k: {"prefer": list(v["prefer"]), "allowDowngrade": bool(v["allow_downgrade"])}
            for k, v in model_catalog.DEFAULT_STAGE_POLICIES.items()
        },
    }


def bootstrap_payload(lib, key=None) -> dict:
    import local_science_studio
    from workbench import agent_tools

    ext_map = {**local_science_studio.CATEGORY_BY_EXT, ".nii.gz": "volume"}
    descriptors = dict(_BASE_TOOL_UI_DESCRIPTORS)
    for schema in getattr(agent_tools, "SCHEMAS", ()):
        tname = schema.get("name")
        if tname and tname not in descriptors:
            descriptors[tname] = {"label": str(schema.get("description") or tname).split("。")[0][:48], "studioTab": "changes", "category": "builtin"}
    conn_scope = key if (key and key != "default") else None
    try:
        for conn in lib.connectors(conn_scope).get("items", []):
            if cname := conn.get("name"):
                descriptors[f"mcp__{cname}__*"] = {"label": f"动态 MCP 连接器 · {cname}", "studioTab": "changes", "subview": "preview", "category": "mcp"}
    except Exception as _exc:
        logging.getLogger(__name__).debug("optional connector UI descriptor enrichment skipped: %s", _exc)
    return {
        "scientificFormatRegistry": {"extensions": ext_map, "studioRoutes": dict(_STUDIO_ROUTE_BY_CAT)},
        "toolUiDescriptors": descriptors,
        "quotaCatalog": quota_payload(lib),
    }


def _connector_action(lib, key, op, args):
    import local_mcp

    scope = key if key and key != "default" else None
    name = str(args.get("name") or "").strip()
    version = str(args.get("version") or "").strip()
    with lib.profile_scope(scope) as (project, lease):
        trust = lib.connector_trust(name)
        if op == "r15-mcp-tools":
            return local_mcp.probe(project, lease, name, version, trust, include_schemas=True)
        tool = str(args.get("tool") or "").strip()
        payload = args.get("arguments", {})
        if not isinstance(payload, dict):
            raise ValueError("工具参数必须是对象")
        result = local_mcp.invoke_tool(project, lease, {"name":name,"version":version}, tool,
                                       payload, lambda: project.check(lease, "manage"), trust)
        lib._publish_event("laboratory", project=str(scope or ""))
        return {"ok":not result.get("isError",False),"tool":tool,"result":result}


def _slurm_action(lib, key, args):
    target = lib._home_target_key(key)
    chat = args.get("chat", "")
    op = args.get("slurmOp", "preflight")
    result = lib.slurm_action(args.get("alias",""),args.get("version",""),target,chat,op,
                              args.get("node",""),args.get("partition",""),args.get("job",""),
                              args.get("password",""),extra=args.get("extra"))
    if op != "queue":
        lib._publish_event("subagents", project=target, chat=chat)
    return result


def handle_r15_resource(lib, key, op, args) -> dict:
    if op == "r15-bootstrap":
        return bootstrap_payload(lib, key)
    if op in ("r15-mcp-tools", "r15-mcp-call"):
        return _connector_action(lib, key, op, args)
    if op == "r15-slurm-action":
        return _slurm_action(lib, key, args)
    raise ValueError(f"未知的 R15 资源操作: {op}")


def _fabric_proposal_listing(ws) -> tuple[dict, list[dict]]:
    from workbench import memory_fabric, memory_policy

    index_md_path, neg_md_path = ws / ".sciauto" / "memory" / "MEMORY.md", ws / ".sciauto" / "memory" / "topics" / "negative_result.md"
    fabric = memory_policy.workspace_fabric(ws)
    if fabric is None:
        index_md = index_md_path.read_text(encoding="utf-8") if index_md_path.is_file() else ""
        neg_md = neg_md_path.read_text(encoding="utf-8") if neg_md_path.is_file() else ""
        return ({"staleMarkedIds": [], "claimTypes": sorted(memory_fabric.ALLOWED_CLAIM_TYPES), "proposed": [], "approved": [], "stale": [], "memoryIndexMd": index_md, "negativeLedgerMd": neg_md}, [])
    stale_ids = fabric.refresh_provenance_validity()
    index_md = index_md_path.read_text(encoding="utf-8") if index_md_path.is_file() else ""
    neg_md = neg_md_path.read_text(encoding="utf-8") if neg_md_path.is_file() else ""
    all_entries = fabric.list_entries(auto_refresh=False)
    recall_counts = fabric._read_recall_counts()
    for _ent in all_entries:
        _ent["recallCount"] = int((recall_counts.get(_ent["id"]) or {}).get("count") or 0)
    proposed = [r for r in all_entries if r["review_state"] == "proposed"] + [r for r in all_entries if r["needsClassification"] and r["review_state"] == "approved"]
    approved = [r for r in all_entries if r["review_state"] == "approved" and not r["needsClassification"]]
    stale = fabric.list_entries(review_state="stale") if any(r["review_state"] == "stale" for r in all_entries) else []
    return ({"staleMarkedIds": stale_ids, "claimTypes": sorted(memory_fabric.ALLOWED_CLAIM_TYPES), "entries": all_entries, "proposed": proposed, "approved": approved, "stale": stale, "recallCounts": recall_counts, "memoryIndexMd": index_md, "negativeLedgerMd": neg_md}, approved)


def build_rail_snapshot_fast(lib, target_key: str, chat_id: str, args: dict) -> dict:
    import local_agent_file
    import local_home_skills
    import local_memory
    import local_subagents
    from workbench import builtin_harness, instruction_layers, memory_policy, session_plan, subagent_profiles, turns
    from workbench.event_log import get_workspace_guard_lock

    with lib.selected(target_key) as (project, lease, _):
        ws = project.path
        is_personal = ws == lib.personal_path or ws.name.startswith(".personal-")
        writable = lease.role != "reader"
        # Plan and memory lookup can read guarded workspace files.
        with get_workspace_guard_lock(ws), project.transaction() as db:
            project.authorize(db, lease, "read")
            plan = session_plan.get_plan(db, lease, chat_id, ws) if chat_id else {**session_plan._empty_plan(), "summary": session_plan._summarize_steps([]), "activeHarnessPackages": builtin_harness.list_packages(ws)}
            chat_inst = instruction_layers.snapshot(lease, chat_id, instruction_layers.current(db, lease, chat_id)) if chat_id else {"exists": False, "content": "", "version": ""}
            chat_row = db.execute("SELECT model, label FROM chats WHERE id=?", (chat_id,)).fetchone() if chat_id else None
            suggestions = session_plan.list_instruction_suggestions(db, lease, chat_id) if chat_id else []
            personas = session_plan.list_personas(db)
            auto_pref = session_plan.get_auto_adopt_preferences(db, lease)
            delegated = session_plan._list_delegated_history(db, lease, chat_id) if chat_id else []
            reviewer_pol = turns.reviewer_choice(db, chat_id) if chat_id else {"mode": "auto"}
            lead_model = {"id": chat_row[0], "label": chat_row[1]} if chat_row else None
            sent_hits = session_plan._latest_sent_hits(db, lease, chat_id)
            if not is_personal:
                proj_inst = local_agent_file.consume_authorized(project) | {"canWrite": lease.role == "owner"}
                mem_pol = memory_policy.state(db, lease)
                sub_base = local_subagents.listing(project, lease, db=db)
            else:
                proj_inst = {"exists": False, "content": "", "version": "", "canWrite": False}
                mem_pol = {"project": {"enabled": False, "revision": 0}, "notes": {}}
                sub_base = {"items": [], "canWrite": False}
            if not is_personal and auto_pref and chat_id and lease.role in ("owner", "editor"):
                with get_workspace_guard_lock(ws):
                    project.check(lease, "write")
                    session_plan._settle_pending_auto_prefs(ws, True, chat_id, lease.sid)
            fab_payload, approved_fab = _fabric_proposal_listing(ws)
            mem_dir = local_memory.listing(project, lease, db=db, approved_fabric_entries=approved_fab) if not is_personal else {"entries": [], "canWrite": False}
        custom_agents = sub_base | {"skills": local_home_skills.catalog(project, lease, lib.member_key, skip_final_check=True)} if not is_personal else {"items": [], "canWrite": False, "skills": []}

        host_inst = lib.agent_file()
        rules = instruction_layers.inspect_rules(project, lease, target_paths=list(args.get("targetPaths") or ()), prompt_text="", host_text=host_inst.get("content", ""), chat_text=chat_inst.get("content", ""))
        builtin_profs = subagent_profiles.builtin_summaries(ws)
        import local_host_desktop
        from workbench import dag_executor, experience_evolver, memory_fabric, process_handoff

        from workbench import handoff_policy
        with project.transaction() as db:
            effective=handoff_policy.effective(db,local_host_desktop.preferences(lib),chat_id)
        soft_w, hard_w = process_handoff.resolve_watermarks(args,effective)
        ms_store = experience_evolver.RepoMicroSkillStore(ws) if not is_personal else None
        micro_active = ms_store.list_active() if ms_store is not None else []
        micro_candidates = ms_store.list_candidates() if (ms_store is not None and hasattr(ms_store, "list_candidates")) else []
        hyp_proposals = memory_fabric.MemoryFabric(ws).list_hypothesis_proposals() if not is_personal else []
        inline_wfs = dag_executor.list_active_workflows(ws, chat_id=chat_id) if not is_personal else []
        project.check(lease)
        return {
            "writable": writable, "plan": plan,
            "persona": {"hostInstruction": {"exists": bool(host_inst.get("content")), "preview": str(host_inst.get("content") or "")[:280]}, "projectInstruction": proj_inst, "chatInstruction": {**chat_inst, "canWrite": writable}, "hits": rules["hits"], "sentHits": sent_hits, "externalCandidates": rules["externalCandidates"], "suggestions": suggestions, "presets": personas},
            "memory": {"directory": mem_dir, "policy": mem_pol, "autoAdoptPreferences": auto_pref, "fabric": fab_payload, "hypothesisProposals": hyp_proposals,
                       "canManageHindsight": not is_personal and lease.role == "owner" and lease.sid == project.owner},
            "agents": {"leadModel": lead_model, "reviewerPolicy": reviewer_pol, "observedReviewer": lib.observed_reviewer(ws), "customAgents": custom_agents, "builtinProfiles": builtin_profs, "delegatedHistory": delegated},
            "evolution": {
                "softWatermarkPct": round(soft_w * 100),
                "hardWatermarkPct": round(hard_w * 100),
                "microSkills": micro_active,
                "microCandidates": micro_candidates,
                "inlineWorkflows": inline_wfs,
            },
        }


def _checkpoint_summary(row):
    return {k: row[k] for k in ("id", "chatId", "turnId", "label", "fileCount", "createdAt")}


def _rewind_target(args):
    from workbench.checkpoints import REWIND_MODES

    checkpoint, mode = args.get("checkpointId"), args.get("mode", "full_atomic")
    if not isinstance(checkpoint, str) or not checkpoint.strip() or mode not in REWIND_MODES:
        raise ValueError("请选择有效的检查点和回退范围")
    return checkpoint, mode


class _LabRequest:
    """One resource operation under the caller's already selected project lease."""

    def __init__(self, lib, target_key, selected, op, args):
        self.lib, self.target_key = lib, target_key
        self.selected = tuple(selected)
        self.op, self.args = op, args
        self.ws, self.chat_id = self.selected[0].path, str(args.get("chat") or "default-chat")

    def _editor(self):
        import local_file_changes

        scope = self.chat_id if self.args.get("chat") else local_file_changes.HOST_SCOPE
        return local_file_changes.Editor(self.selected, self.lib.member_key, scope)

    def _read_event(self, ed, event_id):
        import local_file_changes

        reviewed = None
        with ed.transaction() as db:
            row = ed.required(db, event_id)
            before, after = local_file_changes.snapshot(row, "before"), local_file_changes.snapshot(row, "after")
            if "page" in self.args:
                import local_review_anchors

                _, after, _ = local_review_anchors.source_row(db, row, event_id, "proposal")
                if local_review_anchors.turns.exists(db, "file_review_receipts"):
                    receipt = db.execute("SELECT accepted_ids FROM file_review_receipts WHERE event=?", (event_id,)).fetchone()
                    if receipt:
                        reviewed = set(json.loads(receipt[0]))
            rel_path = row["path"]
        return rel_path, before, after, reviewed

    def _review_page(self, rel_path, before, after, reviewed):
        from workbench import file_diff

        args = self.args
        cursor = [args.get(k, 0) for k in ("page", "row", "column")]
        if any(type(n) is not int or n < 0 for n in cursor):
            raise ValueError("无效的差异页位置")
        resp = file_diff.review_page(before, after, *cursor)
        if args["page"] == 0 and not args.get("row") and not args.get("column"):
            resp["semantic"] = file_diff.semantic_diff(rel_path, before, after)
        if reviewed is not None:
            for hunk in resp["hunks"]:
                hunk["accepted"] = hunk["id"] in reviewed
        return dict(resp, path=rel_path)

    def diff(self):
        from workbench import file_diff

        args = self.args
        event_id, reviewed = args.get("event"), None
        if event_id:
            ed = self._editor()
            if args.get("surface"):
                import local_review_anchors

                return local_review_anchors.surface(ed, event_id, args.get("start", 0), args.get("column", 0), args.get("side", "proposal"))
            rel_path, before, after, reviewed = self._read_event(ed, event_id)
        else:
            rel_path = str(args.get("path") or "untitled.txt")
            before, after = str(args.get("before") or "").encode("utf-8"), str(args.get("after") or "").encode("utf-8")
        if "page" in args:
            return self._review_page(rel_path, before, after, reviewed)
        diff_summary = file_diff.changes(before, after)
        return {"path": rel_path, "added": diff_summary["added"], "removed": diff_summary["removed"], "hunks": file_diff.hunks(before, after, context_lines=int(args.get("contextLines", 3))), "semantic": file_diff.semantic_diff(rel_path, before, after)}

    def _review_selection(self, row, before, after):
        from workbench import file_diff

        args = self.args
        if row["status"] != "pending":
            raise ValueError("审阅版本已改变，请重新打开")
        if type(args.get("finishReview", False)) is not bool:
            raise ValueError("结束审阅选项必须是布尔值")
        if ("excludedRanges" in args) == ("acceptedHunkIds" in args):
            raise ValueError("请明确指定一种差异块选择方式")
        for key, expected in (("baseSha", row["oldsha"]), ("proposedSha", row["newsha"])):
            if (key in args or "excludedRanges" in args) and args.get(key) != expected:
                raise ValueError("审阅源版本已经改变")
        if "excludedRanges" in args:
            return file_diff.apply_review_ranges(before, after, args["excludedRanges"])
        ids = args["acceptedHunkIds"]
        if not isinstance(ids, list) or any(not isinstance(i, str) or not i for i in ids):
            raise ValueError("无效的差异块标识列表")
        return ids

    def _write_review(self, row, before, merged):
        import local_file_changes

        with local_file_changes.writable(self.selected[0], row["path"], row["filekey"]) as (fd, current):
            if current != before and current != merged:
                from local_edit_conflict import ChangedFile

                raise ChangedFile()
            if current != merged:
                local_file_changes.write_checked(fd, current, merged)

    def _record_review(self, db, ed, event_id, row, after, merged, accepted_ids, cp):
        import local_file_changes
        from workbench import file_diff

        finish = self.args.get("finishReview")
        if finish:
            db.execute("CREATE TABLE IF NOT EXISTS file_review_receipts(event TEXT PRIMARY KEY, original_sha TEXT, proposed_sha TEXT, accepted_ids TEXT, final_sha TEXT, checkpoint TEXT)")
            db.execute("INSERT INTO file_review_receipts VALUES(?,?,?,?,?,?)", (event_id, row["oldsha"], row["newsha"], json.dumps(accepted_ids), file_diff.digest(merged), cp["id"]))
            db.execute("CREATE TABLE IF NOT EXISTS review_proposals(event TEXT PRIMARY KEY, proposal BLOB, sha TEXT)")
            db.execute("INSERT INTO review_proposals VALUES(?,?,?)", (event_id, after, row["newsha"]))
            db.execute(f"UPDATE {ed.table} SET after=?,newsha=? WHERE id=?", (merged, file_diff.digest(merged), event_id))
        if finish or merged == after:
            local_file_changes.completed(db, event_id, ed.table)
            return "done"
        db.execute(f"UPDATE {ed.table} SET before=?, oldsha=? WHERE id=?", (merged, file_diff.digest(merged), event_id))
        return "pending"

    def apply(self):
        import local_file_changes
        from workbench import file_diff
        from workbench.checkpoints import CheckpointManager

        project, lease, _ = self.selected
        args, chat_id = self.args, self.chat_id
        project.check(lease, "write")
        event_id = str(args["event"])
        cp_mgr = CheckpointManager(self.ws)
        ed = self._editor()
        with ed.transaction(write=True) as db:
            row = ed.required(db, event_id)
            before, after = local_file_changes.snapshot(row, "before"), local_file_changes.snapshot(row, "after")
            accepted_ids = self._review_selection(row, before, after)
            merged = file_diff.apply_hunks(before, after, accepted_ids)
            cp = cp_mgr.create_checkpoint(chat_id=chat_id, turn_id=event_id, label=f"Pre-hunk-apply ({event_id[:8]})", files=[row["path"]])
            self._write_review(row, before, merged)
            new_status = self._record_review(db, ed, event_id, row, after, merged, accepted_ids, cp)
        return {"event": event_id, "status": new_status, "checkpointId": cp["id"], "remainingHunks": 0 if new_status == "done" else file_diff.review_page(merged, after)["count"]}

    def _add_comment(self, store):
        args, chat_id = self.args, self.chat_id
        anchor, quote = args.get("anchor") or {}, str(args.get("quote") or "")
        if anchor.get("event"):
            import local_review_anchors

            editor = self._editor()
            anchor, quote = local_review_anchors.bind(editor, anchor, str(args.get("modality") or "code_hunk"), str(args["targetPath"]))
        else:
            anchor = dict(anchor, binding="user-supplied")
        return {"comment": store.add_comment(
            chat_id=chat_id, target_path=str(args.get("targetPath") or ""),
            modality=str(args.get("modality") or "code_hunk"), anchor=anchor, quote=quote,
            body=str(args.get("body") or ""), severity=str(args.get("severity") or "major"),
        )}

    def comments(self):
        from workbench.checkpoints import ReviewCommentStore

        project, lease, jobs = self.selected
        args, chat_id = self.args, self.chat_id
        act = str(args.get("action") or "list")
        if not args.get("chat") or act not in ("add", "list", "bundle", "resolve", "reopen"):
            raise ValueError("请选择有效的会话和批注操作")
        with project.transaction(write=act != "list") as db:
            project.authorize(db, lease, "read" if act == "list" else "write")
            jobs._chat(db, lease, chat_id)
            store = ReviewCommentStore(self.ws)
            if act == "add":
                return self._add_comment(store)
            if act == "bundle":
                return store.bundle_rework_prompt(chat_id, comment_ids=args.get("commentIds"), include_bundled=bool(args.get("includeBundled")))
            if act == "list":
                return {"items": store.list_comments(chat_id, status=args.get("status"))}
            status = {"resolve": "resolved", "reopen": "open"}[act]
            comment = store.set_status(
                chat_id, str(args["commentId"]), status=status,
                resolution_note=str(args.get("resolutionNote") or ""),
            )
            return {"comment": comment}

    def rewind(self):
        import local_rewind

        op, args, chat_id = self.op, self.args, self.args.get("chat")
        if not isinstance(chat_id, str) or not chat_id.strip():
            raise ValueError("请选择当前会话")
        compact = args.get("summaryOnly", False)
        if type(compact) is not bool:
            raise ValueError("检查点摘要选项无效")
        if op == "r12-rewind-checkpoint":
            result = local_rewind.create(*self.selected, chat_id, str(args.get("label") or "手动时间点快照"))
            return dict(checkpoint=_checkpoint_summary(result["checkpoint"])) if compact else result
        if op == "r12-rewind-list":
            return local_rewind.listing(*self.selected, chat_id, summary_only=compact)
        checkpoint, mode = _rewind_target(args)
        return local_rewind.rewind(
            *self.selected, chat_id, checkpoint, mode,
            apply=op == "r12-rewind-apply", secret=self.lib.member_key,
            confirmation=args.get("confirmation"), reason=str(args.get("reason") or ""),
            slot=self.lib.notebooks.slot(self.target_key),
        )

    def subagents(self):
        from local_lab_lanes import handle_subagents

        return handle_subagents(self)

    def _propose(self):
        from workbench import memory_fabric

        args, lease, chat_id = self.args, self.selected[1], self.chat_id
        fabric = memory_fabric.MemoryFabric(self.ws)
        raw_prov = dict(args.get("provenance") or {})
        if "codeLine" in raw_prov and "file_line" not in raw_prov:
            raw_prov["file_line"] = raw_prov.pop("codeLine")
        prop = fabric.propose_memory(
            title=str(args.get("title") or ""), body=str(args.get("body") or ""),
            claim_type=args.get("claimType"), scope=str(args.get("scope") or "project"), provenance=raw_prov,
            origin_chat=chat_id if args.get("chat") else "", origin_actor=lease.sid,
        )
        return {"proposal": {**prop, "status": "pending" if prop["review_state"] == "proposed" else prop["review_state"]}}

    def memory(self):
        from workbench import memory_fabric

        project, lease, _ = self.selected
        args, ws = self.args, self.ws
        act = str(args.get("action") or "list")
        if act == "propose":
            project.check(lease, "write")
            return self._propose()
        if act in ("approve", "edit", "reject"):
            project.check(lease, "write")
            decided = memory_fabric.MemoryFabric(ws).decide_proposal(
                str(args["proposalId"]), action=act, reviewer=lease.sid,
                expected_revision=args.get("expectedRevision"), edited_title=args.get("editedTitle"),
                edited_body=args.get("editedBody"), edited_claim_type=args.get("editedClaimType"),
                revalidate_stale=args.get("revalidateStale") is True,
            )
            return {"status": decided["review_state"], "entry": decided}
        return _fabric_proposal_listing(ws)[0]

    def rules(self):
        from workbench import instruction_layers, turns

        project, lease, jobs = self.selected
        args, chat_id, lib = self.args, self.chat_id, self.lib
        resolved = instruction_layers.inspect_rules(
            project, lease, target_paths=list(args.get("targetPaths") or ()),
            prompt_text=str(args.get("prompt") or ""), host_text=lib.agent_file().get("content", ""),
            chat_text=str(args.get("chatText") or ""),
        )
        actual = []
        if args.get("chat"):
            with project.transaction() as db:
                jobs._chat(db, lease, chat_id)
                if turns.exists(db, "instruction_receipts"):
                    row = db.execute("SELECT r.sources FROM instruction_receipts r JOIN jobs j ON j.id=r.job WHERE j.chat=? AND j.actor=? AND j.generation=? ORDER BY j.rowid DESC LIMIT 1", (chat_id, lease.sid, lease.generation)).fetchone()
                    if row:
                        actual = json.loads(row[0])
        project.check(lease)
        return {**resolved, "sentHits": actual}

    def _chat_context(self):
        from workbench import turns

        project, lease, jobs = self.selected
        chat_id, args = self.chat_id, self.args
        with project.transaction() as db:
            jobs._chat(db, lease, chat_id)
            msgs = turns.history(db, chat_id, display=True, evidence=True)
            row = db.execute("SELECT stats FROM context_samples WHERE chat=? AND actor=? AND generation=?", (chat_id, lease.sid, lease.generation)).fetchone() if turns.exists(db, "context_samples") else None
            anat = json.loads(row[0]) if row else None
            if anat:
                expected = args.get("model") or db.execute("SELECT model FROM chats WHERE id=?", (chat_id,)).fetchone()[0]
                latest = db.execute("SELECT id FROM jobs WHERE chat=? AND actor=? AND generation=? ORDER BY rowid DESC LIMIT 1", (chat_id, lease.sid, lease.generation)).fetchone()
                oldjob = db.execute("SELECT 1 FROM jobs WHERE id=?", (anat.get("job"),)).fetchone()
                anat["stale"] = bool(anat.get("model") != expected or (oldjob and latest and latest[0] != anat.get("job")))
        return msgs, anat

    def _estimate(self, msgs):
        from workbench import toolpack_router

        project, lease, _ = self.selected
        args, lib = self.args, self.lib
        return toolpack_router.compute_context_anatomy(
            model_window=args.get("modelWindow"), system_text=str(args.get("systemText") or ""),
            instructions_text=lib.instructions(project, lease),
            memory_text=str(args.get("memoryText") or ""), tools=list(args.get("tools") or []),
            messages=msgs, attachments_bytes=int(args.get("attachmentsBytes") or 0),
            image_count=int(args.get("imageCount") or 0),
        )

    def context(self):
        import local_host_skills
        from workbench import compaction

        project, lease, _ = self.selected
        args, lib = self.args, self.lib
        if args.get("chat"):
            msgs, anat = self._chat_context()
        else:
            msgs = list(args.get("messages") or [])
            anat = self._estimate(msgs)
            msgs = [{k: v for k, v in m.items() if k in ("role", "content")} for m in msgs if isinstance(m, dict)]
            anat["source"] = "client-estimate"
        compact_pack = compaction.build_scientific_compaction_state(msgs, max_kept_images=int(args.get("maxKeptImages", 4)))
        skill_costs = [dict(row["cost"], slug=row["slug"], label=row["label"]) for row in local_host_skills.catalog(lib, project, lease).get("items", []) if "cost" in row]
        return {"anatomy": anat, "compactPreview": compact_pack, "skillTokenProjections": skill_costs}

    def supervision(self):
        from workbench import provenance
        from workbench.checkpoints import CheckpointManager, ReviewCommentStore

        project, lease, jobs = self.selected
        args, ws, lib = self.args, self.ws, self.lib
        chat_id = self.chat_id if args.get("chat") else None
        with project.transaction() as db:
            project.authorize(db, lease, "read")
            if chat_id:
                jobs._chat(db, lease, chat_id)
                open_comments = len(ReviewCommentStore(ws).list_comments(chat_id, status="open"))
            else:
                open_comments = None
        cp_mgr, (fab_payload, _), prov = CheckpointManager(ws), _fabric_proposal_listing(ws), provenance.ProvenanceLedger(ws)
        return {
            "checkpointsCount": len(cp_mgr.list_checkpoints(chat_id)),
            "forksCount": len(cp_mgr.list_forks(chat_id)),
            "openCommentsCount": open_comments, "pendingMemoryProposals": len(fab_payload["proposed"]), "staleMemoriesCount": len(fab_payload["stale"]),
            "hooksActive": True, "customHooksConfigured": (ws / ".sciauto" / "hooks.json").is_file(),
            "builtinGuards": ["raw_data_immutable", "rng_seed_audit", "citation_bib_verify", "env_lock_guard", "blind_holdout_guard"],
            "blindLockedPaths": prov.list_blind_locks() if hasattr(prov, "list_blind_locks") else [], "quota": quota_payload(lib),
        }


_LAB_OPERATIONS = {
    "r12-hunk-diff": _LabRequest.diff,
    "r12-hunk-apply": _LabRequest.apply,
    "r12-comment-manage": _LabRequest.comments,
    **dict.fromkeys(("r12-rewind-checkpoint", "r12-rewind-list", "r12-rewind-preview", "r12-rewind-apply"), _LabRequest.rewind),
    "r12-subagent-control": _LabRequest.subagents,
    "r12-memory-proposal": _LabRequest.memory,
    "r12-rules-inspect": _LabRequest.rules,
    "r12-context-anatomy": _LabRequest.context,
    "r12-supervision-state": _LabRequest.supervision,
}


def _context_rail(lib, target_key, args):
    action = str(args.get("action") or "snapshot").strip()
    if action in ("", "snapshot"):
        return build_rail_snapshot_fast(lib, target_key, str(args.get("chat") or "").strip(), args)
    from workbench import session_plan

    return session_plan.handle_context_rail_op(lib, target_key, args)


def handle_r12_resource(lib, key, op, args) -> dict:
    if op == "r12-memory-hindsight":
        import local_hindsight
        with lib.lane_reader(key) as (project, lease, _):
            return local_hindsight.operate(lib, project, lease, args)
    if op == "r12-quota-ledger":
        return quota_payload(lib)
    target_key = lib._home_target_key(key)
    if op == "r14-context-rail":
        return _context_rail(lib, target_key, args)
    lane_read = op == "r12-subagent-control" and (args.get("action") or "list") in ("list", "matrix")
    scope = lib.lane_reader(target_key) if lane_read else lib.selected(target_key)
    with scope as selected:
        request = _LabRequest(lib, target_key, selected, op, args)
        handler = _LAB_OPERATIONS.get(op) if isinstance(op, str) else None
        if handler is not None:
            return handler(request)

    raise ValueError(f"未知的 R12 实验室操作: {op}")
