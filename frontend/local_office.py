"""Produce a read-only print preview from a signed project member."""
from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import zipfile

import local_host_files as files
import local_members
import local_office_process

INPUT_LIMIT = 32 << 20
OUTPUT_LIMIT = 64 << 20
EXPANDED_LIMIT = 128 << 20
TIMEOUT = 75
FILTERS = {ext:engine for engine,extensions in [
    ("writer","doc docx dotx docm dotm odt ott rtf"),
    ("calc","xls xlsx xlt xltx xlsm xlsb xltm ods ots"),
    ("impress","ppt pptx pps ppsx potx pptm ppsm potm odp otp")
] for ext in extensions.split()}
COMPOUND = {"doc","xls","xlt","ppt","pps"}


class PreviewError(ValueError):
    pass


def program():
    import shutil
    override = os.environ.get("SCIAUTO_LIBREOFFICE_BIN", "").strip()
    if override and Path(override).is_file():
        return Path(override)
    if os.name == "nt" and "ProgramFiles" in os.environ:
        pf = Path(os.environ["ProgramFiles"])
        primary = pf / "LibreOffice/program/soffice.com"
        if primary.is_file():
            return primary
        if str(pf).casefold() == r"c:\program files":
            alt = Path(os.environ.get("ProgramFiles(x86)", "")) / "LibreOffice/program/soffice.com"
            if alt.is_file():
                return alt
    else:
        for cand in (
            Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
            *(Path(p) for p in (shutil.which("soffice"), shutil.which("libreoffice")) if p),
        ):
            if cand.is_file():
                return cand
    raise PreviewError("未找到本机 LibreOffice，可下载原文件")


def profile(folder):
    user = folder/"profile/user"
    user.mkdir(parents=True)
    settings = ("DisableMacrosExecution","DisableActiveContent","BlockUntrustedRefererLinks","DisableOLEAutomation")
    properties = "".join(f'<prop oor:name="{name}" oor:op="fuse"><value>true</value></prop>' for name in settings)
    (user/"registrymodifications.xcu").write_text(
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        f'<item oor:path="/org.openoffice.Office.Common/Security/Scripting">{properties}</item>'
        '<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>'
        '<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>'
        '</oor:items>',encoding="utf8")
    return (folder/"profile").as_uri()


def check_package(source):
    try:
        from workbench.archive_budget import ArchiveBudget
        from contextlib import ExitStack
        with ExitStack() as stack:
            stream = stack.enter_context(source.open("rb"))
            budget = ArchiveBudget(members=4096,expanded=EXPANDED_LIMIT)
            try:
                if not budget.inspect(stream):
                    raise PreviewError("文档包无法读取，可下载原文件")
            except ValueError as error:
                raise PreviewError("文档包过大或格式无效，可下载原文件") from error
            package = stack.enter_context(zipfile.ZipFile(stream))
            members = package.infolist()
            if len(members)>4096 or sum(member.file_size for member in members)>EXPANDED_LIMIT:
                raise PreviewError("文档包过大，可下载原文件")
            names = set(package.namelist())
            if names.isdisjoint({"[Content_Types].xml","mimetype"}):
                raise PreviewError("文档包格式不受支持，可下载原文件")
    except zipfile.BadZipFile as error:
        raise PreviewError("文档包无法读取，可下载原文件") from error


def check_format(source,extension):
    with source.open("rb") as reader:
        header = reader.read(8)
    if extension == "rtf":
        valid = header.startswith(b"{\\rtf")
    elif extension in COMPOUND:
        valid = header == bytes.fromhex("d0cf11e0a1b11ae1")
    else:
        check_package(source)
        return
    if not valid:
        raise PreviewError("文件内容与扩展名不符，可下载原文件")


def convert(folder,source,authorize):
    ext = source.suffix[1:]
    check_format(source,ext)
    pdf_filter = f"pdf:{FILTERS[ext]}_pdf_Export"
    args = [program(),f"-env:UserInstallation={profile(folder)}","--headless","--nologo","--norestore",
            "--convert-to",pdf_filter,"--outdir",folder,source]
    try:
        code = local_office_process.run(args,folder,authorize,TIMEOUT)
    except TimeoutError as error:
        raise PreviewError("文档转换超时，可下载原文件") from error
    if code or not (folder/"preview.pdf").is_file():
        raise PreviewError("LibreOffice 无法转换此文档，可下载原文件")


def copy_member(target,size,fd,authorize):
    if size>INPUT_LIMIT:
        raise PreviewError("文档超过 32 MiB 预览上限，可下载原文件")
    transfer = files.Transfer(target.name,size,lambda n:os.read(fd,n),authorize)
    with target.open("xb") as output:
        for chunk in transfer.chunks():
            output.write(chunk)


@contextmanager
def pdf_transfer(folder,authorize):
    with (folder/"preview.pdf").open("rb") as pdf:
        size = os.fstat(pdf.fileno()).st_size
        if size>OUTPUT_LIMIT or pdf.read(5)!=b"%PDF-":
            raise PreviewError("转换后的预览无效或过大，可下载原文件")
        pdf.seek(0)
        authorize()
        yield files.Transfer("preview.pdf",size,pdf.read,authorize)


@contextmanager
def preview(project,lease,secret,item,connected=None):
    def authorize():
        files.check_access(project,lease,connected)
    with local_members.checked_member(project,lease,secret,item) as (fd,directory,stat):
        extension = Path(item["path"]).suffix.lower()[1:]
        if directory or extension not in FILTERS:
            raise PreviewError("请选择支持的 Office 文档")
        with TemporaryDirectory(prefix="sciauto-office-") as tmp:
            folder = Path(tmp)
            source = folder/("preview."+extension)
            copy_member(source,stat.st_size,fd,authorize)
            authorize()
            convert(folder,source,authorize)
            with pdf_transfer(folder,authorize) as result:
                yield result
