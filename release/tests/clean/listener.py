"""One closed-loop test fixture, using only a disposable runner's own new listener."""
import os
import socket
import subprocess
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
    if sys.stdin.readline().strip() == "after-rule":
        probe = """
        $end=(Get-Date).AddSeconds(35)
        $policy=New-Object -ComObject HNetCfg.FwPolicy2
        while((Get-Date) -lt $end){
            try {
                $r=$policy.Rules.Item('SCIAuto bridge TCP %d')
                if($r.ApplicationName -eq $env:TEST_PYTHON -and $r.LocalPorts -eq '%d'){exit 0}
            }catch{}
            Start-Sleep -Milliseconds 80
        }
        exit 1
        """ % (address[1],address[1])
        subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",probe],
                       env=dict(os.environ, TEST_PYTHON=sys.executable), check=True, timeout=40)
        listener.settimeout(25)
        while True:
            try:
                listener.accept()[0].close()
            except OSError:
                break
