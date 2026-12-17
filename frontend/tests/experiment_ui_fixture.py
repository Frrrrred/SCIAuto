"""Disposable local DAG records and a separately approved synthetic variant. No HTTP server."""
import base64
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

FRONTEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(FRONTEND), str(FRONTEND.parent)]

from local_backend import Library
from workbench import agent_tools, dag_executor as dag, runtime_paths
from workbench.tests.test_experiment_snapshot import seed_workflow


ACTIONS = {"workflows-list", "workflow-topology"} | {
    "workflow-experiment-" + op for op in ("list", "record", "check", "compare", "reuse", "fork",
                                          "candidates", "assess", "cite", "variant-preview", "variant-run", "variant-result")
}


def send(result):
    print(json.dumps(result, ensure_ascii=False, allow_nan=False), flush=True)


def attach_plot(library, pid, chat):
    item = next(r for r in library.members(pid, "")["items"] if r["name"] == "data.csv")
    meta = library.data_fields(pid, chat, item)
    plot = library.data_figure(pid, chat, item, meta["sha256"], "e"*32,
                               dict(x="x", y="y", xUnit="", yUnit="", method="ols"))
    image = library.vector_image(pid, plot["id"])
    files = {"plot.svg": base64.b64encode(image["svg"].encode()).decode()}
    content = dict(source='#image("plot.svg")', package=dict(folder="", entry="main.typ", files=files))
    library.save_draft(pid, chat, "typ", 0, content)


def serve(root):
    library = Library(root / "projects", [])
    created = library.create("实验版本联调")
    pid = created["id"]
    chat = library.new_chat(pid)["id"]
    with library.lane_reader(pid) as (project, lease, _):
        (project.path/"data.csv").write_bytes(b"x,y\n1,78\n2,80.6\n3,82\n")
        for workflow, seed in [("first", 7), ("second", 17)]:
            code = (f"import csv, json\nfrom pathlib import Path\nseed = {seed}\n"
                    "data = list(csv.DictReader(open('data.csv')))\n"
                    "accuracy = round(sum(float(r['y']) for r in data) / len(data), 1)\n"
                    "metric = dict(metric='accuracy', unit='%', value=accuracy, split='test', "
                    "datasetPath='data.csv', sample='fixed', independentUnit='subject', "
                    "uncertaintyRule='fixed cohort', baseline='reference')\n"
                    f"Path('{workflow}.json').write_text(json.dumps(metric), encoding='utf8')")
            state = seed_workflow(project, lease, workflow=workflow, chat=chat, seed=seed,
                                  source="data.csv", code=code, output=workflow + ".json")
            dag.save_workflow_state(project.path, state)
    attach_plot(library, pid, chat)
    send(dict(project=pid, chat=chat))
    for line in sys.stdin:
        payload = json.loads(line)
        args = payload["args"]
        if payload["project"] != pid or payload["op"] != "r18-front" or args["chat"] != chat:
            raise ValueError("unexpected desktop scope")
        if args["action"] not in ACTIONS:
            raise ValueError("unexpected test action")
        send(library.lab_resources(pid, payload["op"], args))


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        home = Path(directory).resolve()
        with (patch.dict(os.environ, SCIAUTO_BLIND_VAULT_DIR=str(home / "vault")),
              patch.object(runtime_paths, "execution_python", return_value=sys.executable),
              patch.object(agent_tools, "_host_has_real_scancel", return_value=False),
              patch("workbench.container_rpc.can_use_project_sandbox", return_value=False)):
            serve(home)
