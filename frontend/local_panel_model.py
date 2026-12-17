"""One model edit to the explicitly selected axis. No conversation history or data is sent."""
import json
from sciauto.messages import Round
from workbench import wire, panel_legend, panel_curve
from workbench.models import process_key
from workbench.project import Busy


def edit_instructions(target):
    if target in ("A-region","B-region"):
        return ('Reply only with a JSON object {"line":"..."} containing one Python region call. '
                'Use the selected panel "A" or "B" from annotation.target. For scale use '
                'region(panel, "scale", minimum, maximum, step) with numeric literals. For layout use '
                'region(panel, "layout", "left" or "right") to place the selected panel on the requested side, '
                'with its peer on the other side. Follow annotation.note. No Markdown.')
    if target in panel_curve.IDS:
        return ('Reply only with a JSON object {"line":"..."} containing the full replacement Python panel call. '
                'Use panel("A" or "B", "observed" or "residual", optional keyword line="solid" or "dashed", '
                'color="#rrggbb", marker="circle" or "square"). Keep the selected panel, series, and other styles. '
                'Modify only annotation.field in accordance with annotation.note. Defaults solid, #28668c, circle. No Markdown.')
    if target in panel_legend.IDS:
        return ('Reply only with a JSON object {"line":"..."} holding the full replacement Python call '
                'legend(panel, series, label, position), four positional string literals. Match the panel and series in annotation.target. '
                'Only change annotation.field as requested in annotation.note. Keep the remaining arguments exactly as in source. '
                'Allowed positions: upper-left, upper-right, lower-left, lower-right. No Markdown.')
    return ('Return exactly a JSON object {"line":"..."} containing one replacement Python axis call for the selected ID. '
                  'Signature: axis("A" or "B", "x" or "y", integer size 6..48, optional label="...", optional style="italic" or "normal"). '
                  'Modify only annotation.field (defaults to size) as requested in annotation.note. Keep the other arguments exactly as in the source. '
                  'Use keyword arguments for label and style. Return the full call, no Markdown.')


def propose(library, choice, program, annotation, guard):
    catalogue=library.manager.catalogue(library.endpoint)
    model=catalogue.match(*choice)
    content=json.dumps(dict(source=program,annotation=annotation),ensure_ascii=False)
    instructions=edit_instructions(annotation.get("target"))
    body={"model":model.id,"stream":True,"max_tokens":256 if "field" in annotation else 1024,"system":instructions,
          "messages":[{"role":"user","content":content}]}
    receipt=Round()
    receipt.usage={}
    def checked():
        library.live.check()
        guard()
    def send(write):
        library.live.check()
        guard(write)
    with library.manager.connect(catalogue.endpoint) as owner:
        if process_key(owner)!=catalogue.process:raise Busy("模型服务已变化")
        stop,blocks=wire.streaming(owner,body,model,send,receipt,lambda i,s:None,checked)
    return response(stop,blocks,model,receipt)


def side_answer(library,project,lease,jobs,chat,model_id,label,messages,system,*,memory_sources=(),mentioned_paths=()):
    from uuid import uuid4
    from workbench import memory_policy, request_scope
    from workbench.event_log import get_workspace_guard_lock
    cat=library.manager.catalogue(library.endpoint)
    model=next((m for m in cat.items if m.id==model_id and (label is None or m.display_name==label)),None)
    if model is None:
        raise ValueError("旁路模型不可用，请刷新已发布模型")
    def check(db):
        library.live.check()
        project.authorize(db,lease,"read")
        if chat:
            row=jobs._chat(db,lease,chat)
            if row["model"] and (row["model"],row["label"])!=(model.id,model.display_name):
                raise Busy("会话模型已改变")
    def guard():
        with project.transaction() as db:
            check(db)
    def send(write):
        if not memory_sources and not mentioned_paths:
            guard()
            return write()
        # Revalidate after obtaining the connection, before bytes leave the host.
        with get_workspace_guard_lock(project.path), project.transaction(write=True) as db:
            check(db)
            if memory_sources:
                memory_policy.context(db, lease, memory_sources)
            if mentioned_paths:
                from workbench import workspace_mentions
                workspace_mentions.check_paths(project.path, mentioned_paths)
            write()
    if memory_sources:
        with get_workspace_guard_lock(project.path), project.transaction() as db:
            check(db)
            text = memory_policy.context(db, lease, memory_sources)
        messages = [*messages[:-1], dict(messages[-1], content=messages[-1]["content"] + text)]
    key="btw-"+uuid4().hex
    body=dict(model=model.id,stream=True,max_tokens=2048,system=system,messages=messages)
    with library.manager.connect(cat.endpoint) as owner, request_scope.scope(project,lease,chat,key,model,child=key):
        if process_key(owner)!=cat.process: raise Busy("模型服务已改变")
        stop,blocks=wire.streaming(owner,body,model,send,Round(),lambda i,s:None,guard)
    guard()
    text="".join(b["text"] for b in blocks if b.get("type")=="text")
    if not text or stop not in ("end_turn","max_tokens"): raise ValueError("旁路模型未返回正文")
    return text+("\n[输出达到长度上限]" if stop=="max_tokens" else "")


def inline_transform_answer(library, project, lease, model, catalogue, messages, system):
    from uuid import uuid4
    from workbench import request_scope
    from workbench.models import is_paid_relay_model

    if model is None or is_paid_relay_model(model.id, getattr(model, "display_name", "")):
        raise ValueError("禁止调用付费第三方中转模型执行行内转换")

    def guard():
        library.live.check()
        if project is not None and lease is not None:
            project.check(lease, "read")

    def send(write):
        guard()
        write()

    key = "ctrli-" + uuid4().hex
    body = dict(model=model.id, stream=True, max_tokens=2048, system=system, messages=messages)
    if project is not None and lease is not None:
        with library.manager.connect(catalogue.endpoint) as owner, request_scope.scope(
            project, lease, "", key, model, child=key
        ):
            if process_key(owner) != catalogue.process:
                raise Busy("模型服务已变化")
            stop, blocks = wire.streaming(owner, body, model, send, Round(), lambda i, s: None, guard)
    else:
        with library.manager.connect(catalogue.endpoint) as owner:
            if process_key(owner) != catalogue.process:
                raise Busy("模型服务已变化")
            stop, blocks = wire.streaming(owner, body, model, send, Round(), lambda i, s: None, guard)
    guard()
    text = "".join(b["text"] for b in blocks if b.get("type") == "text")
    if not text or stop not in ("end_turn", "max_tokens"):
        raise ValueError("模型未返回有效局部转换文本")
    return text


def response(stop,blocks,model,receipt):
    if stop!="end_turn":raise ValueError("模型未提交完整的绘图代码")
    from workbench.goal_plan import response_object
    text="".join(b["text"] for b in blocks if b["type"]=="text")
    line=response_object(text).get("line")
    if not isinstance(line,str):raise ValueError("模型未返回所需的绘图语句")
    return line,{"model":model.id,"label":model.display_name,"usage":receipt.usage,"stop":stop}
