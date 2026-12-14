"""R16 Context-Threshold `Process.md` (`docs/HANDOFF.md`) Auto-Handoff & Vibe Research Scaffolding:
Implements the exact methodology from:
- 《从 Vibe Coding 到 Vibe Research：Harness 做减法，Human 把握关键》
- 《如何用 AI 长期开发一个复杂项目》
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import math
import json
from pathlib import Path
import os
import platform
import re
import sqlite3

from . import runtime_paths, scaffold_files
from .event_log import is_reparse_or_link

DEFAULT_SOFT_WATERMARK = 0.75
DEFAULT_HARD_WATERMARK = 0.82
DEFAULT_THRESHOLD = DEFAULT_HARD_WATERMARK
MIN_LINES = 40
MAX_LINES = 70


def resolve_watermarks(options: dict | None = None, preferences: dict | None = None) -> tuple[float, float]:
    """Return dynamic `(soft_ratio, hard_ratio)` watermarks (default 0.75 soft / 0.82 hard)."""
    from .handoff_policy import MIN_SOFT_PCT, MAX_SOFT_PCT, MAX_HARD_PCT

    def percent(key, variable, default):
        values = (mapping.get(key) for mapping in (options, preferences) if isinstance(mapping, dict))
        for raw in (*values, os.environ.get(variable)):
            if raw is None or isinstance(raw, bool):
                continue
            try:
                number = float(raw)
            except (ValueError, TypeError, OverflowError):
                continue
            if math.isfinite(number) and number > 0:
                return round(number * 100 if number <= 1 else number)
        return round(default * 100)

    soft = percent("softWatermarkPct", "SCIAUTO_SOFT_WATERMARK_PCT", DEFAULT_SOFT_WATERMARK)
    hard = percent("hardWatermarkPct", "SCIAUTO_HARD_WATERMARK_PCT", DEFAULT_HARD_WATERMARK)
    soft = max(MIN_SOFT_PCT, min(MAX_SOFT_PCT, soft))
    hard = max(soft + 1, min(MAX_HARD_PCT, hard))
    return soft / 100, hard / 100


def _redact_safe(text: str) -> str:
    try:
        from sciauto import privacy
        return privacy.redact(str(text or ""))
    except Exception:
        return re.sub(r"https?://(?:127\.0\.0\.1|localhost|\[::1\]):\d+/#\S+", "[REDACTED_BOOTSTRAP_URL]", str(text or ""))


def _extract_db_progress(root: Path, chat_id: str) -> tuple[list[str], list[str], list[str], str]:
    completed: list[str] = []
    decisions: list[str] = []
    todos: list[str] = []
    objective = ""
    db_file = root / ".sciauto" / "project.sqlite3"
    if db_file.is_file() and chat_id:
        if is_reparse_or_link(db_file):
            raise PermissionError("工程数据库路径无效")
        with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True, timeout=2.0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            scope = db.execute("SELECT c.id,c.actor,g.generation FROM chats c JOIN grants g ON c.actor=g.sid WHERE c.id=?", (chat_id,)).fetchone()
            if not scope:
                raise PermissionError("无法核对交接会话的当前授权")
            if "session_plans" in tables:
                row = db.execute("SELECT title,steps_json FROM session_plans WHERE chat=? AND actor=? AND generation=?",scope).fetchone()
                if row:
                    objective = row[0]
                    for step in json.loads(row[1]):
                        status = step.get("status","todo")
                        note = " · "+step["note"] if step.get("note") else ""
                        item = f"[{status}] {step['title']}{note}"
                        (completed if status=="completed" else todos).append(item)
            if "session_file_changes" in tables:
                for path,status in db.execute("SELECT path,status FROM session_file_changes WHERE chat=? AND actor=? AND generation=? ORDER BY rowid DESC LIMIT 6",scope):
                    (completed if status=="done" else todos).append(f"{path} [{status}]")
            if "project_memory" in tables:
                for (raw_fields,) in db.execute("SELECT fields FROM project_memory ORDER BY modified DESC LIMIT 4"):
                    try:
                        mf = json.loads(raw_fields)
                        if mf.get("type") in ("project", "feedback", "user") and mf.get("title"):
                            decisions.append(f"[{mf['type']}] {mf['title']}: {str(mf.get('body') or '')[:90]}")
                    except Exception:
                        continue
            if "turn_decisions" in tables and "jobs" in tables:
                for kind, payload_raw in db.execute(
                    "SELECT d.kind, d.payload FROM turn_decisions d JOIN jobs j ON j.id=d.job "
                    "WHERE j.chat=? AND j.actor=? AND j.generation=? AND d.consumed IS NOT NULL ORDER BY j.rowid DESC LIMIT 3",
                    scope,
                ):
                    decisions.append(f"[已确认决策:{kind}] 已完成人工门禁对齐")
            if "research_goals" in tables:
                for (g_raw,) in db.execute(
                    "SELECT state FROM research_goals WHERE chat=? AND actor=? AND generation=? ORDER BY rowid DESC LIMIT 2",
                    scope,
                ):
                    try:
                        gs = json.loads(g_raw)
                        gid = str(gs.get("id") or "")[:8]
                        done_set = set(gs.get("done") or ())
                        for nid, meta in (gs.get("tasks") or {}).items():
                            label = f"[goal:{gid}:{nid}] {meta.get('title', nid)}"
                            (completed if nid in done_set else todos).append(label)
                    except Exception:
                        continue

    # Extract approved MemoryFabric entries (especially negative_result / calibration_constant / preference)
    fab_db = root / ".sciauto" / "memory_fabric.sqlite3"
    if fab_db.is_file() and not is_reparse_or_link(fab_db):
        try:
            with closing(sqlite3.connect(fab_db.as_uri() + "?mode=ro", uri=True, timeout=2.0)) as fdb:
                fdb.execute("PRAGMA trusted_schema=OFF")
                if fdb.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_entries'").fetchone():
                    for c_type, title, body in fdb.execute(
                        "SELECT claim_type, title, body FROM memory_entries WHERE review_state='approved' "
                        "ORDER BY CASE claim_type WHEN 'negative_result' THEN 0 WHEN 'calibration_constant' THEN 1 ELSE 2 END, updated_ms DESC LIMIT 4"
                    ):
                        decisions.append(f"[{c_type}] {title} — {str(body or '')[:80]}")
        except (sqlite3.Error, OSError, ValueError):
            pass

    # Extract persistent ReAct-to-DAG workflows (.sciauto/workflows/*.json)
    try:
        from . import dag_executor
        for wf in dag_executor.list_active_workflows(root, chat_id)[:3]:
            wf_id = wf["id"]
            if wf["done"]:
                completed.append(f"[DAG:{wf_id}] 已完成节点 ({wf['doneCount']}/{wf['totalCount']}): {', '.join(wf['done'][:5])}")
            rem = [*wf.get("staleNodes", []), *wf.get("pendingNodes", [])]
            rem.extend(f"{n} ({row['state']}, operation={row.get('operation') or '待核'})" for n,row in wf.get("unsettledNodes",{}).items())
            if rem:
                todos.append(f"[DAG:{wf_id}] 待续跑节点: {', '.join(dict.fromkeys(rem))}")
    except (OSError, ValueError, TypeError, KeyError):
        pass

    return completed, decisions, todos, objective


BEGIN = "<!-- SCIAuto progress begin -->"
END = "<!-- SCIAuto progress end -->"


def _extract_scientific_state_from_db(root: Path, chat_id: str) -> dict:
    if not chat_id:
        return {}
    db_file = root / ".sciauto" / "project.sqlite3"
    if not db_file.is_file():
        return {}
    try:
        from . import compaction, turns

        with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True, timeout=2.0)) as db:
            db.row_factory = sqlite3.Row
            if not turns.exists(db, "messages"):
                return {}
            msgs = turns.history(db, chat_id, display=True, evidence=True)
            if not msgs:
                return {}
            return compaction.build_scientific_compaction_state(msgs).get("state") or {}
    except Exception:
        return {}


def _handoff_block(root, chat_id, utilization, completed_items, key_decisions, open_todos,
                   latest_summary, progress, workspace_names, *,
                   scientific_state: dict | None = None, observation="unknown", policy=None):
    db_done, db_dec, db_todo, db_obj = progress
    done_list = list(dict.fromkeys([*(completed_items or []), *db_done]))[:8]
    dec_list = list(dict.fromkeys([*(key_decisions or []), *db_dec]))[:6]
    todo_list = list(dict.fromkeys([*(open_todos or []), *db_todo]))[:8]

    if not done_list:
        done_list = ["未记录已完成事项。"]
    if not dec_list:
        dec_list = ["尚无已登记的方法决策。"]
    if not todo_list:
        todo_list = ["尚无已登记的后续事项。"]

    s_wm, h_wm = resolve_watermarks(preferences=policy)
    soft_pct = int(round(s_wm * 100))
    hard_pct = int(round(h_wm * 100))
    pct = "未知" if utilization is None else f"{round(float(utilization)*100,1):g}%"
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    summary_clean = _redact_safe(re.sub(r"\s+", " ", str(latest_summary or db_obj or "持续推进当前科研目标")).strip())[:240]

    lines: list[str] = [
        "# Process.md · SCIAuto 科研进展与干净窗口交接单",
        "",
        "## 1. 会话交接元信息",
        f"- 更新时间 (UTC): `{now_iso}`",
        f"- 来源会话标识: `{chat_id if chat_id else 'workspace-manual'}`",
        f"- 当前上下文水位: `{pct}`（来源 {observation} · 静默维护线 `{soft_pct}%` · 净窗续跑线 `{hard_pct}%`）",
        f"- 工程目录名称: `{root.name}`",
        f"- 阶段进展摘要: {summary_clean}",
        "",
        "## 2. 已完成并核验事项",
    ]
    if policy and "autoHandoff" in policy:
        depth, cap = policy.get("relayDepth", 0), policy.get("maxRelayDepth")
        mode = "已启用" if policy["autoHandoff"] else "已关闭，可在工程设置中启用"
        if cap is not None and depth >= cap:
            mode += "；接力深度已达上限，可手动交接"
        lines.insert(lines.index(f"- 工程目录名称: `{root.name}`"), f"- 自动接续: {mode} · 深度 {depth}/{cap}")
    for idx, item in enumerate(done_list, 1):
        lines.append(f"{idx}. {_redact_safe(item)[:300]}")

    lines.extend(["", "## 3. 关键方法决策与科研守则"])
    for item in dec_list:
        lines.append(f"- {_redact_safe(item)[:180]}")
    lines.extend(
        [
            "- 数据血缘守则：原始实验数据保持只读或盲法封存，衍生图表与统计量须绑定脚本与源数据 SHA-256。",
            "- 证据诚实守则：阴性结论、显著性未达标或被证伪的假设须如实保留，禁止静默剔除异常样本。",
        ]
    )

    lines.extend(["", "## 4. 未完成待办与优先队列"])
    for idx, item in enumerate(todo_list, 1):
        lines.append(f"{idx}. [ ] {_redact_safe(item)[:180]}")

    sci = scientific_state if isinstance(scientific_state, dict) else {}
    verified_nums = [
        f"{k.get('metric') or k.get('observedMetric') or 'val'}{k.get('operator') or '='}{k.get('value')}{(' ' + k['unit']) if k.get('unit') else ''}"
        for k in (sci.get("keyNumbers") or ())
        if isinstance(k, dict) and k.get("verified")
    ]
    neg_claims = [
        str(n.get("claim") if isinstance(n, dict) else n).strip()
        for n in (sci.get("pinnedNegativeFindings") or ())
        if str(n.get("claim") if isinstance(n, dict) else n).strip()
    ]
    ds_items = [
        f"`{d.get('path')}` (sha256: `{str(d.get('sha256') or '')[:12]}`)"
        for d in (sci.get("activeDatasets") or ())
        if isinstance(d, dict) and d.get("path")
    ]
    lines.extend(["", "## 5. 已验证数值、阴性结论与数据血缘"])
    lines.append(f"- 已核验关键指标：{', '.join(verified_nums[:6]) if verified_nums else '暂无自动核验指标'}")
    lines.append(f"- 置顶阴性/证伪结论：{'；'.join(_redact_safe(x)[:120] for x in neg_claims[:4]) if neg_claims else '暂无已登记证伪分支'}")
    lines.append(f"- 绑定数据集摘要：{', '.join(ds_items[:4]) if ds_items else '按需通过 @file: 挂载'}")

    lines.extend(
        [
            "",
            "## 6. 干净新窗口续跑清单",
            "1. 新窗口首先读取 `AGENTS.md` 与本交接单 `Process.md`（同步镜像 `docs/HANDOFF.md`）。",
            "2. 按需使用 `@file:` 挂载当前待办直接涉及的代码或数据表，避免整包载入历史冗余上下文。",
            "3. 临时概念或语法核对优先使用 `/btw` 侧边快问，保持主研究对话焦点清晰。",
            "4. 独立实验分支优先通过 DAG 工作流并行推进，并在关键节点断点处复核。",
        ]
    )

    ws_list = sorted(workspace_names or ())
    footer_lines = [
        "",
        "## 7. 工程快照与交接核验",
        f"- 顶层工程条目数：`{len(ws_list)}`（{', '.join(f'`{w}`' for w in ws_list[:6]) or '空工作区'}）。",
        "- 计划与任务进度来自当前会话最新结算记录。",
        "- 已挂起但未完结的 DAG 工作流可在新窗口直接原位续跑。",
        "- 本自动段之外的手写批注在下次刷新时原样保留。",
    ]
    max_body_lines = MAX_LINES - 2 - len(footer_lines)
    if len(lines) > max_body_lines:
        lines = lines[:max_body_lines]
    elif len(lines) + len(footer_lines) < MIN_LINES:
        lines.extend(["", "## 8. 工作区真实条目索引"])
        for wf in ws_list[:12]:
            if len(lines) + len(footer_lines) >= MIN_LINES + 2:
                break
            lines.append(f"- 工作区条目：`{wf}`")
    final_lines = (lines + footer_lines)[: MAX_LINES - 2]
    return BEGIN + "\n" + "\n".join(final_lines) + "\n" + END + "\n"


def _document_snapshot(root, rel, *, write=False):
    from . import manuscript_io
    path, _ = manuscript_io.check_path(root, rel, write=write)
    if not path.exists():
        return None, None, ""
    raw, version = manuscript_io.snapshot(path, rel, "process-handoff-user")
    return raw, version, hashlib.sha256(raw).hexdigest()


def read_process_md(root):
    from .event_log import get_workspace_guard_lock
    with get_workspace_guard_lock(root):
        primary = _document_snapshot(root, "Process.md")
        mirror = _document_snapshot(root, "docs/HANDOFF.md")
    fallback = primary[0] is None and mirror[0] is not None
    raw, _, sha = mirror if fallback else primary
    content = (raw or b"").decode("utf-8-sig")
    return dict(ok=True, exists=raw is not None, path="docs/HANDOFF.md" if fallback else "Process.md",
                lineCount=len(content.splitlines()), content=content, sha256=sha, mirrorSha256=mirror[2])


def _edit_targets(root, sync, expected, expected_mirror):
    from sciauto.contracts import DomainError
    primary = _document_snapshot(root, "Process.md", write=True)
    targets = {"Process.md": primary}
    if sync:
        targets["docs/HANDOFF.md"] = _document_snapshot(root, "docs/HANDOFF.md", write=True)
    mirror = targets["docs/HANDOFF.md"][2] if sync else ""
    current = primary[2] if primary[0] is not None else mirror
    if (expected is not None and expected != current or
            expected_mirror is not None and expected_mirror != mirror):
        raise DomainError("process_md_conflict", "交接文档已更新。请保留草稿，重新打开后比对。",
                          http_status=409, details={"currentSha256": current})
    return targets


def save_process_md(
    workspace_path: str | Path,
    content: str,
    *,
    sync_docs_handoff: bool = True,
    expected_sha256: str | None = None,
    expected_mirror_sha256: str | None = None,
) -> dict:
    """Validate both versions before replacing each document under the workspace lock."""
    from . import manuscript_io

    root = Path(workspace_path).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"工程工作区不存在: {root}")
    if not isinstance(content, str) or not content.strip() or len(content.encode("utf-8")) > 256_000:
        raise ValueError("交接文档内容不能为空且不超过 256KB")
    safe_text = _redact_safe(content)
    if not safe_text.endswith("\n"):
        safe_text += "\n"

    from .event_log import get_workspace_guard_lock
    sync = sync_docs_handoff or (root / "docs").is_dir()
    with get_workspace_guard_lock(root):
        targets = _edit_targets(root, sync, expected_sha256, expected_mirror_sha256)
        for rel, (raw, version, _) in targets.items():
            if raw is None:
                manuscript_io.write_new(root, rel, safe_text.encode("utf-8"))
            else:
                manuscript_io.apply(root, rel, "process-handoff-user", version, raw, safe_text)
        return dict(read_process_md(root), docsHandoffSynced=sync)


def render_process_block(root, chat_id, policy, *, utilization=None, completed_items=None,
                         key_decisions=None, open_todos=None, latest_summary="", scientific_state=None):
    """Render the source session without taking ownership of another session's shared files."""
    names = [p.name for p in root.iterdir() if not p.name.startswith(".") and not is_reparse_or_link(p)]
    if scientific_state is None:
        scientific_state = _extract_scientific_state_from_db(root, chat_id)
    return _handoff_block(root, chat_id, utilization, completed_items, key_decisions, open_todos,
                          latest_summary, _extract_db_progress(root, chat_id), names,
                          scientific_state=scientific_state, observation=(policy or {}).get("observation", "unknown"),
                          policy=policy)


