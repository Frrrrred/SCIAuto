"""Build and verify a local, content-addressed release set from a Git commit."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

ROLES = {"workbench":"workbench", "science":"science-runner", "typesetter":"typesetter", "paper":"paper-mcp"}


def targets(record, prefix):
    rows = []
    namespace = r"[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]+)?(?:/[a-z0-9]+(?:[._-]+[a-z0-9]+)*)+"
    for role, suffix in ROLES.items():
        image = record["images"][role]
        repo, digest = image["ref"].rsplit("@", 1)
        destination = prefix if prefix is not None else repo.rsplit("/",1)[0]
        if not re.fullmatch(namespace, destination):
            raise ValueError("Invalid registry namespace")
        repo = destination + "/sciauto-" + suffix
        for tag in ("sha-" + record["sourceCommit"], record["version"]):
            rows.append(dict(role=role, archive=image["archive"], digest=digest,
                             ref=repo+"@"+digest, target=repo+":"+tag))
    return rows


def pinned_compose(template, record):
    """Keep developer Compose buildable; distribute defaults from the actual OCI graph."""
    for row in targets(record, None)[::2]:
        role = row["role"]
        suffix = ROLES[role]
        repo = row["ref"].rsplit("/sciauto-",1)[0]
        expr = r"\$\{SCIAUTO_"+role.upper()+r"_IMAGE:-\$\{SCIAUTO_IMAGE_PREFIX:-[^}]+}/sciauto-"+suffix+r":\$\{SCIAUTO_TAG:-[^}]+}}"
        default = "${SCIAUTO_"+role.upper()+"_IMAGE:-${SCIAUTO_IMAGE_PREFIX:-"+repo+"}/sciauto-"+suffix+"@"+row["digest"]+"}"
        template, count = re.subn(expr, lambda _:default, template)
        if not count:
            raise ValueError("Compose has no image binding for "+role)
    return template


def command(*args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, **kwargs)


def output(*args):
    return command(*args, stdout=subprocess.PIPE).stdout.decode().strip()


def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprint(path):
    with path.open("rb") as f:
        return digest(f)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+"\n", encoding="utf8")


def image_descriptor(archive):
    """Verify the OCI graph, including platform, config and every layer."""
    with tarfile.open(archive) as tar:
        root = json.load(tar.extractfile("index.json"))["manifests"]
        if len(root) != 1:
            raise ValueError("Expected one tagged descriptor")
        def blob(desc, decode=False):
            alg, checksum = desc["digest"].split(":")
            if alg != "sha256" or not re.fullmatch("[a-f0-9]{64}", checksum):
                raise ValueError("Unsupported OCI digest")
            name = "blobs/sha256/"+checksum
            member = tar.getmember(name)
            if member.size != desc["size"] or digest(tar.extractfile(member)) != checksum:
                raise ValueError("OCI blob integrity failure")
            return json.load(tar.extractfile(member)) if decode else None
        def inspect(desc):
            obj = blob(desc, True)
            if "manifests" in obj:
                return [row for child in obj["manifests"] for row in inspect(child)]
            cfg = blob(obj["config"], True)
            for layer in obj["layers"]:
                blob(layer)
            return [{"os":cfg["os"],"architecture":cfg["architecture"],"config":obj["config"]["digest"],
                     "revision":cfg["config"]["Labels"].get("org.opencontainers.image.revision")}]
        return root[0]["digest"], inspect(root[0])


def inventory(image):
    code = """import importlib.metadata as m,json,subprocess,hashlib,shutil
dpkg=subprocess.check_output(['dpkg-query','-W','-f=${binary:Package}\\\\t${Version}\\\\n']).decode().splitlines()
extra={}
tectonic=shutil.which('tectonic')
if tectonic:
 with open(tectonic,'rb') as stream: extra['tectonic']={'sha256':hashlib.file_digest(stream,'sha256').hexdigest(),'version':subprocess.check_output([tectonic,'--version']).decode().strip()}
