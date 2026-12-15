"""Project linked CC Switch catalogues to model metadata only. No provider or account access."""
import json

from sciauto.catalog import CatalogError
from . import cc_profiles
from . import cc_switch_client as cc


def _gemini_row(row):
    name = row.get("name")
    if not isinstance(name, str) or not cc_profiles.GENAI_NAME.fullmatch(name):
        raise CatalogError("invalid generation model name")
    methods = row.get("supportedGenerationMethods")
    generates = methods is None or (isinstance(methods, list) and
                                    any(m in ("generateContent", "streamGenerateContent") for m in methods))
    return {"id": name, "display_name": row.get("displayName") or name}, "gemini" if generates else None


def _codex_protocol(item):
    if item.get("supported_in_api") is False or item.get("visibility") in ("hide", "hidden"):
        return None
    wire = item.get("wire_api", "responses" if item.get("slug") else "chat")
    if wire in ("chat", "chat_completions", "chat.completions"):
        return "chat"
    return "responses" if wire == "responses" else None


def _codex_row(item):
    slug = item.get("slug") or item.get("id")
    if not isinstance(slug, str) or not slug:
        raise CatalogError("missing model slug")
    row = {"id": slug, "type": "model", "display_name": item.get("display_name") or item.get("name") or slug}
    size = item.get("context_window")
    if type(size) is int and 0 < size < 10**10:
        row["description"] = f"Codex · {size} tokens"
    return row, _codex_protocol(item)


def _entry(item, profile):
    if not isinstance(item, dict):
        raise CatalogError("invalid model")
    if profile == "agy":
        return _gemini_row(item)
    if profile in ("codex", "agy-chat"):
        row, wire = _codex_row(item)
        if profile == "agy-chat" and wire:
            wire = "chat" if item.get("wire_api", "chat") == "chat" else None
        return row, wire
    if item.get("type", item.get("object", "model")) != "model":
        raise CatalogError("unexpected entry type")
    return item, "messages"


def _printable(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value.isprintable() and value.strip() == value


def _compact(item, profile):
    row, wire = _entry(item, profile)
    mid = row.get("id")
    if not _printable(mid):
        raise CatalogError("invalid identifier")
    label = row.get("display_name", row.get("name"))
    description = row.get("description")
    return {"type":"model", "id":mid, "display_name":label if _printable(label) else mid,
            "description":description if isinstance(description, str) else ""}, wire


def _models(rows, profile, protocols, warnings):
    valid = {}
    for item in rows:
        try:
            row, wire = _compact(item, profile)
        except CatalogError:
            warnings.add("已跳过缺少有效模型 ID 的记录")
            continue
        mid = row["id"]
        if mid in valid:
            if valid[mid] != row or protocols[mid] != wire:
                protocols[mid] = None
                warnings.add("已排除标识相同但定义冲突的模型")
            continue
        valid[mid] = row
        protocols[mid] = wire
    if rows and not valid:
        raise CatalogError("no parseable rows")
    return list(valid.values())


def catalogue_page(raw, profile, protocols, warnings):
    doc = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=cc._unique_object)
    if not isinstance(doc, dict):
        raise CatalogError("invalid model catalogue")
    rows = doc.get("data", doc.get("models"))
    if not isinstance(rows, list):
        raise CatalogError("invalid model list")
    if profile in ("claude", "claude-desktop") and "models" in doc and any(
            isinstance(r, dict) and "slug" in r for r in rows):
        raise CatalogError("unexpected Codex list on a Messages endpoint")
    valid = _models(rows, profile, protocols, warnings)
    if profile == "agy":
        return {"data": valid, "has_more": bool(doc.get("nextPageToken")), "last_id": doc.get("nextPageToken")}
    page = {k:doc[k] for k in ("has_more", "last_id") if k in doc}
    return dict(page, data=valid)
