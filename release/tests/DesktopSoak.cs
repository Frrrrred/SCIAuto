// Test-only entry point compiled beside the production window. No release switches or remote debugging.
using System;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

internal static class DesktopSoak {
    [STAThread] static int Main() { return Desktop.RunSoak(); }
}

internal static partial class Desktop {
    // Native test output only. Match the Windows counters by process creation time as well as PID.
    static void ReportProcessRoles(CoreWebView2Environment env) {
        foreach (var info in env.GetProcessInfos()) {
            try {
                using (var process = System.Diagnostics.Process.GetProcessById(info.ProcessId)) {
                    Console.WriteLine("process {0} {1} {2}", info.ProcessId,
                                      process.StartTime.ToFileTimeUtc(), info.Kind);
                }
            } catch (ArgumentException) { /* Exited between enumeration and lookup. */ }
            catch (InvalidOperationException) { /* No longer running. */ }
            catch (System.ComponentModel.Win32Exception) { /* Unavailable counters stay unclassified. */ }
        }
    }

    // Only the loopback test executable has access to these fixed, local measurements.
    static async Task MeasurePage(CoreWebView2 core) {
        string before = await core.CallDevToolsProtocolMethodAsync("Runtime.getHeapUsage", "{}");
        await core.CallDevToolsProtocolMethodAsync("HeapProfiler.collectGarbage", "{}");
        string after = await core.CallDevToolsProtocolMethodAsync("Runtime.getHeapUsage", "{}");
        string dom = await core.CallDevToolsProtocolMethodAsync("Memory.getDOMCounters", "{}");
        await core.ExecuteScriptAsync("window.__desktopCheck.reading=[" + before + "," + after + "," + dom + "];" +
                                      "window.__desktopCheck.probe=false;");
    }

    internal static int RunSoak() {
        root = AppDomain.CurrentDomain.BaseDirectory;
        stateDir = Path.Combine(root, "test-state");
        RegisterWebView2SearchPath();
        Application.EnableVisualStyles();
        var target = new Uri(Console.ReadLine());
        if (target.Host != "127.0.0.1" || target.Scheme != "http" || target.Fragment.Length < 2) return 2;
        string origin = target.GetLeftPart(UriPartial.Authority) + "/";
        int result = 1;
        using (var icon = LoadAppIcon())
        using (var win = new StudioDesktopWindow(icon, true, true)) {
            win.Shown += async (sender, args) => {
                try {
                    await win.EnsureWebViewReadyAsync();
                    var core = win.WebViewControl.CoreWebView2;
                    var env = core.Environment;
                    env.ProcessInfosChanged += (s, e) => ReportProcessRoles(env);
                    ReportProcessRoles(env);
                    core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
                    core.WebResourceRequested += (s, e) => {
                        if (!e.Request.Uri.StartsWith(origin, StringComparison.Ordinal))
                            e.Response = core.Environment.CreateWebResourceResponse(null, 403, "Blocked in test", "");
                    };
                    core.ProcessFailed += (s, e) => { Console.Error.WriteLine("WebView process failed"); win.Close(); };
                    await core.AddScriptToExecuteOnDocumentCreatedAsync(File.ReadAllText(Path.Combine(root, "cycle.js")));
                    core.Navigate(target.AbsoluteUri);
                    while (!win.IsDisposed) {
                        await Task.Delay(500);
                        string status = await core.ExecuteScriptAsync("window.__desktopCheck");
                        if (status == null || status == "null") continue;
                        if (status.Contains("\"probe\":true")) {
                            await MeasurePage(core);
                            continue;
                        }
                        bool done = status.Contains("\"done\":true");
                        if (!done && !status.Contains("\"failed\":true")) continue;
                        // The harness retains stdout until exit. Only the final snapshot is needed.
                        Console.WriteLine(status);
                        if (done) result = 0;
                        break;
                    }
                } catch (Exception error) {
                    Console.Error.WriteLine(error.GetType().Name);
                } finally {
                    if (!win.IsDisposed) win.Close();
                }
            };
            Application.Run(win);
        }
        return result;
    }
}
