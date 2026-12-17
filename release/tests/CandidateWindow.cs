// Test-only host for a packaged SCIAuto window. Build using webview_probe.compile_probe.
// The one-use loopback URL is consumed on stdin. Never pass it on the command line.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class CandidateWindow {
    const BindingFlags Instance = BindingFlags.NonPublic | BindingFlags.Instance;
    const BindingFlags Static = BindingFlags.NonPublic | BindingFlags.Static;
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 32768 };
    static readonly Regex Address = new Regex(@"\Ahttp://127\.0\.0\.1:[0-9]{1,5}/#[\w-]{43}\z",
                                              RegexOptions.ECMAScript);
    static readonly Regex Label = new Regex(@"\A[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\z");
    readonly Stopwatch timer = Stopwatch.StartNew();
    readonly TaskCompletionSource<bool> stopped = new TaskCompletionSource<bool>();
    readonly Uri address;
    readonly string script, output;
    readonly Form form;
    readonly Type host;
    string phase = "initialization";
    string error;
    object result;

    sealed class Status {
        public string capture { get;set; }
        public string captured { get;set; }
        public string error { get;set; }
        public bool done { get;set; }
        public object result { get;set; }
    }

    static string EmptyDirectory(string path) {
        var dir = Directory.CreateDirectory(path);
        if ((dir.Attributes & FileAttributes.ReparsePoint) != 0 || dir.EnumerateFileSystemInfos().Any())
            throw new ArgumentException();
        return dir.FullName;
    }

    static Uri ReadAddress() {
        var line = Console.ReadLine() ?? "";
        Uri local;
        if (!Address.IsMatch(line) || !Uri.TryCreate(line, UriKind.Absolute, out local) || local.Port < 1)
            throw new ArgumentException();
        return local;
    }

    CandidateWindow(string[] args) {
        if (args.Length != 4 || args.Any(p => !Regex.IsMatch(p, @"\A[A-Za-z]:[\\/]")))
            throw new ArgumentException();
        if (!String.Equals(Path.GetFileName(args[0]), "SCIAuto.exe", StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException();
        address = ReadAddress();
        string state = EmptyDirectory(args[1]);
        output = EmptyDirectory(args[3]);
        script = File.ReadAllText(args[2], Encoding.UTF8);
        // Load the actual application assembly, without launching the tray or installer.
        var desktop = Assembly.LoadFrom(args[0]).GetType("Desktop", true);
        desktop.GetField("root", Static).SetValue(null, Path.GetDirectoryName(args[0]));
        desktop.GetField("stateDir", Static).SetValue(null, state);
        host = desktop.GetNestedType("StudioDesktopWindow", BindingFlags.NonPublic);
        form = (Form)Activator.CreateInstance(host, new object[]{null, true, false, false});
        form.ClientSize = new Size(1440, 900);
        host.GetProperty("AllowPermanentClose", Instance).SetValue(form, true);
    }

    void Navigate() {
        // The shipped self-test form is invisible. Keep activation disabled during its explicit foreground request.
        form.Enabled = false;
        try {
            host.GetMethod("ShowAndNavigate", Instance).Invoke(form, new object[]{address, "/", false});
        } finally {
            form.Enabled = true;
        }
    }

    async Task WaitForShell(CoreWebView2 core) {
        phase = "workspace";
        string ready = "location.origin === " + Json.Serialize(address.GetLeftPart(UriPartial.Authority))
                       + " && !!document.querySelector('[data-sidebar-mission-control]')";
        while (timer.Elapsed.TotalSeconds < 50) {
            await Task.Delay(100);
            if (await core.ExecuteScriptAsync(ready) == "true") return;
        }
        throw new TimeoutException();
    }

    async Task Capture(CoreWebView2 core, string label) {
        if (!Label.IsMatch(label)) throw new ArgumentException();
        string path = Path.Combine(output, label + ".png");
        using (var f = new FileStream(path, FileMode.CreateNew, FileAccess.Write)) {
            await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, f);
        }
    }

    async Task Acknowledge(CoreWebView2 core, string label) {
        await Capture(core, label);
        string js = "if (window.__c41?.capture === " + Json.Serialize(label)
                    + ") window.__c41.captured = window.__c41.capture;";
        await core.ExecuteScriptAsync(js);
    }

    async Task RunScript(CoreWebView2 core) {
        phase = "scenario";
        await core.ExecuteScriptAsync(script);
        while (timer.Elapsed.TotalSeconds < 150) {
            await Task.Delay(100);
            var data = await core.ExecuteScriptAsync("window.__c41 || null");
            var step = Json.Deserialize<Status>(data);
            if (step == null) continue;
            if (!String.IsNullOrEmpty(step.error)) {
                error = step.error;
                return;
            }
            if (step.done) {
                result = step.result;
                return;
            }
            if (step.capture != null && step.captured != step.capture)
                await Acknowledge(core, step.capture);
        }
        throw new TimeoutException();
    }

    async Task Exercise(WebView2 view) {
        try {
            await (Task)host.GetMethod("EnsureWebViewReadyAsync", Instance).Invoke(form, null);
            var core = view.CoreWebView2;
            core.Environment.BrowserProcessExited += (s,e) => stopped.TrySetResult(true);
            Navigate();
            await WaitForShell(core);
            await RunScript(core);
            if (result == null && error == null) error = "missing scenario result";
        } catch (Exception ex) {
            error = phase + " " + ex.GetBaseException().GetType().Name;
        }
        if (error != null && view.CoreWebView2 != null) {
            try { await Capture(view.CoreWebView2, "failure"); }
            catch (Exception) { error += " screenshot unavailable"; }
        }
    }

    async void OnShown(object sender, EventArgs e) {
        try {
            var view = (WebView2)host.GetProperty("WebViewControl", Instance).GetValue(form);
            await Exercise(view);
            view.Dispose();
            if (await Task.WhenAny(stopped.Task, Task.Delay(15000)) != stopped.Task && error == null)
                error = "profile release timeout";
        } catch (Exception ex) {
            error = "window " + ex.GetBaseException().GetType().Name;
        } finally {
            form.Close();
        }
    }

    int Run() {
        using (form)
        using (var guard = new Timer { Interval=175000 }) {
            guard.Tick += (s,e) => { error = "window timeout"; form.Close(); };
            form.Shown += OnShown;
            guard.Start();
            Application.Run(form);
        }
        if (error == null && result == null) error = "unexpected window close";
        string line = Json.Serialize(new {ok=error == null, result=error == null ? result : null, error=error});
        if (line.Contains(address.Fragment.Substring(1)) || Regex.IsMatch(line, @"(?i)https?://"))
            throw new InvalidDataException();
        Console.WriteLine(line);
        return error == null ? 0 : 1;
    }

    [STAThread]
    static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        try {
            return new CandidateWindow(args).Run();
        } catch (Exception ex) {
            Console.WriteLine(Json.Serialize(new {ok=false,result=(object)null,
                                                  error="host " + ex.GetBaseException().GetType().Name}));
            return 2;
        }
    }
}
