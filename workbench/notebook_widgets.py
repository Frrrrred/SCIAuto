"""Notebook widget bindings, validated comm requests and portable saved state."""
import hashlib
import keyword

from .plot_data import DataError
from .project import Busy

MIME = "application/vnd.jupyter.widget-state+json"
TRAIT = {"DropdownModel":"index","IntSliderModel":"value"}


def snapshot(cell):
    return cell["metadata"].get("sciauto",{}).get("widgets",{})


def writable(control):
    return control["type"] in TRAIT and not control["disabled"]


def in_bounds(control,value):
    if type(value) is not int:
        return False
    if control["type"]=="DropdownModel":
        return 0 <= value < len(control["options"])
    return control["step"]>0 and control["min"]<=value<=control["max"] and (value-control["min"])%control["step"]==0


def update(cell,args,epoch):
    meta=cell["metadata"].get("sciauto",{})
    if meta.get("widgetStale") or args["epoch"]!=epoch or meta.get("epoch")!=epoch:
        raise Busy("此控件属于此前的内核，请重新运行单元")
    controls=snapshot(cell).get("controls",[])
    item=next((c for c in controls if c["id"]==args["model"]),None)
    if not item or not writable(item) or not in_bounds(item,args["value"]):
        raise DataError("所选控件或控件值无效")
    return dict(op="widget",target=item["id"],name=item["name"],trait=TRAIT[item["type"]],value=args["value"],
                ids=[c["id"] for c in controls],count=cell["execution_count"],expected=item)


def selection_lines(control):
    name=control["name"]
    if not name.isidentifier() or keyword.iskeyword(name) or name.startswith("_"):
        raise DataError("控件变量名无效")
    kind=control["type"]
    if kind not in TRAIT:
        return []
    value=control["value"]
    if kind=="DropdownModel" and value is None:
        return [f"{name}.index = None"]
    if type(value) is not int:
        raise DataError("保存的控件值无效")
    lines=[]
    if kind=="DropdownModel":
        lines.append(f"if list({name}._options_labels) != {control['options']!r}: raise ValueError('Widget 选项已改变')")
    lines.append(f"{name}.{TRAIT[kind]} = {value}")
    return lines


def parameters(cell):
    lines=[line for control in snapshot(cell).get("controls",[]) for line in selection_lines(control)]
    return "\n".join(lines)


def execution(cell):
    settings=parameters(cell)
    if not settings:
        return cell["source"]
    return dict(op="restore",source=cell["source"],settings=settings)


def parameter_cell(cell,code):
    key=hashlib.sha256(("widget-parameters:"+cell["id"]).encode()).hexdigest()[:32]
    return dict(id=key,cell_type="code",metadata={"sciauto":{"widgetParametersFor":cell["id"]}},
                source="# SCIAuto · 恢复已保存的控件参数\n"+code,
                outputs=cell["metadata"]["sciauto"].get("widgetOutput",[]),execution_count=None)


def portable(cells):
    models={}
    result=[]
    for cell in cells:
        models.update(snapshot(cell).get("models",{}))
        result.append(cell)
        code=parameters(cell)
        if code:
            result.append(parameter_cell(cell,code))
    metadata={MIME:dict(version_major=2,version_minor=0,state=models)} if models else {}
    return result,metadata


def live_ids(cells,epoch):
    return list(dict.fromkeys(control["id"] for cell in cells
                if cell["metadata"].get("sciauto",{}).get("epoch")==epoch
                for control in snapshot(cell).get("controls",[])))


def model_refs(value):
    if isinstance(value,str):
        if value.startswith("IPY_MODEL_"):
            yield value[10:]
    elif isinstance(value,(list,dict)):
        for item in value.values() if isinstance(value,dict) else value:
            yield from model_refs(item)


def dependencies(controls,models):
    needed=[c["id"] for c in controls]
    found={}
    while needed:
        key=needed.pop()
        if key in models and key not in found:
            found[key]=models[key]
            needed.extend(model_refs(models[key]["state"]))
    return found


def refresh_binding(meta,controls,models,intent):
    previous=meta["widgets"]["controls"]
    if any(c["id"] not in controls for c in previous):
        meta["widgetStale"]=True
        return
    current=[controls[c["id"]] for c in previous]
    meta["widgets"]=dict(controls=current,models=dependencies(current,models))
    meta["widgetEvent"]=intent


def finish(cells,args,result):
    cell=next(c for c in cells if c["id"]==args["cell"])
    source=cell["metadata"]["sciauto"]
    if result["status"] not in ("ok","error"):
        source["widgetStale"]=True
        return
    widget=result["widgets"]
    controls={c["id"]:c for c in widget["controls"]}
    for item in cells:
        meta=item["metadata"].get("sciauto",{})
        if meta.get("epoch")==source["epoch"] and meta.get("widgets"):
            refresh_binding(meta,controls,widget["models"],args["intent"])
    source["widgetOutput"]=result["outputs"]
