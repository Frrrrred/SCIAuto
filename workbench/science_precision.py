"""Deep science precision tools: persistent Jupyter kernel + Widget bridge, raw IEEE-754 Excel/table precision audit, editable draw.io diagram generator, and selective panel redraw."""
from decimal import Decimal
import html
import io
import json
import os
from pathlib import Path
import re
import subprocess
import shutil
import tempfile
from threading import Lock
from uuid import NAMESPACE_URL, uuid4, uuid5
import xml.etree.ElementTree as ET
import zipfile

from . import agent_tools, table_formats
from .ooxml_parts import ordered_parts, xml_part

TOOLPACK = "deep_science"

LABELS = {
    "sciauto_persistent_notebook_cell": "运行工程持久内核与 Widget 单元",
    "sciauto_inspect_table_precision": "核查表格原始 IEEE-754 全精度与公式",
    "sciauto_drawio_diagram": "生成可编辑 draw.io 科研图并导出 SVG",
    "sciauto_panel_redraw": "按框选面板或局部对象重绘 SVG 图件",
}

_obj_schema = agent_tools._obj_schema
_s, _i, _n, _b, _arr, _sub_obj = agent_tools._s, agent_tools._i, agent_tools._n, agent_tools._b, agent_tools._arr, agent_tools._sub_obj

SCHEMAS = [
    _obj_schema("sciauto_persistent_notebook_cell",
                "Execute Python code inside the project's persistent live kernel (preserving in-memory variables across turns, syncing interactive SCIAUTO_WIDGETS controls, and recording cells into a workspace .ipynb notebook).",
                {"notebook_path": _s("Workspace-relative .ipynb path."), "code": _s("Python code cell to run in the persistent kernel."),
                 "markdown": _s("Optional Markdown header cell."),
                 "widgets": {"type": "object", "description": "Optional interactive widget key-value controls injected into SCIAUTO_WIDGETS."},
                 "reset_kernel": _b("Restart the persistent project kernel before running."), "timeout_sec": _i("Timeout in seconds (1..120).")},
                required=("notebook_path", "code")),
    _obj_schema("sciauto_inspect_table_precision",
                "Read raw IEEE-754 floating-point values, Excel formulas (<f>), and display number formats from .xlsx, .csv, .tsv, .sav or .zsav files, flagging cells where display rounding masks precision differences (e.g. 0.060000 shown as 0.1).",
                {"path": _s("Workspace-relative spreadsheet/table path (.xlsx, .csv, .tsv, .sav, .zsav)."),
                 "display_decimals": _i("Optional preview decimals for CSV/TSV only.", minimum=0, maximum=15),
                 "max_cells": _i("Maximum inspected cells per sheet (default 200).")},
                required=("path",)),
    _obj_schema("sciauto_drawio_diagram",
                "Create an editable diagrams.net / draw.io (.drawio mxGraphModel XML) scientific roadmap, architecture, or mechanism diagram, and export a publication-ready SVG registered in Studio Figures.",
                {"path": _s("Workspace-relative .drawio output path."), "title": _s("Diagram title."),
                 "direction": _s("Layout direction ('LR' or 'TB').", enum=["LR", "TB"]),
                 "nodes": _arr(_sub_obj({"id": _s(), "label": _s(), "fill": _s(), "stroke": _s()}, ("id", "label"))),
                 "edges": _arr(_sub_obj({"source": _s(), "target": _s(), "label": _s()}, ("source", "target")))},
                required=("path", "nodes")),
    _obj_schema("sciauto_panel_redraw",
                "Selectively redraw a specific panel, curve, or region inside a workspace SVG figure (by target_id or bounding box) while preserving all unselected panels byte-for-byte.",
                {"path": _s("Workspace-relative .svg figure path."), "target_id": _s("Target SVG element or panel group id."),
                 "box": _sub_obj({"x": _n(), "y": _n(), "width": _n(), "height": _n()}, ("x", "y", "width", "height")),
                 "changes": _sub_obj({"stroke": _s(), "fill": _s(), "stroke_width": _s(), "opacity": _s(), "font_size": _s(), "transform": _s(),
                                      "label_replace": _sub_obj({"from": _s(), "to": _s()}, ("from", "to"))}),
                 "note": _s("Scientific redraw rationale recorded in figure history.")},
                required=("path", "changes")),
]


# ---------------------------------------------------------------------------
# 1. Persistent Project Python Kernel + Interactive Widget Bridge
# ---------------------------------------------------------------------------
_KERNEL_LOCK = Lock()
_KERNELS = {}


def shutdown_persistent_kernels():
    with _KERNEL_LOCK:
        for key, kernel in list(_KERNELS.items()):
            kernel.close()
            del _KERNELS[key]