def auto_maintain_process_md(
    workspace_path: str | Path,
    *,
    chat_id: str = "",
    utilization: float | None = None,
    policy: dict | None = None,
    completed_items: list[str] | None = None,
    key_decisions: list[str] | None = None,
    open_todos: list[str] | None = None,
    latest_summary: str = "",
    sync_docs_handoff: bool = True,
    scientific_state: dict | None = None,
) -> dict:
    """Maintain a concise 40–70 line `Process.md` (and `docs/HANDOFF.md`) ready for clean-window continuation."""
    root = Path(workspace_path).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"工程工作区不存在: {root}")

    block = render_process_block(root, chat_id, policy, utilization=utilization, completed_items=completed_items,
                                 key_decisions=key_decisions, open_todos=open_todos,
                                 latest_summary=latest_summary, scientific_state=scientific_state)
    begin, end = BEGIN, END

    def update(rel):
        from . import manuscript_io
        path, _ = manuscript_io.check_path(root,rel,write=True)
        if not path.exists():
            manuscript_io.write_new(root,rel,block.encode())
            return block
        _, _, raw, version = manuscript_io.preview(root,rel,"process-handoff")
        previous = raw.decode("utf-8-sig")
        nl = "\r\n" if "\r\n" in previous else "\n"
        replacement = block.replace("\n",nl)
        if begin in previous or end in previous:
            if previous.count(begin)!=1 or previous.count(end)!=1 or previous.index(end)<previous.index(begin):
                raise ValueError("交接文档自动段标记有冲突")
            start=previous.index(begin)
            finish=previous.index(end,start)+len(end)
            merged=previous[:start]+replacement.rstrip("\r\n")+previous[finish:]
        else:
            merged=previous+("" if not previous or previous.endswith(("\r","\n")) else nl)+replacement
        manuscript_io.apply(root,rel,"process-handoff",version,raw,merged)
        return merged

    from .event_log import get_workspace_guard_lock
    with get_workspace_guard_lock(root):
        content = update("Process.md")
        handoff_synced = sync_docs_handoff or (root / "docs").is_dir()
        if handoff_synced:
            update("docs/HANDOFF.md")
        raw_bytes = (root / "Process.md").read_bytes()
    actual_lines = len(content.splitlines())
    return {
        "ok": True,
        "path": "Process.md",
        "docsHandoffSynced": handoff_synced,
        "lineCount": actual_lines,
        "utilization": utilization,
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "content": content,
    }


