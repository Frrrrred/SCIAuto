"""Execute the edited cell as supplied in a fresh IPython kernel inside the offline image."""
import base64
import json
import platform
import re
import subprocess
import sys
from importlib.metadata import version

MAX_TEXT=16384
ANSI=re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def user_line(trace,count):
    if count is None:return None
    pattern=re.compile(r"^\s*Cell In\["+str(count)+r"\], line (\d+)",re.M)
    matches=[int(m[1]) for frame in trace for m in pattern.finditer(frame)]
    return matches[-1] if matches else None


class Capture:
    def __init__(self, figure_budget=None):
        self.parts={"stdout":[],"stderr":[],"display":[]}
        self.left=MAX_TEXT
        self.truncated=False
        self.figure_budget=figure_budget
        self.images=[]

    def add(self,channel,text):
        kept=text[:self.left]
        self.left-=len(kept)
        if kept:self.parts[channel].append(kept)
        if kept!=text:self.truncated=True

    def take(self,msg):
        kind=msg["msg_type"];content=msg["content"]
        if kind=="stream":
            self.add(content["name"],content["text"])
        elif kind in ("display_data","execute_result"):
            self.add("display",content["data"].get("text/plain","")+"\n")
            png=content["data"].get("image/png")
            if self.figure_budget is not None and png is not None:
                if not isinstance(png,str) or not png or not png.isascii() or len(png)>self.figure_budget or len(self.images)>=16:
                    self.truncated=True
                else:
                    self.images.append(png)
                    self.figure_budget-=len(png)

    def text(self):
        return {key:"".join(values).removesuffix("\n") if key=="display" else "".join(values)
                for key,values in self.parts.items()}


def failure(reply,count):
    frames=[ANSI.sub("",s) for s in reply.get("traceback",[])]
    return dict(name=reply["ename"][:200],message=reply["evalue"][:2048],line=user_line(frames,count),
                trace="\n".join(frames)[:8192])


def setup(payload):
    encoded=base64.b64encode(json.dumps(payload,ensure_ascii=False).encode()).decode()
    return ("import base64, json\n"
            f"fields, row_ids, _values, source = json.loads(base64.b64decode('{encoded}'))\n"
            "rows = [dict(zip(fields, values)) for values in _values]\ndel _values")


def prepare_cell(client,request):
    is_r=request.get("kernel")=="ir"
    code=request["setup"] if is_r else setup(request["data"])
    if request.get("figureBudget"):
        code+="\nget_ipython().run_line_magic('matplotlib', 'inline')"
    info=Capture()
    reply=client.execute_interactive(code,store_history=False,allow_stdin=False,timeout=20,output_hook=info.take)
    if reply["content"]["status"]!="ok":
        raise ValueError("内核初始化数据失败")
    if is_r:return json.loads(info.text()["stdout"])
    return dict(python=platform.python_version(),packages={name:version(name) for name in ("ipykernel","jupyter_client","ipython")})


def run_cell(client,request):
    environment=prepare_cell(client,request)
    capture=Capture(request.get("figureBudget"))
    response=client.execute_interactive(request["code"],store_history=True,allow_stdin=False,timeout=30,output_hook=capture.take)["content"]
    count=response["execution_count"]
    cell_number=None if request.get("kernel")=="ir" else count
    error=failure(response,cell_number) if response["status"]=="error" else None
    if response["status"] not in ("ok","error"):
        raise ValueError("内核未返回可确认的执行状态")
    if request.get("figureBudget"):
        environment["images"]=capture.images if not error else []
    return dict(status=response["status"],executionCount=count,error=error,output=capture.text(),truncated=capture.truncated,**environment)


def execute(request):
    from jupyter_client import KernelManager
    kernel=KernelManager(kernel_name=request.get("kernel","python3"))
    kernel.start_kernel(cwd="/tmp",stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    client=kernel.client()
    try:
        client.start_channels()
        client.wait_for_ready(timeout=25)
        result=run_cell(client,request)
    finally:
        client.stop_channels()
        kernel.shutdown_kernel(now=True)
    result["kernelExited"]=not kernel.is_alive()
    return result


if __name__=="__main__":
    print(json.dumps(execute(json.load(sys.stdin)),allow_nan=False))
