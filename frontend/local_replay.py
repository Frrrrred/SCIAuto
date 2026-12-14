"""Original conversation's durable evidence task and owner controls."""
import time
from pathlib import Path
import subprocess
import sys

from local_replay_store import Store,object_read
from workbench.turns import exists


def choices(store):
    with store.db() as db:
        citations=[]
        if exists(db,"lit_citations"):
            citations=[dict(r) for r in db.execute("SELECT id,claim FROM lit_citations WHERE chat=? ORDER BY rowid",(store.chat,))]
        panels=[]
        if exists(db,"panel_versions"):
            panels=[dict(r) for r in db.execute("""SELECT v.image,v.version,i.prompt FROM panel_versions v
                JOIN data_figures d ON d.id=v.image JOIN vector_images i ON i.id=d.id
                WHERE d.chat=? ORDER BY v.rowid DESC""",(store.chat,))]
        return {"citations":citations,"panels":panels,"tasks":store.listing()}


def validate(store,inputs):
    available=choices(store)
    if inputs["citation"] not in {c["id"] for c in available["citations"]}:raise ValueError("请选择会话中的引文")
    if (inputs["image"],inputs["version"]) not in {(p["image"],p["version"]) for p in available["panels"]}:raise ValueError("请选择会话中的图件版本")
    if type(inputs["afterExit"]) is not bool:raise ValueError("移交选项无效")


_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def launch(store,task,mode="execute"):
    args=[sys.executable,"-I","-B",str(Path(__file__).with_name("local_replay_worker.py")),
          str(store.project.path),store.project.id,store.chat,task,mode]
    try:
        return subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,creationflags=_NO_WINDOW,close_fds=True)
    except OSError:
        with store.access(task,True) as (db,_):
            db.execute("UPDATE replay_tasks SET state='failed' WHERE id=? AND state='queued'",(task,))
        raise


def start(store,args):
    inputs={k:args[k] for k in ("citation","image","version","afterExit")}
    validate(store,inputs)
    task,_=store.create(args["intent"],inputs)
    with store.access(task) as (_,row):queued=row["state"]=="queued"
    if queued:launch(store,task)
    return {"task":task}


def connection(store,task,args):
    scope=args.get("scope","read")
    token=store.grant(task,args["device"],scope)
    port=store.receiver_port(task)
    if port is None:
        with store.access(task) as (_,row):
            archived=row["state"] in ("complete","failed","detached")
        if archived:launch(store,task,"archive")
        port=await_receiver(store,task)
    return {"task":task,"device":args["device"].strip(),"scope":scope,"port":port,"token":token}


def await_receiver(store,task):
    deadline=time.monotonic()+6
    while time.monotonic()<deadline:
        port=store.receiver_port(task)
        if port:return port
        time.sleep(.05)
    raise ValueError("工作节点当前未监听")


def owner(store,op,args):
    if op=="choices":return choices(store)
    if op=="start":return start(store,args)
    task=args["task"]
    if op=="page":return store.page(task,args.get("cursor",0),args.get("limit",100))
    if op=="grant":return connection(store,task,args)
    if op=="revoke":
        store.revoke(task)
        return {"revoked":True}
    with store.access(task,op=="resume") as (db,_):
        if op=="open":return object_read(db,task,args["version"])
        if op=="resume":return store.resume(task,db)
    raise ValueError("未知的任务操作")


def route(library,key,chat,op,args):
    from workbench.project import Project
    paths={p["id"]:p["workdir"] for p in library.projects()}
    with Project.open(paths[key]) as project:
        if project.id!=key:raise PermissionError("工程身份已改变")
        return owner(Store(project,project.enter(),chat),op,args)
