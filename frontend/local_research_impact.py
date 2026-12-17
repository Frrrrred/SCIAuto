"""Read-only, same-chat links between completed workflows, native plots and saved attachments."""
import base64
from collections import defaultdict
import hashlib
from itertools import chain, islice
import json
from os.path import normcase

from workbench import dag_executor as dag, file_evidence, rule_files, scoped_handles, turns, workflow_evidence
import local_adopted_evidence as adopted
import local_data_figures
import local_figure_archive
import local_manuscript_package as packages

FIGURE_BATCH = 100
MAX_VERSIONS = 512
MAX_MATCHES = 512
MAX_BYTES = 16 << 20
MAX_WORKFLOWS = 32
CHECKPOINT_BYTES = 32 << 20


def _origins(trace, links):
    identities = {}
    changed = set(trace["changedNodes"])
    dirty_inputs = {(item["node"], item["path"]) for item in trace["changes"] if item["role"] == "input"}
    for row in trace["rows"]:
        key = row["id"]
        for path, sha in (row["inputs"] or {}).items():
            dirty = (key, path) in dirty_inputs
            identities.setdefault((normcase(path), sha), dict(node=key, role="input", affected=dirty))
        for path, sha in row["outputs"].items():
            identity = normcase(path), sha
            # Matching bytes identify candidates, never prove which producer was used.
            prior = identities.get(identity, {})
            if not prior.get("affected"):
                identities[identity] = dict(node=key, role="output", affected=key in changed)
    for key, link in links.items():
        if not identities.get(key, {}).get("affected"):
            identities[key] = link
    return identities


def _adopted_links(db, check, chat, evidence, trace, confirmed, *, version_scoped=False):
    workflow = evidence["workflowId"]
    scope = chat, workflow, evidence["workflowRevision"]
    try:
        records = adopted.history(db, chat, check, workflow=workflow)
    except adopted.INVALID:
        return {}, True
    owners = {normcase(path):row["id"] for row in trace["rows"] for path in row["outputs"]}
    results, links, partial = {}, {}, False
    for (_, key), record in records.items():
        if key[0] not in owners:
            partial = True
            continue
        version = record and record["id"]
        if version not in results:
            results[version] = adopted.status(db, scope, record, trace, check, confirmed=confirmed)
        # A retired, different-revision or unreadable adoption is not a source for this version.
        if results[version] == "unverified":
            if version_scoped:
                partial = True
                continue
            partial |= record is not None
        links[key] = dict(node=owners[key[0]], role="output", affected=results[version] != "current")
    return links, partial


def _figure_rows(db, chat):
    # Keep the same authorized snapshot across batches, including the oldest figures.
    rows = db.execute(f"""SELECT f.id,f.recipe,f.source,v.version FROM data_figures f
        JOIN vector_images v ON v.id=f.id WHERE f.chat=? {local_data_figures.visible_condition(db)}
        ORDER BY f.rowid DESC""", (chat,))
    while page := rows.fetchmany(FIGURE_BATCH):
        yield from page


def _figures(db, chat, trace, links):
    if not turns.exists(db, "data_figures"):
        return [], False
    identities = _origins(trace, links)
    figures, partial = [], False
    for row in _figure_rows(db, chat):
        try:
            recipe = json.loads(row["recipe"])
            if recipe.get("layout"):
                partial = True
                continue
            path = recipe["path"]
            if recipe["sha256"] != row["source"]:
                partial = True
                continue
            link = identities.get((normcase(path), row["source"]))
            if link:
                figures.append(dict(id=row["id"], version=row["version"], path=path, **link))
        except (KeyError, ValueError, AttributeError, TypeError, RecursionError):
            partial = True
    return figures, partial


def _history(db, image, head, size):
    edits = db.execute("""SELECT version,length(CAST(svg AS BLOB)) FROM plot_edits
                          WHERE image=? ORDER BY rowid""", (image,))
    first = list(islice(edits, 1))
    _, initial = local_figure_archive.initial_record(
        db, image, head, [row[0] for row in first], metadata_only=True)
    version = initial
    yield image, version, size, True
    for version, size in chain(first, edits):
        if not version or version == initial:
            raise ValueError("图件编辑版本冲突")
        yield image, version, size, False
    if version != head:
        raise ValueError("图件编辑历史与当前版本不符")


def _history_rows(db, visible):
    rows = db.execute(f"""SELECT f.id,v.version,length(CAST(f.initial_svg AS BLOB))
                          {visible[0]} ORDER BY f.rowid DESC""", visible[1])
    for image, head, size in rows:
        yield from _history(db, image, head, size)


def _digest(db, image, version, size, initial):
    if initial:
        row = db.execute("SELECT CAST(initial_svg AS BLOB) FROM data_figures WHERE id=?", (image,))
    else:
        row = db.execute("SELECT CAST(svg AS BLOB) FROM plot_edits WHERE image=? AND version=?", (image, version))
    data, = row.fetchone()
    if len(data) != size:
        raise ValueError("图件核对期间版本已变化")
    return hashlib.sha256(data).digest()


