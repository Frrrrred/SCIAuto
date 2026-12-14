"""Release scientific nodes against their own measured, versioned predecessor."""
import json
from hashlib import sha256
from . import dag_receipts, manuscript_io, metric_evidence


def raw(root, path):
    return manuscript_io.preview(root, path, "pilot-evidence")[2]


def freeze(root, nodes):
    gates = {}
    for step in nodes:
        if not isinstance(step,dict):
            raise ValueError("DAG 节点须为对象")
        if "pilotGate" not in step:
            continue
        gate = step["pilotGate"]
        if not isinstance(gate, dict):
            raise ValueError("先导判据格式无效")
        source = next((p for p in nodes if p["id"] == gate.get("node")), {})
        protocol, measurement = gate.get("protocol"), gate.get("measurement")
        if (not step.get("requiresHumanApproval") or source.get("id") not in step.get("after", [])
                or source.get("tool") not in metric_evidence.COMPUTE or protocol not in source.get("inputs", [])
                or measurement not in source.get("outputs", []) or protocol == measurement):
            raise ValueError("先导指标必须绑定前置计算节点的输入协议与实际输出")
        inputs = {name:raw(root, name) for name in source["inputs"]}
        spec = json.loads(inputs[protocol])
        if not isinstance(spec, dict) or spec.get("datasetPath") not in inputs:
            raise ValueError("先导协议的数据文件必须列入输入")
        gates[step["id"]] = dict(node=source["id"],protocol=protocol,measurement=measurement,
                                 versions={k:sha256(v).hexdigest() for k,v in inputs.items()})
    return gates


def assess(root, state, node):
    gate = state["pilotGates"][node]
    source = gate["node"]
    receipt = state.get("nodeReceipts", {}).get(source, {})
    if source not in state.get("done", ()) or not receipt.get("operationId"):
        return dict(status="missing_pilot",decision="stop")
    meta = state["tasks"].get(source,{})
    if (dag_receipts.digest(meta) != gate["producerSpec"] or source not in state["tasks"][node].get("after",())):
        return dict(status="producer_changed",decision="stop")
    try:
        from .dag_executor import _resolve_node_dataflow_args
        action=state["retryActions"][source]
        args=_resolve_node_dataflow_args(action["args"],state.get("nodeOutputs",{}))
        parents={p:state.get("nodeReceipts",{}).get(p,{}).get("operationId") for p in meta.get("after",[])}
        ver,_ = dag_receipts.input_version(root,dict(action,args=args),meta,parents)
        if receipt.get("inputSha") != ver:
            return dict(status="evidence_stale",decision="stop")
        inputs = {name:raw(root, name) for name in gate["versions"]}
        if {k:sha256(v).hexdigest() for k,v in inputs.items()} != gate["versions"]:
            return dict(status="evidence_stale",decision="stop")
        observed = raw(root, gate["measurement"])
        sha = sha256(observed).hexdigest()
        if state.get("outputDigests", {}).get(source, {}).get(gate["measurement"]) != sha:
            return dict(status="measurement_changed",decision="stop")
        spec, sample = json.loads(inputs[gate["protocol"]]), json.loads(observed)
        if not isinstance(sample, dict):
            raise ValueError("测量格式无效")
        result = metric_evidence.compare_metric(spec, sample, "pilot")
        version = dag_receipts.digest([gate, receipt["operationId"], sha, state["tasks"][node]])
        return dict(result, version=version, operationId=receipt["operationId"], inputVersions=gate["versions"],
                    measurementSha=sha, baseline=spec.get("baseline"),continueRule=spec.get("continueRule"))
    except (ValueError, OSError, TypeError, KeyError):
        return dict(status="missing_measurement",decision="stop")


def ready(root, state, node):
    result = assess(root,state,node)
    state.setdefault("pilotAssessments",{})[node] = result
    approval = state.get("approvedGates", {}).get(node) or {}
    return result.get("decision")=="continue" and approval.get("pilotVersion")==result.get("version")
