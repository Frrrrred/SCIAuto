"""Send a project-scoped image request to the official OpenAI HTTPS endpoint."""
from contextlib import closing
from http.client import HTTPSConnection
from local_image_references import packet
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

from local_image_attempts import rejected
from sciauto.catalog import service_error, ServiceResponseError
from sciauto.image_credentials import read

HOST = "api.openai.com"
LIMIT = 24 << 20


def connection():
    proxy = getproxies().get("https")
    if not proxy or proxy_bypass(HOST):
        return HTTPSConnection(HOST, timeout=300)
    address = urlsplit(proxy if "://" in proxy else "http://" + proxy)
    if address.scheme != "http" or not address.hostname or address.username or address.password:
        raise ValueError("当前 Images 系统代理不支持 HTTPS CONNECT")
    conn = HTTPSConnection(address.hostname, address.port or 80, timeout=300)
    conn.set_tunnel(HOST, 443)
    return conn


def result(response, count=1):
    if response.status != 200:
        media=response.headers.get_content_type().encode("ascii")
        error=response.read(65537)
        outcome=service_error(response.status,media,error if len(error)<=65536 else b"")
        raise ServiceResponseError(outcome.status,rejected(outcome))
    if response.headers.get_content_type() != "application/json":
        raise ValueError("Images 服务未返回 JSON")
    data = response.read(LIMIT * count + 1)
    if len(data) > LIMIT * count:
        raise ValueError("Images 响应过大")
    return data


def generate(key, body, dispatch, *, authority=None):
    from sciauto.route_policy import require_image_admission
    model = body.get("model") or "gpt-image-2"
    require_image_admission("https://api.openai.com", model, authority)
    path,mime,data = packet(body)
    headers = {"Authorization": "Bearer " + key, "Content-Type": mime, "Accept": "application/json"}
    with closing(connection()) as conn:
        conn.connect()
        def send():
            from workbench import telemetry
            require_image_admission("https://api.openai.com",model,authority)
            telemetry.record_dispatch("image", model)
            conn.request("POST", path, data, headers)
        dispatch(send)
        return result(conn.getresponse(),body.get("n",1))
