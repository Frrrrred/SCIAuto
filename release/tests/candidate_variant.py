"""Reopen a synthetic C5.3 comparison independently after the packaged window exits."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
import re
import sqlite3
from zipfile import ZipFile

from .candidate_session import INPUT, PROJECT, program


def _require(ok, reason):
    if not ok:
        raise AssertionError("Variant: "+reason)


def _sha(data):
    return sha256(data).hexdigest()


def _payload(raw, summary):
    result = summary.copy()
    _require(result.pop("archiveSha256", None)==_sha(raw), "archive checksum")
    encoded = json.dumps(result, sort_keys=True, separators=(",",":"), ensure_ascii=False).encode()
    with ZipFile(BytesIO(raw)) as archive:
        data = json.loads(archive.read("manifest.json"))
        names = data["files"]
        _require(len(archive.namelist())==len(names)+1 and set(archive.namelist())==set(names)|{"manifest.json"},
                 "unexpected or repeated member")
        files = {name:archive.read(name) for name in names}
    _require(data["format"]=="sciauto.experiment-variant.v1" and data["comparisonSha256"]==_sha(encoded),
             "unbound comparison")
    _require(data["id"]==result["id"] and json.loads(files["comparison.json"])==result, "comparison record")
    _require(names=={p:_sha(b) for p,b in files.items()}, "file checksums")
    return data,files


def _execution(manifest, expected):
    original = program("variant_run",2)["args"]
    steps = manifest["steps"]
    _require([n["id"] for n in steps]==["evaluate","verify"], "missing computation or verification")
    compute,verify = steps
    _require(compute["tool"]=="sciauto_run_python" and compute["codeSha256"]==_sha(original["code"].encode())
             and compute["checkpointId"]==original["checkpoint_id"], "wrong script or checkpoint")
    _require(verify["tool"]=="sciauto_read_file" and verify["inputs"]==compute["outputs"]==["variant_run.json"],
             "wrong output handoff")
    _require(compute["inputs"]==["cases.json"] and manifest["inputs"]=={"cases.json":_sha(INPUT)}, "input scope")
    runs = [r for r in manifest["executions"] if r["node"]=="evaluate"]
    _require(len(runs)==1 and runs[0]["transport"]=="host" and runs[0]["inputSha256"]==expected, "execution receipt")
    return runs[0].get("elapsedMs")


def _measurement(manifest, summary, before, after):
    expected = [dict(node="evaluate", name="threshold", before="3", after="2")]
    _require(manifest["changes"]==summary["changes"]==expected, "threshold")
    metric, = summary["metrics"]
    _require(metric["path"]=="variant_run.json","metric output")
    _require((metric["node"],metric["metric"],metric["unit"])==("evaluate","accuracy","%"), "metric")
    _require([float(metric[k]) for k in ("before","after","delta")]==[75,100,25], "comparison")
    _require(json.loads(before)["value"]==75 and json.loads(after)["value"]==100, "measured outputs")


def _duration(milliseconds):
    return "未记录" if milliseconds is None else f"{milliseconds} 毫秒"


def check_bundle(raw, summary, identity, expected_script, before, after):
    manifest,files = _payload(raw,summary)
    _require(all(manifest[key]==value for key,value in identity.items()), "source and draft identity")
    _require(files["before/variant_run.json"]==before and files["after/variant_run.json"]==after, "paired outputs")
    elapsed = _execution(manifest,expected_script)
    _require(summary["cost"]["variantMs"]==elapsed,"variant duration")
    _measurement(manifest,summary,before,after)
    output = dict(path="variant_run.json",beforeSha256=_sha(before),afterSha256=_sha(after))
    _require(summary["outputs"]==[output], "recorded output hashes")
    cost = "原实验 "+_duration(summary["cost"]["originalMs"])+" · 副本 "+_duration(elapsed)
    return dict(id=summary["id"],versionId=identity["versionId"],beforeSha256=_sha(before),costText=cost,
                afterSha256=_sha(after),archiveSha256=_sha(raw))


def read_variant(root, phase):
    folder = root/"projects"/PROJECT
    path = folder/".sciauto/project.sqlite3"
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT id,workflow,revision,version,summary,bundle FROM experiment_variants").fetchall()
    _require(len(rows)==1, "expected exactly one comparison")
    key,workflow,revision,version,text,raw = rows[0]
    summary = json.loads(text)
    _require(summary["id"]==key, "database identity")
    _require(summary["cost"]["originalMs"]==phase["reuseProof"]["before"]["historicalMs"], "original duration")
    _require(workflow==phase["draft"] and version==phase["ids"][0], "wrong source or draft")
    identity = dict(workflowId=workflow,workflowRevision=revision,versionId=version,sourceWorkflowId="variant_run",
                    sourceWorkflowRevision=phase["reuseProof"]["before"]["revisions"][version])
    # Threshold 2 has the same expected JSON as the independently run base control.
    return check_bundle(raw,summary,identity,phase["guardedScriptSha256"],
                        (folder/"variant_run.json").read_bytes(),(folder/"base_run.json").read_bytes())


def validate_variant(phase):
    proof = phase["reuseProof"]
    _require(proof["before"]==proof["after"] and proof["before"]["draft"]==phase["draft"], "original changed")
    ui = phase["ui"]
    result = phase["variantProof"]
    _require(result==ui["variant"] and re.fullmatch("[0-9a-f]{32}",result["id"]), "displayed result")
    _require(result["beforeSha256"]==phase["outputs"]["variant_run"] and result["versionId"]==phase["ids"][0],
             "source version or digest")
    _require(phase["status"]=="verified", "source no longer verified")
    _require(set(phase["captures"])=={"protection.png","preview.png","result.png","recent.png"}, "screenshots")
    actions = [s for s in ui["steps"] if s.startswith(("variant-", "approve-", "run-"))]
    _require(actions==["variant-open","variant-preview","variant-run","variant-close","variant-reopen","variant-recent"],
             "unexpected approval, execution or reopen sequence")
