"""Issue a separate chart from verified adopted bytes. Never overwrite an existing chart or draft."""
import base64
import json
import os
from typing import NamedTuple
from uuid import uuid4

import local_adopted_evidence as adopted
from sciauto.contracts import DomainError
import local_data_figures as plots
import local_figure_archive as archive
import local_recompute_compare as compare
import local_research as research
import local_result_adoption as adoption
import local_result_versions as versions
import local_update_preview as links
import local_vectors
import local_workflow_recompute as comparisons
from workbench import dag_executor as dag, workflow_evidence
from workbench import dag_receipts, file_evidence, figure_tables, program_review, turns
from workbench.workflow_recompute import conflict

LINKS = """CREATE TABLE IF NOT EXISTS workflow_chart_versions(
    adoption TEXT NOT NULL REFERENCES workflow_versions(id) ON DELETE CASCADE,
    original TEXT NOT NULL, parent TEXT NOT NULL, image TEXT NOT NULL UNIQUE,
    version TEXT NOT NULL, sha TEXT NOT NULL, PRIMARY KEY(adoption,original))"""


def _applied_version(db, scope, key):
    if not turns.exists(db, "workflow_versions"):
        raise conflict("请先采用重算数据。")
    row = db.execute("SELECT * FROM workflow_versions" + versions.WHERE + " AND id=?", (*scope, key)).fetchone()
    if not row or row["status"] != "done":
        raise conflict("请先选择已完成的数据采用记录。")
    version = versions._record(row, scope)
    if version["intent"] != "adopt" or versions.head(db, scope)["status"] == "pending":
        raise conflict("请从已采用的数据版本核对图件，并先处理未恢复的操作。")
    return version


def _current(db, desk, scope, key, *, archive=None):
    """Tie a release to the successful data operation, its archive and its live inputs."""
    version = _applied_version(db,scope,key)
    result, manifest, raw = adoption._candidate(db, scope, version["sourceId"])
    check = file_evidence.FileCheck(desk.project, full=True)
    active = adopted.history(db, scope[0], check)
    for item in version["files"]:
        identity = os.path.normcase(item["path"]), item["afterSha256"]
        record = active.get((scope[1], identity))
        if not record or record["id"] != key:
            raise conflict("该采用记录已被恢复或取代，请先重新核对数据。")
    with check.hold_reads():
        checks = _verified_files(db, desk, scope, version, result, manifest, check)
    if archive is not None:
        archive[result["id"]] = result, manifest
    return result, raw, checks


class PublicationFiles(NamedTuple):
    digests: dict
    adopted_files: list

    def verify(self, project, scope, *, inspection=None):
        adoption._guard(project, scope, self.digests, inspection=inspection)
        if not all(adopted.same_file(project, item) for item in self.adopted_files):
            raise conflict("已采用的文件被替换，请重新核对。")


def _verified_files(db, desk, scope, version, result, manifest, check):
    state = dag.load_workflow_state(desk.project.path, scope[1], include_relay=False)
    try:
        trace = workflow_evidence.inspect_files(desk.project, state, check)
        expected = adopted._identities(version, result, manifest, trace)
        if adopted._parent_changed(result, manifest, trace, check, state):
            raise conflict("保留的上游步骤已过期，请重新计算后核对。")
    except file_evidence.Deferred as exc:
        raise conflict("无法核对采用记录与工作流，请重新检查数据。") from exc
    # Keep the upstream file digests in the final pre-commit check as well.
    checks = {name:sha for _, sha, name in check.files.values()}
    checks.update(expected)
    versions.require_settled(db, checks)
    files = PublicationFiles(checks, version["files"])
    files.verify(desk.project, scope, inspection=check)
    return files


def _existing(db, chat, version, figure):
    if not turns.exists(db, "workflow_chart_versions"):
        return None
    row = db.execute(f"""SELECT l.*,v.version AS head,v.svg,f.source,f.recipe FROM workflow_chart_versions l
        LEFT JOIN data_figures f ON f.id=l.image AND f.chat=? {plots.visible_condition(db)}
        LEFT JOIN vector_images v ON v.id=f.id WHERE l.adoption=? AND l.original=?""",
        (chat, version, figure["id"])).fetchone()
    if not row:
        return None
    if (row["version"] != row["head"] or row["parent"] != figure["version"]
            or row["sha"] != figure["newSha256"] or plots.digest(row["svg"].encode()) != row["sha"]):
        raise conflict("已采用图件发生变化，请到图库核对最新版本。")
    recipe = json.loads(row["recipe"])
    if recipe.get("path") != figure["path"] or recipe.get("sha256") != row["source"]:
        raise conflict("图件配方与来源不符。")
    return dict(id=row["image"],version=row["version"],sha256=row["sha"],source=row["source"])