def _agent_cell(ctx, root, args):
    from .interactive_kernel import Kernel, security_epoch
    from .event_log import get_workspace_guard_lock

    guard = ctx.guard
    guard()
    code = args["code"]
    parameters = args.get("widgets") or {}
    if parameters:
        code = "globals().setdefault('SCIAUTO_WIDGETS', {}).update(" + repr(parameters) + ")\n" + code
    panel = getattr(ctx, "panel_notebook", None)
    timeout = args.get("timeout_sec", 95)
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise ValueError("Notebook timeout must be 1 to 120 seconds")
    if panel:
        identity={k:getattr(ctx,k+"_id","") for k in ("chat","job","call")}
        cell = panel(code=code, reset=bool(args.get("reset_kernel")), job_guard=guard, timeout=timeout, **(identity if identity["call"] else {}))
        outputs, count = cell["outputs"], cell["execution_count"]
    else:
        if getattr(ctx, "from_model_turn", False) or getattr(ctx, "lease", None) is not None:
            raise PermissionError("持久 Notebook 需要当前工程租约绑定的隔离面板")
        # Standalone tool callers still use a root-read-only offline Jupyter kernel.
        key = str(root.resolve()).casefold()
        with get_workspace_guard_lock(root), _KERNEL_LOCK:
            epoch = security_epoch(root)
            kernel = _KERNELS.get(key)
            if kernel and (kernel.security_epoch != epoch or args.get("reset_kernel")
                           or (kernel.process and kernel.process.poll() is not None)):
                kernel.close()
                del _KERNELS[key]
                kernel = None
            if kernel is None:
                kernel = Kernel()
                kernel.bind(root, epoch)
                _KERNELS[key] = kernel
            try:
                result = kernel.execute(code, guard, timeout=timeout)
            except BaseException:
                kernel.close()
                del _KERNELS[key]
                raise
            finally:
                kernel.executing.clear()
            outputs, count = result["outputs"], result["count"]
    stdout = "".join(o.get("text","") for o in outputs if o.get("name")=="stdout")
    stderr = "".join(o.get("text","") for o in outputs if o.get("name")=="stderr")
    errors = [o for o in outputs if o.get("output_type")=="error"]
    stderr += "\n".join(o.get("evalue","") for o in errors)
    return {"ok": not errors, "executionCount":count, "outputs":outputs, "stdout":stdout,
            "stderr":stderr, "widgets":parameters, **({k:cell[k] for k in ("syncState","capacityFull","intent") if k in cell} if panel else {})}


