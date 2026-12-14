"""Verify the original SCIAuto acceptance inputs without importing the historical runner."""
import argparse
import ast
import csv
import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from pathlib import Path

if __package__:
    from .report_privacy import public_value
else:
    from report_privacy import public_value


PLAN = Path("harness/multi-agent-collab-upgrade/revision-34")
POLICY = PLAN.parent / "protocols/policy-source.md"
DRIVER = Path("work/revision-21-p5-0001/legacy47-recovery-0001/run_checks.py")
PROJECT = Path("work/revision-21-p5-0001/cold-recovery-0001/original-records-0001/project")
INPUT84 = Path("work/revision-27-p3-0001/frontdoor-0001/input.txt")
ARCHIVE = "ClawsGO-CCSwitch-R34-complete-review.zip"
RUNNER_SHA = "f86025e4cc5a659d2702aad6f8da765c6055756d0b365702f872b5d68e03413a"
FIXTURE_SHA = "07afd54fbaf35d6933793e3c15f2625fbc26836135b7ece742f91132cc8e93d8"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def expect(condition, label):
    if not condition:
        raise ValueError("不一致："+label)


def original(root, archive, path):
    data=(root/path).read_bytes()
    expect(archive.read(path.as_posix())==data,str(path))
    return data.decode("utf-8-sig")


def numbered(rows,key,size):
    identifiers=[row[key] for row in rows]
    expect(len(set(identifiers))==len(identifiers)==size,key)
    return set(identifiers)


def verify_driver(root, suite, names):
    source=(root/DRIVER).read_bytes()
    expect(digest(source)==RUNNER_SHA,"原 47 运行器")
    expect(suite.read("bundle/evidence/tests/run_checks.py")==source,"原始归档运行器")
    cls=next(node for node in ast.parse(source).body if isinstance(node,ast.ClassDef) and node.name=="Tests")
    methods=[method for method in cls.body if isinstance(method,ast.FunctionDef) and method.name.startswith("test_")]
    entries={f"__main__.Tests.{m.name}":m.lineno for m in methods}
    expect(len(names)==len(entries)==47 and entries.keys()==set(names),"47 个确切用例")
    return entries


def read_requirements(root, review):
    rows=list(csv.DictReader(io.StringIO(original(root,review,PLAN/"requirement-map.csv"))))
    numbered(rows,"id",134)
    policy=set(re.findall(r"^\|\s*([GHE]\d{2})\s*\|", (root/POLICY).read_text("utf-8-sig"),re.M))
    expect(len(policy)==70 and policy=={x["id"] for x in rows if x["group"]=="policy"},"政策 ID")
    return {"source":(PLAN/"requirement-map.csv").as_posix(),"groups":dict(Counter(r["group"] for r in rows)),
            "policySource":POLICY.as_posix(),"policySha256":digest((root/POLICY).read_bytes()),
            "rows":[{"id":x["id"],"group":x["group"],"definition":x["definition"]} for x in rows]}


def read_resources(root, review):
    rows=list(csv.DictReader(io.StringIO(original(root,review,PLAN/"resource33-map.csv"))))
    numbered(rows,"member",33)
    with zipfile.ZipFile(root/"inputs/baseline-controller.zip") as bundle:
        for row in rows:
            name=row["member"]
            expected=row["original_sha256"]
            candidate=next(n for n in bundle.namelist() if n==name or n.endswith("/"+name))
            expect(digest(bundle.read(candidate))==expected,name)
            expect(digest((root/"r3-p1-inputs-0001/skills/sciautoharness"/name).read_bytes())==expected,name)
    return [{"member":x["member"],"sha256":x["original_sha256"]} for x in rows]


def data_project(root):
    directory=root/PROJECT
    contract=json.loads((directory/"harness/data-quality-plan/contract.json").read_bytes())
    inputs=json.loads((directory/"artifacts/data-quality-v1/source-manifest.json").read_bytes())["inputs"]
    for item in inputs:
        data=(directory/item["path"]).read_bytes()
        expect(len(data)==item["byte_size"] and digest(data)==item["sha256"],item["path"])
    outputs=[{**item,"presentInHistoricalProject":(directory/item["path"]).is_file()} for item in contract["deliverables"]]
    expect(len(inputs)==3 and len(contract["tasks"])==4 and len(outputs)==17,"原数据工程")
    return {"root":PROJECT.as_posix(),"inputs":[{k:x[k] for k in ("path","sha256","byte_size")} for x in inputs],
            "stages":[x["id"] for x in contract["tasks"]],"outputs":outputs}


def audit(root):
    with zipfile.ZipFile(root/ARCHIVE) as review,zipfile.ZipFile(root/"inputs/revision-4/repair6-evidence.zip") as suite:
        names=original(root,review,PLAN/"legacy47.txt").splitlines()
        entries=verify_driver(root,suite,[n for n in names if n])
        requirements=read_requirements(root,review)
        resources=read_resources(root,review)
    sample=(root/INPUT84).read_bytes()
    expect(len(sample)==84 and digest(sample)==FIXTURE_SHA,"原 84 字节输入")
    return {"basis":"local original bytes and static identifiers","sourceRoot":str(root),
            "archive":ARCHIVE,"archiveSha256":digest((root/ARCHIVE).read_bytes()),"originalTestsRunAgainstSCIAuto":0,
            "driver":{"path":DRIVER.as_posix(),"sha256":RUNNER_SHA,"cases":entries},"requirements":requirements,
            "resources":resources,"fixture":{"path":INPUT84.as_posix(),"size":len(sample),"sha256":digest(sample)},
            "dataProject":data_project(root)}


def write_report(output, result):
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(public_value(result),ensure_ascii=False,indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    result=audit(args.source.resolve(strict=True))
    write_report(args.output,result)
