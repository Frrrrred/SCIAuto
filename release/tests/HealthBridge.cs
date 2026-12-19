using System;
using System.Reflection;
using System.Linq;
using System.Windows.Forms;
using System.Threading.Tasks;
using System.IO;

[assembly: AssemblyVersion("2.10.5.0")]
[assembly: AssemblyConfiguration("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")]

internal static class HealthBridgeTest {
    [STAThread]
    public static int Main(string[] args) {
        foreach (var mode in new[]{"local-python","local-docker","external","",null}) {
            foreach (var error in new[]{"limited","offline","invalid"})
                if (OfficialUpdate.CheckAction(error, mode)!=error) throw new Exception("Update error lost");
            if (OfficialUpdate.CheckAction(DesktopRevision.Tag,mode)!="current" ||
                OfficialUpdate.CheckAction("v1.0.0-r1",mode)!="current" ||
                OfficialUpdate.CheckAction("v1.0.0-r999999",mode)!=
                    (mode=="local-python" || mode=="local-docker" ? "available" : "manual"))
                throw new Exception("Unexpected native update route");
        }
        if (args.Length == 1 && args[0] == "--live") return Desktop.LiveHealth(new Uri(Console.ReadLine()));
        typeof(Desktop).GetField("stateDir", BindingFlags.Static | BindingFlags.NonPublic)
            .SetValue(null, Environment.CurrentDirectory);
        int calls = 0;
        using (var menu = Desktop.BuildStudioTrayMenu(_ => {}, null, null, null, null, null, null,
                () => calls++)) {
            var header = menu.Items.OfType<ToolStripLabel>().Single();
            if (!header.ToolTipText.Contains("健康诊断")) throw new Exception("Missing health entry");
            header.PerformClick();
            if (calls != 1) throw new Exception("Health click was lost or repeated");
        }
        var host = typeof(Desktop).GetNestedType("StudioDesktopWindow", BindingFlags.NonPublic);
        var script = host.GetMethod("BuildDesktopBridgeInitScript", BindingFlags.NonPublic | BindingFlags.Static);
        Console.Write((string)script.Invoke(null, new object[] { false }));
        return 0;
    }
}

internal static partial class Desktop {
    static async Task AwaitCondition(StudioDesktopWindow win, string test, string label) {
        var core = win.WebViewControl.CoreWebView2;
        for (int i=0; i<240; ++i) {
            if (await core.ExecuteScriptAsync(test) == "true") return;
            await Task.Delay(50);
        }
        throw new Exception("Condition failed: " + label);
    }

    internal static int LiveHealth(Uri local) {
        if (local.Host != "127.0.0.1" || local.Scheme != "http") return 2;
        root = AppDomain.CurrentDomain.BaseDirectory;
        stateDir = Directory.CreateDirectory(Path.Combine(root, "state-py")).FullName;
        int result = 1;
        using (var win = new StudioDesktopWindow(null, true, false)) {
            win.Shown += async (s, e) => {
                try {
                    await win.EnsureWebViewReadyAsync();
                    win.ShowAndNavigate(local, "/", false);
                    await AwaitCondition(win, "!!document.querySelector('[data-sidebar-mission-control]')", "shell");
                    var core = win.WebViewControl.CoreWebView2;
                    await core.ExecuteScriptAsync("window.fixtureDraft = 'kept'");
                    win.Hide();
                    if (!await win.ShowHealthAsync() || !win.Visible) throw new Exception("No desktop acknowledgement");
                    await AwaitCondition(win, @"document.querySelectorAll('[data-health-layer][data-health-status=ok]').length === 8
                      && document.querySelector('[data-health-component=frontend]')?.dataset.healthStatus === 'ok'
                      && document.querySelector('[data-health-component=desktop]')?.textContent.includes('2.10.5')
                      && document.querySelector('[data-health-report]')?.dataset.healthReport === 'warning'
                      && window.fixtureDraft === 'kept'", "eight layers and mismatched desktop");
                    Console.WriteLine("PASS live health, original window and eight layers");
                    result = 0;
                } catch (Exception ex) {
                    Console.Error.WriteLine(ex.GetType().Name + " " + ex.Message);
                } finally {
                    win.AllowPermanentClose = true;
                    win.Close();
                }
            };
            Application.Run(win);
        }
        return result;
    }
}
