"""Disposable local DAG records for test_experiment_live.mjs. No script execution or HTTP server."""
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
    "workflow-experiment-" + op for op in ("list", "record", "check", "compare", "reuse", "fork")
}


def send(result):
    print(json.dumps(result, ensure_ascii=False, allow_nan=False), flush=True)


def serve(root):
    library = Library(root / "projects", [])
    created = library.create("实验版本联调")
    pid = created["id"]
    chat = library.new_chat(pid)["id"]
    with library.lane_reader(pid) as (project, lease, _):
        for workflow, seed in [("first", 7), ("second", 17)]:
            state = seed_workflow(project, lease, workflow=workflow, chat=chat, seed=seed,
                                  output=workflow + ".json")
            dag.save_workflow_state(project.path, state)
    send(dict(project=pid, chat=chat))
    for line in sys.stdin:
        payload = json.loads(line)
        args = payload["args"]
        if payload["project"] != pid or payload["op"] != "r18-front" or args["chat"] != chat:
            raise ValueError("unexpected desktop scope")
        if args["action"] not in ACTIONS:
            raise ValueError("the fixture permits no execution")
        send(library.lab_resources(pid, payload["op"], args))


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        home = Path(directory).resolve()
        with (patch.dict(os.environ, SCIAUTO_BLIND_VAULT_DIR=str(home / "vault")),
              patch.object(runtime_paths, "execution_python", return_value=sys.executable),
              patch.object(agent_tools, "_host_has_real_scancel", return_value=False),
              patch("workbench.container_rpc.can_use_project_sandbox", return_value=False)):
            serve(home)