def _charts(db, scope, key, result, raw):
    review = links.preview(db, scope[0], result)
    stored = {row["id"]:row for row in result["comparison"]["figures"]}
    for item in review["figures"]:
        previous = stored.get(item["id"], {})
        item.update(oldSvg=previous.get("oldSvg",""),newSvg=previous.get("newSvg",""),
                    stats=previous.get("stats", []))
        if previous.get("tickFormat"):
            item["notice"] += "刻度为简写，统计量保留原精度。"
        try:
            existing = _existing(db, scope[0], key, item)
            if existing:
                if existing["source"] != plots.digest(raw[item["path"]]):
                    raise conflict("图件关联数据已变化。")
                item["adopted"] = existing
        except (DomainError, ValueError, TypeError, AttributeError, KeyError):
            item.update(status="conflict", notice="已采用图件已编辑或来源变化，请在图库核对。")
            for doc in review["manuscripts"]:
                for link in doc["attachments"]:
                    if link["id"] == item["id"]:
                        link.update(status="conflict", notice=item["notice"])
    return review


def _new_chart(db, chat, key, chart, data):
    source = db.execute("SELECT recipe FROM data_figures WHERE id=? AND chat=?", (chart["id"],chat)).fetchone()
    original = json.loads(source[0])
    spec, path = original["settings"], chart["path"]
    table = figure_tables.read(data, path, [spec["x"], spec["y"]])
    recipe, stats, base = plots.computed(table, path, plots.digest(data), spec, None)
    svg = local_vectors.valid_svg(base64.b64decode(chart["newSvg"],validate=True).decode())
    if recipe != dict(original,sha256=recipe["sha256"]) or svg not in (base,compare._candidate_ticks(base)):
        raise conflict("当前绘图程序不能复现已预览的新图。")
    image = uuid4().hex
    plots.insert_chart(db, chat, image, recipe, stats, base, data)
    archive.save_program(db, image, recipe, table["pairs"])
    version = local_vectors.row(db, image)["version"]
    if svg != base:
        # Preserve the exact paired-v2 original, then archive the display adjustment as a child.
        version = uuid4().hex
        plots.remember_edit(db, image, version, svg)
        db.execute("UPDATE vector_images SET svg=?,version=? WHERE id=?", (svg,version,image))
    db.execute(LINKS)
    db.execute("INSERT INTO workflow_chart_versions VALUES(?,?,?,?,?,?)",
               (key,chart["id"],chart["version"],image,version,chart["newSha256"]))
    return dict(id=image, version=version, sha256=chart["newSha256"], source=recipe["sha256"])


def _context(db, desk, scope, key):
    result, raw, checks = _current(db, desk, scope, key)
    view = _charts(db, scope, key, result, raw)
    view.update(workflowId=scope[1],workflowRevision=scope[2],versionId=key,resultId=result["id"])
    view["archiveSha256"] = result["archiveSha256"]
    fingerprint = dag_receipts.digest(["workflow-publication-v1", desk.project.id, desk.project.key,
                                       desk.lease.sid,desk.lease.generation,scope,result["archiveSha256"],view])
    return view, fingerprint, raw, checks


def _can_branch(item):
    return not item.get("adopted") and item["status"] in ("edited","update") and bool(item.get("newSvg"))


def _ticket(fingerprint, image):
    return dag_receipts.digest(["new-figure",fingerprint,image])


def _figure(desk, scope, args, key):
    write = args["action"] == "workflow-recompute-figure-apply"
    with desk.transaction(write) as db:
        desk.project.authorize(db, desk.lease, "write")
        view, fingerprint, raw, checks = _context(db, desk, scope, key)
        if not write:
            comparisons._confirm_revision(desk.project, scope)
            for chart in view["figures"]:
                if _can_branch(chart):
                    chart["reviewId"] = program_review._issue(_ticket(fingerprint,chart["id"]))
            return dict(publication=view)
        image = adoption._id(args.get("figureId"))
        chart = next((f for f in view["figures"] if f["id"] == image), None)
        if not chart or not _can_branch(chart):
            raise conflict("图件版本已变化或已采用，请重新核对。")
        program_review.consume_once(args.get("reviewId"), _ticket(fingerprint,image))
        figure = _new_chart(db, scope[0], key, chart, raw[chart["path"]])
        checks.verify(desk.project, scope)
        return dict(figure=figure, versionId=key, figureId=image)


def request(selected, secret, state, revision, args):
    scope = state["chatId"], state["id"], revision
    key = adoption._id(args.get("versionId"))
    desk = research.Desk(selected, secret, scope[0])
    file_evidence.FileCheck(desk.project, full=True)
    if args["action"] in ("workflow-recompute-publication","workflow-recompute-figure-apply"):
        return _figure(desk, scope, args, key)
    if args["action"].startswith("workflow-recompute-revision-"):
        import local_paper_revision
        return local_paper_revision.request(desk, scope, key, args)
    import local_paper_update
    return local_paper_update.request(desk, scope, key, args, _context)
