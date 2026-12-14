"""Outbound model admission, independent of labels published by a relay."""
from collections import OrderedDict
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
from threading import RLock

_PAID = re.compile(r"a[\s._-]*6[\s._-]*api", re.IGNORECASE)
_GATEWAYS = {}
_ADMITTED_CCSWITCH_MODELS: set[str] = set()
_LOCK = RLock()
_BINARY_SHA_CACHE: OrderedDict[tuple, str] = OrderedDict()
_POLICY_JSON_CACHE: dict[str, tuple[tuple[int, int, int], dict]] = {}


def verified_binary_sha256(path: str | Path, *, _key_path: str | None = None) -> str:
    """Compute SHA-256 of an executable with double-`fstat` race detection and stat-bound memoization."""
    target = Path(path) if _key_path is not None else Path(path).resolve(strict=True)
    norm_p = _key_path if _key_path is not None else os.path.normcase(str(target))
    with target.open("rb") as stream:
        fd = stream.fileno()
        st1 = os.fstat(fd)
        key = (
            norm_p,
            st1.st_dev,
            st1.st_ino,
            st1.st_size,
            st1.st_mtime_ns,
            getattr(st1, "st_ctime_ns", 0),
        )
        with _LOCK:
            cached = _BINARY_SHA_CACHE.get(key)
            if cached is not None:
                _BINARY_SHA_CACHE.move_to_end(key)
                return cached
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        st2 = os.fstat(fd)
        if (st1.st_dev, st1.st_ino, st1.st_size, st1.st_mtime_ns) != (
            st2.st_dev,
            st2.st_ino,
            st2.st_size,
            st2.st_mtime_ns,
        ):
            raise OSError("Executable changed on disk during SHA-256 verification")
        if st1.st_ino != 0:
            with _LOCK:
                _BINARY_SHA_CACHE[key] = digest
                while len(_BINARY_SHA_CACHE) > 128:
                    _BINARY_SHA_CACHE.popitem(last=False)
        return digest


def register_ccswitch_models(model_ids) -> None:
    """Record model IDs actively published by the user's verified CC Switch proxy/stack."""
    with _LOCK:
        _ADMITTED_CCSWITCH_MODELS.clear()
        for mid in model_ids or ():
            s = str(mid or "").strip()
            if s:
                _ADMITTED_CCSWITCH_MODELS.add(s)


def is_ccswitch_admitted(model_id: str) -> bool:
    s = str(model_id or "").strip()
    if not s:
        return False
    with _LOCK:
        return s in _ADMITTED_CCSWITCH_MODELS


def paid(model_id, label="", *, allow_ccswitch_managed: bool = True):
    s = str(model_id or "").strip()
    if allow_ccswitch_managed and s and is_ccswitch_admitted(s):
        return False
    return bool(_PAID.search(f"{model_id} {label}"))


def admit_catalogue_item(endpoint, owner, item, authority):
    """The authority belongs to the host integration, never to the request/catalogue."""
    if item is None or authority is None or authority(endpoint, owner, item) is not True:
        return False
    if is_ccswitch_admitted(item.id):
        return True
    return not paid(item.id, item.display_name)


def register_gateway(server):
    with _LOCK:
        _GATEWAYS[server.server_address[1]] = server


def registered_server(endpoint):
    with _LOCK:
        server = _GATEWAYS.get(getattr(endpoint, "port", None))
        if server is not None and getattr(server, "endpoint", None) == endpoint:
            return server
    return None


def is_registered_endpoint(endpoint):
    with _LOCK:
        return endpoint is not None and endpoint.port in _GATEWAYS


def record_observations(server, rows):
    with _LOCK:
        current = {row["id"]: row for row in rows}
        previous = getattr(server, "catalog_observations", ())
        for row in previous:
            if row["id"] not in current and row["catalogState"] in ("discovered", "verified", "unavailable"):
                current[row["id"]] = {**row, "catalogState": "unavailable", "status": "unverified",
                                      "source": "本次未取得该型号的发布或准入记录"}
        server.catalog_observations = tuple(current.values())[:4096]


def catalog_observations_for_server(server):
    with _LOCK:
        return tuple(getattr(server,"catalog_observations",()))


def catalog_observations(endpoint):
    with _LOCK:
        server = _GATEWAYS.get(getattr(endpoint, "port", None))
        return tuple(getattr(server, "catalog_observations", ()))


def unverified_routes(endpoint):
    if endpoint is None:
        return ()
    with _LOCK:
        server = _GATEWAYS.get(endpoint.port)
        return tuple(getattr(server, "unverified_routes", ()))


def unregister_gateway(server):
    with _LOCK:
        port = server.server_address[1]
        if _GATEWAYS.get(port) is server:
            del _GATEWAYS[port]


def eligible_local_gateway(owner, model):
    with _LOCK:
        return not paid(model) and _GATEWAYS.get(owner.port) is not None and getattr(owner, "pid", None) == os.getpid()


def require_local_gateway(owner, model):
    if eligible_local_gateway(owner, model):
        return
    from .contracts import notify_admission_block

    if paid(model):
        notify_admission_block("paid", model)
    else:
        notify_admission_block("unverified", model)
    raise PermissionError("当前模型出口缺少已核验的宿主与渠道绑定")


