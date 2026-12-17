"""Reopen a synthetic comparison independently after the packaged window exits."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from zipfile import ZipFile

from .candidate_session import INPUT, PROJECT, program


def _require(ok, reason):
    if not ok:
        raise AssertionError("Variant: "+reason)


def _sha(data):
    return sha256(data).hexdigest()


def _token(value):
    return _sha(json.dumps(value, sort_keys=True, separators=(",",":"), ensure_ascii=False).encode())


def _conda(folder, reported):
    prefix = folder.parent if folder.name.casefold() in ("scripts","bin") else folder
    if not (prefix/"conda-meta").exists():
        return dict(condaStatus="absent",condaCount=0,condaSha256=None)
    # Only bind a reported Conda digest and count here. Do not inspect private package metadata.
    _require(reported.get("condaStatus")=="present", "unverified Conda environment")
    count,token = reported.get("condaCount"),reported.get("condaSha256")
    _require(type(count) is int and count>0, "Conda count")
    _require(type(token) is str and re.fullmatch("[0-9a-f]{64}",token), "Conda metadata")
    return dict(condaStatus="present",condaCount=count,condaSha256=token)


def _environment(reported):
    # The native runner always selects this interpreter and drops CUDA variables in profile().
    path = os.path.normcase(os.path.abspath(sys.executable))
    stat = os.stat(path)
    identity = (path,stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns)
    cuda = ("CUDA_VISIBLE_DEVICES","NVIDIA_VISIBLE_DEVICES","CUDA_DEVICE_ORDER","CUDA_PATH","CUDA_HOME")
    expected = dict(schemaVersion=1, launcherStamp=_sha(json.dumps(identity).encode()),
                    launcherPathSha256=_sha(os.fsencode(path)), executableSha256=_sha(Path(path).read_bytes()),
                    pythonVersion=sys.version.split()[0],platform=sys.platform,
                    cudaConfigSha256=_token(dict.fromkeys(cuda)),cudaVisibility="unset",
                    **_conda(Path(path).parent,reported))
    return dict(expected,environmentSha256=_token(expected))


def snapshot_fields(manifest, summary, original_size):
    isolation = dict(schemaVersion=1,inputBytes=len(INPUT),originalBytes=original_size,chunkBytes=1048576,
                     policy="declared-local-v1",digest="sha256")
    environment = _environment(manifest.get("environment",{}))
    for field,expected in (("isolation",isolation),("environment",environment)):
        _require(_token(manifest.get(field))==_token(summary.get(field))==_token(expected), "snapshot "+field)
    visible = {k:v for k,v in environment.items() if k!="schemaVersion"}
    return dict(visible,**{k:isolation[k] for k in ("inputBytes","originalBytes","chunkBytes")})


def _payload(raw, summary):
    result = summary.copy()
    _require(result.pop("archiveSha256", None)==_sha(raw), "archive checksum")
    with ZipFile(BytesIO(raw)) as archive:
        data = json.loads(archive.read("manifest.json"))
        names = data["files"]
        _require(len(archive.namelist())==len(names)+1 and set(archive.namelist())==set(names)|{"manifest.json"},
                 "unexpected or repeated member")
        files = {name:archive.read(name) for name in names}
    _require(data["format"]=="sciauto.experiment-variant.v1" and data["comparisonSha256"]==_token(result),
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


def check_bundle(raw, summary, identity, expected_script, before, after, *, inspect_snapshot=False):
    manifest,files = _payload(raw,summary)
    _require(all(manifest[key]==value for key,value in identity.items()), "source and draft identity")
    _require(files["before/variant_run.json"]==before and files["after/variant_run.json"]==after, "paired outputs")
    elapsed = _execution(manifest,expected_script)
    _require(summary["cost"]["variantMs"]==elapsed,"variant duration")
    _measurement(manifest,summary,before,after)
    output = dict(path="variant_run.json",beforeSha256=_sha(before),afterSha256=_sha(after))
    _require(summary["outputs"]==[output], "recorded output hashes")
    cost = "原实验 "+_duration(summary["cost"]["originalMs"])+" · 副本 "+_duration(elapsed)
    proof = dict(id=summary["id"],versionId=identity["versionId"],beforeSha256=_sha(before),costText=cost,
                 afterSha256=_sha(after),archiveSha256=_sha(raw))
    if inspect_snapshot:
        proof["snapshot"] = snapshot_fields(manifest,summary,len(before))
    return proof


def read_variant(root, phase, *, inspect_snapshot=False):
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
                        (folder/"variant_run.json").read_bytes(),(folder/"base_run.json").read_bytes(),
                        inspect_snapshot=inspect_snapshot)


def validate_variant(phase):
    proof = phase["reuseProof"]
    _require(proof["before"]==proof["after"] and proof["before"]["draft"]==phase["draft"], "original changed")
    ui = phase["ui"]
    result = phase["variantProof"]
    _require(result==ui["variant"] and re.fullmatch("[0-9a-f]{32}",result["id"]), "displayed result")
    _require(result["beforeSha256"]==phase["outputs"]["variant_run"] and result["versionId"]==phase["ids"][0],
             "source version or digest")
    _require(phase["status"]=="verified", "source no longer verified")
    shots = {"protection.png","preview.png","result.png","recent.png"}
    expected = ["variant-open","variant-preview","variant-run","variant-close","variant-reopen","variant-recent"]
    if "snapshot" in result:
        for stage,after in (("preview","variant-preview"),("result","variant-run"),("recent","variant-recent")):
            action = "snapshot-"+stage
            shots.add(action+".png")
            expected.insert(expected.index(after)+1, action)
    _require(set(phase["captures"])==shots,"screenshots")
    actions = [s for s in ui["steps"] if s.startswith(("variant-", "snapshot-", "approve-", "run-"))]
    _require(actions==expected,"unexpected approval, execution or reopen sequence")
