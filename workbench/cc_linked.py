"""Project linked CC Switch catalogues to model metadata only. No provider or account access."""
import json

from sciauto.catalog import CatalogError
from . import cc_profiles
from . import cc_switch_client as cc
from .model_effort import declared_levels


def _gemini_row(row):
    name = row.get("name")
    if not isinstance(name, str) or not cc_profiles.GENAI_NAME.fullmatch(name):
        raise CatalogError("invalid generation model name")
    methods = row.get("supportedGenerationMethods")
    generates = methods is None or (isinstance(methods, list) and
                                    any(m in ("generateContent", "streamGenerateContent") for m in methods))
    return {"id": name, "display_name": row.get("displayName") or name}, "gemini" if generates else None


def _protocol_name(value):
    if not isinstance(value, str):
        return None
    name = value.strip().lower().replace("-", "_").replace(".", "_")
    if name in ("chat", "chat_completions", "chatcompletions"):
        return "chat"
    return name if name in ("responses", "messages", "gemini") else None


def _published_protocol(item, profile, default, warnings):
    if (default is None or str(item.get("visibility", "")).lower() in ("hide", "hidden")
            or any(item.get(k) is False for k in ("supported_in_api", "supportedInApi"))):
        return None
    declared = {_protocol_name(item[k]) for k in ("wire_api", "wireApi") if k in item}
    if not declared:
        return default
    # Only Codex serves both HTTP formats on the same app binding.
    allowed = {"responses", "chat"} if cc_profiles.DIRECTORIES[profile].wire == "responses" else {default}
    if len(declared) == 1 and declared <= allowed:
        return declared.pop()
    warnings.add("已跳过协议未知、冲突或与当前聚合应用不匹配的模型")
    return None


def _codex_row(item):
    slug = item.get("slug") or item.get("id")
    if not isinstance(slug, str) or not slug:
        raise CatalogError("missing model slug")
    row = {"id": slug, "type": "model", "display_name": item.get("display_name") or item.get("displayName") or item.get("name") or slug}
    size = item.get("context_window", item.get("contextWindow"))
    if type(size) is int and 0 < size < 10**10:
        row["description"] = f"Codex · {size} tokens"
    return row


def _entry(item, profile):
    if not isinstance(item, dict):
        raise CatalogError("invalid model")
    wire = cc_profiles.DIRECTORIES[profile].wire
    if wire == "gemini":
        return _gemini_row(item)
    if wire in ("responses", "chat"):
        return _codex_row(item), wire if item.get("slug") else "chat"
    if item.get("type", item.get("object", "model")) != "model":
        raise CatalogError("unexpected entry type")
    return item, "messages"


def _printable(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value.isprintable() and value.strip() == value


def _compact(item, profile, warnings):
    row, wire = _entry(item, profile)
    wire = _published_protocol(item, profile, wire, warnings)
    mid = row.get("id")
    if not _printable(mid):
        raise CatalogError("invalid identifier")
    label = row.get("display_name", row.get("displayName", row.get("name")))
    description = row.get("description")
    result = {"type":"model", "id":mid, "display_name":label if _printable(label) else mid,
              "description":description if isinstance(description, str) else ""}
    levels = declared_levels(item)
    if levels is not None:
        result["sciautoEffortLevels"] = levels
    return result, wire


def _models(rows, profile, protocols, warnings):
    valid = {}
    for item in rows:
        try:
            row, wire = _compact(item, profile, warnings)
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
    if cc_profiles.DIRECTORIES[profile].wire == "messages" and "models" in doc and any(
            isinstance(r, dict) and "slug" in r for r in rows):
        raise CatalogError("unexpected Codex list on a Messages endpoint")
    return _page_metadata(doc, profile, _models(rows, profile, protocols, warnings))


def _page_metadata(doc, profile, valid):
    wire = cc_profiles.DIRECTORIES[profile].wire
    if wire == "gemini":
        return {"data": valid, "has_more": bool(doc.get("nextPageToken")), "last_id": doc.get("nextPageToken")}
    if wire == "responses" and "has_more" not in doc and ("nextCursor" in doc or "next_cursor" in doc):
        cursor = doc.get("nextCursor", doc.get("next_cursor"))
        return {"data":valid, "has_more":bool(cursor), "last_id":cursor, "cursor_page":True}
    page = {k:doc[k] for k in ("has_more", "last_id") if k in doc}
    return dict(page, data=valid)
