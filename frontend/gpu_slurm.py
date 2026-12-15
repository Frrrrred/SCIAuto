"""Submit one bounded Slurm job for a migrated project. Called under its write lock."""
import datetime
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import stat
import secrets
import socket
import slurm_policy

BATCH='''#!/bin/sh
set -eu
umask 077
exec /usr/bin/timeout 55 /usr/bin/python3 -I -B "$1" "$2" "$3"
'''


class CommandNotStarted(ValueError):
    pass


def command(*args):
    try:
        proc=subprocess.run(["bash","-lc",'exec "$@"',"sciauto-slurm",*map(str,args)],
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,universal_newlines=True,timeout=8)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Slurm 响应超时，请按工程提交记录查询") from exc
    except (FileNotFoundError,PermissionError) as exc:
        raise CommandNotStarted("调度器未启动，现场未核验") from exc
    except OSError as exc:
        raise ValueError("调度器命令不可用，现场未核验") from exc
    if proc.returncode:raise ValueError("Slurm: "+proc.stderr.strip()[:360])
    return proc.stdout.strip()


def field(row,name):
    match=re.search(r"(?:^|\s)"+re.escape(name)+r"=(.*?)(?=\s+[A-Za-z][A-Za-z0-9_:/]*=|$)",row)
    if not match:raise ValueError("Slurm field unavailable: "+name)
    return match.group(1)


def _tres(text):
    values={}
    if text and text not in ("(null)","N/A"):
        for entry in text.split(","):
            key,sep,value=entry.partition("=")
            if not sep or not key or not value or key in values:
                raise ValueError("Slurm TRES 字段不可核验")
            values[key]=value
    elif text:
        raise ValueError("Slurm TRES 未知")
    return values


def _count(raw):
    if not re.fullmatch(r"[0-9]+",str(raw)):
        raise ValueError("Slurm 资源数量未知")
    return int(raw)


def _memory_kib(raw):
    match=re.fullmatch(r"([0-9]+)([KMGTP]?)",str(raw).upper())
    if not match:
        raise ValueError("Slurm 内存数量未知")
    return int(match[1])*1024**("KMGTP".index(match[2] or "M"))


def idle(node, partition, *, allow_mixed=False, req_gpus=1, req_cpus=1, req_mem="512M"):
    slurm_policy.compute_node(node)
    slurm_policy.token(partition)
    if node.split(".")[0].casefold()==socket.gethostname().split(".")[0].casefold():
        raise ValueError("不能在当前调度入口主机上运行 GPU 任务")
    row=command("scontrol","-o","show","node",node)
    state=field(row,"State")
    if field(row,"NodeName")!=node or state not in (("IDLE","MIXED") if allow_mixed else ("IDLE",)):
        raise ValueError("所选节点状态不可用")
    def optional(key):
        try:return field(row,key)
        except ValueError:return None
    cfg=_tres(optional("CfgTRES") or "")
    allocated=field(row,"AllocTRES")
    alloc=_tres(allocated)
    tot_gpu=cfg.get("gres/gpu")
    if tot_gpu is None:
        matches=re.fullmatch(r"gpu:(?:[^:,()]+:)?([0-9]+)(?:\([^)]*\))?",field(row,"Gres"))
        tot_gpu=matches[1] if matches else None
    gpu=0 if not req_gpus and tot_gpu is None else _count(tot_gpu)
    cpu=_count(cfg.get("cpu",optional("CPUTot")))
    mem=_memory_kib(cfg.get("mem",optional("RealMemory")))
    cpu_used=max(_count(field(row,"CPUAlloc")),_count(alloc.get("cpu","0")))
    gpu_used=_count(alloc.get("gres/gpu","0"))
    if any(k.startswith("gres/gpu:") for k in alloc) and "gres/gpu" not in alloc:
        gpu_used=sum(_count(v) for k,v in alloc.items() if k.startswith("gres/gpu:"))
    mem_used=max(_memory_kib(alloc.get("mem","0")), _memory_kib(optional("AllocMem") or "0"))
    if state=="MIXED" and not alloc:
        raise ValueError("共享节点缺少已分配资源")
    if state=="IDLE" and (cpu_used or gpu_used or mem_used):
        raise ValueError("节点空闲状态与已分配资源不一致")
    available={"gpus":gpu-gpu_used,"cpus":cpu-cpu_used,"memoryKiB":mem-mem_used}
    if available["gpus"]<req_gpus or available["cpus"]<req_cpus or available["memoryKiB"]<_memory_kib(req_mem):
        raise ValueError("所选节点剩余 GPU、CPU 或内存不足")
    parts=command("sinfo","-h","-N","-n",node,"-p",partition,"-o","%N|%P|%t|%a").split("|")
    if len(parts)!=4 or parts[0]!=node or parts[1].rstrip("*")!=partition or parts[2] not in (("idle",) if state=="IDLE" else ("mix","mixed")) or parts[3]!="up":
        raise ValueError("所选分区或节点不可用")
    empty=not command("squeue","-h","-w",node,"-o","%i")
    if state=="IDLE" and not empty:
        raise ValueError("节点已有作业，未提交")
    return dict(node=node,partition=partition,gres=field(row,"Gres"),gpuCapacity=gpu,cpuCapacity=cpu,
                state=state,cpuAllocated=cpu_used,allocatedTRES=allocated,queueEmpty=empty,available=available,
                requested=dict(gpus=req_gpus,cpus=req_cpus,mem=req_mem),checkedAt=datetime.datetime.now(datetime.timezone.utc).isoformat())


