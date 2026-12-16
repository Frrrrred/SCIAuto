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
        TestLoopbackMessages();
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
            Require(find("setupLoopback").Enabled && find("setupLoopback").Visible,
                    "Connection diagnostics must be accessible before first setup");
            Require(((CheckBox)find("dockerTypesetter")).Checked, "Fresh Docker omits the typesetter");
            Require(find("dockerPrerequisites").Text.Contains("联网"), "No first-build network warning");
            var host = (ComboBox)find("dockerPython");
            var apply = (Button)find("setupApply");
            Require(host.SelectedIndex == 0 && !apply.Text.Contains("下载"), "Implicit download on first setup");
            host.SelectedIndex = 1;
            Require(apply.Text.Contains("下载") && host.Text.Contains("python.org"), "No explicit download offer");
            Require(find("dockerBundle").Enabled, "Offline import missing");
            var download = find("downloadMemory");
            Require(download.Visible && download.Enabled && download.Text.Contains("SCIAutoMemory"),
                    "Independent memory download missing");
            Require(find("dockerHindsight").Right < download.Left, "Memory download covers local build");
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
        TestSourceWizard(python);
        TestStartupDiagnostics();
        Require(Digest(profile) == before, "Preview changed the saved roles");
        File.WriteAllText(profile, "{\"composeFile\":\"compose.active.json\"}");
        using (var form = Preview()) {
            Require(!((CheckBox)form.Controls.Find("dockerTypesetter", true).Single()).Checked,
                    "Docker configuration predating mode and roles was expanded");
        }
        TestOfflineWizard();
        TestHostBridge(python);
        TestImageImport(python);
        TestMemoryDownload(python);
        TestSourceCommands(manifest);
        TestAcceptanceCommand(python);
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
            Require(!find("setupLoopback").Visible, "Diagnostics can race setup");
            var deadline = DateTime.UtcNow.AddSeconds(8);
            while (!apply.Enabled && DateTime.UtcNow < deadline) {
                Application.DoEvents();
                System.Threading.Thread.Sleep(10);
            }
            Require(find("setupLog").Text.Contains("校验失败"), "Tampered offline Python skipped verification");
            Require(find("setupLoopback").Visible && find("setupLoopback").Enabled, "No diagnostics after a failed setup");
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

    static void TestMemoryDownload(string python) {
        string profile = Path.Combine(stateDir, "setup-profile.json");
        WriteJson(profile, new { mode = "local-docker", roles = new[] {"workbench", "science"} });
        string before = Digest(profile);
        foreach (var incompatible in new[] { "--build-from-source", "--include-memory", "--include-hindsight",
                "--mode=local-python", "--defer-build", "--url=https://example.invalid" }) {
            try {
                DownloadMemoryCommand(new[] { "--download-memory", "--quiet", incompatible }, true);
                throw new Exception("Conflicting memory download option accepted");
            } catch (ArgumentException) { }
        }
        var manifest = new Dictionary<string, object>();
        string fixture = @"import json, sys
from pathlib import Path
def arg(key):return sys.argv[sys.argv.index(key)+1]
assert sys.flags.isolated and sys.flags.no_site and sys.flags.utf8_mode
assert len(sys.argv)==8 and sys.argv[1]=='fetch-memory'
assert Path(arg('--runtime'))==Path(__file__).parent
assert arg('--docker-host')=='npipe:////./pipe/test' and arg('--docker-bin')=='test docker.exe'
";
        Action fetch = () => FetchMemoryImage(python, manifest, "test docker.exe", "npipe:////./pipe/test");
        foreach (var response in new[] {"{}", "{'ok':False,'image':'local/sciautomemory:1.1.0-r1'}",
                                        "{'ok':True,'image':'unverified:latest'}"}) {
            File.WriteAllText(Setup,fixture+"print(json.dumps("+response+"))");
            manifest["localSetupSHA256"] = Digest(Setup);
            try { fetch(); throw new Exception("Misreported a memory import"); }
            catch (InvalidDataException) { }
        }
        File.WriteAllText(Setup,fixture+"print(json.dumps(dict(ok=True,image='local/sciautomemory:1.1.0-r1')))");
        try { fetch(); throw new Exception("Ran an unverified download helper"); }
        catch (InvalidDataException) { }
        manifest["localSetupSHA256"] = Digest(Setup);
        fetch();
        File.WriteAllText(Setup,"raise SystemExit(2)");
        manifest["localSetupSHA256"] = Digest(Setup);
        try { fetch(); throw new Exception("Ignored failed memory fetch"); }
        catch (IOException) { }
        Require(before == Digest(profile), "Download changed deployments");
    }

    static void TestSourceCommands(Dictionary<string,object> manifest) {
        var recipeDir = Directory.CreateDirectory(Path.Combine(root, "docker-recipe")).FullName;
        foreach (var role in CanonicalRoles) {
            var path = Path.Combine(recipeDir, "Dockerfile." + role);
            File.WriteAllText(path, "FROM scratch");
            JsonSection(JsonSection(manifest, "roles"), role)["dockerfileSHA256"] = Digest(path);
        }
        manifest["applicationCommit"] = "abc123";
        manifest["wheelSHA256"] = new string('b', 64);
        var recipe = Path.Combine(recipeDir, "Dockerfile.hindsight");
        File.WriteAllText(recipe, "FROM scratch");
        manifest["hindsightRecipeSHA256"] = Digest(recipe);
        manifest["hindsightImage"] = "local/sciauto-hindsight:1.1.0";
        var options = new DockerOptions { FromSource = true, Hindsight = true };
        var saved = new Dictionary<string,object> {
            {"mode","local-docker"},{"port",57891},{"mirror","tuna"},{"projectsDir",recipeDir},{"hostPython","custom.exe"}
        };
        int oldPort = 0;
        string mirror = null, directory = null;
        RestoreBuildPreferences(saved, options, ref oldPort, ref mirror, ref directory);
        Require(oldPort == 57891 && mirror == "tuna" && directory == recipeDir && options.Python == "custom.exe",
                "A CLI rebuild reset the previous interpreter, mirror, port or library");
        oldPort=57653; mirror="ustc"; directory=root; options.Python="";
        RestoreBuildPreferences(saved, options, ref oldPort, ref mirror, ref directory);
        Require(oldPort == 57653 && mirror == "ustc" && directory == root && options.Python == "",
                "Explicit preferences lost on rebuild");
        var plan = DockerBuildPlan(null, manifest, CanonicalRoles, tag => { throw new Exception("Reusing local builds"); }, true);
        var builds = LocalImageBuilds(plan, manifest, Mirrors["official"], options).ToList();
        Require(builds.Count == 5 && builds.Last().Tag == "local/sciauto-hindsight:1.1.0", "Missing independent Hindsight build");
        foreach (var build in builds) {
            var cmd = build.Arguments;
            Require(cmd.First()=="build" && cmd.Contains("--no-cache") && cmd.Contains("--pull=false") &&
                    cmd.Contains("io.sciauto.role-input=" + build.Digest) && cmd.Last()==root && cmd.Contains(build.Candidate)
                    && !cmd.Contains(build.Tag), "Missing no-cache, staged or local build");
        }
        var hsArgs = builds.Last().Arguments;
        Require(hsArgs.Count(x=>x=="--build-arg")==3 &&
                hsArgs.Contains("APT_MIRROR=" + Mirrors["official"][0]) &&
                hsArgs.Contains("PYPI_MIRROR=" + Mirrors["official"][1]) &&
                hsArgs.Contains("SOURCE_COMMIT=" + Convert.ToString(manifest["applicationCommit"])),
                "Hindsight build must use the same verified sources");
        options.FromSource = options.Hindsight = false;
        var old = LocalImageBuilds(new List<string>{"workbench"},manifest,Mirrors["official"],options).Single();
        Require(!old.Arguments.Contains("--no-cache"), "Normal builds should still reuse layers");
        options.FromSource = options.Hindsight = true;
        manifest["hindsightImage"]="local/sciautomemory:1.1.0-source";
        Require(LocalImageBuilds(plan,manifest,Mirrors["official"],options).Last().Tag=="local/sciautomemory:1.1.0-source",
                "SCIAutoMemory local build missing");
        manifest["hindsightImage"]=MemoryImage;
        try { LocalImageBuilds(plan,manifest,Mirrors["official"],options).ToList(); throw new Exception("Replaced download tag"); }
        catch (InvalidDataException) {}
        manifest["hindsightImage"]="vectorize/hindsight:latest";
        try { LocalImageBuilds(plan,manifest,Mirrors["official"],options).ToList(); throw new Exception("Foreign tag accepted"); }
        catch (InvalidDataException) {}
        manifest["hindsightImage"]="local/sciauto-hindsight:1.1.0";
        File.AppendAllText(recipe,"tamper");
        try { LocalImageBuilds(plan,manifest,Mirrors["official"],options).ToList(); throw new Exception("Tampered recipe accepted"); }
        catch (InvalidDataException) {}
    }

    static void TestAcceptanceCommand(string python) {
        var prior = new Dictionary<string,object>();
        GuardHostPair(prior, false, null);
        foreach (string reason in new [] { "clean", "requireHostPair", "hostPairDir" }) {
            prior.Clear();
            if (reason == "requireHostPair") prior[reason] = true;
            if (reason == "hostPairDir") prior[reason] = "existing";
            GuardHostPair(prior, reason == "clean", "mounted");
            try { GuardHostPair(prior, reason == "clean", null); throw new Exception("Dropped required pair " + reason); }
            catch (IOException) {}
        }
        string checker = Path.Combine(root, "installation_check.py");
        project = "sciauto-desktop-a5b02c70e8ab";
        var manifest = new Dictionary<string,object>();
        var profile = new Dictionary<string,object> {{"hostPython",python},{"pendingAcceptance",true},{"hostPairDir","mounted"}};
        var path = Path.Combine(stateDir,"setup-profile.json");
        WriteJson(path,profile);
        string probe = @"import json,sys
def arg(k):return sys.argv[sys.argv.index(k)+1]
assert sys.flags.isolated and arg('--project')=='sciauto-desktop-a5b02c70e8ab'
assert arg('--docker-bin')=='test docker.exe' and arg('--docker-host')=='npipe:////./pipe/test'
assert arg('--roles')=='workbench,paper,science,typesetter' and arg('--port')=='57654' and '--require-pair' in sys.argv
";
        Action check = () => VerifyInstallation(path,profile,manifest,CanonicalRoles.ToList(),57654,
                                               "test docker.exe","npipe:////./pipe/test",false);
        foreach (string result in new [] {"{}", "{'ok': False, 'checks': {'pair':'unreadable'}}",
                                          "{'ok': True, 'checks': {'pair':'failed'}}"}) {
            File.WriteAllText(checker,probe+"print(json.dumps("+result+"))");
            manifest["installationCheckSHA256"] = Digest(checker);
            try { check(); throw new Exception("Invalid acceptance receipt marked successful"); }
            catch (IOException) { }
            Require(ReadJson(path).ContainsKey("pendingAcceptance"), "Failed acceptance cannot retry");
        }
        File.WriteAllText(checker,probe+@"print(json.dumps(dict(ok=True, checks=dict.fromkeys(
            'workbench docker pair bridge paper workspace python r plot typst latex integrity cleanup'.split(),'ok'))))");
        try { check(); throw new Exception("Unverified acceptance helper executed"); }
        catch (InvalidDataException) {}
        manifest["installationCheckSHA256"] = Digest(checker);
        check();
        Require(!ReadJson(path).ContainsKey("pendingAcceptance"), "Successful verification repeated on reboot");
        File.WriteAllText(checker,"raise Exception('must not execute twice')");
        check();
    }

    static void TestLoopbackMessages() {
        var message = new Dictionary<string, object> {
            {"type", "configure-environment"}, {"reqId", "isolated"}, {"id", "loopback"}
        };
        string id;
        Require(TryEnvironmentTarget(message, out id) && id == "loopback", "No native diagnostic route");
        foreach (var field in new[] { "program", "port", "apply", "rollback" }) {
            message[field] = "unexpected";
            Require(!TryEnvironmentTarget(message, out id), "Untrusted diagnostic parameter " + field);
            message.Remove(field);
        }
        message["type"] = "install-dependency";
        Require(!TryEnvironmentTarget(message, out id), "Diagnostics cannot install a dependency");
        message["type"] = "configure-environment";
        message["reqId"] = 1;
        Require(!TryEnvironmentTarget(message, out id), "Invalid request id");
    }

    static void TestStartupDiagnostics() {
        using (var window = new StudioDesktopWindow(null, true, true) { Opacity = 0, ShowInTaskbar = false }) {
            var requests = new List<string>();
            window.ConfigureEnvironment = id => { requests.Add(id); return SetupResult.Configured; };
            window.ShowStartupError("synthetic service failure", () => requests.Add("restart"));
            var action = window.Controls.Find("startupLoopback", true).SingleOrDefault() as Button;
            Require(action != null && action.Visible && action.Enabled, "No diagnostics when the workbench is offline");
            action.PerformClick();
            Require(requests.SequenceEqual(new[] { "loopback" }) && !window.CoreWebView2Initialized,
                    "Startup diagnostics triggered a restart or required the web UI");
            window.ShowStartupError("missing WebView2", null, true);
            Require(!action.Visible, "Offered firewall diagnostics for missing WebView2");
        }
    }

    static void TestSourceWizard(string python) {
        Require(EnvironmentTargets.ContainsKey("docker-build"), "No desktop route to a fresh local build");
        using (var form = Preview("docker-build")) {
            Func<string, Control> find = key => form.Controls.Find(key, true).Single();
            Func<string, CheckBox> check = key => (CheckBox)find(key);
            Require(check("dockerFromSource").Checked && !check("dockerHindsight").Checked,
                    "A source build should never opt in to memory implicitly");
            Require(find("dockerPython").Text == python, "A source build lost the host Python selection");
            Require(!find("dockerBundle").Enabled && !check("buildNow").Enabled && check("buildNow").Checked,
                    "Conflicting import or defer choices");
            foreach (string role in new [] {"dockerPaper","dockerScience","dockerTypesetter"})
                Require(check(role).Checked && !check(role).Enabled, "Partial build selectable in full mode");
            check("dockerHindsight").Checked = true;
            Require(find("dockerPrerequisites").Text.Contains("SCIAutoMemory"), "Missing scope disclosure");
            Require(!find("downloadMemory").Enabled, "Download allowed during explicit memory build");
            Require(find("dockerPrerequisites").Bottom < find("dockerBundle").Top, "Source settings overlap");
            var body = (Panel)find("setupBody");
            Require(!body.HorizontalScroll.Visible, "Docker wizard unnecessarily scrolls sideways");
            if (body.ClientSize.Width >= 630 && body.ClientSize.Height >= 540 && form.Font.Height < 21)
                Require(body.ClientSize.Height >= find("projectSettings").Bottom, "Compact screen clips port");
            var motion = find("setupMotion");
            Require(!motion.Visible && motion.AccessibleRole == AccessibleRole.ProgressBar, "Hidden activity indicator");
            motion.Visible = true;
            using (var frame = new System.Drawing.Bitmap(motion.Width, motion.Height)) {
                motion.DrawToBitmap(frame,motion.ClientRectangle);
                Require(frame.GetPixel(frame.Width/2, frame.Height/2) != frame.GetPixel(0,0), "Activity indicator has no visible mark");
            }
            motion.Visible = false;
            check("dockerFromSource").Checked = false;
            Require(!check("dockerHindsight").Checked && !check("dockerHindsight").Enabled, "Hindsight leaked into incremental");
            Require(find("downloadMemory").Enabled, "Memory download requires a rebuild");
            Require(check("dockerPaper").Checked && !check("dockerScience").Checked && !check("dockerTypesetter").Checked,
                    "Original component choices lost");
            Require(find("dockerBundle").Enabled && check("buildNow").Enabled, "Other modes lost");
            check("buildNow").Checked = false;
            check("dockerFromSource").Checked = true;
            Require(check("buildNow").Checked && !check("dockerHindsight").Checked, "Deferred full build");
            check("dockerFromSource").Checked = false;
            Require(!check("buildNow").Checked, "Previous build option lost");
        }
    }

    static Form Preview(string target = null) {
        var form = CreateStudioWizardForm(null, target);
        form.Opacity = 0;
        form.ShowInTaskbar = false;
        form.Show();
        ((RadioButton)form.Controls.Find("modeDocker", true).Single()).Checked = true;
        Application.DoEvents();
        return form;
    }
}
