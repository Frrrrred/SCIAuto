"""Project-scoped GPT image generation through the configured OpenAI-compatible Images route."""
import base64
from contextlib import closing, contextmanager
import hmac
import os
import secrets
import hashlib
import io
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
from pathlib import Path
import re
import sqlite3
import sys

from sciauto import route_policy
from sciauto.catalog import ServiceResponseError
import local_openai_images
import local_image_attempts as attempts
import local_image_batches as batches
import local_image_geometry as geometry
import local_image_references as reference_images
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, getproxies, proxy_bypass, urlopen
from workbench.project import AccessDenied
from workbench.wire import exchange_packet
import local_sidebar
import local_image_secrets

MODEL = "gpt-image-2"
VALID_QUALITIES = ("low", "medium", "high", "auto")
_SOURCE_SALT = secrets.token_bytes(32)
PROVIDER_GUIDE = (
    "当前尚未配置位图生成渠道。您可以在下方「生成选项」中一键复用已接入的 OpenAI 兼容模型网关渠道，或配置独立 Images API 端点；"
    "亦可切换至顶部「科研矢量图 (SVG)」使用已连接大模型直接生成可编辑科研矢量图。"
)


def _read_image_setting(library, key: str, default: str = "") -> str:
    if library is None or not hasattr(library, "personal_path"):
        return default
    try:
        with local_sidebar.preferences(library) as db:
            if db is None:
                return default
            has = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_provider_settings'").fetchone()
            if not has:
                return default
            row = db.execute("SELECT value FROM image_provider_settings WHERE key=?", (key,)).fetchone()
            return str(row[0]).strip() if row and row[0] is not None else default
    except sqlite3.Error:
        return default


def _preferred_quality(library) -> str:
    val = _read_image_setting(library, "quality", "low").lower()
    return val if val in VALID_QUALITIES else "low"


def _resolve_provider_hub(library):
    if library is None:
        return None
    reg_srv = getattr(getattr(library, "manager", None), "server", None)
    hub = getattr(library, "_provider_hub", None) or getattr(reg_srv, "provider_hub", None)
    if hub is not None:
        return hub
    try:
        from workbench import provider_hub
        return provider_hub.default_hub()
    except Exception:
        return None


def _list_hub_image_candidates(library) -> list[dict]:
    hub = _resolve_provider_hub(library)
    if hub is None:
        return []
    try:
        st = hub.status(live_probe=False)
        out = []
        for p in st.get("customProviders") or ():
            if not isinstance(p, dict) or not p.get("enabled", True):
                continue
            if p.get("protocol") != "openai_compatible" or not p.get("hasApiKey"):
                continue
            out.append(
                {
                    "id": str(p.get("id") or ""),
                    "name": str(p.get("name") or p.get("id") or ""),
                    "baseUrl": str(p.get("baseUrl") or ""),
                    "apiKeyMasked": str(p.get("apiKeyMasked") or ""),
                    "models": [
                        {"slug": str(m.get("slug") or ""), "label": str(m.get("label") or m.get("slug") or "")}
                        for m in (p.get("models") or ())
                        if isinstance(m, dict) and m.get("slug")
                    ],
                }
            )
        return out
    except Exception:
        return []


def _saved_provider(library, *, include_key=False):
    try:
        return local_image_secrets.saved(library, include_key)
    except sqlite3.Error as exc:
        raise ValueError("图片供应商配置无法读取") from exc


def _provider_source(library, *, saved=...):
    from sciauto import image_credentials
    if saved is ...:
        saved = _saved_provider(library)
    if saved and saved.get("migrationRequired"):
        return ("migration", saved["base_url"], saved["model"] or MODEL, None)
    if saved and saved.get("configured"):
        return ("saved",saved["base_url"],saved.get("model") or MODEL,saved.get("revision"))
    key = os.environ.get("SCIAUTO_IMAGES_API_KEY","").strip()
    if key:
        rev = hmac.digest(_SOURCE_SALT,key.encode("utf8"),"sha256").hex()
        return ("env","https://api.openai.com",MODEL,rev)
    rev = image_credentials.revision()
    return ("vault" if rev else "none","https://api.openai.com",MODEL,rev)


def _call_authority(authority, origin, model, kind, revision):
    try:
        return authority(origin, model, kind, revision) is True
    except TypeError:
        return authority(origin, model) is True


