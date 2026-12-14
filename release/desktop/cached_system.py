"""Recover only the dependency layers preceding application files in a verified OCI image."""
import argparse
import hashlib
import io
import json
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath


def descriptor(value, media):
    return {"mediaType": media, "digest": "sha256:" + hashlib.sha256(value).hexdigest(), "size": len(value)}


def encoded(obj):
    return json.dumps(obj, separators=(",", ":")).encode()


def blob(desc):
    return "blobs/sha256/" + desc["digest"].removeprefix("sha256:")


def add(tar, name, value):
    member = tarfile.TarInfo(name)
    member.size = len(value)
    tar.addfile(member, io.BytesIO(value))


def has_application(layer):
    with tarfile.open(fileobj=layer, mode="r|*") as tar:
        for item in tar:
            path = PurePosixPath(item.name)
            if item.isdir():
                continue
            if path.parts[:1] == ("app",) or "sciauto-dist" in path.parts or (path.name.endswith(".whl") and "ensurepip" not in path.parts and not path.as_posix().startswith("usr/share/texlive/texmf-dist/scripts/minted/")) or ".git" in path.parts:
                return True
            if "site-packages" in path.parts:
                i = path.parts.index("site-packages")
                if len(path.parts) > i+1 and path.parts[i+1].split("-")[0] in {"frontend","sciauto","workbench"}:
                    return True
    return False


def prepare(archive, expected, tag):
    with tarfile.open(archive) as original:
        root, = json.load(original.extractfile("index.json"))["manifests"]
        assert root["digest"] == expected
        def read(desc):
            value = original.extractfile(blob(desc)).read()
            if descriptor(value, desc["mediaType"]) != {k:desc[k] for k in ("size","digest","mediaType")}:
                raise ValueError("Unexpected input blob")
            return value
        manifest = json.loads(read(root))
        config = json.loads(read(manifest["config"]))
        kept = []
        for layer in manifest["layers"]:
            if has_application(original.extractfile(blob(layer))):
                break
            kept.append(layer)
        if not kept or len(kept) == len(manifest["layers"]):
            raise ValueError("Cannot establish system/application boundary")
        cfg = {"os":config["os"], "architecture":config["architecture"],
               "rootfs":{"type":"layers","diff_ids":config["rootfs"]["diff_ids"][:len(kept)]},
               "config":{"Env":["PATH=/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin","LANG=C.UTF-8","PYTHONUNBUFFERED=1","PYTHONDONTWRITEBYTECODE=1"]},
               "history":[{"created_by":"Verified system dependency layer"} for _ in kept]}
        cb = encoded(cfg)
        cd = descriptor(cb,"application/vnd.oci.image.config.v1+json")
        mb = encoded({"schemaVersion":2,"mediaType":root["mediaType"],"layers":kept,"config":cd})
        md = descriptor(mb,root["mediaType"])
        md["annotations"] = {"io.containerd.image.name":"docker.io/"+tag,"org.opencontainers.image.ref.name":tag.rsplit(":",1)[1]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"system.tar"
            with tarfile.open(path,"w") as out:
                add(out,"oci-layout",b'{"imageLayoutVersion":"1.0.0"}')
                add(out,"index.json",encoded({"schemaVersion":2,"manifests":[md]}))
                add(out,blob(md),mb)
                add(out,blob(cd),cb)
                for layer in kept:
                    name = blob(layer)
                    source = original.extractfile(name)
                    if hashlib.file_digest(source,"sha256").hexdigest() != layer["digest"][7:]:
                        raise ValueError("System layer digest mismatch")
                    out.addfile(original.getmember(name),original.extractfile(name))
            subprocess.run(["docker","load","-i",str(path)],check=True)
        return {"input":expected,"system":md["digest"],"tag":tag,"retainedLayers":[i["digest"] for i in kept]}


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("release",type=Path)
    p.add_argument("--receipt",required=True,type=Path)
    p.add_argument("--manifest-sha256",required=True)
    args=p.parse_args()
    raw=(args.release/"release.json").read_bytes()
    if hashlib.sha256(raw).hexdigest()!=args.manifest_sha256:
        p.error("Source release manifest differs")
    source=json.loads(raw)
    result={}
    for role,image in source["images"].items():
        archive=args.release/image["archive"]
        with archive.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=source["sha256"][image["archive"]]:
                raise ValueError("Source archive differs")
        tag="local/sciauto-system/"+role+":"+source["sourceCommit"]
        result[role]=prepare(archive,image["ref"].rsplit("@",1)[1],tag)
    args.receipt.write_text(json.dumps(result,indent=2),"utf8")
