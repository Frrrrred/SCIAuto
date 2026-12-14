"""Bounded SPSS file and process adapter. Historical figure readers stay available for replay."""
import hashlib
import json
from pathlib import Path
import subprocess
from uuid import uuid4

from . import plot_data, sav_table

DRIVER = Path(sav_table.__file__)


def reader_digest():
    return hashlib.sha256(Path(__file__).read_bytes() + b"\0" + DRIVER.read_bytes()).hexdigest()


def is_sav(path):
    return path.lower().endswith(".sav")


def check_size(path, size):
    limit = sav_table.MAX_BYTES if is_sav(path) else plot_data.MAX_BYTES
    if not 0 < size <= limit:
        raise plot_data.DataError(f"文件须为 1 字节至 {limit >> 20} MiB")


def read_sav(data, names, block):
    check_size(".sav", len(data))
    if not data.startswith((b"$FL2", b"$FL3")):
        raise plot_data.DataError("文件头不属于 SPSS 系统文件")
    try:
        rt = plot_data.resolve_spss_runtime()
    except ValueError as exc:
        raise plot_data.DataError(str(exc)) from exc
    cli = rt["cli"]
    image = rt["image"]
    name = "sciauto-sav-"+uuid4().hex
    args = ["run", "--rm", "--name", name, "-i", "--pull", "never", "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt=no-new-privileges", "--user", "65534:65534",
            "--tmpfs", "/tmp:size=32m", "--cpus", "1", "--memory", "512m", "--pids-limit", "48",
            "--env", "OPENBLAS_NUM_THREADS=1", "--entrypoint", "python", image,
            "-I", "-B", "-c", DRIVER.read_text("utf8"), json.dumps([names, block])]
    try:
        result = subprocess.run([*cli, *args], input=data, capture_output=True, timeout=35)
    except subprocess.TimeoutExpired as error:
        subprocess.run([*cli, "rm", "-f", name], capture_output=True, timeout=15)
        raise plot_data.DataError("SPSS 文件读取超时") from error
    if result.returncode == 125:
        raise plot_data.DataError("无法启动本机 SPSS 专用 Docker 镜像")
    if result.returncode:
        raise plot_data.DataError("无法解析 SAV，请核对文件是否完整")
    response = json.loads(result.stdout)
    if "failure" in response:
        raise plot_data.DataError(response["failure"])
    return response


def read(data, path, names=(), block=None, legacy=False):
    if is_sav(path) and not legacy:
        return read_sav(data, names, block)
    if block is not None:
        raise plot_data.DataError("此数据没有可选的行范围")
    return plot_data.read(data, path, names)
