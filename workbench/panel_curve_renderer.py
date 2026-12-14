"""Versioned display styles for the curves emitted by the archived plot renderer."""
from decimal import Decimal
from xml.etree import ElementTree as ET

SVG_NS="http://www.w3.org/2000/svg"
DEFAULTS={"line":"solid","color":"#28668c","marker":"circle"}


def element(tree,key):
    node=tree.find(".//*[@id='"+key+"']")
    if node is None:raise ValueError("图件缺少系列对象 "+key)
    return node


def set_dash(node,value):
    if value=="solid":node.attrib.pop("stroke-dasharray",None)
    else:node.set("stroke-dasharray","6 3")


def set_shape(node,shape,coords):
    if shape=="square":tag="rect"
    else:tag="circle"
    if node.tag=="{"+SVG_NS+"}"+tag:return
    if "r" in node.attrib:radius=Decimal(node.get("r"))
    else:radius=Decimal(node.get("width"))/2
    for key in ("cx","cy","r","x","y","width","height"):node.attrib.pop(key,None)
    x,y=coords
    if tag=="rect":
        node.attrib.update(x=str(Decimal(x)-radius),y=str(Decimal(y)-radius),width=str(2*radius),height=str(2*radius))
    else:node.attrib.update(cx=x,cy=y,r=format(radius,"f"))
    node.tag="{"+SVG_NS+"}"+tag


def apply_style(tree,panel,series,field,value):
    key=panel+"-"+series
    curve=element(tree,key+"-curve")
    swatch=element(tree,key+"-legend")
    line,symbol=list(swatch)[:2]
    if field=="line":
        for path in (curve,line):set_dash(path,value)
        return
    coords=[v.split(",") for v in curve.get("points").split()]
    by_id={node.get("id"):node for node in element(tree,"panel-"+panel)}
    points=[by_id[f"{panel}-p{i}"] for i in range(1,len(coords)+1)]
    if field=="color":
        for path in (curve,line):path.set("stroke",value)
        for node in [*points,symbol]:node.set("fill",value)
        return
    for node,xy in zip([*points,symbol],[*coords,["8","0"]],strict=True):set_shape(node,value,xy)


def curve_drawing(base):
    class SeriesDrawing(base):
        def __init__(self,values):
            super().__init__(values)
            self.styles={}

        def panel(self,name,series,**style):
            super().panel(name,series)
            self.styles[name,series]=style

        def render(self):
            original=super().render()
            tree=ET.fromstring(original)
            for (panel,series),style in self.styles.items():
                for key,value in style.items():apply_style(tree,panel,series,key,value)
            return ET.tostring(tree,encoding="unicode")
    return SeriesDrawing
