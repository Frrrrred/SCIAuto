"""Read one explicit contiguous SPSS observation range in the pinned offline image."""
import io
import json
import math
import re
import sys

MAX_BYTES = 16 << 20
MAX_FIELDS = 512
MAX_CASES = 65536
PLOT_ROWS = 256
PROFILE = "sav-blocks-v1"


def ranges(total):
    if not 0 <= total <= MAX_CASES:
        raise ValueError(f"SAV 最多支持 {MAX_CASES} 行")
    if total <= PLOT_ROWS:
        return []
    count = (total + PLOT_ROWS - 1) // PLOT_ROWS
    width, extra = divmod(total, count)
    result = []
    first = 1
    for i in range(count):
        last = first + width + int(i < extra) - 1
        result.append([first, last])
        first = last + 1
    return result


def selection(total, blocks, index):
    if index == "all" or (not blocks and index is None):
        return [1, total]
    if type(index) is not int or not 1 <= index <= len(blocks):
        raise ValueError("请选择有效的绘图行范围")
    return blocks[index - 1]


def variables(meta):
    if not 1 <= len(meta.column_names) <= MAX_FIELDS:
        raise ValueError(f"SAV 需要 1 至 {MAX_FIELDS} 个字段")
    return [describe(meta, name) for name in meta.column_names]


def describe(meta, name):
    fmt = meta.original_variable_types[name]
    measure = meta.variable_measure.get(name, "unknown")
    plain = re.fullmatch(r"(?:F|E|COMMA|DOT|DOLLAR|PCT|N)[0-9]+(?:[.][0-9]+)?", fmt)
    numeric = (bool(plain) and meta.readstat_variable_types[name] != "string"
               and measure not in ("nominal", "ordinal") and not meta.variable_value_labels.get(name))
    return dict(name=name, label=meta.column_names_to_labels.get(name) or name,
                format=fmt, measure=measure, numeric=numeric)


def read_columns(reader, data, names, offset, limit):
    frame, _ = reader(io.BytesIO(data), usecols=names, row_offset=offset, row_limit=limit,
                      output_format="dict", disable_datetime_conversion=True,
                      apply_value_formats=False, user_missing=False)
    return frame


def row_count(reader, data, meta):
    if meta.number_rows is not None and meta.number_rows >= 0:
        return meta.number_rows
    name = meta.column_names[0]
    return len(read_columns(reader, data, [name], 0, MAX_CASES+1)[name])


def observation(value):
    return str(value) if value is not None and math.isfinite(value) else None


def extract(reader, data, fields, names, interval, total):
    if len(names) != 2 or not set(names) <= {field["name"] for field in fields if field["numeric"]}:
        raise ValueError("所选字段不支持连续数值绘图")
    first, last = interval
    size = last-first+1
    columns = read_columns(reader, data, names, first-1, size + int(last == total))
    if any(len(columns[k]) != size for k in names):
        raise ValueError("实际读取行数与 SAV 元数据或所选范围不符")
    return [[observation(x), observation(y)] for x,y in zip(columns[names[0]], columns[names[1]], strict=True)]


def read(data, names, index):
    import pyreadstat
    reader = pyreadstat.read_sav
    _, meta = reader(io.BytesIO(data), metadataonly=True, output_format="dict")
    fields = variables(meta)
    total = row_count(reader, data, meta)
    blocks = ranges(total)
    result = dict(fields=fields, rows=total, blocks=blocks, engine="pyreadstat "+pyreadstat.__version__)
    if names:
        interval = selection(total, blocks, index)
        result.update(rowRange=interval, pairs=extract(reader, data, fields, names, interval, total))
    return result


if __name__ == "__main__":
    try:
        names, index = json.loads(sys.argv[1])
        response = read(sys.stdin.buffer.read(), names, index)
    except ValueError as error:
        response = {"failure":str(error)}
    print(json.dumps(response, allow_nan=False))
