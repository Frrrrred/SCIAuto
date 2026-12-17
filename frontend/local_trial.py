"""Capabilities of the offline desktop preview. Never select this mode from an HTTP request."""
from functools import wraps
from pathlib import Path

from sciauto.contracts import DomainError


_DIRECT = frozenset({
    "storage-preflight", "projects", "ensure-project", "open", "create", "navigation", "archives",
    "conversation", "conversation-progress", "history", "new-chat", "personal-chat", "tool-events",
    "seen", "appearance", "set-appearance", "tray-status", "host-index", "host-file",
})

_GRAPH_FIELDS = {
    "workflows-list": {"action", "chat"},
    "workflow-topology": {"action", "chat", "workflowId", "workflowRevision", "verifyFiles"},
    "workflow-experiment-list": {"action", "chat", "offset"},
}


def restriction():
    return DomainError("trial_restricted",
                       "隔离试用仅供浏览和新建临时项目。执行脚本、连接外部服务或修改正式设置请使用正式工作台。",
                       http_status=403)


def _read_graph(op, args):
    if op != "r18-front" or not isinstance(args, dict):
        return False
    action = args.get("action")
    return isinstance(action, str) and action in _GRAPH_FIELDS and args.keys() <= _GRAPH_FIELDS[action]


def _limited(route, allowed):
    function, keys = route

    @wraps(function)
    def guarded(project, op, args):
        if not allowed(op, args):
            raise restriction()
        return function(project, op, args)

    return guarded, keys


def _offline_models(*_):
    return {"version": "trial", "items": [], "trialRestricted": True}


def preview_routes(routes):
    permitted = {path: route for path, route in routes.items() if path.removeprefix("/local/") in _DIRECT}
    for path in ("/local/models", "/local/draft-models"):
        permitted[path] = _offline_models, routes[path][1]
    permitted["/local/lab-resources"] = _limited(routes["/local/lab-resources"], _read_graph)
    permitted["/local/release-info"] = _limited(routes["/local/release-info"], lambda op, args: op=="snapshot" and not args)
    return permitted


def create_library(root, identity):
    from local_backend import Library
    from workbench.models import Manager, Preferences

    library = Library(root/"projects", [])
    library.manager = Manager(Preferences(root/"preferences"))
    library._trial_build = identity
    sample = library.create("SCIAuto 隔离试用")
    chat = library.new_chat(sample["id"])["id"]
    folder = Path(sample["workdir"])
    (folder/"sample.json").write_bytes(b"[0,1,2,3]")
    (folder/"notes.txt").write_text("仅用于查看流程图的合成示例。退出试用后不保留项目。", encoding="utf8")
    nodes = [
        dict(id="sample", title="读取合成样本", tool="sciauto_read_file", args={"path":"sample.json"}),
        dict(id="notes", title="核对示例说明", tool="sciauto_read_file", args={"path":"notes.txt"}, after=["sample"]),
    ]
    library.lab_resources(sample["id"], "r18-front",
                          dict(action="workflow-create", workflowId="example", chat=chat, nodes=nodes))
    return library
