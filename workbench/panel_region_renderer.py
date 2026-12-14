"""Replayable scale and placement for a two-panel SVG. This file is archived with each edited version."""
from decimal import Decimal
import json
import sys
from xml.etree import ElementTree as ET

NS = "{http://www.w3.org/2000/svg}"


def group(tree, panel):
    return tree.find(".//*[@id='panel-" + panel + "']")


def place_panels(tree, panel, side):
    swapped = (panel == "A") != (side == "left")
    for name, dx in (("A", 320), ("B", -320)):
        node = group(tree, name)
        if swapped:
            node.set("transform", f"translate({dx} 0)")
        else:
            node.attrib.pop("transform", None)


def ordinate(value, low, high):
    return 186 - (value - low) * 120 / (high - low)


def set_marker_y(node, y):
    if node.tag == NS+"circle":
        node.set("cy", f"{y:.5f}")
        return node.get("cx")
    half = Decimal(node.get("width")) / 2
    node.set("y", f"{y - Decimal(node.get('height')) / 2:.5f}")
    return f"{Decimal(node.get('x')) + half:.5f}"


def place_points(node, low, high):
    vertices = []
    for marker in node:
        title = marker.find(NS+"title")
        if title is None:
            continue
        y = Decimal(title.text.rsplit(",", 1)[1].strip())
        if not low <= y <= high:
            raise ValueError("所选刻度范围未覆盖所有数据点")
        cy = ordinate(y, low, high)
        vertices.append(f"{set_marker_y(marker, cy)},{cy:.5f}")
    curve = node.find(NS+"polyline")
    if curve is not None:
        curve.set("points", " ".join(vertices))


def tick_text(value):
    plain = format(value.normalize(),"f")
    coefficient, exponent = format(value.normalize(),"E").split("E")
    scientific = f"{coefficient}e{int(exponent)}"
    return min((plain,scientific),key=len)


def tick_labels(ticks,x,values,step):
    labels = [tick_text(value) for value in values]
    if max(map(len,labels))<=6:
        return labels
    caption = ET.SubElement(ticks, NS+"text", {"x":str(x-8),"y":"19","font-size":"9","font-family":"monospace"})
    caption.text = f"y = {tick_text(values[0])} + k × {tick_text(step)}"
    return [str(i) for i in range(len(values))]


def show_tick(i, count):
    if count<=12 or i==count:
        return True
    return i%2==0 and i<=count-2


def scale_ticks(node, panel, low, high, step):
    key = panel + "-y-ticks"
    previous = node.find("./*[@id='"+key+"']")
    if previous is not None:
        node.remove(previous)
    ticks = ET.SubElement(node, NS+"g", {"id":key})
    x = 42 if panel == "A" else 362
    count=int((high-low)/step)
    values=[low+i*step for i in range(count+1)]
    labels=tick_labels(ticks,x,values,step)
    for i,value in enumerate(values):
        y = ordinate(value, low, high)
        mark=ET.SubElement(ticks, NS+"path", {"d":f"M{x-4} {y:.5f}h4","stroke":"#506478"})
        ET.SubElement(mark,NS+"title").text=format(value.normalize(),"f")
        if show_tick(i,count):
            label = ET.SubElement(ticks, NS+"text", {"x":str(x-7),"y":f"{y+3:.5f}","font-size":"9","font-family":"monospace","text-anchor":"end"})
            label.text = labels[i]


def apply_region(tree, panel, field, args):
    if field == "layout":
        place_panels(tree, panel, args[0])
        return
    low, high, step = map(lambda n: Decimal(str(n)), args)
    node = group(tree, panel)
    place_points(node, low, high)
    scale_ticks(node, panel, low, high, step)


def run_regions(drawing_type):
    job = json.load(sys.stdin)
    drawing = drawing_type(job["data"])
    regions = []
    def region(panel, field, *args):
        regions.append((panel, field, args))
    bindings = {"panel":drawing.panel, "axis":drawing.axis, "region":region}
    if hasattr(drawing, "legend"):
        bindings["legend"] = drawing.legend
    exec(compile(job["source"],"figure.py","exec"), {"__builtins__":{}, **bindings})
    tree = ET.fromstring(drawing.render())
    for args in regions:
        apply_region(tree, *args)
    ET.register_namespace("", NS[1:-1])
    print(json.dumps({"svg": ET.tostring(tree,encoding="unicode"), "python": sys.version.split()[0]}))

