"""Read-only, same-chat links between completed workflows, native plots and saved attachments."""
import base64
from collections import defaultdict
import hashlib
import json
from os.path import normcase

from workbench import dag_executor as dag, file_evidence, rule_files, scoped_handles, turns, workflow_evidence
import local_adopted_evidence as adopted
import local_data_figures
import local_figure_archive
import local_manuscript_package as packages

FIGURE_BATCH = 100
MAX_VERSIONS = 512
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


def _adopted_links(db, check, chat, evidence, trace, confirmed):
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
        partial |= record is not None and results[version] == "unverified"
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


def _versions(db, figures):
    by_hash = defaultdict(list)
    remaining, limit = MAX_BYTES, MAX_VERSIONS
    for figure in figures:
        image = figure["id"]
        try:
            _, initial, versions = local_figure_archive.version_list(db, image, figure["version"], metadata_only=True)
        except ValueError:
            return by_hash, True
        for item in reversed(versions):
            if not limit:
                return by_hash, True
            limit -= 1
            version = item["version"]
            if version == initial:
                row = db.execute("""SELECT initial_svg FROM data_figures WHERE id=?
                    AND length(CAST(initial_svg AS BLOB))<=?""", (image, remaining)).fetchone()
            else:
                row = db.execute("""SELECT svg FROM plot_edits WHERE image=? AND version=?
                    AND length(CAST(svg AS BLOB))<=?""", (image, version, remaining)).fetchone()
            if not row:
                return by_hash, True
            svg = row[0].encode()
            remaining -= len(svg)
            by_hash[hashlib.sha256(svg).digest()].append(dict(id=image, version=version))
    return by_hash, False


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


def _manuscripts(db, chat, figures, *, only_kind=None):
    if not figures or not turns.exists(db, "manuscript_packages"):
        return [], False
    docs, partial, versions = [], False, None
    for kind, rev in db.execute("""SELECT kind,MAX(rev) FROM manuscripts
            WHERE chat=? AND kind IN ('typ','tex') GROUP BY kind""", (chat,)):
        if only_kind is not None and kind!=only_kind:
            continue
        try:
            hashes, bib = _attachment_hashes(db, chat, kind, rev)
        except (KeyError, ValueError, AttributeError, TypeError):
            partial = True
            continue
        if not hashes:
            continue
        if versions is None:
            versions, truncated = _versions(db, figures)
            partial |= truncated
        links = [dict(name=name, **match) for name, sha in hashes.items() for match in versions.get(sha, ())]
        if links:
            docs.append(dict(kind=kind, rev=rev, attachments=links[:MAX_VERSIONS], bibliography=bib))
            partial |= len(links) > MAX_VERSIONS
    return docs, partial


def associated_results(project, lease, jobs, chat, evidence, trace):
    import local_claim_links
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        jobs._chat(db, lease, chat)
        check = trace["fileCheck"]
        if check.project is not project or check.remaining is not None:
            raise ValueError("请在当前工程完整核对关联成果。")
        check._check_access()
        confirmed = set()
        links, partial = _adopted_links(db, check, chat, evidence, trace, confirmed)
        figures, omitted = _figures(db, chat, trace, links)
        docs, incomplete = _manuscripts(db, chat, figures)
        bindings, uncertain = local_claim_links.for_manuscripts(
            db, chat, evidence["workflowId"], evidence["workflowRevision"], docs, figures)
    legacy = any(row["inputs"] is None for row in trace["rows"])
    # Report the original differences separately. Only a fully reconciled adoption
    # can account for a step that no longer matches its first execution receipt.
    pending = [node for node in trace["changedNodes"] if node not in confirmed]
    names = {}
    def declared(paths):
        return sorted(names.setdefault(normcase(path), path) for path in paths)
    steps = [dict(node=r["id"], inputs=declared(r["inputs"] or {}), outputs=declared(r["outputs"]))
             for r in trace["rows"]]
    for figure in figures:
        figure["declaredPath"] = names[normcase(figure["path"])]
    return dict(workflowId=evidence["workflowId"], workflowRevision=evidence["workflowRevision"],
                checkedAt=evidence["checkedAt"], changes=trace["changes"], changedNodes=trace["changedNodes"],
                figures=figures, manuscripts=docs, partial=partial or omitted or incomplete or legacy or uncertain,
                pendingNodes=pending, steps=steps, bindings=bindings)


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
