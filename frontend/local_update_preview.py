"""Read-only native chart and saved SVG attachment review inside the caller's chat transaction."""
import base64
from collections import defaultdict
import re

import local_data_figures as plots
import local_recompute_compare as compare
import local_research_impact as impact
from workbench import turns


# A generated filename can expose a conflict. It cannot establish a positive link.
_FILENAME = re.compile(r"figure-([a-f0-9]{32})-([a-f0-9]{32})(?:-[0-9]+)?\.svg")


def _status(saved, current, candidate):
    if current is None:
        return "missing", "当前会话未核对到原图或同源数据。"
    if saved is None:
        return "unavailable", "对比包未收录此图，请重新预览重算。"
    if any(saved.get(key) != value for key, value in current.items()):
        return "conflict", "图件版本、配方或统计量已变化，请重新核对。"
    if not candidate:
        return "unavailable", "无可核验的新图，请检查重绘条件。"
    if candidate == current["figureSha256"]:
        return "unchanged", "候选图与当前图内容一致。"
    if current["edited"]:
        return "edited", "候选图没有继承手工编辑，请逐项核对。"
    return "update", "候选图与当前图不同，可对照检查。"


def _figure(saved, current):
    chart = saved or current
    svg = saved and saved["newSvg"]
    candidate = plots.digest(base64.b64decode(svg, validate=True)) if svg else None
    status, notice = _status(saved, current, candidate)
    return dict(id=chart["id"], path=chart["path"], version=chart["version"],
                currentVersion=current and current["version"], currentSha256=current and current["figureSha256"],
                oldSha256=chart["figureSha256"], newSha256=candidate, status=status, notice=notice)


def _index(versions, current, charts):
    matches = defaultdict(set)
    for digest, entries in versions.items():
        matches[digest.hex()].update(entries)
    for key in current:
        chart = charts[key]
        if chart["newSha256"]:
            matches[chart["newSha256"]].add((key, None))
    return matches


def _attachment_status(chart, sha, versions):
    if chart["status"] in ("conflict", "unavailable"):
        return chart["status"], chart["notice"]
    if sha == chart["newSha256"]:
        return "unchanged", "附件与候选图内容一致。"
    if versions != {(chart["id"], chart["version"])}:
        return "conflict", "附件匹配历史版本，需单独核对。"
    if chart["status"] == "edited":
        return "edited", "附件含手工编辑，候选图未继承这些改动。"
    return "update", "附件与原图内容一致，可预览候选图。"


def _attachment(name, sha, matches, current, charts):
    versions = matches.get(sha, set())
    keys = {key for key, _ in versions}
    generated = _FILENAME.fullmatch(name)
    if generated and generated[1] in current and (generated[1], generated[2]) not in versions:
        return dict(id=generated[1], status="conflict", notice="附件名指向的图件版本与内容不符。")
    if not keys.intersection(current):
        return None
    if generated and generated[1] not in current:
        return dict(id=None, status="conflict", notice="附件名指向另一张图件，不能按内容替换。")
    if len(keys) > 1:
        return dict(id=None, status="ambiguous", notice="多张图件内容相同，无法确定附件来源。")
    if keys:
        key, = keys
        status, notice = _attachment_status(charts[key], sha, versions)
        return dict(id=key, status=status, notice=notice)


def _manuscripts(db, chat, current, charts, progress):
    if not current or not turns.exists(db, "manuscript_packages"):
        return [], False
    saved, versions, partial = impact.attachment_index(db, chat, progress)
    matches = _index(versions, current, charts)
    docs = []
    for kind, rev, hashes, _ in saved:
        attachments = []
        for name, digest in sorted(hashes.items()):
            link = _attachment(name, digest.hex(), matches, current, charts)
            if link:
                attachments.append(dict(name=name, sha256=digest.hex(), **link))
        if attachments:
            docs.append(dict(kind=kind, rev=rev, attachments=attachments))
    return docs, partial


def preview(db, chat, result):
    """Use the verified comparison's outputs, never an arbitrary file or client-supplied chart."""
    identities = {row["path"]: row["recordedSha256"] for row in result["outputs"]}
    # Later rounds may start at an approved replacement, while the original
    # workflow receipt retains the first output digest. Use the archived baseline.
    baselines = {row["path"]: row.get("beforeSha256") for row in result["outputs"]}
    for item in result["comparison"]["figures"]:
        if item.get("sha256") and item["sha256"] == baselines.get(item["path"]):
            identities[item["path"]] = item["sha256"]
    snapshot = compare.capture(db, chat, identities)
    current = {item["id"]: item for item in compare.metadata(snapshot)}
    saved = {item["id"]: item for item in result["comparison"]["figures"]}
    charts = {key: _figure(saved.get(key), current.get(key)) for key in sorted(saved.keys() | current.keys())}
    for item in result["comparison"].get("deferredFigures", ()):
        chart = charts.get(item["id"])
        if chart and chart["status"] == "unavailable":
            chart["notice"] = "候选图可在对比页分批核查，不参与自动替换。"
    progress = {}
    docs, partial = ([], True) if snapshot["partial"] else _manuscripts(db, chat, current, charts, progress)
    incomplete = any(item["status"] in ("unavailable", "missing") for item in charts.values())
    view = dict(figures=list(charts.values()), manuscripts=docs, partial=partial or incomplete)
    if progress:
        view["attachmentScan"] = progress
    return view
