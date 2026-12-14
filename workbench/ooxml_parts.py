"""Resolve names and presentation order through the package's internal relationships."""
import posixpath
import xml.etree.ElementTree as ET

from .plot_data import DataError


MAX_SHEETS = 256
MAX_RELATIONSHIPS = 4096
MAX_NODES = 1_000_000
MAX_CELLS = 250_000
MAX_OUTPUT_CHARS = 8 << 20
MAX_GRID = 1_000_000


class WorkbookBudget:
    def __init__(self,archive_budget):
        self.archive = archive_budget
        self.nodes = MAX_NODES
        self.cells = MAX_CELLS
        self.chars = MAX_OUTPUT_CHARS

    def charge_output(self,entry):
        self.chars -= sum(len(x) for x in entry.values() if isinstance(x,str))
        if self.chars < 0:
            raise DataError("Excel 工作簿累计输出文本超限")


class BoundedTree(ET.TreeBuilder):
    def __init__(self,budget):
        super().__init__()
        self.budget = budget
        self.level = 0

    def start(self,tag,attrs):
        self.budget.nodes -= 1
        self.level += 1
        if self.budget.nodes < 0 or self.level > 128:
            raise DataError("Excel 工作簿 XML 节点或深度超限")
        return super().start(tag,attrs)

    def end(self,tag):
        self.level -= 1
        return super().end(tag)

    def doctype(self,*unused):
        raise DataError("Excel XML 不支持 DTD")


def xml_part(archive, name, budget=None):
    try:
        entry=archive.getinfo(name)
        if entry.file_size>32*1024*1024:
            raise DataError("Office XML 部件超过 32 MiB")
        if budget is None:
            return ET.fromstring(archive.read(entry))
        parser = ET.XMLParser(target=BoundedTree(budget))
        with archive.open(entry) as source:
            for chunk in budget.archive.chunks(source,32<<20):
                parser.feed(chunk)
        return parser.close()
    except (KeyError,ET.ParseError) as error:
        raise DataError("Office 文件缺少有效部件："+name) from error


def ordered_parts(archive, main, element, directory, budget=None):
    root=xml_part(archive,main,budget)
    parents=posixpath.dirname(main)
    rel_file=posixpath.join(parents,"_rels",posixpath.basename(main)+".rels")
    items=list(root.iterfind(".//{*}"+element))
    if budget and len(items) > MAX_SHEETS:
        raise DataError("Excel 工作表数超限")
    available={n for n in archive.namelist() if n.startswith(directory+"/") and n.endswith(".xml") and "/" not in n[len(directory)+1:]}
    if rel_file not in archive.namelist():
        if len(items)==len(available)==1:
            return [(items[0],available.pop())]
        raise DataError("Office 文件缺少工作表或幻灯片关系表")
    rels={}
    relationships = xml_part(archive,rel_file,budget)
    if budget and len(relationships)>MAX_RELATIONSHIPS:
        raise DataError("Excel 工作簿关系数超限")
    for r in relationships:
        if r.get("TargetMode")=="External":continue
        if budget and r.get("Id") in rels:
            raise DataError("Excel 关系 ID 重复")
        target=r.get("Target","")
        rels[r.get("Id")]=posixpath.normpath(posixpath.join(parents,target)).lstrip("/")
    out=[]
    seen=set()
    for item in items:
        rid=next((value for key,value in item.attrib.items() if key.endswith("}id")),None)
        part=rels.get(rid)
        if part not in available:raise DataError("Office 部件关系无效："+str(rid))
        if budget and part in seen:
            raise DataError("Excel 工作表关系目标重复")
        seen.add(part)
        out.append((item,part))
    return out
