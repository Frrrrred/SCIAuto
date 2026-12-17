"""Freeze compact, receipt-bound measurements and compare without reopening live files."""
from collections import defaultdict
from decimal import Decimal, localcontext
from hashlib import sha256
from itertools import islice
import json
import math
import re

from . import file_evidence, goal_plan, member_io, metric_evidence, research_contracts, rule_files
from .services.turn_orchestrator import _SECRET_TOKEN_RE


PARAMETERS = frozenset(("seed", "random_seed", "random_state", "lr", "learning_rate", "epochs", "batch_size",
                        "steps", "iterations", "max_iter", "n_estimators", "threshold", "alpha", "beta", "gamma",
                        "momentum", "dropout", "weight_decay", "patience", "shuffle", "normalize"))
RUNTIME = frozenset(("transport", "language", "version", "packageRevision", "launcherStamp",
                     "launcherPathSha256", "timeoutSec", "environmentSha256"))
_SHA = re.compile("[a-f0-9]{64}")
_SECRET = re.compile(r"secret|password|passwd|private|credential|bearer|token(?!iz)|api[_-]?key|\bsk-", re.I)
_METRIC = re.compile(r"[\w][\w.%@+-]{0,47}")
_UNIT = re.compile(r"[\w.%‰°·^+-]{1,16}(?:/[\w.%‰°·^+-]{1,16})?")
_IDENTITY = (*metric_evidence.IDENTITY, "baseline")
_FIELDS = dict(metric="指标", unit="单位", split="数据划分", datasetPath="数据路径", sample="样本",
               independentUnit="独立单位", uncertaintyRule="不确定性规则", baseline="基线",
               baselineVersion="基线版本", datasetSha256="数据哈希")
_MAX_JSON = 64 * 1024
_MAX_METRICS = 32
_MAX_CHANGES = 200


def is_digest(value):
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def sensitive_name(value):
    """Workflow and node identifiers may be ordinary words such as 'tokenize'."""
    return _SECRET_TOKEN_RE.search(value) is not None


def public_node(value):
    key = goal_plan.identifier(value)
    if sensitive_name(key):
        raise ValueError("节点标识可能含凭据")
    return key


def _sensitive(value):
    return _SECRET.search(value) or sensitive_name(value)


def _label(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) and not _sensitive(value)


def public_path(path):
    return (isinstance(path, str) and len(path) <= 512 and path.isprintable() and not _sensitive(path)
            and not research_contracts._private_snapshot_member(path)
            and all(not part.startswith(".") and rule_files.valid_component(part) for part in path.split("/")))


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("重复字段")
    return obj


def _decimal(text):
    if len(text) > 64:
        raise ValueError("数值过长")
    value = Decimal(text)
    if not value.is_finite() or not -324 <= value.as_tuple().exponent <= 308 or not math.isfinite(float(value)):
        raise ValueError("数值超出范围")
    return value


def _bounded_int(text):
    if len(text) > 64:
        raise ValueError("整数过长")
    return int(text)


def _version(value):
    if type(value) is int:
        return value >= 0
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 256


def _bindings(obs, inputs):
    # Free text identifies the sampling design but should never appear in a comparison.
    keys = _IDENTITY
    if "baselineVersion" in obs:
        if not _version(obs["baselineVersion"]):
            raise ValueError("基线版本无效")
        keys += ("baselineVersion",)
    if not all(isinstance(obs.get(k), str) and obs[k].strip() and len(obs[k]) <= 512 for k in _IDENTITY):
        raise ValueError("指标定义不全")
    path = obs["datasetPath"]
    if not public_path(path) or not is_digest(inputs.get(path)):
        raise ValueError("缺少已冻结的数据输入")
    return {k:sha256(json.dumps(obs[k]).encode()).hexdigest() for k in keys} | {"datasetSha256":inputs[path]}


