"""Read-only search over a single authorized project, with a local CPU encoder."""
import json
from pathlib import Path
import subprocess
from threading import BoundedSemaphore
from uuid import uuid4

import local_memory
from workbench.memory_rank import candidates, relevant, stance
from workbench.plot_data import DOCKER
from workbench.research_engine import SPEECH

ENGINE = Path(__file__).resolve().parents[1] / "workbench"
OFFLINE = "本机语义检索暂不可用，以下仅显示原文匹配。可点击“刷新”重试。"
SLOTS = BoundedSemaphore(2)


def semantic_scores(query, documents):
    if not SLOTS.acquire(timeout=8):
        raise OSError("本机检索繁忙")
    try:
        return encode(query, documents)
    finally:
        SLOTS.release()


def encode(query, documents):
    name = "sciauto-memory-" + uuid4().hex
    args = ["run", "--rm", "--name", name, "-i", "--pull=never", "--network=none", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=80", "--cpus=2", "--memory=650m",
            "--user=65534:65534", "--env", "TOKENIZERS_PARALLELISM=false"]
    for relative in ("memory_encoder.py", "memory_rank.py", "memory_weights"):
        args.extend(["--mount", f"type=bind,source={ENGINE / relative},target=/engine/{relative},readonly"])
    args.extend(["--entrypoint", "python", SPEECH, "-I", "-B", "/engine/memory_encoder.py"])
    try:
        result = subprocess.run(DOCKER + args, input=json.dumps([query, documents]).encode(),
                                capture_output=True, timeout=45, check=True)
    except subprocess.TimeoutExpired:
        subprocess.run(DOCKER + ["rm", "-f", name], capture_output=True, timeout=10)
        raise
    return json.loads(result.stdout)


def document(row):
    return {"heading":row["title"] + "\n" + row["description"], "body":row["body"]}


def literal_match(term, doc, direction):
    return any(term in part.casefold() for part in candidates(doc, direction))


def matching(query, rows):
    term = query.casefold()
    direction = stance(query)
    exact = [r for r in rows if r["title"].casefold() == term]
    rest = [(r, document(r)) for r in rows if r["title"].casefold() != term]
    literal = [r for r, doc in rest if literal_match(term, doc, direction)]
    if not rest:
        return exact, ""
    try:
        values = semantic_scores(query, [doc for _, doc in rest])
    except (OSError, subprocess.SubprocessError, ValueError):
        return exact + literal, OFFLINE
    ranked = [rest[i][0] for i in relevant(values, anchor=1.0 if exact else 0.0)]
    shown = {r["filename"] for r in ranked}
    return exact + ranked + [r for r in literal if r["filename"] not in shown], ""


def search(project, lease, query, category):
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 512:
        raise ValueError("请输入 1 至 512 个字符的查询")
    if category not in ("all", "user", "feedback", "project", "reference"):
        raise ValueError("未知的记忆类别")
    rows = [row for row in local_memory.listing(project, lease)["entries"]
            if category == "all" or row["type"] == category]
    hits, notice = matching(query.strip(), rows)
    # The compute step releases the database lock. Recheck lease and versions together.
    del rows
    current = local_memory.listing(project, lease, versions_for={row["filename"] for row in hits})
    versions = {row["filename"]:row["version"] for row in current["entries"]}
    current["entries"] = [row for row in hits if versions.get(row["filename"]) == row["version"]]
    return current | {"notice":notice}

