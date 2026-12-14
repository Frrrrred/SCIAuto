using System;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Windows.Forms;

internal static class OfferTest {
    [STAThread] static int Main() {
        try {
            Desktop.TestPythonOffer();
            Desktop.TestOptionalTools();
            Desktop.TestRendererRecovery();
            Console.WriteLine("PASS");
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine(ex);
            return 1;
        }
    }
}

internal static partial class Desktop {
    internal static void TestOptionalTools() {
        var flags = System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static;
        var method = typeof(StudioDesktopWindow).GetMethod("BuildDesktopBridgeInitScript", flags);
        var script = (string)method.Invoke(null, new object[]{false});
        if (!script.Contains("installDependency")) throw new Exception("No native install action");
        if (WaitTime(TimeSpan.FromSeconds(3723)) != "已用时间  62:03")
            throw new Exception("Installer elapsed minutes wrapped at one hour");
        if (Packages.Count != 4 || ShowProvisionDialog("../r", null) != SetupResult.Unavailable)
            throw new Exception("Unexpected package selection");
        foreach (var pin in Packages.Values) {
            if (pin.Source.Scheme != "https" || pin.Digest.Length != 64 || pin.Bytes < 1 ||
                pin.Name != Path.GetFileName(pin.Name)) throw new Exception("Invalid package manifest");
        }
        var small = new Package("test", "", "https://example.invalid/file.exe", 3,
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        VerifyPackage(small, new MemoryStream(new byte[] {97,98,99}));
        foreach (string damaged in new[] { "ab", "abd", "abcd" }) {
            try { VerifyPackage(small, new MemoryStream(System.Text.Encoding.ASCII.GetBytes(damaged))); }
            catch (InvalidDataException) { continue; }
            throw new Exception("Accepted corrupt package");
        }
        using (var timer = new Timer { Interval = 50 }) {
            timer.Tick += (s,e) => {
                var window = Form.ActiveForm ?? Application.OpenForms.Cast<Form>().Last();
                var button = window.Controls.OfType<Button>().Single(b => b.Text == "取消");
                timer.Stop();
                button.PerformClick();
            };
            timer.Start();
            if (ShowProvisionDialog("r", null) != SetupResult.Cancelled) throw new Exception("Did not cancel");
        }
    }

    static void ApplyWizard(Button apply) {
        // DoEvents can detach the test's STA context between clicks.
        System.Threading.SynchronizationContext.SetSynchronizationContext(new WindowsFormsSynchronizationContext());
        apply.PerformClick();
    }

    static void PumpUntil(Func<bool> done) {
        var timeout = DateTime.UtcNow.AddSeconds(8);
        while (!done() && DateTime.UtcNow < timeout) {
            Application.DoEvents();
            System.Threading.Thread.Sleep(10);
        }
        if (!done()) throw new Exception("Wizard did not return control");
    }

    static void CheckInterruptedSetup(Func<string, Control> find, Button apply) {
        var proxy = new TcpListener(IPAddress.Loopback, 0);
        var previous = WebRequest.DefaultWebProxy;
        proxy.Start();
        try {
            // Only a local CONNECT request, no upstream TLS or network access.
            WebRequest.DefaultWebProxy = new WebProxy(new Uri("http://" + proxy.LocalEndpoint));
            ApplyWizard(apply);
            PumpUntil(proxy.Pending);
            using (var socket = proxy.AcceptTcpClient()) {
                var cancel = (Button)find("setupCancel");
                if (!cancel.Visible || !cancel.Enabled || cancel.Text != "取消下载")
                    throw new Exception("Cannot cancel stalled download");
                if (cancel.Bounds.IntersectsWith(find("setupElapsed").Bounds) ||
                        cancel.Bounds.IntersectsWith(find("setupStatus").Bounds))
                    throw new Exception("Download action covered by progress labels");
                cancel.PerformClick();
                PumpUntil(() => apply.Enabled);
                if (apply.Text != "下载并配置" || !find("setupStatus").Text.Contains("已取消"))
                    throw new Exception("Cancellation did not restore the download offer");
            }
            ApplyWizard(apply);
            PumpUntil(proxy.Pending);
            proxy.Stop();
            PumpUntil(() => apply.Enabled);
            if (!apply.Text.Contains("重试") || !find("setupLog").Text.Contains("python.org"))
                throw new Exception("Network failure has no recovery: " + apply.Text + " " + find("setupLog").Text);
            if (Directory.GetFileSystemEntries(Path.Combine(stateDir, "runtimes")).Length != 0)
                throw new Exception("Published incomplete runtime");
        } finally {
            proxy.Stop();
            WebRequest.DefaultWebProxy = previous;
        }
    }

    internal static void TestRendererRecovery() {
        string saved = Environment.GetEnvironmentVariable("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER");
        string empty = Directory.CreateDirectory(Path.Combine(root, "no-edge-runtime")).FullName;
        Environment.SetEnvironmentVariable("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", empty);
        try {
            using (var window = new StudioDesktopWindow(null, false, true) { Opacity = 0, ShowInTaskbar = false }) {
                int retries = 0;
                var endpoint = new Uri("http://127.0.0.1:10101/#test-only");
                Action navigate = () => window.ShowAndNavigate(endpoint, "/settings/environment", false);
                window.ShowConnecting("正在启动", () => { retries++; navigate(); });
                navigate();
                Application.DoEvents();
                var actions = window.Controls.OfType<Panel>().SelectMany(panel => panel.Controls.OfType<FlowLayoutPanel>())
                    .SelectMany(row => row.Controls.OfType<Button>()).Where(b => b.Visible).ToArray();
                if (!actions.Any(b => b.Text.Contains("浏览器"))) throw new Exception("Backend ready, browser fallback still hidden");
                if (!actions.Any(b => b.Text.Contains("WebView2"))) throw new Exception("Missing runtime has no repair action");
                // Segoe UI Variable Text rendered the Chinese recovery actions as boxes in a clean Windows Sandbox.
                using (var chinese = new System.Drawing.Font("Microsoft YaHei UI", 10)) {
                    if (chinese.Name == "Microsoft YaHei UI" && actions.Any(b => b.Font.Name != chinese.Name))
                        throw new Exception("Recovery actions do not use the available wizard font");
                }
                var retry = actions.Single(b => b.Text.Contains("重试"));
                var log = new FileInfo(Path.Combine(stateDir, "desktop-startup.log"));
                long beforeRetry = log.Length;
                retry.PerformClick();
                log.Refresh();
                if (retries != 1 || log.Length <= beforeRetry) throw new Exception("Retry reused failed renderer");
                window.ShowStartupError("service failed", null);
                if (actions.Any(b => b.Visible && b.Text.Contains("WebView2"))) throw new Exception("Offered renderer for backend error");
            }
        } finally { Environment.SetEnvironmentVariable("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", saved); }
    }

    internal static void TestPythonOffer() {
        root = AppDomain.CurrentDomain.BaseDirectory;
        stateDir = Path.Combine(root, "empty");
        foreach (bool offline in new [] { false, true }) {
            if (offline) File.WriteAllText(Path.Combine(root, "python-3.13.17-amd64.zip"), "changed");
            using (var form = CreateStudioWizardForm(null, "python")) {
                form.ShowInTaskbar = false;
                form.Opacity = 0;
                form.Show();
                Application.DoEvents();
                Func<string, Control> find = key => form.Controls.Find(key, true).Single();
                var py = find("pythonPath");
                var apply = (Button)find("setupApply");
                if (find("setupElapsed").Visible) throw new Exception("Timer before setup");
                if (find("setupBody").ClientSize.Height < find("projectSettings").Bottom &&
                        find("setupBody").ClientSize.Height >= form.Font.Height * 24)
                    throw new Exception("Project and port settings clipped");
                var choice = offline ? "一键配置" : "下载并配置";
                if (apply.Text != choice || !find("pythonHint").Text.Contains(offline ? "离线" : "python.org"))
                    throw new Exception("Missing Python has no direct action");
                py.Text = @"C:\Custom\python.exe";
                if (apply.Text != "保存并配置") throw new Exception("Manual selection ignored");
                py.Text = "";
                if (apply.Text != choice) throw new Exception("Missing offer after clearing selection");
                ((RadioButton)find("modeDocker")).Checked = true;
                ((RadioButton)find("modePython")).Checked = true;
                if (apply.Text != choice) throw new Exception("Lost Python action after switching modes");
                if (!offline) CheckInterruptedSetup(find, apply);
                py.Text = Path.Combine(root, "runtime.zip");
                if (apply.Text != "校验并配置" || !find("pythonHint").Text.Contains("3.13.17"))
                    throw new Exception("No recovery from a local Python ZIP");
                if (offline) py.Text = "";
                else File.WriteAllText(py.Text, "changed");
                ApplyWizard(apply);
                if (!find("setupElapsed").Visible || !find("setupLog").Visible || find("pythonSettings").Visible)
                    throw new Exception("Busy status is hidden");
                PumpUntil(() => apply.Enabled);
                if (!apply.Visible || find("setupElapsed").Visible ||
                    !find("setupLog").Text.Contains("校验失败") || !find("pythonSettings").Visible)
                    throw new Exception("Corrupt bundle blocked retry");
            }
        }
        bool refused = false;
        try { ManagedPython.Prepare(root, stateDir, s => {}); }
        catch (InvalidDataException) { refused = true; }
        if (!refused || File.Exists(ManagedPython.Executable(stateDir))) throw new Exception("Accepted invalid runtime");
        string partial = ManagedPython.Executable(stateDir);
        Directory.CreateDirectory(Path.GetDirectoryName(partial));
        File.WriteAllText(partial, "incomplete");
        string replacement = ManagedPython.Executable(stateDir);
        if (partial == replacement || File.Exists(replacement) || File.ReadAllText(partial) != "incomplete")
            throw new Exception("Incomplete runtime prevents safe repair");
    }
}
