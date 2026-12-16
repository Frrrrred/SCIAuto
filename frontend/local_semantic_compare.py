"""Read-only pairing of archived CSV/TSV observations by explicitly chosen text keys."""
from array import array
from contextlib import closing, contextmanager
from copy import deepcopy
from itertools import islice
from operator import itemgetter
import csv
import hashlib
import io
import sqlite3
import secrets
import struct
import sys
import zipfile

from local_recompute_compare import MAX_TABLE_BYTES, _records, _stream, _difference, unit_columns


SAMPLES = 40
BATCH_ROWS = 1024
BATCH_BYTES = 1 << 20
INDEX_PAGES = 32768  # 128 MiB, private in-memory database. No persistent copy of either input.
TEMP_INDEX_PAGES = 65536  # 256 MiB maximum for a single, explicitly requested temporary index.
ROLES = ("id", "group", "time")
MAX_SAVED_ROWS = 4_194_304  # Four bytes per processed row, 16 MiB per checkpoint.


class Incomplete(ValueError):
    pass


def _fields(before, after):
    old, new = set(before), set(after)
    return dict(columns=[name for name in before if name in new],
                addedColumns=[name for name in after if name not in old],
                removedColumns=[name for name in before if name not in new])


def canonical(keys):
    if not isinstance(keys, dict):
        return keys
    return {k:v for k,v in keys.items() if k not in ("group","time") or v != ""}


def _roles(keys, columns):
    if not isinstance(keys, dict) or set(keys).difference(ROLES):
        raise Incomplete("请选择样本 ID，可同时指定分组和时间点。")
    selected = {role:keys[role] for role in ROLES if role in keys}
    if "id" not in selected or any(name not in columns for name in selected.values()):
        raise Incomplete("样本 ID 及所选字段必须同时存在于两份表格。")
    if len(set(selected.values())) != len(selected):
        raise Incomplete("样本 ID、分组、时间点必须对应不同的字段。")
    return selected


def _rows(data, sep, side):
    try:
        with (data.text() if isinstance(data, Snapshot) else _stream(data)) as stream:
            yield from _records(stream, sep)
    except (csv.Error, ValueError) as exc:
        raise Incomplete(f"{side}的编码、表头或数据格式无效，或记录超出长度上限。") from exc


def _indexed(rows, fields, keys, columns, side):
    indexes = itemgetter(*(fields.index(name) for name in keys.values()))
    metrics = [fields.index(name) for name in columns]
    take = itemgetter(*metrics) if metrics else None
    for pos, row in enumerate(rows, 1):
        key = (indexes(row),) if len(keys)==1 else indexes(row)
        for item in key:
            if not item.strip():
                raise Incomplete(f"{side}第 {pos} 条数据的匹配字段为空，请先核对原始记录。")
            if len(item) > 256:
                raise Incomplete(f"{side}第 {pos} 条数据的匹配字段超过 256 字符，未截断配对。")
        # _stream rejects NUL before CSV parsing. BLOB keys preserve all characters
        # and field boundaries, even for quotes, Unicode and empty metric values.
        values = take(row) if take else ""
        yield pos, "\0".join(key).encode(), ("\0".join(values) if len(metrics)>1 else values).encode()


def _unpack(blob):
    return blob.decode().split("\0")


def _batches(rows):
    batch, size = [], 0
    for pos, key, values in rows:
        width = len(key) + len(values)
        if batch and (len(batch) >= BATCH_ROWS or size + width > BATCH_BYTES):
            yield batch
            batch, size = [], 0
        batch.append((key,pos,values))
        size += width
    if batch:
        yield batch


def _duplicate(side, pos, first):
    return Incomplete(f"{side}第 {first}、{pos} 条数据的匹配键重复。请核对分组、时间点或重复测量。")


