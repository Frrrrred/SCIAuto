"""Keep scan coordinates and indexing receipts bound to the original project PDF and active OCR runtime."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from workbench import research_engine

TABLE = "CREATE TABLE IF NOT EXISTS research_scans(sha TEXT PRIMARY KEY REFERENCES research_pdfs(sha), at TEXT NOT NULL, result TEXT NOT NULL)"
_UNSET = object()


def exists(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='research_scans'").fetchone())


def cached(db, sha):
    if not exists(db):
        return None
    return db.execute("SELECT at,result FROM research_scans WHERE sha=?", (sha,)).fetchone()


def _is_real_engine(engine) -> bool:
    if engine is None or engine is research_engine.run:
        return True
    wrapped = getattr(engine, "__wrapped__", None)
    if wrapped is research_engine.run:
        return True
    side_eff = getattr(engine, "side_effect", None)
    if side_eff is research_engine.run or getattr(side_eff, "__wrapped__", None) is research_engine.run:
        return True
    return False


def status(row, *, engine=None) -> dict:
    if not row:
        return {"current": False, "needsRebuild": True, "reason": "missing"}
    try:
        scan = json.loads(row["result"])
    except Exception:
        return {"current": False, "needsRebuild": True, "reason": "corrupt_receipt"}
    if not isinstance(scan, dict):
        return {"current": False, "needsRebuild": True, "reason": "corrupt_receipt"}

    rt = scan.get("runtime")
    if not isinstance(rt, dict) or not rt.get("backend"):
        return {"current": False, "needsRebuild": True, "reason": "legacy_backend_unknown"}

    expected_self = research_engine.compute_scan_recipe(scan)
    if scan.get("recipe") != expected_self:
        return {"current": False, "needsRebuild": True, "reason": "recipe_mismatch"}

    if not _is_real_engine(engine):
        if rt.get("backend") == "custom" and rt.get("driverSha256") == research_engine.driver_digest("scan_driver.py"):
            return {"current": True, "needsRebuild": False, "reason": None}
        return {"current": False, "needsRebuild": True, "reason": "mock_backend_changed"}

    active = research_engine.probe_active_ocr_identity()
    backend = rt.get("backend")
    if active.get("backend") != backend:
        return {
            "current": False,
            "needsRebuild": True,
            "reason": f"backend_changed:{backend}->{active.get('backend')}",
        }
    if backend == "container":
        active_ids = {active.get("imageId"), active.get("image")} - {None, ""}
        rec_ids = {rt.get("imageId"), rt.get("image")} - {None, ""}
        same_img = bool(active_ids & rec_ids)
        same_drv = rt.get("driverSha256") == active.get("driverSha256")
        same_params = (
            scan.get("language") == active.get("language")
            and scan.get("threshold") == active.get("threshold")
            and scan.get("rasterLimit") == active.get("rasterLimit")
        )
        if same_img and same_drv and same_params:
            return {"current": True, "needsRebuild": False, "reason": None}
        return {"current": False, "needsRebuild": True, "reason": "container_ocr_changed"}
    if backend == "host":
        if scan.get("recipe") == active.get("expectedRecipe"):
            return {"current": True, "needsRebuild": False, "reason": None}
        return {"current": False, "needsRebuild": True, "reason": "host_ocr_changed"}
    return {"current": False, "needsRebuild": True, "reason": "unsupported_backend"}


def current(row, *, engine=None) -> bool:
    return bool(status(row, engine=engine)["current"])


def missing_pages(pages):
    return [i for i, text in enumerate(pages, 1) if not text.strip()]


def indexed(previous, engine, encoded):
    book = previous or engine("pages", {"data": encoded, "allowScan": True})
    numbers = missing_pages(book["pages"])
    if not numbers:
        return book, None
    scan = dict(engine("ocr", {"data": encoded, "pages": numbers}))
    for page in scan["pages"]:
        book["pages"][page["page"] - 1] = page["text"]
    if not isinstance(scan.get("runtime"), dict) or not scan["runtime"].get("backend"):
        scan["runtime"] = {
            "backend": "custom",
            "driverSha256": research_engine.driver_digest("scan_driver.py"),
        }
    scan["recipe"] = research_engine.compute_scan_recipe(scan)
    return book, scan


def persist(db, sha, pages, scan, *, base_at=_UNSET, engine=None) -> bool:
    db.execute(TABLE)
    previous = cached(db, sha)
    cand_row = {"at": "", "result": json.dumps(scan)}
    cand_is_current = current(cand_row, engine=engine)

    if previous:
        try:
            prev_payload = json.loads(previous["result"])
        except Exception:
            prev_payload = {}
        prev_is_current = current(previous, engine=engine)
        if prev_is_current and prev_payload.get("recipe") == scan.get("recipe"):
            return False
        if base_at is not _UNSET and previous["at"] != base_at:
            if prev_is_current or not cand_is_current:
                return False
        if prev_is_current and not cand_is_current:
            return False
        db.execute("CREATE TABLE IF NOT EXISTS research_scan_archive(sha, at, result, PRIMARY KEY(sha,at))")
        arch_at = previous["at"]
        suffix_idx = 0
        while db.execute("SELECT 1 FROM research_scan_archive WHERE sha=? AND at=?", (sha, arch_at)).fetchone():
            suffix_idx += 1
            arch_at = f"{previous['at']}#{suffix_idx}"
        db.execute("INSERT INTO research_scan_archive VALUES(?,?,?)", (sha, arch_at, previous["result"]))

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    if previous and now_iso <= str(previous["at"]).split("#", 1)[0]:
        now_iso = (now_dt + timedelta(microseconds=1)).isoformat()
    db.execute("INSERT OR REPLACE INTO research_scans VALUES(?,?,?)", (sha, now_iso, json.dumps(scan)))
    db.execute("UPDATE research_pdfs SET pages=? WHERE sha=?", (json.dumps(pages), sha))
    return True


def details(result, page, start, end):
    words = [w for w in page["words"] if w["end"] > start and w["start"] < end]
    if not words:
        return {}
    boxes = list(zip(*(w["box"] for w in words)))
    score = min(w["confidence"] for w in words)
    return dict(
        box=[min(boxes[0]), min(boxes[1]), max(boxes[2]), max(boxes[3])],
        confidence=score,
        review=score < result["threshold"],
    )


def positions(row):
    if not row:
        return lambda *args: {}
    result = json.loads(row["result"])
    pages = {p["page"]: p for p in result["pages"]}

    def lookup(page, start, end):
        if page not in pages:
            return {}
        return details(result, pages[page], start, end)

    return lookup


def summarize_page(page, threshold):
    words = page["words"]
    uncertain = [w for w in words if w["confidence"] < threshold]
    return dict(
        page=page["page"],
        count=len(words),
        review=page["review"],
        preview=page["text"][:220],
        uncertain=uncertain[:8],
    )


def summary(row, *, engine=None):
    st = status(row, engine=engine)
    scan = json.loads(row["result"])
    pages = [summarize_page(p, scan["threshold"]) for p in scan.pop("pages")]
    out = dict(
        sha=row["sha"],
        path=row["path"],
        at=row["at"],
        pages=pages,
        current=st["current"],
        needsRebuild=st["needsRebuild"],
        **scan,
    )
    if st["reason"]:
        out["staleReason"] = st["reason"]
    return out


def receipts(db, chat, *, engine=None):
    if not exists(db):
        return []
    rows = db.execute(
        """SELECT s.*, l.path FROM research_scans s JOIN research_library l USING(sha)
           WHERE l.chat=? ORDER BY s.at,s.sha""",
        (chat,),
    )
    return [summary(row, engine=engine) for row in rows]
