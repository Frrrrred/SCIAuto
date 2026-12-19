"""Compile the real updater guard with a disposable Windows registration and installation."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "desktop/UpdateIdentity.cs"
VERSION = "1.8.3"
WHEEL = f"sciauto-{VERSION}-py3-none-any.whl"
COMMIT = "1234" * 10
DRIVER = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
class Fixture {
    static void Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        string local=args[0], root=Path.Combine(local,"Programs","SCIAuto");
        string state=Path.Combine(local,"SCIAuto","state"), mode=args[1];
        var registration=new Dictionary<string,object> {
            {"SCIAutoOwner","SCIAuto.Desktop.User.1"}, {"InstallLocation",root},
            {"UninstallString","\""+Path.Combine(root,"SCIAutoMaintenance.exe")+"\" --uninstall"},
            {"DisplayName","SCIAuto"}, {"DisplayVersion","1.8.3"}, {"Publisher","SCIAuto"},
            {"DisplayIcon","\""+Path.Combine(root,"SCIAuto.exe")+"\",0"},
            {"NoModify",1}, {"NoRepair",1}, {"Files",File.ReadAllLines(Path.Combine(local,"index"))}
        };
        if (mode=="msi-pending") registration.Add("PendingMigration","old");
        if (mode=="wrong-version") registration["DisplayVersion"]="1.8.2";
        if (mode=="portable") root=local;
        if (mode=="override") state=Path.Combine(local,"test");
        if (mode.StartsWith("missing:")) registration.Remove(mode.Substring(8));
        if (mode=="index-type") registration["Files"]="not an array";
        if (mode=="wrong-start") registration["UninstallString"]="SCIAuto.exe";
        uint msi=mode=="msi" ? 0U : mode=="msi-error" ? 5U : 259U;
        try {
            if (mode=="cycle") {
                Func<string> verify=()=>UpdateIdentity.Verify(root,state,local,registration,msi);
                Console.WriteLine(verify());
                Console.WriteLine(verify());
                string next=Path.Combine(local,"next");
                string maintenance="SCIAutoMaintenance.exe";
                File.Copy(Path.Combine(next,maintenance),Path.Combine(root,maintenance),true);
                try { Console.WriteLine("unexpected "+verify()); }
                catch (IOException) { Console.WriteLine("rejected"); }
                foreach (string name in File.ReadAllLines(Path.Combine(next,"names")))
                    File.Copy(Path.Combine(next,name),Path.Combine(root,name),true);
                File.Copy(Path.Combine(next,"setup-profile.json"),Path.Combine(state,"setup-profile.json"),true);
                registration["Files"]=File.ReadAllLines(Path.Combine(next,"index"));
                Console.WriteLine(verify());
                Console.WriteLine(verify());
                return;
            }
            using(var shared=File.OpenRead(Path.Combine(local,"Programs","SCIAuto","SCIAuto.exe")))
                Console.Write(UpdateIdentity.Verify(root+"\\",state,local,registration,msi));
        } catch(IOException e) { Console.Write("拒绝 " + e.Message); }
    }
}
'''


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@unittest.skipUnless(os.name == "nt", "Windows-only updater")
class UpdateIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.compiler = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        cls.exe = cls.tmp/"Test.exe"
        driver = write(cls.tmp/"Driver.cs", DRIVER.encode())
        cls.compile(cls.exe, driver, SOURCE, "/reference:System.Web.Extensions.dll")
        cls.app = cls.tmp/"cached"
        cls.stub = write(cls.tmp/"App.cs", b'''using System.Reflection;
[assembly: AssemblyVersion("1.8.3.0")]
class Stub { static void Main(){ System.IO.File.WriteAllText("executed", "unexpected"); } }
''')
        cls.app.mkdir()
        cls.compile(cls.app/"SCIAuto.exe", cls.stub)
        wheel = b"synthetic release"
        cls.manifest = {
            "version": VERSION, "applicationCommit": COMMIT, "schemaVersion": 2,
            "installerMode": "local-self-configuring", "supportedModes": ["local-python", "local-docker"],
            "wheelSHA256": digest(wheel), "wheelBytes": len(wheel), "wheel": WHEEL,
            "localSetupSHA256": digest(b"test setup"),
        }
        artifacts = {
            "components.json": json.dumps(cls.manifest).encode(),
            "desktop.env": b"# Desktop defaults\n", "local_setup.py": b"test setup",
            "install_runtime.py": b"installer", WHEEL: wheel, "SCIAutoAskPass.exe": b"ask",
            "docker-recipe/Dockerfile": b"recipe", "third_party/hacl/CPython-LICENSE": b"license",
            "SCIAuto.exe": (cls.app/"SCIAuto.exe").read_bytes(),
        }
        for name, data in artifacts.items():
            write(cls.app/name, data)
        cls.index = "".join(f"{digest(data)}  {name}\n" for name, data in artifacts.items()).encode()
        index = write(cls.tmp/"installed.sha256", cls.index)
        cls.compile(cls.app/"SCIAutoMaintenance.exe", cls.stub, f"/resource:{index},SCIAuto.installed.sha256")

    @classmethod
    def compile(cls, target, *sources):
        subprocess.run([cls.compiler, "/nologo", "/platform:x64", "/codepage:65001", "/langversion:5",
                        "/out:"+str(target), *sources], cwd=cls.tmp, timeout=60, check=True)

    def setUp(self):
        self.local = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()/"普通 用户"
        self.root = self.local/"Programs/SCIAuto"
        shutil.copytree(self.app, self.root)
        self.state = self.local/"SCIAuto/state"
        self.index_path = write(self.local/"index", self.index)
        self.profile = {
            "version": VERSION, "applicationCommit": COMMIT, "wheelSHA256": self.manifest["wheelSHA256"],
            "schemaVersion": 1, "mode": "local-python", "port": 56543,
            "venvPython": str(write(self.local/"用户环境/Scripts/python.exe", b"python")),
            "venvDir": str(self.local/"用户环境"),
            "basePython": str(write(self.local/"自选/python.exe", b"base")),
            "projectsDir": str(self.local/"未打开的项目目录"),
        }
        self.save_profile()

    def save_profile(self):
        self.settings = write(self.state/"setup-profile.json", json.dumps(self.profile, ensure_ascii=False).encode())

    def check(self, mode="normal", valid=False):
        child = subprocess.run([self.exe, self.local, mode], cwd=self.local, capture_output=True,
                               text=True, encoding="utf8", timeout=30, check=True)
        self.assertFalse((self.local/"executed").exists())
        if valid:
            self.assertEqual(COMMIT, child.stdout)
        else:
            self.assertTrue(child.stdout.startswith("拒绝 "), child.stdout)

    def test_current_install_and_user_config_untouched(self):
        write(self.root/"desktop.env", b"not-disclosed")
        write(self.root/"user.txt", b"user file")
        before = {p: p.read_bytes() for p in self.local.rglob("*") if p.is_file()}
        self.check(valid=True)
        self.assertEqual(before, {p: p.read_bytes() for p in self.local.rglob("*") if p.is_file()})

    def test_repeat_and_replace_same_named_maintenance_in_one_process(self):
        # Revisions retain the same EXE name and assembly version, including
        # when the installer verifies an upgrade before and after publication.
        next_root = self.local/"next"
        commit = "deadbeef"*5
        data = json.dumps(dict(self.manifest, applicationCommit=commit)).encode()
        write(next_root/"components.json", data)
        write(next_root/"names", b"components.json\n")
        write(next_root/"setup-profile.json", json.dumps(dict(self.profile, applicationCommit=commit)).encode())
        previous = digest((self.root/"components.json").read_bytes()).encode()
        index = write(next_root/"index", self.index.replace(previous, digest(data).encode()))
        self.compile(next_root/"SCIAutoMaintenance.exe", self.stub, f"/resource:{index},SCIAuto.installed.sha256")
        result = subprocess.run([self.exe, self.local, "cycle"], cwd=self.local, capture_output=True,
                                text=True, encoding="utf8", timeout=30, check=True)
        self.assertEqual(result.stdout.splitlines(), [COMMIT, COMMIT, "rejected", commit, commit])
        self.assertFalse((self.local/"executed").exists())

    def test_missing_registration_or_msi_or_override(self):
        for mode in ("msi", "msi-error", "msi-pending", "missing:Publisher", "missing:SCIAutoOwner",
                     "missing:Files", "index-type", "wrong-start", "wrong-version", "override", "portable"):
            with self.subTest(mode=mode):
                self.check(mode)

    def test_registry_and_maintenance_disagree(self):
        first, rest = self.index.split(b"\n", 1)
        for data in (rest, self.index + first + b"\n", self.index.replace(b"desktop.env", b"../test.txt")):
            self.index_path.write_bytes(data)
            self.check()
        self.index_path.write_bytes(self.index)
        write(self.root/"SCIAutoMaintenance.exe", b"not an assembly")
        self.check()

    def test_modified_payload_and_missing_archive(self):
        recipe = self.root/"docker-recipe/Dockerfile"
        recipe.write_bytes(b"changed")
        self.check()
        recipe.write_bytes(b"recipe")
        (self.root/WHEEL).unlink()
        self.check()

    def test_stale_or_ambiguous_profile(self):
        for key, value in (("applicationCommit","2"*40), ("wheelSHA256","a"*64), ("mode","local-docker"),
                           ("venvPython",self.profile["basePython"]), ("port",False)):
            with self.subTest(key=key):
                original = self.profile[key]
                self.profile[key] = value
                self.save_profile()
                self.check()
                self.profile[key] = original
        self.save_profile()
        self.settings.write_bytes(b'{"mode":"local-docker",'+self.settings.read_bytes()[1:])
        self.check()

    def test_local_service_must_match_the_saved_interpreter_and_release(self):
        record = {k: self.profile[k] for k in ("port", "venvPython", "projectsDir", "wheelSHA256")}
        path = write(self.state/"local-server.json", json.dumps(record).encode())
        self.check(valid=True)
        record["venvPython"] = self.profile["basePython"]
        path.write_bytes(json.dumps(record).encode())
        self.check()

    def test_manifest_must_support_the_local_python_mode(self):
        original = (self.root/"components.json").read_bytes()
        data = json.dumps(dict(self.manifest, supportedModes=["local-docker"])).encode()
        write(self.root/"components.json", data)
        self.index_path.write_bytes(self.index.replace(digest(original).encode(), digest(data).encode()))
        self.compile(self.root/"SCIAutoMaintenance.exe", self.stub,
                     f"/resource:{self.index_path},SCIAuto.installed.sha256")
        self.check()

    def test_hardlink_stream_and_junction(self):
        import _winapi
        duplicate = self.local/"linked"
        os.link(self.root/"desktop.env", duplicate)
        self.check()
        duplicate.unlink()
        stream = Path(str(self.settings)+":extra")
        stream.write_bytes(b"side")
        self.check()
        stream.unlink()
        recipe = self.root/"docker-recipe"
        recipe.rename(self.local/"external")
        _winapi.CreateJunction(str(self.local/"external"), str(recipe))
        self.check()
