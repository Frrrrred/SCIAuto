"""Conversation checkpoints keep the original turns addressable and reduce the next model input."""
import json
import re

from . import turns, csv_figure
from .project import Busy

TABLE = """CREATE TABLE IF NOT EXISTS chat_compaction(
    chat TEXT, actor TEXT, generation INTEGER, watermark INTEGER, summary TEXT, info TEXT,
    PRIMARY KEY(chat,actor,generation))"""
REFERENCE = re.compile(
    r"(?:https?://|urn:|doi:|10\.\d{4,9}/)[^\s<>，。；]+"
    r"|(?<![\w./-])[\w./-]{1,260}\.(?:csv|tsv|sav|json|txt|svg|pdf|tex|ipynb|ya?ml|xlsx?|parquet)(?:#[\w.:-]+)?"
    r"|\b[0-9a-f]{32,64}\b",
    re.I,
)
CONDITION = re.compile(
    r"\b(?:must|only|never|except|exclud\w*|includ\w*|required?|units?|versions?|calibrat\w*|precision|threshold|mean|median)\b"
    r"|仅限|必须|不得|排除|保留|版本|校准|单位|精度|阈值|均值|中位数|引用|约束[：:]",
    re.I,
)
NEGATIVE_CUE_RE = re.compile(
    r"\b(?:refut\w*|falsif\w*|fail(?:ed|s|ure)?|diverg\w*|did\s+not\s+converg\w*|not\s+converg\w*"
    r"|did\s+not\s+improv\w*|failed\s+to\s+improv\w*"
    r"|singular|null\s+results?|negative\s+results?|not\s+(?:statistically\s+)?significant"
    r"|insignificant|no\s+significant\s+(?:difference|effect|improvement|gain)|no\s+improvement"
    r"|worse(?:ned)?|ruled\s+out|degrad\w*)\b"
    r"|证伪|阴性结果|阴性结论|不收敛|未收敛|失败|不显著|无显著差异|无显著提升|未观察到|未见(?:显著|明显)?(?:提升|改善|差异|收敛)|未见效|无提升|恶化|死胡同|无效路线|显著偏低|排除该路线",
    re.I,
)
SENTENCE_SPLIT_RE = re.compile(r"(?:[。！？!\?\n]+|(?<!\d)\.(?!\d)\s+)")
DATASET_FILE_RE = re.compile(r"(?<![\w./-])[\w./-]{1,200}\.(?:csv|tsv|sav|parquet|star|mrc|h5|hdf5|npy|npz|nii|mat|nc|xlsx?)\b", re.I)
SHA64_RE = re.compile(r"\b[0-9a-f]{64}\b", re.I)
SEED_RE = re.compile(r"\bseed\s*[=:]\s*([0-9]+)\b", re.I)
METRIC_CLAIM_RE = re.compile(
    r"\b(?P<metric>[^\W\d][\w.-]{0,63})\s*(?P<op><=|>=|==|=|<|>|≈)\s*(?P<val>[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(?![0-9.eE])",
    re.I,
)
UNIT_CLAIM_RE = re.compile(
    r"(?<![\w.+\-])(?P<val>[+-]?\d+\.\d+)(?![0-9.eE])\s*(?P<unit>%|Å|A\b)"
)
_UNIT_ATOM = r"(?:%|°[A-Za-z]+|[A-Za-zÅµμ]+)(?:[²³]|\^[-+]?\d+)?"
_UNIT_EXPRESSION = re.compile(r"[ \t]*(" + _UNIT_ATOM + r"(?:[ \t]*[/·*][ \t]*"+_UNIT_ATOM+r")*)")
_SIMPLE_UNIT = re.compile(r"(?:%|Å|[fpnµμumcdkMGT]?(?:mol|rad|Hz|Pa|eV|m|s|h|F|V|A|W|J|K|N|T|g|L)|°[CF])(?:[²³]|\^[-+]?\d+)?")
_INVERSE_FACTOR = re.compile(r"[ \t]+([A-Za-zÅµμ]+)(?:\^-1|-1|⁻¹)(?![\w⁰¹²³⁴⁵⁶⁷⁸⁹])")
_CONTINUED_UNIT = re.compile(
    r"[ \t]*(?:per\b|每|[⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺*/·×÷^])|[ \t]+[A-Za-zÅµμ]+[⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹^]", re.I
)
_TIME_RATE = re.compile(
    r"(?:(?P<num>" + _UNIT_ATOM + r"|1)[ \t]*)?(?:/|(?i:per)\b|每)[ \t]*"
    r"(?P<den>(?i:seconds?|minutes?|hours?|days?|weeks?)|s|min|h|d|秒|分|小时|天|日|周)"
    r"(?![A-Za-z\u4e00-\u9fff])"
)
_TIME_NAMES = {
    "second": "s", "minute": "min", "hour": "h", "day": "d", "week": "week",
    "秒": "s", "分": "min", "小时": "h", "天": "d", "日": "d", "周": "week",
}


