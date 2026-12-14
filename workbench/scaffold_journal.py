"""Recovery of whole-file publication for the two fixed scaffold handoffs."""
import json
import os
import re
from uuid import uuid4

from . import rule_files, scoped_handles as fs
from .event_log import host_control_write_scope, record_host_file_digest
from .project import Busy
from .scaffold_writer import stamp, version


def prefix_for(rel):
    return ".sciauto-vibe-" + ("process-" if rel == "Process.md" else "handoff-")


def signature(root, parent, txn, rel, old, new, lease):
    return {"format": 1, "root": rule_files.identity(os.fstat(root)), "parent": rule_files.identity(os.fstat(parent)),
            "directory": rule_files.identity(os.fstat(txn)), "target": rel, "original": old, "candidate": new,
            "authority": [lease.project, lease.sid, lease.generation] if lease else None}


def encode(data):
    return json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()


class Handoffs:
    def __init__(self, root, project, lease, dirs, stack, member):
        self.root, self.project, self.lease = root, project, lease
        self.dirs, self.stack, self.member = dirs, stack, member
        self.recoveries = {}
        self.originals = []

    def open_dir(self, path, expected=None):
        fd = self.stack.enter_context(rule_files.directory(self.root, path.split("/"), self.project))
        info = os.fstat(fd)
        if expected is not None and rule_files.identity(info) != expected:
            raise Busy("交接恢复目录已改变：" + path)
        if os.name != "nt" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
            raise PermissionError("交接恢复目录权限无效：" + path)
        self.dirs[path] = fd
        return fd

    def receipts(self, rel):
        control = self.dirs.get(".sciauto")
        if control is None:
            return {}
        prefix = prefix_for(rel)
        parent = rel.rpartition("/")[0]
        records = {}
        for name, flags in fs.entries(control):
            match = re.fullmatch("(" + re.escape(prefix) + "[0-9a-f]{32})\\.(prepared|complete)", name)
            if not match:
                continue
            if flags & (fs.DIRECTORY | fs.REPARSE):
                raise Busy("工程内交接登记无效：" + name)
            entry = self.member(control, name)
            if not entry or not re.fullmatch(b"[0-9a-f]{64}", entry[1]):
                raise Busy("工程内交接登记损坏：" + name)
            path = (parent + "/" + match[1]).lstrip("/")
            records.setdefault(path, {})[match[2]] = entry[1].decode()
        for path, proof in records.items():
            if not proof.get("prepared") or ("complete" in proof and proof["complete"] != proof["prepared"]):
                raise Busy("工程内交接登记不一致：" + path)
        return records

    def record(self, writer, path, digest, state):
        if self.dirs.get(".sciauto") is not None:
            name = path.rpartition("/")[2] + "." + state
            receipt = self.root / ".sciauto" / name
            data = digest.encode()
            with host_control_write_scope(receipt):
                writer.put(".sciauto", name, data)
                record_host_file_digest(receipt, stamp(data), data)
        elif state == "complete":
            writer.put(path, "complete", digest.encode())

    def inspect(self, rel, public):
        parent, _, leaf = rel.rpartition("/")
        fd = self.dirs[parent]
        prefix = prefix_for(rel)
        records = self.receipts(rel)
        expected_paths = {path for path, proof in records.items() if "complete" not in proof}
        if fd is None:
            if expected_paths:
                raise Busy("已登记交接目录缺失，请核对：" + "、".join(sorted(expected_paths)))
            return public
        original = public
        for name, flags in fs.entries(fd):
            if not re.fullmatch(re.escape(prefix) + "[0-9a-f]{32}", name):
                continue
            path = (parent + "/" + name).lstrip("/")
            if flags & fs.REPARSE or not flags & fs.DIRECTORY:
                raise Busy("交接恢复路径类型无效：" + path)
            proof = records.get(path)
            expected_paths.discard(path)
            txn = self.open_dir(path)
            intent = self.member(txn, "intent.json")
            backup = self.member(txn, "original")
            if proof and "complete" in proof:
                if (intent and stamp(intent[1]) == proof["complete"] and backup
                        and version(backup) == json.loads(intent[1]).get("original")):
                    self.originals.append(path + "/original")
                continue
            if not intent or (self.dirs.get(".sciauto") is not None and not proof):
                if proof or backup is not None or public is None:
                    raise Busy("发现未登记的交接原件，请核对：" + path)
                self.originals.append(path)
                continue
            if proof and proof["prepared"] != stamp(intent[1]):
                raise Busy("交接恢复记录摘要不符：" + path)
            if len(intent[1]) > 2048:
                raise Busy("交接恢复记录无效：" + path)
            record = json.loads(intent[1])
            old, new = record.get("original"), record.get("candidate")
            if record != signature(self.dirs[""], fd, txn, rel, old, new, self.lease):
                raise Busy("交接恢复记录身份不符：" + path)
            candidate = self.member(txn, "candidate")
            done = self.member(txn, "complete")
            if done:
                if self.dirs.get(".sciauto") is not None or done[1] != stamp(intent[1]).encode():
                    raise Busy("交接恢复完成标记无效：" + path)
                continue
            current = version(public)
            if (rel in self.recoveries or (backup is not None and version(backup) != old)
                    or (candidate is not None and version(candidate) != new)):
                raise Busy("交接事务内有其他版本，请核对：" + path)
            if backup is None and current == old and candidate is not None:
                state, previous = "prepared", public
            elif backup is not None and current is None and candidate is not None:
                state, previous = "claimed", backup
            elif backup is not None and current == new and candidate is None:
                state, previous = "published", backup
            else:
                raise Busy("已保全交接原件与当前版本，请核对：" + path)
            full = candidate[1] if candidate else public[1]
            if not previous or not full.startswith(previous[1]):
                raise Busy("待发布交接内容与原件不符：" + path)
            self.recoveries[rel] = (path, record, state, full)
            original = previous
        if expected_paths:
            raise Busy("已登记交接恢复目录缺失，请核对：" + "、".join(sorted(expected_paths)))
        return original

    def replace(self, writer, rel, original, full):
        parent, _, leaf = rel.rpartition("/")
        rec = self.recoveries.get(rel)
        if rec:
            path, record, state, saved = rec
            if full != saved:
                raise Busy("交接恢复内容有变：" + path)
        else:
            label = prefix_for(rel) + uuid4().hex
            path = (parent + "/" + label).lstrip("/")
            directory_id = writer.mkdir(parent, label, private=True)
            txn = self.open_dir(path, directory_id)
            old = version(original)
            candidate_id = writer.put(path, "candidate", full, (parent, leaf, old))
            record = signature(self.dirs[""], self.dirs[parent], txn, rel, old, [candidate_id, stamp(full)], self.lease)
            body = encode(record)
            writer.put(path, "intent.json", body)
            self.record(writer, path, stamp(body), "prepared")
            state = "prepared"
        try:
            if state == "prepared":
                writer.move(parent, leaf, path, "original", record["original"])
                state = "claimed"
            if state == "claimed":
                writer.move(path, "candidate", parent, leaf, record["candidate"])
            if version(self.member(self.dirs[path], "original")) != record["original"]:
                raise Busy("已认领的交接原件出现新的修改")
            if version(self.member(self.dirs[parent], leaf)) != record["candidate"]:
                raise Busy("交接目标已改变")
            digest = stamp(encode(record))
            self.record(writer, path, digest, "complete")
        except (OSError, Busy) as exc:
            raise Busy("交接写入中断，原件与当前版本已保全。恢复位置：" + path) from exc
        # The displaced file belonged to the user. Preserve it as a named original.
        # An editor may still hold that inode; successful publication does not own it.
        self.originals.append(path + "/original")
        return record["candidate"][0]
