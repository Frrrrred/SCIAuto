using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Windows.Forms;

internal static class FreshSetup {
    [STAThread] static int Main(string[] args) {
        try {
            if (args.Length == 2) return Desktop.DeferredCli(args[0], args[1] == "partial");
            Desktop.TestFreshSetup(args[0]);
            Console.WriteLine("PASS");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex);
            return 1;
        }
    }
}

internal static partial class Desktop {
    internal static int DeferredCli(string python, bool partial) {
        string folder = AppDomain.CurrentDomain.BaseDirectory;
        Environment.SetEnvironmentVariable("SCIAUTO_DESKTOP_STATE", Path.Combine(folder, "cli-state"));
        var args = new List<string> { "--configure", "--quiet", "--defer-build", "--mode=local-docker",
            "--library=" + Path.Combine(folder, "cli-projects") };
        if (partial) args.Add("--roles=paper");
        else args.Add("--python=" + python);
        return Main(args.ToArray());
    }

    static void Require(bool valid, string detail) {
        if (!valid) throw new Exception(detail);
    }

    internal static void TestFreshSetup(string python) {
        root = AppDomain.CurrentDomain.BaseDirectory;
        stateDir = Path.Combine(root, "state");
        var manifest = new Dictionary<string, object> { { "version", "1" }, { "roles", CanonicalRoles.ToDictionary(
            name => name, name => (object)new Dictionary<string, object> { { "inputSHA256", new string('a', 64) } }) } };
        var ready = "verified|" + new string('a', 64);
        Require(NormalizeRoles(null).SequenceEqual(CanonicalRoles), "Fresh CLI omits the typesetter");
        Require(NormalizeRoles("paper").SequenceEqual(new[] {"workbench", "paper"}), "Explicit CLI roles ignored");
        Require(!DockerBuildPlan(null, manifest, CanonicalRoles, tag => ready).Any(), "Imported images ignored");
        Require(DockerBuildPlan(null, manifest, CanonicalRoles, tag => "").SequenceEqual(CanonicalRoles), "Empty engine");
        Require(DockerBuildPlan(null, manifest, CanonicalRoles, tag => tag.Contains("science") ? "" : ready)
            .SequenceEqual(new [] {"science"}), "Rebuild touched an unrelated role");
        using (var form = Preview()) {
            Func<string, Control> find = key => form.Controls.Find(key, true).Single();
            Require(((CheckBox)find("dockerTypesetter")).Checked, "Fresh Docker omits the typesetter");
            Require(find("dockerPrerequisites").Text.Contains("联网"), "No first-build network warning");
            var host = (ComboBox)find("dockerPython");
            var apply = (Button)find("setupApply");
            Require(host.SelectedIndex == 0 && !apply.Text.Contains("下载"), "Implicit download on first setup");
            host.SelectedIndex = 1;
            Require(apply.Text.Contains("下载") && host.Text.Contains("python.org"), "No explicit download offer");
            Require(find("dockerBundle").Enabled, "Offline import missing");
            Require(find("dockerSettings").Bottom < find("projectSettings").Top, "Clipped settings");
        }
        Require(!Directory.Exists(stateDir), "Preview wrote local state");
        string profile = Path.Combine(stateDir, "setup-profile.json");
        WriteJson(profile, new { mode = "local-docker", roles = new [] {"workbench", "paper"}, hostPython = python });
        string before = Digest(profile);
        Require(NormalizeRoles(null, ReadJson(profile)).SequenceEqual(new[] {"workbench", "paper"}),
                "Implicit CLI upgrade overrode existing roles");
        Require(NormalizeRoles(null, new Dictionary<string, object>{{"mode", "local-docker"}})
                .SequenceEqual(new[] {"workbench", "paper", "science"}), "Legacy fallback changed");
        using (var form = Preview()) {
            Func<string, Control> find = key => form.Controls.Find(key, true).Single();
            Require(!((CheckBox)find("dockerTypesetter")).Checked && !((CheckBox)find("dockerScience")).Checked,
                    "Saved roles changed");
            Require(find("dockerPython").Text == python, "Saved host Python lost");
        }
        Require(Digest(profile) == before, "Opening setup edited profile");
        File.WriteAllText(profile, "{\"composeFile\":\"compose.active.json\"}");
        using (var form = Preview()) {
            Require(!((CheckBox)form.Controls.Find("dockerTypesetter", true).Single()).Checked,
                    "Docker configuration predating mode and roles was expanded");
        }
        TestOfflineWizard();
        TestHostBridge(python);
        TestImageImport(python);
        TestLegacyAutoPython();
    }

    static void TestOfflineWizard() {
        File.WriteAllText(Path.Combine(root, ManagedPython.ArchiveName), "tampered");
        stateDir = Path.Combine(root, "isolated");
        using (var form = Preview()) {
            Func<string, Control> find = key => form.Controls.Find(key, true).Single();
            Require(find("dockerPython").Text.Contains("内置"), "No bundled Python in Docker setup");
            var apply = (Button)find("setupApply");
            Require(!apply.Text.Contains("下载"), "Bundled install offered a download");
            System.Threading.SynchronizationContext.SetSynchronizationContext(new WindowsFormsSynchronizationContext());
            apply.PerformClick();
            var deadline = DateTime.UtcNow.AddSeconds(8);
            while (!apply.Enabled && DateTime.UtcNow < deadline) {
                Application.DoEvents();
                System.Threading.Thread.Sleep(10);
            }
            Require(find("setupLog").Text.Contains("校验失败"), "Tampered offline Python skipped verification");
            Require(!File.Exists(Path.Combine(stateDir, "setup-profile.json")), "Saved profile after bad archive");
        }
    }

