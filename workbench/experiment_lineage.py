"""Project only checked execution edges. Never infer a graph from paths in an old record."""
from . import experiment_comparison


def _steps(incoming, direct):
    affected = set()
    for key, parents in incoming.items():
        state = "unchanged"
        if key in direct:
            state = "direct"
        elif any(edge["node"] in affected for edge in parents):
            state = "downstream"
        if state != "unchanged":
            affected.add(key)
        yield dict(node=key, state=state, parents=parents)


def project(record, current, trace):
    """The caller binds both snapshots to the same revision and the same operation receipts."""
    graph = dict(format="sciauto.experiment-lineage.v1", versionId=record["id"], links=None)
    if current["status"] not in ("verified", "changed"):
        nodes = record["snapshot"]["nodes"]
        steps = [dict(node=n["id"], state="unknown", parents=[]) for n in nodes]
        return dict(graph, status="unverified", steps=steps)
    direct = {change["node"] for change in current["changes"]}
    steps = list(_steps(trace["incoming"], direct))
    affected = {step["node"] for step in steps if step["state"] != "unchanged"}
    if affected != set(current["changedNodes"]) or bool(affected) != (current["status"] == "changed"):
        raise ValueError("执行回执与影响范围不一致。")
    return dict(graph, status=current["status"], steps=steps)


def _affected(incoming, direct):
    return [dict(node=s["node"], state=s["state"]) for s in _steps(incoming, direct)
            if s["state"] != "unchanged"]


def compare(left, right, before, after):
    """Propagate in each version separately, including nodes removed from the new version."""
    direct = set()
    result = experiment_comparison.compare(left, right, changed_nodes=direct)
    if before is None or after is None:
        impact = dict(status="unverified", before=[], after=[])
    else:
        direct.update(key for key in before.keys() & after.keys() if before[key] != after[key])
        if direct:
            result["duplicate"] = False
        impact = dict(status="compared", before=_affected(before, direct), after=_affected(after, direct))
    return dict(result, impact=impact)
