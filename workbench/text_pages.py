"""Read project text in bounded blocks while retaining complete-file evidence only at EOF."""
import codecs
from collections import deque
import hashlib
import io
import time


BLOCK = 64 << 10
SCAN_BYTES = 32 << 20
SCAN_SECONDS = 5
DISPLAY = 32_000


class Scan:
    def __init__(self, stream, size):
        self.stream = stream
        self.size = size
        self.digest = hashlib.sha256()
        self.bytes = 0
        self.lines = 0
        self.status = "pending"

    def rows(self, prefix_limit, query="", *, reject_binary=False):
        decoder = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder("utf-8-sig")("replace"),True)
        deadline = time.monotonic() + SCAN_SECONDS
        prefix = carry = ""
        length = 0
        hit = False
        while self.bytes < self.size:
            left = min(BLOCK,SCAN_BYTES-self.bytes,self.size-self.bytes)
            if left <= 0 or time.monotonic() >= deadline:
                self.status = "byte-limit" if left <= 0 else "time-limit"
                break
            raw = self.stream.read(left)
            if not raw:
                raise ValueError("读取期间工程文件已更改")
            if reject_binary and self.bytes<4096 and b"\0" in raw[:4096-self.bytes]:
                raise ValueError("单次读取二进制文件超过 8 MiB，请使用 Python 脚本流式处理")
            self.bytes += len(raw)
            self.digest.update(raw)
            parts = decoder.decode(raw, final=self.bytes==self.size).split("\n")
            for index,part in enumerate(parts):
                length += len(part)
                prefix += part[:max(0,prefix_limit-len(prefix))]
                if query and not hit:
                    folded = carry + part.casefold()
                    hit = query in folded
                    carry = folded[-(len(query)-1):] if len(query)>1 else ""
                if index < len(parts)-1:
                    self.lines += 1
                    yield self.lines,prefix,length>len(prefix),hit
                    prefix = carry = ""
                    length = 0
                    hit = False
        else:
            self.status = "complete"
        if length:
            self.lines += 1
            yield self.lines,prefix,length>len(prefix),hit


def page(stream,size,path,args):
    start = max(1,int(args.get("start_line") or 1))
    requested = int(args.get("end_line") or start+199)
    end = max(start,min(requested,start+1999))
    scan = Scan(stream,size)
    pieces = []
    remaining = DISPLAY
    clipped = False
    for number,line,long_line,_ in scan.rows(DISPLAY,reject_binary=True):
        if start <= number <= end:
            item = ("\n" if pieces else "") + str(number) + ": " + line
            if remaining:
                pieces.append(item[:remaining])
            clipped |= long_line or len(item)>remaining
            remaining -= min(len(item),remaining)
    complete = scan.status == "complete"
    return {"ok":True,"path":path,"content":"".join(pieces),"startLine":start,"endLine":min(end,scan.lines),
            "contentTruncated":clipped or not complete or end < min(requested,scan.lines),
            "truncated":clipped or not complete or end<scan.lines,"totalLines":scan.lines if complete else None,
            "sourceSha256":scan.digest.hexdigest() if complete else None,"scanStatus":scan.status,"scannedBytes":scan.bytes}


def search(stream,size,path,query,max_hits):
    if len(query)>1024:
        raise ValueError("检索词长度超过 1024 字符")
    scan = Scan(stream,size)
    prior = deque(maxlen=5)
    hits = []
    for number,line,_,match in scan.rows(240,query.casefold()):
        prior.append(f"L{number}: {line}")
        if match:
            hits.append({"line":number,"path":path,"snippet":"\n".join(prior)})
            if len(hits)==max_hits:
                scan.status = "hit-limit"
                break
    return {"ok":True,"path":path,"query":query,"count":len(hits),"hits":hits,
            "scanStatus":scan.status,"scannedBytes":scan.bytes,"truncated":scan.status!="complete"}
