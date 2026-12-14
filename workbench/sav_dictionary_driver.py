"""Describe SPSS source declarations, keeping raw codes and numeric ranges typed."""
import base64
import io
import json
import re
import sys
import struct


# A unit is accepted only when the author explicitly names it in a label annotation.
UNIT = re.compile(r"\[\s*(?:unit|单位)\s*[:：=]\s*([^\[\]\r\n]{1,64}?)\s*\]|[（(]\s*(?:unit|单位)\s*[:：=]\s*([^()（）\r\n]{1,64}?)\s*[）)]", re.I)


# SPSS system file record types and subtype 18 are documented in the PSPP Developer's Guide.
class DictionaryBytes:
    def __init__(self, data):
        self.data = data
        self.pos = 176
        self.order = "<" if int.from_bytes(data[64:68],"little") in (2,3) else ">"
        if struct.unpack(self.order+"i",data[64:68])[0] not in (2,3):
            raise ValueError("无法识别 SAV 字节序")

    def take(self, length):
        end = self.pos+length
        if length < 0 or end > len(self.data):
            raise ValueError("SAV 字典记录长度无效")
        value = self.data[self.pos:end]
        self.pos = end
        return value

    def integer(self):
        return struct.unpack(self.order+"i", self.take(4))[0]

    def variable(self):
        self.take(4)
        has_label, missing = self.integer(), self.integer()
        self.take(16)
        if has_label:
            length = self.integer()
            self.take((length+3)//4*4)
        self.take(abs(missing)*8)

    def labels(self):
        for _ in range(self.integer()):
            self.take(8)
            length = self.take(1)[0]
            self.take((length+8)//8*8-1)

    def extension(self):
        subtype, size, count = self.integer(), self.integer(), self.integer()
        if min(size,count) < 0:
            raise ValueError("SAV 扩展记录长度无效")
        content = self.take(size*count)
        return content if subtype == 18 else None


def attribute_records(data):
    reader = DictionaryBytes(data)
    skip = {2:reader.variable,3:reader.labels,4:lambda:reader.take(reader.integer()*4),
            6:lambda:reader.take(reader.integer()*80)}
    result = []
    kind = reader.integer()
    while kind != 999:
        if kind == 7:
            item = reader.extension()
            if item is not None:
                result.append(item)
        elif kind in skip:
            skip[kind]()
        else:
            raise ValueError("有无法识别的 SAV 字典记录")
        kind = reader.integer()
    return result


VAR = re.compile(r"([^/:()\s]+):")
ATTR = re.compile(r"([^/:()\s]+)\(")
VALUE = re.compile(r"'([^\n]*)'\r?\n")


def token(pattern, text, pos):
    match = pattern.match(text,pos)
    if not match:
        raise ValueError("SAV 变量属性记录格式无法识别")
    return match[1], match.end()


def attribute(text, pos):
    name,pos = token(ATTR,text,pos)
    values = []
    while text[pos:pos+1] != ")":
        value,pos = token(VALUE,text,pos)
        values.append(value)
    return name.casefold(),values,pos+1


def unit_attributes(text):
    found = {}
    pos = 0
    while pos < len(text):
        var,pos = token(VAR,text,pos)
        while pos < len(text) and text[pos] != "/":
            name,values,pos = attribute(text,pos)
            if name in ("unit","units","单位"):
                found.setdefault(var.casefold(),[]).extend(values)
        pos += 1
    return found


def source_units(data, encoding):
    found = {}
    for record in attribute_records(data):
        attrs = unit_attributes(record.rstrip(b"\0").decode(encoding or "ascii"))
        for key,values in attrs.items():
            found.setdefault(key,[]).extend(values)
    return found


def checked_units(data, encoding):
    try:
        return source_units(data, encoding), None
    except (ValueError, LookupError, struct.error):
        return {}, "部分变量属性无法解析，请对照源文件核实单位"


def label_units(label):
    return sorted({u.strip() for a,b in UNIT.findall(label or "") if (u := a or b).strip()})


def choose_unit(label, attrs):
    labels = label_units(label)
    declared = {v.strip() for v in attrs if v.strip()}
    combined = declared.union(labels)
    if not combined:
        return None,"未声明"
    if len(combined) > 1:
        return None,"声明冲突"
    origin = "变量属性和标签" if declared and labels else ("变量属性" if declared else "变量标签")
    return combined.pop(),origin


def declaration(meta, name, attrs):
    label = meta.column_names_to_labels.get(name) or None
    labels = meta.variable_value_labels.get(name, {})
    ranges = meta.missing_ranges.get(name, [])
    values = attrs.get(name.casefold(),[])
    unit, origin = choose_unit(label, values)
    return dict(name=name, label=label, format=meta.original_variable_types[name],
                storage=meta.readstat_variable_types[name], measure=meta.variable_measure.get(name) or "unknown",
                unit=unit, unitSource=origin, attributeUnits=values, labelUnits=label_units(label), values=list(map(list, labels.items())),
                missing=[[r["lo"],r["hi"]] for r in ranges])


def describe(args):
    import pyreadstat
    data = base64.b64decode(args["data"], validate=True)
    _, meta = pyreadstat.read_sav(io.BytesIO(data), metadataonly=True, user_missing=True, output_format="dict")
    attrs, warning = checked_units(data,meta.file_encoding)
    return dict(label=meta.file_label or None, encoding=meta.file_encoding or None,
                rows=meta.number_rows, attributeWarning=warning, fields=[declaration(meta, n, attrs) for n in meta.column_names],
                engine="pyreadstat "+pyreadstat.__version__)


if __name__ == "__main__":
    _, args = json.load(sys.stdin)
    print(json.dumps(describe(args), ensure_ascii=True, allow_nan=False))