print(json.dumps({'standalone':extra,'debian':[line.split('\\t',1) for line in dpkg],'python':sorted([(d.metadata.get('Name'),d.version) for d in m.distributions() if d.metadata.get('Name')])}))"""
    return json.loads(output("docker","run","--rm","--pull=never","--network=none","--entrypoint","python3",image,"-I","-c",code))


def versioned_source(repo, revision, stage):
    commit = output("git","-C",repo,"rev-parse","--verify",revision+"^{commit}")
    archive = stage.parent/"source.tar"
    command("git","-C",repo,"archive","--format=tar","-o",archive,commit)
    stage.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(stage,filter="data")
    return commit


def build(args):
    dest = Path(args.out).resolve()
    dest.mkdir(parents=True, exist_ok=False)
    prefix = args.prefix.lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9./:_-]*/[a-z0-9][a-z0-9._-]*",prefix):
        raise ValueError("Expected registry/repository namespace")
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)/"src"
        commit = versioned_source(Path(args.repo).resolve(),args.revision,stage)
        version = tomllib.loads((stage/"pyproject.toml").read_text("utf8"))["project"]["version"]
        command(sys.executable,"-m","build","--no-isolation","--outdir",dest,stage)
        wheel, = dest.glob("*.whl")
        pack, = dest.glob("*.tar.gz")
        for name in ("LICENSE","THIRD_PARTY_NOTICES.md","docker-compose.yml"):
            shutil.copyfile(stage/name,dest/name)
        with zipfile.ZipFile(wheel) as z:
            if not any(n.endswith("/THIRD_PARTY_NOTICES.md") for n in z.namelist()):
                raise ValueError("Wheel omits notices")
            sbom = {"wheel":{"name":wheel.name,"members":{i.filename:hashlib.sha256(z.read(i)).hexdigest() for i in z.infolist()}},"images":{}}
        result={"format":"sciauto.release.v1","sourceCommit":commit,"version":version,
                "mcpProtocol":"2025-06-18","minimumStorage":{"project":"project.sqlite3","coreFormat":1,"requiredTables":["project","grants","chats","jobs"],"requiredIdentity":["id","object_key","owner"],"artifactRepositoryMigrationFloor":0},
                "packageFiles":[wheel.name,pack.name],"images":{}}
        context = Path(tmp)/"package"
        context.mkdir()
        for name in (wheel.name,"LICENSE","THIRD_PARTY_NOTICES.md"):
            shutil.copyfile(dest/name,context/name)
        for role,suffix in ROLES.items():
            repo = prefix+"/sciauto-"+suffix
            runtime = args.runtime_prefix+"/sciauto-"+suffix+":"+args.runtime_tag
            base = json.loads(output("docker","image","inspect",runtime))[0]
            local_base = "sciauto-release-runtime:"+base["Id"].split(":")[1]
            command("docker","tag",base["Id"],local_base)
            tag=repo+":sha-"+commit
            archive=dest/(role+".oci.tar")
            command("docker","buildx","build","--network=none","--pull=false","--provenance=false","--platform",args.platform,
                    "--build-arg","RUNTIME="+local_base,"--build-arg","REVISION="+commit,"--build-arg","VERSION="+version,
                    "--target",role,"-f",stage/"release/Dockerfile.candidate","--tag",tag,
                    "--output","type=oci,dest="+str(archive),context)
            descriptor,platforms=image_descriptor(archive)
            if len(platforms)!=1 or platforms[0]["revision"]!=commit or platforms[0]["os"]+"/"+platforms[0]["architecture"]!=args.platform:
                raise ValueError("Candidate identity or platform mismatch")
            command("docker","load","-i",archive)
            local=json.loads(output("docker","image","inspect",tag))[0]
            if local["Id"] not in (descriptor,platforms[0]["config"]):
                raise ValueError("Loaded image differs from exported image")
            sbom["images"][role]=inventory(tag)
            result["images"][role]=dict(repository=repo,tag=tag,versionTag=repo+":"+version,ref=repo+"@"+descriptor,
                                       platforms=platforms,archive=archive.name,runtimeConfig=base["Id"])
        (dest/"docker-compose.yml").write_text(pinned_compose((stage/"docker-compose.yml").read_text("utf8"),result),encoding="utf8",newline="\n")
        write_json(dest/"sbom.json",sbom)
        result["sha256"]={p.name:fingerprint(p) for p in sorted(dest.iterdir()) if p.is_file()}
        write_json(dest/"release.json",result)
    return result


def verify(directory):
    root=Path(directory)
    release=json.loads((root/"release.json").read_text("utf8"))
    if release["format"]!="sciauto.release.v1" or set(release["images"])!=set(ROLES):
        raise ValueError("Incomplete release")
    names=release["packageFiles"]
    version=release["version"]
    commit=release["sourceCommit"]
    if not re.fullmatch(r"[0-9a-f]{40,64}",commit) or not re.fullmatch(r"[0-9]+(?:[.][0-9]+){2}(?:(?:a|b|rc)[0-9]+)?",version):
        raise ValueError("Invalid release identity")
    if sorted(names)!=sorted(["sciauto-"+version+"-py3-none-any.whl","sciauto-"+version+".tar.gz"]):
        raise ValueError("Package files do not match the release version")
    required={*release["packageFiles"],"LICENSE","THIRD_PARTY_NOTICES.md","sbom.json","docker-compose.yml"}
    for role, image in release["images"].items():
        repo=image["repository"]
        if not repo.endswith("/sciauto-"+ROLES[role]) or image["tag"]!=repo+":sha-"+commit or image["versionTag"]!=repo+":"+version:
            raise ValueError("Role and tags must identify the verified release")
        if image["archive"]!=role+".oci.tar":
            raise ValueError("Invalid archive name")
        required.add(image["archive"])
    if set(release["sha256"])!=required:
        raise ValueError("Missing or unexpected artifact")
    for name,sha in release["sha256"].items():
        if Path(name).name!=name or fingerprint(root/name)!=sha:
            raise ValueError("Artifact mismatch: "+name)
    for image in release["images"].values():
        sha,platforms=image_descriptor(root/image["archive"])
        if image["ref"]!=image["repository"]+"@"+sha or image["platforms"]!=platforms or any(p["revision"]!=release["sourceCommit"] for p in platforms):
            raise ValueError("Immutable image reference differs")
    return release


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="task",required=True)
    b=sub.add_parser("build")
    for field,default in (("repo","."),("revision","HEAD"),("platform","linux/amd64"),("runtime-tag","latest")):
        b.add_argument("--"+field,default=default)
    for field in ("out","prefix","runtime-prefix"):
        b.add_argument("--"+field,required=True)
    sub.add_parser("verify").add_argument("directory")
    load=sub.add_parser("load")
    load.add_argument("directory")
    load.add_argument("--env-file",required=True)
    args=parser.parse_args()
    record=build(args) if args.task=="build" else verify(args.directory)
    if args.task=="load":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from release.promotion import install, targets
        install(Path(args.directory), record, targets(record,None), args.env_file, offline=True)
    print(record["sourceCommit"],record["version"])
