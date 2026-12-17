// Compile with Desktop.cs and /main:TrayLayout. No desktop session or backend is started.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Windows.Forms;

internal static class TrayLayout {
    [STAThread] static int Main(string[] args) {
        // This executable also stands in for the configured interpreter. Never contact a real service.
        // Only the harness passes a single output directory. An unrecognised
        // interpreter invocation must fail without starting the fixture again.
        if (args.Length != 1 || !Directory.Exists(args[0])) {
            if (args.Length == 4 && args[0] == "-I" && args[1] == "-B" && args[2] == "-c") {
                File.WriteAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "python-probed"), "");
                return 0;
            }
            if (args.Length < 7 || args[0] != "-IB" || args[1] != "-X" || args[2] != "utf8" ||
                Path.GetFileName(args[3]) != "local_setup.py" || args[5] != "--state" ||
                Environment.GetEnvironmentVariable("PYTHONIOENCODING") != "utf-8")
                return 8;
            if (args[4] == "start-python" && args.Length == 9 && args[7] == "--runtime") {
                Console.WriteLine("http://127.0.0.1:" + Environment.GetEnvironmentVariable("SCIAUTO_WEB_PORT") + "/#fixture");
                return 0;
            }
            if (args[4] == "configure" && args.Length == 17 && args[7] == "--runtime" && args[10] == "local-python"
                && args[14] == "56632" && args[16].EndsWith("fixture-projects")) return 0;
            if (args.Length != 7 || args[4] != "stop-python") return 8;
            Console.OutputEncoding = new System.Text.UTF8Encoding(false);
            Console.Error.WriteLine("无法确认进程身份");
            return 7;
        }
        try { Desktop.VerifyMenuLayout(); return 0; }
        catch (Exception ex) { Console.Error.WriteLine(ex); return 1; }
    }
}

internal static partial class Desktop {
    static void MenuPreview(ToolStripDropDown menu, string name) {
        menu.PerformLayout();
        menu.Size = menu.GetPreferredSize(Size.Empty);
        menu.PerformLayout();
        using (var image = new Bitmap(menu.Width, menu.Height)) {
            menu.DrawToBitmap(image, menu.ClientRectangle);
            image.Save(Path.Combine(root, name + ".png"), System.Drawing.Imaging.ImageFormat.Png);
        }
        foreach (ToolStripItem item in menu.Items) {
            if (item.Bounds.Top < 0 || item.Bounds.Bottom > menu.Height || item.Bounds.Right > menu.Width)
                throw new Exception("Clipped item " + item.Text + item.Bounds + " on " + menu.Size);
        }
    }

    static string ReadFixtureLine(StreamReader output) {
        var line = output.ReadLineAsync();
        if (!line.Wait(4000) || String.IsNullOrEmpty(line.Result))
            throw new Exception("Missing loopback fixture reply");
        return line.Result;
    }

    static void CheckWebProbe(string response, bool ready, string html = "", bool requireBuiltIn = true, Func<int,bool> instanceProbe = null) {
        // A newly compiled EXE may not listen under Windows inbound policy.
        // Only the socket lives in the test runner's interpreter. Exercise
        // the real desktop client and check the received request here.
        var python = Environment.GetEnvironmentVariable("SCIAUTO_TEST_PYTHON");
        var script = Environment.GetEnvironmentVariable("SCIAUTO_TEST_TRAY_SERVER");
        if (!File.Exists(python) || !Path.IsPathRooted(python) || !File.Exists(script) || !Path.IsPathRooted(script))
            throw new Exception("Missing Python loopback test fixture");
        var info = new System.Diagnostics.ProcessStartInfo(python, "-I -B -S -X utf8 \"" + script + "\"") {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true
        };
        using (var server = System.Diagnostics.Process.Start(info)) {
            try {
                var data = System.Text.Encoding.ASCII.GetBytes("HTTP/1.1 " + response +
                    "\r\nContent-Length: " + html.Length + "\r\nConnection: close\r\n\r\n" + html);
                server.StandardInput.WriteLine(Convert.ToBase64String(data));
                server.StandardInput.Close();
                int port = Int32.Parse(ReadFixtureLine(server.StandardOutput));
                bool result = instanceProbe == null ? DockerWebReady(port, requireBuiltIn) : instanceProbe(port);
                var headers = Convert.FromBase64String(ReadFixtureLine(server.StandardOutput));
                using (var reader = new StringReader(System.Text.Encoding.ASCII.GetString(headers))) {
                    if (instanceProbe != null && reader.ReadLine() != "GET /local/instance HTTP/1.1")
                        throw new Exception("Unexpected session probe target");
                    string line;
                    while (!String.IsNullOrEmpty(line=reader.ReadLine()))
                        if (line.StartsWith("Authorization:", StringComparison.OrdinalIgnoreCase))
                            throw new Exception("No credentials on the readiness probe");
                }
                if (!server.WaitForExit(4000) || server.ExitCode != 0 || result != ready)
                    throw new Exception("Docker web readiness: " + response);
            } finally {
                if (!server.HasExited) {
                    try { server.Kill(); } catch (InvalidOperationException) { }
                    if (!server.WaitForExit(4000)) throw new Exception("Loopback fixture did not exit");
                }
            }
        }
    }

