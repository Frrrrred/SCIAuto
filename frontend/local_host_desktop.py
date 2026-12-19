"""Per-user desktop preferences and portable host-instruction snapshots."""
import hashlib
import json
import os
from pathlib import Path
import platform
import secrets

import local_agent_file
from workbench import identity as _identity
from workbench import handoff_policy, turns
from workbench.process_handoff import DEFAULT_SOFT_WATERMARK, DEFAULT_HARD_WATERMARK
from workbench.project import Busy

def current_sid():
    return _identity.current_sid()

LOCALES = "en zh-CN zh-TW ja ko de es fr pt-BR ru".split()
SOUNDS = "off marimba chime ding blip bell harp chord crystal bubble double".split()
DEFAULTS = {
    "locale": None,
    "sound": "marimba",
    "notifications": False,
    "autoHandoff": False,
    "softWatermarkPct": round(DEFAULT_SOFT_WATERMARK * 100),
    "hardWatermarkPct": round(DEFAULT_HARD_WATERMARK * 100),
    "version": None,
}


def _ensure_schema(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS desktop_preferences(
            id INTEGER PRIMARY KEY CHECK(id=1), locale TEXT, sound TEXT NOT NULL,
            notifications INTEGER NOT NULL, version TEXT NOT NULL,
            auto_handoff INTEGER NOT NULL DEFAULT 0,
            soft_watermark INTEGER NOT NULL DEFAULT 75,
            hard_watermark INTEGER NOT NULL DEFAULT 82)"""
    )
    cols = {row[1] for row in db.execute("PRAGMA table_info(desktop_preferences)")}
    if "auto_handoff" not in cols:
        db.execute("ALTER TABLE desktop_preferences ADD COLUMN auto_handoff INTEGER NOT NULL DEFAULT 0")
    if "auto_handoff_explicit" not in cols:
        db.execute("ALTER TABLE desktop_preferences ADD COLUMN auto_handoff_explicit INTEGER NOT NULL DEFAULT 1")
    if "soft_watermark" not in cols:
        db.execute("ALTER TABLE desktop_preferences ADD COLUMN soft_watermark INTEGER NOT NULL DEFAULT 75")
    if "hard_watermark" not in cols:
        db.execute("ALTER TABLE desktop_preferences ADD COLUMN hard_watermark INTEGER NOT NULL DEFAULT 82")


def stored(db):
    if turns.exists(db, "desktop_preferences"):
        cols = {row[1] for row in db.execute("PRAGMA table_info(desktop_preferences)")}
        row = db.execute("SELECT * FROM desktop_preferences WHERE id=1").fetchone()
        if row:
            return {
                "explicitAutoHandoff":bool(row["auto_handoff_explicit"]) if "auto_handoff_explicit" in cols else True,
                "locale": row["locale"],
                "sound": row["sound"],
                "notifications": bool(row["notifications"]),
                "autoHandoff": bool(row["auto_handoff"]) if "auto_handoff" in cols else False,
                "softWatermarkPct": int(row["soft_watermark"]) if "soft_watermark" in cols and row["soft_watermark"] is not None else 75,
                "hardWatermarkPct": int(row["hard_watermark"]) if "hard_watermark" in cols and row["hard_watermark"] is not None else 82,
                "version": row["version"],
            }
    return DEFAULTS.copy()


def preferences(library):
    if not library.personal_path.exists():
        return DEFAULTS.copy()
    with library.profile_scope(None) as (project, lease), project.transaction() as db:
        project.authorize(db, lease)
        return stored(db)


def auto_handoff_enabled(library, *, sid: str | None = None) -> bool:
    if library is None:
        return False
    target_sid = sid or current_sid()
    actor_hash = hashlib.sha256(str(target_sid).encode("ascii", errors="replace")).hexdigest()
    p_dir = Path(library.root) / (".personal-" + actor_hash)
    db_file = p_dir / ".sciauto" / "project.sqlite3"
    if not db_file.is_file():
        return False
    if target_sid == current_sid() and p_dir == library.personal_path:
        try:
            return bool(preferences(library).get("autoHandoff", False))
        except Exception:
            return False
    import sqlite3
    from contextlib import closing

    try:
        with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            owner_row = db.execute("SELECT owner FROM project").fetchone()
            if not owner_row or owner_row[0] != target_sid:
                return False
            return bool(stored(db).get("autoHandoff", False))
    except Exception:
        return False


def set_preference(library, name, value, version):
    return set_preferences(library, {name: value}, version)


_PORTABLE = ("locale", "sound", "notifications")


def import_preferences(library, transfer, version):
    """Import only reviewed desktop preferences in a single version-checked transaction."""
    if not isinstance(transfer, dict) or transfer.keys() != {"format", "schemaVersion", "values"}:
        raise ValueError("偏好文件结构无效")
    schema = transfer["schemaVersion"]
    if transfer["format"] != "sciauto.preferences" or type(schema) is not int or schema != 1:
        raise ValueError("不支持的偏好文件版本")
    changes = transfer["values"]
    if not isinstance(changes, dict) or not changes or set(changes).difference(_PORTABLE):
        raise ValueError("偏好文件含有不支持的设置")
    saved = set_preferences(library, changes, version)
    return {key: saved[key] for key in (*_PORTABLE, "version")}


def set_preferences(library, changes, version):
    allowed = {
        "locale": LOCALES,
        "sound": SOUNDS,
        "notifications": (False, True),
        "autoHandoff": (False, True),
        "softWatermarkPct": range(handoff_policy.MIN_SOFT_PCT, handoff_policy.MAX_SOFT_PCT + 1),
        "hardWatermarkPct": range(handoff_policy.MIN_SOFT_PCT + 1, handoff_policy.MAX_HARD_PCT + 1),
    }
    for name, value in changes.items():
        if name not in allowed or type(value) is not type(allowed[name][0]) or value not in allowed[name]:
            raise ValueError("未知的桌面设置")
    library.personal_id()
    with library.profile_scope(None) as (project, lease), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        _ensure_schema(db)
        current = stored(db)
        if current["version"] != version:
            raise Busy("设置已在另一窗口更新，请重新选择")
        updated = current | changes
        handoff_policy.check_watermarks(updated)
        updated["explicitAutoHandoff"] = "autoHandoff" in changes or current.get("explicitAutoHandoff", False)
        if updated == current:
            return current
        updated["version"] = secrets.token_hex(16)
        db.execute(
            """INSERT INTO desktop_preferences(id, locale, sound, notifications, version, auto_handoff, soft_watermark, hard_watermark, auto_handoff_explicit)
               VALUES(1, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET locale=excluded.locale, sound=excluded.sound,
                   notifications=excluded.notifications, version=excluded.version, auto_handoff=excluded.auto_handoff,
                   soft_watermark=excluded.soft_watermark, hard_watermark=excluded.hard_watermark,
                   auto_handoff_explicit=excluded.auto_handoff_explicit""",
            (
                updated["locale"],
                updated["sound"],
                int(bool(updated["notifications"])),
                updated["version"],
                int(bool(updated["autoHandoff"])),
                int(updated["softWatermarkPct"]),
                int(updated["hardWatermarkPct"]),
                int(updated["explicitAutoHandoff"]),
            ),
        )
        return updated


def export_host(library):
    identity = library.personal_id()
    data = library.agent_file()
    if not data["exists"]:
        raise ValueError("来源主机尚未保存人格与指令")
    content = data["content"]
    digest = hashlib.sha256(content.encode()).hexdigest()
    return {
        "format": "sciauto.host-instructions.v1",
        "id": identity,
        "host": platform.node(),
        "content": content,
        "version": digest,
    }


def configured_roots(library):
    settings = json.loads(os.environ.get("SCIAUTO_HOST_LIBRARIES", "{}"))
    if not isinstance(settings, dict):
        raise ValueError("来源主机配置格式无效")
    for name, path in settings.items():
        if not isinstance(name, str) or not isinstance(path, str):
            continue
        root = Path(path)
        if not root.is_absolute() or not root.is_dir() or root.resolve() == library.root:
            continue
        yield name, root


def sources(library):
    for name, root in configured_roots(library):
        peer = type(library)(root, [])
        if not peer.personal_path.is_dir():
            continue
        try:
            profile = export_host(peer)
        except (OSError, ValueError, PermissionError):
            continue
        yield profile | {"host": name}


def host_sources(library):
    return [{k: s[k] for k in ("id", "host", "version")} for s in sources(library)]


def copy_host(library, source, stamp, version):
    for profile in sources(library):
        if profile["id"] == source:
            if profile["version"] != stamp:
                raise Busy("来源指令已更新，请重新选择")
            return import_host(library, version, profile)
    raise FileNotFoundError("来源主机当前不可访问")


def import_host(library, version, profile):
    fields = {"format", "id", "host", "content", "version"}
    if not isinstance(profile, dict) or profile.keys() != fields or not all(isinstance(v, str) for v in profile.values()):
        raise ValueError("来源主机资料格式无效")
    if profile["format"] != "sciauto.host-instructions.v1" or len(profile["id"]) > 128 or not 0 < len(profile["host"]) <= 256:
        raise ValueError("无法识别来源主机")
    raw = local_agent_file.encoded(version, profile["content"])
    if hashlib.sha256(raw).hexdigest() != profile["version"]:
        raise ValueError("来源指令摘要不一致")
    if profile["id"] == library.personal_id():
        raise ValueError("请选择另一台主机")
    return library.save_agent_file(version, profile["content"])
