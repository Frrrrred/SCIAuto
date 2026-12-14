"""Private Xvnc and Firefox session for one migrated SCIAuto project."""
import base64
import contextlib
import hashlib
import hmac
import html
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time


def project_root(home,key,owner):
    if not re.fullmatch("[a-f0-9]{32}",key):raise ValueError("invalid project")
    root=home/("sciauto-r3-"+key)
    if root.is_symlink():raise PermissionError("invalid project directory")
    with contextlib.closing(sqlite3.connect((root/"access.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        stored=db.execute("SELECT owner FROM access").fetchone()[0]
    if not hmac.compare_digest(stored,hashlib.sha256(owner.encode()).hexdigest()):
        raise PermissionError("owner required")
    return root


def artifact(root):
    target=root/"result.json"
    if target.is_symlink() or not target.is_file():raise FileNotFoundError("missing project result")
    return target


def workspace_target(root: Path, *, allow_general: bool = False) -> Path:
    res = root / "result.json"
    if res.is_file() and not res.is_symlink():
        return res
    if not allow_general:
        return artifact(root)
    files_dir = root / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    entries = sorted(p.relative_to(files_dir).as_posix() for p in files_dir.rglob("*") if p.is_file() and not p.is_symlink())
    items_html = "".join(f"<li><code>{html.escape(name)}</code></li>" for name in entries[:100]) or "<li><em>(工作区暂无文件)</em></li>"
    welcome = root / ".sciauto-desktop-home.html"
    html_doc = (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<title>SCIAuto Remote Linux Workspace</title>"
        "<style>body{font:14px/1.6 system-ui,sans-serif;margin:2rem;color:#0f172a;background:#f8fafc}"
        "main{max-width:720px;background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:1.5rem}</style>"
        f"</head><body><main><h1>SCIAuto 远端科研桌面</h1><p>工作区目录：<code>{html.escape(str(files_dir))}</code></p>"
        f"<h2>当前工程文件 ({len(entries)})</h2><ul>{items_html}</ul></main></body></html>\n"
    )
    welcome.write_text(html_doc, encoding="utf-8")
    return welcome


def birth(pid):
    try:
        stat=(Path("/proc")/str(int(pid))/"stat").read_text().rsplit(")",1)[1].split()
        return int(stat[19]) if stat[0]!="Z" else None
    except (FileNotFoundError,ProcessLookupError):return None


def same_process(record):
    return bool(record.get("born")) and birth(record["pid"])==record["born"]


def atomic(path,value):
    tmp=path.with_name(path.name+".new")
    tmp.write_text(json.dumps(value),encoding="utf8")
    os.replace(str(tmp),str(path))


def spawn(area,state,name,command,env):
    with (area/(name+".log")).open("ab") as log:
        proc=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=log,stderr=log,env=env,
                              start_new_session=True,close_fds=True)
    rec={"pid":proc.pid,"born":birth(proc.pid)}
    state[name]=rec
    atomic(area/"state.json",state)
    return proc


def session_member(path,sid):
    try:
        if path.stat().st_uid!=os.getuid():return None
        fields=(path/"stat").read_text().rsplit(")",1)[1].split()
        if fields[0]=="Z" or int(fields[3])!=sid:return None
        return {"pid":int(path.name),"born":int(fields[19])}
    except (FileNotFoundError,ProcessLookupError):return None


def members(record,area,observed):
    sid=record["pid"]
    current=birth(sid)
    if current is not None and current!=record["born"]:raise RuntimeError("desktop process identity changed")
    result=[]
    for path in Path("/proc").glob("[0-9]*"):
        member=session_member(path,sid)
        if member:result.append(member)
    if result and current is None and not any((m["pid"],m["born"]) in observed or private_member(m,area) for m in result):
        raise RuntimeError("desktop process ownership unavailable")
    observed.update((m["pid"],m["born"]) for m in result)
    return result


def private_member(member,area):
    try:env=Path("/proc",str(member["pid"]),"environ").read_bytes()
    except (PermissionError,FileNotFoundError,ProcessLookupError):return False
    return b"XAUTHORITY="+os.fsencode(area/"Xauthority") in env.split(b"\0")


def stop_group(record,area):
    observed=set()
    for sig in (signal.SIGTERM,signal.SIGKILL):
        for member in members(record,area,observed):
            if same_process(member):
                with contextlib.suppress(ProcessLookupError):os.kill(member["pid"],sig)
        for _ in range(12):
            if not members(record,area,observed):return
            time.sleep(.15)
    raise RuntimeError("desktop child processes did not stop")


def stop(area,state):
    for name in ("firefox","display"):
        if name in state:stop_group(state[name],area)
    shutil.rmtree(str(area))


def show_number():
    for number in range(100,400):
        if not Path("/tmp/.X%d-lock"%number).exists() and not Path("/tmp/.X11-unix/X%d"%number).exists():
            return number
    raise RuntimeError("no free display")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]


def wait_for(check,proc,description):
    deadline=time.monotonic()+18
    while time.monotonic()<deadline:
        value=check()
        if value:return value
        if proc.poll() is not None:raise RuntimeError(description+" exited")
        time.sleep(.15)
    raise RuntimeError(description+" timeout")


def xenv(area,state):
    env=dict(os.environ,DISPLAY=":"+str(state["number"]),XAUTHORITY=str(area/"Xauthority"))
    for name in ("DBUS_SESSION_BUS_ADDRESS","WAYLAND_DISPLAY","SESSION_MANAGER"):env.pop(name,None)
    return env


def check_display(env):
    proc=subprocess.run(["xdpyinfo"],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=3)
    return proc.returncode==0


def listen_addresses(record,port):
    fds=Path("/proc")/str(record["pid"])/"fd"
    links={os.readlink(str(p)) for p in fds.iterdir() if p.is_symlink()}
    found=[]
    for name in ("tcp","tcp6"):
        for line in (Path("/proc/net")/name).read_text().splitlines()[1:]:
            fields=line.split()
            addr,porthex=fields[1].split(":")
            if fields[3]=="0A" and "socket:["+fields[9]+"]" in links and int(porthex,16)==port:
                found.append(addr)
    return found


def private_listener(state):
    allowed={"0100007F","00000000000000000000000001000000"}
    found=listen_addresses(state["display"],state["port"])
    if not found or not set(found)<=allowed:raise PermissionError("private display listener unavailable")
    return found


def vnc_password(owner,nonce):
    raw=hmac.new(owner.encode(),("desktop/"+nonce).encode(),hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw).decode()[:8]


def start_display(area,state,owner):
    env=xenv(area,state)
    xauth=area/"Xauthority"
    xauth.touch(mode=0o600)
    subprocess.run(["xauth","-f",str(xauth)],input=("add "+env["DISPLAY"]+" . "+secrets.token_hex(16)+"\n").encode(),
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=5)
    encoded=subprocess.check_output(["vncpasswd","-f"],input=(vnc_password(owner,state["nonce"])+"\n").encode(),timeout=5)
    if len(encoded)!=8:raise RuntimeError("VNC password setup failed")
    passwd=area/"vnc.pass"
    passwd.write_bytes(encoded)
    args=["Xvnc",env["DISPLAY"],"-geometry","1080x720","-depth","24","-localhost","-rfbport",str(state["port"]),
          "-rfbauth",str(passwd),"-auth",str(xauth),"-nolisten","tcp","-desktop","SCIAuto"]
    proc=spawn(area,state,"display",args,env)
    wait_for(lambda:check_display(env),proc,"Xvnc")
    private_listener(state)


def window(env):
    data=subprocess.check_output(["xwininfo","-root","-tree"],env=env,stderr=subprocess.DEVNULL,timeout=4).decode("utf8","replace")
    for line in data.splitlines():
        match=re.match(r'\s*(0x[0-9a-f]+) "([^"]*)": \("[^"]*" "Firefox"\)\s+(\d+)x(\d+)',line,re.I)
        if match and int(match[3])>200 and int(match[4])>150:return {"xid":match[1],"title":match[2]}
    return None


def start_firefox(area,state,target):
    profile=area/"profile"
    profile.mkdir(mode=0o700)
    prefs={"devtools.jsonview.enabled":False,"browser.sessionstore.interval":1000,"browser.shell.checkDefaultBrowser":False,
           "browser.startup.homepage_override.mstone":"ignore","browser.aboutwelcome.enabled":False,"datareporting.healthreport.uploadEnabled":False,
           "startup.homepage_welcome_url":"","startup.homepage_welcome_url.additional":"","datareporting.policy.dataSubmissionEnabled":False,
           "browser.tabs.warnOnClose":False,"browser.startup.firstrunSkipsHomepage":True}
    (profile/"user.js").write_text("".join("user_pref("+json.dumps(k)+","+json.dumps(v)+");\n" for k,v in prefs.items()))
    env=xenv(area,state)
    args=["firefox","--no-remote","--new-instance","--profile",str(profile),"-offline","--width","1060","--height","695",target.as_uri()]
    proc=spawn(area,state,"firefox",args,env)
    win=wait_for(lambda:window(env),proc,"Firefox")
    focus_window(env,win["xid"])


def focus_window(env,xid):
    import ctypes as c
    api=c.CDLL("libX11.so.6")
    api.XOpenDisplay.argtypes=[c.c_char_p]
    api.XOpenDisplay.restype=c.c_void_p
    api.XSetInputFocus.argtypes=[c.c_void_p,c.c_ulong,c.c_int,c.c_ulong]
    api.XCloseDisplay.argtypes=[c.c_void_p]
    os.environ["XAUTHORITY"]=env["XAUTHORITY"]
    display=api.XOpenDisplay(env["DISPLAY"].encode())
    if not display:raise RuntimeError("private X display unavailable")
    try:api.XSetInputFocus(display,int(xid,16),2,0)
    finally:api.XCloseDisplay(display)


def start(area,owner,target):
    area.mkdir(mode=0o700)
    state={}
    try:
        state.update(nonce=secrets.token_hex(16),number=show_number(),port=free_port())
        atomic(area/"state.json",state)
        start_display(area,state,owner)
        start_firefox(area,state,target)
        return state
    except BaseException:
        stop(area,state)
        raise


def receipt(area,state,target):
    if not all(same_process(state[k]) for k in ("display","firefox")):raise RuntimeError("desktop session ended")
    return {"session":state["nonce"],"display":state["number"],"displayProcess":state["display"],"browserProcess":state["firefox"],
            "window":window(xenv(area,state)),"source":target.as_uri(),"host":socket.gethostname(),"localAddresses":private_listener(state)}


def respond(data):
    sys.stdout.buffer.write(json.dumps(data).encode()+b"\n")
    sys.stdout.buffer.flush()


def relay(sock):
    reader=sys.stdin.buffer
    while True:
        ready=select.select([sock,reader],[],[],90)[0]
        if not ready:continue
        if sock in ready:
            chunk=sock.recv(65536)
            if not chunk:return
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
        if reader in ready:
            chunk=os.read(reader.fileno(),65536)
            if not chunk:return
            sock.sendall(chunk)


def finish(area,expected):
    if not re.fullmatch("[a-f0-9]{32}",expected):raise ValueError("missing desktop identity")
    if area.is_dir():
        state=json.loads((area/"state.json").read_text())
        if state["nonce"]!=expected:raise RuntimeError("desktop session changed")
        stop(area,state)
    return respond({"closed":True,"session":expected})


def dispatch(req):
    import fcntl
    root=project_root(Path.home(),req["project"],req["owner"])
    area=root/".sciauto-gui"
    if area.is_symlink():raise PermissionError("invalid desktop area")
    with (root/"access.sqlite3").open("rb") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if req["op"]=="finish":
            return finish(area,req["session"])
        if req["op"] not in ("open","reconnect"):raise ValueError("invalid operation")
        target=workspace_target(root, allow_general=bool(req.get("generalDesktop") or req.get("allowGeneral")))
        if area.exists():state=json.loads((area/"state.json").read_text())
        elif req["op"]=="reconnect":raise FileNotFoundError("desktop session unavailable")
        else:state=start(area,req["owner"],target)
        result=receipt(area,state,target)
        sock=socket.create_connection(("127.0.0.1",state["port"]),timeout=5)
        sock.settimeout(None)
        result["password"]=vnc_password(req["owner"],state["nonce"])
        respond(result)
    with sock:relay(sock)


def main():
    os.umask(0o077)
    try:
        data=sys.stdin.buffer.readline(4097)
        if len(data)>4096:raise ValueError("request too large")
        dispatch(json.loads(data.decode("ascii")))
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError,sqlite3.Error) as exc:
        respond({"error":type(exc).__name__,"reason":str(exc)[:140] if isinstance(exc,RuntimeError) else ""})


if __name__=="__main__":main()
