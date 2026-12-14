"""One checked CSV snapshot and one read-only, offline scientific terminal process."""
from pathlib import Path
import json
import subprocess
import tempfile
from time import monotonic
from uuid import uuid4

from workbench import panel_code, plot_data, research_csv

WORKDIR = "/project"
STREAM_LIMIT = 8192


class UnusableOutput(ValueError):
    def __init__(self, reason, record):
        super().__init__(reason)
        self.result = dict(record, ok=False, error=reason)


def stream_text(data):
    text = data.decode("utf8", "replace")
    if len(text) <= STREAM_LIMIT:
        return text
    half = STREAM_LIMIT // 2
    return f"{text[:half]}\n[…省略 {len(text) - STREAM_LIMIT} 个字符…]\n{text[-half:]}"


def command_result(argv, code, output, error):
    transcript = {"cwd": WORKDIR, "stdout": stream_text(output), "stderr": stream_text(error)}
    record = {"command": argv, "exit": code, "cursor": 1, "image": plot_data.IMAGE, "transcript": transcript}
    if code:
        return dict(record, ok=False, error=transcript["stderr"][-600:])
    if len(output) > STREAM_LIMIT:
        raise UnusableOutput("科研终端输出超出限额", record)
    try:
        parsed = json.loads(output)
    except (ValueError, UnicodeError) as error:
        raise UnusableOutput("科研终端返回了无效的 JSON", record) from error
    return dict(record, ok=True, output=parsed)


def collect(proc, guard, seconds):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        guard()
        try:
            return proc.communicate(timeout=.4)
        except subprocess.TimeoutExpired:
            continue
    raise TimeoutError("科研终端超时")


_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def execute(argv, filename, source, guard, seconds=25):
    if argv[0] != "sciauto-csv":
        raise ValueError("工程科研终端只接受 sciauto-csv")
    if Path(filename).name != filename or not filename.lower().endswith(".csv"):
        raise ValueError("科研终端需要选定的 CSV 文件")
    name = "sciauto-research-" + uuid4().hex
    driver = Path(research_csv.__file__).read_text(encoding="utf8")
    with tempfile.TemporaryDirectory(prefix="sciauto-research-") as folder:
        (Path(folder)/filename).write_bytes(source.encode("utf8"))
        cmd = plot_data.DOCKER + ["run","--name",name,*panel_code.LIMITS,
              "--mount",f"type=bind,src={folder},dst={WORKDIR},readonly","--workdir",WORKDIR,
              "--entrypoint","python",plot_data.IMAGE,"-I","-B","-c",driver,*argv[1:]]
        guard()
        with subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,creationflags=_NO_WINDOW) as proc:
            try:
                output, error = collect(proc,guard,seconds)
            except BaseException:
                proc.kill()
                proc.wait()
                subprocess.run(plot_data.DOCKER+["rm","-f",name],capture_output=True,timeout=15)
                raise
    return command_result(argv, proc.returncode, output, error)
