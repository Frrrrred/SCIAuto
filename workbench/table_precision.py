"""Shared table cells for attachment previews and the general research read tool."""
import csv
from decimal import Decimal, InvalidOperation
import io
import json
from pathlib import Path
import re
import subprocess
from uuid import uuid4

from . import plot_data, sav_preview_driver
from .table_formats import column_name, display


class SavReadError(plot_data.DataError):
    def __init__(self,code,message):
        super().__init__(message)
        self.code=code


def run_sav_reader(data,limit):
    rt=plot_data.resolve_spss_runtime()
    cli,image=rt["cli"],rt["image"]
    name="sciauto-table-"+uuid4().hex
    args=[*cli,"run","--rm","--name",name,"--pull","never","--network","none","--read-only","-i",
          "--user","65534:65534","--tmpfs","/tmp:size=32m","--cap-drop","ALL","--security-opt=no-new-privileges","--pids-limit","48",
          "--memory","512m","--cpus","1","-e","OPENBLAS_NUM_THREADS=1","--entrypoint","python",
          image,"-I","-B","-c",Path(sav_preview_driver.__file__).read_text("utf8"),str(limit)]
    try:
        proc=subprocess.run(args,input=data,capture_output=True,timeout=35)
    except subprocess.TimeoutExpired as exc:
        try:subprocess.run([*cli,"rm","-f",name],capture_output=True,timeout=12)
        except (OSError,subprocess.TimeoutExpired):pass
        raise SavReadError("sav_reader_timeout","SPSS 读取器超时") from exc
    if proc.returncode in (125,126,127):
        raise SavReadError("sav_reader_unavailable","本机 SPSS 读取器不可用")
    if proc.returncode:
        raise SavReadError("sav_reader_failed","SPSS 读取器异常退出")
    try:
        return json.loads(proc.stdout)
    except (ValueError,UnicodeError) as exc:
        raise SavReadError("sav_reader_failed","SPSS 读取器返回了无效结果") from exc


def sav(data,limit):
    if len(data)>16<<20:raise SavReadError("sav_limit","SAV 文件超过 16 MiB")
    if not data.startswith((b"$FL2",b"$FL3")):raise SavReadError("invalid_sav","文件头不属于 SPSS 系统文件")
    try:
        result=run_sav_reader(data,limit)
    except OSError as exc:
        raise SavReadError("sav_reader_unavailable","本机 SPSS 读取器不可用") from exc
    if "failure" in result:
        raise SavReadError("invalid_sav","无法完整读取 SAV 观测："+result["failure"])
    fields=result["fields"];names=[f["name"] for f in fields]
    cells=headers(names)
    preview=[]
    for i,row in enumerate(result["records"],2):
        sample={}
        for j,(field,cell) in enumerate(zip(fields,row),1):
            raw=cell["rawValue"];fmt=field["format"]
            cell.update(ref=column_name(j)+str(i),numberFormat=fmt)
            if cell["type"]=="number":
                match=re.fullmatch(r"(F|COMMA|DOT|E|DOLLAR)(\d+)\.(\d+)",fmt)
                if match:
                    kind,width,places=match.groups()
                    pattern=("$" if kind=="DOLLAR" else "")+("#,##0" if kind in ("DOT","COMMA","DOLLAR") else "0")+("."+"0"*int(places) if int(places) else "")+("E+00" if kind=="E" else "")
                    cell.update(display(raw,pattern))
                    if kind=="DOT" and cell["displayedAs"] is not None:cell["displayedAs"]=cell["displayedAs"].translate(str.maketrans(",.",".,"))
                    if cell["displayedAs"] is not None and len(cell["displayedAs"])>int(width):
                        cell.update(displayedAs=None,displayStatus="field-width")
                else:cell.update(displayedAs=None,displayStatus="unsupported-format")
            else:cell.update(displayedAs=raw,displayStatus="missing" if raw is None else "text")
            cells.append(cell);sample[field["name"]]=raw
        preview.append(sample)
    return {"kind":"sav","format":"sav","rows":result["rows"],"columns":names,"fields":fields,
            "labels":{f["name"]:f["label"] for f in fields},"preview":preview[:8],"engine":result["engine"],
            "sheets":[{"name":"SPSS","cells":cells,"truncated":result["rows"]*len(names)>limit}],"precisionWarnings":[]}


def headers(names):
    return [dict(ref=column_name(j)+"1",type="string",value=n,rawValue=n,displayedAs=n,numberFormat="字段名") for j,n in enumerate(names,1)]


def delimited(data,ext,limit,digits=None):
    if digits is not None and (type(digits) is not int or not 0<=digits<=15):
        raise plot_data.DataError("预览小数位须为 0–15")
    rows=csv.reader(io.StringIO(data.decode("utf-8-sig"),newline=""),delimiter="\t" if ext==".tsv" else ",",strict=True)
    names=next(rows,[])
    if not 0<len(names)<=512:raise plot_data.DataError("缺少有效的表格表头或字段超限")
    pattern=None if digits is None else "0"+("."+"0"*digits if digits else "")
    cells=headers(names);sample=[];count=0
    for count,row in enumerate(rows,1):
        if len(row)!=len(names):raise plot_data.DataError(f"第 {count+1} 行的列数与表头不符")
        if len(sample)<24:sample.append(row)
        for j,value in enumerate(row,1):
            if (count-1)*len(names)+j>limit:break
            try:numeric=Decimal(value).is_finite()
            except InvalidOperation:numeric=False
            fmt=(pattern+"（预览）") if pattern and numeric else "源文本"
            info=display(value,pattern) if pattern and numeric else dict(displayedAs=value,displayStatus="source")
            cells.append(dict(ref=column_name(j)+str(count+1),rawValue=value,type="number" if numeric else "string",numberFormat=fmt,**info))
    return {"kind":"table","format":ext[1:],"rows":count,"headers":names,"columns":names,"preview":[names,*sample[:14]],"sample":sample,
            "displayDecimals":digits,"sheets":[{"name":ext[1:].upper(),"cells":cells,"truncated":count*len(names)>limit}],"precisionWarnings":[]}


def inspect(data,ext,limit=250,digits=None):
    if ext in (".sav",".zsav"):return sav(data,limit)
    if ext in (".csv",".tsv"):return delimited(data,ext,limit,digits)
    if ext==".xlsx":
        from .science_precision import inspect_xlsx_bytes
        return inspect_xlsx_bytes(data,max_cells=limit)
    raise plot_data.DataError("不支持的表格格式")