_SSRF_HOSTS = frozenset({"169.254.169.254", "100.100.100.200", "metadata.google.internal", "metadata.goog", "fd00:ec2::254"})


def require_official_image(base_url, model):
    if base_url.rstrip("/") != "https://api.openai.com" or model != "gpt-image-2":
        raise PermissionError("图片供应商或型号未经核验；已在连接前停止")


def require_verified_image_provider(base_url, model, *, allow_custom=False):
    from urllib.parse import urlsplit

    clean_url = str(base_url or "").strip().rstrip("/")
    clean_model = str(model or "").strip()
    if paid(clean_url, clean_model):
        raise PermissionError("禁止连接付费中转图像服务（A6API 已拦截）")
    parsed = urlsplit(clean_url)
    host = (parsed.hostname or "").lower().strip("[]")
    if not host or host in _SSRF_HOSTS or host.startswith("169.254."):
        raise PermissionError("图像服务地址无效或命中内网元数据保护策略")
    if not allow_custom:
        return require_official_image(clean_url, clean_model)
    is_loopback = host in ("127.0.0.1", "localhost", "::1")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and is_loopback):
        raise PermissionError("自定义图像端点仅支持 HTTPS 或本机回环 HTTP")
    if not re.fullmatch(r"[A-Za-z0-9._:/-]{2,120}", clean_model):
        raise PermissionError("自定义图像模型名称格式无效")


class ImageAdmissionRevoked(PermissionError):
    """The official request was stopped before the transport write."""


def require_image_admission(base_url, model, authority, *, allow_custom=False):
    require_verified_image_provider(base_url, model, allow_custom=allow_custom)
    if authority is None or authority(base_url, model) is not True:
        raise ImageAdmissionRevoked("图片账号缺少当前型号的非付费路由证明，已拒发")


def native_environment(environ):
    routing = ("_BASE_URL","_API_KEY","_API_BASE","_ENDPOINT","_AUTH_TOKEN")
    allow_proxy = str(environ.get("SCIAUTO_ALLOW_SYSTEM_PROXY", "")).strip().lower() in ("1", "true", "yes")
    forbidden = {"SCIAUTO_BLIND_VAULT_DIR","OPENAI_API_HOST","CODEX_API_KEY","ANTHROPIC_MODEL"}
    if not allow_proxy:
        forbidden |= {"HTTPS_PROXY","HTTP_PROXY","ALL_PROXY"}
    return {key:value for key,value in environ.items()
            if key.upper() not in forbidden and "A6API" not in key.upper()
            and not key.upper().endswith(routing)}


def _load_native_policy(policy: Path) -> dict | None:
    st = policy.lstat()
    if (st.st_mode & 0o170000) == 0o120000 or (getattr(st, "st_file_attributes", 0) & 0x400) or st.st_size > 1024 * 1024:
        return None
    cache_key = os.path.normcase(str(policy))
    stamp = (st.st_ino, st.st_size, st.st_mtime_ns)
    with _LOCK:
        hit = _POLICY_JSON_CACHE.get(cache_key)
        if hit is not None and hit[0] == stamp:
            return hit[1]
    config = json.loads(policy.read_bytes())
    if not isinstance(config, dict) or config.get("version") != 1:
        return None
    if st.st_ino != 0:
        with _LOCK:
            if len(_POLICY_JSON_CACHE) >= 32:
                _POLICY_JSON_CACHE.clear()
            _POLICY_JSON_CACHE[cache_key] = (stamp, config)
    return config


def _resolve_native_policy_path() -> Path | None:
    override = os.environ.get("SCIAUTO_NATIVE_ROUTES_FILE", "").strip()
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "SCIAuto" / "native-routes.json"
    if os.name != "nt":
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        base = Path(xdg) if xdg else (Path.home() / ".config")
        return base / "sciauto" / "native-routes.json"
    return None


def native_host_grant(host, executable, model=None):
    """Resolve the current user's explicit native CLI pin for this launch."""
    if host not in ("antigravity","codex-oauth"):
        return False
    policy = _resolve_native_policy_path()
    if policy is None:
        return False
    try:
        config = _load_native_policy(policy)
        if config is None:
            return False
        entry = config["hosts"][host]
        if not isinstance(entry, dict) or entry.get("enabled") is not True:
            return False
        permitted = entry.get("models")
        if not isinstance(permitted, list) or not all(isinstance(m, str) and m for m in permitted):
            return False
        if model is not None and model not in permitted:
            return False
        pinned = Path(entry["executable"])
        if not pinned.is_absolute():
            return False
        cand = Path(executable)
        st_cand = os.stat(cand)
        st_pin = os.stat(pinned)
        if not (st_cand.st_mode & 0o100000):
            return False
        if st_cand.st_ino and st_pin.st_ino:
            if (st_cand.st_dev, st_cand.st_ino) != (st_pin.st_dev, st_pin.st_ino):
                return False
            key_p = os.path.normcase(str(pinned))
            actual_sha = verified_binary_sha256(cand, _key_path=key_p)
        else:
            path = cand.resolve(strict=True)
            if not path.is_file() or pinned.resolve(strict=True) != path:
                return False
            actual_sha = verified_binary_sha256(path, _key_path=os.path.normcase(str(path)))
        expected_sha = str(entry["sha256"])
        return hmac.compare_digest(actual_sha, expected_sha)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError):
        return False
