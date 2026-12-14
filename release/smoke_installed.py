"""Exercise both public entry points from an installed wheel outside its checkout."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

HTTP = build_opener(ProxyHandler({}))


def project_roundtrip(url):
    parsed = urlsplit(url)
    origin = f"http://127.0.0.1:{parsed.port}"
    def rpc(action, data):
        req = Request(origin + "/local/" + action, json.dumps(data).encode(),
                      {"Origin": origin, "Authorization": "Bearer " + parsed.fragment,
                       "Content-Type": "application/json"})
        with HTTP.open(req, timeout=30) as response:
            return json.load(response)
    with HTTP.open(Request(origin + "/manuscript", headers={"Accept":"text/html"}), timeout=15) as response:
        if b"sciauto-open-app.js" not in response.read():
            raise ValueError("Missing public workbench")
    project = rpc("create", {"name": "Release verification"})
    chat = rpc("new-chat", {"project": project["id"]})
    result = rpc("conversation", {"project": project["id"], "chat": chat["id"]})
    if result["id"] != chat["id"]:
        raise ValueError("Conversation read-back differs")
    return project["id"]


def workbench(bin_dir, root, env):
    read, write = os.pipe()
    os.set_inheritable(write, True)
    handle = write
    options = {"pass_fds": (write,)}
    if os.name == "nt":
        import msvcrt
        handle = msvcrt.get_osfhandle(write)
        options = {"close_fds": False, "creationflags": subprocess.CREATE_NO_WINDOW}
    with (root/"launch.log").open("w+b") as log:
        suffix = ".exe" if os.name == "nt" else ""
        try:
            process = subprocess.Popen([str(bin_dir/("sciauto-workbench"+suffix)), "--no-browser",
                                        "--library", str(root/"projects"), "--port", "0",
                                        "--bootstrap-pipe", str(handle)],
                                       cwd=root, env=env, stdout=log, stderr=log, **options)
        finally:
            os.close(write)
        result = []
        def receive():
            with os.fdopen(read, "rb") as stream:
                header = stream.read(4)
                if len(header) == 4:
                    size, = struct.unpack("!I", header)
                    if size < 4096:
                        result.append(stream.read(size).decode())
        reader = threading.Thread(target=receive, daemon=True)
        reader.start()
        try:
            reader.join(40)
            if not result:
                log.seek(0)
                raise RuntimeError("Workbench startup failed: " + log.read().decode(errors="replace")[-1800:])
            return project_roundtrip(result[0])
        finally:
            process.terminate()
            process.wait(timeout=15)


def main():
    import sysconfig
    bin_dir = Path(sysconfig.get_path("scripts"))
    env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    for key in ("PYTHONPATH", "SCIAUTO_DIST_DIR", "SCIAUTO_RENDERER_DIR", "SCIAUTO_UI_MODE",
                "CLAWSGO_ASAR", "SCIAUTO_GATEWAY_URL"):
        env.pop(key, None)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Verify the shipped default, without forcing the expected workbench.
        env.update(SCIAUTO_BUILD_CACHE=str(root/"cache"))
        project = workbench(bin_dir, root, env)
        calls = [{"id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}},
                 {"method":"notifications/initialized"}, {"id":2,"method":"tools/list"},
                 {"id":3,"method":"tools/call","params":{"name":"prose_deai_audit",
                         "arguments":{"text":"The measured value was 7.","humanize":False}}}]
        data = "".join(json.dumps(dict(call,jsonrpc="2.0"))+"\n" for call in calls)
        mcp = bin_dir/("sciauto-research-mcp.exe" if os.name=="nt" else "sciauto-research-mcp")
        run = subprocess.run([str(mcp)], input=data, text=True, capture_output=True,
                             cwd=root, env=env, check=True, timeout=40, encoding="utf8")
        init, listed, called = [json.loads(line)["result"] for line in run.stdout.splitlines()]
        names = {row["name"] for row in listed["tools"]}
        if init["serverInfo"]["name"]!="sciauto-research-mcp" or "prose_deai_audit" not in names or called["isError"] or not called["structuredContent"]["ok"]:
            raise ValueError("Installed MCP could not process local sample")
        print(json.dumps({"platform":sys.platform,"python":sys.version.split()[0],"project":project,
                          "protocol":init["protocolVersion"],"toolCount":len(names),"sample":"prose_deai_audit"}))


if __name__ == "__main__":
    main()
