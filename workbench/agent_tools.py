"""General-purpose project-scoped scientific Agent tools for main turns and /goal."""
import sqlite3
import base64
from collections import OrderedDict
import csv
from dataclasses import dataclass, field
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
from threading import Lock
from time import monotonic
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPHandler, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import NAMESPACE_URL, uuid4, uuid5
import xml.etree.ElementTree as ET
from . import docx_preview, member_io

from . import figure_store, research_engine
from .identity import attach_win_job_kill_on_close, is_reparse_or_link, terminate_process_tree
from .tools_pkg.registry import RUN_R

REPARSE_ATTR = 0x400
MAX_READ_BYTES = 8 * 1024 * 1024
MAX_WRITE_BYTES = 4 * 1024 * 1024
from sciauto.contracts import DOCKER_NOTEBOOK_IMAGE as DOCKER_PY_IMAGE, DOCKER_WINDOWS_PIPE
DOCKER_R_IMAGE = "sha256:742a8f33a5a3766adf932c2c963834a1a3ff7e73043ab577c08f008583634123"
ALLOWED_COMMANDS = frozenset({
    "python", "python3", "rscript", "git", "node", "tectonic", "typst", "sciauto-csv", "pytest",
    "xelatex", "pdflatex", "lualatex", "latexmk", "bibtex", "biber", "snakemake", "cmake",
    "make", "cargo", "julia", "ruff", "mypy", "uv",
})

LABELS = {
    "sciauto_list_files": "列出工程文件目录",
    "sciauto_read_file": "读取工程文件与数据",
    "sciauto_write_file": "创建或覆写工程文件",
    "sciauto_edit_file": "精确编辑工程文件",
    "sciauto_run_python": "运行工程 Python 分析脚本",
    RUN_R: "运行工程 R 统计脚本",
    "sciauto_run_command": "运行受控工程命令",
    "sciauto_notebook_cell": "执行可复跑 Notebook 单元",
    "sciauto_literature_search": "多源公开文献检索",
    "sciauto_literature_read": "读取开放获取文献原文",
    "sciauto_compile_manuscript": "编译 LaTeX/Typst 科研文稿",
    "sciauto_delegate_subagent": "委派子智能体协作",
    "sciauto_delegate_parallel": "并行只读子智能体协作",
    "sciauto_harness_manage": "科研驾驭包与人审门管理",
    "sciauto_plan_update": "实时更新当前会话研究计划与步骤清单",
    "sciauto_ask_question": "向用户发起结构化单选或多选决策提问",
    "sciauto_search_attachment_chunks": "按需分块检索大体积日志或附件片段",
    "sciauto_dag_workflow": "编排并执行可并行、可恢复的科研 DAG 工作流",
}


