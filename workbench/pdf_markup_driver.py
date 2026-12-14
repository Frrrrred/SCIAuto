"""Write standard Highlight annotations to a clone of a PDF, in the offline research image."""
import base64
import io
import json
import sys
from hashlib import sha256

COLORS = {"yellow":"ffff00","cyan":"00ffff","green":"80ff80","pink":"ff99cc"}

def page_point(bounds, rotation, x, y):
    left,bottom,right,top = bounds
    u,v = {0:(x,1-y),90:(y,x),180:(1-x,y),270:(1-y,1-x)}[rotation]
    return left+(right-left)*u, bottom+(top-bottom)*v

def displayed_bounds(page):
    crop,media = page.cropbox,page.mediabox
    return (max(crop.left,media.left),max(crop.bottom,media.bottom),
            min(crop.right,media.right),min(crop.top,media.top))

def corners(page, box):
    left,top,right,bottom = box
    bounds = displayed_bounds(page)
    return [page_point(bounds,page.rotation%360,x,y) for x,y in
            ((left,top),(right,top),(left,bottom),(right,bottom))]

def highlight(page, mark, identity):
    from pypdf.annotations import Highlight
    from pypdf.generic import ArrayObject,FloatObject,NameObject,TextStringObject
    points = [point for box in mark["boxes"] for point in corners(page,box)]
    xs,ys = zip(*points)
    quad = ArrayObject([FloatObject(v) for p in points for v in p])
    item = Highlight(rect=(min(xs),min(ys),max(xs),max(ys)),quad_points=quad,
                     highlight_color=COLORS[mark["color"]],printing=True)
    for key,value in {"/T":"SCIAuto","/Contents":mark["note"],"/NM":identity}.items():
        item[NameObject(key)] = TextStringObject(value)
    return item

def annotated(args):
    from pypdf import PdfReader,PdfWriter
    data=base64.b64decode(args["pdf"],validate=True)
    origin=sha256(data).digest()
    reader=PdfReader(io.BytesIO(data))
    writer=PdfWriter(clone_from=reader)
    for index,mark in enumerate(args["marks"],1):
        page=mark["page"]-1
        key=json.dumps([index,mark],sort_keys=True).encode()
        identity="SCIAuto-"+sha256(origin+key).hexdigest()
        writer.add_annotation(page,highlight(writer.pages[page],mark,identity))
    destination=io.BytesIO()
    writer.write(destination)
    return {"pdf":base64.b64encode(destination.getvalue()).decode("ascii")}

if __name__=="__main__":
    try:
        _,args=json.load(sys.stdin)
        result=annotated(args)
    except Exception:
        result={"failure":"无法写入 PDF 批注副本，请核对源 PDF"}
    print(json.dumps(result))