def directory(root):
    area=root/".sciauto-gpu"
    if area.is_symlink():raise ValueError("invalid Slurm work directory")
    return area


def regular(path,limit):
    if path.is_symlink():raise ValueError("linked Slurm file")
    flags=os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_NONBLOCK",0)|getattr(os,"O_BINARY",0)
    with os.fdopen(os.open(path,flags),"rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):raise ValueError("invalid Slurm file")
        data=file.read(limit+1)
    if len(data)>limit:raise ValueError("Slurm file too large")
    return data


def save(area,value,name="submission.json"):
    with tempfile.NamedTemporaryFile(dir=str(area),delete=False) as file:
        temp=Path(file.name)
        file.write(json.dumps(value).encode("utf8"))
        file.flush()
        os.fsync(file.fileno())
    try:os.replace(str(temp),str(area/name))
    finally:
        if temp.exists():temp.unlink()


def _normalize_resources(req):
    gpus=_count(req.get("gpus",1))
    cpus=_count(req.get("cpus",1))
    if not 0<=gpus<=64 or not 1<=cpus<=256:
        raise ValueError("GPU 或 CPU 请求超出范围")
    if not gpus and not req.get("script") and req.get("op")!="gpu-preflight":
        raise ValueError("纯 CPU 作业需要指定脚本")
    mem = str(req.get("mem") or "512M").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,5}[KMGTP]?", mem, re.I):
        raise ValueError("Slurm 内存规格格式无效")
    walltime = str(req.get("walltime") or "00:01:00").strip()
    if walltime.isascii() and walltime.isdigit() and 1<=int(walltime)<=7*24*60:
        minutes=int(walltime)
        days,rest=divmod(minutes,1440)
        walltime=(f"{days}-" if days else "")+f"{rest//60:02d}:{rest%60:02d}:00"
    if not re.fullmatch(r"(?:[0-9]{1,3}-)?[0-9]{1,2}:[0-5][0-9]:[0-5][0-9]", walltime):
        raise ValueError("Slurm 运行时长格式须为 HH:MM:SS 或 D-HH:MM:SS")
    return {"gpus": gpus, "cpus": cpus, "mem": mem, "walltime": walltime}


def _archive_prior_submission(area: Path) -> None:
    rec_file = area / "submission.json"
    if not rec_file.exists():
        return
    hist_dir = area / "history"
    hist_dir.mkdir(parents=True, exist_ok=True)
    prior_bytes = regular(rec_file, 65536)
    prior_obj = json.loads(prior_bytes)
    tag=str(prior_obj.get("jobId",""))
    if not re.fullmatch(r"[1-9][0-9]*",tag):
        raise ValueError("前次提交仍待确认")
    archived=hist_dir/(tag+".json")
    if archived.exists() and regular(archived,65536)!=prior_bytes:
        raise ValueError("历史登记冲突")
    save(hist_dir,prior_obj,tag+".json")