def _measurement(obs, inputs):
    value = obs.get("value")
    if type(value) not in (int, Decimal) or not _label(obs.get("metric"),_METRIC) or not _label(obs.get("unit"),_UNIT):
        raise ValueError("指标名称、单位或数值无效")
    return dict(metric=obs["metric"], unit=obs["unit"], value=str(value), bindings=_bindings(obs, inputs))


def _load(project, path, expected):
    if not public_path(path) or not is_digest(expected):
        raise ValueError("输出路径或摘要无效")
    with member_io.open_file(project.path, path, project.key) as stream:
        data = stream.read(_MAX_JSON + 1)
    if len(data) > _MAX_JSON or sha256(data).hexdigest() != expected:
        raise ValueError("输出过大或摘要不符")
    return parse_output(data)


def parse_output(data):
    if len(data) > _MAX_JSON:
        raise ValueError("指标文件超过读取上限")
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_int=_bounded_int,
                      parse_float=_decimal, parse_constant=_decimal)


def _outputs(nodes):
    for node in nodes:
        public_node(node["id"])
        if node["tool"] in metric_evidence.COMPUTE:
            for path, expected in sorted(node["outputs"].items()):
                if path.lower().endswith(".json"):
                    yield node, path, expected


def _record(project,node,path,expected):
    invalid = dict(issue="invalid",node=node["id"])
    try:
        obs = _load(project,path,expected)
        if not isinstance(obs,dict) or not ("value" in obs or "metric" in obs):
            return None
        if _label(obs.get("metric"),_METRIC):
            invalid["metric"] = obs["metric"]
        record = _measurement(obs,node["inputs"])
        return dict(record,node=node["id"],sourceSha256=expected)
    except (OSError, ValueError, ArithmeticError, RecursionError):
        return invalid


def collect_metrics(project, nodes):
    """Called only for checked receipts. Limit all reads, including non-measurement JSON."""
    access = file_evidence.FileCheck(project, full=True)
    records = []
    for i, (node, path, expected) in enumerate(_outputs(nodes)):
        if i >= _MAX_METRICS:
            records.append({"issue":"limit"})
            break
        record = _record(project,node,path,expected)
        if record:
            records.append(record)
    access.finish()
    return records


def _runtime(key, value):
    if key == "timeoutSec":
        return type(value) is int and 0 < value < 2**53
    if key == "version":
        return isinstance(value, str) and re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){2}", value)
    if key == "language":
        return value in ("python", "r", "shell", "command")
    if key == "transport":
        return value in ("host", "project_rpc", "staged_docker")
    return is_digest(value)


def is_parameter(value):
    if type(value) is float:
        return math.isfinite(value)
    return type(value) is bool or type(value) is int and abs(value) < 2**53


def _fields(node):
    tool = node["tool"]
    if isinstance(tool,str) and re.fullmatch("sciauto_[a-z0-9_]{1,64}",tool) and not _sensitive(tool):
        yield "tool",tool
    for key in ("argsSha256","codeSha256"):
        if is_digest(node.get(key)):
            yield key,node[key]
    yield from _files(node)
    yield from _settings(node)


def _files(node):
    for area in ("inputs","outputs"):
        for name, digest in node[area].items():
            if is_digest(digest) and public_path(name):
                yield f"{area}.{name}",digest


def _settings(node):
    for key,value in node.get("parameters",{}).items():
        if key in PARAMETERS and is_parameter(value):
            yield f"parameters.{key}",value
    for key,value in node.get("runtime",{}).items():
        if key in RUNTIME and _runtime(key,value):
            yield f"runtime.{key}",value


def _changes(left,right):
    for node in sorted(left.keys() | right.keys()):
        if node not in left or node not in right:
            yield dict(node=node, field="node", before=node if node in left else None,
                       after=node if node in right else None)
            continue
        yield from _node_changes(node,dict(_fields(left[node])),dict(_fields(right[node])))


def _node_changes(node,before,after):
    for field in sorted(before.keys() | after.keys()):
        a,b = before.get(field),after.get(field)
        if type(a) is not type(b) or a != b:
            yield dict(node=node,field=field,before=a,after=b)


