"""Host observations for native Harness phase runs. No project-supplied code is executed."""
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from .event_log import get_workspace_guard_lock

def locked(fn):
    from functools import wraps
    @wraps(fn)
    def call(root,*args,**kwargs):
        if root is None:return fn(root,*args,**kwargs)
        with get_workspace_guard_lock(root):
            return fn(root,*args,**kwargs)
    return call


def data_path(root,rel):
    root=Path(root).resolve()
    file=(root/rel).resolve()
    if not file.is_relative_to(root) or file==root or any(
        p.casefold().rstrip(" .") in {"harness",".sciauto",".git",".venv",".vscode",".idea"} or ":" in p
        for p in file.relative_to(root).parts):
        raise ValueError("声明文件须处于工程数据目录："+rel)
    return file


def hashes(root,paths):
    result={}
    permitted=False
    for rel in paths:
        file=data_path(root,rel)
        if file.is_file():
            if not permitted:
                from .tool_capabilities import check
                check("sciauto_harness_manage",root)
                permitted=True
            with file.open("rb") as stream:result[rel]=hashlib.file_digest(stream,"sha256").hexdigest()
        else:result[rel]=None
    return result


def normalize_checks(checks, outputs):
    if not isinstance(checks,list) or len(checks)>40:raise ValueError("验收用例须为不超过 40 项的列表")
    for c in checks:
        if not isinstance(c,dict) or c.get("op") not in ("text_contains","json_equals","csv_table","pptx_slides") or c.get("path") not in outputs:
            raise ValueError("验收用例须指向本阶段声明的输出")
        if c["op"]=="text_contains" and not (isinstance(c.get("value"),str) and c["value"].strip()):
            raise ValueError("文本验收需要可比较的期望原文")
        if c["op"]=="json_equals" and (not isinstance(c.get("key"),str) or not c["key"] or "value" not in c):
            raise ValueError("JSON 验收须指定字段和期望值")
    return checks


def requires_observer(phase):
    covered={check["path"] for check in phase.get("checks",[])}
    return bool(phase.get("manualReview") or set(phase["outputs"])-covered)


def observe(root, phase, human_note):
    observed=[]
    for c in phase.get("checks",[]):
        file=data_path(root,c["path"])
        if file.stat().st_size>8<<20:raise ValueError("结构化验收读取上限为 8 MiB："+c["path"])
        if c["op"]=="csv_table":
            import csv
            with file.open(encoding="utf-8-sig",newline="") as stream:
                rows=csv.reader(stream,strict=True)
                header=next(rows,[])
                first=next(rows,None)
                ok=bool(header and all(x.strip() for x in header) and first and len(first)==len(header) and all(len(row)==len(header) for row in rows))
        elif c["op"]=="pptx_slides":
            from pptx import Presentation
            deck=Presentation(str(file))
            ok=bool(len(deck.slides) and any(len(slide.shapes) for slide in deck.slides))
        elif c["op"]=="text_contains":
            ok=c["value"] in file.read_text("utf-8-sig")
        else:
            doc=json.loads(file.read_text('utf-8-sig'))
            actual=doc.get(c["key"]) if isinstance(doc,dict) else None
            ok=isinstance(doc,dict) and c["key"] in doc and json.dumps(actual,sort_keys=True,allow_nan=False)==json.dumps(c["value"],sort_keys=True,allow_nan=False)
        if not ok:raise ValueError("行为验收不符："+c["path"]+" · "+str(c))
        observed.append(dict(c,origin="host",passed=True))
    if human_note:
        observed.append(dict(origin="user",observation=human_note,criterion=phase["acceptance"]))
    if not human_note and requires_observer(phase):raise ValueError("此条件需要人工核验，请在看板填写实际观察后验收，或修订契约声明机器用例")
    return observed


def refresh(root,state,now,downstream):
    tasks=state["tasks"];bad={}
    for pid,t in tasks.items():
        if t["status"] not in ("verified","pending_acceptance","executing"):continue
        rec=t.get("receipt") if t["status"]=="verified" else t.get("submission") if t["status"]=="pending_acceptance" else None
        expected=dict(t.get("startInputs",{}))
        if rec:expected.update(rec.get("inputs",{}));expected.update(rec.get("outputs",{}))
        if t["status"]=="verified" and not rec:
            bad[pid]="旧阶段缺少绑定本轮验收的记录";continue
        actual=hashes(root,expected)
        changed=[p for p in expected if actual[p]!=expected[p]]
        if changed:bad[pid]="输入或产物已改变："+", ".join(changed)
        prereqs=(rec or {}).get("dependencies",t.get("startDependencies",{}))
        for dep,run in prereqs.items():
            parent=tasks[dep]
            if parent["status"]!="verified" or parent.get("receipt",{}).get("runId")!=run:
                bad.setdefault(pid,"上游验收执行已改变："+dep)
    for pid in list(bad):
        for dep in downstream(tasks,[pid]):
            if tasks[dep]["status"] in ("verified","pending_acceptance","executing"):
                bad.setdefault(dep,"上游阶段已失效："+pid)
    if not bad:return False
    for pid,reason in bad.items():
        t=tasks[pid];t.update(status="stale",staleReason=reason,updatedAt=now)
        t.pop("writer",None)
    state.update(phase="stale")
    state["events"].append(dict(at=now,type="AutoStaleInvalidation",affectedPhases=list(bad),reasons=bad))
    return True


