"""Open immutable artifacts from one session's editing history."""
import base64
import json
import re
from workbench import file_diff,turns
from workbench.project import Busy
from local_file_changes import Editor,snapshot
from local_git_snapshots import Snapshots
from local_research import document
import local_manuscript_package as packages
import local_round_log as log


def text_file(name,text):
    return {"path":name,"text":text,"sha":file_diff.digest(text.encode("utf8"))}


def member_file(path,name,value,kind):
    if name.lower().endswith(packages.TEXT[kind]):return text_file(path,value)
    return {"path":path,"data":value,"sha":file_diff.digest(base64.b64decode(value,validate=True))}


def source_files(db,chat,meta):
    kind,rev=meta["kind"],meta["rev"]
    source=document(db,chat,kind,rev);bundle=packages.lookup(db,chat,kind,rev)
    if log.edition(kind,rev,source,bundle)!=meta:raise Busy("文稿版本与本轮记录不符")
    package=bundle or {"folder":"","entry":"main."+kind,"files":{}}
    prefix=package["folder"]+"/" if package["folder"] else ""
    return [text_file(prefix+package["entry"],source),*(
        member_file(prefix+n,n,v,kind) for n,v in package["files"].items())]


def saved_build(row):
    if row["result"] is None:return {"pending":True}
    if log.digest(row["result"])!=row["digest"]:raise Busy("编译回执摘要不符")
    return json.loads(row["result"])


def snapshot_files(data):
    files=[]
    for path,pair in data["files"].items():
        for side,label in (("before","比较前"),("after","比较后")):
            value=pair[side]
            files.append(dict(value,path=path+" · "+label))
    return files


class Rounds(Editor):
    def listing(self):
        with self.transaction() as db:
            if not turns.exists(db,log.TABLE):return []
            return [dict(row) for row in db.execute("SELECT id,started,closed FROM editing_rounds WHERE "+log.SCOPE+
                    " ORDER BY rowid",log.scope(self))]

    def own(self,db,identity):
        if turns.exists(db,log.TABLE):
            row=db.execute("SELECT id,started,closed FROM editing_rounds WHERE "+log.SCOPE+" AND id=?",
                           (*log.scope(self),identity)).fetchone()
            if row:return row
        raise KeyError("当前会话没有此轮编辑")

    def start(self,identity):
        if not isinstance(identity,str) or not re.fullmatch("[0-9a-f]{32}",identity):raise ValueError("编辑轮次标识无效")
        with self.transaction(True) as db:
            for ddl in (log.ROUND,log.ACTIVE,log.EVENT):db.execute(ddl)
            if db.execute("SELECT 1 FROM editing_rounds WHERE id=?",(identity,)).fetchone():
                return dict(self.own(db,identity))
            if log.active(db,self):raise Busy("本会话已有正在记录的编辑轮次")
            db.execute("INSERT INTO editing_rounds(id,chat,actor,generation) VALUES(?,?,?,?)",(identity,*log.scope(self)))
            return dict(self.own(db,identity))

    def end(self,identity):
        with self.transaction(True) as db:
            self.own(db,identity)
            db.execute("UPDATE editing_rounds SET closed=CURRENT_TIMESTAMP WHERE id=? AND closed IS NULL",(identity,))
            return dict(self.own(db,identity))

    def events(self,identity):
        with self.transaction() as db:
            self.own(db,identity)
            return [dict(row) for row in db.execute("SELECT id,action,label,started FROM editing_round_events WHERE round=? ORDER BY id",(identity,))]

    def read(self,identity,event):
        with self.transaction() as db:
            self.own(db,identity)
            row=db.execute("SELECT * FROM editing_round_events WHERE round=? AND id=?",(identity,event)).fetchone()
            if not row:raise KeyError("此编辑轮次没有该操作")
            return self.detail(db,row)

    def detail(self,db,row):
        action=row["action"]
        if action=="file":
            edit=self.required(db,row["ref"])
            return {"status":edit["status"],"files":[
                text_file(edit["path"]+" · "+label,snapshot(edit,side).decode("utf8"))
                for side,label in (("before","修改前"),("after","修改后"))]}
        if action=="snapshot":
            snapshots=Snapshots((self.project,self.lease,self.jobs),self.secret,self.chat)
            return {"files":snapshot_files(snapshots.saved_snapshot(db,row["ref"]))}
        files=source_files(db,self.chat,json.loads(row["meta"]))
        if action=="build":return {"files":files,"build":saved_build(row)}
        return {"files":files}