def ensure_registered():
    from . import tool_capabilities, tool_permissions, toolpack_router
    from .tools_pkg import fast_tools, registry

    if hasattr(tool_permissions, "TOOLS"):
        tool_permissions.TOOLS.update(LABELS)
        tool_permissions.TOOLS.update(fast_tools.LABELS)
    if hasattr(tool_permissions, "SAFE_PROJECT_DEFAULT_TOOLS"):
        tool_permissions.SAFE_PROJECT_DEFAULT_TOOLS |= frozenset(
            {
                "sciauto_plan_update",
                "sciauto_memory_store",
                "sciauto_memory_recall",
                "sciauto_ask_question",
                "sciauto_search_attachment_chunks",
                "sciauto_dag_workflow",
                "sciauto_batch_read_slices",
                "sciauto_batch_search",
                "sciauto_atomic_apply_edits",
            }
        )
    if hasattr(tool_permissions, "READ_ONLY_SAFE_TOOLS"):
        tool_permissions.READ_ONLY_SAFE_TOOLS |= frozenset(
            {"sciauto_ask_question", "sciauto_search_attachment_chunks", "sciauto_batch_read_slices", "sciauto_batch_search"}
        )
    if hasattr(tool_capabilities, "SCOPED"):
        extra_scoped = frozenset(
            {
                "sciauto_plan_update",
                "sciauto_ask_question",
                "sciauto_search_attachment_chunks",
                "sciauto_dag_workflow",
                "sciauto_batch_read_slices",
                "sciauto_batch_search",
                "sciauto_atomic_apply_edits",
            }
        )
        tool_capabilities.SCOPED |= extra_scoped
        tool_capabilities.KNOWN |= extra_scoped
    modules = toolpack_router.ensure_all_registered()
    if "_HANDLERS" in globals() and "SCHEMAS" in globals():
        schema_by_name = {s["name"]: s for s in SCHEMAS}
        for t_name, t_handler in _HANDLERS.items():
            registry.GLOBAL_TOOL_REGISTRY.register(
                registry.ToolSpec(
                    name=t_name,
                    label=LABELS.get(t_name, t_name),
                    schema=schema_by_name.get(t_name, {"name": t_name}),
                    handler=t_handler,
                    read_only=t_name in getattr(tool_permissions, "READ_ONLY_SAFE_TOOLS", ()),
                    core=t_name not in toolpack_router.NATIVE_PACK_IDS,
                    pack_id=toolpack_router.NATIVE_PACK_IDS.get(t_name, "core"),
                )
            )
        for s_ft in fast_tools.SCHEMAS:
            ft_name = s_ft["name"]
            registry.GLOBAL_TOOL_REGISTRY.register(
                registry.ToolSpec(
                    name=ft_name,
                    label=fast_tools.LABELS.get(ft_name, ft_name),
                    schema=s_ft,
                    handler=fast_tools.HANDLERS[ft_name],
                    read_only=ft_name != "sciauto_atomic_apply_edits",
                    core=False,
                    pack_id="fast_tools",
                )
            )
    return modules


ensure_registered()


def _s(desc="", **kw):
    return {"type": "string", **({"description": desc} if desc else {}), **kw}


def _i(desc="", **kw):
    return {"type": "integer", **({"description": desc} if desc else {}), **kw}


def _n(desc="", **kw):
    return {"type": "number", **({"description": desc} if desc else {}), **kw}


def _b(desc="", **kw):
    return {"type": "boolean", **({"description": desc} if desc else {}), **kw}


def _arr(items, desc="", **kw):
    return {"type": "array", "items": items, **({"description": desc} if desc else {}), **kw}


def _program_options():
    return {
        "checkpoint_id": _s("Stable run name for cooperative recovery. Prefer sci_run_batches(total, initial, step), where step(state, index) returns the next state and index starts at 1. Or call sci_load(default) once and sci_save(state, completed=n, total=N). Python uses JSON data, R uses serializable data. Keep name, code and inputs unchanged to resume."),
        "checkpoint_inputs": _arr(_s(), "Every project input or sourced script affecting this checkpoint. Changed inputs require a new checkpoint_id."),
        "checkpoint_retries": _i("Optional user-approved restart budget for pure sci_run_batches jobs explicitly exiting with code 75. Default 0. Arguments alone never authorize a restart.", enum=[0, 1, 2]),
    }


def _sub_obj(properties, required=()):
    d = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        d["required"] = list(required)
    return d


def _obj_schema(name, description, properties, required=(), *, omit_empty_req=False):
    inner = {"type": "object", "properties": properties, "additionalProperties": False}
    if required or not omit_empty_req:
        inner["required"] = list(required)
    return {"name": name, "description": description, "input_schema": inner}


_DELEGATE_CATS = ["parallel_independent", "parallel_speedup", "spec_coverage", "spec_verification", "deadlock_pivot", "clean_context_window"]

