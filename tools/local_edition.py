"""Stage and switch a private SCIAuto edition without relocating any project."""
import argparse
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
from threading import Thread
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

if os.name == "nt":
    import msvcrt
else:
    import fcntl


_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _is_reparse_or_symlink(path: Path) -> bool:
    if os.path.islink(path):
        return True
    st = path.lstat()
    return bool(stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR))


def _entry_is_link(entry: os.DirEntry) -> bool:
    if entry.is_symlink():
        return True
    st = entry.stat(follow_symlinks=False)
    return bool(stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR))


def _ensure_no_links(folder: Path) -> None:
    if _is_reparse_or_symlink(folder):
        raise ValueError("版本目录中不能含链接")
    stack = [folder]
    while stack:
        cur = stack.pop()
        with os.scandir(cur) as it:
            for entry in it:
                if _entry_is_link(entry):
                    raise ValueError("版本目录中不能含链接")
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))


def inventory(folder):
    folder = Path(folder)
    if _is_reparse_or_symlink(folder):
        raise ValueError("版本目录中不能含链接")
    result = {}
    stack = [("", folder)]
    while stack:
        prefix, cur = stack.pop()
        with os.scandir(cur) as it:
            entries = sorted(it, key=lambda e: e.name, reverse=True)
        for entry in entries:
            if _entry_is_link(entry):
                raise ValueError("版本目录中不能含链接")
            rel = f"{prefix}{entry.name}" if prefix else entry.name
            if entry.is_dir(follow_symlinks=False):
                stack.append((rel + "/", Path(entry.path)))
            elif entry.is_file(follow_symlinks=False):
                with open(entry.path, "rb") as src:
                    result[rel] = hashlib.file_digest(src, "sha256").hexdigest()
    return result


