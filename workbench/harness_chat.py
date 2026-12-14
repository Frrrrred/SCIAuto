"""Ordinary chat triage and host-owned binding of native contracts to their originating chat."""
import hashlib
import json
import re
from contextvars import ContextVar
from pathlib import Path
from . import builtin_harness as h
from .harness_evidence import locked

phase_binding=ContextVar("sciauto_active_phase_run",default=None)
binding=ContextVar("sciauto_phase_binding",default=None)


_FILE = re.compile(r"(?:输出|制作|生成|导出|保存为|交付|write|create|export|save)\s*[`“\x22]?([\w./-]+\.[a-zA-Z0-9]{1,8})(?=[\s,，。;；`”\x22]|$)",re.I)

def suggested(goal,tid):
    prefix=f"reports/{h._sanitize_task_id(tid)}/"
    engineering=bool(re.search(r"跨模块|代码|接口|架构|软件|测试套件|修复|refactor|module|implement",goal,re.I))
    expected=list(dict.fromkeys(_FILE.findall(goal)))
    step_number=r"([一二三四五六七八九十]|\d+)"
    headings=list(re.finditer(r"(?:^|[，,。；;\n])\s*(?:阶段|phase|step)\s*"+step_number+r"[.、:：]?\s*",goal,flags=re.I))
    explicit=[goal[m.end():headings[j+1].start() if j+1<len(headings) else None].strip() for j,m in enumerate(headings)]
    parallel=bool(re.search(r"均无前置|互不依赖|独立执行|each independent",goal[:headings[0].start()] if headings else "",re.I))
    titles=(["复现软件入口与预期行为","实现修复并记录变更","在原入口运行回归"] if engineering else
            ["核对研究输入与基线","执行研究方法并记录实际观察","复核与交付"])
    custom=len(explicit)>=2 and all(explicit)
    phases=[]
    for i,title in enumerate(explicit if custom else titles,1):
        final=i==(len(explicit) if custom else len(titles))
        names=_FILE.findall(title) if custom else expected if final else []
        outputs=names or [prefix+f"p{i}.md"]
        checks=[];methods=[]
        for name in outputs:
            ext=Path(name).suffix.lower()
            if ext==".csv":
                checks.append(dict(op="csv_table",path=name))
                methods.append("解析 CSV 的列名、记录及行宽，对照输入逐列核对原始值与精度")
            elif ext==".pptx":
                checks.append(dict(op="pptx_slides",path=name))
                methods.append("重开可编辑课件，核对演示文稿、幻灯页内容与来源材料")
        method="；".join(methods) or (f"从用户指定的软件入口执行并记录预期与实测差异：{title}" if engineering else f"依据研究目标逐项完成并记录实际输入、观察与限制：{title}")
        deps=[phases[-1]["id"]] if phases else []
        if custom:
            clause=re.search(r"(?:依赖|前置(?:为)?|depends on)\s*((?:(?:阶段|phase|step)\s*"+step_number+r"\s*(?:和|与|、|及|and|[,+])?\s*)+)",title,re.I)
            if clause:
                matches=re.findall(r"(?:阶段|phase|step)\s*"+step_number,clause[1],re.I)
                deps=["p"+(str("一二三四五六七八九十".index(n)+1) if not n.isdigit() else n) for n in matches]
            elif parallel or re.search(r"无前置|独立执行|无依赖",title):deps=[]
        phases.append(dict(id=f"p{i}",title=title,dependsOn=deps,
                           outputs=outputs,
                           acceptance=method+"。审阅本轮产物与目标的对应关系："+goal,method=method,checks=checks,manualReview=True))
    by_id={p["id"]:p for p in phases}
    for phase in phases:
        phase["inputs"]=[out for d in phase["dependsOn"] for out in by_id.get(d,{}).get("outputs",[])]
    return phases

