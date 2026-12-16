"""Drive a clean, running SCIAuto Docker stack via an actual CC Switch process."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from threading import Thread

from cc_real import LABEL, LOOP, ThreadingHTTPServer, Upstream, check, seed

# The test process inside the web container cannot access the host's provider files.
WEB_CHECK = """
import os
from workbench.host_pair import HostPair
from sciauto.messages import parse_chunks
client = HostPair(os.environ["SCIAUTO_HOST_PAIR"])
view = client.hindsight("graph", "sciauto-"+"c"*32, {})
assert view["consoleAvailable"] and not view["graph"]["nodes"]
print("SCIAutoMemory empty bank and console verified through host pair")
row, = client.catalog()
ident = row["id"]
assert ident == "ccs-claude-lab--claude-lab-sample"
print("Docker web catalog", ident)
class Sink:
    data = bytearray()
    def sendall(self, data):
        self.data.extend(data)

out = Sink()
client.messages(dict(model=ident, max_tokens=64, stream=True,
                     messages=[dict(role="user",content="What is 23 + 19?")]),
                out, expected_route=row["sciautoRouteSha256"])
header, _, content = bytes(out.data).partition(b"\\r\\n\\r\\n")
assert header.startswith(b"HTTP/1.1 200 ")
stop, chunks = parse_chunks([content], ident, lambda *_: None, strict_model=True)
assert stop == "end_turn" and [x.get("text") for x in chunks] == ["42"]
print("Docker -> host bridge -> CC Switch -> synthetic provider: 42, end_turn")
"""

def main():
    check(os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and
          os.environ.get("GITHUB_REPOSITORY") == "Frrrrred/SCIAuto", "hosted runner only")
    home = Path.home() / ".cc-switch"
    check(not home.exists(), "nonempty profile")
    with ThreadingHTTPServer((LOOP, 0), Upstream) as server:
        server.posts = []
        seed(home, server.server_port)
        Thread(target=server.serve_forever, daemon=True).start()
        proc = subprocess.Popen(["cc-switch"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(75):
                check(proc.poll() is None, "cc-switch exited")
                try:
                    row = json.loads((home/"live-state.json").read_bytes())["apps"]["claude"]
                    if row.get("attached") and row.get("proxy_route") == LABEL:
                        with socket.create_connection((LOOP, 15721), timeout=1):
                            break
                except (OSError, ValueError, KeyError):
                    pass
                time.sleep(1)
            else:
                raise TimeoutError("isolated CC Switch didn't attach")
            subprocess.run(["docker","exec","-i","--user","sciauto",sys.argv[1],
                            "python3","-IB","-"], input=WEB_CHECK, text=True, check=True, timeout=80)
            check(server.posts == [True], "exactly one mapped stream")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=20)
            server.shutdown()

if __name__ == "__main__":
    main()
