"""Check the saved image before it leaves the clean runner."""
import hashlib
import json
from pathlib import Path
import re
import sys
import tarfile


def inspect(path):
    if not 0 < path.stat().st_size < 2**31:
        raise ValueError("release asset size")
    with tarfile.open(path, "r:gz") as tar:
        rows = json.load(tar.extractfile("manifest.json"))
        if len(rows) != 1 or rows[0].get("RepoTags"):
            raise ValueError("expected one untagged image")
        config = tar.extractfile(rows[0]["Config"]).read()
        doc = json.loads(config)
        settings = doc["config"]
        if doc["architecture"] != "amd64" or doc["os"] != "linux":
            raise ValueError("unexpected platform")
        if any(re.search(r"(API_KEY|ACCESS_KEY|AUTH_TOKEN|PASSWORD)=", item, re.I)
               for item in settings["Env"]):
            raise ValueError("credential field")
        if settings["Labels"]["org.opencontainers.image.title"] != "SCIAutoMemory":
            raise ValueError("image name")
        for name in rows[0]["Layers"]:
            with tarfile.open(fileobj=tar.extractfile(name), mode="r|*") as layer:
                for entry in layer:
                    filename = entry.name.lstrip("./")
                    if re.search(r"^(root|home/[^/]+)/(\.cc-switch|\.codex|\.env|\.ssh|\.pg0/.+|\.hindsight/.+)", filename):
                        raise ValueError("unexpected user data in build layers")
        index = json.load(tar.extractfile("index.json")) if "index.json" in tar.getnames() else {}
        return dict(size=path.stat().st_size, config="sha256:" + hashlib.sha256(config).hexdigest(),
                    index=[m["digest"] for m in index.get("manifests", [])],
                    image=Path("IMAGE-ID.txt").read_text().strip(), layers=len(rows[0]["Layers"]))


if __name__ == "__main__":
    print(json.dumps(inspect(Path(sys.argv[1]))))
