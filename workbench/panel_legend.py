"""Bind a legend edit to its panel, data series, version and single selected property."""
import json
from unicodedata import east_asian_width
from xml.etree import ElementTree as ET
from .panel_axis import drawing_call, literal, replace_call, valid_label
from .panel_renderer import CORNERS, legend_offset, transform
from .plot_data import DataError

SERIES={"A":"observed","B":"residual"}
IDS={f"{panel}-{series}-legend":(panel,series) for panel,series in SERIES.items()}

def fits(label):
    return valid_label(label) and sum(2 if east_asian_width(c) in "WFA" else 1 for c in label)<=20

def line_for(target,label,position):
    return "legend("+", ".join(json.dumps(x,ensure_ascii=False) for x in (*IDS[target],label,position))+")"

def initialize(source,column):
    label=column if fits(column) else "Series"
    return source+"".join(line_for(key,label,"upper-left")+"\n" for key in IDS)

def parse(line,target):
    call=drawing_call(line,"legend")
    if len(call.args)!=4 or call.keywords:raise DataError("图例语句需要面板、系列、标签和位置")
    panel,series,label,position=map(literal,call.args)
    if (panel,series)!=IDS[target]:raise DataError("绘图语句未指向所选图例条目")
    if not fits(label):raise DataError("图例标签请输入最多 20 个半角或 10 个全角字符")
    if position not in CORNERS:raise DataError("图例位置须为面板内的四个角之一")
    return dict(label=label,position=position)

def edit(source,target,line,field):
    values=parse(line,target)
    prefix='legend("'+ '", "'.join(IDS[target])+'", '
    new=replace_call(source,prefix,values,field,lambda s:parse(s,target),line_for(target,**values))
    if field=="label":return new,(target+"-label","label",values[field])
    return new,(target,"transform",transform(legend_offset(IDS[target][0],values["position"])))

def targets(svg):
    if "-legend" not in svg:return {}
    tree=ET.fromstring(svg)
    locations={}
    for key,(panel,_) in IDS.items():
        node=tree.find(".//*[@id='"+key+"']")
        if node is not None:
            locations[key]=legend_anchor(panel,node.get("transform"))
    return locations

def legend_anchor(panel,placement):
    for corner in CORNERS:
        x,y=legend_offset(panel,corner)
        if placement==transform((x,y)):return [x+18,y]
    raise DataError("无法核对所存图例的位置")