SCHEMAS = [
    _obj_schema("sciauto_list_files", "List files and directories inside the current SCIAuto project workspace.",
                {"path": _s("Workspace-relative directory path (empty for root)."), "recursive": _b("Whether to recursively list nested entries.")}),
    _obj_schema("sciauto_read_file", "Read workspace text/code slices, or parse PDF pages, CSV/TSV summaries, SPSS .sav dictionaries, Excel .xlsx sheets, or Word .docx text.",
                {"path": _s("Workspace-relative file path."), "start_line": _i("1-based start line for text files."),
                 "end_line": _i("1-based inclusive end line for text files."),
                 "display_decimals": _i("Optional preview decimals for CSV/TSV only.", minimum=0, maximum=15),
                 "page": _i("1-based PDF page number when reading a PDF.")}, required=("path",)),
    _obj_schema("sciauto_write_file", "Create or overwrite a UTF-8 file inside the project workspace and record its diff snapshot.",
                {"path": _s("Workspace-relative destination path."), "content": _s("Full UTF-8 file content.")}, required=("path", "content")),
    _obj_schema("sciauto_edit_file", "Replace an exact target snippet in an existing workspace text/code/manuscript file and record its diff.",
                {"path": _s("Workspace-relative file path."), "target": _s("Exact existing snippet to replace."), "replacement": _s("Replacement text.")},
                required=("path", "target", "replacement")),
    _obj_schema("sciauto_run_python", "Execute a Python analysis, data-processing, or scientific plotting script in the project workspace (or isolated Docker image). Newly written SVG figures are registered automatically.",
                {"code": _s("Python source code to execute."), "use_docker": _b("Run inside isolated local scientific Docker container."), "timeout_sec": _i("Timeout in seconds (1..90)."), **_program_options()},
                required=("code",)),
    _obj_schema(RUN_R, "Execute an R statistical or ggplot2/SVG script in the project workspace via Rscript / scientific R Docker image.",
                {"code": _s("R script source code."), "timeout_sec": _i("Timeout in seconds (1..90)."), **_program_options()}, required=("code",)),
    _obj_schema("sciauto_run_command", "Run a bounded, non-destructive scientific CLI command (python, Rscript, git, tectonic, typst, node) inside the project workspace.",
                {"argv": _arr(_s(), "Command and arguments."), "timeout_sec": _i("Timeout in seconds (1..60).")}, required=("argv",)),
    _obj_schema("sciauto_notebook_cell", "Append and execute a reproducible Python cell (and optional Markdown header) in a workspace .ipynb Jupyter notebook.",
                {"notebook_path": _s("Workspace-relative .ipynb path."), "code": _s("Python code cell to execute."), "markdown": _s("Optional Markdown note preceding the code cell.")},
                required=("notebook_path", "code")),
    _obj_schema("sciauto_literature_search", "Search Crossref, OpenAlex, arXiv, and EuropePMC for peer-reviewed papers and preprints across all publishers.",
                {"query": _s("Topic keywords, title, or DOI query."), "max_results": _i("Maximum results per query (1..20).")}, required=("query",)),
    _obj_schema("sciauto_literature_read", "Fetch full-text sections, abstracts, or matching passages from any open-access DOI, PMCID (e.g. PMC...), arXiv ID, OA URL, or workspace PDF.",
                {"identifier": _s("DOI, PMCID, arXiv ID, https OA URL, or workspace PDF path."), "query": _s("Optional keyword or section filter.")}, required=("identifier",)),
    _obj_schema("sciauto_compile_manuscript", "Save and compile a LaTeX (.tex) or Typst (.typ) manuscript via the local XeLaTeX/Typst scientific container, producing a workspace PDF and syncing Studio. Note: XeLaTeX requires .pdf/.png/.jpg figures in \\includegraphics (save plots as .pdf or .png alongside .svg when compiling .tex), whereas Typst supports .svg natively.",
                {"kind": _s("Manuscript engine ('tex' or 'typ').", enum=["tex", "typ"]), "path": _s("Workspace-relative .tex or .typ file path."), "source": _s("Optional updated manuscript source text to write before compiling.")},
                required=("kind",)),
    _obj_schema("sciauto_delegate_subagent", "Delegate a focused subtask under the 4-condition Multi-Agent Gate (parallel_speedup, spec_verification, deadlock_pivot, clean_context_window).",
                {"role": _s("Subagent role title."), "objective": _s("Concrete subtask objective and expected verification output."),
                 "system_prompt": _s("Optional custom system instructions for the subagent."), "model": _s("Optional non-paid model override."),
                 "justification_category": _s("Mandatory 4-condition admission reason.", enum=_DELEGATE_CATS),
                 "requirements":_arr({"type":"object","properties":{"id":_s(),"path":_s(),"quote":_s()}}),"two_stage_review":{"type":"boolean"},
                 "sandbox_mode": _s("Use isolated_copy for deadlock_pivot or clean_context_window scratch exploration.", enum=["readonly", "isolated_copy"]),
                 "data_access_level": _s("Least privilege: none (objective text only), metadata (file list + literature metadata), full (read contents; default).", enum=["none", "metadata", "full"])},
                required=("role", "objective")),
    _obj_schema("sciauto_delegate_parallel", "Launch up to 8 independent specialist/reviewer subagents concurrently under the 4-condition Multi-Agent Gate.",
                {"tasks": _arr(_sub_obj({"role": _s(), "objective": _s(), "system_prompt": _s(), "model": _s(),
                                         "requirements":_arr({"type":"object","properties":{"id":_s(),"path":_s(),"quote":_s()}}),"dependsOn":_arr(_s()),"two_stage_review":{"type":"boolean"},
                            "justification_category": _s(enum=_DELEGATE_CATS), "sandbox_mode": _s(enum=["readonly", "isolated_copy"]),
                                         "data_access_level": _s(enum=["none", "metadata", "full"])},
                                        ("role", "objective")), "Independent subagent specifications.")},
                required=("tasks",)),
    _obj_schema("sciauto_harness_manage", "Classify task complexity, initialize or inspect project harness/<id>/ packages, track phase status, or perform self-audit replanning (approval requires human UI action).",
                {"action": _s("Harness governance action.", enum=["classify", "init", "status", "list", "begin_phase", "complete_phase", "replan", "approve"]),
                 "task_id": _s(), "prompt": _s(), "goal": _s(), "domain": _s(), "phase_id": _s(),
                 "run_id": _s("Run identity returned by begin_phase."), "note": _s(), "blocker_reason": _s(),
                 "lessons": _arr(_s()), "enforce_write_gate": _b(),
                 "phases": _arr(_sub_obj({"id": _s(), "title": _s(), "dependsOn": _arr(_s()), "inputs": _arr(_s()), "outputs": _arr(_s()),
                                          "acceptance": _s(), "manualReview": _b("Require a human observation even when all outputs have host checks."),
                                          "checks": _arr({"type": "object"}, "Optional host assertions text_contains or json_equals against a declared output.")},
                                         ("id", "title")))},
                required=("action",)),
    _obj_schema("sciauto_plan_update", "Create or update the current session's live research plan and step checklist shown in the right-hand Context Rail (human-gated steps transition to pending_review until verified by the researcher).",
                {"title": _s("Concise title of the current session research plan."),
                 "steps": _arr(_sub_obj({"id": _s(), "title": _s(), "status": _s(enum=["todo", "in_progress", "pending_review", "completed", "blocked"]),
                                         "gate": _b(), "note": _s()}, ("title",)),
                               "Ordered research steps. Preserve returned IDs when updating existing steps.", maxItems=24)},
                required=("steps",)),
    _obj_schema("sciauto_ask_question", "Present 1 to 6 structured single-select or multi-select questions with a recommended option for user alignment.",
                {"questions": _arr(_sub_obj({"id": _s(), "question": _s(), "options": _arr(_s()), "is_multi_select": _b(), "recommended": _s()},
                                            ("question", "options")))},
                required=("questions",)),
    _obj_schema("sciauto_search_attachment_chunks", "Search large workspace log, CSV, or attachment files on-demand by keyword/regex chunks without flooding context.",
                {"path": _s("Workspace-relative file path."), "query": _s("Keyword or phrase to locate."), "max_hits": _i("Maximum matching chunks to return (1..20).")},
                required=("path", "query")),
]

