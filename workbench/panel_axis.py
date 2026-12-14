"""Editable properties of one identified axis title. Model text is parsed, never executed."""
import ast
import json
from xml.etree import ElementTree as ET

from .plot_data import DataError

FIELDS=("size","label","style")
ATTRS={"size":"font-size","style":"font-style","transform":"transform"}

def valid_label(value):
    return isinstance(value,str) and 0<len(value)<=96 and value.isprintable() and bool(value.strip())

def literal(node):
    if not isinstance(node,ast.Constant):
        raise DataError("轴标题语句仅接受字面值")
    return node.value

def options(call):
    values={"label":None,"style":"normal"}
    seen=set()
    for key in call.keywords:
        if key.arg not in values or key.arg in seen:
            raise DataError("轴标题选项无效或重复")
        seen.add(key.arg)
        value=literal(key.value)
        if key.arg=="label" and not valid_label(value):
            raise DataError("轴标题请输入 1 至 96 个可显示字符")
        values[key.arg]=value
    if values["style"] not in ("normal","italic"):
        raise DataError("字形可设为常规或斜体")
    return values

def drawing_call(line,name):
    if not isinstance(line,str) or len(line)>512:
        raise DataError("轴标题绘图语句无效")
    try:
        call=ast.parse(line.strip(),mode="eval").body
    except (SyntaxError,ValueError) as error:
        raise DataError("轴标题绘图语句语法错误") from error
    if not isinstance(call,ast.Call) or not isinstance(call.func,ast.Name) or call.func.id!=name:
        raise DataError("请只修改所选对象的绘图语句")
    return call

def properties(line,target):
    call=drawing_call(line,"axis")
    if len(call.args)!=3:raise DataError("axis 需要面板、轴和字号")
    panel,axis,size=map(literal,call.args)
    if [panel,axis]!=target.split("-"):raise DataError("绘图语句未指向所选轴")
    if type(size) is not int or not 6<=size<=48:raise DataError("轴标题字号范围为 6–48")
    return dict(size=size,**options(call))

def source_line(target,values):
    args=[*map(json.dumps,target.split("-")),str(values["size"])]
    for field,default in (("label",None),("style","normal")):
        if values[field]!=default:
            args.append(field+"="+json.dumps(values[field],ensure_ascii=False))
    return "axis("+", ".join(args)+")"

def replace_call(source,prefix,new,field,parse,canonical):
    parts=source.splitlines()
    indices=[i for i,s in enumerate(parts) if s.startswith(prefix)]
    if len(indices)!=1:raise DataError("绘图语句未唯一定位")
    i=indices[0]
    old=parse(parts[i])
    if {k for k in new if old[k]!=new[k]}!={field}:raise DataError("请只修改选定的属性")
    parts[i]=canonical
    return "\n".join(parts)+"\n"


def patch_source(source,target,line,field="size"):
    new=properties(line,target)
    if field=="label" and new[field] is None:raise DataError("请填写新标题")
    prefix='axis("'+target[0]+'", "'+target[2]+'", '
    return replace_call(source,prefix,new,field,lambda s:properties(s,target),source_line(target,new))

def node_value(node,field):
    if field=="label":return node.text
    return node.get(ATTRS[field],"normal" if field=="style" else "")

def restore_value(node,previous,field):
    if field=="label":
        node.text=previous.text
    else:
        key=ATTRS[field]
        if key in previous.attrib:node.set(key,previous.get(key))
        else:node.attrib.pop(key,None)

def only_axis_change(before,after,target,field,value):
    old,new=map(ET.fromstring,(before,after))
    query=".//*[@id='"+target+"']"
    previous,node=old.find(query),new.find(query)
    if node is None or previous is None:raise DataError("重绘后无法定位图件对象")
    if node_value(node,field)!=str(value) or node_value(node,field)==node_value(previous,field):
        raise DataError("重绘后的选定属性不符")
    restore_value(node,previous,field)
    if ET.tostring(new)!=ET.tostring(old):raise DataError("重绘改变了其他图件内容")
