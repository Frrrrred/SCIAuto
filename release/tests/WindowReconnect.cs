// Run only with the isolated loopback fixture in test_windows_reconnect.py.
using System;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class ReconnectTest {
    [STAThread] static int Main(string[] args) {
        return Desktop.TestWindowReconnect(new Uri(args[0]));
    }
}

internal static partial class Desktop {
    internal static int TestWindowReconnect(Uri origin) {
        var budget = new CrashBudget();
        if (!budget.TryStart(0) || budget.TryStart(7999) || !budget.TryStart(8000))
            throw new Exception("Unexpected initial crash retry interval");
        budget.Healthy(9000);
        if (budget.TryStart(23999) || !budget.TryStart(24000) || budget.TryStart(80000))
            throw new Exception("Crash loop not bounded");
        budget.Healthy(81000);
        budget.Healthy(141000);
        if (!budget.TryStart(141001)) throw new Exception("Healthy service never rearmed");
        root = AppDomain.CurrentDomain.BaseDirectory;
        stateDir = Directory.CreateDirectory(Path.Combine(root, "state-py")).FullName;
        int result = 1;
        using (var win = new StudioDesktopWindow(null, true, true)) {
            win.Shown += async (s,e) => {
                try {
                    await win.EnsureWebViewReadyAsync();
                    var core = win.WebViewControl.CoreWebView2;
                    var loaded = new TaskCompletionSource<bool>();
                    core.NavigationCompleted += (sender,nav) => loaded.TrySetResult(nav.IsSuccess);
                    Action<char> rotate = key => File.WriteAllText(Path.Combine(stateDir,"browser-url"), origin + "#" + new string(key,43));
                    string identity = "";
                    win.SessionChanged = (oldUrl,newUrl) => identity = newUrl.Fragment;
                    win.ShowAndNavigate(new Uri(origin + "#" + new string('a',43)), "/hosts?draft=1", false);
                    if (!await loaded.Task || await core.ExecuteScriptAsync("Boolean(window.readHosts)") != "true")
                        throw new Exception("Missing workbench RPC");
                    await core.ExecuteScriptAsync("document.querySelector('input').value='unsaved'");
                    File.WriteAllText(Path.Combine(stateDir,"crash-once"), "fixture");
                    for (int i=0; i<120 && identity != "#" + new string('b',43); ++i) await Task.Delay(100);
                    if (identity != "#" + new string('b',43)) throw new Exception("No automatic session change");
                    rotate('c');
                    await core.ExecuteScriptAsync("window.readHosts().then(x=>window.outcome=x.ok)");
                    for (int i=0; i<80 && await core.ExecuteScriptAsync("window.outcome") != "true"; ++i) await Task.Delay(50);
                    if (identity != "#" + new string('c',43) || await core.ExecuteScriptAsync(
                        "window.outcome && location.pathname==='/hosts' && location.search==='?draft=1' && !location.hash && document.querySelector('input').value==='unsaved'") != "true")
                        throw new Exception("Session renewal lost the route, form or read result");
                    StopConfiguredBackend();
                    if (await win.RefreshSessionAsync() != null || File.Exists(Path.Combine(stateDir,"local-server.json")))
                        throw new Exception("A stopped service was resurrected");
                    Console.WriteLine("PASS heartbeat, crash recovery, 403 recovery, unchanged draft and deep link, intentional stop");
                    result = 0;
                } catch (Exception ex) { Console.Error.WriteLine(ex); }
                finally { win.Close(); }
            };
            Application.Run(win);
        }
        return result;
    }
}
