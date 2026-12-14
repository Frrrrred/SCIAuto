"""Transport a bounded, manually requested analysis to the existing disposable kernel runtime."""
from concurrent.futures import ThreadPoolExecutor,TimeoutError as WaitTimeout
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import time

from . import analysis_driver,column_notebook
from .column_notebook import IMAGE

DRIVER=Path(analysis_driver.__file__).read_text("utf8")
PROFILE=sha256(DRIVER.encode()).hexdigest()
LIMIT=512*1024


def send(pipe,data):
    with pipe:pipe.write(data)


def receive(pipe):
    data=pipe.read(LIMIT+1)
    if len(data)>LIMIT:
        raise ValueError("内核回执超过 512 KiB")
    return data


def wait_result(task,guard):
    until=time.monotonic()+80
    while time.monotonic()<until:
        guard()
        try:return task.result(timeout=.4)
        except WaitTimeout:pass
    raise ValueError("分析内核超时")


def transfer(proc,data,guard):
    with ThreadPoolExecutor(max_workers=2) as pool:
        writer=pool.submit(send,proc.stdin,data)
        reader=pool.submit(receive,proc.stdout)
        try:
            raw=wait_result(reader,guard)
            writer.result(timeout=2)
            if proc.wait(timeout=2):
                raise ValueError("分析内核未能完成，或已超过运行资源限制")
            return json.loads(raw)
        finally:
            if proc.poll() is None:proc.kill()


def run(data,code,guard):
    return execute_kernel({"data":data,"code":code},guard,IMAGE)


def execute_kernel(request,guard,image):
    result=column_notebook.run_kernel(request,guard,driver=DRIVER,transfer=transfer,image=image)
    if not result["kernelExited"]:
        raise RuntimeError("分析内核未确认退出")
    return result