def initialize_vibe_research_scaffold(
    workspace_path: str | Path,
    *,
    project_title: str = "",
    research_topic: str = "",
    arxiv_source_path: str | Path | None = None,
    selected_source=None, project=None, lease=None, policy: dict | None = None,
) -> dict:
    """One-click Vibe Research project directory initializer (`AGENTS.md`, `docs/HANDOFF.md`, `docs/ENV.md`, `docs/DATASET.md`, `ref-papers/`)."""
    root = Path(workspace_path).absolute()
    if project is not None:
        project.check(lease, "write")
    if arxiv_source_path is not None:
        # A direct host-side caller may supply a selected file; the desktop RPC uses a receipt.
        if project is not None or selected_source is not None:
            raise PermissionError("请使用已选择的来源附件")
        from . import scoped_handles as fs
        source = Path(arxiv_source_path).absolute()
        with fs.path_fd(source.parent) as parent, fs.child_fd(parent, source.name) as fd:
            selected_source = (source.name, scaffold_files.read_regular(fd))
    imports = scaffold_files.import_files(selected_source)
    title = str(project_title or root.name).strip()
    topic = str(research_topic or "待定科研课题与可证伪假设").strip()

    agents_content = (
        f"# {title} · Vibe Research 工程协作规范 (AGENTS.md)\n\n"
        f"- **核心研究课题**：{topic}\n"
        "- **数据完整性铁律**：原始实验观测数据统一存放于只读区（`.sciauto/raw/` 或登记在 `docs/DATASET.md`），严禁静默覆写、伪造或选择性剔除阴性结果。\n"
        "- **思考与执行解耦**：复杂研究先用 `/plan` 只读勘察并对齐假设，再用 `/goal` 可恢复并行 DAG 执行。\n"
        "- **上下文清洁纪律**：局部追问走 `/btw` 旁路快问；以本项目当前交接设置为准。达到整理阈值时更新 `Process.md` 和 `docs/HANDOFF.md`，达到交接阈值且允许自动接续时，在安全步骤边界转入新会话。\n"
        "- **多 Agent 四条件准入**：仅在『独立并行提速 / 复杂规格防漏测 / 死胡同突围 / 净窗探索』四类场景下启用子智能体。\n"
    )
    py_exe = runtime_paths.locate_science_python()
    env_md = (
        f"# 运行环境与工具链档案 (docs/ENV.md)\n\n"
        f"- 操作系统：`{platform.system()} {platform.release()}`\n"
        f"- 科学 Python 解释器：`{py_exe}`\n"
        "- 排版与绘图约定：优先使用色盲安全调色板（Okabe-Ito），导出矢量 SVG/PDF 并保留生成脚本与随机种子。\n"
    )
    dataset_md = (
        f"# 数据集血缘与字段字典 (docs/DATASET.md)\n\n"
        f"## 1. 原始数据清单（只读保护）\n"
        "| 路径 | 样本量 / 维度 | SHA-256 校验和 | 采集来源与量纲说明 |\n"
        "| :--- | :--- | :--- | :--- |\n"
        "| *(待登记)* | - | - | 原始数据放入 `.sciauto/raw/` 后自动启用写保护 |\n\n"
        "## 2. 预处理与排除标准\n"
        "- 任何异常值剔除或插补必须显式版本化记录于清洗脚本与本节说明中。\n"
    )
    templates = {
        "AGENTS.md": agents_content.encode(),
        "docs/ENV.md": env_md.encode(),
        "docs/DATASET.md": dataset_md.encode(),
        "ref-papers/README.md": (
            "# 参考论文 LaTeX 源码库 (ref-papers/)\n\n"
            "将近邻标杆论文的 arXiv `.tar.gz` 源码包解包至此目录，便于模型精确对齐符号体系、公式编号与图表版式。\n"
        ).encode(),
    }
    def build_block(names):
        return _handoff_block(
            root, "", None, ["初始化 Vibe Research 标准科研工程目录骨架 (`AGENTS.md`, `docs/`, `ref-papers/`)"],
            ["确立原始数据只读血缘与按工程有效水位维护 `Process.md` 的交接机制"],
            [f"围绕『{topic}』执行 `/plan` 只读勘察并登记首份实验数据集"],
            f"工程 `{title}` 标准科研脚手架已就绪。", ([], [], [], ""), names, policy=policy)
    receipt = scaffold_files.initialize(root, project, lease, templates, imports, build_block, BEGIN, END)
    return {"ok": True, **receipt, "extractedRefFiles": [key.split("/", 2)[2] for key in imports]}
