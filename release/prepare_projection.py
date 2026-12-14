"""Produce a task-owned optical image from validated OCI layer bytes, without attaching it."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_image import encode, members, read_image, sha


def prepare(export, receipt, target):
    metadata = json.loads(receipt.read_bytes())
    if sha(export.read_bytes()) != metadata["export_sha256"]:
        raise ValueError("export digest differs from the engine receipt")
    expected = {name:sha(data) for name,data in members(Path(__file__).resolve().parents[1]).items()}
    contents, observed = read_image(export, expected, metadata["engine_id"])
    if any(observed[key] != metadata[key] for key in observed):
        raise ValueError("image identity changed")
    target.mkdir(exist_ok=False, parents=True)
    tree = target / "tree"
    for name, data in contents.items():
        leaf = tree / name
        leaf.parent.mkdir(parents=True, exist_ok=True)
        with leaf.open("xb") as stream:
            stream.write(data)
    iso = target / "sciauto.iso"
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-File",
               str(Path(__file__).with_name("make_medium.ps1")), str(tree), str(iso)]
    subprocess.run(command, check=True, env={**os.environ, "TMP":str(target), "TEMP":str(target)})
    with iso.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    capsule = {"schema":1, "medium_sha256":digest, "image":observed,
               "export_sha256":metadata["export_sha256"]}
    path = target / "capsule.json"
    path.write_bytes(encode(capsule))
    print("capsule", sha(path.read_bytes()), "ISO", digest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("export", "receipt", "target"):
        cli.add_argument(field, type=Path)
    args = cli.parse_args()
    prepare(args.export.resolve(), args.receipt.resolve(), args.target.resolve())
