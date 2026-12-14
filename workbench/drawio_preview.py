"""Extract page and connection identities from editable diagrams.net files."""
import base64
from html import unescape
import re
from urllib.parse import unquote
import xml.etree.ElementTree as ET
import zlib

from .plot_data import DataError


def read(raw):
    root=ET.fromstring(raw)
    diagrams=root.findall("diagram") if root.tag=="mxfile" else [root]
    pages=[]
    for d in diagrams:
        model=d if d.tag=="mxGraphModel" else d.find("mxGraphModel")
        if model is None and d.text and d.text.strip():
            payload=d.text.strip()
            if payload.startswith("<"):
                model=ET.fromstring(payload)
            else:
                inflater=zlib.decompressobj(-15)
                text=inflater.decompress(base64.b64decode(payload,validate=True),8*1024*1024+1)
                if len(text)>8*1024*1024 or not inflater.eof:raise DataError("图稿页超过上限或已截断")
                model=ET.fromstring(unquote(text.decode("utf8")))
        if model is None or model.tag!="mxGraphModel":raise DataError("图稿页缺少 mxGraphModel")
        nodes=[];edges=[]
        for cell in model.findall(".//mxCell"):
            label=unescape(re.sub(r"<[^>]*>"," ",cell.get("value",""))).strip()
            if cell.get("vertex")=="1":
                nodes.append({"id":cell.get("id"),"label":label})
            elif cell.get("edge")=="1":
                edges.append({"source":cell.get("source"),"target":cell.get("target"),"label":label})
        pages.append({"name":d.get("name") or str(len(pages)+1),"nodes":nodes,"edges":edges})
    if not pages:raise DataError("图稿未包含页面")
    return {"category":"office","format":"drawio","pages":pages,
            "labels":[n["label"] for p in pages for n in p["nodes"]],"xmlPreview":raw[:4000].decode("utf8","replace")}