_PROSE_AFTER_NUMBER = {"and", "or", "was", "is", "with", "in", "at", "for", "on", "from", "by", "but", "to", "over", "as"}
_SPACED_FACTOR = re.compile(r"[ \t]+([A-Za-zÅµμ]+)(?![A-Za-zÅµμ])")


def measurement_unit(text, end):
    tail = text[end:].lstrip(" \t")
    rate = _TIME_RATE.match(tail)
    if rate:
        remaining = tail[rate.end():]
        if re.match(r"[+-]?[0-9]", remaining):
            return "?"
        if not _CONTINUED_UNIT.match(remaining):
            name = rate["den"].lower()
            return (rate["num"] or "1") + "/" + _TIME_NAMES.get(name.rstrip("s"), name)
    if re.match(r"(?:1[ \t]*/|/|per\b|每)",tail,re.I):return "?"
    match = _UNIT_EXPRESSION.match(text, end)
    if not match:
        tail = text[end:].lstrip(" "+chr(9))
        return "?" if tail and (tail[0].isalpha() or tail[0] in "°⁻⁺×÷") else ""
    word = re.sub(r"\s+", "", match[1])
    if word.lower() in _PROSE_AFTER_NUMBER:
        return ""
    if re.match(r"\s*(?:[=:<>]|[+-]?\d)",text[match.end():]) and not _SIMPLE_UNIT.fullmatch(word):
        return ""
    tail = text[match.end():]
    while factor := _INVERSE_FACTOR.match(tail):
        if not _SIMPLE_UNIT.fullmatch(factor[1]):
            return "?"
        word += "/" + factor[1]
        tail = tail[factor.end():]
    if re.match(r"[ \t]+[A-Za-zÅµμ]+(?:[-+^⁻⁺][0-9⁰¹²³⁴⁵⁶⁷⁸⁹]|\b(?=[ \t]*[/·*]))", tail):
        return "?"
    if factor := _SPACED_FACTOR.match(tail):
        rest = tail[factor.end():]
        if factor[1].lower() not in _PROSE_AFTER_NUMBER and not re.match(r"\s*[=:<>]", rest):
            return "?"
    if _CONTINUED_UNIT.match(tail):
        return "?"
    return word


IMAGE_EXT_RE = re.compile(r"\.(?:png|jpg|jpeg|webp|gif|tif|tiff|bmp|svg)$", re.I)

_METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "p": ("p", "p_value", "pval", "pvalue"),
    "p_value": ("p", "p_value", "pval", "pvalue"),
    "pval": ("p", "p_value", "pval", "pvalue"),
    "fsc": ("fsc",),
    "fsc_res": ("fsc_res", "resolution"),
    "acc": ("acc", "accuracy"),
    "accuracy": ("acc", "accuracy"),
}


def encoded(value):
    return json.dumps(value, ensure_ascii=False)


