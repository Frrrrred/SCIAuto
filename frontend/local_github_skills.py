"""Import ordinary files from a selected skill in a commit-pinned public GitHub snapshot."""
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import re
from urllib.parse import unquote
from urllib.request import build_opener,HTTPRedirectHandler,Request
from urllib.error import URLError
from zipfile import BadZipFile,ZipFile
import local_skill_package as packages
from local_skill_package import PackageError

SNAPSHOT_LIMIT=64<<20
ENTRY_LIMIT=30000
URL=re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9_.-]+)/(?:tree|commit)/([0-9a-fA-F]{40})(?:/([^?#]*))?")

@dataclass(frozen=True)
class Source:
    repository:str
    commit:str
    directory:str

def parse_url(value):
    match=URL.fullmatch(value) if isinstance(value,str) else None
    if not match:raise PackageError("请输入包含完整 40 位提交号的 GitHub 链接")
    owner,repo,commit,path=match.groups()
    packages.members.parts(repo)
    directory=unquote(path or "").removesuffix("/")
    packages.members.parts(directory)
    return Source(owner+"/"+repo,commit.lower(),directory)

class DirectSnapshot(HTTPRedirectHandler):
    def redirect_request(self,*args):
        raise PackageError("仓库下载发生重定向，请核对公开来源")

@lru_cache(maxsize=1)
def download(repository,commit):
    request=Request(f"https://codeload.github.com/{repository}/zip/{commit}",headers={"User-Agent":"SCIAuto skill import"})
    try:
        with build_opener(DirectSnapshot()).open(request,timeout=25) as stream:
            data=stream.read(SNAPSHOT_LIMIT+1)
    except (URLError,TimeoutError,OSError) as error:
        raise PackageError("无法读取公开仓库的固定提交，请核对地址或连接") from error
    if len(data)>SNAPSHOT_LIMIT:raise PackageError("仓库快照超过 64 MiB")
    return data

def snapshot(ref):
    raw=download(ref.repository,ref.commit)
    try:archive=ZipFile(BytesIO(raw))
    except BadZipFile as error:raise PackageError("仓库快照格式无效") from error
    if archive.comment!=ref.commit.encode() or len(archive.infolist())>ENTRY_LIMIT:
        archive.close()
        raise PackageError("仓库提交不匹配或快照条目过多")
    return archive

def root_prefix(archive,ref):
    expected=ref.repository.split("/")[1]+"-"+ref.commit+"/"
    names=archive.namelist()
    prefix=names[0].split("/")[0]+"/" if names else ""
    if prefix.casefold()!=expected.casefold():raise PackageError("仓库快照的根目录与提交不符")
    return prefix

def directories(archive,ref):
    root=root_prefix(archive,ref)
    folders=set()
    for info in archive.infolist():
        path=info.filename
        if path.startswith(root) and path.endswith("/SKILL.md"):
            folders.add(path[len(root):].removesuffix("SKILL.md").removesuffix("/"))
    if ref.directory:return [ref.directory] if ref.directory in folders else []
    return sorted(folders)

def list_skills(url):
    ref=parse_url(url)
    with snapshot(ref) as archive:
        return {"repository":ref.repository,"commit":ref.commit,"directories":directories(archive,ref)}

def selected_entries(archive,prefix):
    files={}
    for info in archive.infolist():
        if info.is_dir() or not info.filename.startswith(prefix):continue
        name=info.filename[len(prefix):]
        if name in files:raise PackageError("仓库子目录含同名文件")
        files[name]=info
    return files

def read_selection(url,directory):
    ref=parse_url(url)
    packages.members.parts(directory)
    with snapshot(ref) as archive:
        if directory not in directories(archive,ref):raise PackageError("请选择该提交中包含 SKILL.md 的目录")
        prefix=root_prefix(archive,ref)+(directory+"/" if directory else "")
        files=packages.read_entries(archive,selected_entries(archive,prefix))
    origin={"repository":ref.repository,"commit":ref.commit,"directory":directory,
            "files":[{"path":path,"size":len(data),"sha256":sha256(data).hexdigest()} for path,data in sorted(files.items())]}
    meta=packages.skills.metadata(files["SKILL.md"].decode("utf-8-sig"))
    origin["capability"]={k:meta.get(k) for k in ("name","capability","outputs","state","permissions","inputs","host","license","aliases")}
    origin["capability"]["kind"]="method"
    digest=sha256(json.dumps(origin,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return packages.from_files(files,digest,origin)
