"""Read, index and export members under the current Windows project grant."""
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from pathlib import PurePosixPath
import base64
import codecs
import os
import tempfile
import zipfile

import local_members as members

INDEX_LIMIT = 2000
INDEX_SCAN_LIMIT = 8192
ZIP_ENTRIES = 4096
ZIP_SCAN_LIMIT = 16384
ZIP_BYTES = 64 << 20
CHUNK = 256 << 10
IMAGE_LIMIT = 10 << 20


class ScanLimit(ValueError):
    pass


def scan_budget(limit,authorize):
    seen=0
    def tick():
        nonlocal seen
        seen+=1
        if seen>limit:
            raise ScanLimit("目录过大，已达到扫描上限")
        if seen%32==0:
            authorize()
    return tick


def children_of(project,lease,secret,folder,strict,tick):
    with members.checked_member(project,lease,secret,folder) as (fd,directory,_):
        if not directory:
            raise ValueError("请选择目录")
        yield from members.children(project,lease,secret,folder["path"],fd,strict,tick)


def walk(project,lease,secret,folder,authorize,strict=False):
    pending=[folder]
    tick=scan_budget(ZIP_SCAN_LIMIT if strict else INDEX_SCAN_LIMIT,authorize)
    while pending:
        authorize()
        for row in children_of(project,lease,secret,pending.pop(),strict,tick):
            if row["directory"]:
                pending.append(row)
            yield row


def check_access(project,lease,connected):
    if connected is not None:
        connected()
    project.check(lease)


def index(project,lease,secret,connected=None):
    def authorize():
        check_access(project,lease,connected)
    with members.scoped(project,"") as (_,key,directory,stat):
        root=members.reference(secret,lease,"",key,directory,stat)
        rows=[]
        try:
            rows.extend(islice(walk(project,lease,secret,root,authorize),INDEX_LIMIT+1))
        except ScanLimit:
            truncated=True
        else:
            truncated=len(rows)>INDEX_LIMIT
    authorize()
    return {"items":rows[:INDEX_LIMIT],"truncated":truncated}


def image_type(data):
    for prefix,mime in ((b"\x89PNG\r\n\x1a\n","image/png"),(b"\xff\xd8\xff","image/jpeg"),
                        (b"GIF87a","image/gif"),(b"GIF89a","image/gif")):
        if data.startswith(prefix):
            return mime
    if data.startswith(b"RIFF") and data[8:12]==b"WEBP":
        return "image/webp"


def text_preview(data,size):
    truncated=len(data)<size
    utf16=data.startswith((codecs.BOM_UTF16_LE,codecs.BOM_UTF16_BE))
    if not utf16 and b"\x00" in data:
        return {"kind":"binary","size":size}
    try:
        encoding="utf-16" if utf16 else "utf-8-sig"
        text=codecs.getincrementaldecoder(encoding)().decode(data,final=not truncated)
    except UnicodeDecodeError:
        return {"kind":"binary","size":size}
    return {"kind":"text","text":text,"size":size,"truncated":truncated,"editable":not utf16 and not truncated}


def preview(project,lease,secret,item):
    with members.checked_member(project,lease,secret,item) as (fd,directory,stat):
        if directory:
            raise ValueError("请选择文件")
        front=os.read(fd,members.LIMIT)
        mime=image_type(front)
        result=text_preview(front,stat.st_size)
        if front.startswith(b"%PDF-"):
            result={"kind":"pdf","size":stat.st_size}
        if mime and stat.st_size<=IMAGE_LIMIT:
            with os.fdopen(fd,"rb",closefd=False) as stream:
                data=front+stream.read()
            if len(data)!=stat.st_size:
                raise OSError("文件长度已改变")
            result={"kind":"image","mime":mime,"base64":base64.b64encode(data).decode("ascii"),"size":len(data)}
        project.check(lease)
        return result


@dataclass
class Transfer:
    name: str
    size: int
    read: object
    authorize: object

    def chunks(self):
        remaining=self.size
        while remaining:
            self.authorize()
            data=self.read(min(CHUNK,remaining))
            if not data:
                raise OSError("文件长度已改变")
            self.authorize()
            remaining-=len(data)
            yield data


def add_file(archive,relative,project,lease,secret,item,remaining,authorize):
    with members.checked_member(project,lease,secret,item) as (fd,_,stat):
        if stat.st_size>remaining:
            raise ValueError("目录过大，无法打包下载")
        transfer=Transfer(relative,stat.st_size,lambda size:os.read(fd,size),authorize)
        with archive.open(relative,"w") as target:
            for chunk in transfer.chunks():
                target.write(chunk)
        return stat.st_size


def build_zip(stream,project,lease,secret,folder,authorize):
    used=0
    base=PurePosixPath(folder["path"])
    with zipfile.ZipFile(stream,"w",zipfile.ZIP_DEFLATED) as archive:
        for count,row in enumerate(walk(project,lease,secret,folder,authorize,strict=True),1):
            if count>ZIP_ENTRIES:
                raise ValueError("目录成员过多，无法打包下载")
            relative=PurePosixPath(row["path"]).relative_to(base).as_posix()
            if row["directory"]:
                archive.writestr(relative+"/",b"")
            else:
                used+=add_file(archive,relative,project,lease,secret,row,ZIP_BYTES-used,authorize)


@contextmanager
def download(project,lease,secret,item,connected=None):
    def authorize():
        check_access(project,lease,connected)
    with members.checked_member(project,lease,secret,item) as (fd,directory,stat):
        name=PurePosixPath(item["path"]).name
        if not name:
            raise ValueError("请选择工程内的成员")
        if directory:
            with tempfile.TemporaryFile() as stream:
                build_zip(stream,project,lease,secret,item,authorize)
                size=stream.tell()
                stream.seek(0)
                authorize()
                yield Transfer(name+".zip",size,stream.read,authorize)
        else:
            authorize()
            yield Transfer(name,stat.st_size,lambda size:os.read(fd,size),authorize)