def _binding(manager, source, *, library=None):
    authority = getattr(manager, "image_route_authority", None)
    kind, _, _, revision = source
    saved = _saved_provider(library) if kind == "saved" and library is not None else None
    user_admitted = bool(saved and saved.get("admit_route"))
    def check(origin, model):
        if not revision or route_policy.paid(origin, model):
            return False
        if authority is not None:
            return _call_authority(authority, origin, model, kind, revision)
        return bool(kind == "saved" and user_admitted)
    return check


def provider_status(library):
    saved = _saved_provider(library)
    source = _provider_source(library, saved=saved)
    kind,origin,model,revision = source
    allow_custom = bool(kind == "saved" and saved)
    admitted = False
    if revision:
        try:
            route_policy.require_image_admission(
                origin,
                model,
                _binding(getattr(library,"manager",None),source,library=library),
                allow_custom=allow_custom,
            )
            admitted = True
        except PermissionError:
            pass
    configured = kind not in ("none", "migration")
    has_target = configured or kind == "migration"
    hub_pid = _read_image_setting(library, "hub_provider_id", "") if kind == "saved" else ""
    return {"providerStatus":{"configured":configured, "source":kind,
            "baseUrl": origin if has_target else "",
            "model": model if has_target else "",
            "admitRoute": bool(saved and saved.get("admit_route")) if kind == "saved" else False,
            "hubProviderId": hub_pid,
            "hubCandidates": _list_hub_image_candidates(library),
            "quality": _preferred_quality(library),
            "migrationRequired": kind == "migration",
            "cleanupPending": bool(saved and saved.get("cleanupPending")),
            "guide": "请在图片设置中完成已有凭据迁移" if kind == "migration" else ("" if configured else PROVIDER_GUIDE), "dispatchStatus":"admitted" if admitted else "unverified",
            "routeNotice":"只有当前配置与型号具备非付费渠道证明才允许发送"}}


def _setting(fields, name):
    return str(fields.get(name) or "").strip()


def _quality(fields):
    if not isinstance(fields, dict):
        raise ValueError("画质设置格式无效")
    quality = _setting(fields, "quality").lower()
    if quality not in VALID_QUALITIES:
        raise ValueError(f"不支持的生图画质档位: {quality!r}")
    return quality


def _provider_url(base_url, error):
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError(error)
    return base_url


def _validated_key(key, error):
    if not re.fullmatch(r"[!-~]{4,4096}", key):
        raise ValueError(error)
    return key.encode("ascii")


def _manual_key(library, fields):
    key = _setting(fields, "apiKey")
    if not key:
        saved = _saved_provider(library, include_key=True)
        if saved and saved.get("configured"):
            key = _setting(saved, "api_key")
    return _validated_key(key, "请输入有效的 API Key（不含空格或换行）")


def _hub_providers(library):
    hub = _resolve_provider_hub(library)
    if hub is None:
        raise ValueError("当前未启用模型网关服务")
    with hub._lock:
        return list(hub._load_store().get("providers") or ())


def _hub_record(library, provider_id):
    if not provider_id:
        raise ValueError("请选择要复用的模型网关渠道")
    for record in _hub_providers(library):
        if (isinstance(record, dict) and str(record.get("id") or "") == provider_id
                and record.get("enabled", True) and str(record.get("protocol") or "") == "openai_compatible"):
            return record
    raise ValueError("未找到已启用的 OpenAI 兼容网关渠道")


def _hub_model(fields, record):
    explicit = _setting(fields, "model")[:120]
    models = [_setting(row, "slug") for row in (record.get("models") or ()) if isinstance(row, dict) and row.get("slug")]
    hints = ("image", "flux", "dall", "sdxl", "kolors", "cogview")
    preferred = next((slug for slug in models if any(hint in slug.lower() for hint in hints)), "")
    return explicit or preferred or (models[0] if models else MODEL)


