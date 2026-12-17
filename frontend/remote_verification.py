"""Portable, read-only verification of one explicit workstation output contract."""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import unicodedata


JSON_LIMIT = 4 << 20


def digest(value):
    data = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def contract(req):
    return dict(generation=req["expected"], remoteId=req["intent"],
                attempt=req.get("commandAttempt") or req["batchAttempt"], timeoutSec=req.get("timeoutSec", 120),
                script=req["command"][1].removeprefix("./"), outputs=req.get("expectedOutputs", []))


def _key(path):
    return unicodedata.normalize("NFC", path.casefold())


def _valid_path(name):
    return (isinstance(name, str) and 0 < len(name) <= 500 and
            not re.search(r"[\\:\x00-\x1f]", name) and
            all(part and not part.startswith(".") and part == part.strip() and not part.endswith(".")
                for part in name.split("/")))


def declarations(items, script):
    if not isinstance(items, list) or len(items) > 16:
        raise ValueError("预期输出最多 16 个")
    seen = {_key(script)}
    for item in items:
        if not isinstance(item, dict) or set(item) != {"path", "check"} or item["check"] not in ("nonempty", "json"):
            raise ValueError("请选择非空文件或 JSON 检查")
        name = item["path"]
        if not _valid_path(name) or _key(name) in seen:
            raise ValueError("预期输出须为不重复的执行目录相对路径，且不能是脚本本身")
        seen.add(_key(name))
    return items


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400


def _member(root, name):
    if _linked(root.lstat()) or not root.is_dir():
        raise PermissionError("执行目录异常")
    current = root
    for part in name.split("/"):
        current = current / part
        if _linked(current.lstat()):
            raise PermissionError("不核验链接文件")
    return current


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink


def _stream_digest(handle, size, collect):
    sha = hashlib.sha256()
    body = bytearray() if collect and size <= JSON_LIMIT else None
    for chunk in iter(lambda: handle.read(1 << 20), b""):
        if handle.tell() > size:
            raise OSError("读取期间文件增长")
        sha.update(chunk)
        if body is not None:
            body.extend(chunk)
    return {"sha256": sha.hexdigest(), "bytes": size}, body


def _ordinary_member(root, name):
    path = _member(root, name)
    before = path.lstat()
    if _linked(before) or not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise PermissionError("仅核验独立普通文件")
    return path, before


def _read(root, name, *, collect=False):
    path, before = _ordinary_member(root, name)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        if _stamp(os.fstat(handle.fileno())) != _stamp(before):
            raise OSError("文件已替换")
        evidence = _stream_digest(handle, before.st_size, collect)
        if handle.tell() != before.st_size or _stamp(_member(root, name).lstat()) != _stamp(before):
            raise OSError("读取期间文件已改变")
    return evidence


def _reject_constant(value):
    raise ValueError("非标准 JSON 数值")


def _inspect(root, item, *, validate=False):
    parse = validate and item["check"] == "json"
    try:
        info, body = _read(root, item["path"], collect=parse)
    except FileNotFoundError:
        return {"state": "missing"}
    except OSError:
        return {"state": "unavailable"}
    if not info["bytes"]:
        info["state"] = "empty"
    elif parse:
        try:
            if body is None:
                info["state"] = "unavailable"
            else:
                json.loads(body, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            info["state"] = "invalid"
    return info


def _inputs(root, excluded):
    files = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root).as_posix()
        if rel in excluded:
            continue
        info = path.lstat()
        if _linked(info):
            raise PermissionError("输入目录含链接")
        if not stat.S_ISDIR(info.st_mode):
            files[rel] = _read(root, rel)[0]["sha256"]
    return files


def capture(path, req):
    """Compute the input digest and old output versions before starting the script."""
    root = path / "files"
    if _linked(root.lstat()) or not root.is_dir():
        raise PermissionError("执行目录异常")
    script = req["command"][1].removeprefix("./")
    items = declarations(req.get("expectedOutputs", []), script)
    receipt = json.loads((path / "receipt.json").read_bytes())
    synced = {_key(name) for name in receipt["files"]}
    if any(_key(item["path"]) in synced for item in items):
        raise ValueError("预期输出不能覆盖同步输入，请更换输出路径")
    host = socket.gethostname()
    if receipt.get("host", host) != host:
        raise ValueError("工程副本所属主机已改变")
    files = _inputs(root, {row["path"] for row in items})
    if script not in files:
        raise ValueError("执行脚本不在副本中")
    outputs = [{**row, "before": _inspect(root, row)} for row in items]
    snapshot = dict(contract(req),
                host=host, cwd=root.resolve().as_posix(),
                inputsSha256=digest(files), inputCount=len(files), scriptSha256=files[script],
                outputs=outputs)
    return snapshot, tuple(files)


def _compare(root, item):
    before = item["before"]
    current = _inspect(root, item, validate=True)
    state = current.get("state")
    if before.get("state") == "unavailable":
        state = "unavailable"
    elif not state:
        if before.get("sha256") == current["sha256"]:
            state = "unchanged"
        else:
            state = "updated" if "sha256" in before else "new"
    return dict(item, **{key: value for key, value in current.items() if key != "state"},
                beforeSha256=before.get("sha256"), state=state, valid=state in ("updated", "new"))


