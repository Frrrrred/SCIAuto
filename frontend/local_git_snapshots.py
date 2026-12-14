"""Immutable worktree snapshots owned by the selected session."""
import json
import local_round_log as round_log
from local_file_changes import Editor
from local_git_files import capture, historical, repository, changed_trees, require_path, tree_file, checked_path
from workbench import file_diff,turns

TABLE="session_git_snapshots"
CREATE="""CREATE TABLE IF NOT EXISTS session_git_snapshots(
 chat TEXT,actor TEXT,generation INTEGER,id TEXT,payload TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(chat,actor,generation,id))"""
WHERE=" WHERE chat=? AND actor=? AND generation=?"
NOTICES={"binary":"二进制文件，仅显示版本摘要","large":"文件超过 64 KiB，未保存正文","special":"特殊 Git 对象，仅显示对象标识","directory":"目录或子模块，未保存正文"}


def comparison(before,after):
    result={"before":before,"after":after}
    if "conflict" in before or "conflict" in after:return dict(result,notice="合并冲突，需先解决冲突再比较文本")
    for endpoint in (before,after):
        if endpoint["kind"] in NOTICES:return dict(result,notice=NOTICES[endpoint["kind"]])
    return dict(result,diff=file_diff.changes(before.get("text","").encode(),after.get("text","").encode()))


def pack(snap):
    data=json.dumps(snap,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    return file_diff.digest(data.encode()),data


class Snapshots(Editor):
    def scope(self):return (self.chat,self.lease.sid,self.lease.generation)

    def listing(self):
        with self.transaction() as db:
            if not turns.exists(db,TABLE):return []
            return [dict(row) for row in db.execute("SELECT id,created FROM "+TABLE+WHERE+" ORDER BY rowid DESC",self.scope())]

    def save_snapshot(self):
        with self.transaction(True) as db:
            identity,data=pack(capture(self.project))
            db.execute(CREATE)
            db.execute("INSERT OR IGNORE INTO "+TABLE+"(chat,actor,generation,id,payload) VALUES(?,?,?,?,?)",(*self.scope(),identity,data))
            round_log.attach(db,self,"snapshot",identity,identity[:12])
            return {"id":identity}

    def saved_snapshot(self,db,identity):
        if not turns.exists(db,TABLE):raise KeyError("当前会话没有此快照")
        row=db.execute("SELECT payload FROM "+TABLE+WHERE+" AND id=?",(*self.scope(),identity)).fetchone()
        if not row:raise KeyError("当前会话没有此快照")
        if file_diff.digest(row[0].encode())!=identity:raise ValueError("保存的会话快照摘要不符")
        return json.loads(row[0])

    def endpoint(self,snap,other,path):
        if path in snap["files"]:return snap["files"][path]["after"]
        if snap["base"]==other["base"]:return other["files"][path]["before"]
        with repository(self.project) as root:
            checked_path(root,path)
            return tree_file(root,snap["base"],path)

    def paths(self,new,old):
        if old is None:return sorted(new["files"])
        touched=set(new["files"]).union(old["files"])
        changed={p for p in touched if self.endpoint(old,new,p)!=self.endpoint(new,old,p)}
        if new["base"]!=old["base"]:
            with repository(self.project) as root:
                changed.update(set(changed_trees(root,old["base"],new["base"]))-touched)
        return sorted(changed)

    def compare(self,right,left,path):
        with self.transaction() as db:
            new=self.saved_snapshot(db,right)
            old=self.saved_snapshot(db,left) if left else None
            paths=self.paths(new,old)
            if not path:return {"paths":paths,"base":new["base"]}
            require_path(path,paths)
            if old:return comparison(self.endpoint(old,new,path),self.endpoint(new,old,path))
            item=new["files"][path]
            return comparison(item["before"],item["after"])

    def commit_version(self,revision,path):
        with self.transaction():
            entry=historical(self.project,revision,path)
            if path:return comparison(*entry)
            return entry
