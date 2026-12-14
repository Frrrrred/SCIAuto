"""Run a self-contained research benchmark in the locally installed science image."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import subprocess
import tempfile

from . import container_rpc, research_engine, runtime_paths


def safe_files(files):
    clean = {}
    for name, content in files.items():
        if not isinstance(name,str) or not isinstance(content,str):
            raise ValueError("评测材料需要文本文件")
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or PureWindowsPath(name).drive or "\\" in name
                or name != path.as_posix() or any(p in (".","..") or ":" in p for p in path.parts)
                or path.parts[0] in ("_sciauto_verify_entry.py",".git",".sciauto")):
            raise ValueError("非法评测文件路径")
        clean[name] = content
    if not clean or sum(len(v.encode()) for v in clean.values()) > 4*1024*1024:
        raise ValueError("评测输入为空或过大")
    return clean


DRIVER = """import json, pathlib, subprocess, sys, tempfile
doc = json.load(sys.stdin)
with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
    root = pathlib.Path(tmp)
    for name, body in doc['files'].items():
        dest = root/name
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(body,encoding='utf8')
    entry = root/'_sciauto_verify_entry.py'
    entry.write_text('import sys,pathlib;sys.path.insert(0,str(pathlib.Path(__file__).parent))'+chr(10)+doc['verifier'],encoding='utf8')
    with tempfile.TemporaryFile(dir=tmp) as log:
        child = subprocess.run([sys.executable,'-I','-B',str(entry)],cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=12)
        log.seek(max(0,log.tell()-1600))
        print(json.dumps({'exitCode':child.returncode,'log':log.read().decode(errors='replace')}))
"""


def environment():
    image = research_engine.role_image("science_notebook")
    docker = runtime_paths.find_tool("docker")
    image_id = research_engine._inspect_cached_container_image([docker], image) if docker else None
    if not image_id:
        raise RuntimeError(f"本地验收镜像缺失或引擎不可用：{image}")
    return dict(cli=docker,image=image,imageId=image_id,network="none",driverSha256=hashlib.sha256(DRIVER.encode()).hexdigest())


def run(env, files, verifier):
    from uuid import uuid4
    name = "sciauto-case-"+uuid4().hex
    command = [env["cli"],"run","--rm","--name",name,"--pull=never","-i","--network=none","--read-only",
               "--user=65534:65534","--cap-drop=ALL","--security-opt=no-new-privileges","--pids-limit=64",
               "--cpus=1","--memory=256m","--tmpfs","/tmp:rw,nosuid,nodev,size=64m","--entrypoint","python3",
               env["imageId"],"-I","-B","-c",DRIVER]
    raw = json.dumps(dict(files=safe_files(files),verifier=verifier),ensure_ascii=True).encode()
    try:
        process = subprocess.run(command,input=raw,capture_output=True,timeout=30,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except subprocess.TimeoutExpired:
        subprocess.run([env["cli"],"rm","-f",name],capture_output=True,timeout=8)
        raise RuntimeError("评测容器超时")
    if process.returncode:
        raise RuntimeError("容器未完成评测："+process.stderr.decode(errors="replace")[-600:])
    return json.loads(process.stdout)


def export(root, case_id, prompt, initial, reference, verifier, wrong=None, decision=None, *, require_failure=True):
    from .experience_evolver import CASE_ID_RE
    if not CASE_ID_RE.fullmatch(str(case_id)) or not str(verifier).strip():
        raise ValueError("用例标识或验证器无效")
    from . import manuscript_io
    base = Path(root).resolve()
    dest, _ = manuscript_io.check_path(base,"benchmarks/"+case_id+"/case.json",write=True)
    folder = dest.parent
    if folder.exists():
        raise FileExistsError("用例已存在，请使用新版本标识")
    inputs = safe_files(initial)
    examples = {"initial":inputs,"oracle":safe_files({**inputs,**reference})}
    if wrong is not None:
        examples["wrong"] = safe_files({**inputs,**wrong})
    use_role = bool(os.environ.get("SCIAUTO_SCIENCE_RPC_URL"))
    env = None if use_role else environment()
    results = {}
    for key, files in examples.items():
        if use_role:
            reply = container_rpc.try_project_sandbox_exec(base,kind="benchmark_case",
                document={"files":files,"verifier":verifier},timeout_sec=20)
            if not reply or not reply.get("ok"):
                raise ValueError("科研角色回放失败：" + str((reply or {}).get("error") or (reply or {}).get("stderr") or "缺少映射或认证"))
            current = reply["environment"]
            if env is not None and current != env:
                raise ValueError("评测期间科研角色版本已变化")
            env = current
            execution = {"exitCode":reply["exitCode"],"log":reply["log"]}
        else:
            execution = run(env,files,verifier)
        results[key] = dict(execution,expectedPass=key=="oracle",passed=execution["exitCode"]==0,
                            files={p:hashlib.sha256(s.encode()).hexdigest() for p,s in files.items()})
    fp = [key for key,item in results.items() if item["passed"] and not item["expectedPass"]]
    fn = [key for key,item in results.items() if not item["passed"] and item["expectedPass"]]
    if fn or ("wrong" in fp) or (require_failure and fp):
        raise ValueError(f"评测判别失败：falsePositive={fp}, falseNegative={fn}")
    manifest = dict(format="sciauto.benchmark.v2",caseId=case_id,prompt=prompt,
                    provenance="decision_snapshot" if decision else "manual",decision=decision,
                    environment={k:v for k,v in env.items() if k!="cli"},examples=results,
                    falsePositive=fp,falseNegative=fn,initialPassed=results["initial"]["passed"],
                    oraclePassed=results["oracle"]["passed"],verifierSha256=hashlib.sha256(verifier.encode()).hexdigest())
    folder.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage=Path(tmp)/"case"
        for group,files in examples.items():
            for rel,body in files.items():
                path=stage/group/rel
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(body.encode())
        (stage/"verify.py").write_bytes(verifier.encode())
        (stage/"Dockerfile").write_text("FROM "+env["image"]+"\nWORKDIR /bench\nCOPY initial/ ./\nCOPY verify.py ./\nENTRYPOINT [\"python3\",\"-B\",\"verify.py\"]\n",encoding="utf8")
        (stage/"case.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf8")
        stage.rename(folder)
    return dict(manifest,ok=True,caseDir="benchmarks/"+case_id,dockerfilePath="benchmarks/"+case_id+"/Dockerfile",
                discriminatingVerified=not fp and not fn,oracleLog=results["oracle"]["log"],initialLog=results["initial"]["log"])
