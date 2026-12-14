"""Install or promote a verified release without building or changing its contents."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .candidate import ROLES, targets, verify


@contextmanager
def frozen(directory, commit, manifest_sha):
    """Work on our own verified bytes through the last upload, including release.json."""
    root = Path(directory)
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}",commit):
        raise ValueError("Expected the full accepted Git commit")
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        manifest = (root/"release.json").read_bytes()
        if hashlib.sha256(manifest).hexdigest() != manifest_sha:
            raise ValueError("Manifest differs from accepted SHA-256")
        record = json.loads(manifest)
        if record["sourceCommit"] != commit:
            raise ValueError("Source differs from accepted commit")
        assets = {**record["sha256"], "release.json":manifest_sha}
        if set(assets) != {p.name for p in root.iterdir()}:
            raise ValueError("Candidate directory differs from attachment allowlist")
        for name in assets:
            path = root/name
            if path.parent != root or not path.is_file() or path.is_symlink() or path.resolve().parent != root.resolve():
                raise ValueError("Expected a regular candidate asset: "+name)
            if name == "release.json":
                (stage/name).write_bytes(manifest)
            else:
                shutil.copyfile(path, stage/name)
        verify(stage)
        yield stage, record, assets


def atomic_text(path, text):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", newline="\n",
                                     dir=path.parent, delete=False) as tmp:
        name = tmp.name
        try:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            os.unlink(name)
            raise
    try:
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def install(stage, record, mapping, env_file, offline):
    """Compose gets immutable registry refs or IDs checked against the frozen archive."""
    values = {}
    for row in mapping:
        role = row["role"]
        if role in values:
            continue
        value = row["ref"]
        if offline:
            subprocess.run(["docker","load","-i",str(stage/row["archive"])], check=True)
            item = record["images"][role]
            value = subprocess.check_output(["docker","image","inspect","--format","{{.Id}}",item["tag"]],text=True).strip()
            if value not in {row["digest"], *(p["config"] for p in item["platforms"])}:
                raise ValueError("Loaded image does not match "+role)
        values[role] = value
    atomic_text(env_file, "".join(f"SCIAUTO_{role.upper()}_IMAGE={value}\n" for role,value in values.items()))


def consistent(name, actual, expected):
    if actual is not None and actual != expected:
        raise ValueError("Conflicting published content: "+name)
    return actual is not None


def transfer(stage, mapping, assets, remote, journal, commit):
    """Read the whole destination first. Reconcile uncertain writes from the destination."""
    state, present = remote.inspect_release()
    if present.keys()-assets.keys():
        raise ValueError("Release has attachments outside the allowlist")
    for name, actual in present.items():
        consistent(name, actual, assets[name])
    if state == "published" and (present.keys() != assets.keys() or None in present.values()):
        raise ValueError("Published release is incomplete")
    for row in mapping:
        consistent(row["target"], remote.image(row["target"]), row["digest"])

    identity = dict(commit=commit,manifest=assets["release.json"],release=remote.identity,
                    targets={row["target"]:row["digest"] for row in mapping})
    journal=Path(journal)
    if journal.exists() and json.loads(journal.read_text("utf8")).get("identity") != identity:
        raise ValueError("Progress file belongs to a different promotion")
    progress = dict(identity=identity, images={}, assets={}, state=state)
    def checkpoint():
        atomic_text(journal,json.dumps(progress,sort_keys=True,indent=2)+"\n")

    checkpoint()
    for row in mapping:
        target, digest = row["target"], row["digest"]
        if not consistent(target, remote.image(target), digest):
            remote.put_image(target, stage/row["archive"])
        if remote.image(target) != digest:
            raise ValueError("Registry read-back differs: "+target)
        progress["images"][target]=digest
        checkpoint()
    if state is None:
        remote.create()
        state, present = remote.inspect_release()
        if state != "draft" or present:
            raise ValueError("Expected an empty draft")
    for name, sha in assets.items():
        if name in present and present[name] is None:
            remote.remove_starter(name)
            del present[name]
        if name not in present:
            remote.upload(stage/name)
        progress["assets"][name] = "uploaded" if name not in present else sha
        checkpoint()
    def read_back(expected):
        actual, content = remote.inspect_release()
        if actual != expected or content != assets:
            raise ValueError("GitHub release read-back differs")
        for row in mapping:
            if remote.image(row["target"]) != row["digest"]:
                raise ValueError("Registry changed: "+row["target"])
    read_back(state)
    if state == "draft":
        remote.publish()
        read_back("published")
    progress.update(state="published",assets=dict(assets))
    checkpoint()
    return progress


class GitHubRegistry:
    def __init__(self, repository, record):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",repository):
            raise ValueError("Invalid GitHub repository")
        self.repo = repository
        self.tag = "v"+record["version"]
        self.identity = repository+"@"+self.tag
        self.api = "repos/"+repository
        self.commit=record["sourceCommit"]
        self.check_tag()

    def check_tag(self):
        obj=json.loads(self.gh("api",self.api+"/git/ref/tags/"+self.tag))["object"]
        seen=set()
        while obj["type"]=="tag" and obj["sha"] not in seen:
            seen.add(obj["sha"])
            obj=json.loads(self.gh("api",self.api+"/git/tags/"+obj["sha"]))["object"]
        if obj["type"]!="commit" or obj["sha"]!=self.commit:
            raise ValueError("GitHub tag points to another commit")

    @staticmethod
    def gh(*args):
        return subprocess.check_output(["gh",*args],text=True)

    def image(self, target):
        res=subprocess.run(["skopeo","inspect","--raw","docker://"+target],capture_output=True)
        if not res.returncode:
            return "sha256:"+hashlib.sha256(res.stdout).hexdigest()
        err=res.stderr.decode(errors="replace")
        if re.search(r"manifest unknown|name unknown",err,re.I):
            return None
        raise RuntimeError(err)

    def put_image(self, target, archive):
        subprocess.run(["skopeo","copy","--all","--preserve-digests","oci-archive:"+str(archive),"docker://"+target],check=True)

    def inspect_release(self):
        self.check_tag()
        # gh release view also resolves an existing draft for the authenticated publisher.
        view=subprocess.run(["gh","release","view",self.tag,"-R",self.repo,"--json","databaseId,isDraft"],capture_output=True,text=True)
        if view.returncode:
            if "release not found" in view.stderr.lower():
                return None, {}
            raise RuntimeError(view.stderr)
        release=json.loads(view.stdout)
        pages=json.loads(self.gh("api","--paginate","--slurp",self.api+"/releases/"+str(release["databaseId"])+"/assets?per_page=100"))
        assets={}
        self.starters={}
        for page in pages:
            for entry in page:
                name=entry["name"]
                if name not in assets and release["isDraft"] and entry["state"]=="starter" and entry["size"]==0:
                    self.starters[name]=entry["id"]
                    assets[name]=None
                    continue
                if name in assets or entry["state"]!="uploaded":
                    raise ValueError("Duplicate or incomplete release attachment: "+name)
                with tempfile.TemporaryFile() as tmp:
                    subprocess.run(["gh","api","-H","Accept: application/octet-stream",self.api+"/releases/assets/"+str(entry["id"])],stdout=tmp,check=True)
                    if tmp.tell()!=entry["size"]:
                        raise ValueError("Attachment size differs: "+name)
                    tmp.seek(0)
                    sha=hashlib.file_digest(tmp,"sha256").hexdigest()
                    if entry.get("digest") and entry["digest"]!="sha256:"+sha:
                        raise ValueError("Attachment digest differs: "+name)
                assets[name]=sha
        return ("draft" if release["isDraft"] else "published"),assets

    def remove_starter(self,name):
        asset=self.api+"/releases/assets/"+str(self.starters[name])
        meta=json.loads(self.gh("api",asset))
        state=json.loads(self.gh("release","view",self.tag,"-R",self.repo,"--json","isDraft"))
        if not state["isDraft"] or (meta["name"],meta["state"],meta["size"])!=(name,"starter",0):
            raise ValueError("Incomplete draft attachment changed: "+name)
        self.gh("api","--method","DELETE",asset)

    def create(self):
        self.gh("release","create",self.tag,"-R",self.repo,"--draft","--verify-tag","--title","SCIAuto "+self.tag,"--notes","Frozen release "+self.tag)

    def upload(self,path):
        self.gh("release","upload",self.tag,str(path),"-R",self.repo)

    def publish(self):
        self.check_tag()
        self.gh("release","edit",self.tag,"-R",self.repo,"--draft=false")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    for command in ("install","promote"):
        op=sub.add_parser(command)
        op.add_argument("directory",type=Path)
        op.add_argument("--commit",required=True)
        op.add_argument("--manifest-sha256",required=True)
        op.add_argument("--prefix",help="Registry and repository namespace")
        if command=="install":
            op.add_argument("--env-file",required=True,type=Path)
            op.add_argument("--offline",action="store_true")
        else:
            op.add_argument("--repository",required=True)
            op.add_argument("--journal",required=True,type=Path)
    args=parser.parse_args()
    output=args.env_file if args.command=="install" else args.journal
    if output.resolve().is_relative_to(args.directory.resolve()):
        parser.error("Write installation settings or progress outside the frozen set")
    prefix=args.prefix
    if args.command=="promote" and not prefix:
        prefix="ghcr.io/"+args.repository.lower()
    with frozen(args.directory,args.commit,args.manifest_sha256) as (stage,record,assets):
        mapping=targets(record,prefix)
        if args.command=="install":
            install(stage,record,mapping,args.env_file,args.offline)
        else:
            transfer(stage,mapping,assets,GitHubRegistry(args.repository,record),args.journal,args.commit)


if __name__=="__main__":
    main()
