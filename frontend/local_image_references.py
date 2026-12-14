"""Project-owned source images and the Images edits request format."""
import base64
from dataclasses import dataclass
import hashlib
import io
import json
from uuid import uuid4

TYPES = {"image/png":"PNG","image/jpeg":"JPEG","image/webp":"WEBP"}
MAX_FILE = 10 * 1024 * 1024
MAX_FILES = 4
HTTP_LIMIT = MAX_FILES * (4 * ((MAX_FILE + 2) // 3)) + 64 * 1024
IMAGE_ONLY_PROMPT = "Use the supplied reference images as the basis for the output."
SCHEMA = """CREATE TABLE IF NOT EXISTS image_references(
 actor TEXT NOT NULL, job TEXT NOT NULL, position INTEGER NOT NULL, mime TEXT NOT NULL,
 width INTEGER NOT NULL, height INTEGER NOT NULL, sha256 TEXT NOT NULL, content BLOB NOT NULL,
 PRIMARY KEY(actor,job,position))"""


@dataclass(frozen=True)
class Reference:
    mime: str
    width: int
    height: int
    sha256: str
    data: bytes


def binary(encoded):
    if not isinstance(encoded,str) or len(encoded)>4*((MAX_FILE+2)//3):
        raise ValueError("参考图超过 10 MiB 或编码无效")
    data=base64.b64decode(encoded,validate=True)
    if not 0<len(data)<=MAX_FILE:
        raise ValueError("参考图须为 1 字节至 10 MiB")
    return data


def reference(item):
    from local_images import decoder
    if not isinstance(item,dict) or set(item)!={"mime","encoded"}:
        raise ValueError("参考图字段无效")
    fmt=TYPES.get(item["mime"])
    if not fmt:raise ValueError("请选择 PNG、JPEG 或 WebP")
    data=binary(item["encoded"])
    image=decoder()
    try:
        with image.open(io.BytesIO(data),formats=[fmt]) as pic:
            width,height=pic.size
            if width*height>image.MAX_IMAGE_PIXELS:raise ValueError("参考图解码像素过大")
            pic.verify()
        with image.open(io.BytesIO(data),formats=[fmt]) as pic:pic.load()
    except (OSError,SyntaxError,image.DecompressionBombError) as exc:
        raise ValueError("参考图格式与文件内容不符，或文件不完整") from exc
    return Reference(item["mime"],width,height,hashlib.sha256(data).hexdigest(),data)


def decode(items):
    if not isinstance(items,list) or not 1<=len(items)<=MAX_FILES:
        raise ValueError("请选择一至四张参考图")
    return [reference(item) for item in items]


def metadata(db,actor,job):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_references'").fetchone():return []
    rows=db.execute("SELECT position,mime,width,height,sha256 FROM image_references WHERE actor=? AND job=? ORDER BY position",(actor,job))
    return [dict(r) for r in rows]


def bind(db,actor,job,refs,inserted):
    if not inserted:
        if [r["sha256"] for r in metadata(db,actor,job)]!=[r.sha256 for r in refs]:
            raise ValueError("同一图像任务的参考图已改变")
        return
    if refs:
        db.execute(SCHEMA)
        db.executemany("INSERT INTO image_references VALUES(?,?,?,?,?,?,?,?)",
                       [(actor,job,i,r.mime,r.width,r.height,r.sha256,r.data) for i,r in enumerate(refs)])


def content(db,actor,job,position):
    rows=metadata(db,actor,job)
    if type(position) is not int or not 0<=position<len(rows):raise KeyError("参考图不存在")
    info=rows[position]
    raw=db.execute("SELECT content FROM image_references WHERE actor=? AND job=? AND position=?",(actor,job,position)).fetchone()[0]
    if hashlib.sha256(raw).hexdigest()!=info["sha256"]:raise ValueError("工程参考图摘要不一致")
    return dict(info,encoded=base64.b64encode(raw).decode())


def restore(db,actor,job):
    restored=[]
    for info in metadata(db,actor,job):
        record=content(db,actor,job,info["position"])
        restored.append(reference({"mime":record["mime"],"encoded":record["encoded"]}))
    return restored


def multipart(fields,refs):
    boundary="sciauto-"+uuid4().hex
    parts=[]
    def append(disposition,data):
        parts.extend([("--"+boundary+"\r\nContent-Disposition: form-data; "+disposition+"\r\n\r\n").encode(),data,b"\r\n"])
    for key,value in fields.items():
        append(f'name="{key}"',str(value).encode("utf8"))
    for index,item in enumerate(refs,1):
        suffix=item.mime.split("/")[1]
        append(f'name="image[]"; filename="reference-{index}.{suffix}"\r\nContent-Type: {item.mime}',item.data)
    parts.append(("--"+boundary+"--\r\n").encode())
    return "/v1/images/edits","multipart/form-data; boundary="+boundary,b"".join(parts)


def packet(body):
    if "references" not in body:
        return "/v1/images/generations","application/json",json.dumps(body,ensure_ascii=False).encode("utf8")
    fields=body.copy()
    refs=fields.pop("references")
    fields["prompt"]=fields["prompt"] or IMAGE_ONLY_PROMPT
    return multipart(fields,refs)

