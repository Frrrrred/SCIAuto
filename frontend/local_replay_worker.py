"""One independent, bounded research task plus its authenticated handoff receiver."""
from pathlib import Path
import base64
import json
import sys
import threading
import time

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent)]
from local_panel_figures import Panel
from local_public_desk import PublicDesk
from local_replay_protocol import Receiver
from local_replay_store import Store,dump,object_read,sha
from workbench.identity import definitely_exited
from workbench.jobs import Jobs
from workbench.project import Project


class Chat:
    _chat = staticmethod(Jobs._chat)


def citation(store,task,inputs):
    desk=PublicDesk((store.project,store.lease,Chat()),None,store.chat)
    store.begin_tool(task,"public_cite")
    original=desk.reopen(inputs["citation"])
    p=original["passage"]
    item=desk.cite(original["query"],p["doi"],p["number"],p["anchor"],original["claim"],"工作节点复核 "+task)
    pinned=desk.reopen(item["id"])
    pdf=base64.b64decode(pinned.pop("pdf"),validate=True)
    if sha(pdf)!=pinned["pdfSha"]:raise ValueError("原文复核失败")
    data=dump(pinned).encode()
    if pinned["status"]!="原文支持":raise ValueError("所选引文不足以支持论断")
    refs={"引文":sha(data),"出版原文":sha(pdf)}
    store.publish(task,"引文已核对",{"tool":"public_cite","citation":item["id"],"edition":p["edition"],"page":p["page"],"artifacts":refs},
                  [("application/json",data),("application/pdf",pdf)])
    return refs


def figure(store,task,inputs):
    panel=Panel((store.project,store.lease,Chat()),store.chat,inputs["image"])
    item=panel.read(inputs["version"])
    if item["model"]:
        store.publish(task,"图件模型记录",{"provenance":"所选版本的既有模型回执","model":item["model"],"version":item["version"]})
    store.begin_tool(task,"panel_replay")
    proof=panel.replay(item["version"])
    data=item["svg"].encode()
    if sha(data)!=proof["svgSha256"]:raise ValueError("重算图件摘要不符")
    refs={"图件":sha(data)}
    store.publish(task,"图件已重算",{"tool":"panel_replay","image":item["id"],"version":item["version"],"artifacts":refs},
                  [("image/svg+xml",data)])
    return refs


def wait_until(test,deadline):
    while not test():
        if time.monotonic()>=deadline:raise TimeoutError("工作节点等待到期")
        time.sleep(.12)


def status(store,task):
    with store.access(task) as (_,row):return row["state"]


def finish(store,task,refs):
    store.begin_tool(task,"verify_artifacts")
    with store.access(task) as (db,_):
        sizes={name:object_read(db,task,version)["size"] for name,version in refs.items()}
    manifest=dump({"task":task,"versions":refs,"bytes":sizes}).encode()
    store.publish(task,"目标已完成",{"tool":"verify_artifacts","artifacts":{"清单":sha(manifest)}},
                  [("application/json",manifest)],"complete")


def execute(store,task,deadline):
    with store.access(task) as (_,row):
        inputs,source=json.loads(row["inputs"]),json.loads(row["source"])
    refs=citation(store,task,inputs)
    if inputs["afterExit"]:
        store.publish(task,"等待源端退出",{"sourceProcess":source})
        wait_until(lambda:definitely_exited(*source),deadline)
        store.publish(task,"源端已退出",{"sourceProcess":source})
    refs.update(figure(store,task,inputs))
    store.publish(task,"暂停",{"checkpoint":"核对产物"} ,state="paused")
    wait_until(lambda:status(store,task)=="finishing",deadline)
    finish(store,task,refs)


def calculate(store,task):
    try:execute(store,task,time.monotonic()+900)
    except Exception as error:
        store.publish(task,"执行中止",{"reason":str(error)[:350]},state="failed")


def run(project,chat,task,mode):
    store=Store(project,project.enter(),chat)
    with Receiver(store,task) as server:
        claim={"execute":store.claim,"archive":store.claim_archive}[mode]
        if not claim(task,server.server_port):return
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            if mode=="execute":calculate(store,task)
            while not store.idle(task,time.time()-15):time.sleep(.25)
        finally:
            server.shutdown()
            thread.join()


if __name__=="__main__":
    directory,key,chat,task,mode=sys.argv[1:]
    with Project.open(Path(directory)) as project:
        if project.id!=key:raise PermissionError("工程身份已改变")
        run(project,chat,task,mode)