    internal static void VerifyMenuLayout() {
        VerifySessionRotation();
        CheckWebProbe("503 Unavailable\r\nContent-Type: text/html",false);
        CheckWebProbe("200 OK\r\nContent-Type: application/json",false);
        const string htmlOK = "200 OK\r\nContent-Type: text/html; charset=utf-8";
        CheckWebProbe(htmlOK, false, "<script>import(\"/assets/sciauto-app.js\")</script>");
        CheckWebProbe(htmlOK, true, "<script>import(\"/assets/sciauto-open-app.js\")</script>");
        CheckWebProbe(htmlOK, true, "<html>custom entry</html>", false);
        const string web = "sciauto-web|running|starting";
        const string science = "sciauto-science-runner|running|healthy";
        var roles = NormalizeRoles("science");
        if (!DockerServicesReady(NormalizeRoles("workbench"), web) ||
            !DockerServicesReady(roles, web + "\r\n" + science) ||
            !DockerServicesReady(NormalizeRoles("paper,science,typesetter"), web + "\n" + science +
                "\nsciauto-paper-mcp|running|healthy\nsciauto-typesetter|running|healthy"))
            throw new Exception("Healthy selected services must be reusable");
        foreach (var rows in new[] { "", web, science, web + "\n" + science.Replace("healthy","starting"),
                web + "\n" + science.Replace("running","exited"), web.Replace("starting","unhealthy") + "\n" + science,
                web + "\n" + science + "\n" + science, web + "\n" + science.Replace("science-runner","paper-mcp") })
            if (DockerServicesReady(roles, rows)) throw new Exception("Incomplete service group was reused");
        if (DockerProbe(new[]{"compose","-p","test","up","-d"}) ||
            DockerProbe(new[]{"build","-t","sciauto"}) || !DockerProbe(new[]{"info","--format","{{.OSType}}"}) ||
            !DockerProbe(new[]{"compose","-f","test","ps","--format","{{.State}}"}))
            throw new Exception("Only Docker probes should use a short deadline");
        if (Desktop.DockerProgram("") != null || Desktop.DockerProgram(@"..\Docker") != null)
            throw new Exception("Docker launch must never resolve a relative program path");
        if (Desktop.DockerProgram(AppDomain.CurrentDomain.BaseDirectory) != null)
            throw new Exception("Do not offer absent installations");
        if (Desktop.ReadWslVersion(AppDomain.CurrentDomain.BaseDirectory) != "")
            throw new Exception("An absent WSL package must not appear usable");
        if (Desktop.TrustedDockerProgram(System.Reflection.Assembly.GetExecutingAssembly().Location))
            throw new Exception("Reject an unrelated unsigned application");
        foreach (string id in new[]{"r","xelatex","docker","typst"}) {
            var text = ApplyingStatus(id);
            if (!text.Contains("复检") || text.Contains("已就绪")) throw new Exception("Incomplete installer status");
            if (id=="docker" && !text.Contains("客户端")) throw new Exception("Docker command is not the engine");
            if (id=="xelatex" && !text.Contains("解压")) throw new Exception("TinyTeX extraction stage missing");
        }
        Application.EnableVisualStyles();
        root = AppDomain.CurrentDomain.BaseDirectory;
        stateDir = Path.Combine(root, "test-state-" + Guid.NewGuid().ToString("N"));
        var actions = new List<string>();
        using (var menu = BuildStudioTrayMenu(actions.Add, () => actions.Add("folder"), () => actions.Add("log"),
                () => actions.Add("configure"), () => actions.Add("restart"), () => actions.Add("exit"), () => actions.Add("stop"))) {
            var top = menu.Items.OfType<ToolStripMenuItem>().ToArray();
            var header = menu.Items.OfType<TrayHeader>().Single();
            header.UpdateService(true, "Python", 56632);
            top[0].Select();
            MenuPreview(menu, "tray");
            header.UpdateService(false, "Python", 56632);
            MenuPreview(menu, "tray-offline");
            if (top.Length > 9 || top.Any(i => i.Text.Contains("/"))) throw new Exception("Flattened route list");
            var workspaces = top.Single(i => i.HasDropDownItems);
            MenuPreview(workspaces.DropDown, "workspaces");
            var entries = top.Where(i => !i.HasDropDownItems).Concat(workspaces.DropDownItems.OfType<ToolStripMenuItem>()).ToArray();
            if (entries.Any(i => i.Text.Contains("/") || !i.Enabled)) throw new Exception("Invalid menu entry");
            foreach (var item in entries) item.PerformClick();
            string[] expected = {"/", "/mission-control", "/images", "/hosts", "/agents", "/skills", "/lab",
                "/manuscript", "/settings", "folder", "log", "configure", "restart", "exit", "stop"};
            if (!actions.OrderBy(x => x).SequenceEqual(expected.OrderBy(x => x))) throw new Exception("Lost or duplicated action");
            Console.WriteLine("Tray {0}, workspaces {1}, {2} actions verified", menu.Size, workspaces.DropDown.Size, actions.Count);
            VerifyProjectShortcut(menu, workspaces, actions);
        }
        VerifyWizardLayout();
        VerifyPythonCommands();
        VerifyConfigurationCommit();
        VerifyDockerUpgrade();
        VerifyRendererSelection();
    }