def digest(files):
    return hashlib.sha256(json.dumps(files,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def checked(root,revision):
    if not re.fullmatch("[a-f0-9]{64}",revision):raise ValueError("版本标识无效")
    home=root/"versions"/revision
    files=inventory(home/"product")
    if digest(files)!=revision or json.loads((home/"files.json").read_bytes())!=files:
        raise ValueError("版本的文件清单或内容已改变")
    return home


def install_launcher(root):
    here=Path(__file__).resolve()
    for source,relative in ((here,Path("tools/local_edition.py")), (here.parents[1]/"SCIAuto.cmd",Path("SCIAuto.cmd"))):
        target=root/relative
        content=source.read_bytes()
        if target.is_file() and target.read_bytes()==content:
            continue
        target.parent.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=target.parent) as tmp:
            staged=Path(tmp)/target.name
            staged.write_bytes(content)
            staged.replace(target)


def source_identity(root, path, directory=False):
    root = root.absolute()
    path = path.absolute()
    relative = path.relative_to(root)
    current = root
    for part in ("", *relative.parts):
        if part:
            current = current / part
        info = current.lstat()
        if _is_reparse_or_symlink(current):
            raise ValueError("版本来源不能含链接")
        expected = stat.S_ISDIR if current != path or directory else stat.S_ISREG
        if not expected(info.st_mode):
            raise ValueError("版本来源包含非普通文件或目录")
    return info


def copy_source(root, path, target):
    expected = source_identity(root, path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        actual = os.fstat(source.fileno())
        if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(expected, actual):
            raise ValueError("版本来源在复制前发生变化")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as dest:
            shutil.copyfileobj(source, dest)
        after = source_identity(root, path)
        if not os.path.samestat(actual, after) or (actual.st_size, actual.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("版本来源在复制期间发生变化")


def copy_source_tree(root, folder, target, ignore):
    before = source_identity(root, folder, directory=True)
    target.mkdir(parents=True)
    for path in folder.iterdir():
        if path.name in ignore or path.suffix == ".pyc":
            continue
        if _is_reparse_or_symlink(path):
            raise ValueError("版本来源不能含链接")
        if stat.S_ISDIR(path.lstat().st_mode):
            copy_source_tree(root, path, target/path.name, ignore)
        else:
            copy_source(root, path, target/path.name)
    after = source_identity(root, folder, directory=True)
    if not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns:
        raise ValueError("版本来源目录在复制期间发生变化")


def copy_frontend(front,target):
    source_identity(front, front, directory=True)
    if not (front/"local_server.py").is_file():
        raise ValueError("缺少 SCIAuto 后端入口")
    target.mkdir(parents=True)
    modules = [front]
    rpc = front / "rpc"
    if os.path.lexists(rpc):
        source_identity(front, rpc, directory=True)
        modules.append(rpc)
    for folder in modules:
        for file in folder.glob("*.py"):
            if not file.name.startswith("test_"):
                copy_source(front, file, target / file.relative_to(front))
    for name in ("terminal-helper.cjs","ssh-password.sh","research-browser.mjs"):
        helper=front/name
        if os.path.lexists(helper):
            copy_source(front, helper, target/name)


def copy_backend(source,product):
    source_identity(source, source, directory=True)
    front=source/"frontend" if os.path.lexists(source/"frontend") else source
    copy_frontend(front,product/"frontend")
    copy_image_decoder(source,product)
    for folder in ("workbench","sciauto","release"):
        copy_source_tree(source, source/folder, product/folder, {"tests","__pycache__"})
    for relative in ("tools/host_skill.py","LICENSE"):
        path=source/relative
        if os.path.lexists(path):
            copy_source(source, path, product/relative)


def copy_image_decoder(source,product):
    cache=source/"image-deps"
    if os.path.lexists(cache):
        source_identity(source, cache, directory=True)
    else:
        work=source.resolve().parent.parent/"work"
        cache=work/"sciauto-image-deps"
        if not os.path.lexists(cache):
            return
        source_identity(work, cache, directory=True)
    for abi in cache.glob("cp3[0-9][0-9]"):
        source_identity(cache, abi, directory=True)
        for package in [abi/"PIL",*abi.glob("pillow-*.dist-info")]:
            copy_source_tree(cache, package, product/"image-deps"/abi.name/package.name, {"__pycache__"})


def bound_paths(root):
    path=root/"paths.json"
    if not path.exists():
        return root/"projects",root/"worker"
    data=json.loads(path.read_bytes())
    return Path(data["library"]),Path(data["workerRelease"])


def bind_paths(root,site,library,worker_release,source=None):
    with locked(root):
        path=root/"paths.json"
        if path.is_file():
            return
        default_library,default_worker=bound_paths(root)
        work = None
        if site.parent.parent.name == "sciauto-renderer-1.1.5":
            work = site.resolve().parents[2]
        elif source is not None and site.parent.name == "local-builds":
            origin = source.resolve()
            home = origin.parent.parent / "work" / "sciauto-renderer-1.1.5"
            namespace = hashlib.sha256((os.path.normcase(str(origin)) + chr(0) + os.path.normcase(str(home))).encode()).hexdigest()
            if home.is_dir() and site.parent.parent.name == namespace:
                work = home.parent
        if work and not (root/"selection.json").exists() and not default_library.exists():
            default_library, default_worker = work/"sciauto-projects", work/"sciauto-worker-r2"
        data={"library":str((library or default_library).resolve()),"workerRelease":str((worker_release or default_worker).resolve())}
        with TemporaryDirectory(dir=root) as tmp:
            fresh=Path(tmp)/"paths.json"
            fresh.write_text(json.dumps(data),encoding="utf8")
            fresh.replace(path)


def check_staged_site(product,files,renderer):
    attached={name.removeprefix("site/"):value for name,value in files.items() if name.startswith("site/")}
    if digest(attached)!=renderer:raise ValueError("复制后的界面与冻结版本不符")
    path=product/"release/renderer-inventory.json"
    if path.is_file():
        record=json.loads(path.read_bytes())
        listed={name:entry["sha256"] for name,entry in record["outputs"].items()}
        if record["renderer"]!=renderer or listed!=attached:raise ValueError("来源清单与安装界面不符")


def stage(root,source,site,library=None,worker_release=None):
    if not re.fullmatch(r"[a-f0-9]{64}", site.name) or not site.is_dir():
        raise ValueError("界面与指定版本不相符")
    _ensure_no_links(site)
    target=root/"versions"
    target.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=target) as tmp:
        draft=Path(tmp)/"edition"
        product=draft/"product"
        copy_backend(source,product)
        shutil.copytree(site,product/"site")
        files=inventory(product)
        check_staged_site(product,files,site.name)
        revision=digest(files)
        (draft/"files.json").write_text(json.dumps(files,sort_keys=True),encoding="utf8")
        dest=target/revision
        reused_existing=False
        try:draft.rename(dest)
        except FileExistsError:reused_existing=True
        if reused_existing:checked(root,revision)
        elif not (dest/"files.json").is_file():
            raise ValueError("版本的文件清单或内容已改变")
        bind_paths(root,site,library,worker_release,source)
        install_launcher(root)
        return revision


@contextmanager
def locked(root):
    root.mkdir(parents=True,exist_ok=True)
    with (root/"selection.lock").open("a+b") as stream:
        if os.name == "nt":
            stream.seek(0)
            msvcrt.locking(stream.fileno(),msvcrt.LK_LOCK,1)
            try:yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
        else:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def selection(root):
    path=root/"selection.json"
    return json.loads(path.read_bytes()) if path.is_file() else {"current":None,"previous":None}


def activate(root,revision=None,*,record=None):
    with locked(root):
        old=selection(root)
        if record is not None:
            revision=old.get(record)
            if not isinstance(revision,str) or not revision:
                raise ValueError("未找到所选本机版本记录")
        elif revision is None:
            revision=old["previous"]
        if not revision:raise ValueError("尚无可回退的版本")
        checked(root,revision)
        if old["current"]==revision:return revision
        fresh=root/("selection-"+uuid4().hex+".tmp")
        with fresh.open("x",encoding="utf8") as stream:
            json.dump({"current":revision,"previous":old["current"]},stream)
            stream.flush()
            os.fsync(stream.fileno())
        fresh.replace(root/"selection.json")
        return revision


def edition_library(args):
    from local_backend import Library
    library_path,worker=bound_paths(args.root)
    library=Library(args.library or library_path,args.project,worker_release=args.worker_release or worker)
    if args.model_fixture_port:
        from workbench.models import Endpoint
        exe=Path(sys.executable)
        with exe.open("rb") as file:hashcode=hashlib.file_digest(file,"sha256").hexdigest()
        library.endpoint=Endpoint(str(exe),hashcode,args.model_fixture_port)
    else:
        from workbench.models import ensure_agy_gateway
        library.endpoint = ensure_agy_gateway()
    return library


def selected_product(root):
    revision=selection(root)["current"]
    if not revision:raise ValueError("请先选择本机版本")
    return checked(root,revision)/"product"


def export_skill(args):
    product=args.source_tree or selected_product(args.root)
    tool=product/"tools/host_skill.py"
    if not tool.is_file():
        raise ValueError("所选版本未包含技能导出工具")
    sys.path[:0]=[str(product/"frontend"),str(product)]
    from local_backend import Library
    if args.root:
        library=bound_paths(args.root)[0]
    else:
        from renderer import DEFAULT_HOME
        library=DEFAULT_HOME.parent/"sciauto-projects"
    export=runpy.run_path(str(tool))["export"]
    return export(Library(args.library or library,[]),args.project,args.skill,args.client,args.output)


def serve(args):
    product=selected_product(args.root)
    sys.path[:0]=[str(product/"frontend"),str(product)]
    scope = nullcontext(None)
    startup = None
    if (product/"frontend"/"local_login_startup.py").is_file():
        from local_login_startup import install_integration
        startup, scope = install_integration(args, bound_paths(args.root)[0])
    if getattr(args, "login_startup", False) and not (startup and startup.read()["enabled"]):
        return
    with scope as instance:
        serve_instance(args, product, startup, instance)


def serve_instance(args, product, startup, instance):
    token = getattr(args, "notification", None)
    background = getattr(args, "login_startup", False)
    if instance and not instance.owner and not token:
        if not background:
            instance.show()
        return
    library = edition_library(args)
    library.login_startup = startup
    bridge=None
    if (product/"frontend"/"local_notification_desktop.py").is_file():
        from local_notification_desktop import for_install
        bridge=for_install(args.root,product,library,bound_paths(args.root)[0])
    try:
        if token:
            if not bridge:raise PermissionError("此版本的通知入口未登记")
            if instance:
                if not bridge.receive(token, may_start=instance.claim):return
            elif not bridge.receive(token):return
        run_desktop(args,product,library,bridge,token,instance)
    finally:
        if bridge:bridge.close()


def run_desktop(args,product,library,bridge,token,instance=None):
    from local_server import server_for,open_ego
    library.native_notices=bridge
    server,url=server_for(product/"site",library,args.port)
    if bridge:
        server.routes["/local/system-notification"]=(bridge.publish,("project","chat","job","status"))
        if token or bridge.acquire():bridge.start(url)
    if args.managed:
        def wait_for_close():
            # A menu quit can end the interpreter while the parent's pipe is still open.
            # Reading the descriptor directly leaves no buffered-stdin lock at shutdown.
            fd=sys.stdin.fileno()
            while os.read(fd,4096):
                pass
            if not server.closing.is_set():
                server.request_quit()
        Thread(target=wait_for_close,daemon=True).start()
    with server:
        open_desktop = None
        if instance:
            from local_login_instance import watch_desktop
            if (product/"frontend/local_system_tray.py").is_file():
                open_desktop = watch_desktop(instance,args,server,url,product)
            else:
                watch_desktop(instance,args,server,url)
        if args.no_browser:
            from sciauto.launch_output import announce
            announce(url, getattr(args, "bootstrap_pipe", None))
        elif not token and not getattr(args,"login_startup",False):
            if open_desktop:
                Thread(target=open_desktop,name="SCIAuto workbench",daemon=True).start()
            else:
                open_ego(url)
        try:server.serve_forever()
        except KeyboardInterrupt:pass
    library.wait_for_exit()


def register_notifications(args):
    product=selected_product(args.root)
    sys.path[:0]=[str(product/"frontend"),str(product)]
    from local_notification_registration import install,uninstall
    action=install if args.action=="notify-install" else uninstall
    action(args.root,product/"release"/"SCIAutoNotify.exe")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    location=parser.add_mutually_exclusive_group(required=True)
    location.add_argument("--root",type=Path)
    location.add_argument("--installed",action="store_const",const=Path(__file__).resolve().parents[1],dest="root")
    location.add_argument("--source-tree",type=Path,help="从源码工作区导出技能")
    commands=parser.add_subparsers(dest="action",required=True)
    install=commands.add_parser("stage")
    install.add_argument("source",type=Path)
    install.add_argument("site",type=Path)
    install.add_argument("--library",type=Path,help="首次安装时绑定已有工程库")
    install.add_argument("--worker-release",type=Path,help="首次安装时绑定已有 Worker 目录")
    choice=commands.add_parser("select").add_mutually_exclusive_group(required=True)
    choice.add_argument("revision",nargs="?")
    choice.add_argument("--record",choices=("current","previous"),help="按已有本机记录选择并重新核验版本")
    commands.add_parser("rollback").set_defaults(revision=None,record=None)
    commands.add_parser("notify-install")
    commands.add_parser("notify-uninstall")
    notice=commands.add_parser("notify-open")
    notice.add_argument("notification")
    notice.set_defaults(library=None,worker_release=None,project=[],port=None,managed=False,no_browser=False,model_fixture_port=None)
    export=commands.add_parser("export-skill",help="将当前工程的单文件技能导出给本机宿主")
    export.add_argument("client",choices=["codex","claude","deepseek"])
    export.add_argument("project",help="工作台工程地址中的工程 ID")
    export.add_argument("skill",help="工程技能目录名")
    export.add_argument("output",type=Path,help="尚不存在的导出目录")
    export.add_argument("--library",type=Path,help="覆盖已绑定的工程库")
    launch=commands.add_parser("launch")
    launch.add_argument("--library",type=Path)
    launch.add_argument("--worker-release",type=Path)
    launch.add_argument("--project",action="append",type=Path,default=[])
    launch.add_argument("--port",type=int)
    launch.add_argument("--no-browser",action="store_true")
    launch.add_argument("--bootstrap-pipe", type=int, help=argparse.SUPPRESS)
    launch.add_argument("--login-startup",action="store_true",help="Windows 登录时在后台启动已安装的 SCIAuto")
    launch.add_argument("--managed",action="store_true",help="关闭标准输入后退出服务，供版本切换时使用")
    launch.add_argument("--model-fixture-port",type=int,help="用于合成演练，核对本机 Python 提供方身份")
    args=parser.parse_args()
    if args.action=="export-skill":
        print(json.dumps(export_skill(args),ensure_ascii=True))
        return
    if args.root is None:parser.error("此操作需要 --root")
    if args.action=="stage":print(stage(args.root,args.source,args.site,args.library,args.worker_release))
    elif args.action=="notify-open":
        try:serve(args)
        except (PermissionError, ValueError, KeyError, OSError, TimeoutError):
            if os.name == "nt":
                import ctypes
                ctypes.windll.user32.MessageBoxW(None,"此通知已失效，或当前无权打开对应的工程会话。","SCIAuto",0x40)
            else:
                print("此通知已失效，或当前无权打开对应的工程会话。", file=sys.stderr)
    elif args.action=="launch":serve(args)
    elif args.action in ("notify-install","notify-uninstall"):register_notifications(args)
    else:print(activate(args.root,args.revision,record=args.record))


if __name__=="__main__":
    try:main()
    except (ValueError,FileExistsError,PermissionError,KeyError) as error:raise SystemExit(str(error)) from error
