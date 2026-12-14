"""Bind rectangular panel annotations to a version, a scientific scale or a figure placement."""
import ast
import json
from decimal import Decimal
from xml.etree import ElementTree as ET
from . import panel_curve, panel_legend
from .panel_axis import drawing_call
from .panel_region_renderer import apply_region, group

IDS = {"A-region":"A", "B-region":"B"}
FIELDS = ("scale","layout")


def offsets(svg):
    tree = ET.fromstring(svg)
    def offset(name, dx):
        transform = group(tree,name).get("transform")
        if transform is None:
            return 0
        if transform != f"translate({dx} 0)":
            raise ValueError("无法核对面板布局")
        return dx
    return {"A":offset("A",320), "B":offset("B",-320)}


def locations(svg, axes):
    dx = offsets(svg)
    def shift(key, xy):
        return [xy[0]+dx[key[0]], xy[1]]
    bounds = {key:[left+dx[name],left+dx[name]+320] for (key,name),left in zip(IDS.items(),(0,320))}
    return dict(regionBounds=bounds, axisTargets={k:shift(k,p) for k,p in axes.items()},
                legendTargets={k:shift(k,p) for k,p in panel_legend.targets(svg).items()},
                curveTargets={k:[shift(k,p) for p in line] for k,line in panel_curve.targets(svg).items()})


def confirm(bounds, box, target, choice):
    left, right = box["x"], box["x"]+box["width"]
    hits = [k for k,(lo,hi) in bounds.items() if max(left,lo) < min(right,hi)]
    if target not in hits:
        raise ValueError("目标面板不在所圈区域")
    if len(hits)>1 and choice!=target:
        raise ValueError("选区跨面板，请明确选择目标面板")
    return hits


def supported_number(value):
    return value.is_finite() and abs(value)<=10**9 and value.as_tuple().exponent>=-8


def validate_scale(args):
    if len(args)!=3 or any(type(a) not in (float,int) for a in args):
        raise ValueError("请指定纵轴的最小值、最大值和间隔")
    values = [Decimal(str(v)) for v in args]
    if not all(map(supported_number,values)):
        raise ValueError("刻度值超出支持的数值范围")
    low,high,step=values
    if high<=low or step<=0:
        raise ValueError("刻度上限必须大于下限且间隔为正")
    count=(high-low)/step
    if count!=int(count) or not 1<=count<=20:
        raise ValueError("请用等距刻度将范围分为 1 至 20 段")


def parse(line, target, field):
    call = drawing_call(line, "region")
    args = [ast.literal_eval(node) for node in call.args]
    if call.keywords or args[:2] != [IDS[target],field]:
        raise ValueError("绘图语句未指向所选面板和修改项")
    values = args[2:]
    if field=="scale":
        validate_scale(values)
    elif field!="layout" or values not in (["left"],["right"]):
        raise ValueError("请选择面板在左侧或右侧")
    return values


def placement(panel,side,old,new):
    swapped = (panel=="A") != (side=="left")
    if swapped==bool(old):
        raise ValueError("面板已在所选位置")
    return new if swapped else ""


def edit(source, target, line, field):
    values = parse(line,target,field)
    panel = IDS[target]
    prefix = f'region("{panel}", "scale",'
    if field=="layout":
        prefixes = tuple(f'region("{p}", "layout",' for p in IDS.values())
    else:
        prefixes = (prefix,)
    old = [s for s in source.splitlines() if s.startswith(prefixes)]
    new = "region("+", ".join(json.dumps(v) for v in [panel,field,*values])+")"
    if field=="layout":
        new = placement(panel,values[0],old,new)
    elif old and parse(old[0],target,field)==values:
        raise ValueError("所选刻度未变化")
    lines = [s for s in source.splitlines() if s not in old]
    if new:
        lines.append(new)
    return "\n".join(lines)+"\n", (target,field,values)


def check(before, after, target, field, values):
    tree = ET.fromstring(before)
    apply_region(tree, IDS[target], field, values)
    expected = ET.canonicalize(ET.tostring(tree,encoding="unicode"),rewrite_prefixes=True)
    if expected!=ET.canonicalize(after,rewrite_prefixes=True):
        raise ValueError("面板重绘改变了所选范围外的图元")