def _bound(record,node):
    bindings = record["bindings"]
    return (is_digest(record["sourceSha256"]) and record["sourceSha256"] in node["outputs"].values()
            and bindings["datasetSha256"] in node["inputs"].values()
            and all(is_digest(bindings[k]) for k in (*_IDENTITY,"datasetSha256"))
            and is_digest(bindings.get("baselineVersion",bindings["baseline"])))


def _verified(record,nodes):
    try:
        if record.get("issue") or not _label(record["unit"],_UNIT) or not _bound(record,nodes[record["node"]]):
            return None
        return dict(record,value=str(_decimal(record["value"])))
    except (ValueError, KeyError, ArithmeticError, TypeError):
        return None


def _index(records,nodes):
    groups = defaultdict(list)
    for record in records:
        name = record.get("metric")
        key = record["node"], name if _label(name,_METRIC) else ""
        groups[key].append(_verified(record,nodes))
    return groups


def _reason(left,right):
    if not left or not right:
        return "仅一侧有该节点的有效指标"
    if len(left) != 1 or len(right) != 1:
        return "同一节点的同名指标来源不唯一"
    before, after = left[0]["bindings"],right[0]["bindings"]
    fields = [name for k,name in _FIELDS.items() if before.get(k) != after.get(k)]
    return "、".join(fields) + "不一致" if fields else ""


def _measurement_row(metric,left,right):
    a,b = (side[0]["value"] if len(side)==1 else None for side in (left,right))
    units = {record["unit"] for record in left + right}
    reason = _reason(left,right) if len(units)==1 else "单位不一致"
    # Inputs are bounded to 64 characters and powers [-324,308]. Avoid default decimal rounding.
    with localcontext() as context:
        context.prec = 704
        delta = None if reason else str(Decimal(b) - Decimal(a))
    return dict(metric=metric,unit=next(iter(units)) if len(units)==1 else "",before=a,after=b,delta=delta,reason=reason)


def _unverified(node,metric,reason):
    return dict(node=node,metric=metric or "指标未核实",unit="",before=None,after=None,delta=None,reason=reason)


def _metrics(first,last):
    keys = first.keys() | last.keys()
    named = {node for node,metric in keys if metric}
    for node,metric in sorted(keys):
        if not metric and node in named:
            continue
        left,right = first[node,metric],last[node,metric]
        # An unreadable observation could duplicate any metric of its own node.
        if (node,"") in keys or None in left or None in right:
            yield _unverified(node,metric,"该节点的指标来源不完整，请核对输出文件和回执")
        else:
            yield dict(_measurement_row(metric,left,right),node=node)


def _duplicate(left,right):
    return (bool(left["nodes"]) and bool(right["nodes"]) and left.get("reusable") is True and right.get("reusable") is True
            and is_digest(left.get("fingerprint")) and left["fingerprint"] == right.get("fingerprint"))


def compare(left,right, *, changed_nodes=None):
    """Left is the reference. A matching fingerprint is a candidate, never a reuse decision."""
    a,b = ({public_node(node["id"]):node for node in side["nodes"]} for side in (left,right))
    differences = _changes(a,b)
    changes = list(islice(differences,_MAX_CHANGES+1))
    if changed_nodes is not None:
        # Display truncation must never truncate propagation through the DAG.
        changed_nodes.update(row["node"] for row in changes)
        changed_nodes.update(row["node"] for row in differences)
    limited = any(r.get("issue")=="limit" for side in (left,right) for r in side.get("metrics",[]))
    if limited:
        metrics = [_unverified("","","指标文件数量超限")]
    else:
        metrics = list(_metrics(_index(left.get("metrics",[]),a),_index(right.get("metrics",[]),b)))
    return dict(duplicate=_duplicate(left,right),differences=changes[:_MAX_CHANGES],metrics=metrics,
                truncated=limited or len(changes)>_MAX_CHANGES)
