"""Grouped CSV and SVG tools. The verifier reads both submitted artifacts."""
import csv
import hashlib
import io
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from statistics import mean
from xml.etree import ElementTree as ET

FIELDS = ("group", "count", "sum", "mean")
SVG = "http://www.w3.org/2000/svg"


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def observation(row, group, value):
    name = (row[group] or "").strip()
    try:
        number = Decimal(row[value])
    except (TypeError, InvalidOperation) as exc:
        raise ValueError("数值列含空值或非数值") from exc
    if not name or len(name) > 200 or not number.is_finite() or abs(number.adjusted()) > 308:
        raise ValueError("无效的组名或数值")
    return name, number


def column_rows(source, spec):
    group, value = spec["group"], spec["value"]
    reader = csv.DictReader(io.StringIO(source))
    names = reader.fieldnames or []
    if group == value or not {group, value} <= set(names) or len(set(names)) != len(names):
        raise ValueError("请选择两个不同的有效字段")
    for row in reader:
        yield observation(row, group, value)


def grouped(source, spec):
    groups = defaultdict(list)
    for name, number in column_rows(source, spec):
        groups[name].append(number)
    if not 1 <= len(groups) <= 10000:
        raise ValueError("分组数量须在 1 至 10000 之间")
    return groups


def table(source, spec):
    result = io.StringIO(newline="")
    writer = csv.writer(result, lineterminator="\n")
    writer.writerow(FIELDS)
    for name, values in grouped(source, spec).items():
        writer.writerow((name, len(values), sum(values), mean(values)))
    return result.getvalue()


def table_rows(text):
    reader = csv.DictReader(io.StringIO(text))
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise ValueError("统计表列应为 group,count,sum,mean")
    rows = {}
    for r in reader:
        name = r["group"]
        if name in rows:
            raise ValueError("统计表重复组")
        rows[name] = (int(r["count"]), Decimal(r["sum"]), Decimal(r["mean"]))
    return rows


def chart(text):
    rows = table_rows(text)
    scale = max((abs(r[2]) for r in rows.values()), default=Decimal(1)) or Decimal(1)
    root = ET.Element("svg", xmlns=SVG, viewBox=f"0 0 640 {max(64,len(rows)*36+32)}", role="img")
    ET.SubElement(root, "title").text = "Group means"
    for index, (name, (_, _, value)) in enumerate(rows.items()):
        y = 28 + index * 36
        group = ET.SubElement(root, "g")
        ET.SubElement(group, "text", x="8", y=str(y)).text = name
        x = 385 + round(150 * value / scale)
        ET.SubElement(group, "line", x1="385", x2=str(x), y1=str(y-5), y2=str(y-5),
                      stroke="#537a9a", **{"stroke-width": "8"})
        ET.SubElement(group, "text", x="548", y=str(y)).text = str(value)
    return ET.tostring(root, encoding="unicode")


def expected_rows(source, spec):
    totals = {}
    for name, number in column_rows(source, spec):
        count, total = totals.get(name, (0, Decimal(0)))
        totals[name] = count + 1, total + number
    return {name:(count, total, total/count) for name,(count,total) in totals.items()}


def table_issues(expected, text):
    try:
        actual = table_rows(text)
    except (ValueError, KeyError, TypeError, InvalidOperation):
        return ["统计表缺失或格式错误"]
    return [f"统计不符或缺组 {name}" for name in sorted(expected.keys() | actual.keys())
            if actual.get(name) != expected.get(name)]


def verify(source, spec, saved_table, saved_svg):
    expected = expected_rows(source, spec)
    issues = table_issues(expected, saved_table)
    if not saved_svg or issues or saved_svg != chart(saved_table):
        issues.append("SVG 缺失或与统计表标签、位置、数值不符")
    return {"passed": not issues, "issues":issues, "groups":len(expected),
            "tableSha":digest(saved_table), "svgSha":digest(saved_svg)}
