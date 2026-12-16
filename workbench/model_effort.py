"""Project model declarations onto the explicit controls each wire format carries."""
from sciauto.catalog import EFFORT_LEVELS
from sciauto.messages import TARGET_MODEL, canonical_model


_OPENAI = tuple(level for level in EFFORT_LEVELS if level != "max")
_PROTOCOL_LEVELS = {
    "messages": EFFORT_LEVELS, "anthropic_compatible": EFFORT_LEVELS,
    "chat": _OPENAI, "openai_compatible": _OPENAI,
    "responses": _OPENAI, "openai_responses": _OPENAI, "official": _OPENAI,
}
_LEGACY_PREFIXES = (
    "claude-", "gpt-5", "gpt-6", "o1", "o3", "o4", "gemini-",
    "deepseek-r1", "deepseek-reasoner",
)


def _level(item):
    if isinstance(item, dict):
        return item.get("reasoningEffort", item.get("effort"))
    return item


def declared_levels(row):
    """Unknown fields, descriptions or unsupported values never enter the catalogue."""
    keys = ("supportedReasoningEfforts", "supported_reasoning_levels", "supported_reasoning_efforts")
    declarations = [row[key] for key in keys if key in row]
    if not declarations:
        return None
    levels = EFFORT_LEVELS
    for declaration in declarations:
        if not isinstance(declaration, list):
            return ()
        candidates = [_level(item) for item in declaration]
        levels = tuple(level for level in levels if level in candidates)
    return levels


def protocol_for(model_id, model=None):
    if not isinstance(model_id, str) or not model_id:
        return ""  # A newly created conversation can be opened before model selection.
    if getattr(model, "protocol", ""):
        return model.protocol
    if model_id.startswith("ccs-via-"):
        via = model_id.partition("--")[0].removeprefix("ccs-via-")
        return "messages" if via in ("claude", "claude-desktop") else via.rpartition("-")[2]
    return "hub" if model_id.startswith("hub-") else "messages"


def _supported(protocol, declared):
    levels = _PROTOCOL_LEVELS.get(protocol, ())
    if declared is None:
        return levels
    return tuple(level for level in levels if level in declared)


def options_for(model_id, model=None):
    protocol = protocol_for(model_id, model)
    declared = getattr(model, "effort_levels", None)
    # Without a full catalogue, old callers only had the route identifier.
    if protocol == "hub" and model is None:
        protocol = "openai_compatible"
    levels = _supported(protocol, declared)
    if protocol not in _PROTOCOL_LEVELS:
        return (), "当前渠道未接入推理档位，使用渠道默认设置。"
    if declared is not None:
        if levels:
            return levels, "仅列出模型目录声明且当前协议可发送的档位。"
        return (), "模型目录未声明可用的推理档位，使用渠道默认设置。"
    if not canonical_model(model_id).startswith(_LEGACY_PREFIXES):
        return (), "模型未声明推理档位，使用渠道默认设置。"
    return levels, "渠道未提供档位清单，所列档位按协议发送，模型支持情况未验证。"


def default_effort(model_id, model=None):
    # Only legacy Messages calls actually sent a non-default before translation.
    if protocol_for(model_id, model) != "messages":
        return "default"
    level = "max" if model_id == TARGET_MODEL else "high"
    return level if level in options_for(model_id, model)[0] else "default"


def wire_effort(body, protocol, declared=None):
    config = body.get("output_config", {})
    if not isinstance(config, dict):
        raise ValueError("推理配置无效")
    if "effort" not in config:
        return None
    effort = config["effort"]
    if effort not in _supported(protocol, declared):
        raise ValueError("当前渠道或模型不支持所选推理档位，请切换为默认或刷新模型目录。")
    return effort
