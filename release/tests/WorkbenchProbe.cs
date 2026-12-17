// Offline WebView2 smoke test. No product profile, launcher, or web server is used.
using System;
using System.IO;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

class WorkbenchProbe {
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 32000000 };

    [STAThread]
    static int Main(string[] args) {
        Console.OutputEncoding = new System.Text.UTF8Encoding(false);
        int result = 1;
        using (var form = new Form { ShowInTaskbar=false, FormBorderStyle=FormBorderStyle.None,
                StartPosition=FormStartPosition.Manual, Left=-15000, Top=-15000 })
        using (var view = new WebView2 { Dock=DockStyle.Fill }) {
            form.Controls.Add(view);
            form.Shown += async delegate {
                try {
                    var profile=Path.GetFullPath("state-py/webview2-selftest-1");
                    var env = await CoreWebView2Environment.CreateAsync(null, profile);
                    var stopped = new TaskCompletionSource<bool>();
                    env.BrowserProcessExited += (s,e) => stopped.TrySetResult(true);
                    await view.EnsureCoreWebView2Async(env);
                    var core=view.CoreWebView2;
                    core.SetVirtualHostNameToFolderMapping("sciauto.test",args[0],CoreWebView2HostResourceAccessKind.DenyCors);
                    Exception failure = null;
                    try {
                        foreach (var size in Json.Deserialize<double[][]>(args[2])) {
                            await Capture(core, args[1], (int)size[0], (int)size[1], size[2]);
                        }
                        await Interact(core);
                    } catch (Exception ex) { failure = ex; }
                    view.Dispose();
                    await Task.WhenAny(stopped.Task, Task.Delay(15000));
                    if (failure != null) throw failure;
                    result = 0;
                } catch (Exception ex) {
                    Console.Error.WriteLine(ex);
                } finally { form.Close(); }
            };
            Application.Run(form);
        }
        return result;
    }

    class Screenshot { public string data {get;set;} }

    static async Task Capture(CoreWebView2 core, string output, int width, int height, double scale) {
        await core.CallDevToolsProtocolMethodAsync("Emulation.setDeviceMetricsOverride",
            Json.Serialize(new {width, height, deviceScaleFactor=scale, mobile=false}));
        var url="https://sciauto.test/index.html?width="+width;
        core.Navigate(url);
        var deadline = DateTime.UtcNow.AddSeconds(12);
        while (true) {
            await Task.Delay(50);
            // A workspace switch uses history.pushState. Check the original document, not the active tab.
            var status = await core.ExecuteScriptAsync("performance.getEntriesByType('navigation')[0]?.name==="+Json.Serialize(url)+
                " && (window.failure || window.result || false)");
            if (status.StartsWith("[")) {
                Console.WriteLine(status);
                break;
            }
            if (status.StartsWith("\"")) throw new InvalidOperationException(status);
            if (DateTime.UtcNow>deadline)
                throw new TimeoutException(await core.ExecuteScriptAsync("document.body.innerText.slice(0,400)"));
        }
        var shot=await core.CallDevToolsProtocolMethodAsync("Page.captureScreenshot",
            "{\"format\":\"png\",\"captureBeyondViewport\":true}");
        File.WriteAllBytes(Path.Combine(output,width+".png"),Convert.FromBase64String(Json.Deserialize<Screenshot>(shot).data));
    }

    static async Task Interact(CoreWebView2 core) {
        await core.ExecuteScriptAsync("window.runInteractions();void 0");
        var deadline = DateTime.UtcNow.AddSeconds(20);
        while (DateTime.UtcNow<deadline) {
            await Task.Delay(80);
            var state=await core.ExecuteScriptAsync("window.failure || window.checked || false");
            if (state=="true") return;
            if (state!="false") throw new InvalidOperationException(state);
        }
        throw new TimeoutException("Workbench interaction incomplete");
    }
}
