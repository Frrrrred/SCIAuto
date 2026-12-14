"""Exercise a newly installed edition over loopback with two distinct persisted conversations."""
from contextlib import contextmanager
import os
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import subprocess
import sys
from threading import Event, Thread
from urllib.request import Request, urlopen
from urllib.parse import urlsplit
from uuid import uuid4

# Guest scripts run with -I. The package carries the same privacy module next to
# these entry points as the one used by the source checkout.
import runpy
_privacy_file = Path(__file__).with_name("report_privacy.py")
if not _privacy_file.is_file():
    _privacy_file = Path(__file__).resolve().parents[2]/"release"/"report_privacy.py"
_privacy = runpy.run_path(str(_privacy_file))
redact = _privacy["redact"]
public_value = _privacy["public_value"]

MODEL = "ccs-claude-openai--gpt-6.1-sol"

def require(condition, message):
    if not condition:
        raise ValueError(message)

class SyntheticProvider(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self,media,data):
        self.send_response(200)
        self.send_header("Content-Type",media)
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path!="/v1/models":
            return self.send_error(404)
        self.respond("application/json",json.dumps({"data":[{"type":"model","id":MODEL,
                     "display_name":"Local synthetic counter"}]}).encode())

    def do_POST(self):
        if self.path!="/v1/messages":
            return self.send_error(404)
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt=body["messages"][-1]["content"]
        if body["model"]!=MODEL or prompt not in ("count-A","count-B"):
            return self.send_error(400)
        self.server.prompts.append(prompt)
        events=[("message_start",{"message":{"role":"assistant","model":"gpt-6.1-sol","content":[]}}),
                ("content_block_start",{"index":0,"content_block":{"type":"text","text":""}}),
                ("content_block_delta",{"index":0,"delta":{"type":"text_delta","text":"verified "+prompt}}),
                ("content_block_stop",{"index":0}),("message_delta",{"delta":{"stop_reason":"end_turn"}}),
                ("message_stop",{})]
        stream="".join("data: "+json.dumps({"type":name,**args})+"\r\n\r\n" for name,args in events)
        self.respond("text/event-stream",stream.encode())

def readable_bytes(pipe):
    if os.name != "nt":
        from select import select
        return 8192 if select([pipe], [], [], 0)[0] else 0
    import ctypes
    import msvcrt
    available = ctypes.c_ulong()
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(pipe.fileno()))
    kernel = ctypes.WinDLL("kernel32",use_last_error=True)
    if not kernel.PeekNamedPipe(handle,None,0,None,ctypes.byref(available),None):
        error = ctypes.get_last_error()
        if error in (109,232,233):
            return -1
        raise ctypes.WinError(error)
    return min(8192,available.value)


def collect_diagnostics(pipe, finished, captured):
    limit = 256 * 1024
    while True:
        ready = readable_bytes(pipe)
        if ready < 0 or (finished.is_set() and (not ready or len(captured)>limit)):
            return
        if ready:
            part = os.read(pipe.fileno(),ready)
            if not part:
                return
            captured.extend(part[:max(0,limit+1-len(captured))])
        else:
            finished.wait(.05)


def emit_diagnostics(captured, bootstrap, exit_code):
    if not captured:
        return
    fragment = urlsplit(bootstrap).fragment if bootstrap else ""
    if not fragment:
        print("Desktop diagnostics withheld before private startup confirmation; exit",exit_code,file=sys.stderr)
        return
    if len(captured)>256*1024:
        # Discard the unfinished last line. A fragment could span the truncation point.
        captured = captured.rpartition(b"\n")[0]+b"\n[desktop diagnostics truncated]\n"
    sys.stderr.write(redact(captured.decode("utf8", errors="replace"),secret=fragment))


