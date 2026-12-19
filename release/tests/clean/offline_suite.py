"""Run under the installed workbench venv, without adding paths from the checkout."""
import hashlib
import json
import os
import signal
import sys
from datetime import datetime
from pathlib import Path
from http.client import HTTPConnection
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch


attempted = []


def loopback_only(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        host = args[1][0] if event == "socket.connect" else args[0]
        if host not in ("127.0.0.1", "::1", "localhost"):
            attempted.append(event)
            raise PermissionError("Only loopback is available to the offline Python suite")


sys.addaudithook(loopback_only)

from frontend import local_official_inputs
from workbench import capability_matrix, harness_rules, research_mcp_server as mcp
from workbench import skill_router, submission_calendar


def check_origin(app):
    if sys.flags.optimize:
        raise RuntimeError("Checks require Python assertions")
    data = json.loads((app / "components.json").read_bytes())
    assert sys.flags.isolated and sys.prefix != sys.base_prefix
    for module in (local_official_inputs, mcp, skill_router, submission_calendar):
        assert Path(module.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    assert len(data["desktopTools"]) == 2
    from release.desktop import science_bundle
    from workbench import cc_native
    for module in (science_bundle, cc_native):
        assert Path(module.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    assert callable(science_bundle.check_bundle)
    assert callable(cc_native.discover)
    with (app / data["wheel"]).open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == data["wheelSHA256"]
    print("installed", data["applicationCommit"], sys.version.split()[0])


def check_offline_capabilities():
    raw = capability_matrix.sample_pdf()
    for pages in (None, [1]):
        text, clipped, _ = local_official_inputs._pdf(raw, 96000, {}, hashlib.sha256(raw).hexdigest(), pages)
        assert "SCIAuto offline PDF" in text and not clipped
    for zone, hours in (("Asia/Shanghai", 8), ("America/New_York", -5)):
        instant = datetime(2026, 1, 10, tzinfo=submission_calendar.calendar_zone(zone))
        assert instant.utcoffset().total_seconds() == hours * 3600
    assert "C:/Users/Administrator/" not in harness_rules.prompt("example", "intake").replace(chr(92), "/")
    assert "sciauto-literature-audit" in {s["slug"] for s in skill_router.discover_builtin_skills()}
    tools = mcp.handle_jsonrpc_message({"id": 1, "jsonrpc": "2.0", "method": "tools/list"})["result"]["tools"]
    assert any(tool["name"] == "paper_search" for tool in tools)
    print("PDF text and page selection, zones, skills, MCP registry passed")


check_origin(Path(sys.argv[1]))
check_offline_capabilities()
os.environ['SCIAUTO_INTERNAL_RPC_SECRET']='sandbox-test-only'
def trial(sig):
 server=mcp.build_http_server("127.0.0.1",0)
 def worker():
  c=HTTPConnection(*server.server_address,timeout=5)
  try:
   c.request('GET','/healthz')
   return json.load(c.getresponse())['service']
  finally:
   c.close()
   signal.raise_signal(sig)
 with ThreadPoolExecutor(max_workers=1) as pool,patch.object(mcp,'build_http_server',return_value=server):
  result=pool.submit(worker)
  status=mcp.serve_http(*server.server_address)
  assert status==0 and server.fileno()==-1
  print('MCP',sig.name,result.result(),status)
trial(signal.SIGTERM)
trial(signal.SIGINT)
from statistics import linear_regression
x=[1,2,3,4,5,6]
y=[6,5,10,11,13,15]
a,b=linear_regression(x,y)
sse=sum((a*z+b-q)**2 for z,q in zip(x,y))
assert abs(a-2)<1e-6 and abs(b-3)<1e-6 and abs(sse-6)<1e-6
print('fit',a,b,sse)
assert not attempted, "Unexpected nonlocal request during offline tests"
print("offline capabilities verified")