def _save_provider(library, fields, use_hub):
    if use_hub:
        provider_id = _setting(fields, "providerId")
        record = _hub_record(library, provider_id)
        base_url = _provider_url(_setting(record, "baseUrl").rstrip("/"), "网关渠道服务地址格式无效")
        key = _validated_key(_setting(record, "apiKey"), "所选网关渠道缺少有效密钥")
        model = _hub_model(fields, record)
    else:
        provider_id = ""
        raw = str(fields.get("baseUrl") or fields.get("endpoint") or "https://api.openai.com").strip().rstrip("/")
        base_url = _provider_url(raw.removesuffix("/images/generations").rstrip("/"),
                                 "请输入有效的 https:// 或 http:// 生图服务地址")
        model = _setting(fields, "model")[:120] or MODEL
    admitted = bool(fields.get("admitRoute", use_hub))
    allow_custom = base_url != "https://api.openai.com" or model != MODEL or admitted
    route_policy.require_verified_image_provider(base_url, model, allow_custom=allow_custom)
    # A manual request may reuse a saved key only after its route passes policy.
    if not use_hub:
        key = _manual_key(library, fields)
    local_image_secrets.manage(library, "save", config=(base_url, model, key, int(admitted)), hub_provider_id=provider_id)


def _clear_provider(library, fields):
    if fields in ({}, None):  # original desktop clients
        return local_image_secrets.manage(library, "clear")
    if not isinstance(fields, dict) or set(fields) != {"expectedVersion"}:
        raise ValueError("请重新确认图片凭据清除范围")
    version = fields["expectedVersion"]
    if not isinstance(version, str) or not version:
        raise ValueError("图片凭据确认已失效，请重新核对")
    local_image_secrets.manage(library, "clear", expected_version=version)


def configure_provider(library, op, fields):
    if op == "prepare-clear":
        return local_image_secrets.prepare_clear(library)
    if op == "clear":
        _clear_provider(library, fields)
    elif op == "set-quality":
        local_image_secrets.manage(library, op, quality=_quality(fields))
    elif op == "migrate":
        local_image_secrets.manage(library, op)
    elif op == "use-hub" and not isinstance(fields, dict):
        raise ValueError("网关渠道选用参数无效")
    elif op in ("use-hub", "save") and isinstance(fields, dict):
        _save_provider(library, fields, op == "use-hub")
    elif op != "status":
        raise ValueError("无效的图像服务配置操作")
    return provider_status(library)["providerStatus"]


def _custom_connection(parsed):
    host = parsed.hostname
    if not host:
        raise ValueError("无效的生图服务主机名")
    if parsed.scheme == "http":
        return HTTPConnection(host, parsed.port or 80, timeout=300)
    target_port = parsed.port or 443
    proxy = getproxies().get("https")
    if not proxy or proxy_bypass(host):
        return HTTPSConnection(host, target_port, timeout=300)
    paddr = urlsplit(proxy if "://" in proxy else "http://" + proxy)
    if paddr.scheme != "http" or not paddr.hostname or paddr.username or paddr.password:
        return HTTPSConnection(host, target_port, timeout=300)
    conn = HTTPSConnection(paddr.hostname, paddr.port or 80, timeout=300)
    conn.set_tunnel(host, target_port)
    return conn


def _request_custom_provider(saved, body, dispatch, *, authority=None):
    active_model = (saved.get("model") or "").strip() or MODEL
    allow_custom = (saved["base_url"].rstrip("/") != "https://api.openai.com" or active_model != MODEL)
    route_policy.require_image_admission(saved["base_url"], active_model, authority, allow_custom=allow_custom)
    path, mime, data = reference_images.packet(dict(body, model=active_model))
    parsed = urlsplit(saved["base_url"].rstrip("/"))
    prefix = parsed.path.rstrip("/")
    target_path = (prefix + path) if prefix else path
    if parsed.query:
        target_path += ("&" if "?" in target_path else "?") + parsed.query
    headers = {
        "Authorization": "Bearer " + saved["api_key"],
        "Content-Type": mime,
        "Accept": "application/json",
    }
    count = int(body.get("n", 1) or 1)
    with closing(_custom_connection(parsed)) as conn:
        conn.connect()
        def send():
            from workbench import telemetry
            route_policy.require_image_admission(saved["base_url"],active_model,authority,allow_custom=allow_custom)
            telemetry.record_dispatch("image", active_model)
            conn.request("POST", target_path, data, headers)
        dispatch(send)
        resp = conn.getresponse()
        if resp.status != 200:
            resp.read(65537)
            raise ServiceResponseError(resp.status, 400 <= resp.status < 500)
        raw = resp.read(MAX_RESPONSE * count + 1)
        if len(raw) > MAX_RESPONSE * count:
            raise ValueError("Images 响应过大")
        return raw