def _tool_persistent_notebook_cell(ctx, args):
    nb_path = args["notebook_path"]
    if not nb_path.lower().endswith(".ipynb"):
        nb_path += ".ipynb"
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, nb_path)
    root = Path(ctx.project_path).resolve()
    before_svgs = agent_tools._snapshot_svgs(root)
    res = _agent_cell(ctx, root, args)
    figures = agent_tools._collect_new_svgs(ctx, root, before_svgs)

    if target.is_file():
        nb = json.loads(target.read_text("utf-8"))
    else:
        nb = {
            "cells": [],
            "metadata": {"kernelspec": {"display_name": "Python 3 (Persistent)", "language": "python", "name": "python3"}},
            "nbformat": 4,
            "nbformat_minor": 5,
        }
    md = (args.get("markdown") or "").strip()
    if md:
        nb["cells"].append({"cell_type": "markdown", "metadata": {}, "source": [line + "\n" for line in md.splitlines()]})
    outputs = res["outputs"]
    nb["cells"].append(
        {
            "cell_type": "code",
            "execution_count": res["executionCount"],
            "metadata": {"sciautoWidgets": res.get("widgets", {})},
            "outputs": outputs,
            "source": [line + "\n" for line in args["code"].splitlines()],
        }
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(nb, ensure_ascii=False, indent=2)
    before = target.read_bytes() if target.is_file() else b""
    after = serialized.encode("utf-8")
    from tempfile import NamedTemporaryFile
    ctx.guard()
    with NamedTemporaryFile(dir=target.parent, delete=False) as staged:
        tmp = Path(staged.name)
    try:
        tmp.write_bytes(after)
        ctx.guard()
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    agent_tools._record_file_change(ctx, rel_posix, target, before, after)
    ctx.notebooks[target.name] = serialized
    return {
        "ok": bool(res.get("ok")),
        "notebook": rel_posix,
        **{k:res[k] for k in ("syncState","capacityFull","intent") if k in res},
        "executionCount": res["executionCount"],
        "stdout": res.get("stdout", ""),
        "stderr": res.get("stderr", ""),
        "widgets": res.get("widgets", {}),
        "variables": res.get("variables", []),
        "figures": figures,
    }


# ---------------------------------------------------------------------------
# 2. Raw IEEE-754 Spreadsheet Precision & Formula Inspector
# ---------------------------------------------------------------------------
_BUILTIN_NUMFMTS = {
    0: 'General',
    1: '0',
    2: '0.00',
    3: '#,##0',
    4: '#,##0.00',
    5: '"$"#,##0_);("$"#,##0)',
    6: '"$"#,##0_);[Red]("$"#,##0)',
    7: '"$"#,##0.00_);("$"#,##0.00)',
    8: '"$"#,##0.00_);[Red]("$"#,##0.00)',
    9: '0%',
    10: '0.00%',
    11: '0.00E+00',
    12: '# ?/?',
    13: '# ??/??',
    14: 'mm-dd-yy',
    15: 'd-mmm-yy',
    16: 'd-mmm',
    17: 'mmm-yy',
    18: 'h:mm AM/PM',
    19: 'h:mm:ss AM/PM',
    20: 'h:mm',
    21: 'h:mm:ss',
    22: 'm/d/yy h:mm',
    37: '#,##0_);(#,##0)',
    38: '#,##0_);[Red](#,##0)',
    39: '#,##0.00_);(#,##0.00)',
    40: '#,##0.00_);[Red](#,##0.00)',
    41: '_(* #,##0_);_(* \\(#,##0\\);_(* "-"_);_(@_)',
    42: '_("$"* #,##0_);_("$"* \\(#,##0\\);_("$"* "-"_);_(@_)',
    43: '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)',
    44: '_("$"* #,##0.00_)_("$"* \\(#,##0.00\\)_("$"* "-"??_)_(@_)',
    45: 'mm:ss',
    46: '[h]:mm:ss',
    47: 'mmss.0',
    48: '##0.0E+0',
    49: '@',
}


def _simulate_excel_display(num_val,fmt_code):
    result=table_formats.decimal_text(num_val,fmt_code)
    if result is None:return None
    text,value=result
    return text,float(value) if value is not None else None


class _XlsxReader:
    """Keep workbook-wide limits and lookups separate from sheet-local formula origins."""

    def __init__(self, archive, budget):
        self.archive = archive
        self.budget = budget
        self.warnings = []
        self.strings = []
        self.formats = ["General"]
        names = set(archive.namelist())
        if len(names) != len(archive.infolist()):
            raise ValueError("Excel 工作簿包含重复部件")
        if "xl/sharedStrings.xml" in names:
            strings = xml_part(archive, "xl/sharedStrings.xml", budget)
            ns = self._namespace(strings, "sst")
            self.strings = [self._string(si) for si in strings.iterfind(ns + "si")]
        if "xl/styles.xml" in names:
            self.formats = self._formats(xml_part(archive, "xl/styles.xml", budget))

    @staticmethod
    def _namespace(root, expected):
        uri, separator, name = root.tag.rpartition("}")
        if name != expected:
            raise ValueError(f"Excel {expected} 部件无效")
        return uri + separator

    @staticmethod
    def _string(container):
        if container is None:
            return ""
        # Only text and rich-text runs contribute. Phonetic guides are annotations.
        ns = container.tag[:-2]  # Both <si> and <is> have a two-letter local name.
        text = []
        for child in container:
            if child.tag == ns + "t":
                text.append(child.text or "")
            elif child.tag == ns + "r":
                text.append(child.findtext(ns + "t", ""))
        return "".join(text)

    @classmethod
    def _formats(cls, styles):
        # Differential formats under dxfs belong to conditional rules, not base cell styles.
        ns = cls._namespace(styles, "styleSheet")
        formats = dict(_BUILTIN_NUMFMTS)
        for fmt in styles.iterfind(f"{ns}numFmts/{ns}numFmt"):
            if fmt.get("numFmtId") is None or fmt.get("formatCode") is None:
                raise ValueError("Excel 数字格式定义无效")
            formats[int(fmt.get("numFmtId"))] = fmt.get("formatCode")
        ids = (int(xf.get("numFmtId", 0)) for xf in styles.iterfind(f"{ns}cellXfs/{ns}xf"))
        return [formats.get(i, f"numFmtId={i}") for i in ids] or ["General"]

    @classmethod
    def _cells(cls, root):
        if root.tag == "sheet":  # Compact, unnamespaced worksheets.
            return root.iterfind("c")
        ns = cls._namespace(root, "worksheet")
        return root.iterfind(f"{ns}sheetData/{ns}row/{ns}c")

    @classmethod
    def _origins(cls, root):
        origins = {}
        for cell in cls._cells(root):
            formula = cell.find(cell.tag[:-1] + "f")
            if formula is None or formula.get("t") != "shared" or not formula.text:
                continue
            key = formula.get("si")
            if key is None or key in origins:
                raise ValueError("Excel 共享公式来源不明确")
            origins[key] = cell.get("r")
        return origins

    @staticmethod
    def _index(raw, values, name):
        index = int(raw) if raw.isascii() and raw.isdecimal() else -1
        if not 0 <= index < len(values):
            raise ValueError(f"无效的{name}引用")
        return index

    def _source(self, cell, kind, raw):
        value = raw
        if kind == "inlineStr":
            value = self._string(self._child(cell, "is"))
        elif kind == "s":
            value = self.strings[self._index(raw.strip(), self.strings, "共享字符串")]
        elif kind == "b":
            value = {"0": "FALSE", "1": "TRUE", "true": "TRUE", "false": "FALSE"}.get(raw)
            if value is None:
                raise ValueError("Excel 布尔单元格无效：" + cell.get("r", ""))
        return dict(type={"b": "boolean", "e": "error", "d": "date"}.get(kind, "string"),
                    rawValue=raw if kind == "b" else value, value=value, displayedAs=value, displayStatus="source")

    def _numeric(self, entry, sheet):
        raw, code = entry["rawValue"], entry["numberFormat"]
        if len(raw) > 1024 or len(code) > 1024:
            raise ValueError("Excel 数字或格式长度超限")
        try:
            number = Decimal(raw)
        except ArithmeticError as exc:
            raise ValueError("Excel 数值单元格无效：" + entry["ref"]) from exc
        if not number.is_finite() or not raw.isascii() or "_" in raw:
            raise ValueError("Excel 数值单元格无效：" + entry["ref"])
        result = table_formats.decimal_text(number, code)
        entry.update(type="number", **table_formats.display_result(result, code))
        if result:
            self._rounding(entry, sheet, number, result[1])

    def _rounding(self, entry, sheet, number, rounded):
        if rounded is None or rounded == number:
            return
        entry["displayRounded"] = True
        error = abs(number - rounded)
        distortion = error / max(abs(number), Decimal("1e-15"))
        if error > Decimal("1e-12") and distortion >= Decimal("0.01"):
            entry["precisionMasked"] = True
            warning = {k: entry[k] for k in ("rawValue", "displayedAs", "numberFormat", "formula")}
            warning.update(sheet=sheet, cell=entry["ref"], relativeDistortion=round(float(distortion), 6))
            self.budget.charge_output(warning)
            self.warnings.append(warning)

    @staticmethod
    def _child(cell, name):
        children = cell.findall(cell.tag[:-1] + name)  # Inherit the <c> namespace.
        if len(children) > 1:
            raise ValueError(f"Excel 单元格 {cell.get('r', '')} 含重复的 {name} 元素")
        return children[0] if children else None

    def _cache(self, cell, kind):
        if kind not in ("n", "s", "inlineStr", "str", "b", "e", "d"):
            raise ValueError("Excel 单元格类型无效：" + cell.get("r", ""))
        value = self._child(cell, "v")
        if value is None:
            return None
        if kind == "n":
            return (value.text or "").strip() or None
        if kind == "str":  # An explicit <v/> can cache a genuine empty string.
            return value.text or ""
        return value.text

    def _entry(self, cell, sheet):
        kind = cell.get("t", "n")
        formula, raw = self._child(cell, "f"), self._cache(cell, kind)
        index = self._index(cell.get("s", "0"), self.formats, "样式")
        entry = dict(ref=cell.get("r", ""), rawValue=raw or "", styleIndex=index,
                     numberFormat=self.formats[index], formula=(formula.text or "").strip() if formula is not None else "")
        if formula is not None and raw is None:
            entry.update(type="formula", displayedAs=None, displayStatus="uncached-formula")
        elif kind != "n":
            entry.update(self._source(cell, kind, raw or ""))
        elif raw is not None:
            self._numeric(entry, sheet)
        else:
            entry.update(type="empty", displayedAs=None, displayStatus="empty")
        return entry, formula

    def _reserve(self, ref, seen):
        self.budget.cells -= 1
        if self.budget.cells < 0:
            raise ValueError("Excel 工作簿累计单元格超限")
        if ref and ref in seen:
            raise ValueError("Excel 单元格坐标重复：" + ref)
        seen.add(ref)

    def sheet(self, sheet, path, limit):
        root = xml_part(self.archive, path, self.budget)
        name = sheet.get("name", Path(path).stem)
        origins = None
        cells = []
        seen = set()
        result = dict(name=name, file=path, cells=cells, truncated=False)
        for cell in self._cells(root):
            if len(cells) >= limit:
                result["truncated"] = True
                break
            self._reserve(cell.get("r"), seen)
            entry, formula = self._entry(cell, name)
            if formula is not None and formula.get("t") == "shared":
                # A source may follow the preview. Most files never need this second scan.
                if origins is None:
                    origins = self._origins(root)
                entry["sharedFormulaSource"] = origins.get(formula.get("si")) or "来源未登记"
            self.budget.charge_output(entry)
            cells.append(entry)
        return result


def inspect_xlsx_bytes(raw_bytes, max_cells=200):
    from .archive_budget import ArchiveBudget
    from .ooxml_parts import WorkbookBudget

    stream = io.BytesIO(raw_bytes)
    budget = WorkbookBudget(ArchiveBudget(members=4096, expanded=32 << 20))
    if not budget.archive.inspect(stream):
        raise ValueError("不是有效的 .xlsx OOXML 压缩文档")
    with zipfile.ZipFile(stream) as archive:
        budget.archive.preflight(archive.infolist())
        reader = _XlsxReader(archive, budget)
        parts = ordered_parts(archive, "xl/workbook.xml", "sheet", "xl/worksheets", budget)
        sheets = [reader.sheet(sheet, path, max_cells) for sheet, path in parts]
        return dict(ok=True, kind="xlsx-precision", sheetCount=len(sheets),
                    sheets=sheets, precisionWarnings=reader.warnings)


def _tool_inspect_table_precision(ctx, args):
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, args["path"])
    if not target.is_file():
        raise ValueError(f"表格文件不存在: {rel_posix}")
    max_cells = max(10, min(int(args.get("max_cells") or 200), 2000))
    from . import table_precision
    ext=target.suffix.lower()
    if target.stat().st_size>agent_tools.MAX_READ_BYTES:raise ValueError("单次表格读取超过 8 MiB")
    raw=target.read_bytes()
    result=table_precision.inspect(raw,ext,max_cells,args.get("display_decimals"))
    if ext in (".csv",".tsv"):result["kind"]="delimited-precision"
    return {"ok":True,"path":rel_posix,**result}