def _script_bytes(text):
    if not isinstance(text,str) or not text.strip() or "\0" in text:
        raise ValueError("作业脚本必须为非空文本")
    raw = text.encode("utf8")
    return raw if raw.startswith(b"#!") else b"#!/bin/sh\nset -eu\n" + raw


def _submission_files(req):
    if "script" in req:
        raw = _script_bytes(req["script"])
        return {"custom.sbatch":raw}, dict(customJob=True,scriptSha256=hashlib.sha256(raw).hexdigest())
    worker = req["worker"].encode("utf8")
    return {"worker.py":worker,"counts.sbatch":BATCH.encode("ascii")}, dict(
        workerSha256=hashlib.sha256(worker).hexdigest(),kernelSha256=req["kernelSha256"])


def _store_inputs(folder, files):
    folder.mkdir(mode=0o700)
    for name, data in files.items():
        (folder/name).write_bytes(data)


def prepare(root,area,proof,req,resources=None):
    files, metadata = _submission_files(req)
    pending = dict(metadata,state="submission-unknown",jobName="sciauto-gpu-"+secrets.token_hex(12),idleCheck=proof)
    if resources:
        pending["resources"] = resources
    if req.get("sessionScope"):
        pending["sessionScope"]=req["sessionScope"]
    if req.get("batchScript"):
        pending.update(batchScript=req["batchScript"], batchAttempt=req["batchAttempt"],
                       resumeJob=req.get("resumeJob"))
    if area.exists():
        _store_inputs(area/pending["jobName"], files)
        pending["assetDirectory"]=pending["jobName"]
        save(area,pending)
    else:
        with tempfile.TemporaryDirectory(dir=str(root),prefix=".sciauto-slurm-stage-") as tmp:
            stage=Path(tmp)/"submission"
            _store_inputs(stage, files)
            save(stage,pending)
            stage.rename(area)
    return pending


def _check_retry(prior, req, target, resources):
    if (prior["idleCheck"]["node"],prior["idleCheck"]["partition"]) != target:
        raise ValueError("该工程已有其他目标的提交记录，请查询原作业")
    if (prior.get("resources") or _normalize_resources({})) != resources:
        raise ValueError("资源规格与已登记作业不符，请先查询原作业")
    _, metadata = _submission_files(req)
    if any(prior.get(key) != value for key,value in metadata.items()):
        raise ValueError("作业内容与已登记作业不符，请先查询原作业")


def _prior_receipt(area, req, target, resources):
    record=area/"submission.json"
    if not record.exists():
        if area.exists() and not (area/"history").is_dir():
            raise ValueError("Slurm 工作目录缺少完整登记，请核对")
        return None
    prior=json.loads(regular(record,65536))
    if prior.get("sessionScope")!=req.get("sessionScope") and not (req.get("legacyClient") and not prior.get("sessionScope")):
        raise ValueError("此工程已有其他会话或旧版本的提交记录，请查询原作业")
    if not req.get("allowMultiple"):
        _check_retry(prior,req,target,resources)
        return prior
    return None


def _check_batch_replay(saved, req, target):
    old_target = (saved["idleCheck"]["node"], saved["idleCheck"]["partition"])
    if (saved.get("resumeJob") != req.get("resumeJob") or old_target != target
            or saved["resources"] != _normalize_resources(dict(req, script=True))):
        raise ValueError("已有操作记录与本次请求不符")


_RESUMABLE_STATES = {"FAILED", "TIMEOUT", "NODE_FAIL", "OUT_OF_MEMORY", "PREEMPTED"}
_TERMINAL_STATES = _RESUMABLE_STATES | {"COMPLETED", "CANCELLED", "BOOT_FAIL", "DEADLINE"}