class _PrivateRows:
    """SQLite holds random lookup addresses and row numbers. Only raw keys prove equality."""
    def __init__(self, restart=None):
        self.secret = secrets.token_bytes(32)
        self.buffer = bytearray()
        self.offsets = array("I",[0])
        self.restart = restart

    def token(self,key):
        address = hashlib.blake2b(key, key=self.secret, digest_size=8).digest()
        return int.from_bytes(address, "little", signed=True)

    def pack(self,batch):
        packed = []
        for key,pos,values in batch:
            self.buffer.extend(struct.pack(">H",len(key)))
            self.buffer.extend(key)
            self.buffer.extend(values)
            self.offsets.append(len(self.buffer))
            packed.append((self.token(key),pos))
        return packed

    def read(self,old,raw=None):
        start,end = self.offsets[old-1],self.offsets[old]
        width, = struct.unpack_from(">H",self.buffer,start)
        mid = start+2+width
        if raw is None:
            return bytes(self.buffer[start+2:mid])
        if self.buffer[start+2:mid] != raw:
            raise Incomplete("索引行号与原始样本不符，已停止对比。")
        return bytes(self.buffer[mid:end])

    def replay(self, raw, pos, seen):
        old = self.restart[pos-1]
        if pos == len(self.restart):
            self.restart = None
        if not old:
            return None
        if old > len(seen) or seen[old-1]:
            raise Incomplete("保存的行号重复或超出旧表范围，请重新核对。")
        values = self.read(old, raw)
        seen[old-1] = pos
        return old, values


def _index(db, rows, private=None):
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute("PRAGMA page_size=4096")
    if private:
        # Reserve space for the six-byte-per-row directory outside SQLite.
        db.execute("PRAGMA cache_size=-10240")
    db.execute(f"PRAGMA max_page_count={TEMP_INDEX_PAGES if private else INDEX_PAGES}")
    if private:
        db.execute("CREATE TABLE items(k INTEGER PRIMARY KEY,old INTEGER NOT NULL)")
        insert = "INSERT OR IGNORE INTO items VALUES(?,?)"
    else:
        db.execute("CREATE TABLE items(k BLOB PRIMARY KEY,old INTEGER,vals BLOB) WITHOUT ROWID")
        insert = "INSERT OR IGNORE INTO items VALUES(?,?,?)"
    count = 0
    yield "indexing", count
    for batch in _batches(rows):
        if private:
            batch = private.pack(batch)
        inserted = db.executemany(insert,batch)
        if inserted.rowcount != len(batch):
            _check_batch(db,batch,private)
        count += len(batch)
        yield "indexing", count
    return count


def _check_batch(db, batch, private=None):
    # Resolve the first duplicate in input order, including one from an earlier batch.
    for key, pos, *_ in batch:
        first, = db.execute("SELECT old FROM items WHERE k=?", (key,)).fetchone()
        if first != pos:
            if private:
                private.read(first, private.read(pos))
            raise _duplicate("旧表",pos,first)
    raise Incomplete("旧表索引记录数不符，请重新核对。")


def _positions(db, count, temporary):
    # One uint32 per old row replaces random page rewrites on every match.
    # Charge this allocation against the memory index rather than expanding it.
    seen = array("I", [0])
    if not temporary:
        pages = INDEX_PAGES - (count * seen.itemsize + 4095) // 4096
        if pages <= db.execute("PRAGMA page_count").fetchone()[0]:
            # Near the limit, reuse each matched row's existing position column.
            return None
        db.execute(f"PRAGMA max_page_count={pages}")
    return seen * count


def _match(db, raw, pos, index):
    private, seen = index
    key = private.token(raw) if private else raw
    lookup = "SELECT old FROM items WHERE k=?" if private else "SELECT old,vals FROM items WHERE k=?"
    prior = db.execute(lookup, (key,)).fetchone()
    if not prior:
        # Negative positions mark new-only keys, which also have to be unique.
        db.execute("INSERT INTO items(k,old) VALUES(?,?)", (key,-pos))
        return None
    old = prior[0]
    if old < 0:
        if private:
            # New-only keys have no retained raw row to confirm equality.
            raise Incomplete(f"新表第 {-old}、{pos} 条数据的匹配键重复或临时索引地址冲突。请核对原始键，或改用内存模式复核。")
        raise _duplicate("新表", pos, -old)
    values = private.read(old, raw) if private else prior[1]
    if seen is None:
        db.execute("UPDATE items SET old=?, vals=NULL WHERE k=?", (-pos,key))
        return old, values
    if seen[old-1]:
        raise _duplicate("新表", pos, seen[old-1])
    seen[old-1] = pos
    return old, values


def _removed(db, private, seen, count):
    if not count:
        return []
    if seen is None:
        rows = db.execute("SELECT old,k FROM items WHERE old>0 ORDER BY old LIMIT ?", (SAMPLES,))
        return [dict(row=pos,key=_unpack(key)) for pos,key in rows]
    missing = list(islice((i for i,n in enumerate(seen,1) if not n), SAMPLES))
    if private:
        return [dict(row=pos,key=_unpack(private.read(pos))) for pos in missing]
    q = ",".join("?" for _ in missing)
    rows = db.execute(f"SELECT old,k FROM items WHERE old IN ({q}) ORDER BY old", missing)
    return [dict(row=pos,key=_unpack(key)) for pos,key in rows]


