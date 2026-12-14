"""Run product-owned descriptive statistics in the pinned offline Jupyter image."""
from __future__ import annotations

import base64
from decimal import localcontext
import hashlib
import inspect
import json
import re
import subprocess
import time
from uuid import uuid4

from . import csv_figure, runtime_paths
from .plot_data import ContainerUnavailable

NAME = "sciauto_column_notebook"
SCHEMA = dict(
    csv_figure.SCHEMA,
    name=NAME,
    description="Execute a reproducible descriptive-statistics notebook on the selected CSV numeric column in an offline Python kernel. Returns verified summary and an executed project notebook.",
)
_DEFAULT_IMAGE = runtime_paths.ROLE_DEFAULT_IMAGES["science_notebook"]
IMAGE = _DEFAULT_IMAGE
_INITIAL_BASE = tuple(runtime_paths.locate_container_cli())
BASE = list(_INITIAL_BASE)

ANALYSIS = """import csv, io, json
from decimal import Decimal, localcontext, ROUND_HALF_EVEN
table = csv.DictReader(io.StringIO(source.removeprefix('\\ufeff'), newline=''), strict=True)
values = [Decimal(row[column].strip()) for row in table]
with localcontext() as ctx:
    ctx.prec = precision
    total = sum(values)
    mean = total / len(values)
    exponent = min(-12, mean.adjusted() - 11) if mean else -12
    mean = mean.quantize(Decimal(1).scaleb(exponent), rounding=ROUND_HALF_EVEN)
    show = lambda n: format(n.normalize(), 'f') if n else '0'
    print(json.dumps(dict(rows=len(values), sum=show(total), mean=show(mean), min=show(min(values)), max=show(max(values)))))"""

DRIVER = """import sys, platform, nbformat
from jupyter_client import KernelManager
from importlib.metadata import version
book=nbformat.reads(sys.stdin.read(),as_version=4)
kernel=KernelManager(kernel_name="python3")
kernel.start_kernel(cwd="/tmp")
client=kernel.client()
try:
    client.start_channels()
    client.wait_for_ready(timeout=25)
    for cell in book.cells:
        def output(msg):
            if msg["msg_type"] in ("stream","display_data","execute_result","error"):
                cell.outputs.append(nbformat.v4.output_from_msg(msg))
        reply=client.execute_interactive(cell.source,timeout=15,output_hook=output)
        if reply["content"]["status"]!="ok":raise ValueError("column execution failed")
        cell.execution_count=reply["content"]["execution_count"]
finally:
    client.stop_channels()
    kernel.shutdown_kernel(now=True)
book.metadata.sciauto={"kernelExited":not kernel.is_alive(),"python":platform.python_version(),
    "packages":{name:version(name) for name in ("nbformat","ipykernel","jupyter_client")}}
nbformat.validate(book)
print(nbformat.writes(book))
"""


def resolve_notebook_runtime(image: str | None = None) -> dict:
    rt = runtime_paths.resolve_container_runtime("science_notebook")
    if tuple(BASE) != _INITIAL_BASE and rt["cliSource"].startswith("default:"):
        rt = dict(rt, cli=list(BASE), cliSource="module:BASE")
    if image is not None and image != _DEFAULT_IMAGE:
        rt = dict(rt, image=runtime_paths.validate_image_ref(image, "science_notebook"), imageSource="argument")
    elif IMAGE != _DEFAULT_IMAGE and rt["imageSource"].startswith(("manifest:release/", "default:")):
        rt = dict(rt, image=str(IMAGE), imageSource="module:IMAGE")
    return rt


def document(source, column, precision=None):
    if precision is None:
        precision = csv_figure.statistics_precision(csv_figure.read_column(source, column, allow_scientific=True))
    encoded = base64.b64encode(json.dumps([source, column, precision], ensure_ascii=False).encode()).decode("ascii")
    data = f"import base64, json\nsource, column, precision = json.loads(base64.b64decode('{encoded}'))"
    cells = [
        {"id": name, "cell_type": "code", "metadata": {}, "source": code, "outputs": [], "execution_count": None}
        for name, code in [("selected-data", data), ("column-summary", ANALYSIS)]
    ]
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}},
        "cells": cells,
    }