# ---------------------------------------------------------------------------
# 3. Editable draw.io (.drawio mxGraphModel) Generator + SVG Export
# ---------------------------------------------------------------------------
def _locate_drawio_exe():
    explicit = os.environ.get("SCIAUTO_DRAWIO_EXE")
    if explicit:
        return str(Path(explicit).resolve()) if Path(explicit).is_file() else None
    for env,child in (("LOCALAPPDATA","Programs/draw.io/draw.io.exe"),("ProgramFiles","draw.io/draw.io.exe"),
                      ("ProgramFiles(x86)","draw.io/draw.io.exe")):
        if os.environ.get(env):
            path=Path(os.environ[env])/child
            if path.is_file():
                return str(path)
    return shutil.which("draw.io") or shutil.which("drawio")


def _build_drawio_xml_and_svg(title, nodes, edges, direction="LR"):
    is_lr = str(direction or "LR").upper() != "TB"
    ids=[str(node["id"]) for node in nodes]
    reserved={"0","1"} | {f"edge_{i+1}" for i in range(len(edges))}
    if len(set(ids))!=len(ids) or any(not key or key in reserved for key in ids):
        raise ValueError("draw.io 节点 ID 重复、为空或与图元冲突")
    if any(str(edge[k]) not in ids for edge in edges for k in ("source","target")):
        raise ValueError("draw.io 边的端点不在本轮节点中")
    node_w, node_h = max(190,max(len(str(n["label"]))*14+24 for n in nodes)),64
    gap_x, gap_y = node_w+70, 110
    pad_x, pad_y = 40, 60

    mx_cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    pos_map = {}
    svg_elems = []
    title_esc = html.escape(str(title or "Scientific Workflow"))
    svg_elems.append(f'<text x="{pad_x}" y="32" font-family="Segoe UI, Arial, sans-serif" font-size="16" font-weight="600" fill="#0f172a">{title_esc}</text>')

    for idx, n in enumerate(nodes):
        nid = str(n["id"])
        lbl = str(n["label"])
        fill = str(n.get("fill") or "#eff6ff")
        stroke = str(n.get("stroke") or "#1d4ed8")
        x = pad_x + (idx * gap_x if is_lr else 0)
        y = pad_y + (0 if is_lr else idx * gap_y)
        pos_map[nid] = (x, y)
        style = f"rounded=1;whiteSpace=wrap;html=0;fillColor={fill};strokeColor={stroke};fontStyle=1;fontSize=12;"
        mx_cells.append(
            f'<mxCell id="{html.escape(nid)}" value="{html.escape(lbl)}" style="{html.escape(style)}" vertex="1" parent="1">'
            f'<mxGeometry x="{x}" y="{y}" width="{node_w}" height="{node_h}" as="geometry"/></mxCell>'
        )
        svg_elems.append(
            f'<g id="node-{html.escape(nid)}">'
            f'<rect x="{x}" y="{y}" width="{node_w}" height="{node_h}" rx="12" fill="{html.escape(fill)}" stroke="{html.escape(stroke)}" stroke-width="1.8"/>'
            f'<text x="{x + node_w / 2:.1f}" y="{y + node_h / 2 + 4:.1f}" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="12" font-weight="600" fill="#0f172a">{html.escape(lbl)}</text>'
            f'</g>'
        )

    for e_idx, e in enumerate(edges):
        src, dst = str(e["source"]), str(e["target"])
        elbl = str(e.get("label") or "")
        eid = f"edge_{e_idx + 1}"
        mx_cells.append(
            f'<mxCell id="{eid}" value="{html.escape(elbl)}" style="edgeStyle=orthogonalEdgeStyle;rounded=1;html=0;strokeWidth=1.8;strokeColor=#334155;" '
            f'edge="1" parent="1" source="{html.escape(src)}" target="{html.escape(dst)}"><mxGeometry relative="1" as="geometry"/></mxCell>'
        )
        if src in pos_map and dst in pos_map:
            sx, sy = pos_map[src]
            dx, dy = pos_map[dst]
            x1, y1 = (sx + node_w, sy + node_h / 2) if is_lr else (sx + node_w / 2, sy + node_h)
            x2, y2 = (dx, dy + node_h / 2) if is_lr else (dx + node_w / 2, dy)
            svg_elems.append(
                f'<g id="{eid}">'
                f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#334155" stroke-width="1.8" marker-end="url(#arrow)"/>'
                + (
                    f'<text x="{(x1 + x2) / 2:.1f}" y="{(y1 + y2) / 2 - 6:.1f}" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="11" fill="#475569">{html.escape(elbl)}</text>'
                    if elbl
                    else ""
                )
                + "</g>"
            )

    total_w = max(480, (pad_x * 2 + len(nodes) * gap_x - (gap_x - node_w)) if is_lr else (pad_x * 2 + node_w + 80))
    total_h = max(180, (pad_y + node_h + 40) if is_lr else (pad_y + len(nodes) * gap_y + 20))
    drawio_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<mxfile host="SCIAuto" type="device">\n'
        f'  <diagram id="diag-1" name="{title_esc}">\n'
        f'    <mxGraphModel dx="{total_w}" dy="{total_h}" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="{total_w}" pageHeight="{total_h}">\n'
        '      <root>\n        ' + "\n        ".join(mx_cells) + "\n      </root>\n"
        "    </mxGraphModel>\n  </diagram>\n</mxfile>\n"
    )
    svg_xml = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{total_h}" viewBox="0 0 {total_w} {total_h}">'
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#334155"/></marker></defs>'
        f'<rect width="{total_w}" height="{total_h}" fill="#ffffff"/>'
        + "".join(svg_elems)
        + "</svg>"
    )
    return drawio_xml, svg_xml


