"""Transactional personal-library image settings and explicit legacy-key migration."""
from collections import OrderedDict
from contextlib import closing, contextmanager
import hmac
import secrets
import sqlite3
from threading import Lock
from time import monotonic

from sciauto import image_secret_slots as slots
from workbench.event_log import host_control_write_scope, host_db_tx_scope
from workbench.project import Busy

CONFIG = """CREATE TABLE IF NOT EXISTS image_provider_config(
    id INTEGER PRIMARY KEY CHECK(id=1), base_url TEXT NOT NULL, model TEXT NOT NULL,
    slot_ref TEXT NOT NULL, revision TEXT, admit_route INTEGER NOT NULL DEFAULT 0)"""
GARBAGE = """CREATE TABLE IF NOT EXISTS image_credential_gc(
    slot_ref TEXT PRIMARY KEY, base_url TEXT NOT NULL, model TEXT NOT NULL)"""
STATE = """CREATE TABLE IF NOT EXISTS image_credential_maintenance(
    id INTEGER PRIMARY KEY CHECK(id=1), compact INTEGER NOT NULL)"""
SETTINGS = "CREATE TABLE IF NOT EXISTS image_provider_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)"


def _columns(db):
    return {r[1] for r in db.execute("PRAGMA table_info(image_provider_config)")}


def _legacy_token(db, nonce):
    row = db.execute("SELECT CAST(api_key AS BLOB) FROM image_provider_config WHERE id=1").fetchone()
    return hmac.digest(nonce, row[0] or b"", "sha256") if row else None


def _pending(db):
    table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_credential_maintenance'").fetchone()
    return bool(table and db.execute("SELECT 1 FROM image_credential_maintenance WHERE compact=1").fetchone())


def _row(db, columns):
    if not columns:
        return None
    configured = "length(api_key)>0" if "api_key" in columns else "length(slot_ref)>0"
    fields = [configured + " AS configured", "base_url", "model",
              "revision" if "revision" in columns else "NULL AS revision",
              "admit_route" if "admit_route" in columns else "0 AS admit_route",
              "slot_ref" if "slot_ref" in columns else "NULL AS slot_ref"]
    row = db.execute("SELECT " + ",".join(fields) + " FROM image_provider_config WHERE id=1").fetchone()
    return dict(row) if row else None


@contextmanager
def _transaction(project, lease, write=False):
    with project.transaction(write=write) as db:
        project.authorize(db, lease, "write" if write else "read")
        yield db


# A review lives only in this process. The UI sees a random, one-use reference,
# never a vault slot, revision, credential, or digest of an old inline key.
_reviews = OrderedDict()
_review_lock = Lock()


def _leftovers(db):
    table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_credential_gc'").fetchone()
    if not table:
        return ()
    return tuple(row[0] for row in db.execute("SELECT slot_ref FROM image_credential_gc ORDER BY slot_ref"))


def _clear_snapshot(project, db, columns, row, nonce):
    legacy = _legacy_token(db, nonce) if "api_key" in columns else None
    return project.db, columns, row, _pending(db), legacy, _leftovers(db)


def _review_source(snapshot):
    _, columns, row, pending, _, leftovers = snapshot
    if pending or ("api_key" in columns and row and row["configured"]):
        return "migration"
    if row and row["configured"]:
        return "saved"
    if not row and leftovers:
        return "cleanup"
    raise Busy("图片设置已经变化，请重新核对。")


def prepare_clear(library):
    if not library.personal_path.exists():
        raise Busy("没有可清除的个人图片设置，请刷新。")
    nonce = secrets.token_bytes(32)
    with library.profile_scope(None) as (project, lease), _transaction(project, lease) as db:
        columns = _columns(db)
        row = _row(db, columns)
        snapshot = _clear_snapshot(project, db, columns, row, nonce)
    source = _review_source(snapshot)
    version = secrets.token_urlsafe(24)
    with _review_lock:
        now = monotonic()
        while _reviews and (len(_reviews) >= 32 or next(iter(_reviews.values()))[0] <= now):
            _reviews.popitem(last=False)
        _reviews[version] = (now + 300, nonce, snapshot)
    return {"source": source, "clearVersion": version}


def _check_review(project, db, columns, previous, version):
    with _review_lock:
        review = _reviews.pop(version, None)
    if not review or review[0] <= monotonic() or review[2] != _clear_snapshot(project, db, columns, previous, review[1]):
        raise Busy("图片设置已变化或确认已过期，请重新核对。")


@contextmanager
def _vault_operation():
    try:
        yield
    except (OSError, ValueError):
        raise ValueError("无法读取或更新受保护的图片凭据，请重试设置") from None


def saved(library, include_key=False):
    if library is None or not hasattr(library, "personal_path") or not library.personal_path.exists():
        return None
    with library.profile_scope(None) as (project, lease), _transaction(project, lease) as db:
        cols = _columns(db)
        row = _row(db, cols)
        pending = _pending(db)
        legacy = "api_key" in cols and bool(row and row["configured"])
        if pending or legacy:
            if include_key:
                raise ValueError("请在图片设置中完成凭据迁移")
            row = row or {"base_url":"https://api.openai.com","model":"gpt-image-2"}
            return dict(row, configured=False, migrationRequired=True, cleanupPending=pending)
        if not include_key and not row and _leftovers(db):
            # The configuration switch committed, but removing the retired
            # vault slot failed. Keep independent environment/vault routes usable.
            return {"configured": False, "cleanupPending": True}
        if include_key and row and row["configured"]:
            key = slots.slot(project, row["base_url"], row["model"], row["slot_ref"])
            with _vault_operation():
                row["api_key"] = slots.read(key).decode("ascii")
        return row