def create_container(driver=DRIVER, image=None, *, auto_remove=False, runtime=None):
    rt = runtime or resolve_notebook_runtime(image)
    cli = rt["cli"]
    eff_image = rt["image"]
    name = "sciauto-column-" + uuid4().hex
    args = [
        "create",
        "--name",
        name,
        "--label",
        "sciauto.scenario=column-notebook",
        "--pull",
        "never",
        "--network",
        "none",
        "--log-driver",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt=no-new-privileges",
        "--user",
        "65534:65534",
        "--tmpfs",
        "/tmp:rw,size=128m",
        "--memory",
        "700m",
        "--pids-limit",
        "96",
        "--cpus",
        "1",
        "--workdir",
        "/tmp",
        "--env",
        "HOME=/tmp",
        "--env",
        "JUPYTER_RUNTIME_DIR=/tmp/kernel",
        "--entrypoint",
        "python",
        "-i",
        eff_image,
        "-I",
        "-c",
        driver,
    ]
    if auto_remove:
        args.insert(1, "--rm")
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run([*cli, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=20, creationflags=cflags)
    identity = result.stdout.decode("ascii", errors="replace").strip()
    if result.returncode or not re.fullmatch("[0-9a-f]{64}", identity):
        stderr = (result.stderr or b"").decode("utf-8", errors="replace").strip()
        detail = stderr[:220]
        if detail:
            failure = ContainerUnavailable if ContainerUnavailable.matches(stderr) else ValueError
            raise failure(f"本机 Docker 未能创建固定镜像的科研容器（{eff_image}）：{detail}")
        raise ValueError("本机 Docker 未能创建固定镜像的科研容器")
    return identity


def run_kernel(book, guard, *, driver=DRIVER, transfer=None, image=None, runtime=None):
    rt = runtime or resolve_notebook_runtime(image)
    cli = rt["cli"]
    guard()
    try:
        identity = create_container(driver, image=rt["image"], runtime=rt)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Docker 创建容器超时") from error
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        guard()
        with subprocess.Popen(
            [*cli, "start", "-ai", identity],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=cflags,
        ) as proc:
            return (transfer or communicate)(proc, json.dumps(book).encode(), guard)
    finally:
        try:
            removed = subprocess.run([*cli, "rm", "-f", identity], stdin=subprocess.DEVNULL, capture_output=True, timeout=20, creationflags=cflags)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("Notebook 清理超时：" + identity) from error
        if removed.returncode:
            raise RuntimeError("本次 Notebook 容器未确认清理：" + identity)


def communicate(proc, data, guard):
    deadline = time.monotonic() + 80
    try:
        while time.monotonic() < deadline:
            guard()
            try:
                stdout, _ = proc.communicate(data, timeout=0.4)
            except subprocess.TimeoutExpired:
                data = None
                continue
            if proc.returncode:
                raise ValueError("科研内核未能完成计算")
            return json.loads(stdout)
        raise ValueError("科研内核超时")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def prepare(files, args, guard):
    rt = resolve_notebook_runtime()
    source = csv_figure.selected(files, args)
    column = args["column"]
    values = csv_figure.read_column(source["text"], column, allow_scientific=True)
    with localcontext() as ctx:
        ctx.prec = csv_figure.statistics_precision(values)
        precision = ctx.prec
        expected = csv_figure.statistics(values)
    doc = document(source["text"], column, precision)
    params = inspect.signature(run_kernel).parameters
    accepts_runtime = "runtime" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    book = run_kernel(doc, guard, runtime=rt) if accepts_runtime else run_kernel(doc, guard)
    cells = book["cells"]
    out = cells[-1]["outputs"][0]
    if out.get("name") != "stdout" or json.loads("".join(out["text"])) != expected:
        raise ValueError("Notebook 结果和独立复算不同")
    if not book["metadata"]["sciauto"]["kernelExited"] or [c["execution_count"] for c in cells] != [1, 2]:
        raise ValueError("科研内核执行或退出不完整")
    book["metadata"]["sciauto"].update(
        image=rt["image"],
        imageSource=rt["imageSource"],
        cli=list(rt["cli"]),
        endpoint=rt["endpoint"],
        inputSha256=hashlib.sha256(source["text"].encode()).hexdigest(),
        column=column,
    )
    return expected, json.dumps(book, ensure_ascii=False, indent=2)
