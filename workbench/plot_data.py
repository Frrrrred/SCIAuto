"""Bounded numeric columns from an explicitly selected CSV or SPSS system file."""
import csv
import io
import json
import math
import subprocess
from uuid import uuid4

from . import runtime_paths

_DEFAULT_IMAGE = runtime_paths.ROLE_DEFAULT_IMAGES["spss_reader"]
IMAGE = _DEFAULT_IMAGE
_INITIAL_DOCKER = ("docker", "--host", "npipe:////./pipe/dockerDesktopLinuxEngine")
DOCKER = list(_INITIAL_DOCKER)
MAX_ROWS=256
ELASTIC_MAX_ROWS=100000
MAX_BYTES=8<<20


def resolve_spss_runtime() -> dict:
    rt = runtime_paths.resolve_container_runtime("spss_reader")
    if tuple(DOCKER) != _INITIAL_DOCKER and rt["cliSource"].startswith("default:"):
        rt = dict(rt, cli=list(DOCKER), cliSource="module:DOCKER")
    if IMAGE != _DEFAULT_IMAGE and rt["imageSource"].startswith(("manifest:release/", "default:")):
        rt = dict(rt, image=str(IMAGE), imageSource="module:IMAGE")
    elif rt["cliSource"].startswith("default:") and rt["imageSource"].startswith(("manifest:release/", "default:")):
        fb = runtime_paths.resolve_local_fallback_image("spss_reader", rt["cli"], primary_image=rt["image"])
        if fb and fb != rt["image"]:
            rt = dict(rt, image=fb, imageSource="local:sciauto-science-runner")
    return rt


class DataError(ValueError):
    pass


class ContainerUnavailable(DataError):
    """The requested container could not be started with the configured runtime."""

    _UNAVAILABLE_STDERR_TOKENS = (
        "no such image",
        "unable to find image",
        "manifest unknown",
        "not known",
        "cannot connect to the docker daemon",
        "failed to connect to the docker api",
        "check if the path is correct and if the daemon is running",
        "error during connect",
        "cannot connect to podman",
        "connection refused",
        "the system cannot find the file specified",
    )

    @classmethod
    def matches(cls, stderr: str) -> bool:
        message = (stderr or "").lower()
        return any(token in message for token in cls._UNAVAILABLE_STDERR_TOKENS)


# Fixed reader executed in the pinned offline image. The file arrives only over stdin.
SAV_READER="""import io,json,math,re,sys
import pyreadstat
data=sys.stdin.buffer.read()
names=json.loads(sys.argv[1])
source=io.BytesIO(data)
meta=pyreadstat.read_sav(source,metadataonly=True,output_format='dict')[1]
if not 1<=len(meta.column_names)<=256:raise ValueError('fields')
def describe(name):
    fmt=meta.original_variable_types[name]
    level=meta.variable_measure.get(name,'unknown')
    plain=bool(re.fullmatch(r'(?:F|E|COMMA|DOT|DOLLAR|PCT|N)[0-9]+(?:[.][0-9]+)?',fmt))
    numeric=meta.readstat_variable_types[name]!='string' and plain and level not in ('nominal','ordinal') and not meta.variable_value_labels.get(name)
    return dict(name=name,label=meta.column_names_to_labels.get(name) or name,format=fmt,measure=level,numeric=numeric)
fields=[describe(n) for n in meta.column_names]
result=dict(fields=fields,rows=meta.number_rows,engine='pyreadstat '+pyreadstat.__version__)
if names:
    if not set(names)<=set(f['name'] for f in fields if f['numeric']):raise ValueError('selection')
    frame,_=pyreadstat.read_sav(io.BytesIO(data),usecols=names,row_limit=257,output_format='dict',apply_value_formats=False,user_missing=False,disable_datetime_conversion=True)
    def number(v):return str(v) if v is not None and math.isfinite(v) else None
    result['pairs']=[[number(x),number(y)] for x,y in zip(frame[names[0]],frame[names[1]],strict=True)]
print(json.dumps(result,ensure_ascii=True,allow_nan=False))
"""


def read_sav(data,names):
    if not data.startswith((b"$FL2",b"$FL3")):raise DataError("文件头不属于 SPSS 系统文件")
    try:
        rt = resolve_spss_runtime()
    except ValueError as exc:
        raise DataError(str(exc)) from exc
    cli = rt["cli"]
    image = rt["image"]
    container="sciauto-sav-"+uuid4().hex
    args=["run","--name",container,"--rm","--pull","never","-i","--network","none","--read-only",
          "--cap-drop","ALL","--security-opt=no-new-privileges","--user","65534:65534","--tmpfs","/tmp:size=32m",
          "--memory","512m","--cpus","1","--pids-limit","48","--env","OPENBLAS_NUM_THREADS=1",
          "--entrypoint","python",image,"-I","-B","-c",SAV_READER,json.dumps(names)]
    try:
        result=subprocess.run([*cli,*args],input=data,capture_output=True,timeout=35)
    except subprocess.TimeoutExpired as error:
        subprocess.run([*cli,"rm","-f",container],capture_output=True,timeout=15)
        raise DataError("SPSS 文件读取超时") from error
    if result.returncode==125:raise DataError("无法启动本机 SPSS 专用 Docker 镜像")
    if result.returncode:raise DataError("无法读取 SPSS 文件或所选字段不支持数值绘图")
    return json.loads(result.stdout)


def numeric(value):
    try:return math.isfinite(float(value))
    except (ValueError,TypeError,OverflowError):return False


def csv_table(data, max_rows=None):
    limit = MAX_ROWS if max_rows is None else int(max_rows)
    try:
        rows=csv.reader(io.StringIO(data.decode("utf-8-sig"),newline=""),strict=True)
        header=next(rows,[])
        if not header or len(header)>1024 or len(set(header))!=len(header) or not all(header):
            raise DataError("CSV 表头为空、重复或超过 1024 列")
        values=[]
        for row in rows:
            if len(row)!=len(header):raise DataError("CSV 数据行与表头列数不同")
            values.append(row)
            if len(values)>limit:raise DataError(f"数据绘图最多支持 {limit} 行")
        return header,values
    except (csv.Error,UnicodeError) as error:raise DataError("需要有效的 UTF-8 CSV 文件") from error


def read_csv(data,names,max_rows=None):
    header,rows=csv_table(data,max_rows=max_rows)
    fields=[dict(name=name,label=name,format="CSV",measure="unknown",numeric=all(numeric(row[i]) or not row[i].strip() for row in rows))
            for i,name in enumerate(header)]
    result=dict(fields=fields,rows=len(rows),engine="python csv")
    if names:
        indexes=[header.index(n) for n in names if n in header]
        if len(indexes)!=2:raise DataError("重新选择文件中的两个字段")
        result["pairs"]=[[r[i] for i in indexes] for r in rows]
    return result


def read(data,path,names=(),*,max_rows=None):
    limit = MAX_ROWS if max_rows is None else int(max_rows)
    result=read_sav(data,names) if path.lower().endswith(".sav") else read_csv(data,names,max_rows=limit)
    if result["rows"] is not None and result["rows"]>limit:raise DataError(f"数据绘图最多支持 {limit} 行")
    return result
