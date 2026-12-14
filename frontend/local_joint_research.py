"""Goal-bound scientific tools and source-anchored reports."""
import os
from pathlib import Path
from uuid import uuid5, NAMESPACE_URL
import json
import re

from workbench import goal_artifacts, joint_plan
import local_goal_files as files
import local_goal_store as store
import local_research_publisher as publisher
import local_research_terminal as terminal


def selections(project,lease,secret,items):
    if not isinstance(items,list) or len(items)!=1:
        raise ValueError("联合科研需要一份工程 CSV")
    ref, data = files.binding(project,lease,secret,items[0])
    name=Path(ref["path"]).name
    if not name.lower().endswith(".csv") or len(data.encode("utf8"))>128*1024:
        raise ValueError("请选择不超过 128 KiB 的 CSV")
    cap=int(os.environ.get("SCIAUTO_RESEARCH_MAX_REQUESTS","12"))
    if not 1 <= cap <= 12:
        raise ValueError("科研任务请求额度须在 1 到 12 之间")
    return [ref], {"workflow":"joint","filename":name,"maxRequests":cap}


def observations(state, tool):
    rows = [e["detail"] for e in state["events"] if e["kind"]=="工具"]
    return [row["result"] for row in rows if row["tool"]==tool and row["result"].get("ok")]


def selected_paper(state, doi):
    papers = (p for result in observations(state,"literature") for p in result["papers"])
    paper = next((p for p in papers if p["doi"]==doi),None)
    if not paper or not joint_plan.DOI.fullmatch(doi):
        raise ValueError("请选择本目标真实检索到的出版物 DOI")
    return paper


def excerpt(state, doi, quote):
    pages = (p for p in reversed(observations(state,"browser")) if p["doi"]==doi)
    for page in pages:
        for paragraph in page["paragraphs"]:
            if quote in paragraph["text"]:
                return page, paragraph
    raise ValueError("引文须逐字取自本次浏览器读到的原段落")


def report(state, args):
    doi, quote = args["doi"],args["quote"]
    paper = selected_paper(state,doi)
    if len(quote)<12 or not re.search(r"\d",quote):
        raise ValueError("请选择含研究数值的原文短引")
    page, paragraph = excerpt(state,doi,quote)
    groups = [r["output"]["groups"] for r in observations(state,"terminal") if "groups" in r["output"]]
    if not groups:
        raise ValueError("缺少科研终端的工程分组统计")
    url = page["url"]+"#"+paragraph["anchor"]
    body = "\n".join(["# 联合科研报告","","## 工程测量",json.dumps(groups[-1],ensure_ascii=False),
            "","## 出版物观察",paper["title"],"",quote,"",url,"","## 解读",args["summary"],""])
    return {"ok":True,"content":body,"url":url,"doi":doi,"anchor":paragraph["anchor"],
            "quote":quote,"basis":basis(state,doi,quote)}


def basis(state,doi,quote):
    rows=[e["detail"] for e in state["events"] if e["kind"]=="工具"]
    bound={}
    for row in rows:
        if row["result"].get("ok") and supports(row,doi,quote):
            bound[row["tool"]]=row.get("call")
    return bound


def supports(row,doi,quote):
    result=row["result"]
    if row["tool"]=="terminal":
        return "groups" in result["output"]
    if row["tool"]=="literature":
        return any(p["doi"]==doi for p in result["papers"])
    if row["tool"]=="browser":
        return result["doi"]==doi and any(quote in p["text"] for p in result["paragraphs"])
    return False


def dispatch(state, step, source, guard):
    tool, args = step["tool"],step["args"]
    if tool=="terminal":
        return terminal.execute(args["argv"],state["spec"]["filename"],source,guard)
    if tool=="literature":
        return publisher.search(args["query"],guard)
    if tool=="browser":
        paper=selected_paper(state,args["doi"])
        return publisher.browse(paper["doi"],args["section"],guard)
    return report(state,args)


def reserve(state,step):
    call = str(uuid5(NAMESPACE_URL,state["id"]+"/"+step["id"]))
    state["toolInflight"]=call
    store.event(state,"工具派发",{"id":step["id"],"tool":step["tool"],"call":call})
    return call


def commit(project,state,step,call,result):
    if state.get("toolInflight")!=call:
        raise ValueError("工具回执与已派发动作不符")
    state["checked"]=False
    if step["tool"]=="report" and result.get("ok"):
        content=result.pop("content")
        name="goal-"+state["id"]+"-"+goal_artifacts.digest(content)[:12]+".md"
        saved=files.publish(project,name,content)
        state["outputs"]["report"]=saved
        result.update(saved)
        state["checked"]=True
    state["done"].append(step["id"])
    state["toolInflight"]=None
    store.event(state,"工具",dict(step,call=call,result=result))


def perform(run, step, state, call, source):
    def guard():
        with run.edit(owned=True) as current:
            if current.get("toolInflight")!=call:
                raise ValueError("科研工具调用已变更")
    guard()
    try:
        result=dispatch(state,step,source,guard)
    except terminal.UnusableOutput as error:
        result=error.result
    except (ValueError,OSError,TimeoutError) as error:
        result={"ok":False,"error":str(error)[:500]}
    with run.edit(owned=True) as current:
        files.reread(run.project,current["inputs"][0])
        commit(run.project,current,step,call,result)


def verified(project,state):
    files.reread(project,state["inputs"][0])
    text=files.artifact(project,state,"report")
    reports=observations(state,"report")
    if not reports or not state.get("checked"):
        return {"passed":False}
    latest=reports[-1]
    current=basis(state,latest["doi"],latest["quote"])
    passed=latest["basis"]==current and latest["url"] in text
    return {"passed":bool(passed),"path":state["outputs"]["report"]["path"]}