def _check_batch_terminal(root, saved, req):
    job = req.get("resumeJob")
    if not job or saved.get("jobId") != job:
        raise ValueError("续算必须指定原作业号")
    live = status(root, {"jobId": job})
    if (live.get("schedulerVerified") is not True or live.get("jobId") != job
            or live.get("sessionScope") != req["sessionScope"]
            or live.get("state") not in _RESUMABLE_STATES):
        raise ValueError("仅允许在已核实原作业异常终止后确认续算")


def _batch_request(root, area, req, target):
    import remote_batch
    remote_batch._validate(req)
    if not req.get("sessionScope"):
        raise ValueError("分批作业需要当前会话授权")
    record = area / "submission.json"
    previous = None
    if record.exists():
        saved = json.loads(regular(record, 65536))
        if (saved.get("sessionScope"), saved.get("batchScript")) != (req["sessionScope"], req["batchScript"]):
            raise ValueError("原作业与本次会话或脚本不符")
        previous = saved["batchAttempt"]
        if previous == req["batchAttempt"]:
            _check_batch_replay(saved, req, target)
            return None, saved
        _check_batch_terminal(root, saved, req)
    elif req.get("resumeJob"):
        raise ValueError("未找到原作业记录")
    script = remote_batch.slurm_script(root, req, previous)
    return dict(req, script=script, allowMultiple=bool(previous)), None


def submit(root,req,*,mark_replay=False):
    node=slurm_policy.compute_node(req["node"])
    partition=slurm_policy.token(req["partition"])
    if "batchScript" in req:
        req, receipt = _batch_request(root, directory(root), req, (node, partition))
        if receipt is not None:
            return dict(receipt, replayed=True) if mark_replay else receipt
    elif "batchAttempt" in req or "resumeJob" in req:
        raise ValueError("请指定分批作业脚本")
    is_param = any(k in req for k in ("script", "gpus", "cpus", "mem", "walltime", "allowMixed", "allowMultiple"))
    resources = _normalize_resources(req)
    area=directory(root)
    prior = _prior_receipt(area,req,(node,partition),resources)
    if prior is not None:
        return dict(prior,replayed=True) if mark_replay else prior
    if not req.get("script") and not req.get("allowMultiple") and (root/"gpu-result.json").exists():
        raise ValueError("GPU 产物已存在，未提交")
    proof = idle(node, partition, allow_mixed=req.get("allowMixed") is True,
                 req_gpus=resources["gpus"], req_cpus=resources["cpus"], req_mem=resources["mem"])
    if req.get("allowMultiple"):
        _archive_prior_submission(area)
    pending=prepare(root,area,proof,req,resources=resources if is_param else None)
    return _dispatch(root,area,req,pending,node,partition,resources)


def _dispatch(root,area,req,pending,node,partition,res_use):
    assets=area/pending.get("assetDirectory","")
    title=pending["jobName"]
    gres_arg = f"--gres=gpu:{res_use['gpus']}" if res_use["gpus"] > 0 else None
    base_sbatch = ["sbatch","--parsable","--nodes=1","--ntasks=1",f"--cpus-per-task={res_use['cpus']}",f"--mem={res_use['mem']}"]
    if gres_arg:
        base_sbatch.append(gres_arg)
    # CPU scripts need no login environment. NONE implicitly tries to reconstruct one.
    export="--export=NIL" if res_use["gpus"]==0 else "--export=NONE"
    base_sbatch.extend([f"--time={res_use['walltime']}","--nodelist="+node,"--partition="+partition,"--job-name="+title,export,
                        "--chdir="+str(root),"--output="+str(area/"slurm-%j.log")])
    if req.get("script"):
        response = command(*base_sbatch, str(assets / "custom.sbatch"))
    else:
        worker=assets/"worker.py"
        script=assets/"counts.sbatch"
        response=command(*base_sbatch,str(script),str(worker),str(root),node)
    job=response.split(";")[0]
    if not re.fullmatch(r"[1-9][0-9]*",job):raise ValueError("Slurm 提交回执待核对")
    receipt=dict(pending,state="submitted",jobId=job,submittedAt=datetime.datetime.now(datetime.timezone.utc).isoformat())
    save(area,receipt)
    return receipt


