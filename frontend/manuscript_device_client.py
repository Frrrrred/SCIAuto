"""SCIAuto document device client. A saved connection is used only on the selected SSH loopback tunnel."""
import hashlib
import json
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener


class DocumentClient:
    def __init__(self, port, document, token):
        if type(port) is not int or not 0 < port < 65536:
            raise ValueError("无效的回环端口")
        self.port,self.document,self.token = port,document,token
        self.opener = build_opener(ProxyHandler({}))
        self.conflict = None

    def call(self, op, **args):
        request = Request(f"http://127.0.0.1:{self.port}/{op}",
                          json.dumps(dict(args,document=self.document)).encode(),
                          headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json"})
        with self.opener.open(request,timeout=15) as response:
            return json.load(response)

    def read(self, rev):
        row = self.call("read",rev=rev)
        if row["rev"]!=rev or hashlib.sha256(row["source"].encode()).hexdigest()!=row["sha256"]:
            raise ValueError("文稿版本或摘要不一致")
        return row

    def events(self):
        return self.call("events")

    def ack(self, sequence):
        return self.call("ack",sequence=sequence)

    def submit(self, operation, base, source):
        try:
            return self.call("submit",operation=operation,base=base,source=source)
        except HTTPError as error:
            if error.code != 409:
                raise
            with error:
                self.conflict=json.load(error)
            return self.conflict
