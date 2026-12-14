"""Offline backup and restore of stopped Compose instances into new volumes."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from uuid import uuid4

ROLES=("projects","vault","credentials","ipc")
SNAP=Path("/snapshot")
MOUNTS={r:Path("/state")/r for r in ROLES}
MARKER=".sciauto-restore-incomplete"


def docker(*args, capture=True):
    p=subprocess.run(["docker",*args], check=True, stdout=subprocess.PIPE if capture else None)
    return p.stdout.decode().strip() if capture else ""


def volume_map(instance, legacy=False):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*",instance):
        raise ValueError("Invalid Compose instance")
    return {r:("" if legacy else instance+"_")+"sciauto_"+r for r in ROLES}


def offline(volumes):
    names=set(docker("volume","ls","-q").splitlines())
    if set(volumes.values())-names:
        raise ValueError("Source volumes missing")
    for volume in volumes.values():
        if docker("ps","--filter","volume="+volume,"-q"):
            raise ValueError("Stop the instance before snapshot: "+volume)


def key(path):
    st=path.stat()
    return f"{st.st_dev:x}-{st.st_ino:x}"


def same_inode(left,right):
    return left.split("-",1)[-1] == right.split("-",1)[-1]


def records(projects, expected=None):
    result={}
    for project in sorted(projects.iterdir()):
        db_file=project/".sciauto/project.sqlite3"
        if not db_file.is_file():
            continue
        if project.is_symlink() or db_file.is_symlink() or db_file.parent.is_symlink():
            raise ValueError("Project identity is a link")
        restoring=expected is not None
        uri=db_file.as_uri()+("?mode=rw" if restoring else "?mode=ro")
        with closing(sqlite3.connect(uri,uri=True)) as db, db:
            if db.execute("PRAGMA quick_check").fetchone()!=("ok",):
                raise ValueError("Damaged project database")
            tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            pid,old,owner=db.execute("SELECT id,object_key,owner FROM project").fetchone()
            if owner!="posix-uid-"+str(project.stat().st_uid) or project.stat().st_uid!=db_file.parent.stat().st_uid:
                raise ValueError("Project ownership mismatch")
            if "skill_swaps" in tables and db.execute("SELECT 1 FROM skill_swaps LIMIT 1").fetchone():
                raise ValueError("Finish interrupted skill update before snapshot")
            directories=list((project/".agents/skills").glob("*"))+list((project/".sciauto").glob("skill-previous-*"))
            identities={key(d):d.relative_to(project).as_posix() for d in directories if d.is_dir() and not d.is_symlink()}
            grants=[list(row) for row in db.execute("SELECT * FROM grants ORDER BY sid")]
            record=dict(id=pid,owner=owner,key=old,grants=grants,bindings=[])
            original=expected.get(project.name) if restoring else None
            if restoring:
                if not original or any(original[k]!=record[k] for k in ("id","owner","key","grants")):
                    raise ValueError("Snapshot identity mismatch")
            elif not same_inode(old,key(project)):
                raise ValueError("Source project no longer owns its registered directory")
            updates=[]
            for table,col in (("skill_origins","directory_id"),("skill_remainders","directory")):
                if table not in tables:continue
                for (prior,) in db.execute(f"SELECT {col} FROM {table}").fetchall():
                    if restoring:
                        paths=[r[2] for r in original["bindings"] if r[:2]==[table,prior]]
                    else:
                        paths=[rel for k,rel in identities.items() if same_inode(prior,k)]
                    if len(paths)!=1 or paths[0] not in identities.values():
                        raise ValueError("Unverified skill directory binding")
                    rel=paths[0]
                    record["bindings"].append([table,prior,rel])
                    if restoring:
                        updates.append((table,col,prior,"restore-"+uuid4().hex,key(project/rel)))
            if restoring:
                if sorted(record["bindings"])!=sorted(original["bindings"]):
                    raise ValueError("Skill registry differs from snapshot")
                for table,col,prior,temp,final in updates:
                    db.execute(f"UPDATE {table} SET {col}=? WHERE {col}=?",(temp,prior))
                for table,col,prior,temp,final in updates:
                    db.execute(f"UPDATE {table} SET {col}=? WHERE {col}=?",(final,temp))
                db.execute("UPDATE project SET object_key=? WHERE id=?",(key(project),pid))
            result[project.name]=record
    if expected is not None and set(expected)!=set(result):
        raise ValueError("Project set differs from snapshot")
    return result


def fingerprint(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def safe_member(m):
    p=PurePosixPath(m.name)
    if p.is_absolute() or ".." in p.parts or not (m.isdir() or m.isfile()):
        raise ValueError("Only regular files and directories can be restored: "+m.name)
    return m


def archive_digest(src):
    class Sink:
        def __init__(self):self.hash=hashlib.sha256()
        def write(self, block):self.hash.update(block);return len(block)
    sink=Sink()
    with tarfile.open(fileobj=sink,mode="w|") as archive:
        archive.add(src,arcname=".",filter=safe_member)
    return sink.hash.hexdigest()


def archive_state():
    SNAP.chmod(0o700)
    if any(SNAP.iterdir()):raise ValueError("Snapshot destination is occupied")
    if (MOUNTS["projects"]/MARKER).exists():raise ValueError("Incomplete source restore")
    before={r:archive_digest(path) for r,path in MOUNTS.items()}
    manifest=dict(format="sciauto.instance.v1",source=json.loads(sys.argv[3]),projects=records(MOUNTS["projects"]),volumes={})
    for role,src in MOUNTS.items():
        archive=SNAP/(role+".tar")
        with tarfile.open(archive,"x") as t:
            t.add(src,arcname=".",filter=safe_member)
        archive.chmod(0o600)
        manifest["volumes"][role]=fingerprint(archive)
    if before!=manifest["volumes"] or any(archive_digest(MOUNTS[r])!=sha for r,sha in before.items()):
        raise ValueError("Volumes changed during backup")
    (SNAP/"manifest.pending").write_text(json.dumps(manifest))


def restore_state():
    m=json.loads((SNAP/"manifest.json").read_text())
    if m["format"]!="sciauto.instance.v1" or set(m["volumes"])!=set(ROLES):
        raise ValueError("Unknown snapshot format")
    if any(any(p.iterdir()) for p in MOUNTS.values()):raise ValueError("Restore requires empty target volumes")
    marker=MOUNTS["projects"]/MARKER
    marker.touch(exist_ok=False)
    for role,sha in m["volumes"].items():
        file=SNAP/(role+".tar")
        if fingerprint(file)!=sha:raise ValueError("Snapshot checksum mismatch: "+role)
        if role=="ipc":continue  # The new instance establishes a new IPC identity.
        with tarfile.open(file) as t:
            for member in t:
                safe_member(member)
                if PurePosixPath(member.name).name==MARKER:raise ValueError("Incomplete source snapshot")
            t.extractall(MOUNTS[role],numeric_owner=True,filter="fully_trusted")
    records(MOUNTS["projects"],m["projects"])
    marker.unlink()


def worker(mode,volumes,snapshot,image,source=None):
    args=["run","--rm","--pull=never","--network=none","--read-only","-i","--user","0","--entrypoint","python3"]
    for role,volume in volumes.items():
        args+=["--mount",f"type=volume,source={volume},target={MOUNTS[role].as_posix()},volume-nocopy"+(",readonly" if mode=="backup" else "")]
    args+=["--mount",f"type=volume,source={snapshot},target={SNAP.as_posix()},volume-nocopy"+(",readonly" if mode=="restore" else "")]
    subprocess.run(["docker",*args,image,"-I","-B","-","_worker",mode,json.dumps(source)],input=Path(__file__).read_bytes(),check=True)


def binding_values(path, instance):
    values=dict(line.split("=",1) for line in Path(path).read_text().splitlines() if line)
    if values.get("COMPOSE_PROJECT_NAME")!=instance:
        raise ValueError("Bindings belong to another instance")
    volumes={r:values["SCIAUTO_"+r.upper()+"_VOLUME"] for r in ROLES}
    if any(not re.fullmatch(re.escape(instance)+r"_restore_[0-9a-f]{32}_"+r,v) for r,v in volumes.items()):
        raise ValueError("Invalid recovery volume name")
    return volumes


def publish_bindings(path,instance,volumes):
    data="COMPOSE_PROJECT_NAME="+instance+"\n"+"".join("SCIAUTO_"+r.upper()+"_VOLUME="+v+"\n" for r,v in volumes.items())
    target=Path(path)
    with tempfile.NamedTemporaryFile(mode="w",dir=target.parent,delete=False) as temp:
        temp.write(data);temp.flush();os.fsync(temp.fileno())
    try:
        os.link(temp.name,target)  # Publish once, after verification, without replacing an existing target.
    finally:
        Path(temp.name).unlink()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["preview","backup","restore"])
    p.add_argument("instance")
    p.add_argument("--legacy",action="store_true",help="Explicitly claim the old global volume names for a backup")
    p.add_argument("--image",help="Already cached application or Python runtime")
    p.add_argument("--snapshot")
    p.add_argument("--bindings",help="Existing restored volume bindings for backup, or the new bindings file to publish on restore")
    args=p.parse_args()
    volumes=volume_map(args.instance,args.legacy)
    if args.bindings and args.action!="restore":
        if args.legacy:p.error("Explicit legacy ownership and restored bindings are mutually exclusive")
        volumes=binding_values(args.bindings,args.instance)
    if args.action=="preview":
        print(json.dumps(volumes));return
    if not args.image: p.error("--image is required")
    image=json.loads(docker("image","inspect",args.image))[0]["Id"]
    if args.action=="backup":
        offline(volumes)
        snapshot="sciauto-backup-"+uuid4().hex
        docker("volume","create","--label","org.sciauto.snapshot=v1",snapshot)
        worker("backup",volumes,snapshot,image,dict(instance=args.instance,legacy=args.legacy,volumes=volumes))
        offline(volumes)
        docker("run","--rm","--pull=never","--network=none","--read-only","--user","0","--entrypoint","python3","--mount","type=volume,source="+snapshot+",target=/snapshot",image,"-Ic",'from pathlib import Path;Path("/snapshot/manifest.pending").rename("/snapshot/manifest.json")')
    else:
        if args.legacy or not args.snapshot or not args.bindings:p.error("restore requires a snapshot, an unused --bindings file and a new instance")
        if Path(args.bindings).exists():raise FileExistsError("Restore bindings already exist")
        snapshot=args.snapshot
        meta=json.loads(docker("volume","inspect",snapshot))[0]
        if (meta.get("Labels") or {}).get("org.sciauto.snapshot")!="v1":raise ValueError("Unknown backup volume")
        existing=set(docker("volume","ls","-q").splitlines())
        if existing.intersection(volumes.values()):raise ValueError("Target instance already exists")
        token=uuid4().hex
        volumes={r:args.instance+"_restore_"+token+"_"+r for r in ROLES}
        for role,name in volumes.items():
            docker("volume","create","--label","com.docker.compose.project="+args.instance,
                   "--label","com.docker.compose.volume=sciauto_"+role,name)
        worker("restore",volumes,snapshot,image)
        publish_bindings(args.bindings,args.instance,volumes)
    print(json.dumps(dict(action=args.action,instance=args.instance,snapshot=snapshot,volumes=volumes)))


if __name__=="__main__":
    if sys.argv[1:2]==["_worker"]:
        (archive_state if sys.argv[2]=="backup" else restore_state)()
    else:
        main()