DAG_WORKFLOW_SCHEMA = _obj_schema(
    "sciauto_dag_workflow",
    "Orchestrate, execute in disjoint-writeScope parallel waves, inspect, or incrementally recover a persistent DAG Workflow (.sciauto/workflows/<id>.json). ReAct thinks; DAG executes.",
    {
        "action": _s("DAG workflow operation.", enum=["execute", "resume", "rerun_node", "status", "plan_validate"]),
        "workflow_id": _s("Stable workflow checkpoint identifier."),
        "objective": _s("High-level workflow objective."),
        "node_id": _s("Target node ID when action='rerun_node'."),
        "override_args": {"type": "object", "description": "Optional updated tool args for rerun_node."},
        "max_concurrency": _i("Optional parallel wave width override (1..16)."),
        "nodes": _arr(
            _sub_obj(
                {
                    "id": _s(),
                    "title": _s(),
                    "after": _arr(_s()),
                    "tool": _s(),
                    "writeScope": _arr(_s()),
                    "outputs": _arr(_s()),
                    "inputs": _arr(_s()),
                    "requiresHumanApproval": {"type":"boolean"},
                    "args": {"type": "object"},
                },
                ("id", "title", "tool"),
            )
        ),
    },
    required=("action",),
)

TOOL_NAMES = frozenset(LABELS.keys())
_TASK_BINDINGS = OrderedDict()


