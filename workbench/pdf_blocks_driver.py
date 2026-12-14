"""Extract numbered physical text blocks and viewport coordinates from one PDF page."""
import base64
import json
import math
import subprocess
import sys
from xml.etree import ElementTree


def block_value(block, width, height):
    lines = [" ".join(word.text or "" for word in line.findall("{*}word"))
             for line in block.findall("{*}line")]
    top, bottom = (float(block.attrib[k]) for k in ("yMin", "yMax"))
    left, right = (float(block.attrib[k]) for k in ("xMin", "xMax"))
    if not all(map(math.isfinite, (top, bottom, left, right))) or min(bottom-top, right-left) <= 0:
        raise ValueError("PDF 文字块坐标无效")
    return dict(text=" ".join(lines).strip(), top=top, height=bottom-top, box=[left/width, top/height, right/width, bottom/height])


def extract(args):
    page = str(args["page"])
    data = base64.b64decode(args["data"], validate=True)
    result = subprocess.run(["pdftotext", "-cropbox", "-f", page, "-l", page, "-bbox-layout", "-", "-"],
                            input=data, capture_output=True, check=True, timeout=55)
    if len(result.stdout) > 4 << 20:
        raise ValueError("该页文字层超出索引上限")
    element = ElementTree.fromstring(result.stdout).find(".//{*}page")
    if element is None:
        raise ValueError("PDF 中找不到指定页")
    width, height = (float(element.attrib[k]) for k in ("width", "height"))
    if not all(math.isfinite(n) and n > 0 for n in (width, height)):
        raise ValueError("PDF 页面尺寸无效")
    blocks = [block_value(el, width, height) for el in element.iterfind(".//{*}block")]
    blocks = [entry for entry in blocks if entry["text"]]
    if not blocks:
        raise ValueError("本页没有可定位的文字层，请选择有文字的出版页")
    return {"blocks": blocks}


if __name__ == "__main__":
    try:
        output = extract(json.load(sys.stdin)[1])
    except (ValueError, ElementTree.ParseError, subprocess.SubprocessError) as error:
        output = {"failure": str(error) if isinstance(error, ValueError) else "无法读取 PDF 文字层"}
    print(json.dumps(output))
