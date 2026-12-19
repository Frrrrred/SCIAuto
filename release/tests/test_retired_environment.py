"""Only synthesized profiles/receipts. Never activate or remove a Python environment."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


PROBE = r"""
using System;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
class Probe {
    static void Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        if (args[0] == "--hold") { Console.WriteLine("ready"); Console.ReadLine(); return; }
        var groups = RetiredEnvironment.Scan(args[0]).Select(g => new {
            g.Id, g.Title, g.Description, g.Path, g.Unavailable, g.RetainedBytes, g.Digests, g.Directories
        }).ToArray();
        Console.WriteLine(new JavaScriptSerializer().Serialize(groups));
    }
}
"""


def canonical(body):
    return (json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))+"\n").encode()


def make(path, data=b"test only"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def receipt(state, env):
    dirs, files = [], []
    for path in sorted(env.rglob("*"), key=lambda p: p.relative_to(env).as_posix()):
        name = path.relative_to(env).as_posix()
        if path.is_file():
            files.append(dict(path=name, size=path.stat().st_size, sha256=digest(path)))
        else:
            dirs.append(name)
    return dict(createdAt="2026-12-18T14:22:01Z", directories=dirs, files=files,
                kind="sciauto-recovered-python", root=env.parent.name, schemaVersion=1,
                state=str(state), venv=env.name)


@unittest.skipUnless(os.name == "nt", "Windows desktop")
class Retired(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        desktop = Path(__file__).resolve().parents[1]/"desktop"
        cls.exe = folder/"probe.exe"
        compiler = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        source = make(folder/"probe.cs", PROBE.encode())
        subprocess.run([compiler, "/nologo", "/langversion:5", "/codepage:65001", "/r:System.Web.Extensions.dll",
                        "/out:"+str(cls.exe), source, desktop/"MaintenanceGroup.cs",
                        desktop/"UninstallInventory.cs", desktop/"RetiredEnvironment.cs"],
                       cwd=folder, check=True, timeout=45)

    def fixture(self, suffix):
        folder = self.state/("python-recovered-"+suffix)
        env = folder/"venv-0123456789abcdef"
        for name in ("pyvenv.cfg", "Scripts/python.exe", "Scripts/sciauto-workbench.cmd", "Scripts/sciauto-cli.cmd",
                     "Scripts/sciauto-research-mcp.cmd", "Lib/site-packages/sciauto/__init__.py",
                     "Lib/site-packages/sciauto-1.0.0.dist-info/RECORD"):
            make(env/name)
        (env/"Include").mkdir()
        proof = make(self.state/"python-ownership"/(folder.name+".json"), canonical(receipt(self.state, env)))
        return env, proof

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.base/"隔离 状态"
        self.projects = self.base/"项目"
        self.projects.mkdir()
        self.current, self.current_proof = self.fixture("aaaaaaaa")
        self.old, self.proof = self.fixture("ab_123cd")
        self.profile = self.state/"setup-profile.json"
        self.settings = dict(schemaVersion=1, mode="local-python", projectsDir=str(self.projects),
                             basePython=str(self.base/"base/python.exe"), port=56543,
                             pythonRecoveryRoot=self.current.parent.name, venvDir=str(self.current),
                             venvPython=str(self.current/"Scripts/python.exe"), previousVenvDir=str(self.old))
        self.profile.write_bytes(canonical(self.settings))

    def scan(self, **extra):
        env = {k:os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if k in os.environ}
        proc = subprocess.run([self.exe, self.state], cwd=self.base, env=dict(env, **extra),
                              text=True, encoding="utf8", capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        retained = [g for g in data if g["Unavailable"]]
        self.assertLessEqual(len(retained), 1)
        for group in retained:
            self.assertEqual(group["Digests"], {})
            self.assertEqual(group["Directories"], [])
            self.assertNotEqual(group["RetainedBytes"], 0)
        return [g for g in data if not g["Unavailable"]]

    def test_independent_groups_include_receipt_and_never_ordinary_or_current_environment(self):
        extra, proof = self.fixture("bbbbbbbb")
        make(self.state/"venv-0123456789abcdef/Scripts/python.exe")
        make(self.state/"venv/Scripts/python.exe")
        make(self.state/"python-recovered-abcde999/venv-0123456789abcdef/raw.mrc")
        original = {p: digest(p) for p in self.state.rglob("*") if p.is_file()}
        groups = self.scan()
        self.assertEqual({g["Id"] for g in groups}, {"venv-ab_123cd", "venv-bbbbbbbb"})
        for name, env, marker in (("venv-ab_123cd", self.old, self.proof), ("venv-bbbbbbbb", extra, proof)):
            group = next(g for g in groups if g["Id"] == name)
            self.assertEqual(group["Digests"], {str(p.relative_to(self.state)):sha for p, sha in original.items()
                                                 if env in p.parents or p == marker})
            folders = [env.parent, env, *(p for p in env.rglob("*") if p.is_dir())]
            self.assertCountEqual(group["Directories"], [str(p.relative_to(self.state)) for p in folders])
            if name == "venv-ab_123cd":
                self.assertIn("切回", group["Description"])
        self.assertEqual({p: digest(p) for p in self.state.rglob("*") if p.is_file()}, original)

    def test_missing_inconsistent_or_ambiguous_manifest(self):
        data = json.loads(self.proof.read_bytes())
        self.proof.unlink()
        self.assertFalse(self.scan())
        for body in (canonical(dict(data, state=str(self.base))), canonical(dict(data, root="other")),
                     canonical(dict(data, createdAt="bad")), canonical(dict(data, schemaVersion=2)),
                     canonical(dict(data, files=data["files"][:-1])), canonical(dict(data, directories=[])),
                     b'{"createdAt":"wrong",'+canonical(data)[1:], b"\xff", b"{}", b"x"*(4*1024*1024+1)):
            self.proof.write_bytes(body)
            self.assertFalse(self.scan())

    def test_added_files_empty_directories_and_changes_preserve_whole_environment(self):
        for path in (self.old/"raw.dat", self.old.parent/"input.mrc", self.old/"Lib/site-packages/cache.pyc"):
            make(path)
            self.assertFalse(self.scan())
            path.unlink()
        (self.old/"new").mkdir()
        self.assertFalse(self.scan())
        (self.old/"new").rmdir()
        (self.old/"pyvenv.cfg").write_bytes(b"test fail")
        self.assertFalse(self.scan())

    def test_profile_aliases_and_markers_protect_candidates(self):
        for field, value in (("projectsDir", self.old/"data"), ("projectsDir", self.state),
                             ("basePython", self.old/"Scripts/python.exe"), ("pythonRecoveryRoot", self.old.parent.name),
                             ("venvDir", self.old), ("venvPython", self.old/"Scripts/python.exe")):
            self.profile.write_bytes(canonical(dict(self.settings, **{field:str(value)})))
            self.assertFalse(self.scan())
        self.profile.write_bytes(canonical(self.settings))
        for marker in ("reinstall-python.json", "local-server.json", "host-pair-daemon.json"):
            make(self.state/marker)
            self.assertFalse(self.scan())
            (self.state/marker).unlink()
        for var in ("VIRTUAL_ENV", "CONDA_PREFIX", "SCIAUTO_PYTHON"):
            self.assertFalse(self.scan(**{var:str(self.old)}))

    def test_shared_references_and_ambiguous_settings_fail_closed(self):
        for raw in (canonical(dict(self.settings, tools={"interpreter":str(self.old/"Scripts/python.exe")})),
                    b'{"venvDir":"unknown",'+canonical(self.settings)[1:], b"{}", b"[]", b"not JSON"):
            self.profile.write_bytes(raw)
            self.assertFalse(self.scan())

    def test_even_rewritten_receipt_requires_complete_managed_layout(self):
        (self.old/"Lib/site-packages/sciauto-1.0.0.dist-info/RECORD").unlink()
        self.proof.write_bytes(canonical(receipt(self.state, self.old)))
        self.assertFalse(self.scan())

    def test_hardlinks_named_streams_and_in_use_file(self):
        executable = self.old/"Scripts/python.exe"
        with executable.open("rb"):
            self.assertFalse(self.scan())
        for path in (executable, self.proof):
            other = self.base/"linked"
            os.link(path, other)
            self.assertFalse(self.scan())
            other.unlink()
            stream = Path(str(path)+":extra")
            stream.write_bytes(b"other")
            self.assertFalse(self.scan())
            stream.unlink()

    def test_directory_stream_is_not_an_empty_directory(self):
        stream = Path(str(self.old/"Include")+":data")
        stream.write_bytes(b"user content")
        self.assertFalse(self.scan())
        self.assertEqual(stream.read_bytes(), b"user content")

    def test_busy_executable_is_not_retired(self):
        exe = make(self.old/"Scripts/python.exe", self.exe.read_bytes())
        self.proof.write_bytes(canonical(receipt(self.state, self.old)))
        self.assertEqual(len(self.scan()), 1)
        with subprocess.Popen([exe, "--hold"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, cwd=self.base) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(), "ready")
                self.assertFalse(self.scan())
            finally:
                proc.communicate("\n", timeout=10)

    def test_actual_python_replacement_produces_a_matching_csharp_inventory(self):
        from release.tests.test_retired_venv import RetiredVenv
        session = RetiredVenv("test_receipt")
        self.addCleanup(session.doCleanups)
        session.setUp()
        self.state = session.state
        old = session.replace_env()
        self.assertFalse(self.scan())
        session.marker.write_bytes(canonical(dict(schemaVersion=1, profileSHA256=digest(session.profile))))
        offer = session.configure(23)
        current = session.configure(0, "--recover-environment", offer["recoveryId"])
        self.assertNotEqual(current["venvDir"], str(old))
        groups = self.scan()
        self.assertEqual([g["Path"] for g in groups], [str(old)])
        paths = [p for p in old.rglob("*") if p.is_file()] + [session.index/(old.parent.name+".json")]
        self.assertEqual(groups[0]["Digests"], {str(p.relative_to(self.state)):digest(p) for p in paths})

    def test_directory_redirect_and_manifest_covering_unexpected_raw_files(self):
        import _winapi
        make(self.old/"raw.mrc")
        self.proof.write_bytes(canonical(receipt(self.state, self.old)))
        self.assertFalse(self.scan())
        (self.old/"raw.mrc").unlink()
        self.proof.write_bytes(canonical(receipt(self.state, self.old)))
        directory = self.old/"Include"
        directory.rename(self.base/"outside")
        _winapi.CreateJunction(str(self.base/"outside"), str(directory))
        self.assertFalse(self.scan())
