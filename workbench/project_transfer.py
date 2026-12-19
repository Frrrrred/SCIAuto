"""Explicit offline handoff between local accounts. Both package and receipt are private plaintext."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from sciauto.json_codec import strict_loads
from . import project_recovery as cold, project_recovery_checks as checks, project_recovery_files as files
from . import project_transfer_files as members, project_transfer_history as history, rule_files
from .identity import directory_key, private_directory
from .project import Project
from .project_recovery_checks import require

_FORMAT = "sciauto.project.transfer.v1"
_RECEIPT = "sciauto.project.transfer-receipt.v1"
_MANIFEST = "manifest.json"


def _json(body):
    return json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def _manifest(project_id, contents, chats):
    body = dict(format=_FORMAT,projectId=project_id,files=contents,chats=chats)
    raw = _json(body)
    require(len(raw)<=cold._MAX,"交接清单和问答合计超过 16 MiB。")
    return raw


def _result(project_id, raw, contents, chats):
    return dict(ok=True,projectId=project_id,sha256=hashlib.sha256(raw).hexdigest(),
                fileCount=sum(v is not None for v in contents.values()),chatCount=len(chats),
                messageCount=sum(len(row["turns"])*2 for row in chats))


def _confirm(offline, confirm, project_id):
    require(offline is True and confirm is True, "请关闭应用和任务并明确确认跨账户交接。")
    require(isinstance(project_id,str) and re.fullmatch("[0-9a-f]{32}",project_id), "工程编号无效。")


def _confirmed_digest(result, expected):
    require(expected is None or result["sha256"]==expected, "与预先确认的摘要不一致，请重新核对交接内容。")


def _outside(path):
    for parent in path.parents:
        require(not os.path.lexists(parent/".sciauto"),"不能在已有工程内执行交接。")
        require(not (os.path.lexists(parent/_MANIFEST) and os.path.lexists(parent/"payload")),
                "不能在已有快照内执行交接。")


def _source(root, project_id=None, target=None):
    _outside(root)
    key = directory_key(root)
    inventory = files.inventory(root)
    lease = checks.inspect(root,inventory,key,project_id,plain_handoff=True)
    if checks.PROVENANCE in inventory:
        with checks.database(root/checks.PROVENANCE) as db:
            for table in ("path_ownership","unblind_audit"):
                require(not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone(),
                        "复杂数据溯源或盲法审计不可跨账户交接。")
    with checks.database(root/checks.DATABASE,lock=True) as db:
        chats = history.extract(db)
        contents = members.user_files(inventory)
        raw = _manifest(lease.project,contents,chats)
        members.transfer(root,contents,target)
        cold._stable(root,key,inventory)
    return _result(lease.project,raw,contents,chats),raw


def inspect(source, *, offline=False):
    require(offline is True,"请先关闭应用和任务，确认工程离线。")
    return _source(files.path(source))[0]


def _receipt(value, package):
    require(value is not None,"请选择在独立位置保存的可信回执。")
    return cold._receipt_path(value,package)


def _proof(result):
    return _json(dict(format=_RECEIPT,projectId=result["projectId"],sha256=result["sha256"]))


def _save(path, key, package, result):
    with rule_files.directory(path.parent,[]) as parent:
        require(rule_files.identity(os.fstat(parent))==key,"回执目录已改变。")
        with tempfile.TemporaryDirectory(dir=path.parent,prefix=".handoff-") as tmp:
            staged = Path(tmp)/"new"
            cold._write_new(staged,_proof(result))
            _receipt(path,package)
            require(directory_key(path.parent)==key,"回执目录已改变。")
            files._publish(staged,path,parent)


def _read(path, limit):
    status, raw = rule_files.read(path.parent,path.name,limit=limit)
    require(status=="ok","交接清单或独立回执缺失、过大或无法核验。")
    return raw


def _read_manifest(package):
    require({p.name for p in package.iterdir()}=={_MANIFEST,"payload"},"交接目录结构异常。")
    return _read(package/_MANIFEST,cold._MAX)


def _verified(package, proof, target=None):
    key = directory_key(package)
    raw = _read_manifest(package)
    project_id = _proof_id(proof)
    require(proof==_proof(dict(projectId=project_id,sha256=hashlib.sha256(raw).hexdigest())),
            "交接清单摘要与独立回执不符。")
    data = strict_loads(raw)
    require(isinstance(data,dict) and data.get("projectId")==project_id,"回执工程编号不匹配。")
    chats = data.get("chats")
    history.validate(chats)
    contents = members.payload(package)
    require(raw==_manifest(project_id,contents,chats),"交接文件摘要或清单结构不符。")
    members.transfer(package/"payload",contents,target)
    require(directory_key(package)==key and _read_manifest(package)==raw
            and members.payload(package)==contents,"交接包已变化。")
    return _result(project_id,raw,contents,chats),contents,chats


def _proof_id(raw):
    try:
        data = strict_loads(raw)
    except ValueError:
        raise ValueError("可信回执格式无效。") from None
    require(isinstance(data,dict) and isinstance(data.get("projectId"),str)
            and re.fullmatch("[0-9a-f]{32}",data["projectId"]),"可信回执格式无效。")
    return data["projectId"]


def export_project(source, package, project_id, *, receipt=None, offline=False, confirm=False, expected_sha256=None):
    _confirm(offline,confirm,project_id)
    root, dest = files.path(source),files.path(package)
    path = _receipt(receipt,dest)
    require(not os.path.lexists(path),"回执已存在，请选择新文件。")
    key = directory_key(path.parent)
    with files.stage_copy(root,dest) as stage:
        private_directory(stage/"payload")
        result, raw = _source(root,project_id,stage/"payload")
        _confirmed_digest(result,expected_sha256)
        cold._write_new(stage/_MANIFEST,raw)
        require(_verified(stage,_proof(result))[0]==result,"写入的交接包与原件不一致。")
        _save(path,key,dest,result)
    return result


def verify(package, *, receipt=None):
    source = files.path(package)
    _outside(source)
    path = _receipt(receipt,source)
    proof = _read(path,4096)
    result = _verified(source,proof)[0]
    require(_read(path,4096)==proof,"可信回执已变化。")
    return result


def _publish_project(source, dest, path, proof, result):
    files._validate_target(source,dest)
    stamp = directory_key(dest.parent)
    with rule_files.directory(dest.parent,[]) as parent, tempfile.TemporaryDirectory(dir=dest.parent,prefix=".handoff-") as tmp:
        stage = Path(tmp)/"new"
        with Project.create(stage) as project:
            key = project.key
            _, contents, chats = _verified(source,proof,stage)
            history.rebuild(project,chats,result["projectId"])
        require(verify(source,receipt=path)==result,"发布前交接包或回执已变化。")
        _, raw = _source(stage,project.id)
        require(raw==_manifest(project.id,contents,chats),"新工程内容与已核验交接包不符。")
        files._validate_target(source,dest)
        require(stamp==directory_key(dest.parent) and key==directory_key(stage),"目标目录对象已变化。")
        files._publish(stage,dest,parent)
    return dict(result,sourceProjectId=result["projectId"],projectId=project.id)


def import_project(package, target, project_id, *, receipt=None, offline=False, confirm=False, expected_sha256=None):
    _confirm(offline,confirm,project_id)
    source, dest = files.path(package),files.path(target)
    _outside(source)
    path = _receipt(receipt,source)
    proof = _read(path,4096)
    result = _verified(source,proof)[0]
    require(result["projectId"]==project_id,"交接工程编号不匹配。")
    _confirmed_digest(result,expected_sha256)
    return _publish_project(source,dest,path,proof,result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation",required=True)
    handlers = dict(inspect=inspect,verify=verify,export=export_project)
    handlers["import"] = import_project
    for name in handlers:
        cmd = commands.add_parser(name)
        if name in ("inspect","export"):
            cmd.add_argument("source")
        if name!="inspect":
            cmd.add_argument("package")
            cmd.add_argument("--receipt",required=True)
        if name=="import":
            cmd.add_argument("target")
        if name!="verify":
            cmd.add_argument("--offline",action="store_true")
        if name in ("export","import"):
            cmd.add_argument("--project-id",required=True)
            cmd.add_argument("--expected-sha256")
            cmd.add_argument("--confirm",action="store_true")
    options = vars(parser.parse_args())
    action = handlers[options.pop("operation")]
    try:
        result = action(**options)
    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError,OverflowError,RecursionError) as exc:
        reason = str(exc) if type(exc) is ValueError else "请核对目录、授权、工程数据及独立回执。"
        print(json.dumps(dict(ok=False,error=reason),ensure_ascii=False))
        return 2
    print(json.dumps(result,ensure_ascii=False))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