def is_known_tool(name, *, modules=None):
    from . import toolpack_router
    return name in TOOL_NAMES or toolpack_router.find_optional_handler(name, modules=modules) is not None


def native_pack_specs(names):
    """Only return registered tools that are explicitly part of a specialist pack."""
    from .tools_pkg.registry import GLOBAL_TOOL_REGISTRY

    for name in names:
        spec = GLOBAL_TOOL_REGISTRY.get(name)
        if spec and not spec.core and name in TOOL_NAMES:
            yield spec


@dataclass
class ToolContext:
    project_path: Path | None
    chat_id: str
    job_id: str
    project_id: str = ""
    model_id: str = ""
    catalogue: object = None
    lease: object = None
    guard: object = lambda: None
    request_fn: object = None
    figures: list = field(default_factory=list)
    notebooks: dict = field(default_factory=dict)
    file_changes: list = field(default_factory=list)
    manuscripts: list = field(default_factory=list)
    delegations: list = field(default_factory=list)
    static_mode: str = "project"
    from_model_turn: bool = False
    call_id: str = ""
    consent_source: str = "none"
    named_targets: tuple = ()
    bound_db: object = None
    panel_notebook: object = None
    host_project: object = field(default=None,init=False,repr=False)
    sandbox_only: bool = field(default=False, init=False)
    desktop_review: object = field(default=None, init=False, repr=False, compare=False)
    program_input_hashes: dict | None = field(default=None, init=False, repr=False, compare=False)
    program_launcher_stamp: str | None = field(default=None, init=False, repr=False, compare=False)
    program_stop_generation: str | None = field(default=None, init=False, repr=False, compare=False)
    program_retry_limit: int = field(default=0, init=False, repr=False, compare=False)
    program_retry_count: int = field(default=0, init=False, repr=False, compare=False)
    program_recovery: str | None = field(default=None, init=False, repr=False, compare=False)
    program_watch: object = field(default=None, init=False, repr=False, compare=False)
    program_claim: dict | None = field(default=None, init=False, repr=False, compare=False)
    program_expected: dict | None = field(default=None, init=False, repr=False, compare=False)
    selected_mcp: object = None
    reviewer_policy: dict | None = None
    plan_mode: bool = False
    root_key: str = ""
    context_utilization: float | None = None
    recent_failures: int | None = None
    stall_count: int = 0
    _dag_disjoint_wave: bool = False
    _cached_ledger: object = field(default=None, init=False, repr=False, compare=False)

    @property
    def provenance_ledger(self):
        if self.project_path is None:
            return None
        if self._cached_ledger is None:
            from . import provenance

            self._cached_ledger = provenance.ProvenanceLedger(self.project_path)
        return self._cached_ledger


