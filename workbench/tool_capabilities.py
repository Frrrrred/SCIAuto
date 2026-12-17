"""Host-owned capability classification used before executing an Agent tool."""
from pathlib import Path
from types import MappingProxyType
from .tools_pkg.registry import RUN_R

# These tools resolve paths through the host or use the offline read-only container.
SCOPED = frozenset(("sciauto_project_info","sciauto_read_file","sciauto_write_file","sciauto_edit_file"))
# Each production subprocess entry declares its blind-state disposition here.
# The same declaration identifies operations needing protected-byte rollback.
BLIND_EXECUTION = MappingProxyType({
    "sciauto_run_python": "isolate",
    RUN_R: "isolate",
    "sciauto_run_command": "isolate",
    "sciauto_notebook_cell": "isolate",
    "sciauto_persistent_notebook_cell": "isolate",
    "sciauto_column_notebook": "deny",
    "sciauto_compile_manuscript": "deny",
    "terminal": "deny",
})
SUBPROCESS_TOOL_NAMES = frozenset(BLIND_EXECUTION)
ISOLATED = frozenset(name for name, policy in BLIND_EXECUTION.items() if policy == "isolate")
# Only these local tools have a reviewed execution path for Sandbox-Auto.
SANDBOX_AUTO = SCOPED | ISOLATED | frozenset({
    "sciauto_list_files", "sciauto_read_attachment", "sciauto_csv_summary",
    "sciauto_inspect_table_precision", "sciauto_ask_question", "sciauto_dag_workflow", "inspect", "verify",
})
REQUIRES_UNBLINDED = frozenset(
    "sciauto_" + name for name in (
        "compile_manuscript","list_files","harness_manage","dag_workflow","literature_search","literature_read","delegate_subagent",
        "delegate_parallel","literature_ingest","verify_references","humanize_prose","export_ppt",
        "export_patent","zotero_sync","peer_review_response","publication_figure_kit","biomed_registry_query",
        "idea_challenger","specialist_review","export_repro_bundle","rigor_repro_audit","paper2agent",
        "browser_research","web_search","quality_gate","memory_store","memory_recall","handoff_pack",
        "inspect_table_precision","drawio_diagram","panel_redraw","read_attachment","csv_summary",
        "column_notebook","mcp_summary","send_artifact","open_artifact","artifact_feedback",
        # scientific_engines pack
        "autoresearch_step","pilot_judge","release_gate","deep_research","sr_screen","cli_factory",
        "capability_matrix","hypothesis_tree","memory_reflect","async_job",
        # research_planning pack
        "submission_planner","scholar_evaluate","benchmark_design_audit","study_record","trajectory_bench","experiment_ledger",
    )
) | frozenset(("inspect","verify","table","chart","report","terminal","literature","browser"))
# Pure analysis / routing tools: they read inputs and return a verdict without writing project files.
# Single source of truth for auto-allow (tool_permissions) and plan-mode safety (models).
READ_ONLY_ANALYSIS = frozenset({
    "sciauto_activate_toolpack", "sciauto_activate_skill", "sciauto_find_tools",
    "sciauto_pilot_judge", "sciauto_release_gate", "sciauto_sr_screen", "sciauto_capability_matrix",
    "sciauto_submission_planner", "sciauto_scholar_evaluate", "sciauto_benchmark_design_audit",
    "sciauto_neighbour_matrix", "sciauto_ai_disclosure", "sciauto_dual_view_diagnosis", "sciauto_diagnose_session", "sciauto_teach",
})
KNOWN = SCOPED | ISOLATED | REQUIRES_UNBLINDED | READ_ONLY_ANALYSIS | frozenset({"sciauto_call_tool"})


def check(name, root):
    if name in SUBPROCESS_TOOL_NAMES:
        if root is None:
            raise PermissionError("执行工具缺少工程身份")
        from . import execution_policy
        execution_policy.generation(execution_policy.directory(root))
    if name in SCOPED or name in ISOLATED:
        return
    if name not in KNOWN and not name.startswith("mcp__"):
        raise PermissionError("工具没有登记执行能力")
    from .agent_tools import _blind_locks_require_docker
    if root is None or _blind_locks_require_docker(Path(root)):
        raise PermissionError("科研盲态或工程身份未确认，已在执行前拒绝该工具")
