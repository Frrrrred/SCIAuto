"""Build test-only WinForms probes against the repository's WebView2 runtime."""
import os
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def compile_probe(temp, name, *sources, entry=None):
    for dll in (ROOT / "third_party/webview2").glob("*.dll"):
        shutil.copyfile(dll, temp / dll.name)
    exe = temp / (name + ".exe")
    subprocess.run([
        Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe",
        "/nologo", "/platform:x64", "/codepage:65001", "/r:System.Drawing.dll",
        "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll",
        *["/r:" + str(dll) for dll in temp.glob("Microsoft.*.dll")],
        *(["/main:" + entry] if entry else []),
        "/out:" + str(exe), *sources, HERE / (name + ".cs"),
    ], check=True, timeout=30)
    return exe