    static void VerifySessionRotation() {
        string old = new string('a',43), fresh = new string('b',43);
        string response = "200 OK\r\nContent-Type: application/json; charset=utf-8";
        string body = "{\"instance\":\"" + SessionDigest(fresh) + "\"}";
        CheckWebProbe(response, true, body, true, port => {
            string path = "http://127.0.0.1:" + port + "/#";
            var current = new Uri(path + fresh);
            return RunningSession(current, () => { throw new Exception("unnecessary launcher read"); }) == current;
        });
        CheckWebProbe(response, true, body, true, port => {
            string path = "http://127.0.0.1:" + port + "/#";
            Uri result = RunningSession(new Uri(path + old), () => path + fresh);
            return result != null && result.Fragment == "#" + fresh;
        });
        foreach (string reply in new[]{"http://127.0.0.1:1/#" + fresh,"http://localhost/#" + fresh,"bad entry"}) {
            CheckWebProbe(response, false, body, true, port =>
                RunningSession(new Uri("http://127.0.0.1:" + port + "/#" + old), () => reply) != null);
        }
        CheckWebProbe(response, false, body, true, port => {
            var current = new Uri("http://127.0.0.1:" + port + "/#" + old);
            return RunningSession(current, () => current.AbsoluteUri) != null;
        });
        CheckWebProbe("302 Found\r\nLocation: /", false, "", true, port =>
            RunningSession(new Uri("http://127.0.0.1:" + port + "/#" + old), () => "") != null);
    }

