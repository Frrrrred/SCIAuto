"""Load original observation pairs for Studio figures, preserving historical CSV/SAV readers."""
from collections import Counter
import hashlib
import inspect
import io
import re
import sys
import zipfile

from . import archive_budget, ooxml_parts, plot_data, sav_capacity, table_formats
from .plot_data import DataError, ELASTIC_MAX_ROWS as MAX_ROWS

XLSX_PROFILE = "xlsx-raw-cells-v1"
MAX_COLS = 1024


def _col_index(col_letters: str) -> int:
    n = 0
    for ch in col_letters:
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n


def reader_digest():
    from . import science_precision
    parts = [inspect.getsource(module) for module in (sys.modules[__name__], archive_budget, ooxml_parts, table_formats)]
    parts += [inspect.getsource(science_precision._XlsxReader),
              inspect.getsource(science_precision.inspect_xlsx_bytes),
              repr(sorted(science_precision._BUILTIN_NUMFMTS.items()))]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def sheet_data(sheet,grid_remaining):
    headers, rows = {}, {}
    for cell in sheet["cells"]:
        if cell["type"] == "empty":
            continue
        match = re.fullmatch(r"([A-Z]+)([1-9]\d*)", cell["ref"])
        if not match:
            raise DataError("工作表单元格坐标无效")
        col, number = match[1], int(match[2])
        if _col_index(col) > MAX_COLS or number > MAX_ROWS + 1:
            raise DataError(f"Excel 绘图每张表最多支持 {MAX_COLS} 列、{MAX_ROWS} 行观测")
        if number == 1:
            label = cell["rawValue"]
            if not label or col in headers:
                raise DataError("Excel 表头为空或列坐标重复")
            headers[col] = label
        else:
            row = rows.setdefault(number, {})
            if col in row:
                raise DataError("Excel 单元格坐标重复")
            row[col] = cell
    if any(not row.keys() <= headers.keys() for row in rows.values()):
        raise DataError("Excel 数据列缺少首行表头")
    count = max(rows,default=1)-1
    if count*max(1,len(headers)) > grid_remaining:
        raise DataError("Excel 绘图累计行列规模超限")
    return headers, [rows.get(i,{}) for i in range(2,count+2)]


def read_xlsx(data, names):
    from .science_precision import inspect_xlsx_bytes
    try:
        limit = MAX_COLS * (MAX_ROWS + 1)
        sheets = inspect_xlsx_bytes(data, limit + 1)["sheets"]
    except (ValueError, zipfile.BadZipFile, ArithmeticError) as exc:
        raise DataError(f"无法读取 Excel 绘图数据：{exc}") from exc
    fields, columns, counts = [], {}, []
    remaining = ooxml_parts.MAX_GRID
    for sheet in sheets:
        if len(sheet["cells"]) > limit:
            raise DataError("Excel 绘图工作表超过单元格上限")
        header, rows = sheet_data(sheet,remaining)
        remaining -= max(1,len(header))*len(rows)
        labels = Counter(header.values())
        if not header and not rows:
            continue
        counts.append(len(rows))
        for col, label in header.items():
            name = label if len(sheets) == 1 and labels[label] == 1 else sheet["name"] + "!" + col
            if name in columns:
                raise DataError("Excel 字段标识重复，请检查表头")
            values = [row.get(col) for row in rows]
            numeric = any(c and c["type"] == "number" for c in values) and all(
                not c or c["type"] == "number" and not table_formats.date_format(c["numberFormat"]) for c in values)
            reasons = sorted({("日期时间" if c["type"]=="date" or c["type"]=="number" and table_formats.date_format(c["numberFormat"])
                               else "公式缺少缓存" if c["type"]=="formula" else "非数值") for c in values
                              if c and (c["type"]!="number" or table_formats.date_format(c["numberFormat"]))})
            field = dict(name=name, label=label, format="XLSX", measure="unknown", numeric=numeric)
            if reasons: field["numericReason"]="、".join(reasons)
            fields.append(field)
            columns[name] = (sheet["name"], [c["rawValue"] if c else None for c in values])
    result = dict(fields=fields, rows=counts[0] if len(set(counts)) == 1 else None,
                  engine=XLSX_PROFILE, xlsxReader=XLSX_PROFILE)
    if names:
        if len(names) != 2 or not set(names) <= {f["name"] for f in fields if f["numeric"]}:
            raise DataError("请重新选择两个连续数值字段，公式须有数值缓存")
        (first, xs), (second, ys) = [columns[n] for n in names]
        if first != second:
            raise DataError("两个绘图字段须来自同一工作表")
        result.update(pairs=[list(pair) for pair in zip(xs, ys, strict=True)], rows=len(xs))
    return result


def read(data, path, names=(), block=None, legacy=False):
    if path.lower().endswith(".xlsx"):
        if block is not None:
            raise DataError("Excel 绘图不接受 SAV 行段")
        return read_xlsx(data, names)
    if not path.lower().endswith(".sav") and not legacy and block is None:
        return plot_data.read(data, path, names, max_rows=MAX_ROWS)
    return sav_capacity.read(data, path, names, block, legacy)
