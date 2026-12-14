"""Run a product-owned scientific decoder with verified bytes in the pinned offline image."""
import json
from pathlib import Path
import subprocess
from uuid import uuid4

from . import archive_budget
from .column_notebook import BASE, IMAGE
from .plot_data import DataError


def decode_offline(raw, module, extension, options, kind):
    name = "sciauto-preview-" + uuid4().hex
    helper = Path(archive_budget.__file__).read_text("utf8")
    program = ("import sys, types\nhelper = types.ModuleType('archive_budget')\n"
               "sys.modules[helper.__name__] = helper\nexec(" + repr(helper) + ", helper.__dict__)\n"
               + Path(module.__file__).read_text("utf8"))
    cmd = [*BASE, "run", "--rm", "--name", name, "--pull", "never", "-i", "--network", "none",
           "--read-only", "--user", "65534:65534", "--cap-drop", "ALL",
           "--security-opt=no-new-privileges", "--memory", "1536m", "--pids-limit", "96",
           "-e", "OPENBLAS_NUM_THREADS=1", IMAGE, "python3", "-I", "-B", "-c",
           program, extension, json.dumps(options)]
    try:
        proc = subprocess.run(cmd, input=raw, capture_output=True, timeout=45)
    except subprocess.TimeoutExpired as error:
        subprocess.run([*BASE, "rm", "-f", name], capture_output=True, timeout=15)
        raise DataError(f"离线{kind}解码超时") from error
    if proc.returncode:
        raise DataError(f"离线{kind}解码失败：" + proc.stderr.decode("utf8","replace").strip()[-300:])
    return json.loads(proc.stdout)
