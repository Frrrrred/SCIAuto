"""Session-only grants to individual CC Switch static API accounts.

Discovery is explicit. Project only known endpoint/model fields and a key-present
flag. The chosen key is read in a separate query in the same read transaction as
the destination check. Never copy a provider configuration into the hub store.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import tomllib
from dataclasses import dataclass
from urllib.parse import urlsplit

from sciauto.contracts import DomainError
from . import cc_profiles, cc_switch_client as cc

_CHAT, _RESP, _ANTH, _GOOGLE = "openai_compatible", "openai_responses", "anthropic_compatible", "gemini"
_CLAUDE = ("env.ANTHROPIC_BASE_URL", ("env.ANTHROPIC_API_KEY", "env.ANTHROPIC_AUTH_TOKEN"), _ANTH)
_GEMINI = ("env.GOOGLE_GEMINI_BASE_URL", ("env.GEMINI_API_KEY", "env.GOOGLE_API_KEY"), _GOOGLE)
_OPTIONS = ("options.baseURL", ("options.apiKey",), _CHAT)
_PLAIN = ("baseUrl", ("apiKey",), _CHAT)
_URL = ("url", ("apiKey",), _CHAT)
_SPECS = {
    "codex": ("base_url", ("auth.OPENAI_API_KEY",), _RESP),
    "grokbuild": ("base_url", ("config",), _RESP),
    "claude": _CLAUDE, "claude-desktop": _CLAUDE, "gemini": _GEMINI, "agy": _GEMINI,
    "opencode": _OPTIONS, "mcode": _OPTIONS, "zcode": _OPTIONS, "dsh": _OPTIONS,
    "pi": _PLAIN, "qoder": _PLAIN, "openclaw": _PLAIN, "omp": _PLAIN,
    "hermes": ("base_url", ("api_key",), _CHAT),
    "kimi": ("provider.base_url", ("provider.api_key",), _CHAT),
    "copilot": ("provider.baseUrl", ("provider.apiKey",), _CHAT),
    "codebuddy": _URL, "workbuddy": _URL,
}
_FORMATS = {
    "openai_chat": _CHAT, "openai": _CHAT, "chat": _CHAT, "openai-completions": _CHAT,
    "openai_responses": _RESP, "responses": _RESP, "openai-responses": _RESP,
    "anthropic": _ANTH, "anthropic-messages": _ANTH, "gemini": _GOOGLE,
    "google-generative-ai": _GOOGLE, "google": _GOOGLE,
    "@ai-sdk/anthropic": _ANTH, "@ai-sdk/google": _GOOGLE,
    "@ai-sdk/openai": _RESP, "@ai-sdk/openai-compatible": _CHAT,
}
_LABELS = cc_profiles.LABELS | cc_profiles.CLIENTS
_NOT_STATIC = ("$","{","PROXY_MANAGED","eyJ","sk-ant-oat","gho_","ghu_","ghr_","ya29.","gAAAAA")
_MODELS = ("model","env.ANTHROPIC_MODEL","env.ANTHROPIC_DEFAULT_SONNET_MODEL",
           "env.ANTHROPIC_DEFAULT_OPUS_MODEL","env.ANTHROPIC_DEFAULT_HAIKU_MODEL","env.GEMINI_MODEL")
_UNSAFE = re.compile(r"(?i)sk-|AIza|gh[pousra]_|eyJ|xox.|[A-Za-z0-9_]{38,}|[\x00-\x1f]")


def _changed():
    return DomainError("cc_account_changed","账号、地址或密钥已变化。请撤销旧授权，重新核对供应商。",http_status=409)


def _safe_id(mid):
    return isinstance(mid, str) and cc_profiles._public_hint(mid) and ".." not in mid.split("/")


def _endpoint(base, protocol):
    from .provider_hub import validate_provider_url
    if not isinstance(base, str) or _UNSAFE.search(base) or not re.fullmatch(r"https?://[a-zA-Z0-9._:/\[\]-]+",base):
        raise ValueError()
    parsed = urlsplit(base)
    if parsed.scheme == "http" and parsed.hostname not in ("localhost","127.0.0.1","::1"):
        raise ValueError()
    if parsed.port == 0 or ".." in parsed.path.split("/"):
        raise ValueError()
    suffix = {_CHAT:"/chat/completions", _RESP:"/responses", _ANTH:"/messages", _GOOGLE:"/models"}[protocol]
    address = base.rstrip("/")
    if address.endswith(suffix):
        address = address.removesuffix(suffix)
    elif protocol!=_GOOGLE and (not parsed.path.strip("/") or
            (protocol==_ANTH and not re.search(r"/v\d+$",address))):
        address += "/v1"
    return validate_provider_url(address, protocol=protocol)


def _codex(raw):
    doc = tomllib.loads(raw or "")
    name = doc.get("model_provider","openai")
    provider = doc.get("model_providers",{}).get(name,{})
    base = provider.get("base_url") or doc.get("openai_base_url")
    return base, provider.get("wire_api"), doc.get("model")


def _grok(raw):
    doc = tomllib.loads(raw)
    return doc["model"][doc["models"]["default"]]


def _details(row):
    app, base, fmt = row["app_type"], row["endpoint"], row["fmt"]
    mids = json.loads(row["mids"]) + json.loads(row["extras"]) + json.loads(row["mapped"])
    if app == "codex":
        endpoint, wire, model = _codex(row["toml"])
        if endpoint and base and endpoint.rstrip("/") != base.rstrip("/"):
            raise ValueError()
        base = endpoint or base
        fmt = fmt or wire
        mids.append(model)
    if app == "grokbuild":
        model = _grok(row["toml"])
        if model.get("api_key") is not True:
            raise ValueError()
        base = model["base_url"]
        mids.append(model["model"])
    if not base and app == "gemini":
        base = "https://generativelanguage.googleapis.com"
    if not base and app == "claude":
        base = "https://api.anthropic.com"
    protocol = _FORMATS[fmt] if fmt else _SPECS[app][2]
    return _endpoint(base,protocol), protocol, list(dict.fromkeys(m for m in mids if _safe_id(m)))[:128]


@dataclass(frozen=True)
class Account:
    app: str
    uid: str
    key_path: str
    view: dict


def _account(row):
    app = row["app_type"]
    key_path = _SPECS[app][1][row["slot"]]
    base, protocol, mids = _details(row)
    name = str(row["name"] or "").strip()
    if not name or _UNSAFE.search(name) or "@" in name:
        name = _LABELS[app]
    ident = [app,row["id"],key_path,base,protocol,name]
    ref = hashlib.sha256(json.dumps(ident,ensure_ascii=False).encode()).hexdigest()[:32]
    view = dict(ref=ref,name=name[:64],profile=app,app=_LABELS[app],baseUrl=base,protocol=protocol,models=mids)
    return Account(app,row["id"],key_path,view)


# Return only model/endpoint lines from TOML. An inline Grok key is represented
# by a Boolean in the picker, even when several profiles share one config.
_TOML = r"""(SELECT group_concat(line, char(10)) FROM (
    SELECT CASE WHEN substr(v,1,1)='[' AND substr(v,-1)=']' THEN v
                WHEN field IN ('model_provider','model','default','base_url','openai_base_url','wire_api') THEN v
                WHEN field='api_key' THEN 'api_key = true' END line
    FROM (SELECT trim(value,char(9)||char(13)||' ') v,
                 trim(substr(value,1,instr(value,'=')-1),char(9)||' ') field
          FROM json_each('[' || replace(json_quote(json_extract(s,'$.config')),'\n','","') || ']'))
))"""


# SQL paths are from the fixed schema table above. Never interpolate a client value.
def _projection(app):
    base, keys, _ = _SPECS[app]
    def static_key(key):
        return " AND ".join(f"instr(json_extract(s,'$.{key}'),'{prefix}')<>1" for prefix in _NOT_STATIC)
    slot = "CASE " + " ".join(
        f"""WHEN json_type(s,'$.{key}')='text'
            AND length(json_extract(s,'$.{key}'))>=4 AND {static_key(key)}
            THEN {i}""" for i,key in enumerate(keys)) + " END"
    mids = ", ".join(f"json_extract(s,'$.{path}')" for path in _MODELS)
    return f"""SELECT id,app_type,name,{slot} AS slot,json_extract(s,'$.{base}') AS endpoint,
        coalesce(json_extract(m,'$.apiFormat'),json_extract(s,'$.api_format'),json_extract(s,'$.api'),
            CASE WHEN json_extract(s,'$.npm') IN ('@ai-sdk/anthropic','@ai-sdk/google','@ai-sdk/openai')
                 THEN json_extract(s,'$.npm') END) AS fmt,
        CASE WHEN app_type IN ('codex','grokbuild') THEN {_TOML} END AS toml,
        json_array({mids}) AS mids,
        (SELECT json_group_array(json_extract(t.value,'$.model')) FROM json_each(m,
            CASE WHEN app_type='claude-desktop' THEN '$.claudeDesktopModelRoutes' ELSE '$.stackModels' END) t
            WHERE t.type='object') AS mapped,
        (SELECT json_group_array(mid) FROM (
            SELECT CASE WHEN typeof(j.key)='text' THEN j.key
                   WHEN j.type='text' THEN j.value WHEN j.type='object' THEN json_extract(j.value,'$.id') END mid
            FROM json_each(s,'$.models') j LIMIT 128)) AS extras
        FROM available WHERE app_type=? AND slot IS NOT NULL"""


def _rows(db, selected):
    cols = cc._table_columns(db,"providers")
    if not {"id","app_type","name","settings_config"} <= cols:
        return
    meta = "CASE WHEN json_valid(meta) THEN meta ELSE '{}' END" if "meta" in cols else "'{}'"
    category = "AND coalesce(category,'') NOT IN ('official','oauth')" if "category" in cols else ""
    where = "AND app_type=? AND id=?" if selected else ""
    args = (selected.app,selected.uid) if selected else ()
    prefix = f"""WITH src AS (
        SELECT id,app_type,name,{meta} m,CASE WHEN json_valid(settings_config) THEN settings_config ELSE '{{}}' END s
        FROM providers WHERE length(settings_config)<=1048576 {category} {where}
        ), available AS (
        SELECT * FROM src WHERE (coalesce(json_type(m,'$.authBinding'),'null')='null' OR
            json_extract(m,'$.authBinding.source')='provider_config')
          AND coalesce(json_type(m,'$.githubAccountId'),'null')='null'
          AND coalesce(json_extract(m,'$.providerType'),'') NOT IN ('github_copilot','codex_oauth','chatgpt','google_oauth','antigravity')
          AND coalesce(json_type(s,'$.auth.tokens'),'null')='null'
          AND coalesce(json_type(s,'$.env.CLAUDE_CODE_OAUTH_TOKEN'),'null')='null'
          AND coalesce(json_type(s,'$.auth.access_token'),'null')='null'
          AND coalesce(json_type(s,'$.auth.refresh_token'),'null')='null'
        ) """
    apps = [selected.app] if selected else [r[0] for r in db.execute("SELECT DISTINCT app_type FROM providers") if r[0] in _SPECS]
    for app in apps:
        yield from db.execute(prefix+_projection(app)+" LIMIT 512",(*args,app))


def _accounts(db, selected=None):
    for row in _rows(db,selected):
        try:
            yield _account(row)
        except (DomainError, TypeError, ValueError, AttributeError, IndexError, KeyError):
            continue


def _path(home):
    return cc.resolve_cc_switch_home(home)/"cc-switch.db"


def discover(home):
    path = _path(home)
    if not path.is_file():
        return {}
    try:
        with cc._open_ro_sqlite(path) as db:
            return {a.view["ref"]:a for a in _accounts(db)}
    except sqlite3.Error:
        raise DomainError("cc_unavailable","无法只读打开供应商目录，请检查 CC Switch 版本或稍后重试。",http_status=503) from None


def _read_key(home, account):
    try:
        with cc._open_ro_sqlite(_path(home)) as db:
            db.execute("BEGIN")
            current = list(_accounts(db,account))
            if len(current)!=1 or current[0].view["ref"]!=account.view["ref"]:
                raise _changed()
            key, = db.execute("SELECT json_extract(settings_config,?) FROM providers WHERE id=? AND app_type=?",
                              ("$."+account.key_path,account.uid,account.app)).fetchall()
            value = _grok(key[0])["api_key"] if account.app=="grokbuild" else key[0]
    except (sqlite3.Error, ValueError, KeyError, TypeError):
        raise _changed() from None
    if not isinstance(value,str) or not re.fullmatch(r"[!-~]{4,4096}",value) or value.startswith(_NOT_STATIC):
        raise _changed()
    return value


class LinkedAccounts:
    """One desktop gateway lifetime. No provider key in the records or API responses."""
    def __init__(self,home,lock):
        self.home, self.lock = home,lock
        self._salt = secrets.token_bytes(32)
        self._active = {}
        self._pending = {}

    def records(self):
        with self.lock:
            return [entry[1] for entry in self._active.values()]

    def _fingerprint(self,key):
        return hmac.digest(self._salt,key.encode(),"sha256")

    def key(self,record):
        with self.lock:
            item = self._active.get(record["id"])
            if not item or item[1]["grant"]!=record["grant"]:
                raise _changed()
            value = _read_key(self.home,item[0])
            if not hmac.compare_digest(item[2],self._fingerprint(value)):
                raise _changed()
            return value

    def _prepare(self,fields,pid):
        from .provider_hub import _normalize_model_entries, _probe_listing, _probe_models, _ensure_not_bare_external_paid_relay
        if fields.get("confirmed") is not True or set(fields)-{"ref","confirmed","models","protocol"}:
            raise DomainError("cc_consent","请先确认该供应商和调用地址。",http_status=403)
        account = discover(self.home).get(str(fields.get("ref","")))
        if not account:
            raise _changed()
        row = account.view
        proto = fields.get("protocol") or row["protocol"]
        if proto not in (_RESP,_CHAT,_ANTH,_GOOGLE) or (proto!=row["protocol"] and {proto,row["protocol"]}!={_RESP,_CHAT}):
            raise _changed()
        mids = fields.get("models",[])
        if not isinstance(mids,list) or len(mids)>256 or not all(map(_safe_id,mids)):
            raise DomainError("invalid_cc_model","请核对模型 ID。",http_status=400)
        _ensure_not_bare_external_paid_relay(row["name"],row["baseUrl"])
        key = _read_key(self.home,account)
        bearer = account.key_path=="env.ANTHROPIC_AUTH_TOKEN"
        if not mids:
            try:
                source, raw = _probe_listing(row["baseUrl"],proto,key,False,bearer=bearer,exact=True)
                mids = [m["slug"] for m in _probe_models(source,raw) if _safe_id(m["slug"]) and key not in m["slug"]][:256]
            except (OSError,ValueError,DomainError):
                raise DomainError("cc_listing","读取模型列表失败，可手填已知模型 ID 后重新授权。",http_status=502) from None
        if not mids or any(key in m for m in mids):
            raise DomainError("empty_models","没有可用模型，请手填模型 ID。",http_status=400)
        record = dict(id=pid,name=row["app"]+" · "+row["name"]+" · "+pid[-4:],protocol=proto,
                      models=_normalize_model_entries(mids),baseUrl=row["baseUrl"],inFailoverQueue=False,
                      grant=secrets.token_hex(16),bearer=bearer)
        return account,record,self._fingerprint(key)

    def _attach(self,fields):
        pid = "ccref-"+str(fields.get("ref",""))[:24]
        ticket = object()
        with self.lock:
            self._pending[pid] = ticket
        try:
            entry = self._prepare(fields,pid)
            with self.lock:
                if self._pending.get(pid) is not ticket:
                    raise _changed()
                self._active[pid] = entry
        finally:
            with self.lock:
                if self._pending.get(pid) is ticket:
                    del self._pending[pid]

    def action(self,op,fields):
        if op=="attach":
            self._attach(fields)
        elif op=="revoke":
            with self.lock:
                pid = str(fields.get("id",""))
                self._pending.pop(pid,None)
                self._active.pop(pid,None)
        elif op not in ("active","list"):
            raise _changed()
        with self.lock:
            linked = [dict(id=r["id"],ref=a.view["ref"],name=r["name"],protocol=r["protocol"],
                           models=[m["slug"] for m in r["models"]]) for a,r,_ in self._active.values()]
        accounts = [a.view for a in discover(self.home).values()] if op=="list" else []
        return dict(ok=True,accounts=accounts,linked=linked)


def test_inference(manager, endpoint, hub, fields):
    """One paid-capable call, only to a selected grant. Never send project context."""
    from sciauto.messages import Round
    from . import models, wire
    if fields.get("confirmed") is not True:
        raise DomainError("cc_consent","测试会调用模型并可能计费，请先确认。",http_status=403)
    mid = fields.get("model")
    target = next((p for p in hub._linked.records() if any(
        mid == "hub-"+p["id"]+"--"+m["slug"] for m in p["models"])),None)
    if not target:
        raise _changed()
    from .provider_hub import _route_digest
    start = time.monotonic()
    def check():
        if time.monotonic()-start > 45:
            raise TimeoutError()
    try:
        catalogue = manager.catalogue(endpoint)
        model = next((m for m in catalogue.items if m.id==mid),None)
        if not model or model.route_sha256 != _route_digest(target,models.upstream(model)):
            raise _changed()
        body = dict(model=mid,stream=True,max_tokens=64,messages=[{"role":"user","content":"Reply with OK."}])
        with manager.connect(endpoint) as owner:
            if models.process_key(owner)!=catalogue.process:
                raise _changed()
            reason, blocks = wire.streaming(owner,body,model,lambda write:write(),Round(),lambda *a:None,check,usage={})
        if reason!="end_turn" or not any(b.get("text","").strip() for b in blocks if b.get("type")=="text"):
            raise ValueError()
    except (OSError,ValueError):
        raise DomainError("cc_trial_failed","未取得完整回复，请核对账号、服务地址、协议和模型 ID。",http_status=502) from None
    return dict(ok=True,milliseconds=round((time.monotonic()-start)*1000))