def _outcome(outputs, exit_code, stable):
    if not outputs:
        return "unverified", "未声明预期输出，请人工核对。"
    if type(exit_code) is not int or exit_code != 0:
        return "failed", "脚本未正常退出，保留已有文件供核查。"
    if not stable:
        return "failed", "输入或执行目录发生变化，无法确认结果版本。"
    if not all(row["valid"] for row in outputs):
        return "failed", "部分预期输出缺失、未更新或未通过检查。"
    return "verified", "已核验本轮声明的输出文件。"


def finish(path, before, names, exit_code):
    root = path / "files"
    outputs = [_compare(root, item) for item in before["outputs"]]
    stable = None
    if outputs:
        try:
            inputs = {name: _read(root, name)[0]["sha256"] for name in names}
            stable = root.resolve().as_posix() == before["cwd"] and digest(inputs) == before["inputsSha256"]
        except OSError:
            stable = False
    status, reason = _outcome(outputs, exit_code, stable)
    proof = dict(before, outputs=outputs, exitCode=exit_code, inputsStable=stable, status=status, reason=reason)
    return dict(proof, evidenceSha256=digest(proof))


def recovered_contract(args, status):
    """Old clients did not retain the last completed batch on the local machine."""
    proof = status.get("verification")
    rows = proof.get("outputs") if isinstance(proof, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return None
    return dict(remoteId=args["intent"], generation=args["expected"], attempt=status.get("attempt"),
                timeoutSec=proof.get("timeoutSec"),
                script=args["batchScript"], outputs=[dict(path=r.get("path"), check=r.get("check")) for r in rows])


def _sha(value):
    return isinstance(value, str) and bool(re.fullmatch("[a-f0-9]{64}", value))


def _consistent(row):
    state, old = row["state"], row["before"]
    if not isinstance(old, dict) or row["valid"] is not (state in ("new", "updated")):
        return False
    if row.get("beforeSha256") != old.get("sha256"):
        return False
    if state == "missing":
        return "bytes" not in row and "sha256" not in row
    if state == "unavailable":
        return True
    return _consistent_file(row, old, state)


def _file_digest(row):
    return type(row.get("bytes")) is int and row["bytes"] >= 0 and _sha(row.get("sha256"))


def _consistent_file(row, old, state):
    if not _file_digest(row):
        return False
    if state == "empty":
        return row["bytes"] == 0 and row["sha256"] == hashlib.sha256(b"").hexdigest()
    if row["bytes"] <= 0:
        return False
    if state == "invalid":
        return row["check"] == "json"
    return _consistent_change(row, old, state)


def _consistent_change(row, old, state):
    if state == "new":
        return old == {"state": "missing"}
    if not _file_digest(old):
        return False
    return state == ("updated" if row["sha256"] != old["sha256"] else "unchanged")


def _execution_directory(proof):
    cwd = proof.get("cwd")
    return (isinstance(cwd, str) and re.match(r"^(?:[A-Za-z]:)?/", cwd)
            and ".." not in cwd.split("/") and cwd.endswith("/sciauto-r3-" + proof["remoteId"] + "/files"))


def _consistent_scope(proof):
    host = proof.get("host")
    return (isinstance(host, str) and bool(host.strip()) and _execution_directory(proof)
            and type(proof.get("generation")) is int and type(proof.get("inputCount")) is int
            and proof["inputCount"] > 0 and _sha(proof.get("inputsSha256")) and _sha(proof.get("scriptSha256")))


def _matches_attempt(proof, identity, exit_code):
    if type(exit_code) is not int or type(proof.get("exitCode")) is not int or proof["exitCode"] != exit_code:
        return False
    return all(proof.get(k) == v for k, v in identity.items() if k != "outputs")


def _matches_outputs(proof, expected):
    rows = proof["outputs"]
    if not isinstance(rows, list) or not all(_consistent(row) for row in rows):
        return False
    if rows and type(proof["inputsStable"]) is not bool:
        return False
    declared = [{"path": r["path"], "check": r["check"]} for r in rows]
    declarations(declared, proof["script"])
    outcome = _outcome(rows, proof["exitCode"], proof["inputsStable"])
    return declared == expected and outcome == (proof["status"], proof["reason"])


def _bound_receipt(proof, identity, exit_code):
    checksum = digest({k: v for k, v in proof.items() if k != "evidenceSha256"})
    return (proof.get("evidenceSha256") == checksum and _matches_attempt(proof, identity, exit_code)
            and _consistent_scope(proof))


def valid(proof, identity, exit_code):
    """Validate the wire receipt against the locally reserved contract, even after restart."""
    if not identity or not isinstance(proof, dict):
        return False
    try:
        return _bound_receipt(proof, identity, exit_code) and _matches_outputs(proof, identity["outputs"])
    except (TypeError, KeyError, ValueError):
        return False
