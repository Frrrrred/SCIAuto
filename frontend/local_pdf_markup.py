"""Immutable annotated copies of an edition visible in the current conversation."""
import base64
from hashlib import sha256
import json
from workbench.pdf_markup_driver import COLORS
from workbench.research_engine import run as engine
from local_bibliography import stamp
from local_paper_shelf import member,transaction
from local_public_library import dump,one
from local_research import b64,paper
from workbench.project import Busy

SCHEMA="""pdf_markup(chat TEXT, sha TEXT, rev INTEGER, mark TEXT, at TEXT, source TEXT,
          digest TEXT, pdf BLOB, PRIMARY KEY(chat,sha,rev))"""

def require(condition, message):
    if not condition:
        raise ValueError(message)

def valid_box(box):
    if not isinstance(box,list) or len(box)!=4:
        return False
    if not all(type(v) in (int,float) and 0<=v<=1 for v in box):
        return False
    return box[0]<box[2] and box[1]<box[3]

def text(value, limit):
    require(isinstance(value,str) and len(value)<=limit,"批注文字长度无效")
    return value.strip()

def annotation(mark, pages):
    require(isinstance(mark,dict),"请选择批注区域")
    page=mark.get("page")
    require(type(page) is int and 1<=page<=pages,"批注页码无效")
    boxes=mark.get("boxes")
    require(isinstance(boxes,list) and 1<=len(boxes)<=128,"请选择同一页的批注区域")
    require(all(map(valid_box,boxes)),"批注区域超出原页")
    color=mark.get("color")
    require(isinstance(color,str) and color in COLORS,"请选择有效高亮颜色")
    note=text(mark.get("note"),1500)
    require(note,"请输入批注")
    return dict(page=page,boxes=boxes,color=color,note=note,quote=text(mark.get("quote",""),2000))

def source(db,chat,key,sha):
    require(isinstance(key,str),"原件标识无效")
    if key.startswith("local:"):
        item=paper(db,chat,key[6:])
        data=item["data"];pages=len(json.loads(item["pages"]));label=item["path"]
    else:
        member(db,chat,key)
        item=one(db,"SELECT data,pages,receipt FROM paper_files WHERE id=?",(key,))
        data=item["data"];pages=item["pages"];label=json.loads(item["receipt"])["url"]
    require(sha256(data).hexdigest()==sha,"批注原件摘要已变化，请重开文献")
    return data,pages,label

def entries(db,chat,sha):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='pdf_markup'").fetchone():
        return []
    rows=db.execute("SELECT rev,mark,at,source,digest FROM pdf_markup WHERE chat=? AND sha=? ORDER BY rev",(chat,sha))
    return [dict(row)|{"mark":json.loads(row["mark"])} for row in rows]

def replay(rows,base,mark):
    require(type(base) is int and 0<=base<=len(rows),"批注基准版本无效")
    if base==len(rows):
        return None
    if rows[base]["mark"]!=mark:
        raise Busy("批注版本已变化，请重开原件后核对")
    return rows[base]

class MarkupDesk:
    def markup_state(self,key,sha):
        with transaction(self) as db:
            source(db,self.chat,key,sha)
            return {"versions":entries(db,self.chat,sha)}

    def markup_open(self,key,sha,rev):
        with transaction(self) as db:
            source(db,self.chat,key,sha)
            rows=entries(db,self.chat,sha)
            require(type(rev) is int and 1<=rev<=len(rows),"找不到批注版本")
            raw=one(db,"SELECT pdf FROM pdf_markup WHERE chat=? AND sha=? AND rev=?",(self.chat,sha,rev))[0]
            require(sha256(raw).hexdigest()==rows[rev-1]["digest"],"批注副本摘要不符")
            return rows[rev-1]|{"pdf":b64(raw)}

    def markup_save(self,key,sha,base,mark):
        with transaction(self) as db:
            self.project.authorize(db,self.lease,"write")
            original,pages,label=source(db,self.chat,key,sha)
            mark=annotation(mark,pages)
            rows=entries(db,self.chat,sha)
            known=replay(rows,base,mark)
            if known:return known
        marks=[row["mark"] for row in rows]+[mark]
        result=engine("markup",{"pdf":b64(original),"marks":marks})
        raw=base64.b64decode(result["pdf"],validate=True)
        require(raw.startswith(b"%PDF-"),"未生成可读的批注 PDF")
        with transaction(self,True) as db:
            source(db,self.chat,key,sha)
            rows=entries(db,self.chat,sha)
            known=replay(rows,base,mark)
            if known:return known
            db.execute("CREATE TABLE IF NOT EXISTS "+SCHEMA)
            row=dict(rev=base+1,mark=mark,at=stamp(),source=label,digest=sha256(raw).hexdigest())
            db.execute("INSERT INTO pdf_markup VALUES(?,?,?,?,?,?,?,?)",
                       (self.chat,sha,row["rev"],dump(mark),row["at"],label,row["digest"],raw))
            return row
