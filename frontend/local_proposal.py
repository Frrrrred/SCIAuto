"""Bind project evidence, personal mentor notes and indexed literature to a saved paragraph."""
import json
from workbench.project import Busy
from workbench.file_diff import digest
from local_research import Desk,document,valid_kind,latest,paper,checked_quote,b64
from local_file_changes import selected
import local_manuscript_package as packages
import local_proposal_text as anchors

CATEGORIES=("选题依据","可行性依据","导师反馈")


def select_row(rows,index):
    if type(index) is not int or not 0<=index<len(rows):raise ValueError("请选择已有段落")
    return rows[index]


def assigned(row,ref):
    for mark in row["marks"]:
        if mark[1]==ref:return mark
    raise KeyError("本段未绑定该来源")


def file_origin(desk,spec):
    first,last=spec["first"],spec["last"]
    if spec["category"] not in CATEGORIES:raise ValueError("请选择有效的来源类别")
    item=spec["item"]
    _,raw=selected(desk.project,desk.lease,desk.secret,item)
    if digest(raw)!=spec["sha"]:raise Busy("依据文件已在预览后修改，请重新选择")
    original=raw.decode("utf8");lines=original.removeprefix("\ufeff").splitlines()
    if type(first) is not int or type(last) is not int or not 1<=first<=last<=len(lines):raise ValueError("来源行号无效")
    quote="\n".join(lines[first-1:last])
    if not quote.strip() or len(quote)>1600:raise ValueError("请选择不超过 1600 字的非空原文")
    return dict(category=spec["category"],label=f"{item['path']} · L{first}–{last}",path=item["path"],
                first=first,last=last,quote=quote,sha=digest(raw),original=original,type="file")


def literature_origin(db,desk,spec):
    source=paper(db,desk.chat,spec["sha"])
    page,start,quote=spec["page"],spec["start"],spec["quote"]
    if not isinstance(quote,str) or not 0<len(quote)<=1600:raise ValueError("引文长度无效")
    checked_quote(json.loads(source["pages"]),page,start,quote)
    label=f"{source['title'] or source['path']} · {source['path']} · p. {page}"
    return dict(category="文献引用",label=label,path=source["path"],sha=source["sha"],page=page,start=start,quote=quote,type="paper")


def record(db,chat,kind,ref):
    data=anchors.stored(db,chat,kind,ref)
    if data is None:raise ValueError("该来源缺失或摘要不符")
    return data


def context(db,chat,kind,rev,name):
    valid_kind(kind)
    if type(rev) is not int or rev<1:raise ValueError("请先保存文稿版本")
    source=document(db,chat,kind,rev);package=packages.lookup(db,chat,kind,rev)
    files=anchors.chapters(kind,source,package);name=name or next(iter(files))
    if name not in files:raise ValueError("请选择这一版的主文或章节源文件")
    return dict(name=name,source=source,package=package,files=files,rows=anchors.blocks(files[name],kind))


def ref_summary(db,chat,kind,file,row,mark):
    data=anchors.stored(db,chat,kind,mark[1])
    if not data:return {"id":mark[1],"valid":False,"label":"来源记录缺失"}
    origin=data["origin"]
    return dict(id=mark[1],valid=anchors.reviewed(row,file,kind,mark,data),label=origin["category"]+" · "+origin["label"],note=data["note"])


def replacement(ctx,body):
    if ctx["name"]==next(iter(ctx["files"])):return body
    package=ctx["package"]
    return dict(source=ctx["source"],package=package|{"files":package["files"]|{ctx["name"]:body}})


class Proposal(Desk):
    def view_proposal(self,kind,rev,file):
        with self.transaction() as db:
            ctx=context(db,self.chat,kind,rev,file)
            rows=[dict(text=r["text"],refs=[ref_summary(db,self.chat,kind,ctx["name"],r,m) for m in r["marks"]]) for r in ctx["rows"]]
            return dict(rev=rev,file=ctx["name"],files=list(ctx["files"]),rows=rows)

    def origin(self,db,kind,row,spec):
        if spec["type"]=="file":return file_origin(self,spec),None
        if spec["type"]=="paper":return literature_origin(db,self,spec),None
        if spec["type"]!="renew":raise ValueError("未知的来源类型")
        mark=assigned(row,spec["id"])
        return record(db,self.chat,kind,mark[1])["origin"],mark[0]

    def bind(self,kind,base,file,index,spec,note):
        if not isinstance(note,str) or not 1<=len(note.strip())<=320:raise ValueError("请填写 1 至 320 字的修订说明")
        with self.transaction(True) as db:
            ctx=context(db,self.chat,kind,base,file)
            if latest(db,self.chat,kind)["rev"]!=base:raise Busy("文稿已更新，请重新选择段落")
            row=select_row(ctx["rows"],index)
            origin,previous=self.origin(db,kind,row,spec)
            data=dict(file=ctx["name"],body=anchors.checksum(row["text"]),origin=origin,note=note.strip())
            payload=anchors.encode(data);ref=anchors.checksum(payload)
            db.execute(anchors.DDL)
            db.execute("INSERT OR IGNORE INTO proposal_sources VALUES(?,?,?,?)",(self.chat,kind,ref,payload))
            line=anchors.footnote(kind,ref,data)
            if previous is None and any(m[2]==line for m in row["marks"]):return {"rev":base}
            updated=anchors.rewrite(ctx["files"][ctx["name"]],row,line,previous)
            return self.save_in(db,kind,base,replacement(ctx,updated),False)

    def open_origin(self,kind,rev,file,index,ref):
        with self.transaction() as db:
            ctx=context(db,self.chat,kind,rev,file);row=select_row(ctx["rows"],index)
            assigned(row,ref);data=record(db,self.chat,kind,ref)
            origin=data["origin"]
            if origin["type"]=="paper":
                original=paper(db,self.chat,origin["sha"])
                checked_quote(json.loads(original["pages"]),origin["page"],origin["start"],origin["quote"])
                return dict(origin,pdf=b64(original["data"]))
            return origin
