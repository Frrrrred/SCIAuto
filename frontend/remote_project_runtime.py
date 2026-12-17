"""Portable SCIAuto SSH peer. Runs once inside the selected account's home."""
import base64
from contextlib import closing, contextmanager
import csv
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import stat
import sqlite3
import subprocess
import sys
import tempfile
import time

LIMIT = 16 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def member(root, name):
    parts = name.split("/")
    require(not any(part in ("", ".", "..") for part in parts), "invalid member")
    require(not any(ch in name for ch in ("\\", "\x00", ":")), "invalid member")
    require(parts[0].casefold() != ".sciauto", "reserved member")
    return root.joinpath(*parts)


def unpack(root, req):
    root.mkdir()
    for name in req["manifest"]["directories"]:
        member(root, name).mkdir(parents=True, exist_ok=True)
    hashes = {}
    total = 0
    for name, content in sorted(req["files"].items()):
        data = base64.b64decode(content, validate=True)
        total += len(data)
        require(total <= LIMIT, "project too large")
        path = member(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as handle:
            handle.write(data)
        hashes[name] = digest(path.read_bytes())
    return hashes


def initialize(stage, req, owner):
    if req["op"]=="block-finish":
        import remote_blocks
        hashes=remote_blocks.assemble(stage/"files",req,member)
    else:
        hashes = unpack(stage/"files", req)
    records = encoded(req["manifest"])
    (stage/"project.json").write_bytes(records)
    proof = {"source": req["manifest"]["source"], "title": req["manifest"]["title"],
             "files": hashes, "recordsSha256": digest((stage/"project.json").read_bytes()),
             "host": socket.gethostname()}
    with closing(sqlite3.connect(str(stage/"access.sqlite3"))) as db, db:
        db.execute("CREATE TABLE access(owner TEXT NOT NULL,reader TEXT, generation INTEGER NOT NULL)")
        db.execute("INSERT INTO access VALUES(?,NULL,0)", (owner,))
    (stage/"receipt.json").write_bytes(encoded(proof))
    return proof


def checked_dir(path):
    if path.is_symlink() or not path.is_dir():
        raise PermissionError("project unavailable")


class GrantDenied(PermissionError):
    def __init__(self, generation):
        super().__init__("project credential denied")
        self.generation = generation


def role(row, credential):
    if hmac.compare_digest(row[0], credential):
        return "owner"
    if row[1] and hmac.compare_digest(row[1], credential):
        return "reader"
    raise GrantDenied(row[2])


def file_hash(path):
    hashed=hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""):
            hashed.update(block)
    return hashed.hexdigest()


def verify_copy(path, manifest, proof):
    records = json.loads((path/"project.json").read_text("ascii"))
    require(records == manifest, "project records changed")
    folder = path/"files"
    members = list(folder.rglob("*"))
    require(not any(p.is_symlink() for p in members), "unexpected link")
    directories = sorted(p.relative_to(folder).as_posix() for p in members if p.is_dir())
    require(directories == sorted(manifest["directories"]), "project directories changed")
    hashes = {p.relative_to(folder).as_posix(): file_hash(p) for p in members if p.is_file()}
    require(hashes == proof["files"], "project files changed")


def migration(path, req, owner):
    with tempfile.TemporaryDirectory(dir=str(path.parent), prefix=".sciauto-stage-") as tmp:
        stage = Path(tmp)/"project"
        stage.mkdir(mode=0o700)
        proof = initialize(stage, req, owner)
        if not path.exists():
            try:
                stage.rename(path)
            except OSError:
                if not path.is_dir():
                    raise
        checked_dir(path)
        with closing(database(path)) as db:
            owner_only(role(access(db), owner))
        require((path/"receipt.json").read_bytes() == encoded(proof), "migration intent conflict")
        verify_copy(path, req["manifest"], proof)
        return dict(proof, directory=str(path), **archive_details(path))


def database(path):
    return sqlite3.connect((path/"access.sqlite3").as_uri()+"?mode=rw", uri=True)


def access(db):
    return db.execute("SELECT owner,reader,generation FROM access").fetchone()


def owner_only(current):
    if current != "owner":
        raise PermissionError("owner required")


