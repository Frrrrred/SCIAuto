"""Reconstruct only manually reviewed numerical links for the latest saved document."""
import base64
import json
from types import SimpleNamespace

import local_adopted_evidence as adopted
import local_manuscript_package as packages
import local_paper_claims as claims
import local_result_versions as versions
import local_workflow_recompute as comparisons
from workbench import dag_receipts, turns, workflow_recompute

ARCHIVE_LIMIT = 64 << 20
MAX_SNAPSHOT = 16 << 20
MAX_PROOF = 2 << 20
MAX_RESPONSE = 512 << 10  # per saved draft, at most one Typst and one LaTeX draft


def _roots(manifest):
    """Walk declared data dependencies, excluding other branches in the same run."""
    steps = manifest["steps"]
    inputs = manifest["inputs"]
    required, _ = workflow_recompute._dependencies(steps)
    if required != set(inputs):
        raise ValueError
    roots = {path:{path:digest} for path,digest in inputs.items()}
    for node in steps:
        origins = {}
        for path in node["inputs"]:
            origins.update(roots[path])
        for path in node["outputs"]:
            roots[path] = origins
    return roots


def _adoption(db, scope, doc):
    # Do not fetch large blobs until the exact scope and length limits have been checked.
    rows = db.execute("""SELECT p.adoption, length(p.pdf), length(CAST(p.evidence AS BLOB)),
        length(CAST(v.summary AS BLOB)) FROM workflow_reviewed_papers p
        JOIN workflow_versions v ON v.id=p.adoption WHERE v.chat=? AND v.workflow=? AND v.revision=?
        AND p.kind=? AND p.rev=? LIMIT 2""", (*scope, doc["kind"], doc["rev"])).fetchall()
    if not rows:
        return None
    (key, size, proof_size, record_size), = rows
    if size > 24 << 20 or max(proof_size,record_size) > MAX_PROOF:
        raise ValueError
    record = versions.read_version(db,scope,key)
    if record["status"]!="done" or record["intent"]!="adopt":
        raise ValueError
    return record


def _review(db, scope, doc):
    record = _adoption(db,scope,doc)
    if not record:
        return None
    key, kind, rev = record["id"], doc["kind"], doc["rev"]
    checksum, raw, stamp = db.execute("""SELECT sha,evidence,stamp FROM workflow_reviewed_papers
        WHERE adoption=? AND kind=? AND rev=?""",(key,kind,rev)).fetchone()
    proof = versions._paper_proof(key,kind,rev,checksum,raw,stamp,record["sourceId"])
    if not proof["bindings"] and not (proof["claims"]["count"] or proof["claims"]["partial"]):
        return None
    if proof["claimsChecked"] is not True or proof["baseRevision"]!=rev-1:
        raise ValueError
    pdf, = db.execute("SELECT pdf FROM workflow_reviewed_papers WHERE adoption=? AND kind=? AND rev=?",
                      (key,kind,rev)).fetchone()
    if versions.sha(pdf)!=checksum:
        raise ValueError
    return record,proof,pdf


def _snapshot(db, chat, doc, proof, *, latest=True):
    kind, rev = doc["kind"], doc["rev"]
    row = db.execute("""SELECT source FROM manuscripts WHERE chat=? AND kind=? AND rev=?
        AND (?=0 OR rev=(SELECT MAX(rev) FROM manuscripts WHERE chat=? AND kind=?))
        AND length(CAST(source AS BLOB))<=?""",(chat,kind,rev,latest,chat,kind,MAX_SNAPSHOT)).fetchone()
    size, = db.execute("SELECT length(CAST(data AS BLOB)) FROM manuscript_packages WHERE chat=? AND kind=? AND rev=?",
                       (chat,kind,rev)).fetchone()
    if not row or size > MAX_SNAPSHOT:
        raise ValueError
    package = packages.lookup(db,chat,kind,rev)
    if dag_receipts.digest([kind,row[0],package])!=proof["snapshotSha256"]:
        raise ValueError
    return row[0],package


def _chart(db, scope, proof, update, doc, figures):
    image, version = update["figureId"],update["version"]
    links = [(a["id"],a["version"],a.get("ambiguous", False))
             for a in doc["attachments"] if a["name"]==update["target"]]
    if links!=[(image,version,False)] or (image,update["dataPath"]) not in figures:
        raise ValueError
    item = db.execute("""SELECT l.parent,l.image,l.version,l.sha,f.source FROM workflow_chart_versions l
        JOIN data_figures f ON l.image=f.id WHERE l.adoption=? AND l.original=? AND f.chat=?""",
        (proof["versionId"],update["originalId"],scope[0])).fetchone()
    if not item or tuple(item)!=(update["originalVersion"],image,version,update["newSha256"],update["dataSha256"]):
        raise ValueError


