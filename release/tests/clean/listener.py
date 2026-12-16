"""One closed-loop test fixture, using only a disposable runner's own new listener."""
import hashlib
import os
import socket
import time
import sys

if os.name != "nt" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
    raise SystemExit("GitHub-hosted Windows runner required")

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    address = listener.getsockname()
    # Keep the single-slot listener busy until the test asks it to accept.
    clients = []
    for _ in range(4):
        try:
            clients.append(socket.create_connection(address, timeout=0.5))
        except OSError:
            break
    print(address[1], flush=True)
    if len(sys.argv) == 1:
        sys.stdin.readline()
    else:
        data = f"{sys.argv[1]}|bridge|{sys.executable.upper()}|{address[1]}"
        marker = "SCIAuto.Loopback.v1." + hashlib.sha256(data.encode()).hexdigest().upper()
        # Only watch our own test rule. The original helper verifies active
        # and persistent policy independently before reporting success.
        import winreg
        path = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            for _ in range(350):
                try:
                    winreg.QueryValueEx(key, marker)
                    break
                except FileNotFoundError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("no test rule observed")
        listener.settimeout(25)
        while True:
            try:
                listener.accept()[0].close()
            except OSError:
                break