    static void TestHostBridge(string python) {
        var notices = new List<string>();
        string setup = Path.Combine(root, "local_setup.py");
        File.WriteAllText(setup, @"import json, os, sys
from pathlib import Path
assert sys.flags.isolated and sys.flags.utf8_mode and sys.argv[1]=='ensure-host-pair'
assert Path(os.environ['SCIAUTO_PYTHON']).samefile(sys.executable)
pair = Path(sys.argv[sys.argv.index('--state')+1])/'host-pair'
pair.mkdir(parents=True, exist_ok=True)
(pair/'host.pem').write_text('fixture')
(pair/'pair.json').write_text('{}')
print(json.dumps(dict(available=True,pairDir=str(pair)),ensure_ascii=False))");
        WriteJson(Path.Combine(root, "components.json"), new { localSetupSHA256 = Digest(setup) });
        Require(TryEnsureHostPairMount(python, notices.Add) == Path.Combine(stateDir, "host-pair"), "Valid bridge rejected");
        Require(TryEnsureHostPairMount(Path.Combine(stateDir, "no-python.exe"), notices.Add) == null &&
                notices.Last().Contains("Python"), "Missing Python not explained");
        File.AppendAllText(setup, "\n# changed");
        Require(TryEnsureHostPairMount(python, notices.Add) == null && notices.Last().Contains("校验"), "Setup digest ignored");
        File.WriteAllText(setup, "import sys; sys.stderr.write('private\\n'*30000); print('{\"available\":false}')");
        WriteJson(Path.Combine(root, "components.json"), new { localSetupSHA256 = Digest(setup) });
        Require(TryEnsureHostPairMount(python, notices.Add) == null &&
                notices.Last().Contains("OpenSSL") && !notices.Last().Contains("private"), "Silent or leaky bridge error");
    }

    static void TestImageImport(string python) {
        string helper = Path.Combine(root, "environment_bundle.py");
        string pack = Directory.CreateDirectory(Path.Combine(root, "合成 离线包&样本")).FullName;
        string index = Path.Combine(pack, "environment-lock.json");
        File.WriteAllText(index, "{}");
        File.WriteAllText(helper, @"import json, sys
from pathlib import Path
assert sys.flags.isolated and sys.flags.no_site and sys.argv[1]=='import'
assert Path(sys.argv[2]).name=='合成 离线包&样本'
def arg(key):return sys.argv[sys.argv.index(key)+1]
assert arg('--docker-host')=='npipe:////./pipe/test' and arg('--docker-bin')=='test docker.exe'
roles=arg('--roles').split(',')
assert roles==['workbench','paper']
print(json.dumps(dict(action='import',sha256=arg('--sha256'),roles=roles)))");
        var manifest = new Dictionary<string, object> {{"environmentBundleSHA256", Digest(helper)},
                                                       {"localSetupSHA256", Digest(Setup)}};
        var options = new DockerOptions { Python = python, Bundle = pack };
        Action apply = () => ImportEnvironment(options, manifest, NormalizeRoles("paper"),
            "test docker.exe", "npipe:////./pipe/test");
        foreach (string value in new[] {"", "not a hash", new string('0',64)}) {
            options.Expected = value;
            try { apply(); }
            catch (InvalidDataException) { continue; }
            throw new Exception("Unverified hash accepted");
        }
        options.Expected = Digest(index).ToUpperInvariant();
        apply();
        string originalHelper = File.ReadAllText(helper);
        File.WriteAllText(helper, "print('{}')");
        manifest["environmentBundleSHA256"] = Digest(helper);
        bool rejected = false;
        try { apply(); } catch (InvalidDataException) { rejected = true; }
        Require(rejected, "Unconfirmed receipt accepted");
        File.WriteAllText(helper, originalHelper);
        manifest["environmentBundleSHA256"] = Digest(helper);
        string original = File.ReadAllText(Setup);
        File.AppendAllText(Setup, "\n# modified import dependency");
        bool blocked = false;
        try { apply(); } catch (InvalidDataException) { blocked = true; }
        Require(blocked, "Unverified local_setup.py accepted for import");
        File.WriteAllText(Setup, original);
        File.AppendAllText(helper, "\n# changed");
        try { apply(); }
        catch (InvalidDataException) { return; }
        throw new Exception("Unverified bundle helper accepted");
    }

    static void TestLegacyAutoPython() {
        var legacy = new Dictionary<string, object> {{"hostPython", ""}};
        string empty = SelectedHostPython(legacy);
        legacy.Remove("hostPython");
        Require(empty == SelectedHostPython(legacy), "Missing and empty host preference differ");
        var archive = Environment.GetEnvironmentVariable("SCIAUTO_TEST_BUNDLE");
        if (String.IsNullOrEmpty(archive)) return;
        File.Copy(archive, Path.Combine(root, ManagedPython.ArchiveName), true);
        string found = HostPython(empty, allowBundled: true);
        Require(ManagedPython.IsManaged(stateDir, found) && ManagedPython.Ready(found), "Did not prepare offline interpreter");
        string actual = RunPythonTool(found, new[] { "-ISB", "-c",
            "import platform,ssl,venv;print(platform.python_version())" }, "probe", "Runtime probe failed", null);
        Require(ManagedPython.Version == actual, "Extracted Python version differs");
        Console.WriteLine("READY");
    }

    static Form Preview() {
        var form = CreateStudioWizardForm(null);
        form.Opacity = 0;
        form.ShowInTaskbar = false;
        form.Show();
        ((RadioButton)form.Controls.Find("modeDocker", true).Single()).Checked = true;
        Application.DoEvents();
        return form;
    }
}