def _retire(db, origin, model, ref):
    db.execute("INSERT OR IGNORE INTO image_credential_gc(slot_ref,base_url,model) VALUES(?,?,?)",
               (ref, origin, model))


def _collect(project, db):
    active = _row(db, _columns(db))
    for ref, origin, model in db.execute("SELECT slot_ref,base_url,model FROM image_credential_gc").fetchall():
        if not active or (ref,origin,model) != (active["slot_ref"],active["base_url"],active["model"]):
            with _vault_operation():
                slots.remove(slots.slot(project, origin, model, ref))
        db.execute("DELETE FROM image_credential_gc WHERE slot_ref=?", (ref,))


def _compact(project, lease):
    with _transaction(project, lease) as db:
        if not _pending(db):
            return
    # VACUUM and WAL checkpoints require an autocommit connection outside the business transaction.
    with host_control_write_scope(project.db), host_db_tx_scope(project.db):
        project.check(lease, "write")
        project._bound()
        with closing(sqlite3.connect(project.db.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=2)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA secure_delete=ON")
            mode = db.execute("PRAGMA journal_mode").fetchone()[0].lower()
            if mode != "wal" and db.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                raise Busy("旧图片凭据的回滚日志尚待清理")
            db.execute("PRAGMA journal_size_limit=0")
            db.execute("VACUUM")
            if mode == "wal":
                if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() != (0,0,0):
                    raise Busy("旧图片凭据页尚待清理，请关闭占用的读取器后重试迁移")
            rollback = project.db.with_name(project.db.name + "-journal")
            try:
                if rollback.stat().st_size:
                    raise Busy("旧图片凭据的回滚日志仍在使用，请重试迁移")
            except FileNotFoundError:
                pass
            project._bound()
    with _transaction(project, lease, True) as db:
        db.execute("DELETE FROM image_credential_maintenance WHERE compact=1")


def manage(library, op, config=None, quality=None, hub_provider_id=None, *, expected_version=None):
    library.personal_id()
    with library.profile_scope(None) as (project, lease):
        with _transaction(project, lease, True) as db:
            db.execute(GARBAGE)
            db.execute(STATE)
            if op != "clear":
                _collect(project, db)
            columns = _columns(db)
            previous = _row(db, columns)
            if expected_version is not None:
                _check_review(project, db, columns, previous, expected_version)
            legacy = "api_key" in columns
            nonce = secrets.token_bytes(32) if legacy else None
            old_token = _legacy_token(db, nonce) if legacy else None
            replacing = config is not None or (legacy and previous and previous["configured"] and op != "clear")
            ref = secrets.token_hex(16) if replacing else None
            if ref:
                origin, model = config[:2] if config else (previous["base_url"], previous["model"])
                # Survives process exit even if only one fragment reaches the OS credential store.
                if previous and previous["slot_ref"] == ref:
                    raise Busy("图片凭据版本重复，请重试")
                db.execute("INSERT INTO image_credential_gc VALUES(?,?,?)", (ref,origin,model))

        with _transaction(project, lease, True) as db:
            if (_columns(db) != columns or _row(db, columns) != previous
                    or legacy and _legacy_token(db, nonce) != old_token):
                raise Busy("图片设置已被其他窗口修改，请重试")
            if ref:
                if not db.execute("SELECT 1 FROM image_credential_gc WHERE slot_ref=?", (ref,)).fetchone():
                    raise Busy("图片设置同时更新，请重试")
                if config:
                    _, _, raw, admit = config
                    revision = ref
                else:
                    raw = db.execute("SELECT CAST(api_key AS BLOB) FROM image_provider_config WHERE id=1").fetchone()[0]
                    revision, admit = previous["revision"], previous["admit_route"]
                target = slots.slot(project, origin, model, ref)
                with _vault_operation():
                    slots.write(target, raw)
                    if not hmac.compare_digest(slots.read(target), raw):
                        raise ValueError("图片凭据写入校验失败")
            if legacy:
                if db.execute("PRAGMA secure_delete=ON").fetchone()[0] != 1:
                    raise ValueError("数据库无法安全清理旧图片凭据")
                db.execute("DROP TABLE image_provider_config")
                db.execute("INSERT OR REPLACE INTO image_credential_maintenance VALUES(1,1)")
            db.execute(CONFIG)
            if not legacy and previous and (ref or op == "clear"):
                deleted = db.execute("DELETE FROM image_provider_config WHERE id=1 AND revision IS ? AND slot_ref=?",
                                     (previous["revision"], previous["slot_ref"]))
                if deleted.rowcount != 1:
                    raise Busy("图片设置版本已改变")
                _retire(db, previous["base_url"], previous["model"], previous["slot_ref"])
            if ref:
                db.execute("INSERT INTO image_provider_config VALUES(1,?,?,?,?,?)", (origin,model,ref,revision,admit))
                db.execute("DELETE FROM image_credential_gc WHERE slot_ref=?", (ref,))
            if quality is not None:
                db.execute(SETTINGS)
                db.execute("INSERT OR REPLACE INTO image_provider_settings VALUES('quality',?)", (quality,))
            if op == "clear" or hub_provider_id == "":
                db.execute(SETTINGS)
                db.execute("DELETE FROM image_provider_settings WHERE key='hub_provider_id'")
            elif hub_provider_id:
                db.execute(SETTINGS)
                db.execute("INSERT OR REPLACE INTO image_provider_settings VALUES('hub_provider_id',?)", (str(hub_provider_id),))
        # A failed or uncertain commit leaves its journal entry for a later authorized settings write.
        # Cleanup always reads the actually committed configuration under a new writer lock.
        with _transaction(project, lease, True) as db:
            _collect(project, db)
        _compact(project, lease)