def _charts(db, scope, doc, figures, package, proof, result):
    archive = {chart["id"]:chart for chart in result["comparison"]["figures"]}
    selected = {}
    if len(proof["updates"])>64:
        raise ValueError
    for u in proof["updates"]:
        _chart(db,scope,proof,u,doc,figures)
        chart = archive[u["originalId"]]
        if (chart["version"],chart["path"])!=(u["originalVersion"],u["dataPath"]):
            raise ValueError
        if versions.sha(base64.b64decode(package["files"][u["target"]],validate=True))!=u["newSha256"]:
            raise ValueError
        if versions.sha(base64.b64decode(chart["newSvg"],validate=True))!=u["newSha256"]:
            raise ValueError
        selected[chart["id"]] = chart
    return selected.values()


def _selected(report,proof):
    # Reconstruct candidate positions, then use the save path's one-source-per-position check.
    updates = proof["updates"]
    if report!=proof["claims"] or len(proof["bindings"])>claims.MAX_HITS:
        raise ValueError
    index = {dag_receipts.digest(claims.bind(report,updates,[i])[0]):i for i in range(len(report["hits"]))}
    return claims.bind(report,updates,[index[dag_receipts.digest(hit)] for hit in proof["bindings"]])


def _origin(db, scope, doc, proof, current):
    if "revisionEdit" not in proof:
        return proof,current
    rev = proof["revisionEdit"]["origin"]
    if type(rev) is not int or not 0<rev<doc["rev"]:
        raise ValueError
    old = dict(kind=doc["kind"],rev=rev)
    _, root, _ = _review(db,scope,old)
    keys = ("versionId","archiveSha256","resultId","claims","updates")
    if "revisionEdit" in root or any(root[k]!=proof[k] for k in keys):
        raise ValueError
    return root,_snapshot(db,scope[0],old,root,latest=False)


def _verified_material(db, scope, doc, figures, proof, result):
    import local_claim_edits as edits
    current = _snapshot(db, scope[0], doc, proof)
    charts = _charts(db, scope, doc, figures, current[1], proof, result)
    root,(source,package) = _origin(db, scope, doc, proof, current)
    report = claims.review(doc["kind"],source,package,charts)
    original = source,package,_selected(report,root)
    selected = proof.get("revisionEdit",{}).get("selected",[])
    if edits.rebuild(doc["kind"],original,selected) != (*current,proof["bindings"]):
        raise ValueError("修订内容与原始审阅记录不符")
    return current,original


def _sources(record, proof, check, cache, db, scope):
    key = proof["resultId"]
    if key not in cache:
        cache[key] = adopted._archive(db,check,scope,key)
    result,manifest = cache[key]
    if result["archiveSha256"]!=proof["archiveSha256"]:
        raise ValueError
    comparisons._source_steps(manifest,result["nodes"])
    hashes = adopted.verify_outputs(record,result,manifest)
    roots = _roots(manifest)
    return result, hashes, roots


def _rows(doc, record, proof, hashes, roots):
    rows, remaining = [], MAX_RESPONSE
    for hit in proof["bindings"]:
        path = hit["path"]
        if hashes[path]!=hit["dataSha256"]:
            raise ValueError
        row = dict(kind=doc["kind"],rev=doc["rev"],figureId=hit["adoptedId"],
                   versionId=record["id"],resultId=proof["resultId"],inputs=roots[path],
                   **{k:hit[k] for k in ("file","line","column","metric","literal","after","path","dataSha256")})
        if hit.get("corrected"):
            row.update(corrected=True, original=hit["original"])
        remaining -= len(json.dumps(row)) + 2
        if remaining < 0:
            raise ValueError
        rows.append(row)
    return rows


def resolve(db, scope, doc, figures, check, cache, review):
    record,proof,pdf = review
    result, hashes, roots = _sources(record,proof,check,cache,db,scope)
    current,original = _verified_material(db,scope,doc,figures,proof,result)
    rows = _rows(doc,record,proof,hashes,roots)
    return SimpleNamespace(current=current, original=original, rows=rows, proof=proof, pdf=pdf)


def _coverage(material):
    # Multiple charts can propose the same original position. Only count it once,
    # even when a preceding correction has shifted the current column.
    report = material.proof["claims"]
    def locations(rows):
        return {(r["file"],r["line"],r["column"]) for r in rows}
    unresolved = locations(report["hits"]) - locations(material.original[2])
    return dict(unlinked=len(unresolved),partial=report["partial"] or report["truncated"])


def for_manuscripts(db, chat, workflow, revision, manuscripts, figures):
    if not manuscripts or not turns.exists(db,"workflow_reviewed_papers"):
        return [],False
    check = SimpleNamespace(remaining=ARCHIVE_LIMIT)
    scope = chat,workflow,revision
    visible = {(f["id"],f["path"]) for f in figures if f["role"]=="output"}
    bindings,partial,cache = [],len(manuscripts)>2,{}
    for doc in manuscripts[:2]:
        try:
            review = _review(db,scope,doc)
            if review:
                material = resolve(db,scope,doc,visible,check,cache,review)
                doc["numericReview"] = _coverage(material)
                bindings.extend(material.rows)
        except adopted.INVALID:
            partial = True
    return bindings,partial
