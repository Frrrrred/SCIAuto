"""Exercise an installed release through both recovery boundaries using local fixtures."""
import argparse
from http.client import RemoteDisconnected
import hashlib
import json
from pathlib import Path
import tempfile
import time
from uuid import uuid4

from check_instances import Stack, require


def verify(compose, environment):
    stack = Stack("sflow" + uuid4().hex[:12], compose, environment)
    settings = json.loads(stack.cmd("config", "--format", "json"))
    web = settings["services"]["sciauto-web"]
    web["command"] = ["python3", "-B", "/fixture.py", "--port", str(stack.port), "--no-browser", "--library", "/data/projects"]
    fixture = Path(__file__).resolve().parent / "tests" / "fixture_workbench.py"
    web["volumes"].append(dict(type="bind", source=fixture.as_posix(), target="/fixture.py", read_only=True))
    with tempfile.TemporaryDirectory() as tmp:
        stack.compose = Path(tmp) / "drill.json"
        stack.compose.write_text(json.dumps(settings), encoding="utf8")
        try:
            stack.up()
            return exercise(stack)
        finally:
            stack.cmd("down")


def exercise(stack):
    project = stack.rpc("create", {"name": "Release calibration"})["id"]
    chat = stack.rpc("new-chat", {"project": project})["id"]
    scope = dict(project=project, chat=chat)

    def lab(action, **fields):
        return stack.rpc("lab-resources", dict(project=project, op="r18-front",
                         args=dict(chat=chat, action=action, workflowId="calibration", **fields)))

    def fixture(*command):
        return stack.cmd("exec", "-T", "sciauto-web", *command)

    def arm(fault):
        fixture("touch", "/data/projects/.release-drill/arm-" + fault)

    def restarted(fault):
        stack.up()
        fixture("test", "-f", "/data/projects/.release-drill/observed-" + fault)

    models = stack.rpc("models", scope)
    choice = dict(version=models["version"], model=models["items"][0]["id"])
    options = dict(mode="research", effort="low")
    stack.rpc("choose", dict(**scope, **choice))
    stack.rpc("options", dict(**scope, **choice, options=options))
    for tool in ("sciauto_run_python", "sciauto_async_job"):
        stack.rpc("tool-policy", dict(**scope, tool=tool, mode="allow", revision=0))
    lab("set-watermarks", softWatermarkPct=50, hardWatermarkPct=60, autoHandoff=True, maxRelayDepth=1)
    folder = stack.rpc("members", dict(project=project, path=""))["folder"]
    stack.rpc("create-member", dict(project=project, folder=folder, name="input.json", kind="file", text="[3,4]"))
    code = ("import json,pathlib; p=pathlib.Path; a,b=json.loads(p('input.json').read_text()); "
            "p('metric.json').write_text(json.dumps({'value':(a*a-b*b)/(a*a+b*b)}))")
    nodes = [
        dict(id="measure", tool="sciauto_run_python", args=dict(code=code, use_docker=True),
             inputs=["input.json"], outputs=["metric.json"], writeScope=["metric.json"]),
        dict(id="checkjob", after=["measure"], tool="sciauto_async_job",
             args=dict(action="submit", kind="release_check_metric", job_args={})),
        dict(id="review", after=["checkjob"], requiresHumanApproval=True, tool="sciauto_read_file",
             args=dict(path="metric.json")),
    ]
    lab("workflow-create", executeNow=False, objective="Check the sign on synthetic inputs", nodes=nodes)
    arm("dag")
    try:
        lab("workflow-node", nodeOp="run")
    except (ConnectionError, RemoteDisconnected):
        pass
    restarted("dag")
    for _ in range(12):
        state = lab("workflow-node", nodeOp="run")["topology"]
        if state["status"] == "awaiting_human_gate":
            break
        time.sleep(.4)
    require(state["status"] == "awaiting_human_gate", "Missing review gate")
    job = lab("workflow-node", node="checkjob", nodeOp="inspect")["node"]
    executions = {a["externalJob"] for a in job["attempts"] if a.get("externalJob")}
    require(executions == {job["receipt"]["jobId"]}, "External operation identity changed")
    item = next(i for i in stack.rpc("members", dict(project=project, path=""))["items"] if i["name"] == "metric.json")
    raw = stack.rpc("host-download", dict(project=project, item=item.get("ref", item)), binary=True)
    digest = hashlib.sha256(raw).hexdigest()
    require(json.loads(raw)["value"] == -.28 and job["events"][-1]["result"]["sha256"] == digest, "Downloaded result mismatch")
    models = stack.rpc("models", scope)
    choice = dict(version=models["version"], model=models["items"][0]["id"])
    stack.rpc("choose", dict(**scope, **choice))
    arm("window")
    try:
        stack.rpc("send-turn", dict(**scope, **choice, prompt="Inspect the calibration and transfer the remaining review.",
                                    files=[], options=options, intent=uuid4().hex))
    except (ConnectionError, RemoteDisconnected):
        pass
    for _ in range(60):
        try:
            fixture("test", "-e", "/data/projects/.release-drill/observed-window")
            break
        except RuntimeError:
            time.sleep(.25)
    restarted("window")
    stack.rpc("open", dict(project=project))
    read = ("import sqlite3,json; from pathlib import Path; "
            "db=sqlite3.connect(next(Path('/data/projects').glob('*/.sciauto/project.sqlite3'))); "
            "print(json.dumps(db.execute('select r.chat,r.state,r.job,j.status from relay_outbox r "
            "left join jobs j on j.id=r.job').fetchall()))")
    for _ in range(60):
        relays = json.loads(fixture("python3", "-c", read))
        if len(relays) == 1 and relays[0][-1] == "done":
            break
        time.sleep(.2)
    require(len(relays) == 1 and relays[0][0] != chat and relays[0][-1] == "done", "First continuation did not complete once")
    runs = [json.loads(line) for line in fixture("cat","/data/projects/.release-drill/metric-executions.jsonl").splitlines()]
    require(runs == [{"sha256":digest}], "External verifier executed more than once or saw another file")
    return dict(project=project, chat=chat, review=state["status"], metric=json.loads(raw), sha256=digest,
                externalJob=job["receipt"]["jobId"], operation=job["receipt"]["operationId"], firstContinuation=relays[0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compose", type=Path)
    parser.add_argument("environment", type=Path)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    report = json.dumps(verify(args.compose.resolve(), args.environment.resolve()), indent=2)
    if args.receipt:
        args.receipt.write_text(report + "\n", encoding="utf8")
    print(report)