def _centered_snippet(sentence: str, match: re.Match, max_chars: int = 240) -> str:
    if len(sentence) <= max_chars:
        return sentence
    half = max(40, (max_chars - (match.end() - match.start())) // 2)
    start = max(0, match.start() - half)
    end = min(len(sentence), start + max_chars)
    start = max(0, end - max_chars)
    prefix_s = "…" if start > 0 else ""
    suffix_s = "…" if end < len(sentence) else ""
    return f"{prefix_s}{sentence[start:end].strip()}{suffix_s}"


def excerpt(text):
    if len(text) <= 520:
        return text
    spans = [(0, 300), (len(text) - 140, len(text))]
    for pattern in (REFERENCE, CONDITION, NEGATIVE_CUE_RE):
        spans.extend((max(0, match.start() - 100), min(len(text), match.end() + 140)) for match in pattern.finditer(text))
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return "\n…\n".join(text[start:end] for start, end in merged)


def tool_note(tool):
    return {"tool": tool["name"], "result": excerpt(tool["value"])}


def notes(messages):
    result = []
    for message in messages:
        if message["role"] == "user":
            entry = {"user": excerpt(message["content"])}
            entry["files"] = [item["name"] for item in message.get("files", ())]
            result.append(entry)
            continue
        tools = [message["tool"]] if message.get("tool") else message.get("tools", ())
        result.append(
            {
                "turn": message["turn"],
                "assistant": excerpt(message["content"]),
                "tools": [tool_note(tool) for tool in tools],
            }
        )
    return result


EVIDENCE_VERSION = 5


def checkpoint(db, lease, chat):
    if not turns.exists(db, "chat_compaction"):
        return None
    return db.execute(
        "SELECT * FROM chat_compaction WHERE chat=? AND actor=? AND generation=?",
        (chat, lease.sid, lease.generation),
    ).fetchone()


def current(db, lease, chat):
    row = checkpoint(db, lease, chat)
    if not row:return None
    info=json.loads(row["info"])
    if info.get("evidenceVersion")!=EVIDENCE_VERSION:
        info["needsRefresh"]=True
    return info


def prefix(summary, *, project_path=None):
    router_hint = ""
    if project_path is not None:
        from . import skill_router

        idx_txt = skill_router.build_compact_skill_index(project_path, max_chars=900)
        if idx_txt:
            router_hint = "\n\n" + idx_txt.strip()
    else:
        router_hint = "\n\n（如需调用科研专项方法学技能，可按需使用 `sciauto_activate_skill` 检索加载。）"
    return [
        {"role": "user", "content": "请接续本会话的历史记录。"},
        {"role": "assistant", "content": "以下是历史轮次摘录，含原轮次标识及工具回执。\n" + summary + router_hint},
    ]


EXACT_TURN = re.compile(r"@turn:([a-f0-9]{32})(?=$|[\s,，。；;)\]])")


def replayable_turns(db, lease, chat, ids):
    """Resolve exact mentions against the visible branch, independent of the recent-turn picker."""
    if not ids or not chat or not lease:
        return set()
    visible = turns.history_jobs(db)
    rows = db.execute(f"""SELECT j.id FROM {visible} v JOIN jobs j ON j.id=v.id
        JOIN messages m ON m.job=j.id
        WHERE v.chat=? AND j.actor=? AND j.generation=? AND j.status='done'
        AND j.id IN (SELECT value FROM json_each(?))
        AND m.role IN ('user','assistant') GROUP BY j.id HAVING COUNT(DISTINCT m.role)=2""",
        (chat, lease.sid, lease.generation, encoded(sorted(ids))))
    return {row[0] for row in rows}


def _marked_history(db, chat, requested, *, replayed=None, source_turns=None, **bounds):
    track = bool(requested) or source_turns is not None
    messages = turns.history(db, chat, display=False, evidence=track, **bounds)
    if not track:
        return messages
    for message in messages:
        turn = message.pop("sourceTurn", None)
        message.pop("messageId", None)
        if turn and source_turns is not None:
            source_turns.add(turn)
        if turn in requested:
            _mark_prompt(message, turn, replayed)
    return messages


def _mark_prompt(message, turn, replayed):
    if message["role"] == "user" and isinstance(message["content"], str):
        if replayed is not None:
            replayed[turn] = excerpt(message["content"])
        message["content"] = f"【历史轮次 @turn:{turn}，不代表当前授权】\n" + message["content"]


def _without_excerpts(summary, replayed):
    if not replayed:
        return summary
    payload = json.loads(summary)
    excerpts = payload["turnExcerpts"]
    for index, note in enumerate(excerpts):
        turn = note.get("turn")
        if turn not in replayed:
            continue
        # Preserve attachment names and scientific state. Only replace an original
        # user excerpt if the stored prompt actually contains it (legacy previews may not).
        user = excerpts[index-1] if index else {}
        reference = f"见下方 @turn:{turn}"
        if user.get("user") == replayed[turn]:
            state = payload.get("scientificState", {})
            if index == 1 and state.get("objective") == user["user"]:
                state["objective"] = reference
            user["user"] = reference
        excerpts[index] = {"turn":turn, "expanded":True}
    return encoded(payload)


def _filtered_summary(db, chat, included):
    # Rebuild only the affected checkpoint in memory. Filtering excerpts alone would
    # leave derived numbers, hypotheses and tool results in scientificState.
    retained = turns.history(db, chat, display=True, evidence=True, included=included)
    if not retained:
        return ""
    return encoded({"scientificState":build_scientific_compaction_state(retained)["state"],
                    "turnExcerpts":notes(retained)})


def history(db, lease, chat, draft="", *, source_turns=None, memory_access=None):
    """Build model history and optionally capture its source jobs for the final attachment check."""
    from . import memory_policy
    if memory_access is None:
        memory_access = memory_policy.replay_access(db,lease,chat)
    excluded = {job for job,grant in memory_access.items() if grant is None}
    row = checkpoint(db, lease, chat)
    info = json.loads(row["info"]) if row else {}
    requested = set(EXACT_TURN.findall(draft))
    if excluded & requested:
        raise PermissionError("所选历史轮次包含已失效或仅限当轮的记忆，请重新选择记忆")
    if requested and any(col[1]=="generation" for col in db.execute("PRAGMA table_info(jobs)")):
        requested = replayable_turns(db, lease, chat, requested)
    if info.get("evidenceVersion") != EVIDENCE_VERSION:
        return _marked_history(db, chat, requested, source_turns=source_turns,excluded=excluded)
    summary = row["summary"]
    if excluded.intersection(info["turns"]):
        summary = _filtered_summary(db, chat, set(info["turns"]) - excluded)
    if source_turns is not None:
        source_turns.update(turn for turn in info["turns"] if turn not in excluded)
    replayed, messages = {}, []
    if requested:
        for turn in info["turns"]:
            if turn in requested:
                messages.extend(_marked_history(db, chat, requested, replayed=replayed, job=turn))
    messages.extend(_marked_history(db, chat, requested, source_turns=source_turns, after=row["watermark"], excluded=excluded))
    return prefix(_without_excerpts(summary, replayed)) + messages if summary else messages


def boundary(db, chat):
    active = db.execute(
        "SELECT 1 FROM jobs WHERE chat=? AND status IN ('queued','armed','sent','unknown')",
        (chat,),
    ).fetchone()
    if active:
        raise Busy("请等待当前轮次结束并核对未确认的请求")
    row = db.execute(
        f"SELECT MAX(m.n) FROM messages m JOIN {turns.history_jobs(db)} j ON m.job=j.id WHERE j.chat=?",
        (chat,),
    ).fetchone()
    if row[0] is None:
        raise ValueError("会话还没有可压缩的已完成轮次")
    return row[0]


def byte_count(messages):
    return len(encoded(messages).encode("utf-8"))


def _verify_number_claim(
    metric: str | None,
    op: str | None,
    num_str: str,
    joined_tool_outputs: str,
    *,
    unit: str | None = None,
) -> bool:
    """Verify a numeric claim against host tool outputs with strict sign, scientific-exponent, operator, metric, and unit binding."""
    if not joined_tool_outputs:
        return False
    # Exact signed/unsigned & exponent boundary (`\-` escaped at end so `+-e` never forms an ASCII range!):
    val_pat = (
        rf"(?<![0-9.]){re.escape(num_str)}(?![0-9.eE])"
        if num_str.startswith(("+", "-"))
        else rf"(?<![0-9.eE+\-]){re.escape(num_str)}(?![0-9.eE])"
    )
    if not metric:
        u = str(unit or "").strip()
        if not u:
            return False
        if u == "%":
            return bool(re.search(rf"{val_pat}\s*%", joined_tool_outputs))
        if u in ("Å", "A"):
            if re.search(rf"{val_pat}\s*(?:Å|A\b)", joined_tool_outputs):
                return True
            return False
        return bool(re.search(rf"{val_pat}\s*{re.escape(u)}", joined_tool_outputs))

    m_low = metric.casefold()
    aliases = "|".join(re.escape(a) for a in _METRIC_ALIASES.get(m_low, (m_low,)))
    norm_op = "==" if op == "=" else (op or "==")
    if norm_op in ("==", "≈"):
        pat = rf"(?:\b(?:{aliases})\b\s*(?:==|=|:)\s*{val_pat}|['\"](?:{aliases})['\"]\s*:\s*{val_pat})"
        return any(not measurement_unit(joined_tool_outputs, m.end()) for m in re.finditer(pat, joined_tool_outputs, re.I))
    pat_ineq = rf"\b(?:{aliases})\b\s*{re.escape(op or '')}\s*{val_pat}"
    return any(not measurement_unit(joined_tool_outputs, m.end()) for m in re.finditer(pat_ineq, joined_tool_outputs, re.I))


def _extract_negative_sentences(blob: str, turn_id: str | None, pinned_negative: list[str], memory_candidates: list[dict]) -> None:
    for sentence in SENTENCE_SPLIT_RE.split(blob):
        s_clean = sentence.strip()
        if not s_clean:
            continue
        m = NEGATIVE_CUE_RE.search(s_clean)
        if not m:
            continue
        snippet = _centered_snippet(s_clean, m, max_chars=240)
        pinned_item = snippet + (f" (@turn:{turn_id})" if turn_id else "")
        if pinned_item not in pinned_negative:
            pinned_negative.append(pinned_item)
            memory_candidates.append(
                {
                    "claim_type": "negative_result",
                    "title": snippet[:60],
                    "body": snippet,
                    "turn": f"@turn:{turn_id}" if turn_id else "",
                }
            )


def measured_output(card):
    """Use the host-paired successful observation. Never certify diagnostics or inputs."""
    if not card.get("callId") or card.get("isError"):
        return ""
    try:
        result=json.loads(card["value"])
    except (TypeError,ValueError):
        return ""
    if not isinstance(result,dict):
        return ""
    if card.get("name") == csv_figure.NAME:
        if (result.get("method") != "csv-column-v2" or not result.get("attachment")
                or not result.get("column") or not SHA64_RE.fullmatch(str(result.get("inputSha256", "")))):
            return ""
        fields = []
        for key in ("rows", "mean", "sum", "min", "max"):
            value = result.get(key)
            if type(value) in (int, str) and re.fullmatch(r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", str(value)):
                fields.append(f"{key}={value}")
        return "\n".join(fields)
    if result.get("ok") is True and result.get("exitCode",0)==0:
        return str(result.get("stdout",""))
    return ""


def build_scientific_compaction_state(messages, *, max_kept_images: int = 4) -> dict:
    """B4 Semantic Scientific State Compaction:
    Extracts structured research state (pinned negative findings across messages AND tool outputs,
    hypotheses, datasets/SHAs, seeds, metric/operator/sign-verified key numbers, independent image budget,
    and 3-column diff report).
    """
    objective = ""
    hypotheses: list[dict] = []
    pinned_negative: list[str] = []
    current_ds = {}
    references = {}
    def dataset(path, sha, origin, turn, *, staged=None):
        if not path or origin == "mention" and not DATASET_FILE_RE.search(path):
            return
        valid = isinstance(sha, str) and SHA64_RE.fullmatch(sha)
        entry = {"path": path, "sha256": sha.lower() if valid else "", "source": origin,
                 "sourceTurn": turn, "status": "observed" if valid and origin != "mention" else "unverified"}
        if staged: entry["stagedPath"] = staged
        if turn and origin != "mention":
            references.setdefault(turn,set()).add((path,entry["sha256"]))
        old = current_ds.get(path)
        if old and (old["sha256"] == entry["sha256"] or origin == "mention" and old["status"] == "observed"):
            if entry["status"] != "observed" or old["status"] == "observed": return
        history = list(old.get("history", [])) if old else []
        if old and old["sha256"] != entry["sha256"]:
            history.append({k:v for k,v in old.items() if k != "history"})
        entry["history"] = history
        current_ds[path] = entry
    seeds: list[int] = []
    measurements = {}
    candidate_numbers: list[tuple[str | None, str | None, str, str | None, str, str]] = []
    all_images: list[dict] = []
    folded_turns: list[str] = []
    memory_candidates: list[dict] = []

    for idx, msg in enumerate(messages):
        text = str(msg.get("content") or "")
        turn_id = msg.get("turn")
        if msg.get("role") == "user" and not objective and text.strip():
            objective = text.strip().splitlines()[0][:240]

        for f in msg.get("files") or ():
            fname = f.get("name", "") if isinstance(f, dict) else str(f)
            if IMAGE_EXT_RE.search(fname):
                all_images.append({"index":idx,"turn":turn_id or msg.get("sourceTurn"),"name":fname,"sha256":f.get("sha256") if isinstance(f,dict) else None})

        for ds_match in DATASET_FILE_RE.finditer(text):
            ds_path = ds_match.group(0)
            window = text[ds_match.end():].splitlines()[0] if text[ds_match.end():].splitlines() else ""
            following = DATASET_FILE_RE.search(window)
            shas = SHA64_RE.findall(window[:following.start()] if following else window)
            dataset(ds_path, shas[0] if len(shas)==1 else "", "mention", turn_id or msg.get("sourceTurn"))
        for f in msg.get("files") or ():
            if isinstance(f, dict):
                dataset(str(f.get("path") or f.get("name") or ""), f.get("sha256"), "attachment",
                        turn_id or msg.get("sourceTurn"), staged=f.get("stagedPath"))
        for sm in SEED_RE.finditer(text):
            val = int(sm.group(1))
            if val not in seeds:
                seeds.append(val)

        tools = [msg["tool"]] if msg.get("tool") else (msg.get("tools") or ())
        for t in tools:
            t_val = str(t.get("value") or "")
            output = measured_output(t)
            if turn_id and output:
                measurements.setdefault(f"@turn:{turn_id}",[]).append((t["callId"],output))
            _extract_negative_sentences(t_val, turn_id, pinned_negative, memory_candidates)
            for sm in SEED_RE.finditer(t_val):
                val = int(sm.group(1))
                if val not in seeds:
                    seeds.append(val)
            try:
                parsed_t = json.loads(t_val)
                if isinstance(parsed_t,dict) and output and parsed_t.get("attachment"):
                    dataset(str(parsed_t["attachment"]), parsed_t.get("inputSha256"), "tool", turn_id)
                if isinstance(parsed_t, dict) and "seed" in parsed_t and int(parsed_t["seed"]) not in seeds:
                    seeds.append(int(parsed_t["seed"]))
            except (ValueError, TypeError, KeyError):
                pass

        source_id=turn_id or msg.get("sourceTurn")
        _extract_negative_sentences(text, source_id, pinned_negative, memory_candidates)
        for sentence in SENTENCE_SPLIT_RE.split(text):
            s_clean = sentence.strip()
            if not s_clean:
                continue
            if "假设" in s_clean or re.search(r"\bH\d+\b", s_clean):
                status = (
                    "refuted"
                    if NEGATIVE_CUE_RE.search(s_clean)
                    else ("supported" if ("支持" in s_clean or "提升" in s_clean) else "active")
                )
                hypotheses.append({"summary": s_clean[:180], "status": status, "turn": f"@turn:{turn_id}" if turn_id else ""})

        src_label = f"@turn:{source_id}" if source_id else "user_prompt"
        with_metric=set()
        for mm in METRIC_CLAIM_RE.finditer(text):
            suffix = measurement_unit(text, mm.end())
            with_metric.add(mm.start("val"))
            candidate_numbers.append((mm.group("metric"),mm.group("op"),mm.group("val"),suffix or None,src_label,mm.group("metric")))
        for um in UNIT_CLAIM_RE.finditer(text):
            if um.start("val") in with_metric:continue
            context=text[max(0,um.start()-70):um.start()]
            label=re.search(r"(resolution|fsc_res|分辨率|accuracy|准确率|yield|产率|良率|recall|召回率)(?:\s*(?:was|is|为|提升至|恶化至|[=:：]))?\s*$",context,re.I)
            candidate_numbers.append((None,None,um.group("val"),um.group("unit").strip(),src_label,label[1] if label else ""))

        if turn_id:
            folded_turns.append(f"@turn:{turn_id} · {text.strip()[:72]}…")

    key_numbers = []
    seen_claims: set[tuple[str, str, str, str]] = set()
    for metric, op, num_str, unit_str, src_turn, label in candidate_numbers:
        resolution=label.casefold() in ("resolution","fsc_res","分辨率")
        norm_unit = "Å" if resolution and unit_str == "A" else (unit_str or "")
        claim_sig = (src_turn,label.casefold(),(metric or "").casefold(),op or "",num_str,norm_unit)
        if claim_sig in seen_claims:
            continue
        seen_claims.add(claim_sig)
        aliases={"分辨率":"(?:resolution|fsc_res|分辨率)","resolution":"(?:resolution|fsc_res|分辨率)","准确率":"(?:accuracy|准确率)","产率":"(?:yield|产率)","良率":"(?:yield|良率)"}
        def matches_observation(output):
            if unit_str:
                if not label:return False
                term=aliases.get(label.casefold(),re.escape(label))
                if not all(x in {"1","d","week","min"} or _SIMPLE_UNIT.fullmatch(x) for x in re.split(r"[/·*]",norm_unit)):return False
                relation=re.escape(op) if op and op not in ("=","==") else r"(?:==|=|:|为|was|is)?" if not op else r"(?:==|=|:)"
                pattern=rf"(?<![\w])(?i:{term})[\x22\x27]?\s*{relation}\s*{re.escape(num_str)}(?![0-9.eE])"
                units=[measurement_unit(output,m.end()) for m in re.finditer(pattern,output)]
                return any(u==norm_unit or resolution and norm_unit=="Å" and u=="A" for u in units)
            return _verify_number_claim(metric,op,num_str,output)
        matches=[call for call,output in measurements.get(src_turn,()) if matches_observation(output)]
        entry_kn = {"value":num_str,"sourceTurn":src_turn,"verified":len(matches)==1}
        if len(matches)==1:
            entry_kn.update(evidenceTurn=src_turn,evidenceCallId=matches[0])
        if metric:
            entry_kn["metric"] = metric
            entry_kn["operator"] = op
        if unit_str:
            entry_kn["unit"] = unit_str
            if label:entry_kn["observedMetric"]=label
        key_numbers.append(entry_kn)

    cap = max(0, int(max_kept_images))
    kept_imgs = all_images[-cap:] if cap > 0 else []
    downgraded_imgs = all_images[:-cap] if cap > 0 else list(all_images)

    datasets = list(current_ds.values())
    for number in key_numbers:
        deps = references.get(number["sourceTurn"].removeprefix("@turn:"),set())
        if deps:
            number["datasets"] = [{"path":p,"sha256":v} for p,v in sorted(deps)]
            if any(not v or current_ds[p]["sha256"]!=v for p,v in deps): number["needsSourceReview"]=True
    state = {
        "objective": objective,
        "hypotheses": hypotheses[:16],
        "pinnedNegativeFindings": pinned_negative,
        "activeDatasets": datasets,
        "seeds": seeds,
        "keyNumbers": key_numbers,
        "imageBudget": {
            "maxKept": cap,
            "kept": len(kept_imgs),
            "downgraded": len(downgraded_imgs),
            "downgradedItems": [x["name"] for x in downgraded_imgs],
            "keptReferences":kept_imgs,"archivedReferences":downgraded_imgs,
        },
    }
    diff_report = {
        "kept": {
            "objective": objective,
            "pinnedNegativeCount": len(state["pinnedNegativeFindings"]),
            "datasets": [d["path"] for d in state["activeDatasets"]],
            "verifiedKeyNumbers": [
                f"{k.get('metric') or k.get('observedMetric','')}{k.get('operator') or ' '}{k['value']} {k.get('unit','')}".strip()
                for k in key_numbers
                if k["verified"] and not k.get("needsSourceReview")
            ],
        },
        "foldedTurns": folded_turns,
        "memoryCandidates": memory_candidates[:10],
    }
    return {"state": state, "diffReport": diff_report}


def save(db, lease, chat):
    watermark = boundary(db, chat)
    previous = checkpoint(db, lease, chat)
    if previous and previous["watermark"] == watermark and json.loads(previous["info"]).get("evidenceVersion")==EVIDENCE_VERSION:
        return json.loads(previous["info"])
    messages = turns.history(db, chat, display=True,evidence=True)
    sci_pack = build_scientific_compaction_state(messages)
    excerpts = notes(messages)
    summary_payload = {
        "scientificState": sci_pack["state"],
        "turnExcerpts": excerpts,
    }
    summary = encoded(summary_payload)
    before_bytes = byte_count(history(db, lease, chat))
    # Compact fallback NEVER drops `pinnedNegativeFindings`; if still >= beforeBytes, `save` refuses compaction below!
    if byte_count(prefix(summary)) >= before_bytes:
        state = sci_pack["state"]
        retained = {key:state[key] for key in ("pinnedNegativeFindings","activeDatasets","seeds") if state[key]}
        retained["keyNumbers"]=[item for item in state["keyNumbers"] if item["verified"]]
        summary = encoded({"retained":retained,"turnExcerpts":excerpts})
    info = {
        "evidenceVersion":EVIDENCE_VERSION,
        "turns": [msg["turn"] for msg in messages if "turn" in msg],
        "beforeBytes": before_bytes,
        "afterBytes": byte_count(prefix(summary)),
        "scientificState": sci_pack["state"],
        "diffReport": sci_pack["diffReport"],
    }
    if info["afterBytes"] >= info["beforeBytes"]:
        raise ValueError("当前历史较短，保留完整上下文更省空间")
    db.execute(TABLE)
    db.execute(
        "INSERT OR REPLACE INTO chat_compaction VALUES(?,?,?,?,?,?)",
        (chat, lease.sid, lease.generation, watermark, summary, encoded(info)),
    )
    return info
