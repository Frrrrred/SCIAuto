"""Windows inventory over synthetic directories. No installed profile or downloaded package is used."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from uuid import uuid4


PROBE = r"""
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Collections.Generic;
using System.Web.Script.Serialization;
internal static class Probe {
    static void Age(string path) {
        var when = DateTime.UtcNow.AddDays(-8);
        FileSystemInfo row = Directory.Exists(path) ? (FileSystemInfo)new DirectoryInfo(path) : new FileInfo(path);
        row.CreationTimeUtc = when;
        row.LastWriteTimeUtc = when;
    }
    static void Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        foreach (var path in args.Skip(2)) Age(path);
        using (var held = args[1] == "-" ? null : File.OpenRead(args[1])) {
            var groups = RetiredPackages.Scan(args[0]).Select(g => new {
                g.Id,g.Title,g.Path,g.Unavailable,g.RetainedBytes,g.PackageRoot,g.Digests
            });
            Console.WriteLine(new JavaScriptSerializer().Serialize(groups));
        }
    }
}
"""
SYNTHETIC = b"synthetic installation package"
PIN = hashlib.sha256(SYNTHETIC).hexdigest()
FAKE_PINS = """
internal sealed class Package {
    internal string Name = "synthetic.exe";
    internal int Bytes = %d;
    internal string Digest = "%s";
}
internal static class ProvisionPins {
    internal static readonly Dictionary<string,Package> All = new Dictionary<string,Package> {
        {"synthetic", new Package()}
    };
}
""" % (len(SYNTHETIC), PIN)


@unittest.skipUnless(os.name == "nt", "Windows desktop")
class RetiredPackages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        source = Path(__file__).resolve().parents[1] / "desktop"
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        for stem, pins in (("official", True), ("synthetic", False)):
            harness = work / (stem + ".cs")
            harness.write_text(PROBE + ("" if pins else FAKE_PINS), encoding="utf8")
            exe = work / (stem + ".exe")
            subprocess.run([compiler, "/nologo", "/langversion:5", "/codepage:65001",
                            "/reference:System.Web.Extensions.dll", "/out:"+str(exe),
                            source/"UninstallInventory.cs", source/"MaintenanceGroup.cs", source/"RetiredPackages.cs", harness,
                            *([source/"ProvisionPins.cs"] if pins else [])], cwd=work, timeout=45, check=True)
            setattr(cls, stem, exe)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "临时 目录" / "SCIAuto"
        self.state = self.root / "state"
        self.state.mkdir(parents=True)
        self.packages = self.root / "packages"
        self.profile = self.state / "setup-profile.json"
        self.config({})

    def config(self, values):
        defaults = dict(schemaVersion=1, mode="local-python", projectsDir=str(self.root.parent / "projects"),
                        basePython=str(self.root / "runtimes/python.exe"), venvDir=str(self.state / "venv"),
                        venvPython=str(self.state / "venv/Scripts/python.exe"))
        self.profile.write_text(json.dumps(defaults | values), encoding="utf8")

    def package(self, path=None, data=SYNTHETIC):
        path = path or self.packages / uuid4().hex / "synthetic.exe"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def scan(self, *age, hold="-", state=None, real=False):
        result = subprocess.run([self.official if real else self.synthetic, state or self.state, hold, *age],
                                capture_output=True, encoding="utf8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        groups = json.loads(result.stdout)
        self.assertEqual(len(set(g["Id"] for g in groups)), len(groups))
        for item in groups:
            self.assertTrue(item["Id"].startswith("pkg-"))
            self.assertNotEqual(bool(item["Unavailable"]), bool(item["Digests"]))
        return groups

    @staticmethod
    def available(groups):
        return [g for g in groups if g["Digests"]]

    def test_only_old_exact_singleton_work_directories_with_full_fingerprint(self):
        valid = self.package()
        altered = self.package(data=SYNTHETIC[:-1]+b"!")
        shared = self.package()
        note = self.package(shared.parent / "notes.md", b"records")
        cached = self.package(self.packages / "synthetic.exe")
        invalid = self.package(self.packages / "not-a-guid" / "synthetic.exe")
        files = [valid, altered, shared, note, cached, invalid]
        before = {file: file.read_bytes() for file in files}
        age = [p for file in files for p in (file, file.parent)]
        groups = self.scan(*age)
        (choice,) = self.available(groups)
        self.assertEqual(choice["Path"], str(self.packages))
        self.assertTrue(choice["PackageRoot"])
        self.assertEqual(choice["Digests"], {str(valid.relative_to(self.packages)): PIN})
        self.assertEqual(sum(g["RetainedBytes"] for g in groups if g["Unavailable"]),
                         sum(len(b) for b in before.values()) - len(SYNTHETIC))
        self.assertEqual({file: file.read_bytes() for file in files}, before)
        self.assertEqual(self.scan(), groups)
        self.assertFalse(self.available(self.scan(real=True)))

    def test_retains_recent_or_open_files_even_if_reader_allows_shared_reads(self):
        file = self.package()
        self.assertFalse(self.available(self.scan()))
        self.assertFalse(self.available(self.scan(file)))
        self.assertFalse(self.available(self.scan(file.parent, hold=file)))
        self.assertTrue(self.available(self.scan()))

    def test_linked_or_named_stream_files_never_qualify(self):
        file = self.package()
        os.link(file, self.root / "evidence")
        stream = self.package()
        Path(str(stream)+":notes").write_bytes(b"private")
        self.assertFalse(self.available(self.scan(file, file.parent, stream, stream.parent)))

    def test_invalid_or_overlapping_profile_and_nonstandard_root(self):
        file = self.package()
        self.assertTrue(self.available(self.scan(file, file.parent)))
        for key, active in (("projectsDir", self.packages), ("venvDir", file.parent),
                            ("hostPython", file), ("previousVenvDir", self.root)):
            self.config({"mode":"local-python", "projectsDir":str(self.root.parent / "other"), key:str(active)})
            with self.subTest(key=key):
                self.assertFalse(self.available(self.scan()))
        self.profile.write_bytes(b"{bad profile")
        self.assertFalse(self.available(self.scan()))
        self.config({"schemaVersion": 2})
        self.assertFalse(self.available(self.scan()))
        self.config({"mode": "local-docker"})
        self.assertTrue(self.available(self.scan()))
        for name in ("local-server.json", "host-pair-daemon.json", "reinstall-python.json"):
            record = self.state / name
            record.write_bytes(b"{}")
            self.assertFalse(self.available(self.scan()))
            record.unlink()
        self.profile.unlink()
        self.assertFalse(self.available(self.scan()))
        alternate = self.root / "other"
        alternate.mkdir()
        (alternate / self.profile.name).write_text('{"mode":"local-docker"}', encoding="utf8")
        self.assertFalse(self.available(self.scan(state=alternate)))

    def test_runtime_and_rollback_are_retained_even_with_identical_contents(self):
        runtime = self.state / "runtimes"
        old = self.package(runtime / "python-3.12.9" / "python.exe")
        repair = self.package(runtime / "python-3.12.9-repair" / "python.exe")
        rollback = self.state / "rollback"
        for name in ("A","B"):
            self.package(rollback / name / "sciauto-1.0.1.tar.zst")
        self.package(self.state / "python-recovered-01234567" / "python.exe")
        self.config({"mode":"local-python", "basePython":str(old), "projectsDir":str(self.root / "projects")})
        rows = self.scan(old, repair, real=True)
        self.assertFalse(self.available(rows))
        self.assertEqual({g["Path"]:g["RetainedBytes"] for g in rows},
                         {str(runtime):2*len(SYNTHETIC), str(rollback):2*len(SYNTHETIC)})

    def test_reparse_directory_does_not_contribute_external_data(self):
        external = self.package(self.root / "external" / "synthetic.exe")
        self.packages.mkdir()
        try:
            os.symlink(external.parent, self.packages / uuid4().hex, target_is_directory=True)
            os.symlink(external.parent, self.state / "rollback", target_is_directory=True)
        except OSError as error:
            self.skipTest("Windows denied synthetic symlinks: "+str(error))
        groups = self.scan(external, external.parent)
        self.assertFalse(self.available(groups))
        self.assertTrue(all(g["RetainedBytes"] == -1 for g in groups))
