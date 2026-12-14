"""Fetch the pinned public assets into a Docker build context supplied by the caller."""
from pathlib import Path
from urllib.request import urlopen
import hashlib,json,sys,tarfile
root=Path(sys.argv[1]).resolve()
root.mkdir(exist_ok=True,parents=True)
manifest=json.loads(Path(__file__).with_name("sources.json").read_bytes())
for item in manifest:
    with urlopen(item["url"],timeout=120) as response:
        data=response.read(item["size"]+1)
    if len(data)!=item["size"] or hashlib.sha256(data).hexdigest()!=item["sha256"]:
        raise ValueError("Resource digest mismatch: "+item["file"])
    (root/item["file"]).write_bytes(data)
with tarfile.open(root/"segmentation.tar.bz2") as archive:
    for source,target in (("model.onnx","segmentation.onnx"),("LICENSE","REVERB-LICENSE")):
        member=archive.getmember("sherpa-onnx-reverb-diarization-v1/"+source)
        if not member.isfile() or member.size>16_000_000:raise ValueError("Invalid model archive")
        (root/target).write_bytes(archive.extractfile(member).read())
