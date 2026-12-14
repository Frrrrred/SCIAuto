"""Handle-bound project goal inputs and idempotent immutable output files."""
import csv
import io
import os

import local_members
from workbench import goal_artifacts as artifacts, goal_compute
from workbench.project import Busy


def read_fd(fd, directory, stat):
    if directory:
        raise ValueError("请选择工程 CSV 文件")
    return local_members.read_text(fd, stat).decode("utf-8-sig")


def binding(project, lease, secret, item):
    with local_members.checked_member(project, lease, secret, item) as (fd, directory, stat):
        key, _, _ = local_members.member_info(fd, project)
        data = read_fd(fd, directory, stat)
    selected = local_members.consume(project,lease,secret,item,False)
    if selected != data:
        raise Busy("选择的文件已变化")
    return {"path":item["path"], "key":key, "sha":artifacts.digest(data)}, data


def reread(project, ref):
    with local_members.scoped(project, ref["path"]) as (fd, key, directory, stat):
        data = read_fd(fd, directory, stat)
    if key != ref["key"] or artifacts.digest(data) != ref["sha"]:
        raise Busy("目标输入文件已改变，请重新核对")
    return data


def classify(ref, data):
    if ref["path"].lower().endswith(".svg"):
        return "chart", dict(ref, kind="chart"), None
    names = tuple(csv.DictReader(io.StringIO(data)).fieldnames or ())
    if names == artifacts.FIELDS:
        artifacts.table_rows(data)
        return "table", ref, None
    if len(names) != 2:
        raise ValueError("请选择两列 CSV，依次为分组、数值")
    return "source", ref, {"group":names[0], "value":names[1]}


def selections(project, lease, secret, files):
    if not isinstance(files, list) or len(files) > 3:
        raise ValueError("请选择分组数据 CSV，可另选统计表和均值 SVG 各一份")
    selected = {}
    for item in files:
        kind, ref, spec = classify(*binding(project, lease, secret, item))
        if kind in selected:
            raise ValueError("同一用途只能选择一份工程文件")
        selected[kind] = (ref, spec)
    if "source" not in selected:
        raise ValueError("缺少分组观测数据 CSV")
    project.check(lease, "write")
    return [selected[k][0] for k in ("source","table","chart") if k in selected], selected["source"][1]


def read_bytes(project, name, limit):
    with local_members.scoped(project, name) as (fd, _, directory, stat):
        if directory or stat.st_size > limit:
            raise Busy("目标产物类型或大小异常")
        return os.read(fd, stat.st_size+1)


def read_output(project,name,limit=256*1024):
    return read_bytes(project,name,limit).decode("utf-8")


def publish_bytes(project, name, payload):
    from workbench import exclusive_files, file_handles
    from workbench.event_log import get_workspace_guard_lock
    if local_members.parts(name) != [name]:
        raise ValueError("产物必须是工程根目录中的文件")
    with get_workspace_guard_lock(project.path), local_members.scoped(project, "", writable_directory=True) as (root, _, _, _):
        with exclusive_files.staging(root) as (fd, commit):
            file_handles.write_bytes(fd, payload)
            os.fsync(fd)
            try:
                commit(name)
            except FileExistsError:
                if read_bytes(project,name,len(payload))!=payload:
                    raise Busy("产物路径已占用且内容不同")


def publish(project,name,content):
    publish_bytes(project,name,content.encode("utf-8"))
    return {"path":name, "sha":artifacts.digest(content)}


def selected_artifacts(state):
    # Original two-input checkpoints stored an untagged statistics table in slot 1.
    return {ref.get("kind","table"):ref for ref in state["inputs"][1:]}


def artifact(project, state, kind):
    saved = state["outputs"].get(kind)
    if saved:
        result = read_output(project, saved["path"])
        if artifacts.digest(result) != saved["sha"]:
            raise Busy("目标产物内容已改变")
        return result
    ref = selected_artifacts(state).get(kind)
    return reread(project, ref) if ref else ""


def confirmed(project, state):
    check = execute(project, state, "verify")
    if not check["passed"]:
        raise ValueError("产物重新核对失败")
    for kind, ref in selected_artifacts(state).items():
        state["outputs"].setdefault(kind, {"path":ref["path"], "sha":ref["sha"]})
    return check


def current_table(project,state,step):
    if step.get("source") == "selected":
        ref = selected_artifacts(state).get("table")
        if not ref:
            raise ValueError("独立绘图需要选中的统计表")
        return reread(project,ref)
    return artifact(project,state,"table")


def computation(project,state,step):
    tool = step["tool"]
    job = {"tool":tool, "spec":state["spec"], "source":reread(project,state["inputs"][0])}
    if tool in ("verify","chart"):
        job["table"] = current_table(project,state,step)
    if tool == "verify":
        job["chart"] = artifact(project,state,"chart")
    return job


def recover_output(project, name, content):
    try:
        existing = read_output(project, name)
    except FileNotFoundError:
        return publish(project, name, content)
    if existing != content:
        raise Busy("产物路径已占用且内容不同")
    return {"path": name, "sha": artifacts.digest(content)}


def publish_result(project, state, tool, result, *, prepared=False):
    if tool not in ("table","chart"):
        return result
    suffix = ".csv" if tool == "table" else ".svg"
    name = "goal-" + state["id"] + "-" + artifacts.digest(result)[:12] + suffix
    writer = recover_output if prepared else publish
    saved = writer(project, name, result)
    state["outputs"][tool] = saved
    return saved


def execute(project, state, tool):
    return publish_result(project,state,tool,goal_compute.calculate(computation(project,state,{"tool":tool})))
