"""Rebuild the frontend in an empty directory and install the resulting local edition."""
import hashlib
import json
from pathlib import Path
import sys

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()

def install(root, edition):
    manifest = json.loads((root/"manifest.json").read_bytes())
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual != set(manifest["files"]) | {"manifest.json"}:
        raise ValueError("Clean input has missing or unexpected files")
    for name, expected in manifest["files"].items():
        if digest(root/name) != expected:
            raise ValueError(f"Clean input changed: {name}")
    tree = root/"renderer"
    if (tree/"local-builds").exists() or edition.exists():
        raise FileExistsError("Clean test requires a fresh renderer and edition directory")
    sys.path[:0] = [str(root/"source/frontend"),str(root/"test")]
    import local_assets
    from local_edition import stage, activate
    site = local_assets.build(tree)
    if site.name != manifest["renderer"]:
        raise ValueError("Clean renderer differs from the frozen site")
    revision = stage(edition,root/"source",site)
    activate(edition,revision)
    return {"renderer":site.name,"productSource":manifest["productSource"],"edition":revision,
            "verifiedInputFiles":len(manifest["files"]),"servedFiles":sum(p.is_file() for p in site.rglob("*"))}

if __name__=="__main__":
    print(json.dumps(install(Path(sys.argv[1]),Path(sys.argv[2]))))
