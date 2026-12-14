"""Paragraph anchors and printable provenance in editable Typst and LaTeX manuscripts."""
from itertools import groupby
import json
import re
from workbench.file_diff import digest

MARK="sciauto-proposal="
ANCHOR=re.compile(r"(?:% |// )sciauto-proposal=([0-9a-f]{64})$")
TABLE="proposal_sources"
DDL="""CREATE TABLE IF NOT EXISTS proposal_sources(
 chat TEXT NOT NULL REFERENCES chats(id),kind TEXT NOT NULL,id TEXT NOT NULL,payload TEXT NOT NULL,
 PRIMARY KEY(chat,kind,id))"""


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))


def checksum(text):
    return digest(text.encode("utf8"))


def prose(text,kind):
    if kind=="typ":return not text.startswith(("=","//","#set ","#show ","#include "))
    return not text.startswith(("%","\\documentclass","\\usepackage","\\begin{","\\end{","\\section","\\title","\\maketitle"))


def block(group,kind):
    lines=[];marks=[]
    for index,raw in group:
        line=raw.rstrip("\r\n");match=ANCHOR.search(line)
        if match:marks.append((index,match[1],line))
        else:lines.append((index,line))
    body="\n".join(line for _,line in lines)
    return dict(text=body,start=group[0][0],end=group[-1][0]+1,last=lines[-1][0] if lines else -1,marks=marks)


def blocks(source,kind):
    def paragraph_line(item):
        line=item[1].strip()
        return bool(line) and (bool(ANCHOR.search(line)) or prose(line,kind))
    groups=groupby(enumerate(source.splitlines(keepends=True)),paragraph_line)
    return [block(list(lines),kind) for is_body,lines in groups if is_body]


def stored(db,chat,kind,ref):
    from workbench.turns import exists
    if not exists(db,TABLE):return None
    row=db.execute("SELECT payload FROM proposal_sources WHERE chat=? AND kind=? AND id=?",(chat,kind,ref)).fetchone()
    if row is None or checksum(row[0])!=ref:return None
    return json.loads(row[0])


def footnote(kind,ref,data):
    from local_research import tex_text
    origin=data["origin"]
    label=" · ".join([origin["category"],origin["label"]," ".join(origin["quote"].split()),"修订说明 "+data["note"]])
    if kind=="typ":return "#footnote[#text("+json.dumps(label,ensure_ascii=False)+")] // "+MARK+ref
    return "\\footnote{"+tex_text(label)+"}% "+MARK+ref


def reviewed(row,file,kind,mark,data):
    index,ref,line=mark
    if data is None or index<=row["last"]:return False
    return data["file"]==file and data["body"]==checksum(row["text"]) and line==footnote(kind,ref,data)


def rewrite(source,row,line,previous=None):
    lines=source.splitlines(keepends=True)
    newline="\r\n" if "\r\n" in source else "\n"
    if previous is not None:
        lines.pop(previous)
        end=row["end"]-1
        if end<1:return source
        return insert_line(lines,end,line,newline)
    return insert_line(lines,row["end"],line,newline)


def insert_line(lines,pos,line,newline):
    terminated=lines[pos-1].endswith(("\r","\n"))
    if not terminated:lines[pos-1]+=newline
    lines.insert(pos,line+(newline if terminated else ""))
    return "".join(lines)


def chapters(kind,source,package):
    name=package["entry"] if package else "main."+kind
    files={name:source}
    if package:files.update((p,v) for p,v in package["files"].items() if p.lower().endswith("."+kind))
    return files


def invalid_line(db,chat,kind,file,text):
    for n,line in enumerate(text.splitlines(),1):
        if re.search(r"(?:% |// )sciauto-proposal=",line) and not ANCHOR.search(line):return n
    for row in blocks(text,kind):
        for mark in row["marks"]:
            if not reviewed(row,file,kind,mark,stored(db,chat,kind,mark[1])):
                return mark[0]+1
    return None


def validation(db,chat,kind,source,package):
    for file,text in chapters(kind,source,package).items():
        if MARK in text:
            line=invalid_line(db,chat,kind,file,text)
            if line:return {"file":file,"line":line,"message":"段落或来源标记已更改，请在开题段落来源中重新核对"}
