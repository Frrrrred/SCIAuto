"""Read selected Jupyter widget traits and deliver UI updates over the kernel comm."""
import ast
import json
import time

VIEW_MIME = "application/vnd.jupyter.widget-view+json"
SUPPORTED = {
    "DropdownModel",
    "IntSliderModel",
    "FloatSliderModel",
    "CheckboxModel",
    "IntRangeSliderModel",
    "FloatRangeSliderModel",
    "SelectMultipleModel",
    "TextModel",
    "LabelModel",
}


def receive(channel, message_id, deadline):
    while time.monotonic() < deadline:
        message = channel(timeout=max(.1, deadline-time.monotonic()))
        if message["parent_header"].get("msg_id") == message_id:
            return message
    raise TimeoutError("Widget 内核回执超时")


def snapshot_expression(ids):
    # Query only named, displayed controls. The user namespace itself stays inside the kernel.
    supported_tuple = tuple(sorted(SUPPORTED))
    pairs = ("[(name,w) for name,w in tuple(get_ipython().user_ns.items()) "
             "if name.isidentifier() and not name.startswith('_') "
             "and isinstance(w,__import__('ipywidgets').Widget) and w.comm is not None "
             "and w._model_name in "+repr(supported_tuple)+" and w.model_id in "+repr(ids)+"]")
    return ("(lambda pairs: __import__('json').dumps(dict(names={w.model_id:n for n,w in pairs},"
            "models=__import__('ipywidgets.embed',fromlist=['dependency_state']).dependency_state("
            "[w for n,w in pairs],drop_defaults=False) if pairs else {})))("+pairs+")")


def control_view(key,name,model):
    state = model["state"]
    kind = model["model_name"]
    base = dict(id=key,name=name,type=kind,description=state.get("description",""),disabled=state.get("disabled",False))
    if kind in ("DropdownModel", "SelectMultipleModel"):
        return dict(base,value=state["index"],options=state["_options_labels"])
    if kind in ("IntSliderModel", "FloatSliderModel", "IntRangeSliderModel", "FloatRangeSliderModel"):
        return dict(base,value=state["value"],min=state["min"],max=state["max"],step=state["step"])
    return dict(base,value=state["value"])


def inspect_views(client, ids):
    if not ids or len(ids)>512:
        return {}
    mid=client.execute("",silent=True,store_history=False,user_expressions={"views":snapshot_expression(ids)})
    msg=receive(client.get_shell_msg,mid,time.monotonic()+12)
    reply=msg["content"]["user_expressions"]["views"]
    if reply["status"]!="ok":
        raise ValueError("Widget 内核状态读取失败")
    literal=reply["data"]["text/plain"]
    if len(literal.encode())>2*1024*1024:
        raise ValueError("Widget 保存状态超过 2 MiB")
    data=json.loads(ast.literal_eval(literal))
    names=data["names"]
    controls=[control_view(key,names[key],data["models"][key]) for key in ids if key in names]
    return dict(controls=controls,models=data["models"]) if controls else {}


class WidgetStateError(ValueError):
    pass


def live_control(widget,target):
    return next((c for c in widget.get("controls",[]) if c["id"]==target),None)


def sync_widget(client, command, capture):
    live=inspect_views(client,[command["target"]])
    if live_control(live,command["target"])!=command["expected"]:
        raise WidgetStateError("控件状态或变量绑定已改变，请重新运行单元")
    change={"method":"update","state":{command["trait"]:command["value"]},"buffer_paths":[]}
    msg=client.session.msg("comm_msg",content={"comm_id":command["target"],"data":change})
    client.shell_channel.send(msg)
    deadline=time.monotonic()+75
    while True:
        event=receive(client.get_iopub_msg,msg["header"]["msg_id"],deadline)
        if event["msg_type"]=="status" and event["content"]["execution_state"]=="idle":
            break
        capture.take(event)
    widget=inspect_views(client,command["ids"])
    if not live_control(widget,command["target"]):
        raise WidgetStateError("回调后控件绑定已改变，请重新运行单元")
    return widget
