"""Bind public model choices to the verified local manager and its live catalogue."""
from hashlib import sha256
import json
import re
import uuid

from workbench.models import RoutingChanged


def caption(label):
    return re.sub("clawsgo", "SCIAuto", label, flags=re.IGNORECASE) if label else label


def items(catalogue):
    return [{"id": m.id, "label": caption(m.display_name), **({"window":m.window_label} if m.window_label else {})}
            for m in catalogue.items]


def version(catalogue):
    endpoint = catalogue.endpoint
    identity = [endpoint.image, endpoint.digest, endpoint.port, catalogue.process,
                [(m.id, m.display_name, m.window_label) for m in catalogue.items]]
    routes = [(m.id, m.route_sha256) for m in catalogue.items if getattr(m, "route_sha256", "")]
    if routes:
        identity.append(routes)
    # A provider can narrow its choices without renaming the model or the route.
    contracts = [(m.id, getattr(m, "protocol", ""), getattr(m, "effort_levels", None))
                 for m in catalogue.items
                 if getattr(m, "protocol", "") or getattr(m, "effort_levels", None) is not None]
    if contracts:
        identity.append(contracts)
    return sha256(json.dumps(identity).encode()).hexdigest()


def published(catalogue, revision, model):
    if revision != version(catalogue):
        raise RoutingChanged("模型目录已改变，请重新打开模型菜单")
    for item in catalogue.items:
        if item.id == model:
            return item
    raise RoutingChanged("模型已移除，请重新选择")


def submission_key(chat, intent):
    if not isinstance(chat, str):
        raise ValueError("会话标识无效")
    if not isinstance(intent, str) or not re.fullmatch("[a-f0-9]{32}", intent):
        raise ValueError("发送标识无效")
    return uuid.uuid5(uuid.UUID(hex=chat), intent).hex


def submission(chat, intent, model, prompt):
    key = submission_key(chat, intent)
    fingerprint = sha256(json.dumps([model, prompt], ensure_ascii=False).encode()).hexdigest()
    return key, fingerprint
