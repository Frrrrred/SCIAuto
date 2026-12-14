"""Version-bound scientific CLI operations registered by SCIAuto."""
import argparse
import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path
from uuid import uuid4

from . import container_rpc, manuscript_io, research_engine, tool_capabilities, turns
from .project import Project

TYPST = {"name":"typst.compile", "sourceExtension":".typ", "role":"manuscript_compiler",
         "version":1, "input_schema":{"type":"object","properties":{},"additionalProperties":False}}
BINDINGS = {TYPST["name"]: TYPST}
TABLE = """CREATE TABLE IF NOT EXISTS cli_receipts(id TEXT PRIMARY KEY, actor TEXT NOT NULL,
generation INTEGER NOT NULL, body TEXT NOT NULL)"""


def receipt(project, lease, action):
    with project.transaction() as db:
        project.authorize(db,lease)
        r = db.execute("SELECT body FROM cli_receipts WHERE id=? AND actor=? AND generation=?",
                       (action,lease.sid,lease.generation)).fetchone() if turns.exists(db,"cli_receipts") else None
        if not r:
            raise ValueError("找不到本次执行回执")
        result = json.loads(r[0])
        if result["status"]=="dispatched":
            result.update(status="effect_unknown",ok=False)
        return result


def invoke(project, source, tool, args, *, expected_sha=None, dry=False):
    lease=project.enter()
    try:
        return _invoke(project,lease,source,tool,args,expected_sha,dry)
    finally:
        project.leave(lease)


def bound_action(params,host=None):
    action=params.get("action","schemas")
    if action=="schemas":
        return {"ok":True,"schemas":list(BINDINGS.values())}
    if not host:
        raise PermissionError("本操作需要宿主绑定的项目授权")
    project,lease,guard=host
    guard()
    if action in ("status", "artifact"):
        record = receipt(project, lease, params.get("actionId"))
        if action == "status":
            return record
        if record.get("status") != "verified":
            raise ValueError("本次操作没有已核验产物")
        _, _, raw, _ = manuscript_io.preview(project.path, record["output"], "cli-artifact")
        if hashlib.sha256(raw).hexdigest() != record["sha256"]:
            raise ValueError("本次产物版本已改变")
        guard()
        return {"name": Path(record["output"]).name, "base64": base64.b64encode(raw).decode("ascii")}
    if action not in ("execute","preview"):
        raise ValueError("未知的绑定 CLI 操作")
    return _invoke(project,lease,params.get("source_path",""),params.get("tool","typst.compile"),
                   params.get("arguments",{}),params.get("sourceSha256"),action=="preview",guard)


def compile_bound(root, raw, action):
    if not os.environ.get("SCIAUTO_TYPESETTER_RPC_URL"):
        return research_engine.run("compile", {"kind":"typ","source":raw.decode("utf-8-sig")}, container_only=True)
    payload = {"action":action, "source":base64.b64encode(raw).decode("ascii")}
    result = container_rpc.try_project_sandbox_exec(root, kind="bound_typst", code=json.dumps(payload),
                                                     prefer_typesetter=True, timeout_sec=95)
    if not result:
        raise ValueError("排版角色缺少项目映射或认证")
    if result.get("effectUnknown"):
        raise TimeoutError(result.get("error") or result.get("stderr"))
    if result.get("ok") and (result.get("action") != action or
                             result.get("sourceSha256") != hashlib.sha256(raw).hexdigest()):
        raise ValueError("排版角色返回了不同动作或输入版本")
    return result