# The first locally issued worker predates recording digests in submission.json.
LEGACY_KERNEL={"7ef8955da7239e78ef5467bdbb2310a66c940aa3f8add88675864db5367fa569":"1066001a595e44eba129907ca8f30c7f1a7ca3a85a8ec48366310f39cf4cdbce"}


def registration_path(area,job):
    current=area/"submission.json"
    if not job:
        return current
    if not re.fullmatch(r"[1-9][0-9]*",str(job)):
        raise ValueError("作业编号无效")
    if current.is_file() and json.loads(regular(current,65536)).get("jobId")==job:
        return current
    archive=area/"history"/(job+".json")
    if not archive.is_file():
        raise ValueError("作业不属于当前会话")
    return archive


def check_execution(root,result):
    area=directory(root)
    registration=json.loads(regular(registration_path(area,result["execution"].get("slurmJobId")),65536))
    node=registration["idleCheck"]["node"]
    evidence=result["execution"]
    if registration.get("customJob"):
        if (
            result.get("host") != node
            or evidence.get("node") != node
            or str(evidence.get("slurmJobId")) != str(registration["jobId"])
            or _count(evidence.get("visibleDeviceCount")) < (registration.get("resources") or {}).get("gpus",1)
        ):
            raise ValueError("GPU 产物与已登记的 Slurm 作业不符")
        return
    worker=hashlib.sha256(regular(area/registration.get("assetDirectory","")/"worker.py",131072)).hexdigest()
    expected_kernel=registration.get("kernelSha256",LEGACY_KERNEL.get(worker))
    if not expected_kernel or registration.get("workerSha256",worker)!=worker:
        raise ValueError("GPU 工作器与提交登记不符")
    req_gpus = int((registration.get("resources") or {}).get("gpus", 1))
    required={"node":node,"slurmJobId":registration["jobId"],"kernelSha256":expected_kernel,
              "backend":"CUDA Driver"}
    dev_ok = (evidence.get("visibleDeviceCount") == 1) if "resources" not in registration else (int(evidence.get("visibleDeviceCount", 0)) >= max(0, req_gpus))
    if result.get("host")!=node or not dev_ok or not all(evidence.get(k)==v for k,v in required.items()):
        raise ValueError("GPU 产物与已登记的 Slurm 作业不符")


def lookup(*args):
    try:return command(*args)
    except ValueError:return ""


def reconcile(root,saved):
    name=saved["jobName"]
    proof=saved["idleCheck"]
    user=getpass.getuser()
    start=datetime.datetime.fromisoformat(proof["checkedAt"]).astimezone().strftime("%Y-%m-%dT%H:%M:%S")
    records=lookup("sacct","-n","-X","-P","-u",user,"--name",name,"-S",start,
                   "-o","JobIDRaw,JobName%80,User,Partition,NodeList,WorkDir%512")
    ids=set()
    for line in records.splitlines():
        job,*identity=line.rstrip("|").split("|")
        if len(identity)!=5 or not re.fullmatch(r"[1-9][0-9]*",job):
            continue
        title,account,part,node,directory_name=identity
        if [title,account,part,directory_name]!=[name,user,proof["partition"],str(root)]:
            continue
        if node==proof["node"]:
            ids.add(job)
        elif node in ("","(null)","None assigned"):
            try:live_job(root,dict(saved,jobId=job))
            except ValueError:continue
            ids.add(job)
    if len(ids)!=1:return saved
    recovered=dict(saved,jobId=ids.pop(),state="submitted")
    save(directory(root),recovered)
    return recovered


def live_job(root, saved):
    job = saved["jobId"]
    if not re.fullmatch(r"[1-9][0-9]*", job):
        raise ValueError("作业编号无效")
    row = command("scontrol", "-o", "show", "job", job)
    proof = saved["idleCheck"]
    expected = {"JobId":job, "JobName":saved["jobName"], "Partition":proof["partition"],
                "WorkDir":str(root), "ReqNodeList":proof["node"]}
    if (any(field(row, k) != v for k,v in expected.items())
            or field(row,"UserId").split("(")[0] != getpass.getuser()):
        raise ValueError("调度器作业身份与原提交回执不符")
    allocated=field(row,"NodeList")
    if allocated!=proof["node"] and not (field(row,"JobState")=="PENDING" and allocated in ("","(null)","None assigned")):
        raise ValueError("调度器分配节点与登记不符")
    return row


