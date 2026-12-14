"""Compute a column summary and row-order plot from the current turn's selected CSV."""
import csv
import hashlib
import io
import json
import re
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from xml.sax.saxutils import escape

from . import figure_store

NAME = "sciauto_csv_summary"
SCHEMA = {"name": NAME,
          "description": "Summarize a selected UTF-8 CSV numeric column and save its row-order dot plot in this project. Specify the exact attachment name and header. Accepts 1–256 rows of finite fixed-point numbers.",
          "input_schema": {"type": "object", "properties": {"attachment": {"type": "string"}, "column": {"type": "string"}},
                           "required": ["attachment", "column"], "additionalProperties": False}}
NUMBER_FIXED = re.compile(r"[+-]?(?:[0-9]{1,18}(?:\.[0-9]{1,18})?|\.[0-9]{1,18})")
NUMBER_SCI = re.compile(r"[+-]?(?:[0-9]{1,36}(?:\.[0-9]{1,36})?|\.[0-9]{1,36})(?:[eE][+-]?[0-9]{1,3})?")
NUMBER = NUMBER_FIXED
QUANTUM = Decimal("0.000000000001")
MAX_PREPARE_ROWS = 100000


def is_csv(file):
    return file["name"].casefold().endswith(".csv")


def selected(files, arguments):
    if not isinstance(arguments, dict) or arguments.keys() != {"attachment", "column"}:
        raise ValueError("CSV 工具需要附件名和数值列名")
    matches = [f for f in files if is_csv(f) and f["name"] == arguments["attachment"]]
    if len(matches) != 1:
        raise ValueError("请选择本轮唯一同名的 CSV 附件")
    return matches[0]


def field_index(headers, column):
    if not isinstance(column, str) or not column.strip() or len(column) > 120 or not column.isprintable():
        raise ValueError("无效的 CSV 列名")
    if not headers or len(set(headers)) != len(headers) or column not in headers:
        raise ValueError("CSV 表头重复或缺少所选列")
    return headers.index(column)


def value(row, width, index, *, allow_scientific=False):
    if len(row) != width:
        raise ValueError("CSV 数据行与表头宽度不同")
    field = row[index].strip()
    pattern = NUMBER_SCI if allow_scientific else NUMBER_FIXED
    if not pattern.fullmatch(field):
        raise ValueError("列值须为有限十进制数，整数和小数最多各 18 位")
    parsed = Decimal(field)
    if not parsed.is_finite() or abs(parsed.adjusted()) > 308:
        raise ValueError("列值超出有限十进制数有效范围")
    return parsed


def read_column(text, column, *, max_rows=256, allow_scientific=False):
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        headers = next(reader, [])
        index = field_index(headers, column)
        values = [value(row, len(headers), index, allow_scientific=allow_scientific) for row in reader]
    except csv.Error as error:
        raise ValueError("CSV 引号格式无效") from error
    if not 1 <= len(values) <= max_rows:
        raise ValueError(f"图表需要 1 至 {max_rows} 行完整数据")
    return values


def decimal_text(number):
    return format(number.normalize(), "f") if number else "0"


def statistics_precision(values):
    largest = max(v.adjusted() for v in values)
    smallest = min(v.as_tuple().exponent for v in values)
    return max(64, largest - smallest + len(str(len(values))) + 22, largest + 24)


def statistics(values):
    total = sum(values)
    mean = total / len(values)
    # Preserve the historical scale for ordinary means and small significant values.
    exponent=min(-12,mean.adjusted()-11) if mean else -12
    mean=mean.quantize(Decimal(1).scaleb(exponent),rounding=ROUND_HALF_EVEN)
    return {"rows": len(values), "sum": decimal_text(total), "mean": decimal_text(mean),
            "min": decimal_text(min(values)), "max": decimal_text(max(values))}


def plot(values, label):
    low, high = min(values), max(values)
    span = high - low
    dots = []
    stride=max(1,(len(values)+999)//1000)
    points={0,len(values)-1}
    for start in range(0,len(values),stride):
        group=range(start,min(start+stride,len(values)))
        points.update((min(group,key=values.__getitem__),max(group,key=values.__getitem__)))
    for index in sorted(points):
        point = values[index]
        x = 314 if len(values) == 1 else 68 + 492 * index / (len(values) - 1)
        y = 130 if not span else 214 - 168 * float((point - low) / span)
        dots.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3" fill="#2563a5"><title>{index+1}: {decimal_text(point)}</title></circle>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="620" height="260" viewBox="0 0 620 260">'
            f'<title>{escape(label)}</title><text x="68" y="24">{escape(label)}</text>'
            '<path d="M68 40 V216 H565" fill="none" stroke="#64748b"/>'
            f'<text x="6" y="48" font-size="10">{decimal_text(high)}</text>'
            f'<text x="6" y="214" font-size="10">{decimal_text(low)}</text>'
            '<text x="68" y="244">行序 / row</text>' + "".join(dots) + '</svg>')


def prepare(job, files, arguments):
    source = selected(files, arguments)
    column = arguments["column"]
    values = read_column(source["text"], column, max_rows=MAX_PREPARE_ROWS, allow_scientific=True)
    with localcontext() as context:
        context.prec = statistics_precision(values)
        report = statistics(values)
        svg = plot(values, column)
    caption = f"{source['name']} · {column}"
    report.update(attachment=source["name"], column=column, figure=job,
                  inputSha256=hashlib.sha256(source["text"].encode("utf-8")).hexdigest(),
                  meanDecimals=max(12,11-(Decimal(report["mean"]).adjusted())) if Decimal(report["mean"]) else 12, method="csv-column-v2")
    return json.dumps(report, ensure_ascii=False), (job,caption,svg)


def execute(db, job, files, arguments):
    report, figure = prepare(job, files, arguments)
    figure_store.insert(db,*figure)
    return report
