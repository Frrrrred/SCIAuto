"""R16 Interactive Controls Engine:
- Canonical 12-item `/` Slash Command Registry (Home & Session unified)
- Fuzzy `@file / @folder / @skill / @agent / @memory / @turn` Search & Safe Token Expansion
- Ephemeral `/btw` Side Chat Executor (zero main-history & zero Prompt KV-Cache pollution)
- Model / Effort Switch KV-Cache Impact Advisor
- `sciauto_ask_question` Structured Single/Multi-Select Normalizer
- 3-Tier Permission Presets (`ask` / `auto_edit` / `sandbox_auto`)
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import time

from . import instruction_layers, memory_fabric, subagent_profiles
from .event_log import is_reparse_or_link

SLASH_COMMANDS: tuple[dict[str, object], ...] = (
    {"name": "plan", "title": "只读规划模式 (/plan)", "description": "先用只读工具勘察工程数据与代码，生成可一键批准执行的实施计划", "scopes": ["home", "session"], "argHint": "[规划目标]"},
    {"name": "btw", "title": "旁路快问 (/btw)", "description": "开启临时旁路问答抽屉，不写入主会话历史、不破坏 Prompt KV Cache", "scopes": ["home", "session"], "argHint": "<随手追问>"},
    {"name": "grill", "title": "科研假设追问 (/grill)", "description": "针对当前研究设计发起依赖有序的关键问题对齐与假设压力测试", "scopes": ["home", "session"], "argHint": "[研究方案]"},
    {"name": "compact", "title": "原地压缩上下文 (/compact)", "description": "将早期长历史提炼为可核验科研摘要，释放上下文窗口", "scopes": ["session"], "argHint": ""},
    {"name": "handoff", "title": "生成 Process.md 并净窗续跑 (/handoff)", "description": "自动刷新 40–70 行精简交接文档并开启零包袱干净新窗口接力", "scopes": ["session"], "argHint": "[交接备注]"},
    {"name": "rewind", "title": "时间点回退 (/rewind)", "description": "在『对话+代码 / 仅代码 / 仅对话』三模式间精确回退至历史检查点", "scopes": ["session"], "argHint": ""},
    {"name": "review", "title": "多专家模拟审稿 (/review)", "description": "启动 5 位独立领域审稿专家并发核查统计、图表、文献与复现性", "scopes": ["home", "session"], "argHint": "[手稿或代码焦点]"},
    {"name": "doctor", "title": "环境与进程体检 (/doctor)", "description": "一键诊断三宿主网关、Docker、科研工具链与 7 类后台进程池", "scopes": ["home", "session"], "argHint": ""},
    {"name": "permissions", "title": "工具权限预设 (/permissions)", "description": "快速切换『谨慎询问 / 受控自动编辑 / 沙箱全自动』三档权限", "scopes": ["session"], "argHint": "[ask|auto_edit|sandbox_auto]"},
    {"name": "memory", "title": "工程科研记忆 (/memory)", "description": "打开受监督科研记忆库，审阅、修订或检索已绑定数据哈希的结论", "scopes": ["home", "session"], "argHint": "[检索词]"},
    {"name": "goal", "title": "并行 DAG 目标工作流 (/goal)", "description": "以可并行、可恢复、单节点可控的 DAG 拓扑执行多阶段科研目标", "scopes": ["home", "session"], "argHint": "<科研目标描述>"},
    {"name": "new", "title": "新建干净会话 (/new)", "description": "在当前工程立即开启一个全新空白会话标签", "scopes": ["home", "session"], "argHint": ""},
)

SKIP_WALK_DIRS = frozenset({".git", ".sciauto", "__pycache__", "node_modules", ".pytest_cache", ".venv", "venv"})

ASK_QUESTION_SCHEMA = {
    "name": "sciauto_ask_question",
    "description": "Ask the user 1 to 6 structured single-choice or multi-choice decision questions with a recommended option.",
    "input_schema": {
        "type": "object",
        "properties": {
            "questions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "question": {"type": "string"},
                        "options": {"type": "array", "items": {"type": "string"}},
                        "is_multi_select": {"type": "boolean"},
                        "recommended": {"type": "string"},
                    },
                    "required": ["question", "options"],
                },
            }
        },
        "required": ["questions"],
    },
}

PERMISSION_PRESETS = ("ask", "auto_edit", "sandbox_auto")

_READONLY_TOOLS = frozenset(
    {
        "inspect",
        "literature",
        "verify",
        "sciauto_project_info",
        "sciauto_read_attachment",
        "sciauto_list_files",
        "sciauto_read_file",
        "sciauto_search_workspace",
        "sciauto_literature_search",
        "sciauto_literature_read",
        "sciauto_inspect_table_precision",
        "sciauto_memory_recall",
        "sciauto_activate_toolpack",
        "sciauto_ask_question",
    }
)

_WORKSPACE_EDIT_TOOLS = frozenset(
    {
        "table",
        "chart",
        "report",
        "sciauto_write_file",
        "sciauto_edit_file",
        "sciauto_csv_summary",
        "sciauto_column_notebook",
        "sciauto_handoff_pack",
        "sciauto_memory_propose",
    }
)


def _fuzzy_score(query: str, candidate: str) -> float:
    if not query:
        return 1.0
    q = query.casefold()
    c = candidate.casefold()
    if q == c:
        return 100.0
    if c.startswith(q):
        return 80.0 - min(len(c), 40) * 0.2
    idx = c.find(q)
    if idx >= 0:
        return 60.0 - min(idx, 30) * 0.5
    # Subsequence match
    pos = 0
    gaps = 0
    for ch in q:
        nxt = c.find(ch, pos)
        if nxt < 0:
            return 0.0
        gaps += nxt - pos
        pos = nxt + 1
    return max(5.0, 35.0 - gaps * 0.5)


_WALK_CACHE: dict[str, tuple[float, int, list[str], list[str]]] = {}


def _collect_files_and_folders(root: Path, max_entries: int = 1200) -> tuple[list[str], list[str]]:
    import time
    now = time.monotonic()
    key = os.path.normcase(str(root))
    try:
        root_mtime = root.stat().st_mtime_ns
    except OSError:
        root_mtime = -1
    hit = _WALK_CACHE.get(key)
    if hit is not None and hit[1] == root_mtime and (now - hit[0]) < 2.0 and max_entries == 1200:
        return hit[2], hit[3]
    files: list[str] = []
    folders: list[str] = []
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dp = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_WALK_DIRS and not d.startswith(".")
                             and not is_reparse_or_link(dp / d) and not os.path.lexists(dp / d / ".sciauto"))
        if dp != root:
            if not is_reparse_or_link(dp):
                folders.append(dp.relative_to(root).as_posix())
        for fn in sorted(filenames):
            fp = dp / fn
            if fn.startswith(".") or is_reparse_or_link(fp):
                continue
            files.append(fp.relative_to(root).as_posix())
            count += 1
            if count >= max_entries:
                break
        if count >= max_entries:
            break
    if max_entries == 1200:
        if len(_WALK_CACHE) >= 32:
            _WALK_CACHE.clear()
        _WALK_CACHE[key] = (now, root_mtime, files, folders)
    return files, folders


def _collect_skills(root: Path | None) -> list[dict[str, str]]:
    from sciauto.builtin_skills import BUILTIN_SKILLS_DIR

    out: list[dict[str, str]] = []
    seen: set[str] = set()
    roots = []
    if root is not None:
        roots.append(root / ".agents" / "skills")
    if BUILTIN_SKILLS_DIR.is_dir():
        roots.append(BUILTIN_SKILLS_DIR)
    host_skills = Path.home() / ".agents" / "skills"
    if host_skills.is_dir():
        roots.append(host_skills)
    for base in roots:
        if not base.is_dir():
            continue
        detail_tag = "内置科研技能" if base == BUILTIN_SKILLS_DIR else "科研技能包"
        for md in sorted(base.glob("*/SKILL.md"))[:140]:
            slug = md.parent.name
            if slug in seen:
                continue
            seen.add(slug)
            out.append({"kind": "skill", "value": slug, "label": f"@skill:{slug}", "detail": detail_tag})
    return out


def _memory_mention(filename, version, fields, *, value=None, prefix=""):
    from . import memory_policy
    title = str(fields["title"]).strip()
    body = str(fields.get("body") or "")
    ref = memory_policy.reference(dict(fields,filename=filename,version=version),explicit=True)
    return dict(ref,kind="memory", value=value or filename, label=f"@memory:{title}",
                detail=prefix + body[:80], title=title, body=body)


def _project_mentions(db):
    from . import knowledge_history, turns

    if turns.exists(db, "project_memory"):
        for name, version, raw in db.execute("SELECT filename, version, fields FROM project_memory ORDER BY modified DESC"):
            fields = json.loads(raw)
            if str(fields.get("title") or "").strip():
                yield _memory_mention(name, version, fields)
    for card in knowledge_history.active(db):
        yield _memory_mention(card["filename"], card["version"], dict(card,sourceKind="synthesis"))


def _fabric_mentions(root):
    from . import knowledge_history

    fab = memory_fabric.MemoryFabric(root, read_only=True)
    if not fab.db_path.is_file() or is_reparse_or_link(fab.db_path):
        return
    cache = {}
    for row in fab.list_entries(review_state="approved"):
        if knowledge_history.fabric_current(root, row, cache):
            yield _memory_mention("fabric:" + row["id"], str(row["revision"]),
                                  dict(row,sourceKind="fabric",claimType=row["claim_type"]),
                                  value=row["id"], prefix=f"[{row.get('claim_type','fact')}] ")


def _collect_memories(root: Path | None) -> list[dict[str, str]]:
    if root is None or not root.is_dir() or is_reparse_or_link(root / ".sciauto"):
        return []
    items: list[dict[str, str]] = []
    try:
        items.extend(_fabric_mentions(root))
    except (OSError, ValueError, sqlite3.Error):
        pass
    proj_db = root / ".sciauto" / "project.sqlite3"
    if proj_db.is_file() and not is_reparse_or_link(proj_db):
        try:
            with closing(sqlite3.connect(proj_db.as_uri() + "?mode=ro", uri=True, timeout=2.0)) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN")
                items.extend(_project_mentions(db))
        except (OSError, ValueError, sqlite3.Error):
            pass
    return items


def _memory_match(rows, token):
    # Only stored identities introduce a revision. Older drafts may contain a literal '#' in a title.
    name, separator, version = token.partition("#")
    if separator and re.fullmatch(r"[a-f0-9]{32}|(?:fabric:)?mem_[a-z0-9_]{1,64}", name):
        hit = next((r for r in rows if name in (r["value"], r["filename"])), None)
        if not hit or hit["version"] != version:
            raise ValueError("点名的记忆版本已变更或不可用，请重新选择")
        return hit
    return _legacy_memory_match(rows, token)


def _legacy_memory_match(rows, token):
    hits = ([r for r in rows if token in (r["value"], r["filename"])]
            or [r for r in rows if r["title"].casefold() == token.casefold()])
    if len(hits) > 1:
        raise ValueError("同名记忆，请选择具体条目")
    return hits[0] if hits else None


@contextmanager
def _turn_db(root):
    proj_db = root / ".sciauto" / "project.sqlite3"
    if not proj_db.is_file() or is_reparse_or_link(proj_db.parent) or is_reparse_or_link(proj_db):
        raise ValueError("会话记录不可用")
    with closing(sqlite3.connect(proj_db.as_uri() + "?mode=ro", uri=True, timeout=2.0)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        yield db


def _track_replay(sources, receipts):
    if sources is not None:
        for receipt in receipts:
            source = dict(receipt,mode="replay")
            if source not in sources:
                sources.append(source)


def _reused_turn_ids(root, chat_id, lease, text, memory_sources):
    from . import compaction, memory_policy
    ids = set(compaction.EXACT_TURN.findall(text))
    if not ids:
        return set()
    try:
        with _turn_db(root) as db:
            visible = compaction.replayable_turns(db, lease, chat_id, ids)
            access = memory_policy.replay_access(db,lease,chat_id,job_ids=visible)
            if any(grant is None for grant in access.values()):
                raise ValueError("历史轮次含已失效或仅限当轮的记忆，请重新选择记忆")
            for grant in access.values():
                _track_replay(memory_sources, grant)
    except (sqlite3.Error, OSError) as exc:
        raise ValueError("无法核对历史轮次，请刷新会话后重试") from exc
    if visible != ids:
        raise ValueError("工程引用不可用，请重新选择历史轮次")
    return visible


def _recent_turns(db, chat_id, lease):
    from . import turns
    sql = (
        f"SELECT j.id, m.text FROM {turns.history_jobs(db)} v JOIN jobs j ON j.id=v.id "
        "JOIN messages m ON m.job=j.id "
        "WHERE j.status='done' AND m.role='assistant' "
        + ("AND v.chat=? " if chat_id else "AND v.chat=j.chat ")
        + ("AND j.actor=? AND j.generation=? " if lease else "")
        + "ORDER BY m.n DESC LIMIT 30"
    )
    params = ((chat_id,) if chat_id else ()) + ((lease.sid,lease.generation) if lease else ())
    return db.execute(sql, params)


def _collect_turns(root: Path | None, chat_id: str = "",lease=None) -> list[dict[str, str]]:
    from . import memory_policy
    if root is None or not (chat_id or lease):
        return []
    out: list[dict[str, str]] = []
    try:
        with _turn_db(root) as db:
            recent = list(_recent_turns(db, chat_id, lease))
            access = memory_policy.replay_access(db,lease,chat_id,job_ids=[jid for jid,_ in recent])
            for jid, txt in recent:
                if jid in access and access[jid] is None:
                    continue
                snippet = re.sub(r"\s+", " ", str(txt or "")).strip()[:72]
                out.append({"kind": "turn", "value": str(jid), "label": f"@turn:{str(jid)[:12]}",
                            "detail": snippet, "body": str(txt or ""), "memorySources":access.get(jid,())})
    except (sqlite3.Error, OSError, ValueError):
        pass
    return out


def search_fuzzy_mentions(
    workspace_path: str | Path | None,
    *,
    query: str = "",
    kind: str | None = None,
    chat_id: str = "",
    limit: int = 20,
    lease=None,
) -> dict:
    """Search `@file`, `@folder`, `@skill`, `@agent`, `@memory`, and `@turn` candidates."""
    root = Path(workspace_path).resolve() if workspace_path else None
    q_clean = str(query or "").strip().lstrip("@")
    if ":" in q_clean and kind is None:
        prefix, rest = q_clean.split(":", 1)
        if prefix in ("file", "folder", "skill", "agent", "memory", "turn"):
            kind, q_clean = prefix, rest.strip()

    pool: list[dict[str, str]] = []
    wanted = {kind} if kind else {"file", "folder", "skill", "agent", "memory", "turn"}

    if root and root.is_dir() and ({"file", "folder"} & wanted):
        files, folders = _collect_files_and_folders(root)
        if "file" in wanted:
            pool.extend({"kind": "file", "value": f, "label": f"@file:{f}", "detail": "工程文件"} for f in files)
        if "folder" in wanted:
            pool.extend({"kind": "folder", "value": d, "label": f"@folder:{d}", "detail": "工程目录"} for d in folders)

    if "skill" in wanted:
        pool.extend(_collect_skills(root))

    if "agent" in wanted:
        profiles = subagent_profiles.load_profiles(root)
        for name, prof in profiles.items():
            pool.append({"kind": "agent", "value": name, "label": f"@agent:{name}", "detail": prof.system_prompt[:72]})

    if "memory" in wanted:
        for m in _collect_memories(root):
            pool.append({k: v for k, v in m.items() if k in ("kind", "value", "version", "label", "detail")})

    if "turn" in wanted:
        for t in _collect_turns(root, chat_id=chat_id,lease=lease):
            pool.append({k: v for k, v in t.items() if k in ("kind", "value", "label", "detail")})

    scored = []
    for item in pool:
        sc = max(_fuzzy_score(q_clean, item["value"]), _fuzzy_score(q_clean, item["label"]), _fuzzy_score(q_clean, item.get("detail", "")))
        if sc > 0:
            scored.append((sc, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["kind"], pair[1]["value"]))
    cap = max(1, min(int(limit or 20), 60))
    items = []
    # Allow one extra composer page of rejected candidates while keeping the
    # absolute I/O ceiling of 60 path snapshots per lookup.
    for _, item in scored[:min(60, cap + 8)]:
        if len(items) >= cap:
            break
        if item["kind"] in ("file", "folder"):
            from . import workspace_mentions
            try:
                item = workspace_mentions.suggestion(root, item)
            except (OSError, ValueError):
                # A cached name never proves current authorization or availability.
                continue
        items.append(item)
    return {"items": items, "query": q_clean, "kind": kind or "all"}


def _resolve_mention_skill(root, slug, resolver, strict):
    if resolver is not None:
        if strict:
            # An authorized lookup is definitive, even when it returns no match.
            return resolver(slug)
        try:
            pair = resolver(slug)
            if pair is not None:
                return pair
        except Exception:
            logging.getLogger(__name__).debug("Optional skill lookup failed, falling back to local skill lookup")
    from . import skill_router
    return skill_router.resolve_skill_markdown(root, slug)


def expand_mention_tokens(
    workspace_path: str | Path | None, text: str, *, chat_id: str = "", lease=None, skill_resolver=None,
    strict=False, memory_sources=None, skill_sources=None, reuse_turn_history=False, allow_turn_refs=True,
) -> dict:
    """Expand `@file:...`, `@folder:...`, `@agent:...`, `@memory:...`, `@turn:...` tokens into read-only blocks."""
    raw = str(text or "")
    if workspace_path is None or "@" not in raw:
        return {"augmentedPrompt": raw, "blocks": [], "mentionedAgents": [], "mentionedFiles": [], "mentionedPaths": []}
    root = Path(workspace_path).resolve()
    from . import workspace_mentions
    blocks: list[str] = []
    agents: list[str] = []
    files: list[str] = []
    paths: list[str] = []
    seen_skills = set()
    skill_sources = [] if skill_sources is None else skill_sources
    memories_cache: list[dict[str, str]] | None = None
    turns_cache: list[dict[str, str]] | None = None
    reuse = allow_turn_refs and reuse_turn_history and chat_id and lease
    reused = _reused_turn_ids(root, chat_id, lease, raw, memory_sources) if reuse else set()

    for match in workspace_mentions.MENTION_PATTERN.finditer(raw):
        from urllib.parse import unquote
        mkind, mval = match.group(1), unquote(match.group(2).strip())
        count=len(blocks)
        if mkind in ("file", "folder"):
            try:
                rel, block, selected = workspace_mentions.expand(root, mkind, match[2], raw[match.end():match.end()+255])
            except (OSError, ValueError) as error:
                if strict:
                    raise ValueError("工程引用已改变、不明确或不可用，请重新选择：" + match[0]) from error
                continue
            if mkind == "file":
                files.append(rel)
            paths.extend(selected)
            blocks.append(block)
        elif mkind == "agent":
            if mval in agents:
                continue
            profs = subagent_profiles.load_profiles(root)
            if mval in profs:
                agents.append(mval)
                blocks.append(f"【点名专职智能体 {mval}】\n职责指令：{profs[mval].system_prompt}")
        elif mkind == "memory":
            if memories_cache is None:
                memories_cache = _collect_memories(root)
            hit = _memory_match(memories_cache, mval)
            if hit and memory_sources is not None:
                source={k:hit[k] for k in ("filename","version","title","claimType","sourceKind","evidence","authorizationScope")}
                source["mode"]="explicit"
                if source not in memory_sources:
                    memory_sources.append(source)
                continue
            if hit:
                from . import memory_policy
                blocks.append(memory_policy.block(hit,explicit=True,ref=hit).lstrip())
        elif mkind == "turn":
            if not allow_turn_refs or mval in reused:
                continue
            if turns_cache is None:
                turns_cache = _collect_turns(root, chat_id=chat_id,lease=lease)
            hits=[t for t in turns_cache if t["value"]==mval] or [t for t in turns_cache if t["value"].startswith(mval)]
            hit_t=hits[0] if len(hits)==1 else None
            if hit_t:
                _track_replay(memory_sources,hit_t.get("memorySources",()))
                blocks.append(f"【引用历史轮次 {hit_t['value'][:12]}】\n{hit_t['body'][:4000]}")
        elif mkind == "skill":
            if mval in seen_skills:
                continue
            seen_skills.add(mval)
            resolved_pair = _resolve_mention_skill(root, mval, skill_resolver, strict)
            if resolved_pair is not None:
                from .skill_sources import append_once
                info, body = resolved_pair
                if not append_once(skill_sources, {"slug":mval, **info}):
                    continue
                blocks.append(f"【引用技能 {mval} / {info.get('scope') or info.get('source','builtin')}】\n{body}")
            elif not strict:
                blocks.append(f"【启用技能参考 {mval}】")
        if strict and len(blocks)==count:raise ValueError("工程引用不可用，请重新选择："+mkind+":"+mval)

    augmented = raw + ("\n\n" + "\n\n".join(blocks) if blocks else "")
    return {
        "augmentedPrompt": augmented,
        "blocks": blocks,
        "mentionedAgents": agents,
        "mentionedFiles": files,
        "mentionedPaths": list(dict.fromkeys(paths)),
    }


def assess_kv_cache_impact(
    *,
    previous_model: str,
    next_model: str,
    previous_effort: str = "default",
    next_effort: str = "default",
    message_count: int = 0,
) -> dict:
    """Evaluate Prompt KV-Cache invalidation impact when switching model or reasoning effort mid-session."""
    prev_m = str(previous_model or "").strip()
    next_m = str(next_model or "").strip()
    if message_count <= 0 or (prev_m == next_m and previous_effort == next_effort):
        return {"invalidatesCache": False, "severity": "none", "reason": "", "recommendation": ""}
    if prev_m and next_m and prev_m != next_m:
        return {
            "invalidatesCache": True,
            "severity": "high",
            "reason": f"当前会话已有 {message_count} 条消息，中途从 `{prev_m}` 切换至 `{next_m}` 会使既有 Prompt KV Cache 前缀失效并触发全量重算。",
            "recommendation": "若仅需临时咨询另一模型，建议使用 `/btw` 旁路快问；若需长期切换模型（如规划转执行），建议点击 `/handoff` 携带精简 `Process.md` 开启干净新窗口。",
        }
    is_lossless_effort = "claude-opus-5-5" in next_m or next_m.startswith("codex-oauth--")
    return {
        "invalidatesCache": not is_lossless_effort,
        "severity": "low" if is_lossless_effort else "medium",
        "reason": (
            f"推理强度由 `{previous_effort}` 调整为 `{next_effort}`（当前网关支持自适应缓存复用）。"
            if is_lossless_effort
            else f"推理强度由 `{previous_effort}` 调整为 `{next_effort}` 可能改变后端推理路由变体。"
        ),
        "recommendation": "长会话建议固定推理强度以维持最佳首字延迟。" if not is_lossless_effort else "",
    }


def run_side_chat(
    *,
    workspace_path: str | Path | None,
    chat_id: str,
    question: str,
    context_file: str = "",
    selection: str = "",
    turn_id: str = "",
    requester=None,
    lease=None,
    skill_resolver=None,
    memory_sources=None,
    mentioned_paths=None,
) -> dict:
    """Execute an ephemeral `/btw` Side Chat query WITHOUT mutating `jobs`, `messages`, or main KV cache."""
    q_text = str(question or "").strip()
    if not q_text:
        raise ValueError("请输入旁路快问 (/btw) 内容")
    root = Path(workspace_path).resolve() if workspace_path else None
    ctx_parts: list[str] = []
    if root and context_file:
        from . import workspace_mentions
        rel, focused = workspace_mentions.focused_file(root, context_file)
        ctx_parts.append(focused)
        if mentioned_paths is not None:
            mentioned_paths.append(rel)
    if selection and str(selection).strip():
        ctx_parts.append(f"【当前选中片段】\n{str(selection).strip()[:4000]}")
    if root and turn_id:
        turns_list = _collect_turns(root, chat_id=chat_id,lease=lease)
        hit = next((t for t in turns_list if t["value"].startswith(turn_id)), None)
        if hit:
            _track_replay(memory_sources,hit.get("memorySources",()))
            ctx_parts.append(f"【关联回合输出摘要】\n{hit['body'][:4000]}")
    if root:
        inst = instruction_layers.read_project_instructions(root)
        if inst["exists"]:
            ctx_parts.append(f"【工程规范摘要】\n{inst['content'][:1500]}")

    expanded = expand_mention_tokens(root, q_text, chat_id=chat_id, lease=lease,
                                     skill_resolver=skill_resolver, strict=True, memory_sources=memory_sources)
    if mentioned_paths is not None:
        mentioned_paths.extend(expanded["mentionedPaths"])
    user_payload = expanded["augmentedPrompt"]
    if ctx_parts:
        user_payload = "\n\n".join(ctx_parts) + "\n\n【旁路问题】\n" + user_payload

    sys_prompt = (
        "你是 SCIAuto 旁路快问助手 (Side Chat / `/btw`)。请针对用户当前的局部代码、公式、文献或概念疑问给出简洁准确的解答。"
        "本问答为纯只读临时旁路对话，严禁提议直接静默改写工程文件。"
    )
    ephemeral_messages = [{"role": "user", "content": user_payload}]
    t0 = time.monotonic()
    if callable(requester):
        answer_text = str(requester(ephemeral_messages, sys_prompt) or "").strip()
    else:
        answer_text = "旁路模型不可用，尚未获得回答。"
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    return {
        "ephemeral": True,
        "available": callable(requester) and bool(answer_text),
        "chatId": chat_id,
        "question": q_text,
        "contextFile": context_file,
        "answer": answer_text,
        "elapsedMs": elapsed_ms,
        "kvCachePreserved": True,
    }


def normalize_ask_question_payload(raw_args: dict) -> dict:
    """Validate and normalize `sciauto_ask_question` arguments with `(Recommended)` option ordering."""
    if not isinstance(raw_args, dict) or not isinstance(raw_args.get("questions"), list) or not raw_args["questions"]:
        raise ValueError("sciauto_ask_question 需要非空的 questions 列表")
    normalized = []
    for idx, item in enumerate(raw_args["questions"][:6]):
        if not isinstance(item, dict):
            raise ValueError("问题条目须为对象")
        q_str = str(item.get("question") or "").strip()
        opts_raw = item.get("options")
        if not q_str or not isinstance(opts_raw, list) or len(opts_raw) < 2:
            raise ValueError("每个问题须包含题干与至少 2 个候选选项")
        rec = str(item.get("recommended") or "").strip()
        clean_opts: list[str] = []
        rec_formatted: str | None = None
        for opt in opts_raw[:8]:
            s = str(opt or "").strip()
            if not s:
                continue
            if rec and (s == rec or s.removeprefix("(Recommended)").strip() == rec):
                rec_formatted = s if s.startswith("(Recommended)") else f"(Recommended) {s}"
            else:
                clean_opts.append(s)
        if rec_formatted:
            clean_opts.insert(0, rec_formatted)
        if len(set(clean_opts)) != len(clean_opts) or len(clean_opts) < 2 or any(q["id"] == str(item.get("id") or f"q{idx+1}") for q in normalized):
            raise ValueError("问题标识及选项必须唯一且非空")
        normalized.append(
            {
                "id": str(item.get("id") or f"q{idx + 1}"),
                "question": q_str,
                "options": clean_opts,
                "isMultiSelect": bool(item.get("is_multi_select") or item.get("isMultiSelect")),
                "recommended": rec_formatted or (clean_opts[0] if clean_opts and clean_opts[0].startswith("(Recommended)") else None),
            }
        )
    return {"questions": normalized}


def preset_tool_modes(preset: str, tool_names: list[str] | tuple[str, ...]) -> dict[str, str]:
    """Map macro permission preset (`ask`, `auto_edit`, `sandbox_auto`) onto per-tool session modes."""
    p = str(preset or "").strip().lower()
    if p not in PERMISSION_PRESETS:
        raise ValueError(f"未知的权限预设档位: {preset!r}（可选: {', '.join(PERMISSION_PRESETS)}）")
    if p == "sandbox_auto":
        from .tool_capabilities import SANDBOX_AUTO
        return {name: "allow" if name in SANDBOX_AUTO else "deny" for name in tool_names}
    mapping: dict[str, str] = {}
    for name in tool_names:
        if name in _READONLY_TOOLS or name.startswith(("sciauto_read_", "sciauto_list_", "sciauto_inspect_", "sciauto_literature_")):
            mapping[name] = "allow"
        elif p == "ask":
            mapping[name] = "ask"
        else:
            mapping[name] = "allow" if name in _WORKSPACE_EDIT_TOOLS else "ask"
    return mapping