def _tool_drawio_diagram(ctx, args):
    rel = args["path"]
    if not rel.lower().endswith(".drawio"):
        rel += ".drawio"
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, rel)
    nodes = args.get("nodes") or []
    edges = args.get("edges") or []
    if not nodes:
        raise ValueError("draw.io 图至少需要包含 1 个节点")
    drawio_xml, fallback_svg = _build_drawio_xml_and_svg(
        args.get("title") or Path(rel_posix).stem,
        nodes,
        edges,
        direction=args.get("direction") or "LR",
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    from .paper_outputs import publish
    import pymupdf as fitz
    svg_target,svg_rel=agent_tools.resolve_workspace_path(ctx.project_path,Path(rel_posix).with_suffix(".svg").as_posix())
    pdf_target,pdf_rel=agent_tools.resolve_workspace_path(ctx.project_path,Path(rel_posix).with_suffix(".pdf").as_posix())
    drawio_exe = _locate_drawio_exe()
    exported_by = "builtin-mxgraph-svg"
    warning = ""
    if drawio_exe and os.environ.get("SCIAUTO_USE_DRAWIO_GUI_CLI") != "0":
        try:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
                folder=Path(scratch)
                source=folder/"source.drawio"
                source.write_bytes(drawio_xml.encode())
                for ext in ("svg","pdf"):
                    out=folder/("current."+ext)
                    ctx.guard()
                    proc=subprocess.run([drawio_exe,"--user-data-dir="+str(folder/"profile"),
                        "--disable-background-networking","--disable-sync","--export","--format",ext,
                        "--output",str(out),str(source)],timeout=35,capture_output=True,
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                    if proc.returncode or not out.is_file():
                        raise ValueError(f"{ext.upper()} 本轮未生成有效输出，退出码 {proc.returncode}")
                svg_bytes=(folder/"current.svg").read_bytes()
                svg=ET.fromstring(svg_bytes)
                labels = {"".join(str(node["label"]).split()) for node in nodes if str(node["label"]).strip()}
                svg_text = "".join("".join(part.itertext()) for part in svg.iter()
                                   if part.tag.split("}")[-1] in ("text","foreignObject"))
                if svg.tag.split("}")[-1] != "svg" or not labels or any(label not in "".join(svg_text.split()) for label in labels):
                    raise ValueError("SVG 未核对到本轮节点标签")
                pdf_bytes=(folder/"current.pdf").read_bytes()
                with fitz.open(stream=pdf_bytes,filetype="pdf") as pdf:
                    if pdf.page_count<1 or pdf.is_repaired:
                        raise ValueError("PDF 无法完整重开")
                    pdf_text = "".join("".join(page.get_text().split()) for page in pdf)
                    if any(label not in pdf_text for label in labels):
                        raise ValueError("PDF 未核对到本轮节点标签")
                exported_by="draw.io.exe"
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,ET.ParseError) as err:
            warning=str(err)
    else:
        warning="桌面导出已禁用" if drawio_exe else "未发现本机 draw.io"
    if exported_by!="draw.io.exe":
        svg_bytes=fallback_svg.encode()
        with fitz.open(stream=svg_bytes,filetype="svg") as svg:
            pdf_bytes=svg.convert_to_pdf()
    after_svg_text=svg_bytes.decode("utf-8-sig")
    publish(ctx,[(target,rel_posix,drawio_xml.encode()),(svg_target,svg_rel,svg_bytes),(pdf_target,pdf_rel,pdf_bytes)])
    fig_id = uuid5(NAMESPACE_URL, f"{ctx.job_id}/drawio/{svg_rel}/{len(ctx.figures)}").hex
    ctx.figures.append((fig_id, svg_rel, after_svg_text))
    return {
        "ok": True,
        "drawioPath": rel_posix,
        "svgPath": svg_rel,
        "figureId": fig_id,
        "renderer": exported_by,
        "drawioDetected": bool(drawio_exe), "exportWarning":warning, "pdfPath":pdf_rel,
    }


# ---------------------------------------------------------------------------
# 4. Selective Panel / Box-Region Redraw (preserving sibling panels)
# ---------------------------------------------------------------------------
_NUM_UNIT_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(?:px|pt|mm|cm|in|%)?\s*$")
_TRANSLATE_RE = re.compile(r"translate\(\s*([+-]?[0-9.eE+-]+)(?:[\s,]+([+-]?[0-9.eE+-]+))?\s*\)")
_PATH_CMD_RE = re.compile(r"([MmLlHhVvZzCcSsQqTtAa])|([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)")


def _parse_svg_num(raw):
    m = _NUM_UNIT_RE.match(str(raw or ""))
    return float(m.group(1)) if m else None


def _parse_translate(transform_attr):
    dx, dy = 0.0, 0.0
    for m in _TRANSLATE_RE.finditer(str(transform_attr or "")):
        dx += float(m.group(1))
        if m.group(2) is not None:
            dy += float(m.group(2))
    return dx, dy


def _parse_path_points(d_attr, tx=0.0, ty=0.0):
    pts = []
    tokens = [m.group(1) or float(m.group(2)) for m in _PATH_CMD_RE.finditer(str(d_attr or ""))]
    cmd = None
    cx, cy = 0.0, 0.0
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if isinstance(tok, str):
            cmd = tok
            idx += 1
            if cmd in ("Z", "z") or idx >= len(tokens):
                continue
        if cmd in ("M", "L", "T") and idx + 1 < len(tokens) and isinstance(tokens[idx], float) and isinstance(tokens[idx + 1], float):
            cx, cy = tokens[idx], tokens[idx + 1]
            pts.append((cx + tx, cy + ty))
            idx += 2
        elif cmd in ("m", "l", "t") and idx + 1 < len(tokens) and isinstance(tokens[idx], float) and isinstance(tokens[idx + 1], float):
            cx += tokens[idx]
            cy += tokens[idx + 1]
            pts.append((cx + tx, cy + ty))
            idx += 2
        elif cmd == "H" and idx < len(tokens) and isinstance(tokens[idx], float):
            cx = tokens[idx]
            pts.append((cx + tx, cy + ty))
            idx += 1
        elif cmd == "h" and idx < len(tokens) and isinstance(tokens[idx], float):
            cx += tokens[idx]
            pts.append((cx + tx, cy + ty))
            idx += 1
        elif cmd == "V" and idx < len(tokens) and isinstance(tokens[idx], float):
            cy = tokens[idx]
            pts.append((cx + tx, cy + ty))
            idx += 1
        elif cmd == "v" and idx < len(tokens) and isinstance(tokens[idx], float):
            cy += tokens[idx]
            pts.append((cx + tx, cy + ty))
            idx += 1
        elif cmd in ("C", "c") and idx + 5 < len(tokens) and all(isinstance(tokens[idx + k], float) for k in range(6)):
            for k in (0, 2, 4):
                px = tokens[idx + k] if cmd == "C" else cx + tokens[idx + k]
                py = tokens[idx + k + 1] if cmd == "C" else cy + tokens[idx + k + 1]
                pts.append((px + tx, py + ty))
            cx = tokens[idx + 4] if cmd == "C" else cx + tokens[idx + 4]
            cy = tokens[idx + 5] if cmd == "C" else cy + tokens[idx + 5]
            idx += 6
        elif cmd in ("S", "s", "Q", "q") and idx + 3 < len(tokens) and all(isinstance(tokens[idx + k], float) for k in range(4)):
            is_abs = cmd in ("S", "Q")
            for k in (0, 2):
                px = tokens[idx + k] if is_abs else cx + tokens[idx + k]
                py = tokens[idx + k + 1] if is_abs else cy + tokens[idx + k + 1]
                pts.append((px + tx, py + ty))
            cx = tokens[idx + 2] if is_abs else cx + tokens[idx + 2]
            cy = tokens[idx + 3] if is_abs else cy + tokens[idx + 3]
            idx += 4
        elif cmd in ("A", "a") and idx + 6 < len(tokens) and all(isinstance(tokens[idx + k], float) for k in range(7)):
            cx = tokens[idx + 5] if cmd == "A" else cx + tokens[idx + 5]
            cy = tokens[idx + 6] if cmd == "A" else cy + tokens[idx + 6]
            pts.append((cx + tx, cy + ty))
            idx += 7
        else:
            idx += 1
    return pts


def _own_points(elem, tx=0.0, ty=0.0):
    pts = []
    for x_attr, y_attr in (("x", "y"), ("cx", "cy"), ("x1", "y1"), ("x2", "y2")):
        if x_attr in elem.attrib and y_attr in elem.attrib:
            px, py = _parse_svg_num(elem.attrib[x_attr]), _parse_svg_num(elem.attrib[y_attr])
            if px is not None and py is not None:
                pts.append((px + tx, py + ty))
                if x_attr == "x" and "width" in elem.attrib and "height" in elem.attrib:
                    w, h = _parse_svg_num(elem.attrib["width"]), _parse_svg_num(elem.attrib["height"])
                    if w is not None and h is not None:
                        pts.append((px + w + tx, py + h + ty))
    if "points" in elem.attrib:
        nums = [float(x) for x in re.findall(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", elem.attrib["points"])]
        for i in range(0, len(nums) - 1, 2):
            pts.append((nums[i] + tx, nums[i + 1] + ty))
    if "d" in elem.attrib:
        pts.extend(_parse_path_points(elem.attrib["d"], tx=tx, ty=ty))
    return pts


def _subtree_points(elem, tx=0.0, ty=0.0):
    dx, dy = _parse_translate(elem.attrib.get("transform", ""))
    nx, ny = tx + dx, ty + dy
    pts = _own_points(elem, nx, ny)
    for child in elem:
        pts.extend(_subtree_points(child, nx, ny))
    return pts


def _pt_in_box(pt, box):
    px, py = pt
    return box["x"] <= px <= box["x"] + box["width"] and box["y"] <= py <= box["y"] + box["height"]


def _validate_box(box):
    if not isinstance(box, dict):
        return None
    for k in ("x", "y", "width", "height"):
        if k not in box or not isinstance(box[k], (int, float)) or isinstance(box[k], bool):
            raise ValueError(f"选区 box 缺少有效数值字段: {k}")
    if box["width"] <= 0 or box["height"] <= 0:
        raise ValueError("选区 box 的 width 与 height 必须大于 0")
    return {"x": float(box["x"]), "y": float(box["y"]), "width": float(box["width"]), "height": float(box["height"])}


_NON_RENDERING_SVG_TAGS = frozenset({"defs", "clipPath", "mask", "style", "metadata", "title", "desc", "linearGradient", "radialGradient", "pattern", "symbol", "marker"})


def _select_box_targets(node, box, tx=0.0, ty=0.0):
    """Select subtrees/shapes whose geometric sample points fall 100% inside box, descending through multi-panel wrapper <g> containers."""
    dx, dy = _parse_translate(node.attrib.get("transform", ""))
    nx, ny = tx + dx, ty + dy
    matched = []
    for child in list(node):
        child_tag = child.tag.split("}")[-1]
        if child_tag in _NON_RENDERING_SVG_TAGS:
            continue
        pts = _subtree_points(child, nx, ny)
        if not pts:
            continue
        if all(_pt_in_box(p, box) for p in pts):
            matched.append(child)
        elif any(_pt_in_box(p, box) for p in pts) and len(child) > 0:
            matched.extend(_select_box_targets(child, box, nx, ny))
    return matched


def _strip_ns_tags(elem):
    for node in elem.iter():
        if "}" in node.tag:
            node.tag = node.tag.split("}", 1)[1]
    return elem


def _apply_changes_to_subtree(subtree, changes):
    modified = 0
    lr = changes.get("label_replace")
    for el in subtree.iter():
        tag = el.tag.split("}")[-1]
        if "stroke" in changes and ("stroke" in el.attrib or tag in ("path", "line", "polyline", "rect", "circle")):
            if el is not subtree or tag != "g":
                el.set("stroke", str(changes["stroke"]))
                modified += 1
        if "fill" in changes and tag in ("rect", "circle", "ellipse", "polygon", "path") and el.attrib.get("fill") != "none":
            el.set("fill", str(changes["fill"]))
            modified += 1
        if "stroke_width" in changes and ("stroke-width" in el.attrib or tag in ("path", "line", "polyline")):
            el.set("stroke-width", str(changes["stroke_width"]))
            modified += 1
        if "opacity" in changes and el is subtree:
            el.set("opacity", str(changes["opacity"]))
            modified += 1
        if "font_size" in changes and tag == "text":
            el.set("font-size", str(changes["font_size"]))
            modified += 1
        if "transform" in changes and el is subtree:
            el.set("transform", str(changes["transform"]))
            modified += 1
        if isinstance(lr, dict) and el.text and lr.get("from") in el.text:
            el.text = el.text.replace(lr["from"], lr["to"])
            modified += 1
    return modified


def _splice_single_element_by_id(svg_text: str, target_id: str, updated_sub_xml: str):
    pat = re.compile(
        rf'(<(?P<tag>[A-Za-z0-9:_-]+)\b[^>]*\bid=["\']{re.escape(target_id)}["\'][^>]*>.*?</(?P=tag)>|<[A-Za-z0-9:_-]+\b[^>]*\bid=["\']{re.escape(target_id)}["\'][^>]*/>)',
        flags=re.S,
    )
    matches = list(pat.finditer(svg_text))
    if len(matches) == 1:
        m = matches[0]
        # Only use direct splice if nested same-tag collisions do not exist inside the matched span
        tag = m.group("tag")
        inner = m.group(0)
        if not tag or len(re.findall(rf"<{re.escape(tag)}\b", inner)) == 1:
            return svg_text[: m.start()] + updated_sub_xml + svg_text[m.end() :]
    return None


def _tool_panel_redraw(ctx, args):
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, args["path"])
    if not target.is_file():
        raise ValueError(f"待重绘 SVG 不存在: {rel_posix}")
    before_bytes = target.read_bytes()
    svg_text = before_bytes.decode("utf-8-sig")
    if "<!ENTITY" in svg_text.upper():
        raise ValueError("拒绝解析包含外部实体声明的 SVG")
    has_default_xmlns = 'xmlns="http://www.w3.org/2000/svg"' in svg_text
    root = _strip_ns_tags(ET.fromstring(svg_text))
    if has_default_xmlns and "xmlns" not in root.attrib:
        root.set("xmlns", "http://www.w3.org/2000/svg")
    target_id = (args.get("target_id") or "").strip()
    box = _validate_box(args.get("box")) if args.get("box") is not None else None
    changes = args.get("changes") or {}

    selected = []
    if target_id:
        for el in root.iter():
            if el.attrib.get("id") == target_id:
                selected.append(el)
                break
    if not selected and box is not None:
        selected = _select_box_targets(root, box)
    if not selected:
        raise ValueError("未找到与 target_id 或选区 box 匹配的局部面板对象")

    count = sum(_apply_changes_to_subtree(sub, changes) for sub in selected)
    after_svg = None
    if len(selected) == 1 and selected[0].attrib.get("id"):
        sub_xml = ET.tostring(selected[0], encoding="unicode")
        after_svg = _splice_single_element_by_id(svg_text, selected[0].attrib["id"], sub_xml)
    if after_svg is None:
        after_svg = ET.tostring(root, encoding="unicode")
    after_bytes = after_svg.encode("utf-8")
    target.write_bytes(after_bytes)
    change_rec = agent_tools._record_file_change(ctx, rel_posix, target, before_bytes, after_bytes)
    fig_id = uuid5(NAMESPACE_URL, f"{ctx.job_id}/panel-redraw/{rel_posix}/{uuid4().hex[:6]}").hex
    ctx.figures.append((fig_id, rel_posix, after_svg))
    return {
        "ok": True,
        "path": rel_posix,
        "targetId": target_id or selected[0].attrib.get("id", ""),
        "selectedCount": len(selected),
        "modifiedAttributes": count,
        "figureId": fig_id,
        "note": str(args.get("note") or ""),
        "change": change_rec,
    }


HANDLERS = {
    "sciauto_persistent_notebook_cell": _tool_persistent_notebook_cell,
    "sciauto_inspect_table_precision": _tool_inspect_table_precision,
    "sciauto_drawio_diagram": _tool_drawio_diagram,
    "sciauto_panel_redraw": _tool_panel_redraw,
}