PARAMETERS = {"model":MODEL,"size":"1024x1024","quality":"low","n":1,"output_format":"png"}
MAX_RESPONSE = 24 << 20
TABLE = """CREATE TABLE IF NOT EXISTS image_jobs(
    actor TEXT NOT NULL, id TEXT NOT NULL, generation INTEGER NOT NULL, prompt TEXT NOT NULL,
    model TEXT NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
    sha256 TEXT, png BLOB, aspect_ratio TEXT NOT NULL DEFAULT '1:1', PRIMARY KEY(actor,id))"""
COLUMNS = "id,prompt,model,state,detail,sha256"


def decoder():
    try:
        from PIL import Image
    except ModuleNotFoundError:
        home=Path(__file__).resolve()
        abi=f"cp{sys.version_info.major}{sys.version_info.minor}"
        dependencies=home.parents[1]/"image-deps"/abi
        if not dependencies.is_dir():dependencies=home.parents[3]/"work/sciauto-image-deps"/abi
        if not (dependencies/"PIL/Image.py").is_file():
            raise RuntimeError("请先安装图像解码依赖 Pillow")
        sys.path.append(str(dependencies))
        from PIL import Image
    return Image


def decode_images(raw, count, ratio=geometry.LEGACY):
    rows = json.loads(raw)["data"]
    if not isinstance(rows,list) or len(rows)!=count:
        raise ValueError("生成服务回执张数与请求不一致")
    return [decode_png(row,ratio) for row in rows]


def decode_image(raw):
    return decode_images(raw,1)[0]


def decode_png(row,ratio=geometry.LEGACY):
    data = base64.b64decode(row["b64_json"],validate=True)
    image = decoder()
    with image.open(io.BytesIO(data),formats=["PNG"]) as picture:
        geometry.check_pixels(picture.size,ratio)
        picture.verify()
    with image.open(io.BytesIO(data),formats=["PNG"]) as picture:
        picture.load()
    return data


def image_authorization():
    import os
    key=os.environ.get("SCIAUTO_IMAGES_API_KEY","")
    if not key:
        return ""
    if not re.fullmatch(r"[!-~]{1,4096}",key):
        raise ValueError("图像服务凭据格式无效")
    return "Authorization: Bearer "+key+"\r\n"


