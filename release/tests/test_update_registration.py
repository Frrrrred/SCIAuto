"""Exercise the EXE update transaction with disposable files and an in-memory HKCU."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from release.desktop.windows_package import HERE, bootstrap_dependencies


# Compile the real installation and registration code a second time with the
# registry, shell paths, installation root and cabinet bound to a fixture.
ALIASES = """
namespace Isolated {
using Registry = Isolated.MemoryKey;
using RegistryKey = Isolated.MemoryKey;
using Environment = Isolated.Folders;
"""

HARNESS = r'''
using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;

[assembly: System.Reflection.AssemblyConfiguration("11507a0e2f5e69d5dfa40a62a1bd7b6ee57e6bcd85c67c9b8431b36fff21c437")]

namespace Isolated {
    static class LegacyMigration {
        internal static void Transfer(string code,Action<string> report,Action<Action> publish) {
            throw new Exception("unexpected MSI migration");
        }
    }
    sealed class MemoryKey : IDisposable {
        internal static readonly MemoryKey CurrentUser = new MemoryKey();
        internal readonly Dictionary<string,object> Items = new Dictionary<string,object>();
        public int ValueCount { get { return Items.Count; } }
        public int SubKeyCount { get { return 0; } }
        public MemoryKey OpenSubKey(string name,bool write=false) { return Items.Count==0 ? null : this; }
        public MemoryKey CreateSubKey(string name) { return this; }
        public void DeleteSubKey(string name,bool fail=true) { Items.Clear(); }
        public void DeleteValue(string name,bool fail=true) { Items.Remove(name); }
        public void SetValue(string name,object value) { Items[name]=value; }
        public object GetValue(string name,object fallback,Microsoft.Win32.RegistryValueOptions options) {
            return Items.ContainsKey(name) ? Items[name] : fallback;
        }
        public void Dispose() {}
    }
    static class Folders {
        public enum SpecialFolder { Programs, DesktopDirectory, LocalApplicationData }
        public static string GetFolderPath(SpecialFolder key) {
            return Directory.CreateDirectory(Path.Combine(Directory.GetCurrentDirectory(),key.ToString())).FullName;
        }
    }
    static class Setup {
        public static string InstallDirectory = Path.Combine(Directory.GetCurrentDirectory(),"app");
        public static string DesktopStateDirectory = Path.Combine(Directory.GetCurrentDirectory(),"state");
        public static bool PayloadMatches(string root,IEnumerable<string> rows,bool keep) {
            return global::Setup.PayloadMatches(root,rows,keep);
        }
        public static bool MatchesInstalledBinary(Stream file,string hash) {
            return global::Setup.MatchesInstalledBinary(file,hash);
        }
    }
    static class PortablePayload {
        internal static string Hash(string file) {
            using(var sha=SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(File.ReadAllBytes(file))).Replace("-","");
        }
        internal static string[] Index(string name) {
            if (name=="SCIAuto.maintenance.sha256") return new[]{Hash("maintenance")};
            return Directory.GetFiles("candidate").Select(f=>Hash(f)+"  "+Path.GetFileName(f)).ToArray();
        }
        internal static void Extract(string package,string stage,Action<string> report,bool launch) {
            Directory.CreateDirectory(stage);
            foreach (var f in Directory.GetFiles(package)) File.Copy(f,Path.Combine(stage,Path.GetFileName(f)));
        }
    }
    static class Receipt {
        static void Require(bool valid,string reason) { if(!valid) throw new Exception(reason); }
        static string Target(string name) { return Path.Combine(Setup.InstallDirectory,name); }
        static void Reject(Action request) {
            try { request(); }
            catch(IOException) { return; }
            throw new Exception("invalid upgrade accepted");
        }
        static void CheckNew() {
            Require(File.ReadAllText(Target("SCIAuto.exe"))=="new","new application");
            Require(File.ReadAllText(Target("SCIAutoMaintenance.exe"))=="replacement","maintenance");
            Require(File.ReadAllText(Target("desktop.env"))=="edited","configuration");
            Require(UserRegistration.PreviousFiles().SequenceEqual(PortablePayload.Index("installed")),"new registry");
            Require(UserRegistration.ShortcutsMatch(),"links");
        }
        [STAThread] public static void Main() {
            Directory.CreateDirectory("candidate");
            File.WriteAllText(@"candidate\SCIAuto.exe","new");
            File.WriteAllText(@"candidate\added.txt","only in new");
            File.WriteAllText(@"candidate\desktop.env","# Desktop defaults\n");
            Action forbidden=()=>{ throw new Exception("installation mode was not an upgrade"); };
            Reject(()=>UserInstall.Install("candidate",delegate {},afterRegistration:forbidden));
            Require(!Directory.Exists(Setup.InstallDirectory),"absent registration");
            Directory.CreateDirectory(Setup.InstallDirectory);
            File.WriteAllText(Target("SCIAuto.exe"),"old");
            File.WriteAllText(Target("SCIAutoMaintenance.exe"),"old maintenance");
            File.WriteAllText(Target("desktop.env"),"edited");
            File.WriteAllText(Target("sciauto-old.whl"),"old component");
            var original=UserRegistration.Values();
            original["DisplayVersion"]="previous";
            original["Files"]=Directory.GetFiles(Setup.InstallDirectory)
                .Select(f=>PortablePayload.Hash(f)+"  "+Path.GetFileName(f)).ToArray();
            var reg=MemoryKey.CurrentUser.Items;
            foreach(var row in original) reg.Add(row.Key,row.Value);
            Reject(()=>UserInstall.Install("candidate",delegate {},"msi",afterRegistration:forbidden));
            string app=Target("SCIAuto.exe");
            Require(global::Setup.VerifyBeforeCommit(app,null)==null,"normal install");
            File.WriteAllText(@"candidate\SCIAuto.exe","unexpected desktop");
            Reject(()=>UserInstall.Install("candidate",delegate {},
                afterRegistration:global::Setup.VerifyBeforeCommit(app,forbidden)));
            Require(File.ReadAllText(app)=="old" && original.All(r=>reg[r.Key].Equals(r.Value)),"desktop verification rollback");
            File.WriteAllText(@"candidate\SCIAuto.exe","new");
            int visits=0;
            try {
                UserInstall.Install("candidate",delegate {},afterRegistration:()=>{
                    visits++;
                    CheckNew();
                    Require(!File.Exists(Target("sciauto-old.whl")),"old component retired");
                    throw new IOException("synthetic readiness failure");
                });
                throw new Exception("failure ignored");
            } catch(IOException ex) { if(ex.Message!="synthetic readiness failure") throw; }
            Require(visits==1 && reg.Count==original.Count && original.All(r=>reg[r.Key].Equals(r.Value)),"registry rollback");
            Require(!Directory.Exists(@"Programs\SCIAuto") && !File.Exists(@"DesktopDirectory\SCIAuto.lnk"),"shortcut rollback");
            Require(File.ReadAllText(Target("SCIAuto.exe"))=="old" && File.ReadAllText(Target("SCIAutoMaintenance.exe"))=="old maintenance","file rollback");
            Require(File.ReadAllText(Target("desktop.env"))=="edited" && !File.Exists(Target("added.txt")),"user data");
            Require(File.ReadAllText(Target("sciauto-old.whl"))=="old component","archive rollback");
            UserInstall.Install("candidate",delegate {},afterRegistration:
                global::Setup.VerifyBeforeCommit(app,()=>{ visits++; CheckNew(); }));
            CheckNew();
            Require(visits==2 && !Directory.GetDirectories(".","SCIAuto-*").Any(),"stage cleanup");
            UserInstall.Install("candidate",delegate {});
            CheckNew();
            Console.Write("restored and retried");
        }
    }
}
'''


@unittest.skipUnless(sys.platform == "win32", "Windows per-user EXE update")
class UpdateRegistration(unittest.TestCase):
    def test_failed_check_restores_files_registration_and_shortcuts_then_allows_retry(self):
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with tempfile.TemporaryDirectory() as tmp:
            # A shortcut must survive rollback and reinstall even when the shell's
            # active ANSI code page cannot represent the account or link name.
            root = Path(tmp) / "安装 проверка 한글"
            root.mkdir()
            (root / "maintenance").write_bytes(b"replacement")
            (root / "Fixture.cs").write_text(HARNESS, encoding="utf8")
            sources = ["UserInstall.cs", "UserRegistration.cs"]
            for name in sources:
                (root / name).write_text(ALIASES + (HERE / name).read_text(encoding="utf8") + "\n}\n", encoding="utf8")
            build = subprocess.run([
                compiler, "/nologo", "/platform:x64", "/codepage:65001", "/main:Isolated.Receipt",
                "/reference:System.Core.dll", "/reference:System.Drawing.dll",
                "/reference:System.Windows.Forms.dll", "/reference:System.Web.Extensions.dll",
                "/resource:maintenance,SCIAuto.maintenance", "/out:Test.exe",
                *bootstrap_dependencies(), HERE / "Bootstrap.cs", *sources, "Fixture.cs"
            ], cwd=root, timeout=35, capture_output=True)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            result = subprocess.run([root / "Test.exe"], cwd=root, timeout=30, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout, b"restored and retried")
