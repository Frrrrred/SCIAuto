"""Run release checks against fresh local Compose instances and keep their backup volumes."""
import argparse
from contextlib import closing
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from uuid import uuid4

HERE=Path(__file__).resolve().parent

def execute(args, **kwargs):
    result=subprocess.run(args,capture_output=True,**kwargs)
    if result.returncode:
        raise RuntimeError("Command failed: "+str(args[:3])+" "+result.stderr.decode("utf8","replace")[-1800:])
    return result.stdout.decode().strip()

def require(condition, message):
    if not condition:
        raise ValueError(message)


def free_port():
    with closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]

class Stack:
    def __init__(self, name, compose, env_file):
        self.name=name
        self.port=free_port()
        self.compose=compose
        self.env_file=env_file
        self.bindings=None
        self.token=None

    def cmd(self,*args):
        env={k:v for k,v in os.environ.items() if not k.startswith(("SCIAUTO_","COMPOSE_"))}
        env["SCIAUTO_WEB_PORT"]=str(self.port)
        return execute(["docker","compose","--env-file",str(self.env_file),*(["--env-file",str(self.bindings)] if self.bindings else []),"-f",str(self.compose),"-p",self.name,*args],env=env)

    def up(self, replace=False):
        self.cmd("up","-d","--no-build","--pull","never",*(["--force-recreate"] if replace else []))
        deadline=time.monotonic()+65
        while time.monotonic()<deadline:
            try:
                url=self.cmd("exec","-T","sciauto-web","cat","/home/sciauto/.sciauto-runtime/browser-url")
                parsed=urlsplit(url)
                self.token=parsed.fragment
                if not self.token:raise ValueError("No bootstrap")
                self.rpc("projects",{})
                probe = ("import socket; "
                         "targets=[('sciauto-science-runner',8765),('sciauto-typesetter',8767),('sciauto-paper-mcp',8766)]; "
                         "[socket.create_connection(target,2).close() for target in targets]")
                self.cmd("exec","-T","sciauto-web","python3","-c",probe)
                return
            except (RuntimeError,OSError,ValueError):
                time.sleep(.4)
        raise RuntimeError("Workbench startup or public RPC failed on port "+str(self.port)+" "+self.cmd("ps","-a"))

    def rpc(self, action, data, binary=False):
        with closing(HTTPConnection("127.0.0.1",self.port,timeout=45)) as c:
            c.request("POST","/local/"+action,body=json.dumps(data).encode(),headers={
                "Origin":"http://127.0.0.1:"+str(self.port),"Authorization":"Bearer "+self.token,"Content-Type":"application/json"})
            response=c.getresponse();raw=response.read()
            if response.status!=200:raise ValueError(action+" "+str(response.status)+" "+raw[:450].decode("utf8","replace"))
            return raw if binary else json.loads(raw)

    def volumes(self):
        ids=self.cmd("ps","-q").splitlines()
        meta=json.loads(execute(["docker","inspect",*ids]))
        volumes={m["Name"] for row in meta for m in row["Mounts"] if m["Type"]=="volume"}
        networks={n["NetworkID"] for row in meta for n in row["NetworkSettings"]["Networks"].values()}
        for row in meta:
            role=row["Config"]["Labels"]["com.docker.compose.service"]
            mounts={m["Destination"] for m in row["Mounts"]}
            if role in ("sciauto-science-runner","sciauto-typesetter"):
                if mounts!={"/workspace","/run/sciauto-ipc"}:raise ValueError("Runner mount set differs")
                for network in row["NetworkSettings"]["Networks"]:
                    if not json.loads(execute(["docker","network","inspect",network]))[0]["Internal"]:raise ValueError("Runner has egress")
            if role=="sciauto-paper-mcp" and mounts!={"/run/sciauto-ipc"}:raise ValueError("Unexpected MCP mount")
        return volumes,networks

    def markers(self, value=None):
        script="""from pathlib import Path
import hashlib,json,sys
from sciauto import image_credentials
paths=[Path.home()/'.sciauto_blind_vault/b9-check']
if len(sys.argv)>1:
 image_credentials.store(("sk-"+sys.argv[1]).encode())
 for p in paths:p.write_text(sys.argv[1]);p.chmod(0o600)
print(json.dumps([hashlib.sha256(image_credentials.read().encode()).hexdigest(),*[hashlib.sha256(p.read_bytes()).hexdigest() for p in [*paths,Path('/run/sciauto-ipc/rpc.secret')]]]))"""
        return json.loads(self.cmd("exec","-T","sciauto-web","python3","-c",script,*([value] if value else [])))

    def vault(self, mode, name):
        script="""import hashlib,sys
from pathlib import Path
from workbench.provenance import ProvenanceLedger
root=Path('/data/projects')/sys.argv[1]
path=root/'holdout.txt'
ledger=ProvenanceLedger(root)
if sys.argv[2]=='lock':
 path.write_bytes(b'SCIAuto synthetic release holdout')
 ledger.set_blind_lock('holdout.txt',reason='Release isolation check')
else:
 ledger.unblind('holdout.txt',approved_by='release-test',rationale='Verify restored test sample')
print(hashlib.sha256(path.read_bytes()).hexdigest())"""
        return self.cmd("exec","-T","sciauto-web","python3","-c",script,name,mode)

    def project_ids(self):
        return {p["id"] for p in self.rpc("projects",{})}

    def record(self,project,chat,text):
        return self.rpc("lab-resources",dict(project=project,op="r18-front",args=dict(chat=chat,action="study-record",
            params=dict(id="upgrade-check",action="save",expectedRevision=0,study=dict(id="upgrade-check",task=text,mechanisms=["calibration"])))))

    def read_record(self,project,chat):
        return self.rpc("lab-resources",dict(project=project,op="r18-front",args=dict(chat=chat,action="study-record",
            params=dict(id="upgrade-check",action="read"))))

