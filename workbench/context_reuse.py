"""Count repeats within a single sent body. Never store the source or its fingerprints."""
from collections import Counter
from hashlib import sha256
import json
import re


def _group(name):
    if name == "sciauto_activate_skill":
        return "skill"
    if name.startswith("mcp__") or name == "sciauto_mcp_summary":
        return "mcp"
    if name == "sciauto_call_tool":
        return "router"  # May delegate to either a specialist or MCP.
    return "agent"


def _blocks(messages):
    for message in messages:
        if not isinstance(message, dict) or not isinstance(message.get("content"), list):
            continue
        for block in message["content"]:
            if isinstance(block, dict):
                yield message.get("role"), block


def _events(messages):
    for role, block in _blocks(messages):
        if role == "assistant" and block.get("type") == "tool_use":
            yield True, block.get("id"), block
        elif role == "user" and block.get("type") == "tool_result":
            yield False, block.get("tool_use_id"), block


def _pairs(messages):
    calls, results, counts = {}, {}, Counter()
    for pos, (is_call, key, block) in enumerate(_events(messages)):
        if not isinstance(key, str) or not key:
            continue
        if is_call:
            counts[key] += 1
            calls[key] = pos, block
        else:
            results[key] = None if key in results else (pos, block)
    for key, (pos, call) in calls.items():
        result = results.get(key)
        if counts[key] != 1 or not result or result[0] < pos:
            yield counts[key], None, None
        else:
            yield 1, call, result[1]


def _signature(call, reply):
    if not call or reply.get("is_error"):
        return
    name, args, content = call.get("name"), call.get("input"), reply.get("content")
    if not isinstance(name, str) or not name or not isinstance(args, dict) or not isinstance(content, str):
        return
    try:
        encoded = json.dumps(args, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except (TypeError, ValueError, RecursionError):
        return
    return name, sha256(encoded).digest()


def _read_receipt(content, path):
    try:
        record = json.loads(content)
    except (ValueError, RecursionError):
        return False
    if not isinstance(record, dict) or record.get("ok") is not True or record.get("path") != path:
        return False
    digest = record.get("sourceSha256")
    return (record.get("dataUsable", True) is True and not record.get("spilled")
            and isinstance(digest, str) and bool(re.fullmatch(r"[0-9a-f]{64}", digest)))


def _digest_backed(call, content):
    """An identical historical read receipt is evidence only, never proof of current freshness."""
    path = call["input"].get("path")
    if call["name"] != "sciauto_read_file" or not isinstance(path, str) or not path:
        return False
    return len(content) <= 65536 and '"sourceSha256"' in content and _read_receipt(content, path)


def _metadata(call, reply, last):
    content = reply["content"]
    if last and last[0] == content:
        _, size, backed = last
        return (content, size, _digest_backed(call, content) if backed is None else backed), True
    size = len(content) if content.isascii() else len(content.encode())
    return (content, size, None), False


def measure(messages):
    # Compare the text already in the request by reference. No result is copied
    # into a cache or retained when this call returns.
    groups, previous, excluded, backed = {}, {}, 0, 0
    for count, call, reply in _pairs(messages):
        signature = _signature(call, reply)
        if signature is None:
            excluded += count
            continue
        last = previous.get(signature)
        try:
            metadata, repeated = _metadata(call, reply, last)
        except UnicodeEncodeError:
            excluded += count
            continue
        stats = groups.setdefault(_group(signature[0]), dict(successes=0, changed=0, repeats=0, repeatedBytes=0))
        stats["successes"] += 1
        if repeated:
            stats["repeats"] += 1
            stats["repeatedBytes"] += metadata[1]
            backed += metadata[2]
        elif last:
            stats["changed"] += 1
        previous[signature] = metadata
    report = dict(groups=groups, excluded=excluded)
    if backed:
        report["digestBackedReadRepeats"] = backed
    return report