def _cells(out, columns, key, left, right, units):
    old, previous = left
    pos, values = right
    changes = out["changes"]
    out["matchedRows"] += 1
    out["movedRows"] += int(old != pos)
    if previous == values:
        return
    out["changedRows"] += 1
    before, after = _unpack(previous), _unpack(values)
    if any(before[i] != after[i] for i in units):
        raise Incomplete(f"旧表第 {old} 条和新表第 {pos} 条记录的单位不同，请人工核对后再比较。")
    for name, a, b in zip(columns, before, after, strict=True):
        if a != b:
            out["changedCells"] += 1
            if len(changes) < SAMPLES and max(len(a), len(b)) <= 256:
                changes.append(dict(key=_unpack(key), column=name, beforeRow=old, afterRow=pos,
                                    **_difference(a, b)))


def _paired(db, first, second, columns, private=None, cursor=None):
    units = unit_columns(columns)
    count = yield from _index(db, first, private)
    out = dict(beforeRows=count, afterRows=0, matchedRows=0, movedRows=0, comparedColumns=len(columns),
               changedCells=0, changedRows=0, changes=[], added=[])
    index = private, _positions(db, out["beforeRows"], private is not None)
    if cursor is not None and private:
        cursor.seen = index[1]
    yield "matching", 0
    for pos, key, values in second:
        out["afterRows"] = pos
        # On a cold restart the map only suggests row addresses. Check every
        # key and compare values again. New-only keys still require uniqueness.
        pair = None
        if private and private.restart is not None:
            pair = private.replay(key, pos, index[1])
        if pair is None:
            pair = _match(db, key, pos, index)
        if pair:
            _cells(out, columns, key, pair, (pos, values), units)
        elif len(out["added"]) < SAMPLES:
            out["added"].append(dict(row=pos, key=_unpack(key)))
        if pos % BATCH_ROWS == 0:
            yield "matching", pos
    if private and private.restart is not None:
        raise Incomplete("恢复位置超出新表范围，请重新核对。")
    yield "finishing", out["afterRows"]
    out["addedRows"] = out["afterRows"] - out["matchedRows"]
    out["removedRows"] = out["beforeRows"] - out["matchedRows"]
    out["removed"] = _removed(db, *index, out["removedRows"])
    out["truncated"] = any(out[count] > len(out[examples]) for count,examples in
                           (("addedRows","added"), ("removedRows","removed"), ("changedCells","changes")))
    return out


def _compare(before, after, keys, temporary, preview, cursor):
    left, right = next(before), next(after)
    fields = _fields(left, right)
    preview.update(fields)
    if keys is None:
        return dict(status="fields", keys=None, **fields)
    selected = _roles(canonical(keys), fields["columns"])
    if unit_columns(fields["addedColumns"] + fields["removedColumns"]):
        raise Incomplete("单位字段发生变化，请先核对两份表格的计量单位。")
    columns = [c for c in fields["columns"] if c not in selected.values()]
    first = _indexed(before, left, selected, columns, "旧表")
    second = _indexed(after, right, selected, columns, "新表")
    private = _PrivateRows(cursor.take_restart() if cursor else None) if temporary else None
    # A paused cursor has one exclusive owner at a time, possibly on another RPC thread.
    options = {"check_same_thread":False} if cursor else {}
    with closing(sqlite3.connect("" if temporary else ":memory:", **options)) as db:
        counts = yield from _paired(db, first, second, columns, private, cursor)
    if temporary:
        counts["indexMode"] = "temporary"
    return dict(status="compared", keys=selected, **fields, **counts)


def _invalid(before, after, path, keys, temporary):
    if type(temporary) is not bool or (temporary and keys is None):
        return "请明确选择本次对比的索引方式。"
    if not isinstance(path, str) or not path.lower().endswith((".csv", ".tsv")):
        return "仅支持 CSV 与 TSV 表格。"
    if not all(isinstance(raw, (bytes, Snapshot)) and len(raw)<=MAX_TABLE_BYTES for raw in (before,after)):
        return "缺少可核对的原件或表格超过容量上限。"