def generate_bytes(owner,body,send,*,use_proxy_key=True):
    route_policy.require_local_gateway(owner, body.get("model") or MODEL)
    path,mime,data=reference_images.packet(body)
    authorization = image_authorization() if use_proxy_key else ""
    header=(f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{owner.port}\r\n"
            f"{authorization}Accept: application/json\r\nContent-Type: {mime}\r\n"
            f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n").encode("ascii")
    return exchange_packet(owner,header+data,"application/json",send,MAX_RESPONSE*body["n"],300)


class ImageCancelled(Exception):
    pass


class Gallery:
    def __init__(self,project,lease):
        self.project=project
        self.lease=lease

    @contextmanager
    def access(self,write=False):
        with self.project.transaction(write=write) as db:
            self.project.authorize(db,self.lease,"write" if write else "read")
            yield db

    def row(self,db,intent):
        row=db.execute(f"SELECT {COLUMNS},{geometry.select_column(db)} FROM image_jobs WHERE actor=? AND id=?",(self.lease.sid,intent)).fetchone()
        if row is None:
            raise KeyError(intent)
        return attempts.summary(dict(row),attempts.latest_one(db,self.lease.sid,intent))

    def reserve(self,intent,prompt,references=(),count=1,ratio=geometry.LEGACY,model_name=MODEL):
        geometry.wire_size(ratio)
        batches.quantity(count)
        if not isinstance(intent,str) or not re.fullmatch("[0-9a-f]{32}",intent):
            raise ValueError("图像任务标识无效")
        if not isinstance(prompt,str) or len(prompt)>8192 or not (prompt.strip() or references):
            raise ValueError("提示词须为 1 至 8192 字")
        with self.access(write=True) as db:
            db.execute(TABLE)
            geometry.ensure_column(db)
            inserted=db.execute("INSERT OR IGNORE INTO image_jobs(actor,id,generation,prompt,model,aspect_ratio,state) VALUES(?,?,?,?,?,?,'pending')",
                                (self.lease.sid,intent,self.lease.generation,prompt,model_name,ratio)).rowcount
            if inserted:attempts.start(db,self.lease.sid,intent,1)
            row=self.row(db,intent)
            if (row["prompt"],row["model"],row["aspectRatio"])!=(prompt,model_name,ratio):
                raise ValueError("同一图像任务已用于另一请求")
            batches.reserve(db,self.lease.sid,intent,count,inserted)
            reference_images.bind(db,self.lease.sid,intent,references,inserted)
            return bool(inserted),row

    def history(self,intent):
        with self.access() as db:
            if not exists(db):raise KeyError(intent)
            return attempts.inspect(db,self.lease.sid,self.row(db,intent))

    def reserve_retry(self,intent,expected):
        with self.access(write=True) as db:
            if not exists(db):raise KeyError(intent)
            row=self.row(db,intent)
            if not attempts.advance(db,self.lease.sid,row,expected):return row,None
            count=batches.reserved_count(db,self.lease.sid,intent)
            refs=reference_images.restore(db,self.lease.sid,intent)
            return row,(row["prompt"],refs,count,row["aspectRatio"])

    def list(self):
        with self.access() as db:
            if not exists(db):
                return []
            rows=db.execute(f"SELECT {COLUMNS},{geometry.select_column(db)} FROM image_jobs WHERE actor=? ORDER BY rowid DESC",(self.lease.sid,))
            versions=attempts.latest(db,self.lease.sid)
            jobs=[attempts.summary(dict(row),versions.get(row["id"])) for row in rows]
            return batches.gallery(db,self.lease.sid,jobs)

    def read(self,intent):
        with self.access() as db:
            if not exists(db):
                raise KeyError(intent)
            if "." in intent:
                row=batches.read(db,self.lease.sid,intent)
            else:
                row=db.execute("SELECT png,sha256 FROM image_jobs WHERE actor=? AND id=? AND state='ready'",(self.lease.sid,intent)).fetchone()
            if row is None:
                raise KeyError(intent)
            if hashlib.sha256(row["png"]).hexdigest()!=row["sha256"]:
                raise ValueError("本机图片摘要不一致")
            return {"png":base64.b64encode(row["png"]).decode("ascii"),"sha256":row["sha256"]}

    def active(self,db,intent):
        row=self.row(db,intent)
        if row["state"]=="cancelled":raise ImageCancelled()
        if row["state"]!="pending":
            raise AccessDenied("图像任务已取消或关闭")

    def publish(self,intent,data):
        return self.publish_many(intent,[data])

    def publish_many(self,intent,pictures):
        with self.access(write=True) as db:
            self.active(db,intent)
            batches.save(db,self.lease.sid,intent,pictures)
            data=pictures[0]
            db.execute("UPDATE image_jobs SET state='ready',png=?,sha256=? WHERE actor=? AND id=?",
                       (data,hashlib.sha256(data).hexdigest(),self.lease.sid,intent))
            attempts.close(db,self.lease.sid,intent,"ready","")
            return self.row(db,intent)

    def finish(self,intent,state,detail):
        with self.project.transaction(write=True) as db:
            db.execute("UPDATE image_jobs SET state=?,detail=? WHERE actor=? AND id=? AND state='pending'",
                       (state,detail,self.lease.sid,intent))
            attempts.close(db,self.lease.sid,intent,state,detail)
        with self.access() as db:
            return self.row(db,intent)

    def cancel(self,intent,expected=1):
        with self.access(write=True) as db:
            if not exists(db):
                raise KeyError(intent)
            row=self.row(db,intent)
            if attempts.number(expected)>row["attempt"]:raise attempts.AttemptError("尝试编号超前，请刷新记录")
            if expected!=row["attempt"] or row["state"]!="pending":return row
            receipt=attempts.inspect(db,self.lease.sid,row)[-1]
            detail=attempts.cancel_detail(receipt)
            db.execute("UPDATE image_jobs SET state='cancelled',detail=? WHERE actor=? AND id=?",
                       (detail,self.lease.sid,intent))
            attempts.close(db,self.lease.sid,intent,"cancelled",detail)
            return self.row(db,intent)


def exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_jobs'").fetchone() is not None


def request_image(manager, endpoint, body, dispatch, library=None):
    from workbench import telemetry
    source = _provider_source(library)
    kind, origin, model, _ = source
    if kind == "migration":
        raise PermissionError("请先在图片设置中完成凭据迁移")
    saved_probe = _saved_provider(library) if kind == "saved" else None
    user_admitted = bool(saved_probe and saved_probe.get("admit_route"))
    # Unknown authority stops before consulting the vault or retrieving any key unless user explicitly admitted saved non-A6API route.
    if getattr(manager,"image_route_authority",None) is None and not user_admitted:
        telemetry.record_unverified_block()
        raise PermissionError("图片账号缺少当前型号的非付费路由证明，已拒发")
    allow_custom = bool(kind == "saved" and (origin.rstrip("/") != "https://api.openai.com" or model != MODEL or user_admitted))
    def current(check_origin,check_model):
        return ((check_origin,check_model)==(origin,model) and _provider_source(library)==source
                and _binding(manager,source,library=library)(origin,model))
    try:
        route_policy.require_image_admission(origin,model,current,allow_custom=allow_custom)
    except PermissionError:
        telemetry.record_unverified_block()
        raise
    if kind=="saved":
        saved = _saved_provider(library,include_key=True)
        if not saved or saved.get("revision")!=source[3]:
            raise PermissionError("图片供应商配置已改变，请重新确认")
        return _request_custom_provider(saved,body,dispatch,authority=current)
    key = os.environ.get("SCIAUTO_IMAGES_API_KEY","").strip() if kind=="env" else local_openai_images.read()
    if not key:
        raise PermissionError("图片供应商配置已改变，请重新确认")
    return local_openai_images.generate(key,dict(body,model=model),dispatch,authority=current)


def generate(gallery,manager,endpoint,intent,prompt,references=(),count=1,ratio=geometry.LEGACY,*,library=None):
    saved = _saved_provider(library)
    active_model = saved["model"] if saved and saved.get("configured") else MODEL
    inserted,row=gallery.reserve(intent,prompt,references,count,ratio,model_name=active_model)
    if not inserted:
        return row
    return perform(gallery,manager,endpoint,intent,prompt,references,count,ratio,library=library)


def retry(gallery,manager,endpoint,intent,expected,*,library=None):
    row,inputs=gallery.reserve_retry(intent,expected)
    if inputs is None:return row
    return perform(gallery,manager,endpoint,intent,*inputs,library=library)


def perform(gallery,manager,endpoint,intent,prompt,references,count,ratio,*,library=None):
    attempted=False
    def dispatch(send):
        nonlocal attempted
        with gallery.access(write=True) as db:
            gallery.active(db,intent)
            attempts.mark_dispatch(db,gallery.lease.sid,intent)
        with gallery.access(write=True) as db:
            gallery.active(db,intent)
            attempted=True
            send()
    try:
        decoder()
        quality = _preferred_quality(library)
        body=PARAMETERS | {"prompt":prompt,"n":count,"size":geometry.wire_size(ratio),"quality":quality}
        if references:body["references"]=references
        raw=request_image(manager,endpoint,body,dispatch,library=library)
        return gallery.publish_many(intent,decode_images(raw,count,ratio))
    except ImageCancelled:
        with gallery.access() as db:return gallery.row(db,intent)
    except geometry.UnexpectedDimensions as exc:
        return gallery.finish(intent,"unknown",str(exc))
    except ServiceResponseError as exc:
        if exc.status in (401, 403, 404):
            msg = f"图像服务未配置或拒绝访问（HTTP {exc.status}）。请点击「配置生图服务」填写兼容 Images API Key，或切换至「科研矢量图」使用大模型生成 SVG。"
        else:
            msg = f"图像服务返回 HTTP {exc.status}"
        return gallery.finish(intent,"failed" if attempts.rejected(exc) else "unknown",msg)
    except AccessDenied:
        gallery.finish(intent,"cancelled","工程授权已变更或任务已取消")
        raise
    except route_policy.ImageAdmissionRevoked as exc:
        with gallery.access(write=True) as db:
            db.execute("UPDATE image_attempts SET sent=0 WHERE actor=? AND job=? AND state='pending'",(gallery.lease.sid,intent))
        return gallery.finish(intent,"failed",str(exc))
    except PermissionError as exc:
        return gallery.finish(intent, "unknown" if attempted else "failed", str(exc))
    except (OSError,HTTPException,SyntaxError,KeyError,TypeError,ValueError,RuntimeError,sqlite3.Error):
        if attempted:
            return gallery.finish(intent,"unknown","请求已发出，尚无可交付的图像。请核对供应商记录。")
        return gallery.finish(intent,"failed",attempts.PREFLIGHT)
