"""Runs inside an image layer, against the wheel just installed in that layer."""
import csv
import importlib.metadata as md
from pathlib import Path
import shutil
import sysconfig

lib=Path(sysconfig.get_path("purelib"))
distribution=md.distribution("sciauto")
record=next(p.locate() for p in distribution.files if p.name=="RECORD" and p.parent.name.startswith("sciauto-"))
with record.open(newline="",encoding="utf8") as f:
    entries=list(csv.reader(f))
keep=[]
for entry in entries:
    name=Path(entry[0])
    test=name.name.startswith(("test_","test-")) or "tests" in name.parts
    unused=name.parts[0]=="release" and name.as_posix() not in ("release/images.json","release/SCIAutoTray.ico")
    if test or unused or "__pycache__" in name.parts:
        (lib/name).unlink(missing_ok=True)
    else:
        keep.append(entry)
with record.open("w",newline="",encoding="utf8") as f:
    csv.writer(f).writerows(keep)
for package in ("docker","frontend","sciauto","workbench","release"):
    dest=Path("/app")/package
    if dest.is_dir() and not dest.is_symlink() and not any(dest.iterdir()):
        dest.rmdir()
    dest.symlink_to(lib/package,target_is_directory=True)
