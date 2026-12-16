import sys,json,socket,subprocess,os,signal,threading
from pathlib import Path
app=Path(sys.argv[1])
m=json.loads((app/'components.json').read_bytes())
whl=app/m['wheel']
sys.path.insert(0,str(whl))
from workbench import research_mcp_server as mcp,container_rpc
from http.client import HTTPConnection
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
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