def transition(root,state,pid,status,writer,run_id,human_note,note,others,now):
    tasks=state["tasks"];t=tasks[pid]
    if status in ("executing","verified","pending_acceptance"):
        for dep in t["dependsOn"]:
            if tasks[dep]["status"]!="verified":raise ValueError("前置阶段尚未验收："+dep)
    if status=="executing":
        if t["status"]=="executing" and t.get("writer")==writer:return
        if t["status"] in ("pending_acceptance","executing"):raise PermissionError("当前阶段已被领取或提交")
        if any(s.get("writer") for p in others if p.get("kind")=="project-harness-state" for s in p.get("tasks",{}).values() if isinstance(s,dict)):
            raise PermissionError("工程已有活动阶段写者")
        inputs=hashes(root,t["inputs"])
        if any(not v for v in inputs.values()):raise ValueError("阶段声明输入缺失")
        t.update(runId=uuid4().hex,writer=writer,startInputs=inputs,startOutputs=hashes(root,t["outputs"]),revision=state["revision"])
        t["startDependencies"]={d:tasks[d]["receipt"]["runId"] for d in t["dependsOn"]}
        t.pop("submission",None);t.pop("lastError",None);t.pop("stall",None)
    elif status in ("pending_acceptance","verified"):
        if t["status"] not in ("executing","pending_acceptance") or not t.get("runId") or run_id!=t["runId"]:
            raise PermissionError("缺少匹配的本轮执行身份")
        if not human_note and (t.get("writer") or t.get("submittedBy"))!=writer:raise PermissionError("不是本轮阶段写者")
        if human_note and t["status"]!="pending_acceptance":raise PermissionError("请先提交本轮产物再由用户验收")
        out=hashes(root,t["outputs"])
        missing=[k for k,v in out.items() if not v]
        if missing:raise ValueError("声明产物缺失："+", ".join(missing))
        if t["status"]=="executing" and out==t["startOutputs"] and not t.get("checks") and not note.strip():
            raise ValueError("本轮未产生新产物；请提交本轮重新核验的依据")
        snap=dict(runId=t["runId"],revision=state["revision"],inputs=t["startInputs"],outputs=out,
                  dependencies={d:tasks[d]["receipt"]["runId"] for d in t["dependsOn"]})
        if status=="verified":
            checks=observe(root,t,human_note)
            if hashes(root,out)!=out or hashes(root,snap["inputs"])!=snap["inputs"]:
                raise ValueError("验收期间输入或产物已改变")
            if t["status"]=="pending_acceptance" and t.get("submission",{}).get("outputs")!=out:
                raise ValueError("送审版本已改变")
            for dep in t["dependsOn"]:
                accepted=tasks[dep]["receipt"]
                upstream={**accepted["inputs"],**accepted["outputs"]}
                if hashes(root,upstream)!=upstream:raise ValueError("验收期间前置证据已改变："+dep)
            snap.update(checks=checks,at=now);t["receipt"]=snap
            state["events"].append(dict(type="EvidenceAccepted",phaseId=pid,receipt=snap,at=now))
            t.pop("writer",None);t.pop("lastError",None)
        else:
            t["submission"]=snap;t["submittedBy"]=t.pop("writer",writer)
    else:
        if t.get("writer") and (t["writer"]!=writer or t["runId"]!=run_id):raise PermissionError("不得更改其他写者的执行")
        t.pop("writer",None)
    t.update(status=status,updatedAt=now,note=note[:1000])
    active={v["status"] for v in tasks.values()}
    state["phase"]="verified" if active=={"verified"} else next((x for x in ("blocked","failed","stale","executing","pending_acceptance") if x in active),"approved")
    state["events"].append(dict(type="PhaseStatusChanged",at=now,phaseId=pid,status=status,runId=t.get("runId")))