def cancel(root, req, *, mark_replay=False):
    job = req.get("jobId")
    if not isinstance(job,str) or not re.fullmatch(r"[1-9][0-9]*", job):
        raise ValueError("仅可取消一个明确的作业号")
    area = directory(root)
    record=registration_path(area,job)
    saved = json.loads(regular(record,65536))
    if not req.get("sessionScope") or saved.get("sessionScope") != req["sessionScope"] or saved.get("jobId") != job:
        raise ValueError("作业不属于当前会话")
    if saved["state"] in ("cancel-requested","cancel-unknown"):
        return dict(saved,replayed=True) if mark_replay else saved
    row = live_job(root,saved)
    if field(row,"JobState") not in ("RUNNING","PENDING","CONFIGURING","SUSPENDED"):
        raise ValueError("当前作业状态不允许取消")
    # Persist uncertainty before dispatch. A lost response must not cause automatic re-cancellation.
    pending = dict(saved,state="cancel-unknown")
    save(record.parent,pending,record.name)
    try:
        command("scancel","--user="+getpass.getuser(),"--name="+saved["jobName"],
                "--partition="+saved["idleCheck"]["partition"],job)
    except CommandNotStarted:
        save(record.parent,saved,record.name)
        raise
    receipt = dict(saved,state="cancel-requested",cancelRequestedAt=datetime.datetime.now(datetime.timezone.utc).isoformat())
    save(record.parent,receipt,record.name)
    return receipt


def _accounting_rows(root, saved, lines):
    identity=[saved["jobName"],getpass.getuser(),saved["idleCheck"]["partition"],str(root)]
    for row in lines.splitlines():
        values=row.rstrip("|").split("|")
        if len(values)!=10 or values[0]!=saved["jobId"] or values[6:]!=identity:
            continue
        _,state,code,nodes,seconds,resources=values[:6]
        if nodes==saved["idleCheck"]["node"] or (state=="PENDING" and nodes in ("","None assigned","(null)")):
            yield dict(state=state,exitCode=code,nodes=nodes,elapsedSeconds=seconds,allocatedTRES=resources)


def status(root, req=None):
    record=registration_path(directory(root),(req or {}).get("jobId"))
    if not record.exists():
        return {"state":"not-submitted","schedulerVerified":False}
    saved=json.loads(regular(record,16384))
    if "jobId" not in saved:
        saved=reconcile(root,saved)
    history=dict(saved,schedulerVerified=False)
    if "jobId" not in saved:
        return history
    job=saved["jobId"]
    line=lookup("sacct","-n","-X","-P","-j",job,"-o","JobIDRaw,State,ExitCode,NodeList,ElapsedRaw,AllocTRES,JobName%80,User,Partition,WorkDir%512")
    checked=datetime.datetime.now(datetime.timezone.utc).isoformat()
    rows = list(_accounting_rows(root, saved, line))
    # Requeues can produce both an interrupted and an active row for one job.
    # Only the controller can disambiguate conflicting accounting records.
    if len({(row["state"], row["exitCode"]) for row in rows}) > 1:
        history.update(statusSource="sacct", state="unknown")
        rows = []
    accounting = rows[-1] if rows else None
    try:
        current=live_job(root,saved)
        live_state = field(current,"JobState")
        snapshot = dict(saved)
        if accounting and accounting["state"] == live_state:
            snapshot.update(accounting)
        snapshot.update(state=live_state,nodes=field(current,"NodeList"),exitCode=field(current,"ExitCode"),
                        schedulerVerified=True,checkedAt=checked,statusSource="scontrol")
        return snapshot
    except ValueError:
        if accounting:
            state = accounting["state"]
            if state.split(" ",1)[0] in _TERMINAL_STATES:
                return dict(saved,**accounting,schedulerVerified=True,checkedAt=checked,statusSource="sacct")
            history.update(statusSource="sacct",accountingState=state,state=state)
        return history