    static void VerifyRendererSelection() {
        // Leftovers from older installations must not trigger an interpreter probe.
        root = Directory.CreateDirectory(Path.Combine(stateDir, "fixture")).FullName;
        File.WriteAllText(Path.Combine(stateDir, "index.html"), "custom");
        File.WriteAllText(Path.Combine(stateDir, "module-index.json"), "{}");
        string archive = Path.Combine(stateDir, "app.asar");
        File.WriteAllText(archive, "");
        File.WriteAllText(Path.Combine(root, "local_setup.py"), "");
        Environment.SetEnvironmentVariable("SCIAUTO_PYTHON", Application.ExecutablePath);
        Environment.SetEnvironmentVariable("SCIAUTO_UI_MODE", null);
        Environment.SetEnvironmentVariable("SCIAUTO_DIST_DIR", null);
        Environment.SetEnvironmentVariable("SCIAUTO_RENDERER_DIR", stateDir);
        Environment.SetEnvironmentVariable("CLAWSGO_ASAR", archive);
        if (ResolveStaticDist() != null)
            throw new Exception("Default startup selected the previous renderer");
        Environment.SetEnvironmentVariable("SCIAUTO_DIST_DIR", root);
        if (ResolveStaticDist() != null)
            throw new Exception("An incomplete static directory must use the built-in UI");
        Environment.SetEnvironmentVariable("SCIAUTO_DIST_DIR", stateDir);
        if (ResolveStaticDist() != stateDir)
            throw new Exception("Lost explicit static directory");
        Environment.SetEnvironmentVariable("SCIAUTO_UI_MODE", " OPEN ");
        if (ResolveStaticDist() != null)
            throw new Exception("Built-in mode ignored");
        if (File.Exists(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "python-probed")))
            throw new Exception("Resolving the desktop UI started Python");
        string composeFile = Path.Combine(stateDir, "compose.active.json");
        var profile = new Dictionary<string, object>();
        var standard = BuildLocalComposeObject(new List<string>(), "1.0.0", 56632);
        var explicitDist = BuildLocalComposeObject(new List<string>(), "1.0.0", 56632, stateDir);
        if (ComposeMatches(composeFile, standard, profile)) throw new Exception("Missing Compose accepted");
        File.WriteAllText(composeFile, "{\"services\":");
        try {
            ComposeMatches(composeFile, standard, profile);
            throw new Exception("Truncated Compose accepted");
        } catch (IOException) { }
        foreach (bool mounted in new[] { false, true }) {
            var compose = BuildLocalComposeObject(new List<string>(), "1.0.0", 56632, mounted ? stateDir : null);
            var web = JsonSection(JsonSection(compose, "services"), "sciauto-web");
            var env = JsonSection(web, "environment");
            foreach (bool referenced in new[] { true, false }) {
                if (referenced) env["SCIAUTO_DIST_DIR"] = "/opt/sciauto-dist";
                else env.Remove("SCIAUTO_DIST_DIR");
                WriteJson(composeFile, compose);
                if (ComposeMatches(composeFile, standard, profile) != (!mounted && !referenced) ||
                    ComposeMatches(composeFile, explicitDist, profile) != (mounted && referenced))
                    throw new Exception("Docker renderer mount and environment mismatch");
            }
        }
        Console.WriteLine("Built-in renderer, explicit overrides and stale Docker mounts verified.");
    }

    static void VerifyProjectShortcut(ContextMenuStrip menu, ToolStripMenuItem workspaces, List<string> actions) {
        Directory.CreateDirectory(stateDir);
        string profile = Path.Combine(stateDir, "setup-profile.json");
        // Exercise the native opening handler without showing a popup or probing a service.
        var opening = typeof(ToolStripDropDown).GetMethod("OnOpening",
            System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);
        try {
            foreach (bool docker in new[] { true, true, false }) {
                const string hostProjects = @"D:\Research\Projects";
                WriteJson(profile, new { mode = docker ? "local-docker" : "local-python", port = 56632, projectsDir = hostProjects });
                if (ResolveConfiguredProjectsDir() != (docker ? null : hostProjects))
                    throw new Exception("Incorrect host project directory");
                opening.Invoke(menu, new object[] { new System.ComponentModel.CancelEventArgs() });
                var top = menu.Items.OfType<ToolStripMenuItem>().Where(i => i.Available).ToArray();
                var nested = workspaces.DropDownItems.OfType<ToolStripMenuItem>().Where(i => i.Available).ToArray();
                if (top.Length != 9 || nested.Length != (docker ? 6 : 7) ||
                    top.Any(i => i.Text == "项目目录") == docker ||
                    nested.Any(i => Equals(i.Tag, "/mission-control")) == docker)
                    throw new Exception("Wrong project shortcut for " + (docker ? "Docker" : "Python"));
                actions.Clear();
                top.Single(i => i.Text == (docker ? "总控与自动化" : "项目目录")).PerformClick();
                if (actions.Single() != (docker ? "/mission-control" : "folder")) throw new Exception("Wrong project action");
                if (docker) {
                    menu.Items.OfType<TrayHeader>().Single().UpdateService(false, "Docker", 56632);
                    MenuPreview(menu, "tray-docker");
                }
            }
        } finally {
            File.Delete(profile);
            Directory.Delete(stateDir);
        }
    }

    static void VerifyPythonCommands() {
        string profile = Path.Combine(stateDir, "setup-profile.json");
        string stub = System.Reflection.Assembly.GetExecutingAssembly().Location;
        try {
            ConfigureLocalPython(stub, 56632, Path.Combine(stateDir, "fixture-projects"), null);
            foreach (var interpreter in new[] { stub, Path.Combine(stateDir, "missing-python.exe") }) {
                WriteJson(profile, new { mode = "local-python", venvPython = interpreter, port = 56632 });
                if (interpreter == stub && EnsureBackendReady().Fragment != "#fixture")
                    throw new Exception("Lost the Python startup URL");
                try {
                    StopConfiguredBackend();
                    throw new Exception("Reported a failed stop as successful");
                } catch (IOException ex) {
                    if (!ex.Message.Contains("停止") || (interpreter == stub && !ex.Message.Contains("无法确认进程身份"))) throw;
                }
            }
        } finally {
            File.Delete(profile);
            if (Directory.Exists(stateDir)) Directory.Delete(stateDir);
        }
    }

    static void VerifyDockerUpgrade() {
        string current = new string('a', 64);
        var profile = new Dictionary<string, object> { { "imagesBuilt", true }, { "applicationCommit", "old" } };
        var manifest = new Dictionary<string, object> {
            { "applicationCommit", "new" }, { "version", "1.0.0" },
            { "roles", CanonicalRoles.ToDictionary(role => role, role => (object)
                new Dictionary<string, object> { { "inputSHA256", current } }) }
        };
        var pending = DockerBuildPlan(profile, manifest, CanonicalRoles, tag =>
            tag.Contains("science") ? "" : tag.Contains("workbench") ? "new|" + new string('b', 64) : "old|" + current);
        if (!pending.SequenceEqual(new[] { "workbench", "science" }))
            throw new Exception("Docker role identity or missing-image check failed");
        manifest.Remove("roles");
        if (!DockerBuildPlan(profile, manifest, CanonicalRoles, tag => "new|").SequenceEqual(CanonicalRoles))
            throw new Exception("Docker legacy drift was ignored");
        profile["applicationCommit"] = "new";
        profile["version"] = "1.1.0";
        if (!ProfileNeedsDockerRebuild(profile, manifest))
            throw new Exception("Cached downgrade ignored");
        foreach (string failure in new[] { "second", "save" }) {
            var staged = new Dictionary<string, string> { { "first", "new1" }, { "second", "new2" } };
            var tags = new Dictionary<string, string> {
                { "first", "before1" }, { "second", "before2" }, { "new1", "after1" }, { "new2", "after2" }
            };
            try {
                CommitDockerTags(staged, cmd => {
                    string target = cmd.Last();
                    if (cmd[1] == "inspect") return tags[target];
                    if (cmd[1] == "rm") { foreach (string name in cmd.Skip(2)) tags.Remove(name); return ""; }
                    if (target == failure) throw new IOException("injected");
                    tags[target] = tags.ContainsKey(cmd[2]) ? tags[cmd[2]] : cmd[2];
                    return "";
                }, () => { if (failure == "save") throw new IOException("injected"); });
                throw new Exception("Docker update error was lost");
            } catch (IOException) { }
            if (tags["first"] != "before1" || tags["second"] != "before2")
                throw new Exception("Docker image rollback failed");
        }
    }

    static void VerifyConfigurationCommit() {
        Directory.CreateDirectory(stateDir);
        string profile = Path.Combine(stateDir, "setup-profile.json");
        string compose = Path.Combine(stateDir, "compose.active.json");
        try {
            foreach (var mode in new[] { "local-python", "local-docker" }) {
                string other = mode == "local-python" ? "local-docker" : "local-python";
                WriteJson(profile, new { mode, port = 56632 });
                GuardRunningConfiguration(mode, 56632, p => false);
                GuardRunningConfiguration(other, 56632, p => false);
                if (mode == "local-docker") GuardRunningConfiguration(mode, 56632, p => true);
                else {
                    try {
                        GuardRunningConfiguration(mode, 56632, p => true);
                        throw new Exception("Reconfigured a running Python backend in place");
                    } catch (ActiveServiceException ex) {
                        if (!ex.Message.Contains("停止服务并退出") || !ex.Message.Contains("配置 SCIAuto 环境")) throw;
                    }
                }
                foreach (var port in new[] { 56632, 56633 }) {
                    try {
                        GuardRunningConfiguration(port == 56632 ? other : mode, port, p => true);
                        throw new Exception("Overwrote an active mode or port");
                    } catch (ActiveServiceException ex) {
                        if (!ex.Message.Contains("配置 SCIAuto 环境")) throw;
                    }
                }
            }
            string original = File.ReadAllText(profile);
            foreach (var old in new[] { false, true }) {
                if (old) File.WriteAllText(compose, "previous");
                using (File.Open(profile, FileMode.Open, FileAccess.Read, FileShare.Read)) {
                    try {
                        CommitDockerConfiguration(compose, new { newer = true }, new { mode = "local-docker" });
                        throw new Exception("Replaced a locked profile");
                    } catch (IOException) { }
                }
                if (File.ReadAllText(profile) != original || File.Exists(compose) != old ||
                    (old && File.ReadAllText(compose) != "previous")) throw new Exception("Failed to restore configuration");
            }
            CommitDockerConfiguration(compose, new { revision = 3 }, new { revision = 3 });
            if (!Equals(ReadJson(profile)["revision"], 3) || !Equals(ReadJson(compose)["revision"], 3))
                throw new Exception("Partial Docker update");
            Console.WriteLine("Active Python, mode and port protected. Docker refresh and profile rollback verified.");
        } finally {
            File.Delete(profile);
            File.Delete(compose);
            Directory.Delete(stateDir);
        }
    }

    static void VerifyWizardLayout() {
        const string projects = @"D:\Research\Projects";
        Directory.CreateDirectory(stateDir);
        string profile = Path.Combine(stateDir, "setup-profile.json");
        try {
            WriteJson(profile, new { mode = "local-python", port = 56632, projectsDir = projects,
                basePython = @"C:\Python312\python.exe", roles = new [] {"workbench", "paper"} });
            var targets = new Dictionary<string, string> {
                { "python", "pythonPath" }, { "r", "dockerScience" }, { "docker", "modeDocker" },
                { "tex_typst", "dockerTypesetter" }, { "container_sidecars", "dockerPaper" }
            };
            string original = File.ReadAllText(profile);
            foreach (var pair in targets) {
                using (var form = CreateStudioWizardForm(null, pair.Key)) {
                    form.ShowInTaskbar = false;
                    form.Opacity = 0;
                    form.Show();
                    Application.DoEvents();
                    Func<string, Control> find = name => form.Controls.Find(name, true).Single();
                    var target = find(pair.Value);
                    if (!target.Visible || form.ActiveControl != target ||
                        ((RadioButton)find("modeDocker")).Checked != (pair.Key != "python"))
                        throw new Exception("Wrong configuration target for " + pair.Key);
                    if (((CheckBox)find("dockerScience")).Checked || ((CheckBox)find("dockerTypesetter")).Checked ||
                        !((CheckBox)find("dockerPaper")).Checked || find("projectPath").Text != projects ||
                        ((NumericUpDown)find("servicePort")).Value != 56632) throw new Exception("Changed settings on entry");
                    if (pair.Key != "python" && !find("setupIntro").Text.Contains("停止服务后可切换")) throw new Exception("Missing mode notice");
                    if (pair.Key == "r") CaptureWizard(form, "science");
                    if (pair.Key == "tex_typst") CaptureWizard(form, "typesetter");
                    ((Button)find("setupCancel")).PerformClick();
                    if (form.Visible || File.ReadAllText(profile) != original) throw new Exception("Cancel changed the profile");
                    Console.WriteLine("Environment card {0} -> {1}, cancel and profile verified", pair.Key, target.Name);
                }
            }
            using (var form = CreateStudioWizardForm(null)) {
                // A preview with no callback renders without scanning interpreters or saving settings.
                form.ShowInTaskbar = false;
                form.Opacity = 0;
                form.Show();
                Func<string, Control> find = name => form.Controls.Find(name, true).Single();
                var docker = (RadioButton)find("modeDocker");
                var port = (NumericUpDown)find("servicePort");
                foreach (bool useDocker in new[] {false, true, false}) {
                    ((RadioButton)find(useDocker ? "modeDocker" : "modePython")).Checked = true;
                    form.PerformLayout();
                    if (docker.Checked != useDocker || find("pythonSettings").Enabled == useDocker ||
                        find("dockerSettings").Enabled != useDocker) throw new Exception("Mode selection drift");
                    var diagnostic = find("setupLoopback");
                    if (!diagnostic.Visible || !diagnostic.Enabled || !diagnostic.Text.Contains("连接诊断") ||
                        !find("setupActions").ClientRectangle.Contains(diagnostic.Bounds) ||
                        diagnostic.Parent.Controls.Cast<Control>().Any(c => c != diagnostic && c.Visible &&
                            c.Bounds.IntersectsWith(diagnostic.Bounds))) throw new Exception("Unreachable connection diagnostics");
                    if (find("projectPath").Text != projects || port.Value != 56632 ||
                        find("pythonPath").Text != @"C:\Python312\python.exe") throw new Exception("Lost settings");
                    if (find("projectPath").Visible == useDocker || find("projectBrowse").Visible == useDocker)
                        throw new Exception("Host folder selection offered in the wrong mode");
                    if (find("dockerStorage").Visible != useDocker || !find("dockerStorage").Text.Contains("/data/projects"))
                        throw new Exception("Docker storage location missing");
                    if (find("projectSettings").Top <= find(useDocker ? "dockerSettings" : "pythonSettings").Bottom ||
                        find("setupBody").Bottom > find("setupActions").Top ||
                        !find("setupActions").ClientRectangle.Contains(find("setupApply").Bounds) ||
                        find("setupCancel").Bounds.IntersectsWith(find("setupApply").Bounds)) throw new Exception("Overlapping fields");
                    CaptureWizard(form, useDocker ? "docker" : "python");
                    if (useDocker) {
                        ((Button)find("setupDetails")).PerformClick();
                        if (!find("setupLog").Visible || find("setupBody").Bottom > find("setupActions").Top)
                            throw new Exception("Log obscures setup actions");
                        ((Button)find("setupDetails")).PerformClick();
                        ((CheckBox)find("buildNow")).Checked = false;
                        if (find("setupApply").Text != "保存设置") throw new Exception("Incorrect deferred action");
                    } else if (find("setupApply").Text != "保存并配置") throw new Exception("Incorrect Python action");
                    Console.WriteLine("Wizard Docker={0}, {1}, paths and port preserved", useDocker, form.ClientSize);
                }
            }
        } finally {
            if (File.Exists(profile)) File.Delete(profile);
            Directory.Delete(stateDir);
        }
    }

    static void CaptureWizard(Form form, string name) {
        using (var picture = new Bitmap(form.Width, form.Height)) {
            form.DrawToBitmap(picture, new Rectangle(Point.Empty, form.Size));
            Point origin = form.PointToScreen(Point.Empty);
            origin.Offset(-form.Left, -form.Top);
            using (var client = picture.Clone(new Rectangle(origin, form.ClientSize), picture.PixelFormat))
                client.Save(Path.Combine(root, name + ".png"), System.Drawing.Imaging.ImageFormat.Png);
        }
    }
}
