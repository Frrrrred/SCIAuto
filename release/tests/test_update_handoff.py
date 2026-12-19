"""Exercise the actual cross-process update protocol without installing or updating anything."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest


HANDOFF = Path(__file__).resolve().parents[1] / "desktop/UpdateHandoff.cs"
DRIVER = r'''
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;

class Fixture {
    const string Target="v1.0.0-r20", Current="v1.0.0-r19";
    static string At(string name) { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory,name); }
    static void Write(string name,string value) { File.WriteAllText(At(name),value); }

    static int Child(string[] args,string scenario) {
        if (scenario=="early") {
            Write("child","early exit");
            return 37;
        }
        string expected=scenario=="reject" ? "v1.0.0-r21" : Target;
        using (var parent=Process.GetProcessById(Int32.Parse(args[5]))) {
            if (parent.Handle==IntPtr.Zero) throw new IOException("missing parent");
            bool accepted=UpdateHandoff.Receive(args,expected,At("Parent.exe"),() => {
                if (args[3]!=new string('a',40)) throw new IOException("commit changed");
                Write("verified","yes");
            });
            if (accepted && !parent.HasExited) throw new IOException("premature update");
            Write("child",accepted ? "proceed" : "rejected");
            return accepted ? 0 : 1;
        }
    }

    static int Parent(string scenario) {
        using (var handoff=new UpdateHandoff()) {
            try { handoff.Prepare(At("Child.exe"),Target,Current,new string('a',40)); }
            catch (IOException) {
                if (handoff.Ready) throw new IOException("failed but ready");
                Write("parent","refused");
                return 0;
            }
            if (!handoff.Ready || !File.Exists(At("verified"))) throw new IOException("unverified handoff");
            if (scenario=="cancel") {
                Write("parent","cancelled");
                return 0; // Dispose signals cancellation without a commit.
            }
            handoff.Commit();
            Write("parent","committed");
        }
        Thread.Sleep(250);
        if (File.Exists(At("child")) || File.Exists(At("error"))) throw new IOException("parent still alive");
        Write("leaving","yes");
        return 0;
    }

    static int Main(string[] args) {
        try {
            string scenario=File.ReadAllText(At("scenario"));
            return args.Length==0 ? Parent(scenario) : Child(args,scenario);
        } catch (Exception error) {
            Write("error",error.ToString());
            return 90;
        }
    }
}
'''


@unittest.skipUnless(os.name == "nt", "Windows named events and Windows desktop runtime")
class UpdateHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.exe = work/"Fixture.exe"
        driver = work/"Driver.cs"
        driver.write_text(DRIVER, encoding="utf8")
        compiler = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([compiler, "/nologo", "/platform:x64", "/target:winexe", "/langversion:5",
                        "/codepage:65001", "/out:"+str(cls.exe), HANDOFF, driver], cwd=work,
                       check=True, timeout=60)

    def exercise(self, scenario, parent, child, verified):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory).resolve()/"临时 用户"
            work.mkdir()
            for name in ("Parent.exe", "Child.exe"):
                shutil.copyfile(self.exe, work/name)
            (work/"scenario").write_text(scenario, encoding="ascii")
            # A rejected or dead child must not leave the parent waiting for
            # the production 45 s readiness timeout. Never shorten that timeout in a copy.
            result = subprocess.run([work/"Parent.exe"], cwd=work, timeout=20)
            deadline = time.monotonic()+8
            while not (work/"error").exists() and not (work/"child").exists() and time.monotonic()<deadline:
                time.sleep(.05)
            if (work/"error").exists():
                self.fail((work/"error").read_text(encoding="utf8"))
            self.assertEqual(result.returncode, 0)
            self.assertEqual((work/"parent").read_text(encoding="utf8"), parent)
            self.assertEqual((work/"child").read_text(encoding="utf8"), child)
            self.assertEqual((work/"verified").exists(), verified)
            self.assertEqual((work/"leaving").exists(), child=="proceed")
            # Child writes its result just before exiting. Wait for its image
            # mapping to be released before removing this disposable fixture.
            for name in ("Child.exe", "Parent.exe"):
                for attempt in range(60):
                    try:
                        (work/name).unlink()
                        break
                    except PermissionError:
                        if attempt==59:
                            raise
                        time.sleep(.05)

    def test_child_exit_before_readiness_fails_promptly(self):
        self.exercise("early", "refused", "early exit", False)

    def test_wrong_release_refused_without_verification(self):
        self.exercise("reject", "refused", "rejected", False)

    def test_verified_commit_waits_for_desktop_exit(self):
        self.exercise("commit", "committed", "proceed", True)

    def test_cancel_after_readiness_never_proceeds(self):
        self.exercise("cancel", "cancelled", "rejected", True)