def recovery(action,stack,image,snapshot=None):
    if action=="restore":stack.bindings=Path(stack.env_file).parent/(stack.name+".env")
    return json.loads(execute([sys.executable,str(HERE/"instance.py"),action,stack.name,"--image",image,
                               *(["--bindings",str(stack.bindings)] if stack.bindings else []),
                               *(["--snapshot",snapshot] if snapshot else [])]))

def interrupted_restore(snapshot,image,prefix):
    names={r:prefix+"_staged_"+r for r in ("projects","vault","credentials","ipc")}
    args=["docker","run","--rm","--pull=never","--network=none","--read-only","-i","--user","0","--entrypoint","python3",
          "--mount","type=volume,source="+snapshot+",target=/snapshot,readonly"]
    for role,name in names.items():
        execute(["docker","volume","create",name])
        args+=["--mount","type=volume,source="+name+",target=/state/"+role+",volume-nocopy"]
    # Terminate the real worker after extraction, before rebinding or publication.
    probe=(HERE/"instance.py").read_text().split('if __name__=="__main__":')[0]
    probe+="\ndef terminate_before_rebind(*args): os._exit(71)\nrecords=terminate_before_rebind\nrestore_state()\n"
    result=subprocess.run([*args,image,"-I","-B","-"],input=probe.encode(),capture_output=True)
    require(result.returncode==71,"Restore interrupt was not reached: "+result.stderr.decode(errors="replace")[-500:])
    check="from pathlib import Path;import sys;sys.exit(0 if Path('/data/projects/.sciauto-restore-incomplete').is_file() else 1)"
    execute(["docker","run","--rm","--pull=never","--network=none","--entrypoint","python3","--mount",
             "type=volume,source="+names["projects"]+",target=/data/projects,readonly",image,"-Ic",check])
    return {"workerExit":result.returncode,"unpublishedVolumes":names,"incompleteMarker":True}


