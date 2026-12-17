"""DAG compatibility for offline copies. Never execute instructions or open their declared paths."""
import ast
from pathlib import PureWindowsPath
import re

from sciauto.json_codec import strict_loads
from . import dag_executor as dag, goal_plan, program_checkpoint, rule_files, workflow_evidence
from .experiment_comparison import public_path
from .project_recovery_checks import require

_BASE = {"id", "ledgerVersion", "actor", "chatId", "objective", "status", "spec", "done", "nodeStates",
         "pending", "events", "historicalSnapshots", "outputDigests", "nodeOutputs", "tasks", "approvedGates",
         "retryActions", "updatedAt", "creationDigest"}
_ARGS = {
    "sciauto_read_file": {"path", "page", "start_line", "end_line", "display_decimals"},
    "sciauto_write_file": {"path", "content"},
    "sciauto_run_python": {"code", "checkpoint_id", "checkpoint_inputs", "use_docker", "timeout_sec", "checkpoint_retries"},
}
_FIELDS = {"title", "after", "tool", "args", "inputs", "outputs", "writeScope", "requiresHumanApproval"}


def _paths(node):
    args, tool = node["args"], node["tool"]
    require(tool in _ARGS and not args.keys() - _ARGS[tool], "含不支持的工具或参数。")
    for paths in (node.get("inputs", []), node.get("outputs", []), node.get("writeScope", []),
                  args.get("checkpoint_inputs", [])):
        require(isinstance(paths,list) and all(map(public_path,paths)), "仅支持工程内的公开相对路径。")
    if tool != "sciauto_run_python":
        require(public_path(args["path"]), "仅支持工程内的公开相对路径。")
        return
    _script(node)


def _script(node):
    args = node["args"]
    program_checkpoint._name(args)
    require(args.get("use_docker") is False and args.get("checkpoint_retries", 0)==0 and node.get("outputs"),
            "仅支持声明输出、无重试的本地 Python。")
    # Conservative relocation screen, not a Python sandbox. Approval still applies on dispatch.
    for part in ast.walk(ast.parse(args["code"])):
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            _literal(part.value)
    workflow_evidence._check_python_reads(node, node.get("inputs", []))


def _literal(value):
    path = PureWindowsPath(value)
    require(not path.anchor and ".." not in path.parts and not value.startswith("~")
            and "://" not in value, "脚本含绝对、外部或上级路径，无法安全重定位。")


def _nodes(state):
    require(state["tasks"] and state["tasks"].keys()==state["retryActions"].keys(), "流程定义不完整。")
    for key, task in state["tasks"].items():
        require(not task.keys() - _FIELDS, "节点含不支持的字段。")
        action = state["retryActions"][key]
        node = dict(task, id=key)
        if "outputs" in action and "outputs" not in node:
            node["outputs"] = action["outputs"]
        require(goal_plan.same_task(action, dag._pending_step(key,node,node)) or goal_plan.same_task(action,node),
                "执行参数与定义不一致。")
        _paths(node)
        yield node


def _draft(state, nodes):
    require(not state.keys()-_BASE and re.fullmatch(r"wf_[0-9a-f]{32}",state["id"])
            and re.fullmatch(r"[0-9a-f]{64}",state["creationDigest"]), "仅支持新建未执行的实验副本。")
    require(state["done"]==state["events"]==[] and state["outputDigests"]==state["nodeOutputs"]=={},
            "草稿已有执行历史。")
    for node in nodes:
        if node["tool"] != "sciauto_read_file" or not node["after"]:
            require(node.get("requiresHumanApproval") is True, "草稿缺少人工审批门。")
    fresh = {}
    dag._merge_tasks(fresh, nodes)
    dag._rebuild_topological_pending(fresh)
    for field in ("tasks","pending","retryActions"):
        require(goal_plan.same_task(state[field],fresh[field]), "草稿待运行节点与声明不一致。")


def _completed(db, state):
    require(not state.keys()-_BASE-{"nodeReceipts","nodeEpochs"} and state["pending"]==[],
            "不支持未结清的工作流、历史执行授权或断点。")
    done = state["done"]
    require(set(done)==set(state["tasks"])==set(state["nodeReceipts"]) and len(set(done))==len(done),
            "节点未完成、重复或缺少回执。")
    seen = set()
    for key in done:
        require(set(state["tasks"][key]["after"]) <= seen, "节点顺序与依赖关系不符。")
        workflow_evidence._receipt_result(db, state, key)
        seen.add(key)


def workflow(db, root, rel, owner):
    status, raw = rule_files.read(root, rel, limit=32 << 20)
    require(status == "ok", "工作流检查点不可读取或过大。")
    state = strict_loads(raw)
    require(state["id"] == rel.split("/")[-1][:-5] and state["actor"] == owner, "工作流身份不匹配。")
    require(db.execute("SELECT 1 FROM chats WHERE id=? AND actor=?", (state["chatId"],owner)).fetchone(),
            "工作流会话不匹配。")
    require(state["ledgerVersion"]==1 and state["spec"]=={"workflow":"agent"}
            and state["approvedGates"]==state["nodeStates"]==state["historicalSnapshots"]=={},
            "工作流含未支持的版本、审批、历史或执行状态。")
    nodes = list(_nodes(state))
    if state["status"]=="ready":
        _draft(state,nodes)
        return set()
    require(state["status"]=="complete", "仅支持已完成流程或新建待审实验副本。")
    _completed(db, state)
    return {item["operationId"] for item in state["nodeReceipts"].values()}
