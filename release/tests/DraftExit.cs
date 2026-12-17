// The real native window with an intercepted in-memory page. No launcher or server.
using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

internal static class DraftExitTest {
    [STAThread] static int Main() { return Desktop.TestDraftExit(); }
}

internal static partial class Desktop {
    static async Task<CoreWebView2> OpenEditedWindow(StudioDesktopWindow win) {
        await win.EnsureWebViewReadyAsync();
        var core = win.WebViewControl.CoreWebView2;
        var ready = new TaskCompletionSource<bool>();
        core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
        core.WebResourceRequested += (sender, e) => {
            string path = new Uri(e.Request.Uri).AbsolutePath;
            bool js = path == "/window-drafts.js" || path == "/sciauto-jsx-runtime.js";
            string source = js ? File.ReadAllText(Path.Combine(root, path.Substring(1))) :
                "<script type='module'>import {createWindowDrafts} from './window-drafts.js';" +
                "window.drafts=createWindowDrafts();drafts.set('paper','unsaved');</script>";
            e.Response = core.Environment.CreateWebResourceResponse(
                new MemoryStream(Encoding.UTF8.GetBytes(source)), 200, "OK",
                js ? "Content-Type: text/javascript" : "Content-Type: text/html");
        };
        core.NavigationCompleted += (s,e) => ready.TrySetResult(e.IsSuccess);
        core.Navigate("http://127.0.0.1:18081/");
        if (!await ready.Task || await core.ExecuteScriptAsync(
            "!window.dispatchEvent(new Event('beforeunload',{cancelable:true}))") != "true")
            throw new Exception("Window did not register a pending draft");
        return core;
    }

    static async Task CheckTrayWindow() {
        using (var win = new StudioDesktopWindow(null, true, false)) {
            int prompts = 0;
            bool known = false;
            win.ConfirmDiscard = dirty => { ++prompts; known = dirty; return false; };
            win.Show();
            var core = await OpenEditedWindow(win);
            win.Close();
            if (win.IsDisposed || win.Visible || prompts != 0)
                throw new Exception("An ordinary close should only hide the tray window");
            var leaving = win.ConfirmExitAsync();
            if (await win.ConfirmExitAsync() || await leaving || prompts != 1 || !known)
                throw new Exception("Pending tray exit did not honor a single cancellation");
            await core.ExecuteScriptAsync("drafts.set('paper', null)");
            if (!await win.ConfirmExitAsync() || prompts != 1)
                throw new Exception("Clean window should exit without asking");
            await core.ExecuteScriptAsync("window.dispatchEvent=()=>{throw Error('fixture')}");
            if (await win.ConfirmExitAsync() || known || prompts != 2)
                throw new Exception("Unavailable state must allow the user to cancel");
            win.ConfirmDiscard = dirty => !dirty;
            if (!await win.ConfirmExitAsync())
                throw new Exception("Unavailable state must also allow an explicit exit");
            win.ConfirmDiscard = dirty => { win.Dispose(); return true; };
            if (await win.ConfirmExitAsync())
                throw new Exception("A stale decision must not stop the service");
        }
    }

    internal static int TestDraftExit() {
        root = AppDomain.CurrentDomain.BaseDirectory;
        stateDir = Directory.CreateDirectory(Path.Combine(root, "state-py")).FullName;
        int result = 1;
        using (var win = new StudioDesktopWindow(null, true, true)) {
            win.Shown += async (sender,e) => {
                try {
                    await CheckTrayWindow();
                    var asked = new TaskCompletionSource<bool>();
                    win.ConfirmDiscard = dirty => { asked.TrySetResult(dirty); return false; };
                    var core = await OpenEditedWindow(win);
                    win.Close();
                    if (win.IsDisposed || !await asked.Task || await core.ExecuteScriptAsync(
                        "drafts.get('paper')==='unsaved'") != "true")
                        throw new Exception("Lost an edited draft after cancellation");
                    bool confirmed = false;
                    win.ConfirmDiscard = dirty => confirmed = dirty;
                    win.FormClosed += (s,reason) => {
                        if (!confirmed) return;
                        Console.WriteLine("PASS native cancellation, explicit exit, clean exit and tray hide");
                        result = 0;
                    };
                    win.Close();
                } catch (Exception ex) {
                    Console.Error.WriteLine(ex);
                    win.AllowPermanentClose = true;
                    win.Close();
                }
            };
            Application.Run(win);
        }
        return result;
    }
}
