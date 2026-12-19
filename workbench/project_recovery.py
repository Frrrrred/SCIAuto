"""Cold recovery for explicitly stopped, owner-only local projects.

Keep the receipt or legacy SHA-256 separately. The snapshot contains private,
unencrypted project contents. Restore never updates a live project or its grants.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from sciauto.contracts import DomainError
from sciauto.json_codec import strict_loads
from . import project_recovery_checks as checks, project_recovery_files as files, rule_files
from .identity import current_sid, directory_key, file_owner, private_directory
from .project_recovery_checks import DATABASE, require

_FORMAT = "sciauto.project.cold.v1"
_RECEIPT = "sciauto.project.cold-receipt.v1"
_MANIFEST = "manifest.json"
_MAX = 16 << 20


def _stable(root, key, expected):
    require(directory_key(root)==key and files.inventory(root)==expected, "工程内容或目录身份已改变。")


def _manifest(project_id, key, inventory):
    body = dict(format=_FORMAT, projectId=project_id, sourceKey=key, files=inventory)
    raw = json.dumps(body,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()
    require(len(raw)<=_MAX,"清单超过 16 MiB。")
    return raw


def _result(project_id, sha, inventory):
    return dict(ok=True, projectId=project_id, sha256=sha, fileCount=sum(value is not None for value in inventory.values()))


def _receipt_path(value, snapshot):
    path = files.path(value)
    require(path.parent != snapshot.parent and snapshot not in path.parents,
            "请在快照及其所在目录之外单独保管可信回执。")
    require(not any(os.path.lexists(p/".sciauto") for p in path.parents), "回执不可放在工程内。")
    require(not any(os.path.lexists(p/_MANIFEST) and os.path.lexists(p/"payload") for p in path.parents),
            "回执不可放在其他冷备快照内。")
    return path


def _reference(project_id, digest):
    return dict(format=_RECEIPT, projectId=project_id, sha256=digest)


def _write_new(path, raw):
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _save_receipt(path, parent_key, snapshot, result):
    raw = json.dumps(_reference(result["projectId"], result["sha256"])).encode()
    with rule_files.directory(path.parent, []) as parent:
        require(parent_key == rule_files.identity(os.fstat(parent)), "回执目录身份已改变。")
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".receipt-") as tmp:
            folder = Path(tmp)/"private"
            private_directory(folder)
            staged = folder/"new"
            _write_new(staged, raw)
            _receipt_path(path, snapshot)
            require(directory_key(path.parent) == parent_key, "回执目录身份已改变。")
            files._publish(staged, path, parent)  # Same no-replace operation as the snapshot.


def _read_receipt(path):
    try:
        before = rule_files.signature(path.lstat())
        status, raw = rule_files.read(path.parent, path.name, limit=4096)
        require(status == "ok", "请指定独立保存的可信回执文件。")
        require(file_owner(path) == current_sid(), "回执不属于当前账户。")
        require(rule_files.signature(path.lstat()) == before, "读取时回执已改变。")
    except OSError as exc:
        raise ValueError("无法读取独立回执，请核对文件及访问权限。") from exc
    try:
        data = strict_loads(raw.decode("utf8"))
    except ValueError as exc:
        raise ValueError("回执文件格式无效。") from exc
    require(isinstance(data, dict) and data.get("format") == _RECEIPT, "不支持此回执格式。")
    return data


@contextmanager
def _offline(root, project_id):
    key = directory_key(root)
    inventory = files.inventory(root)
    lease = checks.inspect(root,inventory,key,project_id)
    with checks.database(root/DATABASE,lock=True):
        yield key,inventory,lease.project
        _stable(root,key,inventory)


def inspect(source, *, offline=False):
    """Preflight the same offline, owner, content and identity checks as backup."""
    require(offline is True, "请先关闭应用和任务，再明确指定 --offline。")
    with _offline(files.path(source), None) as (key, inventory, project_id):
        raw = _manifest(project_id, key, inventory)
    return _result(project_id, hashlib.sha256(raw).hexdigest(), inventory)


def backup(source, snapshot, project_id, *, offline=False, receipt=None):
    """Require the operator to stop the application. SQLite also rejects active writers."""
    require(offline is True, "请先关闭应用和任务，再明确指定 --offline。")
    require(project_id is not None, "请指定工程编号。")
    root, dest = files.path(source),files.path(snapshot)
    if receipt is not None:
        path = _receipt_path(receipt, dest)
        require(not os.path.lexists(path), "回执文件已存在，请指定新文件。")
        parent_key = directory_key(path.parent)
    with files.stage_copy(root,dest) as stage:
        with _offline(root,project_id) as (key,inventory,_):
            payload = stage/"payload"
            private_directory(payload)
            require(files.inventory(root,payload)==inventory, "复制期间工程已变化。")
            _stable(payload,directory_key(payload),inventory)
            raw = _manifest(project_id,key,inventory)
            _write_new(stage/_MANIFEST, raw)
        result = _result(project_id, hashlib.sha256(raw).hexdigest(), inventory)
        if receipt is not None:
            _save_receipt(path, parent_key, dest, result)
    return result


def _verified(snapshot, sha256):
    directory_key(snapshot)
    require(file_owner(snapshot)==current_sid(), "快照不属于当前账户。")
    require({p.name for p in snapshot.iterdir()}=={_MANIFEST,"payload"}, "快照结构异常。")
    status, raw = rule_files.read(snapshot,_MANIFEST,limit=_MAX)
    require(status=="ok" and hashlib.sha256(raw).hexdigest()==sha256, "清单与独立保存的 SHA-256 不一致。")
    manifest = strict_loads(raw)
    require(manifest["format"]==_FORMAT,"不支持此快照版本。")
    payload = snapshot/"payload"
    directory_key(payload)
    inventory = files.inventory(payload)
    require(inventory==manifest["files"],"快照成员或文件 SHA-256 已改变。")
    lease = checks.inspect(payload,inventory,manifest["sourceKey"],manifest["projectId"])
    return inventory,lease


def _trusted_snapshot(snapshot, sha256, receipt):
    require((sha256 is None) != (receipt is None), "请仅指定可信回执或独立摘要中的一项。")
    if receipt is not None:
        data = _read_receipt(_receipt_path(receipt, snapshot))
        sha256 = data.get("sha256")
    inventory, lease = _verified(snapshot, sha256)
    if receipt is not None:
        require(data == _reference(lease.project, sha256), "回执内容与快照工程不匹配。")
    return inventory, lease, sha256


def verify(snapshot, sha256=None, *, against=None, receipt=None):
    root = files.path(snapshot)
    inventory,lease,sha256 = _trusted_snapshot(root,sha256,receipt)
    if against is not None:
        origin = files.path(against)
        _stable(origin,directory_key(origin),inventory)
        checks.inspect(origin,inventory,directory_key(origin),lease.project)
    return _result(lease.project,sha256,inventory)


def restore(snapshot, target, project_id, sha256=None, *, offline=False, rebind=False, receipt=None):
    """Explicitly bind a new project and new owner grant to a verified cold copy."""
    require(offline is True and rebind is True,"恢复到新工程须确认 --offline --rebind。")
    source,dest = files.path(snapshot),files.path(target)
    inventory,lease,sha256 = _trusted_snapshot(source,sha256,receipt)
    require(project_id==lease.project,"原工程编号不匹配。")
    with files.stage_copy(source,dest) as stage:
        require(files.inventory(source/"payload",stage)==inventory,"复制期间快照已改变。")
        _stable(stage,directory_key(stage),inventory)
        replacement,versions = checks.rebind(stage,lease)
        updated = files.inventory(stage)
        require(updated==dict(inventory, **{DATABASE: updated[DATABASE]}),"重绑定时非数据库内容已改变。")
        checks.inspect(stage,updated,directory_key(stage),replacement.project)
        _verified(source,sha256)
    return dict(_result(replacement.project,sha256,updated),sourceProjectId=project_id,versions=versions)


def _options():
    parser = argparse.ArgumentParser(description="仅限已停机、本机单一所有者的冷备。备份含明文，请独立保存可信回执。")
    modes = parser.add_subparsers(dest="operation",required=True)
    pre = modes.add_parser("inspect",help="检查已停机工程能否冷备并读取工程编号")
    pre.add_argument("source")
    pre.add_argument("--offline",action="store_true")
    save = modes.add_parser("backup",help="在新目录建立校验快照")
    save.add_argument("source")
    save.add_argument("--receipt", help="在独立的可信目录中创建新回执文件，原有文件不会被覆盖")
    check = modes.add_parser("verify",help="复核快照及可选原件")
    check.add_argument("--against")
    load = modes.add_parser("restore",help="恢复到不存在的新目录，分配新工程身份与授权代次")
    load.add_argument("--rebind",action="store_true")
    for mode in (save,check,load):
        mode.add_argument("snapshot")
    load.add_argument("target")
    for mode in (load,save):
        mode.add_argument("--offline",action="store_true")
        mode.add_argument("--project-id",required=True)
    for mode in (load,check):
        trust = mode.add_mutually_exclusive_group(required=True)
        trust.add_argument("--receipt", help="备份时独立保存的可信回执文件")
        trust.add_argument("--sha256", help="兼容旧备份，使用独立保存的清单摘要")
    return parser.parse_args()


def main():
    args = vars(_options())
    operation = {"inspect":inspect,"backup":backup,"verify":verify,"restore":restore}[args.pop("operation")]
    try:
        result = operation(**args)
    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError,AttributeError,OverflowError,RecursionError,SyntaxError,IndexError,DomainError) as exc:
        message = str(exc) if type(exc) is ValueError else "目录、授权或数据库不可核验，请确认应用已关闭并核对原件。"
        print(json.dumps(dict(ok=False,error=message),ensure_ascii=False))
        return 2
    print(json.dumps(result,ensure_ascii=False))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
