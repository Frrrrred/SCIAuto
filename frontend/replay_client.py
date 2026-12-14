"""Read or continue a single delegated SCIAuto task over its selected loopback tunnel."""
import base64
import hashlib
import json
from urllib.request import Request,ProxyHandler,build_opener


class Subscription:
    def __init__(self,port,task,token):
        if type(port) is not int or not 0<port<65536:raise ValueError("无效的本地端口")
        self.address="http://127.0.0.1:"+str(port)
        self.task,self.token=task,token
        self.opener=build_opener(ProxyHandler({}))

    def call(self,op,**fields):
        payload={"task":self.task,**fields}
        req=Request(self.address+"/"+op,data=json.dumps(payload).encode(),headers={
            "Authorization":"Bearer "+self.token,"Content-Type":"application/json"})
        with self.opener.open(req,timeout=12) as response:return json.load(response)

    def resume(self,operation):
        return self.call("resume",operation=operation)

    def events(self,cursor=None,limit=100):
        batch=self.call("events",cursor=cursor,limit=limit)
        if batch["task"]!=self.task:raise ValueError("任务不一致")
        if cursor is not None:
            expected=range(cursor+1,cursor+len(batch["events"])+1)
            if [r["sequence"] for r in batch["events"]]!=list(expected):raise ValueError("事件序号不连续")
        return batch

    def artifact(self,version):
        item=self.call("artifact",version=version)
        raw=base64.b64decode(item["data"],validate=True)
        if item["version"]!=version or hashlib.sha256(raw).hexdigest()!=version:raise ValueError("产物版本不一致")
        return item["type"],raw