def _invoke(project,lease,source,tool,args,expected_sha,dry,guard=lambda:None):
    project.check(lease, "read" if dry else "write")
    spec=BINDINGS.get(tool)
    if not spec or Path(source).suffix.lower()!=spec["sourceExtension"]:
        return {"ok":False,"status":"unbound","tool":tool}
    if args!={}:
        raise ValueError("此操作不接收额外参数")
    _,rel,raw,_=manuscript_io.preview(project.path,source,"cli-source")
    source_sha=hashlib.sha256(raw).hexdigest()
    if expected_sha is not None and expected_sha!=source_sha:
        return {"ok":False,"status":"source_changed","sourceSha256":source_sha}
    base=dict(tool=tool,sourcePath=rel,sourceSha256=source_sha,role=spec["role"],bindingVersion=spec["version"])
    if dry:
        return dict(base,ok=True,status="preview",dryRun=True)
    tool_capabilities.check("sciauto_compile_manuscript",project.path)
    action=uuid4().hex
    result=dict(base,actionId=action,ok=False,status="dispatched")
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute(TABLE)
        db.execute("INSERT INTO cli_receipts VALUES(?,?,?,?)",(action,lease.sid,lease.generation,json.dumps(result)))
    try:
        guard()
        built=compile_bound(project.path, raw, action)
        sandbox=built.get("sandbox") or {}
        if not built.get("ok") or sandbox.get("backend")!="container" or sandbox.get("role")!=spec["role"] or not sandbox.get("container"):
            raise ValueError(str(built.get("error") or "缺少本次排版执行回执"))
        encoded=built.get("pdf") or ""
        pdf=base64.b64decode(encoded,validate=True)
        if not pdf.startswith(b"%PDF-") or not pdf.rstrip().endswith(b"%%EOF"):
            raise ValueError("本次操作缺少完整 PDF")
        if os.environ.get("SCIAUTO_TYPESETTER_RPC_URL"):
            count = built.get("verifiedPages")
            if built.get("pdfSha256") != hashlib.sha256(pdf).hexdigest():
                raise ValueError("产物与排版角色核验的版本不一致")
        else:
            parsed=research_engine.run("pages",{"data":encoded,"allowScan":True},container_only=True)
            count=len(parsed["pages"]) if isinstance(parsed.get("pages"),list) else 0
        if type(count) is not int or count < 1:
            raise ValueError("PDF 结构核验失败")
        output=f"releases/cli/{action}.pdf"
        def check_write():
            guard()
            project.check(lease,"write")
        manuscript_io.write_new(project.path,output,pdf,check_write)
        result.update(ok=True,status="verified",output=output,pages=count,sha256=hashlib.sha256(pdf).hexdigest(),producer=sandbox,engine=built.get("engine"),containerExitCode=0)
    except PermissionError:
        raise
    except (RuntimeError, ValueError, OSError) as exc:
        unknown = isinstance(exc,TimeoutError) or isinstance(exc.__cause__,subprocess.TimeoutExpired)
        result.update(status="effect_unknown" if unknown else "failed",error=str(exc))
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute("UPDATE cli_receipts SET body=? WHERE id=?",(json.dumps(result,ensure_ascii=False),action))
    return result


def main(argv=None, *, binding=None):
    p=argparse.ArgumentParser()
    p.add_argument("--project",type=Path, default=Path.cwd())
    p.add_argument("--source",default="")
    p.add_argument("--tool",default="typst.compile")
    p.add_argument("--args",default="{}")
    p.add_argument("--source-sha")
    p.add_argument("--status")
    p.add_argument("--list-schemas",action="store_true")
    p.add_argument("--dry-run",action="store_true")
    ns=p.parse_args(argv)
    try:
        if ns.list_schemas:
            out={"ok":True,"schemas":list(BINDINGS.values())}
        else:
            project=Project.open(ns.project)
            try:
                if ns.status:
                    out=receipt(project,project.enter(),ns.status)
                else:
                    source,digest=binding or (ns.source,ns.source_sha)
                    out=invoke(project,source,ns.tool,json.loads(ns.args),expected_sha=digest,dry=ns.dry_run)
            finally:
                project.close()
    except (ValueError, RuntimeError, OSError) as exc:
        out={"ok":False,"status":"denied" if isinstance(exc,PermissionError) else "failed","error":str(exc)}
    print(json.dumps(out,ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__=="__main__":
    raise SystemExit(main())