@contextmanager
def private_desktop(command):
    """Return a managed child and its bootstrap URL on a dedicated inherited pipe."""
    import struct
    read_fd, write_fd = os.pipe()
    try:
        if os.name == "nt":
            import msvcrt
            handle = msvcrt.get_osfhandle(write_fd)
            os.set_handle_inheritable(handle, True)
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {"handle_list": [handle]}
            options = {"startupinfo": startup, "close_fds": True}
        else:
            handle = write_fd
            options = {"pass_fds": (write_fd,)}
        with subprocess.Popen([*command, "--bootstrap-pipe", str(handle)],
                              stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              encoding="utf8", errors="replace", **options) as child:
            bootstrap = None
            captured = bytearray()
            finished = Event()
            reader = Thread(target=collect_diagnostics,args=(child.stderr,finished,captured))
            reader.start()
            os.close(write_fd)
            write_fd = None
            try:
                with os.fdopen(read_fd, "rb", closefd=False) as channel:
                    size = channel.read(4)
                    if len(size) != 4 or not 1 <= struct.unpack("!I", size)[0] <= 4096:
                        raise ValueError("No private bootstrap response")
                    data = channel.read(struct.unpack("!I", size)[0])
                    if len(data) != struct.unpack("!I", size)[0]:
                        raise ValueError("Incomplete bootstrap response")
                    bootstrap = data.decode("utf8")
                    try:
                        yield child, bootstrap
                    except Exception as error:
                        _privacy["reraise_public"](error, secret=urlsplit(bootstrap).fragment)
            finally:
                child.stdin.close()
                try:
                    child.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=10)
                finished.set()
                reader.join()
                emit_diagnostics(captured, bootstrap, child.returncode)
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)


@contextmanager
def desktop(product, projects, provider):
    tool=Path(__file__).with_name("local_edition.py")
    exe=[sys.executable,"-I","-B",str(tool),"--root",str(product.parents[2]),"launch","--library",
         str(projects),"--worker-release",str(projects.parent/"worker-offline"),"--model-fixture-port",
         str(provider.server_port),"--no-browser","--managed"]
    with private_desktop(exe) as (child, bootstrap):
        try:
            url=urlsplit(bootstrap)
            require(url.hostname=="127.0.0.1" and bool(url.fragment),"Desktop did not publish a local session")
            origin=f"http://{url.netloc}"
            with urlopen(origin,timeout=10) as res:
                require(b"<title>SCIAuto</title>" in res.read(),"Restored workbench title missing")
            def call(action,**kwargs):
                req=Request(origin+"/local/"+action,data=json.dumps(kwargs).encode(),
                            headers={"Origin":origin,"Authorization":"Bearer "+url.fragment,
                                     "Content-Type":"application/json"})
                with urlopen(req,timeout=20) as res:
                    return json.load(res)
            yield call
        finally:
            child.stdin.close()
            try:
                require(child.wait(timeout=20)==0,"Product did not exit cleanly")
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise
    with socket.socket() as probe:
        require(probe.connect_ex(("127.0.0.1",url.port))!=0,"Desktop listener leaked")

def exercise(product, folder):
    require(not folder.exists(),"Clean smoke requires a fresh library")
    with ThreadingHTTPServer(("127.0.0.1",0),SyntheticProvider) as provider:
        provider.prompts=[]
        thread=Thread(target=provider.serve_forever)
        thread.start()
        try:
            chats={}
            with desktop(product,folder,provider) as api:
                project=api("create",name="New counts")["id"]
                for name in ("count-A","count-B"):
                    chat=api("new-chat",project=project)["id"]
                    params={"project":project,"chat":chat}
                    version=api("models",**params)["version"]
                    api("choose",**params,version=version,model=MODEL)
                    status=api("send",**params,model=MODEL,version=version,intent=uuid4().hex,prompt=name)
                    require(status["status"]=="done","Synthetic message failed: "+str(status))
                    chats[chat]=[{"role":"user","content":name},{"role":"assistant","content":"verified "+name}]
            with desktop(product,folder,provider) as api:
                for chat,messages in chats.items():
                    actual=api("history",project=project,chat=chat)["messages"]
                    require(actual==messages,"Reopened history differs")
            require(len(chats)==2 and provider.prompts==["count-A","count-B"],"Unexpected call count")
            return {"project":project,"chats":chats,"businessRequests":len(provider.prompts),
                    "bothDesktopProcessesExited":True,"bothDesktopPortsClosed":True}
        finally:
            provider.shutdown()
            thread.join()

if __name__=="__main__":
    print(json.dumps(exercise(Path(sys.argv[1]),Path(sys.argv[2])),ensure_ascii=True))
