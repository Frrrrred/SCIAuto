"""Run the actual desktop Docker guard against a read-only in-memory CLI fixture."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "desktop" / "DockerInventory.cs"
DRIVER = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
class Fixture {
    public Dictionary<string,string> Images, Bindings, Top;
    public string Project, Volumes, Containers, IDs, Pair, Mode, After;
    int Calls, Lists;
    string Run(string[] a) {
        string cmd = a[0];
        if (a.Any(s => s.Contains(".Env") || s.Contains(".Args") || s == "{{json .}}"))
            throw new Exception("overbroad inspection");
        if (cmd=="ps" && a.Contains("--all") && a.Contains("--no-trunc") &&
            a.Contains("label=com.docker.compose.project="+Project)) return Lists++ == 0 ? IDs : After ?? IDs;
        if (cmd=="top" && a[2]=="-eo" && a[3]=="pid,ppid,comm") {
            Calls++;
            return Top[a[1]];
        }
        if (a[1]=="inspect" && a[2]=="--format") {
            string[] names=a.Skip(4).ToArray();
            if (cmd=="volume" && names.All(n=>n.StartsWith(Project+"_"))) return Volumes;
            // Engine 29 omits State.Health on the exited init service. A dotted
            // lookup fails under Docker's missingkey=error template policy.
            if (cmd=="container" && a[3].Contains(".State.Health"))
                throw new IOException("init has no State.Health");
            if (cmd=="container" && names.All(n=>IDs.Contains(n))) return Containers;
            if (cmd=="image") return string.Join("\n",names.Select(n=>Images[n]));
        }
        throw new Exception("unexpected command " + string.Join(" ",a));
    }
    public Dictionary<string,string> Tags;
    string Check() {
        try {
            var inv=new DockerInventory(Run,Project,Tags,Bindings,56442,Pair);
            string result=Mode=="volumes" ? inv.VolumeIdentity() : inv.Inspect(Mode=="idle");
            return Calls+"|"+result;
        } catch(IOException) { return "refused"; }
    }
    static void Main() {
        Console.InputEncoding=Console.OutputEncoding=new UTF8Encoding(false);
        var json=new JavaScriptSerializer();
        string line;
        while ((line=Console.ReadLine()) != null)
            Console.WriteLine(json.Serialize(json.Deserialize<Fixture>(line).Check()));
    }
}
'''
PROJECT = "sciauto-desktop-123456789abc"
SERVICES = {"workbench": "web", "paper": "paper-mcp", "science": "science-runner",
            "typesetter": "typesetter", "init": "ipc-init"}
MOUNTS = {"workbench": {"projects": "/data/projects", "vault": "/home/sciauto/.sciauto_blind_vault",
                        "credentials": "/home/sciauto/.config/sciauto/credentials"},
          "science": {"projects": "/workspace", "packages": "/var/lib/sciauto-packages"},
          "typesetter": {"projects": "/workspace"}}


def volume_set(restored, minimal):
    names = ["projects", "vault", "credentials", "ipc"]
    bindings = ({"SCIAUTO_" + name.upper() + "_VOLUME": PROJECT + "_restore_" + "a"*32 + "_" + name
                 for name in names} if restored else {})
    if not minimal:
        names.append("packages")
    volumes = {n: bindings.get("SCIAUTO_" + n.upper() + "_VOLUME", PROJECT + "_sciauto_" + n) for n in names}
    rows = [f"{v}|local|local|2026-12-18T05:23:12Z|{PROJECT}|sciauto_{n}|plain" for n, v in volumes.items()]
    return volumes, rows, bindings


def mount_set(volumes, role):
    mounts = dict(MOUNTS.get(role, {}), ipc="/run/sciauto-ipc")
    return [{"Type": "volume", "Name": volumes[key], "Destination": dest,
             "RW": key != "ipc" or role in ("workbench", "init")} for key, dest in mounts.items()]


def container(index, role, tags, images, volumes):
    web, init = role == "workbench", role == "init"
    tag = tags["workbench" if init else role]
    return dict(Id=str(index+1)*64, Project=PROJECT, Service="sciauto-" + SERVICES[role], Oneoff="False",
                Tag=tag, Image=images[tag], Status="exited" if init else "running",
                Health="" if init else "healthy", Pid=0 if init else 100+index,
                ExitCode=0, Mounts=mount_set(volumes, role),
                Ports={"56442/tcp": [{"HostIp": "127.0.0.1", "HostPort": "56442"}]}
                if web else {"8888/tcp": None})


def fixture(restored=False, minimal=False):
    roles = ["workbench", "init"] if minimal else list(SERVICES)
    volumes, rows, bindings = volume_set(restored, minimal)
    tags = {k: "local/sciauto-" + ("workbench" if k == "workbench" else SERVICES[k]) + ":1.2.0"
            for k in roles[:-1]}
    images = {tag: "sha256:" + str(i)*64 for i, tag in enumerate(tags.values(), 1)}
    containers = [container(i, role, tags, images, volumes) for i, role in enumerate(roles)]
    top = {}
    for c in containers[:-1]:
        comm = "sciauto-workben" if c["Service"] == "sciauto-web" else "python3"
        top[c["Id"]] = f"PID    PPID    COMMAND\n{c['Pid']}     8      {comm}"
    return dict(Volumes=rows, Containers=containers, Images=images, Tags=tags, Top=top,
                Project=PROJECT, Bindings=bindings, Pair=None)


@unittest.skipUnless(os.name == "nt", "Windows desktop C#5")
class Inventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        (cls.work / "Fixture.cs").write_text(DRIVER, encoding="utf-8")
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        result = subprocess.run([compiler, "/nologo", "/langversion:5", "/codepage:65001",
                                 "/reference:System.Web.Extensions.dll", "/out:test.exe", SOURCE, "Fixture.cs"],
                                cwd=cls.work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError(result.stdout.decode(errors="replace"))
        cls.driver = subprocess.Popen([cls.work / "test.exe"], cwd=cls.work, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, encoding="utf-8")
        cls.addClassCleanup(cls.stop_driver)

    @classmethod
    def stop_driver(cls):
        cls.driver.stdin.close()
        cls.driver.stdout.close()
        try:
            code = cls.driver.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.driver.kill()
            cls.driver.wait()
            raise
        if code:
            raise RuntimeError(f"Fixture exited with status {code}")

    def inspect(self, f, mode="idle"):
        data = dict(f, IDs="\n".join(row["Id"] for row in f["Containers"]), Volumes="\n".join(f["Volumes"]),
                    Containers="\n".join(map(json.dumps, f["Containers"])))
        print(json.dumps(dict(data, Mode=mode)), file=self.driver.stdin, flush=True)
        return json.loads(self.driver.stdout.readline())

    def test_web_identity_minimal_full_and_restored(self):
        for restored in (False, True):
            for minimal in (False, True):
                with self.subTest(restored=restored, minimal=minimal):
                    f = fixture(restored, minimal)
                    self.assertEqual(self.inspect(f), ("1" if minimal else "4") + "|" + "1"*64)

    def test_set_and_actual_image_ownership(self):
        f = fixture()
        f["After"] = "\n".join([row["Id"] for row in f["Containers"]][1:] + ["8"*64])
        self.assertEqual(self.inspect(f), "refused")
        for field, value in (("Project", "another"), ("Service", "sciauto-typesetter"), ("Oneoff", "True"),
                             ("Id", "1"*64), ("Id", "abcd"), ("Image", "sha256:" + "5"*64),
                             ("Tag", "other"), ("Status", "paused"), ("Health", "unhealthy")):
            with self.subTest(field=field):
                f = fixture()
                f["Containers"][1][field] = value
                self.assertEqual(self.inspect(f), "refused")
        f = fixture()
        f["Containers"][-1]["ExitCode"] = 1
        self.assertEqual(self.inspect(f), "refused")
        f["Containers"].pop()
        self.assertEqual(self.inspect(f), "refused")
        f = fixture()
        f["Images"][f["Tags"]["science"]] = "sha256:" + "9"*64
        self.assertEqual(self.inspect(f), "refused")
        f = fixture()
        f["Tags"]["science"] = f["Tags"]["paper"]
        self.assertEqual(self.inspect(f), "refused")

    def test_starting_web_accepted_only_with_separate_after_start_checks(self):
        f = fixture()
        f["Containers"][0]["Health"] = "starting"
        self.assertEqual(self.inspect(f), "refused")
        self.assertEqual(self.inspect(f, "verify"), "0|" + "1"*64)
        f["Containers"][1]["Health"] = "starting"
        self.assertEqual(self.inspect(f, "verify"), "refused")

    def test_unknown_tmpfs_cannot_shadow_named_volumes(self):
        f = fixture()
        f["Containers"][1]["Tmpfs"] = {"/tmp": "rw,nosuid,nodev,size=128m"}
        self.assertEqual(self.inspect(f), "4|" + "1"*64)
        f["Containers"][1]["Tmpfs"]["/run"] = "rw"
        self.assertEqual(self.inspect(f), "refused")

    def test_pre_compose_default_mounts_require_the_complete_original_group(self):
        def original(restored=False):
            f = fixture(restored)
            for i, row in enumerate(f["Volumes"]):
                fields = row.split("|")
                if fields[5] != "sciauto_packages":
                    fields[4:] = ["", "", "unlabelled"]
                    f["Volumes"][i] = "|".join(fields)
            return f

        old = original()
        self.assertEqual(self.inspect(old), "4|" + "1"*64)
        self.assertNotEqual(self.inspect(old, "volumes"), self.inspect(fixture(), "volumes"))
        self.assertEqual(self.inspect(original(True)), "refused")
        old["Volumes"][0] = fixture()["Volumes"][0]
        self.assertEqual(self.inspect(old), "refused")
        old = original()
        old["Volumes"] = [row.replace("|||unlabelled", "||sciauto_projects|plain") for row in old["Volumes"]]
        self.assertEqual(self.inspect(old), "refused")
        old = original()
        old["Containers"][1]["Mounts"][0]["Name"] = "foreign"
        self.assertEqual(self.inspect(old), "refused")

    def test_volume_integrity(self):
        f = fixture(True)
        a = self.inspect(f, "volumes")
        self.assertNotIn(a, ("refused", "0|"))
        f["Volumes"].reverse()
        self.assertEqual(self.inspect(f, "volumes"), a)
        f["Volumes"][0] = f["Volumes"][0].replace("05:23", "05:25")
        self.assertNotEqual(self.inspect(f, "volumes"), a)
        for old, new in ((PROJECT + "|", "foreign|"), ("plain", "custom"),
                         ("sciauto_vault|", "sciauto_ipc|"), ("local", "remote")):
            with self.subTest(old=old):
                f = fixture()
                f["Volumes"] = [r.replace(old, new) for r in f["Volumes"]]
                self.assertEqual(self.inspect(f), "refused")
        f = fixture()
        f["Volumes"].pop()
        self.assertEqual(self.inspect(f, "volumes"), "refused")
        f = fixture(True)
        f["Bindings"].pop("SCIAUTO_IPC_VOLUME")
        self.assertEqual(self.inspect(f), "refused")
        f = fixture(True)
        f["Bindings"]["SCIAUTO_IPC_VOLUME"] = f["Bindings"]["SCIAUTO_IPC_VOLUME"].replace("a"*32, "b"*32)
        self.assertEqual(self.inspect(f, "volumes"), "refused")
        f = fixture()
        f["Volumes"][0] = f["Volumes"][0].replace("2026-12-18T05:23:12Z", "05:23")
        self.assertEqual(self.inspect(f, "volumes"), "refused")

    def test_mounts_and_exposure(self):
        for field, value in (("Type", "bind"), ("Name", "foreign"), ("RW", True), ("Destination", "/workspace")):
            with self.subTest(field=field):
                f = fixture()
                f["Containers"][1]["Mounts"][0][field] = value
                self.assertEqual(self.inspect(f), "refused")
        f = fixture()
        f["Containers"][0]["Ports"]["56442/tcp"][0]["HostIp"] = "0.0.0.0"
        self.assertEqual(self.inspect(f), "refused")
        f = fixture()
        f["Containers"][0]["Ports"]["56442/tcp"][0]["HostPort"] = "56441"
        self.assertEqual(self.inspect(f), "refused")
        f = fixture()
        f["Containers"][2]["Ports"] = f["Containers"][0]["Ports"]
        self.assertEqual(self.inspect(f), "refused")
        f = fixture()
        f["Containers"][0]["Mounts"].pop()
        self.assertEqual(self.inspect(f), "refused")

    def test_host_pair_permitted_only_when_configured_and_read_only(self):
        f = fixture()
        pair = dict(Type="bind", Destination="/run/sciauto-host-pair", RW=False)
        f["Containers"][0]["Mounts"].append(pair)
        path = "Users/用户 A/SCIAuto/host-pair"
        pair["Source"] = "C:/" + path
        self.assertEqual(self.inspect(f), "refused")
        f["Pair"] = pair["Source"].replace("/", "\\")
        for prefix in ("C:/", "/run/desktop/mnt/host/c/", "/host_mnt/c/"):
            pair["Source"] = prefix + path
            self.assertEqual(self.inspect(f), "4|" + "1"*64)
        pair["RW"] = True
        self.assertEqual(self.inspect(f), "refused")
        pair.update(RW=False, Source="/host_mnt/c/" + path + "-other")
        self.assertEqual(self.inspect(f), "refused")

    def test_idle_requires_single_known_main_process(self):
        for value in ("", "PID PPID COMMAND\n102 3 python3\n115 102 other",
                      "PID PPID COMMAND\n102 3 sh", "PID PPID COMMAND\n99 3 python3"):
            f = fixture()
            f["Top"]["3"*64] = value
            self.assertEqual(self.inspect(f), "refused")
            self.assertEqual(self.inspect(f, "verify"), "0|" + "1"*64)
