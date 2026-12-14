"""Install the revision-pinned public CTranslate2 weights during image construction."""
import hashlib
from pathlib import Path
from urllib.request import urlopen

root=Path("/opt/sciauto-small");root.mkdir(exist_ok=True)
revision="536b0662742c02347bc0e980a01041f333bce120"
for name in ("config.json","tokenizer.json","vocabulary.txt"):
    url=f"https://huggingface.co/Systran/faster-whisper-small/resolve/{revision}/{name}?download=true"
    digest=hashlib.sha256()
    with urlopen(url,timeout=90) as source,(root/name).open("wb") as target:
        while chunk:=source.read(1048576):
            target.write(chunk);digest.update(chunk)

    print(name,digest.hexdigest(),flush=True)
with (root/"model.bin").open("rb") as f:
    if hashlib.file_digest(f,"sha256").hexdigest()!="3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671":
        raise ValueError("model digest differs")