def installed_roles(stack, record):
    import base64
    services = {"workbench":"sciauto-web", "science":"sciauto-science-runner",
                "paper":"sciauto-paper-mcp", "typesetter":"sciauto-typesetter"}
    checked={}
    for role, service in services.items():
        cid=stack.cmd("ps","-q",service)
        actual=json.loads(execute(["docker","inspect",cid]))[0]
        image=record["images"][role]
        descriptor=image["ref"].split("@")[1]
        require(actual["Image"] in {descriptor, *(p["config"] for p in image["platforms"])} and
                actual["Config"]["Labels"]["org.opencontainers.image.revision"]==record["sourceCommit"],
                "Unexpected image for "+role)
        checked[role]={"container":cid,"image":actual["Image"],"descriptor":descriptor}
    env=json.loads(stack.cmd("exec","-T","sciauto-web","python3","-Ic",
        "from pathlib import Path;import shutil,json;print(json.dumps([shutil.which('docker'),Path('/var/run/docker.sock').exists()]))"))
    require(env==[None,False],"Workbench has Docker access")
    project=stack.rpc("create",dict(name="InstalledCLI"))["id"]
    chat=stack.rpc("new-chat",dict(project=project))["id"]
    source="#set document(date: none)\n= AUDITPAGEONE\n#pagebreak()\nAUDITPAGETWO"
    folder=stack.rpc("members",dict(project=project,path=""))["folder"]
    stack.rpc("create-member",dict(project=project,folder=folder,name="audit.typ",kind="file",text=source))
    cli=["exec","-T","sciauto-web","sciauto-cli","--project","/data/projects/InstalledCLI"]
    sha=hashlib.sha256(source.encode()).hexdigest()
    result=json.loads(stack.cmd(*cli,"--source","audit.typ","--source-sha",sha))
    status=json.loads(stack.cmd(*cli,"--status",result["actionId"]))
    require(result["status"]==status["status"]=="verified" and status["sha256"]==result["sha256"]
            and result["producer"]["transport"]=="typesetter-rpc" and result["pages"]==2,"Installed CLI receipt differs")
    artifact=stack.rpc("lab-resources",dict(project=project,op="r18-front",args=dict(chat=chat,action="mcp-research",
        tool="bound_scientific_cli",toolArgs=dict(action="artifact",actionId=result["actionId"]))))
    raw=base64.b64decode(artifact["base64"],validate=True)
    pages=subprocess.check_output(["pdftotext","-layout","-","-"],input=raw).decode().split("\f")
    require(len(pages)==3 and not pages[2].strip() and "AUDITPAGEONE" in pages[0] and "AUDITPAGETWO" in pages[1]
            and hashlib.sha256(raw).hexdigest()==result["sha256"],"Downloaded PDF differs")
    return dict(roles=checked,workbenchDocker=env,cli=result,pages=[p.strip() for p in pages[:2]])