class Scan:
    """Suspend the parser and index together. No row-seeking through quoted CSV."""
    def __init__(self, restart=None):
        self.steps = None
        self.preview = {}
        self.seen = None
        self.restart = restart

    def take_restart(self):
        raw, self.restart = self.restart, None
        if raw is None:
            return None
        if not raw or len(raw)%4 or len(raw)>4*MAX_SAVED_ROWS or array("I").itemsize!=4:
            raise Incomplete("恢复数据长度无效，请重新核对。")
        if sys.byteorder == "little":
            return memoryview(raw).cast("I")
        positions = array("I",raw)
        positions.byteswap()
        return positions

    def positions(self, rows):
        """New row -> old row, zero for a new-only key. No keys, samples or counts."""
        seen = self.seen
        if seen is None or seen.itemsize!=4 or not 0 < rows <= MAX_SAVED_ROWS:
            raise Incomplete("当前进度不支持保存行号。")
        positions = array("I",[0])*rows
        for old,pos in enumerate(seen,1):
            if pos:
                positions[pos-1] = old
        if sys.byteorder != "little":
            positions.byteswap()
        return positions.tobytes()

    def close(self):
        self.seen = self.restart = None
        if self.steps is not None:
            self.steps.close()
            self.steps = None

    def run(self, progress):
        paused = False
        try:
            while True:
                try:
                    stage, rows = next(self.steps)
                except StopIteration as done:
                    return done.value
                if progress and progress(stage, rows) == "pause":
                    paused = True
                    return dict(deepcopy(self.preview), status="paused", keys=None)
        finally:
            if not paused:
                self.close()


class Snapshot:
    """Verify the full entry. Retain the smaller of the whole ZIP and the selected pair."""
    def __init__(self, bundle, entry, stream):
        self.bundle, self.entry = bundle, entry
        compact = io.BytesIO() if bundle is None else None
        self.binary = False
        digest = hashlib.sha256()
        size = 0
        while block := stream.read(256 * 1024):
            size += len(block)
            self.binary |= b"\0" in block
            digest.update(block)
            if compact is not None:
                compact.write(block)
        if size != entry.file_size:
            raise ValueError("表格大小与归档不一致。")
        self.sha256 = digest.hexdigest()
        self.data = compact.getvalue() if compact is not None else None

    def rows_source(self, consume):
        if self.bundle is not None:
            return self
        data = self.data
        if consume:
            self.data = None
        return data

    def __len__(self):
        return self.entry.file_size

    @contextmanager
    def text(self):
        if self.binary:
            raise ValueError("表格含有空字符。")
        with zipfile.ZipFile(io.BytesIO(self.bundle)) as archive, archive.open(self.entry) as stream:
            with io.TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
                yield text


def _digest(table):
    return table.sha256 if isinstance(table, Snapshot) else hashlib.sha256(table).hexdigest()


def inspect(before: bytes | Snapshot, after: bytes | Snapshot, path: str, keys: dict | None, *, temporary=False, progress=None, scan=None):
    """The caller verifies scope and archive integrity. Never read a path supplied by the client."""
    issue = _invalid(before, after, path, keys, temporary)
    if issue:
        return dict(path=path,status="blocked",notice=issue)
    cursor = scan if scan is not None else Scan()
    hashes = dict(path=path, beforeSha256=_digest(before), afterSha256=_digest(after))
    cursor.preview.update(hashes)
    if isinstance(before, Snapshot):
        before = before.rows_source(keys is not None)
    if isinstance(after, Snapshot):
        after = after.rows_source(keys is not None)
    cursor.steps = _steps(before, after, hashes, keys, temporary, cursor.preview, scan)
    del before, after
    return cursor.run(progress)


def _steps(before, after, hashes, keys, temporary, preview, cursor):
    path = hashes["path"]
    sep = "\t" if path.lower().endswith(".tsv") else ","
    try:
        with closing(_rows(before, sep, "旧表")) as old, closing(_rows(after, sep, "新表")) as new:
            # Each parser owns its snapshot until exhausted. A pause during
            # matching must not also pin the already indexed CSV in this frame.
            del before, after
            result = yield from _compare(old, new, keys, temporary, preview, cursor)
            return dict(**hashes, **result)
    except Incomplete as exc:
        return dict(**hashes, status="blocked", notice=str(exc))
    except (sqlite3.Error, MemoryError):
        return dict(**hashes, status="blocked", notice="无法完成样本索引，请检查可用空间或缩小数据范围后再试。")