def _versions(db, chat, wanted, progress):
    # Keep one authorized read transaction. Only hashes present in the latest
    # attachments need candidate lists, but every visible source can disprove uniqueness.
    visible = (f"""FROM data_figures f JOIN vector_images v ON v.id=f.id
                 WHERE f.chat=? {local_data_figures.visible_condition(db)}""", (chat,))
    total, = db.execute(f"""SELECT COALESCE(SUM(1+(SELECT COUNT(*) FROM plot_edits WHERE image=f.id)),0)
                            {visible[0]}""", visible[1]).fetchone()
    progress.update(checked=0, total=total, batches=0)
    matches = defaultdict(list)
    left = remaining = found = 0
    try:
        for image, version, size, initial in _history_rows(db, visible):
            if not 0 < size <= MAX_BYTES or not version:
                return {}, True
            if not left or remaining < size:
                left, remaining = MAX_VERSIONS, MAX_BYTES
                progress["batches"] += 1
            digest = _digest(db, image, version, size, initial)
            remaining -= size
            left -= 1
            if digest in wanted:
                if found >= MAX_MATCHES:
                    return {}, True
                matches[digest].append((image, version))
                found += 1
            progress["checked"] += 1
    except (ValueError, TypeError, AttributeError):
        return {}, True
    return matches, False


def _bib(db, name, source):
    if not turns.exists(db, "project_bibtex"):
        return dict(name=name, rev=None, latest=None)
    rev, latest = db.execute("""SELECT (SELECT MAX(rev) FROM project_bibtex WHERE source=?),
        MAX(rev) FROM project_bibtex""", (source,)).fetchone()
    return dict(name=name, rev=rev, latest=latest)


def _attachment_hashes(db, chat, kind, rev):
    size = db.execute("""SELECT length(CAST(data AS BLOB)) FROM manuscript_packages
        WHERE chat=? AND kind=? AND rev=?""", (chat, kind, rev)).fetchone()
    if not size:
        return {}, []
    if size[0] > MAX_BYTES:
        raise ValueError("附件超过关联核对上限")
    hashes, bib = {}, []
    for name, value in packages.lookup(db, chat, kind, rev)["files"].items():
        packages.path_parts(name)
        if name.lower().endswith(".svg"):
            hashes[name] = hashlib.sha256(base64.b64decode(value, validate=True)).digest()
        elif name.lower().endswith(".bib"):
            bib.append(_bib(db, name, value))
    return hashes, bib


def attachment_index(db, chat, progress, *, only_kind=None):
    docs, partial = [], False
    for kind, rev in db.execute("""SELECT kind,MAX(rev) FROM manuscripts
            WHERE chat=? AND kind IN ('typ','tex') GROUP BY kind ORDER BY kind""", (chat,)):
        if only_kind is not None and kind != only_kind:
            continue
        try:
            hashes, bib = _attachment_hashes(db, chat, kind, rev)
        except (KeyError, ValueError, AttributeError, TypeError, RecursionError):
            partial = True
            continue
        if hashes:
            docs.append((kind, rev, hashes, bib))
    if not docs:
        return [], {}, partial
    wanted = {sha for _, _, hashes, _ in docs for sha in hashes.values()}
    versions, incomplete = _versions(db, chat, wanted, progress)
    if incomplete:
        return [], {}, True
    return docs, versions, partial


def _manuscripts(db, chat, figures, progress=None, *, only_kind=None):
    if not figures or not turns.exists(db, "manuscript_packages"):
        return [], False
    targets = {figure["id"] for figure in figures}
    saved, versions, partial = attachment_index(db, chat, {} if progress is None else progress, only_kind=only_kind)
    docs = []
    for kind, rev, hashes, bib in saved:
        candidates = (dict(name=name, id=image, version=version, ambiguous=len(versions[sha])>1)
                      for name, sha in hashes.items() for image, version in versions.get(sha, ()) if image in targets)
        links = list(islice(candidates, MAX_MATCHES+1))
        if links:
            docs.append(dict(kind=kind, rev=rev, attachments=links[:MAX_MATCHES], bibliography=bib))
            partial |= len(links) > MAX_MATCHES
    return docs, partial


def _declared_steps(rows, figures):
    names = {}
    def declared(paths):
        return sorted(names.setdefault(normcase(path), path) for path in paths)
    steps = [dict(node=r["id"], inputs=declared(r["inputs"] or {}), outputs=declared(r["outputs"]))
             for r in rows]
    for figure in figures:
        figure["declaredPath"] = names[normcase(figure["path"])]
    return steps


