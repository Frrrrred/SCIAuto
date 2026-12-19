"""Opt-in Windows test. Requires the four already-installed local Docker role images.

Run: python -B release/tests/docker_update_smoke.py --run-isolated
Append --gate-only to test just the PID 1 admission hold with candidate web code.
Uses a private Compose namespace, local named pipe and synthetic volumes only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid

SOURCE = Path(__file__).resolve().parents[1] / "desktop"
WORK = SOURCE.parents[1] / "artifacts/docker-smoke"
PIPE = "npipe:////./pipe/dockerDesktopLinuxEngine"
ROLES = dict(workbench="workbench", paper="paper-mcp", science="science-runner", typesetter="typesetter")
LABEL = "sciauto.update.smoke"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


# The native product classes run unmodified. The parent mediates every Docker
# request and injects a failure only into the disposable role tags and state.
DRIVER = r"""
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Collections.Generic;
using System.Web.Script.Serialization;

class Smoke {
    static JavaScriptSerializer json = new JavaScriptSerializer();
    static string Run(params string[] args) {
        Console.WriteLine(json.Serialize(args));
        string line = Console.ReadLine();
        if (line == null) throw new IOException("Smoke controller disconnected");
        return json.Deserialize<string>(line);
    }
    static void Main(string[] args) {
        Console.InputEncoding = Console.OutputEncoding = new UTF8Encoding(false);
        var images = json.Deserialize<Dictionary<string,string>>(File.ReadAllText("tags.json"));
        int port = int.Parse(args[1]);
        var config = BuildLocalComposeObject(images.Keys.ToList(), "1.0.0", port);
        Run("start-fixture", json.Serialize(config));
        var inventory = new DockerInventory(Run, args[0], images, new Dictionary<string,string>(), port);
        string before = inventory.Inspect(true);
        if (args[2] == "gate") {
            Run("check-gate", before);
            if (inventory.Inspect(true) != before) throw new Exception("Web container replaced");
            Run("complete-fixture");
            return;
        }
        string volumes = inventory.VolumeIdentity();
        Run("check-activity", before);
        var snapshot = new DockerUpdateSnapshot(Run, images, inventory, Directory.GetCurrentDirectory());
        snapshot.Pin();
        Run("replace-fixture");
        snapshot.CheckVolumes();
        bool blocked = false;
        try { inventory.Inspect(true); }
        catch (IOException) { blocked = true; }
        if (!blocked) throw new Exception("Failed replacement accepted");
        snapshot.Restore();
        Run("restore-fixture", ExternalVolumes(args[0], images));
        snapshot.CheckVolumes();
        string after = inventory.Inspect(true);
        if (after == before || volumes != inventory.VolumeIdentity())
            throw new Exception("Expected a new web container with the original volumes");
        Run("check-restored", after);
        snapshot.Complete();
        if (snapshot.Retained || Directory.Exists(snapshot.Backup))
            throw new Exception("Rollback pins not released");
        Run("complete-fixture");
    }
"""


def compile_driver(folder):
    desktop = (SOURCE / "Desktop.cs").read_text(encoding="utf8")
    roles = desktop[desktop.index("    static readonly Dictionary<string, string> RoleSuffix"):
                    desktop.index("    static readonly Dictionary<string, string> RoleDockerfile")]
    compose = desktop[desktop.index("    static Dictionary<string, object> RoleService("):
                      desktop.index("    static IEnumerable<string> HostPythonCandidates(")]
    # Use the exact production reference builder without consulting the current
    # user's setup profile, project SID or Docker endpoint.
    update = (SOURCE / "DockerUpdate.cs").read_text(encoding="utf8")
    method = update[update.index("    static void UpdateComposeUp("):]
    references = method[method.index("        var sources="):method.index("        string file=")]
    external = """
    static string ExternalVolumes(string project, Dictionary<string,string> images) {
        var live = new { images=images };
        var data = json.Deserialize<Dictionary<string,object>>(File.ReadAllText("compose.active.json"));
        var bindings = new Dictionary<string,string>();
    """ + references + """
        return json.Serialize(new { volumes=references });
    }
    """
    (folder / "Smoke.cs").write_text(DRIVER + roles + compose + external + "}\n", encoding="utf8")
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([compiler, "/nologo", "/codepage:65001", "/r:System.Web.Extensions.dll",
                    "Smoke.cs", SOURCE / "DockerInventory.cs", SOURCE / "DockerUpdateSnapshot.cs"],
                   cwd=folder, check=True, timeout=45)


class Fixture:
    def __init__(self, folder, gate_only=False):
        self.root = folder
        self.gate_only = gate_only
        self.name = "sciauto-smoke-" + uuid.uuid4().hex
        self.prefix = "local/" + self.name + "-"
        self.tags = {role: self.prefix + role + ":" + self.name for role in ROLES}
        self.docker = Path(shutil.which("docker.exe")).resolve()
        # Do not use inherited contexts, .env, volume overrides, proxies or registries.
        self.env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP", "PATH")}
        self.env.update(DOCKER_CONFIG=str(folder), COMPOSE_DISABLE_ENV_FILE="1")
        plugins = self.docker.parent.parent / "cli-plugins"
        self.write("config.json", {"cliPluginsExtraDirs": [str(plugins)]})
        self.write("tags.json", self.tags)
        (folder / "empty.env").touch()
        self.compose = ["compose", "--env-file", "empty.env", "-p", self.name, "-f", "compose.active.json"]
        self.sources = {}

    def write(self, name, data):
        (self.root / name).write_text(json.dumps(data), encoding="utf8")

    def run(self, *args, expected=(0,)):
        result = subprocess.run([self.docker, "--host", PIPE, *args], cwd=self.root, env=self.env,
                                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf8", timeout=125)
        if result.returncode not in expected:
            raise RuntimeError(f"Docker {args[:2]} exited {result.returncode}: {result.stderr[-900:]}")
        text = result.stdout.strip()
        return (result.returncode, text) if len(expected)>1 else text

    def owned(self, kind):
        cmd = {"container": ["ps", "-a", "--no-trunc"], "network": ["network", "ls", "--no-trunc"],
               "volume": ["volume", "ls"]}[kind]
        return self.run(*cmd, "-q", "--filter", f"label={LABEL}={self.name}").splitlines()

    def aliases(self):
        return self.run("image", "ls", "--filter", "reference="+self.prefix+"*:*",
                        "--format", "{{.Repository}}:{{.Tag}}").splitlines()

    def cleanup(self):
        for kind in ("container", "network", "volume"):
            owned = self.owned(kind)
            if owned:
                self.run(kind, "rm", *(["-f"] if kind == "container" else []), *owned)
            require(not self.owned(kind), "Leaked smoke "+kind)
        for tag in self.aliases():
            require(tag.startswith(self.prefix), "Unexpected tag scope")
            self.run("image", "rm", "--no-prune", tag)
        require(not self.aliases(), "Leaked smoke tags")
        print("Verified cleanup: no smoke containers, networks, volumes or tags", flush=True)

    def original(self):
        return {role: self.run("image", "inspect", "--format", "{{.Id}}", tag)
                for role, tag in self.tags.items()}

    def service_ids(self):
        rows = self.run("ps", "-a", "--no-trunc", "--filter", f"label={LABEL}={self.name}",
                        "--format", '{{.Label "com.docker.compose.service"}} {{.ID}}')
        ids = dict(row.split() for row in rows.splitlines())
        require(len(ids) == 5, "Expected five fixture containers")
        return ids

    def candidate_web(self, compose):
        self.run(*compose, "create", "--no-build", "--pull", "never")
        web = self.service_ids()["sciauto-web"]
        state = self.run("container","inspect","--format","{{.State.Status}} {{.Config.Image}}",web)
        require(state == "created "+self.tags["workbench"], "Not a fresh isolated test container")
        self.hashes = {}
        for name in ("local_server.py", "local_update_idle.py"):
            local = SOURCE.parents[1] / "frontend" / name
            target = "/app/frontend/"+name
            self.hashes[target] = hashlib.sha256(local.read_bytes()).hexdigest()
            self.run("cp", str(local), web+":"+target)
        return web

    def up(self, *services, overlay="labels.json"):
        compose = [*self.compose, "-f", overlay]
        candidate = self.candidate_web(compose) if self.gate_only else None
        self.run(*compose, "up", "-d", "--no-build", "--pull", "never",
                 "--no-recreate" if candidate else "--force-recreate",
                 *(["--no-deps"] if services else ["--wait", "--wait-timeout", "100"]), *services)
        self.ids = self.service_ids()
        if candidate:
            require(self.ids["sciauto-web"] == candidate, "Candidate was replaced")
            script = ("import sys,hashlib,pathlib; "
                      "print(*(hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest() for p in sys.argv[1:]))")
            hashes = self.run("exec", candidate, "python3", "-IB", "-c", script, *self.hashes)
            require(hashes.split() == list(self.hashes.values()), "Candidate digest mismatch")
            print("Verified both candidate module digests", hashes, flush=True)

    def start(self, config, port):
        print("Creating isolated fixture", self.name, flush=True)
        for group in ("services", "networks"):
            for item in config[group].values():
                item["labels"] = {LABEL: self.name}
        # Compose forbids labels on external volumes. Label only at creation.
        self.write("labels.json", {"volumes":{key:{"labels":{LABEL:self.name}} for key in config["volumes"]}})
        # Docker 29 omits published ports for internal-only networks. Keep
        # Desktop's loopback publication but disable outbound masquerading.
        config["networks"]["sciauto_egress"]["driver_opts"] = {
            "com.docker.network.bridge.enable_ip_masquerade": "false"}
        for name, vol in config["volumes"].items():
            vol["name"] = self.name+"_"+name
        image_roles = {"local/sciauto-"+suffix+":1.0.0": role for role, suffix in ROLES.items()}
        for image, role in image_roles.items():
            identity = self.run("image", "inspect", "--format", "{{.Id}}", image)
            self.run("image", "tag", identity, self.tags[role])
            self.sources[role] = identity
        for service in config["services"].values():
            role = image_roles[service["image"]]
            service.update(image=self.tags[role], pull_policy="never", restart="no", dns=["127.0.0.1"])
            service.pop("extra_hosts", None)
            if "healthcheck" in service:
                service["healthcheck"].update(start_interval="3s", timeout="4s")
            if "SCIAUTO_ROLE_IMAGE" in service.get("environment", {}):
                service["environment"]["SCIAUTO_ROLE_IMAGE"] = self.tags[role]
            require(all(v.split(":")[0] in config["volumes"] for v in service["volumes"]), "Non-fixture mount")
        self.write("compose.active.json", config)
        self.write("setup-profile.json", {"mode":"local-docker", "roles":list(ROLES), "imageTags":self.tags,
                                          "port":port, "composeFile":str(self.root/"compose.active.json")})
        self.files = {f:(self.root/f).read_bytes() for f in ("setup-profile.json", "compose.active.json")}
        self.config = config
        self.up()
        print("All four services healthy, IPC init exited", flush=True)

    def check_mounts(self, web):
        require(web == self.ids["sciauto-web"], "Web ID mismatch")
        require(len(self.owned("volume")) == 5 and len(self.owned("container")) == 5, "Fixture count mismatch")
        markers = {}
        for name, service in self.config["services"].items():
            cid = self.ids[name]
            mounts = json.loads(self.run("inspect", "--format", "{{json .Mounts}}", cid))
            actual = {(m["Name"], m["Destination"], m["RW"]) for m in mounts if m["Type"] != "tmpfs"}
            expected = {(self.name+"_"+v.split(":")[0], v.split(":")[1], not v.endswith(":ro"))
                        for v in service["volumes"]}
            require(actual == expected, "Incorrect volume mounts for "+name)
            for vol, target, writable in actual:
                if writable and name in ("sciauto-web","sciauto-science-runner"):
                    markers[vol] = (cid, target+"/.update-smoke")
        require(set(markers) == set(self.owned("volume")), "Incomplete marker coverage")
        return markers

    def probe(self, web, expected):
        encoded = base64.b64encode((SOURCE / "DockerActivity.py").read_bytes()).decode("ascii")
        script = f"import base64;exec(base64.b64decode('{encoded}'))"
        for attempt in range(2):
            result = self.run("exec", "--user", "sciauto", web, "python3", "-IB", "-c", script,
                              expected=(0, 1, 2))
            print("DockerActivity", result, flush=True)
            if result == (expected, ("idle","busy","unknown")[expected]):
                return
            # A Docker healthcheck can briefly overlap the independent probe.
            # Report the rejection and require a fresh positive check.
            print(self.run("top", web, "-eo", "pid,ppid,comm"), flush=True)
            if attempt or expected != 0 or result != (1, "busy"):
                raise AssertionError("Activity mismatch")
            time.sleep(2)

    def data(self, web, initial):
        for volume, (cid, path) in self.check_mounts(web).items():
            marker = "from pathlib import Path; import sys; p=Path(sys.argv[1]); "
            if initial:
                marker += "p.open('x').write(sys.argv[2]); "
            result = self.run("exec", cid, "python3", "-IB", "-c", marker+"print(p.read_text())", path, volume)
            require(result == volume, "Volume lost its marker")
        self.probe(web, 0)
        if initial:
            db = ("from pathlib import Path; import sqlite3; p=Path('/data/projects/synthetic/.sciauto'); "
                  "p.mkdir(parents=True,exist_ok=True); db=sqlite3.connect(p/'project.sqlite3'); ")
            self.run("exec", web, "python3", "-IB", "-c", db+
                     "db.executescript(\"create table jobs(status); insert into jobs values('running');\"); db.close()")
            self.probe(web, 1)
            self.run("exec", web, "python3", "-IB", "-c", db+
                     "db.execute(\"update jobs set status='done'\"); db.commit(); db.close()")
            self.probe(web, 0)
        else:
            row = self.run("exec", web, "python3", "-IB", "-c",
                           "import sqlite3; db=sqlite3.connect('file:/data/projects/synthetic/.sciauto/"
                           "project.sqlite3?mode=ro&immutable=1',uri=True); "
                           "print(db.execute('select status from jobs').fetchall())")
            require(row == "[('done',)]", "Synthetic job lost or altered")
        print("Verified all five volume markers and mounts", flush=True)


    def restore_external(self, override):
        volumes = override["volumes"]
        expected = {key:{"external":True, "name":self.name+"_"+key} for key in self.config["volumes"]}
        require(volumes == expected and len(volumes) == 5, "Unexpected external references")
        self.write("external.json", override)
        missing = self.name+"_missing_vault"
        volumes["sciauto_vault"]["name"] = missing
        self.write("missing.json", override)
        self.check_missing(missing)
        self.up(overlay="external.json")
        print("External volume startup passed using the five original volumes", flush=True)

    def check_missing(self, missing):
        def absent():
            return not self.run("volume", "ls", "--filter", "name="+missing, "-q")

        def states():
            return self.run("container", "inspect", "--format", "{{.Id}} {{.State.StartedAt}} {{.State.Status}}",
                            *self.ids.values())

        require(absent(), "Missing-volume name collision")
        before = states()
        cmd = [self.docker, "--host", PIPE, *self.compose, "-f", "missing.json",
               "up", "-d", "--no-build", "--pull", "never", "--force-recreate"]
        failure = subprocess.run(cmd, cwd=self.root, env=self.env, stdin=subprocess.DEVNULL,
                                 capture_output=True, encoding="utf8", timeout=90)
        require(absent(), "Compose initialized a missing external volume")
        require(failure.returncode and missing in failure.stderr and "external" in failure.stderr.lower(),
                "Compose did not reject the missing external volume: "+failure.stderr[-600:])
        require(states() == before and set(self.owned("container")) == set(self.ids.values()),
                "Services started or changed before volume validation")
        print("Missing external vault rejected without creation, restart or replacement", flush=True)

    def replace(self):
        require(len(self.aliases()) == 8, "Missing backup refs")
        # Switch all four *test* aliases to different installed IDs. Only the
        # failed replacement container starts, with a deterministic exit code.
        for role, other in zip(ROLES, list(ROLES)[1:] + ["workbench"]):
            self.run("image", "tag", self.sources[other], self.tags[role])
        require(all(v != self.sources[k] for k,v in self.original().items()), "Replacement failed")
        self.write("setup-profile.json", {"mode":"synthetic-failure"})
        service = "sciauto-paper-mcp"
        self.config["services"][service]["command"] = ["python3", "-IB", "-c", "raise SystemExit(23)"]
        self.write("compose.active.json", self.config)
        self.up(service)
        cid = self.ids[service]
        require(self.run("wait", cid) == "23", "Failed candidate did not exit as expected")
        print("Injected failed service and replaced four test tags", flush=True)

    def check_gate(self, web, port):
        self.check_mounts(web)
        cmd = ["exec", "--user", "sciauto", web, "python3", "-IB", "-c"]
        seed = """
import os, sys
from pathlib import Path
sys.path[:0] = ["/app/frontend", "/app"]
from local_backend import Library
assert os.environ["SCIAUTO_CONTAINER_MODE"] == "1"
assert Path("/proc/1/comm").read_text().strip() == "sciauto-workben"
assert Path("/proc/1").stat().st_uid == os.geteuid() and os.getppid() == 0
lib = Library(Path("/data/projects"), [])
created = lib.create("Gate smoke")
root = Path(created["workdir"])
assert root in lib.directories() and (root/".sciauto/project.sqlite3").is_file()
print("created")
"""
        require(self.run(*cmd, seed) == "created", "Cannot create synthetic project")
        self.probe(web, 0)
        update = (SOURCE/"DockerUpdate.cs").read_text(encoding="utf8")
        reserve = update.split('const string reserve=@"', 1)[1].split('";', 1)[0]
        self.admission(cmd, port, False)
        started = time.monotonic()
        require(self.run(*cmd, reserve) == "held", "Maintenance hold failed")
        print("PID 1 accepted held-v1 with synthetic project", flush=True)
        self.probe(web, 0)
        second = reserve.split("if c.recv(16)", 1)[0] + "print(c.recv(16).decode('ascii'))"
        require(self.run(*cmd, second) == "busy", "Second hold was not rejected")
        self.admission(cmd, port, True)
        time.sleep(max(0, started + 37 - time.monotonic()))
        self.admission(cmd, port, True)
        time.sleep(max(0, started + 51 - time.monotonic()))
        self.admission(cmd, port, False)
        self.probe(web, 0)
        print("Gate expired, project remains idle", flush=True)

    def admission(self, cmd, port, closed):
        # No session data or user credentials. An unauthorized request must reach
        # the normal HTTP handler only outside the hold, without creating work.
        script = """
import http.client, sys
for method, path in [('GET','/local/instance'), ('POST','/local/automations')]:
    c=http.client.HTTPConnection('127.0.0.1', int(sys.argv[1]), timeout=3)
    c.connect()
    try:
        c.request(method, path, body=b'{}' if method == 'POST' else None)
        print(c.getresponse().status)
    except (ConnectionResetError, BrokenPipeError, http.client.RemoteDisconnected):
        print('closed')
    finally:
        c.close()
"""
        states = self.run(*cmd, script, str(port)).splitlines()
        print("GET instance and POST automations", states, flush=True)
        require(states == (["closed", "closed"] if closed else ["200","403"]), "Unexpected HTTP admission")

    def dispatch(self, args, port):
        action = args[0]
        if action == "start-fixture":
            self.start(json.loads(args[1]), port)
        elif action in ("check-activity", "check-restored"):
            self.data(args[1], action == "check-activity")
        elif action == "check-gate":
            self.check_gate(args[1], port)
        elif action == "replace-fixture":
            self.replace()
        elif action == "restore-fixture":
            require(self.sources == self.original(), "Image rollback mismatch")
            require(all((self.root/f).read_bytes() == b for f,b in self.files.items()), "Settings mismatch")
            self.restore_external(json.loads(args[1]))
        elif action == "complete-fixture":
            require(set(self.aliases()) == set(self.tags.values()), "Unreleased pins")
            self.completed = True
        else:
            return self.native(args)
        return ""

    def native(self, args):
        kind, op = args[:2]
        if kind == "image":
            require(op in ("inspect", "tag", "rm") and args[-1].startswith(self.prefix), "Unexpected image")
            if op == "tag":
                require(args[2] in self.sources.values(), "Unexpected image ID")
        elif kind == "volume":
            require(op == "inspect" and set(args[4:]) == set(self.owned(kind)), "Foreign volume")
        elif kind == "ps":
            require("label=com.docker.compose.project="+self.name in args, "Foreign project")
        elif kind == "container":
            require(op == "inspect" and set(args[4:]) == set(self.ids.values()), "Foreign container inspect")
        else:
            require(kind == "top" and op in self.ids.values(), "Unexpected native command")
        result = self.run(*args)
        if kind == "volume":
            print("Volume created", result.split("|")[3], flush=True)
        if kind == "top":
            print(result, flush=True)
        if kind == "container":
            for line in result.splitlines():
                row = json.loads(line)
                print(row["Service"], row["Health"], row["Ports"], flush=True)
        return result

    def check_empty(self):
        require(not self.aliases(), "Tag collision")
        for resource in ("container","network","volume"):
            data = self.run(resource, "ls", *(["-a"] if resource == "container" else []),
                            "--filter", "name="+self.name, "-q")
            require(not data and not self.owned(resource), "Resource collision")


def exercise(folder, gate_only):
    fixture = Fixture(folder, gate_only)
    fixture.check_empty()
    fixture.completed = False
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cmd = [folder / "Smoke.exe", fixture.name, str(port), "gate" if gate_only else "recovery"]
    try:
        with subprocess.Popen(cmd, cwd=folder, env=fixture.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              encoding="utf8") as driver:
            try:
                for line in driver.stdout:
                    answer = fixture.dispatch(json.loads(line), port)
                    print(json.dumps(answer), flush=True, file=driver.stdin)
                require(driver.wait(timeout=10) == 0 and fixture.completed, "Native smoke failed")
            finally:
                if driver.poll() is None:
                    driver.kill()
    finally:
        fixture.cleanup()
    if gate_only:
        print("PASS: PID 1 hold, task admission and lease expiry")
    else:
        print("PASS: inspected running roles, rejected failure and recovered original IDs, settings and all data")


def main():
    if os.name != "nt" or sys.argv[1:] not in (["--run-isolated"], ["--run-isolated", "--gate-only"]):
        raise SystemExit("Windows only. Explicit --run-isolated required.")
    WORK.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=WORK) as path:
        folder = Path(path)
        compile_driver(folder)
        exercise(folder, "--gate-only" in sys.argv)


if __name__ == "__main__":
    main()
