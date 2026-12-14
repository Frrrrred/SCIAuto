"""Read analytic cells without applying SPSS value labels, missing rules or date formats."""
import base64
import io
import json
import math
import sys


def cell(value):
    if isinstance(value,float) and math.isnan(value):
        return None
    return value


def decode(data):
    import pyreadstat
    opts=dict(output_format="dict",user_missing=True,apply_value_formats=False,disable_datetime_conversion=True)
    _,meta=pyreadstat.read_sav(io.BytesIO(data),metadataonly=True,**opts)
    names=meta.column_names
    if not 1 <= len(names) <= 512:
        raise ValueError("清洗支持 1 至 512 个字段")
    max_rows=min(65536,2_000_000//len(names))
    columns,_=pyreadstat.read_sav(io.BytesIO(data),row_limit=max_rows+1,**opts)
    size=len(columns[names[0]])
    if size>max_rows:
        raise ValueError("清洗最多支持 65,536 行、200 万个单元格")
    if meta.number_rows not in (None,-1,size):
        raise ValueError("SAV 声明的行数与读取结果不一致")
    fields=[dict(name=n,storage=meta.readstat_variable_types[n],
                 missing=[[r["lo"],r["hi"]] for r in meta.missing_ranges.get(n,[])]) for n in names]
    rows=zip(*(columns[n] for n in names),strict=True)
    return dict(fields=fields,rows=[[i,*map(cell,row)] for i,row in enumerate(rows,1)])


if __name__=="__main__":
    _,args=json.load(sys.stdin)
    try:
        print(json.dumps(decode(base64.b64decode(args["data"],validate=True)),allow_nan=False))
    except ValueError as error:
        print(json.dumps({"failure":str(error)}))
