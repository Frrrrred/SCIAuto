"""One optional position map per project user. Never restore executable or SQLite state."""
import hashlib
import json
import re
from time import time
from uuid import uuid4

import local_semantic_compare as compare
from workbench import dag_receipts, turns, workflow_recompute as runs


LIFETIME_MS = 86_400_000
_SCHEMA = """CREATE TABLE IF NOT EXISTS semantic_recovery(
    actor TEXT PRIMARY KEY, token TEXT NOT NULL, binding TEXT NOT NULL, expires INTEGER NOT NULL,
    mapping TEXT NOT NULL, positions BLOB NOT NULL, checksum TEXT NOT NULL)"""
_MISSING = "恢复记录已过期、损坏或不属于本次核对，请刷新进度。"


def _now():
    return int(time()*1000)


def _token(value):
    return isinstance(value,str) and re.fullmatch("[0-9a-f]{32}",value)


def _checksum(meta, packed):
    return dag_receipts.digest([meta,hashlib.sha256(packed).hexdigest()])


def _mapping(keys, columns):
    return json.dumps([columns.index(keys[r]) if r in keys else None for r in compare.ROLES])


def _keys(mapping, columns):
    indexes = json.loads(mapping)
    keys = {role:columns[i] for role,i in zip(compare.ROLES,indexes,strict=True)
            if type(i) is int and 0<=i<len(columns)}
    if "id" not in keys or len(set(keys.values()))!=len(keys) or _mapping(keys,columns)!=mapping:
        raise ValueError("Invalid column positions")
    return keys


def validate(args):
    if args.get("confirmed") is not True or "expectedId" not in args or args["intent"] not in ("save","forget"):
        raise runs.conflict("请单独确认保存或清除恢复记录。")
    saving = args["intent"]=="save"
    if ((saving and not _token(args.get("checkpointId"))) or
        (not saving and (args.get("checkpointId") is not None or not _token(args["expectedId"]))) or
        any(k in args for k in ("requestId","resumeId","restartId","discardId","keys","temporaryIndex"))):
        raise runs.conflict("请单独确认本次恢复记录操作。")


class Slot:
    """Allow cleanup even if a workflow or its archive is no longer available."""
    def __init__(self, project, lease):
        self.actor = dag_receipts.digest(["semantic-slot-v1",project.id,lease.sid])

    def token(self, db):
        if turns.exists(db,"semantic_recovery"):
            row = db.execute("""SELECT token,checksum,rowid FROM semantic_recovery
                                WHERE actor=?""",(self.actor,)).fetchone()
            if row:
                if _token(row[0]):
                    return row[0]
                # An invalid token can never resume. Still require review of
                # this particular record before replacing or removing it.
                return dag_receipts.digest(["damaged-slot",self.actor,repr(tuple(row))])[:32]

    def forget(self, db, args):
        token = args.get("expectedId")
        if args.get("confirmed") is not True or not _token(token) or self.token(db)!=token:
            raise runs.conflict("请刷新后重新确认需要清除的记录。")
        db.execute("DELETE FROM semantic_recovery WHERE actor=?",(self.actor,))
        return token


class Recovery(Slot):
    def __init__(self, project, lease, owner, archive, output):
        super().__init__(project,lease)
        self.binding = dag_receipts.digest(["semantic-pairs-v1",project.control_key,owner,archive,
                                            output["beforeSha256"],output["afterSha256"]])
        self.writable = lease.role in ("owner","editor")

    def _load(self, db, columns):
        row = db.execute("""SELECT token,binding,expires,mapping,positions,checksum
            FROM semantic_recovery WHERE actor=? AND binding=? AND length(positions) BETWEEN 4 AND ?
            AND length(mapping)<128""",(self.actor,self.binding,4*compare.MAX_SAVED_ROWS)).fetchone()
        if not row:
            return None
        token,binding,expires,mapping,packed,checksum = row
        if not _token(token) or type(expires) is not int or not 0<expires-_now()<=LIFETIME_MS:
            return None
        if not isinstance(packed,bytes) or len(packed)%4 or not isinstance(mapping,str):
            return None
        if checksum!=_checksum((token,binding,expires,mapping),packed):
            return None
        try:
            keys = _keys(mapping,columns)
        except (ValueError,TypeError):
            return None
        return dict(id=token,stage="matching",rows=len(packed)//4,keys=keys,temporaryIndex=True,
                    remainingMs=max(0,expires-_now())), packed, checksum

    def describe(self, db, table):
        if self.writable:
            table["canSaveCheckpoint"] = True
        token = self.token(db)
        if not _token(token):
            return
        table["slotId"] = token
        loaded = self._load(db, table["columns"])
        if loaded:
            table["recovery"] = loaded[0]

    def restart(self, db, args, columns):
        loaded = self._load(db,columns) if self.token(db)==args["restartId"] else None
        if not loaded or loaded[0]["keys"]!=compare.canonical(args.get("keys")):
            raise runs.conflict(_MISSING)
        self._restart_checksum = loaded[2]
        return loaded[1]

    def confirm(self, db, token):
        current = db.execute("""SELECT rowid,expires,mapping,checksum,length(positions) FROM semantic_recovery
            WHERE actor=? AND token=? AND binding=?""",(self.actor,token,self.binding)).fetchone()
        if not current:
            raise runs.conflict(_MISSING)
        rowid,expires,mapping,checksum,size = current
        if (checksum!=self._restart_checksum or type(expires) is not int or not 0<expires-_now()<=LIFETIME_MS
                or not isinstance(mapping,str) or not 0<size<=4*compare.MAX_SAVED_ROWS):
            raise runs.conflict(_MISSING)
        # The read transaction was released during the scan. Recheck the actual
        # bytes, not just the token, without materialising another large BLOB.
        digest = hashlib.sha256()
        with db.blobopen("semantic_recovery","positions",rowid,readonly=True) as blob:
            while part := blob.read(256*1024):
                digest.update(part)
        if dag_receipts.digest([(token,self.binding,expires,mapping),digest.hexdigest()])!=checksum:
            raise runs.conflict(_MISSING)

    def change(self, db, args, snapshot):
        if args["intent"]=="forget":
            self.forget(db,args)
            return None
        if self.token(db)!=args["expectedId"]:
            raise runs.conflict("恢复记录已变化，请刷新后重新确认。")
        keys,columns,packed = snapshot
        token = uuid4().hex
        meta = (token,self.binding,_now()+LIFETIME_MS,_mapping(keys,columns))
        db.execute(_SCHEMA)
        db.execute("""INSERT OR REPLACE INTO semantic_recovery
                      (actor,token,binding,expires,mapping,positions,checksum) VALUES(?,?,?,?,?,?,?)""",
                   (self.actor,*meta,packed,_checksum(meta,packed)))
        return token
