"""Loopback receiver for a single task. Every request revalidates its scoped grant."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json

from local_replay_store import object_read


class Receiver(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,store,task):
        self.store,self.task=store,task
        super().__init__(("127.0.0.1",0),Handler)


class Handler(BaseHTTPRequestHandler):
    max_body=4096
    def log_message(self,*args):pass

    def reply(self,status,body):
        data=json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        try:
            args=self.parameters()
            value=self.dispatch(self.headers["Authorization"][7:],args)
        except PermissionError:return self.reply(403,{"error":"设备授权已失效"})
        except KeyError:return self.reply(404,{"error":"记录不存在"})
        except (TypeError,ValueError):return self.reply(400,{"error":"请求参数无效"})
        self.reply(200,value)

    def parameters(self):
        if self.headers.get("Origin") or not self.headers.get("Authorization","").startswith("Bearer "):
            raise PermissionError()
        length=int(self.headers.get("Content-Length",0))
        if not 0<length<=self.max_body:raise ValueError()
        args=json.loads(self.rfile.read(length))
        if not isinstance(args,dict):raise ValueError()
        return args

    def dispatch(self,token,args):
        store,task=self.server.store,self.server.task
        if args.get("task")!=task:raise PermissionError()
        if self.path=="/events":return store.subscribe(task,token,args.get("cursor"),args.get("limit",100))
        if self.path=="/ack":return store.ack(task,token,args["sequence"])
        if self.path=="/resume":return store.device_resume(task,token,args.get("operation"))
        with store.delegated(task,token) as (db,_):
            if self.path=="/artifact":return object_read(db,task,args["version"])
            raise KeyError()
