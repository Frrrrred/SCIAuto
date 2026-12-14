"""Build offline-installable images from a verified system-image map and application wheel."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from email.parser import BytesParser

import yaml

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from release.candidate import ROLES, fingerprint, image_descriptor

SERVICES={"sciauto-web":"workbench","sciauto-ipc-init":"workbench","sciauto-typesetter":"typesetter",
          "sciauto-science-runner":"science","sciauto-paper-mcp":"paper"}


def audit_layers(archive):
    with tarfile.open(archive) as outer:
        root,=json.load(outer.extractfile("index.json"))["manifests"]
        def read(d):return outer.extractfile("blobs/sha256/"+d["digest"][7:])
        manifest=json.load(read(root))
        for layer in manifest["layers"]:
            with tarfile.open(fileobj=read(layer),mode="r|*") as tar:
                for item in tar:
                    if item.isdir():continue
                    p=PurePosixPath(item.name)
                    if ".git" in p.parts or p.parts[:2] in (("app","site"),("app","tools")) or p.name in ("renderer-inventory.json","SCIAutoTray.exe","SCIAutoNotify.exe") or (p.name.endswith(".whl") and "ensurepip" not in p.parts and not p.as_posix().startswith("usr/share/texlive/texmf-dist/scripts/minted/")) or "sciauto-dist" in p.parts or p.as_posix() in ("app/pyproject.toml","app/setup.py","app/README.md"):
                        raise ValueError("Development payload in image: "+str(p))
                    if "site-packages" in p.parts:
                        tail=p.parts[p.parts.index("site-packages")+1:]
                        if tail and tail[0] in ("sciauto","workbench","frontend","release","docker") and ("tests" in tail or p.name.startswith("test_")):
                            raise ValueError("Test payload in runtime: "+str(p))
        return len(manifest["layers"])


def verify_wheel(path, lock, commit):
    if lock["applicationCommit"]!=commit or path.name!=lock["wheel"] or fingerprint(path)!=lock["wheelSHA256"]:
        raise ValueError("Wheel differs from the frozen application build")

def pinned_base(row, obj):
    expected=row["system"]
    if not expected.startswith("sha256:") or obj.get("Descriptor",{}).get("digest")!=expected:
        raise ValueError("System image differs from the frozen descriptor")
    return row["tag"].rsplit(":",1)[0]+"@"+expected

def build(args):
    identity=json.loads(args.identity.read_bytes())
    version=identity["productVersion"]
    commit=identity["applicationCommit"]
    git=lambda *cmd:sp.check_output(["git","-C",str(ROOT),*cmd])
    if git("rev-parse",commit+"^{commit}").decode().strip()!=commit:raise ValueError("Unresolved application commit")
    if tomllib.loads(git("show",commit+":pyproject.toml").decode())["project"]["version"]!=version:raise ValueError("Version mismatch")
    if args.wheel.name!=f"sciauto-{version}-py3-none-any.whl":raise ValueError("Unexpected wheel name")
    verify_wheel(args.wheel,json.loads(args.wheel_lock.read_bytes()),commit)
    with zipfile.ZipFile(args.wheel) as z:
        meta,=[n for n in z.namelist() if n.endswith(".dist-info/METADATA")]
        if BytesParser().parsebytes(z.read(meta))["Version"]!=version:raise ValueError("Wheel metadata mismatch")
    config=yaml.safe_load(git("show",commit+":docker-compose.yml"))
    config["services"]={k:v for k,v in config["services"].items() if k in SERVICES}
    assert set(config["services"])==set(SERVICES)
    args.out.mkdir(parents=True,exist_ok=True)
    base_map=json.loads(args.bases.read_bytes())
    record=dict(version=version,applicationCommit=commit,distributionCommit=identity["distributionCommit"],platform=args.platform,
                wheelSHA256=fingerprint(args.wheel),recipeSHA256=fingerprint(Path(__file__).with_name("Dockerfile")),images={})
    with tempfile.TemporaryDirectory() as tmp:
        stage=Path(tmp)
        shutil.copyfile(args.wheel,stage/args.wheel.name)
        shutil.copyfile(Path(__file__).with_name("install_runtime.py"),stage/"install_runtime.py")
        for f in ("LICENSE","THIRD_PARTY_NOTICES.md","third_party/hacl/CPython-LICENSE"):
            dst=stage/f;dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(git("show",commit+":"+f))
        for role,suffix in ROLES.items():
            base=base_map[role]["tag"]
            obj=json.loads(sp.check_output(["docker","image","inspect",base]))[0]
            base=pinned_base(base_map[role],obj)
            if obj["Os"]+"/"+obj["Architecture"]!=args.platform:raise ValueError("Wrong base architecture: "+role)
            repo="ghcr.io/frrrrred/sciauto/sciauto-"+suffix
            tag=repo+":desktop-"+commit+"-"+args.platform.split("/")[1]
            archive=args.out/(role+".oci.tar")
            sp.run(["docker","buildx","build","--platform",args.platform,"--pull=false","--network=none","--provenance=false",
                    "--build-arg","SYSTEM="+base,"--build-arg","SOURCE_COMMIT="+commit,"--build-arg","VERSION="+version,
                    "-f",str(Path(__file__).with_name("Dockerfile")),"--target",role,"--tag",tag,"--output","type=oci,dest="+str(archive),str(stage)],check=True)
            dg,platforms=image_descriptor(archive)
            plat,=platforms
            if plat["revision"]!=commit or plat["os"]+"/"+plat["architecture"]!=args.platform:raise ValueError("Wrong output identity")
            layers=audit_layers(archive)
            record["images"][role]=dict(ref=repo+"@"+dg,digest=dg,config=plat["config"],platform=args.platform,
                                        tag=tag,archive=archive.name,sha256=fingerprint(archive),verifiedLayers=layers,base=obj["Id"])
        for name,svc in config["services"].items():
            ref=record["images"][SERVICES[name]]["ref"]
            svc["image"]=ref
            svc.pop("build",None)
            env=svc.get("environment",{})
            if "SCIAUTO_ROLE_IMAGE" in env:env["SCIAUTO_ROLE_IMAGE"]=ref
            for key in ("SCIAUTO_DIST_DIR","SCIAUTO_RENDERER_DIR"):env.pop(key,None)
        for f in ("LICENSE","THIRD_PARTY_NOTICES.md","third_party/hacl/CPython-LICENSE"):
            dst=args.out/f;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(stage/f,dst)
    (args.out/"compose.json").write_text(json.dumps(config,ensure_ascii=False,indent=2),"utf8")
    lines=["\t".join([row["archive"],row["sha256"],row["ref"],row["config"]]) for row in record["images"].values()]
    (args.out/"runtime.tsv").write_bytes(("\n".join(lines)+"\n").encode())
    (args.out/"components.json").write_text(json.dumps(record,indent=2),"utf8")
    print("Verified",args.platform,version,commit)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("identity","bases","wheel","out"):p.add_argument("--"+arg,type=Path,required=True)
    p.add_argument("--wheel-lock",type=Path,required=True)
    p.add_argument("--platform",choices=("linux/amd64","linux/arm64"),required=True)
    build(p.parse_args())
