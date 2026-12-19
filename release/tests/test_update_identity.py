"""Compile the real updater guard with a disposable Windows registration and installation."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from release.desktop import local_setup as setup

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
            if (mode=="detect") {
                Console.Write(UpdateIdentity.IsDocker(state) ? "docker" : "python");
                return;
            }
            if (mode.StartsWith("rollback:")) {
                Console.Write(UpdateIdentity.Verify(root,state,local,registration,msi,mode.Substring(9)));
                return;
            }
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
        artifacts.update({".dockerignore": b"pinned inputs", "installation_check.py": b"installation checker",
                          "LICENSE": b"license", "THIRD_PARTY_NOTICES.md": b"notices"})
        cls.manifest.update(platform="linux/amd64", cloudRegistryDependency=False,
                            dockerignoreSHA256=digest(artifacts[".dockerignore"]),
                            installationCheckSHA256=digest(artifacts["installation_check.py"]),
                            installRuntimeSHA256=digest(artifacts["install_runtime.py"]), roles={})
        for role, name in setup.ROLE_DOCKERFILE.items():
            artifacts[name] = ("synthetic recipe "+role).encode()
            cls.manifest["roles"][role] = {
                "required": role=="workbench", "defaultSelected": True,
                "localTag": setup.local_image_tag(role, VERSION), "dockerfile": name,
                "dockerfileSHA256": digest(artifacts[name]), "inputSHA256": digest(role.encode()),
            }
        artifacts["components.json"] = json.dumps(cls.manifest).encode()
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

    def check(self, mode="normal", valid=False, **overrides):
        env={k: v for k,v in os.environ.items() if not k.startswith(("SCIAUTO_", "COMPOSE_", "DOCKER_"))}
        child = subprocess.run([self.exe, self.local, mode], cwd=self.local, capture_output=True,
                               text=True, encoding="utf8", timeout=30, check=True, env=dict(env, **overrides))
        self.assertFalse((self.local/"executed").exists())
        if valid:
            self.assertEqual(valid if isinstance(valid,str) else COMMIT, child.stdout)
        else:
            self.assertTrue(child.stdout.startswith("拒绝 "), child.stdout)

    def test_current_install_and_user_config_untouched(self):
        write(self.root/"desktop.env", b"not-disclosed")
        write(self.root/"user.txt", b"user file")
        before = {p: p.read_bytes() for p in self.local.rglob("*") if p.is_file()}
        self.check(valid=True)
        self.assertEqual(before, {p: p.read_bytes() for p in self.local.rglob("*") if p.is_file()})

    def docker(self, roles=None, pair=False, port=56543):
        roles=setup.normalize_roles(roles)
        paired=self.state/"host-pair" if pair else None
        if paired:
            write(paired/"pair.json", b"opaque")
            write(paired/"host.pem", b"opaque")
        self.compose=setup.generate_local_compose(roles,version=VERSION,port=port,host_pair_dir=paired)
        self.compose_path=self.state/"compose.active.json"
        self.profile=dict(schemaVersion=1,mode="local-docker",version=VERSION,applicationCommit=COMMIT,
                          wheelSHA256=self.manifest["wheelSHA256"],roles=roles,mirror="official",
                          port=port,composeFile=str(self.compose_path),projectsDir=str(self.local/"未打开的项目目录"),
                          imagesBuilt=True,imageTags={r:setup.local_image_tag(r,VERSION) for r in roles},
                          localDistDir="",hostPairDir=str(paired or ""),hostPython="",configuredAt="2026-01-01T12:00:00Z")
        self.save_compose()

    def save_compose(self, raw=None):
        data=raw or json.dumps(self.compose,ensure_ascii=False).encode()
        write(self.compose_path,data)
        self.profile["composeSHA256"]=digest(data)
        self.save_profile()

    def test_docker_roles_paired_and_default_are_read_only(self):
        self.check("detect",valid="python")
        for roles,pair,port in ((None,True,65535),(["workbench"],False,1024),(["science","typesetter"],False,56543)):
            self.docker(roles,pair,port)
            before={p:p.read_bytes() for p in self.local.rglob("*") if p.is_file()}
            self.check("detect",valid="docker")
            self.check(valid=True)
            self.assertEqual(before,{p:p.read_bytes() for p in self.local.rglob("*") if p.is_file()})

    def test_rollback_allows_only_absent_pair_json_for_the_verified_docker_release(self):
        rollback="rollback:"+COMMIT
        self.check(rollback)  # Python cannot enter the Docker recovery path.
        self.docker(pair=True)
        pair=self.state/"host-pair/pair.json"
        pair.unlink()
        self.check()
        self.check("rollback:"+"9"*40)
        self.check(rollback,valid=True)
        self.assertFalse(pair.exists())
        os.link(self.state/"host-pair/host.pem",pair)
        self.check(rollback)
        pair.unlink()
        (self.state/"host-pair/host.pem").unlink()
        self.check(rollback)

    def test_docker_rejects_incomplete_ambiguous_or_pending_profiles(self):
        self.docker()
        good=dict(self.profile)
        for key,value in (("imagesBuilt",False),("imagesBuilt",1),("pendingCompose",True),("pendingAcceptance",True),
                          ("roles",[]),("roles",["workbench","workbench"]),("roles",["paper"]),
                          ("roles",["workbench","unknown"]),("imageTags",{}),("mirror","custom"),
                          ("hostPairDir",str(self.local)),("requireHostPair",True),("localDistDir",str(self.local)),
                          ("composeFile",str(self.local/"copy")),("composeSHA256","f"*64),
                          ("port",1023),("port",65536),("port",56544),("venvPython",str(self.local/"python.exe")),
                          ("applicationCommit","5"*40),("wheelSHA256","a"*64)):
            with self.subTest(key=key,value=value):
                self.profile={**good,key:value}
                self.save_profile()
                self.check()
        self.profile=good
        self.save_profile()
        for name in ("local-server.json","compose.active.json.lock","reinstall-python.json"):
            with self.subTest(name=name):
                write(self.state/name,b"{}")
                self.check()
                (self.state/name).unlink()
        self.check(SCIAUTO_WEB_PORT="56544")
        self.check(SCIAUTO_DIST_DIR=str(self.local))
        write(self.root/"desktop.env",b"SCIAUTO_WEB_PORT=56544\n")
        self.check()

    def test_docker_rejects_compose_drift_even_with_new_digest(self):
        self.docker()
        self.compose_path.write_bytes(self.compose_path.read_bytes()+b"\n")
        self.check()
        for key,value in (("image","foreign:1"),("ports",["0.0.0.0:56543:56543"]),("privileged",True),
                          ("command",["other"]),("volumes",["other:/data/projects"])):
            with self.subTest(key=key):
                self.docker()
                self.compose["services"]["sciauto-web"][key]=value
                self.save_compose()
                self.check()
        self.docker()
        self.compose["services"]["extra"]={"image":"unapproved"}
        self.save_compose()
        self.check()
        self.docker()
        self.save_compose(self.compose_path.read_bytes().replace(b'"image":',b'"\\u0069mage":"other","image":',1))
        self.check()

    def test_docker_tag_and_port_require_independent_validation(self):
        self.docker(["workbench"])
        self.profile["imageTags"]["workbench"]="foreign:1"
        self.save_profile()
        self.check()
        self.docker(["workbench"])
        self.profile["port"]=1023
        self.save_compose(self.compose_path.read_bytes().replace(b"56543",b"1023"))
        self.check()

    def test_docker_rejects_links_and_ambiguous_detection(self):
        import _winapi
        self.docker(pair=True)
        link=self.local/"linked"
        python=write(self.local/"选择的环境/python.exe", b"not executable")
        self.profile["hostPython"]=str(python)
        self.save_profile()
        self.check(valid=True)
        os.link(python,link)
        self.check()
        link.unlink()
        os.link(self.compose_path,link)
        self.check()
        link.unlink()
        os.link(self.settings,link)
        self.check("detect")
        link.unlink()
        original=self.settings.read_bytes()
        for data in (b'{"mode":"local-docker",'+original[1:],b'{"mode":"unknown"}',b"bad"):
            self.settings.write_bytes(data)
            self.check("detect")
        self.settings.write_bytes(original)
        pair=self.state/"host-pair"
        pair.rename(self.local/"external")
        _winapi.CreateJunction(str(self.local/"external"),str(pair))
        self.check()

    def test_docker_manifest_must_match_pinned_packages_and_local_tags(self):
        self.docker()
        original=(self.root/"components.json").read_bytes()
        for key,value in (("localTag","other/worker:1"),("dockerfileSHA256","1"*64),("inputSHA256","0"*64)):
            with self.subTest(key=key):
                meta=json.loads(original)
                meta["roles"]["workbench"][key]=value
                data=json.dumps(meta).encode()
                write(self.root/"components.json",data)
                self.index_path.write_bytes(self.index.replace(digest(original).encode(),digest(data).encode()))
                self.compile(self.root/"SCIAutoMaintenance.exe",self.stub,
                             f"/resource:{self.index_path},SCIAuto.installed.sha256")
                self.check()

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
