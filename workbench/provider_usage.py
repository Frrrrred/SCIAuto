"""Direct gateway accounting. No prompts, keys or model output enter the ledger."""
from datetime import datetime, timezone
import json
import math


class BudgetBlocked(Exception):
    """Admission failed before any inference request was sent."""


def today():
    return datetime.now(timezone.utc).date().isoformat()


def ensure_schema(db):
    # Keep legacy daily rows intact. One metadata-only receipt per dispatch attempt.
    db.execute("""CREATE TABLE IF NOT EXISTS gateway_attempts (
        request_id TEXT PRIMARY KEY, date TEXT NOT NULL, provider_id TEXT NOT NULL,
        model TEXT NOT NULL, status TEXT NOT NULL, pricing TEXT NOT NULL,
        held_usd REAL NOT NULL, cost_usd REAL)""")
    db.execute("CREATE INDEX IF NOT EXISTS gateway_period ON gateway_attempts(date, provider_id)")


def output_limit(payload):
    for key in ("max_output_tokens", "max_completion_tokens", "max_tokens"):
        if key in payload:
            return payload[key]
    return payload.get("generationConfig", {}).get("maxOutputTokens")


def _has_media(value):
    if isinstance(value, list):
        return any(_has_media(x) for x in value)
    if not isinstance(value, dict):
        return False
    if value.get("type") in ("image", "image_url", "input_image", "document", "input_file"):
        return True
    return "inlineData" in value or "fileData" in value or any(_has_media(x) for x in value.values())


def quote(payload, price):
    """Conservative local estimate for serialized text, not a provider invoice."""
    limit = output_limit(payload)
    if type(limit) is not int or limit <= 0 or _has_media(payload):
        raise BudgetBlocked("此请求的附件或输出上限无法可靠估价，已暂停发送。")
    size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    amount = price(input_tokens=size + 64, output_tokens=limit)
    if amount is None or not math.isfinite(amount):
        raise BudgetBlocked("缺少可用的模型单价，请在渠道设置中填写输入和输出单价。")
    return amount


def _check_period(db, pid, start, day, limit, hold, label):
    if not limit:
        return
    spent = db.execute("""SELECT coalesce(sum(total_cost_usd),0) FROM gateway_usage_daily_rollups
                          WHERE provider_id=? AND date BETWEEN ? AND ?""", (pid, start, day)).fetchone()[0]
    pending = db.execute("""SELECT coalesce(sum(held_usd),0) FROM gateway_attempts
                            WHERE provider_id=? AND date BETWEEN ? AND ?""", (pid, start, day)).fetchone()[0]
    if round(spent + pending, 9) >= limit or round(spent + pending + hold, 9) > limit:
        raise BudgetBlocked(f"{label}预算不足，已记账 ${spent:.6f}，已有预留 ${pending:.6f}，本次需预留 ${hold:.6f}。")


def reserve(db, request_id, pid, slug, daily, monthly, hold):
    db.execute("BEGIN IMMEDIATE")
    day = today()
    _check_period(db, pid, day, day, daily, hold, "今日")
    _check_period(db, pid, day[:7]+"-01", day, monthly, hold, "本月")
    db.execute("""INSERT INTO gateway_attempts
                  VALUES (?, ?, ?, ?, 'pending', 'pending', ?, NULL)""", (request_id, day, pid, slug, hold))
    db.commit()


def failed(db, request_id, *, refused):
    # A timeout or broken stream can be billable. Keep its hold for this budget period.
    db.execute("""UPDATE gateway_attempts SET status=?, pricing=?,
               held_usd=CASE WHEN ? THEN 0 ELSE held_usd END
               WHERE request_id=? AND status='pending'""",
               ("rejected" if refused else "uncertain", "none" if refused else "unknown", refused, request_id))
    db.commit()


def settle(db, request_id, pid, slug, tokens, cost, pricing):
    db.execute("BEGIN IMMEDIATE")
    previous = db.execute("SELECT * FROM gateway_attempts WHERE request_id=?", (request_id,)).fetchone()
    if previous is not None:
        if (previous["provider_id"], previous["model"]) != (pid, slug):
            raise ValueError("请求编号与计费渠道或模型不一致")
        if previous["status"] != "pending":
            db.rollback()
            return previous["cost_usd"]
    day = previous["date"] if previous is not None else today()
    hold = previous["held_usd"] if previous is not None and cost is None else 0
    db.execute("""INSERT INTO gateway_attempts VALUES (?, ?, ?, ?, 'complete', ?, ?, ?)
        ON CONFLICT(request_id) DO UPDATE SET status='complete', pricing=excluded.pricing,
        held_usd=excluded.held_usd, cost_usd=excluded.cost_usd""",
        (request_id, day, pid, slug, pricing, hold, cost))
    db.execute("""INSERT INTO gateway_usage_daily_rollups
        (date, provider_id, model, request_count, input_tokens, output_tokens, cache_read_tokens, total_cost_usd)
        VALUES (?, ?, ?, 1, ?, ?, ?, ?)
        ON CONFLICT(date, provider_id, model) DO UPDATE SET
        request_count = request_count + 1,
        input_tokens = input_tokens + excluded.input_tokens,
        output_tokens = output_tokens + excluded.output_tokens,
        cache_read_tokens = cache_read_tokens + excluded.cache_read_tokens,
        total_cost_usd = ROUND(total_cost_usd + excluded.total_cost_usd, 9)""",
        (day, pid, slug, *tokens, cost or 0.0))
    db.commit()
    return cost


def summary_rows(db, cutoff):
    db.execute("BEGIN")
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "gateway_usage_daily_rollups" not in tables:
        return []
    rows = {(r["date"], r["provider_id"], r["model"]): dict(r) for r in db.execute(
        "SELECT * FROM gateway_usage_daily_rollups WHERE date >= ? ORDER BY date DESC", (cutoff,))}
    if "gateway_attempts" in tables:
        for row in db.execute("""SELECT date,provider_id,model,
                   sum(held_usd) reservedUsd, sum(pricing='unknown') unknownCostRequests,
                   sum(pricing='estimated') estimatedCostRequests, sum(status='complete') classified
                   FROM gateway_attempts WHERE date >= ? GROUP BY date,provider_id,model""", (cutoff,)):
            slot = rows.setdefault((row[0], row[1], row[2]), dict(request_count=0, input_tokens=0,
                                   output_tokens=0, cache_read_tokens=0, total_cost_usd=0))
            slot.update(row)
    for row in rows.values():
        # Historic rows were derived from rates without per-request evidence.
        old = max(0, row["request_count"] - row.get("classified", 0))
        field = "estimatedCostRequests" if row["total_cost_usd"] else "unknownCostRequests"
        row[field] = row.get(field, 0) + old
    return rows.values()


FIELDS = ("reservedUsd", "unknownCostRequests", "estimatedCostRequests")


def add_cost_details(row, totals, provider, model, period):
    for field in FIELDS:
        key = period + field[0].upper() + field[1:]
        value = row.get(field, 0)
        totals[field] = totals.get(field, 0) + value
        for slot in (provider, model):
            slot[key] = slot.get(key, 0) + value


def cost_details(row):
    return {key: row.get(key, 0) for period in ("today", "month")
            for field in FIELDS for key in [period + field[0].upper() + field[1:]]}


def merged_details(proxy, direct):
    return {k: (proxy.get(k) or 0) + (direct.get(k) or 0) for k in FIELDS}
