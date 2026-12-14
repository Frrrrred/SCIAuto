"""Trusted stdin-only SPSS preview. Validate the complete bounded case payload before publishing a sample."""
import io
import json
import math
import sys

def read(data,limit):
    import pyreadstat
    settings=dict(output_format="dict",apply_value_formats=False,user_missing=True,disable_datetime_conversion=True)
    _,meta=pyreadstat.read_sav(io.BytesIO(data),metadataonly=True,**settings)
    names=meta.column_names
    if not 1<=len(names)<=512:raise ValueError("SPSS 字段数量超限")
    cap=min(65536,2000000//len(names))
    columns,_=pyreadstat.read_sav(io.BytesIO(data),row_limit=cap+1,**settings)
    count=len(columns[names[0]])
    if count>cap or any(len(v)!=count for v in columns.values()):raise ValueError("SPSS 观测数量超限或各列未对齐")
    if meta.number_rows not in (None,-1,count):raise ValueError("SAV 声明行数与实际观测不符")
    fields=[{"name":n,"label":meta.column_names_to_labels.get(n) or n,"format":meta.original_variable_types[n],
             "storage":meta.readstat_variable_types[n]} for n in names]
    records=[]
    for i in range(min(count, max(1,limit))):
        row=[]
        for n in names:
            if i*len(names)+len(row)>=limit:break
            value=columns[n][i]
            system=value is None or (isinstance(value,float) and math.isnan(value))
            missing="system" if system else "user" if any(r["lo"]<=value<=r["hi"] for r in meta.missing_ranges.get(n,[])) else None
            row.append({"rawValue":None if system else str(value),"type":"missing" if system else "string" if isinstance(value,str) else "number",
                        "missing":missing,"valueLabel":None if system else meta.variable_value_labels.get(n,{}).get(value)})
        if not row:break
        records.append(row)
    return {"rows":count,"fields":fields,"records":records,"engine":"pyreadstat "+pyreadstat.__version__}

if __name__=="__main__":
    from pyreadstat import ReadstatError
    try:
        result=read(sys.stdin.buffer.read(),int(sys.argv[1]))
    except (ReadstatError,ValueError,OSError,RuntimeError) as e:
        result={"failure":str(e)[:220] or "SAV 记录不完整"}
    print(json.dumps(result,allow_nan=False))
