"""Select a real series segment and bind an edit to one allowed style property."""
import json
import re
from xml.etree import ElementTree as ET
from .panel_axis import drawing_call,literal,replace_call
from .panel_legend import SERIES
from .panel_curve_renderer import DEFAULTS,apply_style

IDS={f"{panel}-{series}-curve":(panel,series) for panel,series in SERIES.items()}


def targets(svg):
    if "-curve" not in svg:return {}
    tree=ET.fromstring(svg)
    result={}
    for key in IDS:
        node=tree.find(".//*[@id='"+key+"']")
        if node is not None:result[key]=[list(map(float,xy.split(","))) for xy in node.get("points").split()]
    return result


def interval(origin,destination,lower,upper):
    delta=destination-origin
    if delta:
        a,b=(lower-origin)/delta,(upper-origin)/delta
        return min(a,b),max(a,b)
    return (0,1) if lower<=origin<=upper else (1,0)


def touches(a,b,box):
    x,y=box["x"],box["y"]
    left,right=interval(a[0],b[0],x,x+box["width"])
    top,bottom=interval(a[1],b[1],y,y+box["height"])
    return max(0,left,top)<=min(1,right,bottom)


def intersects(points,box):
    return any(touches(a,b,box) for a,b in zip(points,points[1:]))


def validate(field,value):
    if field=="color":
        if isinstance(value,str) and re.fullmatch("#[0-9A-Fa-f]{6}",value):return value.lower()
    elif value in {"line":("solid","dashed"),"marker":("circle","square")}.get(field,()):
        return value
    raise ValueError("曲线外观值无效")


def properties(line,target):
    call=drawing_call(line,"panel")
    if tuple(map(literal,call.args))!=IDS[target]:raise ValueError("请选择对应的面板和数据系列")
    options={}
    for kw in call.keywords:
        if kw.arg in options:raise ValueError("重复的系列属性")
        options[kw.arg]=validate(kw.arg,literal(kw.value))
    return DEFAULTS|options


def edit(source,target,line,field):
    panel,series=IDS[target];values=properties(line,target)
    prefix=f'panel("{panel}", "{series}"'
    options=[f"{key}="+json.dumps(v) for key,v in values.items() if v!=DEFAULTS[key]]
    canonical=", ".join([prefix,*options])+")"
    changed=replace_call(source,prefix,values,field,lambda s:properties(s,target),canonical)
    return changed,(target,field,values[field])


def check(before,after,target,field,value):
    expected=ET.fromstring(before)
    apply_style(expected,*IDS[target],field,value)
    if ET.canonicalize(ET.tostring(expected,encoding="unicode"),rewrite_prefixes=True)!=ET.canonicalize(after,rewrite_prefixes=True):
        raise ValueError("重绘改变了所选系列外的图元或数据")