def verify(args):
    release_dir=Path(args.release).resolve()
    env_path=Path(args.environment).resolve()
    previous=Path(args.previous_environment).resolve()
    record=json.loads((release_dir/"release.json").read_text("utf8"))
    prefix="sb9"+uuid4().hex[:10]
    stack=lambda suffix,env:Stack(prefix+suffix,release_dir/"docker-compose.yml",env)
    old=stack("old",previous); peer=stack("peer",env_path); upgrade=stack("upgrade",env_path); rollback=stack("rollback",previous); saved=stack("newresults",env_path)
    results={"revision":record["sourceCommit"],"instances":{}}
    active=[]
    try:
        for s in (old,peer):
            active.append(s);s.up()
        results["installed"]=installed_roles(peer, record)
        helper=results["installed"]["roles"]["workbench"]["image"]
        before_image=old.cmd("images","-q","sciauto-web")
        candidate_image=peer.cmd("images","-q","sciauto-web")
        if before_image==candidate_image:raise ValueError("Upgrade requires a distinct previous image")
        alpha=old.rpc("create",{"name":"Alpha"})["id"]; beta=peer.rpc("create",{"name":"Beta"})["id"]
        chat=old.rpc("new-chat",{"project":alpha})["id"]
        a=old.markers(uuid4().hex);b=peer.markers(uuid4().hex)
        av,an=old.volumes();bv,bn=peer.volumes()
        require(old.rpc("open",{"project":alpha}) is not None and peer.rpc("open",{"project":beta}) is not None, "Own project did not open")
        if beta in old.project_ids() or alpha in peer.project_ids() or av&bv or an&bn or any(x==y for x,y in zip(a,b)):
            raise ValueError("Instances share private state")
        for s,foreign in ((old,beta),(peer,alpha)):
            try:s.rpc("open",{"project":foreign})
            except ValueError as err:
                require(str(err).startswith("open 404 "), "Unexpected response opening a foreign project")
            else:raise ValueError("Foreign project opened")
        peer_container=peer.cmd("ps","-q","sciauto-web")
        peer.up(replace=True)
        if peer.cmd("ps","-q","sciauto-web")==peer_container or beta not in peer.project_ids() or b!=peer.markers():
            raise ValueError("Same-volume replacement lost state")
        results["isolation"]=dict(alpha=alpha,beta=beta,ports=[old.port,peer.port],volumes=[sorted(av),sorted(bv)],
                                  networks=[sorted(an),sorted(bn)],ipcDistinct=True,replacementPreserved=True)
        twin=stack("twin",env_path)
        active.append(twin)
        twin.up()
        twin_project=twin.rpc("create",{"name":"Twin"})["id"]
        twin_markers=twin.markers(uuid4().hex)
        tv,tn=twin.volumes()
        require(twin.cmd("images","-q","sciauto-web")==candidate_image, "Twin release image differs")
        require(not (tv & bv or tn & bn) and all(i!=j for i,j in zip(b,twin_markers)), "Candidate instances share private state")
        for local, own, other in ((twin,twin_project,beta),(peer,beta,twin_project)):
            require(own in local.project_ids() and other not in local.project_ids(), "Mixed candidate project list")
            local.rpc("open",{"project":own})
            try:local.rpc("open",{"project":other})
            except ValueError as err:
                require(str(err).startswith("open 404 "), "Unexpected response for the other installation")
            else:raise ValueError("Candidate instance could open a foreign project")
        results["candidatePair"]=dict(instances=[peer.name,twin.name],projects=[beta,twin_project],
             ports=[peer.port,twin.port],image=candidate_image,volumes=[sorted(bv),sorted(tv)],
             networks=[sorted(bn),sorted(tn)],separateCredentialsVaultAndIPC=True,foreignProjectStatus=404)
        protected=old.vault("lock","Alpha")
        old.cmd("stop")
        backup=recovery("backup",old,helper)["snapshot"]
        results["abortedRestore"]=interrupted_restore(backup,helper,prefix)
        recovery("restore",upgrade,helper,backup)
        active.append(upgrade);upgrade.up()
        require(alpha in upgrade.project_ids() and upgrade.markers()[:2]==a[:2] and upgrade.markers()[2]!=a[2], "Upgraded instance lost state or reused IPC")
        require(upgrade.rpc("conversation",{"project":alpha,"chat":chat})["id"]==chat, "Upgraded conversation differs")
        value="Post-upgrade result "+uuid4().hex
        written=upgrade.record(alpha,chat,value)
        require(written["revision"]==1,"Upgrade result was not persisted")
        upgrade.cmd("stop")
        new_backup=recovery("backup",upgrade,helper)["snapshot"]
        recovery("restore",rollback,helper,backup)
        active.append(rollback);rollback.up()
        require(rollback.cmd("images","-q","sciauto-web")==before_image,"Wrong rollback image")
        require(alpha in rollback.project_ids() and rollback.markers()[:2]==a[:2],"Rollback did not restore original state")
        require(rollback.rpc("conversation",{"project":alpha,"chat":chat})["id"]==chat,"Original conversation missing")
        require(rollback.vault("open","Alpha")==hashlib.sha256(b"SCIAuto synthetic release holdout").hexdigest() and protected!=hashlib.sha256(b"SCIAuto synthetic release holdout").hexdigest(), "Restored blind vault could not recover its original bytes")
        require(not rollback.read_record(alpha,chat).get("study"),"Post-upgrade research leaked into previous version")
        recovery("restore",saved,helper,new_backup)
        active.append(saved);saved.up()
        resumed=saved.read_record(alpha,chat)
        require(resumed["study"]["task"]==value and resumed["revision"]==written["revision"],"Saved upgrade results differ")
        old.up()
        require(alpha in old.project_ids() and old.markers()==a,"Original volumes changed")
        results["recovery"]=dict(oldImage=before_image,newImage=candidate_image,originalSnapshot=backup,
                                 upgradeSnapshot=new_backup,resultSHA256=hashlib.sha256(value.encode()).hexdigest(),
                                 chat=chat,originalUntouched=True,oldVaultDecrypted=True,storedCredentialPreserved=True,olderViewHasNewResult=False,savedRevision=resumed["revision"])
        results["instances"]={s.name:s.port for s in active}
        return results
    finally:
        for s in reversed(active):
            s.cmd("down","--remove-orphans")  # Test-owned volumes stay available for inspection.


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("release");p.add_argument("environment");p.add_argument("--previous-environment",required=True)
    p.add_argument("--receipt")
    args=p.parse_args();result=verify(args);text=json.dumps(result,indent=2)
    if args.receipt:Path(args.receipt).write_text(text+"\n",encoding="utf8")
    print(text)
