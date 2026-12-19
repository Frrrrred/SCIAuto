"""Native updater protocol tests: synthetic HTTP replies and inert PE-shaped bytes only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import unittest

API = "https://api.github.com/repos/Frrrrred/SCIAuto/releases"
WEB = "https://github.com/Frrrrred/SCIAuto/releases"
PREFIX = "SCIAuto-1.0.0-windows-x64"
OFFLINE = PREFIX+"-offline.exe"
NAMES = (OFFLINE, PREFIX+".exe", PREFIX+"-quick.zip", PREFIX+"-offline-quick.zip")
SOURCE = Path(__file__).resolve().parents[1]/"desktop"


def synthetic():
    # Minimal headers, no executable content. Refuse a nonstandard wrapper or a changed MSI.
    stub = bytearray(1024)
    stub[:2] = b"MZ"
    struct.pack_into("<I", stub, 60, 128)
    struct.pack_into("<IHH", stub, 128, 0x4550, 0x8664, 1)
    struct.pack_into("<HHH", stub, 148, 240, 2, 0x20B)
    struct.pack_into("<II", stub, 128+24+240+16, 512, 512)
    body = bytes.fromhex("d0cf11e0a1b11ae1") + b"fixture"*80
    return bytes(stub)+b"SCIAUTO1"+struct.pack("<q",len(body))+hashlib.sha256(body).digest()+body


def scenario(tag, *, installer=None, sums=None, mode="", outcome="blocked"):
    blobs = {name: b"synthetic-"+name.encode() for name in NAMES}
    blobs[OFFLINE] = installer if installer is not None else synthetic()
    if sums is None:
        sums = "".join(hashlib.sha256(b).hexdigest()+"  "+n+"\n"
                       for n,b in sorted(blobs.items())).encode()
    blobs["SHA256SUMS"] = sums
    assets = [dict(name=name, id=n, state="uploaded", size=len(data),
                   browser_download_url=f"{WEB}/download/{tag}/{name}", url=f"{API}/assets/{n}",
                   digest="sha256:"+hashlib.sha256(data).hexdigest())
              for n,(name,data) in enumerate(blobs.items(), 3333333333)]
    meta = dict(id=200,tag_name=tag,url=f"{API}/200", html_url=f"{WEB}/tag/{tag}", draft=False,
                prerelease=False,published_at="2020-01-02T00:00:00Z", assets=assets,
                body='Test braces { "quoted key": "escaped value" } and 科研')
    return dict(tag=tag,meta=meta,mode=mode,outcome=outcome,
                installer=base64.b64encode(blobs[OFFLINE]).decode(),sums=base64.b64encode(sums).decode())


def cases(tag):
    revision = int(tag.split("-r")[-1])
    newer = "v1.0.0-r"+str(revision+1)
    for mode in ("direct","redirect","chunked","keep"):
        yield scenario(newer, mode=mode, outcome="ok")
    for n in (revision,revision-1):
        yield scenario("v1.0.0-r"+str(n), outcome="current")
    for bad in ("v1.0.1-r99","v1.0.0-r099","v1.0.0-r0",newer+"-rc",newer+"\n"):
        yield scenario(bad)
    for key,value in (("draft", True),("prerelease",0),("id",True),("id",-1),("published_at","2100-01-01T00:00:00Z"),
                      ("url",API.replace("SCIAuto","foreign")+"/200"),("html_url",WEB+"/tag/"+tag)):
        row=scenario(newer)
        row["meta"][key]=value
        yield row
    for key,value in (("name","extra.exe"),("id",0),("id",3333333333),("size", True),("size", 0),
                      ("size",2**32),("digest","sha256:"+"0"*64),("digest","sha256:"+"A"*64),
                      ("state","starter"),("url",API+"/assets/1"),("browser_download_url",WEB+"/download/"+tag+"/other.exe")):
        row=scenario(newer)
        row["meta"]["assets"][2][key]=value
        yield row
    for op in ("missing","extra","duplicate"):
        row=scenario(newer)
        assets=row["meta"]["assets"]
        if op=="missing":
            assets.pop()
        elif op=="extra":
            assets.append(dict(assets[0],name="extra.exe",id=10))
        else:
            assets[3]=dict(assets[0])
        yield row
    # Keep the URL consistent so only the duplicate ID can fail.
    row=scenario(newer)
    assets=row["meta"]["assets"]
    for key in ("id","url"):
        assets[2][key]=assets[0][key]
    yield row
    # The canonical checksum file is intact, but GitHub advertises another digest for it.
    row=scenario(newer)
    row["meta"]["assets"][-1]["digest"]="sha256:"+"a"*64
    yield row
    # Alter an unused DOS stub byte. All structural and embedded MSI checks still pass.
    row=scenario(newer)
    exe=bytearray(base64.b64decode(row["installer"]))
    exe[30]^=1
    row["installer"]=base64.b64encode(exe).decode()
    yield row
    yield scenario(newer,mode="size-before-read")
    for mode in ("duplicate-json","nested-duplicate","bad-json","api-redirect","too-large","api-error","credentials","external",
                 "asset-timeout","http","nested","port","fragment","lookalike","api-content",
                 "exe-truncated","exe-wrong-size","exe-digest","sum-digest","sum-truncated","partial","encoded"):
        yield scenario(newer,mode=mode)
    for payload in (b"<html/>", synthetic()[:-1]+b"!", synthetic()+b"trailer",
                    synthetic().replace(b"SCIAUTO1",b"WRONGFMT"), synthetic().replace(b"\x64\x86",b"\x4c\x01",1)):
        yield scenario(newer,installer=payload)
    sums=base64.b64decode(scenario(newer)["sums"])
    for bad in (sums[:-1], sums+b"extra\n", sums[1:], sums.replace(b"  ",b" ",1),
                sums.replace(PREFIX.encode(),b"foreign",1), b"0"*64+sums[64:]):
        yield scenario(newer,sums=bad)
    yield scenario(newer,mode="junction")


@unittest.skipUnless(os.name=="nt","native Windows updater")
class NativeUpdate(unittest.TestCase):
    def test_offline_contract(self):
        import _winapi
        tag = re.search(r'const\s+string\s+Tag\s*=\s*"(v1\.0\.0-r\d+)"',
                        (SOURCE/"DesktopRevision.cs").read_text(encoding="utf8")).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            exe=root/"Probe.exe"
            compiler=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
            subprocess.run([compiler,"/nologo","/langversion:5","/platform:x64","/codepage:65001",
                            "/reference:System.Web.Extensions.dll","/out:"+str(exe),SOURCE/"DesktopRevision.cs",
                            SOURCE/"OfficialUpdate.cs",Path(__file__).with_name("OfficialUpdateTests.cs")],
                           cwd=root,check=True,timeout=60)
            rows=list(cases(tag))
            redirected=root/"redirected"
            redirected.mkdir()
            home=root/f"合成 测试 {len(rows)-1}"
            home.mkdir()
            _winapi.CreateJunction(str(redirected), str(home/"SCIAuto"))
            fixture=root/"synthetic.json"
            fixture.write_text(json.dumps(rows),encoding="utf8")
            result=subprocess.run([exe,fixture],cwd=root,timeout=80,capture_output=True,encoding="utf8",errors="replace")
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn(f"validated {len(rows)}", result.stdout)
            self.assertIn("quota protocol validated", result.stdout)
            self.assertEqual(list(redirected.iterdir()), [])
