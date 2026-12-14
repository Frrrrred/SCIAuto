"""Read public page metadata for an explicitly opened link card."""
import base64
from contextlib import closing
from html.parser import HTMLParser
import http.client
import socket
import ssl
from urllib.parse import urljoin
from local_public_http import endpoint as public_endpoint, public_ip

LIMIT=256*1024


class Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields={}
        self.title=""
        self.in_title=False

    def handle_starttag(self,tag,attrs):
        if tag=="title":
            self.in_title=True
        if tag=="meta":
            values=dict(attrs)
            key=(values.get("property") or values.get("name") or "").lower()
            self.fields.setdefault(key,(values.get("content") or "").strip()[:2048])

    def handle_endtag(self,tag):
        if tag=="title":
            self.in_title=False

    def handle_data(self,data):
        if self.in_title:
            self.title=(self.title+data)[:512]


def endpoint(url):
    if not isinstance(url,str) or len(url)>2048:
        raise ValueError("无效的链接")
    return public_endpoint(url)


def response(url):
    parsed,port=endpoint(url)
    host=parsed.hostname.encode("idna").decode()
    connection=http.client.HTTPConnection(host,port,timeout=3)
    with closing(connection):
        connection.sock=socket.create_connection((public_ip(host,port),port),timeout=3)
        if parsed.scheme=="https":
            connection.sock=ssl.create_default_context().wrap_socket(connection.sock,server_hostname=host)
        path=parsed.path or "/"
        connection.request("GET",path+("?"+parsed.query if parsed.query else ""),headers={"User-Agent":"SCIAuto Link Preview"})
        reply=connection.getresponse()
        if reply.status in (301,302,303,307,308):
            return "redirect",reply.getheader("Location")
        if reply.status!=200:
            raise ValueError("页面不可访问")
        return reply.headers.get_content_type(),reply.read(LIMIT+1)


def resource(url):
    for _ in range(3):
        mime,body=response(url)
        if mime!="redirect":
            return mime,body,url
        if not body:
            break
        url=urljoin(url,body)
    raise ValueError("页面跳转过多")


FAILED=(ValueError,OSError,http.client.HTTPException)
def thumbnail(url):
    try:
        mime,body,_=resource(url)
        marks={"image/png":b"\x89PNG\r\n\x1a\n","image/jpeg":b"\xff\xd8\xff","image/gif":b"GIF8"}
        if mime in marks and body.startswith(marks[mime]) and len(body)<=LIMIT:
            return "data:"+mime+";base64,"+base64.b64encode(body).decode()
    except FAILED:
        pass
    return None


def preview(url):
    parsed,_=endpoint(url)
    data={"host":parsed.hostname}
    try:
        mime,body,final=resource(url)
        if mime!="text/html":
            return data
        meta=Metadata()
        meta.feed(body[:LIMIT].decode("utf-8","replace"))
        fields=meta.fields
        data.update(title=fields.get("og:title") or meta.title.strip(),
                    description=fields.get("og:description") or fields.get("description",""))
        if fields.get("og:image"):
            data["image"]=thumbnail(urljoin(final,fields["og:image"]))
    except FAILED:
        pass
    return data