def associated_results(project, lease, jobs, chat, evidence, trace, *, version_scoped=False):
    import local_claim_links
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        jobs._chat(db, lease, chat)
        check = trace["fileCheck"]
        if check.project is not project or check.remaining is not None:
            raise ValueError("请在当前工程完整核对关联成果。")
        check._check_access()
        confirmed = set()
        links, partial = _adopted_links(db, check, chat, evidence, trace, confirmed, version_scoped=version_scoped)
        figures, omitted = _figures(db, chat, trace, links)
        progress = {}
        docs, incomplete = _manuscripts(db, chat, figures, progress)
        bindings, uncertain = local_claim_links.for_manuscripts(
            db, chat, evidence["workflowId"], evidence["workflowRevision"], docs, figures)
    legacy = any(row["inputs"] is None for row in trace["rows"])
    # Report the original differences separately. Only a fully reconciled adoption
    # can account for a step that no longer matches its first execution receipt.
    pending = [node for node in trace["changedNodes"] if node not in confirmed]
    steps = _declared_steps(trace["rows"], figures)
    return dict(workflowId=evidence["workflowId"], workflowRevision=evidence["workflowRevision"],
                checkedAt=evidence["checkedAt"], changes=trace["changes"], changedNodes=trace["changedNodes"],
                figures=figures, manuscripts=docs, partial=partial or omitted or incomplete or legacy or uncertain,
                pendingNodes=pending, steps=steps, bindings=bindings, attachmentScan=progress)


def _checkpoint_names(project, full):
    """Use protected directory handles, never create a workflow directory on read."""
    try:
        with rule_files.directory(project.path, [".sciauto", "workflows"], project) as parent:
            names = []
            for name, _ in scoped_handles.entries(parent):
                if name.endswith(".json") and dag.WF_ID_RE.fullmatch(name[:-5]):
                    if not full and len(names) == MAX_WORKFLOWS:
                        raise file_evidence.Deferred
                    names.append(name)
    except FileNotFoundError:
        return []
    return names


def _checkpoints(project, full):
    remaining = file_evidence.AUTO_BYTES
    for name in _checkpoint_names(project, full):
        status, raw = rule_files.read(project.path, ".sciauto/workflows/" + name, project,
                                      limit=CHECKPOINT_BYTES if full else remaining)
        if status != "ok":
            raise file_evidence.Deferred
        remaining -= len(raw)
        state = json.loads(raw)
        if state["id"] != name[:-5]:
            raise ValueError("工作流编号与文件不一致")
        yield state


def _other_outputs(state):
    # These projections can preserve a warning, but cannot establish provenance by themselves.
    for receipt in state.get("nodeReceipts", {}).values():
        yield receipt.get("outputDigests", {})
    for event in state.get("events", ()):
        if event.get("kind") == "工具":
            yield event["detail"].get("result", {}).get("outputDigests", {})
    for history in state.get("historicalSnapshots", {}).values():
        for snap in history:
            yield snap["detail"].get("result", {}).get("outputDigests", {})


def _producers(state, path, sha):
    def matches(outputs):
        return any(normcase(rel) == normcase(path) and digest == sha for rel, digest in outputs.items())
    current = {key for key, outputs in state.get("outputDigests", {}).items() if matches(outputs)}
    if not current:
        if any(matches(outputs) for outputs in _other_outputs(state)):
            raise file_evidence.Deferred
    elif state.get("status") != "complete":
        raise file_evidence.Deferred
    return current


def _checked_producers(project, lease, chat, files, state, producers):
    dag.check_workflow_scope(project.path, state, lease, chat)
    result = workflow_evidence.inspect_files(project, state, files)
    status, raw = rule_files.read(project.path, ".sciauto/workflows/" + state["id"] + ".json",
                                  project, limit=CHECKPOINT_BYTES)
    if status != "ok" or json.loads(raw) != state:
        raise file_evidence.Deferred
    if not producers <= set(state["done"]):
        raise ValueError("输出缺少执行节点")
    return result


def _same_chat(project, files, chat):
    for state in _checkpoints(project, files.remaining is None):
        if state.get("chatId") == chat:
            yield state


def _upstream(db, project, lease, chat, path, sha, files):
    identity = (normcase(path), sha)
    adopted_rows = adopted.history(db, chat, files, identity=identity)
    matched = False
    for state in _same_chat(project, files, chat):
        producers = _producers(state, path, sha)
        key = state["id"], identity
        if not producers and key not in adopted_rows:
            continue
        trace = _checked_producers(project, lease, chat, files, state, producers)
        if producers.intersection(trace["changedNodes"]):
            return dict(status="changed", workflowId=state["id"])
        if key in adopted_rows:
            scope = chat, state["id"], dag.workflow_revision(state)
            status = adopted.status(db, scope, adopted_rows.pop(key), trace, files, state)
            if status != "current":
                return dict(status=status, workflowId=state["id"])
        matched = True
    if adopted_rows:
        raise file_evidence.Deferred
    return dict(status="current") if matched else None


def upstream(project, lease, chat, path, sha, files):
    """On viewing a plot, recheck original and adopted outputs with the exact file identity."""
    try:
        with project.transaction() as db:
            project.authorize(db, lease, "read")
            return _upstream(db, project, lease, chat, path, sha, files)
    except adopted.INVALID:
        return dict(status="unverified")
