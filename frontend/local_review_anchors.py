"""Bind file review comments to exact proposed bytes and logical coordinates."""
import base64
import csv
import io
from itertools import islice
import json
import math
from pathlib import Path
import re
from workbench import file_diff, turns
import local_file_changes


def source_row(db,row,event,side):
    if side not in ("proposal","final") or (side=="final" and row["status"]!="done"):
        raise ValueError("此版本尚不可用")
    stored=None
    if side=="proposal" and turns.exists(db,"review_proposals"):
        stored=db.execute("SELECT proposal,sha FROM review_proposals WHERE event=?",(event,)).fetchone()
    raw=stored[0] if stored else local_file_changes.snapshot(row,"after")
    sha=file_diff.digest(raw)
    if stored and sha!=stored[1]:
        raise ValueError("归档提议摘要不一致")
    return row["path"],raw,sha


def source(editor,event,side="proposal"):
    with editor.transaction() as db:
        return source_row(db,editor.required(db,event),event,side)


def table(raw,suffix):
    return csv.reader(io.StringIO(raw.decode("utf-8-sig"),newline=""),delimiter="\t" if suffix==".tsv" else ",")


def viewbox(raw):
    summary=file_diff._parse_svg_summary(raw)
    numbers=[float(v) for v in re.split(r"[\s,]+",summary["viewBox"].strip()) if v]
    if len(numbers)!=4 or not all(map(math.isfinite,numbers)) or min(numbers[2:])<=0:
        raise ValueError("图像未提供有效的 SVG viewBox")
    return numbers


def cells(raw):
    doc=json.loads(raw.decode("utf-8-sig"))
    if not isinstance(doc,dict) or not isinstance(doc.get("cells"),list):
        raise ValueError("Notebook 的 cells 格式无效")
    for i,item in enumerate(doc["cells"]):
        src=item.get("source","")
        yield dict(index=i,id=item.get("id"),source="".join(src) if isinstance(src,list) else str(src))


def surface(editor,event,start,column=0,side="proposal"):
    name,raw,sha=source(editor,event,side)
    suffix=Path(name).suffix.lower()
    if type(start) is not int or start<0 or type(column) is not int or column<0:
        raise ValueError("无效页码")
    result=dict(path=name,side=side,sourceSha=sha,event=event,start=start)
    if suffix in (".csv",".tsv"):
        rows=list(islice(table(raw,suffix),start,start+25))
        return dict(result,kind="table_cell",column=column,moreColumns=any(len(row)>column+16 for row in rows[:24]),rows=[[str(v)[:180] for v in row[column:column+16]] for row in rows[:24]],more=len(rows)>24)
    if suffix==".svg":
        return dict(result,kind="svg_bbox",viewBox=viewbox(raw),image="data:image/svg+xml;base64,"+base64.b64encode(raw).decode())
    if suffix==".ipynb":
        items=list(islice(cells(raw),start,start+25))
        return dict(result,kind="notebook_cell",rows=[dict(c,source=c["source"][:200]) for c in items[:24]],more=len(items)>24)
    raise ValueError("此文件请使用文本行批注")


def bind(editor,anchor,modality,path):
    event=anchor["event"]
    side=anchor.get("side","proposal")
    name,raw,sha=source(editor,event,side)
    if path!=name or anchor.get("sourceSha")!=sha:
        raise ValueError("批注的提议版本已经改变")
    bound=dict(event=event,side=side,sourceSha=sha)
    suffix=Path(name).suffix.lower()
    if modality=="table_cell" and suffix in (".csv",".tsv"):
        row,col=anchor["row"],anchor["column"]
        if type(row) is not int or type(col) is not int or min(row,col)<0:
            raise ValueError("表格坐标无效")
        values=next(islice(table(raw,suffix),row,row+1),[])
        if col>=len(values):raise ValueError("表格单元格不存在")
        value=values[col]
        return dict(bound,row=row,column=col,valueSha=file_diff.digest(value.encode())),value
    if modality=="svg_bbox" and suffix==".svg":
        x,y,w,h=viewbox(raw)
        box=anchor.get("bbox")
        if not isinstance(box,list) or len(box)!=4 or not all(type(v) in (int,float) and math.isfinite(v) for v in box):
            raise ValueError("SVG 区域坐标无效")
        a,b,c,d=box
        if not (x<=a<c<=x+w and y<=b<d<=y+h):raise ValueError("SVG 框选超出原图范围")
        return dict(bound,bbox=box,viewBox=[x,y,w,h]),""
    if modality=="notebook_cell" and suffix==".ipynb":
        index=anchor["index"]
        if type(index) is not int or index<0:raise ValueError("Notebook 单元坐标无效")
        cell=next(islice(cells(raw),index,index+1),None)
        if not cell:raise ValueError("Notebook 单元不存在")
        return dict(bound,index=index,cellId=cell["id"],cellSha=file_diff.digest(cell["source"].encode())),cell["source"]
    if modality in ("code_hunk","manuscript_tex"):
        line=anchor.get("line")
        if type(line) is not int or line<1:raise ValueError("行号无效")
        rows=file_diff.lines(raw.decode("utf-8-sig"))
        if line>max(1,len(rows)):raise ValueError("目标行不存在")
        return dict(bound,line=line),(rows[line-1] if rows else "").rstrip("\r\n")
    raise ValueError("批注类型与文件格式不匹配")
