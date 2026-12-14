"""The editable figure program, rectangle binding and offline rendering contract."""
from decimal import Decimal, localcontext
from fractions import Fraction
import hashlib
import json
import os
import subprocess
from pathlib import Path
from uuid import uuid4
from .panel_axis import patch_source, only_axis_change, properties
from . import plot_data, runtime_paths


INITIAL = '''panel("A", "observed")
axis("A", "x", 14)
axis("A", "y", 14)
panel("B", "residual")
axis("B", "x", 14)
axis("B", "y", 14)
'''
WIDTH, HEIGHT = 640, 260
TARGETS = {f"{panel}-{axis}": (160+offset, y) for panel,offset in [("A",0),("B",320)] for axis,y in [("x",240),("y",38)]}
IMAGE = plot_data.resolve_spss_runtime()["image"]
LIMITS = ["--rm","--pull","never","-i","--network","none","--read-only","--cap-drop","ALL",
          "--security-opt=no-new-privileges","--user","65534:65534","--memory","128m","--cpus","1","--pids-limit","24"]


def digest(data):
    return hashlib.sha256(data.encode("utf8")).hexdigest()


def runtime():
    return Path(__file__).with_name("panel_renderer.py").read_text(encoding="utf8")


def residuals(rows):
    xs,ys=zip(*((Fraction(x),Fraction(y)) for x,y in rows))
    mx,my=sum(xs)/len(xs),sum(ys)/len(ys)
    centered=[x-mx for x in xs]
    slope=sum(a*(y-my) for a,y in zip(centered,ys))/sum(a*a for a in centered)
    with localcontext() as context:
        context.prec=40
        for x,dx,y in zip(rows,centered,ys):
            value=(y-my)-slope*dx
            yield [x[0],str(Decimal(value.numerator)/Decimal(value.denominator))]


def series(pairs, stats, spec):
    observed=[[str(Decimal(str(x))),str(Decimal(str(y)))] for x,y in pairs]
    residual=list(residuals(observed))
    def label(axis):
        unit=spec[axis+"Unit"]
        return spec[axis]+(f" ({unit})" if unit else "")
    return {"series":{"observed":observed,"residual":residual},
            "labels":{"x":label("x"),"observed":label("y"),"residual":"Residual · "+label("y")}}


def in_box(box, position):
    x,y=position
    return box["x"] <= x <= box["x"]+box["width"] and box["y"] <= y <= box["y"]+box["height"]


def coordinate(value):
    return type(value) in (int,float) and 0<=value<=WIDTH


def validate_box(box):
    if not isinstance(box,dict) or set(box)!={"x","y","width","height"}:
        raise ValueError("圈选矩形无效")
    if not all(map(coordinate,box.values())):
        raise ValueError("圈选坐标无效")
    if box["width"]<=WIDTH*.008 or box["height"]<=HEIGHT*.008:
        raise ValueError("圈选范围过小")
    if box["x"]+box["width"]>WIDTH or box["y"]+box["height"]>HEIGHT:
        raise ValueError("圈选超出图件")


def selection(target, box, locations=None):
    validate_box(box)
    objects=TARGETS if locations is None else locations
    hits=[key for key,point in objects.items() if in_box(box,point)]
    if hits != [target]:raise ValueError("请只圈选一个可编辑对象")


def title_renderer(driver,curves=False,regions=False):
    extension=Path(__file__).with_name("panel_title_renderer.py").read_text(encoding="utf8")
    compiled='__name__ = "archived_panel_renderer"\n'+driver+'\n'+extension+'\nDrawing = title_drawing(Drawing)\n'
    if curves:
        compiled+=Path(__file__).with_name("panel_curve_renderer.py").read_text(encoding="utf8")+'\nET.register_namespace("",SVG_NS)\nDrawing = curve_drawing(Drawing)\n'
    if regions:
        return compiled+Path(__file__).with_name("panel_region_renderer.py").read_text(encoding="utf8")+"\nrun_regions(Drawing)\n"
    return compiled+"main()\n"


def render(driver, source, data):
    name="sciauto-figure-"+uuid4().hex
    rt = runtime_paths.resolve_container_cli(env={"XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR", "")})
    endpoint = rt["endpoint"] or ""
    if not endpoint.startswith(("unix:///", "npipe:////./pipe/")):
        raise ValueError("历史绘图需要可用的本机隔离计算端点")
    flag = "--url" if Path(rt["binary"]).stem.lower() == "podman" else "--host"
    cli = [rt["binary"], flag, endpoint]
    eff_image = IMAGE if IMAGE != plot_data._DEFAULT_IMAGE else plot_data.resolve_spss_runtime()["image"]
    cmd=cli+["run","--name",name,*LIMITS,"--entrypoint","python3",eff_image,"-I","-B","-c",driver]
    payload=json.dumps({"source":source,"data":data},allow_nan=False).encode()
    try:result=subprocess.run(cmd,input=payload,capture_output=True,timeout=45)
    except subprocess.TimeoutExpired as error:
        subprocess.run(cli+["rm","-f",name],capture_output=True,timeout=15)
        raise ValueError("限时绘图超时") from error
    if result.returncode:raise ValueError("断网绘图容器未成功完成")
    return json.loads(result.stdout)


def only_font(before, after, target, size):
    only_axis_change(before,after,target,"size",size)
