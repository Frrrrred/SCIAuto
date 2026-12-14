"""Verify a real Linux kernel, widget view and bidirectional comm in the selected Docker image."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import uuid

IMAGE="sha256:faf7349c41421cc06ee9d6e5122160d861c981f6e2078ed35a23e76cf67f14be"
ENDPOINT="npipe:////./pipe/dockerDesktopLinuxEngine"
CELLS=[
    "import ipywidgets as widgets\nfrom IPython.display import display\nslider=widgets.IntSlider(value=2,min=0,max=10,description='波段')\ndisplay(slider)",
    "assert slider.value==7\nprint('SCIAuto: 7 bands, total',sum(range(1,slider.value+1)))",
]
DRIVER=r'''
import json, os, sys, platform
from importlib.metadata import version
import nbformat
from jupyter_client import KernelManager
from jupyter_client.kernelspec import KernelSpecManager

book=nbformat.reads(sys.stdin.read(),as_version=4)
km=KernelManager(kernel_name="python3")
km.start_kernel(cwd="/tmp")
client=km.client()
client.start_channels()
messages=[]
def execute(cell):
    cell.outputs=[]
    def output(msg):
        kind=msg["msg_type"]
        if kind in ("display_data","execute_result","stream","error"):
            cell.outputs.append(nbformat.v4.output_from_msg(msg))
        if kind in ("comm_open","comm_msg","display_data"):
            messages.append(kind)
    reply=client.execute_interactive(cell.source,timeout=20,output_hook=output)
    if reply["content"]["status"]!="ok":raise RuntimeError("kernel rejected verification cell")
    cell.execution_count=reply["content"]["execution_count"]
try:
    client.wait_for_ready(timeout=26)
    execute(book.cells[0])
    view=book.cells[0].outputs[-1].data["application/vnd.jupyter.widget-view+json"]
    comm_id=view["model_id"]
    message=client.session.msg("comm_msg",content={"comm_id":comm_id,"data":{"method":"update","state":{"value":7},"buffer_paths":[]}})
    client.shell_channel.send(message)
    execute(book.cells[1])
finally:
    client.stop_channels()
    km.shutdown_kernel(now=True)
book.metadata["sciauto"]={"platform":platform.system(),"kernelExited":not km.is_alive(),"events":messages,
                        "versions":{n:version(n) for n in ("jupyter_client","ipykernel","nbformat","ipywidgets")}}
nbformat.validate(book)
print(nbformat.writes(book))
'''


def execute(out,image=IMAGE):
    name="sciauto-notebook-"+uuid.uuid4().hex[:16]
    base=["docker","--host",ENDPOINT]
    book={"nbformat":4,"nbformat_minor":5,"metadata":{},"cells":[
        {"id":f"sciauto-{i}","cell_type":"code","metadata":{},"source":s,"execution_count":None,"outputs":[]} for i,s in enumerate(CELLS)]}
    cmd=[*base,"run","--name",name,"--label","sciauto.scenario=notebook","--rm","--pull","never","--network","none",
         "--read-only","--cap-drop","ALL","--security-opt=no-new-privileges","--user","65534:65534","--tmpfs","/tmp:rw,size=128m",
         "--memory","700m","--pids-limit","96","--cpus","1","--workdir","/tmp","--env","HOME=/tmp","--env","JUPYTER_RUNTIME_DIR=/tmp/kernel",
         "--entrypoint","python","-i",image,"-I","-c",DRIVER]
    try:
        p=subprocess.run(cmd,input=json.dumps(book).encode(),capture_output=True,timeout=90,check=True)
    finally:
        remaining=subprocess.check_output([*base,"ps","-aq","--filter","name=^/"+name+"$","--filter","label=sciauto.scenario=notebook"]).strip()
        if remaining:
            subprocess.run([*base,"rm","-f",remaining.decode("ascii")],check=True)
    result=json.loads(p.stdout)
    meta=result["metadata"]["sciauto"]
    last=result["cells"][1]["outputs"][0]["text"]
    if not (meta["kernelExited"] and "comm_open" in meta["events"] and "total 28" in "".join(last)):
        raise ValueError("未确认控件回传、计算或内核退出")
    out.mkdir(exist_ok=True,parents=True)
    data=p.stdout
    (out/"widget.ipynb").write_bytes(data)
    receipt={"image":image,"container":name,"kernel":meta,"returnedWidgetValue":7,"computedSum":28,
             "notebookSha256":hashlib.sha256(data).hexdigest(),"remainingContainers":subprocess.check_output(
                 [*base,"ps","-aq","--filter","name=^/"+name+"$"]).decode().splitlines()}
    if receipt["remainingContainers"]:raise RuntimeError("合成容器尚未退出")
    (out/"notebook-receipt.json").write_text(json.dumps(receipt,indent=2),encoding="utf8")
    return receipt


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    try:print(json.dumps(execute(parser.parse_args().output),ensure_ascii=False))
    except subprocess.CalledProcessError as error:
        raise SystemExit((error.stderr or b"").decode(errors="replace")[-2500:]) from error
