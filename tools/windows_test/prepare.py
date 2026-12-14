"""Assemble the private clean-Windows test input from the current product and its build inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parents[1]
def sha(data):
    return hashlib.sha256(data).hexdigest()

def build_sources(renderer_home, expected):
    import local_assets
    import renderer
    opened = set()
    def observe(event, args):
        if event == "open" and isinstance(args[0], str):
            path = Path(args[0])
            if path.is_relative_to(renderer_home):
                opened.add(path)
    sys.addaudithook(observe)
    result = local_assets.product_files(renderer_home)
    actual = {path: sha(data) for path, data in result.items()}
    if actual != expected["servedAssets"] or renderer.tree_id(actual) != expected["localRenderer"]:
        raise ValueError("The recovered renderer does not reproduce the current candidate")
    return sorted(opened)

def runtime_files(runtime):
    for path in sorted(runtime.iterdir()):
        if path.is_file() and (path.suffix == ".dll" or path.name in ("python.exe","LICENSE.txt")):
            yield path
    for folder in ("Lib", "DLLs"):
        for path in (runtime / folder).rglob("*"):
            parts = path.relative_to(runtime).parts
            if path.is_file() and not set(parts).intersection({"__pycache__", "site-packages", "test", "tests", "idlelib", "tkinter", "ensurepip"}):
                if path.suffix.lower() not in {".pyc",".pdb",".lib"}:
                    yield path

def pack(args):
    sys.path.insert(0, str(PRODUCT / "frontend"))
    manifest = json.loads((PRODUCT / "reports/v2/current-workflows/local-candidate.json").read_bytes())
    home = args.renderer.resolve(strict=True)
    builds = build_sources(home, manifest)
    target = args.destination.resolve()
    inbox = target / "inputs"
    inbox.mkdir(parents=True,exist_ok=False)
    receipts = target / "receipts"
    receipts.mkdir()
    archive = inbox / "candidate.zip"
    records = {}
    with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=3) as package:
        def add(path, name, expected=None):
            value = path.read_bytes()
            key = str(name).replace("\\","/")
            actual = sha(value)
            if key in records or expected and actual != expected:
                raise ValueError(f"Duplicate or changed candidate file: {key}")
            records[key] = actual
            package.writestr(key, value)
        for name, digest in manifest["source"].items():
            add(PRODUCT/name,"source/"+name,digest)
        add(PRODUCT/"frontend/ui/hosts.css","source/frontend/ui/hosts.css")
        add(PRODUCT/"LICENSE","source/LICENSE")
        add(PRODUCT/"release/worker-protocol.md","source/release/worker-protocol.md")
        for path in builds:
            add(path,Path("renderer")/path.relative_to(home))
        for path in runtime_files(args.python):
            add(path,Path("runtime")/path.relative_to(args.python))
        isolated = b"Lib\r\nDLLs\r\n.\r\n"
        package.writestr("runtime/python312._pth",isolated)
        records["runtime/python312._pth"] = sha(isolated)
        browser = args.ego.resolve(strict=True)
        add(browser.parent/"ego.exe","ego/ego.exe")
        for path in sorted(browser.rglob("*")):
            relative=path.relative_to(browser)
            if path.is_file() and relative.parts[0] != "Installer":
                if path.resolve()!=path:
                    raise ValueError("Unexpected link inside browser program files")
                add(path,Path("ego")/browser.name/relative)
        for name in ("check_build.py", "guest.ps1"):
            add(HERE/name,"test/"+name)
        for name, relative in json.loads((HERE/"visit-helpers.json").read_bytes()).items():
            add(PRODUCT/relative, "test/"+name)
        add(PRODUCT/"tools/local_edition.py","test/local_edition.py")
        package.writestr("manifest.json",json.dumps({"renderer":manifest["localRenderer"],
            "productSource":manifest["sourceTree"], "files":records},sort_keys=True))
    with archive.open("rb") as src:
        digest = hashlib.file_digest(src,"sha256").hexdigest()
    bootstrap = HERE/"bootstrap.ps1"
    (inbox/bootstrap.name).write_bytes(bootstrap.read_bytes())
    root = ET.Element("Configuration")
    for name in ("Networking","VGpu","ClipboardRedirection","AudioInput","VideoInput","PrinterRedirection"):
        ET.SubElement(root,name).text="Disable"
    ET.SubElement(root,"MemoryInMB").text="3072"
    mappings = ET.SubElement(root,"MappedFolders")
    for host,guest,mode in ((inbox,r"C:\SCIAutoInput","true"),(receipts,r"C:\SCIAutoResults","false")):
        mapping = ET.SubElement(mappings,"MappedFolder")
        for name,value in (("HostFolder",str(host)),("SandboxFolder",guest),("ReadOnly",mode)):
            ET.SubElement(mapping,name).text=value
    command = ET.SubElement(root,"LogonCommand")
    ET.SubElement(command,"Command").text=(
        r'powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File '
        rf'C:\SCIAutoInput\bootstrap.ps1 -Expected {digest}')
    ET.indent(root,space="  ")
    config = target/"SCIAuto.wsb"
    ET.ElementTree(root).write(config,encoding="utf-8",xml_declaration=True)
    print(json.dumps({"archiveSha256":digest,"fileCount":len(records),"rendererInputs":len(builds),
                      "renderer":manifest["localRenderer"],"config":str(config)},ensure_ascii=False))

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("python","renderer","ego","destination"):
        parser.add_argument("--"+name,type=Path,required=True)
    pack(parser.parse_args())