def result_file(path):
    return path/"result.json"


def calculate(path):
    raw = (path/"files"/"counts.csv").read_bytes()
    proof = json.loads((path/"receipt.json").read_text("ascii"))
    checksum = digest(raw)
    require(checksum == proof["files"]["counts.csv"], "input changed")
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    require(rows.fieldnames and rows.fieldnames.count("count") == 1, "expected count column")
    values = [int(row["count"]) for row in rows]
    require(bool(values), "no data rows")
    total = sum(values)
    return {"statistics": {"rows": len(values), "total": total, "mean": total/len(values),
                           "minimum": min(values), "maximum": max(values)},
            "inputSha256": checksum, "source": proof["source"], "host": socket.gethostname(),
            "pid": os.getpid(), "platform": sys.platform, "task": "integer-count-summary-v1"}


def publish_result(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".sciauto-result-", delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read_result(path):
    raw = result_file(path).read_bytes()
    return {"name": "result.json", "sha256": digest(raw), "bytes": len(raw),
            "data": base64.b64encode(raw).decode("ascii")}


def change_access(db, req, current):
    new = None
    if req["op"] == "grant":
        new = req["reader"]
        require(bool(re.fullmatch("[a-f0-9]{64}", new)), "invalid reader")
    if current[1] == new:
        require(current[2] in (req["expected"], req["expected"]+1), "stale generation")
    else:
        require(current[2] == req["expected"], "stale generation")
        db.execute("UPDATE access SET reader=?,generation=generation+1", (new,))
    return {"generation": access(db)[2], "reader": new is not None}


def list_artifacts(path: Path) -> dict:
    items = []
    for base_rel in ("files", "."):
        folder = path / base_rel if base_rel != "." else path
        if not folder.is_dir() or folder.is_symlink():
            continue
        iterator = folder.rglob("*") if base_rel == "files" else folder.iterdir()
        for entry in sorted(iterator):
            if entry.is_symlink() or not entry.is_file():
                continue
            rel = entry.relative_to(path).as_posix()
            if rel in ("access.sqlite3", "project.json", "receipt.json") or rel.startswith(".sciauto"):
                continue
            st = entry.stat()
            items.append({"path": rel, "name": entry.name, "bytes": st.st_size})
    return {"artifacts": items, **archive_details(path)}


def download_artifact(path: Path, rel_path: str) -> dict:
    clean = str(rel_path or "").replace("\\", "/").strip("/")
    parts = [p for p in clean.split("/") if p]
    require(bool(parts) and not any(p in (".", "..") or p.startswith(".sciauto") for p in parts), "invalid artifact path")
    require(clean not in ("access.sqlite3", "project.json", "receipt.json"), "protected artifact")
    target = path.joinpath(*parts)
    require(target.resolve().is_relative_to(path.resolve()) and not target.is_symlink() and target.is_file(), "artifact not found")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(target, flags), "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "artifact must be regular file")
        raw = stream.read(LIMIT + 1)
    require(len(raw) <= LIMIT, "artifact exceeds transfer limit")
    return {
        "name": target.name,
        "path": clean,
        "sha256": digest(raw),
        "bytes": len(raw),
        "data": base64.b64encode(raw).decode("ascii"),
    }


def run_command_task(path: Path, req: dict) -> dict:
    if req.get("batchScript"):
        import remote_batch
        return remote_batch.workstation(path,req)
    raw_cmd = req.get("command")
    if isinstance(raw_cmd, str):
        argv = shlex.split(raw_cmd.strip())
    elif isinstance(raw_cmd, list) and all(isinstance(x, str) and x.strip() for x in raw_cmd):
        argv = [x for x in raw_cmd]
    else:
        raise ValueError("invalid remote command")
    require(1 <= len(argv) <= 64, "command argument count out of range")
    timeout_s = max(1, min(int(req.get("timeoutSec") or 120), 3600))
    workdir = path / "files"
    workdir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    # The peer may have booted as `python` on a host without a python3 alias.
    # Keep the requested command in the receipt for the caller's exact-match check.
    launch_argv = argv
    if argv[0] == "python3" and sys.executable:
        binary = shutil.which("python3")
        # WindowsApps may supply a Store alias without an installed interpreter.
        if not binary or (os.name == "nt" and Path(binary).parent.name.casefold() == "windowsapps"):
            launch_argv = [sys.executable, *argv[1:]]
    proc = subprocess.run(
        launch_argv,
        cwd=str(workdir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    files_after = sorted(
        p.relative_to(workdir).as_posix()
        for p in workdir.rglob("*")
        if p.is_file() and not p.is_symlink()
    )
    out_summary = {
        "command": argv,
        "exitCode": proc.returncode,
        "stdout": proc.stdout[-65536:],
        "stderr": proc.stderr[-65536:],
        "durationMs": elapsed_ms,
        "artifacts": files_after[:200],
        "host": socket.gethostname(),
    }
    return out_summary


def settle_workstation_results(db, path, generation):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='task_publications'").fetchone():
        return
    for claim, name, saved_generation, data in db.execute(
            "SELECT claim,name,generation,data FROM task_publications ORDER BY rowid").fetchall():
        require(name in ("result.json", "last-command-result.json"), "invalid pending result")
        target = path / name
        already_visible = target.is_file() and target.read_bytes() == data
        publish = saved_generation == generation
        state = "published" if publish or already_visible else "withheld"
        db.execute("UPDATE task_claims SET state=? WHERE id=?", (state, claim))
        if publish and not already_visible:
            publish_result(target, data)
        db.execute("DELETE FROM task_publications WHERE claim=?", (claim,))


@contextmanager
def workstation_lock(path):
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path/".sciauto-workstation.lock", flags, 0o600), "r+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError) as exc:
            raise ValueError("workstation task already running") from exc
        yield


_ARCHIVE_REASON = "旧调度作业仅供查阅，请取回已有结果，另建副本后再计算。"


def archive_details(path):
    # This directory may belong to an unfinished job on another machine.
    if os.path.lexists(path / ".sciauto-gpu"):
        return {"archived": True, "reason": _ARCHIVE_REASON}
    return {}


def command_receipt(db, path, req, generation):
    """Only recover a published receipt for this owner, copy and exact attempt."""
    require(req.get("expected") == generation, "stale generation")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='task_claims'").fetchone():
        return None
    row = db.execute("SELECT operation FROM task_claims WHERE id=? AND generation=? AND state='published'",
                     (req["checkAttempt"], generation)).fetchone()
    if not row:
        return None
    try:
        name = "last-command-result.json"
        if not stat.S_ISREG((path / name).lstat().st_mode):
            return None
        result = download_artifact(path, name)
        if row[0] == "run-command:" + result["sha256"]:
            data = json.loads(base64.b64decode(result["data"]))
            return {k:data[k] for k in ("commandAttempt", "command", "timeoutSec", "exitCode", "verification",
                                        "host") if k in data}
    except (ValueError, KeyError, OSError, TypeError):
        return None


def _rejection(db, attempt, generation):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='task_claims'").fetchone():
        return None
    row = db.execute("SELECT operation FROM task_claims WHERE id=? AND generation=? AND state='not_started'",
                     (attempt, generation)).fetchone()
    return json.loads(row[0]) if row else None


def _execute_command(path, req, db, claim):
    if not ("commandAttempt" in req or "batchAttempt" in req):
        return run_command_task(path, req)
    import remote_verification
    try:
        before, names = remote_verification.capture(path, req)
    except (OSError, ValueError):
        # Only a failed pre-launch read can release the client's submission
        # fence. Transport errors or exceptions after launch stay unknown.
        rejection = remote_verification.contract(req)
        with db:
            db.execute("UPDATE task_claims SET state='not_started',operation=? WHERE id=? AND state='started'",
                       (encoded(rejection).decode("ascii"), claim))
        return {"notStarted": rejection}
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = access(db)
        if current[2] != req["expected"] or not hmac.compare_digest(current[0], digest(req["credential"].encode("ascii"))):
            raise GrantDenied(current[2])
        db.execute("UPDATE task_claims SET operation=? WHERE id=? AND state='started'",
                   ("preflight:" + encoded(before).decode("ascii"), claim))
    candidate = run_command_task(path, req)
    evidence = remote_verification.finish(path, before, names, candidate["exitCode"])
    candidate.update(verification=evidence, timeoutSec=req.get("timeoutSec", 120))
    if "commandAttempt" in req:
        candidate.update(commandAttempt=claim)
    else:
        candidate["checkpoint"]["verification"] = evidence
    return candidate


def _batch_evidence(db, status, generation):
    if not status.get("attempt") or status.get("running"):
        return
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='task_claims'").fetchone():
        return
    row = db.execute("SELECT operation FROM task_claims WHERE id=? AND state='published' AND generation=?",
                     (status["attempt"], generation)).fetchone()
    if row and row[0].startswith("batch:"):
        proof = json.loads(row[0][6:])
        if proof.get("exitCode") == status.get("exitCode"):
            status["verification"] = proof


def workstation_task(path, req, key):
    import workstation_policy
    import uuid
    command = req["op"] == "run-command"
    claim = uuid.uuid4().hex
    if "batchAttempt" in req:
        claim = req["batchAttempt"]
        require(command and req.get("batchScript") and isinstance(claim, str)
                and re.fullmatch("[a-f0-9]{32}", claim), "invalid batch attempt")
    if "commandAttempt" in req:
        claim = req["commandAttempt"]
        require(command and "batchScript" not in req and isinstance(claim, str)
                and re.fullmatch("[a-f0-9]{32}", claim) and req.get("timeoutSec") == 120,
                "invalid command attempt")
    artifact = path / "last-command-result.json" if command else result_file(path)
    with workstation_lock(path), closing(database(path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            current = access(db)
            owner_only(role(current, key))
            generation = current[2]
            require(req.get("expected", generation) == generation, "stale generation")
            require(not archive_details(path), _ARCHIVE_REASON)
            workstation_policy.require_workstation()
            db.execute("CREATE TABLE IF NOT EXISTS task_claims(id TEXT PRIMARY KEY, operation TEXT, generation INTEGER, state TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS task_publications(claim TEXT PRIMARY KEY, name TEXT, generation INTEGER, data BLOB)")
            settle_workstation_results(db, path, generation)
            require(not db.execute("SELECT 1 FROM task_claims WHERE id=?", (claim,)).fetchone(),
                    "command already submitted")
            db.execute("UPDATE task_claims SET state='unconfirmed' WHERE state='started'")
            db.execute("INSERT INTO task_claims VALUES(?,?,?,'started')", (claim, req["op"], generation))
        try:
            if command:
                candidate = _execute_command(path, req, db, claim)
                if "notStarted" in candidate:
                    return candidate
                raw = encoded(candidate) + b"\n"
            else:
                raw = artifact.read_bytes() if artifact.exists() else encoded(calculate(path)) + b"\n"
            with db:
                db.execute("BEGIN IMMEDIATE")
                current = access(db)
                authorized = generation == current[2] and hmac.compare_digest(current[0], key)
                if authorized:
                    if not command and artifact.exists():
                        raw = artifact.read_bytes()
                    if "commandAttempt" in req:
                        db.execute("UPDATE task_claims SET operation=? WHERE id=?", ("run-command:"+digest(raw), claim))
                    elif "batchAttempt" in req:
                        db.execute("UPDATE task_claims SET operation=? WHERE id=?",
                                   ("batch:" + encoded(candidate["verification"]).decode("ascii"), claim))
                    db.execute("INSERT INTO task_publications VALUES(?,?,?,?)", (claim,artifact.name,generation,raw))
                db.execute("UPDATE task_claims SET state=? WHERE id=?", ("ready" if authorized else "withheld", claim))
            if authorized:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    current = access(db)
                    settle_workstation_results(db, path, current[2])
                    authorized = current[2] == generation
        except Exception:
            with db:
                db.execute("UPDATE task_claims SET state='unconfirmed' WHERE id=? AND state='started'", (claim,))
            raise
        if not authorized:
            raise GrantDenied(current[2])
        if command:
            return candidate
        return {"name": artifact.name, "sha256": digest(raw), "bytes": len(raw), "result": json.loads(raw)}


def operate(path, req, key):
    checked_dir(path)
    if req["op"] in ("run", "run-command"):
        return workstation_task(path, req, key)
    with closing(database(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = access(db)
        subject = role(current, key)
        if req["op"] not in ("grant","revoke"):
            settle_workstation_results(db, path, current[2])
        if req["op"] == "read":
            return dict(read_result(path), generation=current[2], role=subject, credentialTag=key[:16])
        if req["op"] == "download-artifact":
            return dict(download_artifact(path, req.get("artifact", "")), generation=current[2], role=subject, credentialTag=key[:16])
        if req["op"] == "list-artifacts":
            listing = dict(list_artifacts(path), generation=current[2], role=subject, credentialTag=key[:16])
            if "checkAttempt" in req:
                owner_only(subject)
                listing["commandReceipt"] = command_receipt(db, path, req, current[2])
                rejection = _rejection(db, req["checkAttempt"], current[2])
                if rejection:
                    listing["notStarted"] = rejection
            return listing
        owner_only(subject)
        if req["op"]=="batch-progress":
            import remote_batch
            require(req["expected"]==current[2],"stale generation")
            status = remote_batch.progress(path,req["batchScript"])
            _batch_evidence(db, status, current[2])
            if archive_details(path):
                status.update(available=False, mode="archive", reason=_ARCHIVE_REASON)
            return status
        if req["op"] in ("storage-info","clear-cache"):
            import remote_blocks
            require(req["expected"]==current[2],"stale generation")
            return remote_blocks.storage(path,req,json.loads((path/"project.json").read_bytes())["source"])
        if req["op"]=="block-get":
            import remote_blocks
            return dict(remote_blocks.download(path,req,member),generation=current[2],role=subject,credentialTag=key[:16])
        require(req["op"] in ("grant", "revoke"), "unknown operation")
        return change_access(db, req, current)


def dispatch(home, req):
    require(bool(re.fullmatch("[0-9a-f]{32}", req["intent"])), "invalid project")
    require(bool(re.fullmatch("[0-9a-f]{64}", req["credential"])), "invalid credential")
    path = home/("sciauto-r3-"+req["intent"])
    key = digest(req["credential"].encode("ascii"))
    if req["op"] in ("block-plan","block-put"):
        import remote_blocks
        return remote_blocks.exchange(home,req)
    if req["op"] == "block-finish":
        import remote_blocks
        try:
            return migration(path, req, key)
        except remote_blocks.MissingBlock:
            return {"replan": True}
    if req["op"] == "migrate":
        return migration(path, req, key)
    return operate(path, req, key)


def _answer(raw,transfer=False):
    req={}
    try:
        require(len(raw) <= 2*LIMIT, "request too large")
        req = json.loads(raw.decode("utf8"))
        if transfer:
            require(req["op"] in ("block-plan","block-put","block-finish","block-get"),"not a transfer")
        reply = {"ok": dict(dispatch(Path.home(), req), intent=req["intent"])}
    except GrantDenied as exc:
        reply = {"error": "access-denied", "generation": exc.generation, "intent": req["intent"], "host": socket.gethostname(),
                 "credentialTag": digest(req["credential"].encode("ascii"))[:16]}
    except (ValueError, OSError, KeyError, sqlite3.Error, TypeError, subprocess.TimeoutExpired) as exc:
        reply = {"error": "invalid-project-or-task", "kind": type(exc).__name__}
        if isinstance(exc,ValueError) and (
            str(exc).startswith(("远端缓存", "仅允许在独立工作站", "旧调度作业"))
            or (isinstance(req,dict) and req.get("batchScript"))
        ):
            reply["detail"]=str(exc)[:400]
    return encoded(reply)


def main():
    os.umask(0o077)
    if sys.argv[1:]!=["--transfer"]:
        sys.stdout.buffer.write(_answer(sys.stdin.buffer.read(2*LIMIT+1)))
        return
    while raw:=sys.stdin.buffer.readline(2*LIMIT+2):
        if not raw.endswith(b"\n"):
            return
        sys.stdout.buffer.write(_answer(raw[:-1],True)+b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