@locked
def route(root,chat,draft,request_id=None):
    packages=h.list_packages(root) if (Path(root)/"harness").is_dir() else []
    own=[p for p in packages if p.get("chatId")==chat]
    tid="chat-"+hashlib.sha256((chat+"\0"+(request_id or draft)).encode()).hexdigest()[:20]
    active=next((p for p in own if p["taskId"]==tid),None)
    if active and active["phase"] in ("verified","rejected"):
        return (tid,active["revision"],active["reviewDigest"],chat),"本次请求的契约已关闭："+tid
    if not active:
        active=next((p for p in reversed(own) if p["phase"] not in ("verified","rejected")),None)
    if not active and h.classify_request(draft,research=True)["requiresHarness"]:
        active=h.create_package(root,tid,goal=draft,phases=suggested(draft,tid),chat_id=chat,namespace_collisions=True)
    if not active:return None,None
    ref=(active["taskId"],active["revision"],active["reviewDigest"],chat)
    if active.get("replanRequired"):
        return ref,"本阶段已停滞，正式执行已暂停。请在右栏「驾驭与契约」核对阻断记录、修订计划并审批。"
    if not h._is_validly_user_approved(active):
        # Allow read-only model exploration before user approves; write tools remain mechanically gated by check_write_gate!
        return ref,None
    h.check_review(root,active,ref[1],ref[2])
    return ref,None


def pending_plan_card(root, chat) -> dict | None:
    if root is None or not (Path(root) / "harness").is_dir():
        return None
    packages = h.list_packages(root)
    own = [p for p in packages if p.get("chatId") == chat and p.get("phase") not in ("verified", "rejected")]
    if not own:
        return None
    latest_pkg = own[-1]
    if h._is_validly_user_approved(latest_pkg) and not latest_pkg.get("replanRequired"):
        return None
    return {
        "taskId": latest_pkg["taskId"],
        "revision": latest_pkg["revision"],
        "reviewDigest": latest_pkg["reviewDigest"],
        "phase": latest_pkg.get("phase", "pending_user_review"),
        "goal": latest_pkg.get("goal", ""),
        "tasks": list((latest_pkg.get("tasks") or {}).values()),
        "replanRequired": bool(latest_pkg.get("replanRequired")),
    }


def context(root,ref):
    pkg=h.get_package(root,ref[0])
    if not h._is_validly_user_approved(pkg):
        return (
            "\n当前会话已创建待审契约 " + pkg["taskId"] + "（修订 " + str(pkg["revision"]) + "，状态 pending_user_review）。"
            "审批前所有写工具已被硬护栏自动锁定，请先调用只读工具勘察工程真实文件与数据，随后向用户输出基于实情的完整阶段计划，"
            "用户可在对话内联卡片一键点击『批准并立即继续 (Proceed)』放行。"
        )
    return ("\n当前会话的已批准契约 "+pkg["taskId"]+" 修订 "+str(pkg["revision"])+
            "。正式工作前用 sciauto_harness_manage.begin_phase 领取就绪阶段，使用返回的 runId 提交 complete_phase。"+
            json.dumps(pkg["tasks"],ensure_ascii=False))


@locked
def observe_tool(root,chat,run,name,args,content):
    ref=binding.get()
    if not ref or ref[3]!=chat or name=="sciauto_harness_manage":return
    pkg=h.get_package(root,ref[0])
    if not pkg or pkg["revision"]!=ref[1]:return
    current=next((t for t in pkg["tasks"].values() if t.get("writer")==chat and t["status"]=="executing"),None)
    if not current or not run or current.get("runId")!=run or pkg["reviewDigest"]!=ref[2]:return
    try:r=json.loads(content)
    except (ValueError,TypeError):r=None
    if not isinstance(r,dict) or r.get("ok") is not False:
        if current.pop("stall",None):h._save_state(root,pkg["taskId"],pkg)
        return
    signature=json.dumps([name,args,r.get("code"),r.get("error")],ensure_ascii=False,sort_keys=True)
    signature=hashlib.sha256(signature.encode()).hexdigest()
    prior=current.get("stall",{})
    count=prior.get("count",0)+1 if prior.get("signature")==signature else 1
    current["stall"]=dict(signature=signature,count=count)
    if count>=3:
        reason=str(r.get("error") or r.get("code") or "工具未推进")[:350]
        current.update(status="blocked",lastError=reason)
        current.pop("writer",None)
        pkg.update(phase="blocked",replanRequired=True)
        pkg["events"].append(dict(type="RepeatedBlocker",at=h._utc_now(),phaseId=current["id"],runId=current["runId"],count=count,reason=reason))
    h._save_state(root,pkg["taskId"],pkg)