def bind_task_db(db, task):
    project_path = None
    project_id = ""
    root_key = ""
    try:
        for _, name, filename in db.execute("PRAGMA database_list"):
            if name == "main" and filename:
                candidate = Path(filename).resolve()
                if candidate.parent.name.casefold() == ".sciauto":
                    project_path = candidate.parents[1]
                break
        meta_row = db.execute("SELECT id, object_key FROM project").fetchone()
        if meta_row:
            project_id, root_key = meta_row
    except (sqlite3.Error, AttributeError, OSError, ValueError):
        pass
    model_id = getattr(getattr(task, "model", None), "id", "") or ""
    live_plan_prompt = ""
    try:
        from . import session_plan
        live_plan_prompt = session_plan.render_plan_system_context(db, task.lease, task.chat)
    except Exception:
        live_plan_prompt = ""
    _TASK_BINDINGS[task.id] = {
        "project_path": project_path,
        "root_key": root_key,
        "project_id": project_id,
        "model_id": model_id,
        "catalogue": getattr(task, "catalogue", None),
        "chat_id": task.chat,
        "lease": task.lease,
        "prompt": (getattr(task, "turn", None) or {}).get("draft") or getattr(task, "prompt", ""),
        "live_plan_prompt": live_plan_prompt,
    }
    while len(_TASK_BINDINGS) > 256:
        _TASK_BINDINGS.popitem(last=False)


def context_for_task(task, *, guard=None, request_fn=None, reply=None, call_id="", bound_db=None):
    from . import turn_permission

    bound = _TASK_BINDINGS.get(task.id, {})
    model_id = getattr(getattr(task, "model", None), "id", "") or bound.get("model_id", "")
    consent_src, named_targets = turn_permission._trusted_host_consent(task)
    ctx = ToolContext(
        project_path=bound.get("project_path"),
        root_key=bound.get("root_key", ""),
        chat_id=getattr(task, "chat", bound.get("chat_id", "")),
        job_id=task.id,
        project_id=bound.get("project_id", ""),
        model_id=model_id,
        catalogue=getattr(task, "catalogue", None) or bound.get("catalogue"),
        lease=getattr(task, "lease", bound.get("lease")),
        guard=guard or (lambda: None),
        request_fn=request_fn,
        selected_mcp=getattr(task,"selected_mcp",None),
        figures=reply.figures if reply is not None else [],
        notebooks=reply.notebooks if reply is not None else {},
        file_changes=reply.file_changes if reply is not None else [],
        manuscripts=reply.manuscripts if reply is not None else [],
        delegations=reply.delegations if reply is not None else [],
        reviewer_policy=(getattr(task,"turn",None) or {}).get("reviewerPolicy"),
        from_model_turn=True,
        call_id=str(call_id or ""),
        consent_source=consent_src,
        named_targets=named_targets,
        bound_db=bound_db,
        panel_notebook=getattr(task, "panel_notebook", None),
    )
    # Tools that report turn-level signals (e.g. dual-view stop-loss) write them onto the live Reply.
    ctx.reply = reply
    ctx.host_project=getattr(task,"host_project",None)
    return ctx



# --- Cohesive domain submodules bound into the `workbench.agent_tools` facade ---
from ._facade import bind_modules as _bind_modules  # noqa: E402
from .tools_pkg import (  # noqa: E402
    workspace_fs as _workspace_fs,
    process_guard as _process_guard,
    docker_staging as _docker_staging,
    compute_and_http as _compute_and_http,
    manuscript_and_dispatch as _manuscript_and_dispatch,
)

_bind_modules(
    globals(),
    _workspace_fs,
    _process_guard,
    _docker_staging,
    _compute_and_http,
    _manuscript_and_dispatch,
)
del _bind_modules

_HANDLERS = {
    _tool_name: globals().get(getattr(_fn_ref, "__name__", ""), _fn_ref)
    for _tool_name, _fn_ref in _HANDLERS.items()
}

ensure_registered()
