using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

internal sealed class MediaStub : IDisposable {
    internal string Path="unused",Tag="v1.0.0-r999999";
    internal void Launched() { throw new Exception("Must not install"); }
    public void Dispose() {}
}

internal sealed class ReceiverStub : IDisposable {
    internal bool Ready {get { return true; }}
    internal static int Prepared,Committed;
    internal void Prepare(string path,string tag,string old,string previous) { Prepared++; }
    internal void Commit() { Committed++; throw new IOException("test handoff interrupted"); }
    public void Dispose() {}
}

internal static class DockerWindowMain {
    [STAThread]
    public static int Main() { return Desktop.LiveUpdate(); }
}
internal static partial class Desktop {
    static int samples,windows;
    static void Sample() { Interlocked.Increment(ref samples); }
    static void Confirm() { Interlocked.Increment(ref windows); }

    internal static int LiveUpdate() {
        var local=new Uri(Console.ReadLine());
        if (local.Host!="127.0.0.1" || local.Scheme!="http") return 2;
        root=AppDomain.CurrentDomain.BaseDirectory;
        stateDir=Directory.CreateDirectory(Path.Combine(root,"test-state")).FullName;
        File.WriteAllText(Path.Combine(stateDir,"setup-profile.json"),"{\"schemaVersion\":1,\"mode\":\"local-docker\"}");
        int result=1;
        UpdateChild=Guid.NewGuid().ToString("N");
        using (var ready=new EventWaitHandle(false,EventResetMode.ManualReset,Signal(UpdateChild)))
        using (var win=new StudioDesktopWindow(null,false,true)) {
            win.Shown+=async (s,e)=>{
                try {
                    await win.EnsureWebViewReadyAsync();
                    if (win.WebViewControl.Enabled) throw new Exception("premature input");
                    win.ShowAndNavigate(local,"/",false);
                    var view=win.WebViewControl.CoreWebView2;
                    string button="document.querySelector('[data-release-badge-trigger=true]')";
                    for (int i=0;i<300 && !ready.WaitOne(0);i++) await Task.Delay(100);
                    if (!ready.WaitOne(0) || !win.WebViewControl.Enabled || windows!=1)
                        throw new Exception("window receipt missing");
                    for (int i=0;i<120 && await view.ExecuteScriptAsync(
                            button+"?.getAttribute('aria-disabled')==='false'")!="true";i++) await Task.Delay(100);
                    await view.ExecuteScriptAsync(button+".click()");
                    await Task.Delay(300);
                    if (samples!=0) throw new Exception("untrusted click");
                    var coords=await view.ExecuteScriptAsync("(()=>{let r="+button+
                        ".getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
                    foreach (var kind in new[]{"mousePressed","mouseReleased"})
                        await view.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent",
                            "{\"type\":\""+kind+"\",\"button\":\"left\",\"clickCount\":1,"+coords.Substring(1));
                    string observed="";
                    for (int i=0;i<160;i++) {
                        observed=await view.ExecuteScriptAsync("window.phases.join(',')+' '+"+button+".textContent");
                        if (observed.Contains("稍后重试")) break;
                        await Task.Delay(100);
                    }
                    if (!observed.Contains("download,prepare,restart") || !observed.Contains("稍后重试") ||
                        !win.WebViewControl.Enabled || samples!=2 || ReceiverStub.Prepared!=1 || ReceiverStub.Committed!=1)
                        throw new Exception("bad handoff "+observed+" samples="+samples);
                    result=0;
                    Console.WriteLine("PASS window-ready, trusted click, 3 phases, receiver failure, re-enabled");
                } catch (Exception ex) { Console.Error.WriteLine(ex.Message); }
                finally { win.AllowPermanentClose=true; win.Close(); }
            };
            Application.Run(win);
        }
        return result;
    }
}
