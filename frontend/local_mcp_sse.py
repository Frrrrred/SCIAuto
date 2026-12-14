"""Legacy HTTP+SSE transport with a dedicated event stream and same-origin POSTs."""
from contextlib import ExitStack,closing
import json
from urllib.parse import urljoin,urlsplit
import local_mcp_stream as wire

def origin(u):
    return u.scheme,u.hostname,u.port or (443 if u.scheme == "https" else 80)

def endpoint_path(base,target):
    u=urlsplit(urljoin(base,target))
    if origin(u)!=origin(urlsplit(base)) or u.username is not None or u.fragment:
        raise wire.McpFailure("SSE 消息端点必须与登记地址同源")
    return u.path+("?"+u.query if u.query else "")

class Legacy:
    protocol="2024-11-05"
    def __init__(self,config,guard,headers,location):
        self.base=config["url"];self.guard=guard;self.headers=headers
        self.scheme = urlsplit(self.base).scheme
        self.host,self.port,self.path=location
        self.stack=ExitStack();self.seq=0;self.stream=None

    def connect(self, deadline):
        conn = self.stack.enter_context(closing(wire.connection(self.scheme, self.host, self.port, deadline)))
        self.stream_socket = conn.sock
        with deadline.interrupt(self.stream_socket):
            self.open_stream(conn)

    def open_stream(self, conn):
        conn.request("GET",self.path,headers=self.headers|{"Accept":"text/event-stream"})
        self.stream=self.stack.enter_context(conn.getresponse())
        if self.stream.status!=200:wire.status(self.stream.status)
        if self.stream.headers.get_content_type()!="text/event-stream":raise wire.McpFailure("MCP SSE 服务未返回事件流")
        event,data=next(wire.events(self.stream))
        if event!="endpoint":raise wire.McpFailure("MCP SSE 首个事件缺少消息端点")
        self.post_path=endpoint_path(self.base,data)

    def exchange(self,method,params=None,notify=False):
        self.guard()
        deadline = wire.Deadline(wire.TIMEOUT)
        if self.stream is None:wire.exchange_io("initialize",lambda: self.connect(deadline))
        self.seq+=1
        packet=wire.packet(self.seq,method,params,notify)
        def send():
            with deadline.interrupt(self.stream_socket), deadline.interrupt(conn.sock):
                return self.post(conn,packet,notify)
        with closing(wire.exchange_io("connect", lambda: wire.connection(self.scheme,self.host,self.port,deadline))) as conn:
            return wire.exchange_io(method,send)

    def post(self,conn,packet,notify):
        conn.request("POST",self.post_path,json.dumps(packet).encode(),self.headers|{"Content-Type":"application/json"})
        with conn.getresponse() as res:
            if res.status!=202:wire.status(res.status)
        if not notify:return wire.response_message(self.stream,self.seq)

    def close(self):self.stack.close()
